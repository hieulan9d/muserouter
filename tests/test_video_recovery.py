from __future__ import annotations

import asyncio
import json
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from muse2api.accounts import AccountPool, JsonAccountStore
from muse2api.accounts.keepalive import renew_account
from muse2api.accounts.model import Account, AccountStatus
from muse2api.accounts.video_recovery import (
    MAX_FAILED_CHECKS,
    RETRY_S,
    SCAN_GAP_S,
    VIDEO_RECOVERY_BUFFER_S,
    VIDEO_RECOVERY_PROMPT,
    apply_video_recovery,
    check_account_video_recovery,
    is_quota_limited,
    parse_video_recovery_reply,
    video_recovery_tick,
)
from muse2api.errors import (
    Conflict,
    NoAccountAvailable,
    UpstreamError,
    UpstreamQuotaError,
    UpstreamRefused,
)

VN_TZ = timezone(timedelta(hours=7))


def test_parse_real_vietnamese_muse_reply():
    now = datetime(2026, 12, 30, 7, 57, tzinfo=VN_TZ).timestamp()
    reply = (
        "Video đầu tiên trong cửa sổ hạn mức 7 ngày trượt hiện tại là video review UGC "
        "ly giữ nhiệt xanh bơ 900ml, dài 15 giây, tạo lúc 12:26 ngày 23/12/2026 giờ Việt Nam.\n\n"
        "Đó là video đầu tiên trong 15 video tạo thành công từ 23–27/12 trước khi hệ thống "
        "bắt đầu chặn vào ngày 27/12. Mình suy ra từ lịch sử tạo video vì hệ thống không hiển thị "
        "sổ hạn mức chính thức.\n\n"
        "Nếu hạn mức tính đúng 7×24 giờ trượt, video này sẽ ra khỏi cửa sổ sau 12:26 hôm nay, 30/12, "
        "nên có thể có lại một lượt tạo sau mốc đó."
    )
    parsed = parse_video_recovery_reply(reply, now=now)
    expected_first = datetime(2026, 12, 23, 12, 26, tzinfo=VN_TZ).timestamp()
    expected_recover = datetime(2026, 12, 30, 12, 26, tzinfo=VN_TZ).timestamp()
    assert parsed["found"] is True
    assert parsed["first_video_at"] == pytest.approx(expected_first, abs=1)
    assert parsed["recover_at"] == pytest.approx(expected_recover, abs=1)
    assert parsed["remaining_seconds"] == 4 * 3600 + 29 * 60
    assert parsed["already_recovered"] is False
    assert parsed["video_count"] == 15


def test_parse_iso_and_english_replies():
    now = datetime(2026, 12, 30, 8, 0, tzinfo=VN_TZ).timestamp()
    iso_reply = (
        "Video đầu tiên tạo lúc 2026-12-24 15:10 (UTC+7). "
        "Dự kiến ra khỏi cửa sổ 7x24 giờ vào 2026-12-31 15:10."
    )
    p1 = parse_video_recovery_reply(iso_reply, now=now)
    assert p1["found"] is True
    assert p1["recover_at"] == pytest.approx(
        datetime(2026, 12, 31, 15, 10, tzinfo=VN_TZ).timestamp(), abs=1,
    )

    en_reply = "The first video in the rolling 7-day window was created on Dec 25, 2026 at 2:30 PM."
    p2 = parse_video_recovery_reply(en_reply, now=now)
    assert p2["found"] is True
    assert p2["recover_at"] == pytest.approx(
        datetime(2027, 1, 1, 14, 30, tzinfo=VN_TZ).timestamp(), abs=1,
    )

    no_vid = parse_video_recovery_reply("Không có video nào được tạo trong 7 ngày qua.", now=now)
    assert no_vid["found"] is False
    assert no_vid["no_videos"] is True
    assert no_vid["video_count"] == 0

    structured = parse_video_recovery_reply(
        "Số video 7 ngày: 4 video. Video đầu tiên tạo lúc 2026-12-26 09:15 (UTC+7).",
        now=now,
    )
    assert structured["found"] is True
    assert structured["video_count"] == 4


