"""Customer requests keep their task id across account changes."""
import time

import pytest

from muse2api.errors import UpstreamTimeout


@pytest.mark.parametrize("kind", ["image", "video"])
def test_customer_task_survives_stalled_accounts(client, admin, auth, monkeypatch, kind):
    for i in range(3):
        cookies = {"hatch_sess": f"test-{i}", "hatch_native_auth_device": "test"}
        response = client.post("/admin/accounts", headers=admin, json={"label": str(i), "cookies": cookies})
        assert response.status_code == 200
    svc = client.app.state.services
    generate = getattr(svc.driver, "generate_" + kind)
    attempts = []

    async def flaky(account, req):
        attempts.append(account.id)
        if len(attempts) <= 2:
            raise UpstreamTimeout("pre-send unavailable", code="media_preflight_connection")
        return await generate(account, req)

    monkeypatch.setattr(svc.driver, "generate_" + kind, flaky)
    url = "/v1/images/generations" if kind == "image" else "/v1/videos"
    body = {"prompt": "A mountain at sunset", "model": "muse-" + kind}
    if kind == "image":
        body["async"] = True

    def submit(key):
        headers = {**auth, "Idempotency-Key": key}
        response = client.post(url, headers=headers, json=body)
        assert response.is_success, response.text
        tid = response.json()["id"]
        for _ in range(150):
            job = client.get(url + "/" + tid, headers=auth).json()
            if job["status"] not in ("queued", "running"):
                assert job["status"] == "succeeded" and job["result"]
                return tid
            time.sleep(0.02)
        pytest.fail("media job did not finish")

    first = submit("first-unique-media-request")
    assert len(attempts) == len(set(attempts)) == 3
    assert svc.pool.stats()["available"] == 1
    assert submit("first-unique-media-request") == first
    assert len(attempts) == 3
    assert submit("second-unique-media-request") != first
    assert len(attempts) == 4 and attempts[3] == attempts[2]

@pytest.mark.parametrize("kind", ["image", "video"])
@pytest.mark.parametrize("failure", ["stalled", "transport"])
def test_customer_ambiguous_media_is_not_resent(client, admin, auth, monkeypatch, kind, failure):
    from muse2api.errors import UpstreamError

    for i in range(2):
        cookies = {"hatch_sess": f"test-{i}", "hatch_native_auth_device": "test"}
        assert client.post("/admin/accounts", headers=admin,
                           json={"label": str(i), "cookies": cookies}).status_code == 200
    svc = client.app.state.services
    accepted = []

    async def upstream(account, req):
        # The provider accepted once, then the response disappeared before any progress.
        accepted.append(account.id)
        if failure == "stalled":
            raise UpstreamTimeout("no response", code=kind + "_workspace_stalled")
        raise UpstreamError("browser transport disconnected")

    monkeypatch.setattr(svc.driver, "generate_" + kind, upstream)
    url = "/v1/images/generations" if kind == "image" else "/v1/videos"
    body = {"prompt": "A mountain at sunset", "model": "muse-" + kind}
    if kind == "image":
        body["async"] = True
    headers = {**auth, "Idempotency-Key": "uncertain-media-job"}
    created = client.post(url, headers=headers, json=body)
    assert created.is_success
    task_id = created.json()["id"]
    for _ in range(150):
        job = client.get(url + "/" + task_id, headers=auth).json()
        if job["status"] == "failed":
            break
        time.sleep(0.02)
    else:
        pytest.fail("media job did not finish")
    assert job["error"]["code"] == "media_submission_unknown"
    assert client.post(url, headers=headers, json=body).json()["id"] == task_id
    assert len(accepted) == 1
    assert svc.pool.stats()["available"] == 1
