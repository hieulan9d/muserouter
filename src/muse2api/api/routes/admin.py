"""Admin API: account pool management, status, tasks, client keys and the request log.

The ``/dashboard`` page is built on these endpoints, and so is the browser
extension for one-click cookie import (served by ``GET /admin/extension.zip``).
"""

from __future__ import annotations

import asyncio
import contextlib
import hmac
import io
import json
import time
import zipfile
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path
from typing import Annotated, Any, Literal, cast

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field

from ... import __version__
from ...accounts.keepalive import renew_account
from ...accounts.model import Account, AccountStatus
from ...accounts.pool import AccountPool
from ...accounts.proxy_store import ProxyEntry
from ...accounts.video_recovery import check_account_video_recovery, is_quota_limited
from ...auth.keys import ApiKey
from ...core.image_checks import DEFAULT_WEEKLY_COOLDOWN_S, parse_reset_timestamp
from ...core.models import resolve_model
from ...drivers.base import ProgressCallback, VideoRequest
from ...errors import Conflict, InvalidRequest, Muse2APIError, NotFound, Unauthorized
from ...net.exit_ip import probe_proxy
from ...net.proxy import ProxyConfigError
from ...services.container import Services
from ...services.events import current_job_id
from ...services.gateway import Gateway
from ...services.request_log import RequestQuery
from ...upstream.muse import missing_session_cookies
from ..deps import get_services, public_base, require_admin_key
from ..schemas import (
    AccountCreate,
    AccountsImportRequest,
    AccountUpdate,
    KeyCreate,
    KeyUpdate,
    ProxyCreate,
    ProxyTest,
    ProxyUpdate,
)

router = APIRouter(prefix="/admin", tags=["admin"], dependencies=[Depends(require_admin_key)])
events_router = APIRouter(prefix="/admin", tags=["admin"])

EXTENSION_DIR = Path(__file__).resolve().parents[2] / "web" / "extension"
"""Unpacked Chrome extension that imports muse.ai cookies into this gateway."""


def _parse_cookie_header(value: str) -> dict[str, str]:
    """Parse a raw ``Cookie`` header string into a name -> value dict."""
    cookies: dict[str, str] = {}
    for raw_part in value.split(";"):
        part = raw_part.strip()
        if not part or "=" not in part:
            continue
        name, _, val = part.partition("=")
        name = name.strip()
        if name:
            cookies[name] = val.strip()
    return cookies


def _parse_cookie_list(value: list[Any]) -> tuple[dict[str, str], dict[str, int]]:
    """Parse a cookie-export list into ``(cookies, cookie_expires)``."""
    cookies: dict[str, str] = {}
    expires: dict[str, int] = {}
    for i, entry in enumerate(value):
        if not isinstance(entry, dict):
            message = f"cookies[{i}] must be an object with 'name' and 'value'"
            raise InvalidRequest(message)
        e = cast(dict[str, Any], entry)
        if not e.get("name"):
            message = f"cookies[{i}] must be an object with 'name' and 'value'"
            raise InvalidRequest(message)
        name = str(e["name"])
        cookies[name] = str(e.get("value", ""))
        exp = e.get("expirationDate")
        if exp is not None:
            try:
                expires[name] = int(float(exp))
            except (TypeError, ValueError):
                message = f"cookies[{i}].expirationDate is not a number"
                raise InvalidRequest(message) from None
    return cookies, expires


def parse_cookies(value: Any) -> tuple[dict[str, str], dict[str, int]]:
    """Normalise the three cookie import formats into ``(cookies, cookie_expires)``.

    ``cookie_expires`` maps cookie name -> unix expiry seconds; only cookie-export
    lists carry expiry info, the other formats return an empty dict.
    """
    if isinstance(value, dict):
        return dict(cast(dict[str, Any], value)), {}
    if isinstance(value, str):
        return _parse_cookie_header(value), {}
    if isinstance(value, list):
        return _parse_cookie_list(cast(list[Any], value))
    message = "cookies must be a dict, a raw 'Cookie' header string, or a cookie-export list"
    raise InvalidRequest(message)


def _build_account(item: AccountCreate) -> Account:
    """Build an Account from a create payload, normalising the cookie format first."""
    cookies, expires = parse_cookies(item.cookies)
    cookies = {k: v for k, v in cookies.items() if v}
    expires = {k: v for k, v in expires.items() if k in cookies}
    if not cookies:
        message = "cookies must not be empty"
        raise InvalidRequest(message)
    return Account(label=item.label, cookies=cookies,
                   cookie_expires={**expires, **item.cookie_expires}, enabled=item.enabled,
                   proxy_id=item.proxy_id, priority=item.priority)


def _get(svc: Services, account_id: str) -> Account:
    acc = svc.pool.get(account_id)
    if acc is None:
        message = f"account '{account_id}' not found"
        raise NotFound(message)
    return acc


@router.get("/status")
async def status(svc: Annotated[Services, Depends(get_services)]) -> dict[str, Any]:
    return {
        "version": __version__,
        "driver": await svc.driver.health(),
        "capabilities": svc.driver.capabilities.__dict__,
        "accounts": svc.pool.stats(),
        "availability":svc.pool.availability(),
        "features": {
            "sample_video_reuse_enabled": svc.settings.sample_video_reuse_enabled,
            "gemini_enabled": svc.gemini is not None,
        },
    }


@router.get("/accounts")
async def list_accounts(svc: Annotated[Services, Depends(get_services)]) -> dict[str, Any]:
    return accounts_snapshot(svc.pool)


def accounts_snapshot(pool: AccountPool) -> dict[str, Any]:
    """A single pool read per refresh, never a per-card request to the provider."""
    ready = {a.id for a in pool._candidates((), "video")[0]}
    rows = [{**a.public(), "readiness": pool.probe_status(a, video_candidates=ready)}
            for a in pool.all()]
    return {"data": rows, "availability": pool.availability(),
            "probes": {"server_time": pool.wall_time(),
                       "active": sum(row["readiness"]["probing"] for row in rows),
                       "limit": pool.probe_limit}}


@router.post("/accounts/{account_id}/probe")
async def schedule_probe(account_id: str,
                         svc: Annotated[Services, Depends(get_services)]) -> dict[str, bool]:
    """Queue only one read-only session check; never renew, refresh quota, or submit."""
    return {"ok": True, "changed": await svc.pool.request_probe(_get(svc, account_id))}


@router.post("/accounts/{account_id}/probe/pause")
async def pause_probe(account_id: str,
                      svc: Annotated[Services, Depends(get_services)]) -> dict[str, bool]:
    return {"ok": True, "changed": await svc.pool.set_probe_paused(_get(svc, account_id), True)}


@router.post("/accounts/{account_id}/probe/resume")
async def resume_probe(account_id: str,
                       svc: Annotated[Services, Depends(get_services)]) -> dict[str, bool]:
    return {"ok": True, "changed": await svc.pool.set_probe_paused(_get(svc, account_id), False)}


def _healthy_proxies(svc: Services) -> list[ProxyEntry]:
    """Return proxies eligible for auto-assignment: tested OK first, else untested; never failed."""
    all_px = svc.proxies.all()
    if not all_px:
        return []
    ok = [p for p in all_px if isinstance(p.last_test, dict) and p.last_test.get("ok") is True]
    if ok:
        return ok
    return [p for p in all_px if not isinstance(p.last_test, dict) or p.last_test.get("ok") is not False]


