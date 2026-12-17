"""Duration parsing and entry-point parity; no Muse requests."""

from __future__ import annotations

import base64
import hashlib
import hmac
import shutil
import time

import pytest
from fastapi.testclient import TestClient

from muse2api.api.media_inputs import input_signature
from muse2api.app import create_app
from muse2api.core.models import VIDEO_V2
from muse2api.core.video_duration import DurationIntent, VideoDurationError, resolve_video_duration
from muse2api.drivers.mock import MockDriver, _solid_png
from muse2api.services.tasks import Task, TaskStatus

TIME = [
    ("Tạo video dài 30 giây", None, None, 30, "prompt"),
    ("Tạo video 15s", None, None, 15, "prompt"),
    ("Create a 20-second video", None, None, 20, "prompt"),
    ("Tạo video, dùng audio 10s và ảnh số 2", None, None, None, "auto"),
    ("Video 30 giây, 5s đầu cận mặt, 10s cuối toàn cảnh", None, None, 30, "prompt"),
    ("3 cảnh mỗi cảnh 5s, 30 fps, 9:16", None, None, None, "auto"),
    ("Không nêu thời lượng", None, 15, 15, "api"),
    ("20s", 20, None, 20, "both"),
    ("Dùng clip mẫu dài 10s. Tạo video quảng cáo dài 30 giây.", None, None, 30, "prompt"),
    ("Tạo video 30 giây - 5s đầu cận mặt", None, None, 30, "prompt"),
    ('Create a video: a narrator says "Create a 30-second video".', None, None, None, "auto"),
    ('  “Tạo video dài 30 giây”  ', None, None, 30, "prompt"),
    ("Create a video: use a 10-second reference video and 5-second audio.", None, None, None, "auto"),
    ("Video: 5s mở đầu, cận mặt ở 00:12, không đổi tỉ lệ 9:16", None, None, None, "auto"),
    ("Không làm video dài 10 giây. Làm video dài 20 giây.", None, None, 20, "prompt"),
    ("Don't create a 10-second video.", None, None, None, "auto"),
    ("Include a 10s video reference", None, None, None, "auto"),
    ("Source clip 20s; final output duration: 30 seconds", None, None, 30, "prompt"),
    ("Tạo video bằng Muse Video 2.0, tổng thời lượng 15 giây", None, None, 15, "prompt"),
]
ERRORS = [
    ("Video dài 30s", {"duration": 10}, "duration_conflict"),
    ("Một video", {"duration": 10, "seconds": 20}, "duration_conflict"),
    ("Video dài 10 hoặc 30 giây", {}, "duration_ambiguous"),
    ("Create a 10- to 20-second video", {}, "duration_ambiguous"),
    ("Video 15 giây; tổng thời lượng 20 giây", {}, "duration_ambiguous"),
    ("Tạo video dài khoảng 20 giây", {}, "duration_ambiguous"),
    ("Video V2 dài 31 giây", {}, "duration_out_of_range"),
    ("Video V2 dài 4,5 giây", {}, "duration_out_of_range"),
    ("Tạo video", {"seconds": "20"}, "duration_out_of_range"),
    ("Tạo video", {"seconds": False}, "duration_out_of_range"),
    ("Tạo video", {"duration": 20.0}, "duration_out_of_range"),
]


@pytest.mark.parametrize("prompt,duration,seconds,wanted,source", TIME)
def test_duration_resolution(prompt, duration, seconds, wanted, source):
    assert resolve_video_duration(prompt, duration, seconds) == DurationIntent(wanted, source)


@pytest.mark.parametrize("prompt,duration,seconds,wanted,source", TIME)
def test_preflight_reports_same_resolution_without_job(client, auth, prompt, duration, seconds, wanted, source):
    body = {"model": VIDEO_V2, "prompt": prompt, "duration": duration, "seconds": seconds}
    r = client.post("/v1/media/preflight", headers=auth, json=body)
    assert r.status_code == 200, r.text
    assert r.json()["duration"] == r.json()["requested_duration"] == wanted
    assert r.json()["duration_source"] == source
    assert not client.app.state.services.tasks.list()


@pytest.mark.parametrize("prompt,fields,code", ERRORS)
def test_conflict_and_ambiguity_before_reference_network_or_pool(client, auth, monkeypatch, prompt, fields, code):
    with pytest.raises(VideoDurationError, match=".") as caught:
        resolve_video_duration(prompt, **fields)
    assert caught.value.code == code
    def forbidden(*args, **kwargs):
        pytest.fail("Must reject the duration before downloading or selecting")
    monkeypatch.setattr("muse2api.api.media_v2.load_references", forbidden)
    monkeypatch.setattr("muse2api.api.routes.media_preflight.load_references", forbidden)
    monkeypatch.setattr(client.app.state.services.pool, "preflight_media", forbidden)
    body = {"model": VIDEO_V2, "prompt": prompt, **fields,
            "reference_images": [{"source": "https://example.invalid/private?secret=hidden"}]}
    for endpoint in ("/v1/videos", "/v1/media/preflight"):
        r = client.post(endpoint, headers={**auth, "Idempotency-Key": "v2-duration"}, json=body)
        assert r.status_code == 422 and r.json()["error"]["code"] == code, r.text
        assert r.json()["error"]["acceptance"] == "not_created" and "hidden" not in r.text
    assert not client.app.state.services.tasks.list()


