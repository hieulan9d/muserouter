import os
import time

import pytest


def test_resource_controls(client, admin, auth, settings):
    path = "/admin/resources"
    assert client.get(path, headers=auth).status_code == 401
    assert client.put(path, headers=admin, json={"mode": "invalid"}).status_code == 400
    assert client.put(path, headers=admin, json={"max_concurrent": 0}).status_code == 400
    expected = {"mode": "custom", "max_concurrent": 2, "idle_seconds": 25, "ram_mb": 0}
    assert client.put(path, headers=admin, json=expected).json()["settings"] == expected
    assert client.get(path, headers=admin).json()["settings"] == expected
    assert settings.tab_idle_timeout == 25
    old = settings.media_dir / "old.mp4"
    fresh = settings.media_dir / "new.mp4"
    for f in [old, fresh]:
        f.write_bytes(b"video")
    expired = time.time() - (settings.media_retention_days + 1) * 86400
    os.utime(old, (expired, expired))
    assert client.post(path + "/cleanup", headers=admin).json() == {"removed": 1}
    assert fresh.exists() and not old.exists()


@pytest.mark.parametrize("endpoint", ["/v1/images/generations", "/v1/videos"])
def test_retry_tokens(client, auth, admin, endpoint):
    def submit(headers):
        result = client.post(endpoint, headers=headers, json={"prompt": "waves", "async": True})
        assert result.status_code == 200, result.text
        return result.json()["id"]

    token = {"Idempotency-Key": "same-job"}
    original = submit(auth | token)
    assert submit(auth | token) == original
    assert submit(admin | token) != original
    assert submit(auth) != submit(auth)