def _pick_least_loaded_proxy(svc: Services) -> str:
    candidates = _healthy_proxies(svc)
    if not candidates:
        return ""
    counts: dict[str, int] = {p.id: 0 for p in candidates}
    for acc in svc.pool.all():
        if acc.proxy_id in counts:
            counts[acc.proxy_id] += 1
    return min(candidates, key=lambda p: counts[p.id]).id


async def _add_account(svc: Services, item: AccountCreate) -> Account:
    acc = _build_account(item)
    async with svc.proxies.lock:
        if acc.proxy_id:
            _check_proxy_id(svc, acc.proxy_id)
        else:
            acc.proxy_id = _pick_least_loaded_proxy(svc)
        await svc.pool.upsert(acc)
    return acc


def _check_proxy_id(svc: Services, proxy_id: str) -> None:
    if not proxy_id:
        return
    try:
        svc.proxies.get(proxy_id)
    except NotFound as e:
        raise InvalidRequest(e.message) from None


@router.post("/accounts")
async def create_account(body: AccountCreate, svc: Annotated[Services, Depends(get_services)]) -> dict[str, Any]:
    acc = await _add_account(svc, body)
    return {"account": acc.public(), "missing_cookies": missing_session_cookies(acc.cookies)}


@router.post("/accounts/import")
async def import_accounts(body: AccountsImportRequest,
                          svc: Annotated[Services, Depends(get_services)]) -> dict[str, Any]:
    """Import several accounts in one request; a failing entry does not abort the batch."""
    results: list[dict[str, Any]] = []
    for i, item in enumerate(body.accounts):
        try:
            acc = await _add_account(svc, item)
        except Muse2APIError as e:
            results.append({"index": i, "ok": False, "error": e.message, "code": e.code})
            continue
        results.append({"index": i, "ok": True, "account": acc.public(),
                        "missing_cookies": missing_session_cookies(acc.cookies)})
    return {"data": results}


@router.patch("/accounts/{account_id}")
async def update_account(account_id: str, body: AccountUpdate,
                         svc: Annotated[Services, Depends(get_services)]) -> dict[str, Any]:
    cookies: dict[str, str] | None = None
    expires: dict[str, int] = {}
    if body.cookies is not None:  # parsed first: a bad paste must change nothing
        parsed, expires = parse_cookies(body.cookies)
        cookies = {k: v for k, v in parsed.items() if v}
        if not isinstance(body.cookies, dict) and (missing := missing_session_cookies(cookies)):
            message = f"missing cookie: {', '.join(missing)}"
            raise InvalidRequest(message)
    async with svc.proxies.lock:
        acc = _get(svc, account_id)
        moved = body.proxy_id is not None and body.proxy_id != acc.proxy_id
        if moved:
            _check_proxy_id(svc, body.proxy_id or "")
            acc.proxy_id = body.proxy_id or ""
            if acc.status == AccountStatus.COOLING and acc.video_hold is None:  # a bad proxy may be why
                acc.status, acc.cooldown_until, acc.last_error = AccountStatus.ACTIVE, 0.0, None
            await svc.pool.upsert(acc)
    if moved:
        await svc.driver.proxy_changed(acc)
    if body.label is not None:
        acc.label = body.label
    if body.enabled is not None:
        acc.enabled = body.enabled
    if body.priority is not None:
        acc.priority = body.priority
    if cookies is not None:
        acc.cookies = cookies
        acc.cookie_expires = {k: v for k, v in expires.items() if k in cookies}
        # Fresh cookies give an invalid account another chance.
        acc.status = AccountStatus.ACTIVE
        acc.last_error = None
    if body.cookie_expires is not None:
        acc.cookie_expires = body.cookie_expires
    await svc.pool.upsert(acc)
    if cookies is not None:
        # Open tabs still hold the old cookies; the same retirement as for a new route.
        await svc.driver.proxy_changed(acc)
        if forget := getattr(svc.driver, "forget_quota", None):
            forget(acc.id)
    return {"account": acc.public()}


@router.delete("/accounts/{account_id}")
async def delete_account(account_id: str, svc: Annotated[Services, Depends(get_services)]) -> dict[str, Any]:
    if not await svc.pool.remove(account_id):
        message = f"account '{account_id}' not found"
        raise NotFound(message)
    return {"deleted": account_id}


@router.post("/accounts/{account_id}/reset")
async def reset_account(account_id: str, svc: Annotated[Services, Depends(get_services)]) -> dict[str, Any]:
    acc = _get(svc, account_id)
    acc.meta.pop("video_hold", None)
    acc.meta["video_asked_at"] = time.time()  # the daily question must not hide it again at once
    acc.status, acc.cooldown_until, acc.last_error = AccountStatus.ACTIVE, 0.0, None
    acc.meta.pop("kind_blocked_until", None)  # e.g. video after an unconfirmed VM wake
    acc.meta.pop("wake_blocked_until", None)
    await svc.pool.upsert(acc)
    return {"account": acc.public()}


@router.post("/accounts/{account_id}/renew")
async def renew(account_id: str, svc: Annotated[Services, Depends(get_services)]) -> dict[str, Any]:
    _get(svc, account_id)
    return await renew_account(svc.pool, svc.driver, account_id)


_TEST_VIDEO_PROMPT = "A small blue ceramic cup on a wooden table, steam rising gently. No speech, no text."


@router.post("/accounts/{account_id}/test-video")
async def test_video(account_id: str, request: Request,
                     svc: Annotated[Services, Depends(get_services)]) -> dict[str, Any]:
    """Make a real 3-second video on this account (it spends quota). Runs as a
    background task, listed with the other tasks."""
    acc = _get(svc, account_id)

    async def clear_blocks() -> None:
        # Video generation succeeded: clear any stale VM-wake video block/failure flag.
        changed = False
        if acc.meta.get("vm_wake_ok") is False:
            acc.meta["vm_wake_ok"] = None
            changed = True
        if acc.meta.pop("wake_blocked_until", None) is not None:
            changed = True
        raw_blocks = acc.meta.get("kind_blocked_until")
        if isinstance(raw_blocks, dict) and "video" in raw_blocks:
            del raw_blocks["video"]
            changed = True
        if changed:
            await svc.pool.upsert(acc)

    return await start_video_test(svc, request, acc, svc.gateway, resolve_model(None, "video").id, clear_blocks)


