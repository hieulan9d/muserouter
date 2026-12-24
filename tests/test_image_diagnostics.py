from __future__ import annotations

import pytest

from muse2api.core.image_checks import account_limit, limit_reset, page_limit, text_failure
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


@pytest.mark.parametrize(("reply", "code"), [
    ("Kết quả trả về:\nok: false\nkind: video_retry_used\nmessage: The video's result couldn't be confirmed again after one retry.", "video_outcome_unknown"),
    ('Kết quả trả về là lỗi outcome_unknown (mã 500) với thông báo: "The video was submitted, but its result couldn\'t be confirmed."', "video_outcome_unknown"),
    ("Tạo video mèo 9:16 thất bại. Không có tệp phương tiện nào được tạo ra.", "video_not_generated"),
    ("Video mèo chưa tạo được, cần gửi lại yêu cầu.", "video_not_generated"),
    ("I cannot generate this video due to content policy.", "content_refused"),
    ("I can't generate that video for you.", "content_refused"),
])
def test_video_text_failure_detection(reply, code):
    error = text_failure(reply, kind="video")
    assert error and error.code == code and not error.retryable


async def test_video_error_fails_fast_without_90s_grace_or_asking():
    import time

    from muse2api.drivers.browser.driver import BrowserDriver

    # Simulate 4s elapsed after Muse finished printing an error (well below the 90s video grace)
    ctx = {"base_count": 0, "text_done_at": time.monotonic() - 4.0, "grace": 90.0, "asked": False, "denied": False}
    state = {
        "agentCount": 1,
        "generating": False,
        "lastText": "Kết quả trả về:\nok: false\nkind: video_retry_used\nmessage: The video's result couldn't be confirmed",
    }
    with pytest.raises(UpstreamRefused) as error:
        await BrowserDriver._settle_text_only(None, None, state, "video", ctx)
    assert error.value.code == "video_outcome_unknown"
    assert not ctx["asked"]


@pytest.mark.parametrize("reply", [
    (
        "Failed to generate single video\n"
        "• Tool: media.generate_single_video\n"
        "• Error code: integrity_check_failed\n"
        "• Status: 500, ok: false\n"
        '• Message: "The video could not be made."\n'
        "No video was produced in this run."
    ),
    (
        "The media.generate_single_video run failed with status 500 and error code "
        'integrity_check_failed. The output reported: "The video could not be made." '
        "The tool returned an error object with ok: false, media_type: video, and kind: integrity_check_failed."
    ),
])
def test_muse_error_code_extracted_into_message_and_provider_code(reply):
    error = text_failure(reply, kind="video")
    assert error is not None
    assert error.code == "video_not_generated"
    assert error.provider_code == "integrity_check_failed"
    assert "Error code: integrity_check_failed" in error.message
    assert "status 500" in error.message
    assert "The video could not be made." in error.message
    assert error.to_body()["error"]["providerCode"] == "integrity_check_failed"


async def test_video_error_enriches_code_from_muse_modal_dom():
    import time
    from types import SimpleNamespace

    from muse2api.drivers.browser.driver import BrowserDriver

    class _FakeSession:
        async def evaluate(self, script, **kwargs):
            return (
                "Failed to generate single video\n"
                "• Tool: media.generate_single_video\n"
                "• Error code: integrity_check_failed\n"
                "• Status: 500, ok: false\n"
                '• Message: "The video could not be made."'
            )

    driver = BrowserDriver.__new__(BrowserDriver)
    tab = SimpleNamespace(session=_FakeSession())
    ctx = {"base_count": 0, "text_done_at": time.monotonic() - 4.0, "grace": 90.0, "asked": False, "denied": False}
    state = {"agentCount": 1, "generating": False, "lastText": "Tạo video thất bại. Không có tệp phương tiện nào được tạo ra."}
    with pytest.raises(UpstreamRefused) as error:
        await driver._settle_text_only(tab, state, "video", ctx)
    assert error.value.code == "video_not_generated"
    assert error.value.provider_code == "integrity_check_failed"
    assert "Error code: integrity_check_failed" in error.value.message


