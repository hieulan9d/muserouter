from __future__ import annotations

import hashlib
import json

from fastapi.testclient import TestClient
from scripts.export_muse_v2_openapi import _schema_refs, customer_openapi

from muse2api.app import create_app
from muse2api.config import Settings
from muse2api.drivers.mock import MockDriver, _solid_png


def test_customer_openapi_matches_routes_and_auth_contract(tmp_path):
    app = create_app(Settings(
        _env_file=None, data_dir=tmp_path, driver="mock", api_key="protocol-example-key",
        admin_key="protocol-example-admin", keepalive_enabled=False, warm_threads=0,
    ), MockDriver())
    live = app.openapi()
    public = customer_openapi()
    assert public["paths"] == {p: value for p, value in live["paths"].items() if p.startswith("/v1/")}
    assert "/admin/accounts" not in public["paths"]
    assert all(p.startswith("/v1/") for p in public["paths"])

    public_json = json.dumps(public)
    assert "protocol-example-key" not in public_json and "protocol-example-admin" not in public_json
    assert _schema_refs(public["paths"]) <= public["components"]["schemas"].keys()
    assert public["components"]["securitySchemes"]["RouterBearer"]["scheme"] == "bearer"
    assert public["components"]["securitySchemes"]["RouterLegacyApiKey"]["name"] == "X-API-Key"
    required = [
        ("/v1/models", "get"), ("/v1/availability", "get"),
        ("/v1/media/preflight", "post"), ("/v1/images/generations", "post"),
        ("/v1/images/edits", "post"), ("/v1/videos", "post"),
        ("/v1/videos/by-key/current", "get"), ("/v1/images/generations/by-key/current", "get"),
        ("/v1/files", "post"),
    ]
    result_paths = [p for p in public["paths"] if p.startswith("/v1/jobs/{") and p.endswith("}/result")]
    assert len(result_paths) == 1
    required.append((result_paths[0], "get"))
    for path, method in required:
        assert public["paths"][path][method]["security"] == [{"RouterBearer": []}, {"RouterLegacyApiKey": []}]
    assert not public["paths"]["/v1/media/{name}"]["get"].get("security")


def test_openapi_registration_does_not_change_legacy_header_behavior(tmp_path):
    key = "protocol-fixture-customer"
    settings = Settings(_env_file=None, data_dir=tmp_path, driver="mock", api_key=key,
                        admin_key="protocol-fixture-admin", keepalive_enabled=False, warm_threads=0)
    with TestClient(create_app(settings, MockDriver())) as client:
        assert client.get("/v1/models").status_code == 401
        assert client.get("/v1/models", headers={"X-API-Key": key}).status_code == 200
        assert client.get("/v1/models", headers={"Authorization": "Bearer " + key}).status_code == 200
        assert client.get("/v1/models", headers={"Authorization": "Bearer bad", "X-API-Key": key}).status_code == 401
        assert client.get("/admin/accounts", headers={"Authorization": "Bearer " + key}).status_code == 401


def test_customer_api_behind_https_path_prefix(tmp_path):
    """The client supplies only Base URL + ordinary key, not a filesystem path."""
    key = "protocol-remote-customer"
    prefix = "/router-edge"
    auth = {"Authorization": "Bearer " + key}
    app = create_app(Settings(_env_file=None, data_dir=tmp_path, driver="mock", api_key=key,
                              admin_key="protocol-remote-admin", keepalive_enabled=False, warm_threads=0),
                     MockDriver(delay=0))
    png = _solid_png(16, 16, (20, 40, 86))
    with TestClient(app, root_path=prefix, base_url="https://router.test") as client:
        assert client.get(prefix + "/v1/models", headers=auth).status_code == 200
        upload = client.post(prefix + "/v1/files", headers=auth, data={"kind": "image"},
                             files={"file": ("fixture.png", png, "image/png")})
        assert upload.status_code == 201, upload.text
        body = {"model": "muse-image-2.0", "prompt": "A mock studio portrait of @Linh.",
                "aspect_ratio": "1:1", "reference_images": [
                    {"file_id": upload.json()["id"], "role": "character", "name": "Linh", "order": 0},
                ]}
        preflight = client.post(prefix + "/v1/media/preflight", headers=auth, json=body)
        assert preflight.status_code == 200, preflight.text
        assert preflight.json()["verification"] == "mock" and preflight.json()["available"] is True
        refs = preflight.json()["references"]
        assert refs[0]["sha256"] == hashlib.sha256(png).hexdigest()
        assert app.state.services.tasks.list() == []
        receipt = client.post(prefix + "/v1/images/generations",
                              headers={**auth, "Idempotency-Key": "prefix-fixture-v2"}, json=body)
        assert receipt.status_code == 200, receipt.text
        job = receipt.json()
        relative = job["data"][0]["url"]
        assert relative == f"/v1/jobs/{job['id']}/result"
        assert client.get(prefix + relative).status_code == 401
        downloaded = client.get(prefix + relative, headers=auth)
        assert downloaded.status_code == 200
        assert downloaded.headers["X-Muse-SHA256"] == hashlib.sha256(downloaded.content).hexdigest()
        assert client.get(prefix + "/v1/media/" + job["output_check"]["artifact_id"]).status_code == 404
