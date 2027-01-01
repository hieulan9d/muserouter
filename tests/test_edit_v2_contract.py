"""Muse Edit Pro V3.1 (/v2/edit) contract & acceptance tests (R01-R21)."""

from __future__ import annotations

import concurrent.futures
import hashlib
import json
import os
import secrets
import subprocess
import time
from pathlib import Path
from typing import Any

import pytest

from muse2api.core.media_refs import _tool
from muse2api.edit_v2.auth import build_signed_assertion
from muse2api.edit_v2.executor import MuseCloudV2Executor
from muse2api.edit_v2.models import GRACE_SECONDS, canonical_digest


@pytest.fixture(autouse=True)
def _no_edit_settings_of_this_machine(monkeypatch: pytest.MonkeyPatch) -> None:
    """A machine that runs Muse Edit has its secrets and tokens in the environment; the tests sign with their own."""
    for name in [n for n in os.environ if n.upper().startswith("MUSE2API_EDIT")]:
        monkeypatch.delenv(name)


def _mfa_headers(admin_headers: dict[str, str], secret: str, action: str, reason: str, now: float | None = None) -> dict[str, str]:
    t = int(time.time() if now is None else now)
    token = build_signed_assertion(
        {
            "audience": "muserouter.edit.v2",
            "action": action,
            "nonce": f"n_{secrets.token_hex(8)}",
            "reason_hash": "sha256:" + hashlib.sha256(reason.encode("utf-8")).hexdigest(),
            "iat": t,
            "exp": t + 120,
        },
        secret,
    )
    return {**admin_headers, "X-Owner-MFA-Assertion": token}


def _scope_headers(auth_headers: dict[str, str], binding: dict[str, Any]) -> dict[str, str]:
    return {
        **auth_headers,
        "X-Edit-Account": str(binding["account_ref"]),
        "X-Edit-Lease": str(binding["lease_ref"]),
        "X-Edit-Generation": str(binding["generation"]),
        "X-Request-Id": f"req_{secrets.token_hex(4)}",
    }


def _payos_sig(secret: str, order_ref: str, receipt_ref: str) -> str:
    return build_signed_assertion({"order_ref": order_ref, "receipt_ref": receipt_ref, "paid": True}, secret)


def _seed(client, admin, count: int = 10) -> None:
    secret = client.app.state.services.settings.effective_admin_key
    hdrs = _mfa_headers(admin, secret, "sandbox.reset", "test_seed")
    r = client.post(
        "/v2/edit/sandbox/reset",
        headers=hdrs,
        json={"contract_version": 2, "binding": None, "idempotency_key": f"seed_{secrets.token_hex(4)}", "payload": {"account_count": count, "reason": "test_seed"}},
    )
    assert r.status_code == 200, r.text
    assert r.json()["data"]["count"] == count


def _grant(client, admin, customer_ref: str, *, requested_account_ref: str | None = None, expected_version: int | None = None, expires_in: int = 86400 * 10, key: str | None = None) -> tuple[int, dict[str, Any]]:
    secret = client.app.state.services.settings.effective_admin_key
    now = client.app.state.services.edit_v2.clock()
    reason = f"grant_{customer_ref}"
    hdrs = _mfa_headers(admin, secret, "accounts.grant", reason, now=now)
    payload: dict[str, Any] = {
        "customer_ref": customer_ref,
        "grant_ref": f"gr_{secrets.token_hex(4)}",
        "actor_ref": "qa_owner",
        "reason": reason,
        "expires_at": int(now + expires_in),
    }
    if requested_account_ref is not None:
        payload["requested_account_ref"] = requested_account_ref
    if expected_version is not None:
        payload["expected_account_version"] = expected_version
    r = client.post(
        "/v2/edit/accounts/grant",
        headers=hdrs,
        json={"contract_version": 2, "binding": None, "idempotency_key": key or f"k_{secrets.token_hex(6)}", "payload": payload},
    )
    return r.status_code, r.json()


