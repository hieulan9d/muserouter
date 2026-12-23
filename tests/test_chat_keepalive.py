"""Observe real heartbeat delivery without contacting an upstream provider."""
import asyncio

from muse2api.api.routes.chat import _with_sse_keepalive


async def test_heartbeats_arrive_before_first_and_between_events():
    before_first = asyncio.Event()
    before_second = asyncio.Event()
    calls = []
    closed = asyncio.Event()

    async def routed_stream():
        calls.append("one submit")
        try:
            await before_first.wait()
            yield b"data: first\n\n"
            await before_second.wait()
            yield b"data: second\n\n"
        finally:
            closed.set()

    events = _with_sse_keepalive(routed_stream(), 0.05)  # above the ~16 ms clock step on Windows
    assert await asyncio.wait_for(anext(events), 1) == b": keepalive\n\n"
    before_first.set()
    assert await asyncio.wait_for(anext(events), 1) == b"data: first\n\n"
    assert await asyncio.wait_for(anext(events), 1) == b": keepalive\n\n"
    before_second.set()
    assert await asyncio.wait_for(anext(events), 1) == b"data: second\n\n"
    assert [e async for e in events] == []
    assert calls == ["one submit"] and closed.is_set()


async def test_disconnect_closes_single_upstream():
    closed = asyncio.Event()
    invoked = []

    async def routed_stream():
        invoked.append(1)
        try:
            await asyncio.Event().wait()
            yield b"data: unreachable\n\n"
        finally:
            closed.set()

    events = _with_sse_keepalive(routed_stream(), 0.01)
    assert await asyncio.wait_for(anext(events), 1) == b": keepalive\n\n"
    await asyncio.wait_for(events.aclose(), 1)
    assert closed.is_set()
    assert invoked == [1]



async def _failing_browser(tmp_path, submitted, *, after_send):
    from muse2api.config import Settings
    from muse2api.drivers.browser.driver import BrowserDriver
    from muse2api.errors import UpstreamTimeout

    browser = BrowserDriver(Settings(_env_file=None, data_dir=tmp_path))

    async def begin(account, req):
        if not after_send:
            raise UpstreamTimeout("muse.ai page did not become ready")
        submitted.append(account.id)
        return object(), {}

    async def poll(*args):
        if True:
            raise UpstreamTimeout("no first token")
        yield ""

    async def finish(*args, **kwargs):
        pass

    browser._begin_chat = begin
    browser._poll_reply = poll
    browser._finish_stream = finish
    return browser


def test_preflight_remains_retryable_but_post_send_no_second_account(client, auth, admin, monkeypatch, tmp_path):
    from muse2api.errors import UpstreamTimeout

    for i in range(4):
        assert client.post("/admin/accounts", headers=admin, json={
            "label": str(i), "cookies": {"hatch_sess": f"test-{i}", "hatch_native_auth_device": "test"}
        }).is_success
    svc = client.app.state.services
    route = "/v1/chat/completions"
    payload = {"messages": [{"role": "user", "content": "hello"}]}
    accounts = []

    async def preflight(account, req):
        accounts.append(account.id)
        if len(accounts) == 1:
            raise UpstreamTimeout("muse.ai page did not become ready")
        return "ready"

    monkeypatch.setattr(svc.driver, "chat_complete", preflight)
    assert client.post(route, headers=auth, json=payload).is_success
    assert len(accounts) == len(set(accounts)) == 2

    submitted = []
    browser = asyncio.run(_failing_browser(tmp_path, submitted, after_send=True))
    monkeypatch.setattr(svc.driver, "chat_complete", browser.chat_complete)
    monkeypatch.setattr(svc.driver, "chat_stream", browser.chat_stream)
    failed = client.post(route, headers=auth, json=payload)
    assert failed.status_code == 504 and len(submitted) == 1
    failed = client.post(route, headers={**auth, "X-Muse-SSE-Keepalive": "1"},
                         json={**payload, "stream": True})
    assert failed.is_success and "no first token" in failed.text
    assert len(submitted) == 2  # One attempt per independent client request.