@pytest.mark.parametrize("reply", [
    "You've reached your weekly limit. Weekly limit resets in 2 days.",
    "Tài khoản đã đạt giới hạn hàng tuần, đặt lại sau 12 giờ.",
    "Error code: weekly_limit_exceeded. No video was produced.",
])
def test_weekly_limit_detected_with_cooldown(reply):
    import time
    now = time.time()
    error = text_failure(reply, kind="video")
    assert error is not None
    assert error.code == "upstream_quota_exhausted"
    assert error.cooldown_until is not None and error.cooldown_until > now + 1800
    assert "giới hạn tuần" in error.message.lower()


async def test_weekly_limit_enriched_from_modal_dom():
    import time
    from types import SimpleNamespace

    from muse2api.drivers.browser.driver import BrowserDriver

    class _FakeSession:
        async def evaluate(self, script, **kwargs):
            return "Failed to generate video\nError code: weekly_limit_exceeded\nWeekly limit resets in 3 days."

    driver = BrowserDriver.__new__(BrowserDriver)
    tab = SimpleNamespace(session=_FakeSession())
    ctx = {"base_count": 0, "text_done_at": time.monotonic() - 4.0, "grace": 90.0, "asked": False, "denied": False}
    state = {"agentCount": 1, "generating": False, "lastText": "Tạo video thất bại. Không có tệp phương tiện nào được tạo ra."}
    with pytest.raises(UpstreamRefused) as error:
        await driver._settle_text_only(tab, state, "video", ctx)
    assert error.value.code == "upstream_quota_exhausted"
    assert error.value.provider_code == "weekly_limit_exceeded"
    assert error.value.cooldown_until is not None and error.value.cooldown_until > time.time() + 2 * 86400


@pytest.mark.parametrize("reply", [
    "Weekly limit reached. Resets Dec 28",
    "You’re out of credits.",
    "Sorry, you have hit your limit for this week.",
    "I couldn't generate the video because you've reached your weekly limit.",
    "Bạn đã hết lượt tạo video hôm nay.",
    "Tài khoản đã dùng hết hạn mức tuần này.",
])
def test_account_limit_notices(reply):
    assert account_limit(reply)
    assert text_failure(reply, kind="video").code == "upstream_quota_exhausted"


@pytest.mark.parametrize("reply", [
    "The clip was cut because of the 10 second limit reached earlier.",
    "I hit the limit of characters in your script; what should I do?",
    "You've reached the limit of 4 images per request.",
    "You've reached the character limit for this prompt.",
    "If you've reached your usage limit, wait until it resets.",
    "You haven't reached your weekly limit.",
    'Here is the poster with the text "Weekly limit reached" on it.',
    "Weekly limit resets on Dec 30",
    "Prompt vượt giới hạn 500 ký tự.",
    "Bạn chưa hết hạn mức.",
    "Error code: rate_limit_exceeded",
    "Error code: token_limit_exceeded",
    "Some services stop you after a while. " * 15 + "You've reached your usage limit.",
])
def test_other_mentions_of_a_limit_do_not_hide_the_account(reply):
    assert account_limit(reply) is None
    for kind in ("image", "video"):
        error = text_failure(reply, kind=kind)
        assert error is None or error.code != "upstream_quota_exhausted"


def test_limit_on_the_page_has_to_be_a_line_of_its_own():
    prompt = "Draw a sign: you've reached your weekly limit, resets Mar 3\nSettings\nWeekly limit resets on Dec 30"
    assert page_limit(prompt) is None
    notice = page_limit(f"Trip on May 5\n{prompt}\nYou've reached your weekly limit.\nResets in 2 days")
    assert notice == "You've reached your weekly limit.\nResets in 2 days"
    assert limit_reset(notice, now=1000.0) == 1000.0 + 2 * 86400


def test_reset_ignores_other_dates():
    text = "You've reached your weekly limit.\nVideo of the May 5 parade"
    assert limit_reset(text, now=1000.0) == 1000.0 + 6 * 3600
    assert limit_reset("You're out of credits. Video of May 5") is None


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
