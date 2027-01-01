"""Learn the rolling 7-day video allowance of each account and hide/reopen accounts by it.

Muse has no official quota ledger: its chat answer is inferred from history, so it is
evidence, not truth. A real quota error from a creation outranks it. The state lives in
``Account.video_hold``:

* real error, or chat "limited" with a valid first video -> held (hidden)
* held and the window over -> ask Muse: not limited -> open; still limited -> new window;
  no usable answer -> ask again, and open after ``MAX_FAILED_CHECKS``
* open -> asked about once a day while idle, one account at a time
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from datetime import UTC, datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any

from ..drivers.base import ChatRequest
from ..errors import Conflict, UpstreamAuthError, UpstreamError, UpstreamQuotaError
from .model import VIDEO_HOLD_BUFFER_S, VIDEO_WINDOW_S, Account, AccountStatus
from .pool import WEEKLY_RE, local_video_times

if TYPE_CHECKING:
    from ..drivers.base import MuseDriver
    from ..services.events import EventBus
    from .pool import AccountPool

log = logging.getLogger(__name__)

VIDEO_RECOVERY_PROMPT = (
    "Chỉ kiểm tra lịch sử, KHÔNG tạo video, ảnh hay tệp nào. "
    "Video đầu tiên của hạn mức 7 ngày (cửa sổ trượt 7×24 giờ) hiện tại được tạo lúc nào, "
    "và tài khoản này đã dùng hết giới hạn tạo video 7 ngày chưa? "
    "Chỉ trả lời đúng một đối tượng JSON, không thêm chữ nào khác, gồm các khóa: "
    '"limited" (true nếu hiện đã hết giới hạn video 7 ngày, false nếu vẫn tạo được, null nếu không chắc), '
    '"video_count" (số video đã tạo thành công trong 7 ngày qua, hoặc null), '
    '"first_video_at" (giờ tạo video đầu tiên còn trong 7 ngày qua, hoặc null), '
    '"recover_at" (giờ video đó ra khỏi cửa sổ 7×24 giờ, hoặc null). '
    "Giờ theo UTC+7, định dạng YYYY-MM-DD HH:MM. Không chắc thì ghi null, không đoán. Ví dụ: "
    '{"limited": false, "video_count": 3, "first_video_at": "2026-01-05 09:30", "recover_at": "2026-01-12 09:30"}'
)
VIDEO_RECOVERY_BUFFER_S = VIDEO_HOLD_BUFFER_S
VIDEO_RECOVERY_INTERVAL_S = 86400.0
"""How often a healthy account is asked at most."""
SCAN_GAP_S = 300.0
"""Least time between two routine questions, over all accounts."""
RETRY_S = 5400.0
"""Wait after an inconclusive check of a held account."""
STILL_LIMITED_RETRY_S = 6 * 3600.0
"""Wait after Muse said "still limited" without a usable date."""
MAX_FAILED_CHECKS = 3
_WINDOW_S = VIDEO_WINDOW_S
_STALE_SLACK_S = 86400.0
_TOLERANCE_S = 3600.0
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
    r"tạo\s+lúc|tạo\s+vào|tạo\s+ngày|được\s+tạo|\btạo\s*(?:[:–—-]\s*)?[*\s]*$|"
    r"video\s+(?:đầu\s+tiên|đầu|cũ\s+nhất)|"
    r"created|generated|made\s+at|(?:first|oldest|earliest)\s+video",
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


def _last_match_end(pattern: re.Pattern[str], text: str) -> int:
    return max((m.end() for m in pattern.finditer(text)), default=-1)


def _reply_json(text: str) -> dict[str, Any] | None:
    """The answer object, also inside a code fence or between sentences."""
    decoder = json.JSONDecoder()
    for m in re.finditer(r"\{", text):
        try:
            value, _ = decoder.raw_decode(text, m.start())
        except ValueError:
            continue
        if isinstance(value, dict) and ("limited" in value or "first_video_at" in value):
            return value
    return None


def parse_video_recovery_reply(text: str, now: float | None = None,
                               tz_offset_hours: int = 7) -> dict[str, Any]:
    """Parse Muse's answer: the JSON it was asked for, else prose.

    ``limited`` is only ever True when the JSON says so. ``first_told`` tells whether the
    first video was stated rather than derived from the recovery time.
    """
    base = time.time() if now is None else now
    tz = timezone(timedelta(hours=tz_offset_hours))
    now_local = datetime.fromtimestamp(base, tz=tz)
    text = text or ""
    limited: bool | None = None
    created_ts: float | None = None
    recovery_ts: float | None = None

    if (data := _reply_json(text)) is not None:
        def moment(key: str) -> float | None:
            value = data.get(key)
            found = _extract_candidates(value, now_local, tz) if isinstance(value, str) else []
            return found[0][0] if found else None

        raw = data.get("limited")
        if isinstance(raw, str):
            raw = {"true": True, "false": False}.get(raw.strip().lower())
        limited = raw if isinstance(raw, bool) else None
        count = data.get("video_count")
        if isinstance(count, str) and count.strip().isdigit():
            count = int(count)
        video_count = (count if isinstance(count, int) and not isinstance(count, bool)
                       and 0 <= count <= 500 else None)
        created_ts, recovery_ts = moment("first_video_at"), moment("recover_at")
        no_videos = video_count == 0
    else:
        no_videos = bool(_NO_VIDEOS_RE.search(text))
        video_count = _extract_video_count(text, no_videos=no_videos)
        for ts, _pos, ctx in _extract_candidates(text, now_local, tz):
            # The nearest wording before a date says what the date is; a date without any is ignored.
            created, recovery = _last_match_end(_CREATED_CTX_RE, ctx), _last_match_end(_RECOVERY_CTX_RE, ctx)
            if recovery > created:
                if recovery_ts is None:
                    recovery_ts = ts
            elif created >= 0 and created_ts is None:
                created_ts = ts
        if no_videos and created_ts is None and recovery_ts is None:
            limited = False

    def in_window(first: float | None) -> bool:
        return first is not None and base - _WINDOW_S - _STALE_SLACK_S <= first <= base + 600

    first_video_at: float | None = None
    recover_at: float | None = None
    first_told = False
    if created_ts is not None:
        if in_window(created_ts):  # else a stale or impossible date: nothing it implies counts
            first_video_at, first_told = created_ts, True
            recover_at = created_ts + _WINDOW_S
            if recovery_ts is not None and abs(recovery_ts - recover_at) <= _TOLERANCE_S:
                recover_at = recovery_ts
    elif recovery_ts is not None and in_window(recovery_ts - _WINDOW_S):
        first_video_at, recover_at = recovery_ts - _WINDOW_S, recovery_ts

    found = recover_at is not None
    no_videos = no_videos and not found
    if no_videos and limited:
        limited = None  # contradicts itself
    return {
        "found": found,
        "limited": limited,
        "first_video_at": first_video_at,
        "first_told": first_told,
        "recover_at": recover_at,
        "remaining_seconds": max(0, int(round(recover_at - base))) if recover_at is not None else None,
        "already_recovered": recover_at is not None and recover_at <= base,
        "no_videos": no_videos,
        "video_count": video_count,
    }


def is_quota_limited(acc: Account, now: float | None = None) -> bool:
    """True when an enabled Muse account is currently limited by quota / weekly video limit."""
    t = time.time() if now is None else now
    if not acc.enabled or acc.status == AccountStatus.INVALID:
        return False
    if acc.video_hold is not None:
        return True
    if acc.status != AccountStatus.COOLING or acc.cooldown_until <= t:
        return False
    err = (acc.last_error or "").lower()
    quota = acc.meta.get("quota")
    pct = quota.get("weekly_used_pct") if isinstance(quota, dict) else None
    return any(hint in err for hint in _QUOTA_ERR_HINTS) or (isinstance(pct, (int, float)) and pct >= 100)


def adopt_legacy_hold(acc: Account, now: float) -> bool:
    """Turn the quota cooldown of an older version into a hold that ends at the same time.

    Only a cooldown that is still running: an account that already came back stays back.
    The token allowance ("100%" on the usage page) is not the video limit.
    """
    if (acc.video_hold is not None or acc.status != AccountStatus.COOLING
            or acc.cooldown_until <= now):
        return False
    record = acc.meta.get("video_recovery")
    told = record.get("recover_at") if isinstance(record, dict) and record.get("cooldown_synced") else None
    synced = isinstance(told, (int, float)) and abs(told + VIDEO_HOLD_BUFFER_S - acc.cooldown_until) < 60
    err = (acc.last_error or "").lower()
    if not synced and ("100%" in err or not any(hint in err for hint in _QUOTA_ERR_HINTS)):
        return False
    end = acc.cooldown_until
    acc.set_video_hold(
        source="error", since=now, recover_at=end - VIDEO_HOLD_BUFFER_S,
        recover_source="chat" if synced else "guess", next_check_at=end,
        reason=acc.last_error or "Tài khoản Muse AI đã hết giới hạn tạo video 7 ngày.",
    )
    return True


def note_failed_check(acc: Account, now: float) -> None:
    """An inconclusive answer, or none. A few of them past the end of the window open the account."""
    hold = acc.video_hold
    if hold is None or now < (acc.hold_number("next_check_at") or 0.0):
        return  # an extra question by the admin does not use up an attempt
    hold["attempts"] = int(acc.hold_number("attempts") or 0) + 1
    if hold["attempts"] >= MAX_FAILED_CHECKS and now >= acc.video_hold_end():
        log.warning("account %s: no usable answer about video quota %d times; opening it",
                    acc.id, hold["attempts"])
        acc.clear_video_hold(now)
        return
    hold["next_check_at"] = now + RETRY_S
    acc.sync_video_hold()


def _update_hold(acc: Account, hold: dict[str, Any], limited: bool | None, *, recover_at: float | None,
                 now: float, asked_at: float) -> bool:
    """Apply one answer to a held account. Returns whether the window end was taken over."""
    ended = now >= acc.video_hold_end()
    known = acc.hold_number("recover_at") is not None
    real = hold.get("source") == "error"
    ahead = recover_at is not None and recover_at + VIDEO_HOLD_BUFFER_S > now
    if limited is False and real and (acc.hold_number("since") or 0.0) > asked_at:
        limited = None  # the error is newer than the answer

    def window(until: float) -> bool:
        hold.update(recover_at=until, recover_source="chat", attempts=0,
                    next_check_at=until + VIDEO_HOLD_BUFFER_S)
        acc.sync_video_hold()
        return True

    if limited is False and (ended or not real):
        acc.clear_video_hold(now)
        return True
    if limited is None and ended and known and recover_at is not None and not ahead:
        acc.clear_video_hold(now)  # Muse names the same first video, which has left the window
        return True
    if limited:
        hold["confirmed_at"] = now
    if recover_at is not None and ahead:
        if known and not ended:
            # What Muse said when it refused a creation beats the chat.
            return hold.get("recover_source") != "error" and window(recover_at)
        if limited or not known:
            # Without a known end this also holds for "not limited": the error was real,
            # and the window it ran into is still running.
            return window(recover_at)
    if known and not ended:
        return False  # nothing new; asked again when the window ends
    if limited:
        hold["next_check_at"] = now + STILL_LIMITED_RETRY_S
        acc.sync_video_hold()
        return False
    note_failed_check(acc, now)
    return False


def apply_video_recovery(acc: Account, parsed: dict[str, Any], reply: str,
                         *, now: float | None = None, asked_at: float | None = None,
                         may_hide: bool = True) -> dict[str, Any]:
    """Persist the answer on ``acc.meta`` and hide, keep or open the account by it."""
    t = time.time() if now is None else now
    asked = t if asked_at is None else asked_at
    limited = parsed.get("limited")
    first = parsed.get("first_video_at")
    recover_at = parsed.get("recover_at") if parsed.get("found") else None
    if isinstance(first, (int, float)) and recover_at is not None:
        # An older video made here that Muse overlooked leaves the window earlier.
        mine = local_video_times(acc, t)
        if mine and mine[0] < first - _TOLERANCE_S:
            first, recover_at = mine[0], mine[0] + _WINDOW_S
    ahead = recover_at is not None and recover_at > t

    synced = False
    hold = acc.video_hold
    if acc.status == AccountStatus.INVALID:
        pass
    elif hold is not None:
        synced = _update_hold(acc, hold, limited, recover_at=recover_at, now=t, asked_at=asked)
    elif may_hide and ahead and recover_at is not None:
        # A cooldown for chat, images or a daily limit must not grow into a 7-day hold.
        err = acc.last_error or ""
        cooling = (is_quota_limited(acc, now=t) and "100%" not in err
                   and ("video" in err.lower() or bool(WEEKLY_RE.search(err))))
        if (limited is True and parsed.get("first_told")) or (cooling and limited is not False):
            acc.set_video_hold(
                source="error" if cooling else "chat", since=t, recover_at=recover_at,
                recover_source="chat", next_check_at=recover_at + VIDEO_HOLD_BUFFER_S,
                confirmed_at=t if limited else None,
                reason=(acc.last_error if cooling else None)
                or "Muse báo tài khoản đã hết giới hạn tạo video 7 ngày.",
            )
            synced = True

    record: dict[str, Any] = {
        "checked_at": t,
        "found": recover_at is not None,
        "limited": limited,
        "first_video_at": first,
        "recover_at": recover_at,
        "already_recovered": recover_at is not None and not ahead,
        "no_videos": bool(parsed.get("no_videos")),
        "video_count": parsed.get("video_count"),
        "cooldown_synced": synced,
        "reply": " ".join((reply or "").split())[:600],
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
    """Ask Muse about the rolling 7-day window and hide, keep or open the account by it."""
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
        asked_at = pool.wall_time()
        held_before = acc.video_hold is not None
        scope, epoch = pool.readiness_scope(acc), pool.readiness(acc).epoch

        def same_session() -> bool:
            return (pool.get(acc.id) is acc and not pool.login_pending(acc.id)
                    and pool.readiness_scope(acc) == scope and pool.readiness(acc).epoch is epoch)

        try:
            acc.meta["video_asked_at"] = asked_at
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
            if not same_session():
                raise Conflict("Tài khoản đã thay đổi trong lúc kiểm tra.")
            # No await between reading the current state and applying the answer: a job error
            # that came in meanwhile is seen here. An admin who just opened it has the last word.
            now = pool.wall_time()
            record = apply_video_recovery(
                acc, parse_video_recovery_reply(reply, now=now), reply, now=now, asked_at=asked_at,
                may_hide=not (held_before and acc.video_hold is None),
            )
            await pool.persist()
            if events is not None:
                events.update_job(job_id, preview=record.get("reply") or "")
                events.finish_job(job_id, status="succeeded")
            return record
        except Exception as exc:
            if same_session():
                now = pool.wall_time()
                if isinstance(exc, UpstreamAuthError):
                    acc.status, acc.last_error = AccountStatus.INVALID, str(exc)[:500]
                else:
                    note_failed_check(acc, now)
                if isinstance(exc, UpstreamQuotaError):
                    # The chat allowance ran out, which says nothing about videos.
                    acc.status = AccountStatus.COOLING
                    acc.cooldown_until = max(acc.cooldown_until, exc.cooldown_until or now + 6 * 3600)
                    acc.last_error = str(exc)[:500]
                await pool.persist()
            if events is not None:
                events.finish_job(job_id, status="failed", error=str(exc))
            raise


def _last_asked(acc: Account, now: float) -> float:
    record = acc.meta.get("video_recovery")
    values = (acc.meta.get("video_asked_at"), record.get("checked_at") if isinstance(record, dict) else None)
    return max((float(v) for v in values if isinstance(v, (int, float)) and v <= now), default=0.0)


def next_account_to_ask(pool: AccountPool, *, interval_s: float = VIDEO_RECOVERY_INTERVAL_S) -> Account | None:
    """A held account whose check is due, else one healthy idle account for the daily question."""
    now = pool.wall_time()
    accounts = [a for a in pool.all()
                if a.enabled and a.status != AccountStatus.INVALID and not pool.reserved(a.id)]
    due = sorted((a.hold_number("next_check_at") or 0.0, a.id, a) for a in accounts
                 if a.video_hold is not None and (a.hold_number("next_check_at") or 0.0) <= now)
    for *_, acc in due:
        if pool.maintenance_allowed(acc):
            return acc
    # The stored times space the questions out, also over a restart.
    if now - max((_last_asked(a, now) for a in accounts), default=0.0) < SCAN_GAP_S:
        return None
    idle = sorted((_last_asked(a, now), a.id, a) for a in accounts
                  if a.video_hold is None and now - _last_asked(a, now) >= interval_s
                  and now - a.last_used_at >= SCAN_GAP_S)
    return next((acc for *_, acc in idle if pool.can_spare(acc)), None)


async def video_recovery_tick(
    pool: AccountPool,
    driver: MuseDriver,
    *,
    events: EventBus | None = None,
    interval_s: float = VIDEO_RECOVERY_INTERVAL_S,
) -> str | None:
    """Ask at most one account. Returns its id."""
    await pool.drop_overdue_video_holds()
    acc = next_account_to_ask(pool, interval_s=interval_s)
    if acc is None:
        return None
    try:
        rec = await check_account_video_recovery(pool, driver, acc, automatic=True, events=events)
        log.info("video quota check %s: limited=%s recover_at=%s hidden=%s",
                 acc.id, rec.get("limited"), rec.get("recover_at"), acc.video_hold is not None)
    except Conflict:
        log.debug("video quota check skipped busy account %s", acc.id)
    except Exception as exc:
        log.warning("video quota check failed for %s: %s", acc.id, exc)
    return acc.id


async def video_recovery_loop(
    pool: AccountPool,
    driver: MuseDriver,
    *,
    events: EventBus | None = None,
    interval_s: float = VIDEO_RECOVERY_INTERVAL_S,
    poll_s: float = 60.0,
    initial_delay_s: float = 120.0,
) -> None:
    """Confirm held accounts when due and ask each healthy one about once a day."""
    await asyncio.sleep(initial_delay_s)
    while True:
        try:
            await video_recovery_tick(pool, driver, events=events, interval_s=interval_s)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("video_recovery_loop iteration failed")
        await asyncio.sleep(poll_s)
