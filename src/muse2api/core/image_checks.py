"""Validation and safe error messages shared by image API and browser driver."""

from __future__ import annotations

from datetime import datetime, timezone
import re
import time

from ..errors import InvalidRequest, UpstreamRefused

_MISSING = "Thiếu ảnh tham chiếu. Hãy đính kèm ảnh mẫu hoặc mô tả ảnh mới không phụ thuộc ảnh có sẵn."
_EMPTY = "Chưa có mô tả ảnh. Hãy nêu chủ thể hoặc nội dung cần tạo."
_REF_REQUIRED = re.compile(
    r"\b(?:from cast refs?|exact locked reference identit(?:y|ies)|"
    r"(?:use|match|copy|edit|modify|based on|according to) (?:the |this |my )?"
    r"(?:attached|uploaded|provided|supplied|reference) (?:images?|photos?|pictures?)|"
    r"(?:dựa (?:trên|vào)|theo|giống|dùng|sử dụng|chỉnh sửa) (?:như )?(?:bức )?ảnh "
    r"(?:đính kèm|đã tải lên|tham chiếu|mẫu))\b"
)
_POLICY = re.compile(
    r"content policy|safety policy|safety guidelines|violat(?:es?|ion of) (?:our |the )?polic|"
    r"not allowed to (?:create|generate)|chính sách nội dung|vi phạm chính sách|từ chối nội dung"
)
_NEED_IMAGE = re.compile(
    r"(?:upload|provide|attach|send|need|missing|without).{0,85}(?:reference (?:image|photo)|cast ref|"
    r"source image|original photo)|(?:gửi|tải lên|thiếu|cần).{0,40}ảnh (?:mẫu|tham chiếu|gốc)|"
    r"chưa có ảnh đính kèm.{0,80}(?:gửi|tải lên)"
)
_VIDEO_OUTCOME_UNKNOWN = re.compile(
    r"\b(?:outcome_unknown|video_retry_used)\b|"
    r"the video(?:'s|’s| was submitted, but its) result couldn['’]t be confirmed|"
    r"(?:^|[\s{,])\"?ok\"?\s*:\s*false\b"
)
_VIDEO_FAILED = re.compile(
    r"video generation failed|failed to generate (?:the |this |a |single |\d+-second )?video|"
    r"no (?:final )?video(?: file| output)? (?:was )?(?:generated|created|produced|available|to attach)|"
    r"no media files? (?:was|were) (?:generated|created|produced)|"
    r"the video could not be made|"
    r"tạo(?: lại)? video .{0,40}thất bại|không tạo được video|lỗi tạo video|"
    r"không có tệp phương tiện nào được tạo|video .{0,30}chưa tạo được|chưa tạo được video"
)
_ERROR_CODE_PATTERNS = (
    re.compile(r"(?:error\s*code|mã\s*lỗi)\s*[:=]?\s*[`\"']?([a-z][a-z0-9_]{2,60})[`\"']?", re.IGNORECASE),
    re.compile(r"\bkind\s*[:=]\s*[`\"']?([a-z][a-z0-9_]{2,60})[`\"']?", re.IGNORECASE),
    re.compile(r"(?:lỗi|error)\s+([a-z][a-z0-9]*_[a-z0-9_]{2,60})\b", re.IGNORECASE),
)
_ERROR_STATUS_RE = re.compile(r"\b(?:status|mã)\s*[:=]?\s*(\d{3})\b", re.IGNORECASE)
_ERROR_MESSAGE_RE = re.compile(
    r"(?:message|output reported|thông báo)\s*[:=]?\s*[\"“]([^\"”\n]{3,160})[\"”]",
    re.IGNORECASE,
)
_IGNORED_ERROR_CODES = frozenset({
    "video", "image", "audio", "text", "media", "true", "false", "null", "none",
    "status", "code", "error", "unknown", "object",
})


def extract_muse_error(text: str) -> dict[str, str]:
    """Extract structured Muse tool error details (error code, HTTP status, message)."""
    if not text:
        return {}
    detail: dict[str, str] = {}
    for pattern in _ERROR_CODE_PATTERNS:
        for match in pattern.finditer(text):
            candidate = match.group(1).strip().lower()
            if candidate not in _IGNORED_ERROR_CODES and not candidate.isdigit():
                detail["code"] = candidate
                break
        if "code" in detail:
            break
    if status_match := _ERROR_STATUS_RE.search(text):
        detail["status"] = status_match.group(1)
    if msg_match := _ERROR_MESSAGE_RE.search(text):
        detail["message"] = " ".join(msg_match.group(1).split())
    return detail