def test_apply_video_recovery_syncs_cooldown_and_clears_expired():
    now = datetime(2026, 12, 30, 8, 0, tzinfo=VN_TZ).timestamp()
    acc = Account(
        id="acc-1",
        label="Muse 1",
        status=AccountStatus.COOLING,
        cooldown_until=now + 6 * 3600,
        last_error="Tài khoản Muse AI đã đạt giới hạn tuần.",
    )
    assert is_quota_limited(acc, now=now) is True

    recover_ts = datetime(2026, 12, 30, 12, 26, tzinfo=VN_TZ).timestamp()
    rec = apply_video_recovery(
        acc,
        {"found": True, "first_video_at": recover_ts - 7 * 86400, "recover_at": recover_ts, "already_recovered": False},
        "Video đầu tạo lúc 12:26 ngày 23/12/2026.",
        now=now,
    )
    assert rec["found"] is True
    assert acc.status == AccountStatus.COOLING
    assert acc.cooldown_until == pytest.approx(recover_ts + VIDEO_RECOVERY_BUFFER_S, abs=1)

    # Once the rolling 7-day window has already passed, cooldown is cleared.
    later = recover_ts + 600
    apply_video_recovery(
        acc,
        {"found": True, "first_video_at": recover_ts - 7 * 86400, "recover_at": recover_ts, "already_recovered": True},
        "Mốc 7 ngày đã qua.",
        now=later,
    )
    assert acc.status == AccountStatus.ACTIVE
    assert acc.cooldown_until == 0.0
    assert acc.last_error is None


def test_apply_video_recovery_does_not_cooldown_active_account():
    now = datetime(2026, 12, 30, 8, 0, tzinfo=VN_TZ).timestamp()
    acc = Account(id="acc-active", label="Muse Active", status=AccountStatus.ACTIVE)
    recover_ts = datetime(2026, 12, 31, 10, 0, tzinfo=VN_TZ).timestamp()
    rec = apply_video_recovery(
        acc,
        {
            "found": True,
            "first_video_at": recover_ts - 7 * 86400,
            "recover_at": recover_ts,
            "already_recovered": False,
            "video_count": 3,
        },
        "Số video 7 ngày: 3 video. Video đầu tạo lúc 2026-12-24 10:00.",
        now=now,
    )
    assert rec["found"] is True
    assert rec["video_count"] == 3
    assert rec["cooldown_synced"] is False
    assert acc.status == AccountStatus.ACTIVE
    assert acc.cooldown_until == 0.0
    assert acc.last_error is None


def test_admin_video_recovery_single_and_bulk(client, admin, monkeypatch):
    services = client.app.state.services
    created = client.post(
        "/admin/accounts",
        headers=admin,
        json={"label": "Muse Quota 1", "cookies": {"hatch_sess": "sess-1"}},
    )
    assert created.status_code in (200, 201)
    acc = services.pool.all()[0]
    now = time.time()
    target_first = datetime.fromtimestamp(now - 6 * 86400, tz=VN_TZ)
    expected_recover = target_first + timedelta(days=7)

    acc.status = AccountStatus.COOLING
    acc.cooldown_until = now + 3 * 3600
    acc.last_error = "Tài khoản Muse AI đã đạt giới hạn tuần (video_daily_budget_exhausted)."

    async def fake_chat(account, req):
        return (
            f"Video đầu tiên tạo lúc {target_first.strftime('%H:%M ngày %d/%m/%Y')} giờ Việt Nam. "
            f"Dự kiến ra khỏi cửa sổ sau {expected_recover.strftime('%Y-%m-%d %H:%M')}."
        )

    monkeypatch.setattr(services.driver, "chat_complete", fake_chat)

    res = client.post(f"/admin/accounts/{acc.id}/video-recovery", headers=admin)
    assert res.status_code == 200
    body = res.json()
    assert body["video_recovery"]["found"] is True
    assert body["status"] == "cooling"
    assert abs(body["cooldown_until"] - (expected_recover.timestamp() + VIDEO_RECOVERY_BUFFER_S)) < 120
    # Verify Live Monitor (Swarm) EventBus recorded the stream
    snap = services.events.snapshot()
    assert any(ev["account_id"] == acc.id and ev["type"] == "finished" and ev["status"] == "succeeded"
               for ev in snap["recent_events"])

    bulk = client.post("/admin/accounts/video-recovery", headers=admin)
    assert bulk.status_code == 200
    bulk_body = bulk.json()
    assert bulk_body["total"] == 1
    assert bulk_body["checked"] == 1
    assert bulk_body["found"] == 1


