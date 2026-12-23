"""Unit tests for 1-Click Browser Login (BrowserLoginManager + /admin/login-browser)."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from muse2api.accounts.model import Account, AccountStatus
from muse2api.app import create_app
from muse2api.config import Settings
from muse2api.drivers.base import SessionInfo
from muse2api.drivers.mock import MockDriver
from muse2api.errors import UpstreamAuthError
from muse2api.services import browser_login as bl_mod


class _FakeProcess:
    def __init__(self, *, exit_after_polls: int | None = None) -> None:
        self.returncode: int | None = None
        self.terminated = False
        self.killed = False
        self._exit_after_polls = exit_after_polls
        self._polls = 0
        self._done = asyncio.Event()

    def note_poll(self) -> None:
        self._polls += 1
        if self._exit_after_polls is not None and self._polls >= self._exit_after_polls:
            self.returncode = 0
            self._done.set()

    def terminate(self) -> None:
        self.terminated = True
        self.returncode = 0
        self._done.set()

    def kill(self) -> None:
        self.killed = True
        self.returncode = -9
        self._done.set()

    async def wait(self) -> int:
        await self._done.wait()
        return self.returncode or 0


class _FakeCDP:
    def __init__(
        self,
        cookie_batches: list[list[dict[str, Any]]],
        proc: _FakeProcess,
    ) -> None:
        self._batches = list(cookie_batches)
        self._proc = proc
        self.closed = False
        self.calls: list[tuple[str, dict[str, Any] | None]] = []

    async def send(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        timeout: float = 30.0,
    ) -> dict[str, Any]:
        self.calls.append((method, params))
        if method != "Network.getCookies":
            return {}
        self._proc.note_poll()
        if self._proc.returncode is not None:
            self.closed = True
            raise bl_mod.CDPError("cdp connection closed")
        batch = self._batches.pop(0) if len(self._batches) > 1 else self._batches[0]
        return {"cookies": batch}

    async def close(self) -> None:
        self.closed = True


def _extract_profile_dir(args: list[str]) -> Path:
    for arg in args:
        if arg.startswith("--user-data-dir="):
            return Path(arg.split("=", 1)[1])
    raise AssertionError(f"--user-data-dir not found in {args}")


def _poll_job(
    client: TestClient,
    admin: dict[str, str],
    job_id: str,
    *,
    timeout: float = 5.0,
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        r = client.get(f"/admin/login-browser/{job_id}", headers=admin)
        assert r.status_code == 200
        job = r.json()["job"]
        if job["status"] != "waiting":
            return job
        time.sleep(0.02)
    raise AssertionError(f"job {job_id} did not finish within {timeout}s")


def _make_client(settings: Settings, driver: MockDriver | None = None) -> TestClient:
    app = create_app(settings, driver or MockDriver(delay=0))
    app.state.services.browser_login._poll_interval = 0.01
    app.state.services.browser_login._devtools_timeout = 2.0
    return TestClient(app)


def test_new_account_browser_login_success(
    settings: Settings,
    admin: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    launched_args: list[list[str]] = []
    fake_proc = _FakeProcess()
    fake_cdp = _FakeCDP(
        [
            # First poll: not logged in yet
            [{"name": "cf_clearance", "value": "abc", "expires": 1900000000}],
            # Second poll: hatch_sess appears after user logs in
            [
                {"name": "hatch_sess", "value": "sess-token-12345", "expires": 1900001111.5},
                {"name": "other_cookie", "value": "val-999", "expires": -1},
            ],
        ],
        fake_proc,
    )

    renew_calls: list[dict[str, Any]] = []

    async def fake_renew(
        cookies: dict[str, str],
        *,
        wake_vm: bool = True,
        proxy: str = "",
        **_: Any,
    ) -> SessionInfo:
        renew_calls.append({"cookies": dict(cookies), "wake_vm": wake_vm, "proxy": proxy})
        return SessionInfo(
            ok=True,
            cookies={**cookies, "hatch_vml": "vml-issued-by-api"},
            cookie_expires={"hatch_vml": 1900002222},
            meta={"session_status": "assigned", "vm_id": "vm-1", "vm_state": "RUNNING"},
        )

    async def fake_launch(self: Any, args: list[str]) -> _FakeProcess:
        launched_args.append(args)
        return fake_proc

    async def fake_find_ws(self: Any, port: int) -> str:
        assert port != settings.cdp_port
        return f"ws://127.0.0.1:{port}/devtools/page/1"

    async def fake_cdp_connect(ws_url: str) -> _FakeCDP:
        return fake_cdp

    monkeypatch.setattr(bl_mod, "find_chromium", lambda _p="": "/fake/chrome")
    monkeypatch.setattr(bl_mod.BrowserLoginManager, "_launch_browser", fake_launch)
    monkeypatch.setattr(bl_mod.BrowserLoginManager, "_find_page_ws", fake_find_ws)
    monkeypatch.setattr(bl_mod.CDPSession, "connect", staticmethod(fake_cdp_connect))
    monkeypatch.setattr(bl_mod.muse, "renew_session", fake_renew)

    with _make_client(settings) as client:
        r = client.post(
            "/admin/login-browser",
            headers=admin,
            json={"label": "my-new-acc"},
        )
        assert r.status_code == 200
        job = r.json()["job"]
        assert job["status"] == "waiting"
        assert job["label"] == "my-new-acc"
        job_id = job["id"]

        done = _poll_job(client, admin, job_id)
        assert done["status"] == "succeeded"
        assert done["error"] is None
        assert done["account"] is not None
        assert done["account"]["label"] == "my-new-acc"
        assert done["account"]["status"] == "active"

        # Verify saved in AccountPool with full cookies and expiry timestamps
        svc = client.app.state.services  # type: ignore[union-attr]
        saved = svc.pool.get(done["account"]["id"])
        assert saved is not None
        assert saved.cookies["hatch_sess"] == "sess-token-12345"
        assert saved.cookies["hatch_vml"] == "vml-issued-by-api"
        assert saved.cookies["other_cookie"] == "val-999"
        assert saved.cookie_expires["hatch_sess"] == 1900001111
        assert saved.cookie_expires["hatch_vml"] == 1900002222
        assert "other_cookie" not in saved.cookie_expires

    assert len(renew_calls) == 1
    assert renew_calls[0]["wake_vm"] is False
    assert fake_proc.terminated is True
    assert fake_cdp.closed is True
    assert len(launched_args) == 1
    profile_dir = _extract_profile_dir(launched_args[0])
    assert not profile_dir.exists()


def test_relogin_updates_invalid_account_and_retires_tabs(
    settings: Settings,
    admin: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_proc = _FakeProcess()
    fake_cdp = _FakeCDP(
        [
            [{"name": "hatch_sess", "value": "fresh-sess-xyz", "expires": 1950000000}],
        ],
        fake_proc,
    )
    retired_accounts: list[str] = []

    class _TrackingDriver(MockDriver):
        async def proxy_changed(self, account: Account) -> None:
            retired_accounts.append(account.id)

    async def fake_renew(cookies: dict[str, str], **_: Any) -> SessionInfo:
        return SessionInfo(
            ok=True,
            cookies=dict(cookies),
            cookie_expires={},
            meta={"session_status": "assigned"},
        )

    async def fake_launch(self: Any, args: list[str]) -> _FakeProcess:
        return fake_proc

    async def fake_find_ws(self: Any, port: int) -> str:
        return f"ws://127.0.0.1:{port}/devtools/page/1"

    async def fake_cdp_connect(ws_url: str) -> _FakeCDP:
        return fake_cdp

    monkeypatch.setattr(bl_mod, "find_chromium", lambda _p="": "/fake/chrome")
    monkeypatch.setattr(bl_mod.BrowserLoginManager, "_launch_browser", fake_launch)
    monkeypatch.setattr(bl_mod.BrowserLoginManager, "_find_page_ws", fake_find_ws)
    monkeypatch.setattr(bl_mod.CDPSession, "connect", staticmethod(fake_cdp_connect))
    monkeypatch.setattr(bl_mod.muse, "renew_session", fake_renew)

    with _make_client(settings, _TrackingDriver(delay=0)) as client:
        # Seed an INVALID account with failures & cooldown
        r = client.post(
            "/admin/accounts",
            headers=admin,
            json={"label": "broken-acc", "cookies": {"hatch_sess": "old-dead-cookie"}},
        )
        assert r.status_code == 200
        acc_id = r.json()["account"]["id"]

        svc = client.app.state.services  # type: ignore[union-attr]
        acc = svc.pool.get(acc_id)
        assert acc is not None
        acc.status = AccountStatus.INVALID
        acc.last_error = "session rejected (401)"
        acc.cooldown_until = time.time() + 3600
        acc.fail_count = 5
        asyncio.run(svc.pool.upsert(acc))

        r = client.post(
            "/admin/login-browser",
            headers=admin,
            json={"account_id": acc_id},
        )
        assert r.status_code == 200
        job_id = r.json()["job"]["id"]

        done = _poll_job(client, admin, job_id)
        assert done["status"] == "succeeded"
        assert done["account_id"] == acc_id
        assert done["account"]["id"] == acc_id
        assert done["account"]["status"] == "active"

        updated = svc.pool.get(acc_id)
        assert updated is not None
        assert updated.status == AccountStatus.ACTIVE
        assert updated.last_error is None
        assert updated.cooldown_until == 0.0
        assert updated.fail_count == 0
        assert updated.cookies["hatch_sess"] == "fresh-sess-xyz"
        assert updated.cookie_expires["hatch_sess"] == 1950000000
        assert updated.label == "broken-acc"
        assert acc_id in retired_accounts


def test_user_closes_browser_early_marks_failed(
    settings: Settings,
    admin: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    launched_args: list[list[str]] = []
    fake_proc = _FakeProcess(exit_after_polls=2)
    fake_cdp = _FakeCDP([[]], fake_proc)

    async def fake_launch(self: Any, args: list[str]) -> _FakeProcess:
        launched_args.append(args)
        return fake_proc

    async def fake_find_ws(self: Any, port: int) -> str:
        return f"ws://127.0.0.1:{port}/devtools/page/1"

    async def fake_cdp_connect(ws_url: str) -> _FakeCDP:
        return fake_cdp

    monkeypatch.setattr(bl_mod, "find_chromium", lambda _p="": "/fake/chrome")
    monkeypatch.setattr(bl_mod.BrowserLoginManager, "_launch_browser", fake_launch)
    monkeypatch.setattr(bl_mod.BrowserLoginManager, "_find_page_ws", fake_find_ws)
    monkeypatch.setattr(bl_mod.CDPSession, "connect", staticmethod(fake_cdp_connect))

    with _make_client(settings) as client:
        r = client.post("/admin/login-browser", headers=admin, json={"label": "aborted"})
        assert r.status_code == 200
        job_id = r.json()["job"]["id"]

        done = _poll_job(client, admin, job_id)
        assert done["status"] == "failed"
        assert done["error"] == "Trình duyệt đã đóng trước khi hoàn tất đăng nhập"
        assert done["account"] is None

    profile_dir = _extract_profile_dir(launched_args[0])
    assert not profile_dir.exists()


def test_cancel_browser_login_and_conflict(
    settings: Settings,
    admin: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    launched_args: list[list[str]] = []
    fake_proc = _FakeProcess()
    fake_cdp = _FakeCDP([[]], fake_proc)

    async def fake_launch(self: Any, args: list[str]) -> _FakeProcess:
        launched_args.append(args)
        return fake_proc

    async def fake_find_ws(self: Any, port: int) -> str:
        return f"ws://127.0.0.1:{port}/devtools/page/1"

    async def fake_cdp_connect(ws_url: str) -> _FakeCDP:
        return fake_cdp

    monkeypatch.setattr(bl_mod, "find_chromium", lambda _p="": "/fake/chrome")
    monkeypatch.setattr(bl_mod.BrowserLoginManager, "_launch_browser", fake_launch)
    monkeypatch.setattr(bl_mod.BrowserLoginManager, "_find_page_ws", fake_find_ws)
    monkeypatch.setattr(bl_mod.CDPSession, "connect", staticmethod(fake_cdp_connect))

    with _make_client(settings) as client:
        # 404 on unknown job_id
        assert client.get("/admin/login-browser/missing", headers=admin).status_code == 404
        assert client.delete("/admin/login-browser/missing", headers=admin).status_code == 404

        r = client.post("/admin/login-browser", headers=admin, json={"label": "first"})
        assert r.status_code == 200
        job_id = r.json()["job"]["id"]

        # Starting a second window while one is open returns 409 Conflict
        r2 = client.post("/admin/login-browser", headers=admin, json={"label": "second"})
        assert r2.status_code == 409

        # Cancel via DELETE
        rc = client.delete(f"/admin/login-browser/{job_id}", headers=admin)
        assert rc.status_code == 200
        cancelled = rc.json()["job"]
        assert cancelled["status"] == "cancelled"
        assert fake_proc.terminated is True

    profile_dir = _extract_profile_dir(launched_args[0])
    assert not profile_dir.exists()


def test_proxy_with_credentials_uses_relay_and_retries_auth(
    settings: Settings,
    admin: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    launched_args: list[list[str]] = []
    fake_proc = _FakeProcess()
    fake_cdp = _FakeCDP(
        [
            [{"name": "hatch_sess", "value": "not-ready-yet", "expires": 1900000000}],
            [{"name": "hatch_sess", "value": "ready-now", "expires": 1900000000}],
        ],
        fake_proc,
    )
    renew_attempts: list[tuple[str, str]] = []

    async def fake_renew(
        cookies: dict[str, str],
        *,
        proxy: str = "",
        **_: Any,
    ) -> SessionInfo:
        renew_attempts.append((cookies["hatch_sess"], proxy))
        if cookies["hatch_sess"] == "not-ready-yet":
            raise UpstreamAuthError("session rejected (401)")
        return SessionInfo(
            ok=True,
            cookies=dict(cookies),
            cookie_expires={},
            meta={"session_status": "assigned"},
        )

    async def fake_launch(self: Any, args: list[str]) -> _FakeProcess:
        launched_args.append(args)
        return fake_proc

    async def fake_find_ws(self: Any, port: int) -> str:
        return f"ws://127.0.0.1:{port}/devtools/page/1"

    async def fake_cdp_connect(ws_url: str) -> _FakeCDP:
        return fake_cdp

    monkeypatch.setattr(bl_mod, "find_chromium", lambda _p="": "/fake/chrome")
    monkeypatch.setattr(bl_mod.BrowserLoginManager, "_launch_browser", fake_launch)
    monkeypatch.setattr(bl_mod.BrowserLoginManager, "_find_page_ws", fake_find_ws)
    monkeypatch.setattr(bl_mod.CDPSession, "connect", staticmethod(fake_cdp_connect))
    monkeypatch.setattr(bl_mod.muse, "renew_session", fake_renew)

    with _make_client(settings) as client:
        rp = client.post(
            "/admin/proxies",
            headers=admin,
            json={"name": "auth-px", "url": "http://user1:secret@10.0.0.2:8080"},
        )
        assert rp.status_code == 200
        proxy_id = rp.json()["data"][0]["id"]

        r = client.post(
            "/admin/login-browser",
            headers=admin,
            json={"label": "proxied-acc", "proxy_id": proxy_id},
        )
        assert r.status_code == 200
        job_id = r.json()["job"]["id"]

        done = _poll_job(client, admin, job_id)
        assert done["status"] == "succeeded"
        assert done["account"]["proxy_id"] == proxy_id

    # Browser received local ProxyRelay URL (no credentials on command line)
    proxy_flags = [a for a in launched_args[0] if a.startswith("--proxy-server=")]
    assert len(proxy_flags) == 1
    assert proxy_flags[0].startswith("--proxy-server=http://127.0.0.1:")
    assert "secret" not in proxy_flags[0]

    # muse.renew_session retried after 401 and received the full upstream proxy URL
    assert len(renew_attempts) == 2
    assert renew_attempts[0] == ("not-ready-yet", "http://user1:secret@10.0.0.2:8080")
    assert renew_attempts[1] == ("ready-now", "http://user1:secret@10.0.0.2:8080")


def test_shutdown_cleans_up_active_login_and_validates_inputs(
    settings: Settings,
    admin: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    launched_args: list[list[str]] = []
    fake_proc = _FakeProcess()
    fake_cdp = _FakeCDP([[]], fake_proc)

    async def fake_launch(self: Any, args: list[str]) -> _FakeProcess:
        launched_args.append(args)
        return fake_proc

    async def fake_find_ws(self: Any, port: int) -> str:
        return f"ws://127.0.0.1:{port}/devtools/page/1"

    async def fake_cdp_connect(ws_url: str) -> _FakeCDP:
        return fake_cdp

    monkeypatch.setattr(bl_mod, "find_chromium", lambda _p="": "/fake/chrome")
    monkeypatch.setattr(bl_mod.BrowserLoginManager, "_launch_browser", fake_launch)
    monkeypatch.setattr(bl_mod.BrowserLoginManager, "_find_page_ws", fake_find_ws)
    monkeypatch.setattr(bl_mod.CDPSession, "connect", staticmethod(fake_cdp_connect))

    with _make_client(settings) as client:
        # Unknown account_id -> 404
        r_missing_acc = client.post(
            "/admin/login-browser",
            headers=admin,
            json={"account_id": "acc_nonexistent"},
        )
        assert r_missing_acc.status_code == 404

        # Unknown proxy_id -> 400
        r_missing_px = client.post(
            "/admin/login-browser",
            headers=admin,
            json={"proxy_id": "px_nonexistent"},
        )
        assert r_missing_px.status_code == 400

        # Start an active job, then exit TestClient context to trigger lifespan shutdown()
        r = client.post("/admin/login-browser", headers=admin, json={"label": "during-shutdown"})
        assert r.status_code == 200
        job_id = r.json()["job"]["id"]
        # Give background task a moment to launch browser
        deadline = time.monotonic() + 2.0
        while not launched_args and time.monotonic() < deadline:
            time.sleep(0.01)
        assert len(launched_args) == 1

    # Lifespan shutdown() must have cancelled the job, terminated browser, and removed temp dir
    assert fake_proc.terminated is True
    profile_dir = _extract_profile_dir(launched_args[0])
    assert not profile_dir.exists()
    assert job_id.startswith("login_")


async def test_launch_browser_shows_window_on_windows(
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import subprocess
    from types import SimpleNamespace

    from muse2api.accounts import AccountPool, JsonAccountStore
    from muse2api.accounts.proxy_store import ProxyStore

    captured: dict[str, Any] = {}

    async def fake_exec(*cmd: str, **kwargs: Any) -> _FakeProcess:
        captured["cmd"] = cmd
        captured["kwargs"] = kwargs
        return _FakeProcess()

    monkeypatch.setattr(bl_mod.asyncio, "create_subprocess_exec", fake_exec)
    monkeypatch.setattr(bl_mod.os, "name", "nt")
    monkeypatch.setattr(bl_mod.subprocess, "STARTF_USESHOWWINDOW", 1, raising=False)
    monkeypatch.setattr(bl_mod.subprocess, "CREATE_NEW_PROCESS_GROUP", 512, raising=False)
    if not hasattr(subprocess, "STARTUPINFO"):
        monkeypatch.setattr(
            bl_mod.subprocess,
            "STARTUPINFO",
            lambda: SimpleNamespace(dwFlags=0, wShowWindow=0),
            raising=False,
        )

    mgr = bl_mod.BrowserLoginManager(
        settings,
        AccountPool(JsonAccountStore(settings.data_dir / "accounts.json")),
        ProxyStore(settings.data_dir / "proxies.json"),
        MockDriver(),
    )
    await mgr._launch_browser(["C:/fake/brave.exe", "--no-first-run"])
    si = captured["kwargs"]["startupinfo"]
    assert si.wShowWindow == 1
    assert si.dwFlags & 1
    assert captured["kwargs"]["creationflags"] == 512


