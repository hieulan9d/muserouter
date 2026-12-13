"""Validation and safe error messages shared by image API and browser driver."""

from __future__ import annotations

import re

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


def validate_prompt(prompt: str, refs: int) -> None:
    text = " ".join(prompt.casefold().split())
    if not any(c.isalnum() for c in text) or text in {"tbd", "todo", "null", "undefined", "n/a"}:
        raise InvalidRequest(_EMPTY, code="incomplete_prompt")
    if not refs and _REF_REQUIRED.search(text):
        raise InvalidRequest(_MISSING, code="missing_reference")


def text_failure(text: str) -> UpstreamRefused | None:
    reply = " ".join(text.casefold().split())
    if _POLICY.search(reply):
        return UpstreamRefused("Muse AI từ chối nội dung. Vui lòng xem lại yêu cầu. Không tự động gửi lại.",
                               code="content_refused")
    if _NEED_IMAGE.search(reply):
        return UpstreamRefused(_MISSING, code="missing_reference")
    if re.search(r"\bi (?:can['’]t|cannot) generate (?:that|this) (?:exact )?(?:portrait|image)\b", reply):
        return UpstreamRefused("Muse AI từ chối tạo ảnh theo mô tả này. Hãy xem lại yêu cầu.",
                               code="content_refused")
    if any(s in reply for s in (
        "wasn't generated", "wasn’t generated", "couldn't generate", "couldn’t generate",
        "no final image file", "cannot generate", "không tạo được ảnh",
    )):
        return UpstreamRefused("Muse AI chỉ trả lời bằng chữ, chưa có ảnh. Kiểm tra mô tả và ảnh mẫu.",
                               code="image_not_generated")
    return None
