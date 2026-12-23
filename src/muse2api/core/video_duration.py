"""Resolve an exact whole-video duration without editing the original prompt.

Only phrasing attached to a video/output/runtime or a standalone time is
interpreted. Timeline cues, counters, and reference lengths stay in the prompt.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Any, Literal

from ..errors import InvalidRequest

DurationSource = Literal["prompt", "api", "both", "auto"]
MIN_SECONDS = 4
MAX_SECONDS = 30


class VideoDurationError(InvalidRequest):
    status_code = 422

    def to_body(self) -> dict[str, Any]:
        body = super().to_body()
        body["error"].update(acceptance="not_created", retryable=False)
        return body


@dataclass(frozen=True)
class DurationIntent:
    seconds: int | None
    source: DurationSource


def checked_api_duration(duration: object, seconds: object, *, chat: bool = False) -> int | None:
    """Validate raw JSON before Pydantic's legacy integer coercion takes effect."""
    low, high = (1, 60) if chat else (MIN_SECONDS, MAX_SECONDS)
    for value in (duration, seconds):
        if value is not None and (type(value) is not int or not low <= value <= high):
            raise VideoDurationError(f"Thời lượng phải là số giây nguyên từ {low} đến {high}.",
                                     code="duration_out_of_range")
    if duration is not None and seconds is not None and duration != seconds:
        raise VideoDurationError("duration và seconds phải trùng nhau.", code="duration_conflict")
    return duration if isinstance(duration, int) else seconds if isinstance(seconds, int) else None


# Spelling variants are recognized only in explicit duration clauses. Keeping
# the number and its unit together excludes FPS, aspect ratios and timecodes.
_NUMBER = r"[-+−]?[0-9]+(?:[.,][0-9]+)?"
_UNIT = r"(?:seconds?|secs?|giây|giay|minutes?|mins?|phút|phut|s|m)"
_ATOM = rf"{_NUMBER}\s*-?\s*{_UNIT}\b"
_RANGE_SEP = r"(?:\band/or\b|\bor\b|\bto\b|\bhoặc\b|\bhoac\b|\bhay\b|\bđến\b|\btới\b|[-–—~/])"
_RANGE = rf"(?:{_ATOM}|{_NUMBER}(?:\s*-)?)\s*{_RANGE_SEP}\s*{_ATOM}"
_APPROX = r"(?:about|around|approx(?:imately)?\.?|roughly|khoảng|xấp xỉ|tầm|từ)"
_BOUNDS = r"(?:up to|at most|at least|under|over|không quá|tối đa|tối thiểu|ít nhất|nhiều nhất)"
_EXPR = rf"(?P<expr>(?:(?:{_APPROX}|{_BOUNDS})\s+)?(?:{_RANGE}|{_ATOM}))"
_VIDEO = r"(?:muse video 2(?:\.0)?|video|clip|film|movie|phim)"
_QUALIFIER = (r"(?:đầu ra|thành phẩm|kết quả|cuối cùng|mới|hoàn chỉnh|quảng cáo|"
              r"giới thiệu(?: sản phẩm)?|demo|ngắn|dọc|ngang|hoạt hình|promotional|ad|output|final|vertical|horizontal|v2)")
_PRED = (r"(?:dài|kéo dài|có thời lượng(?: là)?|thời lượng(?: là)?|lasting|runs for"
         r"|with (?:a )?duration of|duration(?: of)?|running time(?: of)?|length|should be|is|of)")
_TOTAL = (r"(?:tổng(?: thời lượng)?(?: video| clip| phim)?(?: là)?"
          r"|thời lượng(?: tổng(?: cộng)?| video(?: đầu ra)?| đầu ra)?(?: là)?"
          r"|(?:total|overall|output|final)(?: video)? (?:running time|runtime|duration|length)"
          r"|(?:runtime|duration)(?=\s*[=:]))")
_CANDIDATES = (
    re.compile(rf"\b{_VIDEO}(?:\s+{_QUALIFIER}){{0,3}}(?:\s+{_PRED})?\s*[:=]?\s*{_EXPR}", re.I),
    re.compile(rf"\b{_TOTAL}\s*[:=]?\s*{_EXPR}", re.I),
    re.compile(rf"(?<![\w:.]){_EXPR}(?:\s+long)?\s+(?:output\s+|final\s+)?{_VIDEO}\b", re.I),
)
_BARE = re.compile(rf"^\s*{_EXPR}\s*[.!?]*\s*$", re.I)

