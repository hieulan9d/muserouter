"""Which error a reply of Muse becomes, and that the client gets Muse's own words."""

from __future__ import annotations

import time
from types import SimpleNamespace

import pytest

from muse2api.core.image_checks import account_limit, limit_reset, quota_failure, text_failure
from muse2api.drivers.browser.driver import BrowserDriver
from muse2api.errors import UpstreamError, UpstreamQuotaError, UpstreamRefused

QUOTA = "upstream_quota_exhausted"
BUSY = "upstream_overloaded"


@pytest.mark.parametrize("reply", [
    "Sorry, I can't create the video right now - weekly video limit reached.",
    "I couldn't render it, weekly video limit reached.",
    "I can't because you've reached your weekly video limit.",
    "I'll retry it when I can — the weekly video limit has been reached.",
    "No video was produced — generation is blocked by the 7-day video limit, so there's no MP4 to attach yet. "
    "I saved the exact 3s 9:16 brief.",
    "No video was produced — generation is still blocked by the 7-day video limit, so there's no MP4 to attach yet.",
    "Still no MP4 — the 7-day video limit blocked this retry too, so the full 3-second clip is missing.",
    "No MP4 was produced — the weekly video generation limit is exhausted, so the clip couldn’t be rendered. "
    "I’ve saved the brief and a 9:16 keyframe so it can be rendered as specified once the limit resets.",
    "No playable video was produced — the weekly video limit has been reached. The brief is preserved for retry "
    "once the limit resets; the reset time is unknown.",
    "No final video file was produced — the weekly video limit for the last 7 days has been reached. "
    "Your prompt and reference are saved.",
    "We hit the weekly video limit, please upload the reference image again later.",
    "The server is busy and you've reached your weekly video limit.",
    "I can't create this, it is against our content policy, and the weekly video limit is exhausted.",
    "Không tạo được video: bị chặn bởi giới hạn video 7 ngày.",
    "Giới hạn video 7 ngày đã đạt, bạn gửi lại ảnh tham chiếu sau nhé.",
    'Status: 403\nMessage: "Your video limit for the last 7 days has been reached."\nNo video was produced.',
])
def test_weekly_limit(reply):
    error = text_failure(reply, kind="video")
    assert error is not None and error.code == QUOTA
    assert error.provider_code == "weekly_limit"
    assert error.cooldown_until is None  # no time is stated, so none is made up
    assert error.muse_message and error.muse_message[:20] == " ".join(reply.split())[:20]
    assert error.retryable and error.acceptance == "not_created"


@pytest.mark.parametrize(("reply", "code"), [
    ("You're out of credits.", "quota_exceeded"),
    ("You're out of credits. The clip was about 7 days in Hue.", "quota_exceeded"),
    ("Error code: video_daily_budget_exhausted. No video was produced.", "video_daily_budget_exhausted"),
    ("Error code: integrity_check_failed. You've reached your weekly limit.", "weekly_limit"),
])
def test_quota_provider_code(reply, code):
    error = text_failure(reply, kind="video")
    assert error is not None and (error.code, error.provider_code) == (QUOTA, code)


@pytest.mark.parametrize("reply", [
    "You have not reached your limit.",
    "It's not that you've reached your weekly limit.",
    "I don't think you've reached your weekly limit.",
    "There is no sign that you've reached your weekly limit.",
    "I can't tell whether you've reached your weekly limit.",
    "Once your weekly limit is reached, generation stops.",
    "If you've reached your usage limit, wait.",
    "The weekly video limit blocks generation when you make too many clips?",
    "Không phải do đã hết hạn mức.",
    "Giới hạn video 7 ngày vẫn chưa hết.",
    "You hit the daily limit of 4 images per request.",
])
def test_no_limit(reply):
    assert account_limit(reply) is None


@pytest.mark.parametrize("reply", [
    "Muse đang quá tải, vui lòng thử lại sau.",
    "Hiện rất đông người dùng, thử lại sau nhé.",
    "Hệ thống đang rất bận. Bạn vui lòng chờ một chút rồi thử lại.",
    "Lượng truy cập đang quá cao, không thể tạo video lúc này.",
    "We're experiencing high demand right now. Please try again in a few minutes.",
    "I couldn't generate the video due to high demand.",
    "The video generator is at capacity, try again later.",
    "We're currently at full capacity. Please try again soon.",
    "Servers are busy. Please upload the reference image again later.",
    "Muse is overloaded, so no video was produced.",
    "Too many requests right now, try again shortly.",
])
def test_overloaded(reply):
    for kind in ("video", "image"):
        error = text_failure(reply, kind=kind)
        assert error is not None and error.code == BUSY, kind
        assert not error.retryable and error.cooldown_until is None
        assert error.provider_code == "service_overloaded" and error.muse_message == reply


