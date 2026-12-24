"""Model registry: public model ids exposed on /v1/models and alias resolution."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from ..errors import InvalidRequest

ModelKind = Literal["chat", "image", "video"]
IMAGE_V2 = "muse-image-2.0"
VIDEO_V2 = "muse-video-2.0"
MEDIA_V2 = (IMAGE_V2, VIDEO_V2)
V2_RATIOS = ("9:16", "16:9", "1:1", "4:3", "3:4", "21:9")


@dataclass(frozen=True)
class ModelSpec:
    id: str
    kind: ModelKind
    description: str = ""
    owned_by: str = "muse"


MODELS: dict[str, ModelSpec] = {
    m.id: m
    for m in (
        ModelSpec("muse-spark-1.3-contributor", "chat", "Muse Spark 1.3 Contributor (4B Free Web Tokens)"),
        ModelSpec("muse-spark-1.3", "chat", "Muse Spark 1.3 (Fast reasoning)"),
        ModelSpec("muse-spark-1.2", "chat", "Muse Spark 1.2 (Stable)"),
        ModelSpec("muse-spark", "chat", "Muse Spark"),
        ModelSpec("meta.muse-spark-1.3", "chat", "Meta Muse Spark 1.3"),
        ModelSpec("muse-chat", "chat", "Default muse.ai assistant"),
        ModelSpec("muse-image", "image", "Text-to-image / image editing"),
        ModelSpec("muse-video", "video", "Text-to-video / first-frame image-to-video"),
        ModelSpec(IMAGE_V2, "image", "Muse Image 2.0 (requires verified channel support)"),
        ModelSpec(VIDEO_V2, "video", "Muse Video 2.0 (requires verified channel support)"),
    )
}

GEMINI_VIDEO = "gemini-video"
GEMINI_IMAGE = "gemini-image"
GEMINI_MAX_REFERENCES = 2
"""Reference images per ``gemini-image`` request."""
GEMINI_MODELS: dict[str, ModelSpec] = {
    m.id: m
    for m in (
        ModelSpec("gemini-web", "chat", "Gemini web, automatic mode", "google"),
        ModelSpec("gemini-web-fast", "chat", "Gemini web, everyday mode", "google"),
        ModelSpec("gemini-web-thinking", "chat", "Gemini web, deeper analysis", "google"),
        ModelSpec(GEMINI_VIDEO, "video", "Gemini web video, 16:9 or 9:16", "google"),
        ModelSpec(GEMINI_IMAGE, "image", "Gemini web image, up to 2 reference images", "google"),
    )
}
"""Served by the separate Gemini service, for the admin key only; not in ``MODELS``."""

# Popular client-side model names are routed to the closest muse model so that
# existing OpenAI tooling works without reconfiguration.
ALIASES: dict[str, str] = {
    "spark": "muse-spark-1.3-contributor",
    "spark-1.3": "muse-spark-1.3",
    "spark-1.2": "muse-spark-1.2",
    "gpt-4o": "muse-chat",
    "gpt-4o-mini": "muse-chat",
    "gpt-4.1": "muse-chat",
    "gpt-5": "muse-chat",
    "claude": "muse-chat",
    "claude-sonnet-4": "muse-chat",
    "deepseek-chat": "muse-chat",
    "dall-e-3": "muse-image",
    "gpt-image-1": "muse-image",
    "sora": "muse-video",
}

DEFAULT_BY_KIND: dict[ModelKind, str] = {
    "chat": "muse-spark-1.3",
    "image": "muse-image",
    "video": "muse-video",
}


def resolve_model(name: str | None, kind: ModelKind) -> ModelSpec:
    """Resolve a client-supplied model name to a ``ModelSpec`` of the expected kind.

    Unknown names fall back to the default model of that kind; a known model of the
    wrong kind is rejected so that e.g. ``muse-video`` is never silently used for chat.
    """
    if not name:
        return MODELS[DEFAULT_BY_KIND[kind]]
    key = "muse-video" if kind == "video" and name == "muse" else ALIASES.get(name, name)
    spec = MODELS.get(key) or GEMINI_MODELS.get(key)
    if spec is None:
        if key.startswith(("gemini-web", "gemini-video", "gemini-image")):
            message = f"unknown model '{name}'"
            raise InvalidRequest(message, code="unsupported_model")
        # Do not treat typos or an out-of-catalogue Muse media version as Auto.
        if re.search(r"muse[\s._/-]*(?:image|video)[\s._/-]*v?\d", name, re.I):
            raise InvalidRequest("Unknown Muse media version; no fallback.", code="unsupported_model")
        return MODELS[DEFAULT_BY_KIND[kind]]
    if spec.kind != kind:
        message = f"model '{name}' is a {spec.kind} model, expected {kind}"
        raise InvalidRequest(message)
    return spec
