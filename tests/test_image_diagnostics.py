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


@pytest.mark.parametrize(("reply", "stated"), [
    ("You've reached your weekly limit. Weekly limit resets in 2 days.", True),
    ("Tài khoản đã đạt giới hạn hàng tuần, đặt lại sau 12 giờ.", True),
    ("Error code: weekly_limit_exceeded. No video was produced.", False),
])
def test_weekly_limit_detected_with_cooldown(reply, stated):
    import time
    now = time.time()
    error = text_failure(reply, kind="video")
    assert error is not None
    assert error.code == "upstream_quota_exhausted"
    assert (error.cooldown_until is not None and error.cooldown_until > now + 1800) if stated \
        else error.cooldown_until is None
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
    assert limit_reset(text, now=1000.0) is None  # unknown stays unknown: the pool picks the time
    assert limit_reset("You're out of credits. Video of May 5") is None


@pytest.mark.parametrize("reply", [
    "Đang tạo video từ 3 ảnh tham chiếu bạn đã gửi.",
    "I'll generate your video using the reference images you uploaded.",
    "Started generating your 10-second video from the provided reference photos, please wait.",
    "Đã nhận các ảnh tham chiếu bạn gửi, đang xử lý video, vui lòng chờ một chút.",
])
def test_in_progress_and_confirmed_refs_do_not_fail_early(reply):
    assert text_failure(reply, kind="video") is None


async def test_subagent_working_blocks_premature_text_failure():
    import time
    from muse2api.drivers.browser.driver import BrowserDriver

    ctx = {"base_count": 0, "text_done_at": time.monotonic() - 20.0, "grace": 240.0, "asked": False, "denied": False}
    state = {
        "agentCount": 1,
        "generating": False,
        "subagentWorking": True,
        "lastText": "Tạo video thất bại, đang thử lại...",
    }
    action, payload = await BrowserDriver._settle_text_only(None, None, state, "video", ctx)
    assert action == "continue" and payload is None
    assert ctx["text_done_at"] is None


@pytest.mark.parametrize(("reply", "stated"), [
    ("You've reached your weekly video limit. Resets in 2 days.", True),
    ("Weekly video generation limit reached. Try again in 48 hours.", True),
    ("Không thể tạo video vì đã đạt giới hạn tạo video tuần này.", False),
    ("Tạo video thất bại: đã đạt giới hạn tạo video hàng tuần.", False),
    ("Error code: weekly_video_limit_exceeded", False),
])
def test_weekly_video_limit_detected_and_cools_down(reply, stated):
    import time

    now = time.time()
    error = text_failure(reply, kind="video")
    assert error is not None
    assert error.code == "upstream_quota_exhausted"
    assert (error.cooldown_until is not None and error.cooldown_until > now + 1800) if stated \
        else error.cooldown_until is None
    assert "giới hạn tuần" in error.message.lower()


def test_page_limit_accepts_prefixed_modal_error_line():
    notice = page_limit("Task details\nError: You've reached your weekly video limit.\nResets in 2 days")
    assert notice is not None
    assert "weekly video limit" in notice.lower()
    assert limit_reset(notice, now=1000.0) == 1000.0 + 2 * 86400


def test_video_failure_preserves_muse_reply_detail_without_error_code():
    reply = "Video generation failed because the render worker timed out on frame 42."
    error = text_failure(reply, kind="video")
    assert error is not None
    assert error.code == "video_not_generated"
    assert "Muse:" in error.message
    assert "render worker timed out on frame 42" in error.message


async def test_text_only_fallback_enriches_weekly_video_limit_from_modal():
    import time
    from types import SimpleNamespace

    from muse2api.drivers.browser import dom
    from muse2api.drivers.browser.driver import BrowserDriver

    class _FakeSession:
        async def evaluate(self, script, **kwargs):
            if script == dom.LAST_BUBBLE_MEDIA:
                return {"links": []}
            return "Task failed\nError: You've reached your weekly video limit.\nResets in 3 days."

    driver = BrowserDriver.__new__(BrowserDriver)
    tab = SimpleNamespace(session=_FakeSession())
    ctx = {"base_count": 0, "text_done_at": time.monotonic() - 100.0, "grace": 90.0, "asked": True, "denied": False}
    state = {"agentCount": 1, "generating": False, "lastText": "Xin lỗi, hiện tại chưa có kết quả."}
    with pytest.raises(UpstreamRefused) as error:
        await driver._settle_text_only(tab, state, "video", ctx)
    assert error.value.code == "upstream_quota_exhausted"
    assert error.value.cooldown_until is not None and error.value.cooldown_until > time.time() + 2 * 86400


def test_error_report_classifies_quota_refusal_as_quota():
    from muse2api.services.error_report import category

    err = UpstreamRefused("Tài khoản đã đạt giới hạn tuần", code="upstream_quota_exhausted")
    assert category(err) == "quota"


