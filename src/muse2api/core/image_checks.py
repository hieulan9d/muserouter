"""Validation and safe error messages shared by image API and browser driver."""

from __future__ import annotations

import re
import time
import unicodedata
from datetime import UTC, datetime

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
_REF = r"(?:(?:reference|source|original|attached|uploaded)\s+(?:images?|photos?|pictures?)|cast\s+refs?)"
_DET = r"(?:(?:the|a|an|any|your|that|this|those|these|actual|original|one|\d+)\s+){0,3}"
_REF_VI = r"ảnh\s*(?:mẫu|tham\s+chiếu|gốc|đính\s+kèm)"
# Muse says that the picture is not there ...
_IMAGE_ABSENT = re.compile(
    r"(?<!n['’]t )(?<!not )(?<!no )\b(?:need|require)s?\s+(?:to\s+(?:see|have|receive|get)\s+|"
    r"you\s+to\s+(?:upload|send|attach|provide|share)\s+)?" + _DET + _REF +
    r"|\b(?:missing|without)\s+" + _DET + _REF +
    r"|" + _REF + r"\s+(?:(?:is|are|was|were)\s+(?:still\s+)?(?:missing|absent|not\s+(?:attached|provided|uploaded|received|included))"
    r"|(?:was|were|is|are|did|has|have)n['’]t\s+(?:been\s+)?(?:attached|provided|uploaded|received|included|come|arrive|available|visible))"
    r"|(?:\b(?:do|did|can|could|have)(?:n['’]t|\s+not)|\bcannot|\bnever)\s+(?:actually\s+)?"
    r"(?:see|find|have|receive|received|got|get|attach|upload|view|access|open)\s+" + _DET + _REF +
    r"|\bno\s+" + _REF + r"(?:\s+(?:was|were|is|are|has|have|attached|provided|found|yet)\b|\s*(?:$|[,.;—–]))"
    r"|(?<!không )\bthiếu\s+(?:\w+\s+){0,2}" + _REF_VI +
    r"|\b(?:chưa|không)\s+(?:có|thấy|nhận\s+được|tìm\s+thấy|xem\s+được|mở\s+được)\s+(?:\w+\s+){0,3}" + _REF_VI +
    r"|" + _REF_VI + r"\s+(?:\w+\s+){0,2}(?:bị\s+thiếu|(?:chưa|không)\s+(?:được\s+)?(?:gửi|tải|đính))"
    r"|\bcần\s+(?:thêm\s+|đính\s+kèm\s+|bạn\s+(?:gửi|tải\s+lên|đính\s+kèm)\s+)(?:\w+\s+){0,3}" + _REF_VI
)
# ... or only asks for one, which can also be advice for the next attempt.
_IMAGE_ASKED = re.compile(
    r"\b(?:please|(?:can|could|would)\s+you)\s+(?:please\s+)?(?:upload|provide|attach|send|share)\b.{0,40}?" + _REF +
    r"|\b(?:bạn|vui\s+lòng|hãy|xin)\s+(?:(?:hãy|có\s+thể|vui\s+lòng)\s+)?(?:gửi|tải\s+lên|đính\s+kèm|bổ\s+sung)\b.{0,25}" + _REF_VI
)
_ASK_IS_ADVICE = re.compile(r"\b(?:again|later|next\s+time|new\s+(?:thread|chat))\b|\blại\b|\blần\s+sau\b")
_GOES_ON = re.compile(
    r"\bso\s+i(?:['’]ll|\s+will|['’]m|\s+am|\s+went)\s+(?!need|wait|not|unable)|\bnên\s+(?:tôi|mình|em)\s+(?:sẽ|đã|đang)\b")
