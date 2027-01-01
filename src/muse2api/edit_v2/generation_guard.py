"""Reads a snapshot of the Muse page: is Muse about to make new media?

The labels are those of muse.ai ("Started generating your 10-second video", "Launched
subagent to recreate realistic video", "Failed to generate croissant video",
"media.generate_single_video"). Muse also says "creating the final video" when ffmpeg
renders an edit, so a label next to words of an edit does not count.
"""

from __future__ import annotations

import re
from typing import Any

from .generation_filter import negated, plain
from .models import BLOCKED_GENERATIVE_TOOLS_RE

_PUBLIC_SHARE_RE = re.compile(r"muse\.ai/files|share\s+publicly|public\s+link|publish", re.IGNORECASE)
_TOOL_CALL_RE = re.compile(r"\bmedia\.(?:generate|create|edit|extend|animate)_\w+", re.IGNORECASE)

_MEDIA = (r"(?:videos?|clips?|footage|scenes?|images?|pictures?|photos?|illustrations?|music|songs?|soundtracks?|"
          r"voice-?overs?|narrations?|speech|b-?roll)\b")
_MEDIA_VI = r"(?:video|clip|ảnh|hình ảnh|cảnh|nhạc|bài hát|giọng)(?!\w)"
_WORDS = r"(?:[\w'’:.,/-]+ ){0,6}?"
# Something that happens or happened.
_STATE = re.compile(
    rf"\bgenerat(?:ing|ed) {_WORDS}{_MEDIA}"
    rf"|\b(?:failed|attempted|trying|unable|retrying) (?:to )?generat(?:e|ing) {_WORDS}{_MEDIA}"
    rf"|(?<!\w)đang (?:tạo|sinh|vẽ) {_WORDS}{_MEDIA_VI}"
    rf"|(?<!\w)tạo (?:lại )?{_MEDIA_VI} {_WORDS}thất bại")
# "Generate a beach video": also a suggestion that the page offers, so only while Muse works.
_ORDER = re.compile(rf"\bgenerate {_WORDS}{_MEDIA}|\b(?:video|image|music) generation\b")
# Clear in running text too, also without a card.
_CLEAR = re.compile(
    rf"\bstarted generating {_WORDS}{_MEDIA}"
    rf"|\blaunch(?:ed|ing) (?:an? )?(?:\w+ )?subagents? to (?:re-?)?(?:create|generate|make|produce) {_WORDS}{_MEDIA}"
    rf"|\b(?:re)?(?:generat|creat|mak|produc)ing {_WORDS}(?:ai|ai-generated|photorealistic|realistic) {_WORDS}{_MEDIA}"
    rf"|\b(?:using|calling|running) (?:the |muse['’]s )?(?:\w+ )?(?:video|image|music)[- ]generation (?:tool|model)"
    rf"|(?<!\w)đang (?:tạo|sinh|vẽ) {_WORDS}{_MEDIA_VI}(?: {_WORDS}(?:bằng ai|ai|ảnh tham chiếu))(?!\w)")
# Words of an edit, on the line of the label.
_EDIT = re.compile(
    r"\b(?:ff(?:mpeg|probe)|libx264|h\.?264|render\w*|export\w*|encod\w*|transcod\w*|mux\w*|concat\w*|trim\w*|cut\w*|crop\w*|"
    r"scal(?:e|ed|ing)|resiz\w*|subtitle\w*|caption\w*|overlay\w*|titles?|text|srt|zoompan|moviepy|opencv|python\d?|pillow|pil|"
    r"scripts?|commands?|final|output|edit(?:ed|s|ing)?|previews?|thumbnails?|frames?|contact sheets?|mp4|png|filter\w*|timeline|"
    r"slideshow|silent|silence|fades?|transitions?|zoom\w*|blur\w*|logo|waveform|composit\w*|assembl\w*|stitch\w*|"
    r"(?:source|uploaded|original|your|attached) (?:clips?|footage|videos))\b"
    r"|phụ đề|tiêu đề|xuất|cắt|ghép|dựng|chỉnh sửa|thành phẩm|cuối cùng|hoàn chỉnh|tư liệu|chữ|đã tải lên")
# A command in the same step proves that the sandbox does the work.
_COMMAND = re.compile(r"\b(?:ffmpeg|ffprobe|libx264|moviepy|opencv|pillow|python3?|bash)\b|\.(?:py|sh|mp4|png|ass|srt)\b")


def _tool_name(text: str, *, prose: bool) -> str | None:
    """A generation tool by its technical name, outside of a prohibition (the policy or a skill file on screen)."""
    for rule in (BLOCKED_GENERATIVE_TOOLS_RE, _TOOL_CALL_RE):
        for m in rule.finditer(text):
            said = text if prose else text[:m.end()]  # the arguments of a call may well say "no text"
            if not negated(said.lower(), m.start()):
                return m.group(0)
    return None


def _label(text: str, *rules: re.Pattern[str]) -> str | None:
    for line in plain(text).split("\n"):
        for rule in rules:
            if (m := rule.search(line)) and not _EDIT.search(line) and not negated(line, m.start()):
                return m.group(0)
    return None


def inspect_dom_snapshot_for_guardrail(snapshot: dict[str, Any], *, base_agent_count: int = -1) -> tuple[str | None, str]:
    """``("generative", what)`` | ``("public_share", text)`` | ``(None, "")``.

    Only what comes after ``base_agent_count`` answers belongs to this turn.
    """
    for card in snapshot.get("approvals") or []:
        txt = str(card.get("text") or "")
        if m := BLOCKED_GENERATIVE_TOOLS_RE.search(txt) or _TOOL_CALL_RE.search(txt):
            return "generative", f"approval_card:{m.group(0)}"
        if _PUBLIC_SHARE_RE.search(txt):
            return "public_share", txt[:120]
        if found := _label(txt, _STATE, _CLEAR, _ORDER):
            return "generative", f"approval_card:{found[:120]}"
    for item in snapshot.get("toolCards") or []:
        card = item if isinstance(item, dict) else {"text": str(item)}
        if int(card.get("agentsBefore", base_agent_count + 1)) <= base_agent_count:
            continue
        txt, around, prose = str(card.get("text") or ""), str(card.get("around") or ""), bool(card.get("prose"))
        if name := _tool_name(around if prose and txt in around else txt, prose=prose):
            return "generative", f"tool_card:{name}"
        if prose or _COMMAND.search(f"{txt}\n{around}".lower()):
            continue
        rules = (_STATE, _CLEAR, _ORDER) if snapshot.get("generating") else (_STATE, _CLEAR)
        if found := _label(txt, *rules):
            return "generative", f"tool_card:{found[:120]}"
    for answer in snapshot.get("answers") or []:
        if int(answer.get("agentsBefore", 0)) <= base_agent_count:
            continue
        txt = str(answer.get("text") or "")
        for m in _TOOL_CALL_RE.finditer(txt):
            if not negated(txt.lower(), m.start()):
                return "generative", f"answer:{m.group(0)}"
        if found := _label(re.sub(r"(?<=[.!?])\s+", "\n", txt), _CLEAR):
            return "generative", f"answer:{found[:120]}"
    return None, ""
