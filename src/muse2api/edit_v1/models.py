"""ME-1.0 data models, enums, constants, and error hierarchy for Muse Edit V1."""

from __future__ import annotations

import hashlib
import json
import secrets
import time
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

CONTRACT_VERSION: int = 1
STORAGE_LIMIT_BYTES: int = 2_000_000_000  # 2 GB = 2,000,000,000 bytes per customer
GRACE_DAYS: int = 7
GRACE_SECONDS: int = GRACE_DAYS * 86400
DEFAULT_HOLD_SECONDS: int = 900
DEFAULT_STORAGE_TTL_SECONDS: int = 7 * 86400
TEMP_FILE_LIMIT_BYTES: int = 500_000_000

ALLOWED_OPERATIONS: frozenset[str] = frozenset({
    "trim",
    "split",
    "concat",
    "crop",
    "resize",
    "overlay",
    "subtitle",
    "volume",
    "mix",
    "fade",
    "transition",
    "color",
    "preview",
    "export",
})

EXPORT_HEIGHTS: tuple[int, ...] = (720, 1080)
PREVIEW_HEIGHTS: tuple[int, ...] = (480,)
ALLOWED_HEIGHTS: frozenset[int] = frozenset((*PREVIEW_HEIGHTS, *EXPORT_HEIGHTS))
ALLOWED_ASSET_KINDS: frozenset[str] = frozenset({"video", "audio", "image", "subtitle", "logo", "output"})


class LifecycleState(str, Enum):
    AVAILABLE = "AVAILABLE"
    RESERVED = "RESERVED"
    ACTIVE = "ACTIVE"
    EXPIRED_GRACE = "EXPIRED_GRACE"
    QUARANTINED = "QUARANTINED"
    CLEANING = "CLEANING"
    VERIFIED_CLEAN = "VERIFIED_CLEAN"


class HealthState(str, Enum):
    OK = "OK"
    AUTH_REQUIRED = "AUTH_REQUIRED"
    ACCOUNT_ERROR = "ACCOUNT_ERROR"
    CLEANUP_FAILED = "CLEANUP_FAILED"
    QUOTA_EXHAUSTED = "QUOTA_EXHAUSTED"
    SUSPENDED = "SUSPENDED"


class LeaseStatus(str, Enum):
    RESERVED = "RESERVED"
    ACTIVE = "ACTIVE"
    EXPIRED_GRACE = "EXPIRED_GRACE"
    REVOKED = "REVOKED"
    RELEASED = "RELEASED"


class EditOperation(str, Enum):
    RESERVE = "reserve"
    BIND = "bind"
    GRANT_MANUAL = "grant_manual"
    RENEW = "renew"
    SUSPEND = "suspend"
    RELEASE = "release"
    CREATE_PROJECT = "create_project"
    DELETE_PROJECT = "delete_project"
    UPLOAD_ASSET = "upload_asset"
    DELETE_ASSET = "delete_asset"
    SYNC_CONTEXT = "sync_context"
    SUBMIT_JOB = "submit_job"
    CANCEL_JOB = "cancel_job"


CANONICAL_OPERATIONS: frozenset[str] = frozenset(op.value for op in EditOperation)


class JobState(str, Enum):
    ACCEPTED = "accepted"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"
    UNKNOWN = "unknown"
    NEEDS_REVIEW = "needs_review"


ACTIVE_JOB_STATES: frozenset[str] = frozenset({
    JobState.ACCEPTED.value,
    JobState.RUNNING.value,
    JobState.UNKNOWN.value,
})


class EditErrorCode(str, Enum):
    LEASE_EXPIRED = "LEASE_EXPIRED"
    BINDING_MISMATCH = "BINDING_MISMATCH"
    EDIT_BUSY = "EDIT_BUSY"
    NO_CAPACITY = "NO_CAPACITY"
    STORAGE_FULL = "STORAGE_FULL"
    QUOTA_EXHAUSTED = "QUOTA_EXHAUSTED"
    ASR_UNAVAILABLE = "ASR_UNAVAILABLE"
    OPERATION_FORBIDDEN = "OPERATION_FORBIDDEN"
    UNSUPPORTED_OUTPUT = "UNSUPPORTED_OUTPUT"
    PROVIDER_UNCERTAIN = "PROVIDER_UNCERTAIN"
    IDEMPOTENCY_CONFLICT = "IDEMPOTENCY_CONFLICT"
    ASSET_IN_USE = "ASSET_IN_USE"
    NOT_FOUND = "NOT_FOUND"
    INVALID_REQUEST = "INVALID_REQUEST"
    VERSION_CONFLICT = "VERSION_CONFLICT"
    AUTH_REQUIRED = "AUTH_REQUIRED"
    ACCOUNT_ERROR = "ACCOUNT_ERROR"
    SUSPENDED = "SUSPENDED"
    CLEANUP_FAILED = "CLEANUP_FAILED"


