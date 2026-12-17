"""Non-submitting readiness checks; bounded shared slots with customer priority."""
from __future__ import annotations

import asyncio
import hashlib
import json
import time
from collections.abc import Callable
from contextlib import nullcontext
from dataclasses import dataclass, field

from .media import IMAGE, VIDEO, MediaEvidence, kind_blocked_until

HEALTHY_SECONDS = 600
GENERATED_SECONDS = 900
GRACE_SECONDS = 60
FRESH_SECONDS = HEALTHY_SECONDS + GRACE_SECONDS
RETRY_DELAYS = (15, 30, 60, 120, 300)
PROBE_TIMEOUT = 45.0  # 28 s loading + private context setup, media observation and cleanup
FAIR_AFTER = 30.0

_GATE_NAMES = frozenset(("origin", "new_thread", "document", "hydration", "target_present",
                         "target_visible", "target_enabled", "target_editable", "connection",
                         "auth_ui", "challenge_ui", "profile_ui", "page_ready", "read_failed"))
_FINAL_REASONS = frozenset(("ready", "login", "challenge", "profile_required", "missing_session",
                            "network", "page_timeout", "read_timeout", "probe_error", "probe_timeout"))


def safe_evidence(raw: dict) -> dict:
    """Only publish bounded health flags, never raw exception text, URLs or input."""
    flags = ("same_origin", "new_thread_path", "target_present", "target_visible", "target_editable",
             "target_enabled", "document_ready", "hydrated", "connecting", "auth_ui", "challenge_ui",
             "profile_ui")
    result = {k: raw[k] for k in flags if type(raw.get(k)) is bool}
    for name, limit in (("wait_ms", 45000), ("sample_count", 58), ("transient_reads", 58),
                        ("alternate_visible_count", 5)):
        if type(raw.get(name)) is int:
            result[name] = max(0, min(limit, raw[name]))
    if isinstance(raw.get("unmet"), (tuple, list)):
        result["unmet"] = [k for k in raw["unmet"] if isinstance(k, str) and k in _GATE_NAMES][:16]
    if isinstance(raw.get("final_reason"), str) and raw["final_reason"] in _FINAL_REASONS:
        result["final_reason"] = raw["final_reason"]
    return result


@dataclass
class Readiness:
    state: str = "unknown"
    reason: str | None = None
    checked_at: float | None = None
    next_probe_at: float | None = None
    last_recovered_at: float | None = None
    failures: int = 0
    account: object | None = field(default=None, repr=False)
    scope: str | None = field(default=None, repr=False)
    evidence: dict = field(default_factory=dict)
    checked_monotonic: float | None = None
    next_monotonic: float | None = None
    media: MediaEvidence = field(default_factory=MediaEvidence, repr=False)
    last_success_at: float | None = None
    generation_monotonic: float | None = None
    last_duration_ms: int | None = None
    deferred_reason: str | None = None
    paused: bool = False
    probing: bool = False
    manual: bool = False
    new_session: bool = False
    monotonic: Callable[[], float] = field(default=time.monotonic, repr=False)
    wall_time: Callable[[], float] = field(default=time.time, repr=False)

    epoch: object = field(default_factory=object, repr=False, compare=False)
    history: list[dict] = field(default_factory=list, repr=False)

    def event(self, event: str, reason: str | None = None) -> None:
        # Inputs are internal fixed enums, never a driver message, URL or account identifier.
        if event == "deferred" and self.history and self.history[-1]["event"] == event and self.history[-1]["reason"] == reason:
            return
        self.history = [*self.history[-11:], {"at": self.wall_time(), "event": event, "reason": reason}]

    def defer(self, reason: str) -> None:
        if reason != self.deferred_reason:
            self.event("deferred", reason)
        self.deferred_reason = reason

    def probe_fresh(self) -> bool:
        return (self.checked_monotonic is not None
                and 0 <= self.monotonic() - self.checked_monotonic < FRESH_SECONDS)

    def fresh(self) -> bool:
        # A verified media success extends session health, never V2 selection evidence.
        return self.probe_fresh() or (self.generation_monotonic is not None and
                                     0 <= self.monotonic() - self.generation_monotonic < GENERATED_SECONDS + GRACE_SECONDS)

    def public(self):
        result = {k: getattr(self, k) for k in (
            "state", "reason", "checked_at", "next_probe_at", "last_recovered_at", "evidence",
            "failures", "last_success_at", "deferred_reason", "paused", "probing", "last_duration_ms",
        )}
        result["history"] = list(self.history)
        result["fresh"] = self.fresh()
        result["overdue"] = self.next_monotonic is not None and self.monotonic() >= self.next_monotonic
        if self.state == "eligible" and not result["fresh"]:
            result.update(state="unknown", reason="expired")
        available = getattr(self.account, "is_available", None)
        now = self.wall_time()
        result["media_capabilities"] = self.media.public(
            checked_at=self.checked_at, fresh=self.probe_fresh(),
            eligible=self.state == "eligible" and callable(available) and available(now),
            blocked=frozenset(model for model, kind in ((IMAGE, "image"), (VIDEO, "video"))
                              if kind_blocked_until(self.account, kind) > now),
        )
        return result


def account_scope(account) -> str:
    return hashlib.sha256(json.dumps([account.proxy_id, account.cookies, account.cookie_expires,
                                      account.enabled, account.status == "invalid"],
        sort_keys=True, separators=(",", ":")).encode()).hexdigest()


async def probe_once(services, *, resource_reason: str | None = None) -> str | None:
    """Run at most one scheduled check, with the pool's current health policy."""
    pool = services.pool
    due = pool.due_probes()
    if not due:
        return None
    resources = getattr(services, "resources", None)
    ticket = getattr(resources, "probe_slot", None)
    slot = ticket(limit=pool.probe_limit) if ticket and resource_reason is None else nullcontext(resource_reason)
    with slot as deferred:
        if deferred:
            await pool.defer_probes(due, deferred)
            return None
        for account in due:
            async with pool.reserve_probe(account) as reserved:
                if not reserved:
                    continue
                scope = pool.readiness_scope(account)
                row = pool.readiness(account)
                started = pool.monotonic()
                try:
                    async with asyncio.timeout(getattr(pool, 'probe_timeout', PROBE_TIMEOUT)):
                        state, reason, evidence = await services.driver.probe_readiness(account.model_copy(deep=True))
                except TimeoutError:
                    state, reason, evidence = "unknown", "network", {"final_reason": "probe_timeout"}
                except Exception:
                    state, reason, evidence = "unknown", "unknown", {"final_reason": "probe_error"}
                elapsed = max(0, round((pool.monotonic() - started) * 1000))
                accepted = await pool.record_readiness(
                    account, state, reason, scope, evidence, expected=row, duration_ms=elapsed,
                )
                return account.id if accepted else None
    return None


async def run_probes(services):
    """Do not let an unrelated job or a busy account silence every check."""
    while True:
        completed = await probe_once(services)
        # Bounded sleep even on a continuously busy host; no polling inside a lease.
        pool = services.pool
        now = pool.monotonic()
        delay = 0.1 if completed is not None else 2.0
        for account in pool.all():
            if account.enabled:
                row = pool.readiness(account)
                if not row.paused and row.next_monotonic is not None and row.next_monotonic > now:
                    delay = min(delay, row.next_monotonic - now)
        await asyncio.sleep(delay)
