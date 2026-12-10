from __future__ import annotations

import io
import json
import re
import time
import zipfile
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from muse2api.app import create_app
from muse2api.config import Settings
from muse2api.drivers.mock import MockDriver
from muse2api.licensing import OFFLINE_GRACE_SECONDS, LicenseManager, get_machine_hwid
from muse2api.updater import UpdateManager, compare_semver

API_KEY = "test-key"
ADMIN_KEY = "admin-key"
AUTH_HDR = {"Authorization": f"Bearer {API_KEY}"}
ADMIN_HDR = {"Authorization": f"Bearer {ADMIN_KEY}"}


def _make_enforced_app(
    tmp_path: Path,
    handler: Any,
    *,
    license_key: str = "",
    license_enforce: bool = True,
    app_root: Path | None = None,
) -> tuple[Any, httpx.AsyncClient]:
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        data_dir=tmp_path / "data",
        api_key=API_KEY,
        admin_key=ADMIN_KEY,
        driver="browser",  # non-mock so license enforcement is active
        license_url="https://license.test",
        license_key=license_key,
        license_enforce=license_enforce,
    )
    app = create_app(settings, MockDriver(delay=0))
    mock_http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    svc = app.state.services
    svc.license = LicenseManager(settings, http_client=mock_http)
    svc.updater = UpdateManager(
        settings,
        svc.license,
        app_root=app_root or (tmp_path / "app"),
        http_client=mock_http,
        auto_restart=False,
    )
    return app, mock_http