def format_muse_error(base_message: str, detail: dict[str, str]) -> str:
    """Append Muse's specific error code/status/message to a user-facing failure message."""
    code = detail.get("code")
    if not code:
        return base_message
    parts = [f"Error code: {code}"]
    if detail.get("status"):
        parts.append(f"status {detail['status']}")
    suffix = ", ".join(parts)
    if detail.get("message"):
        suffix = f"{suffix} — {detail['message']}"
    return f"{base_message.rstrip('.')} ({suffix})."


def validate_prompt(prompt: str, refs: int) -> None:
    text = " ".join(prompt.casefold().split())
    if not any(c.isalnum() for c in text) or text in {"tbd", "todo", "null", "undefined", "n/a"}:
        raise InvalidRequest(_EMPTY, code="incomplete_prompt")
    if not refs and _REF_REQUIRED.search(text):
        raise InvalidRequest(_MISSING, code="missing_reference")


_QUOTA_TEXT_RE = re.compile(
    r"weekly\s+(?:usage\s+)?limit|weekly\s+quota|usage\s+limit|limit\s+reached|"
    r"reached\s+(?:your|the)\s+(?:weekly\s+)?limit|hit\s+(?:your|the)\s+(?:weekly\s+)?limit|"
    r"out\s+of\s+(?:credits|quota)|quota\s+exceeded|token\s+limit|"
    r"giới\s+hạn\s+(?:hàng\s+)?tuần|đạt\s+giới\s+hạn|vượt\s+giới\s+hạn|"
    r"hết\s+(?:hạn\s+mức|quota|lượt\s+tạo)",
    re.IGNORECASE,
)
_QUOTA_ERROR_CODES = frozenset({
    "quota_exceeded", "weekly_limit", "weekly_limit_exceeded", "weekly_quota_exceeded",
    "usage_limit_exceeded", "rate_limit_exceeded", "insufficient_quota",
    "out_of_credits", "out_of_quota", "token_limit_exceeded", "limit_reached",
})
_WEEKLY_HINT_RE = re.compile(r"weekly|hàng\s+tuần|giới\s+hạn\s+tuần", re.IGNORECASE)
_MONTHS = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
    "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7,
    "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
}
_RESET_EN_DATE_RE = re.compile(
    r"(?:resets?\s+(?:on\s+)?|until\s+)?\b("
    + "|".join(_MONTHS)
    + r")\.?\s+(\d{1,2})(?:,?\s*(\d{4}))?\b",
    re.IGNORECASE,
)
_RESET_VI_DATE_RE = re.compile(
    r"(?:đặt\s+lại\s+vào\s+(?:ngày\s+)?|ngày\s+)?(\d{1,2})\s*(?:thg|tháng|/)\s*(\d{1,2})(?:[,\s/]+(\d{4}))?\b",
    re.IGNORECASE,
)
_RESET_REL_RE = re.compile(
    r"(?:resets?\s+in|try\s+again\s+in|đặt\s+lại\s+sau|thử\s+lại\s+sau)\s+(\d+)\s*"
    r"(days?|ngày|hours?|giờ|minutes?|mins?|phút)",
    re.IGNORECASE,
)
DEFAULT_WEEKLY_COOLDOWN_S = 6 * 3600


def parse_reset_timestamp(text: str, now: float | None = None) -> float | None:
    """Parse a quota reset date or relative duration from Muse text into unix seconds."""
    if not text:
        return None
    base = time.time() if now is None else now
    if rel := _RESET_REL_RE.search(text):
        amount = int(rel.group(1))
        unit = rel.group(2).lower()
        mult = 86400 if unit.startswith(("day", "ng")) else 3600 if unit.startswith(("hour", "gi")) else 60
        target = base + amount * mult
        return max(base + 1800, min(target, base + 8 * 86400))

    cur = datetime.fromtimestamp(base, tz=timezone.utc)
    month = day = year = None
    if m := _RESET_EN_DATE_RE.search(text):
        month = _MONTHS.get(m.group(1).lower())
        day = int(m.group(2))
        year = int(m.group(3)) if m.group(3) else cur.year
    elif m := _RESET_VI_DATE_RE.search(text):
        day = int(m.group(1))
        month = int(m.group(2))
        year = int(m.group(3)) if m.group(3) else cur.year
    if month and day and 1 <= month <= 12 and 1 <= day <= 31:
        for yr in (year, (year or cur.year) + 1):
            try:
                dt = datetime(yr or cur.year, month, day, 23, 59, tzinfo=timezone.utc)
            except ValueError:
                continue
            ts = dt.timestamp()
            if ts > base + 300:
                return min(ts, base + 8 * 86400)
    return None


