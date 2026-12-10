"""5-layer anti-crack & anti-copy security primitives for MuseRouter.

Layers:
1. Shared XOR-obfuscated gateway salt (byte-for-byte identical to HTMedia License Gateway).
2. Signed online license response verification (HMAC-SHA256 + timestamp skew check).
3. HWID-bound local license cache MAC (prevents copying data/license.json across machines).
4. Bytecode & web asset integrity manifest (.app_integrity.sig + injected .py detection).
5. Runtime anti-debug guard (active only in protected builds).
"""

from __future__ import annotations

import base64
import ctypes
import hashlib
import hmac
import json
import logging
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any

log = logging.getLogger("muse2api.security")

# Exact XOR-obfuscated shared salt matching D:\htmedia-key-dev\security_utils.py
_SALT_XOR_KEY = 0x5B
_OBFUSCATED_SALT = bytes([
    51, 47, 54, 62, 63, 50, 58, 4, 40, 62, 56, 4, 60, 58, 47, 62, 44,
    58, 34, 4, 40, 58, 55, 47, 4, 105, 107, 105, 109, 4, 35, 99, 98,
])

INTEGRITY_SIG_FILENAME = ".app_integrity.sig"
HARDCODED_LICENSE_URL = "https://htmediakey.click"

_ANTI_DEBUG_LOCK = threading.Lock()
_ANTI_DEBUG_STARTED = False


def get_shared_gateway_salt() -> bytes:
    """Decode the shared gateway HMAC salt dynamically in memory."""
    return bytes(b ^ _SALT_XOR_KEY for b in _OBFUSCATED_SALT)


def get_app_code_root() -> Path:
    """Return the directory containing the ``muse2api`` package (``app/`` in release, ``src/`` in dev)."""
    return Path(__file__).resolve().parents[1]


def is_protected_build() -> bool:
    """Return True when running from a compiled commercial release build.

    Triggered when either:
    - ``.app_integrity.sig`` exists in the ``muse2api`` code root (``app/``) or its parent, OR
    - ``muse2api.licensing.__file__`` (or this module's ``__file__``) ends with ``.pyc``.
    """
    code_root = get_app_code_root()
    if (code_root / INTEGRITY_SIG_FILENAME).is_file():
        return True
    if (code_root.parent / INTEGRITY_SIG_FILENAME).is_file():
        return True

    lic_mod = sys.modules.get("muse2api.licensing")
    lic_file = getattr(lic_mod, "__file__", None) if lic_mod is not None else None
    if isinstance(lic_file, str) and lic_file.lower().endswith(".pyc"):
        return True

    this_file = __file__
    if isinstance(this_file, str) and this_file.lower().endswith(".pyc"):
        return True

    return False


# ── 1. SIGNED LICENSE RESPONSE VERIFICATION ───────────────────────────────────

def compute_license_response_sig(
    key: str,
    hwid: str,
    valid: bool,
    expire_at: str | None,
    status: str | None,
    sig_ts: int | str,
) -> str:
    """Compute the expected HMAC-SHA256 hex digest for a gateway license response."""
    payload = (
        f"{(key or '').strip().upper()}:{(hwid or '').strip()}:"
        f"{1 if valid else 0}:{expire_at or ''}:{status or ''}:{sig_ts}"
    ).encode("utf-8")
    return hmac.new(get_shared_gateway_salt(), payload, hashlib.sha256).hexdigest()


def sign_license_response_check(
    key: str,
    hwid: str,
    valid: bool,
    expire_at: str | None,
    status: str | None,
    sig_ts: Any,
    sig: Any,
    max_skew_s: int = 600,
) -> bool:
    """Verify the HMAC-SHA256 signature and timestamp freshness of a license gateway response."""
    if not isinstance(sig, str) or not sig.strip():
        return False
    if sig_ts is None or isinstance(sig_ts, bool):
        return False
    try:
        ts_int = int(sig_ts)
    except (TypeError, ValueError):
        return False

    now_ts = int(time.time())
    if abs(now_ts - ts_int) > max_skew_s:
        return False

    expected = compute_license_response_sig(
        key=key,
        hwid=hwid,
        valid=bool(valid),
        expire_at=expire_at,
        status=status,
        sig_ts=ts_int,
    )
    return hmac.compare_digest(sig.strip().lower(), expected.lower())


# ── 2. HWID-BOUND LICENSE CACHE MAC ───────────────────────────────────────────