def test_dashboard_contains_compact_and_video_recovery_controls(client):
    html = client.get("/dashboard").text
    assert 'id="acc-compact-toggle"' in html
    assert 'id="acc-video-recovery-all"' in html
    assert 'data-act="card-collapse"' in html
    assert 'videorecovery' in html


def test_first_token_timeout_respects_active_generation():
    from muse2api.drivers.base import ChatRequest
    from muse2api.drivers.browser.driver import BrowserDriver
    from muse2api.errors import UpstreamTimeout

    driver = BrowserDriver.__new__(BrowserDriver)
    req = ChatRequest(prompt="test", model="muse-spark", timeout=150.0, first_token_timeout=75.0)
    # While Muse is visibly generating/running tools, do not fail at first_token_timeout.
    driver._enforce_stream_deadlines(req, 90.0, got_first=False, working=True)
    # When not working, first_token_timeout still fires.
    with pytest.raises(UpstreamTimeout, match="no first token"):
        driver._enforce_stream_deadlines(req, 90.0, got_first=False, working=False)
    # Overall timeout still fires even when working.
    with pytest.raises(UpstreamTimeout, match="assistant reply timed out"):
        driver._enforce_stream_deadlines(req, 151.0, got_first=False, working=True)


# ---------------------------------------------------------------- holds, with a fake clock
HOUR, DAY = 3600.0, 86400.0
START = datetime(2026, 12, 30, 8, 0, tzinfo=VN_TZ).timestamp()


def vn(ts):
    return datetime.fromtimestamp(ts, tz=VN_TZ).strftime("%Y-%m-%d %H:%M")


def answer(limited, first=None, recover=None, count=None):
    return json.dumps({"limited": limited, "video_count": count,
                       "first_video_at": first and vn(first),
                       "recover_at": vn(recover or first + 7 * DAY) if recover or first else None})


def quota(code="weekly_limit", until=None, text="the weekly video limit has been reached"):
    return UpstreamRefused(text, code="upstream_quota_exhausted", provider_code=code, cooldown_until=until)


class World:
    """A pool with a movable clock and a Muse whose chat replies are set by the test."""

    def __init__(self, path):
        self.now = START
        self.path = path
        self.asked = []
        self.reply = answer(False)
        self.driver = SimpleNamespace(chat_complete=self.chat)
        self.pool = self.new_pool()

    def new_pool(self):
        pool = AccountPool(JsonAccountStore(self.path), wall_time=lambda: self.now,
                           monotonic=lambda: self.now, acquire_timeout=0.2)
        pool.video_holds = True
        return pool

    async def chat(self, account, req):
        self.asked.append(account.id)
        reply = self.reply(account) if callable(self.reply) else self.reply
        if asyncio.iscoroutine(reply):
            reply = await reply
        if isinstance(reply, Exception):
            raise reply
        return reply

    async def add(self, *ids, asked=True):
        for i in ids:
            meta = {"video_asked_at": self.now} if asked else {}
            await self.pool.upsert(Account(id=i, cookies={"hatch_sess": "x"}, meta=meta))
        return self.pool.get(ids[0])

    async def job(self, acc, error=None, kind="video"):
        """One job of ``kind`` on ``acc``, ending in ``error``."""
        others = [a.id for a in self.pool.all() if a.id != acc.id]
        async with self.pool.lease(exclude=others, kind=kind) as lease:
            if error:
                lease.fail(error)

    async def tick(self):
        return await video_recovery_tick(self.pool, self.driver)

    def go(self, seconds):
        self.now += seconds


