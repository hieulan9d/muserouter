"""Check rolling 7-day video quota recovery time by asking Muse directly in chat."""

from __future__ import annotations

import asyncio
import logging
import re
import time
from datetime import UTC, datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any

from ..drivers.base import ChatRequest
from ..errors import Conflict, UpstreamError, UpstreamQuotaError
from .model import Account, AccountStatus

if TYPE_CHECKING:
    from ..drivers.base import MuseDriver
    from ..services.events import EventBus
    from .pool import AccountPool

log = logging.getLogger(__name__)

VIDEO_RECOVERY_PROMPT = (
    "Trong cửa sổ hạn mức 7 ngày trượt hiện tại, tài khoản đã tạo bao nhiêu video thành công "
    "và video đầu tiên là video nào? Trả lời ngắn gọn gồm: "
    "Số video 7 ngày (ví dụ: 4 video), ngày giờ tạo video đầu tiên theo giờ Việt Nam "
    "(UTC+7, định dạng YYYY-MM-DD HH:MM) và thời điểm dự kiến ra khỏi cửa sổ 7×24 giờ (YYYY-MM-DD HH:MM)."
)
VIDEO_RECOVERY_BUFFER_S = 300.0
VIDEO_RECOVERY_INTERVAL_S = 86400.0
_WINDOW_S = 7 * 86400.0
_VN_TZ = timezone(timedelta(hours=7))

_QUOTA_ERR_HINTS = (
    "quota", "giới hạn", "hạn mức", "limit", "budget", "hết lượt",
    "7 ngày", "7-day", "weekly",
)
_NO_VIDEOS_RE = re.compile(
    r"không\s+có\s+video\s+nào|chưa\s+(?:có|tạo)\s+video\s+nào|"
    r"no\s+videos?\s+(?:were\s+)?(?:created|generated|found)|haven['’]t\s+(?:created|generated)\s+any\s+video",
    re.IGNORECASE,
)
_VIDEO_COUNT_PATTERNS = (
    re.compile(r"số\s+video(?:\s+7\s+ngày)?\s*[:=]\s*\*?\*?(\d{1,3})\b", re.IGNORECASE),
    re.compile(r"(?:đã\s+tạo|tổng(?:\s+cộng)?|trong)\s+(?:được\s+)?\*?\*?(\d{1,3})\*?\*?\s+video(?:\s+tạo)?(?:\s+thành\s+công)?\b", re.IGNORECASE),
    re.compile(r"\b(\d{1,3})\s+video\s+(?:tạo\s+)?thành\s+công\b", re.IGNORECASE),
    re.compile(r"(?:total\s+videos?|videos?\s+(?:in\s+(?:the\s+)?(?:last|past)\s+7\s+days|created|generated))\s*[:=]?\s*\*?\*?(\d{1,3})\b", re.IGNORECASE),
    re.compile(r"\b(\d{1,3})\s+(?:successful\s+)?videos?\s+(?:created|generated|produced)\b", re.IGNORECASE),
)
_RECOVERY_CTX_RE = re.compile(
    r"ra\s+khỏi\s+cửa\s+sổ|khôi\s+phục|mở\s+lại|có\s+lại|đặt\s+lại|hết\s+hạn\s+chặn|"
    r"reset|recover|available\s+again|drop(?:s|ped)?\s+off|fall(?:s|en)?\s+off|expire",
    re.IGNORECASE,
)
_CREATED_CTX_RE = re.compile(
    r"tạo\s+lúc|tạo\s+vào|được\s+tạo|video\s+đầu\s+tiên|"
    r"created|generated|made\s+at|first\s+video",
    re.IGNORECASE,
)

_MONTHS = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
    "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7,
    "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
}

