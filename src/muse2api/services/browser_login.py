"""One-click visible browser login for muse.ai accounts.

Launches a clean, temporary Chromium/Brave/Chrome/Edge window on a free
DevTools port with an isolated temporary profile directory, waits for the user
to complete login on ``https://muse.ai``, verifies the captured session via
``muse.renew_session(..., wake_vm=False)``, saves or updates the account in
``AccountPool``, and closes the temporary browser cleanly without clicking
Sign out.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import shutil
import socket
import subprocess
import tempfile
import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any

import httpx

from ..accounts.model import Account, AccountStatus
from ..accounts.pool import AccountPool
from ..accounts.proxy_store import ProxyStore
from ..config import Settings
from ..drivers.base import MuseDriver
from ..drivers.browser.cdp import CDPError, CDPSession
from ..drivers.browser.chromium import find_chromium
from ..errors import (
    Conflict,
    InvalidRequest,
    Muse2APIError,
    NotFound,
    UpstreamAuthError,
    UpstreamError,
)
from ..net.proxy import ProxyConfigError, ProxyRelay, parse_proxy
from ..upstream import muse

log = logging.getLogger(__name__)

_BROWSER_CLOSED_MSG = "Trình duyệt đã đóng trước khi hoàn tất đăng nhập"
_CANCELLED_MSG = "Đã hủy đăng nhập"
_TIMEOUT_MSG = "Hết thời gian chờ đăng nhập trình duyệt"
_ALREADY_OPEN_MSG = (
    "Đang có một cửa sổ đăng nhập đang mở; hãy hoàn tất hoặc hủy trước khi mở cửa sổ mới"
)
_MAX_KEPT_JOBS = 50


class LoginStatus(str, Enum):
    WAITING = "waiting"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class _BrowserClosedError(RuntimeError):
    """Raised when the user closes the temporary browser window early."""


@dataclass
class LoginJob:
    id: str = field(default_factory=lambda: "login_" + uuid.uuid4().hex[:10])
    status: LoginStatus = LoginStatus.WAITING
    account_id: str = ""
    label: str = ""
    proxy_id: str = ""
    account: dict[str, Any] | None = None
    error: str | None = None
    created_at: float = field(default_factory=time.time)
    _task: asyncio.Task[None] | None = field(default=None, repr=False)

    def public(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "status": self.status.value,
            "account_id": self.account_id,
            "label": self.label,
            "account": self.account,
            "error": self.error,
            "created_at": self.created_at,
        }


def _pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


async def _terminate_process(proc: asyncio.subprocess.Process | None) -> None:
    if proc is None or proc.returncode is not None:
        return
    with contextlib.suppress(ProcessLookupError, OSError):
        proc.terminate()
    try:
        await asyncio.wait_for(proc.wait(), timeout=5.0)
    except asyncio.TimeoutError:
        with contextlib.suppress(ProcessLookupError, OSError):
            proc.kill()
        with contextlib.suppress(asyncio.TimeoutError, ProcessLookupError, OSError):
            await asyncio.wait_for(proc.wait(), timeout=3.0)
    except (ProcessLookupError, OSError):
        pass


async def _remove_temp_dir(path: Path) -> None:
    """Delete the temporary profile directory with brief retries for Windows locks."""
    if not await asyncio.to_thread(path.exists):
        return
    for _ in range(6):
        try:
            await asyncio.to_thread(shutil.rmtree, path, False)
            return
        except FileNotFoundError:
            return
        except OSError:
            await asyncio.sleep(0.25)
    with contextlib.suppress(OSError):
        await asyncio.to_thread(shutil.rmtree, path, True)


def _extract_cookies(raw_cookies: list[dict[str, Any]]) -> tuple[dict[str, str], dict[str, int]]:
    cookies: dict[str, str] = {}
    expires: dict[str, int] = {}
    for entry in raw_cookies:
        name = str(entry.get("name") or "")
        value = str(entry.get("value") or "")
        if not name or not value:
            continue
        cookies[name] = value
        exp = entry.get("expires")
        if isinstance(exp, (int, float)) and exp > 0:
            expires[name] = int(exp)
    return cookies, expires


class BrowserLoginManager:
    """Manages one temporary visible browser login session at a time."""

    def __init__(
        self,
        settings: Settings,
        pool: AccountPool,
        proxies: ProxyStore,
        driver: MuseDriver,
        *,
        poll_interval: float = 1.5,
        timeout: float = 300.0,
        devtools_timeout: float = 30.0,
    ) -> None:
        self._settings = settings
        self._pool = pool
        self._proxies = proxies
        self._driver = driver
        self._poll_interval = poll_interval
        self._timeout = timeout
        self._devtools_timeout = devtools_timeout
        self._jobs: dict[str, LoginJob] = {}
        self._active_job_id: str | None = None
        self._pool.login_pending = self.is_reauthenticating

    def is_reauthenticating(self, account_id: str) -> bool:
        """Read-only guard for the exact slot being signed in by the owner."""
        job = self._jobs.get(self._active_job_id) if self._active_job_id else None
        return bool(job and job.status == LoginStatus.WAITING and job.account_id == account_id)

    def get(self, job_id: str) -> LoginJob | None:
        return self._jobs.get(job_id)

    def _has_active_job(self) -> bool:
        if not self._active_job_id:
            return False
        job = self._jobs.get(self._active_job_id)
        if job is None or job.status != LoginStatus.WAITING:
            self._active_job_id = None
            return False
        return True

    def _prune_old_jobs(self) -> None:
        if len(self._jobs) <= _MAX_KEPT_JOBS:
            return
        finished = [
            jid for jid, job in self._jobs.items()
            if job.status != LoginStatus.WAITING and jid != self._active_job_id
        ]
        for jid in finished[: max(0, len(self._jobs) - _MAX_KEPT_JOBS)]:
            self._jobs.pop(jid, None)

    async def start(
        self,
        *,
        label: str = "",
        account_id: str = "",
        proxy_id: str = "",
    ) -> LoginJob:
        if self._has_active_job():
            raise Conflict(_ALREADY_OPEN_MSG)

        existing: Account | None = None
        if account_id:
            # start() has not yielded yet: exclude the reverse race with the
            # pool reservation before publishing a login job on the event loop.
            if self._pool.maintenance_pending(account_id):
                raise Conflict("The account has a pending maintenance operation.")
            existing = self._pool.get(account_id)
            if existing is None:
                message = f"account '{account_id}' not found"
                raise NotFound(message)

        effective_proxy_id = proxy_id or (existing.proxy_id if existing else "")
        if not effective_proxy_id and not existing:
            all_px = self._proxies.all()
            ok_px = [p for p in all_px if isinstance(p.last_test, dict) and p.last_test.get("ok") is True]
            candidates = ok_px or [
                p for p in all_px
                if not isinstance(p.last_test, dict) or p.last_test.get("ok") is not False
            ]
            if candidates:
                counts = {p.id: 0 for p in candidates}
                for a in self._pool.all():
                    if a.proxy_id in counts:
                        counts[a.proxy_id] += 1
                effective_proxy_id = min(candidates, key=lambda p: counts[p.id]).id
        proxy_url = ""
        if effective_proxy_id:
            try:
                proxy_url = self._proxies.get(effective_proxy_id).url
            except NotFound as exc:
                raise InvalidRequest(exc.message) from None
        elif self._settings.browser_proxy:
            proxy_url = self._settings.browser_proxy

        if proxy_url:
            try:
                parse_proxy(proxy_url)
            except ProxyConfigError as exc:
                raise InvalidRequest(str(exc)) from None

        try:
            executable = find_chromium(self._settings.chromium_path)
        except FileNotFoundError as exc:
            raise Muse2APIError(str(exc), code="browser_not_found") from None

        job = LoginJob(
            account_id=account_id,
            label=label or (existing.label if existing else ""),
            proxy_id=effective_proxy_id,
        )
        self._jobs[job.id] = job
        self._active_job_id = job.id
        self._prune_old_jobs()

        job._task = asyncio.create_task(
            self._run_job(
                job,
                executable=executable,
                explicit_label=label,
                explicit_proxy_id=proxy_id,
                proxy_url=proxy_url,
            ),
            name=f"browser-login-{job.id}",
        )
        return job

    async def cancel(self, job_id: str) -> bool:
        job = self._jobs.get(job_id)
        if job is None or job.status != LoginStatus.WAITING:
            return False
        job.status = LoginStatus.CANCELLED
        job.error = _CANCELLED_MSG
        if self._active_job_id == job_id:
            self._active_job_id = None
        task = job._task
        if task is not None and not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        return True

    async def shutdown(self) -> None:
        tasks: list[asyncio.Task[None]] = []
        for job in list(self._jobs.values()):
            if job.status == LoginStatus.WAITING:
                job.status = LoginStatus.CANCELLED
                job.error = _CANCELLED_MSG
            if job._task is not None and not job._task.done():
                job._task.cancel()
                tasks.append(job._task)
        self._active_job_id = None
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    def _build_args(
        self,
        executable: str,
        port: int,
        profile_dir: Path,
        browser_proxy: str,
    ) -> list[str]:
        site_url = self._settings.site_url or muse.SITE
        args = [
            executable,
            f"--remote-debugging-port={port}",
            "--remote-allow-origins=*",
            f"--user-data-dir={profile_dir}",
            "--no-first-run",
            "--no-default-browser-check",
            "--window-size=1100,820",
            site_url,
        ]
        if browser_proxy:
            args.insert(1, f"--proxy-server={browser_proxy}")
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            args.insert(1, "--no-sandbox")
        return args

    async def _launch_browser(self, args: list[str]) -> asyncio.subprocess.Process:
        extra: dict[str, Any] = {}
        if os.name == "nt":
            si = subprocess.STARTUPINFO()
            si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            si.wShowWindow = 1  # SW_SHOWNORMAL — override inherited SW_HIDE from hidden watchdog
            extra["startupinfo"] = si
            extra["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            extra["start_new_session"] = True
        return await asyncio.create_subprocess_exec(
            *args,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
            **extra,
        )

    async def _find_page_ws(self, port: int) -> str | None:
        try:
            async with httpx.AsyncClient(timeout=2.0, trust_env=False) as client:
                resp = await client.get(f"http://127.0.0.1:{port}/json")
                targets = resp.json()
        except (httpx.HTTPError, ValueError):
            return None
        if not isinstance(targets, list):
            return None
        for target in targets:
            if isinstance(target, dict) and target.get("type") == "page":
                ws_url = target.get("webSocketDebuggerUrl")
                if isinstance(ws_url, str) and ws_url:
                    return ws_url
        return None

    async def _wait_for_cdp(
        self,
        port: int,
        proc: asyncio.subprocess.Process,
    ) -> CDPSession:
        deadline = time.monotonic() + self._devtools_timeout
        while time.monotonic() < deadline:
            if proc.returncode is not None:
                raise _BrowserClosedError(_BROWSER_CLOSED_MSG)
            if ws_url := await self._find_page_ws(port):
                try:
                    return await CDPSession.connect(ws_url)
                except Exception as exc:  # noqa: BLE001
                    log.debug("browser login CDP connect retry: %s", exc)
            await asyncio.sleep(min(0.3, self._poll_interval))
        if proc.returncode is not None:
            raise _BrowserClosedError(_BROWSER_CLOSED_MSG)
        message = "Không thể kết nối tới cửa sổ trình duyệt (DevTools timeout)"
        raise RuntimeError(message)

    async def _save_account(
        self,
        *,
        account_id: str,
        explicit_label: str,
        explicit_proxy_id: str,
        effective_proxy_id: str,
        cookies: dict[str, str],
        cookie_expires: dict[str, int],
        meta: dict[str, Any],
    ) -> Account:
        now = time.time()
        if account_id:
            acc = self._pool.get(account_id)
            if acc is None:
                message = f"account '{account_id}' not found"
                raise NotFound(message)
            acc.cookies = cookies
            acc.cookie_expires = cookie_expires
            acc.status = AccountStatus.ACTIVE
            acc.last_error = None
            acc.cooldown_until = 0.0
            acc.fail_count = 0
            acc.meta.update(meta)
            acc.meta["renewed_at"] = now
            if explicit_label:
                acc.label = explicit_label
            if explicit_proxy_id:
                acc.proxy_id = explicit_proxy_id
            await self._pool.upsert(acc)
            if hasattr(self._driver, "proxy_changed"):
                await self._driver.proxy_changed(acc)
            if forget := getattr(self._driver, "forget_quota", None):
                forget(acc.id)
            return acc

        acc = Account(
            label=explicit_label,
            cookies=cookies,
            cookie_expires=cookie_expires,
            proxy_id=effective_proxy_id,
            meta={**meta, "renewed_at": now},
        )
        await self._pool.upsert(acc)
        return acc

    async def _run_job(
        self,
        job: LoginJob,
        *,
        executable: str,
        explicit_label: str,
        explicit_proxy_id: str,
        proxy_url: str,
    ) -> None:
        profile_dir = Path(tempfile.mkdtemp(prefix="muse-login-"))
        relay: ProxyRelay | None = None
        proc: asyncio.subprocess.Process | None = None
        cdp: CDPSession | None = None
        site_url = self._settings.site_url or muse.SITE

        try:
            browser_proxy = ""
            if proxy_url:
                parsed = parse_proxy(proxy_url)
                if parsed.username or parsed.password or parsed.scheme == "https":
                    relay = ProxyRelay(parsed)
                    browser_proxy = await relay.start()
                else:
                    browser_proxy = parsed.url

            port = _pick_free_port()
            args = self._build_args(executable, port, profile_dir, browser_proxy)
            log.info("browser login %s: launching %s on port %d", job.id, executable, port)
            proc = await self._launch_browser(args)
            cdp = await self._wait_for_cdp(port, proc)
            with contextlib.suppress(Exception):
                await cdp.send("Page.bringToFront")

            deadline = time.monotonic() + self._timeout
            while time.monotonic() < deadline:
                if proc.returncode is not None:
                    raise _BrowserClosedError(_BROWSER_CLOSED_MSG)

                if cdp.closed:
                    # The initial tab may have been replaced; check if another page exists.
                    ws_url = await self._find_page_ws(port)
                    if not ws_url or proc.returncode is not None:
                        raise _BrowserClosedError(_BROWSER_CLOSED_MSG)
                    cdp = await CDPSession.connect(ws_url)

                try:
                    res = await cdp.send("Network.getCookies", {"urls": [site_url]})
                except CDPError:
                    if proc.returncode is not None:
                        raise _BrowserClosedError(_BROWSER_CLOSED_MSG) from None
                    ws_url = await self._find_page_ws(port)
                    if not ws_url:
                        raise _BrowserClosedError(_BROWSER_CLOSED_MSG) from None
                    await cdp.close()
                    cdp = await CDPSession.connect(ws_url)
                    await asyncio.sleep(self._poll_interval)
                    continue

                raw_cookies = res.get("cookies") if isinstance(res, dict) else []
                cookies, cookie_expires = _extract_cookies(
                    raw_cookies if isinstance(raw_cookies, list) else [],
                )
                if cookies.get("hatch_sess"):
                    try:
                        info = await muse.renew_session(
                            cookies,
                            wake_vm=False,
                            proxy=proxy_url,
                        )
                    except UpstreamAuthError:
                        log.debug("browser login %s: hatch_sess not yet accepted", job.id)
                    except (UpstreamError, httpx.HTTPError) as exc:
                        log.warning(
                            "browser login %s: session check transient error: %s",
                            job.id,
                            exc,
                        )
                    else:
                        if info.ok:
                            merged_cookies = {**cookies, **info.cookies}
                            merged_expires = {**cookie_expires, **info.cookie_expires}
                            merged_expires = {
                                k: v for k, v in merged_expires.items() if k in merged_cookies
                            }
                            acc = await self._save_account(
                                account_id=job.account_id,
                                explicit_label=explicit_label,
                                explicit_proxy_id=explicit_proxy_id,
                                effective_proxy_id=job.proxy_id,
                                cookies=merged_cookies,
                                cookie_expires=merged_expires,
                                meta=info.meta,
                            )
                            job.account_id = acc.id
                            job.label = acc.label
                            job.account = acc.public()
                            job.status = LoginStatus.SUCCEEDED
                            log.info("browser login %s succeeded -> account %s", job.id, acc.id)
                            return

                await asyncio.sleep(self._poll_interval)

            job.status = LoginStatus.FAILED
            job.error = _TIMEOUT_MSG
        except asyncio.CancelledError:
            if job.status == LoginStatus.WAITING:
                job.status = LoginStatus.CANCELLED
                job.error = _CANCELLED_MSG
            raise
        except _BrowserClosedError as exc:
            if job.status == LoginStatus.WAITING:
                job.status = LoginStatus.FAILED
                job.error = str(exc)
        except Exception as exc:  # noqa: BLE001
            log.exception("browser login %s failed", job.id)
            if job.status == LoginStatus.WAITING:
                job.status = LoginStatus.FAILED
                job.error = str(exc)
        finally:
            if self._active_job_id == job.id:
                self._active_job_id = None
            if cdp is not None:
                await cdp.close()
            await _terminate_process(proc)
            if relay is not None:
                await relay.close()
            await _remove_temp_dir(profile_dir)
