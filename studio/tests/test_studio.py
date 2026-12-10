from __future__ import annotations

import asyncio
import base64
import json
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from studio import gateway_client as gateway_client_mod
from studio import mcp_server as mcp_server_mod
from studio.server import create_app

# Minimal valid 1x1 PNG bytes
TINY_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)
FAKE_MP4 = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isomFAKEVIDEO"


class MockMuserouter:
    """In-memory mock of the local muserouter OpenAI-compatible gateway."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self._video_counter = 0
        self._video_polls: dict[str, int] = {}

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        method = request.method
        auth = request.headers.get("authorization", "")
        raw_body = request.content

        record: dict[str, Any] = {
            "method": method,
            "path": path,
            "authorization": auth,
            "content_type": request.headers.get("content-type", ""),
            "body_bytes": raw_body,
        }
        if "application/json" in record["content_type"] and raw_body:
            record["json"] = json.loads(raw_body.decode("utf-8"))
        self.calls.append(record)

        # GET /v1/models
        if method == "GET" and path == "/v1/models":
            return httpx.Response(
                200,
                json={
                    "object": "list",
                    "data": [
                        {"id": "muse-chat", "object": "model", "kind": "chat"},
                        {"id": "muse-image", "object": "model", "kind": "image"},
                        {"id": "muse-video", "object": "model", "kind": "video"},
                        {"id": "gpt-4o", "object": "model", "kind": "chat"},
                    ],
                },
            )

        # POST /v1/images/generations
        if method == "POST" and path == "/v1/images/generations":
            return httpx.Response(
                200,
                json={
                    "created": int(time.time()),
                    "data": [
                        {
                            "url": "/media/gen_t2i.png",
                            "revised_prompt": "revised t2i prompt",
                        }
                    ],
                },
            )

        # POST /v1/images/edits
        if method == "POST" and path == "/v1/images/edits":
            return httpx.Response(
                200,
                json={
                    "created": int(time.time()),
                    "data": [
                        {
                            "b64_json": base64.b64encode(TINY_PNG).decode("ascii"),
                            "revised_prompt": "revised i2i prompt",
                        }
                    ],
                },
            )

        # GET /media/gen_t2i.png
        if method == "GET" and path == "/media/gen_t2i.png":
            return httpx.Response(
                200,
                content=TINY_PNG,
                headers={"content-type": "image/png"},
            )

        # POST /v1/videos
        if method == "POST" and path == "/v1/videos":
            self._video_counter += 1
            vid_id = f"vid_upstream_{self._video_counter}"
            self._video_polls[vid_id] = 0
            return httpx.Response(
                200,
                json={
                    "id": vid_id,
                    "object": "video",
                    "status": "queued",
                    "progress": 0,
                },
            )

        # GET /v1/videos/{id}
        if method == "GET" and path.startswith("/v1/videos/"):
            vid_id = path.rsplit("/", 1)[-1]
            polls = self._video_polls.get(vid_id, 0) + 1
            self._video_polls[vid_id] = polls
            if polls == 1:
                return httpx.Response(
                    200,
                    json={"id": vid_id, "status": "running", "progress": 50},
                )
            return httpx.Response(
                200,
                json={
                    "id": vid_id,
                    "status": "succeeded",
                    "progress": 100,
                    "result": {
                        "url": f"/media/{vid_id}.mp4",
                        "mime": "video/mp4",
                        "width": 1280,
                        "height": 720,
                    },
                },
            )

        # GET /media/*.mp4
        if method == "GET" and path.startswith("/media/") and path.endswith(".mp4"):
            return httpx.Response(
                200,
                content=FAKE_MP4,
                headers={"content-type": "video/mp4"},
            )

        # POST /v1/chat/completions
        if method == "POST" and path == "/v1/chat/completions":
            payload = record.get("json", {})
            if payload.get("stream"):
                chunks = [
                    {"choices": [{"delta": {"content": "Hello "}}]},
                    {"choices": [{"delta": {"content": "from Muse!"}}]},
                ]
                body = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"
                return httpx.Response(
                    200,
                    content=body.encode("utf-8"),
                    headers={"content-type": "text/event-stream"},
                )
            return httpx.Response(
                200,
                json={
                    "id": "chatcmpl-test",
                    "object": "chat.completion",
                    "choices": [
                        {
                            "index": 0,
                            "message": {
                                "role": "assistant",
                                "content": "Non-stream reply from Muse",
                            },
                            "finish_reason": "stop",
                        }
                    ],
                },
            )

        return httpx.Response(404, json={"error": {"message": f"Unmocked route: {method} {path}"}})


@pytest.fixture()
def studio_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Create an isolated Muse Studio app + TestClient with mocked muserouter HTTP transport."""
    mock_router = MockMuserouter()
    transport = httpx.MockTransport(mock_router.handler)
    real_async_client = httpx.AsyncClient

    def _patched_async_client(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        kwargs.setdefault("transport", transport)
        return real_async_client(*args, **kwargs)

    monkeypatch.setattr(gateway_client_mod.httpx, "AsyncClient", _patched_async_client)

    default_projects_dir = tmp_path / "default_projects"
    settings_path = tmp_path / "studio_settings.json"
    registry_path = tmp_path / "projects_registry.json"
    settings_path.write_text(
        json.dumps(
            {
                "gateway_url": "http://127.0.0.1:18610",
                "api_key": "sk-test-secret",
                "default_projects_dir": str(default_projects_dir),
                "default_image_model": "muse-image",
                "default_video_model": "muse-video",
                "default_chat_model": "muse-chat",
            }
        ),
        encoding="utf-8",
    )

    app = create_app(
        settings_path=settings_path,
        registry_path=registry_path,
        video_poll_interval=0.02,
    )
    with TestClient(app) as client:
        yield {
            "app": app,
            "client": client,
            "mock_router": mock_router,
            "tmp_path": tmp_path,
            "default_projects_dir": default_projects_dir,
        }


# ---------------------------------------------------------------------------
# 1. Projects & Folder Store
# ---------------------------------------------------------------------------


def test_project_create_default_and_custom_dir(studio_env: dict[str, Any]) -> None:
    client: TestClient = studio_env["client"]
    default_dir: Path = studio_env["default_projects_dir"]
    tmp_path: Path = studio_env["tmp_path"]

    # Health check uses mocked /v1/models
    r_health = client.get("/api/health")
    assert r_health.status_code == 200
    health = r_health.json()
    assert health["status"] == "ok"
    assert health["gateway_reachable"] is True
    assert len(health["models"]) == 3

    # Create project in default dir
    r1 = client.post("/api/projects", json={"name": "Default Project", "description": "desc1"})
    assert r1.status_code == 201
    p1 = r1.json()
    p1_path = Path(p1["path"])
    assert p1_path.parent.resolve() == default_dir.resolve()
    assert (p1_path / "project.muse.json").is_file()
    for sub in ("refs", "images", "videos", "chats"):
        assert (p1_path / sub).is_dir()

    # Create project in custom temp folder on PC
    custom_folder = tmp_path / "custom_pc_folder" / "my_film"
    r2 = client.post(
        "/api/projects",
        json={"name": "Custom Film", "folder_path": str(custom_folder), "description": "custom"},
    )
    assert r2.status_code == 201
    p2 = r2.json()
    assert Path(p2["path"]).resolve() == custom_folder.resolve()
    assert (custom_folder / "project.muse.json").is_file()
    for sub in ("refs", "images", "videos", "chats"):
        assert (custom_folder / sub).is_dir()

    # List projects includes both
    r_list = client.get("/api/projects")
    assert r_list.status_code == 200
    ids = {p["id"] for p in r_list.json()}
    assert {p1["id"], p2["id"]}.issubset(ids)


def test_project_open_rename_delete_keep_and_remove(studio_env: dict[str, Any]) -> None:
    client: TestClient = studio_env["client"]
    tmp_path: Path = studio_env["tmp_path"]

    # Existing empty folder on PC
    existing_dir = tmp_path / "existing_folder"
    existing_dir.mkdir(parents=True)

    r_open = client.post("/api/projects/open", json={"folder_path": str(existing_dir)})
    assert r_open.status_code == 200
    proj = r_open.json()
    pid = proj["id"]
    assert (existing_dir / "project.muse.json").is_file()
    for sub in ("refs", "images", "videos", "chats"):
        assert (existing_dir / sub).is_dir()

    # Rename & update description
    r_patch = client.patch(
        f"/api/projects/{pid}",
        json={"name": "Renamed Project", "description": "Updated desc"},
    )
    assert r_patch.status_code == 200
    assert r_patch.json()["name"] == "Renamed Project"
    assert r_patch.json()["description"] == "Updated desc"

    # Delete keeping files (delete_files=false)
    r_del_keep = client.delete(f"/api/projects/{pid}", params={"delete_files": "false"})
    assert r_del_keep.status_code == 200
    assert r_del_keep.json()["deleted"] is True
    assert r_del_keep.json()["deleted_files"] is False
    assert existing_dir.is_dir()
    assert (existing_dir / "project.muse.json").is_file()
    assert client.get(f"/api/projects/{pid}").status_code == 404

    # Re-open existing folder, then delete WITH files (delete_files=true)
    r_reopen = client.post("/api/projects/open", json={"folder_path": str(existing_dir)})
    assert r_reopen.status_code == 200
    pid2 = r_reopen.json()["id"]
    assert pid2 == pid

    r_del_rm = client.delete(f"/api/projects/{pid2}", params={"delete_files": "true"})
    assert r_del_rm.status_code == 200
    assert r_del_rm.json()["deleted"] is True
    assert r_del_rm.json()["deleted_files"] is True
    assert not existing_dir.exists()


# ---------------------------------------------------------------------------
# 2. References, File Serving & Path Traversal Protection
# ---------------------------------------------------------------------------


def test_references_upload_from_path_update_serve_traversal_delete(studio_env: dict[str, Any]) -> None:
    client: TestClient = studio_env["client"]
    tmp_path: Path = studio_env["tmp_path"]

    proj = client.post("/api/projects", json={"name": "Ref Project"}).json()
    pid = proj["id"]
    p_path = Path(proj["path"])

    # Multipart upload
    r_up = client.post(
        f"/api/projects/{pid}/references",
        files={"file": ("hero.png", TINY_PNG, "image/png")},
        data={"label": "Hero", "tag": "character"},
    )
    assert r_up.status_code == 201
    ref1 = r_up.json()
    assert ref1["label"] == "Hero"
    assert ref1["tag"] == "character"
    assert (p_path / "refs" / ref1["filename"]).is_file()

    # Import from local file path
    local_img = tmp_path / "local_scene.png"
    local_img.write_bytes(TINY_PNG)
    r_fp = client.post(
        f"/api/projects/{pid}/references/from-path",
        json={"file_path": str(local_img), "label": "Scene 1", "tag": "background"},
    )
    assert r_fp.status_code == 201
    ref2 = r_fp.json()
    assert ref2["label"] == "Scene 1"
    assert ref2["tag"] == "background"
    assert (p_path / "refs" / ref2["filename"]).is_file()

    # Update label/tag
    r_upd = client.patch(
        f"/api/projects/{pid}/references/{ref1['id']}",
        json={"label": "Hero Updated", "tag": "main"},
    )
    assert r_upd.status_code == 200
    assert r_upd.json()["label"] == "Hero Updated"
    assert r_upd.json()["tag"] == "main"

    # File serving
    r_file = client.get(ref1["url"])
    assert r_file.status_code == 200
    assert r_file.content == TINY_PNG

    # Path traversal protection
    assert client.get(f"/api/projects/{pid}/files/refs/..%2Fproject.muse.json").status_code in (400, 404)
    assert client.get(f"/api/projects/{pid}/files/refs/..%5Cproject.muse.json").status_code in (400, 404)
    assert client.get(f"/api/projects/{pid}/files/chats/secret.json").status_code == 400

    # Delete reference
    r_del = client.delete(f"/api/projects/{pid}/references/{ref1['id']}")
    assert r_del.status_code == 200
    assert not (p_path / "refs" / ref1["filename"]).exists()
    remaining_ids = [r["id"] for r in client.get(f"/api/projects/{pid}/references").json()]
    assert ref1["id"] not in remaining_ids
    assert ref2["id"] in remaining_ids


# ---------------------------------------------------------------------------
# 3. Image Studio (T2I, Reference I2I, Promote to Reference)
# ---------------------------------------------------------------------------


def test_image_generation_t2i_i2i_and_promote(studio_env: dict[str, Any]) -> None:
    client: TestClient = studio_env["client"]
    mock_router: MockMuserouter = studio_env["mock_router"]

    proj = client.post("/api/projects", json={"name": "Image Project"}).json()
    pid = proj["id"]
    p_path = Path(proj["path"])

    # Text-to-image -> /v1/images/generations
    r_t2i = client.post(
        f"/api/projects/{pid}/images/generate",
        json={"prompt": "A neon cyberpunk cat", "size": "16:9", "model": "muse-image"},
    )
    assert r_t2i.status_code == 200
    img1 = r_t2i.json()
    assert (p_path / "images" / img1["filename"]).is_file()
    assert any(c["path"] == "/v1/images/generations" for c in mock_router.calls)

    # Verify metadata persisted in project.muse.json
    meta = json.loads((p_path / "project.muse.json").read_text(encoding="utf-8"))
    assert any(i["id"] == img1["id"] for i in meta["images"])

    # Promote generated image to reference -> copies to refs/
    r_prom = client.post(
        f"/api/projects/{pid}/images/{img1['id']}/promote-ref",
        json={"label": "Cyber Cat Ref", "tag": "character"},
    )
    assert r_prom.status_code == 201
    promoted_ref = r_prom.json()
    assert (p_path / "refs" / promoted_ref["filename"]).is_file()

    # Reference image-to-image -> /v1/images/edits with reference file(s)
    r_i2i = client.post(
        f"/api/projects/{pid}/images/generate",
        json={
            "prompt": "Same cat wearing sunglasses",
            "size": "16:9",
            "reference_ids": [promoted_ref["id"]],
        },
    )
    assert r_i2i.status_code == 200
    img2 = r_i2i.json()
    assert (p_path / "images" / img2["filename"]).is_file()
    assert img2["reference_ids"] == [promoted_ref["id"]]

    edits_calls = [c for c in mock_router.calls if c["path"] == "/v1/images/edits"]
    assert len(edits_calls) == 1
    assert "multipart/form-data" in edits_calls[0]["content_type"]
    assert b'name="image[]"' in edits_calls[0]["body_bytes"]
    assert TINY_PNG in edits_calls[0]["body_bytes"]


# ---------------------------------------------------------------------------
# 4. Video Studio (T2V, I2V with reference_id & image_id, Background Polling)
# ---------------------------------------------------------------------------


def _wait_video_job(client: TestClient, pid: str, job_id: str, timeout: float = 5.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        r = client.get(f"/api/projects/{pid}/videos/jobs/{job_id}")
        assert r.status_code == 200
        job = r.json()
        if job["status"] in ("succeeded", "failed", "cancelled", "interrupted"):
            return job
        time.sleep(0.03)
    raise AssertionError(f"Video job {job_id} did not finish within {timeout}s")


def test_video_generation_t2v_and_i2v_polling(studio_env: dict[str, Any]) -> None:
    client: TestClient = studio_env["client"]
    mock_router: MockMuserouter = studio_env["mock_router"]

    proj = client.post("/api/projects", json={"name": "Video Project"}).json()
    pid = proj["id"]
    p_path = Path(proj["path"])

    # Upload a reference image and generate an image for I2V tests
    ref = client.post(
        f"/api/projects/{pid}/references",
        files={"file": ("frame.png", TINY_PNG, "image/png")},
        data={"label": "Start Frame"},
    ).json()
    gen_img = client.post(
        f"/api/projects/{pid}/images/generate",
        json={"prompt": "Key visual"},
    ).json()

    # 1) Text-to-video
    r_t2v = client.post(
        f"/api/projects/{pid}/videos/generate",
        json={"prompt": "Ocean waves at sunset", "duration": 5, "size": "16:9"},
    )
    assert r_t2v.status_code == 202
    job1 = _wait_video_job(client, pid, r_t2v.json()["id"])
    assert job1["status"] == "succeeded"
    assert job1["video"] is not None
    v1_file = p_path / "videos" / job1["video"]["filename"]
    assert v1_file.is_file()
    assert v1_file.suffix == ".mp4"
    assert v1_file.read_bytes() == FAKE_MP4

    # 2) Image-to-video via reference_id
    r_i2v_ref = client.post(
        f"/api/projects/{pid}/videos/generate",
        json={"prompt": "Animate reference", "duration": 5, "reference_id": ref["id"]},
    )
    assert r_i2v_ref.status_code == 202
    job2 = _wait_video_job(client, pid, r_i2v_ref.json()["id"])
    assert job2["status"] == "succeeded"
    assert (p_path / "videos" / job2["video"]["filename"]).is_file()

    # 3) Image-to-video via image_id
    r_i2v_img = client.post(
        f"/api/projects/{pid}/videos/generate",
        json={"prompt": "Animate generated image", "duration": 5, "image_id": gen_img["id"]},
    )
    assert r_i2v_img.status_code == 202
    job3 = _wait_video_job(client, pid, r_i2v_img.json()["id"])
    assert job3["status"] == "succeeded"
    assert (p_path / "videos" / job3["video"]["filename"]).is_file()

    # Verify /v1/videos payloads
    video_posts = [c for c in mock_router.calls if c["method"] == "POST" and c["path"] == "/v1/videos"]
    assert len(video_posts) == 3
    assert "image" not in video_posts[0]["json"]
    assert video_posts[1]["json"]["image"].startswith("data:image/png;base64,")
    assert video_posts[2]["json"]["image"].startswith("data:image/png;base64,")


# ---------------------------------------------------------------------------
# 5. Chat Studio (Non-streaming & Streaming SSE + Multimodal + Persistence)
# ---------------------------------------------------------------------------


def test_chat_non_streaming_and_streaming_with_reference(studio_env: dict[str, Any]) -> None:
    client: TestClient = studio_env["client"]
    mock_router: MockMuserouter = studio_env["mock_router"]

    proj = client.post("/api/projects", json={"name": "Chat Project"}).json()
    pid = proj["id"]
    p_path = Path(proj["path"])

    ref = client.post(
        f"/api/projects/{pid}/references",
        files={"file": ("mood.png", TINY_PNG, "image/png")},
        data={"label": "Moodboard"},
    ).json()

    # Create chat session
    r_chat = client.post(
        f"/api/projects/{pid}/chats",
        json={"title": "Director Chat", "system_prompt": "Be concise."},
    )
    assert r_chat.status_code == 201
    cid = r_chat.json()["id"]
    chat_file = p_path / "chats" / f"{cid}.json"
    assert chat_file.is_file()

    # Non-streaming chat with attached reference image
    r_msg1 = client.post(
        f"/api/projects/{pid}/chats/{cid}/messages",
        json={
            "content": "Describe this moodboard",
            "reference_ids": [ref["id"]],
            "stream": False,
        },
    )
    assert r_msg1.status_code == 200
    body1 = r_msg1.json()
    assert body1["assistant_message"]["content"] == "Non-stream reply from Muse"
    assert len(body1["user_message"]["attachments"]) == 1

    # Streaming SSE chat with attached reference image
    deltas: list[str] = []
    done_event: dict[str, Any] | None = None
    with client.stream(
        "POST",
        f"/api/projects/{pid}/chats/{cid}/messages",
        json={
            "content": "Suggest a shot list",
            "reference_ids": [ref["id"]],
            "stream": True,
        },
    ) as resp:
        assert resp.status_code == 200
        assert "text/event-stream" in resp.headers.get("content-type", "")
        for line in resp.iter_lines():
            if not line.startswith("data:"):
                continue
            payload = json.loads(line[5:].strip())
            if "delta" in payload:
                deltas.append(payload["delta"])
            if payload.get("done"):
                done_event = payload

    assert "".join(deltas) == "Hello from Muse!"
    assert done_event is not None
    assert done_event["message"]["content"] == "Hello from Muse!"

    # Verify multimodal payloads sent to /v1/chat/completions
    chat_calls = [c for c in mock_router.calls if c["path"] == "/v1/chat/completions"]
    assert len(chat_calls) == 2
    for call in chat_calls:
        last_user = call["json"]["messages"][-1]
        assert last_user["role"] == "user"
        assert isinstance(last_user["content"], list)
        types = [part["type"] for part in last_user["content"]]
        assert "text" in types and "image_url" in types
        img_part = next(p for p in last_user["content"] if p["type"] == "image_url")
        assert img_part["image_url"]["url"].startswith("data:image/png;base64,")

    # Verify persistence in chats/{id}.json
    persisted = json.loads(chat_file.read_text(encoding="utf-8"))
    assert len(persisted["messages"]) == 4
    assert persisted["messages"][-1]["content"] == "Hello from Muse!"


# ---------------------------------------------------------------------------
# 6. SSE Event Bus
# ---------------------------------------------------------------------------


def test_sse_event_bus_emits_on_mutations(studio_env: dict[str, Any]) -> None:
    app = studio_env["app"]
    client: TestClient = studio_env["client"]
    event_bus = app.state.event_bus

    # Subscribe directly to the EventBus queue to capture all emitted events deterministically
    recorded: list[dict[str, Any]] = []
    orig_publish = event_bus.publish

    async def _spy_publish(event_type: str, data: dict[str, Any] | None = None) -> None:
        recorded.append({"type": event_type, **(data or {})})
        await orig_publish(event_type, data)

    event_bus.publish = _spy_publish
    try:
        proj = client.post("/api/projects", json={"name": "SSE Project"}).json()
        pid = proj["id"]
        ref = client.post(
            f"/api/projects/{pid}/references",
            files={"file": ("r.png", TINY_PNG, "image/png")},
        ).json()
        client.patch(f"/api/projects/{pid}/references/{ref['id']}", json={"label": "L1"})
        client.post(f"/api/projects/{pid}/images/generate", json={"prompt": "SSE img"})
        chat = client.post(f"/api/projects/{pid}/chats", json={"title": "C1"}).json()
        client.post(
            f"/api/projects/{pid}/chats/{chat['id']}/messages",
            json={"content": "hi", "stream": False},
        )
        client.delete(f"/api/projects/{pid}/references/{ref['id']}")
    finally:
        event_bus.publish = orig_publish

    event_types = [e["type"] for e in recorded]
    for expected in (
        "project_created",
        "ref_added",
        "ref_updated",
        "image_created",
        "chat_updated",
        "ref_deleted",
    ):
        assert expected in event_types, f"Missing SSE event '{expected}' in {event_types}"


# ---------------------------------------------------------------------------
# 7. MCP Server Verification
# ---------------------------------------------------------------------------

EXPECTED_MCP_TOOLS = {
    "studio_status",
    "studio_list_projects",
    "studio_create_project",
    "studio_open_project_folder",
    "studio_get_project",
    "studio_delete_project",
    "studio_list_references",
    "studio_add_reference",
    "studio_delete_reference",
    "studio_generate_image",
    "studio_list_images",
    "studio_promote_image_to_reference",
    "studio_generate_video",
    "studio_get_video_status",
    "studio_list_videos",
    "studio_list_chats",
    "studio_create_chat",
    "studio_chat",
    "studio_get_chat_history",
    "studio_batch_generate",
    "studio_canvas_get",
    "studio_canvas_add_node",
    "studio_canvas_update_node",
    "studio_canvas_delete_node",
    "studio_canvas_connect",
    "studio_canvas_disconnect",
}


def test_mcp_tools_registered_and_callable(studio_env: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    app = studio_env["app"]
    tmp_path: Path = studio_env["tmp_path"]

    # Check all expected tools are registered on the MCPServer instance
    async def _run_mcp_checks() -> None:
        tools = await mcp_server_mod.mcp.list_tools()
        registered_names = {t.name for t in tools}
        missing = EXPECTED_MCP_TOOLS - registered_names
        assert not missing, f"Missing MCP tools: {missing}"

        # Point MCP server to in-process ASGI app with fast polling
        monkeypatch.setattr(mcp_server_mod, "_HTTP_TRANSPORT", httpx.ASGITransport(app=app))
        monkeypatch.setattr(mcp_server_mod, "STUDIO_URL", "http://teststudio")
        monkeypatch.setattr(mcp_server_mod, "_VIDEO_POLL_INITIAL_INTERVAL", 0.02)
        monkeypatch.setattr(mcp_server_mod, "_VIDEO_POLL_STEADY_INTERVAL", 0.02)
        monkeypatch.delenv("MUSE_STUDIO_URL", raising=False)

        # 1. studio_status
        status = json.loads(await mcp_server_mod.studio_status())
        assert status["ok"] is True
        assert status["gateway_reachable"] is True

        # 2. studio_create_project
        created = json.loads(await mcp_server_mod.studio_create_project("MCP Project", description="via mcp"))
        assert created["ok"] is True
        pid = created["project"]["id"]

        # 3. studio_add_reference
        local_ref = tmp_path / "mcp_ref.png"
        local_ref.write_bytes(TINY_PNG)
        added_ref = json.loads(
            await mcp_server_mod.studio_add_reference(pid, str(local_ref), label="MCP Ref", tag="hero")
        )
        assert added_ref["ok"] is True
        ref_id = added_ref["reference"]["id"]
        assert Path(added_ref["reference"]["local_path"]).is_file()

        # 4. studio_generate_image
        gen_img = json.loads(
            await mcp_server_mod.studio_generate_image(pid, "MCP cyber city", reference_ids=[ref_id])
        )
        assert gen_img["ok"] is True
        assert Path(gen_img["image"]["local_path"]).is_file()

        # 5. studio_generate_video (wait=True)
        gen_vid = json.loads(
            await mcp_server_mod.studio_generate_video(
                pid, "MCP flying car", duration=5, reference_id=ref_id, wait=True, timeout_seconds=10
            )
        )
        assert gen_vid["ok"] is True
        assert gen_vid["status"] == "succeeded"
        assert Path(gen_vid["local_path"]).is_file()

        # 6. studio_chat
        chat_res = json.loads(
            await mcp_server_mod.studio_chat(pid, "Hello MCP", reference_ids=[ref_id])
        )
        assert chat_res["ok"] is True
        assert chat_res["reply"] == "Non-stream reply from Muse"
        hist = json.loads(await mcp_server_mod.studio_get_chat_history(pid, chat_res["chat_id"]))
        assert hist["ok"] is True
        assert len(hist["chat"]["messages"]) == 2

        # 7. studio_batch_generate (1 image + 1 video)
        batch = json.loads(
            await mcp_server_mod.studio_batch_generate(
                pid,
                [
                    {"type": "image", "prompt": "Scene 1"},
                    {"type": "video", "prompt": "Scene 2 motion", "reference_id": ref_id, "wait": True},
                ],
            )
        )
        assert batch["ok"] is True
        assert batch["total"] == 2
        assert batch["succeeded"] == 2
        assert batch["failed"] == 0

        # 8. Canvas MCP tools (all 6)
        c_get = json.loads(await mcp_server_mod.studio_canvas_get(pid))
        assert c_get["ok"] is True
        assert len(c_get["canvas"]["nodes"]) >= 1

        n1 = json.loads(
            await mcp_server_mod.studio_canvas_add_node(
                pid, "note", x=100.0, y=150.0, data={"title": "Scene Note", "text": "Opening shot"}
            )
        )
        assert n1["ok"] is True
        n1_id = n1["node"]["id"]

        n2 = json.loads(
            await mcp_server_mod.studio_canvas_add_node(
                pid, "note", x=450.0, y=150.0, data={"title": "Beat 2", "text": "Cut to hero"}
            )
        )
        assert n2["ok"] is True
        n2_id = n2["node"]["id"]

        n1_upd = json.loads(
            await mcp_server_mod.studio_canvas_update_node(pid, n1_id, x=120.0, y=180.0)
        )
        assert n1_upd["ok"] is True
        assert n1_upd["node"]["x"] == 120.0

        edge = json.loads(
            await mcp_server_mod.studio_canvas_connect(pid, n1_id, n2_id, label="next")
        )
        assert edge["ok"] is True
        edge_id = edge["edge"]["id"]

        disconn = json.loads(await mcp_server_mod.studio_canvas_disconnect(pid, edge_id))
        assert disconn["ok"] is True

        del_n = json.loads(await mcp_server_mod.studio_canvas_delete_node(pid, n2_id))
        assert del_n["ok"] is True

        # 9. Strict Muse-only MCP validation (rejected before calling backend)
        bad_img_model = json.loads(
            await mcp_server_mod.studio_generate_image(pid, "test", model="dall-e-3")
        )
        assert bad_img_model["ok"] is False

        bad_img_size = json.loads(
            await mcp_server_mod.studio_generate_image(pid, "test", size="4:3")
        )
        assert bad_img_size["ok"] is False

        bad_vid_model = json.loads(
            await mcp_server_mod.studio_generate_video(pid, "test", model="sora-2", wait=False)
        )
        assert bad_vid_model["ok"] is False

        bad_vid_dur = json.loads(
            await mcp_server_mod.studio_generate_video(pid, "test", duration=15, wait=False)
        )
        assert bad_vid_dur["ok"] is False

        bad_chat_model = json.loads(
            await mcp_server_mod.studio_chat(pid, "hi", model="gpt-4o")
        )
        assert bad_chat_model["ok"] is False

    asyncio.run(_run_mcp_checks())


# ---------------------------------------------------------------------------
# 8. v2: Strict Muse-Only Constraints, Infinite Canvas CRUD & MCP Config
# ---------------------------------------------------------------------------


def test_strict_muse_only_constraints(studio_env: dict[str, Any]) -> None:
    client: TestClient = studio_env["client"]
    mock_router: MockMuserouter = studio_env["mock_router"]

    # /api/health filters out non-Muse models (MockMuserouter returns gpt-4o too)
    health = client.get("/api/health").json()
    model_ids = {m["id"] for m in health["models"]}
    assert model_ids == {"muse-chat", "muse-image", "muse-video"}
    assert "gpt-4o" not in model_ids

    # Settings rejects non-Muse models
    assert client.put("/api/settings", json={"default_image_model": "dall-e-3"}).status_code == 400
    assert client.put("/api/settings", json={"default_video_model": "sora-2"}).status_code == 400
    assert client.put("/api/settings", json={"default_chat_model": "gpt-4o"}).status_code == 400

    proj = client.post("/api/projects", json={"name": "Strict Muse Project"}).json()
    pid = proj["id"]

    # Non-Muse model rejected with 400 on image, video, chat
    assert client.post(
        f"/api/projects/{pid}/images/generate",
        json={"prompt": "test", "model": "dall-e-3", "size": "16:9"},
    ).status_code == 400
    assert client.post(
        f"/api/projects/{pid}/videos/generate",
        json={"prompt": "test", "model": "sora-2", "duration": 5, "size": "16:9"},
    ).status_code == 400
    assert client.post(
        f"/api/projects/{pid}/chats",
        json={"title": "Bad Chat", "model": "gpt-4o"},
    ).status_code == 400
    good_chat = client.post(f"/api/projects/{pid}/chats", json={"title": "Muse Chat"}).json()
    assert client.post(
        f"/api/projects/{pid}/chats/{good_chat['id']}/messages",
        json={"content": "hi", "model": "gpt-4o", "stream": False},
    ).status_code == 400

    # Strict Image sizes/resolutions: all 6 valid inputs succeed and return normalized size + resolution
    expected_pairs = [
        ("9:16", "9:16", "1152x2016"),
        ("1152x2016", "9:16", "1152x2016"),
        ("16:9", "16:9", "1536x864"),
        ("1536x864", "16:9", "1536x864"),
        ("1:1", "1:1", "1024x1024"),
        ("1024x1024", "1:1", "1024x1024"),
    ]
    for raw_size, exp_ratio, exp_res in expected_pairs:
        r = client.post(
            f"/api/projects/{pid}/images/generate",
            json={"prompt": f"size {raw_size}", "size": raw_size},
        )
        assert r.status_code == 200, f"Expected 200 for size={raw_size}, got {r.status_code}: {r.text}"
        body = r.json()
        assert body["size"] == exp_ratio
        assert body["resolution"] == exp_res
        # Verify upstream received normalized ratio
        last_gen = [c for c in mock_router.calls if c["path"] == "/v1/images/generations"][-1]
        assert last_gen["json"]["size"] == exp_ratio

    # Invalid image sizes rejected with 400
    for bad_size in ("4:3", "512x512", "1920x1080", "21:9"):
        r = client.post(
            f"/api/projects/{pid}/images/generate",
            json={"prompt": "bad size", "size": bad_size},
        )
        assert r.status_code == 400, f"Expected 400 for invalid image size {bad_size}"

    # Strict Video duration (1..10) & size (16:9, 9:16, 1:1)
    for bad_dur in (0, -1, 11, 15, 60):
        r = client.post(
            f"/api/projects/{pid}/videos/generate",
            json={"prompt": "bad dur", "duration": bad_dur, "size": "16:9"},
        )
        assert r.status_code == 400, f"Expected 400 for duration={bad_dur}"

    assert client.post(
        f"/api/projects/{pid}/videos/generate",
        json={"prompt": "bad size", "duration": 5, "size": "4:3"},
    ).status_code == 400

    # Valid boundary durations 1 and 10 succeed
    for ok_dur in (1, 10):
        r = client.post(
            f"/api/projects/{pid}/videos/generate",
            json={"prompt": f"dur {ok_dur}", "duration": ok_dur, "size": "9:16"},
        )
        assert r.status_code == 202
        job = _wait_video_job(client, pid, r.json()["id"])
        assert job["status"] == "succeeded"


def test_infinite_canvas_crud_autosync_and_sse(studio_env: dict[str, Any]) -> None:
    app = studio_env["app"]
    client: TestClient = studio_env["client"]
    event_bus = app.state.event_bus

    recorded: list[str] = []
    orig_publish = event_bus.publish

    async def _spy_publish(event_type: str, data: dict[str, Any] | None = None) -> None:
        recorded.append(event_type)
        await orig_publish(event_type, data)

    event_bus.publish = _spy_publish
    try:
        proj = client.post("/api/projects", json={"name": "Canvas Project"}).json()
        pid = proj["id"]
        p_path = Path(proj["path"])

        # Auto-sync: add reference -> generate image with ref -> generate video with ref
        ref = client.post(
            f"/api/projects/{pid}/references",
            files={"file": ("char.png", TINY_PNG, "image/png")},
            data={"label": "Hero", "tag": "character"},
        ).json()
        img = client.post(
            f"/api/projects/{pid}/images/generate",
            json={"prompt": "Hero in rain", "size": "16:9", "reference_ids": [ref["id"]]},
        ).json()
        vid_job = client.post(
            f"/api/projects/{pid}/videos/generate",
            json={"prompt": "Hero walking", "duration": 5, "reference_id": ref["id"]},
        ).json()
        _wait_video_job(client, pid, vid_job["id"])

        # GET /canvas verifies auto-synced nodes & edges + canvas.json on disk
        r_canvas = client.get(f"/api/projects/{pid}/canvas")
        assert r_canvas.status_code == 200
        canvas = r_canvas.json()
        assert (p_path / "canvas.json").is_file()

        node_ids = {n["id"] for n in canvas["nodes"]}
        assert f"node_ref_{ref['id']}" in node_ids
        assert f"node_img_{img['id']}" in node_ids
        assert f"node_vid_{vid_job['id']}" in node_ids

        edge_pairs = {(e["source"], e["target"]) for e in canvas["edges"]}
        assert (f"node_ref_{ref['id']}", f"node_img_{img['id']}") in edge_pairs
        assert (f"node_ref_{ref['id']}", f"node_vid_{vid_job['id']}") in edge_pairs

        # POST /canvas/nodes -> add note node
        r_add = client.post(
            f"/api/projects/{pid}/canvas/nodes",
            json={"type": "note", "x": 50, "y": 80, "data": {"title": "Prompt Note", "text": "Noir lighting"}},
        )
        assert r_add.status_code == 201
        note_node = r_add.json()
        nid = note_node["id"]

        # PATCH /canvas/nodes/{node_id}
        r_patch = client.patch(
            f"/api/projects/{pid}/canvas/nodes/{nid}",
            json={"x": 220, "y": 330, "data": {"title": "Updated Note"}},
        )
        assert r_patch.status_code == 200
        assert r_patch.json()["x"] == 220
        assert r_patch.json()["data"]["title"] == "Updated Note"

        # POST /canvas/edges
        r_edge = client.post(
            f"/api/projects/{pid}/canvas/edges",
            json={"source": nid, "target": f"node_img_{img['id']}", "label": "prompt"},
        )
        assert r_edge.status_code == 201
        edge = r_edge.json()

        # DELETE /canvas/edges/{edge_id}
        assert client.delete(f"/api/projects/{pid}/canvas/edges/{edge['id']}").status_code == 200

        # Re-add edge and verify DELETE /canvas/nodes/{nid} removes connected edge too
        r_edge2 = client.post(
            f"/api/projects/{pid}/canvas/edges",
            json={"source": nid, "target": f"node_img_{img['id']}", "label": "prompt"},
        ).json()
        assert client.delete(f"/api/projects/{pid}/canvas/nodes/{nid}").status_code == 200
        after_del = client.get(f"/api/projects/{pid}/canvas").json()
        assert nid not in {n["id"] for n in after_del["nodes"]}
        assert r_edge2["id"] not in {e["id"] for e in after_del["edges"]}

        # PUT /canvas saves viewport + full state to canvas.json
        after_del["viewport"] = {"x": -120.0, "y": 45.0, "zoom": 1.25}
        r_put = client.put(
            f"/api/projects/{pid}/canvas",
            json={
                "nodes": after_del["nodes"],
                "edges": after_del["edges"],
                "viewport": after_del["viewport"],
            },
        )
        assert r_put.status_code == 200
        persisted = json.loads((p_path / "canvas.json").read_text(encoding="utf-8"))
        assert persisted["viewport"]["zoom"] == 1.25

        # SSE canvas_updated emitted
        assert "canvas_updated" in recorded
    finally:
        event_bus.publish = orig_publish


def test_mcp_config_helper_endpoint(studio_env: dict[str, Any]) -> None:
    client: TestClient = studio_env["client"]
    r = client.get("/api/mcp-config")
    assert r.status_code == 200
    data = r.json()
    assert "command" in data and data["command"]
    assert "args" in data and any("mcp_server.py" in str(a) for a in data["args"])
    assert "env" in data and "MUSE_STUDIO_URL" in data["env"]
    raw_snippet = data["mcp_servers_json"]
    parsed_snippet = json.loads(raw_snippet) if isinstance(raw_snippet, str) else raw_snippet
    assert isinstance(parsed_snippet, dict)
    assert "mcpServers" in parsed_snippet
    assert "muse-studio" in parsed_snippet["mcpServers"]


# ---------------------------------------------------------------------------
# 8. Frontend Static Assets & Frontend-Backend API Contract
# ---------------------------------------------------------------------------


def _normalize_js_api_path(raw_path: str) -> str:
    # Strip query string
    path = raw_path.split("?", 1)[0]
    # Replace JS template expressions ${...} with placeholder segment {param}
    return re.sub(r"\$\{[^}]+\}", "{param}", path)


def _route_matches(js_path: str, fastapi_path: str) -> bool:
    js_parts = [p for p in js_path.strip("/").split("/") if p]
    fa_parts = [p for p in fastapi_path.strip("/").split("/") if p]
    if len(js_parts) != len(fa_parts):
        return False
    for jp, fp in zip(js_parts, fa_parts):
        if fp.startswith("{") and fp.endswith("}"):
            continue
        if jp != fp:
            return False
    return True


def test_static_assets_and_frontend_contract(studio_env: dict[str, Any]) -> None:
    app = studio_env["app"]
    client: TestClient = studio_env["client"]

    # 1. Static asset HTTP 200 checks
    r_index = client.get("/")
    assert r_index.status_code == 200
    assert "text/html" in r_index.headers.get("content-type", "")

    r_css = client.get("/static/styles.css")
    assert r_css.status_code == 200
    assert "text/css" in r_css.headers.get("content-type", "")

    r_js = client.get("/static/app.js")
    assert r_js.status_code == 200
    assert "javascript" in r_js.headers.get("content-type", "")

    # 2. JS syntax check via node --check (if node is installed)
    app_js_path = Path(__file__).resolve().parents[1] / "static" / "app.js"
    if shutil.which("node"):
        proc = subprocess.run(
            ["node", "--check", str(app_js_path)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, f"node --check failed:\n{proc.stderr}"

    # 3. Verify every /api/... call in app.js matches an actual FastAPI route & HTTP method
    js_source = app_js_path.read_text(encoding="utf-8")
    api_routes: list[tuple[set[str], str]] = [
        (set(route.methods or {"GET"}), route.path)
        for route in app.routes
        if isinstance(route, APIRoute) and route.path.startswith("/api/")
    ]

    # Match apiFetch(url, opts?), fetch(url, opts?), and new EventSource(url)
    call_pattern = re.compile(
        r"""(?:apiFetch|fetch|new\s+EventSource)\(\s*([`"'])(/api/[^`"']*)\1(?:\s*,\s*(\{[\s\S]*?\}))?""",
        re.MULTILINE,
    )
    matches = list(call_pattern.finditer(js_source))
    assert len(matches) >= 15, f"Expected >= 15 API calls in app.js, found {len(matches)}"

    for m in matches:
        raw_url = m.group(2)
        opts_block = m.group(3) or ""
        method_match = re.search(r"""method\s*:\s*['"]([A-Z]+)['"]""", opts_block)
        method = method_match.group(1) if method_match else "GET"
        norm_path = _normalize_js_api_path(raw_url)

        matched = any(
            method in methods and _route_matches(norm_path, route_path)
            for methods, route_path in api_routes
        )
        assert matched, f"Frontend call {method} {raw_url} (normalized: {norm_path}) has no matching backend route!"
