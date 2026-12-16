from __future__ import annotations

import pytest

from muse2api.core.image_checks import text_failure
from muse2api.errors import UpstreamError, UpstreamRefused, UpstreamTimeout


@pytest.mark.parametrize(("payload", "code"), [
    ({}, "incomplete_prompt"),
    ({"prompt": "   "}, "incomplete_prompt"),
    ({"prompt": "..."}, "incomplete_prompt"),
    ({"prompt": "Dùng ảnh đính kèm làm nền"}, "missing_reference"),
    ({"prompt": "Exact locked reference identities A and B"}, "missing_reference"),
    ({"prompt": "Portrait", "image": [""]}, "invalid_reference"),
])
def test_validate_before_generation(client, auth, payload, code, monkeypatch):
    async def unexpected(*args):
        pytest.fail("Invalid request reached driver")

    monkeypatch.setattr(client.app.state.services.driver, "generate_image", unexpected)
    response = client.post("/v1/images/generations", headers=auth, json=payload)
    assert response.status_code == 400
    assert response.json()["error"]["code"] == code


@pytest.mark.parametrize(("reply", "code"), [
    ("I cannot generate this due to our content policy", "content_refused"),
    ("Please send the reference images", "missing_reference"),
    ("Khóa identity theo cast ref nhưng chưa có ảnh đính kèm — bạn gửi giúp mình ref", "missing_reference"),
    ("I can't generate that exact image for you.", "content_refused"),
    ("I can’t generate that portrait of a character as described.", "content_refused"),
    ("There’s no final image file to attach", "image_not_generated"),
])
def test_explain_reply(reply, code):
    error = text_failure(reply)
    assert error and error.code == code and not error.retryable


@pytest.mark.parametrize(("error", "calls"), [
    (UpstreamRefused("Từ chối", code="content_refused"), 1),
    (UpstreamTimeout("timeout"), 1),
    (UpstreamError("ambiguous"), 1),
    (UpstreamError("offline", code="media_preflight_connection"), 3),
])
def test_bounded_retries(client, auth, error, calls, monkeypatch):
    attempts = []

    async def fail(*args):
        attempts.append(1)
        raise error

    services = client.app.state.services
    monkeypatch.setattr(services.gateway, "max_failover", 8)
    monkeypatch.setattr(services.driver, "generate_image", fail)
    response = client.post("/v1/images/generations", headers=auth, json={"prompt": "a portrait"})
    assert len(attempts) == calls
    assert response.status_code == error.status_code


async def test_policy_refusal_never_asks_for_an_attachment():
    from muse2api.drivers.browser.driver import BrowserDriver

    ctx = {"base_count": 0, "text_done_at": 0, "grace": 0, "asked": False, "denied": False}
    state = {"agentCount": 1, "lastText": "I cannot generate this due to content policy."}
    with pytest.raises(UpstreamRefused) as error:
        await BrowserDriver._settle_text_only(None, None, state, "image", ctx)
    assert error.value.code == "content_refused"
    assert not ctx["asked"]


def test_retry_before_send_then_success(client, auth, monkeypatch):
    services = client.app.state.services
    generate = services.driver.generate_image
    attempts = []

    async def flaky(account, req):
        attempts.append(1)
        if len(attempts) == 1:
            raise UpstreamError("offline", code="media_preflight_connection")
        return await generate(account, req)

    monkeypatch.setattr(services.driver, "generate_image", flaky)
    monkeypatch.setattr(services.gateway, "max_failover", 1)
    response = client.post("/v1/images/generations", headers=auth, json={"prompt": "a portrait"})
    assert response.status_code == 200
    assert len(attempts) == 2


def test_async_image_reports_progress_before_done(client, auth, monkeypatch):
    import asyncio
    import threading

    sent = threading.Event()
    resume = threading.Event()
    gateway = client.app.state.services.gateway
    original = gateway.generate_image

    async def capture(req):
        req.on_progress(37)
        req.on_progress(4)  # A fresh upstream attempt starts below the previous one.
        sent.set()
        await asyncio.to_thread(resume.wait, 3)
        return await original(req)

    monkeypatch.setattr(gateway, "generate_image", capture)
    route = "/v1/images/generations"
    job = client.post(route, headers=auth, json={"prompt": "a fox", "async": True}).json()
    try:
        assert sent.wait(2)
        pending = client.get(route + "/" + job["id"], headers=auth).json()
        assert pending["status"] == "running"
        assert pending["progress"] == 37
        active = client.app.state.services.events.active_jobs[job["id"]]
        assert active["progress"] == pending["progress"]
    finally:
        resume.set()
