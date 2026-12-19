"""Section 6 acceptance tests: video intake reliability, idempotency, and sample video reuse.

Uses synthetic valid media generated locally with bundled ffmpeg and MockDriver.
Zero external network calls, zero live Muse sessions, zero production restarts.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import re
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from muse2api.api import middleware
from muse2api.app import create_app
from muse2api.config import Settings
from muse2api.core import media_refs
from muse2api.core.models import VIDEO_V2
from muse2api.drivers.base import MediaResult, VideoRequest
from muse2api.drivers.mock import MockDriver, _mock_dispatch, _solid_png
from muse2api.errors import AccountUnavailable
from muse2api.services import uploads as upload_storage
from muse2api.services.tasks import TaskManager, TaskStatus, note_media_phase

REPO_ROOT = Path(__file__).resolve().parent.parent
FFMPEG_BIN = REPO_ROOT / "bin" / "ffmpeg.exe"


def _make_synthetic_mp4(target_bytes: int, duration_sec: int = 2, *, freq: int = 440) -> bytes:
    """Generate a valid H.264+AAC MP4 close to target_bytes using bundled ffmpeg."""
    ffmpeg = str(FFMPEG_BIN) if FFMPEG_BIN.exists() else "ffmpeg"
    audio_kbps = 64
    total_kbps = max(120, int((target_bytes * 8) / (duration_sec * 1000)))
    video_kbps = max(64, total_kbps - audio_kbps)
    if target_bytes >= 6 * 1024 * 1024:
        size, fps, vf = "1280x720", 30, "noise=alls=40:allf=t+u"
    elif target_bytes >= 1 * 1024 * 1024:
        size, fps, vf = "720x1280", 24, "noise=alls=35:allf=t+u"
    else:
        size, fps, vf = "360x640", 24, "noise=alls=15:allf=t"
    with tempfile.TemporaryDirectory(prefix="muserouter-test-mp4-") as tmp:
        out = Path(tmp) / "synth.mp4"
        cmd = [
            ffmpeg, "-hide_banner", "-v", "error", "-y",
            "-f", "lavfi", "-i", f"testsrc2=size={size}:rate={fps}",
            "-f", "lavfi", "-i", f"sine=frequency={freq}:sample_rate=44100",
            "-t", str(duration_sec),
            "-vf", vf,
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            "-b:v", f"{video_kbps}k",
            "-minrate", f"{int(video_kbps * 0.85)}k",
            "-maxrate", f"{int(video_kbps * 1.15)}k",
            "-bufsize", f"{video_kbps}k",
            "-c:a", "aac", "-b:a", f"{audio_kbps}k",
            "-movflags", "+faststart",
            str(out),
        ]
        subprocess.run(
            cmd,
            check=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return out.read_bytes()


def _b64_uri(data: bytes, mime: str) -> str:
    return f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}"


def _preflight_digest(payload: dict[str, Any]) -> str:
    """Stable SHA-256 digest of JSON request body, matching MuseViral's preflight_digest check."""
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _wait_task(client: TestClient, auth: dict[str, str], task_id: str, timeout: float = 10.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        view = client.get(f"/v1/videos/{task_id}", headers=auth).json()
        if view["status"] not in ("queued", "running"):
            return view
        time.sleep(0.02)
    pytest.fail(f"Video task {task_id} did not finish within {timeout}s")


def _issue_tenant_key(client: TestClient, admin: dict[str, str], name: str) -> dict[str, str]:
    resp = client.post("/admin/keys", json={"name": name}, headers=admin)
    assert resp.status_code == 200, resp.text
    return {"Authorization": "Bearer " + resp.json()["api_key"]}


class RecordingMockDriver(MockDriver):
    """MockDriver that records every upstream video dispatch and supports controllable delays."""

    def __init__(self, *, delay: float = 0.0, output_mp4: bytes | None = None) -> None:
        super().__init__(delay=delay)
        self.dispatches: list[dict[str, Any]] = []
        self._lock = threading.Lock()
        self._output_mp4 = output_mp4
        self.hold_event: asyncio.Event | None = None
        self.entered_event: threading.Event | None = None
        self.simulated_wait: float = 0.0

    async def generate_video(self, account: Any, req: VideoRequest) -> MediaResult:
        with self._lock:
            self.dispatches.append({
                "model": req.model,
                "prompt": req.prompt,
                "refs": [
                    {"kind": r.kind, "role": r.role, "sha256": r.sha256, "size": len(r.data)}
                    for r in req.references
                ],
            })
        if self.entered_event is not None:
            self.entered_event.set()
        if self.hold_event is not None:
            if self.simulated_wait > 0:
                try:
                    await asyncio.wait_for(self.hold_event.wait(), timeout=self.simulated_wait)
                except asyncio.TimeoutError:
                    pass
            else:
                await self.hold_event.wait()
        if req.model == VIDEO_V2:
            _mock_dispatch(req)
        if self._output_mp4 is not None:
            return MediaResult(
                data=self._output_mp4,
                mime="video/mp4",
                kind="video",
                width=360,
                height=640,
                actual_model=req.model if req.model == VIDEO_V2 else None,
            )
        return await super().generate_video(account, req)


@pytest.fixture(scope="module")
def media_samples() -> dict[str, bytes]:
    """Generate synthetic valid MP4s once per module for fast deterministic tests."""
    return {
        "small": _make_synthetic_mp4(337 * 1024, duration_sec=2, freq=440),
        "small_v2": _make_synthetic_mp4(337 * 1024, duration_sec=2, freq=880),
        "out_5s": _make_synthetic_mp4(120 * 1024, duration_sec=5, freq=440),
        "1_2m": _make_synthetic_mp4(int(1.2 * 1024 * 1024), duration_sec=2, freq=520),
        "1_6m": _make_synthetic_mp4(int(1.6 * 1024 * 1024), duration_sec=2, freq=600),
        "8m": _make_synthetic_mp4(8 * 1024 * 1024, duration_sec=3, freq=660),
        "12m": _make_synthetic_mp4(12 * 1024 * 1024, duration_sec=4, freq=740),
        "png": _solid_png(32, 32, (64, 128, 220)),
    }


def _make_settings(tmp_path: Path, *, sample_reuse: bool = False) -> Settings:
    return Settings(
        _env_file=None,  # type: ignore[call-arg]
        data_dir=tmp_path / "data",
        api_key="test-key",
        admin_key="admin-key",
        driver="mock",
        sample_video_reuse_enabled=sample_reuse,
    )


# ---------------------------------------------------------------------------
# 1. Sizes matrix (no file, 337 KiB, 1.2 MiB, 1.6 MiB, 8 MiB, 12 MiB)
#    and near-limit / over-limit / invalid contract rejections
# ---------------------------------------------------------------------------


def test_size_matrix_and_raw_vs_http_bytes(tmp_path, auth, media_samples):
    settings = _make_settings(tmp_path, sample_reuse=False)
    driver = RecordingMockDriver(output_mp4=media_samples["out_5s"])
    png = media_samples["png"]
    png_uri = _b64_uri(png, "image/png")

    cases = [
        ("no_file", None),
        ("337kib", media_samples["small"]),
        ("1_2mib", media_samples["1_2m"]),
        ("1_6mib", media_samples["1_6m"]),
        ("8mib", media_samples["8m"]),
        ("12mib", media_samples["12m"]),
    ]

    with TestClient(create_app(settings, driver)) as client:
        for label, video_bytes in cases:
            payload: dict[str, Any] = {
                "model": VIDEO_V2,
                "prompt": f"Dance video test {label} 5s",
                "duration": 5,
                "reference_images": [{"source": png_uri}],
            }
            raw_bytes = len(png)
            if video_bytes is not None:
                payload["reference_videos"] = [{"source": _b64_uri(video_bytes, "video/mp4")}]
                raw_bytes += len(video_bytes)

            http_body = json.dumps(payload).encode("utf-8")
            http_bytes = len(http_body)
            # Base64 expands raw binary by ~33%+ on the wire.
            assert http_bytes > raw_bytes

            json_hdrs = {**auth, "Content-Type": "application/json"}
            pf = client.post("/v1/media/preflight", headers=json_hdrs, content=http_body)
            assert pf.status_code == 200, f"{label} preflight failed: {pf.text}"
            pf_json = pf.json()
            assert pf_json["available"] is True
            assert len(pf_json["references"]) == (2 if video_bytes is not None else 1)

            sub = client.post(
                "/v1/videos",
                headers={**json_hdrs, "Idempotency-Key": f"size-{label}"},
                content=http_body,
            )
            assert sub.status_code == 200, f"{label} submit failed: {sub.text}"
            task = sub.json()
            assert task["id"]
            done = _wait_task(client, auth, task["id"])
            assert done["status"] == "succeeded", done


def test_near_limit_over_limit_and_invalid_contract_rejections(tmp_path, auth, media_samples, monkeypatch):
    settings = _make_settings(tmp_path, sample_reuse=False)
    driver = RecordingMockDriver(output_mp4=media_samples["out_5s"])

    with TestClient(create_app(settings, driver)) as client:
        # 1) Corrupted / non-video bytes rejected cleanly as 400 invalid_reference.
        bad_vid = client.post(
            "/v1/media/preflight",
            headers=auth,
            json={
                "model": VIDEO_V2,
                "prompt": "Bad video",
                "duration": 5,
                "reference_videos": [{"source": _b64_uri(b"not-a-real-mp4-container", "video/mp4")}],
            },
        )
        assert bad_vid.status_code == 400
        assert bad_vid.json()["error"]["code"] == "invalid_reference"

        # 2) Invalid V2 duration contract (duration > 30) rejected as 422.
        bad_dur = client.post(
            "/v1/media/preflight",
            headers=auth,
            json={"model": VIDEO_V2, "prompt": "Too long", "duration": 45},
        )
        assert bad_dur.status_code == 422

        # 3) Over HTTP body limit (> MAX_MEDIA_BODY_BYTES) rejected as 413 media_body_too_large.
        over_cl = client.post(
            "/v1/videos",
            headers={
                **auth,
                "Idempotency-Key": "over-body",
                "Content-Length": str(middleware.MAX_MEDIA_BODY_BYTES + 1),
            },
            content=b"{}",
        )
        assert over_cl.status_code == 413
        assert over_cl.json()["error"]["code"] == "media_body_too_large"

        # 4) Near-limit vs over-limit per-video byte cap (using lowered cap for fast test).
        vid = media_samples["small"]
        monkeypatch.setitem(media_refs._MAX_BYTES, "video", len(vid))
        near_ok = client.post(
            "/v1/media/preflight",
            headers=auth,
            json={
                "model": VIDEO_V2,
                "prompt": "Exact limit video",
                "duration": 5,
                "reference_videos": [{"source": _b64_uri(vid, "video/mp4")}],
            },
        )
        assert near_ok.status_code == 200, near_ok.text

        monkeypatch.setitem(media_refs._MAX_BYTES, "video", len(vid) - 1)
        over_vid = client.post(
            "/v1/media/preflight",
            headers=auth,
            json={
                "model": VIDEO_V2,
                "prompt": "Over limit video",
                "duration": 5,
                "reference_videos": [{"source": _b64_uri(vid, "video/mp4")}],
            },
        )
        assert over_vid.status_code == 400
        assert over_vid.json()["error"]["code"] == "invalid_reference"


# ---------------------------------------------------------------------------
# 2. Upstream delayed >12s and >30s: fast <3s submit, queued status, immediate lookup
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("simulated_delay", [12.5, 30.5])
def test_slow_upstream_does_not_block_submit_or_lookup(tmp_path, auth, media_samples, simulated_delay):
    settings = _make_settings(tmp_path, sample_reuse=False)
    driver = RecordingMockDriver(output_mp4=media_samples["out_5s"])
    driver.simulated_wait = simulated_delay
    driver.entered_event = threading.Event()
    payload = {
        "model": VIDEO_V2,
        "prompt": f"Slow upstream {simulated_delay}s",
        "duration": 5,
        "reference_images": [{"source": _b64_uri(media_samples["png"], "image/png")}],
        "reference_videos": [{"source": _b64_uri(media_samples["small"], "video/mp4")}],
    }

    with TestClient(create_app(settings, driver)) as client:
        # Warm probe cache with preflight just like MuseViral does.
        assert client.post("/v1/media/preflight", headers=auth, json=payload).status_code == 200

        # Create the asyncio.Event inside the app's running event loop by hooking before submit.
        hold_holder: list[asyncio.Event] = []

        orig_gen = driver.generate_video

        async def gated_gen(account: Any, req: VideoRequest) -> MediaResult:
            ev = asyncio.Event()
            hold_holder.append(ev)
            driver.hold_event = ev
            return await orig_gen(account, req)

        driver.generate_video = gated_gen  # type: ignore[method-assign]

        t0 = time.perf_counter()
        sub = client.post(
            "/v1/videos",
            headers={**auth, "Idempotency-Key": f"slow-{simulated_delay}"},
            json=payload,
        )
        elapsed = time.perf_counter() - t0
        assert sub.status_code == 200, sub.text
        assert elapsed < 3.0, f"Submit took {elapsed:.2f}s (expected <3s)"
        task = sub.json()
        assert task["status"] in ("queued", "running")

        # Immediate lookup by key returns the committed task while upstream is still waiting.
        lookup = client.get(
            "/v1/videos/by-key/current",
            headers={**auth, "Idempotency-Key": f"slow-{simulated_delay}"},
        )
        assert lookup.status_code == 200
        assert lookup.json()["id"] == task["id"]

        # Wait until upstream is inside generate_video, then release it so test finishes quickly.
        assert driver.entered_event.wait(timeout=5.0)
        assert len(driver.dispatches) == 1
        ev = hold_holder[0]
        ev._loop.call_soon_threadsafe(ev.set)  # type: ignore[attr-defined]
        done = _wait_task(client, auth, task["id"])
        assert done["status"] == "succeeded"


# ---------------------------------------------------------------------------
# 3. Disconnect before commit (0 dispatches) vs after commit (lookup succeeds)
# ---------------------------------------------------------------------------


def test_disconnect_before_commit_aborts_without_dispatch(tmp_path, auth, media_samples, monkeypatch):
    from starlette.requests import Request as StarletteRequest

    settings = _make_settings(tmp_path, sample_reuse=False)
    driver = RecordingMockDriver(output_mp4=media_samples["out_5s"])

    async def _always_disconnected(self: StarletteRequest) -> bool:
        return True

    monkeypatch.setattr(StarletteRequest, "is_disconnected", _always_disconnected)

    with TestClient(create_app(settings, driver)) as client:
        for model, key in [(VIDEO_V2, "disc-v2"), ("muse-video", "disc-chat")]:
            resp = client.post(
                "/v1/videos",
                headers={**auth, "Idempotency-Key": key},
                json={
                    "model": model,
                    "prompt": "Client drops before commit",
                    "duration": 5,
                    "reference_images": [{"source": _b64_uri(media_samples["png"], "image/png")}],
                },
            )
            assert resp.status_code == 499, resp.text
            assert resp.json()["error"]["code"] == "client_disconnected"
            lookup = client.get(
                "/v1/videos/by-key/current",
                headers={**auth, "Idempotency-Key": key},
            )
            assert lookup.status_code == 404
        assert len(driver.dispatches) == 0


def test_disconnect_after_commit_allows_lookup_and_replay(tmp_path, auth, media_samples):
    settings = _make_settings(tmp_path, sample_reuse=False)
    driver = RecordingMockDriver(output_mp4=media_samples["out_5s"])
    payload = {
        "model": VIDEO_V2,
        "prompt": "Client drops after commit",
        "duration": 5,
        "reference_images": [{"source": _b64_uri(media_samples["png"], "image/png")}],
    }

    with TestClient(create_app(settings, driver)) as client:
        # Commit succeeds server-side; client pretends it lost the response and looks up by key.
        sub = client.post("/v1/videos", headers={**auth, "Idempotency-Key": "after-commit"}, json=payload)
        assert sub.status_code == 200
        committed_id = sub.json()["id"]

        lookup = client.get(
            "/v1/videos/by-key/current",
            headers={**auth, "Idempotency-Key": "after-commit"},
        )
        assert lookup.status_code == 200
        assert lookup.json()["id"] == committed_id

        # Safe replay with same key + same payload returns same ID and does not re-dispatch.
        replay = client.post("/v1/videos", headers={**auth, "Idempotency-Key": "after-commit"}, json=payload)
        assert replay.status_code == 200
        assert replay.json()["id"] == committed_id

        done = _wait_task(client, auth, committed_id)
        assert done["status"] == "succeeded"
        assert len(driver.dispatches) == 1


# ---------------------------------------------------------------------------
# 4. Worker/manager restart mid-task (persisted task & reconciliation state)
# ---------------------------------------------------------------------------


async def test_manager_restart_mid_task_persists_reconciliation_state(tmp_path):
    tasks_path = tmp_path / "tasks.json"
    manager = TaskManager(tasks_path, max_kept=0)
    await manager.load()
    started = asyncio.Event()
    dispatches = 0

    async def in_flight_runner(progress):
        nonlocal dispatches
        dispatches += 1
        note_media_phase(
            accountId="acct-1",
            phase="dispatching",
            remoteRef="remote-ref-123",
            principalProof="proof-abc",
        )
        started.set()
        await asyncio.sleep(60)
        return {"url": "/v1/media/never.mp4"}

    task = manager.submit("video", {"model": "muse-video", "signature": "sig-1"}, in_flight_runner, idempotency_key="restart-key")
    await asyncio.wait_for(started.wait(), timeout=3.0)
    # Simulate abrupt shutdown mid-task.
    await manager.shutdown()

    restarted = TaskManager(tasks_path, max_kept=0)
    await restarted.load()
    persisted = restarted.find_persisted_by_key("video", "restart-key")
    assert persisted is not None
    assert persisted.id == task.id
    assert persisted.execution["state"] == "paused_unknown"
    assert persisted.execution["remoteRef"] == "remote-ref-123"
    # Re-submitting same key returns existing persisted task without blind re-dispatch.
    replayed = restarted.submit("video", {"model": "muse-video", "signature": "sig-1"}, in_flight_runner, idempotency_key="restart-key")
    assert replayed.id == task.id
    assert dispatches == 1

    async def reconcile_lookup(account, kind, ref, principal):
        return {
            "accountId": account,
            "kind": kind,
            "remoteRef": ref,
            "principalProof": principal,
            "status": "completed",
            "result": {"url": "/v1/media/existing.mp4"},
        }

    live = restarted.get(task.id)
    assert live is not None
    restarted.reconcile = reconcile_lookup
    restarted._note_phase(live, nextAt=0)
    await restarted.reconcile_due()
    assert live.status == TaskStatus.SUCCEEDED
    await restarted.shutdown()


# ---------------------------------------------------------------------------
# 5. 20 concurrent submits with same Idempotency-Key (single-flight)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("model", [VIDEO_V2, "muse-video", "muse"])
async def test_20_concurrent_same_key_single_job_single_dispatch_single_decode(
    tmp_path, auth, media_samples, monkeypatch, model
):
    settings = _make_settings(tmp_path, sample_reuse=False)
    driver = RecordingMockDriver(output_mp4=media_samples["out_5s"])
    app = create_app(settings, driver)

    decode_calls = 0
    orig_inspect_av = media_refs._inspect_av
    input_bytes = media_samples["small"]

    def counting_inspect_av(data: bytes, kind: str) -> dict[str, Any]:
        nonlocal decode_calls
        if data == input_bytes:
            decode_calls += 1
        return orig_inspect_av(data, kind)

    monkeypatch.setattr(media_refs, "_inspect_av", counting_inspect_av)

    payload = {
        "model": model,
        "prompt": "Concurrent same key 5s",
        "duration": 5,
        "reference_images": [{"source": _b64_uri(media_samples["png"], "image/png")}],
        "reference_videos": [{"source": _b64_uri(media_samples["small"], "video/mp4")}],
    }
    headers = {**auth, "Idempotency-Key": f"concurrent-20-{model}"}

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as ac:
            responses = await asyncio.gather(
                *[ac.post("/v1/videos", headers=headers, json=payload) for _ in range(20)]
            )
            assert all(r.status_code == 200 for r in responses), [r.status_code for r in responses]
            ids = {r.json()["id"] for r in responses}
            assert len(ids) == 1, f"Expected 1 unique task ID, got {ids}"
            task_id = next(iter(ids))
            # Wait for mock completion.
            for _ in range(100):
                st = (await ac.get(f"/v1/videos/{task_id}", headers=auth)).json()["status"]
                if st not in ("queued", "running"):
                    break
                await asyncio.sleep(0.02)
            assert st == "succeeded"

    assert len(driver.dispatches) == 1, f"Expected 1 upstream dispatch, got {len(driver.dispatches)}"
    assert decode_calls == 1, f"Expected single video decode, got {decode_calls}"


# ---------------------------------------------------------------------------
# 6. Same Idempotency-Key with different payload -> 409 idempotency_conflict
#    on BOTH muse-video-2.0 AND default muse / muse-video
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("model", [VIDEO_V2, "muse-video", "muse"])
def test_same_key_different_payload_returns_409_conflict(tmp_path, auth, media_samples, model):
    settings = _make_settings(tmp_path, sample_reuse=False)
    driver = RecordingMockDriver(output_mp4=media_samples["out_5s"])

    with TestClient(create_app(settings, driver)) as client:
        key_headers = {**auth, "Idempotency-Key": f"conflict-{model}"}
        r1 = client.post(
            "/v1/videos",
            headers=key_headers,
            json={"model": model, "prompt": "First prompt 5s", "duration": 5},
        )
        assert r1.status_code == 200, r1.text
        r2 = client.post(
            "/v1/videos",
            headers=key_headers,
            json={"model": model, "prompt": "Different prompt 5s", "duration": 5},
        )
        assert r2.status_code == 409, r2.text
        assert r2.json()["error"]["code"] == "idempotency_conflict"
        _wait_task(client, auth, r1.json()["id"])
        assert len(driver.dispatches) == 1


# ---------------------------------------------------------------------------
# 7. Quota error & wrong auth/permissions
# ---------------------------------------------------------------------------


def test_auth_permissions_and_quota_errors(tmp_path, auth, admin, media_samples, monkeypatch):
    settings = _make_settings(tmp_path, sample_reuse=True)
    driver = RecordingMockDriver(output_mp4=media_samples["out_5s"])

    with TestClient(create_app(settings, driver)) as client:
        # Missing / wrong auth -> 401.
        assert client.post("/v1/media/preflight", json={"model": VIDEO_V2, "prompt": "x"}).status_code == 401
        assert client.post("/v1/videos", headers={"Authorization": "Bearer wrong"}, json={"model": VIDEO_V2, "prompt": "x"}).status_code == 401

        # Service key (non-admin) cannot call /admin/sample-videos -> 401/403.
        non_admin_upload = client.post(
            "/admin/sample-videos",
            headers=auth,
            files={"file": ("s.mp4", media_samples["small"], "video/mp4")},
        )
        assert non_admin_upload.status_code in (401, 403)

        # Upload storage quota -> 429 file_storage_limit.
        monkeypatch.setattr(upload_storage, "MAX_TENANT_FILES", 1)
        u1 = client.post(
            "/v1/files",
            headers=auth,
            data={"kind": "image"},
            files={"file": ("a.png", media_samples["png"], "image/png")},
        )
        assert u1.status_code == 201
        u2 = client.post(
            "/v1/files",
            headers=auth,
            data={"kind": "image"},
            files={"file": ("b.png", _solid_png(16, 16, (10, 20, 30)), "image/png")},
        )
        assert u2.status_code == 429
        assert u2.json()["error"]["code"] == "file_storage_limit"

        # Pool / quota unavailable on submit -> 503 media_pool_unavailable, 0 dispatches.
        def _deny_ready(_req):
            raise AccountUnavailable(category="account")

        monkeypatch.setattr(client.app.state.services.gateway, "require_media_ready", _deny_ready)
        denied = client.post(
            "/v1/videos",
            headers={**auth, "Idempotency-Key": "quota-exhausted"},
            json={"model": VIDEO_V2, "prompt": "No quota", "duration": 5},
        )
        assert denied.status_code == 503
        assert denied.json()["error"]["code"] == "media_pool_unavailable"
        assert len(driver.dispatches) == 0


# ---------------------------------------------------------------------------
# 8. Sample video reuse: flag OFF vs ON, 10 jobs, errors, mid-flight replace,
#    Template 18, legacy Base64 compat, probe cache hit, zero leak
# ---------------------------------------------------------------------------


def test_sample_video_reuse_flag_default_off(tmp_path, auth, admin, media_samples):
    settings = _make_settings(tmp_path, sample_reuse=False)
    driver = RecordingMockDriver(output_mp4=media_samples["out_5s"])

    with TestClient(create_app(settings, driver)) as client:
        # Capability discovery advertises False.
        models = client.get("/v1/models", headers=auth).json()["data"]
        v2_model = next(m for m in models if m["id"] == VIDEO_V2)
        assert v2_model["contract"]["reference_video_ids"] is False
        assert client.get("/admin/status", headers=admin).json()["features"]["sample_video_reuse_enabled"] is False

        pf_default = client.post(
            "/v1/media/preflight",
            headers=auth,
            json={"model": VIDEO_V2, "prompt": "Check limits", "duration": 5},
        )
        assert pf_default.status_code == 200
        assert pf_default.json()["limits"]["reference_video_ids"] is False

        # Sending reference_video_ids while flag is OFF returns 400 feature_disabled.
        fake_id = "file_" + "a" * 32
        for ep, hdrs in [
            ("/v1/media/preflight", auth),
            ("/v1/videos", {**auth, "Idempotency-Key": "flag-off-1"}),
        ]:
            resp = client.post(
                ep,
                headers=hdrs,
                json={"model": VIDEO_V2, "prompt": "Disabled", "duration": 5, "reference_video_ids": [fake_id]},
            )
            assert resp.status_code == 400, resp.text
            assert resp.json()["error"]["code"] == "feature_disabled"


def test_sample_video_reuse_10_jobs_with_10_images_and_zero_video_base64(tmp_path, auth, admin, media_samples):
    settings = _make_settings(tmp_path, sample_reuse=True)
    driver = RecordingMockDriver(output_mp4=media_samples["out_5s"])
    sample_bytes = media_samples["1_6m"]
    sample_sha = hashlib.sha256(sample_bytes).hexdigest()

    with TestClient(create_app(settings, driver)) as client:
        # Capability discovery advertises True.
        models = client.get("/v1/models", headers=auth).json()["data"]
        v2_model = next(m for m in models if m["id"] == VIDEO_V2)
        assert v2_model["contract"]["reference_video_ids"] is True
        assert client.get("/admin/status", headers=admin).json()["features"]["sample_video_reuse_enabled"] is True

        # Admin uploads the sample video ONCE.
        up = client.post(
            "/admin/sample-videos",
            headers=admin,
            data={"template_key": "template_08"},
            files={"file": ("mau_08.mp4", sample_bytes, "video/mp4")},
        )
        assert up.status_code == 201, up.text
        sample_meta = up.json()
        sample_id = sample_meta["id"]
        assert re.fullmatch(r"file_[0-9a-f]{32}", sample_id)
        assert sample_meta["version"] == 1
        assert sample_meta["status"] == "ready"
        assert sample_meta["pool"] == "admin_sample"
        assert sample_meta["sha256"] == sample_sha

        # Run 10 different jobs reusing the single admin sample with 10 distinct synthetic images.
        for i in range(10):
            img = _solid_png(24, 24, (20 * i % 255, (40 + 17 * i) % 255, (90 + 11 * i) % 255))
            img_sha = hashlib.sha256(img).hexdigest()
            payload = {
                "model": VIDEO_V2,
                "prompt": f"AiDancing job #{i} 5s",
                "duration": 5,
                "reference_images": [{"source": _b64_uri(img, "image/png")}],
                "reference_video_ids": [sample_id],
            }
            raw_json = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
            # Zero video Base64 bytes on the wire: total HTTP body must be tiny (< 10 KiB vs > 2.1 MiB inline).
            assert len(raw_json) < 10_000
            assert "reference_videos" not in payload

            pf_digest = _preflight_digest(payload)
            json_hdrs = {**auth, "Content-Type": "application/json"}
            pf = client.post("/v1/media/preflight", headers=json_hdrs, content=raw_json)
            assert pf.status_code == 200, pf.text
            pf_json = pf.json()
            assert pf_json["limits"]["reference_video_ids"] is True
            assert [r["kind"] for r in pf_json["references"]] == ["image", "video"]
            assert pf_json["references"][0]["sha256"] == img_sha
            assert pf_json["references"][1]["sha256"] == sample_sha
            # Never leak internal file_id or scope in preflight response.
            assert sample_id not in pf.text
            assert "__admin_sample__" not in pf.text

            # Submit with identical body -> identical preflight_digest.
            assert _preflight_digest(payload) == pf_digest
            sub = client.post(
                "/v1/videos",
                headers={**json_hdrs, "Idempotency-Key": f"sample-job-{i}"},
                content=raw_json,
            )
            assert sub.status_code == 200, sub.text
            task_id = sub.json()["id"]
            # Never leak file_id or scope in task_view.
            assert sample_id not in sub.text
            assert "__admin_sample__" not in sub.text

            done = _wait_task(client, auth, task_id)
            assert done["status"] == "succeeded", done
            assert sample_id not in json.dumps(done)
            assert "__admin_sample__" not in json.dumps(done)

        # Verify all 10 dispatches received exact sample video SHA-256 in exact [image, video] order.
        assert len(driver.dispatches) == 10
        for d in driver.dispatches:
            assert [r["kind"] for r in d["refs"]] == ["image", "video"]
            assert d["refs"][1]["sha256"] == sample_sha
            assert d["refs"][1]["size"] == len(sample_bytes)


def test_sample_video_reuse_error_matrix_and_tenant_isolation(tmp_path, auth, admin, media_samples, monkeypatch):
    settings = _make_settings(tmp_path, sample_reuse=True)
    driver = RecordingMockDriver(output_mp4=media_samples["out_5s"])
    clock = [int(time.time())]
    monkeypatch.setattr(upload_storage, "_now", lambda: clock[0])

    with TestClient(create_app(settings, driver)) as client:
        tenant_b = _issue_tenant_key(client, admin, "tenant-b")

        # Upload admin sample, tenant-A private video, tenant-A image.
        admin_sample = client.post(
            "/admin/sample-videos",
            headers=admin,
            data={"template_key": "template_12", "ttl_seconds": "120"},
            files={"file": ("s12.mp4", media_samples["small"], "video/mp4")},
        ).json()
        tenant_a_vid = client.post(
            "/v1/files",
            headers=auth,
            data={"kind": "video"},
            files={"file": ("private.mp4", media_samples["small_v2"], "video/mp4")},
        ).json()
        tenant_a_img = client.post(
            "/v1/files",
            headers=auth,
            data={"kind": "image"},
            files={"file": ("img.png", media_samples["png"], "image/png")},
        ).json()

        # 1) Mixed modes (reference_video_ids + reference_videos) -> 400 mixed_video_input_modes.
        mixed = client.post(
            "/v1/media/preflight",
            headers=auth,
            json={
                "model": VIDEO_V2,
                "prompt": "Mixed",
                "duration": 5,
                "reference_video_ids": [admin_sample["id"]],
                "reference_videos": [{"source": _b64_uri(media_samples["small_v2"], "video/mp4")}],
            },
        )
        assert mixed.status_code == 400
        assert mixed.json()["error"]["code"] == "mixed_video_input_modes"

        # 2) Invalid ID / path traversal / URL -> 400 invalid_file_id.
        for bad_id in ["../etc/passwd", "https://evil.example/video.mp4", "file_123", "C:\\Windows\\win.ini"]:
            resp = client.post(
                "/v1/media/preflight",
                headers=auth,
                json={"model": VIDEO_V2, "prompt": "Bad id", "duration": 5, "reference_video_ids": [bad_id]},
            )
            assert resp.status_code == 400, f"{bad_id}: {resp.text}"
            assert resp.json()["error"]["code"] == "invalid_file_id"

        # 3) Non-video kind -> 400 invalid_reference.
        wrong_kind = client.post(
            "/v1/media/preflight",
            headers=auth,
            json={"model": VIDEO_V2, "prompt": "Wrong kind", "duration": 5, "reference_video_ids": [tenant_a_img["id"]]},
        )
        assert wrong_kind.status_code == 400
        assert wrong_kind.json()["error"]["code"] == "invalid_reference"

        # 4) Cross-tenant private file -> 404 file_not_found (no existence leak).
        cross_tenant = client.post(
            "/v1/media/preflight",
            headers=tenant_b,
            json={"model": VIDEO_V2, "prompt": "Cross tenant", "duration": 5, "reference_video_ids": [tenant_a_vid["id"]]},
        )
        assert cross_tenant.status_code == 404
        assert cross_tenant.json()["error"]["code"] == "file_not_found"

        # 5) Revoked file -> 409 file_revoked.
        rev = client.post(f"/v1/files/{tenant_a_vid['id']}/revoke", headers=auth)
        assert rev.status_code == 200
        assert rev.json()["status"] == "revoked"
        use_revoked = client.post(
            "/v1/media/preflight",
            headers=auth,
            json={"model": VIDEO_V2, "prompt": "Revoked", "duration": 5, "reference_video_ids": [tenant_a_vid["id"]]},
        )
        assert use_revoked.status_code == 409
        assert use_revoked.json()["error"]["code"] == "file_revoked"

        # 6) Expired admin sample -> 410 file_expired.
        clock[0] += 300
        use_expired = client.post(
            "/v1/media/preflight",
            headers=auth,
            json={"model": VIDEO_V2, "prompt": "Expired", "duration": 5, "reference_video_ids": [admin_sample["id"]]},
        )
        assert use_expired.status_code == 410
        assert use_expired.json()["error"]["code"] == "file_expired"


def test_mid_flight_sample_replacement_keeps_pinned_bytes_and_template_18(tmp_path, auth, admin, media_samples):
    settings = _make_settings(tmp_path, sample_reuse=True)
    v1_bytes = media_samples["small"]
    v2_bytes = media_samples["small_v2"]
    v1_sha = hashlib.sha256(v1_bytes).hexdigest()
    v2_sha = hashlib.sha256(v2_bytes).hexdigest()
    assert v1_sha != v2_sha

    driver = RecordingMockDriver(output_mp4=media_samples["out_5s"])
    driver.entered_event = threading.Event()
    hold_holder: list[asyncio.Event] = []
    orig_gen = driver.generate_video

    async def first_job_gated(account: Any, req: VideoRequest) -> MediaResult:
        if len(driver.dispatches) == 0:
            ev = asyncio.Event()
            hold_holder.append(ev)
            driver.hold_event = ev
        else:
            driver.hold_event = None
        return await orig_gen(account, req)

    driver.generate_video = first_job_gated  # type: ignore[method-assign]

    with TestClient(create_app(settings, driver)) as client:
        # Template 18: register ONLY source video (02_Video_Goc_Can_Thay_Nguoi.mp4), never preview video.
        s1 = client.post(
            "/admin/sample-videos",
            headers=admin,
            data={"template_key": "template_18_source"},
            files={"file": ("02_Video_Goc_Can_Thay_Nguoi.mp4", v1_bytes, "video/mp4")},
        ).json()
        assert s1["version"] == 1

        # Start Job 1 pinned to v1.
        j1 = client.post(
            "/v1/videos",
            headers={**auth, "Idempotency-Key": "t18-job-1"},
            json={
                "model": VIDEO_V2,
                "prompt": "Template 18 character swap 5s",
                "duration": 5,
                "reference_images": [{"source": _b64_uri(media_samples["png"], "image/png")}],
                "reference_video_ids": [s1["id"]],
            },
        )
        assert j1.status_code == 200
        assert driver.entered_event.wait(timeout=5.0)

        # Mid-flight: Admin uploads replacement v2 for same template_key (new ID + version=2) and revokes v1.
        s2 = client.post(
            "/admin/sample-videos",
            headers=admin,
            data={"template_key": "template_18_source"},
            files={"file": ("02_Video_Goc_Can_Thay_Nguoi.mp4", v2_bytes, "video/mp4")},
        ).json()
        assert s2["id"] != s1["id"]
        assert s2["version"] == 2
        assert client.post(f"/admin/sample-videos/{s1['id']}/revoke", headers=admin).status_code == 200

        # Release Job 1 -> completes with pinned v1 bytes.
        ev = hold_holder[0]
        ev._loop.call_soon_threadsafe(ev.set)  # type: ignore[attr-defined]
        done1 = _wait_task(client, auth, j1.json()["id"])
        assert done1["status"] == "succeeded"
        assert driver.dispatches[0]["refs"][1]["sha256"] == v1_sha

        # New submit referencing revoked v1 fails with 409 file_revoked.
        j_old = client.post(
            "/v1/videos",
            headers={**auth, "Idempotency-Key": "t18-job-revoked"},
            json={"model": VIDEO_V2, "prompt": "Old sample", "duration": 5, "reference_video_ids": [s1["id"]]},
        )
        assert j_old.status_code == 409
        assert j_old.json()["error"]["code"] == "file_revoked"

        # New submit referencing v2 succeeds with v2 bytes.
        j2 = client.post(
            "/v1/videos",
            headers={**auth, "Idempotency-Key": "t18-job-2"},
            json={
                "model": VIDEO_V2,
                "prompt": "Template 18 v2 5s",
                "duration": 5,
                "reference_images": [{"source": _b64_uri(media_samples["png"], "image/png")}],
                "reference_video_ids": [s2["id"]],
            },
        )
        assert j2.status_code == 200
        done2 = _wait_task(client, auth, j2.json()["id"])
        assert done2["status"] == "succeeded"
        assert driver.dispatches[1]["refs"][1]["sha256"] == v2_sha


def test_legacy_base64_compat_and_probe_cache_hit_skips_second_decode(tmp_path, auth, media_samples, monkeypatch):
    settings = _make_settings(tmp_path, sample_reuse=True)
    driver = RecordingMockDriver(output_mp4=media_samples["out_5s"])

    decode_calls = 0
    orig_inspect_av = media_refs._inspect_av
    input_bytes = media_samples["1_2m"]

    def counting_inspect_av(data: bytes, kind: str) -> dict[str, Any]:
        nonlocal decode_calls
        if data == input_bytes:
            decode_calls += 1
        return orig_inspect_av(data, kind)

    monkeypatch.setattr(media_refs, "_inspect_av", counting_inspect_av)

    payload = {
        "model": VIDEO_V2,
        "prompt": "Legacy inline Base64 video 5s",
        "duration": 5,
        "reference_images": [{"source": _b64_uri(media_samples["png"], "image/png")}],
        "reference_videos": [{"source": _b64_uri(media_samples["1_2m"], "video/mp4")}],
    }

    with TestClient(create_app(settings, driver)) as client:
        # 1) Preflight probes and populates media_check_cache.
        pf = client.post("/v1/media/preflight", headers=auth, json=payload)
        assert pf.status_code == 200, pf.text
        assert decode_calls == 1

        # 2) Submit hits immutable probe cache -> 0 additional ffprobe/ffmpeg decodes!
        sub = client.post("/v1/videos", headers={**auth, "Idempotency-Key": "legacy-b64-1"}, json=payload)
        assert sub.status_code == 200, sub.text
        assert decode_calls == 1
        done = _wait_task(client, auth, sub.json()["id"])
        assert done["status"] == "succeeded"
        assert driver.dispatches[0]["refs"][1]["sha256"] == hashlib.sha256(media_samples["1_2m"]).hexdigest()
