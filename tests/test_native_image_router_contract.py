"""Router contract used by Muse Studio's native asynchronous image adapter."""
import time
from urllib.parse import urlsplit

import pytest


def test_native_async_multipart_key_adopts_one_task_and_exact_order(client, auth, monkeypatch):
    submitted = []
    driver = client.app.state.services.driver
    original = driver.generate_image

    async def capture(account, req):
        submitted.append([ref.data for ref in req.reference_images])
        return await original(account, req)

    monkeypatch.setattr(driver, "generate_image", capture)
    headers = {**auth, "Idempotency-Key": "native-s04-fixture"}
    files = [
        ("image[]", ("first.png", b"first-native-upload", "image/png")),
        ("image[]", ("second.png", b"second-native-upload", "image/png")),
    ]
    response = client.post(
        "/v1/images/edits",
        headers=headers,
        data={"model": "muse-image", "prompt": "pilot shot", "async": "true", "size": "9:16"},
        files=files,
    )
    assert response.status_code == 200, response.text
    job = response.json()
    assert job["object"] == "image.task"
    path = "/v1/images/generations/by-key/current"
    assert client.get(path, headers={**auth, "Idempotency-Key": "not-this-task"}).status_code == 404
    for _ in range(150):
        read = client.get(path, headers=headers)
        assert read.status_code == 200
        status = read.json()
        assert status["id"] == job["id"]
        if status["status"] == "succeeded":
            image = client.get(urlsplit(status["result"]["data"][0]["url"]).path)
            assert image.status_code == 200 and image.headers["Content-Type"].startswith("image/")
            assert submitted == [[b"first-native-upload", b"second-native-upload"]]
            return
        assert status["status"] in ("queued", "running"), status
        time.sleep(0.02)
    pytest.fail("Mock async multipart task never finished")
