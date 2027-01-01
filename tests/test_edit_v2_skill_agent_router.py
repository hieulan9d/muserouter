"""Muse Edit Pro V3.2 (Skill-Agent Sandbox) 9-scenario acceptance test suite."""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import os
import secrets
import subprocess
import time
import zipfile
from pathlib import Path
from typing import Any

import pytest

from muse2api.core.media_refs import _tool
from muse2api.edit_v2.auth import build_signed_assertion
from muse2api.accounts.proxy_store import ProxyStore
from muse2api.drivers.base import SessionInfo
from muse2api.edit_v2 import account_session
from muse2api.edit_v2.browser_pool import (
    DOM_CLICK_DENY_AND_STOP_JS,
    DOM_WATCHER_SCAN_JS,
    EditSandboxBrowserPool,
    inspect_dom_snapshot_for_guardrail,
)
from muse2api.edit_v2.executor import MuseCloudV2Executor, SandboxDeterministicExecutor
from muse2api.edit_v2.models import EditV2Error, canonical_digest, validate_skill_pack_zip
from muse2api.errors import UpstreamAuthError


@pytest.fixture(autouse=True)
def _no_edit_settings_of_this_machine(monkeypatch: pytest.MonkeyPatch) -> None:
    """A machine that runs Muse Edit has its secrets and tokens in the environment; the tests sign with their own."""
    for name in [n for n in os.environ if n.upper().startswith("MUSE2API_EDIT")]:
        monkeypatch.delenv(name)


class _FakeCDPBackend:
    """In-memory deterministic CDP backend for testing real EditSandboxBrowserPool mechanics."""

    def __init__(self, *, healthy: bool = True) -> None:
        self.healthy = healthy
        self.created: list[str] = []
        self.disposed: list[str] = []
        self.live: set[str] = set()
        self.max_concurrent: int = 0
        self._seq = 0

    async def health_check(self) -> bool:
        return self.healthy

    async def create_context(self, key: tuple[str, str, int], cookies: dict[str, str], proxy_url: str | None) -> tuple[str, str, Any]:
        self._seq += 1
        cid = f"ctx_{self._seq}"
        tid = f"tgt_{self._seq}"
        self.created.append(cid)
        self.live.add(cid)
        self.max_concurrent = max(self.max_concurrent, len(self.live))
        return cid, tid, None

    async def dispose_context(self, context_id: str, target_id: str, session: Any) -> None:
        self.live.discard(context_id)
        self.disposed.append(context_id)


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


def _scope(auth_headers: dict[str, str], binding: dict[str, Any]) -> dict[str, str]:
    return {
        **auth_headers,
        "X-Edit-Account": str(binding["account_ref"]),
        "X-Edit-Lease": str(binding["lease_ref"]),
        "X-Edit-Generation": str(binding["generation"]),
        "X-Request-Id": f"req_{secrets.token_hex(4)}",
    }


def _seed_and_grant(client, admin, customer_ref: str = "cust_v32", count: int = 2) -> tuple[dict[str, Any], int]:
    secret = client.app.state.services.settings.effective_admin_key
    r_seed = client.post(
        "/v2/edit/sandbox/reset",
        headers=_mfa_headers(admin, secret, "sandbox.reset", "v32_seed"),
        json={"contract_version": 2, "binding": None, "idempotency_key": f"seed_{secrets.token_hex(4)}", "payload": {"account_count": count, "reason": "v32_seed"}},
    )
    assert r_seed.status_code == 200
    r_g = client.post(
        "/v2/edit/accounts/grant",
        headers=_mfa_headers(admin, secret, "accounts.grant", "v32_grant"),
        json={
            "contract_version": 2,
            "binding": None,
            "idempotency_key": f"gr_{secrets.token_hex(5)}",
            "payload": {"customer_ref": customer_ref, "grant_ref": f"g_{secrets.token_hex(4)}", "actor_ref": "qa_owner", "reason": "v32_grant", "expires_at": int(time.time() + 86400 * 7)},
        },
    )
    assert r_g.status_code == 201
    return r_g.json()["binding"], r_g.json()["data"]["version"]


