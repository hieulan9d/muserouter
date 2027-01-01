"""Account pool: scheduling, per-account concurrency limits, health state and failover.

Usage::

    async with pool.lease(exclude={...}, hint=conversation_key) as lease:
        ... use lease.account ...
        lease.fail(exc)   # optional; success is recorded automatically otherwise
"""

from __future__ import annotations

import asyncio
import itertools
import logging
import math
import re
import secrets
import time
import types
from collections import defaultdict
from collections.abc import AsyncGenerator, AsyncIterator, Callable, Iterable, Iterator
from contextlib import AbstractAsyncContextManager, contextmanager
from functools import wraps
from typing import TYPE_CHECKING, Any, Protocol, TypeVar, cast

from ..errors import (
    AccountUnavailable,
    Conflict,
    NoAccountAvailable,
    NotFound,
    UpstreamAuthError,
    UpstreamQuotaError,
    UpstreamTimeout,
)
from .media import MEDIA_MODELS, VIDEO, MediaDescriptor, MediaEvidence, active_media_lease
from .media import kind_blocked_until as _kind_blocked_until
from .model import VIDEO_HOLD_BUFFER_S, VIDEO_HOLD_MAX_S, VIDEO_WINDOW_S, Account, AccountStatus
from .store import AccountStore

if TYPE_CHECKING:
    from ..drivers.base import ImageRequest, VideoRequest

log = logging.getLogger(__name__)

WAKE_BLOCK_KIND = "video"
WAKE_BLOCK_SECONDS = 600
"""How long an account whose VM wake was not confirmed is skipped for video: a video
on a VM that is not RUNNING stalls for minutes."""

VIDEO_HOLD_FIRST_CHECK_S = 300.0
"""How soon Muse is asked after a quota error that did not say when the window ends."""
_MAX_VIDEO_TIMES = 100
_DAILY_RE = re.compile(r"\bdaily\b|\btoday\b|hàng\s+ngày|hằng\s+ngày|trong\s+ngày|hôm\s+nay", re.IGNORECASE)
WEEKLY_RE = re.compile(r"weekly|7[- ]days?\b|7\s+ngày|(?:giới\s+hạn|hàng|hằng)\s+tuần", re.IGNORECASE)


def is_quota_error(error: BaseException | None) -> bool:
    return error is not None and (
        isinstance(error, UpstreamQuotaError)
        or getattr(error, "code", None) == "upstream_quota_exhausted"
        or isinstance(error.__cause__, UpstreamQuotaError))


def _explicit_reset(error: BaseException) -> float | None:
    return getattr(error, "cooldown_until", None) or getattr(error.__cause__, "cooldown_until", None)


def is_video_quota_error(error: BaseException | None, kind: str | None) -> bool:
    """Whether the 7-day video allowance is what ran out (not chat, images or a daily limit)."""
    if error is None or not is_quota_error(error):
        return False
    code = str(getattr(error, "provider_code", None)
               or getattr(error.__cause__, "provider_code", None) or "").lower()
    if getattr(error, "image_only", False):
        return False
    if "video" in code:  # includes video_daily_budget_exhausted, Muse's name for the 7-day limit
        return True
    text = f"{code.replace('_', ' ')} {error} {getattr(error, 'muse_message', None) or ''}"
    if _DAILY_RE.search(text) and not WEEKLY_RE.search(text):
        return False
    # Chat has a weekly limit too, so without a known kind Muse has to name videos.
    return kind == "video" or (kind is None and "week" in code and "video" in text.lower())


def known_recovery(acc: Account, now: float) -> float | None:
    """The end of the window as last told by Muse in chat, while it is still ahead."""
    record = acc.meta.get("video_recovery")
    if not isinstance(record, dict) or not record.get("found"):
        return None
    value = record.get("recover_at")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if now < value <= now + VIDEO_WINDOW_S + 3600 else None


def local_video_times(acc: Account, now: float) -> list[float]:
    """When this router made a video on the account, within the last 7 days."""
    times = acc.meta.get("video_success_at")
    if not isinstance(times, list):
        return []
    return sorted(float(t) for t in times if isinstance(t, (int, float)) and now - VIDEO_WINDOW_S < t <= now)


def note_wake(acc: Account, session_meta: dict[str, Any]) -> None:
    """Apply the VM wake outcome of one session renewal (``session_meta`` is that
    renewal's ``SessionInfo.meta``) through the per-kind block in
    ``meta["kind_blocked_until"]``: an unconfirmed wake blocks video for
    ``WAKE_BLOCK_SECONDS``; a confirmed one lifts that block again, but never a
    longer block set for another reason."""
    ok = session_meta.get("vm_wake_ok")
    if ok is None:  # no wake attempted this time
        return
    now = time.time()
    raw_blocks = acc.meta.get("kind_blocked_until")
    if isinstance(raw_blocks, dict):
        blocks = {
            kind: until
            for kind, until in cast(dict[str, Any], raw_blocks).items()
            if until > now
        }
    else:
        blocks = {}
    ours = acc.meta.pop("wake_blocked_until", None)
    if not ok:
        until = now + WAKE_BLOCK_SECONDS
        if blocks.get(WAKE_BLOCK_KIND, 0.0) < until:
            blocks[WAKE_BLOCK_KIND] = until
            acc.meta["wake_blocked_until"] = until
            log.warning("account %s vm wake not confirmed (state %s); no video on it for %ds",
                        acc.id, session_meta.get("vm_state_after"), WAKE_BLOCK_SECONDS)
    elif ours is not None and blocks.get(WAKE_BLOCK_KIND) == ours:
        del blocks[WAKE_BLOCK_KIND]
    acc.meta["kind_blocked_until"] = blocks


# ---------------------------------------------------------------- strategies
class Strategy(Protocol):
    def choose(self, candidates: list[Account], hint: str | None) -> Account: ...


class RoundRobinStrategy:
    def __init__(self) -> None:
        self._counter = itertools.count()

    def choose(self, candidates: list[Account], hint: str | None = None) -> Account:
        _ = hint
        ordered = sorted(candidates, key=lambda a: a.id)
        return ordered[next(self._counter) % len(ordered)]


class LRUStrategy:
    def choose(self, candidates: list[Account], hint: str | None = None) -> Account:
        _ = hint
        return min(candidates, key=lambda a: a.last_used_at)


class AffinityStrategy:
    """Sticks a hint (e.g. conversation id / user id) to the account that served it last,
    so a driver can reuse warm browser tabs or upstream threads. Falls back to LRU."""

    def __init__(self, max_entries: int = 4096) -> None:
        self._map: dict[str, str] = {}
        self._max = max_entries
        self._fallback = LRUStrategy()

    def choose(self, candidates: list[Account], hint: str | None) -> Account:
        if hint and (acc_id := self._map.get(hint)):
            for acc in candidates:
                if acc.id == acc_id:
                    return acc
        acc = self._fallback.choose(candidates, hint)
        if hint:
            if len(self._map) >= self._max:
                self._map.pop(next(iter(self._map)))
            self._map[hint] = acc.id
        return acc


STRATEGIES: dict[str, type] = {
    "round_robin": RoundRobinStrategy,
    "lru": LRUStrategy,
    "affinity": AffinityStrategy,
}


# ---------------------------------------------------------------- lease
class Lease:
    def __init__(self, account: Account) -> None:
        self.account = account
        self.error: BaseException | None = None

    def fail(self, exc: BaseException) -> None:
        self.error = exc


# ---------------------------------------------------------------- pool
_T = TypeVar("_T")


class _AsyncContextManager(AbstractAsyncContextManager[_T]):
    """Compact async-context-manager decorator (stdlib-compatible semantics)."""

    def __init__(self, func: Callable[..., AsyncIterator[_T]], args: tuple[Any, ...],
                 kwargs: dict[str, Any]) -> None:
        self._func = func
        self._args = args
        self._kwargs = kwargs
        self._agen: AsyncGenerator[_T, Any] | None = None

    async def __aenter__(self) -> _T:
        agen = self._func(*self._args, **self._kwargs)
        self._agen = cast(AsyncGenerator[_T, Any], agen)
        return await self._agen.__anext__()

    async def __aexit__(self, typ: type[BaseException] | None,
                        value: BaseException | None,
                        traceback: types.TracebackType | None) -> bool:
        if self._agen is None:
            return False
        try:
            if typ is not None:
                await self._agen.athrow(cast(BaseException, value))
            else:
                await self._agen.__anext__()
        except StopAsyncIteration:
            return False
        except BaseException as exc:
            if typ is not None and issubclass(typ, type(exc)):
                return False
            raise
        return False


def _asynccontextmanager(
    func: Callable[..., AsyncIterator[_T]],
) -> Callable[..., _AsyncContextManager[_T]]:
    @wraps(func)
    def helper(*args: Any, **kwargs: Any) -> _AsyncContextManager[_T]:
        return _AsyncContextManager(func, args, kwargs)

    return helper


from .readiness import (  # noqa: E402
    FAIR_AFTER,
    GENERATED_SECONDS,
    HEALTHY_SECONDS,
    RETRY_DELAYS,
    Readiness,
    account_scope,
    safe_evidence,
)


