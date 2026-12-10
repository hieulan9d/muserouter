from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


# ---- Strict Muse-only constants ----

ALLOWED_IMAGE_MODELS = ("muse-image",)
ALLOWED_VIDEO_MODELS = ("muse-video",)
ALLOWED_VIDEO_SIZES = ("16:9", "9:16", "1:1")
MIN_VIDEO_DURATION = 1
MAX_VIDEO_DURATION = 10

# Ratio <-> exact pixel resolution mapping for Muse image generation
IMAGE_SIZE_TO_RESOLUTION: dict[str, str] = {
    "9:16": "1152x2016",
    "16:9": "1536x864",
    "1:1": "1024x1024",
}
IMAGE_RESOLUTION_TO_SIZE: dict[str, str] = {
    v: k for k, v in IMAGE_SIZE_TO_RESOLUTION.items()
}


def normalize_image_size(size: str | None) -> tuple[str, str]:
    """Validate and normalize an image size to (aspect_ratio, pixel_resolution).

    Accepts ratio ('9:16', '16:9', '1:1') or exact pixels ('1152x2016', '1536x864', '1024x1024').
    Raises ValueError on any unsupported size.
    """
    if not size or not size.strip():
        return "16:9", IMAGE_SIZE_TO_RESOLUTION["16:9"]
    raw = size.strip().lower().replace("×", "x").replace(" ", "")
    if raw in IMAGE_SIZE_TO_RESOLUTION:
        return raw, IMAGE_SIZE_TO_RESOLUTION[raw]
    if raw in IMAGE_RESOLUTION_TO_SIZE:
        ratio = IMAGE_RESOLUTION_TO_SIZE[raw]
        return ratio, IMAGE_SIZE_TO_RESOLUTION[ratio]
    raise ValueError(
        f"Unsupported image size '{size}'. Allowed Muse image sizes: "
        "9:16 (1152x2016), 16:9 (1536x864), 1:1 (1024x1024)."
    )


def validate_video_size(size: str | None) -> str:
    if not size or not size.strip():
        return "16:9"
    raw = size.strip()
    if raw in ALLOWED_VIDEO_SIZES:
        return raw
    raise ValueError(
        f"Unsupported video size '{size}'. Allowed Muse video sizes: 16:9, 9:16, 1:1."
    )


def validate_video_duration(duration: int | None) -> int | None:
    if duration is None:
        return None
    if duration < MIN_VIDEO_DURATION or duration > MAX_VIDEO_DURATION:
        raise ValueError(
            f"Unsupported video duration '{duration}s'. "
            f"Muse video duration must be between {MIN_VIDEO_DURATION} and {MAX_VIDEO_DURATION} seconds."
        )
    return duration


def validate_muse_model(model: str | None, kind: Literal["image", "video", "chat"]) -> str:
    if kind == "image":
        if not model or not model.strip():
            return "muse-image"
        clean = model.strip()
        if clean not in ALLOWED_IMAGE_MODELS:
            raise ValueError(
                f"Unsupported image model '{clean}'. Only Muse model 'muse-image' is allowed."
            )
        return clean
    if kind == "video":
        if not model or not model.strip():
            return "muse-video"
        clean = model.strip()
        if clean not in ALLOWED_VIDEO_MODELS:
            raise ValueError(
                f"Unsupported video model '{clean}'. Only Muse model 'muse-video' is allowed."
            )
        return clean
    # chat
    if not model or not model.strip():
        return "muse-chat"
    clean = model.strip()
    if clean == "muse-chat" or (clean.startswith("muse-") and clean not in ("muse-image", "muse-video")):
        return clean
    raise ValueError(
        f"Unsupported chat model '{clean}'. Only Muse chat models ('muse-chat' / 'muse-*') are allowed."
    )


# ---- Core Asset & Project Models ----


class ReferenceAsset(BaseModel):
    id: str
    filename: str
    url: str
    label: str = ""
    tag: str = ""
    mime_type: str = "image/png"
    size_bytes: int = 0
    created_at: str = Field(default_factory=utc_now_iso)


class ImageAsset(BaseModel):
    id: str
    filename: str
    url: str
    prompt: str
    revised_prompt: str | None = None
    model: str = "muse-image"
    size: str | None = None
    resolution: str | None = None
    reference_ids: list[str] = Field(default_factory=list)
    mime_type: str = "image/png"
    size_bytes: int = 0
    created_at: str = Field(default_factory=utc_now_iso)


class VideoAsset(BaseModel):
    id: str
    filename: str
    url: str
    prompt: str
    model: str = "muse-video"
    size: str | None = None
    duration: int | None = None
    source_reference_id: str | None = None
    source_image_id: str | None = None
    mime_type: str = "video/mp4"
    size_bytes: int = 0
    width: int | None = None
    height: int | None = None
    created_at: str = Field(default_factory=utc_now_iso)


VideoJobStatus = Literal[
    "queued", "running", "succeeded", "failed", "cancelled", "interrupted"
]


class VideoJob(BaseModel):
    id: str
    project_id: str
    upstream_task_id: str | None = None
    status: VideoJobStatus = "queued"
    progress: int = 0
    prompt: str
    model: str = "muse-video"
    size: str | None = None
    duration: int | None = None
    source_reference_id: str | None = None
    source_image_id: str | None = None
    video: VideoAsset | None = None
    error: str | None = None
    created_at: str = Field(default_factory=utc_now_iso)
    updated_at: str = Field(default_factory=utc_now_iso)


class ChatAttachment(BaseModel):
    kind: Literal["reference", "local"] = "reference"
    ref_id: str | None = None
    filename: str
    url: str | None = None
    label: str = ""


class ChatMessageRecord(BaseModel):
    id: str
    role: Literal["system", "user", "assistant"]
    content: str
    attachments: list[ChatAttachment] = Field(default_factory=list)
    model: str | None = None
    created_at: str = Field(default_factory=utc_now_iso)


class ChatSummary(BaseModel):
    id: str
    title: str
    model: str
    message_count: int = 0
    created_at: str
    updated_at: str


class ChatSession(BaseModel):
    id: str
    title: str = "New Chat"
    system_prompt: str = ""
    model: str = "muse-chat"
    messages: list[ChatMessageRecord] = Field(default_factory=list)
    created_at: str = Field(default_factory=utc_now_iso)
    updated_at: str = Field(default_factory=utc_now_iso)


class ProjectMeta(BaseModel):
    id: str
    name: str
    description: str = ""
    created_at: str = Field(default_factory=utc_now_iso)
    updated_at: str = Field(default_factory=utc_now_iso)
    references: list[ReferenceAsset] = Field(default_factory=list)
    images: list[ImageAsset] = Field(default_factory=list)
    videos: list[VideoAsset] = Field(default_factory=list)
    video_jobs: list[VideoJob] = Field(default_factory=list)


class ProjectCounts(BaseModel):
    references: int = 0
    images: int = 0
    videos: int = 0
    chats: int = 0


class ProjectSummary(BaseModel):
    id: str
    name: str
    description: str = ""
    path: str
    created_at: str
    updated_at: str
    counts: ProjectCounts


class ProjectDetail(BaseModel):
    id: str
    name: str
    description: str = ""
    path: str
    created_at: str
    updated_at: str
    counts: ProjectCounts
    references: list[ReferenceAsset] = Field(default_factory=list)
    images: list[ImageAsset] = Field(default_factory=list)
    videos: list[VideoAsset] = Field(default_factory=list)
    video_jobs: list[VideoJob] = Field(default_factory=list)
    chats: list[ChatSummary] = Field(default_factory=list)


# ---- Infinite Canvas Models ----

CanvasNodeType = Literal["reference", "image", "video", "note"]


class CanvasNode(BaseModel):
    id: str
    type: CanvasNodeType
    x: float = 0.0
    y: float = 0.0
    width: float = 280.0
    height: float = 260.0
    data: dict[str, Any] = Field(default_factory=dict)


class CanvasEdge(BaseModel):
    id: str
    source: str
    target: str
    label: str = ""


class CanvasViewport(BaseModel):
    x: float = 0.0
    y: float = 0.0
    zoom: float = 1.0


class CanvasState(BaseModel):
    nodes: list[CanvasNode] = Field(default_factory=list)
    edges: list[CanvasEdge] = Field(default_factory=list)
    viewport: CanvasViewport = Field(default_factory=CanvasViewport)
    updated_at: str = Field(default_factory=utc_now_iso)


# ---- Request schemas ----


class ProjectCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    folder_path: str | None = None
    description: str = ""


class ProjectOpenRequest(BaseModel):
    folder_path: str = Field(min_length=1)


class ProjectUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = None


class ReferenceFromPathRequest(BaseModel):
    file_path: str = Field(min_length=1)
    label: str = ""
    tag: str = ""
    canvas_x: float | None = None
    canvas_y: float | None = None


class ReferenceUpdateRequest(BaseModel):
    label: str | None = None
    tag: str | None = None


class ImageGenerateRequest(BaseModel):
    prompt: str = Field(min_length=1)
    model: str | None = None
    size: str | None = None
    reference_ids: list[str] = Field(default_factory=list)
    local_reference_paths: list[str] = Field(default_factory=list)
    canvas_x: float | None = None
    canvas_y: float | None = None


class PromoteRefRequest(BaseModel):
    label: str = ""
    tag: str = ""


class VideoGenerateRequest(BaseModel):
    prompt: str = Field(min_length=1)
    model: str | None = None
    size: str | None = None
    duration: int | None = None
    reference_id: str | None = None
    image_id: str | None = None
    local_image_path: str | None = None
    canvas_x: float | None = None
    canvas_y: float | None = None


class ChatCreateRequest(BaseModel):
    title: str | None = None
    system_prompt: str = ""
    model: str | None = None


class ChatMessageCreateRequest(BaseModel):
    content: str = Field(min_length=1)
    reference_ids: list[str] = Field(default_factory=list)
    local_reference_paths: list[str] = Field(default_factory=list)
    model: str | None = None
    stream: bool = False


class CanvasStateUpdateRequest(BaseModel):
    nodes: list[CanvasNode] = Field(default_factory=list)
    edges: list[CanvasEdge] = Field(default_factory=list)
    viewport: CanvasViewport = Field(default_factory=CanvasViewport)


class CanvasNodeCreateRequest(BaseModel):
    id: str | None = None
    type: CanvasNodeType
    x: float | None = None
    y: float | None = None
    width: float = 280.0
    height: float = 260.0
    data: dict[str, Any] = Field(default_factory=dict)


class CanvasNodeUpdateRequest(BaseModel):
    x: float | None = None
    y: float | None = None
    width: float | None = None
    height: float | None = None
    data: dict[str, Any] | None = None


class CanvasEdgeCreateRequest(BaseModel):
    id: str | None = None
    source: str = Field(min_length=1)
    target: str = Field(min_length=1)
    label: str = ""