@pytest.fixture
def world(tmp_path):
    return World(tmp_path / "acc.json")


# ---- the reply
def test_prompt_demands_json_and_forbids_creating():
    assert "JSON" in VIDEO_RECOVERY_PROMPT and "KHÔNG tạo video" in VIDEO_RECOVERY_PROMPT
    parsed = parse_video_recovery_reply(VIDEO_RECOVERY_PROMPT[VIDEO_RECOVERY_PROMPT.rindex("{"):],
                                        now=datetime(2026, 1, 6, tzinfo=VN_TZ).timestamp())
    assert parsed["limited"] is False and parsed["video_count"] == 3 and parsed["first_told"]


@pytest.mark.parametrize("wrap", ["{}", "```json\n{}\n```", "Kết quả {{suy luận}}:\n{}\nChúc vui!"])
def test_json_reply(wrap):
    first = START - 2 * DAY
    p = parse_video_recovery_reply(wrap.format(answer(True, first, count=14)), now=START)
    assert (p["limited"], p["first_video_at"], p["recover_at"], p["video_count"]) == (
        True, first, first + 7 * DAY, 14)


def test_json_nulls_and_wrong_types():
    p = parse_video_recovery_reply(answer(None), now=START)
    assert p["limited"] is None and not p["found"] and p["video_count"] is None
    p = parse_video_recovery_reply('{"limited": 1, "video_count": "x", "first_video_at": 5}', now=START)
    assert p["limited"] is None and not p["found"]
    # No video at all contradicts "limited".
    assert parse_video_recovery_reply(answer(True, count=0), now=START)["limited"] is None


def test_dates_are_validated():
    first = START - 2 * DAY
    # recover_at does not fit: recomputed from the first video.
    p = parse_video_recovery_reply(answer(True, first, first + 3 * DAY), now=START)
    assert p["recover_at"] == first + 7 * DAY
    # Stale or future first video: rejected together with the recovery time that came with it.
    for bad in (START - 12 * DAY, START + 2 * DAY):
        p = parse_video_recovery_reply(answer(True, bad, START + DAY), now=START)
        assert not p["found"] and p["first_video_at"] is None
    # Only a recovery time.
    p = parse_video_recovery_reply(answer(None, None, START + DAY), now=START)
    assert p["first_video_at"] == START - 6 * DAY and p["first_told"] is False


@pytest.mark.parametrize("text", [
    "Video cũ nhất còn trong cửa sổ 7 ngày là **Clip mẫu 13s**. - Tạo: **2026-12-24 10:57** "
    "- Dự kiến ra khỏi cửa sổ 7×24 giờ: **2026-12-31 10:57**",
    "Clip mẫu, 12 giây — tạo **2026-12-24 10:57** (UTC+7); dự kiến ra khỏi cửa sổ sau **2026-12-31 10:57**.",
    "Clip mẫu. Tạo: 2026-12-24 10:57. Dự kiến ra khỏi cửa sổ: 2026-12-31 10:57.",
])
def test_prose_fallback(text):
    p = parse_video_recovery_reply(text, now=START)
    assert p["first_video_at"] == datetime(2026, 12, 24, 10, 57, tzinfo=VN_TZ).timestamp()
    assert p["recover_at"] == p["first_video_at"] + 7 * DAY and p["limited"] is None


def test_prose_ignores_a_date_without_context():
    p = parse_video_recovery_reply("Mình đã xem lịch sử đến 2026-12-25 09:00 và chưa chắc chắn.", now=START)
    assert not p["found"] and p["limited"] is None


