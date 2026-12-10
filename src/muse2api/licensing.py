"""Machine HWID generation and online/offline-grace license management."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import os
import platform
import time
import uuid
from datetime import date, datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx

from .config import Settings
from .errors import InvalidRequest, LicenseError
from .security import (
    HARDCODED_LICENSE_URL,
    is_protected_build,
    sign_cache_blob,
    sign_license_response_check,
    verify_cache_blob,
)

log = logging.getLogger("muse2api.licensing")

PRODUCT_ID = "muserouter"
OFFLINE_GRACE_SECONDS = 24 * 3600
VERIFY_INTERVAL_SECONDS = 30 * 60
_HTTP_TIMEOUT = 15.0

_STATUS_MESSAGES: dict[str, str] = {
    "active": "Bản quyền đang hoạt động.",
    "missing": "Chưa kích hoạt bản quyền.",
    "disabled": "Mã bản quyền đã bị vô hiệu hóa.",
    "revoked": "Mã bản quyền đã bị thu hồi.",
    "expired": "Bản quyền đã hết hạn.",
    "hwid_locked": "Mã bản quyền đã được gắn với máy tính khác.",
    "product_mismatch": "Mã bản quyền không áp dụng cho sản phẩm MuseRouter.",
    "not_found": "Mã bản quyền không tồn tại.",
    "invalid": "Mã bản quyền không hợp lệ.",
    "signature_invalid": "Chữ ký xác thực từ máy chủ bản quyền không hợp lệ.",
    "network_error": "Không thể kết nối máy chủ bản quyền.",
}


def _read_windows_machine_guid() -> str:
    """Read HKLM\\SOFTWARE\\Microsoft\\Cryptography\\MachineGuid on Windows."""
    if os.name != "nt":
        return ""
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"SOFTWARE\Microsoft\Cryptography",
        ) as key:
            val, _ = winreg.QueryValueEx(key, "MachineGuid")
            return str(val).strip().lower()
    except OSError:
        return ""


@lru_cache(maxsize=1)
def get_machine_hwid() -> str:
    """Return a deterministic machine hardware ID formatted as ``HWID-<24 HEX>``.

    Matches HTMedia's standard HWID derivation (Windows Registry MachineGuid +
    MAC/node + arch/processor + OS) so it is fast, deterministic, and never crashes.
    """
    parts = [
        _read_windows_machine_guid(),
        str(uuid.getnode()),
        f"{platform.machine()}_{platform.processor()}",
        platform.system(),
    ]
    combined = "|".join(parts)
    digest = hashlib.sha256(combined.encode("utf-8", errors="ignore")).hexdigest()[:24].upper()
    return f"HWID-{digest}"


def mask_license_key(key: str) -> str:
    cleaned = key.strip()
    if not cleaned:
        return ""
    if len(cleaned) <= 8:
        return "*" * len(cleaned)
    return f"{cleaned[:4]}****{cleaned[-4:]}"


def _parse_expiry_date(expire_at: str) -> datetime | None:
    text = (expire_at or "").strip()
    if not text:
        return None
    try:
        if len(text) == 10 and text[4] == "-" and text[7] == "-":
            d = date.fromisoformat(text)
            return datetime(d.year, d.month, d.day, 23, 59, 59, tzinfo=timezone.utc)
        normalized = text.replace("Z", "+00:00") if text.endswith("Z") else text
        dt = datetime.fromisoformat(normalized)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        return None


def _is_expired(expire_at: str, now: float | None = None) -> bool:
    exp = _parse_expiry_date(expire_at)
    if exp is None:
        return False
    current = datetime.fromtimestamp(now if now is not None else time.time(), tz=timezone.utc)
    return current > exp


def _compute_days_left(expire_at: str, server_days_left: Any, now: float | None = None) -> int | None:
    if isinstance(server_days_left, (int, float)) and not isinstance(server_days_left, bool):
        return int(server_days_left)
    exp = _parse_expiry_date(expire_at)
    if exp is None:
        return None
    current_date = datetime.fromtimestamp(now if now is not None else time.time(), tz=timezone.utc).date()
    return (exp.date() - current_date).days


def _default_message(status: str, valid: bool) -> str:
    if valid:
        return _STATUS_MESSAGES["active"]
    return _STATUS_MESSAGES.get(status, _STATUS_MESSAGES["invalid"])


class LicenseManager:
    """Manages MuseRouter license verification, persistence, offline grace, and periodic refresh."""

    def __init__(
        self,
        settings: Settings,
        *,
        http_client: httpx.AsyncClient | None = None,
        verify_interval: float = VERIFY_INTERVAL_SECONDS,
        offline_grace: float = OFFLINE_GRACE_SECONDS,
    ) -> None:
        self._settings = settings
        self._http_client = http_client
        self._verify_interval = verify_interval
        self._offline_grace = offline_grace
        self._hwid = get_machine_hwid()
        self._lock = asyncio.Lock()
        self._task: asyncio.Task[None] | None = None
        self._state: dict[str, Any] = {
            "license_key": "",
            "valid": False,
            "status": "missing",
            "customer_name": "",
            "expire_at": "",
            "days_left": None,
            "message": _STATUS_MESSAGES["missing"],
            "checked_at": None,
            "last_verified_at": None,
        }
        self._load()

    @property
    def is_enforced(self) -> bool:
        if is_protected_build():
            return True
        return bool(self._settings.license_enforce and self._settings.driver != "mock")

    @property
    def license_url(self) -> str:
        if is_protected_build():
            return HARDCODED_LICENSE_URL
        return self._settings.license_url.rstrip("/")

    @property
    def hwid(self) -> str:
        return self._hwid

    @property
    def license_key(self) -> str:
        stored = str(self._state.get("license_key") or "").strip()
        if stored:
            return stored
        return self._settings.license_key.strip()

    @property
    def license_file(self) -> Path:
        return self._settings.license_file

    def _load(self) -> None:
        path = self.license_file
        if path.is_file():
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    cache_mac = raw.get("cache_mac")
                    raw_hwid = str(raw.get("hwid") or "").strip()
                    if verify_cache_blob(self._hwid, raw, cache_mac) and (
                        not raw_hwid or raw_hwid == self._hwid
                    ):
                        for k in self._state:
                            if k in raw:
                                self._state[k] = raw[k]
                    else:
                        log.warning(
                            "cached %s failed HWID/MAC verification; wiping cached valid state",
                            path,
                        )
                        self._state.update({
                            "license_key": "",
                            "valid": False,
                            "status": "missing",
                            "customer_name": "",
                            "expire_at": "",
                            "days_left": None,
                            "message": _STATUS_MESSAGES["missing"],
                            "checked_at": None,
                            "last_verified_at": None,
                        })
            except (OSError, ValueError) as exc:
                log.warning("failed to read %s: %s", path, exc)
        if not self._state.get("license_key") and self._settings.license_key.strip():
            self._state["license_key"] = self._settings.license_key.strip()

    def _save(self) -> None:
        path = self.license_file
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = dict(self._state)
        payload["hwid"] = self._hwid
        payload["cache_mac"] = sign_cache_blob(self._hwid, payload)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)

    def _within_offline_grace(self, now: float | None = None) -> bool:
        if not self._state.get("valid"):
            return False
        last_ok = self._state.get("last_verified_at")
        if not isinstance(last_ok, (int, float)):
            return False
        ts = now if now is not None else time.time()
        if ts - float(last_ok) > self._offline_grace:
            return False
        return not _is_expired(str(self._state.get("expire_at") or ""), now=ts)

    def is_valid(self) -> bool:
        if not self._state.get("valid"):
            return False
        if _is_expired(str(self._state.get("expire_at") or "")):
            return False
        return True

    def status(self) -> dict[str, Any]:
        now = time.time()
        expire_at = str(self._state.get("expire_at") or "")
        valid = bool(self._state.get("valid"))
        st = str(self._state.get("status") or ("active" if valid else "missing"))
        msg = str(self._state.get("message") or "")

        if valid and _is_expired(expire_at, now=now):
            valid = False
            st = "expired"
            msg = _STATUS_MESSAGES["expired"]
        elif not self.license_key and not valid:
            st = "missing"
            msg = msg or _STATUS_MESSAGES["missing"]

        return {
            "enforced": self.is_enforced,
            "valid": valid,
            "status": st,
            "key_masked": mask_license_key(self.license_key),
            "hwid": self._hwid,
            "customer_name": str(self._state.get("customer_name") or ""),
            "expire_at": expire_at,
            "days_left": _compute_days_left(expire_at, self._state.get("days_left"), now=now),
            "message": msg or _default_message(st, valid),
            "checked_at": self._state.get("checked_at"),
        }

    def require_valid(self) -> None:
        if not self.is_enforced:
            return
        if not self.is_valid():
            st = self.status()
            raise LicenseError(st["message"] or f"License required ({st['status']})")

    async def _request_status(self, key: str) -> httpx.Response:
        base = self.license_url
        url = f"{base}/api/license/{quote(key, safe='')}/status"
        params = {"product": PRODUCT_ID}
        headers = {"X-Machine-Hwid": self._hwid}
        if self._http_client is not None:
            return await self._http_client.get(url, params=params, headers=headers, timeout=_HTTP_TIMEOUT)
        async with httpx.AsyncClient(timeout=_HTTP_TIMEOUT) as client:
            return await client.get(url, params=params, headers=headers)

    async def verify_online(self, key: str | None = None) -> dict[str, Any]:
        """Verify the configured (or given) license key against the gateway."""
        async with self._lock:
            is_new_key = key is not None
            target_key = (key if key is not None else self.license_key).strip()
            now = time.time()

            if not target_key:
                self._state.update({
                    "valid": False,
                    "status": "missing",
                    "message": _STATUS_MESSAGES["missing"],
                    "checked_at": now,
                })
                self._save()
                return self.status()

            try:
                resp = await self._request_status(target_key)
            except (httpx.HTTPError, OSError) as exc:
                log.warning("license verification network error: %s", exc)
                return self._handle_network_failure(now, str(exc), is_new_key=is_new_key)

            if resp.status_code >= 500:
                log.warning("license gateway returned HTTP %d", resp.status_code)
                return self._handle_network_failure(
                    now,
                    f"HTTP {resp.status_code}",
                    is_new_key=is_new_key,
                )

            if resp.status_code == 404:
                data: dict[str, Any] = {
                    "valid": False,
                    "status": "not_found",
                    "message": _STATUS_MESSAGES["not_found"],
                }
            else:
                try:
                    parsed = resp.json()
                    data = parsed if isinstance(parsed, dict) else {}
                except ValueError:
                    return self._handle_network_failure(
                        now,
                        "Invalid JSON response from license gateway",
                        is_new_key=is_new_key,
                    )

            raw_valid = bool(data.get("valid", False))
            raw_status = str(data.get("status") or "")
            raw_expire_at = str(data.get("expire_at") or "")
            raw_sig = data.get("sig")
            raw_sig_ts = data.get("sig_ts")

            protected = is_protected_build()
            sig_failed = False
            if resp.status_code != 404 and (protected or raw_sig is not None):
                sig_ok = sign_license_response_check(
                    key=target_key,
                    hwid=self._hwid,
                    valid=raw_valid,
                    expire_at=raw_expire_at,
                    status=raw_status,
                    sig_ts=raw_sig_ts,
                    sig=raw_sig,
                )
                if not sig_ok:
                    log.warning("license response signature invalid or missing (protected=%s)", protected)
                    sig_failed = True

            if sig_failed:
                valid = False
                st = "signature_invalid"
                expire_at = ""
                days_left = None
                customer_name = ""
                message = _STATUS_MESSAGES["signature_invalid"]
            else:
                valid = raw_valid
                st = str(raw_status or ("active" if valid else "invalid"))
                if data.get("hwid_mismatch"):
                    valid = False
                    if st in ("active", ""):
                        st = "hwid_locked"
                expire_at = raw_expire_at
                days_left = data.get("days_left")
                customer_name = str(data.get("customer_name") or "")
                message = str(data.get("message") or _default_message(st, valid))

                if valid and _is_expired(expire_at, now=now):
                    valid = False
                    st = "expired"
                    message = _STATUS_MESSAGES["expired"]

            if is_new_key:
                if valid:
                    self._state.update({
                        "license_key": target_key,
                        "valid": True,
                        "status": st,
                        "customer_name": customer_name,
                        "expire_at": expire_at,
                        "days_left": days_left,
                        "message": message,
                        "checked_at": now,
                        "last_verified_at": now,
                    })
                    self._save()
                    return self.status()
                # Do not clobber an already-valid stored key on failed activation attempt
                if not self.is_valid():
                    self._state.update({
                        "valid": False,
                        "status": st,
                        "customer_name": customer_name,
                        "expire_at": expire_at,
                        "days_left": days_left,
                        "message": message,
                        "checked_at": now,
                    })
                    self._save()
                return {
                    "enforced": self.is_enforced,
                    "valid": False,
                    "status": st,
                    "key_masked": mask_license_key(target_key),
                    "hwid": self._hwid,
                    "customer_name": customer_name,
                    "expire_at": expire_at,
                    "days_left": _compute_days_left(expire_at, days_left, now=now),
                    "message": message,
                    "checked_at": now,
                }

            self._state.update({
                "license_key": target_key,
                "valid": valid,
                "status": st,
                "customer_name": customer_name,
                "expire_at": expire_at,
                "days_left": days_left,
                "message": message,
                "checked_at": now,
            })
            if valid:
                self._state["last_verified_at"] = now
            self._save()
            return self.status()

    def _handle_network_failure(
        self,
        now: float,
        detail: str,
        *,
        is_new_key: bool,
    ) -> dict[str, Any]:
        if not is_new_key and self._within_offline_grace(now=now):
            self._state["checked_at"] = now
            self._state["message"] = (
                "Chế độ ngoại tuyến (offline grace 24h) — không thể kết nối máy chủ bản quyền."
            )
            self._save()
            return self.status()

        msg = f"Không thể kết nối máy chủ bản quyền ({detail})."
        if is_new_key:
            return {
                "enforced": self.is_enforced,
                "valid": False,
                "status": "network_error",
                "key_masked": mask_license_key(self.license_key),
                "hwid": self._hwid,
                "customer_name": "",
                "expire_at": "",
                "days_left": None,
                "message": msg,
                "checked_at": now,
            }

        self._state.update({
            "valid": False,
            "status": "network_error",
            "message": msg,
            "checked_at": now,
        })
        self._save()
        return self.status()

    async def activate(self, key: str) -> dict[str, Any]:
        cleaned = (key or "").strip()
        if not cleaned:
            raise InvalidRequest("license_key is required")
        return await self.verify_online(key=cleaned)

    async def _loop(self) -> None:
        while True:
            await asyncio.sleep(self._verify_interval)
            try:
                await self.verify_online()
            except Exception as exc:  # pragma: no cover - defensive guard
                log.warning("background license check failed: %s", exc)

    async def start_loop(self) -> None:
        if not self.is_enforced:
            return
        if self.license_key:
            try:
                await self.verify_online()
            except Exception as exc:  # pragma: no cover - defensive guard
                log.warning("initial license check failed: %s", exc)
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._loop())

    async def stop_loop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None
