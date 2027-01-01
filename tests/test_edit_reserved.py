from __future__ import annotations

import logging
import sqlite3
from pathlib import Path

import pytest

from muse2api.accounts.edit_reserved import EditReservedAccounts
from muse2api.edit_v2.models import ACCOUNT_STATES
from muse2api.edit_v2.store import EditV2Store


class Clock:
    now = 100.0

    def __call__(self) -> float:
        return self.now


def _db(path: Path, *refs: str) -> EditV2Store:
    store = EditV2Store(path)
    for ref in refs:
        store.import_account(account_ref=ref, label=ref, cookies={})
    return store


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    path = tmp_path / "hang thu #1 50%"
    path.mkdir()
    return path


def test_every_state_of_every_database_is_reserved(folder: Path) -> None:
    states = sorted(ACCOUNT_STATES)
    main, release = _db(folder / "a.db", *states), _db(folder / "b.db", "acc_b")
    with main.tx() as c:
        for state in states:
            c.execute("UPDATE edit_accounts SET state=? WHERE account_ref=?", (state, state))
    reserved = EditReservedAccounts([main.db_path, release.db_path])  # both open in WAL mode, as in production
    assert reserved.ids() == {*states, "acc_b"}
    assert "acc_b" in reserved and "acc_c" not in reserved and None not in reserved
    main.close()
    release.close()
    assert EditReservedAccounts([main.db_path, release.db_path]).ids() == {*states, "acc_b"}  # Edit is not running


def test_missing_file_or_table_gives_nothing_and_creates_nothing(folder: Path) -> None:
    other = folder / "other.db"
    sqlite3.connect(other).close()
    missing = folder / "none.db"
    assert EditReservedAccounts([missing, other]).ids() == frozenset()
    assert not missing.exists()


def test_cached_until_the_time_is_up(folder: Path) -> None:
    clock, store = Clock(), _db(folder / "a.db", "one")
    reserved = EditReservedAccounts([store.db_path], ttl_s=15, monotonic=clock)
    first = reserved.ids()
    store.import_account(account_ref="two", label="", cookies={})
    clock.now += 14
    assert reserved.ids() is first
    clock.now += 1
    assert reserved.ids() == {"one", "two"}
    with store.tx() as c:
        c.execute("DELETE FROM edit_accounts WHERE account_ref='one'")
    clock.now += 15
    assert reserved.ids() == {"two"}
    store.close()


@pytest.mark.parametrize("how", ["locked", "corrupt"])
def test_unreadable_database_keeps_its_last_ids_and_logs_once(folder: Path, caplog, how: str) -> None:
    clock, path = Clock(), folder / "a.db"
    conn = sqlite3.connect(path, isolation_level=None)
    conn.execute("CREATE TABLE edit_accounts (account_ref TEXT, state TEXT)")
    conn.execute("INSERT INTO edit_accounts VALUES ('one', 'ACTIVE')")
    other = _db(folder / "b.db", "two")
    reserved = EditReservedAccounts([path, other.db_path], ttl_s=1, monotonic=clock)
    assert reserved.ids() == {"one", "two"}
    if how == "locked":
        conn.execute("BEGIN EXCLUSIVE")
    else:
        conn.close()
        path.write_bytes(b"not a database " * 300)
    other.import_account(account_ref="three", label="", cookies={})
    with caplog.at_level(logging.INFO):
        for _ in range(3):
            clock.now += 1
            assert reserved.ids() == {"one", "two", "three"}
        assert len(caplog.records) == 1
        if how == "locked":
            conn.execute("DELETE FROM edit_accounts")
            conn.execute("COMMIT")
            conn.close()
            clock.now += 1
            assert reserved.ids() == {"two", "three"}
    other.close()