def sign_cache_blob(hwid: str, data_dict: dict[str, Any]) -> str:
    """Compute an HWID-bound HMAC-SHA256 over ``data_dict`` (excluding ``cache_mac``)."""
    clean = {k: v for k, v in data_dict.items() if k != "cache_mac"}
    canonical = json.dumps(clean, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    msg = f"cache:{(hwid or '').strip()}:{canonical}".encode("utf-8")
    return hmac.new(get_shared_gateway_salt(), msg, hashlib.sha256).hexdigest()


def verify_cache_blob(hwid: str, data_dict: dict[str, Any], mac: Any) -> bool:
    """Verify that ``data_dict`` matches ``mac`` for this machine's ``hwid``."""
    if not hwid or not isinstance(mac, str) or not mac.strip():
        return False
    if not isinstance(data_dict, dict):
        return False
    expected = sign_cache_blob(hwid, data_dict)
    return hmac.compare_digest(mac.strip().lower(), expected.lower())


# ── 3. CODE & ASSET INTEGRITY MANIFEST ────────────────────────────────────────

def _collect_integrity_targets(app_root: Path) -> dict[str, str]:
    """Hash every ``*.pyc`` and ``web/dashboard.html`` under ``app_root / 'muse2api'``."""
    root = Path(app_root).resolve()
    pkg_dir = root / "muse2api"
    if not pkg_dir.is_dir():
        raise FileNotFoundError(f"muse2api package directory not found under {root}")

    manifest: dict[str, str] = {}
    for pyc in sorted(pkg_dir.rglob("*.pyc")):
        if not pyc.is_file():
            continue
        rel = pyc.relative_to(root).as_posix()
        manifest[rel] = hashlib.sha256(pyc.read_bytes()).hexdigest()

    dashboard = pkg_dir / "web" / "dashboard.html"
    if dashboard.is_file():
        rel = dashboard.relative_to(root).as_posix()
        manifest[rel] = hashlib.sha256(dashboard.read_bytes()).hexdigest()

    if not manifest:
        raise ValueError(f"No .pyc files found under {pkg_dir}")
    return manifest


def build_integrity_manifest(app_root: Path) -> str:
    """Build, HMAC-sign, XOR-obfuscate, and base64-encode the integrity manifest for ``app_root``."""
    manifest = _collect_integrity_targets(app_root)
    salt = get_shared_gateway_salt()
    manifest_bytes = json.dumps(manifest, sort_keys=True).encode("utf-8")
    sig = hmac.new(salt, manifest_bytes, hashlib.sha256).hexdigest()
    wrapper = json.dumps({"manifest": manifest, "signature": sig}, sort_keys=True).encode("utf-8")
    obfuscated = bytes(b ^ salt[i % len(salt)] for i, b in enumerate(wrapper))
    return base64.b64encode(obfuscated).decode("ascii")


def verify_code_integrity(app_root: Path | None = None) -> tuple[bool, str]:
    """Verify ``.app_integrity.sig``, every hashed file, and ensure zero ``.py`` files exist in ``muse2api/``."""
    root = Path(app_root).resolve() if app_root is not None else get_app_code_root()
    sig_file = root / INTEGRITY_SIG_FILENAME
    if not sig_file.is_file():
        return False, f"Missing integrity signature file: {sig_file.name}"

    try:
        raw_b64 = sig_file.read_text(encoding="utf-8").strip()
        obfuscated = base64.b64decode(raw_b64)
        salt = get_shared_gateway_salt()
        decoded = bytes(b ^ salt[i % len(salt)] for i, b in enumerate(obfuscated))
        wrapper = json.loads(decoded.decode("utf-8"))
    except Exception as exc:
        return False, f"Corrupt integrity signature file: {exc}"

    if not isinstance(wrapper, dict):
        return False, "Invalid integrity manifest structure"

    manifest = wrapper.get("manifest")
    sig = wrapper.get("signature")
    if not isinstance(manifest, dict) or not manifest or not isinstance(sig, str) or not sig:
        return False, "Incomplete integrity manifest or signature"

    expected_sig = hmac.new(
        salt,
        json.dumps(manifest, sort_keys=True).encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    if not hmac.compare_digest(sig, expected_sig):
        return False, "Integrity manifest HMAC signature mismatch"

    pkg_dir = root / "muse2api"
    if not pkg_dir.is_dir():
        return False, "Missing muse2api package directory"

    # Reject any injected .py source files inside app_root/muse2api
    for py_file in sorted(pkg_dir.rglob("*.py")):
        if py_file.is_file():
            rel = py_file.relative_to(root).as_posix()
            return False, f"Unauthorized .py file detected in protected build: {rel}"

    # Verify every file recorded in the manifest
    for rel_path, expected_hash in manifest.items():
        if not isinstance(rel_path, str) or not isinstance(expected_hash, str):
            return False, "Malformed entry in integrity manifest"
        target = (root / rel_path).resolve()
        try:
            target.relative_to(root)
        except ValueError:
            return False, f"Path traversal in integrity manifest: {rel_path}"
        if not target.is_file():
            return False, f"Missing protected file: {rel_path}"
        actual_hash = hashlib.sha256(target.read_bytes()).hexdigest()
        if not hmac.compare_digest(actual_hash, expected_hash):
            return False, f"Tampered protected file detected: {rel_path}"

    return True, "OK"


# ── 4. ANTI-DEBUG GUARD ───────────────────────────────────────────────────────

def check_anti_debug() -> bool:
    """Return True if a Python tracer or Windows debugger is attached."""
    if sys.gettrace() is not None:
        return True

    if sys.platform == "win32":
        try:
            k32 = getattr(getattr(ctypes, "windll", None), "kernel32", None)
            if k32 is not None:
                if k32.IsDebuggerPresent():
                    return True
                is_remote = ctypes.c_bool(False)
                if hasattr(k32, "CheckRemoteDebuggerPresent"):
                    k32.CheckRemoteDebuggerPresent(
                        k32.GetCurrentProcess(),
                        ctypes.byref(is_remote),
                    )
                    if is_remote.value:
                        return True
        except Exception:
            pass

    return False


def start_anti_debug_guard(interval_s: float = 15.0) -> bool:
    """Start background anti-debug monitor daemon thread (only in protected builds)."""
    global _ANTI_DEBUG_STARTED
    if not is_protected_build():
        return False

    with _ANTI_DEBUG_LOCK:
        if _ANTI_DEBUG_STARTED:
            return True
        _ANTI_DEBUG_STARTED = True

    def _guard_loop() -> None:
        while True:
            try:
                if check_anti_debug():
                    os._exit(0)
            except Exception:
                pass
            time.sleep(interval_s)

    t = threading.Thread(target=_guard_loop, name="muse2api-security-guard", daemon=True)
    t.start()
    return True
