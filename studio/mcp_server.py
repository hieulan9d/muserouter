"""MCP Server for Muse Studio — exposes full Muse Studio project & AI capabilities to AI Agents.

Connects to the local Muse Studio FastAPI backend (default http://127.0.0.1:18620,
configurable via MUSE_STUDIO_URL). Every action persists to the project folder on disk
and broadcasts realtime SSE updates to any open Muse Studio Web UI.
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path
from typing import Any

import httpx

try:
    from mcp.server.mcpserver import MCPServer  # type: ignore[import-not-found]
except ImportError:
    from mcp.server.fastmcp import FastMCP as MCPServer  # type: ignore

mcp = MCPServer(name="muse-studio")

DEFAULT_STUDIO_URL = "http://127.0.0.1:18620"
STUDIO_URL = os.environ.get("MUSE_STUDIO_URL", DEFAULT_STUDIO_URL)

# Optional transport override for in-process ASGI testing (None in production)
_HTTP_TRANSPORT: httpx.AsyncBaseTransport | None = None
# Poll interval tuning for video jobs
_VIDEO_POLL_INITIAL_INTERVAL = 1.0
_VIDEO_POLL_STEADY_INTERVAL = 3.0

# Strict Muse-only constraints
ALLOWED_IMAGE_MODEL = "muse-image"
ALLOWED_VIDEO_MODEL = "muse-video"
ALLOWED_CHAT_MODEL = "muse-chat"
ALLOWED_IMAGE_SIZES: dict[str, str] = {
    "9:16": "1152x2016",
    "1152x2016": "1152x2016",
    "16:9": "1536x864",
    "1536x864": "1536x864",
    "1:1": "1024x1024",
    "1024x1024": "1024x1024",
}
ALLOWED_VIDEO_SIZES = {"16:9", "9:16", "1:1"}
ALLOWED_CANVAS_NODE_TYPES = {"reference", "image", "video", "note"}
MIN_VIDEO_DURATION = 1
MAX_VIDEO_DURATION = 10


def _validate_image_params(model: str, size: str) -> str | None:
    if (model or "").strip() != ALLOWED_IMAGE_MODEL:
        return (
            f"Unsupported image model '{model}'. Muse Studio only allows '{ALLOWED_IMAGE_MODEL}'."
        )
    norm_size = (size or "").strip().lower()
    if norm_size not in ALLOWED_IMAGE_SIZES:
        return (
            f"Unsupported image size '{size}'. Allowed Muse image sizes are ONLY: "
            "9:16 (1152x2016), 16:9 (1536x864), or 1:1 (1024x1024)."
        )
    return None


def _validate_video_params(model: str, size: str, duration: int) -> str | None:
    if (model or "").strip() != ALLOWED_VIDEO_MODEL:
        return (
            f"Unsupported video model '{model}'. Muse Studio only allows '{ALLOWED_VIDEO_MODEL}'."
        )
    norm_size = (size or "").strip()
    if norm_size not in ALLOWED_VIDEO_SIZES:
        return (
            f"Unsupported video size '{size}'. Allowed Muse video sizes are ONLY: "
            "16:9, 9:16, or 1:1."
        )
    try:
        dur_int = int(duration)
    except (TypeError, ValueError):
        return f"Invalid video duration '{duration}'. Must be an integer between 1 and 10 seconds."
    if dur_int < MIN_VIDEO_DURATION or dur_int > MAX_VIDEO_DURATION:
        return (
            f"Invalid video duration {dur_int}s. Muse video duration must be between "
            f"{MIN_VIDEO_DURATION} and {MAX_VIDEO_DURATION} seconds (max 10s)."
        )
    return None


def _validate_chat_model(model: str, *, allow_empty: bool = False) -> str | None:
    m = (model or "").strip()
    if not m:
        return None if allow_empty else f"Chat model is required and must be '{ALLOWED_CHAT_MODEL}'."
    if not (m == ALLOWED_CHAT_MODEL or m.startswith("muse-")):
        return (
            f"Unsupported chat model '{model}'. Muse Studio only allows Muse models ('{ALLOWED_CHAT_MODEL}')."
        )
    return None


def _get_base_url() -> str:
    env_url = os.environ.get("MUSE_STUDIO_URL")
    if env_url:
        return env_url.rstrip("/")
    return STUDIO_URL.rstrip("/")


def _dump(payload: Any) -> str:
    return json.dumps(payload, ensure_ascii=False, indent=2)


def _err(message: str, **extra: Any) -> str:
    body: dict[str, Any] = {"ok": False, "error": message}
    body.update(extra)
    return _dump(body)


def _make_client(timeout: float) -> httpx.AsyncClient:
    kwargs: dict[str, Any] = {"timeout": timeout}
    if _HTTP_TRANSPORT is not None:
        kwargs["transport"] = _HTTP_TRANSPORT
    return httpx.AsyncClient(**kwargs)


def _extract_error_detail(resp: httpx.Response) -> str:
    try:
        data = resp.json()
        if isinstance(data, dict):
            detail = data.get("detail") or data.get("error") or data.get("message")
            if detail:
                return str(detail)
        return json.dumps(data, ensure_ascii=False)
    except Exception:
        return resp.text.strip() or f"HTTP {resp.status_code}"


async def _request(
    method: str,
    path: str,
    *,
    json_body: dict[str, Any] | None = None,
    params: dict[str, Any] | None = None,
    timeout: float = 60.0,
) -> tuple[bool, Any]:
    base_url = _get_base_url()
    url = f"{base_url}{path}"
    try:
        async with _make_client(timeout) as client:
            resp = await client.request(method, url, json=json_body, params=params)
    except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
        return False, {
            "ok": False,
            "error": (
                f"Cannot connect to Muse Studio at {base_url}. "
                "Please start Muse Studio first (run start_studio.bat or start_studio.ps1 on port 18620)."
            ),
            "details": str(exc),
        }
    except httpx.TimeoutException as exc:
        return False, {
            "ok": False,
            "error": f"Request to Muse Studio timed out ({method} {path}).",
            "details": str(exc),
        }
    except Exception as exc:
        return False, {
            "ok": False,
            "error": f"Unexpected error contacting Muse Studio at {base_url}: {exc}",
        }

    if resp.status_code >= 400:
        detail = _extract_error_detail(resp)
        hint = ""
        if resp.status_code in (502, 503, 504) or "18610" in detail or "gateway" in detail.lower():
            hint = " Ensure MuseRouter gateway is running on port 18610 (start_all.bat)."
        return False, {
            "ok": False,
            "status_code": resp.status_code,
            "error": f"Muse Studio API error ({resp.status_code}): {detail}{hint}",
        }

    if resp.status_code == 204 or not resp.content:
        return True, {"ok": True}

    try:
        return True, resp.json()
    except Exception:
        return True, {"ok": True, "raw": resp.text}


async def _resolve_project_path(project_id: str) -> str | None:
    ok, data = await _request("GET", f"/api/projects/{project_id}", timeout=15.0)
    if ok and isinstance(data, dict):
        path = data.get("path")
        if isinstance(path, str) and path:
            return path
    return None


def _enrich_asset(asset: dict[str, Any], kind: str, project_path: str | None) -> dict[str, Any]:
    """Attach full studio_url and local_path to an image/video/reference asset dict."""
    enriched = dict(asset)
    base_url = _get_base_url()
    rel_url = enriched.get("url")
    if isinstance(rel_url, str) and rel_url:
        enriched["studio_url"] = rel_url if rel_url.startswith("http") else f"{base_url}{rel_url}"
    filename = enriched.get("filename")
    if not enriched.get("local_path") and project_path and isinstance(filename, str) and filename:
        enriched["local_path"] = str(Path(project_path) / kind / filename)
    return enriched


# ---------------------------------------------------------------------------
# System / Health
# ---------------------------------------------------------------------------


@mcp.tool()
async def studio_status() -> str:
    """Check health of Muse Studio (port 18620), MuseRouter gateway (port 18610), and available models."""
    ok, data = await _request("GET", "/api/health", timeout=15.0)
    if not ok:
        return _dump(data)
    result = {"ok": True, "studio_url": _get_base_url(), **data} if isinstance(data, dict) else {"ok": True, "data": data}
    return _dump(result)


# ---------------------------------------------------------------------------
# Projects
# ---------------------------------------------------------------------------


@mcp.tool()
async def studio_list_projects() -> str:
    """List all Muse Studio projects with id, name, folder path on PC, and asset counts."""
    ok, data = await _request("GET", "/api/projects", timeout=20.0)
    if not ok:
        return _dump(data)
    projects = data if isinstance(data, list) else data.get("projects", data)
    return _dump({"ok": True, "count": len(projects) if isinstance(projects, list) else 0, "projects": projects})


@mcp.tool()
async def studio_create_project(name: str, folder_path: str = "", description: str = "") -> str:
    """Create a new Muse Studio project folder on disk (with refs/, images/, videos/, chats/)."""
    payload: dict[str, Any] = {"name": name, "description": description}
    if folder_path.strip():
        payload["folder_path"] = folder_path.strip()
    ok, data = await _request("POST", "/api/projects", json_body=payload, timeout=20.0)
    if not ok:
        return _dump(data)
    return _dump({"ok": True, "project": data})


@mcp.tool()
async def studio_open_project_folder(folder_path: str) -> str:
    """Register and open an existing folder on PC as a Muse Studio project."""
    ok, data = await _request(
        "POST",
        "/api/projects/open",
        json_body={"folder_path": folder_path.strip()},
        timeout=20.0,
    )
    if not ok:
        return _dump(data)
    return _dump({"ok": True, "project": data})


@mcp.tool()
async def studio_get_project(project_id: str) -> str:
    """Get full project summary including folder path, references, images, videos, video jobs, and chats."""
    ok, data = await _request("GET", f"/api/projects/{project_id}", timeout=20.0)
    if not ok:
        return _dump(data)
    return _dump({"ok": True, "project": data})


@mcp.tool()
async def studio_delete_project(project_id: str, delete_files: bool = False) -> str:
    """Unregister a project from Muse Studio (and optionally delete its folder on disk if delete_files=True)."""
    ok, data = await _request(
        "DELETE",
        f"/api/projects/{project_id}",
        params={"delete_files": str(delete_files).lower()},
        timeout=20.0,
    )
    if not ok:
        return _dump(data)
    return _dump({"ok": True, "project_id": project_id, "delete_files": delete_files, "result": data})


# ---------------------------------------------------------------------------
# Reference Images
# ---------------------------------------------------------------------------


@mcp.tool()
async def studio_list_references(project_id: str) -> str:
    """List all reference images stored in a project's refs/ folder."""
    ok, data = await _request("GET", f"/api/projects/{project_id}/references", timeout=20.0)
    if not ok:
        return _dump(data)
    refs = data if isinstance(data, list) else data.get("references", data)
    project_path = await _resolve_project_path(project_id)
    if isinstance(refs, list):
        refs = [_enrich_asset(r, "refs", project_path) for r in refs if isinstance(r, dict)]
    return _dump({"ok": True, "project_id": project_id, "references": refs})