# ISO: 2026-12-23 12:26 or 2026-12-23T12:26:00+07:00
_ISO_DT_RE = re.compile(
    r"\b(20\d{2})-(\d{1,2})-(\d{1,2})[T\s]+(\d{1,2}):(\d{2})(?::\d{2})?"
    r"(?:\s*(Z|UTC(?:\s*[+-]\d{1,2}(?::?\d{2})?)?|[+-]\d{2}:?\d{2}))?",
    re.IGNORECASE,
)
# VN time-first: 12:26 ngày 23/12/2026 | 12:26 hôm nay, 30/12 | 12:26, 23/12/2026
_VN_TIME_DATE_RE = re.compile(
    r"\b(\d{1,2})[:h](\d{2})\s*(?:giờ\s*)?"
    r"(?:(?:ngày|hôm\s+nay|hôm\s+qua|ngày\s+mai)\s*,?\s*|,\s*)?"
    r"(\d{1,2})/(\d{1,2})(?:/(20\d{2}))?\b",
    re.IGNORECASE,
)
# VN date-first: ngày 23/12/2026 lúc 12:26 | 23/12/2026 12:26
_VN_DATE_TIME_RE = re.compile(
    r"(?:ngày\s+)?\b(\d{1,2})/(\d{1,2})(?:/(20\d{2}))?\s*"
    r"(?:(?:lúc|vào|vào\s+lúc|,)\s*)?(\d{1,2})[:h](\d{2})\b",
    re.IGNORECASE,
)
# English: Dec 23, 2026 12:26 (AM/PM) | Dec 23 at 12:26
_EN_DATE_TIME_RE = re.compile(
    r"\b(" + "|".join(_MONTHS) + r")\.?\s+(\d{1,2})(?:,?\s*(20\d{2}))?"
    r"\s*(?:at|,)?\s*(\d{1,2}):(\d{2})(?:\s*(AM|PM))?\b",
    re.IGNORECASE,
)
# English time-first: 12:26 PM on Dec 23, 2026
_EN_TIME_DATE_RE = re.compile(
    r"\b(\d{1,2}):(\d{2})(?:\s*(AM|PM))?\s*(?:on|,)?\s*"
    r"(" + "|".join(_MONTHS) + r")\.?\s+(\d{1,2})(?:,?\s*(20\d{2}))?\b",
    re.IGNORECASE,
)


def _tz_from_token(token: str | None, default_tz: timezone) -> timezone:
    if not token:
        return default_tz
    tok = token.strip().upper()
    if tok in {"Z", "UTC"}:
        return UTC
    m = re.search(r"([+-])(\d{1,2})(?::?(\d{2}))?", tok)
    if not m:
        return default_tz
    sign = 1 if m.group(1) == "+" else -1
    hrs = int(m.group(2))
    mins = int(m.group(3) or 0)
    if hrs > 14 or mins > 59:
        return default_tz
    return timezone(timedelta(hours=sign * hrs, minutes=sign * mins))


