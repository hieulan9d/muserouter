"""Private, one-use V2 bring-up. No HTTP route, CLI or trusted live binding installed."""
from __future__ import annotations

import asyncio
import hashlib
import math
import re
import secrets
import time
from collections.abc import Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Protocol, cast

from ...accounts.media import MediaEvidence, VerifiedCombination, VerifiedSlot
from ...core.image_checks import validate_prompt
from ...core.media_refs import load_references
from ...core.models import IMAGE_V2, VIDEO_V2
from ...errors import AccountUnavailable, Conflict, InvalidRequest, Muse2APIError, UpstreamTimeout
from ...services.media_output import verify_output
from ...services.tasks import TaskStatus, note_media_phase
from ..base import ImageRequest, MediaResult, VideoRequest
from . import media_v2

if TYPE_CHECKING:
    from ...accounts.model import Account
    from ...accounts.pool import AccountPool
    from ...core.media import MediaStore
    from ...services.tasks import Task, TaskManager
    from .driver import BrowserDriver, Tab

_SHA = re.compile(r"[a-f0-9]{64}", re.ASCII)
_ID = re.compile(r"[A-Za-z0-9_-]{1,128}", re.ASCII)
_PLAN_TTL = 300
_TRIAL_TTL = 420


@dataclass(frozen=True)
class Basis:
    """Stable provider principal and capability-relevant UI revision (both SHA-256)."""

    principal: str
    revision: str

    def __post_init__(self) -> None:
        if not _SHA.fullmatch(self.principal) or not _SHA.fullmatch(self.revision):
            raise ValueError("invalid verification basis")


@dataclass(frozen=True)
class ProviderResult:
    remote_ref: str
    result_ref: str
    basis: Basis
    media: MediaResult


class TrialBinding(media_v2.Binding, Protocol):
    async def basis(self, tab: Tab) -> Basis | None: ...

    async def inspect_trial(self, tab: Tab, req: media_v2.Request) -> Basis | None:
        """No upload or submit. Verify all controls for the exact requested tuple."""

    async def submit_trial_once(self, tab: Tab, selected: media_v2.Selection, req: media_v2.Request,
                                basis: Basis, ensure_current: Callable[[], None],
                                accepted: Callable[[str, str], None]) -> ProviderResult:
        """Check selection, origin, principal and UI revision, then ensure_current before one send.

        Call accepted on receiving the real job ID, before polling. Return
        only the verified output for that exact job and principal.
        """


# A reviewed concrete implementation must be registered in source. No
# request, env var, account metadata, dynamic plugin or mock can enable it.
_TRUSTED_TYPES: tuple[type, ...] = ()


def registered_binding(binding: media_v2.Binding | None) -> TrialBinding | None:
    return cast(TrialBinding, binding) if type(binding) in _TRUSTED_TYPES else None


class VerifiedTrials:
    """Short-lived sample grants. Never persisted as usable across a restart."""

    def __init__(self) -> None:
        self._rows: dict[tuple[str, str, Basis, VerifiedCombination], tuple[float, Task]] = {}

    def _fresh(self, now: float) -> None:
        self._rows = {key: row for key, row in self._rows.items() if row[0] > now}

    def invalidate(self, account_id: str) -> None:
        self._rows = {key: row for key, row in self._rows.items() if key[0] != account_id}

    def _record(self, binding: TrialBinding, account_id: str, scope: str,
                basis: Basis, sample: VerifiedCombination, task: Task) -> None:
        if registered_binding(binding) is None:
            raise AccountUnavailable(category="model_unverified")
        now = time.monotonic()
        self._fresh(now)
        if len(self._rows) >= 128:
            self._rows.pop(min(self._rows, key=lambda k: self._rows[k][0]))
        self._rows[account_id, scope, basis, sample] = (now + _TRIAL_TTL, task)

    async def observe(self, tab: Tab, binding: media_v2.Binding, scope: str,
                      observed: MediaEvidence, *,
                      report_basis: Callable[[Basis], None] | None = None) -> MediaEvidence | None:
        if (trusted := registered_binding(binding)) is None:
            return None  # only programmatically injected fixtures use Binding.inspect
        basis = await trusted.basis(tab)
        self._fresh(time.monotonic())
        if not isinstance(basis, Basis):
            return replace(observed, temporary_error=True, verified=())
        if report_basis:
            report_basis(basis)
        # Positive identity/revision change invalidates the old proof, even
        # if the UI later goes back to the same label.
        self._rows = {k: expiry for k, expiry in self._rows.items()
                      if k[0] != tab.account_id or k[1:3] == (scope, basis)}
        ready = [(key[3], row[0]) for key, row in self._rows.items()
                 if key[:3] == (tab.account_id, scope, basis)
                 and row[1].status == TaskStatus.SUCCEEDED and row[1].request.get("verification_trial") is True
                 and row[1].request.get("simulated") is not True and row[1].execution.get("providerResultRef")]
        return replace(observed, verified=tuple(sample for sample, _ in ready),
                       verified_not_after=min((expires for _, expires in ready), default=None))