@mcp.tool()
async def studio_add_reference(project_id: str, file_path: str, label: str = "", tag: str = "") -> str:
    """Import a local image file on PC into the project's refs/ folder as a reusable reference."""
    payload = {"file_path": file_path.strip(), "label": label, "tag": tag}
    ok, data = await _request(
        "POST",
        f"/api/projects/{project_id}/references/from-path",
        json_body=payload,
        timeout=30.0,
    )
    if not ok:
        return _dump(data)
    project_path = await _resolve_project_path(project_id)
    ref = _enrich_asset(data, "refs", project_path) if isinstance(data, dict) else data
    return _dump({"ok": True, "project_id": project_id, "reference": ref})


@mcp.tool()
async def studio_delete_reference(project_id: str, ref_id: str) -> str:
    """Delete a reference image from the project's refs/ folder and metadata."""
    ok, data = await _request("DELETE", f"/api/projects/{project_id}/references/{ref_id}", timeout=20.0)
    if not ok:
        return _dump(data)
    return _dump({"ok": True, "project_id": project_id, "ref_id": ref_id, "result": data})


# ---------------------------------------------------------------------------
# Image Studio
# ---------------------------------------------------------------------------


@mcp.tool()
async def studio_generate_image(
    project_id: str,
    prompt: str,
    size: str = "16:9",
    model: str = "muse-image",
    reference_ids: list[str] | None = None,
    local_reference_paths: list[str] | None = None,
) -> str:
    """Generate an image with Muse AI (`muse-image` only), save to project's images/, and return metadata + local_path + studio_url.

    Allowed sizes (strict Muse-only):
      - "9:16" or "1152x2016"
      - "16:9" or "1536x864"
      - "1:1"  or "1024x1024"
    """
    validation_error = _validate_image_params(model=model, size=size)
    if validation_error:
        return _err(validation_error)

    payload: dict[str, Any] = {
        "prompt": prompt,
        "size": size.strip().lower(),
        "model": ALLOWED_IMAGE_MODEL,
        "reference_ids": list(reference_ids or []),
        "local_reference_paths": list(local_reference_paths or []),
    }
    ok, data = await _request(
        "POST",
        f"/api/projects/{project_id}/images/generate",
        json_body=payload,
        timeout=300.0,
    )
    if not ok:
        return _dump(data)
    project_path = await _resolve_project_path(project_id)
    image = _enrich_asset(data, "images", project_path) if isinstance(data, dict) else data
    return _dump({"ok": True, "project_id": project_id, "image": image})