def _make_sample_media(tmp_path: Path) -> dict[str, Path]:
    ffmpeg = _tool("ffmpeg")
    v1 = tmp_path / "clip1.mp4"
    v2 = tmp_path / "clip2.mp4"
    img = tmp_path / "logo.png"
    aud = tmp_path / "bgm.mp3"
    srt = tmp_path / "sub.srt"

    subprocess.run([ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=blue:s=320x480:d=2", "-f", "lavfi", "-i", "sine=frequency=440:duration=2", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(v1)], check=True)
    subprocess.run([ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=red:s=320x480:d=2", "-f", "lavfi", "-i", "sine=frequency=660:duration=2", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(v2)], check=True)
    subprocess.run([ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=yellow:s=120x120:d=1", "-frames:v", "1", str(img)], check=True)
    subprocess.run([ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "sine=frequency=330:duration=3", "-c:a", "libmp3lame", str(aud)], check=True)
    srt.write_text("1\n00:00:00,000 --> 00:00:01,500\nXin chao Muse Edit V3.1\n", encoding="utf-8")
    return {"v1": v1, "v2": v2, "img": img, "aud": aud, "srt": srt}


def _upload(client, admin, binding: dict[str, Any], project_id: str, path: Path, kind: str, asset_ref: str, mime: str) -> str:
    raw = path.read_bytes()
    sha = hashlib.sha256(raw).hexdigest()
    meta = {
        "contract_version": 2,
        "binding": binding,
        "idempotency_key": f"up_{secrets.token_hex(6)}",
        "payload": {
            "asset_ref": asset_ref,
            "kind": kind,
            "filename": path.name,
            "mime_type": mime,
            "bytes": len(raw),
            "sha256": sha,
        },
    }
    r = client.post(
        f"/v2/edit/projects/{project_id}/assets",
        headers=admin,
        data={"metadata": json.dumps(meta)},
        files={"file": (path.name, raw, mime)},
    )
    assert r.status_code == 201, r.text
    return r.json()["data"]["asset_id"]


def test_r01_inventory_availability_capabilities_and_openapi(client, admin):
    _seed(client, admin, 10)
    cap = client.get("/v2/edit/capabilities", headers=admin)
    assert cap.status_code == 200
    cbody = cap.json()
    assert cbody["contract_version"] == 2
    assert cbody["state"] == "ready"
    assert cbody["data"]["schema_revision"] in ("V3.1", "V3.2")
    assert cbody["data"]["executor_mode"] == "sandbox"
    assert cbody["data"]["simulated"] is True
    assert cbody["data"]["limits"]["storage_limit_bytes"] == 2_000_000_000

    oa = client.get("/v2/edit/openapi.json", headers=admin)
    assert oa.status_code == 200
    assert "/v2/edit/capabilities" in oa.json()["paths"]
    assert "/v2/edit/jobs" in oa.json()["paths"]

    # Cursor pagination across 10 accounts
    p1 = client.get("/v2/edit/accounts?limit=4&state=FREE", headers=admin).json()
    assert len(p1["data"]["items"]) == 4
    assert p1["data"]["next_cursor"] == "qa_account_04"
    p2 = client.get(f"/v2/edit/accounts?limit=10&state=FREE&cursor={p1['data']['next_cursor']}", headers=admin).json()
    assert len(p2["data"]["items"]) == 6
    assert p2["data"]["next_cursor"] is None
    for item in p1["data"]["items"]:
        assert "cookies" not in item and "email" not in item

    av = client.get("/v2/edit/availability", headers=admin).json()
    assert av["data"]["free"] == 10 and av["data"]["active"] == 0 and av["data"]["health"] == "OK"


def test_r02_r03_concurrency_race_and_mfa_guard(client, admin):
    _seed(client, admin, 1)
    # R03: Missing MFA denied
    no_mfa = client.post(
        "/v2/edit/accounts/grant",
        headers=admin,
        json={"contract_version": 2, "binding": None, "idempotency_key": "k_nomfa", "payload": {"customer_ref": "c1", "grant_ref": "g1", "actor_ref": "owner", "reason": "x", "expires_at": int(time.time() + 3600)}},
    )
    assert no_mfa.status_code == 403
    assert no_mfa.json()["error"]["code"] == "OWNER_MFA_REQUIRED"

    # R02: 20 customers compete for 1 last FREE account -> exactly 1 succeeds
    def attempt(i: int) -> int:
        code, _ = _grant(client, admin, f"cust_race_{i:02d}")
        return code

    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
        codes = list(pool.map(attempt, range(20)))
    assert codes.count(201) == 1
    assert all(c in (409, 503) for c in codes if c != 201)


def test_r04_reserve_signed_payos_bind_idempotent_and_late_review(client, admin):
    _seed(client, admin, 2)
    edit = client.app.state.services.edit_v2
    t0 = 1_800_000_000.0
    edit.clock = lambda: t0
    secret = client.app.state.services.settings.effective_admin_key

    res = client.post(
        "/v2/edit/accounts/reserve",
        headers=admin,
        json={"contract_version": 2, "binding": None, "idempotency_key": "res_1", "payload": {"customer_ref": "cust_paid", "order_ref": "ord_1", "hold_until": int(t0 + 600)}},
    )
    assert res.status_code == 201
    binding = res.json()["binding"]
    ver = res.json()["data"]["version"]

    bind_body = {
        "contract_version": 2,
        "binding": binding,
        "idempotency_key": "bind_1",
        "payload": {
            "order_ref": "ord_1",
            "receipt_ref": "rcpt_1",
            "expires_at": int(t0 + 30 * 86400),
            "expected_version": ver,
            "payos_receipt_signature": _payos_sig(secret, "ord_1", "rcpt_1"),
        },
    }
    # 20 webhook repeats with same idempotency key -> exact same ACTIVE receipt
    for _ in range(20):
        b = client.post("/v2/edit/accounts/bind", headers=admin, json=bind_body)
        assert b.status_code == 200
        assert b.json()["state"] == "ACTIVE"
        assert b.json()["binding"] == binding

    # Late receipt after hold expiry -> 409 REVIEW_REQUIRED
    res2 = client.post(
        "/v2/edit/accounts/reserve",
        headers=admin,
        json={"contract_version": 2, "binding": None, "idempotency_key": "res_late", "payload": {"customer_ref": "cust_late", "order_ref": "ord_late", "hold_until": int(t0 + 60)}},
    )
    assert res2.status_code == 201
    b2 = res2.json()["binding"]
    v2 = res2.json()["data"]["version"]
    edit.clock = lambda: t0 + 120
    late = client.post(
        "/v2/edit/accounts/bind",
        headers=admin,
        json={
            "contract_version": 2,
            "binding": b2,
            "idempotency_key": "bind_late",
            "payload": {
                "order_ref": "ord_late",
                "receipt_ref": "rcpt_late",
                "expires_at": int(t0 + 30 * 86400),
                "expected_version": v2,
                "payos_receipt_signature": _payos_sig(secret, "ord_late", "rcpt_late"),
            },
        },
    )
    assert late.status_code == 409
    assert late.json()["error"]["code"] == "REVIEW_REQUIRED"


def test_r05_r06_r07_r08_r09_lifecycle_cleanup_proof_and_reuse_tombstone(client, admin):
    _seed(client, admin, 1)
    edit = client.app.state.services.edit_v2
    t = [1_800_000_000.0]
    edit.clock = lambda: t[0]
    secret = client.app.state.services.settings.effective_admin_key

    # Grant to customer A
    code, g = _grant(client, admin, "cust_A", requested_account_ref="qa_account_01", expected_version=1, expires_in=10 * 86400)
    assert code == 201
    binding_a = g["binding"]
    ver = g["data"]["version"]

    # R05: 3-day notice
    t[0] += 8 * 86400
    st = client.get(f"/v2/edit/accounts/{binding_a['account_ref']}/status", headers=_scope_headers(admin, binding_a)).json()
    assert st["state"] == "ACTIVE" and st["data"]["expiry_notice_3d"] is True

    # Expiry -> EXPIRED_GRACE, blocks new projects/jobs, allows renew in grace keeping same binding
    t[0] += 3 * 86400
    st_exp = client.get(f"/v2/edit/accounts/{binding_a['account_ref']}/status", headers=_scope_headers(admin, binding_a)).json()
    assert st_exp["state"] == "EXPIRED_GRACE"
    ver = st_exp["data"]["version"]
    blocked_proj = client.post("/v2/edit/projects", headers=admin, json={"contract_version": 2, "binding": binding_a, "idempotency_key": "p_exp", "payload": {"project_ref": "p1", "title": "T"}})
    assert blocked_proj.status_code == 410

    renew_hdrs = _mfa_headers(admin, secret, "accounts.renew", "grace_renew", now=t[0])
    rn = client.post(
        f"/v2/edit/accounts/{binding_a['account_ref']}/renew",
        headers=renew_hdrs,
        json={"contract_version": 2, "binding": binding_a, "idempotency_key": "rn_1", "payload": {"renew_ref": "rn1", "expected_version": ver, "expires_at": int(t[0] + 15 * 86400), "reason": "grace_renew"}},
    )
    assert rn.status_code == 200 and rn.json()["state"] == "ACTIVE" and rn.json()["binding"] == binding_a
    ver = rn.json()["data"]["version"]

    # R06: Suspend & Restore
    sus = client.post(
        f"/v2/edit/accounts/{binding_a['account_ref']}/suspend",
        headers=_mfa_headers(admin, secret, "accounts.suspend", "maint", now=t[0]),
        json={"contract_version": 2, "binding": binding_a, "idempotency_key": "sus_1", "payload": {"expected_version": ver, "reason": "maint", "suspend_ref": "s1"}},
    )
    assert sus.status_code == 200 and sus.json()["state"] == "SUSPENDED"
    ver = sus.json()["data"]["version"]

    rst = client.post(
        f"/v2/edit/accounts/{binding_a['account_ref']}/restore",
        headers=_mfa_headers(admin, secret, "accounts.restore", "done", now=t[0]),
        json={"contract_version": 2, "binding": binding_a, "idempotency_key": "rst_1", "payload": {"expected_version": ver, "reason": "done", "restore_ref": "r1"}},
    )
    assert rst.status_code == 200 and rst.json()["state"] == "ACTIVE"
    ver = rst.json()["data"]["version"]

    # R07: Revoke -> CLEANUP_PENDING (never FREE directly)
    rev = client.post(
        f"/v2/edit/accounts/{binding_a['account_ref']}/revoke",
        headers=_mfa_headers(admin, secret, "accounts.revoke", "offboard", now=t[0]),
        json={"contract_version": 2, "binding": binding_a, "idempotency_key": "rev_1", "payload": {"expected_version": ver, "reason": "offboard", "revoke_ref": "rv1"}},
    )
    assert rev.status_code == 202 and rev.json()["state"] == "CLEANUP_PENDING"
    ver = rev.json()["data"]["version"]

    # R08: Cleanup failure -> QUARANTINE
    edit.executor.force_cleanup_fail = True
    c_fail = client.post(
        f"/v2/edit/accounts/{binding_a['account_ref']}/cleanup",
        headers=_mfa_headers(admin, secret, "accounts.cleanup.request", "clean_fail", now=t[0]),
        json={"contract_version": 2, "binding": binding_a, "idempotency_key": "cln_fail", "payload": {"expected_version": ver, "cleanup_ref": "c_fail", "policy": "dedicated_reset_v1", "reason": "clean_fail"}},
    )
    assert c_fail.status_code == 202
    cid_fail = c_fail.json()["data"]["cleanup_id"]
    st_q = client.get(f"/v2/edit/accounts/{binding_a['account_ref']}/cleanup/{cid_fail}", headers=_scope_headers(admin, binding_a)).json()
    assert st_q["state"] == "QUARANTINE"
    ver = st_q["data"]["version"]

    # Retry cleanup with success -> VERIFIED_CLEAN -> reject forged digest -> finalize -> FREE
    edit.executor.force_cleanup_fail = False
    c_ok = client.post(
        f"/v2/edit/accounts/{binding_a['account_ref']}/cleanup",
        headers=_mfa_headers(admin, secret, "accounts.cleanup.request", "clean_ok", now=t[0]),
        json={"contract_version": 2, "binding": binding_a, "idempotency_key": "cln_ok", "payload": {"expected_version": ver, "cleanup_ref": "c_ok", "policy": "dedicated_reset_v1", "reason": "clean_ok"}},
    )
    assert c_ok.status_code == 202
    cid = c_ok.json()["data"]["cleanup_id"]
    st_c = client.get(f"/v2/edit/accounts/{binding_a['account_ref']}/cleanup/{cid}", headers=_scope_headers(admin, binding_a)).json()
    assert st_c["state"] == "VERIFIED_CLEAN"
    proof_digest = st_c["data"]["proof"]["evidence_digest"]
    ver = st_c["data"]["version"]

    forged = client.post(
        f"/v2/edit/accounts/{binding_a['account_ref']}/cleanup/{cid}/finalize",
        headers=_mfa_headers(admin, secret, "accounts.cleanup.finalize", cid, now=t[0]),
        json={"contract_version": 2, "binding": binding_a, "idempotency_key": "fin_bad", "payload": {"expected_version": ver, "proof_digest": "sha256:" + "0" * 64}},
    )
    assert forged.status_code == 409

    fin = client.post(
        f"/v2/edit/accounts/{binding_a['account_ref']}/cleanup/{cid}/finalize",
        headers=_mfa_headers(admin, secret, "accounts.cleanup.finalize", cid, now=t[0]),
        json={"contract_version": 2, "binding": binding_a, "idempotency_key": "fin_ok", "payload": {"expected_version": ver, "proof_digest": proof_digest}},
    )
    assert fin.status_code == 200 and fin.json()["state"] == "FREE"
    assert fin.json()["data"]["binding_revoked"] is True

    # R09 & R19: Reuse for customer B -> generation increments; old generation A rejected with 410 GENERATION_REVOKED
    code_b, gb = _grant(client, admin, "cust_B")
    assert code_b == 201
    assert gb["binding"]["generation"] == binding_a["generation"] + 1
    old_status = client.get(f"/v2/edit/accounts/{binding_a['account_ref']}/status", headers=_scope_headers(admin, binding_a))
    assert old_status.status_code == 410
    assert old_status.json()["error"]["code"] == "GENERATION_REVOKED"


def test_r10_r11_skills_sync_readback_delete_and_drift(client, admin):
    _seed(client, admin, 1)
    _, g = _grant(client, admin, "cust_skill")
    b = g["binding"]

    manifest1 = {
        "common": [{"ref": "qa_common", "version": 2, "digest": "sha256:" + "a" * 64}],
        "industry": [{"ref": "qa_ind", "version": 3, "digest": "sha256:" + "b" * 64}],
        "personal": [{"ref": "qa_pref", "version": 4, "digest": "sha256:" + "c" * 64}],
    }
    r1 = client.put(
        f"/v2/edit/accounts/{b['account_ref']}/skills",
        headers=admin,
        json={
            "contract_version": 2,
            "binding": b,
            "idempotency_key": "sk_1",
            "payload": {
                "skill_revision": "rev_1",
                "preferences_revision": "pref_1",
                "manifest_digest": canonical_digest(manifest1),
                "manifest": manifest1,
                "approved_context": {"style": "clean"},
            },
        },
    )
    assert r1.status_code == 200 and r1.json()["state"] == "APPLIED"

    rb = client.get(f"/v2/edit/accounts/{b['account_ref']}/skills", headers=_scope_headers(admin, b)).json()
    assert rb["state"] == "APPLIED"
    assert len(rb["data"]["active_entries"]) == 3

    # R11: Remove personal skill via atomic replacement; verify absent
    manifest2 = {
        "common": manifest1["common"],
        "industry": manifest1["industry"],
        "personal": [],
    }
    # Wrong expected_remote_revision -> 409 SKILL_DRIFT
    bad_cas = client.put(
        f"/v2/edit/accounts/{b['account_ref']}/skills",
        headers=admin,
        json={
            "contract_version": 2,
            "binding": b,
            "idempotency_key": "sk_bad_cas",
            "payload": {
                "skill_revision": "rev_2",
                "preferences_revision": "pref_2",
                "expected_remote_revision": "rev_wrong",
                "manifest_digest": canonical_digest(manifest2),
                "manifest": manifest2,
                "approved_context": {"style": "clean"},
            },
        },
    )
    assert bad_cas.status_code == 409 and bad_cas.json()["error"]["code"] == "SKILL_DRIFT"

    r2 = client.put(
        f"/v2/edit/accounts/{b['account_ref']}/skills",
        headers=admin,
        json={
            "contract_version": 2,
            "binding": b,
            "idempotency_key": "sk_2",
            "payload": {
                "skill_revision": "rev_2",
                "preferences_revision": "pref_2",
                "expected_remote_revision": "rev_1",
                "manifest_digest": canonical_digest(manifest2),
                "manifest": manifest2,
                "approved_context": {"style": "clean"},
            },
        },
    )
    assert r2.status_code == 200
    rb2 = client.get(f"/v2/edit/accounts/{b['account_ref']}/skills", headers=_scope_headers(admin, b)).json()
    assert all(e["ref"] != "qa_pref" for e in rb2["data"]["active_entries"])


def test_r12_r13_r14_r16_r17_multilayer_render_range_lookup_and_muse_cloud_honesty(client, admin, tmp_path):
    _seed(client, admin, 2)
    _, ga = _grant(client, admin, "cust_render_a", key="grant_a_key")
    _, gb = _grant(client, admin, "cust_render_b", key="grant_b_key")
    ba, bb = ga["binding"], gb["binding"]

    # R17: Lost ACK lookup returns exact original receipt
    lk = client.post(
        "/v2/edit/lookup",
        headers=admin,
        json={
            "contract_version": 2,
            "binding": None,
            "idempotency_key": "lk_1",
            "payload": {"operation": "accounts.grant", "original_idempotency_key": "grant_a_key", "customer_ref": "cust_render_a"},
        },
    )
    assert lk.status_code == 200
    assert lk.json()["idempotency_key"] == "grant_a_key"
    assert lk.json()["binding"] == ba

    # Missing receipt -> 404 NOT_FOUND_UNPROVEN
    lk_miss = client.post(
        "/v2/edit/lookup",
        headers=admin,
        json={"contract_version": 2, "binding": None, "idempotency_key": "lk_2", "payload": {"operation": "accounts.grant", "original_idempotency_key": "never_existed"}},
    )
    assert lk_miss.status_code == 404 and lk_miss.json()["error"]["code"] == "NOT_FOUND_UNPROVEN"

    # Create project & upload 5-lane sample assets
    pr = client.post("/v2/edit/projects", headers=admin, json={"contract_version": 2, "binding": ba, "idempotency_key": "pr_1", "payload": {"project_ref": "p_multi", "title": "Multi"}})
    assert pr.status_code == 201
    pid = pr.json()["data"]["project_id"]

    media = _make_sample_media(tmp_path)
    av1 = _upload(client, admin, ba, pid, media["v1"], "video", "v1", "video/mp4")
    av2 = _upload(client, admin, ba, pid, media["v2"], "video", "v2", "video/mp4")
    aimg = _upload(client, admin, ba, pid, media["img"], "image", "logo", "image/png")
    aaud = _upload(client, admin, ba, pid, media["aud"], "audio", "bgm", "audio/mpeg")
    asrt = _upload(client, admin, ba, pid, media["srt"], "subtitle", "sub", "application/x-subrip")

    # R13: Reject unsupported feature / arbitrary URL / AI prompt with 422 before admission
    bad_job = client.post(
        "/v2/edit/jobs",
        headers=admin,
        json={
            "contract_version": 2,
            "binding": ba,
            "idempotency_key": "job_bad",
            "payload": {
                "project_id": pid,
                "base_revision": 1,
                "timeline": {
                    "schema_version": 3,
                    "ratio": "9:16",
                    "tracks": {"V1": [{"id": "c1", "asset_id": "https://evil.example/a.mp4", "in_ms": 0, "out_ms": 1000}]},
                    "fit": "contain",
                },
                "output": {"mode": "export", "height_class": 1080, "aspect_ratio": "9:16", "format": "mp4", "video_codec": "h264", "audio_codec": "aac"},
            },
        },
    )
    assert bad_job.status_code == 422

    # R12: Real 5-lane multilayer render (V1 + fade transition, V2 logo overlay, T1 text + SRT, A1 audio)
    timeline = {
        "schema_version": 3,
        "ratio": "9:16",
        "tracks": {
            "V1": [
                {"id": "c1", "asset_id": av1, "in_ms": 0, "out_ms": 2000},
                {"id": "c2", "asset_id": av2, "in_ms": 0, "out_ms": 2000},
            ],
            "V2": [{"id": "i1", "asset_id": aimg, "start_ms": 200, "in_ms": 0, "out_ms": 1500, "x": 0.5, "y": 0.2, "scale": 0.25, "opacity": 0.8}],
            "T1": [
                {"id": "t1", "text": "Anh thu nghiem", "start_ms": 0, "in_ms": 0, "out_ms": 1500, "font": "Arial", "color": "#FFFFFF", "outline": 1},
                {"id": "s1", "asset_id": asrt},
            ],
            "A1": [{"id": "a1", "asset_id": aaud, "start_ms": 0, "in_ms": 0, "out_ms": 3000, "volume": 0.6, "fade_in_ms": 200, "fade_out_ms": 200}],
            "A2": [],
        },
        "transitions": {"c2": {"left_id": "c1", "type": "fade", "duration_ms": 500}},
        "fit": "contain",
        "duration_ms": 3500,
    }
    sub = client.post(
        "/v2/edit/jobs",
        headers=admin,
        json={
            "contract_version": 2,
            "binding": ba,
            "idempotency_key": "job_real_1",
            "payload": {
                "project_id": pid,
                "base_revision": 1,
                "timeline": timeline,
                "output": {"mode": "preview", "height_class": 480, "aspect_ratio": "9:16", "format": "mp4", "video_codec": "h264", "audio_codec": "aac"},
            },
        },
    )
    assert sub.status_code == 202, sub.text
    job_id = sub.json()["data"]["job_id"]

    # R14: Poll progress until succeeded with monotonic sequence
    last_seq = 0
    final_job: dict[str, Any] = {}
    for _ in range(80):
        pg = client.get(f"/v2/edit/jobs/{job_id}", headers=_scope_headers(admin, ba)).json()
        seq = pg["data"]["sequence"]
        assert seq >= last_seq
        last_seq = seq
        if pg["state"] in ("succeeded", "failed", "cancelled"):
            final_job = pg
            break
        time.sleep(0.2)
    assert final_job["state"] == "succeeded", final_job
    res_meta = final_job["data"]["result"]
    assert res_meta["width"] == 480 and res_meta["height"] == 854
    assert 3000 <= res_meta["duration_ms"] <= 4000
    assert res_meta["video_codec"] == "h264" and res_meta["audio_codec"] == "aac"

    # R16: Full + Range download verified against SHA-256; cross-account B denied
    aid = res_meta["asset_id"]
    dl = client.get(f"/v2/edit/jobs/{job_id}/result?asset_id={aid}", headers=_scope_headers(admin, ba))
    assert dl.status_code == 200
    assert hashlib.sha256(dl.content).hexdigest() == res_meta["sha256"]
    assert dl.headers["cache-control"] == "private, no-store"
    assert dl.headers["x-content-type-options"] == "nosniff"

    rng = client.get(f"/v2/edit/jobs/{job_id}/result?asset_id={aid}", headers={**_scope_headers(admin, ba), "Range": "bytes=0-1023"})
    assert rng.status_code == 206 and len(rng.content) == 1024

    cross = client.get(f"/v2/edit/jobs/{job_id}/result?asset_id={aid}", headers=_scope_headers(admin, bb))
    assert cross.status_code == 404

    # R20: Honest MuseCloudV2Executor disables unsupported ops -> 422 UNSUPPORTED_FEATURE, zero local fallback
    edit = client.app.state.services.edit_v2
    orig_exec = edit.executor
    try:
        edit.executor = MuseCloudV2Executor(environment="staging", multilayer_enabled=False, skills_enabled=False, cleanup_enabled=False)
        cap_m = client.get("/v2/edit/capabilities", headers=admin).json()
        assert cap_m["data"]["executor_mode"] == "muse"
        assert cap_m["data"]["simulated"] is False
        assert cap_m["data"]["operations"]["render.multilayer"] is False
        assert cap_m["data"]["operations"]["jobs.cancel"] is False
        rej = client.post(
            "/v2/edit/jobs",
            headers=admin,
            json={"contract_version": 2, "binding": ba, "idempotency_key": "job_muse_off", "payload": {"project_id": pid, "base_revision": 1, "timeline": timeline, "output": {"mode": "preview", "height_class": 480, "aspect_ratio": "9:16", "format": "mp4", "video_codec": "h264", "audio_codec": "aac"}}},
        )
        assert rej.status_code == 422 and rej.json()["error"]["code"] == "UNSUPPORTED_FEATURE"
    finally:
        edit.executor = orig_exec


def test_r15_r21_cancel_running_job_and_creative_v1_untouched(client, admin, auth, tmp_path):
    _seed(client, admin, 1)
    _, g = _grant(client, admin, "cust_cancel")
    b = g["binding"]
    pr = client.post("/v2/edit/projects", headers=admin, json={"contract_version": 2, "binding": b, "idempotency_key": "pr_c", "payload": {"project_ref": "pc", "title": "C"}})
    pid = pr.json()["data"]["project_id"]
    media = _make_sample_media(tmp_path)
    av1 = _upload(client, admin, b, pid, media["v1"], "video", "v1", "video/mp4")

    edit = client.app.state.services.edit_v2
    edit.executor.delay_render_s = 3.0
    try:
        sub = client.post(
            "/v2/edit/jobs",
            headers=admin,
            json={
                "contract_version": 2,
                "binding": b,
                "idempotency_key": "job_c1",
                "payload": {
                    "project_id": pid,
                    "base_revision": 1,
                    "timeline": {"schema_version": 3, "ratio": "9:16", "tracks": {"V1": [{"id": "c1", "asset_id": av1, "in_ms": 0, "out_ms": 1000}]}, "fit": "contain"},
                    "output": {"mode": "preview", "height_class": 480, "aspect_ratio": "9:16", "format": "mp4", "video_codec": "h264", "audio_codec": "aac"},
                },
            },
        )
        assert sub.status_code == 202
        jid = sub.json()["data"]["job_id"]
        time.sleep(0.3)
        cn = client.post(
            f"/v2/edit/jobs/{jid}/cancel",
            headers=admin,
            json={"contract_version": 2, "binding": b, "idempotency_key": "cn_1", "payload": {"project_id": pid, "cancel_ref": "cr1", "reason": "user_request"}},
        )
        assert cn.status_code == 202 and cn.json()["state"] == "cancel_requested"
        for _ in range(30):
            pg = client.get(f"/v2/edit/jobs/{jid}", headers=_scope_headers(admin, b)).json()
            if pg["state"] == "cancelled":
                break
            time.sleep(0.1)
        assert pg["state"] == "cancelled"
    finally:
        edit.executor.delay_render_s = 0.0

    # R21: Existing Creative V1 API untouched and Edit accounts are NOT in Creative Shared Pool
    assert len(client.app.state.services.pool.all()) == 0
    models_resp = client.get("/v1/models", headers=auth)
    assert models_resp.status_code == 200
