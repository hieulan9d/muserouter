"""Accounts that belong to Muse Edit, read from its databases.

Muse Edit may run as a process of its own. Its ``edit_accounts`` table lists the accounts
that are leased, or kept to be leased, to Edit customers; ``account_ref`` is the id of the
account in the general pool. Every row counts, whatever its state: Edit has no state for an
account that it gave up (after a cleanup it is FREE for the next Edit customer), so an
account returns to the general pool only when its row is gone.
"""

from __future__ import annotations

import logging
import sqlite3
import threading
import time
from collections.abc import Callable, Iterable
from contextlib import closing
from pathlib import Path
from urllib.parse import quote

log = logging.getLogger(__name__)
_BUSY_TIMEOUT_S = 0.25  # the caller is the scheduler: never hold it up for long


def _uri(path: Path, options: str) -> str:
    name = path.as_posix()
    return "file://" + quote(name if name.startswith("/") else "/" + name, safe="/:") + "?" + options


def _read(path: Path) -> frozenset[str]:
    """The ids in one database. Raises when it is there but cannot be read."""
    if not path.is_file():
        return frozenset()
    with closing(sqlite3.connect(_uri(path, "mode=ro"), uri=True, timeout=_BUSY_TIMEOUT_S)) as conn:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='edit_accounts'").fetchone():
            return frozenset()
        return frozenset(str(row[0]) for row in conn.execute("SELECT account_ref FROM edit_accounts") if row[0])


class EditReservedAccounts:
    """The set of Edit account ids, read again at most every ``ttl_s`` seconds.

    A database that cannot be read keeps the ids it gave last: a lock must not hand the
    account of an Edit customer to the general pool.
    """

    def __init__(self, db_paths: Iterable[Path], *, ttl_s: float = 15.0,
                 monotonic: Callable[[], float] = time.monotonic) -> None:
        self._paths = list(dict.fromkeys(Path(p).absolute() for p in db_paths))
        self._ttl_s, self._monotonic = ttl_s, monotonic
        self._known: dict[Path, frozenset[str]] = {}
        self._failing: set[Path] = set()
        self._ids: frozenset[str] = frozenset()
        self._next_read: float | None = None
        self._lock = threading.Lock()

    def ids(self) -> frozenset[str]:
        if self._next_read is not None and self._monotonic() < self._next_read:
            return self._ids
        with self._lock:
            if self._next_read is None or self._monotonic() >= self._next_read:
                for path in self._paths:
                    self._refresh(path)
                self._ids = frozenset().union(*self._known.values())
                self._next_read = self._monotonic() + self._ttl_s
        return self._ids

    def _refresh(self, path: Path) -> None:
        try:
            self._known[path] = _read(path)
        except (sqlite3.Error, OSError) as exc:
            if path not in self._failing:
                self._failing.add(path)
                log.warning("Muse Edit accounts in %s cannot be read (%s); keeping the last %d known",
                            path, exc, len(self._known.get(path, ())))
        else:
            if path in self._failing:
                self._failing.discard(path)
                log.info("Muse Edit accounts in %s can be read again", path)

    def invalidate(self) -> None:
        """Force the next check to re-read the Edit account databases immediately."""
        with self._lock:
            self._next_read = None

    def __contains__(self, account_id: object) -> bool:
        return account_id in self.ids()
