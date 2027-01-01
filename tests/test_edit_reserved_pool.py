"""The general pool leaves the accounts of Muse Edit customers alone."""

import contextlib
import sqlite3

import pytest

from muse2api.accounts.model import Account
from muse2api.config import Settings
from muse2api.errors import NoAccountAvailable
from muse2api.services.container import Services


def _edit_db(path, *refs):
    path.parent.mkdir(parents=True, exist_ok=True)
    with contextlib.closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("CREATE TABLE edit_accounts (account_ref TEXT PRIMARY KEY, state TEXT)")
        conn.executemany("INSERT INTO edit_accounts VALUES (?, 'ACTIVE')", [(r,) for r in refs])


def _settings(tmp_path, **kw):
    return Settings(_env_file=None, data_dir=tmp_path / "data", driver="mock", pool_acquire_timeout=0.1, **kw)


async def _fill(svc):
    for name in ("edit", "extra", "general"):
        await svc.pool.upsert(Account(id=name, cookies={"s": name}))


async def test_pool_never_hands_out_edit_accounts(tmp_path):
    _edit_db(tmp_path / "data" / "edit_release" / "edit_v2.db", "edit")
    _edit_db(tmp_path / "other dir" / "edit_v2.db", "extra")
    svc = Services.build(_settings(tmp_path, edit_reserved_dbs=str(tmp_path / "other dir" / "edit_v2.db")))
    await _fill(svc)
    for kind in ("video", "image", None, "video"):
        async with svc.pool.lease(kind=kind) as lease:
            assert lease.account.id == "general"
    assert svc.pool.stats()["available"] == 1
    assert svc.pool.probe_status(svc.pool.get("edit"))["edit_reserved"] is True
    with pytest.raises(NoAccountAvailable):
        async with svc.pool.lease(exclude=["general"], kind="video"):
            pass


async def test_the_edit_process_still_sees_its_own_accounts(tmp_path):
    if "edit_only_service" not in Settings.model_fields:
        pytest.skip("this build has no Edit-only mode")
    _edit_db(tmp_path / "data" / "edit_release" / "edit_v2.db", "edit")
    svc = Services.build(_settings(tmp_path, edit_only_service=True))
    await _fill(svc)
    assert svc.pool.stats()["available"] == 3