@pytest.mark.parametrize("reply", [
    "Please wait, generating your video.",
    "There's no video to attach yet, the generation is still in progress.",
    "High demand right now, your video is still in progress, please wait.",
    "The server was busy, so I'm retrying now.",
    "Video generation failed once, retrying now.",
    "Here's your video! Note that you've now reached your weekly limit.",
    "Your video is ready. Servers are busy, so try again later for a second one.",
    "Here's your video of an overloaded truck. Please upload a reference image if you want another face.",
    "Đây là video của bạn. Bạn đã hết lượt tạo video tuần này.",
    "What is the weekly video limit? It is how many clips an account may make in a week.",
    "Generating your video of a stadium at full capacity without changing the reference image.",
    "No reference image was provided, so I'll design the character myself.",
])
def test_progress_and_delivered_replies_are_left_alone(reply):
    assert text_failure(reply, kind="video") is None


@pytest.mark.parametrize("reply", [
    'Failed to generate the video "the server is overloaded, you\'ve reached your weekly limit".',
    "Failed to generate the video of a stadium at full capacity.",
    "Video generation failed while animating the subject without changing the reference image.",
    "Video generation failed: the render worker timed out. Please upload the reference image again later.",
    "Video generation failed. Please upload the reference image and retry.",
    "Error code: integrity_check_failed. Please upload the reference image.",
    "I can't generate this video because an internal error occurred.",
])
def test_explicit_failure_is_not_a_missing_picture(reply):
    error = text_failure(reply, kind="video")
    assert error is not None and error.code == "video_not_generated"
    assert error.muse_message


@pytest.mark.parametrize("reply", [
    "I need the reference image, so I couldn't generate the video.",
    "I couldn't generate the video because the reference image is missing.",
    "I can't generate this video without the reference image.",
    "I didn't receive the reference image. Please upload it again.",
    "No video was produced. No reference image was attached.",
    "Could you upload the original photo so I can start?",
    "Mình chưa nhận được ảnh tham chiếu, bạn gửi lại giúp mình nhé.",
    "Chưa tạo được video vì thiếu ảnh mẫu.",
])
def test_missing_picture(reply):
    error = text_failure(reply, kind="video")
    assert error is not None and error.code == "missing_reference"
    assert reply in error.message and error.muse_message == reply
    # The pictures were sent, so the customer did not forget them.
    for kind in ("video", "image"):
        sent = text_failure(reply, kind=kind, refs=2)
        assert sent is not None and sent.code == f"{kind}_not_generated"
        assert reply in sent.message


def test_content_refusal_after_limit_and_overload():
    error = text_failure("I can't create this video, it violates our policy.", kind="video")
    assert error is not None and error.code == "content_refused" and error.muse_message


@pytest.mark.parametrize("reply", [
    "You've reached your weekly video limit. The video was submitted, but its result couldn't be confirmed.",
    "You've reached your weekly video limit. I'm retrying the generation now.",
    "You've reached your weekly video limit. Only 1 of 3 videos is there.",
])
def test_open_outcome_is_never_sent_to_another_account(reply):
    error = text_failure(reply, kind="video")
    assert error is not None and error.code == QUOTA
    assert not error.retryable and error.acceptance is None


def test_unconfirmed_result_beats_overload():
    error = text_failure("The server was overloaded. The video was submitted, but its result couldn't be confirmed.",
                         kind="video")
    assert error is not None and error.code == "video_outcome_unknown" and error.acceptance is None


def test_reset_time_is_only_what_the_text_says():
    now = 1_798_000_000.0  # 2026-12-23
    assert limit_reset("Weekly limit reached. Try again in 3 days.", now=now) == now + 3 * 86400
    stated = limit_reset("Weekly limit reached. Resets Dec 28.", now=now)
    assert stated is not None and now + 4 * 86400 < stated < now + 7 * 86400
    for text in ("Weekly limit reached.", "Weekly limit reached on Dec 20, try again later.",
                 "Weekly limit reached. Try again after the reset. It was Dec 20.", ""):
        assert limit_reset(text, now=now) is None
    assert quota_failure("Weekly limit reached.", now=now).cooldown_until is None


