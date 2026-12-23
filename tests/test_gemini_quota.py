"""Gemini accounts that run out: hidden, reported, and brought back."""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from muse2api.accounts.model import Account, AccountStatus
from muse2api.accounts.pool import AccountPool
from muse2api.accounts.store import JsonAccountStore
from muse2api.config import Settings
from muse2api.drivers.base import ChatRequest, MediaResult, VideoRequest
from muse2api.drivers.gemini import driver as gd
from muse2api.drivers.gemini.usage import parse_usage
from muse2api.errors import UpstreamAuthError, UpstreamError, UpstreamQuotaError
from muse2api.services import gemini as gs
from muse2api.services.error_report import ErrorReport
from muse2api.services.events import EventBus

# The real page of 2026-12-23.
PAGE = """Hạn mức sử dụng\nPRO\nHạn mức của gói sẽ quyết định mức độ. Tìm hiểu thêm\nVừa cập nhật
Mức sử dụng hiện tại\ninfo\nĐã sử dụng 75%\nĐặt lại lúc 17:51
Hạn mức hằng tuần\nĐặt lại vào 29 thg 12 lúc 16:51\nĐã sử dụng 4%
Tận hưởng hạn mức sử dụng cao hơn gấp 5 lần với AI Ultra\nSử dụng vượt mức\nĐang tắt"""


def at(*parts: int) -> float:
    return datetime(*parts).timestamp()  # type: ignore[arg-type]


def test_usage_page():
    got = parse_usage(PAGE, at(2026, 12, 23, 17, 17))
    assert got == {"used": 75, "resets_at": at(2026, 12, 23, 17, 51), "week_used": 4,
                   "week_resets_at": at(2026, 12, 29, 16, 51), "overage": False}
    late = PAGE.replace("17:51", "00:20").replace("29 thg 12", "2 thg 1").replace("Đang tắt", "Đang bật")
    got = parse_usage(late, at(2026, 12, 31, 23, 50))
    assert (got["resets_at"], got["week_resets_at"]) == (at(2027, 1, 1, 0, 20), at(2027, 1, 2, 16, 51))
    assert got["overage"]
    empty = parse_usage("Đang tải… 50%", at(2026, 1, 31, 1, 0))
    assert empty["used"] is None
    assert empty["resets_at"] is None


class Driver(gd.GeminiDriver):
    def __init__(self, settings: Settings) -> None:
        super().__init__(settings)
        self.locked: set[str] = set()
        self.quota: dict[str, Any] = {}
        self.fail: Exception | None = None
        self.reads = 0

    async def startup(self) -> None: ...
    async def shutdown(self) -> None: ...

    async def read_quota(self, account: Account) -> dict[str, Any]:
        self.reads += 1
        if self.fail:
            raise self.fail
        return {"used": 75, "resets_at": time.time() + 1800, "week_used": 4,
                "week_resets_at": time.time() + 9e4, "overage": False,
                "video_locked": account.id in self.locked, **(self.quota if account.id == "a" else {})}

    async def generate_video(self, account: Account, req: VideoRequest) -> MediaResult:
        if account.id in self.locked:
            raise gd._video_quota("video tool is locked")
        return MediaResult(data=account.id.encode(), mime="video/mp4", kind="video")

    async def chat_complete(self, account: Account, req: ChatRequest) -> str:
        return account.id


VIDEO = VideoRequest(prompt="x", model="gemini-video")
CHAT = ChatRequest(prompt="x", model="gemini-web")


