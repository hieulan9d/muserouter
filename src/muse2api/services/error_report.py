"""What went wrong on which account, kept for the dashboard's error report.

The request log only has the final outcome of a request. An error on one account
that another account then made up for is seen here alone.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections import deque
from pathlib import Path
from typing import Any

from ..accounts.model import Account, AccountStatus
from ..errors import (
    UpstreamAuthError,
    UpstreamProxyError,
    UpstreamQuotaError,
    UpstreamRefused,
    UpstreamTimeout,
)

log = logging.getLogger(__name__)

MAX_ENTRIES = 1000


def category(error: BaseException) -> str:
    code = getattr(error, "code", "")
    if isinstance(error, UpstreamQuotaError) or code == "upstream_quota_exhausted":
        return "quota"
    if code == "upstream_overloaded":
        return "overloaded"
    if code == "captcha_required":
        return "captcha"
    if isinstance(error, UpstreamAuthError):
        return "auth"
    if isinstance(error, UpstreamProxyError):
        return "proxy"
    if code == "media_download_failed":
        return "download"
    if isinstance(error, UpstreamRefused):
        return "refused"
    if isinstance(error, (UpstreamTimeout, TimeoutError)):
        return "timeout"
    return "other"


class ErrorReport:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._rows: deque[dict[str, Any]] = deque(maxlen=MAX_ENTRIES)
        self._dirty = False
        self._lock = asyncio.Lock()

    async def load(self) -> None:
        try:
            rows = json.loads(await asyncio.to_thread(self.path.read_text, encoding="utf-8"))
            self._rows.extend(r for r in rows if isinstance(r, dict) and "ts" in r)
        except FileNotFoundError:
            pass
        except (OSError, ValueError):
            log.exception("cannot read %s; the error report starts empty", self.path)

    def note(self, provider: str, account: Account, event: str, *, category: str, message: str = "",
             code: str = "", until: float | None = None, provider_code: str = "") -> None:
        """``event``: ``error``, ``hidden`` (out of quota) or ``reopened``."""
        self._rows.append({
            "ts": time.time(), "provider": provider, "account_id": account.id,
            "account": account.label or account.id, "event": event, "category": category,
            "code": code, "message": message[:500], "until": until,
            **({"provider_code": provider_code} if provider_code else {}),
        })
        self._dirty = True

    def error(self, provider: str, account: Account, error: BaseException) -> None:
        now = time.time()
        until = account.cooldown_until if (account.status == AccountStatus.COOLING
                                           and account.cooldown_until > now) else None
        self.note(provider, account, "error", category=category(error), until=until,
                  message=str(error) or type(error).__name__, code=str(getattr(error, "code", "")),
                  provider_code=str(getattr(error, "provider_code", None) or ""))

    def rows(self, since: float = 0.0) -> list[dict[str, Any]]:
        """Newest first."""
        return [r for r in reversed(self._rows) if r["ts"] >= since]

    async def flush(self) -> None:
        async with self._lock:
            if not self._dirty:
                return
            self._dirty = False
            payload = json.dumps(list(self._rows), ensure_ascii=False)
            try:
                await asyncio.to_thread(self._write, payload)
            except OSError:
                self._dirty = True
                log.exception("failed to write %s", self.path)

    def _write(self, payload: str) -> None:
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(payload, encoding="utf-8")
        tmp.replace(self.path)