@mcp.tool()
async def studio_list_images(project_id: str) -> str:
    """List all generated images saved in the project's images/ folder."""
    ok, data = await _request("GET", f"/api/projects/{project_id}/images", timeout=20.0)
    if not ok:
        return _dump(data)
    images = data if isinstance(data, list) else data.get("images", data)
    project_path = await _resolve_project_path(project_id)
    if isinstance(images, list):
        images = [_enrich_asset(img, "images", project_path) for img in images if isinstance(img, dict)]
    return _dump({"ok": True, "project_id": project_id, "images": images})


@mcp.tool()
async def studio_promote_image_to_reference(
    project_id: str,
    image_id: str,
    label: str = "",
    tag: str = "",
) -> str:
    """Promote a generated image into the project's refs/ folder for consistent character/scene reuse."""
    payload = {"label": label, "tag": tag}
    ok, data = await _request(
        "POST",
        f"/api/projects/{project_id}/images/{image_id}/promote-ref",
        json_body=payload,
        timeout=30.0,
    )
    if not ok:
        return _dump(data)
    project_path = await _resolve_project_path(project_id)
    ref = _enrich_asset(data, "refs", project_path) if isinstance(data, dict) else data
    return _dump({"ok": True, "project_id": project_id, "reference": ref})


# ---------------------------------------------------------------------------
# Video Studio
# ---------------------------------------------------------------------------