# ---- a real quota error
async def test_error_with_reset_time_holds_until_then_and_needs_confirmation(world):
    acc = await world.add("a")
    until = START + 2 * DAY
    await world.job(acc, quota(until=until))
    assert acc.status == AccountStatus.COOLING and not acc.is_available(world.now)
    assert acc.cooldown_until == until + VIDEO_RECOVERY_BUFFER_S
    assert acc.video_hold["source"] == acc.video_hold["recover_source"] == "error"
    assert await world.tick() is None and not world.asked
    # Passing the time alone reopens nothing, and nobody waits for it in vain.
    world.go(2 * DAY + HOUR)
    assert not acc.is_available(world.now)
    with pytest.raises(NoAccountAvailable, match="cooling"):
        await world.pool.acquire()
    world.reply = answer(False, count=3)
    assert await world.tick() == "a"
    assert acc.status == AccountStatus.ACTIVE and acc.video_hold is None
    assert acc.cooldown_until == 0 and acc.last_error is None
    assert (await world.pool.acquire()) is acc


async def test_error_uses_a_known_recovery_time(world):
    acc = await world.add("a")
    first = START - 5 * DAY
    apply_video_recovery(acc, parse_video_recovery_reply(answer(False, first), now=START), "", now=START)
    assert acc.video_hold is None and acc.is_available(world.now)
    await world.job(acc, quota())
    assert acc.video_hold["recover_at"] == first + 7 * DAY
    assert await world.tick() is None


@pytest.mark.parametrize("limited", [True, False, None])
async def test_error_without_time_is_asked_within_minutes_and_chat_cannot_unhide(world, limited):
    acc = await world.add("a")
    acc.meta["video_recovery"] = {"found": True, "recover_at": START - DAY}  # stale
    await world.job(acc, quota())
    assert acc.video_hold["recover_at"] is None
    assert acc.video_hold["next_check_at"] - world.now <= 600
    first = START - 3 * DAY
    world.reply = answer(limited, first)
    world.go(600)
    assert await world.tick() == "a"
    assert not acc.is_available(world.now)
    assert acc.video_hold["recover_at"] == first + 7 * DAY and acc.video_hold["attempts"] == 0
    world.go(DAY)
    assert await world.tick() is None and len(world.asked) == 1


async def test_chat_cannot_move_or_lift_a_time_told_by_the_error(world):
    acc = await world.add("a")
    await world.job(acc, quota(until=START + 2 * DAY))
    for limited in (False, True, None):
        world.reply = answer(limited, START - DAY)
        await check_account_video_recovery(world.pool, world.driver, acc)  # by the admin
        assert acc.video_hold["recover_at"] == START + 2 * DAY and not acc.is_available(world.now)


@pytest.mark.parametrize("kind,error", [
    ("video", quota("daily_budget_exhausted", text="daily limit reached")),
    ("image", quota("quota_exceeded", text="out of images")),
    (None, UpstreamQuotaError("out of quota: weekly usage limit", provider_code="weekly_limit")),
])
async def test_other_quota_is_a_plain_cooldown(world, kind, error):
    acc = await world.add("a")
    await world.job(acc, error, kind)
    assert acc.video_hold is None and acc.cooldown_until == START + HOUR
    world.go(HOUR + 1)
    assert acc.is_available(world.now)


async def test_video_daily_budget_code_is_the_weekly_video_limit(world):
    acc = await world.add("a")
    await world.job(acc, quota("video_daily_budget_exhausted", text="blocked"))
    assert acc.video_hold is not None and acc.video_hold["recover_at"] is None


async def test_video_limit_met_in_a_chat_holds_too(world):
    acc = await world.add("a")
    await world.job(acc, quota(), kind=None)
    assert acc.video_hold is not None


async def test_without_a_checker_nothing_is_held(world):
    world.pool.video_holds = False
    acc = await world.add("a")
    await world.job(acc, quota())
    assert acc.video_hold is None and acc.status == AccountStatus.COOLING


# ---- reopening
async def test_still_limited_extends(world):
    acc = await world.add("a")
    await world.job(acc, quota(until=START + HOUR))
    world.go(2 * HOUR)
    first = world.now - 4 * DAY
    world.reply = answer(True, first)
    await world.tick()
    assert acc.video_hold["recover_at"] == pytest.approx(first + 7 * DAY, abs=60)
    assert acc.cooldown_until > world.now + 2 * DAY


@pytest.mark.parametrize("reply", [
    "Mình không chắc.", UpstreamError("timeout"), answer(None), answer(None, START - 20 * DAY)])
