"""OTA update checker and safe cumulative zip applier for MuseRouter."""

from __future__ import annotations

import asyncio
import io
import json
import logging
import os
import re
import shutil
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

from . import __version__
from .config import Settings
from .errors import InvalidRequest, UpstreamError
from .licensing import PRODUCT_ID, LicenseManager

log = logging.getLogger("muse2api.updater")

_HTTP_TIMEOUT = 30.0
_DOWNLOAD_TIMEOUT = 120.0
_MAX_BACKUPS = 3

# Exact filenames (lowercased) that OTA must STRICTLY NEVER overwrite anywhere.
FORBIDDEN_EXACT_NAMES: frozenset[str] = frozenset({
    ".env",
    ".env.example",
    "license.json",
    "accounts.json",
    "keys.json",
    "tasks.json",
    "tasks.db",
    "tasks.db-shm",
    "tasks.db-wal",
    "resources.json",
    "proxies.json",
    "api_key",
    "admin_key",
})

# Top-level directory prefixes (lowercased, trailing slash) that OTA must STRICTLY NEVER touch.
FORBIDDEN_PREFIXES: tuple[str, ...] = (
    "data/",
    "bin/",
    "python/",
    "backup_versions/",
    ".venv/",
    ".git/",
)

# File extensions (lowercased) that OTA must STRICTLY NEVER overwrite.
FORBIDDEN_EXTENSIONS: frozenset[str] = frozenset({
    ".db",
    ".db-wal",
    ".db-shm",
    ".sqlite",
    ".sqlite3",
})


def parse_semver(version: str) -> tuple[int, ...]:
    """Parse a SemVer-like string (e.g. 'v0.6.1-beta') into an integer tuple."""
    cleaned = (version or "").strip().lstrip("vV")
    if not cleaned:
        return (0,)
    parts: list[int] = []
    for seg in cleaned.split("."):
        m = re.match(r"(\d+)", seg.strip())
        parts.append(int(m.group(1)) if m else 0)
    return tuple(parts) or (0,)


def compare_semver(a: str, b: str) -> int:
    """Compare two SemVer strings: -1 if a < b, 0 if a == b, 1 if a > b."""
    va = parse_semver(a)
    vb = parse_semver(b)
    n = max(len(va), len(vb))
    pa = va + (0,) * (n - len(va))
    pb = vb + (0,) * (n - len(vb))
    if pa < pb:
        return -1
    if pa > pb:
        return 1
    return 0


def _default_app_root() -> Path:
    cwd = Path.cwd()
    if (cwd / "version.json").is_file() or (cwd / "src" / "muse2api").is_dir():
        return cwd
    candidate = Path(__file__).resolve().parents[2]
    if candidate.is_dir():
        return candidate
    return cwd


def _is_protected_relpath(rel_posix: str) -> bool:
    """Return True if a relative POSIX path inside the zip must NEVER be overwritten."""
    norm = rel_posix.lstrip("./")
    lower = norm.lower()
    if not lower:
        return True
    for prefix in FORBIDDEN_PREFIXES:
        if lower == prefix.rstrip("/") or lower.startswith(prefix):
            return True
    name = lower.rsplit("/", 1)[-1]
    if name in FORBIDDEN_EXACT_NAMES:
        return True
    for ext in FORBIDDEN_EXTENSIONS:
        if name.endswith(ext):
            return True
    return False


def _is_unsafe_zip_path(raw_name: str) -> bool:
    if not raw_name or raw_name.startswith(("/", "\\")):
        return True
    norm = raw_name.replace("\\", "/")
    if ":" in norm.split("/", 1)[0]:
        return True
    parts = [p for p in norm.split("/") if p]
    return any(p == ".." for p in parts)