def is_quota_failure(text: str, provider_code: str | None = None) -> bool:
    if provider_code and provider_code.lower() in _QUOTA_ERROR_CODES:
        return True
    return bool(text and _QUOTA_TEXT_RE.search(text))


def quota_failure(text: str, detail: dict[str, str] | None = None,
                  now: float | None = None) -> UpstreamRefused:
    """Build a clear quota/weekly-limit UpstreamRefused carrying cooldown_until."""
    info = detail if detail is not None else extract_muse_error(text)
    provider_code = info.get("code")
    base_now = time.time() if now is None else now
    weekly = bool(_WEEKLY_HINT_RE.search(text) or (provider_code and "weekly" in provider_code))
    reset_ts = parse_reset_timestamp(text, now=base_now)
    if reset_ts is None and weekly:
        reset_ts = base_now + DEFAULT_WEEKLY_COOLDOWN_S
    base_msg = (
        "Tài khoản Muse AI đã đạt giới hạn tuần (Weekly limit) — tự động tạm ẩn tài khoản đến khi được cấp lại."
        if weekly
        else "Tài khoản Muse AI đã hết hạn mức (Quota) — tự động tạm ẩn tài khoản."
    )
    return UpstreamRefused(
        format_muse_error(base_msg, info),
        code="upstream_quota_exhausted",
        provider_code=provider_code or ("weekly_limit" if weekly else "quota_exceeded"),
        cooldown_until=reset_ts,
    )


def text_failure(text: str, kind: str = "image") -> UpstreamRefused | None:
    reply = " ".join(text.casefold().split())
    detail = extract_muse_error(text)
    provider_code = detail.get("code")
    if is_quota_failure(text, provider_code):
        return quota_failure(text, detail)
    if _POLICY.search(reply):
        return UpstreamRefused(
            format_muse_error("Muse AI từ chối nội dung. Vui lòng xem lại yêu cầu. Không tự động gửi lại.", detail),
            code="content_refused", provider_code=provider_code,
        )
    if _NEED_IMAGE.search(reply):
        return UpstreamRefused(_MISSING, code="missing_reference")
    if re.search(r"\bi (?:can['’]t|cannot) generate (?:that|this) (?:exact )?(?:portrait|image|video)\b", reply):
        label = "video" if kind == "video" else "ảnh"
        return UpstreamRefused(
            format_muse_error(f"Muse AI từ chối tạo {label} theo mô tả này. Hãy xem lại yêu cầu.", detail),
            code="content_refused", provider_code=provider_code,
        )
    if kind == "video":
        if _VIDEO_OUTCOME_UNKNOWN.search(reply) and provider_code in (None, "outcome_unknown", "video_retry_used"):
            return UpstreamRefused(
                format_muse_error(
                    "Muse AI báo lỗi tạo video (outcome_unknown / không xác nhận được kết quả). "
                    "Kiểm tra lịch sử trên Muse trước khi gửi lại.",
                    detail,
                ),
                code="video_outcome_unknown", provider_code=provider_code,
            )
        if provider_code or _VIDEO_FAILED.search(reply) or any(s in reply for s in (
            "wasn't generated", "wasn’t generated", "couldn't generate", "couldn’t generate",
            "cannot generate", "no final video file",
        )):
            return UpstreamRefused(
                format_muse_error("Muse AI báo tạo video thất bại, không có tệp video nào được tạo ra.", detail),
                code="video_not_generated", provider_code=provider_code,
            )
        return None
    if provider_code or any(s in reply for s in (
        "wasn't generated", "wasn’t generated", "couldn't generate", "couldn’t generate",
        "no final image file", "cannot generate", "không tạo được ảnh",
    )):
        return UpstreamRefused(
            format_muse_error("Muse AI chỉ trả lời bằng chữ, chưa có ảnh. Kiểm tra mô tả và ảnh mẫu.", detail),
            code="image_not_generated", provider_code=provider_code,
        )
    return None