async def test_failed_confirmations_retry_then_open(world, reply):
    acc = await world.add("a")
    await world.job(acc, quota(until=START + HOUR))
    world.reply = reply
    world.go(2 * HOUR)
    for n in range(1, MAX_FAILED_CHECKS + 1):
        assert await world.tick() == "a"
        if n < MAX_FAILED_CHECKS:
            assert acc.video_hold["attempts"] == n and not acc.is_available(world.now)
            assert acc.cooldown_until == world.now + RETRY_S  # the dashboard shows the next check
            world.go(RETRY_S - 60)
            assert await world.tick() is None
            world.go(60)
    assert acc.video_hold is None and acc.is_available(world.now)
    # And a real error hides it again.
    await world.job(acc, quota())
    assert not acc.is_available(world.now)


async def test_unknown_window_opens_after_a_few_checks_not_before_six_hours(world):
    acc = await world.add("a")
    await world.job(acc, quota())
    world.reply = answer(None)
    while acc.video_hold:
        world.go(60)
        await world.tick()
    assert 6 * HOUR <= world.now - START <= 8 * HOUR and 3 <= len(world.asked) <= 6


async def test_limited_without_a_date_stays_hidden_but_not_forever(world):
    acc = await world.add("a")
    await world.job(acc, quota())
    world.reply = answer(True)
    while acc.video_hold:
        world.go(600)
        await world.tick()
    assert 7 * DAY <= world.now - START <= 8.1 * DAY and len(world.asked) < 40


async def test_hold_ends_even_if_the_account_can_never_be_asked(world):
    acc = await world.add("a")
    await world.job(acc, quota(until=START + HOUR))
    await world.pool.set_probe_paused(acc, True)
    world.go(HOUR + DAY)
    await world.tick()
    assert acc.video_hold is not None
    world.go(HOUR)
    await world.tick()
    assert acc.video_hold is None and acc.is_available(world.now) and not world.asked


async def test_extra_questions_by_the_admin_use_up_no_attempt(world):
    acc = await world.add("a")
    await world.job(acc, quota(until=START + HOUR))
    world.go(2 * HOUR)
    world.reply = answer(None)
    for _ in range(5):
        await check_account_video_recovery(world.pool, world.driver, acc)
    assert acc.video_hold["attempts"] == 1


async def test_success_renewal_login_and_probe_do_not_reopen(world):
    acc = await world.add("a")
    pool = world.pool
    await world.job(acc, quota(until=START + HOUR))
    world.go(2 * HOUR)
    async with pool.lease_account("a"):  # an admin test succeeds
        pass
    assert not acc.is_available(world.now)

    async def renew(_):
        return SimpleNamespace(ok=True, cookies={}, cookie_expires={}, meta={})

    assert (await renew_account(pool, SimpleNamespace(renew_session=renew), "a"))["ok"]
    assert acc.status == AccountStatus.COOLING and acc.last_error and not acc.is_available(world.now)
    acc.status, acc.cooldown_until, acc.last_error = AccountStatus.ACTIVE, 0.0, None  # as a new login does
    await pool.upsert(acc)
    assert acc.status == AccountStatus.COOLING and not acc.is_available(world.now)
    pool.readiness_enabled, acc.status = True, AccountStatus.INVALID
    await pool.record_readiness(acc, "eligible", None, pool.readiness_scope(acc), dict.fromkeys(
        ("same_origin", "new_thread_path", "target_visible", "target_editable"), True))
    assert acc.status == AccountStatus.COOLING and not pool._candidates(())[0]


# ---- restart and old data
async def test_hold_survives_restart(world):
    acc = await world.add("a")
    await world.job(acc, quota(until=START + HOUR))
    world.go(2 * HOUR)
    world.pool = world.new_pool()
    await world.pool.load()
    acc = world.pool.get("a")
    assert not acc.is_available(world.now)
    await world.tick()
    assert acc.is_available(world.now) and world.asked == ["a"]