# Look only at the local clause before a candidate, and don't let an earlier
# source description swallow a later explicitly requested output.
_REFERENCE_LEAD = re.compile(
    r"\b(?:dùng|sử dụng|tham khảo|tham chiếu|từ tệp|nguồn|đã tải|"
    r"using|use|from|reference|source|input|attached|uploaded|sample|audio|nhạc|âm thanh|"
    r"opening|intro|outro|scene|shot|đoạn đầu|đoạn cuối)\b",
    re.I,
)
_GENERATE_LEAD = re.compile(
    r"\b(?:tạo|làm|xuất|dựng|render|generate|create|produce|output|final)\b", re.I,
)
_NEGATIVE_LEAD = re.compile(
    r"\b(?:không(?: cần| được)?|đừng|chớ)\s+(?:tạo|làm|xuất|dựng|chọn)\b"
    r"|\b(?:do not|don't|never)\s+(?:make|create|generate|produce|render|use)\b"
    r"|\b(?:instead of|not a|thay vì)\b", re.I,
)
_SEGMENT_TAIL = re.compile(
    r"^\s+(?:đầu\b|cuối\b|mở đầu\b|tiếp theo\b|mỗi cảnh\b|first\b|last\b|opening\b|ending\b"
    r"|intro\b|outro\b|per (?:shot|scene)\b|each\b|of (?:the )?(?:input|reference|source)\b)", re.I,
)
_REFERENCE_TAIL = re.compile(r"^\s+(?:tham chiếu|mẫu|đầu vào|reference|sample|source|input)\b", re.I)
_SEGMENT_DASH = re.compile(rf"^(?P<total>{_ATOM})\s*[-–—]\s*{_ATOM}$", re.I)
_QUOTED = re.compile(r'"[^"\n]*"|“[^”\n]*”|‘[^’\n]*’|(?<!\w)'+r"'[^'\n]*'(?!\w)")
_EXTRA_RANGE = re.compile(rf"^\s*{_RANGE_SEP}\s*{_NUMBER}", re.I)
_ATOM_VALUE = re.compile(rf"^(?P<number>{_NUMBER})\s*-?\s*(?P<unit>{_UNIT})$", re.I)
_NOISE_PREFIX = re.compile(rf"^(?:{_APPROX}|{_BOUNDS})\s+", re.I)


def _ambiguous() -> VideoDurationError:
    return VideoDurationError("Chọn một thời lượng video duy nhất, tính bằng số giây nguyên từ 4 đến 30.",
                             code="duration_ambiguous")


def _reference_context(text: str, start: int, end: int) -> bool:
    if _REFERENCE_TAIL.match(text[end:]):
        return True
    prefix = re.split(r"[,.;!?\n]", text[max(0, start - 48):start])[-1]
    ref = max((m.start() for m in _REFERENCE_LEAD.finditer(prefix)), default=-1)
    generate = max((m.start() for m in _GENERATE_LEAD.finditer(prefix)), default=-1)
    negative = max((m.end() for m in _NEGATIVE_LEAD.finditer(prefix)), default=-1)
    return max(ref, negative) > generate


def _prompt_duration(prompt: str, *, chat: bool = False) -> int | None:
    # Normalize only the transcript used to interpret duration, not what is
    # stored, signed, sent to Muse, or compared for idempotency.
    low, high = (1, 60) if chat else (MIN_SECONDS, MAX_SECONDS)
    text = unicodedata.normalize("NFC", prompt).casefold()
    # Text meant to be spoken or displayed inside the clip is not an instruction
    # to the Router. A wholly quoted request remains eligible for interpretation.
    if whole_quote := _QUOTED.fullmatch(text.strip()):
        text = whole_quote[0][1:-1]
    else:
        text = _QUOTED.sub(lambda match: " " * len(match[0]), text)
    found = set()
    bare = _BARE.fullmatch(text)
    matches = [bare] if bare else [match for pattern in _CANDIDATES for match in pattern.finditer(text)]
    for match in matches:
        assert match is not None
        if not bare and _reference_context(text, match.start(), match.end()):
            continue
        value = match["expr"]
        if _SEGMENT_TAIL.match(text[match.end():]):
            note = _SEGMENT_DASH.fullmatch(value)
            if note is None:
                continue
            value = note["total"]
        atom = _ATOM_VALUE.fullmatch(value)
        if atom is None or _NOISE_PREFIX.match(value) or _EXTRA_RANGE.match(text[match.end("expr"):]):
            raise _ambiguous()
        whole = atom["number"]
        if (not re.fullmatch(r"[0-9]{1,2}", whole) or not low <= int(whole) <= high
                or atom["unit"].startswith(("min", "phút", "phut")) or atom["unit"] == "m"):
            raise VideoDurationError(f"Thời lượng phải là số giây nguyên từ {low} đến {high}.",
                                     code="duration_out_of_range")
        found.add(int(whole))
    if len(found) > 1:
        raise _ambiguous()
    return next(iter(found), None)


def resolve_video_duration(prompt: str, duration: Any = None, seconds: Any = None, *, chat: bool = False) -> DurationIntent:
    """Resolve and classify intent for a chat or explicit V2 video. Never invent a default."""
    api_value = checked_api_duration(duration, seconds, chat=chat)
    prompt_value = _prompt_duration(prompt, chat=chat)
    if prompt_value is not None and api_value is not None:
        if api_value != prompt_value:
            raise VideoDurationError(
                "Thời lượng trong prompt không khớp với duration/seconds. Chọn cùng một số giây.",
                code="duration_conflict",
            )
        return DurationIntent(prompt_value, "both")
    if prompt_value is not None:
        return DurationIntent(prompt_value, "prompt")
    if api_value is not None:
        return DurationIntent(api_value, "api")
    return DurationIntent(None, "auto")