def _enrich_video_job(job: dict[str, Any], project_path: str | None) -> dict[str, Any]:
    out = dict(job)
    video = out.get("video")
    if isinstance(video, dict):
        out["video"] = _enrich_asset(video, "videos", project_path)
    return out


@mcp.tool()
async def studio_generate_video(
    project_id: str,
    prompt: str,
    duration: int = 5,
    size: str = "16:9",
    model: str = "muse-video",
    reference_id: str = "",
    image_id: str = "",
    local_image_path: str = "",
    wait: bool = True,
    timeout_seconds: int = 600,
) -> str:
    """Submit video generation with Muse AI (`muse-video` only, duration 1..10s, size 16:9|9:16|1:1).

    If wait=True, polls GET /api/projects/{project_id}/videos/jobs/{job_id} until completed/failed
    and returns the saved local file path + video metadata. If wait=False, returns job_id immediately.
    """
    validation_error = _validate_video_params(model=model, size=size, duration=duration)
    if validation_error:
        return _err(validation_error)

    payload: dict[str, Any] = {
        "prompt": prompt,
        "duration": int(duration),
        "size": size.strip(),
        "model": ALLOWED_VIDEO_MODEL,
    }
    if reference_id.strip():
        payload["reference_id"] = reference_id.strip()
    if image_id.strip():
        payload["image_id"] = image_id.strip()
    if local_image_path.strip():
        payload["local_image_path"] = local_image_path.strip()

    ok, job = await _request(
        "POST",
        f"/api/projects/{project_id}/videos/generate",
        json_body=payload,
        timeout=120.0,
    )
    if not ok:
        return _dump(job)

    if not isinstance(job, dict):
        return _dump({"ok": True, "project_id": project_id, "job": job})

    project_path = await _resolve_project_path(project_id)
    job_id = job.get("id")

    if not wait or not job_id:
        return _dump({"ok": True, "project_id": project_id, "job_id": job_id, "job": _enrich_video_job(job, project_path)})

    # Check if already terminal
    terminal_success = {"succeeded", "completed"}
    terminal_failure = {"failed", "cancelled", "interrupted"}
    status = str(job.get("status", "")).lower()

    deadline = time.monotonic() + max(1, int(timeout_seconds))
    polls = 0
    latest_job = job

    while status not in terminal_success and status not in terminal_failure:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return _dump(
                {
                    "ok": False,
                    "error": f"Video job {job_id} timed out after {timeout_seconds}s (last status: {status}).",
                    "project_id": project_id,
                    "job_id": job_id,
                    "job": _enrich_video_job(latest_job, project_path),
                }
            )
        interval = _VIDEO_POLL_INITIAL_INTERVAL if polls < 5 else _VIDEO_POLL_STEADY_INTERVAL
        await asyncio.sleep(min(interval, remaining))
        polls += 1

        poll_ok, poll_data = await _request(
            "GET",
            f"/api/projects/{project_id}/videos/jobs/{job_id}",
            timeout=30.0,
        )
        if not poll_ok:
            return _dump(poll_data)
        if isinstance(poll_data, dict):
            latest_job = poll_data
            status = str(latest_job.get("status", "")).lower()

    enriched = _enrich_video_job(latest_job, project_path)
    if status in terminal_success:
        video = enriched.get("video")
        return _dump(
            {
                "ok": True,
                "project_id": project_id,
                "job_id": job_id,
                "status": status,
                "video": video,
                "local_path": video.get("local_path") if isinstance(video, dict) else None,
                "studio_url": video.get("studio_url") if isinstance(video, dict) else None,
                "job": enriched,
            }
        )

    return _dump(
        {
            "ok": False,
            "project_id": project_id,
            "job_id": job_id,
            "status": status,
            "error": enriched.get("error") or f"Video generation ended with status '{status}'.",
            "job": enriched,
        }
    )