async def test_migration_of_running_quota_cooldowns(world):
    quota_text = "Tài khoản Muse AI đã đạt giới hạn tuần (Weekly limit)"
    rows = {
        "error": (START + 3 * HOUR, quota_text, {}),
        "synced": (START + DAY + 300, None, {"video_recovery": {
            "found": True, "cooldown_synced": True, "recover_at": START + DAY}}),
        "tokens": (START + 3 * HOUR, "Tài khoản Muse AI đã đạt giới hạn tuần (100%).", {}),
        "timeout": (START + 100, "assistant reply timed out", {}),
        "over": (START - 10, quota_text, {}),
    }
    for name, (until, error, meta) in rows.items():
        await world.pool.upsert(Account(id=name, status=AccountStatus.COOLING, cooldown_until=until,
                                        last_error=error, meta=meta))
    world.pool = world.new_pool()
    await world.pool.load()
    get = world.pool.get
    assert {a.id for a in world.pool.all() if a.video_hold} == {"error", "synced"}
    assert all(get(n).cooldown_until == rows[n][0] for n in rows)
    assert get("over").is_available(world.now)
    world.go(3 * HOUR + 1)
    assert get("tokens").is_available(world.now) and not get("error").is_available(world.now)
    assert await world.tick() == "error"
    assert get("error").is_available(world.now)


# ---- the daily question
async def test_chat_limited_hides_only_with_a_valid_first_video(world):
    acc = await world.add("a")
    for reply in (answer(True), answer(True, START - 9 * DAY), answer(True, START - 7.5 * DAY),
                  answer(True, None, START + DAY), answer(None, START - DAY)):
        world.reply = reply
        await check_account_video_recovery(world.pool, world.driver, acc)
        assert acc.video_hold is None and acc.is_available(world.now)
    world.reply = answer(True, START - DAY, count=14)
    await check_account_video_recovery(world.pool, world.driver, acc)
    assert acc.video_hold["source"] == "chat" and not acc.is_available(world.now)
    # Nothing but the chat hid it, so the chat may open it early.
    world.reply = answer(False)
    await check_account_video_recovery(world.pool, world.driver, acc)
    assert acc.is_available(world.now)


async def test_scan_is_staggered_daily_and_survives_restart(world):
    await world.add("a", "b", "c", asked=False)
    assert await world.tick() == "a"
    world.pool = world.new_pool()
    await world.pool.load()
    assert await world.tick() is None
    world.go(SCAN_GAP_S)
    assert await world.tick() == "b"
    end = START + 3 * DAY
    while world.now < end:
        world.go(120)
        await world.tick()
    assert all(3 <= world.asked.count(i) <= 4 for i in "abc")


async def test_scan_leaves_busy_recent_disabled_and_last_free_accounts_alone(world):
    await world.add("a", "b", asked=False)
    a, b = world.pool.get("a"), world.pool.get("b")
    async with world.pool.lease_account("a"):
        assert await world.tick() is None  # a works; b is the last one free for customers
    assert await world.tick() == "b"  # a was used just now
    world.go(SCAN_GAP_S)
    b.enabled = False
    world.pool._customer_waiters = 1
    assert await world.tick() is None
    world.pool._customer_waiters = 0
    assert await world.tick() == "a"
    world.go(2 * DAY)
    a.status = AccountStatus.INVALID
    assert await world.tick() is None


async def test_held_account_goes_first(world):
    await world.add("a", "b", "c", asked=False)
    c = world.pool.get("c")
    await world.job(c, quota())
    world.go(SCAN_GAP_S)
    assert await world.tick() == "c"


# ---- things that happen at the same time
async def test_error_during_the_question_wins_over_not_limited(world):
    acc = await world.add("a")

    async def meanwhile():
        world.go(30)
        # A job that had started earlier ends in a real quota error while Muse is answering.
        await world.pool.release(acc, quota(), kind="video")
        return answer(False)

    world.reply = lambda _: meanwhile()
    await check_account_video_recovery(world.pool, world.driver, acc)
    assert acc.video_hold["source"] == "error" and not acc.is_available(world.now)


