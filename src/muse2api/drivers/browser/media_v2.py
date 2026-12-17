"""Guarded web media transaction, distinct from the legacy chat prompt path.

There is intentionally no production binding until the authenticated controls,
upload acknowledgements and provider identifiers have been verified. In
particular a display label, accepted MIME type or enabled Send button cannot
turn this path on. The binding is code, never a request or account setting.
"""

from __future__ import annotations

import asyncio
import hashlib
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, Protocol

from ...accounts.media import MediaEvidence, active_media_lease
from ...core.models import IMAGE_V2, VIDEO_V2
from ...errors import (
    AccountUnavailable,
    UpstreamAuthError,
    UpstreamProxyError,
    UpstreamQuotaError,
    UpstreamTimeout,
)
from ...services.tasks import media_phase, note_media_phase
from ...upstream import muse
from ..base import ImageRequest, MediaResult, VideoRequest
from . import dom
from .cdp import CDPError

if TYPE_CHECKING:
    from ...accounts.model import Account
    from ...core.media_refs import MediaReference
    from .driver import BrowserDriver, Tab
    from .verification import Basis, VerifiedTrials

Request = ImageRequest | VideoRequest
_OPAQUE = re.compile(r"[A-Za-z0-9_-]{1,128}", re.ASCII)
_SHA256 = re.compile(r"[a-f0-9]{64}", re.ASCII)


@dataclass(frozen=True)
class UploadReceipt:
    """Provider id and exact acknowledged bytes, not a local FileList event."""

    id: str
    order: int
    kind: str
    role: str
    sha256: str


@dataclass(frozen=True)
class Selection:
    """Read back what the provider will receive, not what Router intended.

    duration is an explicitly set numeric control, or None when it is unset.
    With no control, mode distinguishes an unchanged prompt, unset Auto, and
    the one permitted API-only instruction. It is unrelated to model "Auto".
    """

    model: str
    duration: int | None
    ratio: str | None
    prompt_sha256: str
    uploads: tuple[UploadReceipt, ...]
    duration_mode: Literal["control", "prompt", "auto", "api_instruction"] | None = None


@dataclass(frozen=True)
class SubmissionResult:
    """The final downloaded bytes and exact accepted provider job/result identity."""

    remote_ref: str
    result_ref: str
    principal_proof: str
    media: MediaResult


def api_duration_prompt(req: VideoRequest) -> str:
    """Canonical optional text transport for a vetted binding with no fixed control."""
    if req.duration_source != "api" or type(req.duration) is not int or not 4 <= req.duration <= 30:
        raise AccountUnavailable(category="duration_unverified")
    return req.prompt + f"\n\nRequested output video length: {req.duration} seconds."


def request_fingerprint(req: Request) -> tuple:
    """Frozen submit intent, excluding transport timeout/progress/cancellation."""
    first = getattr(req, "first_frame", None)
    return (req.model, req.size, getattr(req, "duration", None), getattr(req, "duration_source", None),
            hashlib.sha256(req.prompt.encode()).hexdigest(), getattr(req, "n", 1),
            ((first.data, first.mime) if first is not None else None),
            tuple((img.data, img.mime) for img in getattr(req, "reference_images", ())),
            tuple((r.name, r.role, r.kind, r.mime, r.sha256) for r in req.references))


class Binding(Protocol):
    """A site-specific integration must implement these methods before use.

    The first four methods MUST NOT submit work. inspect() is read-only, and
    grants only combinations with independent, generation-backed evidence
    tied to this principal and the current UI. Submit must atomically recheck
    the observed selection, refuse a changed page, and click at most once.
    For prompt/both configure must keep the original prompt; if a numeric
    control is set it must match. API-only can use a measured control, or the
    canonical api_duration_prompt when supported. For Auto do not set a
    numeric control or add prompt timing. If the provider forces a length
    with no Auto option, refuse before uploading/sending. The selection must
    be read from the provider UI, never copied from the requested fields.

    Call ensure_current after re-reading selection/principal immediately
    before the first possible send. Report the provider job id and stable,
    non-secret principal proof to accepted before waiting for its result.
    """

    async def inspect(self, tab: Tab, observed: MediaEvidence) -> MediaEvidence: ...
    async def configure(self, tab: Tab, req: Request) -> None: ...
    async def upload(self, tab: Tab, ref: MediaReference, index: int) -> UploadReceipt: ...
    async def selection(self, tab: Tab) -> Selection: ...
    async def submit_once(self, tab: Tab, selected: Selection, req: Request,
                          ensure_current: Callable[[], None],
                          accepted: Callable[[str, str], None]) -> SubmissionResult: ...