async def start_video_test(svc: Services, request: Request, acc: Account, gateway: Gateway, model: str,
                           on_success: Callable[[], Awaitable[None]] | None = None) -> dict[str, Any]:
    if any(not t.finished and t.request.get("test_account_id") == acc.id for t in svc.tasks.list(500)):
        message = "a video test is already running for this account"
        raise Conflict(message)
    base = public_base(request)
    prompt_tokens = max(1, len(_TEST_VIDEO_PROMPT) // 4)
    completion_tokens = 2500 * 3
    total_tokens = prompt_tokens + completion_tokens
    job_id_holder: list[str] = []

    async def runner(progress: ProgressCallback) -> dict[str, Any]:
        job_id = job_id_holder[0]

        def on_prog(pct: int) -> None:
            progress(pct)
            svc.events.update_job(job_id, stage="generating", progress=pct)

        req = VideoRequest(prompt=_TEST_VIDEO_PROMPT, model=model, size="9:16", duration=3,
                           timeout=svc.settings.video_timeout, on_progress=on_prog)
        tok = current_job_id.set(job_id)
        try:
            result = await gateway.generate_video_on(acc.id, req)
            if on_success:
                await on_success()
            name = await asyncio.to_thread(svc.media.save, result.data, result.mime, prefix="vid")
            media_url = f"{base}/v1/media/{name}"
            svc.events.finish_job(
                job_id,
                status="succeeded",
                media_url=media_url,
                media_mime=result.mime,
                total_tokens=total_tokens,
            )
            return {"url": media_url, "mime": result.mime}
        except BaseException as exc:
            svc.events.finish_job(
                job_id,
                status="failed",
                error=str(exc) or type(exc).__name__,
            )
            raise
        finally:
            current_job_id.reset(tok)

    meta: dict[str, Any] = {"model": model, "prompt": f"[Test 3s] {acc.label or acc.id}",
                            "duration": 3, "test_account_id": acc.id}
    task = svc.tasks.submit("video", meta, runner)
    job_id_holder.append(task.id)
    svc.events.start_job(
        task.id,
        kind="video",
        model=model,
        prompt=meta["prompt"][:140],
        key_name="admin",
        account_id=acc.id,
        account_label=acc.label or acc.id,
    )
    await svc.requests.add({
        "ts": task.created_at,
        "method": "POST",
        "path": request.url.path,
        "model": model,
        "key_id": "admin",
        "key_name": "admin",
        "account_id": acc.id,
        "status_code": 200,
        "latency_ms": 0,
        "stream": 0,
        "poll": 0,
        "task_id": task.id,
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "total_tokens": total_tokens,
    })
    return {"task_id": task.id}


@router.get("/accounts/{account_id}/quota")
async def account_quota(account_id: str,
                        svc: Annotated[Services, Depends(get_services)],
                        *, refresh: bool = False) -> dict[str, Any]:
    """Ask the active driver for the account's quota snapshot and persist it in ``meta``.

    The browser driver caches each account's snapshot for 30 minutes
    (``MUSE2API_QUOTA_CACHE_S``); ``?refresh=1`` reads the page again. It answers
    409 while every tab of the account is serving a request. Drivers that do not
    implement ``MuseDriver.quota`` raise ``FeatureNotImplemented`` (HTTP 501).
    """
    acc = _get(svc, account_id)
    async with svc.pool.reserve_renewal(acc, automatic=False) as allowed:
        if not allowed:
            raise Conflict("Account busy; read quota when it is idle.")
        epoch = svc.pool.readiness(acc).epoch
        forget = getattr(svc.driver, "forget_quota", None)
        if refresh and forget:
            forget(acc.id)
        snapshot = await svc.driver.quota(acc.model_copy(deep=True))
        if svc.pool.get(acc.id) is not acc or svc.pool.readiness(acc).epoch is not epoch:
            if forget:
                forget(acc.id)
            raise Conflict("Account session changed during quota read.")
        acc.meta["quota"] = {"checked_at": time.time(), **snapshot}
        pct = snapshot.get("weekly_used_pct")
        if isinstance(pct, (int, float)):
            now = time.time()
            if pct >= 100:
                reset_ts = parse_reset_timestamp(str(snapshot.get("resets_at") or ""), now=now)
                acc.status = AccountStatus.COOLING
                acc.cooldown_until = max(acc.cooldown_until, reset_ts or (now + DEFAULT_WEEKLY_COOLDOWN_S))
                resets_note = f" (đặt lại: {snapshot['resets_at']})" if snapshot.get("resets_at") else ""
                acc.last_error = f"Tài khoản Muse AI đã đạt giới hạn tuần (100%){resets_note}."
            elif (acc.video_hold is None  # these are tokens; they say nothing about videos
                  and acc.status == AccountStatus.COOLING
                  and any(k in (acc.last_error or "").lower() for k in ("quota", "giới hạn", "hạn mức", "limit"))):
                acc.status = AccountStatus.ACTIVE
                acc.cooldown_until = 0.0
                acc.last_error = None
        await svc.pool.persist()
        return {"account_id": acc.id, "quota": acc.meta["quota"]}


@router.post("/accounts/video-recovery")
async def bulk_video_recovery(
    svc: Annotated[Services, Depends(get_services)],
    *,
    only_limited: bool = True,
) -> dict[str, Any]:
    """Ask Muse for the rolling 7-day video recovery time across quota-limited accounts."""
    now = time.time()
    targets = [
        acc for acc in svc.pool.all()
        if acc.enabled and acc.status != AccountStatus.INVALID
        and (not only_limited or is_quota_limited(acc, now=now))
    ]
    results: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    for acc in targets:
        try:
            rec = await check_account_video_recovery(
                svc.pool, svc.driver, acc, automatic=False, events=svc.events,
            )
            results.append({
                "account_id": acc.id,
                "label": acc.label or acc.id,
                "video_recovery": rec,
                "video_hold": acc.video_hold,
                "cooldown_until": acc.cooldown_until,
                "status": acc.status.value,
            })
        except Exception as exc:
            errors.append({
                "account_id": acc.id,
                "label": acc.label or acc.id,
                "error": str(exc),
            })
    return {
        "total": len(targets),
        "checked": len(results),
        "found": sum(1 for r in results if r["video_recovery"].get("found")),
        "results": results,
        "errors": errors,
    }


@router.post("/accounts/{account_id}/video-recovery")
async def account_video_recovery(
    account_id: str,
    svc: Annotated[Services, Depends(get_services)],
) -> dict[str, Any]:
    """Ask Muse when the first video in the rolling 7-day window drops off and sync cooldown."""
    acc = _get(svc, account_id)
    rec = await check_account_video_recovery(
        svc.pool, svc.driver, acc, automatic=False, events=svc.events,
    )
    return {
        "account_id": acc.id,
        "video_recovery": rec,
        "video_hold": acc.video_hold,
        "cooldown_until": acc.cooldown_until,
        "status": acc.status.value,
    }


# ---- 1-click browser login ----
class BrowserLoginStart(BaseModel):
    label: str = Field(default="", max_length=100)
    account_id: str = ""
    proxy_id: str = ""


@router.post("/login-browser")
async def start_browser_login(
    body: BrowserLoginStart,
    svc: Annotated[Services, Depends(get_services)],
) -> dict[str, Any]:
    job = await svc.browser_login.start(
        label=body.label.strip(),
        account_id=body.account_id.strip(),
        proxy_id=body.proxy_id.strip(),
    )
    return {"job": job.public()}


@router.get("/login-browser/{job_id}")
async def get_browser_login(
    job_id: str,
    svc: Annotated[Services, Depends(get_services)],
) -> dict[str, Any]:
    job = svc.browser_login.get(job_id)
    if job is None:
        message = f"login job '{job_id}' not found"
        raise NotFound(message)
    return {"job": job.public()}


@router.delete("/login-browser/{job_id}")
async def cancel_browser_login(
    job_id: str,
    svc: Annotated[Services, Depends(get_services)],
) -> dict[str, Any]:
    job = svc.browser_login.get(job_id)
    if job is None:
        message = f"login job '{job_id}' not found"
        raise NotFound(message)
    await svc.browser_login.cancel(job_id)
    return {"job": job.public()}


@router.get("/extension.zip")
async def extension_zip() -> Response:
    """The cookie-import browser extension, zipped in memory for "Load unpacked"."""
    root = EXTENSION_DIR
    # No symlinks (they could point outside the directory) and no dotfiles.
    files = sorted(f for f in root.rglob("*")
                   if f.is_file() and not f.is_symlink()
                   and not any(part.startswith(".") for part in f.relative_to(root).parts)
                   ) if root.is_dir() else []
    if not files:
        message = "the browser extension is not bundled with this server"
        raise NotFound(message)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for f in files:
            zf.write(f, f"muse2api-extension/{f.relative_to(root).as_posix()}")
    return Response(buf.getvalue(), media_type="application/zip", headers={
        "Content-Disposition": 'attachment; filename="muse2api-extension.zip"'})


@router.get("/resources")
async def resource_status(svc: Annotated[Services, Depends(get_services)]) -> dict[str, Any]:
    snapshot = svc.resources.snapshot()
    snapshot["settings"]["idle_seconds"] = svc.settings.tab_idle_timeout
    return snapshot


@router.put("/resources")
async def configure_resources(body: dict[str, Any], svc: Annotated[Services, Depends(get_services)]) -> dict[str, Any]:
    try:
        snapshot = svc.resources.configure(body)
    except ValueError as exc:
        raise InvalidRequest(str(exc)) from exc
    svc.settings.tab_idle_timeout = svc.resources.effective_idle_seconds
    if svc.settings.max_open_tabs > 0 and svc.settings.max_open_tabs < svc.resources.effective_max_concurrent + 4:
        svc.settings.max_open_tabs = svc.resources.effective_max_concurrent + 4
    return snapshot


@router.post("/resources/cleanup")
async def cleanup_media(svc: Annotated[Services, Depends(get_services)]) -> dict[str, int]:
    removed = await asyncio.to_thread(svc.media.prune, svc.settings.media_retention_days * 86400)
    return {"removed": removed}


@router.get("/tasks")
async def list_tasks(svc: Annotated[Services, Depends(get_services)],
                     limit: int = 100) -> dict[str, Any]:
    # Credential scope and request binding are internal replay barriers, not UI data.
    return {"data": [t.model_dump(mode="json", exclude={
        "execution": True, "request": {"scope", "signature", "input_manifest"},
    }) for t in svc.tasks.list(limit)]}


@router.delete("/tasks")
async def clear_tasks(svc: Annotated[Services, Depends(get_services)],
                      *, failed_only: bool = False) -> dict[str, Any]:
    return {"deleted": svc.tasks.clear(failed_only=failed_only)}


@router.post("/tasks/{task_id}/cancel")
async def cancel_task(task_id: str, svc: Annotated[Services, Depends(get_services)]) -> dict[str, Any]:
    return {"cancelled": await svc.tasks.cancel(task_id)}


# ---- proxies ----
def _users(svc: Services, proxy_id: str) -> list[Account]:
    return [a for a in svc.pool.all() if a.proxy_id == proxy_id]


def _proxy_view(svc: Services, entry: ProxyEntry) -> dict[str, Any]:
    return {**entry.public(), "accounts": [a.id for a in _users(svc, entry.id)]}


@router.get("/proxies")
async def list_proxies(svc: Annotated[Services, Depends(get_services)]) -> dict[str, Any]:
    return {"data": [_proxy_view(svc, e) for e in svc.proxies.all()]}


@router.post("/proxies")
async def create_proxies(body: ProxyCreate,
                         svc: Annotated[Services, Depends(get_services)]) -> dict[str, Any]:
    """Add one proxy, or one per line of ``text``; a bad line does not stop the rest."""
    if body.url.strip():
        lines = [(0, body.name, body.url)]
    else:
        lines = []
        for number, line in enumerate(body.text.splitlines(), start=1):
            line = line.strip()
            if line and not line.startswith("#"):
                name, bar, url = line.rpartition(" | ")
                lines.append((number, name if bar else "", url.strip()))
    if not lines:
        message = "give a proxy address in 'url', or one per line in 'text'"
        raise InvalidRequest(message)
    added: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    async with svc.proxies.lock:
        for number, name, url in lines:
            try:
                added.append(_proxy_view(svc, svc.proxies.add(url, name[:100])))
            except ProxyConfigError as e:
                errors.append({"line": number, "error": str(e)})
    if body.url.strip() and errors:
        raise InvalidRequest(errors[0]["error"])
    return {"data": added, "errors": errors}


@router.post("/proxies/test-url")
async def check_proxy_address(body: ProxyTest) -> dict[str, Any]:
    """Test an address before saving it (calls api.ipify.org through it)."""
    try:
        return await probe_proxy(body.url)
    except ProxyConfigError as e:
        raise InvalidRequest(str(e)) from None


@router.patch("/proxies/{proxy_id}")
async def update_proxy(proxy_id: str, body: ProxyUpdate,
                       svc: Annotated[Services, Depends(get_services)]) -> dict[str, Any]:
    async with svc.proxies.lock:
        before = svc.proxies.get(proxy_id).url
        try:
            entry = svc.proxies.update(proxy_id, name=body.name, url=body.url)
        except ProxyConfigError as e:
            raise InvalidRequest(str(e)) from None
    if entry.url != before:
        for acc in _users(svc, proxy_id):
            await svc.driver.proxy_changed(acc)
    return {"proxy": _proxy_view(svc, entry)}


@router.delete("/proxies/{proxy_id}")
async def delete_proxy(proxy_id: str,
                       svc: Annotated[Services, Depends(get_services)]) -> dict[str, Any]:
    async with svc.proxies.lock:
        svc.proxies.get(proxy_id)
        if users := _users(svc, proxy_id):
            names = ", ".join(a.label or a.id for a in users)
            message = (f"proxy is used by: {names}. Give those accounts another proxy "
                       "or remove it from them first")
            raise Conflict(message)
        svc.proxies.delete(proxy_id)
    return {"deleted": proxy_id}


class ProxyAutoAssign(BaseModel):
    only_unassigned: bool = False


@router.post("/proxies/auto-assign")
async def auto_assign_proxies(
    svc: Annotated[Services, Depends(get_services)],
    body: ProxyAutoAssign | None = None,
) -> dict[str, Any]:
    """Evenly distribute accounts across all healthy proxies."""
    only_unassigned = body.only_unassigned if body else False
    changed: list[Account] = []
    async with svc.proxies.lock:
        candidates = _healthy_proxies(svc)
        if not candidates:
            message = "không có proxy nào khả dụng để tự chia (hãy thêm hoặc test proxy trước)"
            raise InvalidRequest(message)
        accounts = svc.pool.all()
        counts: dict[str, int] = {p.id: 0 for p in candidates}
        if only_unassigned:
            for a in accounts:
                if a.proxy_id in counts:
                    counts[a.proxy_id] += 1
        for acc in accounts:
            if only_unassigned and acc.proxy_id in counts:
                continue
            target = min(candidates, key=lambda p: counts[p.id])
            counts[target.id] += 1
            if acc.proxy_id != target.id:
                acc.proxy_id = target.id
                await svc.pool.upsert(acc)
                changed.append(acc)
        distribution = {
            (p.name or p.id): counts[p.id] for p in candidates if counts[p.id] > 0
        }
    for acc in changed:
        await svc.driver.proxy_changed(acc)
    return {
        "assigned": len(changed),
        "total_accounts": len(svc.pool.all()),
        "proxies_used": len(distribution),
        "distribution": distribution,
    }


@router.post("/proxies/{proxy_id}/test")
async def check_proxy(proxy_id: str,
                      svc: Annotated[Services, Depends(get_services)]) -> dict[str, Any]:
    """Fetch the exit IP through the proxy (calls api.ipify.org)."""
    url = svc.proxies.get(proxy_id).url
    result = await probe_proxy(url)
    async with svc.proxies.lock:
        svc.proxies.record_test(proxy_id, url, result)
    return result


# ---- admin key ----
class AdminKeyUpdate(BaseModel):
    new_key: str = Field(..., min_length=6, max_length=256)


@router.put("/admin-key")
async def update_admin_key(body: AdminKeyUpdate,
                           svc: Annotated[Services, Depends(get_services)]) -> dict[str, Any]:
    """Change the admin key immediately and persist it to data/admin_key."""
    try:
        svc.settings.save_admin_key(body.new_key)
    except ValueError as exc:
        raise InvalidRequest(str(exc)) from None
    return {"ok": True}


# ---- client API keys ----
def _get_key(svc: Services, key_id: str) -> ApiKey:
    key = svc.keys.get(key_id)
    if key is None:
        message = f"key '{key_id}' not found"
        raise NotFound(message)
    return key


# Identities that authenticate without a stored key (see deps.require_api_key).
BUILTIN_KEYS = ("legacy", "admin")
_NO_USAGE = {"total": 0, "requests_24h": 0, "errors_24h": 0, "last_request_at": None}


def _usage(row: dict[str, Any] | None) -> dict[str, Any]:
    if row is None:
        return dict(_NO_USAGE)
    return {k: row[k] for k in _NO_USAGE}


@router.get("/keys")
async def list_keys(svc: Annotated[Services, Depends(get_services)]) -> dict[str, Any]:
    """Stored keys plus the built-in identities, each with request counts from the log."""
    usage = {r["key_id"]: r for r in (await svc.requests.key_usage())["data"]}
    return {
        "data": [{**k.public(), "usage": _usage(usage.get(k.id))} for k in svc.keys.all()],
        "builtin": [{"id": b, "name": b, "usage": _usage(usage.get(b))} for b in BUILTIN_KEYS],
    }


@router.get("/keys/usage")
async def key_usage(svc: Annotated[Services, Depends(get_services)]) -> dict[str, Any]:
    """Raw per-``key_id`` counts, including deleted keys still present in the log."""
    return await svc.requests.key_usage()


@router.post("/keys")
async def create_key(body: KeyCreate, svc: Annotated[Services, Depends(get_services)]) -> dict[str, Any]:
    key, plaintext = await svc.keys.create(body.name.strip(), body.note, gemini=body.gemini)
    # The only time the plaintext key is ever returned.
    return {"key": key.public(), "api_key": plaintext}


@router.patch("/keys/{key_id}")
async def update_key(key_id: str, body: KeyUpdate, svc: Annotated[Services, Depends(get_services)]) -> dict[str, Any]:
    key = _get_key(svc, key_id)
    if body.name is not None:
        key.name = body.name.strip()
    if body.note is not None:
        key.note = body.note
    if body.revoked is not None:
        key.revoked = body.revoked
    if body.gemini is not None:
        key.gemini = body.gemini
    await svc.keys.save()
    return {"key": key.public()}


@router.delete("/keys/{key_id}")
async def delete_key(key_id: str, svc: Annotated[Services, Depends(get_services)]) -> dict[str, Any]:
    if not await svc.keys.remove(key_id):
        message = f"key '{key_id}' not found"
        raise NotFound(message)
    return {"deleted": key_id}


# ---- error report ----
@router.get("/errors")
async def error_report(svc: Annotated[Services, Depends(get_services)],
                       days: Annotated[float, Query(gt=0, le=90)] = 7) -> dict[str, Any]:
    """Errors per account, newest first, with the times an account was hidden and reopened."""
    return {"data": svc.errors.rows(time.time() - days * 86400)}


# ---- request log ----
class RequestFilter(BaseModel):
    """Query filter bundle for ``GET /admin/requests`` (one query param per field)."""
    key_id: str | None = None
    account_id: str | None = None
    status: Literal["2xx", "3xx", "4xx", "5xx", "failed"] | None = None
    path: str | None = None
    since: float | None = Field(default=None, description="Unix seconds")
    hide_polls: bool = False
    limit: int = Field(default=100, ge=1, le=500)
    offset: int = Field(default=0, ge=0)


@router.get("/requests")
async def list_requests(
    svc: Annotated[Services, Depends(get_services)],
    filters: Annotated[RequestFilter, Depends()],
) -> dict[str, Any]:
    return await svc.requests.query(RequestQuery(
        key_id=filters.key_id, account_id=filters.account_id, status=filters.status,
        path=filters.path, since=filters.since, hide_polls=filters.hide_polls,
        limit=filters.limit, offset=filters.offset,
    ))


@router.get("/stats")
async def stats(svc: Annotated[Services, Depends(get_services)],
                window: Literal["1h", "24h", "7d"] = "24h") -> dict[str, Any]:
    return {"now": time.time(), **await svc.requests.stats(window)}


# ---- licensing & OTA updates ----
class LicenseActivate(BaseModel):
    license_key: str = Field(..., min_length=1, max_length=256)


@router.get("/license")
async def get_license(svc: Annotated[Services, Depends(get_services)]) -> dict[str, Any]:
    return svc.license.status()


@router.post("/license/activate")
async def activate_license(
    body: LicenseActivate,
    svc: Annotated[Services, Depends(get_services)],
) -> dict[str, Any]:
    return await svc.license.activate(body.license_key)


@router.post("/license/refresh")
async def refresh_license(svc: Annotated[Services, Depends(get_services)]) -> dict[str, Any]:
    return await svc.license.verify_online()


@router.get("/updates/check")
async def check_updates(svc: Annotated[Services, Depends(get_services)]) -> dict[str, Any]:
    return await svc.updater.check_update()


@router.post("/updates/apply")
async def apply_updates(svc: Annotated[Services, Depends(get_services)]) -> dict[str, Any]:
    return await svc.updater.apply_update()


# ---- Muse Edit Dedicated Pool (in-process on unified /v2/edit store, Admin key only) ----
def _require_edit_v2(svc: Services) -> Any:
    if svc.edit_v2 is None:
        raise InvalidRequest("Muse Edit V2 service is not initialized on this gateway")
    return svc.edit_v2


def _invalidate_pool_reserved(svc: Services) -> None:
    owner = getattr(svc.pool.reserved, "__self__", None)
    if owner is not None and callable(getattr(owner, "invalidate", None)):
        owner.invalidate()


def _display_lifecycle_state(raw_state: str) -> str:
    st = (raw_state or "FREE").strip().upper()
    if st == "FREE":
        return "AVAILABLE"
    if st == "QUARANTINE":
        return "QUARANTINED"
    return st


def _format_edit_pool_account(row: dict[str, Any]) -> dict[str, Any]:
    raw_state = str(row.get("state") or "FREE").upper()
    disp_state = _display_lifecycle_state(raw_state)
    health_state = str(row.get("health") or "OK").upper()
    gen = int(row.get("generation") or 0)
    lease_ref = row.get("lease_ref")
    lease = (
        {
            "status": raw_state,
            "generation": gen,
            "lease_ref": lease_ref,
            "customer_ref": row.get("customer_ref"),
            "expires_at": row.get("expires_at"),
        }
        if lease_ref
        else None
    )
    return {
        "account_ref": str(row["account_ref"]),
        "label": str(row.get("label") or ""),
        "state": raw_state,
        "lifecycle_state": disp_state,
        "health_state": health_state,
        "version": int(row.get("version") or 1),
        "generation": gen,
        "clean_verified": raw_state in ("FREE", "VERIFIED_CLEAN", "ACTIVE", "RESERVED"),
        "proxy_id": str(row.get("proxy_id") or ""),
        "active_job_id": row.get("active_job_id"),
        "quarantine_reason": row.get("quarantine_reason"),
        "lease": lease,
        "updated_at": row.get("updated_at"),
    }


def _parse_edit_cookies(raw: Any) -> dict[str, str]:
    if isinstance(raw, (dict, list)):
        cookies, _ = parse_cookies(raw)
    elif isinstance(raw, str):
        text = raw.strip()
        if not text:
            raise InvalidRequest("Cookies / hatch_sess không được để trống")
        if text[0] in ("{", "["):
            try:
                loaded = json.loads(text)
            except ValueError as exc:
                raise InvalidRequest(f"JSON cookies không hợp lệ: {exc}") from None
            cookies, _ = parse_cookies(loaded)
        elif "=" in text:
            cookies = _parse_cookie_header(text)
        else:
            if any(ch.isspace() for ch in text):
                raise InvalidRequest("Giá trị hatch_sess thuần không được chứa khoảng trắng")
            cookies = {"hatch_sess": text}
    else:
        raise InvalidRequest("Định dạng cookies không hợp lệ")
    cookies = {k: v for k, v in cookies.items() if v}
    if missing := missing_session_cookies(cookies):
        raise InvalidRequest(f"Thiếu cookie bắt buộc: {', '.join(missing)}")
    return cookies


def _record_edit_pool_audit(
    edit: Any,
    action: str,
    account_ref: str,
    *,
    from_state: str = "",
    to_state: str = "",
    detail: dict[str, Any] | None = None,
) -> None:
    payload = {"from_state": from_state or "–", "to_state": to_state or "–", **(detail or {})}
    edit.store.record_security_audit(
        event=action,
        account_ref=account_ref,
        detail=json.dumps(payload, ensure_ascii=False),
        now=edit.clock(),
    )


@router.get("/edit-pool/accounts")
async def list_edit_pool_accounts(svc: Annotated[Services, Depends(get_services)]) -> dict[str, Any]:
    """List dedicated Muse Edit accounts directly from the unified /v2/edit store."""
    edit = _require_edit_v2(svc)
    now = edit.clock()
    rows: list[dict[str, Any]] = []
    active_jobs_by_id: dict[str, dict[str, Any]] = {}
    with edit.store.tx() as c:
        raw_rows = [dict(r) for r in c.execute("SELECT * FROM edit_accounts ORDER BY account_ref ASC").fetchall()]
        for r in raw_rows:
            synced = edit._sync_expiry_tx(c, r, now)
            rows.append(synced)
            jid = synced.get("active_job_id")
            if jid:
                j_row = c.execute(
                    "SELECT job_id, state, stage, progress, turn_index, edit_mode, created_at, updated_at "
                    "FROM edit_jobs WHERE job_id=?",
                    (jid,),
                ).fetchone()
                if j_row is not None:
                    active_jobs_by_id[str(jid)] = {
                        "job_id": j_row["job_id"],
                        "state": j_row["state"],
                        "stage": j_row["stage"],
                        "progress": int(j_row["progress"] or 0),
                        "turn_index": int(j_row["turn_index"] or 1),
                        "edit_mode": j_row["edit_mode"] or "multilayer",
                        "created_at": j_row["created_at"],
                        "updated_at": j_row["updated_at"],
                    }

    accounts: list[dict[str, Any]] = []
    for r in rows:
        item = _format_edit_pool_account(r)
        jid = r.get("active_job_id")
        item["active_job"] = active_jobs_by_id.get(str(jid)) if jid else None
        accounts.append(item)
    by_lifecycle: dict[str, int] = {}
    available_ready = 0
    busy_count = 0
    for item in accounts:
        disp = item["lifecycle_state"]
        raw = item["state"]
        by_lifecycle[disp] = by_lifecycle.get(disp, 0) + 1
        if raw != disp:
            by_lifecycle[raw] = by_lifecycle.get(raw, 0) + 1
        if raw == "FREE" and item["health_state"] == "OK":
            available_ready += 1
        if item.get("active_job"):
            busy_count += 1

    return {
        "total": len(accounts),
        "available_ready": available_ready,
        "busy_jobs": busy_count,
        "by_lifecycle": by_lifecycle,
        "accounts": accounts,
    }


@router.get("/edit-pool/jobs")
async def list_edit_pool_jobs(
    svc: Annotated[Services, Depends(get_services)],
    limit: int = Query(default=25, ge=1, le=100),
) -> dict[str, Any]:
    """List recent /v2/edit jobs with live stage/progress for the Kho Muse Edit dashboard."""
    edit = _require_edit_v2(svc)
    with edit.store.read() as c:
        rows = c.execute(
            """SELECT j.job_id, j.project_id, j.account_ref, COALESCE(a.label, '') AS account_label,
                      j.edit_mode, j.turn_index, j.state, j.stage, j.progress,
                      j.result_json, j.error_json, j.created_at, j.updated_at
               FROM edit_jobs j
               LEFT JOIN edit_accounts a ON a.account_ref = j.account_ref
               ORDER BY j.created_at DESC
               LIMIT ?""",
            (limit,),
        ).fetchall()
    items: list[dict[str, Any]] = []
    for r in rows:
        dur_sec = None
        if r["result_json"]:
            with contextlib.suppress(ValueError, TypeError):
                dur_sec = json.loads(r["result_json"]).get("duration_sec")
        err_msg = None
        if r["error_json"]:
            with contextlib.suppress(ValueError, TypeError):
                err_obj = json.loads(r["error_json"])
                err_msg = err_obj.get("message") if isinstance(err_obj, dict) else str(err_obj)
        items.append({
            "job_id": r["job_id"],
            "project_id": r["project_id"],
            "account_ref": r["account_ref"],
            "account_label": r["account_label"] or r["account_ref"],
            "edit_mode": r["edit_mode"] or "multilayer",
            "turn_index": int(r["turn_index"] or 1),
            "state": r["state"],
            "stage": r["stage"],
            "progress": int(r["progress"] or 0),
            "duration_sec": dur_sec,
            "error": err_msg,
            "created_at": r["created_at"],
            "updated_at": r["updated_at"],
        })
    return {"data": items}


@router.get("/edit-pool/audit-logs")
async def list_edit_pool_audit_logs(
    svc: Annotated[Services, Depends(get_services)],
    limit: int = Query(default=30, ge=1, le=200),
) -> dict[str, Any]:
    edit = _require_edit_v2(svc)
    with edit.store.read() as c:
        rows = c.execute(
            "SELECT id, ts, event, account_ref, lease_ref, generation, detail "
            "FROM edit_v2_security_audit ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
    logs: list[dict[str, Any]] = []
    for r in rows:
        raw_detail = r["detail"] or ""
        parsed_detail: dict[str, Any]
        try:
            loaded = json.loads(raw_detail)
            parsed_detail = loaded if isinstance(loaded, dict) else {"message": str(loaded)}
        except ValueError:
            parsed_detail = {"message": raw_detail} if raw_detail else {}
        from_st = str(parsed_detail.pop("from_state", "–") or "–")
        to_st = str(parsed_detail.pop("to_state", "–") or "–")
        logs.append({
            "id": r["id"],
            "ts": r["ts"],
            "action": r["event"],
            "account_ref": r["account_ref"] or "",
            "from_state": from_st,
            "to_state": to_st,
            "detail": parsed_detail,
        })
    return {"data": logs}


@router.post("/edit-pool/reaper")
async def run_edit_pool_reaper(svc: Annotated[Services, Depends(get_services)]) -> dict[str, Any]:
    edit = _require_edit_v2(svc)
    now = edit.clock()
    transitions = 0
    with edit.store.tx() as c:
        raw_rows = [dict(r) for r in c.execute("SELECT * FROM edit_accounts").fetchall()]
        for r in raw_rows:
            before = r["state"]
            after_row = edit._sync_expiry_tx(c, r, now)
            if after_row["state"] != before:
                transitions += 1
    return {"ok": True, "checked": len(raw_rows), "transitions": transitions}


class TransferToEditPool(BaseModel):
    account_id: str = Field(..., min_length=1, max_length=128)
    label: str = ""
    disable_in_shared: bool = True


@router.post("/edit-pool/transfer-from-shared")
async def transfer_shared_to_edit_pool(
    body: TransferToEditPool,
    svc: Annotated[Services, Depends(get_services)],
) -> dict[str, Any]:
    """Copy a Shared Pool account into the unified Dedicated Muse Edit pool and disable it in Shared."""
    edit = _require_edit_v2(svc)
    acc = svc.pool.get(body.account_id)
    if acc is None:
        raise NotFound(f"Account '{body.account_id}' not found in Shared Pool")
    if not acc.cookies or missing_session_cookies(acc.cookies):
        raise InvalidRequest(f"Account '{body.account_id}' has no valid hatch_sess cookie")

    label = (body.label or acc.label or acc.id).strip()
    imported = edit.store.import_account(
        account_ref=acc.id,
        label=label,
        cookies=dict(acc.cookies),
        proxy_id=acc.proxy_id or "",
        now=edit.clock(),
    )
    _invalidate_pool_reserved(svc)

    disabled_in_shared = False
    if body.disable_in_shared and acc.enabled:
        acc.enabled = False
        await svc.pool.upsert(acc)
        disabled_in_shared = True

    _record_edit_pool_audit(
        edit,
        "admin.transfer_from_shared",
        acc.id,
        from_state="SHARED",
        to_state=_display_lifecycle_state(imported["state"]),
        detail={"label": label, "disabled_in_shared": disabled_in_shared},
    )
    return {
        "transferred": True,
        "account_ref": acc.id,
        "disabled_in_shared": disabled_in_shared,
        "edit_account": _format_edit_pool_account(imported),
    }


class EditPoolAccountImport(BaseModel):
    label: str = Field(..., min_length=1, max_length=128)
    cookies: Any
    proxy_id: str = ""
    account_ref: str = ""


@router.post("/edit-pool/accounts/import")
async def import_edit_pool_account(
    body: EditPoolAccountImport,
    svc: Annotated[Services, Depends(get_services)],
) -> dict[str, Any]:
    """Import a dedicated Muse account directly into the unified Muse Edit pool."""
    import secrets as _secrets

    from ...edit_v2.models import EditV2Error, validate_opaque_ref

    edit = _require_edit_v2(svc)
    cookies = _parse_edit_cookies(body.cookies)
    proxy_id = body.proxy_id.strip()
    if proxy_id:
        _check_proxy_id(svc, proxy_id)
    raw_ref = body.account_ref.strip() or f"acc_{_secrets.token_hex(5)}"
    try:
        account_ref = validate_opaque_ref(raw_ref, "account_ref")
    except EditV2Error as exc:
        raise InvalidRequest(exc.message) from None

    imported = edit.store.import_account(
        account_ref=account_ref,
        label=body.label.strip() or account_ref,
        cookies=cookies,
        proxy_id=proxy_id,
        now=edit.clock(),
    )
    _invalidate_pool_reserved(svc)

    shared_acc = svc.pool.get(account_ref)
    if shared_acc is not None and shared_acc.enabled:
        shared_acc.enabled = False
        await svc.pool.upsert(shared_acc)

    _record_edit_pool_audit(
        edit,
        "admin.import_account",
        account_ref,
        from_state="–",
        to_state=_display_lifecycle_state(imported["state"]),
        detail={"label": imported["label"], "proxy_id": proxy_id},
    )
    return {"ok": True, "account": _format_edit_pool_account(imported)}


class RemoveFromEditPool(BaseModel):
    account_ref: str = Field(..., min_length=1, max_length=128)
    reenable_in_shared: bool = True


async def _remove_edit_pool_account_impl(
    svc: Services,
    account_ref: str,
    *,
    reenable_in_shared: bool,
) -> dict[str, Any]:
    edit = _require_edit_v2(svc)
    now = edit.clock()
    with edit.store.tx() as c:
        row_obj = c.execute("SELECT * FROM edit_accounts WHERE account_ref=?", (account_ref,)).fetchone()
        if row_obj is None:
            raise NotFound(f"Tài khoản '{account_ref}' không có trong Kho Muse Edit")
        row = edit._sync_expiry_tx(c, dict(row_obj), now)
        if row["active_job_id"] or row["state"] in ("RESERVED", "ACTIVE", "EXPIRED_GRACE", "CLEANING"):
            raise Conflict(f"Không thể gỡ tài khoản đang thuê hoặc đang bận (trạng thái: {row['state']})")
        prev_state = row["state"]
        if row.get("lease_ref") and int(row.get("generation") or 0) >= 1:
            c.execute(
                """INSERT OR REPLACE INTO generation_tombstones
                   (account_ref, generation, lease_ref, customer_ref, tenant, revoked_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (
                    account_ref,
                    int(row["generation"]),
                    row["lease_ref"],
                    row.get("customer_ref") or "",
                    row.get("tenant") or "default",
                    now,
                ),
            )
        c.execute("DELETE FROM edit_accounts WHERE account_ref=?", (account_ref,))

    _invalidate_pool_reserved(svc)

    reenabled_in_shared = False
    if reenable_in_shared:
        shared_acc = svc.pool.get(account_ref)
        if shared_acc is not None and not shared_acc.enabled:
            shared_acc.enabled = True
            await svc.pool.upsert(shared_acc)
            reenabled_in_shared = True

    _record_edit_pool_audit(
        edit,
        "admin.remove_account",
        account_ref,
        from_state=_display_lifecycle_state(prev_state),
        to_state="REMOVED",
        detail={"reenabled_in_shared": reenabled_in_shared},
    )
    return {
        "removed": True,
        "account_ref": account_ref,
        "reenabled_in_shared": reenabled_in_shared,
    }


@router.post("/edit-pool/remove-account")
async def remove_from_edit_pool(
    body: RemoveFromEditPool,
    svc: Annotated[Services, Depends(get_services)],
) -> dict[str, Any]:
    """Remove an idle Dedicated Edit account and optionally re-enable it in Shared Pool."""
    return await _remove_edit_pool_account_impl(
        svc,
        body.account_ref,
        reenable_in_shared=body.reenable_in_shared,
    )


@router.delete("/edit-pool/accounts/{account_ref}")
async def delete_edit_pool_account(
    account_ref: str,
    svc: Annotated[Services, Depends(get_services)],
) -> dict[str, Any]:
    return await _remove_edit_pool_account_impl(svc, account_ref, reenable_in_shared=False)


@router.post("/edit-pool/accounts/{account_ref}/reset-clean")
async def reset_clean_edit_pool_account(
    account_ref: str,
    svc: Annotated[Services, Depends(get_services)],
) -> dict[str, Any]:
    """Run local + browser context cleanup & verification for a QUARANTINED / CLEANUP_PENDING account."""
    import secrets as _secrets

    edit = _require_edit_v2(svc)
    now = edit.clock()
    with edit.store.tx() as c:
        row_obj = c.execute("SELECT * FROM edit_accounts WHERE account_ref=?", (account_ref,)).fetchone()
        if row_obj is None:
            raise NotFound(f"Tài khoản '{account_ref}' không tồn tại")
        row = edit._sync_expiry_tx(c, dict(row_obj), now)
        if row["active_job_id"]:
            raise Conflict("Tài khoản đang có job chạy, chưa thể dọn sạch")
        if row["state"] not in ("QUARANTINE", "CLEANUP_PENDING", "SUSPENDED"):
            raise Conflict(f"Tài khoản ở trạng thái {row['state']} không cần reset-clean")
        prev_state = row["state"]
        cleanup_id = f"cln_{_secrets.token_hex(8)}"
        gen = int(row.get("generation") or 0)
        lease_ref = str(row.get("lease_ref") or "admin_reset")
        tenant = str(row.get("tenant") or "default")
        new_ver = int(row["version"]) + 1
        c.execute(
            "UPDATE edit_accounts SET state='CLEANING', version=?, updated_at=? WHERE account_ref=?",
            (new_ver, now, account_ref),
        )
        c.execute(
            """INSERT INTO edit_cleanups
               (cleanup_id, account_ref, lease_ref, generation, tenant, cleanup_ref, policy, state, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, 'admin_dashboard_reset', 'CLEANING', ?, ?)""",
            (cleanup_id, account_ref, lease_ref, gen, tenant, cleanup_id, now, now),
        )

    if row.get("lease_ref"):
        await edit._dispose_browser_context(account_ref, str(row["lease_ref"]), int(row.get("generation") or 0))
    await edit._execute_cleanup(cleanup_id, account_ref, int(row.get("generation") or 0))

    with edit.store.read() as c:
        updated = dict(c.execute("SELECT * FROM edit_accounts WHERE account_ref=?", (account_ref,)).fetchone())
    _record_edit_pool_audit(
        edit,
        "admin.reset_clean",
        account_ref,
        from_state=_display_lifecycle_state(prev_state),
        to_state=_display_lifecycle_state(updated["state"]),
        detail={"cleanup_id": cleanup_id},
    )
    return {"ok": True, "cleanup_id": cleanup_id, "account": _format_edit_pool_account(updated)}


class EditPoolCleanupPromote(BaseModel):
    target: str = "AVAILABLE"


@router.post("/edit-pool/accounts/{account_ref}/cleanup")
async def promote_clean_edit_pool_account(
    account_ref: str,
    body: EditPoolCleanupPromote,
    svc: Annotated[Services, Depends(get_services)],
) -> dict[str, Any]:
    """Finalize a VERIFIED_CLEAN account back to FREE (AVAILABLE) with generation tombstone protection."""
    edit = _require_edit_v2(svc)
    if body.target.strip().upper() not in ("AVAILABLE", "FREE"):
        raise InvalidRequest("target phải là AVAILABLE")
    now = edit.clock()
    with edit.store.tx() as c:
        row_obj = c.execute("SELECT * FROM edit_accounts WHERE account_ref=?", (account_ref,)).fetchone()
        if row_obj is None:
            raise NotFound(f"Tài khoản '{account_ref}' không tồn tại")
        row = dict(row_obj)
        if row["active_job_id"]:
            raise Conflict("Tài khoản đang có job chạy")
        if row["state"] != "VERIFIED_CLEAN":
            raise Conflict(f"Tài khoản phải ở trạng thái VERIFIED_CLEAN trước khi mở AVAILABLE (hiện tại: {row['state']})")
        prev_gen = int(row.get("generation") or 0)
        if row.get("lease_ref") and prev_gen >= 1:
            c.execute(
                """INSERT OR REPLACE INTO generation_tombstones
                   (account_ref, generation, lease_ref, customer_ref, tenant, revoked_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (
                    account_ref,
                    prev_gen,
                    row["lease_ref"],
                    row.get("customer_ref") or "",
                    row.get("tenant") or "default",
                    now,
                ),
            )
        new_ver = int(row["version"]) + 1
        c.execute(
            """UPDATE edit_accounts
               SET state='FREE', version=?, lease_ref=NULL, customer_ref=NULL, tenant=NULL,
                   order_ref=NULL, grant_ref=NULL, grant_type=NULL, hold_until=NULL,
                   expires_at=NULL, grace_until=NULL, active_job_id=NULL,
                   quarantine_reason=NULL, updated_at=?
               WHERE account_ref=?""",
            (new_ver, now, account_ref),
        )
        c.execute(
            "UPDATE edit_cleanups SET state='FINALIZED', updated_at=? WHERE account_ref=? AND state='VERIFIED_CLEAN'",
            (now, account_ref),
        )
        updated = dict(c.execute("SELECT * FROM edit_accounts WHERE account_ref=?", (account_ref,)).fetchone())

    _invalidate_pool_reserved(svc)
    _record_edit_pool_audit(
        edit,
        "admin.promote_available",
        account_ref,
        from_state="VERIFIED_CLEAN",
        to_state="AVAILABLE",
        detail={"previous_generation": prev_gen},
    )
    return {"ok": True, "account": _format_edit_pool_account(updated)}


class EditPoolHealthUpdate(BaseModel):
    health_state: Literal["OK", "DEGRADED", "OFFLINE"] = "OK"


@router.patch("/edit-pool/accounts/{account_ref}/health")
async def update_edit_pool_account_health(
    account_ref: str,
    body: EditPoolHealthUpdate,
    svc: Annotated[Services, Depends(get_services)],
) -> dict[str, Any]:
    edit = _require_edit_v2(svc)
    now = edit.clock()
    with edit.store.tx() as c:
        row_obj = c.execute("SELECT * FROM edit_accounts WHERE account_ref=?", (account_ref,)).fetchone()
        if row_obj is None:
            raise NotFound(f"Tài khoản '{account_ref}' không tồn tại")
        prev_health = str(row_obj["health"] or "OK")
        new_ver = int(row_obj["version"]) + 1
        c.execute(
            "UPDATE edit_accounts SET health=?, version=?, updated_at=? WHERE account_ref=?",
            (body.health_state, new_ver, now, account_ref),
        )
        updated = dict(c.execute("SELECT * FROM edit_accounts WHERE account_ref=?", (account_ref,)).fetchone())
    _record_edit_pool_audit(
        edit,
        "admin.update_health",
        account_ref,
        from_state=prev_health,
        to_state=body.health_state,
    )
    return {"ok": True, "account": _format_edit_pool_account(updated)}


# ---- real-time live monitor SSE ----
def _extract_admin_token(request: Request, token: str | None) -> str:
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    if xkey := request.headers.get("x-api-key", "").strip():
        return xkey
    return (token or "").strip()


@events_router.get("/events")
async def admin_events(
    request: Request,
    svc: Annotated[Services, Depends(get_services)],
    token: str | None = None,
) -> StreamingResponse:
    """Real-time SSE feed of active jobs and recent swarm events."""
    provided = _extract_admin_token(request, token)
    expected = svc.settings.effective_admin_key
    if not expected or not hmac.compare_digest(provided.encode(), expected.encode()):
        raise Unauthorized("invalid or missing API key")

    async def stream() -> AsyncIterator[bytes]:
        snap = json.dumps(svc.events.snapshot(), ensure_ascii=False)
        yield f"event: init\ndata: {snap}\n\n".encode()
        sub = svc.events.subscribe()
        try:
            while True:
                if await request.is_disconnected():
                    break
                try:
                    ev = await asyncio.wait_for(anext(sub), timeout=15.0)
                except TimeoutError:
                    if await request.is_disconnected():
                        break
                    yield b": keepalive\n\n"
                    continue
                except StopAsyncIteration:
                    break
                data = json.dumps(ev, ensure_ascii=False)
                yield f"event: update\ndata: {data}\n\n".encode()
        except asyncio.CancelledError:
            pass
        finally:
            with contextlib.suppress(Exception):
                await sub.aclose()  # type: ignore[attr-defined]

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )
