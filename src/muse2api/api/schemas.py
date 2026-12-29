"""OpenAI-compatible request schemas. Unknown fields are accepted and ignored so that
clients sending newer parameters keep working."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictInt, model_validator

from ..core.models import VIDEO_V2
from ..core.video_duration import checked_api_duration


class _Lenient(BaseModel):
    model_config = ConfigDict(extra="allow")


class ChatMessage(_Lenient):
    role: str
    content: str | list[dict[str, Any]] | None = None
    name: str | None = None
    tool_calls: list[dict[str, Any]] | None = None
    tool_call_id: str | None = None


class ChatCompletionRequest(_Lenient):
    model: str | None = None
    messages: list[ChatMessage] = Field(min_length=1)
    stream: bool = False
    stream_options: dict[str, Any] | None = None
    user: str | None = None
    # Accepted for compatibility; muse.ai does not expose sampling or tool controls.
    temperature: float | None = None
    top_p: float | None = None
    max_tokens: int | None = None
    tools: list[dict[str, Any]] | None = None
    tool_choice: Any = None


class MediaReferenceInput(BaseModel):
    """A source is a data URL, public HTTPS/HTTP URL or encoded file, never a local path."""

    model_config = ConfigDict(extra="forbid")
    source: str | None = Field(default=None, min_length=1, repr=False)
    file_id: str | None = Field(default=None, pattern=r"^file_[a-f0-9]{32}$")
    name: str | None = Field(default=None, min_length=1, max_length=80)
    role: Literal[
        "first_frame", "last_frame", "reference", "character", "wardrobe",
        "environment", "prop", "style", "motion", "performance",
        "previous_video", "voice", "dialogue", "music", "sfx",
    ] | None = None
    order: StrictInt | None = Field(default=None, ge=0, le=19, description=(
        "Global zero-based index, contiguous across all typed references, excluding image/input_reference. "
        "Specify for all or none. Otherwise: images, videos, audios, previous_video."
    ))

    @model_validator(mode="before")
    @classmethod
    def _known_fields(cls, values: Any) -> Any:
        # Avoid echoing arbitrary client keys (which can contain file data) in error locations.
        if isinstance(values, dict) and set(values).difference(cls.model_fields):
            raise ValueError("Unknown reference attribute")
        return values

    @model_validator(mode="after")
    def _one_source(self) -> MediaReferenceInput:
        if (self.source is None) == (self.file_id is None):
            raise ValueError("Supply exactly one of source or file_id")
        return self


ReferenceSource = str | MediaReferenceInput


class _MediaRequest(_Lenient):
    aspect_ratio: str | None = Field(default=None, description="V2 ratio alias for size: 9:16, 16:9, 1:1, 4:3, 3:4 or 21:9.")
    reference_images: list[ReferenceSource] = Field(default_factory=list, max_length=10, repr=False,
        description="Up to ten images including reserved frames. Default chat uses prompt-based roles.")


class ImageGenerationRequest(_MediaRequest):
    prompt: str = Field(min_length=1)
    model: str | None = Field(default=None, description="muse-image (legacy), gemini-image (keys allowed to use Gemini, n=1, 2 references) or muse-image-2.0 (n=1, no fallback).")
    n: int = Field(default=1, ge=1, le=4)
    size: str | None = None
    response_format: Literal["url", "b64_json"] = "url"
    # Same values as OpenAI gpt-image-1. "transparent" cuts the subject out locally
    # and returns an RGBA PNG; "auto"/"opaque" leave the image as generated.
    background: Literal["auto", "opaque", "transparent"] | None = None
    image: str | list[str] | None = Field(
        default=None, repr=False, description="References, max 4 legacy or 10 V2. Do not mix with reference_images.")
    # A sync call can outlive a proxy's timeout (Cloudflare cuts at ~100 s with 524), so
    # "async": true returns a task to poll at GET /v1/images/generations/{task_id}.
    async_: bool = Field(default=False, alias="async")
    user: str | None = None


class VideoCreateRequest(_MediaRequest):
    prompt: str = Field(min_length=1)
    model: str | None = Field(default=None, description="muse (default Muse chat), muse-video (legacy), gemini-video (admin key only) or muse-video-2.0 (verified combinations only).")
    size: str | None = None
    duration: int | None = Field(default=None, ge=1, le=60, description=(
        "V2: optional integer 4–30. Must match explicit whole-video duration in prompt. "
        "Omit duration and seconds to use prompt or Auto; no fixed default. Legacy 1–60."
    ))
    seconds: int | None = Field(default=None, ge=1, le=60, description="Alias for duration. If both are set they must agree.")
    image: str | None = Field(default=None, repr=False, description="First frame; counts against the image limit.")
    input_reference: str | None = Field(default=None, repr=False, description="Alias for image.")
    reference_videos: list[ReferenceSource] = Field(default_factory=list, max_length=5, repr=False)
    reference_video_ids: list[str] = Field(
        default_factory=list, repr=False,
        description="Ordered list of up to 5 uploaded or admin-sample video file IDs (file_<32-hex>). Do not mix with reference_videos.",
    )
    reference_audios: list[ReferenceSource] = Field(default_factory=list, max_length=5, repr=False)
    previous_video: ReferenceSource | None = Field(default=None, repr=False,
        description="V2 continuation. Counts against the video limit, requires channel support.")

    @model_validator(mode="before")
    @classmethod
    def _strict_v2_duration(cls, values: Any) -> Any:
        if isinstance(values, dict) and values.get("model") == VIDEO_V2:
            checked_api_duration(values.get("duration"), values.get("seconds"))
        return values

    @model_validator(mode="after")
    def _aliases(self) -> VideoCreateRequest:
        if self.duration is not None and self.seconds is not None and self.duration != self.seconds:
            raise ValueError("duration and seconds conflict")
        if self.image is not None and self.input_reference is not None and self.image != self.input_reference:
            raise ValueError("image and input_reference conflict")
        return self


class ImagePreflightRequest(ImageGenerationRequest):
    model: Literal["muse-image-2.0", "muse-image"]
    describe_only: bool = Field(default=False, description="Do not decode inline media. Verify uploaded metadata only.")


class VideoPreflightRequest(VideoCreateRequest):
    model: Literal["muse-video-2.0", "muse-video", "muse"]
    describe_only: bool = Field(default=False, description="Do not decode inline media. Verify uploaded metadata only.")


class AccountCreate(BaseModel):
    label: str = ""
    # Three accepted formats (TODO D1):
    #   1. dict {"name": "value"}
    #   2. raw "Cookie" request header string "a=1; b=2"
    #   3. list of cookie-export entries (e.g. EditThisCookie):
    #      [{"name": ..., "value": ..., "expirationDate": ...}, ...]
    cookies: dict[str, str] | str | list[dict[str, Any]]
    cookie_expires: dict[str, int] = Field(default_factory=dict)
    enabled: bool = True
    proxy_id: str = ""
    priority: int = Field(default=3, ge=1, le=5)


class AccountsImportRequest(BaseModel):
    """Bulk cookie import: every entry is validated like AccountCreate; entries that
    fail are reported individually without aborting the batch."""
    accounts: list[AccountCreate] = Field(min_length=1)


class AccountUpdate(BaseModel):
    label: str | None = None
    enabled: bool | None = None
    cookies: dict[str, str] | str | list[dict[str, Any]] | None = None
    """Replaces all cookies. Takes the same three formats as ``AccountCreate``."""
    cookie_expires: dict[str, int] | None = None
    proxy_id: str | None = None
    """Omit to keep the current proxy; ``""`` removes it."""
    priority: int | None = Field(default=None, ge=1, le=5)
    """Scheduling priority tier (1 = highest, 5 = lowest)."""


class ProxyCreate(BaseModel):
    """One proxy (``url``), or several as lines of ``name | address`` in ``text``."""
    name: str = Field(default="", max_length=100)
    url: str = Field(default="", max_length=2048)
    text: str = Field(default="", max_length=65536)


class ProxyTest(BaseModel):
    url: str = Field(min_length=1, max_length=2048)


class ProxyUpdate(BaseModel):
    name: str | None = Field(default=None, max_length=100)
    url: str | None = Field(default=None, max_length=2048)
    """Omit or leave empty to keep the current address and password."""


class KeyCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    note: str = Field(default="", max_length=500)
    gemini: bool = Field(default=False, description="Allow the Gemini models.")
    edit_v1: bool = Field(default=False, description="Dedicated Muse Edit V1 service key scope.")


class KeyUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    note: str | None = Field(default=None, max_length=500)
    revoked: bool | None = None
    gemini: bool | None = None
    edit_v1: bool | None = None