_IN_PROGRESS = re.compile(
    r"\b(?:started generating|launching (?:a )?subagent|launched subagent|"
    r"generating (?:your |the |a )?(?:video|image)|creating (?:your |the |a )?(?:video|image)|"
    r"working on (?:your |the |this )?(?:video|image)|in progress|please wait)\b|"
    r"đang (?:tạo|xử lý|dựng|render) (?:video|ảnh)|vui lòng chờ|chờ (?:một chút|xíu|thêm)",
    re.IGNORECASE,
)
# Muse says it is at it again by itself: whatever failed before, a result may still come.
_RETRYING = re.compile(
    r"\b(?:i['’]m|i am|now|currently|automatically)\s+(?:retrying|trying again)\b|"
    r"\bretrying\s+(?:now|it|the (?:video|image|generation))\b|\bđang\s+thử\s+lại\b",
)
_VIDEO_OUTCOME_UNKNOWN = re.compile(
    r"\b(?:outcome_unknown|video_retry_used)\b|"
    r"the video(?:'s|’s| was submitted, but its) result couldn['’]t be confirmed|"
    r"(?:^|[\s{,])\"?ok\"?\s*:\s*false\b"
)
_UNCONFIRMED_CODES = frozenset({"outcome_unknown", "video_retry_used"})
_UNCONFIRMED = re.compile(
    r"\b(?:outcome_unknown|video_retry_used)\b|result couldn['’]t be confirmed|"
    r"\b(?:may|might) have been (?:created|generated|made|produced|submitted)|"
    r"(?:was|been|already) submitted\b|"
    r"(?:chưa|không) (?:rõ|xác nhận được|xác minh được).{0,30}(?:kết quả|video|ảnh)"
)
_PARTIAL = re.compile(r"\b(?:partially|only (?:one|\d+) of|\d+ (?:out )?of (?:the )?\d+ (?:images?|videos?|clips?))\b|một phần")
_MADE = {
    kind: re.compile(
        r"\bhere(?:['’]s|\s+is|\s+are)\s+(?:your|the|a)\s+(?:[\w:-]+\s+){0,4}?" + noun +
        r"\b(?!\s+(?:brief|prompt|plan|idea|script|generation|limit|tool))"
        r"|\bi(?:['’]ve|\s+have)?\s+(?:created|generated|made|attached|rendered)\s+(?:your|the|a)\s+(?:[\w:-]+\s+){0,4}?"
        + noun + r"\b(?!\s+(?:brief|prompt|plan|idea|script))"
        r"|\b" + noun + r"\s+(?:is|are)\s+(?:now\s+)?(?:ready|attached|done|complete)\b"
        r"|\bđây\s+là\s+(?:\w+\s+)?" + noun_vi +
        r"|\b" + noun_vi + r"\s+(?:\w+\s+){0,3}đã\s+(?:sẵn\s+sàng|(?:được\s+)?tạo\s+xong|hoàn\s+(?:thành|tất))"
    )
    for kind, noun, noun_vi in (
        ("video", r"(?:videos?|clips?|mp4)", r"video"),
        ("image", r"(?:images?|photos?|pictures?|posters?|portraits?)", r"(?:ảnh|hình|bức)"),
    )
}
_VIDEO_FAILED = re.compile(
    r"video generation failed|failed to generate .{0,40}\bvideo\b|"
    r"no (?:[\w-]+ ){0,2}(?:video|mp4|clip)(?: file| output)? (?:was |has been )?"
    r"(?:generated|created|produced|rendered|returned|available|to attach)|\bstill no (?:video|mp4|clip)\b|"
    r"no media files? (?:was|were) (?:generated|created|produced)|"
    r"video (?:was|could)(?: not|n['’]t) (?:be )?(?:generated|created|produced|made|rendered)|"
    r"tạo(?: lại)? video .{0,40}thất bại|không tạo được video|lỗi tạo video|"
    r"không có (?:tệp phương tiện|video mới) nào được tạo|"
    r"video .{0,30}(?:chưa tạo được|không được tạo)|chưa tạo được video"
)
_IMAGE_FAILED = re.compile(
    r"image generation failed|no (?:[\w-]+ ){0,2}(?:image|picture|photo)(?: file| output)? (?:was |has been )?"
    r"(?:generated|created|produced|returned|to attach)|image (?:was|could)(?: not|n['’]t) (?:be )?(?:generated|created|produced|made)|"
    r"tạo(?: lại)? ảnh .{0,40}thất bại|không tạo được ảnh|lỗi tạo ảnh|chưa tạo được ảnh"
)
_NOT_GENERATED = (
    "wasn't generated", "wasn’t generated", "couldn't generate", "couldn’t generate", "cannot generate",
)
_NOT_GENERATED_KIND = {
    "video": (*_NOT_GENERATED, "no final video file"),
    "image": (*_NOT_GENERATED, "was not created", "no new image was produced", "no final image file",
              "không tạo được ảnh"),
}
# A breakdown, as opposed to "I couldn't generate it", which can follow from a missing picture or a refusal.
_BROKE_DOWN = re.compile(
    r"generation (?:just )?failed|failed to (?:generate|create|render|produce)|timed out|\bcrashed\b|"
    r"\b(?:an|internal|server|unexpected) error\b|thất bại|\blỗi (?:tạo|hệ thống|máy chủ|kỹ thuật)"
)
_CANT_MAKE = re.compile(
    r"(?:\b(?:ca|could|was|wo|did)n['’]t|\bcannot|\b(?:could|was|did) not|\bunable to|\bfailed to)\s+(?:be\s+|able\s+to\s+)?"
    r"(?:generate|create|make|produce|render|finish|complete|start|generated|created|made|produced|rendered)|"
    r"không (?:thể )?(?:tạo|dựng|render)"
)
_SOFT_REFUSAL = re.compile(r"\bi (?:can['’]t|cannot) generate (?:that|this) (?:exact )?(?:portrait|image|video)\b")
_OVERLOADED_ERROR_CODES = frozenset({
    "overloaded", "overloaded_error", "service_overloaded",
    "video_service_overloaded", "image_service_overloaded", "media_service_overloaded",
    "model_overloaded", "server_overloaded", "backend_overloaded",
    "service_unavailable", "temporarily_unavailable", "high_demand", "capacity_exhausted",
})
_ADV = r"(?:(?:currently|temporarily|still|very|really|extremely|too|just|so|a\s+bit|now)\s+){0,3}"
# The service itself is named, so these count in a page or a dialog too.
_SERVICE_OVERLOADED = re.compile(
    r"\b(?:service|servers?|system|backend|workers?|model|engine|generator|muse(?:\s+ai)?|(?:video|image|media)\s+generation)\s+"
    r"(?:(?:is|was|are|were|(?:appears|seems)\s+to\s+be)\s+)?" + _ADV + r"(?:overloaded|busy|unavailable|swamped)\b"
    r"|\bmodel_overloaded\b"
    r"|\b(?:dịch\s+vụ|máy\s+chủ|hệ\s+thống|mô\s+hình|server|muse(?:\s+ai)?)(?:\s+tạo\s+(?:video|ảnh))?(?:\s+của\s+muse(?:\s+ai)?)?\s+"
    r"(?:(?:hiện|đang|bị|tạm\s+thời|vẫn|quá|rất)\s+){0,4}(?:quá\s+tải|bận|không\s+khả\s+dụng)\b",
    re.IGNORECASE,
)
# No service is named: only in a reply that also failed or says to try again.
_BUSY = re.compile(
    r"\b(?:is|was|are|were|been|being|got|['’]re|currently|temporarily)\s+" + _ADV + r"overloaded\b"
    r"|\btemporarily\s+unavailable\b"
    r"|\b(?:we|things)(?:['’]re|\s+are)\s+" + _ADV + r"(?:busy|swamped)\b"
    r"|(?:\b(?:is|are|currently|experiencing|seeing|under|of|to)|['’]re|^|[—–-]\s)\s*"
    r"(?:(?:in|very|unusually|extremely|really|such|the|a|currently|experiencing|seeing|under)\s+){0,3}"
    r"(?:high|heavy|peak)\s+(?:demand|traffic|load|volume)\b"
    r"|(?:\b(?:currently|we\s+are|(?:servers?|muse|system|service|generator|model|generation)\s+(?:is|are|was|were))|\bwe['’]re)\s+"
    + _ADV + r"(?:at|over)\s+(?:(?:full|max|maximum|peak)\s+)?capacity\b"
    r"|\btoo\s+many\s+(?:requests|users|people)\b"
    r"|(?:^|\b(?:hiện|đang|bị|do|vì)\s+)(?:(?:hiện|đang|bị|tạm\s+thời)\s+){0,3}quá\s+tải\b"
    r"|\b(?:rất|quá|đang|có)\s+(?:(?:rất|quá)\s+)?(?:đông|nhiều)\s+(?:người\s+(?:dùng|sử\s+dụng)|yêu\s+cầu|lượt\s+truy\s+cập)\b"
    r"|\b(?:lượng\s+(?:truy\s+cập|yêu\s+cầu|người\s+dùng)|nhu\s+cầu)\s+(?:(?:hiện|đang|rất|quá|tăng)\s+){0,3}(?:cao|lớn)\b",
    re.IGNORECASE,
)
_TRY_LATER = re.compile(
    r"\b(?:try|retry)\b.{0,40}\b(?:again|later|soon|shortly|minutes?|moments?)\b|\btry\s+again\b|"
    r"thử\s+lại|quay\s+lại\s+sau", re.IGNORECASE)