def _wait(client, task_id, headers):
    for _ in range(200):
        body = client.get(f"/v1/videos/{task_id}", headers=headers).json()
        if body.get("status") not in ("queued", "running"):
            return body
        time.sleep(.025)
    pytest.fail("local fixture timed out")


@pytest.mark.skipif(not all(shutil.which(tool) for tool in ("ffmpeg", "ffprobe")), reason="FFmpeg not found")
def test_prompt_and_ordered_exact_bytes_reach_driver_once_across_restart(settings, auth):
    prompt = "  Tạo video dài 30 giây, giữ dáng áo cho @Linh. Nguyễn e\u0301!\n  "
    png = _solid_png(8, 8, (25, 40, 80))
    image = "data:image/png;base64," + base64.b64encode(png).decode()
    body = {"model": VIDEO_V2, "prompt": prompt, "reference_images": [
        {"source": image, "name": "Linh", "role": "character", "order": 0},
    ]}
    driver = MockDriver(delay=0)
    original, seen = driver.generate_video, []

    async def capture(account, req):
        seen.append((req.prompt.encode("utf8"), req.duration, req.duration_source, req.references[0].data))
        return await original(account, req)

    driver.generate_video = capture
    headers = {**auth, "Idempotency-Key": "duration-original"}
    with TestClient(create_app(settings, driver)) as client:
        pre = client.post("/v1/media/preflight", headers=auth, json=body).json()
        r = client.post("/v1/videos", headers=headers, json=body)
        assert r.status_code == 200
        task_id = r.json()["id"]
        done = _wait(client, task_id, auth)
        assert done["status"] == "succeeded", done
        assert (done["requested_duration"], done["duration_source"], done["actual_duration"]) == (30, "prompt", 30)
        assert done["reference_receipts"][0]["sha256"] == hashlib.sha256(png).hexdigest()
        assert pre["requested_duration"] == done["requested_duration"]
    with TestClient(create_app(settings, driver)) as client:
        same = client.post("/v1/videos", headers=headers, json=body)
        assert same.json()["id"] == task_id
        assert client.get("/v1/videos/by-key/current", headers=headers).json()["id"] == task_id
        changed = client.post("/v1/videos", headers=headers, json={**body, "prompt": body["prompt"].strip()})
        assert changed.status_code == 409
    assert seen == [(prompt.encode("utf8"), 30, "prompt", png)]


def test_old_v2_signature_replays_original_but_new_auto_never_uses_10(client, auth):
    svc = client.app.state.services
    # Match the pre-change meta/signature and historical reservation exactly.
    original = Task(kind="video", status=TaskStatus.SUCCEEDED, request={
        "model": VIDEO_V2,
        "duration": 10, "prompt": "synthetic pond", "size": None, "background": None,
    }, result={"duration": 10})
    post = {"model": VIDEO_V2, "prompt": "synthetic pond"}
    token = "prior-version"
    # Scope was HMAC(bearer, "media-v2:legacy"). No private credential is read;
    # auth is the fixture key.
    original.request["scope"] = hmac.new(auth["Authorization"].split()[1].encode(),
                                         b"media-v2:legacy", hashlib.sha256).hexdigest()
    original.request["signature"] = input_signature(original.request, [])
    svc.tasks._insert(original, svc.tasks._digest("video", "legacy:" + token))
    headers = {**auth, "Idempotency-Key": token}
    r = client.post("/v1/videos", headers=headers, json=post)
    assert r.status_code == 200 and r.json()["id"] == original.id
    assert r.json()["requested_duration"] == 10 and r.json()["duration_source"] is None
    assert client.get("/v1/videos/by-key/current", headers=headers).json()["id"] == original.id
    changed = client.post("/v1/videos", headers=headers, json={**post, "prompt": "other pond"})
    assert changed.status_code == 409
    assert len(svc.tasks.list()) == 1


@pytest.mark.parametrize("explicit", [{}, {"duration": 60}, {"seconds": 1}])
def test_legacy_video_keeps_historical_duration_behavior(client, auth, monkeypatch, explicit):
    svc = client.app.state.services
    original = svc.driver.generate_video
    observed = []

    async def capture(account, req):
        observed.append((req.duration, req.duration_source, req.prompt))
        return await original(account, req)

    monkeypatch.setattr(svc.driver, "generate_video", capture)
    prompt = "Tạo video dài 30 giây"
    r = client.post("/v1/videos", headers=auth, json={"model": "muse-video", "prompt": prompt, **explicit})
    assert r.status_code == 200
    done = _wait(client, r.json()["id"], auth)
    assert done["status"] == "succeeded"
    assert "duration_source" not in done
    assert observed == [(explicit.get("duration", explicit.get("seconds")), None, prompt)]
    assert client.post("/v1/videos", headers=auth, json={"model": "muse-video", "prompt": prompt,
                                                      "duration": 10, "seconds": 11}).status_code == 400
