"""Tests for unified single-server Muse Edit (/v2/edit + /admin/edit-pool/* + .env Settings)."""

from __future__ import annotations

import hashlib
import os
import secrets
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from muse2api.app import create_app
from muse2api.config import Settings
from muse2api.drivers.mock import MockDriver
from muse2api.edit_v2.auth import build_signed_assertion
from muse2api.edit_v2.executor import MuseCloudV2Executor, SandboxDeterministicExecutor
from muse2api.services.container import Services


@pytest.fixture(autouse=True)
def _clear_host_edit_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in [n for n in os.environ if n.upper().startswith("MUSE2API_EDIT")]:
        monkeypatch.delenv(name)


def _mfa_headers(bearer: str, mfa_secret: str, action: str, reason: str) -> dict[str, str]:
    now = int(time.time())
    assertion = build_signed_assertion(
        {
            "audience": "muserouter.edit.v2",
            "action": action,
            "nonce": f"n_{secrets.token_hex(8)}",
            "reason_hash": "sha256:" + hashlib.sha256(reason.encode("utf-8")).hexdigest(),
            "iat": now,
            "exp": now + 120,
        },
        mfa_secret,
    )
    return {
        "Authorization": f"Bearer {bearer}",
        "X-Owner-MFA-Assertion": assertion,
    }