def _make_zip(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buf.getvalue()


def _upload_bytes(client, admin, binding: dict[str, Any], project_id: str, *, kind: str, filename: str, mime: str, data: bytes, asset_ref: str) -> tuple[int, dict[str, Any]]:
    sha = hashlib.sha256(data).hexdigest()
    meta = {
        "contract_version": 2,
        "binding": binding,
        "idempotency_key": f"up_{secrets.token_hex(6)}",
        "payload": {"asset_ref": asset_ref, "kind": kind, "filename": filename, "mime_type": mime, "bytes": len(data), "sha256": sha},
    }
    r = client.post(
        f"/v2/edit/projects/{project_id}/assets",
        headers=admin,
        data={"metadata": json.dumps(meta)},
        files={"file": (filename, data, mime)},
    )
    return r.status_code, r.json()


# 1. Honest Capability Gate
def test_v32_01_honest_capability_gate_cdp_health(client, admin):
    edit = client.app.state.services.edit_v2
    orig = edit.executor
    backend = _FakeCDPBackend(healthy=False)
    pool = EditSandboxBrowserPool(backend=backend)
    try:
        edit.executor = MuseCloudV2Executor(environment="production", skill_agent_enabled=True, browser_pool=pool)
        r_down = client.get("/v2/edit/capabilities", headers=admin)
        assert r_down.status_code == 200
        assert r_down.json()["data"]["operations"]["agent.skill_edit"] is False
        assert r_down.json()["data"]["simulated"] is False

        backend.healthy = True
        r_up = client.get("/v2/edit/capabilities", headers=admin)
        assert r_up.status_code == 200
        assert r_up.json()["data"]["operations"]["agent.skill_edit"] is True
        assert 3 in r_up.json()["data"]["timeline_schemas"]
        assert r_up.json()["data"]["limits"]["max_skill_pack_bytes"] == 26_214_400
    finally:
        edit.executor = orig


# 2. Skill Sync (skill_markdown + bundle_digest), Readback, CAS Drift, & Cleanup Wipe
def test_v32_02_skill_sync_readback_and_cleanup_wipe(client, admin):
    b, ver = _seed_and_grant(client, admin, "cust_skill_v32")
    secret = client.app.state.services.settings.effective_admin_key
    manifest = {"common": [], "industry": [], "personal": [{"ref": "pref_1", "version": 1, "digest": "sha256:" + "a" * 64}]}
    bundle_hex = "b" * 64

    r_put = client.put(
        f"/v2/edit/accounts/{b['account_ref']}/skills",
        headers=admin,
        json={
            "contract_version": 2,
            "binding": b,
            "idempotency_key": "sk_v32_1",
            "payload": {
                "skill_revision": "ps_v1",
                "preferences_revision": "pref_v1",
                "manifest_digest": canonical_digest(manifest),
                "manifest": manifest,
                "approved_context": {"content_kind": "review", "volume": 95},
                "skill_markdown": "# MUSE EDIT V3.2\nGiữ nhịp cắt nhanh, phụ đề Y=78%.",
                "bundle_digest": f"sha256:{bundle_hex}",
            },
        },
    )
    assert r_put.status_code == 200, r_put.text
    assert r_put.json()["data"]["bundle_digest"] == bundle_hex
    assert r_put.json()["data"]["digest"] == f"sha256:{bundle_hex}"

    r_get = client.get(f"/v2/edit/accounts/{b['account_ref']}/skills", headers=_scope(admin, b))
    assert r_get.status_code == 200
    gd = r_get.json()["data"]
    assert gd["state"] == "APPLIED"
    assert gd["manifest_digest"] == canonical_digest(manifest)
    assert gd["bundle_digest"] == bundle_hex
    assert gd["has_skill_markdown"] is True
    assert gd["config"]["volume"] == 95

    # CAS mismatch -> 409 SKILL_DRIFT
    r_drift = client.put(
        f"/v2/edit/accounts/{b['account_ref']}/skills",
        headers=admin,
        json={
            "contract_version": 2,
            "binding": b,
            "idempotency_key": "sk_v32_drift",
            "payload": {
                "skill_revision": "ps_v2",
                "preferences_revision": "pref_v2",
                "expected_remote_revision": "ps_wrong",
                "manifest_digest": canonical_digest(manifest),
                "manifest": manifest,
                "approved_context": {},
            },
        },
    )
    assert r_drift.status_code == 409 and r_drift.json()["error"]["code"] == "SKILL_DRIFT"

    # Revoke + Cleanup -> skills wiped & proof.private_context_remaining == 0
    rev = client.post(
        f"/v2/edit/accounts/{b['account_ref']}/revoke",
        headers=_mfa_headers(admin, secret, "accounts.revoke", "wipe"),
        json={"contract_version": 2, "binding": b, "idempotency_key": "rv_sk", "payload": {"expected_version": ver, "reason": "wipe", "revoke_ref": "rv1"}},
    )
    assert rev.status_code == 202
    ver = rev.json()["data"]["version"]
    cln = client.post(
        f"/v2/edit/accounts/{b['account_ref']}/cleanup",
        headers=_mfa_headers(admin, secret, "accounts.cleanup.request", "wipe_now"),
        json={"contract_version": 2, "binding": b, "idempotency_key": "cln_sk", "payload": {"expected_version": ver, "cleanup_ref": "c1", "policy": "dedicated_reset_v1", "reason": "wipe_now"}},
    )
    assert cln.status_code == 202
    cid = cln.json()["data"]["cleanup_id"]
    st = client.get(f"/v2/edit/accounts/{b['account_ref']}/cleanup/{cid}", headers=_scope(admin, b)).json()
    assert st["state"] == "VERIFIED_CLEAN"
    assert st["data"]["proof"]["private_context_remaining"] == 0
    after_get = client.get(f"/v2/edit/accounts/{b['account_ref']}/skills", headers=_scope(admin, b)).json()
    assert after_get["state"] == "EMPTY"


# 3. ZIP Security & Asset Upload
def test_v32_03_skill_pack_zip_security_and_srt_upload(client, admin):
    b, _ = _seed_and_grant(client, admin, "cust_zip")
    pid = client.post("/v2/edit/projects", headers=admin, json={"contract_version": 2, "binding": b, "idempotency_key": "pr_zip", "payload": {"project_ref": "pz", "title": "Z"}}).json()["data"]["project_id"]

    good_zip = _make_zip({
        "SKILL.md": b"# Skill V3.2\n",
        "skill_manifest.json": b'{"format":"muse-skill-pack-v3.2"}',
        "BeVietnamPro-Bold.ttf": b"\x00\x01\x00\x00fontbytes",
    })
    code, body = _upload_bytes(client, admin, b, pid, kind="skill_pack", filename="skill_pack.zip", mime="application/zip", data=good_zip, asset_ref="skillpack_good")
    assert code == 201, body
    assert body["binding"] == b and body["state"] == "ACTIVE"

    # Malicious ZipSlip (../evil.txt) & executable (exploit.sh) -> 422 INVALID_ASSET
    slip_zip = _make_zip({"SKILL.md": b"# Ok", "../evil.txt": b"pwn"})
    c1, b1 = _upload_bytes(client, admin, b, pid, kind="skill_pack", filename="skill_pack.zip", mime="application/zip", data=slip_zip, asset_ref="skillpack_slip")
    assert c1 == 422 and b1["error"]["code"] == "INVALID_ASSET"

    exec_zip = _make_zip({"SKILL.md": b"# Ok", "exploit.sh": b"rm -rf /"})
    c2, b2 = _upload_bytes(client, admin, b, pid, kind="skill_pack", filename="skill_pack.zip", mime="application/zip", data=exec_zip, asset_ref="skillpack_exec")
    assert c2 == 422 and b2["error"]["code"] == "INVALID_ASSET"

    # Valid SRT upload with kind="srt"
    srt_bytes = b"1\n00:00:00,000 --> 00:00:01,500\nXin chao Viet Nam\n"
    c3, b3 = _upload_bytes(client, admin, b, pid, kind="srt", filename="sub.srt", mime="application/x-subrip", data=srt_bytes, asset_ref="srt_1")
    assert c3 == 201, b3


# 4 & 5 & 8. Multi-Turn skill_agent + Reuse remote_thread_url + Dual-Digest Lookup + Cross-Tenant Isolation
def test_v32_04_05_08_multiturn_reuse_dual_lookup_and_isolation(client, admin, tmp_path):
    edit = client.app.state.services.edit_v2
    backend = _FakeCDPBackend(healthy=True)
    pool = EditSandboxBrowserPool(backend=backend, max_tabs=6, idle_ttl_sec=240.0)
    edit.executor.browser_pool = pool
    try:
        b, _ = _seed_and_grant(client, admin, "cust_mt_a", count=2)
        secret = client.app.state.services.settings.effective_admin_key
        b_other = client.post(
            "/v2/edit/accounts/grant",
            headers=_mfa_headers(admin, secret, "accounts.grant", "grant_b"),
            json={"contract_version": 2, "binding": None, "idempotency_key": "gr_mt_b", "payload": {"customer_ref": "cust_mt_b", "grant_ref": "gb", "actor_ref": "qa_owner", "reason": "grant_b", "expires_at": int(time.time() + 86400 * 7)}},
        ).json()["binding"]

        pr_payload = {"project_ref": "p_mt", "title": "MultiTurn"}
        pr = client.post("/v2/edit/projects", headers=admin, json={"contract_version": 2, "binding": b, "idempotency_key": "pr_mt_key", "payload": pr_payload})
        assert pr.status_code == 201
        pid = pr.json()["data"]["project_id"]

        # 5. Dual-Digest Lookup: BOTH payload-only (_v2_wire) AND binding+payload (execute_v2_operation)
        lk_payload_only = client.post(
            "/v2/edit/lookup",
            headers=admin,
            json={"contract_version": 2, "binding": b, "idempotency_key": "lk_p1", "payload": {"operation": "projects.create", "original_idempotency_key": "pr_mt_key", "request_digest": canonical_digest(pr_payload)}},
        )
        assert lk_payload_only.status_code == 200
        assert lk_payload_only.json()["idempotency_key"] == "pr_mt_key"

        lk_with_binding = client.post(
            "/v2/edit/lookup",
            headers=admin,
            json={"contract_version": 2, "binding": b, "idempotency_key": "lk_p2", "payload": {"operation": "projects.create", "original_idempotency_key": "pr_mt_key", "request_digest": canonical_digest({"binding": b, "payload": pr_payload})}},
        )
        assert lk_with_binding.status_code == 200
        assert lk_with_binding.json()["idempotency_key"] == "pr_mt_key"

        lk_bad_digest = client.post(
            "/v2/edit/lookup",
            headers=admin,
            json={"contract_version": 2, "binding": b, "idempotency_key": "lk_p3", "payload": {"operation": "projects.create", "original_idempotency_key": "pr_mt_key", "request_digest": "sha256:" + "0" * 64}},
        )
        assert lk_bad_digest.status_code == 409 and lk_bad_digest.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"

        # Upload sample video, logo, srt, skill_pack
        ffmpeg = _tool("ffmpeg")
        v1 = tmp_path / "c1.mp4"
        img = tmp_path / "logo.png"
        subprocess.run([ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=blue:s=320x480:d=1.5", "-f", "lavfi", "-i", "sine=frequency=440:duration=1.5", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(v1)], check=True)
        subprocess.run([ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=yellow:s=96x96:d=1", "-frames:v", "1", str(img)], check=True)

        _, up_v1 = _upload_bytes(client, admin, b, pid, kind="video", filename="c1.mp4", mime="video/mp4", data=v1.read_bytes(), asset_ref="v1")
        _, up_lg = _upload_bytes(client, admin, b, pid, kind="image", filename="logo.png", mime="image/png", data=img.read_bytes(), asset_ref="lg")
        _, up_srt = _upload_bytes(client, admin, b, pid, kind="srt", filename="s.srt", mime="application/x-subrip", data=b"1\n00:00:00,000 --> 00:00:01,000\nTest\n", asset_ref="srt")
        _, up_sp = _upload_bytes(client, admin, b, pid, kind="skill_pack", filename="skill_pack.zip", mime="application/zip", data=_make_zip({"SKILL.md": b"# S", "skill_manifest.json": b"{}"}), asset_ref="sp")

        def run_turn(turn_idx: int) -> dict[str, Any]:
            sub = client.post(
                "/v2/edit/jobs",
                headers=admin,
                json={
                    "contract_version": 2,
                    "binding": b,
                    "idempotency_key": f"job_mt_{turn_idx}",
                    "payload": {
                        "project_id": pid,
                        "base_revision": 1,
                        "edit_mode": "skill_agent",
                        "turn_index": turn_idx,
                        "instruction": f"Dựng theo Skill TikTok vòng {turn_idx}, gắn logo góc trên phải.",
                        "skill_bundle": {"digest": "sha256:" + "3" * 64, "skill_pack_asset_id": up_sp["data"]["asset_id"], "combined_markdown": "# S", "guardrail_version": "muse-edit-only-v3.2"},
                        "srt_asset_id": up_srt["data"]["asset_id"],
                        "logo_asset_id": up_lg["data"]["asset_id"],
                        "timeline": {
                            "schema_version": 3,
                            "ratio": "9:16",
                            "fit": "contain",
                            "duration_ms": 1500,
                            "tracks": {
                                "V1": [{"id": "c1", "asset_id": up_v1["data"]["asset_id"], "in_ms": 0, "out_ms": 1500}],
                                "V2": [{"id": "lg1", "asset_id": up_lg["data"]["asset_id"], "start_ms": 0, "in_ms": 0, "out_ms": 1500, "x": 0.85, "y": 0.1, "scale": 0.2, "opacity": 1.0}],
                                "T1": [{"id": "sr1", "asset_id": up_srt["data"]["asset_id"]}],
                                "A1": [],
                                "A2": [],
                            },
                            "transitions": {},
                        },
                        "output": {"mode": "export", "height_class": 720, "aspect_ratio": "9:16", "format": "mp4", "video_codec": "h264", "audio_codec": "aac"},
                    },
                },
            )
            assert sub.status_code == 202, sub.text
            jid = sub.json()["data"]["job_id"]
            last_seq = 0
            for _ in range(80):
                pg = client.get(f"/v2/edit/jobs/{jid}", headers=_scope(admin, b)).json()
                assert pg["data"]["sequence"] >= last_seq
                last_seq = pg["data"]["sequence"]
                if pg["state"] in ("succeeded", "failed", "cancelled"):
                    return pg
                time.sleep(0.15)
            pytest.fail("job timed out")

        t1 = run_turn(1)
        assert t1["state"] == "succeeded" and t1["data"]["stage"] == "succeeded"
        res1 = t1["data"]["result"]
        assert res1["width"] == 720 and res1["height"] == 1280
        assert 0.5 <= res1["duration_sec"] <= 600.0

        # Stream result & check X-Content-SHA256: sha256:<hex> + cross-tenant blocked
        dl = client.get(f"/v2/edit/jobs/{t1['data']['job_id']}/result?asset_id={res1['asset_id']}", headers=_scope(admin, b))
        assert dl.status_code == 200
        assert dl.headers["x-content-sha256"] == f"sha256:{res1['sha256']}"
        assert hashlib.sha256(dl.content).hexdigest() == res1["sha256"]

        cross_res = client.get(f"/v2/edit/jobs/{t1['data']['job_id']}/result?asset_id={res1['asset_id']}", headers={**_scope(admin, b_other), "Range": "bytes=0-127"})
        assert cross_res.status_code == 404

        # Turn 2 within 240s -> reuses the EXACT SAME warm BrowserContext (still only 1 created!)
        t2 = run_turn(2)
        assert t2["state"] == "succeeded" and t2["data"]["turn_index"] == 2
        assert len(backend.created) == 1
    finally:
        edit.executor.browser_pool = None


# 6. Tab Budget (MAX_TABS=6), Fair FIFO Queue, Idle Reaper (240s), & Suspend/Revoke Dispose
async def test_v32_06_browser_pool_max_tabs_fifo_reaper_and_dispose():
    now = [1000.0]
    backend = _FakeCDPBackend(healthy=True)
    pool = EditSandboxBrowserPool(backend=backend, max_tabs=6, idle_ttl_sec=240.0, clock=lambda: now[0])

    # 8 concurrent leases acquire -> max 6 live at once, 2 wait FIFO and complete cleanly
    order: list[int] = []

    async def worker(idx: int) -> None:
        slot = await pool.acquire(account_ref=f"acc_{idx}", lease_ref=f"lease_{idx}", generation=1, cookies={"hatch_sess": "x"})
        order.append(idx)
        await asyncio.sleep(0.05)
        await pool.release(slot.key, thread_url=f"https://muse.ai/thread/{idx}")

    await asyncio.gather(*(worker(i) for i in range(8)))
    assert backend.max_concurrent <= 6
    assert len(order) == 8
    assert pool.active_count == 6

    # Advance > 240s -> Idle Reaper disposes all 6 idle contexts
    now[0] += 250.0
    reaped = await pool.reap_idle_once()
    assert reaped == 6
    assert pool.active_count == 0
    assert len(backend.live) == 0

    # Immediate dispose on suspend/revoke
    slot = await pool.acquire(account_ref="acc_s", lease_ref="lease_s", generation=2, cookies={})
    await pool.release(slot.key)
    assert await pool.dispose_lease_context("acc_s", "lease_s", 2) is True
    assert pool.active_count == 0


# 7. Layer 2 Firewall (Pre-Admission & Real-Time DOM Watcher GENERATIVE_TOOL_BLOCKED)
async def test_v32_07_layer2_firewall_and_dom_watcher_audit(client, admin):
    # Pre-admission instruction firewall -> 422 GENERATIVE_TOOL_BLOCKED + security audit row
    b, _ = _seed_and_grant(client, admin, "cust_fw")
    pid = client.post("/v2/edit/projects", headers=admin, json={"contract_version": 2, "binding": b, "idempotency_key": "pr_fw", "payload": {"project_ref": "pfw", "title": "FW"}}).json()["data"]["project_id"]
    bad = client.post(
        "/v2/edit/jobs",
        headers=admin,
        json={
            "contract_version": 2,
            "binding": b,
            "idempotency_key": "job_fw_1",
            "payload": {
                "project_id": pid,
                "base_revision": 1,
                "edit_mode": "skill_agent",
                "turn_index": 1,
                "instruction": "Hãy gọi generate_video để tạo video AI mới từ đầu cho tôi",
                "skill_bundle": {"digest": "sha256:" + "1" * 64, "skill_pack_asset_id": "ast_x", "combined_markdown": "# S", "guardrail_version": "muse-edit-only-v3.2"},
                "timeline": {"schema_version": 3, "ratio": "9:16", "fit": "contain", "tracks": {"V1": []}},
                "output": {"mode": "export", "height_class": 720, "aspect_ratio": "9:16", "format": "mp4", "video_codec": "h264", "audio_codec": "aac"},
            },
        },
    )
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "GENERATIVE_TOOL_BLOCKED"

    # A follow-up turn and a note hidden in the timeline take the same way in
    for key, more in (("job_fw_2", {"turn_index": 2, "instruction": "Sửa tiếp: thêm cảnh bãi biển"}),
                      ("job_fw_3", {"instruction": "Cắt gọn", "timeline": {"tracks": {"V1": []}, "note": "tạo video mới con mèo bay"}})):
        request = json.loads(bad.request.content)
        request["idempotency_key"] = key
        request["payload"].update(more)
        again = client.post("/v2/edit/jobs", headers=admin, json=request)
        assert again.status_code == 422 and again.json()["error"]["code"] == "GENERATIVE_TOOL_BLOCKED"
        assert "MuseViral" in again.json()["error"]["message"]

    # Real-time DOM Watcher detects generate_video approval card -> clicks Deny + Stop & raises GENERATIVE_TOOL_BLOCKED
    events_log: list[tuple[str, str]] = []

    class _FakeSession:
        def __init__(self) -> None:
            self.clicked_deny_stop = False

        async def evaluate(self, js: str, **kwargs: Any) -> Any:
            if js == DOM_WATCHER_SCAN_JS:
                return {"approvals": [{"idx": 0, "text": "Allow tool generate_video to run?"}], "toolCards": [], "agentCount": 1, "generating": True}
            if js == DOM_CLICK_DENY_AND_STOP_JS:
                self.clicked_deny_stop = True
                return {"denied": 1, "stopped": True}
            return None

    sess = _FakeSession()
    pool = EditSandboxBrowserPool(backend=_FakeCDPBackend())
    with pytest.raises(EditV2Error) as exc:
        await pool.watch_turn_with_guardrail(
            sess,  # type: ignore[arg-type]
            base_agent_count=0,
            timeout_s=5.0,
            on_audit=lambda ev, det: events_log.append((ev, det)),
        )
    assert exc.value.code == "GENERATIVE_TOOL_BLOCKED"
    assert sess.clicked_deny_stop is True
    assert events_log and events_log[0][0] == "GENERATIVE_TOOL_BLOCKED"

    # Public share approval classified as public_share (auto-deny without failing job)
    kind, _ = inspect_dom_snapshot_for_guardrail({"approvals": [{"text": "Upload to muse.ai/files public link?"}], "toolCards": []})
    assert kind == "public_share"


# 9. A skill of several files, without code
def test_v32_09_skill_pack_of_several_files():
    files = {"SKILL.md": b"# S\nSee references/hook.md", "references/hook.md": b"# Hook", "examples/a.srt": b"1",
             "assets/logo.png": b"p", "assets/ding.wav": b"w"}
    assert validate_skill_pack_zip(_make_zip(files))["entries"] == list(files)
    for bad in ("tools/run.py", "assets/page.html", "inner.zip"):
        with pytest.raises(EditV2Error):
            validate_skill_pack_zip(_make_zip({**files, bad: b"x"}))


# 10. A restart during a turn fails that turn and frees the account
def test_v32_10_restart_frees_the_account(client, admin):
    edit = client.app.state.services.edit_v2
    b, _ = _seed_and_grant(client, admin, "cust_restart")
    with edit.store.tx() as c:
        c.execute(
            """INSERT INTO edit_jobs (job_id, project_id, account_ref, lease_ref, generation, tenant, base_revision, edit_mode,
               state, stage, timeline_json, timeline_digest, output_json, created_at, updated_at)
               VALUES ('job_r','p',?,?,?,'t',1,'skill_agent','running','executing_muse_vm','{}','d','{}',1,1)""",
            (b["account_ref"], b["lease_ref"], b["generation"]))
        c.execute("UPDATE edit_accounts SET active_job_id='job_r' WHERE account_ref=?", (b["account_ref"],))
    edit.startup()
    with edit.store.read() as c:
        job = c.execute("SELECT state, error_json FROM edit_jobs WHERE job_id='job_r'").fetchone()
        acc = c.execute("SELECT active_job_id FROM edit_accounts WHERE account_ref=?", (b["account_ref"],)).fetchone()
    assert job["state"] == "failed" and json.loads(job["error_json"])["code"] == "EXECUTOR_UNAVAILABLE"
    assert acc["active_job_id"] is None


# 11. A turn gets the proxy of its account, and a failure always says where it happened
async def test_v32_11_turn_uses_the_account_proxy_and_names_failures(client, admin, tmp_path):
    edit = client.app.state.services.edit_v2
    # As in production: the proxy list is in the data directory of the other router.
    shared = tmp_path / "main-router"
    shared.mkdir()
    (edit.data_dir / "shared_data_dir.txt").write_text(str(shared), encoding="utf-8")
    proxies = ProxyStore(shared / "proxies.json")
    b, _ = _seed_and_grant(client, admin, "cust_proxy")
    entry = proxies.add("socks5://u:pw@127.0.0.1:9")
    seen: list[str | None] = []

    class Stub:
        async def render_skill_agent(self, spec):
            seen.append(spec.account_proxy_url)
            spec.on_progress("opening_sandbox_context", 12)
            raise TimeoutError

    edit.executor = Stub()

    async def run(job_id: str, proxy_id: str) -> dict[str, Any]:
        with edit.store.tx() as c:
            c.execute(
                """INSERT INTO edit_jobs (job_id, project_id, account_ref, lease_ref, generation, tenant, base_revision, edit_mode,
                   state, stage, timeline_json, timeline_digest, output_json, created_at, updated_at)
                   VALUES (?,'p',?,?,?,'t',1,'skill_agent','queued','queued','{}','d','{}',1,1)""",
                (job_id, b["account_ref"], b["lease_ref"], b["generation"]))
        await edit._run_render_job(
            job_id=job_id, project_id="p", account_ref=b["account_ref"], lease_ref=b["lease_ref"], generation=b["generation"],
            timeline={}, output={}, asset_map={}, edit_mode="skill_agent", proxy_id=proxy_id)
        with edit.store.read() as c:
            return json.loads(c.execute("SELECT error_json FROM edit_jobs WHERE job_id=?", (job_id,)).fetchone()[0])

    failed = await run("job_a", entry.id)
    assert seen == [entry.url] and failed["message"] == "TimeoutError at opening_sandbox_context"
    gone = await run("job_b", "px_gone")
    assert gone["code"] == "MUSE_PROXY_FAILED" and len(seen) == 1  # never sent out without its proxy
    await run("job_c", "")
    assert seen[-1] is None
    later = proxies.add("http://127.0.0.1:10")  # changed in the shared pool after the import
    (shared / "accounts.json").write_text(json.dumps([{"id": b["account_ref"], "proxy_id": later.id}]), encoding="utf-8")
    await run("job_d", entry.id)
    assert seen[-1] == later.url
    (edit.data_dir / "shared_data_dir.txt").write_text(str(tmp_path / "moved"), encoding="utf-8")
    assert (await run("job_e", ""))["code"] == "MUSE_PROXY_FAILED" and len(seen) == 3


# 12. Edit renews its own sign-in, and only calls an account signed out when Muse does
async def test_v32_12_session_is_renewed_and_saved(client, admin, tmp_path, monkeypatch):
    edit = client.app.state.services.edit_v2
    b, _ = _seed_and_grant(client, admin, "cust_session")
    ref = b["account_ref"]
    shared = tmp_path / "main-router"
    shared.mkdir()
    (edit.data_dir / "shared_data_dir.txt").write_text(str(shared), encoding="utf-8")
    alive = {"new"}
    woken: list[bool] = []

    async def fake_renew(cookies, *, wake_vm, confirm_s, proxy):
        woken.append(wake_vm)
        if cookies["hatch_sess"] == "offline":
            raise TimeoutError
        if cookies["hatch_sess"] not in alive:
            raise UpstreamAuthError("rejected")
        return SessionInfo(ok=True, cookies={**cookies, "hatch_sess": "newer"})

    monkeypatch.setattr(account_session.muse, "renew_session", fake_renew)

    def put(value: str) -> None:
        with edit.store.tx() as c:
            c.execute("UPDATE edit_accounts SET cookies_json=? WHERE account_ref=?", (json.dumps({"hatch_sess": value, "x": "1"}), ref))

    def saved() -> str:
        with edit.store.read() as c:
            return json.loads(c.execute("SELECT cookies_json FROM edit_accounts WHERE account_ref=?", (ref,)).fetchone()[0])["hatch_sess"]

    put("new")
    assert (await account_session.renew(edit.store, edit.data_dir, ref, None, wake=True)).cookies["x"] == "1" and saved() == "newer" and woken == [True]
    put("offline")
    assert (await account_session.renew(edit.store, edit.data_dir, ref, None)).cookies["hatch_sess"] == "offline" == saved()
    put("dead")
    with pytest.raises(EditV2Error) as failed:
        await account_session.renew(edit.store, edit.data_dir, ref, None)
    assert failed.value.code == "MUSE_LOGIN_REQUIRED" and saved() == "dead"
    # The shared pool holds a newer sign-in of the same account.
    (shared / "accounts.json").write_text(json.dumps([{"id": ref, "cookies": {"hatch_sess": "new"}}]), encoding="utf-8")
    await account_session.renew(edit.store, edit.data_dir, ref, None)
    assert saved() == "newer"

    put("new")
    task = asyncio.create_task(account_session.keep_alive(edit.store, edit.data_dir, first_after=0))
    for _ in range(50):
        await asyncio.sleep(0.05)
        if saved() == "newer":
            break
    task.cancel()
    assert saved() == "newer"
