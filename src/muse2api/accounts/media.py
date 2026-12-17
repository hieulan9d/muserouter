"""Short-lived media grants, separate from login health or advertised API limits.

Only a trusted web binding may construct a VerifiedCombination.  Browser labels,
account.meta, client requests and model catalog entries never mint these grants.
The pool binds them to the identity, proxy and monotonic TTL of one probe.
"""

from __future__ import annotations

import math
import re
import time
from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from ..core.models import IMAGE_V2 as IMAGE
from ..core.models import MEDIA_V2 as MEDIA_MODELS
from ..core.models import V2_RATIOS as RATIOS
from ..core.models import VIDEO_V2 as VIDEO

if TYPE_CHECKING:
    from ..drivers.base import ImageRequest, VideoRequest
    from .model import Account

ROLES = {
    "image": {"first_frame", "reference", "character", "wardrobe", "environment", "prop", "style", "last_frame"},
    "video": {"reference", "motion", "performance", "style", "previous_video"},
    "audio": {"reference", "voice", "dialogue", "music", "sfx"},
}
MIMES = {
    "image": {"image/png", "image/jpeg", "image/webp"},
    "video": {"video/mp4", "video/webm", "video/quicktime"},
    "audio": {"audio/wav", "audio/mpeg", "audio/mp4", "audio/ogg", "audio/webm"},
}

# Short-lived and installed by the pool only for a matching lease, never a
# bearer token. The callback rechecks scope and eligibility just before send.
active_media_lease: ContextVar[Callable[[Account, ImageRequest | VideoRequest], bool] | None] = (
    ContextVar("active_media_lease", default=None)
)


def kind_blocked_until(account: Any, kind: str) -> float:
    blocked = getattr(account, "meta", {}).get("kind_blocked_until")
    if not isinstance(blocked, dict):
        return 0.0
    try:
        seconds = float(blocked.get(kind, 0.0))
    except (ValueError, OverflowError, TypeError):
        return math.inf
    return seconds if math.isfinite(seconds) else math.inf


@dataclass(frozen=True)
class MediaDescriptor:
    """Verified input metadata only; never embed a URL, name or bytes."""

    kind: str
    role: str
    mime: str
    size: int
    duration_seconds: float | None = None
    sha256: str | None = None

    @classmethod
    def from_ref(cls, ref: Any) -> MediaDescriptor:
        return cls(ref.kind, ref.role, ref.mime, len(ref.data), ref.duration_seconds, ref.sha256)


@dataclass(frozen=True)
class VerifiedSlot:
    kind: str
    role: str
    mime: str
    max_bytes: int
    max_duration_seconds: float | None = None
    # A smoke test proves the sample, not every codec/dimension under its size.
    sample_sha256: str | None = None

    def __post_init__(self) -> None:
        if (self.role not in ROLES.get(self.kind, ()) or self.mime not in MIMES.get(self.kind, ())
                or type(self.max_bytes) is not int or self.max_bytes <= 0):
            raise ValueError("invalid verified media slot")
        if self.kind != "image" and (type(self.max_duration_seconds) not in (int, float)
                or not math.isfinite(self.max_duration_seconds) or self.max_duration_seconds <= 0):
            raise ValueError("missing verified media duration limit")
        if self.kind == "image" and self.max_duration_seconds is not None:
            raise ValueError("images do not have durations")
        if self.sample_sha256 is not None and not re.fullmatch(r"[a-f0-9]{64}", self.sample_sha256):
            raise ValueError("invalid media sample digest")

    def accepts(self, ref: Any) -> bool:
        return self.accepts_descriptor(MediaDescriptor.from_ref(ref))

    def accepts_descriptor(self, ref: MediaDescriptor) -> bool:
        if ((ref.kind, ref.role, ref.mime) != (self.kind, self.role, self.mime)
                or type(ref.size) is not int or not 0 < ref.size <= self.max_bytes):
            return False
        if self.sample_sha256 is not None and ref.sha256 != self.sample_sha256:
            return False
        if self.kind == "image":
            return ref.duration_seconds is None
        seconds = ref.duration_seconds
        return (type(seconds) in (int, float) and self.max_duration_seconds is not None
                and 0 < seconds <= self.max_duration_seconds)