def test_muse_message_is_one_short_line():
    error = UpstreamRefused("x", muse_message="a\n\n b " + "c" * 500)
    words = error.to_body()["error"]["muse_message"]
    assert words.startswith("a b c") and len(words) == 300
    assert "muse_message" not in UpstreamRefused("x").to_body()["error"]


def _ctx(**fields):
    return {"base_count": 0, "text_done_at": time.monotonic() - 300, "grace": 240.0, "asked": False,
            "denied": False, **fields}


def _tab(modal="", *, quota_note=""):
    async def evaluate(script, **kwargs):
        return modal

    return SimpleNamespace(session=SimpleNamespace(evaluate=evaluate), quota_note=quota_note)


async def _settle(text, *, modal="", **ctx):
    driver = BrowserDriver.__new__(BrowserDriver)
    with pytest.raises(UpstreamRefused) as error:
        await driver._settle_text_only(_tab(modal), {"agentCount": 1, "lastText": text}, "video", _ctx(**ctx))
    return error.value


async def test_driver_tells_that_sent_pictures_were_not_forgotten():
    assert (await _settle("I need the reference image.", refs=1)).code == "video_not_generated"
    assert (await _settle("I need the reference image.")).code == "missing_reference"


async def test_limit_after_asking_for_the_file_is_not_sent_elsewhere():
    """The first reply may have left a finished video in the workspace."""
    limit = "You've reached your weekly video limit."
    error = await _settle(limit, asked=True)
    assert error.code == QUOTA and not error.retryable and error.acceptance is None
    error = await _settle(f"No video was produced. {limit}", asked=True)
    assert error.retryable and error.acceptance == "not_created"


async def test_dialog_adds_code_and_time_but_keeps_the_reply():
    error = await _settle("You've reached your weekly video limit.",
                          modal="prompt text\nError code: weekly_video_limit_exceeded\nResets in 2 days")
    assert (error.code, error.provider_code) == (QUOTA, "weekly_video_limit_exceeded")
    assert error.cooldown_until == pytest.approx(time.time() + 2 * 86400, abs=60)
    assert error.muse_message == "You've reached your weekly video limit."

    error = await _settle("You've reached your weekly video limit.", modal="Error code: integrity_check_failed")
    assert (error.code, error.provider_code) == (QUOTA, "weekly_limit")

    error = await _settle("No video was produced.", modal="the prompt\nYou've reached your weekly video limit.")
    assert error.code == QUOTA and error.retryable and error.muse_message == "No video was produced."

    error = await _settle("The video was submitted, but its result couldn't be confirmed.",
                          modal="You've reached your weekly video limit.")
    assert error.code == QUOTA and not error.retryable and error.acceptance is None


async def test_promised_video_that_never_came_still_reports_the_limit(monkeypatch):
    monkeypatch.setattr(BrowserDriver, "_text_only_action", lambda *a, **k: _refuse())
    error = await _settle("Here's your video! You've now reached your weekly limit.", asked=True)
    assert error.code == QUOTA
    assert not error.retryable and error.acceptance is None


async def _refuse():
    return "refuse", "text"


async def test_limit_reply_while_waiting_is_classified_not_unknown():
    """``_state`` reports the limit itself; for media that used to end as "submission unknown"."""
    reply = "You've reached your weekly video limit."
    state = {"agentCount": 1, "lastText": reply, "tail": reply, "generating": False, "attachments": []}

    async def evaluate(script, **kwargs):
        from muse2api.drivers.browser import dom

        return dict(state) if script == dom.CHAT_STATE else ""

    tab = SimpleNamespace(session=SimpleNamespace(evaluate=evaluate), quota_note="", stale=False)
    driver = BrowserDriver.__new__(BrowserDriver)
    with pytest.raises(UpstreamQuotaError) as chat:
        await driver._state(tab)
    assert chat.value.provider_code == "weekly_limit"
    with pytest.raises(UpstreamRefused) as error:
        await driver._wait_media(tab, {"agentCount": 0}, "video", 30, on_progress=None, cancel=None)
    assert error.value.code == QUOTA and error.value.acceptance == "not_created"


# ---------------------------------------------------------------- gateway and tasks
ROUTES = {
    "video": ("/v1/videos", {"prompt": "a red boat"}),
    "image": ("/v1/images/generations", {"prompt": "a red boat", "async": True}),
}