async def observe(tab: Tab, binding: Binding | None, *, trials: VerifiedTrials | None = None,
                  scope: str | None = None, report_basis: Callable[[Basis], None] | None = None) -> MediaEvidence:
    raw = await tab.session.evaluate(dom.MEDIA_CONTROLS, timeout=2.0)
    observed = MediaEvidence.observed(raw)
    if trials is not None and observed.auto_only:
        trials.invalidate(tab.account_id)
    if binding is None or not isinstance(raw, dict) or raw.get("composer") is not True or observed.auto_only:
        return observed
    if trials is not None and scope is not None:
        derived = await trials.observe(tab, binding, scope, observed, report_basis=report_basis)
        if derived is not None:
            return derived
    result = await binding.inspect(tab, observed)
    if not isinstance(result, MediaEvidence):
        return MediaEvidence(temporary_error=True)
    return result


def _require_lease(account: Account, req: Request) -> None:
    if req.cancel and req.cancel.is_set():
        raise asyncio.CancelledError
    guard = active_media_lease.get()
    if guard is None or not guard(account, req):
        raise AccountUnavailable(category="model_unverified")


async def navigate_clean(tab: Tab, ensure_current: Callable[[], None]) -> None:
    ensure_current()
    await tab.session.send("Page.navigate", {"url": muse.NEW_THREAD_URL})
    while True:
        ensure_current()
        state = await tab.session.evaluate(dom.PAGE_STATE, timeout=3.0) or {}
        if state.get("profileRequired") is True:
            raise AccountUnavailable(category="profile_required")
        if state.get("loginRequired") is True and not state.get("connecting"):
            raise AccountUnavailable(category="account")
        if (state.get("ready") is True and state.get("inputEnabled") is True
                and state.get("path") == "/thread/new"):
            break
        await asyncio.sleep(0.25)


async def prepare_selection(binding: Binding, tab: Tab, req: Request,
                            ensure_current: Callable[[], None]) -> Selection:
    mode = getattr(req, "duration_source", None)
    seconds = getattr(req, "duration", None)
    allowed: set[tuple[str | None, int | None, str]] = set()
    original = hashlib.sha256(req.prompt.encode()).hexdigest()
    if isinstance(req, VideoRequest) and mode is not None:
        if mode == "auto" and seconds is None:
            allowed.add(("auto", None, original))
        elif mode in ("prompt", "api", "both") and type(seconds) is int and 4 <= seconds <= 30:
            allowed.add(("control", seconds, original))
            if mode == "api":
                allowed.add(("api_instruction", None, hashlib.sha256(api_duration_prompt(req).encode()).hexdigest()))
            else:
                allowed.add(("prompt", None, original))
    else:
        # Existing image and local integer video test bindings predate
        # duration_source. All public V2 video requests use a source.
        allowed.add((None, seconds, original))
    if not allowed:
        raise AccountUnavailable(category="duration_unverified")
    model, ratio, references = req.model, req.size, tuple(req.references)
    fingerprint = request_fingerprint(req)

    def unchanged() -> None:
        ensure_current()
        if request_fingerprint(req) != fingerprint:
            raise AccountUnavailable(category="selection_unverified")

    def check(selected: Selection, receipts: tuple[UploadReceipt, ...]) -> None:
        unchanged()
        if (not isinstance(selected, Selection) or (selected.model, selected.ratio, selected.uploads)
                != (model, ratio, receipts)):
            raise AccountUnavailable(category="selection_unverified")
        if ((selected.duration is not None and type(selected.duration) is not int)
                or (selected.duration_mode, selected.duration, selected.prompt_sha256) not in allowed):
            raise AccountUnavailable(category="duration_unverified")

    unchanged()
    await binding.configure(tab, req)
    before_upload = await binding.selection(tab)
    check(before_upload, ())
    uploads: list[UploadReceipt] = []
    for index, ref in enumerate(references):
        unchanged()
        receipt = await binding.upload(tab, ref, index)
        if (not isinstance(receipt, UploadReceipt) or not _OPAQUE.fullmatch(receipt.id)
                or type(receipt.order) is not int or any(prev.id == receipt.id for prev in uploads)
                or receipt != UploadReceipt(receipt.id, index, ref.kind, ref.role, hashlib.sha256(ref.data).hexdigest())):
            raise AccountUnavailable(category="reference_unverified")
        uploads.append(receipt)
    selected = await binding.selection(tab)
    check(selected, tuple(uploads))
    # Attaching files must not change the duration mode, model or prompt.
    if (selected.duration_mode, selected.duration, selected.prompt_sha256) != (
            before_upload.duration_mode, before_upload.duration, before_upload.prompt_sha256):
        raise AccountUnavailable(category="selection_unverified")
    return selected


def write_dispatch_receipt(req: Request, selected: Selection, *, private_trial: bool = False) -> None:
    if media_phase.get() is None:
        raise AccountUnavailable(category="tracking_unavailable")
    note_media_phase(
        phase="dispatching", dispatchAt=time.time_ns() // 1_000_000,
        **({} if private_trial else {"dispatchPrompt": req.prompt}),
        dispatchPromptHash=selected.prompt_sha256,
        originalPromptHash=hashlib.sha256(req.prompt.encode()).hexdigest(),
        selectedModel=selected.model, requestedSeconds=getattr(req, "duration", None),
        durationSource=getattr(req, "duration_source", None),
        selectedSeconds=selected.duration, selectedDurationMode=selected.duration_mode,
        requestedRatio=selected.ratio,
        referenceReceipts=[vars(r).copy() for r in selected.uploads],
        inputDigests=[{"order": i, "mime": r.mime, "sha256": selected.uploads[i].sha256}
                      for i, r in enumerate(req.references)],
        correlation="unmatchable", correlationReason="no_verified_provider_reference",
    )


