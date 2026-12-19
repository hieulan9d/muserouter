import asyncio
import base64
import io
import time
import wave
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from muse2api.drivers.base import InputImage
from muse2api.drivers.browser import dom
from muse2api.drivers.browser.driver import BrowserDriver
from muse2api.drivers.mock import _mock_video, _solid_png
from muse2api.errors import UpstreamRefused


def data(raw, mime):
    return "data:" + mime + ";base64," + base64.b64encode(raw).decode()


def tone(i):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(8000)
        audio.writeframes(bytes(16000 + i * 100))
    return data(buf.getvalue(), "audio/wav")


def images():
    return [data(_solid_png(8, 8, (i, 100, 80)), "image/png") for i in range(10)]


@pytest.mark.parametrize("model", ["muse", "muse-video"])
def test_default_mixed_dispatch(client, auth, monkeypatch, model):
    driver = client.app.state.services.driver
    original = driver.generate_video
    seen = []

    async def capture(account, req):
        seen.append(req)
        return await original(account, req)

    monkeypatch.setattr(driver, "generate_video", capture)
    payload = {"model": model, "prompt": "Tạo video dài 30 giây",
               "reference_images": images(),
               "reference_videos": [data(_mock_video("1:1", i), "video/mp4") for i in range(4, 9)],
               "reference_audios": [tone(i) for i in range(5)]}
    check = client.post("/v1/media/preflight", headers=auth, json=payload).json()
    assert check["duration"] == 30 and len(check["references"]) == 20
    assert check["available"] and check["verification"] == "mock"
    job = client.post("/v1/videos", headers=auth, json=payload)
    assert job.status_code == 200, job.text
    for _ in range(100):
        status = client.get("/v1/videos/" + job.json()["id"], headers=auth).json()
        if status["status"] == "succeeded":
            break
        time.sleep(.02)
    assert status["status"] == "succeeded"
    assert len(seen) == 1 and seen[0].duration is None
    assert [r.sha256 for r in seen[0].references] == [r["sha256"] for r in check["references"]]
    assert [r.kind for r in seen[0].references] == ["image"] * 10 + ["video"] * 5 + ["audio"] * 5
    for kind in ("images", "videos", "audios"):
        k = "reference_" + kind
        assert client.post("/v1/videos", headers=auth, json={**payload, k: payload[k] * 2}).status_code == 400
    assert len(seen) == 1


def test_default_image_ten(client, auth):
    body = {"model": "muse-image", "prompt": "A lamp", "reference_images": images()}
    response = client.post("/v1/images/generations", headers=auth, json=body)
    assert response.status_code == 200, response.text
    assert response.json()["data"][0]["url"]


@pytest.mark.asyncio
async def test_missing_attachment_before_send(settings):
    driver = BrowserDriver(settings)
    session = SimpleNamespace(evaluate=AsyncMock(side_effect=[{"count": 0}, {"ok": True}, {"error": True}]))
    tab = SimpleNamespace(stale=False, session=session)
    with pytest.raises(UpstreamRefused, match="1/2"):
        await driver._attach_checked(tab, [InputImage(b"first"), InputImage(b"second")])
    assert tab.stale and session.evaluate.await_count == 3
    assert "files.count !== 20" in dom.guarded_send(20)
    assert dom.guarded_send(20).index("missing-files") < dom.guarded_send(20).index("btn.click()")


def test_default_catalog_and_preflight(client, auth):
    rows = client.get("/v1/models", headers=auth).json()["data"]
    catalog = {row["id"]: row for row in rows}
    for name in ("muse", "muse-video", "muse-image"):
        assert catalog[name]["contract"]["selection"] == "automatic"
        assert catalog[name]["contract"]["max_images"] == 10
    assert catalog["muse-video"]["contract"]["max_audios"] == 5
    for n in (3, 15, 30):
        r = client.post("/v1/media/preflight", headers=auth, json={
            "model": "muse-video", "prompt": f"Tạo video dài {n} giây", "duration": n})
        assert r.status_code == 200
        assert r.json()["duration"] == n
    conflict = {"model": "muse-video", "prompt": "Tạo video dài 30 giây", "duration": 10,
                "reference_images": images()[:1]}
    for path in ("/v1/media/preflight", "/v1/videos"):
        assert client.post(path, headers=auth, json=conflict).status_code == 422