def _accounts(client, count):
    for i in range(count):
        made = client.post("/admin/accounts", headers={"Authorization": "Bearer admin-key"}, json={
            "label": f"a{i}", "cookies": {"hatch_sess": "a", "hatch_native_auth_device": "b"}})
        assert made.status_code == 200, made.text


def _run_job(client, auth, monkeypatch, kind, outcomes):
    """Run one job in which each send ends with the next of ``outcomes``."""
    from muse2api.services.tasks import note_media_phase

    services = client.app.state.services
    original = getattr(services.driver, f"generate_{kind}")
    used = []

    async def generate(account, req):
        used.append(account.id)
        note_media_phase(phase="dispatching", dispatchAt=len(used))
        outcome = outcomes[len(used) - 1]
        if outcome is not None:
            raise outcome
        return await original(account, req)

    monkeypatch.setattr(services.driver, f"generate_{kind}", generate)
    route, body = ROUTES[kind]
    job = client.post(route, headers=auth, json=body)
    assert job.status_code in (200, 202), job.text
    for _ in range(200):
        task = client.get(f"{route}/{job.json()['id']}", headers=auth).json()
        if task["status"] not in ("queued", "running"):
            return task, used
        time.sleep(0.05)
    raise AssertionError("task did not finish")


@pytest.mark.parametrize("kind", ["video", "image"])
def test_quota_moves_to_another_account(client, auth, monkeypatch, kind):
    _accounts(client, 2)
    limit = text_failure("You've reached your weekly video limit.", kind=kind)
    task, used = _run_job(client, auth, monkeypatch, kind, [limit, None])
    assert task["status"] == "succeeded", task
    assert len(used) == 2 and used[0] != used[1]


@pytest.mark.parametrize("kind", ["video", "image"])
@pytest.mark.parametrize(("reply", "code"), [
    ("You've reached your weekly video limit. I'm retrying the generation now.", QUOTA),
    ("Muse is overloaded, try again later.", BUSY),
    ("I need the reference image.", "missing_reference"),
])
def test_other_refusals_stay_on_one_account(client, auth, monkeypatch, kind, reply, code):
    _accounts(client, 2)
    task, used = _run_job(client, auth, monkeypatch, kind, [text_failure(reply, kind=kind), None])
    assert task["status"] == "failed" and len(used) == 1
    assert task["error"]["muse_message"] == reply
    settled = code != QUOTA
    assert task["error"]["code"] == (code if settled else "media_submission_unknown")
    assert task["error"]["acceptance"] == ("not_created" if settled else "unknown")


@pytest.mark.parametrize("kind", ["video", "image"])
def test_unknown_second_send_is_not_sent_a_third_time(client, auth, monkeypatch, kind):
    _accounts(client, 3)
    limit = text_failure("You've reached your weekly video limit.", kind=kind)
    lost = UpstreamError("proxy", code="upstream_proxy_failed")
    task, used = _run_job(client, auth, monkeypatch, kind, [limit, lost, None])
    assert len(used) == 2
    assert task["error"]["code"] == "media_submission_unknown"


@pytest.mark.parametrize("kind", ["video", "image"])
async def test_last_account_reports_the_limit_and_it_is_persisted(client, auth, monkeypatch, kind):
    from muse2api.services.tasks import TaskManager

    _accounts(client, 1)
    reply = "You've reached your weekly video limit."
    task, used = _run_job(client, auth, monkeypatch, kind, [text_failure(reply, kind=kind)])
    assert len(used) == 1
    error = task["error"]
    assert (error["code"], error["providerCode"], error["muse_message"]) == (QUOTA, "weekly_limit", reply)
    assert error["acceptance"] == "not_created" and reply in error["message"]

    reloaded = TaskManager(client.app.state.services.tasks.path)
    await reloaded.load()
    try:
        saved = reloaded.get_for_api(task["id"])
        assert saved is not None and saved.error == error
    finally:
        await reloaded.shutdown()


def test_image_quota_error_keeps_its_cause(client, auth, monkeypatch):
    _accounts(client, 1)
    quota = UpstreamQuotaError("internal", provider_code="weekly_limit", cooldown_until=5.0,
                               muse_message="Weekly limit reached.")
    monkeypatch.setattr(client.app.state.services.driver, "generate_image", _raiser(quota))
    body = client.post("/v1/images/generations", headers=auth, json={"prompt": "a red boat"}).json()["error"]
    assert body["providerCode"] == "weekly_limit" and body["muse_message"] == "Weekly limit reached."


def _raiser(error):
    async def fail(*args):
        raise error
    return fail
