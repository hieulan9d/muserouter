from __future__ import annotations

import asyncio
import base64
import json
import logging
import mimetypes
import os
import subprocess
import sys
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, cast

from fastapi import FastAPI, File, Form, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from . import __version__
from .config import (
    DEFAULT_REGISTRY_PATH,
    DEFAULT_SETTINGS_PATH,
    REPO_ROOT,
    STUDIO_DIR,
    SettingsStore,
    StudioSettings,
    StudioSettingsUpdate,
    studio_host,
    studio_port,
)
from .events import EventBus
from .gateway_client import GatewayClient, GatewayError
from .models import (
    CanvasEdge,
    CanvasEdgeCreateRequest,
    CanvasNode,
    CanvasNodeCreateRequest,
    CanvasNodeUpdateRequest,
    CanvasState,
    CanvasStateUpdateRequest,
    ChatAttachment,
    ChatCreateRequest,
    ChatMessageCreateRequest,
    ChatMessageRecord,
    ChatSession,
    ChatSummary,
    ImageAsset,
    ImageGenerateRequest,
    ProjectCreateRequest,
    ProjectDetail,
    ProjectOpenRequest,
    ProjectSummary,
    ProjectUpdateRequest,
    PromoteRefRequest,
    ReferenceAsset,
    ReferenceFromPathRequest,
    ReferenceUpdateRequest,
    VideoGenerateRequest,
    VideoJob,
    VideoJobStatus,
    normalize_image_size,
    validate_muse_model,
    validate_video_duration,
    validate_video_size,
)
from .project_store import ProjectStore, StoreError

log = logging.getLogger(__name__)

TERMINAL_VIDEO_STATUSES = {"succeeded", "failed", "cancelled", "interrupted"}
HEALTH_MUSE_MODELS = ("muse-image", "muse-video", "muse-chat")
DEFAULT_MUSE_MODELS: list[dict[str, Any]] = [
    {"id": "muse-image", "object": "model", "owned_by": "muse", "kind": "image"},
    {"id": "muse-video", "object": "model", "owned_by": "muse", "kind": "video"},
    {"id": "muse-chat", "object": "model", "owned_by": "muse", "kind": "chat"},
]


def _data_url(data: bytes, mime_type: str) -> str:
    b64 = base64.b64encode(data).decode("ascii")
    return f"data:{mime_type};base64,{b64}"


def _read_local_image(file_path: str) -> tuple[str, bytes, str]:
    p = Path(file_path.strip()).expanduser().resolve()
    if not p.is_file():
        raise StoreError(404, f"Local image file not found: {p}")
    try:
        data = p.read_bytes()
    except OSError as exc:
        raise StoreError(400, f"Cannot read local image file: {exc}") from exc
    mime, _ = mimetypes.guess_type(p.name)
    if not mime or not mime.startswith("image/"):
        mime = "image/png"
    return p.name, data, mime


def _open_folder_in_os(folder: Path) -> None:
    if sys.platform == "win32":
        os.startfile(str(folder))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(folder)])
    else:
        subprocess.Popen(["xdg-open", str(folder)])