def _zip_bytes(entries: dict[str, bytes | str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buf.getvalue()


def test_hwid_format_and_determinism():
    h1 = get_machine_hwid()
    h2 = get_machine_hwid()
    assert h1 == h2
    assert re.fullmatch(r"HWID-[0-9A-F]{24}", h1), f"unexpected HWID format: {h1}"


def test_mock_driver_not_enforced_by_default(client: TestClient, admin: dict[str, str], auth: dict[str, str]):
    r = client.get("/admin/license", headers=admin)
    assert r.status_code == 200
    body = r.json()
    assert body["enforced"] is False
    assert re.fullmatch(r"HWID-[0-9A-F]{24}", body["hwid"])
    assert client.get("/v1/models", headers=auth).status_code == 200


def test_license_activation_and_v1_gating(tmp_path: Path):
    seen_requests: list[tuple[str, dict[str, str], str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_requests.append((
            request.url.path,
            dict(request.url.params),
            request.headers.get("x-machine-hwid", ""),
        ))
        if request.url.path == "/api/license/MSR-GOOD-1234/status":
            return httpx.Response(200, json={
                "valid": True,
                "status": "active",
                "expire_at": "2099-12-31",
                "days_left": 365,
                "customer_name": "Alice",
                "hwid": request.headers.get("x-machine-hwid", ""),
                "hwid_mismatch": False,
                "message": "OK",
            })
        return httpx.Response(200, json={
            "valid": False,
            "status": "not_found",
            "message": "Key not found",
        })

    app, _ = _make_enforced_app(tmp_path, handler)
    with TestClient(app) as c:
        # Missing API key still returns 401
        r_unauth = c.get("/v1/models")
        assert r_unauth.status_code == 401
        assert r_unauth.json()["error"]["code"] == "invalid_api_key"

        # Valid API key without license -> 403 license_required
        r_blocked = c.get("/v1/models", headers=AUTH_HDR)
        assert r_blocked.status_code == 403
        assert r_blocked.json()["error"]["code"] == "license_required"

        # Activate valid key via admin API
        r_act = c.post("/admin/license/activate", headers=ADMIN_HDR, json={"license_key": "MSR-GOOD-1234"})
        assert r_act.status_code == 200
        act_body = r_act.json()
        assert act_body["enforced"] is True
        assert act_body["valid"] is True
        assert act_body["status"] == "active"
        assert act_body["customer_name"] == "Alice"
        assert act_body["expire_at"] == "2099-12-31"
        assert act_body["days_left"] == 365
        assert act_body["key_masked"] == "MSR-****1234"

        # Verify request sent product=muserouter and X-Machine-Hwid
        assert seen_requests[-1][1].get("product") == "muserouter"
        assert seen_requests[-1][2] == get_machine_hwid()

        # Persisted in data/license.json
        lic_file = tmp_path / "data" / "license.json"
        assert lic_file.is_file()
        saved = json.loads(lic_file.read_text(encoding="utf-8"))
        assert saved["license_key"] == "MSR-GOOD-1234"
        assert saved["valid"] is True

        # Now /v1/models succeeds
        assert c.get("/v1/models", headers=AUTH_HDR).status_code == 200


@pytest.mark.parametrize(
    ("server_payload", "expected_status"),
    [
        ({"valid": False, "status": "expired", "expire_at": "2020-01-01", "message": "Expired"}, "expired"),
        ({"valid": False, "status": "disabled", "message": "Revoked"}, "disabled"),
        ({"valid": False, "status": "hwid_locked", "hwid_mismatch": True, "message": "Locked"}, "hwid_locked"),
        ({"valid": False, "status": "product_mismatch", "message": "Wrong product"}, "product_mismatch"),
    ],
)
def test_invalid_license_states_block_v1_models(
    tmp_path: Path,
    server_payload: dict[str, Any],
    expected_status: str,
):
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=server_payload)

    app, _ = _make_enforced_app(tmp_path, handler, license_key="MSR-TEST-0001")
    with TestClient(app) as c:
        st = c.get("/admin/license", headers=ADMIN_HDR).json()
        assert st["enforced"] is True
        assert st["valid"] is False
        assert st["status"] == expected_status

        r = c.get("/v1/models", headers=AUTH_HDR)
        assert r.status_code == 403
        assert r.json()["error"]["code"] == "license_required"


def test_offline_grace_24h(tmp_path: Path):
    online = {"ok": True}

    def handler(_request: httpx.Request) -> httpx.Response:
        if not online["ok"]:
            raise httpx.ConnectError("gateway unreachable")
        return httpx.Response(200, json={
            "valid": True,
            "status": "active",
            "expire_at": "2099-12-31",
            "days_left": 100,
            "customer_name": "GraceUser",
            "hwid_mismatch": False,
            "message": "OK",
        })

    app, _ = _make_enforced_app(tmp_path, handler, license_key="MSR-GRACE-9999")
    with TestClient(app) as c:
        assert c.get("/v1/models", headers=AUTH_HDR).status_code == 200

        # Gateway goes offline -> within 24h grace, still valid!
        online["ok"] = False
        r_ref = c.post("/admin/license/refresh", headers=ADMIN_HDR)
        assert r_ref.status_code == 200
        assert r_ref.json()["valid"] is True
        assert c.get("/v1/models", headers=AUTH_HDR).status_code == 200

        # Simulate >24h since last_verified_at -> grace expires, blocks /v1/models
        app.state.services.license._state["last_verified_at"] = time.time() - OFFLINE_GRACE_SECONDS - 60
        r_ref2 = c.post("/admin/license/refresh", headers=ADMIN_HDR)
        assert r_ref2.status_code == 200
        assert r_ref2.json()["valid"] is False
        assert r_ref2.json()["status"] == "network_error"
        assert c.get("/v1/models", headers=AUTH_HDR).status_code == 403


def test_offline_grace_respects_expiry_date(tmp_path: Path):
    online = {"ok": True}

    def handler(_request: httpx.Request) -> httpx.Response:
        if not online["ok"]:
            raise httpx.ConnectError("offline")
        return httpx.Response(200, json={
            "valid": True,
            "status": "active",
            "expire_at": "2099-12-31",
            "days_left": 10,
            "customer_name": "ExpUser",
            "hwid_mismatch": False,
        })

    app, _ = _make_enforced_app(tmp_path, handler, license_key="MSR-EXP-1111")
    with TestClient(app) as c:
        assert c.get("/v1/models", headers=AUTH_HDR).status_code == 200
        # Expire date has now passed while offline
        app.state.services.license._state["expire_at"] = "2020-01-01"
        online["ok"] = False
        r_ref = c.post("/admin/license/refresh", headers=ADMIN_HDR)
        assert r_ref.json()["valid"] is False
        assert c.get("/v1/models", headers=AUTH_HDR).status_code == 403


def test_semver_comparison():
    assert compare_semver("0.5.0", "0.6.0") == -1
    assert compare_semver("v0.6.0", "0.6.0") == 0
    assert compare_semver("1.0.0", "0.9.9") == 1
    assert compare_semver("0.6.1", "0.6.0") == 1


def test_ota_check_update_and_force_installer(tmp_path: Path):
    app_root = tmp_path / "app"
    app_root.mkdir()
    (app_root / "version.json").write_text(json.dumps({"version": "0.5.0"}), encoding="utf-8")

    state = {
        "latest_version": "0.6.0",
        "min_version_required": "0.5.0",
        "release_date": "2026-12-10",
        "changelog": "- Added licensing & OTA",
        "size_mb": 4.2,
    }

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/updates/check"
        assert request.url.params.get("product") == "muserouter"
        assert request.url.params.get("client_version") == "0.5.0"
        return httpx.Response(200, json={
            "has_update": True,
            **state,
        })

    app, _ = _make_enforced_app(tmp_path, handler, license_enforce=False, app_root=app_root)
    with TestClient(app) as c:
        r = c.get("/admin/updates/check", headers=ADMIN_HDR)
        assert r.status_code == 200
        body = r.json()
        assert body["current_version"] == "0.5.0"
        assert body["latest_version"] == "0.6.0"
        assert body["has_update"] is True
        assert body["force_installer"] is False
        assert body["changelog"] == "- Added licensing & OTA"
        assert body["setup_url"] == "https://license.test/download/muserouter"

        # Bump min_version_required above current -> force_installer=True
        state["min_version_required"] = "0.5.5"
        r2 = c.get("/admin/updates/check", headers=ADMIN_HDR)
        assert r2.status_code == 200
        assert r2.json()["force_installer"] is True


def test_ota_apply_update_safe_extraction_and_protections(tmp_path: Path):
    app_root = tmp_path / "app"
    (app_root / "data").mkdir(parents=True)
    (app_root / "bin").mkdir(parents=True)
    (app_root / "python").mkdir(parents=True)
    (app_root / "src" / "muse2api").mkdir(parents=True)

    # Protected user files that must NEVER be overwritten
    (app_root / ".env").write_text("SECRET_ENV=keep_me\n", encoding="utf-8")
    (app_root / ".env.example").write_text("EXAMPLE=keep_me\n", encoding="utf-8")
    (app_root / "data" / "accounts.json").write_text('{"accounts":["keep"]}', encoding="utf-8")
    (app_root / "data" / "license.json").write_text('{"license_key":"MSR-KEEP"}', encoding="utf-8")
    (app_root / "data" / "requests.db").write_bytes(b"sqlite-keep")
    (app_root / "bin" / "cloudflared.exe").write_bytes(b"bin-keep")
    (app_root / "python" / "python.exe").write_bytes(b"py-keep")
    (app_root / "version.json").write_text(json.dumps({"version": "0.5.0"}), encoding="utf-8")
    (app_root / "src" / "muse2api" / "mod.py").write_text("x = 1\n", encoding="utf-8")
    (app_root / "src" / "muse2api" / "plain.txt").write_text("old-content", encoding="utf-8")

    patch_zip = _zip_bytes({
        "version.json": json.dumps({"version": "0.6.0"}),
        "src/muse2api/mod.pyc": b"fake-pyc-bytecode",
        "src/muse2api/plain.txt": "new-content",
        # Forbidden / dangerous entries that MUST be skipped
        ".env": "OVERWRITTEN=bad",
        ".env.example": "OVERWRITTEN=bad",
        "data/accounts.json": "OVERWRITTEN",
        "data/license.json": "OVERWRITTEN",
        "data/requests.db": b"bad-db",
        "custom.db": b"bad-db",
        "bin/cloudflared.exe": b"bad-bin",
        "python/python.exe": b"bad-py",
        "keys.json": "bad",
        "tasks.json": "bad",
        "../outside.txt": "escape-attempt",
    })

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/updates/download/latest":
            assert request.url.params.get("product") == "muserouter"
            return httpx.Response(200, content=patch_zip)
        return httpx.Response(404)

    app, _ = _make_enforced_app(tmp_path, handler, license_enforce=False, app_root=app_root)
    with TestClient(app) as c:
        r = c.post("/admin/updates/apply", headers=ADMIN_HDR)
        assert r.status_code == 200
        body = r.json()
        assert body["ok"] is True
        assert body["updated_to"] == "0.6.0"
        assert body["restart_required"] is True

    # Allowed files were updated
    assert json.loads((app_root / "version.json").read_text(encoding="utf-8"))["version"] == "0.6.0"
    assert (app_root / "src" / "muse2api" / "plain.txt").read_text(encoding="utf-8") == "new-content"
    assert (app_root / "src" / "muse2api" / "mod.pyc").read_bytes() == b"fake-pyc-bytecode"
    # Sibling .py removed when .pyc was extracted
    assert not (app_root / "src" / "muse2api" / "mod.py").exists()

    # Backups were created
    backups = list((app_root / "backup_versions").iterdir())
    assert len(backups) == 1
    assert (backups[0] / "src" / "muse2api" / "plain.txt").read_text(encoding="utf-8") == "old-content"
    assert (backups[0] / "src" / "muse2api" / "mod.py").read_text(encoding="utf-8") == "x = 1\n"

    # Protected files were STRICTLY untouched
    assert (app_root / ".env").read_text(encoding="utf-8") == "SECRET_ENV=keep_me\n"
    assert (app_root / ".env.example").read_text(encoding="utf-8") == "EXAMPLE=keep_me\n"
    assert (app_root / "data" / "accounts.json").read_text(encoding="utf-8") == '{"accounts":["keep"]}'
    assert (app_root / "data" / "license.json").read_text(encoding="utf-8") == '{"license_key":"MSR-KEEP"}'
    assert (app_root / "data" / "requests.db").read_bytes() == b"sqlite-keep"
    assert (app_root / "bin" / "cloudflared.exe").read_bytes() == b"bin-keep"
    assert (app_root / "python" / "python.exe").read_bytes() == b"py-keep"
    assert not (app_root / "custom.db").exists()
    assert not (app_root / "keys.json").exists()
    assert not (app_root / "tasks.json").exists()
    assert not (tmp_path / "outside.txt").exists()


def test_ota_apply_rejects_corrupt_zip(tmp_path: Path):
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"not-a-zip-file")

    app, _ = _make_enforced_app(tmp_path, handler, license_enforce=False)
    with TestClient(app) as c:
        r = c.post("/admin/updates/apply", headers=ADMIN_HDR)
        assert r.status_code == 400