def _resolve_dt(year: int | None, month: int, day: int, hour: int, minute: int,
                tz: timezone, now_local: datetime) -> float | None:
    if not (1 <= month <= 12 and 1 <= day <= 31 and 0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    years = (year,) if year else (now_local.year, now_local.year - 1, now_local.year + 1)
    best: tuple[float, float] | None = None
    now_ts = now_local.timestamp()
    for yr in years:
        try:
            ts = datetime(yr, month, day, hour, minute, tzinfo=tz).timestamp()
        except ValueError:
            continue
        diff = abs(ts - now_ts)
        if best is None or diff < best[0]:
            best = (diff, ts)
    return best[1] if best is not None else None


def _to_24h(hour: int, ampm: str | None) -> int:
    if not ampm:
        return hour
    tag = ampm.upper()
    if tag == "PM" and 1 <= hour <= 11:
        return hour + 12
    if tag == "AM" and hour == 12:
        return 0
    return hour


def _extract_candidates(text: str, now_local: datetime, tz: timezone) -> list[tuple[float, int, str]]:
    """Return deduplicated (unix_ts, char_pos, context_before) candidates sorted by position."""
    raw: list[tuple[float, int, str]] = []

    def add(ts: float | None, start: int) -> None:
        if ts is None:
            return
        ctx = text[max(0, start - 90):start]
        raw.append((ts, start, ctx))

    for m in _ISO_DT_RE.finditer(text):
        dt_tz = _tz_from_token(m.group(6), tz)
        add(_resolve_dt(int(m.group(1)), int(m.group(2)), int(m.group(3)),
                        int(m.group(4)), int(m.group(5)), dt_tz, now_local), m.start())

    for m in _VN_TIME_DATE_RE.finditer(text):
        yr = int(m.group(5)) if m.group(5) else None
        add(_resolve_dt(yr, int(m.group(4)), int(m.group(3)),
                        int(m.group(1)), int(m.group(2)), tz, now_local), m.start())

    for m in _VN_DATE_TIME_RE.finditer(text):
        yr = int(m.group(3)) if m.group(3) else None
        add(_resolve_dt(yr, int(m.group(2)), int(m.group(1)),
                        int(m.group(4)), int(m.group(5)), tz, now_local), m.start())

    for m in _EN_DATE_TIME_RE.finditer(text):
        yr = int(m.group(3)) if m.group(3) else None
        month = _MONTHS[m.group(1).lower()]
        hour = _to_24h(int(m.group(4)), m.group(6))
        add(_resolve_dt(yr, month, int(m.group(2)), hour, int(m.group(5)), tz, now_local), m.start())

    for m in _EN_TIME_DATE_RE.finditer(text):
        yr = int(m.group(6)) if m.group(6) else None
        month = _MONTHS[m.group(4).lower()]
        hour = _to_24h(int(m.group(1)), m.group(3))
        add(_resolve_dt(yr, month, int(m.group(5)), hour, int(m.group(2)), tz, now_local), m.start())

    raw.sort(key=lambda item: item[1])
    deduped: list[tuple[float, int, str]] = []
    for ts, pos, ctx in raw:
        if any(abs(pos - p) <= 6 and abs(ts - t) < 120 for t, p, _ in deduped):
            continue
        deduped.append((ts, pos, ctx))
    return deduped


def _extract_video_count(text: str, *, no_videos: bool = False) -> int | None:
    if no_videos:
        return 0
    for pattern in _VIDEO_COUNT_PATTERNS:
        if m := pattern.search(text):
            val = int(m.group(1))
            if 0 <= val <= 500:
                return val
    return None


def parse_video_recovery_reply(text: str, now: float | None = None,
                               tz_offset_hours: int = 7) -> dict[str, Any]:
    """Parse Muse's reply about the rolling 7-day video count and first video."""
    base = time.time() if now is None else now
    tz = timezone(timedelta(hours=tz_offset_hours))
    now_local = datetime.fromtimestamp(base, tz=tz)

    if not text or not text.strip():
        return {"found": False, "first_video_at": None, "recover_at": None,
                "remaining_seconds": None, "already_recovered": False,
                "no_videos": False, "video_count": None}

    no_videos = bool(_NO_VIDEOS_RE.search(text))
    video_count = _extract_video_count(text, no_videos=no_videos)
    candidates = _extract_candidates(text, now_local, tz)
    if not candidates:
        return {
            "found": False,
            "first_video_at": None,
            "recover_at": None,
            "remaining_seconds": None,
            "already_recovered": False,
            "no_videos": no_videos,
            "video_count": video_count,
        }

    created_ts: float | None = None
    recovery_ts: float | None = None

    for ts, _pos, ctx in candidates:
        if recovery_ts is None and _RECOVERY_CTX_RE.search(ctx) and (base - 2 * 86400 <= ts <= base + 8 * 86400):
            recovery_ts = ts
        elif created_ts is None and _CREATED_CTX_RE.search(ctx) and (base - 9 * 86400 <= ts <= base + 3600):
            created_ts = ts

    # Fallback by time range when prose doesn't carry explicit Vietnamese/English keywords.
    if created_ts is None:
        past = [ts for ts, _, _ in candidates if base - 9 * 86400 <= ts <= base]
        if past:
            created_ts = min(past)
    if recovery_ts is None and created_ts is None:
        future = [ts for ts, _, _ in candidates if base < ts <= base + 8 * 86400]
        if future:
            recovery_ts = min(future)

    first_video_at: float | None = None
    recover_at: float | None = None
    if created_ts is not None:
        first_video_at = created_ts
        expected_recover = created_ts + _WINDOW_S
        if recovery_ts is not None and abs(recovery_ts - expected_recover) <= 12 * 3600:
            recover_at = recovery_ts
        else:
            recover_at = expected_recover
    elif recovery_ts is not None:
        recover_at = recovery_ts
        first_video_at = recovery_ts - _WINDOW_S

    if recover_at is None:
        return {"found": False, "first_video_at": None, "recover_at": None,
                "remaining_seconds": None, "already_recovered": False,
                "no_videos": no_videos, "video_count": video_count}

    return {
        "found": True,
        "first_video_at": first_video_at,
        "recover_at": recover_at,
        "remaining_seconds": max(0, int(round(recover_at - base))),
        "already_recovered": recover_at <= base,
        "no_videos": False,
        "video_count": video_count,
    }


def is_quota_limited(acc: Account, now: float | None = None) -> bool:
    """True when an enabled Muse account is currently limited by quota / weekly video limit."""
    t = time.time() if now is None else now
    if not acc.enabled or acc.status == AccountStatus.INVALID:
        return False
    err = (acc.last_error or "").lower()
    if acc.status == AccountStatus.COOLING and acc.cooldown_until > t:
        if any(hint in err for hint in _QUOTA_ERR_HINTS):
            return True
    quota = acc.meta.get("quota") if isinstance(acc.meta, dict) else None
    if isinstance(quota, dict):
        pct = quota.get("weekly_used_pct")
        if isinstance(pct, (int, float)) and pct >= 100:
            return True
    return False


def apply_video_recovery(acc: Account, parsed: dict[str, Any], reply: str,
                         *, now: float | None = None,
                         buffer_s: float = VIDEO_RECOVERY_BUFFER_S) -> dict[str, Any]:
    """Persist recovery info on ``acc.meta`` and sync ``cooldown_until`` only if already quota-limited."""
    t = time.time() if now is None else now
    compact_reply = " ".join((reply or "").split())[:600]
    limited = is_quota_limited(acc, now=t)
    cooldown_synced = False

    recover_at = parsed.get("recover_at")
    if parsed.get("found") and isinstance(recover_at, (int, float)):
        if recover_at > t and limited:
            acc.status = AccountStatus.COOLING
            acc.cooldown_until = recover_at + buffer_s
            cooldown_synced = True
        elif recover_at <= t and acc.status == AccountStatus.COOLING and (
            acc.cooldown_until <= t
            or any(hint in (acc.last_error or "").lower() for hint in _QUOTA_ERR_HINTS)
        ):
            acc.status = AccountStatus.ACTIVE
            acc.cooldown_until = 0.0
            acc.last_error = None
            cooldown_synced = True

    record: dict[str, Any] = {
        "checked_at": t,
        "found": bool(parsed.get("found")),
        "first_video_at": parsed.get("first_video_at"),
        "recover_at": parsed.get("recover_at"),
        "already_recovered": bool(parsed.get("already_recovered")),
        "no_videos": bool(parsed.get("no_videos")),
        "video_count": parsed.get("video_count"),
        "cooldown_synced": cooldown_synced,
        "reply": compact_reply,
        "error": None,
    }
    acc.meta["video_recovery"] = record
    return record


async def check_account_video_recovery(
    pool: AccountPool,
    driver: MuseDriver,
    acc: Account,
    *,
    automatic: bool = False,
    events: EventBus | None = None,
) -> dict[str, Any]:
    """Ask Muse for the first video in the rolling 7-day window and sync cooldown."""
    async with pool.reserve_renewal(acc, automatic=automatic) as allowed:
        if not allowed:
            raise Conflict("Tài khoản đang bận; hãy kiểm tra giờ hồi video khi rảnh.")
        job_id = f"vr_{acc.id}_{int(time.time() * 1000)}"
        label = acc.label or acc.id
        if events is not None:
            events.start_job(
                job_id,
                kind="chat",
                model="muse-spark",
                prompt="Kiểm tra giờ hồi video (cửa sổ 7 ngày)",
                key_name="auto" if automatic else "admin",
                account_id=acc.id,
                account_label=label,
            )
            events.update_job(job_id, stage="generating", account_id=acc.id, account_label=label)
        try:
            vm_state = str((acc.meta or {}).get("vm_state") or "").upper()
            if vm_state == "DISABLED":
                raise UpstreamError(
                    "Tài khoản Muse AI đang ở trạng thái VM DISABLED nên không thể gửi chat kiểm tra giờ hồi video."
                )
            req = ChatRequest(
                prompt=VIDEO_RECOVERY_PROMPT,
                model="muse-spark",
                timeout=150.0,
                first_token_timeout=90.0,
            )
            reply = await driver.chat_complete(acc.model_copy(deep=True), req)
            if pool.get(acc.id) is not acc:
                raise Conflict("Tài khoản đã thay đổi trong lúc kiểm tra.")
            parsed = parse_video_recovery_reply(reply)
            record = apply_video_recovery(acc, parsed, reply)
            await pool.persist()
            if events is not None:
                events.update_job(job_id, preview=record.get("reply") or "")
                events.finish_job(job_id, status="succeeded")
            return record
        except Exception as exc:
            if isinstance(exc, UpstreamQuotaError):
                acc.status = AccountStatus.COOLING
                if exc.cooldown_until:
                    acc.cooldown_until = max(acc.cooldown_until, exc.cooldown_until)
                else:
                    acc.cooldown_until = max(acc.cooldown_until, time.time() + 6 * 3600)
                acc.last_error = str(exc)[:500]
                await pool.persist()
            if events is not None:
                events.finish_job(job_id, status="failed", error=str(exc))
            raise


async def video_recovery_loop(
    pool: AccountPool,
    driver: MuseDriver,
    *,
    events: EventBus | None = None,
    interval_s: float = VIDEO_RECOVERY_INTERVAL_S,
    poll_s: float = 3600.0,
    initial_delay_s: float = 120.0,
) -> None:
    """Once per day, refresh rolling 7-day video recovery time for quota-limited accounts."""
    await asyncio.sleep(initial_delay_s)
    while True:
        try:
            now = time.time()
            due: list[Account] = []
            for acc in pool.all():
                if not is_quota_limited(acc, now=now):
                    continue
                vr = acc.meta.get("video_recovery") if isinstance(acc.meta, dict) else None
                last_checked = vr.get("checked_at", 0.0) if isinstance(vr, dict) else 0.0
                if not isinstance(last_checked, (int, float)) or (now - last_checked) >= interval_s:
                    due.append(acc)
            for acc in due:
                if not is_quota_limited(acc):
                    continue
                try:
                    rec = await check_account_video_recovery(
                        pool, driver, acc, automatic=True, events=events,
                    )
                    log.info(
                        "video_recovery auto-check %s: found=%s recover_at=%s",
                        acc.id, rec.get("found"), rec.get("recover_at"),
                    )
                except Conflict:
                    log.debug("video_recovery auto-check skipped busy account %s", acc.id)
                except Exception as exc:
                    log.warning("video_recovery auto-check failed for %s: %s", acc.id, exc)
                await asyncio.sleep(2.0)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("video_recovery_loop iteration failed")
        await asyncio.sleep(poll_s)