async def generate(driver: BrowserDriver, account: Account, req: Request) -> MediaResult:
    binding = driver.media_binding
    if binding is None or req.model != (VIDEO_V2 if isinstance(req, VideoRequest) else IMAGE_V2):
        raise AccountUnavailable(category="model_unverified")
    if isinstance(req, VideoRequest) and req.duration_source is None and driver.settings.driver != "mock":
        raise AccountUnavailable(category="duration_unverified")
    _require_lease(account, req)
    if media_phase.get() is None:
        raise AccountUnavailable(category="tracking_unavailable")
    snapshot = account.model_copy(deep=True)
    started = time.monotonic()
    dispatched = False
    identity: tuple[str, str] | None = None
    guard_seen = False
    expected_basis: Basis | None = None
    fingerprint = request_fingerprint(req)

    def seen_basis(basis: Basis) -> None:
        nonlocal expected_basis
        expected_basis = basis

    def ensure_current() -> None:
        _require_lease(account, req)
        if request_fingerprint(req) != fingerprint:
            raise AccountUnavailable(category="selection_unverified")

    async def prepare(tab: Tab) -> Selection:
        await navigate_clean(tab, ensure_current)
        evidence = await observe(tab, binding, trials=driver.verified_trials, scope=driver.readiness_scope(snapshot),
                                 report_basis=seen_basis)
        if not evidence.supports(req):
            raise AccountUnavailable(category="model_unverified")
        return await prepare_selection(binding, tab, req, ensure_current)

    def accepted(remote_ref: str, principal_proof: str) -> None:
        nonlocal identity
        if (not guard_seen or not _OPAQUE.fullmatch(remote_ref) or not _SHA256.fullmatch(principal_proof)
                or (expected_basis is not None and expected_basis.principal != principal_proof)
                or identity is not None and identity != (remote_ref, principal_proof)):
            raise ValueError("ambiguous provider identity")
        note_media_phase(remoteRef=remote_ref, principalProof=principal_proof,
                         correlation="verified", correlationReason=None)
        identity = remote_ref, principal_proof

    def final_guard() -> None:
        nonlocal guard_seen
        if guard_seen:
            raise ValueError("repeated media submit")
        ensure_current()
        guard_seen = True

    try:
        # Do not reuse an existing tab, draft, conversation or login session.
        async with driver._isolated_probe_context(snapshot) as context_id:
            tab = await driver._open_tab(snapshot, context_id=context_id)
            try:
                selected = await asyncio.wait_for(prepare(tab), 180.0)
                # The provider identity here is independent of the job's
                # callback. Offline fixtures have no registered basis reader.
                from .verification import registered_binding

                if trusted := registered_binding(binding):
                    basis = await asyncio.wait_for(trusted.basis(tab), 3.0)
                    if expected_basis is None or basis != expected_basis:
                        raise AccountUnavailable(category="model_unverified")
                ensure_current()
                # Persist the dispatch barrier before the *first possible* click.
                write_dispatch_receipt(req, selected)
                dispatched = True
                proof = await asyncio.wait_for(
                    binding.submit_once(tab, selected, req, final_guard, accepted), req.timeout,
                )
                if (not isinstance(proof, SubmissionResult) or identity is None
                        or (proof.remote_ref, proof.principal_proof) != identity
                        or not _OPAQUE.fullmatch(proof.result_ref)):
                    raise ValueError("unverified provider result identity")
                result = proof.media
                note_media_phase(
                    providerResultRef=proof.result_ref,
                    actualModel=result.actual_model if result.actual_model in (IMAGE_V2, VIDEO_V2) else None,
                    waitMs=round((time.monotonic() - started) * 1000),
                )
                # The API's artifact verifier preserves mismatches rather than
                # discarding the original bytes or spending another turn.
                return result
            finally:
                await asyncio.shield(driver._close_probe_target(tab.target_id, tab.session))
    except Exception as exc:
        if dispatched:
            failure = UpstreamTimeout("Media result requires reconciliation; do not replay.",
                                      code="media_submission_unknown")
            failure.retryable = False
            raise failure from None
        if isinstance(exc, (UpstreamAuthError, UpstreamProxyError, UpstreamQuotaError)):
            raise type(exc)("Media preflight rejected before send.") from None
        if isinstance(exc, (ConnectionError, TimeoutError, CDPError)):
            raise UpstreamTimeout("Media connection failed before send.",
                                  code="media_preflight_connection") from None
        if isinstance(exc, AccountUnavailable):
            raise
        raise AccountUnavailable(category="model_unverified") from None