def test_dotenv_edit_v2_settings_and_auto_executor(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    tok = "mev2_test_token_" + secrets.token_hex(6)
    mfa = "mfa_test_secret_" + secrets.token_hex(6)
    payos = "payos_test_secret_" + secrets.token_hex(6)
    env_file.write_text(
        "\n".join([
            "MUSE2API_ADMIN_KEY=adm_unified_test",
            f"MUSE2API_EDIT_V2_TOKEN={tok}",
            f"MUSE2API_EDIT_V2_MFA_SECRET={mfa}",
            f"MUSE2API_EDIT_V2_PAYOS_SECRET={payos}",
            "MUSE2API_EDIT_CDP_PORT=19229",
        ]),
        encoding="utf-8",
    )

    # 1. Mock driver + edit_v2_executor=auto -> sandbox
    s_mock = Settings(_env_file=env_file, data_dir=tmp_path / "d_mock", driver="mock")  # type: ignore[call-arg]
    app = create_app(s_mock, MockDriver(delay=0))
    assert isinstance(app.state.services.edit_v2.executor, SandboxDeterministicExecutor)
    assert app.state.services.edit_v2.payos_secret == payos

    with TestClient(app) as c:
        cap = c.get("/v2/edit/capabilities", headers={"Authorization": f"Bearer {tok}"})
        assert cap.status_code == 200
        # Seed via MFA secret loaded purely from .env (not os.environ)
        seed = c.post(
            "/v2/edit/sandbox/reset",
            headers=_mfa_headers(tok, mfa, "sandbox.reset", "dotenv_seed"),
            json={
                "contract_version": 2,
                "binding": None,
                "idempotency_key": "seed_dotenv_1",
                "payload": {"account_count": 2, "reason": "dotenv_seed"},
            },
        )
        assert seed.status_code == 200, seed.text

    # 2. Browser driver + edit_v2_executor=auto -> MuseCloudV2Executor production + skill_agent on
    s_browser = Settings(
        _env_file=env_file,  # type: ignore[call-arg]
        data_dir=tmp_path / "d_browser",
        driver="browser",
        warm_threads=0,
        keepalive_enabled=False,
    )
    svc_browser = Services.build(s_browser, MockDriver(delay=0))
    assert isinstance(svc_browser.edit_v2.executor, MuseCloudV2Executor)
    assert svc_browser.edit_v2.executor.environment == "production"
    assert svc_browser.edit_v2.executor.skill_agent_enabled is True
    assert svc_browser.edit_v2.executor.multilayer_enabled is True
    assert svc_browser.edit_v2.executor.cleanup_enabled is True
    assert svc_browser.edit_v2.executor.browser_pool is not None


def test_inprocess_admin_edit_pool_lifecycle(client: TestClient, admin: dict[str, str]) -> None:
    secret = client.app.state.services.settings.effective_admin_key

    # 1. Create a Shared Pool account, then transfer it into Kho Muse Edit in-process
    created = client.post(
        "/admin/accounts",
        headers=admin,
        json={"label": "shared-01", "cookies": {"hatch_sess": "sess_secret_001"}},
    )
    assert created.status_code == 200, created.text
    acc_id = created.json()["account"]["id"]
    assert not client.app.state.services.pool.reserved(acc_id)

    tr = client.post(
        "/admin/edit-pool/transfer-from-shared",
        headers=admin,
        json={"account_id": acc_id, "label": "edit-dedicated-01", "disable_in_shared": True},
    )
    assert tr.status_code == 200, tr.text
    assert tr.json()["transferred"] is True
    assert tr.json()["disabled_in_shared"] is True
    # Immediately reserved out of Shared Pool without waiting 15s TTL
    assert client.app.state.services.pool.reserved(acc_id)
    assert client.app.state.services.pool.get(acc_id).enabled is False

    # 2. Direct import with bare hatch_sess value
    imp = client.post(
        "/admin/edit-pool/accounts/import",
        headers=admin,
        json={"label": "edit-direct-02", "cookies": "bare_hatch_sess_002", "account_ref": "acc_direct02"},
    )
    assert imp.status_code == 200, imp.text
    assert imp.json()["account"]["lifecycle_state"] == "AVAILABLE"
    assert "sess" not in imp.text or "bare_hatch_sess_002" not in imp.text

    # 3. Verify inventory & /v2/edit availability see both accounts with zero leaked cookies
    inv = client.get("/admin/edit-pool/accounts", headers=admin)
    assert inv.status_code == 200
    inv_data = inv.json()
    assert inv_data["total"] == 2
    assert inv_data["available_ready"] == 2
    assert "sess_secret_001" not in inv.text
    assert "bare_hatch_sess_002" not in inv.text

    avail = client.get("/v2/edit/availability", headers=admin)
    assert avail.status_code == 200
    assert avail.json()["data"]["free"] == 2

    # 4. Grant acc_id to a customer -> cannot remove while ACTIVE
    grant = client.post(
        "/v2/edit/accounts/grant",
        headers=_mfa_headers(secret, secret, "accounts.grant", "grant_u1"),
        json={
            "contract_version": 2,
            "binding": None,
            "idempotency_key": "gr_unified_1",
            "payload": {
                "customer_ref": "cust_u1",
                "grant_ref": "gref_1",
                "actor_ref": "owner",
                "reason": "grant_u1",
                "requested_account_ref": acc_id,
                "expires_at": int(time.time() + 86400),
            },
        },
    )
    assert grant.status_code == 201, grant.text
    binding = grant.json()["binding"]
    acc_ver = grant.json()["data"]["version"]

    rm_busy = client.post(
        "/admin/edit-pool/remove-account",
        headers=admin,
        json={"account_ref": acc_id, "reenable_in_shared": True},
    )
    assert rm_busy.status_code == 409

    # 5. Revoke -> Dashboard reset-clean -> promote AVAILABLE -> old generation tombstoned (410)
    rev = client.post(
        f"/v2/edit/accounts/{acc_id}/revoke",
        headers=_mfa_headers(secret, secret, "accounts.revoke", "revoke_u1"),
        json={
            "contract_version": 2,
            "binding": binding,
            "idempotency_key": "rev_unified_1",
            "payload": {
                "expected_version": acc_ver,
                "revoke_ref": "rvref_1",
                "actor_ref": "owner",
                "reason": "revoke_u1",
            },
        },
    )
    assert rev.status_code == 202, rev.text

    rc = client.post(f"/admin/edit-pool/accounts/{acc_id}/reset-clean", headers=admin)
    assert rc.status_code == 200, rc.text
    assert rc.json()["account"]["lifecycle_state"] == "VERIFIED_CLEAN"

    pr = client.post(
        f"/admin/edit-pool/accounts/{acc_id}/cleanup",
        headers=admin,
        json={"target": "AVAILABLE"},
    )
    assert pr.status_code == 200, pr.text
    assert pr.json()["account"]["lifecycle_state"] == "AVAILABLE"

    old_status = client.get(
        f"/v2/edit/accounts/{acc_id}/status",
        headers={
            **admin,
            "X-Edit-Account": binding["account_ref"],
            "X-Edit-Lease": binding["lease_ref"],
            "X-Edit-Generation": str(binding["generation"]),
        },
    )
    assert old_status.status_code == 410
    assert old_status.json()["error"]["code"] == "GENERATION_REVOKED"

    # 6. Remove idle account from Kho Edit -> unreserved & re-enabled in Shared Pool
    rm_ok = client.post(
        "/admin/edit-pool/remove-account",
        headers=admin,
        json={"account_ref": acc_id, "reenable_in_shared": True},
    )
    assert rm_ok.status_code == 200, rm_ok.text
    assert rm_ok.json()["reenabled_in_shared"] is True
    assert not client.app.state.services.pool.reserved(acc_id)
    assert client.app.state.services.pool.get(acc_id).enabled is True

    # 7. Audit log records transitions with zero cookie leakage
    aud = client.get("/admin/edit-pool/audit-logs?limit=20", headers=admin)
    assert aud.status_code == 200
    actions = [row["action"] for row in aud.json()["data"]]
    assert "admin.transfer_from_shared" in actions
    assert "admin.remove_account" in actions
    assert "sess_secret_001" not in aud.text

    # 8. /v2/edit calls appear in /admin/requests (polls hidden by default) and /admin/edit-pool/jobs works
    reqs = client.get("/admin/requests", headers=admin, params={"hide_polls": "true"}).json()["data"]
    v2_paths = [r["path"] for r in reqs if r["path"].startswith("/v2/edit/")]
    assert "/v2/edit/accounts/grant" in v2_paths
    assert "/v2/edit/availability" not in v2_paths  # poll=1 hidden when hide_polls=true

    jobs_ep = client.get("/admin/edit-pool/jobs?limit=10", headers=admin)
    assert jobs_ep.status_code == 200
    assert isinstance(jobs_ep.json()["data"], list)