def _filter_muse_models(models: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_id = {
        str(m.get("id")): m
        for m in models
        if isinstance(m, dict) and str(m.get("id")) in HEALTH_MUSE_MODELS
    }
    if not by_id:
        return [dict(m) for m in DEFAULT_MUSE_MODELS]
    return [by_id[mid] for mid in HEALTH_MUSE_MODELS if mid in by_id]


def _parse_optional_float(raw: str | None) -> float | None:
    if raw is None or not str(raw).strip():
        return None
    try:
        return float(raw)
    except ValueError as exc:
        raise StoreError(400, f"Invalid coordinate value '{raw}'") from exc


def create_app(
    *,
    settings_path: Path | None = None,
    registry_path: Path | None = None,
    static_dir: Path | None = None,
    gateway_client: GatewayClient | None = None,
    video_poll_interval: float = 2.0,
) -> FastAPI:
    settings_store = SettingsStore(path=settings_path or DEFAULT_SETTINGS_PATH)
    project_store = ProjectStore(
        registry_path=registry_path or DEFAULT_REGISTRY_PATH,
        default_projects_dir_getter=lambda: Path(settings_store.get().default_projects_dir),
    )
    event_bus = EventBus()
    gateway = gateway_client or GatewayClient(settings_store.get)
    bg_tasks: set[asyncio.Task[Any]] = set()

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        yield
        for task in list(bg_tasks):
            task.cancel()
        if bg_tasks:
            await asyncio.gather(*bg_tasks, return_exceptions=True)

    app = FastAPI(
        title="Muse Studio",
        version=__version__,
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # Expose internals on app.state for tests & inspection
    app.state.settings_store = settings_store
    app.state.project_store = project_store
    app.state.event_bus = event_bus
    app.state.gateway = gateway

    @app.exception_handler(StoreError)
    async def _handle_store_error(_request: Request, exc: StoreError) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content={"detail": exc.message})

    @app.exception_handler(GatewayError)
    async def _handle_gateway_error(_request: Request, exc: GatewayError) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content={"detail": exc.message})

    async def _emit_canvas(project_id: str, canvas: CanvasState) -> None:
        await event_bus.publish(
            "canvas_updated",
            {"project_id": project_id, "canvas": canvas.model_dump()},
        )

    # ---- Health, Settings & MCP Config ----

    @app.get("/api/health")
    async def health() -> dict[str, Any]:
        s = settings_store.get()
        reachable, models, err = await gateway.health_and_models()
        muse_models = _filter_muse_models(models) if reachable else []
        return {
            "status": "ok",
            "studio_version": __version__,
            "gateway_url": s.gateway_url,
            "gateway_reachable": reachable,
            "gateway_error": err,
            "models": muse_models,
        }

    @app.get("/api/settings", response_model=StudioSettings)
    async def get_settings() -> StudioSettings:
        return settings_store.get()

    @app.put("/api/settings", response_model=StudioSettings)
    async def put_settings(body: StudioSettingsUpdate) -> StudioSettings:
        try:
            if body.default_image_model is not None:
                validate_muse_model(body.default_image_model, "image")
            if body.default_video_model is not None:
                validate_muse_model(body.default_video_model, "video")
            if body.default_chat_model is not None:
                validate_muse_model(body.default_chat_model, "chat")
        except ValueError as exc:
            raise StoreError(400, str(exc)) from exc
        updated = settings_store.update(body)
        await event_bus.publish("settings_updated", {"settings": updated.model_dump()})
        return updated

    @app.get("/api/mcp-config")
    async def get_mcp_config() -> dict[str, Any]:
        venv_python = REPO_ROOT / ".venv" / "Scripts" / "python.exe"
        command = str(venv_python) if venv_python.is_file() else sys.executable
        args = [str(STUDIO_DIR / "mcp_server.py")]
        studio_url = f"http://{studio_host()}:{studio_port()}"
        env = {"MUSE_STUDIO_URL": studio_url}
        mcp_servers_json = {
            "mcpServers": {
                "muse-studio": {
                    "command": command,
                    "args": args,
                    "env": env,
                }
            }
        }
        return {
            "command": command,
            "args": args,
            "env": env,
            "mcp_servers_json": mcp_servers_json,
        }

    # ---- Realtime SSE Event Bus ----

    @app.get("/api/events")
    async def sse_events(request: Request) -> StreamingResponse:
        return StreamingResponse(
            event_bus.stream(request),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    # ---- Projects ----

    @app.get("/api/projects", response_model=list[ProjectSummary])
    async def list_projects() -> list[ProjectSummary]:
        return project_store.list_projects()

    @app.post("/api/projects", response_model=ProjectDetail, status_code=201)
    async def create_project(body: ProjectCreateRequest) -> ProjectDetail:
        detail = project_store.create_project(
            name=body.name,
            folder_path=body.folder_path,
            description=body.description,
        )
        await event_bus.publish("project_created", {"project_id": detail.id, "name": detail.name})
        return detail

    @app.post("/api/projects/open", response_model=ProjectDetail)
    async def open_project(body: ProjectOpenRequest) -> ProjectDetail:
        detail = project_store.open_project(body.folder_path)
        await event_bus.publish("project_created", {"project_id": detail.id, "name": detail.name})
        return detail

    @app.get("/api/projects/{project_id}", response_model=ProjectDetail)
    async def get_project(project_id: str) -> ProjectDetail:
        return project_store.get_project_detail(project_id)

    @app.patch("/api/projects/{project_id}", response_model=ProjectDetail)
    async def update_project(project_id: str, body: ProjectUpdateRequest) -> ProjectDetail:
        detail = project_store.update_project(
            project_id,
            name=body.name,
            description=body.description,
        )
        await event_bus.publish("project_updated", {"project_id": detail.id, "name": detail.name})
        return detail

    @app.delete("/api/projects/{project_id}")
    async def delete_project(
        project_id: str,
        delete_files: bool = Query(default=False),
    ) -> dict[str, Any]:
        result = project_store.delete_project(project_id, delete_files=delete_files)
        await event_bus.publish("project_deleted", {"project_id": project_id})
        return result

    @app.post("/api/projects/{project_id}/open-folder")
    async def open_project_folder(project_id: str) -> dict[str, Any]:
        folder = project_store.get_project_path(project_id)
        try:
            _open_folder_in_os(folder)
        except OSError as exc:
            raise StoreError(500, f"Failed to open folder: {exc}") from exc
        return {"opened": True, "path": str(folder)}

    @app.get("/api/projects/{project_id}/files/{kind}/{filename}")
    async def serve_project_file(project_id: str, kind: str, filename: str) -> FileResponse:
        target = project_store.resolve_asset_path(project_id, kind, filename)
        media_type, _ = mimetypes.guess_type(target.name)
        return FileResponse(path=target, media_type=media_type or "application/octet-stream")

    # ---- Infinite Canvas ----

    @app.get("/api/projects/{project_id}/canvas", response_model=CanvasState)
    async def get_canvas(project_id: str) -> CanvasState:
        return project_store.get_canvas(project_id)

    @app.put("/api/projects/{project_id}/canvas", response_model=CanvasState)
    async def put_canvas(project_id: str, body: CanvasStateUpdateRequest) -> CanvasState:
        state = project_store.save_canvas(
            project_id,
            nodes=body.nodes,
            edges=body.edges,
            viewport=body.viewport,
        )
        await _emit_canvas(project_id, state)
        return state

    @app.post(
        "/api/projects/{project_id}/canvas/nodes",
        response_model=CanvasNode,
        status_code=201,
    )
    async def add_canvas_node(
        project_id: str,
        body: CanvasNodeCreateRequest,
    ) -> CanvasNode:
        node = project_store.add_canvas_node(
            project_id,
            body.type,
            node_id=body.id,
            x=body.x,
            y=body.y,
            width=body.width,
            height=body.height,
            data=body.data,
        )
        await _emit_canvas(project_id, project_store.get_canvas(project_id))
        return node

    @app.patch(
        "/api/projects/{project_id}/canvas/nodes/{node_id}",
        response_model=CanvasNode,
    )
    async def update_canvas_node(
        project_id: str,
        node_id: str,
        body: CanvasNodeUpdateRequest,
    ) -> CanvasNode:
        node = project_store.update_canvas_node(
            project_id,
            node_id,
            x=body.x,
            y=body.y,
            width=body.width,
            height=body.height,
            data=body.data,
        )
        await _emit_canvas(project_id, project_store.get_canvas(project_id))
        return node

    @app.delete("/api/projects/{project_id}/canvas/nodes/{node_id}")
    async def delete_canvas_node(project_id: str, node_id: str) -> dict[str, Any]:
        res = project_store.delete_canvas_node(project_id, node_id)
        await _emit_canvas(project_id, project_store.get_canvas(project_id))
        return res

    @app.post(
        "/api/projects/{project_id}/canvas/edges",
        response_model=CanvasEdge,
        status_code=201,
    )
    async def add_canvas_edge(
        project_id: str,
        body: CanvasEdgeCreateRequest,
    ) -> CanvasEdge:
        edge = project_store.add_canvas_edge(
            project_id,
            source=body.source,
            target=body.target,
            label=body.label,
            edge_id=body.id,
        )
        await _emit_canvas(project_id, project_store.get_canvas(project_id))
        return edge

    @app.delete("/api/projects/{project_id}/canvas/edges/{edge_id}")
    async def delete_canvas_edge(project_id: str, edge_id: str) -> dict[str, Any]:
        res = project_store.delete_canvas_edge(project_id, edge_id)
        await _emit_canvas(project_id, project_store.get_canvas(project_id))
        return res

    # ---- References ----

    @app.get("/api/projects/{project_id}/references", response_model=list[ReferenceAsset])
    async def list_references(project_id: str) -> list[ReferenceAsset]:
        return project_store.list_references(project_id)

    @app.post("/api/projects/{project_id}/references", response_model=ReferenceAsset, status_code=201)
    async def upload_reference(
        project_id: str,
        file: UploadFile = File(...),
        label: str = Form(default=""),
        tag: str = Form(default=""),
        canvas_x: str | None = Form(default=None),
        canvas_y: str | None = Form(default=None),
    ) -> ReferenceAsset:
        cx = _parse_optional_float(canvas_x)
        cy = _parse_optional_float(canvas_y)
        data = await file.read()
        asset = project_store.add_reference_bytes(
            project_id=project_id,
            data=data,
            original_filename=file.filename,
            mime_type=file.content_type,
            label=label,
            tag=tag,
        )
        await event_bus.publish(
            "ref_added",
            {"project_id": project_id, "reference": asset.model_dump()},
        )
        canvas = project_store.sync_reference_to_canvas(
            project_id, asset, canvas_x=cx, canvas_y=cy
        )
        await _emit_canvas(project_id, canvas)
        return asset

    @app.post(
        "/api/projects/{project_id}/references/from-path",
        response_model=ReferenceAsset,
        status_code=201,
    )
    async def add_reference_from_path(
        project_id: str,
        body: ReferenceFromPathRequest,
    ) -> ReferenceAsset:
        asset = project_store.add_reference_from_path(
            project_id=project_id,
            file_path=body.file_path,
            label=body.label,
            tag=body.tag,
        )
        await event_bus.publish(
            "ref_added",
            {"project_id": project_id, "reference": asset.model_dump()},
        )
        canvas = project_store.sync_reference_to_canvas(
            project_id, asset, canvas_x=body.canvas_x, canvas_y=body.canvas_y
        )
        await _emit_canvas(project_id, canvas)
        return asset

    @app.patch(
        "/api/projects/{project_id}/references/{ref_id}",
        response_model=ReferenceAsset,
    )
    async def update_reference(
        project_id: str,
        ref_id: str,
        body: ReferenceUpdateRequest,
    ) -> ReferenceAsset:
        asset = project_store.update_reference(
            project_id=project_id,
            ref_id=ref_id,
            label=body.label,
            tag=body.tag,
        )
        await event_bus.publish(
            "ref_updated",
            {"project_id": project_id, "reference": asset.model_dump()},
        )
        canvas = project_store.sync_reference_to_canvas(project_id, asset)
        await _emit_canvas(project_id, canvas)
        return asset

    @app.delete("/api/projects/{project_id}/references/{ref_id}")
    async def delete_reference(project_id: str, ref_id: str) -> dict[str, Any]:
        project_store.delete_reference(project_id, ref_id)
        await event_bus.publish(
            "ref_deleted",
            {"project_id": project_id, "ref_id": ref_id},
        )
        canvas = project_store.remove_asset_nodes_from_canvas(project_id, ref_id=ref_id)
        if canvas is not None:
            await _emit_canvas(project_id, canvas)
        return {"id": ref_id, "deleted": True}

    # ---- Image Studio ----

    @app.get("/api/projects/{project_id}/images", response_model=list[ImageAsset])
    async def list_images(project_id: str) -> list[ImageAsset]:
        return project_store.list_images(project_id)

    @app.post("/api/projects/{project_id}/images/generate", response_model=ImageAsset)
    async def generate_image(project_id: str, body: ImageGenerateRequest) -> ImageAsset:
        project_store.get_project_path(project_id)
        try:
            model = validate_muse_model(
                body.model or settings_store.get().default_image_model, "image"
            )
            norm_size, resolution = normalize_image_size(body.size)
        except ValueError as exc:
            raise StoreError(400, str(exc)) from exc

        ref_files: list[tuple[str, bytes, str]] = []
        used_ref_ids: list[str] = []
        for ref_id in body.reference_ids:
            ref_asset, ref_path = project_store.get_reference_file(project_id, ref_id)
            ref_files.append((ref_asset.filename, ref_path.read_bytes(), ref_asset.mime_type))
            used_ref_ids.append(ref_id)
        for local_path in body.local_reference_paths:
            ref_files.append(_read_local_image(local_path))

        generated = await gateway.generate_image(
            prompt=body.prompt,
            model=model,
            size=norm_size,
            reference_files=ref_files,
        )

        saved_assets: list[ImageAsset] = []
        for idx, (img_bytes, mime_type, revised) in enumerate(generated):
            asset = project_store.add_image_bytes(
                project_id=project_id,
                data=img_bytes,
                mime_type=mime_type,
                prompt=body.prompt,
                model=model,
                size=norm_size,
                resolution=resolution,
                reference_ids=used_ref_ids,
                revised_prompt=revised,
            )
            saved_assets.append(asset)
            await event_bus.publish(
                "image_created",
                {"project_id": project_id, "image": asset.model_dump()},
            )
            cx = body.canvas_x + idx * 320.0 if body.canvas_x is not None else None
            cy = body.canvas_y
            canvas = project_store.sync_image_to_canvas(
                project_id, asset, canvas_x=cx, canvas_y=cy
            )
            await _emit_canvas(project_id, canvas)

        return saved_assets[0]

    @app.post(
        "/api/projects/{project_id}/images/{image_id}/promote-ref",
        response_model=ReferenceAsset,
        status_code=201,
    )
    async def promote_image_to_ref(
        project_id: str,
        image_id: str,
        body: PromoteRefRequest | None = None,
    ) -> ReferenceAsset:
        req = body or PromoteRefRequest()
        asset = project_store.promote_image_to_reference(
            project_id=project_id,
            image_id=image_id,
            label=req.label,
            tag=req.tag,
        )
        await event_bus.publish(
            "ref_added",
            {"project_id": project_id, "reference": asset.model_dump()},
        )
        canvas = project_store.sync_reference_to_canvas(project_id, asset)
        await _emit_canvas(project_id, canvas)
        return asset

    @app.delete("/api/projects/{project_id}/images/{image_id}")
    async def delete_image(project_id: str, image_id: str) -> dict[str, Any]:
        project_store.delete_image(project_id, image_id)
        await event_bus.publish(
            "image_deleted",
            {"project_id": project_id, "image_id": image_id},
        )
        canvas = project_store.remove_asset_nodes_from_canvas(project_id, image_id=image_id)
        if canvas is not None:
            await _emit_canvas(project_id, canvas)
        return {"id": image_id, "deleted": True}

    # ---- Video Studio ----

    async def _poll_video_job(project_id: str, job_id: str, upstream_task_id: str) -> None:
        try:
            while True:
                await asyncio.sleep(video_poll_interval)
                try:
                    task_data = await gateway.get_video_task(upstream_task_id)
                except GatewayError as exc:
                    log.warning("Video poll error for %s: %s", job_id, exc.message)
                    updated = project_store.update_video_job(
                        project_id,
                        job_id,
                        status="failed",
                        error=exc.message,
                    )
                    await event_bus.publish(
                        "video_job_updated",
                        {"project_id": project_id, "job": updated.model_dump()},
                    )
                    canvas = project_store.sync_video_job_to_canvas(project_id, updated)
                    await _emit_canvas(project_id, canvas)
                    return

                raw_status = str(task_data.get("status") or "running").lower()
                progress = int(task_data.get("progress") or 0)

                if raw_status == "succeeded":
                    result = task_data.get("result") or {}
                    video_url = result.get("url")
                    if not video_url:
                        updated = project_store.update_video_job(
                            project_id,
                            job_id,
                            status="failed",
                            error="Upstream video task succeeded without a media URL",
                        )
                        await event_bus.publish(
                            "video_job_updated",
                            {"project_id": project_id, "job": updated.model_dump()},
                        )
                        canvas = project_store.sync_video_job_to_canvas(project_id, updated)
                        await _emit_canvas(project_id, canvas)
                        return

                    try:
                        video_bytes, mime = await gateway.download_media(str(video_url))
                    except GatewayError as exc:
                        updated = project_store.update_video_job(
                            project_id,
                            job_id,
                            status="failed",
                            error=f"Failed to download video: {exc.message}",
                        )
                        await event_bus.publish(
                            "video_job_updated",
                            {"project_id": project_id, "job": updated.model_dump()},
                        )
                        canvas = project_store.sync_video_job_to_canvas(project_id, updated)
                        await _emit_canvas(project_id, canvas)
                        return

                    result_mime = str(result.get("mime") or mime or "video/mp4")
                    current_job = project_store.get_video_job(project_id, job_id)
                    video_asset = project_store.add_video_bytes(
                        project_id=project_id,
                        data=video_bytes,
                        mime_type=result_mime,
                        prompt=current_job.prompt,
                        model=current_job.model,
                        size=current_job.size,
                        duration=current_job.duration,
                        source_reference_id=current_job.source_reference_id,
                        source_image_id=current_job.source_image_id,
                        width=result.get("width"),
                        height=result.get("height"),
                    )
                    updated = project_store.update_video_job(
                        project_id,
                        job_id,
                        status="succeeded",
                        progress=100,
                        video=video_asset,
                    )
                    await event_bus.publish(
                        "video_created",
                        {
                            "project_id": project_id,
                            "video": video_asset.model_dump(),
                            "job_id": job_id,
                        },
                    )
                    await event_bus.publish(
                        "video_job_updated",
                        {"project_id": project_id, "job": updated.model_dump()},
                    )
                    canvas = project_store.sync_video_job_to_canvas(project_id, updated)
                    await _emit_canvas(project_id, canvas)
                    return

                if raw_status in ("failed", "cancelled", "interrupted"):
                    err_obj = task_data.get("error")
                    if isinstance(err_obj, dict):
                        err_msg = str(err_obj.get("message") or err_obj)
                    elif err_obj:
                        err_msg = str(err_obj)
                    else:
                        err_msg = f"Video generation {raw_status}"
                    updated = project_store.update_video_job(
                        project_id,
                        job_id,
                        status=cast(VideoJobStatus, raw_status),
                        progress=progress,
                        error=err_msg,
                    )
                    await event_bus.publish(
                        "video_job_updated",
                        {"project_id": project_id, "job": updated.model_dump()},
                    )
                    canvas = project_store.sync_video_job_to_canvas(project_id, updated)
                    await _emit_canvas(project_id, canvas)
                    return

                # Still queued or running
                norm_status: VideoJobStatus = "queued" if raw_status == "queued" else "running"
                updated = project_store.update_video_job(
                    project_id,
                    job_id,
                    status=norm_status,
                    progress=progress,
                )
                await event_bus.publish(
                    "video_job_updated",
                    {"project_id": project_id, "job": updated.model_dump()},
                )
                canvas = project_store.sync_video_job_to_canvas(project_id, updated)
                await _emit_canvas(project_id, canvas)
        except asyncio.CancelledError:
            try:
                project_store.update_video_job(
                    project_id,
                    job_id,
                    status="interrupted",
                    error="Studio server stopped while polling video task",
                )
            except StoreError:
                pass
            raise
        except Exception as exc:
            log.exception("Unexpected error polling video job %s", job_id)
            try:
                updated = project_store.update_video_job(
                    project_id,
                    job_id,
                    status="failed",
                    error=str(exc),
                )
                await event_bus.publish(
                    "video_job_updated",
                    {"project_id": project_id, "job": updated.model_dump()},
                )
                canvas = project_store.sync_video_job_to_canvas(project_id, updated)
                await _emit_canvas(project_id, canvas)
            except StoreError:
                pass

    @app.get("/api/projects/{project_id}/videos")
    async def list_videos(project_id: str) -> dict[str, Any]:
        videos, jobs = project_store.list_videos(project_id)
        return {
            "videos": [v.model_dump() for v in videos],
            "video_jobs": [j.model_dump() for j in jobs],
        }

    @app.post(
        "/api/projects/{project_id}/videos/generate",
        response_model=VideoJob,
        status_code=202,
    )
    async def generate_video(project_id: str, body: VideoGenerateRequest) -> VideoJob:
        project_store.get_project_path(project_id)
        try:
            model = validate_muse_model(
                body.model or settings_store.get().default_video_model, "video"
            )
            norm_size = validate_video_size(body.size)
            duration = validate_video_duration(body.duration)
        except ValueError as exc:
            raise StoreError(400, str(exc)) from exc

        first_frame_data_url: str | None = None
        if body.reference_id:
            ref_asset, ref_path = project_store.get_reference_file(project_id, body.reference_id)
            first_frame_data_url = _data_url(ref_path.read_bytes(), ref_asset.mime_type)
        elif body.image_id:
            img_asset, img_path = project_store.get_image_file(project_id, body.image_id)
            first_frame_data_url = _data_url(img_path.read_bytes(), img_asset.mime_type)
        elif body.local_image_path:
            _, img_bytes, mime = _read_local_image(body.local_image_path)
            first_frame_data_url = _data_url(img_bytes, mime)

        upstream = await gateway.create_video(
            prompt=body.prompt,
            model=model,
            size=norm_size,
            duration=duration,
            first_frame_data_url=first_frame_data_url,
        )
        upstream_id = str(upstream.get("id") or "")
        if not upstream_id:
            raise GatewayError(502, "Upstream gateway did not return a video task id")

        initial_status_raw = str(upstream.get("status") or "queued").lower()
        initial_status: VideoJobStatus = (
            cast(VideoJobStatus, initial_status_raw)
            if initial_status_raw in ("queued", "running", "succeeded", "failed", "cancelled", "interrupted")
            else "queued"
        )
        job = project_store.create_video_job(
            project_id=project_id,
            upstream_task_id=upstream_id,
            prompt=body.prompt,
            model=model,
            size=norm_size,
            duration=duration,
            source_reference_id=body.reference_id,
            source_image_id=body.image_id,
            status=initial_status,
            progress=int(upstream.get("progress") or 0),
        )
        await event_bus.publish(
            "video_job_updated",
            {"project_id": project_id, "job": job.model_dump()},
        )
        canvas = project_store.sync_video_job_to_canvas(
            project_id, job, canvas_x=body.canvas_x, canvas_y=body.canvas_y
        )
        await _emit_canvas(project_id, canvas)

        task = asyncio.create_task(_poll_video_job(project_id, job.id, upstream_id))
        bg_tasks.add(task)
        task.add_done_callback(bg_tasks.discard)
        return job

    @app.get("/api/projects/{project_id}/videos/jobs/{job_id}", response_model=VideoJob)
    async def get_video_job(project_id: str, job_id: str) -> VideoJob:
        return project_store.get_video_job(project_id, job_id)

    @app.delete("/api/projects/{project_id}/videos/{video_id}")
    async def delete_video(project_id: str, video_id: str) -> dict[str, Any]:
        project_store.delete_video(project_id, video_id)
        await event_bus.publish(
            "video_deleted",
            {"project_id": project_id, "video_id": video_id},
        )
        canvas = project_store.remove_asset_nodes_from_canvas(project_id, video_id=video_id)
        if canvas is not None:
            await _emit_canvas(project_id, canvas)
        return {"id": video_id, "deleted": True}

    # ---- Chat Studio ----

    @app.get("/api/projects/{project_id}/chats", response_model=list[ChatSummary])
    async def list_chats(project_id: str) -> list[ChatSummary]:
        return project_store.list_chats(project_id)

    @app.post("/api/projects/{project_id}/chats", response_model=ChatSession, status_code=201)
    async def create_chat(
        project_id: str,
        body: ChatCreateRequest | None = None,
    ) -> ChatSession:
        req = body or ChatCreateRequest()
        try:
            model = validate_muse_model(
                req.model or settings_store.get().default_chat_model, "chat"
            )
        except ValueError as exc:
            raise StoreError(400, str(exc)) from exc
        session = project_store.create_chat(
            project_id=project_id,
            title=req.title,
            system_prompt=req.system_prompt,
            model=model,
        )
        await event_bus.publish(
            "chat_updated",
            {"project_id": project_id, "chat_id": session.id},
        )
        return session

    @app.get("/api/projects/{project_id}/chats/{chat_id}", response_model=ChatSession)
    async def get_chat(project_id: str, chat_id: str) -> ChatSession:
        return project_store.get_chat(project_id, chat_id)

    @app.delete("/api/projects/{project_id}/chats/{chat_id}")
    async def delete_chat(project_id: str, chat_id: str) -> dict[str, Any]:
        res = project_store.delete_chat(project_id, chat_id)
        await event_bus.publish(
            "chat_deleted",
            {"project_id": project_id, "chat_id": chat_id},
        )
        return res

    @app.post("/api/projects/{project_id}/chats/{chat_id}/messages", response_model=None)
    async def post_chat_message(
        project_id: str,
        chat_id: str,
        body: ChatMessageCreateRequest,
    ) -> dict[str, Any] | StreamingResponse:
        session = project_store.get_chat(project_id, chat_id)
        try:
            model = validate_muse_model(
                body.model or session.model or settings_store.get().default_chat_model, "chat"
            )
        except ValueError as exc:
            raise StoreError(400, str(exc)) from exc

        attachments: list[ChatAttachment] = []
        image_data_urls: list[str] = []

        for ref_id in body.reference_ids:
            ref_asset, ref_path = project_store.get_reference_file(project_id, ref_id)
            attachments.append(
                ChatAttachment(
                    kind="reference",
                    ref_id=ref_asset.id,
                    filename=ref_asset.filename,
                    url=ref_asset.url,
                    label=ref_asset.label,
                )
            )
            image_data_urls.append(_data_url(ref_path.read_bytes(), ref_asset.mime_type))

        for local_path in body.local_reference_paths:
            fname, img_bytes, mime = _read_local_image(local_path)
            attachments.append(
                ChatAttachment(
                    kind="local",
                    ref_id=None,
                    filename=fname,
                    url=None,
                    label=fname,
                )
            )
            image_data_urls.append(_data_url(img_bytes, mime))

        # Build upstream OpenAI messages from existing history + new user turn
        upstream_messages: list[dict[str, Any]] = []
        if session.system_prompt:
            upstream_messages.append({"role": "system", "content": session.system_prompt})
        for prev in session.messages:
            upstream_messages.append({"role": prev.role, "content": prev.content})

        if image_data_urls:
            parts: list[dict[str, Any]] = [{"type": "text", "text": body.content}]
            for url in image_data_urls:
                parts.append({"type": "image_url", "image_url": {"url": url}})
            upstream_messages.append({"role": "user", "content": parts})
        else:
            upstream_messages.append({"role": "user", "content": body.content})

        user_msg = ChatMessageRecord(
            id=f"msg_{uuid.uuid4().hex[:12]}",
            role="user",
            content=body.content,
            attachments=attachments,
            model=model,
        )
        project_store.append_chat_message(project_id, chat_id, user_msg, auto_title=True)
        conversation_user = f"studio:{project_id}:{chat_id}"

        if not body.stream:
            reply_text = await gateway.chat_complete(
                messages=upstream_messages,
                model=model,
                user=conversation_user,
            )
            assistant_msg = ChatMessageRecord(
                id=f"msg_{uuid.uuid4().hex[:12]}",
                role="assistant",
                content=reply_text,
                model=model,
            )
            project_store.append_chat_message(project_id, chat_id, assistant_msg)
            await event_bus.publish(
                "chat_updated",
                {
                    "project_id": project_id,
                    "chat_id": chat_id,
                    "message": assistant_msg.model_dump(),
                },
            )
            return {
                "user_message": user_msg.model_dump(),
                "assistant_message": assistant_msg.model_dump(),
            }

        async def _sse_chat_generator() -> AsyncIterator[str]:
            chunks: list[str] = []
            try:
                async for delta in gateway.chat_stream(
                    messages=upstream_messages,
                    model=model,
                    user=conversation_user,
                ):
                    chunks.append(delta)
                    yield f"data: {json.dumps({'delta': delta}, ensure_ascii=False)}\n\n"
                full_text = "".join(chunks)
                assistant_msg = ChatMessageRecord(
                    id=f"msg_{uuid.uuid4().hex[:12]}",
                    role="assistant",
                    content=full_text,
                    model=model,
                )
                project_store.append_chat_message(project_id, chat_id, assistant_msg)
                await event_bus.publish(
                    "chat_updated",
                    {
                        "project_id": project_id,
                        "chat_id": chat_id,
                        "message": assistant_msg.model_dump(),
                    },
                )
                done_payload = {
                    "done": True,
                    "user_message": user_msg.model_dump(),
                    "message": assistant_msg.model_dump(),
                }
                yield f"data: {json.dumps(done_payload, ensure_ascii=False)}\n\n"
            except GatewayError as exc:
                err_payload = {"error": exc.message, "done": True}
                yield f"data: {json.dumps(err_payload, ensure_ascii=False)}\n\n"
            except Exception as exc:
                log.exception("Chat stream error for %s/%s", project_id, chat_id)
                err_payload = {"error": str(exc), "done": True}
                yield f"data: {json.dumps(err_payload, ensure_ascii=False)}\n\n"

        return StreamingResponse(
            _sse_chat_generator(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    # ---- Static UI ----

    resolved_static = static_dir or (STUDIO_DIR / "static")
    app.mount(
        "/static",
        StaticFiles(directory=str(resolved_static), check_dir=False),
        name="static",
    )

    @app.get("/", include_in_schema=False)
    async def serve_index() -> Any:
        index_file = resolved_static / "index.html"
        if index_file.is_file():
            return FileResponse(index_file, media_type="text/html; charset=utf-8")
        return HTMLResponse(
            "<!doctype html><html><body><h1>Muse Studio Backend Running</h1>"
            "<p>UI not found at studio/static/index.html yet.</p></body></html>",
            status_code=200,
        )

    return app


app = create_app()
