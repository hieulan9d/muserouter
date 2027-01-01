from __future__ import annotations

import time
import uuid
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field

VIDEO_WINDOW_S = 7 * 86400.0
VIDEO_HOLD_BUFFER_S = 300.0
"""Safety margin after the moment the first video should leave the rolling window."""
VIDEO_HOLD_UNKNOWN_S = 6 * 3600.0
"""Shortest hold after a real quota error when nobody knows when the window ends."""
VIDEO_HOLD_GRACE_S = 86400.0
"""A hold that could not be confirmed for this long after its end is dropped anyway."""
VIDEO_HOLD_MAX_S = VIDEO_WINDOW_S + 86400.0 + 3600.0


class AccountStatus(str, Enum):
    ACTIVE = "active"
    COOLING = "cooling"
    """Temporarily unavailable (quota exhausted or transient errors); returns after cooldown."""
    INVALID = "invalid"
    """Session rejected by upstream; needs fresh cookies."""


def _now() -> float:
    return time.time()


class Account(BaseModel):
    id: str = Field(default_factory=lambda: "acc_" + uuid.uuid4().hex[:10])
    label: str = ""
    enabled: bool = True
    status: AccountStatus = AccountStatus.ACTIVE

    cookies: dict[str, str] = Field(default_factory=dict)
    cookie_expires: dict[str, int] = Field(
        default_factory=dict, description="cookie name -> unix expiry seconds",
    )

    proxy_id: str = ""
    """Entry of the proxy list this account goes out through; empty for none."""

    priority: int = Field(
        default=3, ge=1, le=5,
        description="Scheduling priority tier (1 = highest, 5 = lowest). Lower tiers are only used when all higher tiers are busy or unavailable.",
    )

    created_at: float = Field(default_factory=_now)
    last_used_at: float = 0.0
    cooldown_until: float = 0.0
    last_error: str | None = None
    success_count: int = 0
    fail_count: int = 0

    meta: dict[str, Any] = Field(
        default_factory=dict, description="Driver-specific data such as quota snapshots or vm ids",
    )

    # ---- out of video quota ----
    # ``meta["video_hold"]`` hides the account until Muse confirms that the 7-day video
    # window freed up; the end of ``cooldown_until`` alone never brings it back. Keys:
    #   source           "error" (a real creation error) or "chat" (Muse only said so)
    #   since            when that evidence arrived
    #   recover_at       expected end of the window, None while unknown
    #   recover_source   "error", "chat" or "guess": who told recover_at
    #   next_check_at    when to ask Muse (again)
    #   attempts         inconclusive checks so far
    #   confirmed_at     last time Muse said that the limit is still used up
    #   until            the cooldown_until this hold asked for
    #   reason           text for the dashboard
    @property
    def video_hold(self) -> dict[str, Any] | None:
        hold = self.meta.get("video_hold")
        return hold if isinstance(hold, dict) else None

    def hold_number(self, key: str) -> float | None:
        value = (self.video_hold or {}).get(key)
        return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None

    def video_hold_end(self) -> float:
        """When the hold may end, provided that Muse confirms it."""
        recover_at = self.hold_number("recover_at")
        if recover_at is not None:
            return recover_at + VIDEO_HOLD_BUFFER_S
        return (self.hold_number("since") or 0.0) + VIDEO_HOLD_UNKNOWN_S

    def video_hold_deadline(self) -> float:
        """When the hold ends even without a confirmation: nothing is hidden forever."""
        last = max(self.video_hold_end(), self.hold_number("confirmed_at") or 0.0)
        return min(last + VIDEO_HOLD_GRACE_S, (self.hold_number("since") or 0.0) + VIDEO_HOLD_MAX_S)

    def set_video_hold(self, *, source: str, since: float, recover_at: float | None,
                       recover_source: str | None, next_check_at: float, reason: str,
                       confirmed_at: float | None = None) -> None:
        self.meta["video_hold"] = {
            "source": source, "since": since, "recover_at": recover_at,
            "recover_source": recover_source, "next_check_at": next_check_at, "attempts": 0,
            "confirmed_at": confirmed_at, "until": 0.0, "reason": reason[:300],
        }
        self.cooldown_until = 0.0  # the hold decides from here on
        self.sync_video_hold()

    def sync_video_hold(self) -> None:
        """Make status and cooldown say what the hold says; other code may have reset them."""
        hold = self.video_hold
        if hold is None:
            return
        since = self.hold_number("since") or 0.0
        recover_at = self.hold_number("recover_at")
        end = recover_at + VIDEO_HOLD_BUFFER_S if recover_at is not None else since + 3600.0
        until = max(end, self.hold_number("next_check_at") or 0.0)
        previous = self.hold_number("until") or 0.0
        if self.cooldown_until <= previous or self.cooldown_until < until:
            self.cooldown_until = until  # a longer cooldown with another cause stays
        hold["until"] = until
        if self.status == AccountStatus.ACTIVE:
            self.status = AccountStatus.COOLING
        if not self.last_error:
            self.last_error = str(hold.get("reason") or "") or None

    def clear_video_hold(self, now: float) -> None:
        """Bring the account back, unless something else than the hold keeps it out."""
        hold = self.video_hold
        if hold is None:
            self.meta.pop("video_hold", None)
            return
        until = self.hold_number("until") or 0.0
        del self.meta["video_hold"]
        if self.status != AccountStatus.COOLING or self.cooldown_until > max(until, now) + 1:
            return
        self.status, self.cooldown_until, self.last_error = AccountStatus.ACTIVE, 0.0, None

    def is_available(self, now: float | None = None) -> bool:
        if not self.enabled or self.status == AccountStatus.INVALID or self.video_hold is not None:
            return False
        if self.status == AccountStatus.COOLING:
            return (now or _now()) >= self.cooldown_until
        return True

    def public(self) -> dict[str, Any]:
        """Serialisable view with cookie values masked."""
        data = self.model_dump(mode="json")
        data["cookies"] = {k: _mask(v) for k, v in self.cookies.items()}
        return data


def _mask(value: str) -> str:
    if len(value) <= 8:
        return "***"
    return f"{value[:4]}...{value[-4:]}"
