"""The proxy list (``data/proxies.json``) that accounts pick their proxy from.

Everything fails closed. An account naming a proxy that is not here, or any
account naming a proxy while the file is unreadable, raises instead of going
out directly, and an unreadable file is never overwritten.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from ..errors import NotFound, ProxyStoreError, UpstreamProxyError
from ..net.proxy import parse_proxy
from .model import Account

log = logging.getLogger(__name__)


class ProxyEntry(BaseModel):
    id: str = Field(default_factory=lambda: "px_" + uuid.uuid4().hex[:10])
    name: str = ""
    url: str = Field(repr=False)
    created_at: float = Field(default_factory=time.time)
    last_test: dict[str, Any] | None = None

    def public(self) -> dict[str, Any]:
        data = self.model_dump(mode="json")
        data["url"] = parse_proxy(self.url).masked
        return data


class ProxyStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.lock = asyncio.Lock()
        """Held while a proxy is attached to an account or deleted, so a proxy
        cannot disappear between the check and the change."""
        self.error = ""
        self._entries: dict[str, ProxyEntry] = {}
        self._load()

    def _load(self) -> None:
        if not self.path.is_file():
            return
        try:
            raw = self.path.read_text(encoding="utf-8")
            entries = [ProxyEntry.model_validate(item) for item in json.loads(raw)]
            for entry in entries:
                parse_proxy(entry.url)
        except (OSError, ValueError, TypeError) as exc:
            # The exception text may quote the file, passwords included.
            self.error = (f"cannot read {self.path} ({type(exc).__name__}); fix or remove the "
                          "file and restart")
            log.error("%s", self.error)
            return
        self._entries = {e.id: e for e in entries}

    def check_readable(self) -> None:
        if self.error:
            raise ProxyStoreError(self.error)

    def all(self) -> list[ProxyEntry]:
        self.check_readable()
        return list(self._entries.values())

    def get(self, proxy_id: str) -> ProxyEntry:
        self.check_readable()
        entry = self._entries.get(proxy_id)
        if entry is None:
            message = f"proxy '{proxy_id}' not found"
            raise NotFound(message)
        return entry

    def resolve(self, account: Account) -> str:
        """The proxy URL ``account`` must use; ``""`` only when it has none set."""
        if not account.proxy_id:
            return ""
        entry = self._entries.get(account.proxy_id)
        if entry is None:
            message = self.error or (f"the proxy of account {account.id} ({account.proxy_id}) "
                                     "no longer exists; choose another one")
            raise UpstreamProxyError(message)
        return entry.url

    # ---- changes ----
    def add(self, url: str, name: str = "") -> ProxyEntry:
        """Raises :class:`ProxyConfigError` for an unusable address."""
        self.check_readable()
        proxy = parse_proxy(url)
        entry = ProxyEntry(name=name.strip() or f"{proxy.host}:{proxy.port}", url=proxy.url)
        self._commit({**self._entries, entry.id: entry})
        return entry

    def update(self, proxy_id: str, *, name: str | None = None,
               url: str | None = None) -> ProxyEntry:
        entry = self.get(proxy_id).model_copy()
        if name is not None and name.strip():
            entry.name = name.strip()
        if url is not None and url.strip():
            new_url = parse_proxy(url).url
            if new_url != entry.url:
                entry.url, entry.last_test = new_url, None
        self._commit({**self._entries, entry.id: entry})
        return entry

    def record_test(self, proxy_id: str, tested_url: str, result: dict[str, Any]) -> None:
        entry = self._entries.get(proxy_id)
        if entry is None or entry.url != tested_url:  # changed while the test ran
            return
        entry = entry.model_copy(update={"last_test": {**result, "checked_at": time.time()}})
        self._commit({**self._entries, entry.id: entry})

    def delete(self, proxy_id: str) -> None:
        """The caller makes sure no account uses it."""
        self.get(proxy_id)
        self._commit({k: v for k, v in self._entries.items() if k != proxy_id})

    def _commit(self, entries: dict[str, ProxyEntry]) -> None:
        payload = json.dumps([e.model_dump(mode="json") for e in entries.values()],
                             ensure_ascii=False, indent=2)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".proxies.", suffix=".tmp")
        tmp_path = Path(tmp)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(payload)
            tmp_path.chmod(0o600)
            tmp_path.replace(self.path)
        except BaseException:
            tmp_path.unlink(missing_ok=True)
            raise
        self._entries = entries


__all__ = ["ProxyEntry", "ProxyStore"]
