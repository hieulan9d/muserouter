from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone

import pytest

from muse2api.accounts.model import Account, AccountStatus
from muse2api.accounts.video_recovery import (
    VIDEO_RECOVERY_BUFFER_S,
    apply_video_recovery,
    is_quota_limited,
    parse_video_recovery_reply,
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