@dataclass(frozen=True)
class VerifiedCombination:
    """Exact ordered tuple with independently safe per-slot ceilings.

    A binding must not grant a tuple whose combined ceilings exceed the
    observed aggregate limits (including total size and running time).
    Video duration None means verified provider-chosen length, never 5/10s
    or a wildcard. Ratio None means a verified default, not any ratio.
    """

    model: str
    duration: int | None = None
    ratio: str | None = None
    slots: tuple[VerifiedSlot, ...] = ()

    def __post_init__(self) -> None:
        if self.model not in MEDIA_MODELS or (self.ratio is not None and self.ratio not in RATIOS):
            raise ValueError("invalid verified model or ratio")
        if (self.model == VIDEO and self.duration is not None
                and (type(self.duration) is not int or not 4 <= self.duration <= 30)):
            raise ValueError("invalid verified video duration")
        if not isinstance(self.slots, tuple) or not all(isinstance(s, VerifiedSlot) for s in self.slots):
            raise ValueError("invalid verified slot list")
        kinds = [s.kind for s in self.slots]
        if self.model == IMAGE and (self.duration is not None or any(k != "image" for k in kinds)):
            raise ValueError("invalid verified image combination")
        if kinds.count("image") > 10 or kinds.count("audio") > 5 or kinds.count("video") > 5:
            raise ValueError("combination exceeds Router bounds")

    def accepts(self, req: ImageRequest | VideoRequest) -> bool:
        # The list is authoritative for V2. A legacy argument must never
        # silently drop an extra file or replace the verified first frame.
        if getattr(req, "reference_images", None):
            return False
        first = getattr(req, "first_frame", None)
        if first is not None:
            frames = [r for r in req.references if r.role == "first_frame"]
            if len(frames) != 1 or (frames[0].data, frames[0].mime) != (first.data, first.mime):
                return False
        return (getattr(req, "n", 1) == 1 and self.accepts_descriptors(
            req.model, getattr(req, "duration", None), req.size,
            tuple(MediaDescriptor.from_ref(r) for r in req.references),
        ))

    def accepts_descriptors(self, model: str, duration: int | None, ratio: str | None,
                            refs: tuple[MediaDescriptor, ...]) -> bool:
        return (model == self.model and (duration is None or type(duration) is int)
                and duration == self.duration and ratio == self.ratio and len(refs) == len(self.slots)
                and all(s.accepts_descriptor(ref) for s, ref in zip(self.slots, refs, strict=True)))

    def public(self) -> dict[str, Any]:
        kinds = [s.kind for s in self.slots]
        return {
            "duration": self.duration, "ratio": self.ratio, "kinds": kinds,
            "images": kinds.count("image"), "videos": kinds.count("video"), "audios": kinds.count("audio"),
            "roles": [s.role for s in self.slots], "mimes": [s.mime for s in self.slots],
            "max_bytes": [s.max_bytes for s in self.slots],
            "max_duration_seconds": [s.max_duration_seconds for s in self.slots],
            "sample_only": any(s.sample_sha256 is not None for s in self.slots),
        }


@dataclass(frozen=True)
class MediaEvidence:
    seen: tuple[str, ...] = ()
    auto_only: bool = False
    durations: tuple[int, ...] = ()
    ratios: tuple[str, ...] = ()
    file_inputs: tuple[str, ...] = ()
    temporary_error: bool = False
    unsupported: tuple[str, ...] = ()
    verified: tuple[VerifiedCombination, ...] = ()
    verified_not_after: float | None = None

    @classmethod
    def observed(cls, raw: Any) -> MediaEvidence:
        """Only display fixed enums. In-page data never grants dispatch rights."""
        if not isinstance(raw, dict) or raw.get("composer") is not True:
            return cls()

        def items(key: str) -> list[Any]:
            values = raw.get(key)
            return values[:64] if isinstance(values, list) else []

        seen = tuple(m for m in MEDIA_MODELS if m in items("models"))
        return cls(
            seen=seen, auto_only=not seen and raw.get("autoOnly") is True,
            durations=tuple(sorted({s for s in items("durations") if type(s) is int and 4 <= s <= 30})),
            ratios=tuple(r for r in RATIOS if r in items("ratios")),
            file_inputs=tuple(k for k in ROLES if k in items("fileInputs")),
        )

    def grants(self, model: str) -> tuple[VerifiedCombination, ...]:
        if (self.temporary_error or self.auto_only or model in self.unsupported
                or (self.verified_not_after is not None and time.monotonic() >= self.verified_not_after)):
            return ()
        return tuple(c for c in self.verified if isinstance(c, VerifiedCombination) and c.model == model)

    def supports(self, req: ImageRequest | VideoRequest) -> bool:
        return any(c.accepts(req) for c in self.grants(req.model))

    def public(self, *, checked_at: float | None, fresh: bool, eligible: bool,
               blocked: frozenset[str] = frozenset()) -> dict[str, Any]:
        rows = {}
        for model in MEDIA_MODELS:
            combos = self.grants(model) if fresh and eligible and model not in blocked else ()
            if checked_at is None:
                state = "untested"
            elif not fresh or self.temporary_error or not eligible or model in blocked:
                state = "temporary_error"
            elif model in self.unsupported:
                state = "unsupported"
            elif combos:
                state = "verified"
            elif model in self.seen:
                state = "ui_seen"
            elif self.auto_only:
                state = "auto_only"
            else:
                state = "untested"
            rows[model] = {
                "state": state, "source": "generation" if combos else ("composer" if checked_at else None),
                "checked_at": checked_at, "dispatchable": bool(combos),
                "durations": list(self.durations) if fresh and model == VIDEO else [],
                "ratios": list(self.ratios) if fresh else [],
                "file_inputs": list(self.file_inputs) if fresh else [],
                "combinations": [c.public() for c in combos],
            }
        return rows