def test_muse_7day_video_daily_budget_exhausted_modal_and_text():
    modal_text = (
        "Tạo video mèo thất bại do vượt giới hạn\n"
        "Yêu cầu tạo video mèo bằng media.generate_single_video đã thất bại với mã lỗi "
        "video_daily_budget_exhausted (403).\n"
        "Kết quả trả về:\n"
        "• ok: false\n"
        "• video_limit_reached: true\n"
        '• error_message: "Your video limit for the last 7 days has been reached. Please try again later."\n'
        "• bytes: 0\n"
        "Không có file phương tiện nào được tạo; giới hạn video 7 ngày đã hết và cần thử lại sau."
    )
    err = text_failure(modal_text, kind="video")
    assert err is not None
    assert err.code == "upstream_quota_exhausted"
    assert err.provider_code == "video_daily_budget_exhausted"
    assert err.cooldown_until is None
    assert "video_daily_budget_exhausted" in err.message
    assert "Your video limit for the last 7 days has been reached" in err.message

    # Also detect when only the English or Vietnamese 7-day sentence appears without error code.
    for short_reply in (
        "Your video limit for the last 7 days has been reached. Please try again later.",
        "No video was produced — generation is blocked by the 7-day video limit, so there's no MP4 to attach yet.",
        (
            "No video was produced — generation is still blocked by the 7-day video limit, "
            "so there's no MP4 to attach yet. " + ("Extra saved brief details for later retry. " * 15)
        ),
        "Không có file phương tiện nào được tạo; giới hạn video 7 ngày đã hết và cần thử lại sau.",
        "ok: false\nvideo_limit_reached: true",
    ):
        short_err = text_failure(short_reply, kind="video")
        assert short_err is not None
        assert short_err.code == "upstream_quota_exhausted"
        assert short_err.cooldown_until is None
        assert short_err.provider_code == "weekly_limit"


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


@pytest.mark.parametrize(("reply", "kind", "expected_provider_code"), [
    (
        "The realistic croissant video was not created this time because the video service was "
        "overloaded, so no new video was produced. You can try recreating it again right away.",
        "video",
        "service_overloaded",
    ),
    (
        "Complete\nRecreate realistic video\nStarted\n"
        "Launched subagent to recreate realistic video\n"
        "SUBAGENT 01\nFailed to generate croissant video\nSummary\n"
        "The realistic croissant video was not created this time because the video service was "
        "overloaded, so no new video was produced. You can try recreating it again right away.",
        "video",
        "service_overloaded",
    ),
    (
        "Dịch vụ tạo video hiện đang quá tải, không có video mới nào được tạo ra.",
        "video",
        "service_overloaded",
    ),
    (
        "Failed to generate video\nError code: model_overloaded\nStatus: 503",
        "video",
        "model_overloaded",
    ),
    (
        "Failed to generate single video\n"
        "Attempted to generate a single video via media.generate_single_video for the "
        "pick-and-return rally. The generation failed with error code model_overloaded "
        '(status 500): "Video generation is busy right now. Try again in a few minutes." '
        "No video output was returned.",
        "video",
        "model_overloaded",
    ),
    (
        "Video generation is busy right now. Try again in a few minutes — "
        "please send the reference image again if you start a new thread.",
        "video",
        "service_overloaded",
    ),
    (
        "The generation just failed with the video service unavailable, so nothing was created.",
        "video",
        "service_overloaded",
    ),
    (
        "The image service is temporarily overloaded, so no new image was produced.",
        "image",
        "service_overloaded",
    ),
])
def test_muse_service_overloaded_detected_without_account_cooldown(reply, kind, expected_provider_code):
    error = text_failure(reply, kind=kind)
    assert error is not None
    assert error.code == "upstream_overloaded"
    assert error.provider_code == expected_provider_code
    assert not error.retryable
    assert error.cooldown_until is None
    assert "quá tải" in error.message.lower()


def test_generic_video_not_created_without_overload_still_fails_fast():
    for reply in (
        "The realistic croissant video was not created this time, so no new video was produced.",
        "Failed to generate croissant video.",
    ):
        error = text_failure(reply, kind="video")
        assert error is not None
        assert error.code == "video_not_generated"
        assert not error.retryable


async def test_video_overloaded_enriched_from_modal_dom():
    import time
    from types import SimpleNamespace

    from muse2api.drivers.browser.driver import BrowserDriver

    class _FakeSession:
        async def evaluate(self, script, **kwargs):
            return (
                "Complete\nRecreate realistic video\n"
                "SUBAGENT 01\nFailed to generate croissant video\n"
                "Summary\nThe realistic croissant video was not created this time because the "
                "video service was overloaded, so no new video was produced. You can try "
                "recreating it again right away."
            )

    driver = BrowserDriver.__new__(BrowserDriver)
    tab = SimpleNamespace(session=_FakeSession())
    ctx = {"base_count": 0, "text_done_at": time.monotonic() - 4.0, "grace": 240.0, "asked": False, "denied": False}
    state = {"agentCount": 1, "generating": False, "lastText": "Failed to generate croissant video."}
    with pytest.raises(UpstreamRefused) as error:
        await driver._settle_text_only(tab, state, "video", ctx)
    assert error.value.code == "upstream_overloaded"
    assert error.value.provider_code == "service_overloaded"
    assert error.value.cooldown_until is None
    assert not ctx["asked"]


def test_error_report_classifies_overloaded_as_overloaded(tmp_path):
    from muse2api.accounts.model import Account, AccountStatus
    from muse2api.services.error_report import ErrorReport, category

    err = UpstreamRefused(
        "Dịch vụ tạo video của Muse AI đang quá tải.",
        code="upstream_overloaded",
        provider_code="service_overloaded",
    )
    assert category(err) == "overloaded"

    acc = Account(id="acc-1", label="Muse #1", status=AccountStatus.ACTIVE)
    report = ErrorReport(tmp_path / "errors.json")
    report.error("muse", acc, err)
    rows = report.rows()
    assert len(rows) == 1
    assert rows[0]["category"] == "overloaded"
    assert rows[0]["code"] == "upstream_overloaded"
    assert rows[0]["until"] is None
