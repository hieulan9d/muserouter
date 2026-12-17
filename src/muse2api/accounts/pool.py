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
from .model import Account, AccountStatus
from .store import AccountStore

if TYPE_CHECKING:
    from ..drivers.base import ImageRequest, VideoRequest

log = logging.getLogger(__name__)

WAKE_BLOCK_KIND = "video"
WAKE_BLOCK_SECONDS = 600
"""How long an account whose VM wake was not confirmed is skipped for video: a video
on a VM that is not RUNNING stalls for minutes."""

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


from .readiness import FRESH_SECONDS, Readiness, account_scope


class AccountPool:
    def __init__(
        self,
        store: AccountStore,
        *,
        strategy: str = "lru",
        max_concurrency: int = 1,
        cooldown: float = 120.0,
        acquire_timeout: float = 60.0,
    ) -> None:
        self.store = store
        self.strategy: Strategy = STRATEGIES[strategy]()
        self.max_concurrency = max(1, max_concurrency)
        self.cooldown = cooldown
        self.acquire_timeout = acquire_timeout
        self._accounts: dict[str, Account] = {}
        self._inflight: dict[str, int] = defaultdict(int)
        self._cond = asyncio.Condition()
        self.readiness_enabled = False
        self.readiness_scope = account_scope
        self.login_pending: Callable[[str], bool] = lambda _: False
        self._readiness: dict[str, Readiness] = {}
        self._probing: set[str] = set()
        # One long video per pool in addition to normal global/per-account
        # constraints. Acquire this lane before reserving any account.
        self._long_video_lane = asyncio.Semaphore(1)

    def readiness(self, account: Account) -> Readiness:
        if self.login_pending(account.id):
            return Readiness()
        item = self._readiness.get(account.id)
        return item if item is not None and item.account is account and item.scope == self.readiness_scope(account) else Readiness()

    def _eligible(self, account: Account, now: float) -> bool:
        if self.login_pending(account.id):
            return False
        if not self.readiness_enabled:
            return True
        row = self.readiness(account)
        return (row.state == "eligible"
                and row.checked_monotonic is not None and 0 <= time.monotonic()-row.checked_monotonic < FRESH_SECONDS)

    def _media_eligible(self, account: Account, model: str) -> bool:
        now = time.time()
        kind = "video" if model == VIDEO else "image"
        return (model in MEDIA_MODELS and self.readiness_enabled
                and self.get(account.id) is account and account.is_available(now)
                and _kind_blocked_until(account, kind) <= now and self._eligible(account, now))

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
        except asyncio.TimeoutError:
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
        active = True

        def authorized(account: Account, request: ImageRequest | VideoRequest) -> bool:
            return (active and account is acc and request is req
                    and self.readiness_scope(acc) == scope and self.supports_media(acc, req))

        token = active_media_lease.set(authorized)
        try:
            yield
        finally:
            active = False
            active_media_lease.reset(token)

    def availability(self, kind: str | None = None) -> dict:
        now=time.time()
        blocked=self._kind_blocked(kind, now)
        eligible=[a for a in self.all() if a.id not in blocked and a.enabled and a.is_available(now) and self._eligible(a,now)]
        if eligible or not self.readiness_enabled:
            return {"state":"ready"}
        rows=[self.readiness(a) for a in self.all() if a.enabled]
        fresh=[r for r in rows if r.checked_monotonic is not None and time.monotonic()-r.checked_monotonic < FRESH_SECONDS]
        definitive=not rows or (len(rows)==len(fresh) and all(
            r.state in ("signed_out","challenge","profile_required") for r in fresh))
        reasons={r.reason for r in fresh if r.reason}
        reason="account" if definitive else (next(iter(reasons)) if len(reasons)==1 else "unknown")
        if definitive and fresh and all(r.state == "profile_required" for r in fresh):
            reason = "profile_required"
        due=[r.next_monotonic for r in rows if r.next_monotonic is not None]
        return {"state":"unavailable" if definitive else "unknown", "reason":reason,
                "retry_after_seconds":max(5,round(min(due)-time.monotonic())) if due else 5}

    def require_ready(self, kind: str | None = None) -> None:
        if self.readiness_enabled and self.availability(kind)["state"] != "ready":
            from ..errors import AccountUnavailable
            raise AccountUnavailable(category=str(self.availability(kind).get("reason") or "unknown"))

    @_asynccontextmanager
    async def reserve_probe(self, account: Account) -> AsyncIterator[bool]:
        async with self._cond:
            row=self.readiness(account)
            allowed=(account.enabled and not self.login_pending(account.id) and self._accounts.get(account.id) is account
                     and not self._probing and not any(self._inflight.values())
                     and (row.next_monotonic is None or row.next_monotonic <= time.monotonic()))
            if allowed:
                self._probing.add(account.id)
        try:
            yield allowed
        finally:
            if allowed:
                async with self._cond:
                    self._probing.discard(account.id)
                    self._cond.notify_all()

    @_asynccontextmanager
    async def reserve_media_trial(self, account: Account, req: ImageRequest | VideoRequest,
                                  scope: str) -> AsyncIterator[Callable[[], bool]]:
        """Private operator lane: no failover, account mutation, or unverified lease token."""
        current = False

        def still_current() -> bool:
            return (current and self._media_eligible(account, req.model)
                    and self.readiness_scope(account) == scope)

        async with self._media_limit(req):
            async with self._cond:
                if (not self._media_eligible(account, req.model)
                        or self.readiness_scope(account) != scope
                        or self._probing or any(self._inflight.values())):
                    raise AccountUnavailable(category="media_trial_unavailable")
                self._probing.add(account.id)
                current = True
            try:
                yield still_current
            finally:
                current = False
                async with self._cond:
                    self._probing.discard(account.id)
                    self._cond.notify_all()

    async def record_readiness(self, account: Account, state: str, reason: str | None, scope: str, evidence: dict | None = None) -> None:
        async with self._cond:
            if (self.login_pending(account.id) or self._accounts.get(account.id) is not account
                    or self.readiness_scope(account) != scope):
                return
            prior=self.readiness(account)
            now=time.time()
            failures=0 if state=="eligible" else prior.failures+1
            delay=240 if not failures else min(240,15*2**min(failures-1,4))
            mono=time.monotonic()
            due=now+delay
            recovered=now if state=="eligible" and prior.failures else prior.last_recovered_at
            # Only a fresh isolated browser check on this exact cookie set can
            # recover a previously rejected session. Keep quota blocks intact.
            restore = (state == "eligible" and account.enabled and account.status == AccountStatus.INVALID
                       and self.readiness_enabled and evidence is not None
                       and all(evidence.get(k) is True for k in
                               ("same_origin","new_thread_path","target_visible","target_editable"))
                       and not evidence.get("auth_ui") and not evidence.get("challenge_ui"))
            if restore:
                account.status = AccountStatus.COOLING if account.cooldown_until > now else AccountStatus.ACTIVE
                account.last_error = None
                recovered = now
                scope = self.readiness_scope(account)
            diagnostics = dict(evidence or {})
            media = diagnostics.pop("_media", None)
            self._readiness[account.id] = Readiness(
                state, reason, now, due, recovered, failures, account, scope,
                diagnostics, mono, mono + delay,
                media if state == "eligible" and isinstance(media, MediaEvidence) else MediaEvidence(),
            )
            self._cond.notify_all()
        if restore:
            await self.persist()

    # ---- lifecycle / CRUD ----
    async def load(self) -> None:
        self._accounts = {a.id: a for a in await self.store.load()}
        log.info("loaded %d account(s)", len(self._accounts))

    async def persist(self) -> None:
        await self.store.save(list(self._accounts.values()))

    def all(self) -> list[Account]:
        return list(self._accounts.values())

    def get(self, account_id: str) -> Account | None:
        return self._accounts.get(account_id)

    async def upsert(self, account: Account) -> Account:
        async with self._cond:
            self._accounts[account.id] = account
            self._cond.notify_all()
        await self.persist()
        return account

    async def remove(self, account_id: str) -> bool:
        async with self._cond:
            removed = self._accounts.pop(account_id, None) is not None
        if removed:
            await self.persist()
        return removed

    def stats(self) -> dict[str, int]:
        now = time.time()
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
        return set() if len(blocked) == len(usable) else blocked

    def _candidates(
        self, exclude: Iterable[str], kind: str | None = None,
        *, media_request: ImageRequest | VideoRequest | None = None,
    ) -> tuple[list[Account], bool, float | None]:
        """Returns (free candidates, whether a usable account is merely busy, and the
        earliest time a cooling account comes back, if any)."""
        now = time.time()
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
                back_at = acc.cooldown_until if back_at is None else min(back_at, acc.cooldown_until)
                continue
            if acc.id in self._probing or self._inflight[acc.id] >= self.max_concurrency:
                busy = True
                continue
            free.append(acc)
        return free, busy, back_at

    def has_alternative(self, exclude: Iterable[str], kind: str | None = None, *,
                        media_request: ImageRequest | VideoRequest | None = None) -> bool:
        """Busy accounts can free up, but do not route retries to cooling accounts."""
        now = time.time()
        excluded = set(exclude) | self._kind_blocked(kind, now)
        return any(a.id not in excluded and a.is_available(now) and self._eligible(a,now)
                   and (media_request is None or self.supports_media(a, media_request))
                   for a in self._accounts.values())

    def _reserve(self, free: list[Account], hint: str | None) -> Account:
        acc = self.strategy.choose(free, hint)
        self._inflight[acc.id] += 1
        acc.last_used_at = time.time()
        return acc

    def _fail_fast(self, deadline: float, *, busy: bool, back_at: float | None) -> None:
        remaining = deadline - time.monotonic()
        back_in = None if back_at is None else back_at - time.time()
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
        back_in = None if back_at is None else back_at - time.time()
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
                try:
                    await asyncio.wait_for(self._cond.wait(), timeout=wait)
                except asyncio.TimeoutError:
                    continue

    async def release(self, account: Account, error: BaseException | None = None, *,
                      scope: str | None = None) -> None:
        async with self._cond:
            self._inflight[account.id] = max(0, self._inflight[account.id] - 1)
            # Re-login may replace the credentials in place while an older
            # request is outstanding. Its 401 must not quarantine the new login.
            if (not self.login_pending(account.id) and self.get(account.id) is account
                    and (scope is None or self.readiness_scope(account) == scope)):
                self._apply_result(account, error)
            self._cond.notify_all()
        await self.persist()

    def _apply_result(self, acc: Account, error: BaseException | None) -> None:
        now = time.time()
        if isinstance(error, AccountUnavailable):
            # A missing/stale media control is not an authentication failure.
            row = self.readiness(acc)
            if error.category == "profile_required":
                row.state = row.reason = "profile_required"
            row.media = MediaEvidence(temporary_error=True)
            row.next_monotonic = time.monotonic() + 15
            row.next_probe_at = now + 15
            return
        if error is None:
            acc.success_count += 1
            # A sibling request may have started before this account was quarantined.
            if acc.status == AccountStatus.INVALID or acc.cooldown_until > now:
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
        elif isinstance(error, UpstreamQuotaError):
            acc.status = AccountStatus.COOLING
            acc.cooldown_until = max(acc.cooldown_until, now + max(self.cooldown, 3600))
            log.warning("account %s out of quota, cooling down", acc.id)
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
            async with self._leased(acc, media_request) as lease:
                yield lease

    @_asynccontextmanager
    async def _leased(self, acc: Account, req: ImageRequest | VideoRequest | None) -> AsyncIterator[Lease]:
        lease = Lease(acc)
        scope = self.readiness_scope(acc)
        try:
            with self._media_authorization(acc, req):
                yield lease
        except (asyncio.CancelledError, GeneratorExit):
            # Client went away; not the account's fault.
            raise
        except BaseException as exc:
            lease.error = lease.error or exc
            raise
        finally:
            await self.release(acc, lease.error, scope=scope)

    @_asynccontextmanager
    async def lease_account(self, account_id: str, *,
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
                if acc.id in self._probing or self._inflight[acc.id] >= self.max_concurrency:
                    message = "the account is busy with other requests, try again later"
                    raise Conflict(message)
                self._inflight[acc.id] += 1
                acc.last_used_at = time.time()
            async with self._leased(acc, media_request) as lease:
                yield lease

