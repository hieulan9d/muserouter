"""External media preflight never dispatches, downloads or accepts mock as production proof."""

from __future__ import annotations

import base64
import hashlib
import time

import pytest

from muse2api.accounts.media import MediaEvidence, VerifiedCombination, VerifiedSlot
from muse2api.core.models import IMAGE_V2
from muse2api.drivers.mock import _solid_png

PREFLIGHT = "/v1/media/preflight"
IMG = _solid_png(8, 8, (4, 6, 8))
INLINE = "data:image/png;base64," + base64.b64encode(IMG).decode()
BASE = {"model": IMAGE_V2, "prompt": "Lời dẫn @Linh, địa chỉ u@example.com và @@bỏ_qua.",
        "reference_images": [{"source": INLINE, "role": "character", "name": "linh"}]}


def test_preflight_inline_and_describe_only_without_provider(client, auth, monkeypatch):
    svc = client.app.state.services

    async def not_provider(*args):
        pytest.fail("Preflight must not use provider")

    monkeypatch.setattr(svc.driver, "generate_image", not_provider)
    assert client.post(PREFLIGHT, json=BASE).status_code == 401
    preflight = client.post(PREFLIGHT, json=BASE, headers=auth)
    assert preflight.status_code == 200, preflight.text
    result = preflight.json()
    assert result["available"] and result["verification"] == "mock" and result["reason"] is None
    assert result["references"][0] == {
        "kind": "image", "role": "character", "order": 0, "name": "linh", "verification": "verified",
        "mime": "image/png", "size": len(IMG), "sha256": hashlib.sha256(IMG).hexdigest(),
        "width": 8, "height": 8, "duration": None,
    }
    result = client.post(PREFLIGHT, json={**BASE, "describe_only": True}, headers=auth).json()
    assert result["state"] == "unknown" and result["reason"] == "reference_metadata_unverified"
    assert result["references"][0]["verification"] == "unverified" and result["references"][0]["sha256"] is None
    assert not svc.tasks.list() and not svc.events.active_jobs


def test_preflight_url_never_touches_network_or_echoes_query(client, auth, monkeypatch):
    async def forbidden(*args):
        pytest.fail("Preflight must not run a URL fetch")

    monkeypatch.setattr("muse2api.core.media_refs.fetch_public_media", forbidden)
    original = {**BASE, "reference_images": [{"source": "https://example.invalid/SENSITIVE?token=PRIVATE",
                                               "name": "Linh", "role": "character"}]}
    result = client.post(PREFLIGHT, json=original, headers=auth)
    assert result.status_code == 200
    assert not result.json()["available"] and result.json()["reason"] == "reference_metadata_unverified"
    assert "SENSITIVE" not in result.text and "PRIVATE" not in result.text


@pytest.mark.parametrize("changed, expected", [
    ({"prompt": "thiếu @Hạnh"}, "unknown_reference_name"),
    ({"reference_images": BASE["reference_images"] + [{"source": INLINE, "name": "LiNh"}]},
     "duplicate_reference_name"),
    ({"reference_images": [{"source": INLINE, "file_id": "file_" + "a"*32, "name": "Linh"}]}, "invalid_request"),
])
def test_named_references_not_dropped(client, auth, changed, expected):
    body = {**BASE, **changed}
    assert client.post(PREFLIGHT, json=body, headers=auth).json()["error"]["code"] == expected
    assert client.post("/v1/images/generations", json=body, headers={**auth,"Idempotency-Key": "new"}).json()["error"]["code"] == expected


def test_named_inline_receipt_matches_original_bytes(client, auth):
    result = client.post("/v1/images/generations", json=BASE, headers={**auth,"Idempotency-Key": "named"})
    assert result.status_code == 200, result.text
    receipt = result.json()["reference_receipts"][0]
    assert receipt["name"] == "linh" and receipt["sha256"] == hashlib.sha256(IMG).hexdigest()


def test_uploaded_metadata_and_owner_scope(client, auth, admin):
    uploaded = client.post("/v1/files", data={"kind": "image"},
                           files={"file": ("input.png", IMG, "image/png")}, headers=auth)
    assert uploaded.status_code in (200, 201), uploaded.text
    file_id = uploaded.json()["id"]
    body = {**BASE, "reference_images": [{"file_id": file_id, "name": "Linh", "role": "character"}],
            "describe_only": True}
    owner = client.post(PREFLIGHT, json=body, headers=auth)
    other = client.post(PREFLIGHT, json=body, headers=admin)
    missing = client.post(PREFLIGHT, json={**body, "reference_images": [
        {"file_id": "file_"+"0"*32, "name": "Linh", "role": "character"}
    ]}, headers=admin)
    assert owner.status_code == 200 and owner.json()["available"]
    assert owner.json()["references"][0]["sha256"] == hashlib.sha256(IMG).hexdigest()
    assert other.status_code == 404 and other.json() == missing.json()
    assert not client.app.state.services.tasks.list()


def test_preflight_exact_verified_combo_without_account_disclosure(client, auth, admin, monkeypatch):
    svc = client.app.state.services
    account = client.post("/admin/accounts", headers=admin, json={
        "cookies": {"hatch_sess": "synthetic-private"}, "label": "SYNTHETIC-PRIVATE",
    }).json()["account"]
    monkeypatch.setattr(svc.driver, "requires_account", True)
    svc.pool.readiness_enabled = True
    acc = svc.pool.get(account["id"])
    combination = VerifiedCombination(IMAGE_V2, None, None, (
        VerifiedSlot(kind="image", role="character", mime="image/png", max_bytes=len(IMG)),
    ))
    assert client.portal is not None
    client.portal.call(svc.pool.record_readiness, acc, "eligible", None, svc.pool.readiness_scope(acc),
                       {"_media": MediaEvidence(verified=(combination,))})
    ready = client.post(PREFLIGHT, json=BASE, headers=auth)
    assert ready.status_code == 200
    result = ready.json()
    assert result["available"] and result["verification"] == "verified", result
    assert result["evidence_checked_at"] <= time.time()
    assert account["id"] not in ready.text and "SYNTHETIC-PRIVATE" not in ready.text
    different = client.post(PREFLIGHT, json={**BASE, "size": "4:3"}, headers=auth).json()
    assert different["state"] == "unavailable" and different["reason"] == "combination_unsupported"
    assert not svc.tasks.list()