@dataclass(frozen=True)
class _Plan:
    account_id: str
    scope: str
    basis: Basis
    req: media_v2.Request
    sample: VerifiedCombination
    fingerprint: tuple
    expires: float


class VerificationOperator:
    """In-process service for a future local human-approved operator surface.

    Use private_media, NOT the legacy public media store. No permission from
    a read-only probe: a live approval must be granted separately.
    """

    def __init__(self, driver: BrowserDriver, pool: AccountPool, tasks: TaskManager, private_media: MediaStore) -> None:
        if tasks.media is not None and private_media.root.resolve() == tasks.media.root.resolve():
            raise ValueError("verification requires private output storage")
        self.driver, self.pool, self.tasks, self.media = driver, pool, tasks, private_media
        self._pending: tuple[str, _Plan] | None = None
        self._approval: tuple[str, _Plan] | None = None
        self._scope = secrets.token_hex(32)

    def _binding(self) -> TrialBinding:
        binding = registered_binding(getattr(self.driver, "media_binding", None))
        if (getattr(self.driver, "name", None) != "browser" or binding is None
                or self.driver.settings.driver != "browser" or self.driver.settings.warm_threads != 0):
            raise AccountUnavailable(category="model_unverified")
        return binding

    @asynccontextmanager
    async def _open(self, account: Account):
        snapshot = account.model_copy(deep=True)
        async with self.driver._isolated_probe_context(snapshot) as context_id:
            tab = await self.driver._open_tab(snapshot, context_id=context_id)
            try:
                yield tab
            finally:
                await asyncio.shield(self.driver._close_probe_target(tab.target_id, tab.session))

    async def plan(self, account_id: str, req: media_v2.Request) -> dict:
        binding = self._binding()
        if isinstance(req, VideoRequest) and not (
            req.duration_source == "auto" and req.duration is None
            or req.duration_source in ("api", "prompt", "both") and type(req.duration) is int and 4 <= req.duration <= 30
        ):
            raise InvalidRequest("Invalid trial duration intent.", code="media_trial_invalid")
        account = self.pool.get(account_id)
        if account is None:
            raise AccountUnavailable(category="media_trial_unavailable")
        scope = self.pool.readiness_scope(account)
        # No external fetch; validate only the local, immutable candidate inputs.
        if any(type(r.data) is not bytes for r in req.references):
            raise InvalidRequest("Trial requires local bytes.", code="media_trial_invalid")
        refs = await load_references([{"source": r.data, "mime": r.mime, "kind": r.kind,
                                       "role": r.role, "name": r.name} for r in req.references])
        req = replace(req, references=refs, on_progress=None, cancel=None)
        try:
            sample = VerifiedCombination(
                req.model, getattr(req, "duration", None), req.size,
                tuple(VerifiedSlot(r.kind, r.role, r.mime, len(r.data), r.duration_seconds, r.sha256) for r in refs),
            )
        except ValueError:
            raise InvalidRequest("Invalid exact media trial inputs.", code="media_trial_invalid") from None
        roles = [r.role for r in refs]
        if (req.model != (IMAGE_V2 if isinstance(req, ImageRequest) else VIDEO_V2) or not sample.accepts(req)
                or any(roles.count(role) > 1 for role in ("first_frame", "last_frame", "previous_video"))
                or "first_frame" in roles[1:] or type(req.timeout) not in (int, float)
                or not math.isfinite(req.timeout) or not 0 < req.timeout <= 1800):
            raise InvalidRequest("Invalid exact media trial inputs.", code="media_trial_invalid")
        validate_prompt(req.prompt, sum(r.kind == "image" for r in refs))
        if not isinstance(req, ImageRequest):
            req = replace(req, first_frame=None)  # canonical view is req.references
        original = media_v2.request_fingerprint(req)
        async with self.pool.reserve_media_trial(account, req, scope) as current:
            def guard() -> None:
                if not current() or self._binding() is not binding or media_v2.request_fingerprint(req) != original:
                    raise AccountUnavailable(category="media_trial_unavailable")

            async with asyncio.timeout(22), self._open(account) as tab:
                await media_v2.navigate_clean(tab, guard)
                basis = await binding.inspect_trial(tab, req)
                guard()
                if not isinstance(basis, Basis) or basis != await binding.basis(tab):
                    raise AccountUnavailable(category="model_unverified")
                guard()
        plan = _Plan(account.id, scope, basis, req, sample, original, time.monotonic() + _PLAN_TTL)
        plan_id = secrets.token_urlsafe(32)
        self._pending, self._approval = (plan_id, plan), None
        return {"plan_id": plan_id, "account_id": account.id, "model": req.model, "combination": sample.public(),
                "duration_source": getattr(req, "duration_source", None),
                "prompt_sha256": hashlib.sha256(req.prompt.encode()).hexdigest(),
                "reference_sha256": [r.sha256 for r in refs], "max_jobs": 1, "automatic_retries": 0,
                "expires_in_seconds": _PLAN_TTL}

    def approve(self, plan_id: str, *, approved_max_jobs: int) -> str:
        self._binding()
        pending = self._pending
        if (pending is None or not secrets.compare_digest(pending[0], plan_id)
                or pending[1].expires < time.monotonic()
                or type(approved_max_jobs) is not int or approved_max_jobs != 1):
            raise Conflict("No current approval for one exact media verification job.", code="media_trial_unapproved")
        ticket = secrets.token_urlsafe(32)
        self._approval, self._pending = (ticket, pending[1]), None
        return ticket

    def execute(self, ticket: str) -> Task:
        binding = self._binding()
        approved = self._approval
        if (approved is None or not secrets.compare_digest(ticket, approved[0])
                or approved[1].expires < time.monotonic()):
            raise Conflict("Media verification authorization expired or used.", code="media_trial_unapproved")
        self._approval = None
        plan = approved[1]
        kind = "image" if isinstance(plan.req, ImageRequest) else "video"
        request = {"model": plan.req.model, "size": plan.req.size, "duration": plan.sample.duration,
                   "requested_duration": plan.sample.duration,
                   "duration_source": getattr(plan.req, "duration_source", None),
                   "scope": self._scope, "verification_trial": True, "private_output": True,
                   "input_manifest": [{"order": i, "kind": r.kind, "role": r.role, "sha256": r.sha256}
                                      for i, r in enumerate(plan.req.references)]}

        async def runner(_):
            return await self._run(plan, binding, task)

        # The existing TaskManager supplies the durable reservation. No separate queue.
        task = self.tasks.submit(kind, request, runner, idempotency_key="bootstrap:" + ticket)
        return task

    async def _run(self, plan: _Plan, binding: TrialBinding, task: Task) -> dict:
        account = self.pool.get(plan.account_id)
        if account is None:
            raise AccountUnavailable(category="media_trial_unavailable")
        accepted_id: str | None = None
        dispatched = False
        guard_seen = False

        def accepted(remote_ref: str, principal: str) -> None:
            nonlocal accepted_id
            if (not guard_seen or not _ID.fullmatch(remote_ref) or principal != plan.basis.principal
                    or accepted_id not in (None, remote_ref)):
                raise ValueError("invalid trial task identity")
            note_media_phase(remoteRef=remote_ref, principalProof=principal,
                             correlation="verified", correlationReason=None)
            accepted_id = remote_ref

        async with self.pool.reserve_media_trial(account, plan.req, plan.scope) as current:
            def guard() -> None:
                if (not current() or time.monotonic() >= plan.expires or self._binding() is not binding
                        or media_v2.request_fingerprint(plan.req) != plan.fingerprint):
                    raise AccountUnavailable(category="media_trial_unavailable")

            def final_guard() -> None:
                nonlocal guard_seen
                if guard_seen:
                    raise ValueError("repeated trial submit")
                guard()
                guard_seen = True

            try:
                guard()
                async with self._open(account) as tab:
                    async with asyncio.timeout(min(180, max(0, plan.expires - time.monotonic()))):
                        await media_v2.navigate_clean(tab, guard)
                        if plan.basis != await binding.inspect_trial(tab, plan.req):
                            raise AccountUnavailable(category="model_unverified")
                        selected = await media_v2.prepare_selection(binding, tab, plan.req, guard)
                        guard()
                        if plan.basis != await binding.basis(tab):
                            raise AccountUnavailable(category="model_unverified")
                        guard()
                    note_media_phase(accountId=account.id, verificationKind="operator_bootstrap")
                    media_v2.write_dispatch_receipt(plan.req, selected, private_trial=True)
                    dispatched = True
                    result = await asyncio.wait_for(
                        binding.submit_trial_once(tab, selected, plan.req, plan.basis, final_guard, accepted),
                        min(plan.req.timeout, 1800),
                    )
                    if (not isinstance(result, ProviderResult) or accepted_id is None
                            or result.remote_ref != accepted_id or result.basis != plan.basis
                            or not _ID.fullmatch(result.result_ref)):
                        raise ValueError("unverified trial output identity")
                    note_media_phase(providerResultRef=result.result_ref)
                    output = await verify_output(task, self.media, result.media)
                    if current() and self._binding() is binding:
                        self.driver.verified_trials._record(
                            binding, account.id, plan.scope, plan.basis, plan.sample, task)
                    return output
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                if task.execution.get("phase") == "output_rejected" and isinstance(exc, Muse2APIError):
                    raise
                if dispatched:
                    failure = UpstreamTimeout("Media verification response is uncertain. Do not replay.",
                                              code="media_submission_unknown")
                    failure.retryable = False
                    raise failure from None
                if isinstance(exc, Muse2APIError):
                    raise
                raise AccountUnavailable(category="media_trial_unavailable") from None