ERROR_HTTP_STATUS: dict[EditErrorCode, int] = {
    EditErrorCode.LEASE_EXPIRED: 403,
    EditErrorCode.BINDING_MISMATCH: 403,
    EditErrorCode.EDIT_BUSY: 409,
    EditErrorCode.NO_CAPACITY: 503,
    EditErrorCode.STORAGE_FULL: 507,
    EditErrorCode.QUOTA_EXHAUSTED: 429,
    EditErrorCode.ASR_UNAVAILABLE: 503,
    EditErrorCode.OPERATION_FORBIDDEN: 403,
    EditErrorCode.UNSUPPORTED_OUTPUT: 400,
    EditErrorCode.PROVIDER_UNCERTAIN: 502,
    EditErrorCode.IDEMPOTENCY_CONFLICT: 409,
    EditErrorCode.ASSET_IN_USE: 409,
    EditErrorCode.NOT_FOUND: 404,
    EditErrorCode.INVALID_REQUEST: 400,
    EditErrorCode.VERSION_CONFLICT: 409,
    EditErrorCode.AUTH_REQUIRED: 503,
    EditErrorCode.ACCOUNT_ERROR: 502,
    EditErrorCode.SUSPENDED: 403,
    EditErrorCode.CLEANUP_FAILED: 503,
}


def make_support_code() -> str:
    return "SUP-" + secrets.token_hex(4).upper()