@pytest.fixture
async def svc(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[gs.GeminiService]:
    monkeypatch.setattr(gs, "GeminiDriver", Driver)
    monkeypatch.setattr(gs, "TICK", 0.01)
    settings = Settings(_env_file=None, data_dir=tmp_path, gemini_enabled=True)  # type: ignore[call-arg]
    service = gs.GeminiService(settings, EventBus(), ErrorReport(tmp_path / "errors.json"))
    for name in ("a", "b"):
        await service.pool.upsert(Account(id=name, label=name))
    await service.startup()
    yield service
    await service.shutdown()


async def until(check: Any) -> None:
    end = time.monotonic() + 10
    while time.monotonic() < end:
        if check():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("never happened")


def events(svc: gs.GeminiService) -> list[tuple[str, str]]:
    return [(r["account"], r["event"]) for r in reversed(svc.errors.rows())]


async def test_video_lock_hides_only_video_and_reopens_by_itself(svc: gs.GeminiService):
    a, drv = svc.pool.get("a"), svc.driver
    assert a
    drv.locked.add("a")
    # The request itself moves on to the other account; the report still tells.
    assert (await svc.gateway.generate_video(VIDEO)).data == b"b"
    await until(lambda: ("a", "hidden") in events(svc))
    assert events(svc) == [("a", "error"), ("a", "hidden")]
    quota = a.meta["quota"]
    assert (quota["used"], quota["video_locked"], quota["all_used"]) == (75, True, False)
    assert abs(quota["hidden_until"] - time.time() - 1860) < 10
    assert a.status == AccountStatus.ACTIVE
    assert {(await svc.gateway.generate_video(VIDEO)).data for _ in range(3)} == {b"b"}
    assert {await svc.gateway.chat_complete(CHAT) for _ in range(4)} == {"a", "b"}
    assert svc.video_quota_error() is None

    drv.locked.clear()
    quota["next_check"] = time.time() - 1
    await until(lambda: ("a", "reopened") in events(svc))
    assert (a.meta["kind_blocked_until"], a.meta["quota"]["next_check"], a.last_error) == ({}, None, None)
    assert {(await svc.gateway.generate_video(VIDEO)).data for _ in range(4)} == {b"a", b"b"}


async def test_still_locked_after_the_reset_stays_hidden(svc: gs.GeminiService):
    a = svc.pool.get("a")
    assert a
    svc.driver.locked.add("a")
    svc.driver.quota = {"week_used": 99}
    await svc.refresh_quota(a)
    assert abs(a.meta["quota"]["hidden_until"] - time.time() - 9e4 - 60) < 10  # the weekly one is short
    assert a.meta["quota"]["next_check"] < time.time() + 7 * 3600  # but looked at sooner
    svc.driver.quota = {"video_locked": None}  # the menu did not answer: nothing learned
    await svc.refresh_quota(a)
    assert a.meta["quota"]["video_locked"]
    assert events(svc) == [("a", "hidden")]


async def test_everything_used_hides_the_account_for_chat_too(svc: gs.GeminiService):
    a = svc.pool.get("a")
    assert a
    svc.driver.quota = {"used": 100}
    await svc.refresh_quota(a)
    assert a.status == AccountStatus.COOLING
    assert {await svc.gateway.chat_complete(CHAT) for _ in range(3)} == {"b"}
    svc.driver.quota = {"used": 0}
    await svc.refresh_quota(a)
    assert (a.status, events(svc)) == (AccountStatus.ACTIVE, [("a", "hidden"), ("a", "reopened")])
    svc.driver.quota = {"used": 100, "overage": True}
    await svc.refresh_quota(a)
    assert a.status == AccountStatus.ACTIVE


async def test_a_refused_chat_counts_even_if_the_page_shows_some_left(svc: gs.GeminiService):
    a = svc.pool.get("a")
    assert a
    svc.pool._apply_result(a, UpstreamQuotaError("limit"))
    await svc.refresh_quota(a)
    assert a.status == AccountStatus.COOLING
    assert a.meta["quota"]["next_check"] == a.cooldown_until
    a.cooldown_until = time.time() - 1
    await svc.refresh_quota(a)
    assert a.status == AccountStatus.ACTIVE


async def test_reading_waits_for_the_running_request(svc: gs.GeminiService):
    a = svc.pool.get("a")
    assert a
    async with svc.pool.lease_account("a"):
        svc.reread(a)
        await asyncio.sleep(0.1)
        assert svc.driver.reads == 0
    await until(lambda: svc.driver.reads == 1)


async def test_no_account_left_for_video_says_when(svc: gs.GeminiService):
    svc.driver.locked |= {"a", "b"}
    for acc in svc.pool.all():
        await svc.refresh_quota(acc)
    error = svc.video_quota_error()
    assert error
    assert time.strftime("%H:%M", time.localtime(time.time() + 1860))[:2] in str(error)


async def test_failed_reading_is_tried_again_later_and_sign_out_is_reported(svc: gs.GeminiService):
    a, b = svc.pool.get("a"), svc.pool.get("b")
    assert a
    assert b
    svc.driver.locked.add("a")
    svc.driver.fail = UpstreamError("window closed")
    with pytest.raises(UpstreamQuotaError):
        await svc.gateway.generate_video_on("a", VIDEO)
    await until(lambda: svc.driver.reads == 1 and not svc._reading)
    assert 500 < a.meta["quota"]["next_check"] - time.time() < 601
    await asyncio.sleep(0.1)
    assert svc.driver.reads == 1
    svc.driver.fail = UpstreamAuthError("signed out")
    svc.reread(b)
    await until(lambda: b.status == AccountStatus.INVALID and ("b", "error") in events(svc))
    a.enabled = False
    svc.driver.reads = 0
    svc.reread(a)
    await asyncio.sleep(0.1)
    assert svc.driver.reads == 0


async def test_report_survives_a_restart_and_ignores_a_broken_file(tmp_path: Path):
    path = tmp_path / "r.json"
    report = ErrorReport(path)
    pool = AccountPool(JsonAccountStore(tmp_path / "acc.json"))
    pool.on_error = lambda acc, exc: report.error("muse", acc, exc)
    await pool.upsert(Account(id="m", label="Muse 1"))
    with pytest.raises(UpstreamAuthError):
        async with pool.lease():
            raise UpstreamAuthError("401")
    await report.flush()
    again = ErrorReport(path)
    await again.load()
    row = again.rows()[0]
    assert (row["provider"], row["account"], row["category"], row["message"]) == ("muse", "Muse 1", "auth", "401")
    assert again.rows(time.time() + 1) == []
    path.write_text("{broken", encoding="utf-8")
    await ErrorReport(path).load()
    assert json.dumps(row)


def test_error_report_needs_the_admin_key(client, admin, auth):
    assert client.get("/admin/errors", headers=auth).status_code == 401
    assert client.get("/admin/errors", headers=admin).json() == {"data": []}
