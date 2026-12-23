"""No-submit page polling. Only fixed diagnostics leave this module.

The caller
supplies only an isolated tab, and never reads customer tabs or chat content.
"""
from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from typing import Any

from . import dom
from .cdp import CDPError

PAGE_BUDGET = 28.0
INTERVAL = 0.5
MAX_SAMPLES = int(PAGE_BUDGET / INTERVAL) + 1
PROBE_REASONS = frozenset((
    "ready", "login", "challenge", "profile_required", "missing_session",
    "network", "page_timeout", "read_timeout", "probe_error",
))
PROBE_GATES = (
    "origin", "new_thread", "document", "hydration", "target_present", "target_visible",
    "target_enabled", "target_editable", "connection", "auth_ui", "challenge_ui",
    "profile_ui", "page_ready", "read_failed",
)
LOGIN_PATHS = ("/login", "/signin", "/sign-in", "/auth/login")
Result = tuple[str, str | None, dict[str, Any]]


def _conditions(page: dict[str, Any], state: dict[str, Any]) -> dict[str, Any]:
    visible = page.get("alternatives")
    visible = min(5, max(0, visible)) if type(visible) is int else 0
    ready = state.get("ready") is True
    document = state.get("readyState")
    # Some older read-only observers returned a ready bit without readyState.
    complete = document == "complete" or document is None and (ready or state.get("hydration") == "hydrated")
    evidence: dict[str, Any] = {
        "same_origin": page.get("host") in ("muse.ai", "www.muse.ai"),
        "new_thread_path": page.get("path") == state.get("path") == "/thread/new",
        "document_ready": complete,
        "target_present": state.get("hasInput") is True,
        "target_visible": page.get("targetVisible") is True,
        "target_enabled": state.get("inputEnabled") is True,
        "target_editable": page.get("targetEditable") is True,
        "alternate_visible_count": visible,
        "hydrated": state.get("hydration") == "hydrated",
        "connecting": state.get("connecting") is True,
        "auth_ui": page.get("account") is True or state.get("loginRequired") is True,
        "challenge_ui": page.get("challenge") is True,
        "profile_ui": state.get("profileRequired") is True,
    }
    conditions = (
        evidence["same_origin"], evidence["new_thread_path"], complete,
        state.get("hydration") in ("absent", "hydrated"),
        evidence["target_present"], evidence["target_visible"], evidence["target_enabled"],
        evidence["target_editable"], not evidence["connecting"], not evidence["auth_ui"],
        not evidence["challenge_ui"], not evidence["profile_ui"], ready,
    )
    evidence["unmet"] = [key for key, met in zip(PROBE_GATES[:-1], conditions, strict=True) if not met]
    return evidence


async def poll_page(
    session: Any, *, now: Callable[[], float] | None = None,
    sleep: Callable[[float], Awaitable[Any]] | None = None,
) -> Result:
    """Wait up to 28s for the actual composer, returning as soon as it is ready."""
    now = now or time.monotonic
    sleep = sleep or asyncio.sleep
    start = now()
    deadline = start + PAGE_BUDGET
    misses = login_samples = count = 0
    evidence: dict[str, Any] = {"unmet": ["read_failed"]}

    def done(state: str, reason: str | None, cause: str) -> Result:
        evidence.update(wait_ms=min(45000, max(0, round(1000 * (now() - start)))),
                        sample_count=count, transient_reads=misses, final_reason=cause)
        return state, reason, evidence

    while count < MAX_SAMPLES and (remaining := deadline - now()) > 0:
        count += 1
        try:
            # Bound the pair of reads, not only their individual RPCs.
            async with asyncio.timeout(min(3.0, remaining)):
                page = await session.evaluate(dom.PROBE_SNAPSHOT, timeout=min(3.0, remaining))
                state = await session.evaluate(dom.PAGE_STATE, timeout=min(3.0, remaining))
            if not isinstance(page, dict) or not isinstance(state, dict):
                raise TimeoutError
        except (CDPError, TimeoutError):
            misses += 1
            login_samples = 0
            if "read_failed" not in evidence["unmet"]:
                evidence["unmet"].append("read_failed")
        except (ConnectionError, OSError):
            evidence["unmet"] = ["read_failed"]
            return done("unknown", "network", "network")
        else:
            evidence = _conditions(page, state)
            if evidence["same_origin"] and evidence["challenge_ui"]:
                return done("challenge", "account", "challenge")
            if evidence["same_origin"] and evidence["profile_ui"]:
                return done("profile_required", "profile_required", "profile_required")
            # Two navigation reads must agree. A generic link to sign in or
            # connecting spinner, especially on a partial page, is not logout.
            path = page.get("path")
            login = (evidence["same_origin"] and path == state.get("path") and
                     evidence["auth_ui"] and evidence["document_ready"] and
                     state.get("hydration") != "pending" and not evidence["target_visible"] and
                     not evidence["connecting"] and state.get("ready") is not True)
            if login and path in LOGIN_PATHS:
                return done("signed_out", "account", "login")
            homepage_login = login and path == "/" and not evidence["alternate_visible_count"]
            login_samples = login_samples + 1 if homepage_login else 0
            if login_samples >= 6:
                return done("signed_out", "account", "login")
            if not evidence["unmet"]:
                return done("eligible", None, "ready")
        if (remaining := deadline - now()) > 0:
            await sleep(min(INTERVAL, remaining))
    if misses == count:
        return done("unknown", "network", "read_timeout")
    return done("unknown", "provider", "page_timeout")