def canonical_digest(payload: Any, *, file_sha256: str | None = None) -> str:
    """Compute a deterministic SHA-256 digest of a normalized payload (and optional file hash)."""
    body: dict[str, Any] = {"payload": payload}
    if file_sha256 is not None:
        body["file_sha256"] = file_sha256
    raw = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class EditV1Error(Exception):
    """Structured ME-1.0 error convertible to an envelope error object."""

    def __init__(
        self,
        code: EditErrorCode | str,
        message: str,
        *,
        status_code: int | None = None,
        details: dict[str, Any] | None = None,
        support_code: str | None = None,
    ) -> None:
        super().__init__(message)
        self.code = EditErrorCode(code) if not isinstance(code, EditErrorCode) else code
        self.message = message
        self.status_code = status_code or ERROR_HTTP_STATUS.get(self.code, 400)
        self.details: dict[str, Any] = dict(details or {})
        self.support_code = support_code or make_support_code()

    def to_error_dict(self) -> dict[str, Any]:
        err: dict[str, Any] = {
            "code": self.code.value,
            "message": self.message,
        }
        if self.details:
            err["details"] = self.details
        return err

    def to_envelope(
        self,
        *,
        binding: BindingRef | dict[str, Any] | None = None,
        idempotency_key: str | None = None,
        state: str | None = None,
        remote_id: str | None = None,
        data: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        binding_dict = binding.model_dump() if isinstance(binding, BindingRef) else binding
        return {
            "contract_version": CONTRACT_VERSION,
            "binding": binding_dict,
            "idempotency_key": idempotency_key,
            "state": state,
            "remote_id": remote_id,
            "data": data,
            "error": self.to_error_dict(),
            "support_code": self.support_code,
        }


class ProviderUncertainError(EditV1Error):
    """Raised when upstream ACK was lost or provider state is uncertain (never auto-resubmit)."""

    def __init__(self, message: str = "Provider outcome uncertain; reconciliation required.", **kwargs: Any) -> None:
        super().__init__(EditErrorCode.PROVIDER_UNCERTAIN, message, **kwargs)


# ------------------------------------------------------------------ ME-1.0 Envelope Models
class BindingRef(BaseModel):
    model_config = ConfigDict(extra="forbid")
    account_ref: str = Field(min_length=1, max_length=128)
    lease_ref: str = Field(min_length=1, max_length=128)
    generation: int = Field(ge=1)


class EnvelopeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    contract_version: int = Field(default=CONTRACT_VERSION)
    binding: BindingRef | None = None
    idempotency_key: str = Field(min_length=1, max_length=200)
    payload: dict[str, Any] = Field(default_factory=dict)


class ErrorObject(BaseModel):
    code: str
    message: str
    details: dict[str, Any] | None = None


class EnvelopeResponse(BaseModel):
    contract_version: int = CONTRACT_VERSION
    binding: BindingRef | None = None
    idempotency_key: str | None = None
    state: str | None = None
    remote_id: str | None = None
    data: dict[str, Any] | None = None
    error: ErrorObject | None = None
    support_code: str = Field(default_factory=make_support_code)


# ------------------------------------------------------------------ Payload Schemas
class ReservePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    customer_ref: str = Field(min_length=1, max_length=128)
    order_ref: str = Field(min_length=1, max_length=128)
    hold_until: float | None = Field(default=None, description="Unix UTC seconds; defaults to now + 900s")


class BindPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    order_ref: str = Field(min_length=1, max_length=128)
    receipt_ref: str = Field(min_length=1, max_length=128)
    expires_at: float = Field(gt=0, description="Unix UTC seconds")
    expected_version: int = Field(ge=1)


class ManualGrantPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    customer_ref: str = Field(min_length=1, max_length=128)
    grant_ref: str = Field(min_length=1, max_length=128)
    reason: str = Field(min_length=1, max_length=300)
    granted_by: str = Field(min_length=1, max_length=128)
    expires_at: float = Field(gt=0, description="Unix UTC expiry seconds")
    caller_role: str = Field(min_length=1, max_length=64)


class RenewPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    order_ref: str = Field(min_length=1, max_length=128)
    receipt_ref: str = Field(min_length=1, max_length=128)
    expires_at: float = Field(gt=0, description="New Unix UTC expiry seconds")
    expected_version: int = Field(ge=1)


class SuspendOrReleasePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str = Field(default="", max_length=300)
    expected_version: int = Field(ge=1)


class ProjectCreatePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    project_ref: str = Field(min_length=1, max_length=128)
    title: str = Field(default="", max_length=200)


class ContextSyncPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    project_id: str = Field(min_length=1, max_length=128)
    skill_revision: str = Field(min_length=1, max_length=128)
    preferences_revision: str = Field(default="", max_length=128)
    context_digest: str = Field(min_length=1, max_length=128)
    context: dict[str, Any] = Field(default_factory=dict)


class OutputSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Literal["preview", "export"] = "export"
    height_class: int = Field(ge=144, le=8640)
    aspect_ratio: str = Field(default="9:16", max_length=16)
    format: Literal["mp4", "srt"] = "mp4"


class JobSubmitPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    project_id: str = Field(min_length=1, max_length=128)
    base_revision: int = Field(ge=0, default=1)
    context_id: str | None = Field(default=None, max_length=128)
    operations: list[dict[str, Any]] = Field(min_length=1)
    output: OutputSpec


class LookupPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation: EditOperation
    idempotency_key: str = Field(min_length=1, max_length=200)
    customer_ref: str | None = Field(default=None, min_length=1, max_length=128)
    order_ref: str | None = Field(default=None, min_length=1, max_length=128)
    grant_ref: str | None = Field(default=None, min_length=1, max_length=128)


class CancelPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str = Field(default="", max_length=300)


import re as _re

_FORBIDDEN_SKILL_KEYS: frozenset[str] = frozenset({
    "skill_override",
    "install_skill",
    "update_skill",
    "delete_skill",
    "custom_skill",
    "system_prompt_override",
    "admin_skill_override",
})
_FORBIDDEN_URL_RE = _re.compile(r"(?:https?://|ftp://|\bmicrosoft\.com\b)", _re.IGNORECASE)
_FORBIDDEN_SHELL_RE = _re.compile(
    r"(?:\$\(|`|;\s*rm\s+|\|\s*(?:ba)?sh\b|&&\s*rm\s+|\bcurl\s+|\bwget\s+|\b(?:ba)?sh\s+-c\b|\bpowershell\s+)",
    _re.IGNORECASE,
)
_FORBIDDEN_AI_GEN_RE = _re.compile(
    r"(?:\bgenerate_(?:video|image|music|audio)\b|\bmedia\.generate_|"
    r"\bgenerate\s+(?:(?:a|an|new|ai)\s+)*(?:video|image|music|song|scene)\b|"
    r"\btext[- ]to[- ](?:video|image|music|audio)\b|\bmuse[- ](?:video|image)\b|"
    r"(?:tạo|sinh)\s+(?:cảnh|video|ảnh|nhạc)\s*ai)",
    _re.IGNORECASE,
)


def check_pre_execution_guards(obj: Any, *, path: str = "payload") -> None:
    """Recursively reject skill mutations, external URLs, shell injection, and AI generation BEFORE executor."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            kl = str(k).lower()
            if kl in _FORBIDDEN_SKILL_KEYS:
                raise EditV1Error(
                    EditErrorCode.OPERATION_FORBIDDEN,
                    f"Forbidden skill/prompt mutation key '{k}' at {path}.",
                    details={"path": path, "key": k},
                )
            check_pre_execution_guards(v, path=f"{path}.{k}")
    elif isinstance(obj, list):
        for i, item in enumerate(obj):
            check_pre_execution_guards(item, path=f"{path}[{i}]")
    elif isinstance(obj, str):
        if _FORBIDDEN_URL_RE.search(obj):
            raise EditV1Error(
                EditErrorCode.OPERATION_FORBIDDEN,
                f"External URL or external service reference is forbidden at {path}.",
                details={"path": path},
            )
        if _FORBIDDEN_SHELL_RE.search(obj):
            raise EditV1Error(
                EditErrorCode.OPERATION_FORBIDDEN,
                f"Shell metacharacters or shell commands are forbidden at {path}.",
                details={"path": path},
            )
        if _FORBIDDEN_AI_GEN_RE.search(obj):
            raise EditV1Error(
                EditErrorCode.OPERATION_FORBIDDEN,
                f"AI image/video/music generation is forbidden in Muse Edit V1 at {path}.",
                details={"path": path},
            )


# ------------------------------------------------------------------ Shared Validation Helpers
def validate_basic_operations(
    operations: list[dict[str, Any]],
    output: OutputSpec,
    owned_asset_ids: set[str],
) -> None:
    """Core ME-1.0 operation & output validation (defense-in-depth alongside executor validator)."""
    check_pre_execution_guards(operations, path="operations")
    if output.mode == "preview" and output.height_class not in PREVIEW_HEIGHTS:
        raise EditV1Error(
            EditErrorCode.UNSUPPORTED_OUTPUT,
            f"Preview height_class must be in {PREVIEW_HEIGHTS}, got {output.height_class}.",
            details={"mode": output.mode, "height_class": output.height_class, "allowed": list(PREVIEW_HEIGHTS)},
        )
    if output.mode == "export" and output.height_class not in EXPORT_HEIGHTS:
        raise EditV1Error(
            EditErrorCode.UNSUPPORTED_OUTPUT,
            f"Export height_class {output.height_class} is not supported (2K/4K rejected; allowed: {EXPORT_HEIGHTS}).",
            details={"mode": output.mode, "height_class": output.height_class, "allowed": list(EXPORT_HEIGHTS)},
        )

    for idx, op in enumerate(operations):
        if not isinstance(op, dict):
            raise EditV1Error(EditErrorCode.INVALID_REQUEST, f"operations[{idx}] must be an object.")
        op_type = op.get("type")
        if not isinstance(op_type, str) or op_type not in ALLOWED_OPERATIONS:
            raise EditV1Error(
                EditErrorCode.OPERATION_FORBIDDEN,
                f"Operation '{op_type}' is forbidden in Muse Edit V1.",
                details={"index": idx, "type": op_type},
            )
        # Reject any shell-like or generative keys explicitly
        for forbidden_key in ("shell", "cmd", "command", "bash", "script", "generate_video", "generate_image", "generate_music"):
            if forbidden_key in op:
                raise EditV1Error(
                    EditErrorCode.OPERATION_FORBIDDEN,
                    f"Forbidden attribute '{forbidden_key}' in operations[{idx}].",
                    details={"index": idx, "attribute": forbidden_key},
                )
        # Validate ms timestamps (start inclusive, end exclusive)
        start_ms = op.get("start_ms")
        end_ms = op.get("end_ms")
        if start_ms is not None:
            if not isinstance(start_ms, int) or isinstance(start_ms, bool) or start_ms < 0:
                raise EditV1Error(EditErrorCode.INVALID_REQUEST, f"operations[{idx}].start_ms must be integer >= 0.")
        if end_ms is not None:
            if not isinstance(end_ms, int) or isinstance(end_ms, bool) or end_ms <= 0:
                raise EditV1Error(EditErrorCode.INVALID_REQUEST, f"operations[{idx}].end_ms must be integer > 0.")
        if start_ms is not None and end_ms is not None and end_ms <= start_ms:
            raise EditV1Error(
                EditErrorCode.INVALID_REQUEST,
                f"operations[{idx}]: end_ms ({end_ms}) must be strictly greater than start_ms ({start_ms}).",
            )
        # Validate referenced asset ownership
        ref_ids: list[str] = []
        if isinstance(op.get("asset_id"), str):
            ref_ids.append(op["asset_id"])
        if isinstance(op.get("asset_ids"), list):
            for aid in op["asset_ids"]:
                if not isinstance(aid, str):
                    raise EditV1Error(EditErrorCode.INVALID_REQUEST, f"operations[{idx}].asset_ids must contain strings.")
                ref_ids.append(aid)
        if isinstance(op.get("logo_asset_id"), str):
            ref_ids.append(op["logo_asset_id"])
        if isinstance(op.get("audio_asset_id"), str):
            ref_ids.append(op["audio_asset_id"])
        if isinstance(op.get("subtitle_asset_id"), str):
            ref_ids.append(op["subtitle_asset_id"])
        for aid in ref_ids:
            if aid not in owned_asset_ids:
                raise EditV1Error(
                    EditErrorCode.BINDING_MISMATCH,
                    f"Asset '{aid}' does not belong to this customer/project.",
                    details={"index": idx, "asset_id": aid},
                )


def utc_now() -> float:
    return time.time()
