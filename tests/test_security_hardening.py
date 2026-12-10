from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import httpx
import pytest

from muse2api import app as app_mod
from muse2api import licensing as licensing_mod
from muse2api.config import Settings
from muse2api.drivers.mock import MockDriver
from muse2api.licensing import LicenseManager
from muse2api.security import (
    HARDCODED_LICENSE_URL,
    INTEGRITY_SIG_FILENAME,
    build_integrity_manifest,
    compute_license_response_sig,
    get_shared_gateway_salt,
    sign_cache_blob,
    sign_license_response_check,
    verify_cache_blob,
    verify_code_integrity,
)


def _make_settings(tmp_path: Path, **overrides: Any) -> Settings:
    defaults: dict[str, Any] = {
        "_env_file": None,
        "data_dir": tmp_path / "data",
        "api_key": "test-api-key",
        "admin_key": "test-admin-key",
        "driver": "browser",
        "license_url": "https://license.test",
        "license_enforce": True,
    }
    defaults.update(overrides)
    return Settings(**defaults)


def test_shared_salt_matches_gateway_expected_value():
    salt = get_shared_gateway_salt()
    assert isinstance(salt, bytes)
    assert len(salt) == 33
    assert salt == b"htmedia_sec_gateway_salt_2026_x89"


def test_env_bypass_blocked_in_protected_mode(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(licensing_mod, "is_protected_build", lambda: True)
    settings = _make_settings(
        tmp_path,
        driver="mock",
        license_enforce=False,
        license_url="http://127.0.0.1:9999",
    )
    mgr = LicenseManager(settings)
    assert mgr.is_enforced is True
    assert mgr.license_url == HARDCODED_LICENSE_URL == "https://htmediakey.click"


@pytest.mark.asyncio
async def test_protected_mode_rejects_unsigned_and_forged_responses(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr(licensing_mod, "is_protected_build", lambda: True)
    seen_urls: list[str] = []

    def unsigned_handler(request: httpx.Request) -> httpx.Response:
        seen_urls.append(str(request.url))
        return httpx.Response(200, json={
            "valid": True,
            "status": "active",
            "expire_at": "2099-12-31",
            "days_left": 365,
            "customer_name": "Spoofed",
        })

    settings = _make_settings(
        tmp_path,
        license_enforce=False,
        license_url="http://127.0.0.1:9999",
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(unsigned_handler)) as client:
        mgr = LicenseManager(settings, http_client=client)
        res = await mgr.activate("MSR-SPOOF-1111")
        assert res["valid"] is False
        assert res["status"] == "signature_invalid"
        assert mgr.is_valid() is False
        # Must have contacted the hard-locked gateway URL, NOT 127.0.0.1
        assert seen_urls and seen_urls[0].startswith("https://htmediakey.click/api/license/")

    # Forged signature must also be rejected
    def forged_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={
            "valid": True,
            "status": "active",
            "expire_at": "2099-12-31",
            "sig_ts": int(time.time()),
            "sig": "0" * 64,
        })

    async with httpx.AsyncClient(transport=httpx.MockTransport(forged_handler)) as client:
        mgr = LicenseManager(settings, http_client=client)
        res = await mgr.activate("MSR-FORGE-2222")
        assert res["valid"] is False
        assert res["status"] == "signature_invalid"
        assert mgr.is_valid() is False


@pytest.mark.asyncio
async def test_protected_mode_accepts_valid_signed_response(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr(licensing_mod, "is_protected_build", lambda: True)

    def signed_handler(request: httpx.Request) -> httpx.Response:
        hwid = request.headers["x-machine-hwid"]
        key = "MSR-VALID-9999"
        expire_at = "2099-12-31"
        status = "active"
        sig_ts = int(time.time())
        sig = compute_license_response_sig(key, hwid, True, expire_at, status, sig_ts)
        return httpx.Response(200, json={
            "valid": True,
            "status": status,
            "expire_at": expire_at,
            "days_left": 999,
            "customer_name": "Legit User",
            "sig_ts": sig_ts,
            "sig": sig,
        })

    settings = _make_settings(tmp_path)
    async with httpx.AsyncClient(transport=httpx.MockTransport(signed_handler)) as client:
        mgr = LicenseManager(settings, http_client=client)
        res = await mgr.activate("MSR-VALID-9999")
        assert res["valid"] is True
        assert res["status"] == "active"
        assert mgr.is_valid() is True


def test_signature_skew_and_field_tamper_rejected():
    key = "MSR-KEY-1234"
    hwid = "HWID-0123456789ABCDEF01234567"
    now_ts = int(time.time())
    sig = compute_license_response_sig(key, hwid, True, "2099-12-31", "active", now_ts)

    assert sign_license_response_check(key, hwid, True, "2099-12-31", "active", now_ts, sig) is True
    # Wrong HWID
    assert sign_license_response_check(key, "HWID-OTHER", True, "2099-12-31", "active", now_ts, sig) is False
    # Tampered expire_at
    assert sign_license_response_check(key, hwid, True, "2199-12-31", "active", now_ts, sig) is False
    # Stale timestamp (>600s old)
    old_ts = now_ts - 601
    old_sig = compute_license_response_sig(key, hwid, True, "2099-12-31", "active", old_ts)
    assert sign_license_response_check(key, hwid, True, "2099-12-31", "active", old_ts, old_sig) is False
    # Future timestamp (>600s ahead)
    fut_ts = now_ts + 601
    fut_sig = compute_license_response_sig(key, hwid, True, "2099-12-31", "active", fut_ts)
    assert sign_license_response_check(key, hwid, True, "2099-12-31", "active", fut_ts, fut_sig) is False


@pytest.mark.asyncio
async def test_copied_or_tampered_license_json_is_wiped_on_load(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    hwid_pc_a = "HWID-AAAAAAAAAAAAAAAAAAAAAAAA"
    hwid_pc_b = "HWID-BBBBBBBBBBBBBBBBBBBBBBBB"

    monkeypatch.setattr(licensing_mod, "get_machine_hwid", lambda: hwid_pc_a)

    def ok_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={
            "valid": True,
            "status": "active",
            "expire_at": "2099-12-31",
            "days_left": 100,
            "customer_name": "PC-A",
        })

    settings = _make_settings(tmp_path)
    async with httpx.AsyncClient(transport=httpx.MockTransport(ok_handler)) as client:
        mgr_a = LicenseManager(settings, http_client=client)
        res = await mgr_a.activate("MSR-COPY-TEST")
        assert res["valid"] is True

    # Reload on PC-A -> still valid
    mgr_a_reload = LicenseManager(settings)
    assert mgr_a_reload.is_valid() is True
    assert mgr_a_reload.license_key == "MSR-COPY-TEST"

    # Verify cache_mac helper directly
    saved = json.loads(settings.license_file.read_text(encoding="utf-8"))
    assert verify_cache_blob(hwid_pc_a, saved, saved["cache_mac"]) is True
    assert verify_cache_blob(hwid_pc_b, saved, saved["cache_mac"]) is False

    # Copy license.json to PC-B (different HWID) -> cached valid state MUST be wiped
    monkeypatch.setattr(licensing_mod, "get_machine_hwid", lambda: hwid_pc_b)
    mgr_b = LicenseManager(settings)
    assert mgr_b.is_valid() is False
    assert mgr_b.status()["status"] == "missing"

    # Tamper valid=True / expire_at on PC-A without updating cache_mac -> wiped
    monkeypatch.setattr(licensing_mod, "get_machine_hwid", lambda: hwid_pc_a)
    saved["expire_at"] = "2199-12-31"
    settings.license_file.write_text(json.dumps(saved), encoding="utf-8")
    mgr_tampered = LicenseManager(settings)
    assert mgr_tampered.is_valid() is False
    assert mgr_tampered.status()["status"] == "missing"

    # Verify sign_cache_blob roundtrip
    blob = {"license_key": "MSR-X", "valid": True}
    mac = sign_cache_blob(hwid_pc_a, blob)
    assert verify_cache_blob(hwid_pc_a, blob, mac) is True


def test_code_integrity_catches_tampered_pyc_and_injected_py(tmp_path: Path):
    app_root = tmp_path / "app"
    pkg_dir = app_root / "muse2api"
    web_dir = pkg_dir / "web"
    web_dir.mkdir(parents=True)

    pyc_a = pkg_dir / "__init__.pyc"
    pyc_b = pkg_dir / "licensing.pyc"
    dash = web_dir / "dashboard.html"

    pyc_a.write_bytes(b"\x00\x01\x02fake-init-bytecode")
    pyc_b.write_bytes(b"\x03\x04\x05fake-licensing-bytecode")
    dash.write_text("<html><body>MuseRouter</body></html>", encoding="utf-8")

    sig_text = build_integrity_manifest(app_root)
    sig_file = app_root / INTEGRITY_SIG_FILENAME
    sig_file.write_text(sig_text, encoding="utf-8")

    # 1. Clean build passes
    ok, msg = verify_code_integrity(app_root)
    assert ok is True, msg

    # 2. Injecting a .py file is caught immediately
    injected = pkg_dir / "hack.py"
    injected.write_text("print('cracked')\n", encoding="utf-8")
    ok, msg = verify_code_integrity(app_root)
    assert ok is False
    assert "Unauthorized .py" in msg
    injected.unlink()

    # Clean again
    assert verify_code_integrity(app_root)[0] is True

    # 3. Flipping 1 byte in a .pyc file is caught
    orig_bytes = pyc_b.read_bytes()
    pyc_b.write_bytes(orig_bytes[:-1] + bytes([orig_bytes[-1] ^ 0xFF]))
    ok, msg = verify_code_integrity(app_root)
    assert ok is False
    assert "Tampered protected file" in msg
    pyc_b.write_bytes(orig_bytes)

    # 4. Modifying dashboard.html is caught
    orig_html = dash.read_text(encoding="utf-8")
    dash.write_text(orig_html + "<!-- hacked -->", encoding="utf-8")
    ok, msg = verify_code_integrity(app_root)
    assert ok is False
    assert "Tampered protected file" in msg
    dash.write_text(orig_html, encoding="utf-8")

    # 5. Tampering .app_integrity.sig is caught
    sig_file.write_text("not-valid-base64!!!", encoding="utf-8")
    ok, msg = verify_code_integrity(app_root)
    assert ok is False


def test_create_app_refuses_startup_when_protected_integrity_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr(app_mod, "is_protected_build", lambda: True)
    monkeypatch.setattr(
        app_mod,
        "verify_code_integrity",
        lambda: (False, "Tampered protected file detected: muse2api/licensing.pyc"),
    )
    settings = _make_settings(tmp_path)
    with pytest.raises(RuntimeError, match="code integrity check failed"):
        app_mod.create_app(settings, MockDriver(delay=0))