@mcp.tool()
async def studio_get_video_status(project_id: str, job_id: str) -> str:
    """Get current status and resulting video asset (if finished) for a video generation job."""
    ok, data = await _request("GET", f"/api/projects/{project_id}/videos/jobs/{job_id}", timeout=20.0)
    if not ok:
        return _dump(data)
    project_path = await _resolve_project_path(project_id)
    job = _enrich_video_job(data, project_path) if isinstance(data, dict) else data
    return _dump({"ok": True, "project_id": project_id, "job": job})


@mcp.tool()
async def studio_list_videos(project_id: str) -> str:
    """List all generated videos and active/recent video jobs in a project."""
    ok, data = await _request("GET", f"/api/projects/{project_id}/videos", timeout=20.0)
    if not ok:
        return _dump(data)
    project_path = await _resolve_project_path(project_id)
    if isinstance(data, dict):
        videos = [
            _enrich_asset(v, "videos", project_path)
            for v in data.get("videos", [])
            if isinstance(v, dict)
        ]
        jobs_key = "video_jobs" if "video_jobs" in data else "jobs"
        jobs = [
            _enrich_video_job(j, project_path)
            for j in data.get(jobs_key, [])
            if isinstance(j, dict)
        ]
        return _dump({"ok": True, "project_id": project_id, "videos": videos, "jobs": jobs})
    if isinstance(data, list):
        videos = [_enrich_asset(v, "videos", project_path) for v in data if isinstance(v, dict)]
        return _dump({"ok": True, "project_id": project_id, "videos": videos, "jobs": []})
    return _dump({"ok": True, "project_id": project_id, "data": data})