_ERROR_CODE_PATTERNS = (
    re.compile(r"(?:error\s*code|mã\s*lỗi)\s*[:=]?\s*[`\"']?([a-z][a-z0-9_]{2,60})[`\"']?", re.IGNORECASE),
    re.compile(r"\bkind\s*[:=]\s*[`\"']?([a-z][a-z0-9_]{2,60})[`\"']?", re.IGNORECASE),
    re.compile(r"(?:lỗi|error)\s+([a-z][a-z0-9]*_[a-z0-9_]{2,60})\b", re.IGNORECASE),
)
_ERROR_STATUS_RE = re.compile(r"\b(?:status|mã)\s*[:=]?\s*(\d{3})\b", re.IGNORECASE)
_ERROR_MESSAGE_RE = re.compile(
    r"(?:error_message|message|output reported|thông báo|\(status\s*\d{3}\))\s*[:=]?\s*[\"“]([^\"”\n]{3,200})[\"”]",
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


def summarize_muse_reply(text: str, max_len: int = 220) -> str:
    """Compact Muse's raw reply text into a single readable diagnostic snippet."""
    if not text:
        return ""
    cleaned = " ".join(text.replace("\r", "\n").split())
    if len(cleaned) <= max_len:
        return cleaned
    return cleaned[: max_len - 1].rstrip() + "…"


def format_muse_error(base_message: str, detail: dict[str, str], *, raw_text: str = "") -> str:
    """Append Muse's specific error code/status/message (or reply snippet) to a failure message."""
    code = detail.get("code")
    if code:
        parts = [f"Error code: {code}"]
        if detail.get("status"):
            parts.append(f"status {detail['status']}")
        suffix = ", ".join(parts)
        if detail.get("message"):
            suffix = f"{suffix} — {detail['message']}"
        return f"{base_message.rstrip('.')} ({suffix})."
    if detail.get("message"):
        parts = [f"status {detail['status']}"] if detail.get("status") else []
        parts.append(detail["message"])
        return f"{base_message.rstrip('.')} ({' — '.join(parts)})."
    snippet = summarize_muse_reply(raw_text)
    if snippet:
        return f"{base_message.rstrip('.')} — Muse: {snippet}"
    return base_message


def validate_prompt(prompt: str, refs: int) -> None:
    text = " ".join(prompt.casefold().split())
    if not any(c.isalnum() for c in text) or text in {"tbd", "todo", "null", "undefined", "n/a"}:
        raise InvalidRequest(_EMPTY, code="incomplete_prompt")
    if not refs and _REF_REQUIRED.search(text):
        raise InvalidRequest(_MISSING, code="missing_reference")


# Only wording that says this account ran out hides it. A reply can mention limits for other reasons:
# a length limit, a question about another service, words to draw in a poster.
_LIMIT_KIND = r"(?:(?:current|free|weekly|daily|monthly|usage|plan|account|message|generation|credit|token|video|image|media|render)\s+){0,3}"
_LIMIT_END = r"(?!\s+(?:of|on|in|for(?!\s+(?:today|now|(?:this|the)\s+(?:day|week|month))))\b)"
_PERIOD = r"(?:weekly|daily|monthly|(?:7|seven)[- ]day)"
_LIMIT_NOUN = r"(?:(?:video|image|media|usage|generation)\s+){0,2}(?:limit|quota|budget|allowance|cap)\b"
_ACCOUNT_LIMIT_RE = re.compile(
    r"\b(?:you|(?:your|the|this)\s+account)(?:['’](?:ve|re)|\s+(?:have|has|are|is))?(?:\s+(?:already|now|currently))?\s+"
    r"(?:(?:reached|hit|exceeded|used\s+up|used\s+all(?:\s+of)?)\s+(?:your|the|its|all)?\s*"
    + _LIMIT_KIND + r"(?:limit|quota|credits|tokens|allowance|budget)\b" + _LIMIT_END +
    r"|(?:run\s+|ran\s+)?out\s+of\s+" + _LIMIT_KIND + r"(?:quota|credits|tokens|budget)\b)"
    r"|\b(?:your\s+|the\s+)?(?:weekly|daily|monthly|usage|plan|account|credit|video|image|media|7[- ]day)\s+"
    r"(?:(?:video|image|media|usage|generation)\s+){0,2}(?:limit|quota|budget)"
    r"(?:\s+(?:for|in)\s+(?:the\s+)?(?:last|past|this)?\s*(?:\d+\s+(?:days?|hours?)|week|day|month))?\s+"
    r"(?:(?:has|been|was|is|already)\s+)*(?:reached|exceeded|exhausted|used\s+up)\b"
    r"|\bblocked\s+by\s+(?:the\s+|your\s+)?(?:7[- ]day|weekly|daily|monthly|video|image|media|usage)\s+"
    r"(?:(?:video|image|media|usage|generation)\s+){0,2}(?:limit|quota|budget)\b"
    r"|\bvideo_limit_reached\s*[:=]\s*true\b"
    r"|\bvideo_daily_budget_exhausted\b"
    r"|^(?:out\s+of\s+(?:quota|credits)|quota\s+exceeded)\b"
    # The period makes it the account's allowance, whoever is named: "we hit the weekly video limit".
    r"|\b(?:hit|reached|exceeded|used\s+up|exhausted|due\s+to|because\s+of|blocked\s+(?:by|due\s+to|until))\s+"
    r"(?:(?:the|your|its|this\s+account['’]s)\s+)?" + _PERIOD + r"\s+" + _LIMIT_NOUN + _LIMIT_END +
    r"|\b" + _PERIOD + r"\s+" + _LIMIT_NOUN + r"\s+(?:(?:has|have|is|was|still|again|also|already|currently)\s+)*"
    r"(?:block(?:ed|s|ing)|prevent(?:ed|s|ing)|stopp(?:ed|ing))\b"
    r"|\b(?:no|zero|0)\s+(?:more\s+)?(?:(?:video|image|media|generation)\s+){0,2}(?:credits|quota)\s+(?:left|remaining|available)\b"
    r"|(?:\b(?:bạn|tài\s+khoản(?:\s+(?:này|của\s+bạn))?)\s+(?:hiện\s+)?|(?<=\bvì\s)|(?<=\bdo\s)|(?<=[:—–-]\s)|^)(?:đã\s+|đang\s+)?"
    r"(?:(?:đạt|chạm|vượt)(?:\s+(?:đến|tới|quá|mức))?\s+(?:giới\s+hạn|hạn\s+mức)"
    r"|(?:dùng\s+|sử\s+dụng\s+)?hết\s+(?:hạn\s+mức|quota|lượt|giới\s+hạn))"
    r"(?!\s+(?:về\s+|số\s+|của\s+)?(?:ký\s+tự|độ\s+dài|kích\s+thước|dung\s+lượng|thời\s+lượng|từ|ảnh|tệp|\d))"
    r"|\b(?:giới\s+hạn|hạn\s+mức)\s+(?:tạo\s+)?(?:video|ảnh|tuần|hàng\s+tuần|7\s+ngày)(?:\s+(?:7\s+ngày|tuần\s+này|hàng\s+tuần))?\s+(?:(?:đã|đang|vẫn|hiện|bị)\s+){0,3}(?:hết|cạn|đạt|chạm|vượt|chặn)\b"
    r"|\bchặn\s+(?:bởi|do|vì)\s+(?:giới\s+hạn|hạn\s+mức)\b",
    re.IGNORECASE,
)
# "If you've reached ..." is advice. Only the clause with the limit counts: "I'll retry when I can — limit reached".
_CONDITION_RE = re.compile(r"\b(?:if|when|whenever|once|unless|until|whether|nếu|khi)\b(?!\s+(?:i|we)\s+tried)", re.IGNORECASE)
_CLAUSE_RE = re.compile(r"[;:—–]|\s-\s|\b(?:because|since|vì)\b", re.IGNORECASE)
_GENERAL_RE = re.compile(r"^\s*(?:when|if|once|khi|nếu)\s+(?:you|users?|someone|an?|bạn|người)\b", re.IGNORECASE)
# The negation has to be about the limit: "it's not that you've reached ...", never "I can't create it - limit reached".
_NEGATION_RE = re.compile(
    r"(?:\b(?:is|was|it['’]s|that['’]s)\s+not|\b(?:is|was)n['’]t)\s+(?:true\s+)?(?:because|since|that|due\s+to|a\s+case\s+of)?\s*$"
    r"|(?:n['’]t|\bnot|\bnever)\s+(?:mean|think|say|said|believe|show|indicate|hit|reached|exceeded|used\s+up)(?:\s+that)?\s*$"
    r"|\b(?:no|any)\s+(?:sign|indication|evidence)\s+(?:that\s+|of\s+)?$"
    r"|(?:\b(?:not|never|yet\s+to)|n['’]t)(?:\s+(?:yet|been|actually|currently))*\s*$"
    r"|\b(?:không|chưa|chẳng)\s+(?:(?:phải|hề|bị|có\s+nghĩa|nghĩa|là|do|vì|rằng)\s+)*(?:bạn\s+|tài\s+khoản\s+)?$",
    re.IGNORECASE,
)
_QUOTED_RE = re.compile(r"```.*?(?:```|$)|`[^`]*`|\"[^\"]*\"|“[^”]*”|«[^»]*»", re.DOTALL)
_SENTENCE_RE = re.compile(r"[^.!?\n]+[.!?]*")
_RESET_WORD_RE = re.compile(
    r"(?:reset|try\s+again|until|available\s+again|renew|refresh|đặt\s+lại|thử\s+lại|cấp\s+lại|làm\s+mới)[^\n]{0,60}",
    re.IGNORECASE)
_NOTICE_MAX_CHARS = 500
"""A limit notice is short; longer text is an answer that talks about limits."""
_QUOTA_ERROR_CODES = frozenset({
    "quota_exceeded", "weekly_limit", "weekly_limit_exceeded", "weekly_quota_exceeded",
    "weekly_video_limit", "weekly_video_limit_exceeded", "video_limit_exceeded",
    "video_daily_budget_exhausted", "daily_budget_exhausted", "video_budget_exhausted",
    "video_limit_reached", "video_quota_exceeded", "media_quota_exceeded",
    "limit_reached", "weekly_limit_reached",
    "usage_limit_exceeded", "insufficient_quota", "insufficient_credits",
    "credit_limit_exceeded", "out_of_credits", "out_of_quota",
})
"""Not ``rate_limit_exceeded`` or ``token_limit_exceeded``: too fast or too long is not used up."""
_WEEKLY_HINT_RE = re.compile(
    r"weekly|last\s+7\s+days|past\s+7\s+days|7[- ]days?|7\s+ngày|video_daily_budget_exhausted|video_limit_reached|"
    r"this\s+week|for\s+the\s+week|hàng\s+tuần|giới\s+hạn(?:\s+tạo\s+video)?\s+tuần|tuần\s+này",
    re.IGNORECASE,
)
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
"""For callers that must pick a time themselves; nothing here assumes it."""
_RESET_MAX_AHEAD_S = 40 * 86400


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

    cur = datetime.fromtimestamp(base, tz=UTC)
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
                dt = datetime(yr or cur.year, month, day, 23, 59, tzinfo=UTC)
            except ValueError:
                continue
            ts = dt.timestamp()
            if ts > base + _RESET_MAX_AHEAD_S:
                return None  # a date that has passed, not the one in the next year
            if ts > base + 300:
                return min(ts, base + 8 * 86400)
    return None


def account_limit(text: str) -> str | None:
    """The sentence in which Muse says that this account ran out, if there is one."""
    if not text:
        return None
    # Long answers that mention limits far into the text are discussions, not notices;
    # a real Muse refusal states the limit in its opening notice even if it appends a long brief summary.
    head = text[:_NOTICE_MAX_CHARS]
    for found in _SENTENCE_RE.finditer(_QUOTED_RE.sub(" ", head)):
        sentence = found.group().strip(" \t*_#>-•")
        hit = _ACCOUNT_LIMIT_RE.search(sentence)
        if not hit or sentence.endswith("?"):
            continue
        before = sentence[:hit.start()]
        if (not _CONDITION_RE.search(_CLAUSE_RE.split(before)[-1]) and not _NEGATION_RE.search(before)
                and not _GENERAL_RE.match(sentence[hit.end():])):
            return " ".join(sentence.split())
    return None


def limit_reset(text: str, now: float | None = None) -> float | None:
    """When the account can be used again; None when the text does not tell."""
    # Other dates on the page say nothing about the reset.
    return parse_reset_timestamp("\n".join(_RESET_WORD_RE.findall(text or "")), now=now)


def is_weekly_limit(text: str) -> bool:
    """The limit Muse reports is the weekly one. Other mentions of a week do not count."""
    about = [account_limit(text) or ""]
    about += [m.group() for m in _SENTENCE_RE.finditer(text[:_NOTICE_MAX_CHARS])
              if re.search(r"limit|quota|budget|giới\s+hạn|hạn\s+mức", m.group(), re.IGNORECASE)]
    return bool(_WEEKLY_HINT_RE.search(" ".join(about)))


def quota_provider_code(text: str, code: str | None = None) -> str:
    """Muse's own quota code, or which limit the text is about."""
    if is_quota_code(code):
        return str(code).lower()
    return "weekly_limit" if is_weekly_limit(text) else "quota_exceeded"


_PAGE_LINE_PREFIX_RE = re.compile(
    r"^(?:[•*\-–—]\s*|(?:error|failed|lỗi|thất\s+bại)\s*[:—–-]\s*)+",
    re.IGNORECASE,
)


def page_limit(text: str) -> str | None:
    """The notice in the text of a page or dialog, with the lines after it.

    That text also holds the prompt and page controls, so a notice has to be a line of its own.
    """
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    for i, line in enumerate(lines):
        cleaned = _PAGE_LINE_PREFIX_RE.sub("", line).strip()
        if len(cleaned) <= 200 and _ACCOUNT_LIMIT_RE.match(cleaned) and account_limit(cleaned):
            return "\n".join(lines[i:i + 3])
    return None


def says_nothing_made(text: str, kind: str | None = None) -> bool:
    """Muse states that no file came out, e.g. "No video was produced"."""
    reply = " ".join(text.casefold().split())
    patterns = [_VIDEO_FAILED] if kind == "video" else [_IMAGE_FAILED] if kind == "image" else [_VIDEO_FAILED, _IMAGE_FAILED]
    working = _IN_PROGRESS.search(reply)
    # "There's no video to attach yet, still in progress" is not the end of it.
    return any(not (working and hit.group().endswith(("available", "to attach")))
               for pattern in patterns for hit in pattern.finditer(reply))


def may_exist(text: str, kind: str | None = None) -> bool:
    """Muse's text leaves open whether something was made, so nobody may send the job again."""
    reply = " ".join(text.casefold().split())
    if _UNCONFIRMED.search(reply) or _RETRYING.search(reply) or _PARTIAL.search(reply):
        return True
    failed = says_nothing_made(reply)
    if not failed and any(made.search(reply) for key, made in _MADE.items() if kind in (None, key)):
        return True
    return bool(_IN_PROGRESS.search(reply)) and not (
        failed or _BROKE_DOWN.search(reply) or _CANT_MAKE.search(reply))


def _refusal(message: str, text: str, kind: str | None = None, *, code: str,
             provider_code: str | None = None, cooldown_until: float | None = None) -> UpstreamRefused:
    """A refusal in Muse's own words; ``not_created`` unless they leave that open."""
    error = UpstreamRefused(message, code=code, provider_code=provider_code,
                            cooldown_until=cooldown_until, muse_message=text)
    if not may_exist(text, kind):
        error.acceptance = "not_created"
    return error


def quota_failure(text: str, detail: dict[str, str] | None = None,
                  now: float | None = None, kind: str | None = None) -> UpstreamRefused:
    """Build a clear quota/weekly-limit UpstreamRefused.

    ``cooldown_until`` is only what the text states. Another account may take the job when
    the refusal is definite."""
    info = detail if detail is not None else extract_muse_error(text)
    provider_code = quota_provider_code(text, info.get("code"))
    weekly = bool(_WEEKLY_HINT_RE.search(provider_code.replace("_", " "))
                  or _WEEKLY_HINT_RE.search(provider_code)) or is_weekly_limit(text)
    base_msg = (
        "Tài khoản Muse AI đã đạt giới hạn tuần (Weekly limit) — tự động tạm ẩn tài khoản đến khi được cấp lại."
        if weekly
        else "Tài khoản Muse AI đã hết hạn mức (Quota) — tự động tạm ẩn tài khoản."
    )
    error = _refusal(format_muse_error(base_msg, info, raw_text=text), text, kind,
                     code="upstream_quota_exhausted", provider_code=provider_code,
                     cooldown_until=limit_reset(text, now=now))
    error.retryable = error.acceptance == "not_created"
    return error


def is_quota_code(provider_code: str | None) -> bool:
    return (provider_code or "").lower() in _QUOTA_ERROR_CODES


def is_overloaded_code(provider_code: str | None) -> bool:
    return (provider_code or "").lower() in _OVERLOADED_ERROR_CODES


def _is_busy(text: str, *, named_only: bool) -> bool:
    """A sentence reports that the service is overloaded, not one that discusses or quotes it."""
    reply = text[:_BUSY_MAX_CHARS]
    told = not named_only and (_TRY_LATER.search(reply) or _BROKE_DOWN.search(reply.casefold())
                               or _CANT_MAKE.search(reply.casefold()) or _VIDEO_FAILED.search(reply.casefold())
                               or _IMAGE_FAILED.search(reply.casefold()))
    for found in _SENTENCE_RE.finditer(_QUOTED_RE.sub(" ", reply)):
        sentence = found.group().strip(" \t*_#>-•")
        hit = _SERVICE_OVERLOADED.search(sentence) or (_BUSY.search(sentence) if told else None)
        if hit and not sentence.endswith("?") and not _CONDITION_RE.search(
                _CLAUSE_RE.split(sentence[:hit.start()])[-1]):
            return True
    return False


_BUSY_MAX_CHARS = 1500


def is_service_overloaded(text: str, detail: dict[str, str] | None = None, *,
                          named_only: bool = False) -> bool:
    """True when Muse reports its video/image generation service is overloaded.

    ``named_only``: for the text of a page, which also holds the prompt."""
    info = detail if detail is not None else extract_muse_error(text)
    return is_overloaded_code(info.get("code")) or _is_busy(text or "", named_only=named_only)


def overloaded_failure(text: str, kind: str = "video",
                       detail: dict[str, str] | None = None) -> UpstreamRefused:
    """Build a clear service-overloaded UpstreamRefused without cooling down the account."""
    info = detail if detail is not None else extract_muse_error(text)
    label = "video" if kind == "video" else "ảnh"
    outcome = (f"chưa rõ {label} đã được tạo hay chưa. Kiểm tra lịch sử trên Muse trước khi gửi lại."
               if may_exist(text, kind) else
               f"chưa có {label} mới được tạo. Không phải lỗi tài khoản — có thể thử lại sau ít phút.")
    return _refusal(
        format_muse_error(f"Dịch vụ tạo {label} của Muse AI đang quá tải, {outcome}", info, raw_text=text), text, kind,
        code="upstream_overloaded", provider_code=info.get("code") or "service_overloaded",
    )


def _needs_image(reply: str, provider_code: str | None) -> bool:
    """The reply waits for a picture it does not have, and that is why nothing was made."""
    if provider_code and "reference" not in provider_code:
        return False
    broke_down = _BROKE_DOWN.search(reply)
    for found in _SENTENCE_RE.finditer(reply):
        sentence = found.group()
        if hit := _IMAGE_ABSENT.search(sentence):
            if not _CONDITION_RE.search(_CLAUSE_RE.split(sentence[:hit.start()])[-1]) and not _GOES_ON.search(sentence):
                return True
        elif _IMAGE_ASKED.search(sentence) and not broke_down and not _ASK_IS_ADVICE.search(sentence):
            return True
    return False


def text_failure(text: str, kind: str = "image", *, refs: int = 0, final: bool = False) -> UpstreamRefused | None:
    """Why Muse made nothing, or None while a result can still come.

    The account's limit comes first, then an overloaded service, a refused content, an
    explicit failure, and a missing picture last. ``refs``: pictures sent with the request.
    ``final``: nothing came although the reply promised it."""
    text = unicodedata.normalize("NFC", text or "")
    reply = " ".join(text.casefold().split())
    label = "video" if kind == "video" else "ảnh"
    not_generated = "video_not_generated" if kind == "video" else "image_not_generated"
    detail = extract_muse_error(text)
    provider_code = detail.get("code")
    explicit = says_nothing_made(reply, "video" if kind == "video" else "image")

    if not final and not provider_code and not explicit and _MADE["video" if kind == "video" else "image"].search(reply):
        return None  # "Here's your video. You've now reached your limit."
    # Muse quotes the tool's message; a quote elsewhere is words of the prompt.
    told = detail.get("message", "") if (provider_code or detail.get("status") or explicit
                                         or _BROKE_DOWN.search(reply)) else ""
    if is_quota_code(provider_code) or account_limit(text) or account_limit(told):
        return quota_failure(text, detail, kind=kind)

    unconfirmed = kind == "video" and (provider_code in _UNCONFIRMED_CODES or not provider_code and (
        _UNCONFIRMED_CODES & set(re.findall(r"\w+", reply)) or "result couldn't be confirmed" in reply.replace("’", "'")))
    in_progress = not provider_code and (
        _RETRYING.search(reply) or _IN_PROGRESS.search(reply) and not explicit)
    if not unconfirmed and (is_overloaded_code(provider_code) or (
            (not provider_code or _BROKE_DOWN.search(reply) or explicit)
            and (is_service_overloaded(text, {}) or is_service_overloaded(told, {}))
            # "We're busy, your video is still in progress" is not the end of it.
            and (final or not in_progress or _TRY_LATER.search(_RETRYING.sub("", reply))))):
        return overloaded_failure(text, kind=kind, detail=detail)
    if _POLICY.search(reply):
        return _refusal(
            format_muse_error("Muse AI từ chối nội dung. Vui lòng xem lại yêu cầu. Không tự động gửi lại.", detail, raw_text=text),
            text, kind, code="content_refused", provider_code=provider_code,
        )
    if in_progress and not final:
        return None
    if _needs_image(reply, provider_code):
        if refs > 0:
            return _refusal(
                format_muse_error(f"Muse AI không đọc được ảnh tham chiếu đã gửi kèm ({refs} ảnh), chưa tạo {label}.",
                                  detail, raw_text=text),
                text, kind, code=not_generated, provider_code=provider_code,
            )
        return _refusal(format_muse_error(_MISSING, detail, raw_text=text), text, kind,
                        code="missing_reference", provider_code=provider_code)
    if _SOFT_REFUSAL.search(reply) and not provider_code and not _BROKE_DOWN.search(reply):
        return _refusal(
            format_muse_error(f"Muse AI từ chối tạo {label} theo mô tả này. Hãy xem lại yêu cầu.", detail, raw_text=text),
            text, kind, code="content_refused", provider_code=provider_code,
        )
    if kind == "video" and (unconfirmed or not provider_code and _VIDEO_OUTCOME_UNKNOWN.search(reply)):
        error = _refusal(
            format_muse_error(
                "Muse AI báo lỗi tạo video (outcome_unknown / không xác nhận được kết quả). "
                "Kiểm tra lịch sử trên Muse trước khi gửi lại.",
                detail,
                raw_text=text,
            ),
            text, kind, code="video_outcome_unknown", provider_code=provider_code,
        )
        error.acceptance = None
        return error
    if provider_code or explicit or _SOFT_REFUSAL.search(reply) or any(s in reply for s in _NOT_GENERATED_KIND["video" if kind == "video" else "image"]):
        message = ("Muse AI báo tạo video thất bại, không có tệp video nào được tạo ra." if kind == "video"
                   else "Muse AI chỉ trả lời bằng chữ, chưa có ảnh. Kiểm tra mô tả và ảnh mẫu.")
        return _refusal(format_muse_error(message, detail, raw_text=text), text, kind,
                        code=not_generated, provider_code=provider_code)
    return None