class UpdateManager:
    """Checks for OTA updates and applies cumulative patches safely."""

    def __init__(
        self,
        settings: Settings,
        license_manager: LicenseManager,
        *,
        app_root: Path | None = None,
        http_client: httpx.AsyncClient | None = None,
        auto_restart: bool = False,
    ) -> None:
        self._settings = settings
        self._license = license_manager
        self._app_root = (app_root or _default_app_root()).resolve()
        self._http_client = http_client
        self._auto_restart = auto_restart
        self._lock = asyncio.Lock()

    @property
    def app_root(self) -> Path:
        return self._app_root

    def current_version(self) -> str:
        vfile = self._app_root / "version.json"
        if vfile.is_file():
            try:
                data = json.loads(vfile.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    ver = str(data.get("version") or data.get("latest_version") or "").strip()
                    if ver:
                        return ver
            except (OSError, ValueError):
                pass
        return __version__

    def setup_url(self) -> str:
        return f"{self._settings.license_url.rstrip('/')}/download/{PRODUCT_ID}"

    async def _http_get(
        self,
        url: str,
        *,
        params: dict[str, str],
        timeout: float,
    ) -> httpx.Response:
        if self._http_client is not None:
            return await self._http_client.get(url, params=params, timeout=timeout)
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
            return await client.get(url, params=params)

    async def check_update(self) -> dict[str, Any]:
        current = self.current_version()
        url = f"{self._settings.license_url.rstrip('/')}/api/updates/check"
        params = {
            "product": PRODUCT_ID,
            "client_version": current,
            "license_key": self._license.license_key,
        }
        try:
            resp = await self._http_get(url, params=params, timeout=_HTTP_TIMEOUT)
        except (httpx.HTTPError, OSError) as exc:
            raise UpstreamError(f"Failed to check for updates: {exc}") from None

        if resp.status_code >= 400:
            raise UpstreamError(f"Update check failed with HTTP {resp.status_code}")

        try:
            data = resp.json()
        except ValueError:
            raise UpstreamError("Update server returned invalid JSON") from None

        if not isinstance(data, dict):
            raise UpstreamError("Update server returned unexpected payload")

        latest = str(data.get("latest_version") or current).strip()
        min_required = str(data.get("min_version_required") or "").strip()
        has_update = bool(latest and compare_semver(latest, current) > 0)
        force_installer = bool(min_required and compare_semver(current, min_required) < 0)

        return {
            "current_version": current,
            "latest_version": latest,
            "has_update": has_update,
            "force_installer": force_installer,
            "changelog": str(data.get("changelog") or ""),
            "release_date": str(data.get("release_date") or ""),
            "size_mb": data.get("size_mb"),
            "setup_url": self.setup_url(),
        }

    def _prune_old_backups(self, backups_root: Path) -> None:
        if not backups_root.is_dir():
            return
        dirs = sorted(
            (d for d in backups_root.iterdir() if d.is_dir()),
            key=lambda p: p.name,
            reverse=True,
        )
        for old in dirs[_MAX_BACKUPS:]:
            shutil.rmtree(old, ignore_errors=True)

    def _schedule_restart(self) -> None:
        if not self._auto_restart:
            return
        try:
            loop = asyncio.get_running_loop()
            loop.call_later(1.5, os._exit, 0)
        except RuntimeError:  # pragma: no cover
            pass

    async def apply_update(self) -> dict[str, Any]:
        async with self._lock:
            url = f"{self._settings.license_url.rstrip('/')}/api/updates/download/latest"
            params = {
                "product": PRODUCT_ID,
                "license_key": self._license.license_key,
            }
            try:
                resp = await self._http_get(url, params=params, timeout=_DOWNLOAD_TIMEOUT)
            except (httpx.HTTPError, OSError) as exc:
                raise UpstreamError(f"Failed to download update package: {exc}") from None

            if resp.status_code >= 400:
                raise UpstreamError(f"Update download failed with HTTP {resp.status_code}")

            raw_bytes = resp.content
            if not raw_bytes:
                raise InvalidRequest("Downloaded update package is empty")

            try:
                zf = zipfile.ZipFile(io.BytesIO(raw_bytes))
            except zipfile.BadZipFile:
                raise InvalidRequest("Downloaded update package is not a valid zip archive") from None

            with zf:
                bad_member = zf.testzip()
                if bad_member is not None:
                    raise InvalidRequest(f"Corrupt entry in update archive: {bad_member}")

                stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
                backups_root = self._app_root / "backup_versions"
                backup_dir = backups_root / stamp
                updated_files: list[str] = []
                skipped_files: list[str] = []

                for info in zf.infolist():
                    if info.is_dir():
                        continue
                    raw_name = info.filename
                    if _is_unsafe_zip_path(raw_name):
                        skipped_files.append(raw_name)
                        continue

                    rel_posix = raw_name.replace("\\", "/").lstrip("./")
                    if _is_protected_relpath(rel_posix):
                        skipped_files.append(rel_posix)
                        continue

                    target = (self._app_root / rel_posix).resolve()
                    try:
                        target.relative_to(self._app_root)
                    except ValueError:
                        skipped_files.append(rel_posix)
                        continue

                    if target.is_file():
                        bak_target = backup_dir / rel_posix
                        bak_target.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(target, bak_target)

                    target.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(info, "r") as src, target.open("wb") as dst:
                        shutil.copyfileobj(src, dst)
                    updated_files.append(rel_posix)

                    # If a compiled .pyc was extracted, remove any sibling .py so Python loads .pyc.
                    if target.suffix.lower() == ".pyc":
                        sibling_py = target.with_suffix(".py")
                        if sibling_py.is_file():
                            bak_py = backup_dir / sibling_py.relative_to(self._app_root)
                            bak_py.parent.mkdir(parents=True, exist_ok=True)
                            shutil.copy2(sibling_py, bak_py)
                            sibling_py.unlink()

                self._prune_old_backups(backups_root)

            updated_to = self.current_version()
            self._schedule_restart()
            return {
                "ok": True,
                "updated_to": updated_to,
                "restart_required": True,
                "updated_files": len(updated_files),
                "skipped_files": len(skipped_files),
                "message": f"Đã cập nhật lên phiên bản {updated_to}. Đang khởi động lại...",
            }