# ---------------------------------------------------------------------------
# Chat Studio
# ---------------------------------------------------------------------------


@mcp.tool()
async def studio_list_chats(project_id: str) -> str:
    """List all chat sessions in a project."""
    ok, data = await _request("GET", f"/api/projects/{project_id}/chats", timeout=20.0)
    if not ok:
        return _dump(data)
    chats = data if isinstance(data, list) else data.get("chats", data)
    return _dump({"ok": True, "project_id": project_id, "chats": chats})


@mcp.tool()
async def studio_create_chat(
    project_id: str,
    title: str = "New Chat",
    system_prompt: str = "",
    model: str = "muse-chat",
) -> str:
    """Create a new persistent chat session in the project's chats/ folder (Muse models only: `muse-chat`)."""
    validation_error = _validate_chat_model(model, allow_empty=False)
    if validation_error:
        return _err(validation_error)

    payload: dict[str, Any] = {
        "title": title,
        "system_prompt": system_prompt,
        "model": model.strip(),
    }
    ok, data = await _request("POST", f"/api/projects/{project_id}/chats", json_body=payload, timeout=20.0)
    if not ok:
        return _dump(data)
    return _dump({"ok": True, "project_id": project_id, "chat": data})


@mcp.tool()
async def studio_chat(
    project_id: str,
    message: str,
    chat_id: str = "",
    reference_ids: list[str] | None = None,
    local_reference_paths: list[str] | None = None,
    model: str = "",
    system_prompt: str = "",
) -> str:
    """Send a chat message (Muse models only: `muse-chat`, with optional reference images), persist history to chats/, and return assistant reply.

    Automatically creates a new chat session if chat_id is omitted.
    """
    validation_error = _validate_chat_model(model, allow_empty=True)
    if validation_error:
        return _err(validation_error)

    active_chat_id = chat_id.strip()
    if not active_chat_id:
        title_preview = message.strip().splitlines()[0][:48] if message.strip() else "New Chat"
        create_payload: dict[str, Any] = {
            "title": title_preview,
            "system_prompt": system_prompt,
        }
        if model.strip():
            create_payload["model"] = model.strip()
        c_ok, c_data = await _request(
            "POST",
            f"/api/projects/{project_id}/chats",
            json_body=create_payload,
            timeout=20.0,
        )
        if not c_ok:
            return _dump(c_data)
        active_chat_id = str(c_data.get("id", "")) if isinstance(c_data, dict) else ""
        if not active_chat_id:
            return _err("Failed to obtain chat_id when creating new chat session.", response=c_data)

    msg_payload: dict[str, Any] = {
        "content": message,
        "reference_ids": list(reference_ids or []),
        "local_reference_paths": list(local_reference_paths or []),
        "stream": False,
    }
    if model.strip():
        msg_payload["model"] = model.strip()

    ok, data = await _request(
        "POST",
        f"/api/projects/{project_id}/chats/{active_chat_id}/messages",
        json_body=msg_payload,
        timeout=300.0,
    )
    if not ok:
        return _dump(data)

    assistant_msg = data.get("assistant_message") if isinstance(data, dict) else None
    reply_text = ""
    if isinstance(assistant_msg, dict):
        reply_text = str(assistant_msg.get("content", ""))
    elif isinstance(data, dict) and isinstance(data.get("reply"), str):
        reply_text = data["reply"]

    return _dump(
        {
            "ok": True,
            "project_id": project_id,
            "chat_id": active_chat_id,
            "reply": reply_text,
            "user_message": data.get("user_message") if isinstance(data, dict) else None,
            "assistant_message": assistant_msg,
        }
    )


@mcp.tool()
async def studio_get_chat_history(project_id: str, chat_id: str) -> str:
    """Get full message history for a chat session."""
    ok, data = await _request("GET", f"/api/projects/{project_id}/chats/{chat_id}", timeout=20.0)
    if not ok:
        return _dump(data)
    return _dump({"ok": True, "project_id": project_id, "chat": data})


# ---------------------------------------------------------------------------
# Batch / Storyboard Workflow
# ---------------------------------------------------------------------------


@mcp.tool()
async def studio_batch_generate(project_id: str, items: list[dict[str, Any]]) -> str:
    """Run a batch of Muse-only image and/or video generation items sequentially and return all saved results.

    Each item in `items` is a dict:
      - type: "image" | "video" (default "image")
      - prompt: str (required)
      - For image (`muse-image` only):
          size?: "9:16"|"1152x2016"|"16:9"|"1536x864"|"1:1"|"1024x1024" (default "16:9"),
          model?: "muse-image", reference_ids?: list[str], local_reference_paths?: list[str]
      - For video (`muse-video` only):
          duration?: int 1..10 (default 5, max 10s), size?: "16:9"|"9:16"|"1:1" (default "16:9"),
          model?: "muse-video", reference_id?: str, image_id?: str,
          local_image_path?: str, wait?: bool (default True), timeout_seconds?: int (default 600)
    """
    if not isinstance(items, list) or not items:
        return _err("items must be a non-empty list of generation dicts.")

    results: list[dict[str, Any]] = []
    succeeded = 0
    failed = 0

    for idx, raw_item in enumerate(items):
        if not isinstance(raw_item, dict):
            failed += 1
            results.append({"index": idx, "ok": False, "error": "Item must be a dict."})
            continue

        item_type = str(raw_item.get("type", "image")).strip().lower()
        prompt = str(raw_item.get("prompt", "")).strip()
        if not prompt:
            failed += 1
            results.append({"index": idx, "type": item_type, "ok": False, "error": "Missing required 'prompt'."})
            continue

        if item_type == "image":
            img_size = raw_item["size"] if "size" in raw_item and raw_item["size"] is not None else "16:9"
            img_model = raw_item["model"] if "model" in raw_item and raw_item["model"] is not None else ALLOWED_IMAGE_MODEL
            raw_res = await studio_generate_image(
                project_id=project_id,
                prompt=prompt,
                size=str(img_size),
                model=str(img_model),
                reference_ids=raw_item.get("reference_ids"),
                local_reference_paths=raw_item.get("local_reference_paths"),
            )
        elif item_type == "video":
            vid_duration = raw_item["duration"] if "duration" in raw_item and raw_item["duration"] is not None else 5
            vid_size = raw_item["size"] if "size" in raw_item and raw_item["size"] is not None else "16:9"
            vid_model = raw_item["model"] if "model" in raw_item and raw_item["model"] is not None else ALLOWED_VIDEO_MODEL
            raw_res = await studio_generate_video(
                project_id=project_id,
                prompt=prompt,
                duration=vid_duration,
                size=str(vid_size),
                model=str(vid_model),
                reference_id=str(raw_item.get("reference_id") or ""),
                image_id=str(raw_item.get("image_id") or ""),
                local_image_path=str(raw_item.get("local_image_path") or ""),
                wait=bool(raw_item.get("wait", True)),
                timeout_seconds=int(raw_item.get("timeout_seconds") or 600),
            )
        else:
            failed += 1
            results.append(
                {
                    "index": idx,
                    "type": item_type,
                    "ok": False,
                    "error": f"Unsupported item type '{item_type}'. Expected 'image' or 'video'.",
                }
            )
            continue

        try:
            parsed = json.loads(raw_res)
        except Exception:
            parsed = {"ok": False, "raw": raw_res}

        entry = {"index": idx, "type": item_type, **parsed}
        if parsed.get("ok"):
            succeeded += 1
        else:
            failed += 1
        results.append(entry)

    return _dump(
        {
            "ok": failed == 0,
            "project_id": project_id,
            "total": len(items),
            "succeeded": succeeded,
            "failed": failed,
            "results": results,
        }
    )


# ---------------------------------------------------------------------------
# Infinite Canvas
# ---------------------------------------------------------------------------


@mcp.tool()
async def studio_canvas_get(project_id: str) -> str:
    """Get the Infinite Canvas state (nodes, edges, viewport) for a project."""
    ok, data = await _request("GET", f"/api/projects/{project_id}/canvas", timeout=20.0)
    if not ok:
        return _dump(data)
    return _dump({"ok": True, "project_id": project_id, "canvas": data})


@mcp.tool()
async def studio_canvas_add_node(
    project_id: str,
    node_type: str,
    x: float = 0.0,
    y: float = 0.0,
    data: dict[str, Any] | None = None,
    width: float = 280.0,
    height: float = 260.0,
) -> str:
    """Add a node (`reference`, `image`, `video`, or `note`) to the project's Infinite Canvas."""
    ntype = (node_type or "").strip().lower()
    if ntype not in ALLOWED_CANVAS_NODE_TYPES:
        return _err(
            f"Unsupported canvas node_type '{node_type}'. Allowed types: reference, image, video, note."
        )
    payload: dict[str, Any] = {
        "type": ntype,
        "x": float(x),
        "y": float(y),
        "width": float(width),
        "height": float(height),
        "data": dict(data or {}),
    }
    ok, res = await _request(
        "POST",
        f"/api/projects/{project_id}/canvas/nodes",
        json_body=payload,
        timeout=20.0,
    )
    if not ok:
        return _dump(res)
    return _dump({"ok": True, "project_id": project_id, "node": res})


@mcp.tool()
async def studio_canvas_update_node(
    project_id: str,
    node_id: str,
    x: float | None = None,
    y: float | None = None,
    width: float | None = None,
    height: float | None = None,
    data: dict[str, Any] | None = None,
) -> str:
    """Update position (x, y), dimensions (width, height), or data of a node on the Infinite Canvas."""
    payload: dict[str, Any] = {}
    if x is not None:
        payload["x"] = float(x)
    if y is not None:
        payload["y"] = float(y)
    if width is not None:
        payload["width"] = float(width)
    if height is not None:
        payload["height"] = float(height)
    if data is not None:
        payload["data"] = dict(data)
    if not payload:
        return _err("Provide at least one field to update (x, y, width, height, or data).")

    ok, res = await _request(
        "PATCH",
        f"/api/projects/{project_id}/canvas/nodes/{node_id}",
        json_body=payload,
        timeout=20.0,
    )
    if not ok:
        return _dump(res)
    return _dump({"ok": True, "project_id": project_id, "node": res})


@mcp.tool()
async def studio_canvas_delete_node(project_id: str, node_id: str) -> str:
    """Delete a node (and any connected edges) from the project's Infinite Canvas."""
    ok, res = await _request(
        "DELETE",
        f"/api/projects/{project_id}/canvas/nodes/{node_id}",
        timeout=20.0,
    )
    if not ok:
        return _dump(res)
    return _dump({"ok": True, "project_id": project_id, "node_id": node_id, "result": res})


@mcp.tool()
async def studio_canvas_connect(
    project_id: str,
    source_node_id: str,
    target_node_id: str,
    label: str = "",
) -> str:
    """Connect two nodes on the Infinite Canvas with a directed edge (source -> target)."""
    payload: dict[str, Any] = {
        "source": source_node_id.strip(),
        "target": target_node_id.strip(),
        "label": label,
    }
    ok, res = await _request(
        "POST",
        f"/api/projects/{project_id}/canvas/edges",
        json_body=payload,
        timeout=20.0,
    )
    if not ok:
        return _dump(res)
    return _dump({"ok": True, "project_id": project_id, "edge": res})


@mcp.tool()
async def studio_canvas_disconnect(project_id: str, edge_id: str) -> str:
    """Remove an edge connecting two nodes on the Infinite Canvas."""
    ok, res = await _request(
        "DELETE",
        f"/api/projects/{project_id}/canvas/edges/{edge_id}",
        timeout=20.0,
    )
    if not ok:
        return _dump(res)
    return _dump({"ok": True, "project_id": project_id, "edge_id": edge_id, "result": res})


if __name__ == "__main__":
    mcp.run()