async def test_admin_reset_during_the_question_wins_over_limited(world):
    acc = await world.add("a")
    await world.job(acc, quota())

    async def meanwhile():
        acc.clear_video_hold(world.now)
        return answer(True, START - DAY)

    world.reply = lambda _: meanwhile()
    await check_account_video_recovery(world.pool, world.driver, acc)
    assert acc.video_hold is None and acc.is_available(world.now)


async def test_two_quota_errors_and_two_ticks_at_once(world):
    acc = await world.add("a")
    world.pool.max_concurrency = 2
    await world.pool.acquire()
    await world.pool.acquire()
    await asyncio.gather(world.pool.release(acc, quota(until=START + DAY), kind="video"),
                         world.pool.release(acc, quota(), kind="video"))
    assert acc.video_hold["recover_at"] == START + DAY  # the error without a time keeps the known one
    world.go(DAY + HOUR)
    gate = asyncio.Event()

    async def slow():
        await gate.wait()
        return answer(False)

    world.reply = lambda _: slow()
    first = asyncio.create_task(world.tick())
    await asyncio.sleep(0)
    assert await world.tick() is None
    gate.set()
    assert await first == "a" and world.asked == ["a"] and acc.is_available(world.now)


async def test_chat_quota_during_a_check_is_not_a_video_hold(world):
    acc = await world.add("a")
    world.reply = UpstreamQuotaError("out of messages")
    with pytest.raises(UpstreamQuotaError):
        await check_account_video_recovery(world.pool, world.driver, acc)
    assert acc.video_hold is None and acc.cooldown_until == START + 6 * HOUR


async def test_busy_account_is_refused(world):
    acc = await world.add("a")
    async with world.pool.lease_account("a"):
        with pytest.raises(Conflict):
            await check_account_video_recovery(world.pool, world.driver, acc)
    assert not world.asked


# ---- videos made here
async def test_local_videos_are_recorded_pruned_and_only_correct_the_chat(world):
    acc = await world.add("a")
    await world.job(acc)
    await world.job(acc, kind="image")
    world.go(5 * DAY)
    await world.job(acc)
    assert acc.meta["video_success_at"] == [START, START + 5 * DAY]
    await world.job(acc, quota())
    assert acc.video_hold["recover_at"] is None  # not enough on their own
    world.go(600)
    world.reply = answer(True, START + 3 * DAY)  # Muse overlooked the older one
    await world.tick()
    assert acc.video_hold["recover_at"] == START + 7 * DAY
    world.go(3 * DAY)
    acc.meta.pop("video_hold")
    await world.pool.upsert(acc)
    acc.status = AccountStatus.ACTIVE
    await world.job(acc)
    assert acc.meta["video_success_at"] == [START + 5 * DAY, world.now]


def test_admin_reset_clears_the_hold(client, admin):
    services = client.app.state.services
    client.post("/admin/accounts", headers=admin, json={"label": "M", "cookies": {"hatch_sess": "s"}})
    acc = services.pool.all()[0]
    now = time.time()
    acc.set_video_hold(source="error", since=now, recover_at=now + DAY, recover_source="error",
                       next_check_at=now + DAY, reason="weekly video limit")
    assert not acc.is_available()
    body = client.patch(f"/admin/accounts/{acc.id}", headers=admin,
                        json={"cookies": {"hatch_sess": "s2"}}).json()
    assert body["account"]["status"] == "cooling"
    body = client.post(f"/admin/accounts/{acc.id}/reset", headers=admin).json()["account"]
    assert body["status"] == "active" and "video_hold" not in body["meta"] and acc.is_available()


async def test_admin_video_test_counts_like_a_customer_video(world):
    """The named-account path must know it made a video: it records the time and a refusal hides."""
    acc = await world.add("a")
    async with world.pool.lease_account(acc.id, kind="video"):
        pass
    assert acc.meta["video_success_at"] == [world.pool.wall_time()]
    with pytest.raises(UpstreamRefused):
        async with world.pool.lease_account(acc.id, kind="video"):
            raise quota()
    assert acc.video_hold is not None