class AccountPool:
    def __init__(
        self,
        store: AccountStore,
        *,
        strategy: str = "lru",
        max_concurrency: int = 1,
        cooldown: float = 120.0,
        acquire_timeout: float = 60.0,
        monotonic: Callable[[], float] = time.monotonic,
        wall_time: Callable[[], float] = time.time,
    ) -> None:
        self.monotonic = monotonic
        self.wall_time = wall_time
        self._renewing: set[str] = set()
        self._customer_waiters = 0
        self._success_tickets: dict[str, tuple] = {}
        self.store = store
        self.strategy: Strategy = STRATEGIES[strategy]()
        self.max_concurrency = max(1, max_concurrency)
        self.cooldown = cooldown
        self.acquire_timeout = acquire_timeout
        self._accounts: dict[str, Account] = {}
        self._inflight: dict[str, int] = defaultdict(int)
        self._cond = asyncio.Condition()
        self.on_error: Callable[[Account, BaseException], None] | None = None
        self.readiness_enabled = False
        self.readiness_scope = account_scope
        self.login_pending: Callable[[str], bool] = lambda _: False
        # Accounts kept for Muse Edit customers: no pooled work may run on them.
        self.reserved: Callable[[str], bool] = lambda _: False
        self._readiness: dict[str, Readiness] = {}
        self._probing: set[str] = set()
        self._operator_trial = False
        # Turned on where video_recovery_loop runs: only it can end a hold
        # (``Account.video_hold``). Without it a quota error is a plain cooldown.
        self.video_holds = False
        # Only an explicitly opted-in caller can request a second probe slot.
        self.probe_limit = 1
        self.next_probe_scale_at: float | None = None
        # One long video per pool in addition to normal global/per-account
        # constraints. Acquire this lane before reserving any account.
        self._long_video_lane = asyncio.Semaphore(1)

    def readiness(self, account: Account) -> Readiness:
        scope = self.readiness_scope(account)
        if self.login_pending(account.id):
            # Do not publish stale verified state while reauthentication is pending.
            return Readiness(account=account, scope=scope, deferred_reason="login",
                             monotonic=self.monotonic, wall_time=self.wall_time)
        row = self._readiness.get(account.id)
        if row is not None and row.account is account and row.scope == scope:
            return row
        # A replaced account (including a replaced cookie/proxy in place) can
        # never inherit a prior confirmation, outstanding grant or retry delay.
        item = Readiness(account=account, scope=scope, new_session=row is not None,
                         monotonic=self.monotonic, wall_time=self.wall_time,
                         next_monotonic=self.monotonic(), next_probe_at=self.wall_time(),
                         paused=bool(row and row.paused))
        if self.get(account.id) is account:
            self._readiness[account.id] = item
        return item

    def _eligible(self, account: Account, now: float) -> bool:
        if self.login_pending(account.id) or self.reserved(account.id):
            return False
        if not self.readiness_enabled:
            return True
        row = self.readiness(account)
        return row.state == "eligible" and row.fresh()

    def update_probe_limit(self, *, adaptive: bool, cpu_percent: float, ram_percent: float,
                           customer_waiters: int, free_slots: int) -> int:
        """Sample before dispatch, counting free customer lanes before probe reservations.

        Require 16 continuous seconds with at least four competing due accounts.
        Pressure immediately stops expansion; existing work is never cancelled.
        Keep one customer lane free in the two-slot mode, and narrow with a
        separate low watermark rather than oscillating on every completion.
        """
        if (not adaptive or customer_waiters or self._customer_waiters or free_slots < 3
                or not 0 <= cpu_percent < 70 or not 0 <= ram_percent < 70
                or sum(a.enabled for a in self._accounts.values()) <= 19):
            self.probe_limit, self.next_probe_scale_at = 1, None
            return self.probe_limit
        backlog = sum(not self.maintenance_pending(a.id) and not self._inflight.get(a.id)
                      and not self.login_pending(a.id) for a in self.due_probes())
        now = self.monotonic()
        if self.probe_limit == 2:
            if backlog + len(self._probing) < 2:
                self.probe_limit = 1
        elif backlog < 4:
            self.next_probe_scale_at = None
        elif self.next_probe_scale_at is None:
            self.next_probe_scale_at = now + 16
        elif now >= self.next_probe_scale_at:
            self.probe_limit, self.next_probe_scale_at = 2, None
        return self.probe_limit

    def _spread(self, account: Account, seconds: int, now: float) -> float:
        """Resolve colliding healthy deadlines; never delay or reschedule a failure.

        Keep naturally staggered completions unchanged. For a synchronized
        cohort, space up to 100 renewals across the preceding minute, without
        extending the lifetime of any evidence.
        """
        # Keep the same grid while accounts are being imported one by one.
        slot = 60 / max(len(self._accounts), 100)
        occupied = {round((now + seconds - row.next_monotonic) / slot)
                    for key, row in self._readiness.items()
                    if key != account.id and row.next_monotonic is not None
                    and row.state == "eligible" and not row.paused and not row.manual}
        offset = next(i for i in range(len(self._accounts)) if i not in occupied)
        return seconds - slot * offset

    def probe_status(self, account: Account, *, video_candidates: set[str] | None = None) -> dict:
        """Single administrative projection: readiness, occupancy, and scheduling are distinct."""
        now = self.wall_time()
        row = self.readiness(account)
        result = row.public()
        if video_candidates is None:
            video_candidates = {a.id for a in self._candidates((), "video")[0]}
        inflight = self._inflight.get(account.id, 0)
        blocked = _kind_blocked_until(account, "video") > now and account.id not in video_candidates
        result.update(video_ready=account.id in video_candidates, video_blocked=blocked,
                      inflight=inflight, busy=bool(inflight), manual=row.manual,
                      edit_reserved=self.reserved(account.id),
                      probing=account.id in self._probing and not self._operator_trial,
                      expired=row.checked_monotonic is not None and not result["fresh"],
                      overdue=bool(account.enabled and not row.paused and not inflight and result["overdue"]),
                      history=list(row.history))
        if row.next_monotonic is not None:
            # Convert monotonic time at observation, including after a wall-clock adjustment.
            result["next_probe_at"] = now + row.next_monotonic - self.monotonic()
        return result

    def due_probes(self) -> list[Account]:
        now = self.monotonic()
        due = []
        for account in self.all():
            if not account.enabled:
                continue
            row = self.readiness(account)
            when = row.next_monotonic if row.next_monotonic is not None else now
            if row.paused or row.probing or when > now or self.login_pending(account.id):
                continue
            # Aging moves a long overdue item ahead of all new arrivals,
            # including operators clicking repeatedly on a different account.
            rank = (-1 if now - when >= FAIR_AFTER else 0 if row.manual or row.new_session
                    else 1 if row.checked_at is None else 2 if row.failures else 3)
            due.append((rank, when, account.id, account))
        return [item[-1] for item in sorted(due)]

    async def defer_probes(self, accounts: list[Account], reason: str) -> None:
        async with self._cond:
            for account in accounts:
                if self.get(account.id) is not account or not account.enabled:
                    continue
                row = self.readiness(account)
                if not row.paused and not row.probing and (row.next_monotonic or 0) <= self.monotonic():
                    row.defer(reason if reason in ("ram", "cpu", "customers", "capacity", "probe_busy") else "capacity")

    async def request_probe(self, account: Account) -> bool:
        async with self._cond:
            if (self.get(account.id) is not account or not account.enabled
                    or self.login_pending(account.id) or account.id in self._probing):
                return False
            row = self.readiness(account)
            if row.paused or row.manual:
                return False
            row.manual = True
            row.event("scheduled")
            row.next_monotonic = min(self.monotonic(), row.next_monotonic) if row.next_monotonic is not None else self.monotonic()
            row.next_probe_at = min(self.wall_time(), row.next_probe_at) if row.next_probe_at is not None else self.wall_time()
            self._cond.notify_all()
            return True

    async def set_probe_paused(self, account: Account, paused: bool) -> bool:
        async with self._cond:
            if self.get(account.id) is not account or self.login_pending(account.id):
                return False
            row = self.readiness(account)
            if row.paused == paused:
                return False
            # Invalidate running probe and success tickets, even if unpaused
            # before their callbacks run (object identity is an epoch).
            from dataclasses import replace
            self._readiness[account.id] = replace(
                row, paused=paused, manual=not paused, deferred_reason=None,
                probing=False,
                next_monotonic=row.next_monotonic if paused else self.monotonic(),
                next_probe_at=row.next_probe_at if paused else self.wall_time(),
            )
            self._readiness[account.id].event("paused" if paused else "resumed")
            self._cond.notify_all()
            return True

    def maintenance_pending(self, account_id: str) -> bool:
        return account_id in self._probing or account_id in self._renewing

    def maintenance_allowed(self, account: Account, *, automatic: bool = True) -> bool:
        return (self.get(account.id) is account and (account.enabled or not automatic)
                and not self.login_pending(account.id) and not self.maintenance_pending(account.id)
                and not self._inflight.get(account.id) and not self._customer_waiters
                and (not automatic or not self.readiness(account).paused))

    def can_spare(self, account: Account) -> bool:
        """Idle and healthy, and a customer arriving meanwhile would find another account."""
        free = self._candidates(())[0]
        others = any(a.enabled and a.id != account.id and a.status != AccountStatus.INVALID
                     for a in self._accounts.values())
        return (account in free and self.maintenance_allowed(account)
                and (len(free) > 1 or not others))

    @_asynccontextmanager
    async def reserve_renewal(self, account: Account, *, automatic: bool = True) -> AsyncIterator[bool]:
        # Preserve the explicit admin renewal for disabled accounts. It may
        # refresh cookies, but it does not make the account eligible or enable probes.
        async with self._cond:
            allowed = self.maintenance_allowed(account, automatic=automatic)
            if allowed:
                self._renewing.add(account.id)
        try:
            yield allowed
        finally:
            if allowed:
                async with self._cond:
                    self._renewing.discard(account.id)
                    self._cond.notify_all()

    def _media_eligible(self, account: Account, model: str) -> bool:
        now = self.wall_time()
        kind = "video" if model == VIDEO else "image"
        return (model in MEDIA_MODELS and self.readiness_enabled
                and self.get(account.id) is account and account.is_available(now)
                and _kind_blocked_until(account, kind) <= now and self._eligible(account, now)
                and self.readiness(account).probe_fresh())

    def media_available(self, model: str) -> bool:
        """Catalog visibility is not permission to use arbitrary combinations."""
        return any(self._media_eligible(a, model) and self.readiness(a).media.grants(model)
                   for a in self.all())

    def supports_media(self, account: Account, req: ImageRequest | VideoRequest) -> bool:
        return self._media_eligible(account, req.model) and self.readiness(account).media.supports(req)

    def preflight_media(self, model: str, duration: int | None, ratio: str | None,
                        refs: tuple[MediaDescriptor, ...]) -> dict[str, Any]:
        """No outbound requests or reservation. Evidence must come from one eligible account."""
        matches: list[float] = []
        observed: list[float] = []
        for account in self.all():
            if not self._media_eligible(account, model):
                continue
            row = self.readiness(account)
            grants = row.media.grants(model)
            if not grants or row.checked_at is None:
                continue
            observed.append(row.checked_at)
            if any(c.accepts_descriptors(model, duration, ratio, refs) for c in grants):
                matches.append(row.checked_at)
        if matches:
            return {"state": "ready", "checked_at": max(matches)}
        if observed:
            return {"state": "unavailable", "reason": "combination_unsupported",
                    "checked_at": max(observed)}
        availability = self.availability("video" if model == VIDEO else "image")
        if availability["state"] != "ready":
            return availability
        return {"state": "unknown", "reason": "model_unverified"}

    def require_media_ready(self, req: ImageRequest | VideoRequest) -> None:
        if not any(self.supports_media(a, req) for a in self.all()):
            kind = "video" if req.model == VIDEO else "image"
            self.require_ready(kind)
            raise AccountUnavailable(category="model_unverified")

    @_asynccontextmanager
    async def _media_limit(self, req: ImageRequest | VideoRequest | None) -> AsyncIterator[None]:
        seconds = getattr(req, "duration", None)
        # Auto may also produce a long video. Keep the queue conservative
        # without substituting a number in the provider request.
        if req is None or req.model != VIDEO or (seconds is not None and seconds <= 10):
            yield
            return
        try:
            await asyncio.wait_for(self._long_video_lane.acquire(), timeout=self.acquire_timeout)
        except TimeoutError:
            raise NoAccountAvailable("long video lane is busy; no request dispatched") from None
        try:
            yield
        finally:
            self._long_video_lane.release()

    @contextmanager
    def _media_authorization(self, acc: Account, req: ImageRequest | VideoRequest | None) -> Iterator[None]:
        if req is None:
            yield
            return
        scope = self.readiness_scope(acc)
        epoch = self.readiness(acc).epoch
        active = True

        def authorized(account: Account, request: ImageRequest | VideoRequest) -> bool:
            return (active and account is acc and request is req
                    and self.readiness_scope(acc) == scope and self.readiness(acc).epoch is epoch
                    and self.supports_media(acc, req))

        token = active_media_lease.set(authorized)
        try:
            yield
        finally:
            active = False
            active_media_lease.reset(token)

    def availability(self, kind: str | None = None) -> dict:
        now=self.wall_time()
        blocked=self._kind_blocked(kind, now)
        eligible=[a for a in self.all() if a.id not in blocked and a.enabled and a.is_available(now) and self._eligible(a,now)]
        if eligible or not self.readiness_enabled:
            return {"state":"ready"}
        rows=[self.readiness(a) for a in self.all() if a.enabled]
        fresh=[r for r in rows if r.fresh()]
        definitive=not rows or (len(rows)==len(fresh) and all(
            r.state in ("signed_out","challenge","profile_required") for r in fresh))
        reasons={r.reason for r in fresh if r.reason}
        reason="account" if definitive else (next(iter(reasons)) if len(reasons)==1 else "unknown")
        if definitive and fresh and all(r.state == "profile_required" for r in fresh):
            reason = "profile_required"
        due=[r.next_monotonic for r in rows if r.next_monotonic is not None]
        return {"state":"unavailable" if definitive else "unknown", "reason":reason,
                "retry_after_seconds":max(5,round(min(due)-self.monotonic())) if due else 5}

    def require_ready(self, kind: str | None = None) -> None:
        if self.readiness_enabled and self.availability(kind)["state"] != "ready":
            from ..errors import AccountUnavailable
            raise AccountUnavailable(category=str(self.availability(kind).get("reason") or "unknown"))

    @_asynccontextmanager
    async def reserve_probe(self, account: Account) -> AsyncIterator[bool]:
        async with self._cond:
            row = self.readiness(account)
            allowed = False
            if (account.enabled and self.get(account.id) is account and not row.paused
                    and (row.next_monotonic is None or row.next_monotonic <= self.monotonic())):
                if self.login_pending(account.id):
                    row.defer("login")
                elif account.id in self._renewing:
                    row.defer("renewal")
                elif self._inflight.get(account.id):
                    row.defer("busy")
                elif (account.id in self._probing or self._operator_trial
                      or len(self._probing) >= self.probe_limit):
                    if not row.probing:
                        row.defer("probe_busy")
                elif self._customer_waiters:
                    row.defer("customers")
                else:
                    self._probing.add(account.id)
                    row.probing, row.deferred_reason = True, None
                    row.event("checking")
                    allowed = True
        try:
            yield allowed
        finally:
            if allowed:
                async with self._cond:
                    row.probing = False
                    self._probing.discard(account.id)
                    self._cond.notify_all()

    @_asynccontextmanager
    async def reserve_media_trial(self, account: Account, req: ImageRequest | VideoRequest,
                                  scope: str) -> AsyncIterator[Callable[[], bool]]:
        """Private operator lane: no failover, account mutation, or unverified lease token."""
        current = False
        epoch = self.readiness(account).epoch

        def still_current() -> bool:
            return (current and self.readiness(account).epoch is epoch and self._media_eligible(account, req.model)
                    and self.readiness_scope(account) == scope)

        async with self._media_limit(req):
            async with self._cond:
                if (not self._media_eligible(account, req.model) or self.readiness(account).epoch is not epoch
                        or self.readiness_scope(account) != scope
                        or self._probing or self._renewing or any(self._inflight.values())):
                    raise AccountUnavailable(category="media_trial_unavailable")
                self._probing.add(account.id)
                current = self._operator_trial = True
            try:
                yield still_current
            finally:
                current = False
                async with self._cond:
                    self._operator_trial = False
                    self._probing.discard(account.id)
                    self._cond.notify_all()

    async def record_readiness(self, account: Account, state: str, reason: str | None, scope: str,
                               evidence: dict | None = None, *, expected: Readiness | None = None,
                               duration_ms: int | None = None) -> bool:
        async with self._cond:
            if (not account.enabled or self.login_pending(account.id) or self.get(account.id) is not account
                    or self.readiness_scope(account) != scope):
                return False
            prior = self.readiness(account)
            if prior.paused or (expected is not None and prior is not expected):
                return False
            if state not in ("eligible", "unknown", "signed_out", "challenge", "profile_required"):
                state, reason = "unknown", "unknown"
            if reason not in (None, "network", "provider", "account", "profile_required", "unknown"):
                reason = "unknown"
            now, mono = self.wall_time(), self.monotonic()
            failures = 0 if state == "eligible" else prior.failures + 1
            delay = (self._spread(account, HEALTHY_SECONDS, mono) if not failures else
                     RETRY_DELAYS[min(failures, len(RETRY_DELAYS)) - 1])
            if state in ("signed_out", "challenge", "profile_required"):
                delay = RETRY_DELAYS[-1]
            recovered = now if not failures and prior.failures else prior.last_recovered_at
            diagnostics = safe_evidence(evidence or {})
            restore = (state == "eligible" and account.status == AccountStatus.INVALID
                       and self.readiness_enabled and all(diagnostics.get(k) is True for k in
                           ("same_origin", "new_thread_path", "target_visible", "target_editable"))
                       and not diagnostics.get("auth_ui") and not diagnostics.get("challenge_ui"))
            if restore:
                account.status = AccountStatus.COOLING if account.cooldown_until > now else AccountStatus.ACTIVE
                account.last_error = None
                account.sync_video_hold()
                recovered, scope = now, self.readiness_scope(account)
            media = (evidence or {}).get("_media")
            self._readiness[account.id] = Readiness(
                state, reason, now, now + delay, recovered, failures, account, scope,
                diagnostics, mono, mono + delay,
                media if state == "eligible" and isinstance(media, MediaEvidence) else MediaEvidence(),
                last_success_at=now if not failures else prior.last_success_at,
                last_duration_ms=duration_ms if duration_ms is not None else diagnostics.get("wait_ms"),
                monotonic=self.monotonic, wall_time=self.wall_time, history=prior.history, epoch=prior.epoch,
            )
            self._readiness[account.id].event(state, reason)
            self._cond.notify_all()
        if restore:
            await self.persist()
        return True

    def _generation_current(self, account: Account, scope: str, kind: str) -> bool:
        if (not self.readiness_enabled or kind not in ("video", "image")
                or self.get(account.id) is not account or not account.enabled
                or self.login_pending(account.id) or self.readiness_scope(account) != scope
                or account.status == AccountStatus.INVALID):
            return False
        row = self.readiness(account)
        return row.state == "eligible" and row.fresh() and not row.paused and not row.probing and not row.failures

    def issue_success_ticket(self, account: Account, scope: str, *, kind: str) -> str | None:
        """Pin an in-flight operation until its local artifact has been validated."""
        if (not self._inflight.get(account.id)
                or not self._generation_current(account, scope, kind)):
            return None
        now = self.monotonic()
        self._success_tickets = {k: v for k, v in self._success_tickets.items() if v[0] > now}
        if len(self._success_tickets) >= 256:
            return None
        token = secrets.token_hex(24)
        self._success_tickets[token] = (now + 120, self.readiness(account), kind)
        return token

    async def record_generation_success(self, account: Account, scope: str, *, kind: str,
                                        verified: bool, ticket: str | None = None) -> bool:
        """A fulfilled generation is session evidence, not a V2 model grant or quota reset."""
        async with self._cond:
            claim = self._success_tickets.pop(ticket, None) if ticket is not None else None
            if verified is not True or not self._generation_current(account, scope, kind):
                return False
            row = self.readiness(account)
            now, mono = self.wall_time(), self.monotonic()
            if ticket is not None:
                if not claim or claim[0] <= mono or claim[1] is not row or claim[2] != kind:
                    return False
            elif not self._inflight.get(account.id):
                return False
            row.last_success_at, row.generation_monotonic = now, mono
            row.event("generation")
            if not row.manual:
                delay = self._spread(account, GENERATED_SECONDS, mono)
                row.next_probe_at, row.next_monotonic = now + delay, mono + delay
                row.deferred_reason = None
            self._cond.notify_all()
            return True

    # ---- lifecycle / CRUD ----
    async def load(self) -> None:
        self._accounts = {a.id: a for a in await self.store.load()}
        log.info("loaded %d account(s)", len(self._accounts))
        if self.video_holds:
            self._adopt_video_holds()

    def _adopt_video_holds(self) -> None:
        """Accounts hidden by an older version have only a cooldown and an error text."""
        from .video_recovery import adopt_legacy_hold
        now = self.wall_time()
        for acc in self._accounts.values():
            if adopt_legacy_hold(acc, now):
                log.info("account %s: existing video quota cooldown is now a hold", acc.id)
            acc.sync_video_hold()

    async def drop_overdue_video_holds(self) -> list[str]:
        """Holds that nobody could confirm for a day end; a real error would hide again."""
        now = self.wall_time()
        async with self._cond:
            overdue = [a for a in self._accounts.values()
                       if a.video_hold is not None and now >= a.video_hold_deadline()]
            for acc in overdue:
                log.warning("account %s: video hold ends without a confirmation", acc.id)
                acc.clear_video_hold(now)
            if overdue:
                self._cond.notify_all()
        if overdue:
            await self.persist()
        return [a.id for a in overdue]

    async def persist(self) -> None:
        await self.store.save(list(self._accounts.values()))

    def all(self) -> list[Account]:
        return list(self._accounts.values())

    def get(self, account_id: str) -> Account | None:
        return self._accounts.get(account_id)

    async def upsert(self, account: Account) -> Account:
        async with self._cond:
            # A renewal, a new proxy or a new login says nothing about video quota.
            account.sync_video_hold()
            self._accounts[account.id] = account
            self.readiness(account)  # invalidate replaced or disabled sessions during a probe
            self._cond.notify_all()
        await self.persist()
        return account

    async def remove(self, account_id: str) -> bool:
        async with self._cond:
            removed = self._accounts.pop(account_id, None) is not None
            self._readiness.pop(account_id, None)
        if removed:
            await self.persist()
        return removed

    def is_busy(self, account_id: str) -> bool:
        return self._inflight.get(account_id, 0) > 0

    def stats(self) -> dict[str, int]:
        now = self.wall_time()
        return {
            "total": len(self._accounts),
            "available":sum(1 for a in self._accounts.values() if a.is_available(now) and self._eligible(a,now)),
            "configured_available":sum(1 for a in self._accounts.values() if a.is_available(now)),
            "verified_available":sum(1 for a in self._accounts.values() if self.readiness_enabled and a.is_available(now) and self._eligible(a,now)),
            "invalid": sum(1 for a in self._accounts.values() if a.status == AccountStatus.INVALID),
            "inflight": sum(self._inflight.values()),
        }

    # ---- scheduling ----
    def _kind_blocked(self, kind: str | None, now: float) -> set[str]:
        """Ids of accounts still blocked for ``kind`` (see ``note_wake``). Empty when
        every usable account is blocked: a block must never make the kind unusable
        altogether, so then everyone gets tried again."""
        if kind is None:
            return set()
        usable = [a for a in self._accounts.values()
                  if a.enabled and a.status != AccountStatus.INVALID]
        blocked = {a.id for a in usable if _kind_blocked_until(a, kind) > now}
        if kind == WAKE_BLOCK_KIND and len(blocked) == len(usable):
            # Only a matching, finite wake-owned marker is advisory. A
            # manually held or quota-blocked account cannot be unblocked.
            return {a.id for a in usable if not (a.meta.get("wake_blocked_until") ==
                    _kind_blocked_until(a, kind) < float("inf"))}
        return blocked

    def _candidates(
        self, exclude: Iterable[str], kind: str | None = None,
        *, media_request: ImageRequest | VideoRequest | None = None,
    ) -> tuple[list[Account], bool, float | None]:
        """Returns (free candidates, whether a usable account is merely busy, and the
        earliest time a cooling account comes back, if any)."""
        now = self.wall_time()
        excluded = set(exclude) | self._kind_blocked(kind, now)
        free: list[Account] = []
        busy = False
        back_at: float | None = None
        for acc in self._accounts.values():
            if acc.id in excluded or not acc.enabled or acc.status == AccountStatus.INVALID or not self._eligible(acc, now):
                continue
            if media_request is not None and not self.supports_media(acc, media_request):
                continue
            if not acc.is_available(now):  # cooling down
                # No clock brings a held account back, so waiting for it is futile.
                until = math.inf if acc.video_hold is not None else acc.cooldown_until
                back_at = until if back_at is None else min(back_at, until)
                continue
            if self.maintenance_pending(acc.id) or self._inflight[acc.id] >= self.max_concurrency:
                busy = True
                continue
            free.append(acc)
        return free, busy, back_at

    def has_alternative(self, exclude: Iterable[str], kind: str | None = None, *,
                        media_request: ImageRequest | VideoRequest | None = None) -> bool:
        """Busy accounts can free up, but do not route retries to cooling accounts."""
        now = self.wall_time()
        excluded = set(exclude) | self._kind_blocked(kind, now)
        return any(a.id not in excluded and a.is_available(now) and self._eligible(a,now)
                   and (media_request is None or self.supports_media(a, media_request))
                   for a in self._accounts.values())

    def _reserve(self, free: list[Account], hint: str | None) -> Account:
        top_priority = min(a.priority for a in free)
        tier = [a for a in free if a.priority == top_priority]
        acc = self.strategy.choose(tier, hint)
        self._inflight[acc.id] += 1
        acc.last_used_at = self.wall_time()
        return acc

    def _fail_fast(self, deadline: float, *, busy: bool, back_at: float | None) -> None:
        remaining = deadline - time.monotonic()
        back_in = None if back_at is None else back_at - self.wall_time()
        if not busy and back_in is None:
            message = "no usable account in pool"
            raise NoAccountAvailable(message)
        if remaining <= 0 or (back_in is not None and not busy and back_in > remaining):
            # Nothing frees up before the deadline; say why instead of waiting in vain.
            reason = "busy" if busy else "cooling down"
            message = f"all accounts are {reason}, try again later"
            raise NoAccountAvailable(message)

    def _next_wait(self, deadline: float, back_at: float | None) -> float:
        remaining = deadline - time.monotonic()
        back_in = None if back_at is None else back_at - self.wall_time()
        if back_in is None:
            return remaining
        return min(remaining, max(back_in, 0.05))

    async def acquire(
        self, *, exclude: Iterable[str] = (), hint: str | None = None, kind: str | None = None,
        media_request: ImageRequest | VideoRequest | None = None,
    ) -> Account:
        exclude = tuple(exclude)
        deadline = time.monotonic() + self.acquire_timeout
        async with self._cond:
            while True:
                free, busy, back_at = self._candidates(exclude, kind, media_request=media_request)
                if free:
                    return self._reserve(free, hint)
                self._fail_fast(deadline, busy=busy, back_at=back_at)
                # Wake on release, or when the soonest cooldown ends (nothing notifies that).
                wait = self._next_wait(deadline, back_at)
                self._customer_waiters += 1
                try:
                    await asyncio.wait_for(self._cond.wait(), timeout=wait)
                except TimeoutError:
                    continue
                finally:
                    self._customer_waiters -= 1

    async def release(self, account: Account, error: BaseException | None = None, *,
                      scope: str | None = None, epoch: object | None = None,
                      kind: str | None = None) -> None:
        async with self._cond:
            self._inflight[account.id] = max(0, self._inflight[account.id] - 1)
            # Re-login may replace the credentials in place while an older
            # request is outstanding. Its 401 must not quarantine the new login.
            if (not self.login_pending(account.id) and self.get(account.id) is account
                    and (scope is None or self.readiness_scope(account) == scope)
                    and (epoch is None or self.readiness(account).epoch is epoch)
                    and not isinstance(error, (asyncio.CancelledError, GeneratorExit))):
                self._apply_result(account, error)
                if self.video_holds:
                    self._note_video_result(account, error, kind)
                if error is not None and self.on_error is not None:
                    try:
                        self.on_error(account, error)
                    except Exception:  # a report must never fail the request
                        log.exception("could not report an error of account %s", account.id)
            self._cond.notify_all()
        await self.persist()

    def _note_video_result(self, acc: Account, error: BaseException | None, kind: str | None) -> None:
        now = self.wall_time()
        if error is None:
            if kind == "video":
                acc.meta["video_success_at"] = [*local_video_times(acc, now), now][-_MAX_VIDEO_TIMES:]
            return
        if not is_video_quota_error(error, kind):
            return
        explicit = _explicit_reset(error)
        recover_at, told_by = None, None
        if explicit is not None and explicit > now:
            recover_at, told_by = min(explicit, now + VIDEO_HOLD_MAX_S - VIDEO_HOLD_BUFFER_S), "error"
        elif (known := known_recovery(acc, now)) is not None:
            recover_at, told_by = known, "chat"
        elif (held := acc.hold_number("recover_at")) is not None and held > now:
            recover_at, told_by = held, str((acc.video_hold or {}).get("recover_source") or "guess")
        acc.set_video_hold(
            source="error", since=now, recover_at=recover_at, recover_source=told_by,
            next_check_at=(now + VIDEO_HOLD_FIRST_CHECK_S if recover_at is None
                           else recover_at + VIDEO_HOLD_BUFFER_S),
            reason=str(error),
        )
        log.warning("account %s is out of video quota: hidden, window ends %s", acc.id,
                    "unknown, asking Muse soon" if recover_at is None else f"{recover_at:.0f} ({told_by})")

    def _apply_result(self, acc: Account, error: BaseException | None) -> None:
        now = self.wall_time()
        if isinstance(error, AccountUnavailable):
            # A missing/stale media control is not an authentication failure.
            row = self.readiness(acc)
            if error.category == "profile_required":
                row.state = row.reason = "profile_required"
            row.media = MediaEvidence(temporary_error=True)
            row.next_monotonic = self.monotonic() + 15
            row.next_probe_at = now + 15
            return
        if error is None:
            acc.success_count += 1
            # A sibling request may have started before this account was quarantined.
            if (acc.status == AccountStatus.INVALID or acc.cooldown_until > now
                    or acc.video_hold is not None):
                return
            acc.last_error = None
            if acc.status == AccountStatus.COOLING:
                acc.status = AccountStatus.ACTIVE
                acc.cooldown_until = 0.0
            return
        acc.fail_count += 1
        if acc.status == AccountStatus.INVALID:
            return
        acc.last_error = str(error)[:500]
        if isinstance(error, UpstreamAuthError):
            acc.status = AccountStatus.INVALID
            log.warning("account %s marked invalid: %s", acc.id, error)
        elif is_quota_error(error):
            acc.status = AccountStatus.COOLING
            explicit_until = _explicit_reset(error)
            default_until = now + max(self.cooldown, 3600)
            acc.cooldown_until = max(acc.cooldown_until, explicit_until or default_until)
            log.warning("account %s out of quota, cooling down until %.0f", acc.id, acc.cooldown_until)
        elif isinstance(error, (UpstreamTimeout, TimeoutError, ConnectionError)) or getattr(error, "retryable", False):
            acc.status = AccountStatus.COOLING
            acc.cooldown_until = max(acc.cooldown_until, now + self.cooldown)
            log.warning("Account %s cooling for %.0fs (%s)", acc.id, acc.cooldown_until - now,
                        getattr(error, "code", type(error).__name__))

    @_asynccontextmanager
    async def lease(
        self, *, exclude: Iterable[str] = (), hint: str | None = None, kind: str | None = None,
        media_request: ImageRequest | VideoRequest | None = None,
    ) -> AsyncIterator[Lease]:
        async with self._media_limit(media_request):
            acc = await self.acquire(exclude=exclude, hint=hint, kind=kind, media_request=media_request)
            async with self._leased(acc, media_request, kind) as lease:
                yield lease

    @_asynccontextmanager
    async def _leased(self, acc: Account, req: ImageRequest | VideoRequest | None,
                      kind: str | None = None) -> AsyncIterator[Lease]:
        if kind is None and req is not None:
            kind = "video" if req.model == VIDEO else "image"
        lease = Lease(acc)
        scope = self.readiness_scope(acc)
        epoch = self.readiness(acc).epoch
        try:
            with self._media_authorization(acc, req):
                yield lease
        except (asyncio.CancelledError, GeneratorExit) as exc:
            # Cancellation is neither fresh success nor an account failure.
            lease.error = exc
            raise
        except BaseException as exc:
            lease.error = lease.error or exc
            raise
        finally:
            await self.release(acc, lease.error, scope=scope, epoch=epoch, kind=kind)

    @_asynccontextmanager
    async def lease_account(self, account_id: str, *, kind: str | None = None,
                            media_request: ImageRequest | VideoRequest | None = None) -> AsyncIterator[Lease]:
        """Lease one named account, even a disabled or cooling one: for testing it.
        The result counts towards its health exactly like a pooled request."""
        async with self._media_limit(media_request):
            async with self._cond:
                acc = self._accounts.get(account_id)
                if acc is None:
                    message = f"account '{account_id}' not found"
                    raise NotFound(message)
                if self.login_pending(account_id):
                    raise AccountUnavailable(category="account")
                if media_request is not None and not self.supports_media(acc, media_request):
                    raise AccountUnavailable(category="model_unverified")
                if self.maintenance_pending(acc.id) or self._inflight[acc.id] >= self.max_concurrency:
                    message = "the account is busy with other requests, try again later"
                    raise Conflict(message)
                self._inflight[acc.id] += 1
                acc.last_used_at = self.wall_time()
            async with self._leased(acc, media_request, kind) as lease:
                yield lease

