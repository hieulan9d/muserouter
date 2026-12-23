"""Gemini driver: markdown conversion, send safety, and provider routing (no live traffic)."""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from muse2api.accounts.model import Account
from muse2api.app import create_app
from muse2api.config import Settings
from muse2api.drivers.base import ChatRequest, InputImage
from muse2api.drivers.browser.cdp import CDPError
from muse2api.drivers.gemini import driver as gd
from muse2api.drivers.gemini import page
from muse2api.drivers.gemini.markdown import reply_to_markdown
from muse2api.drivers.mock import MockDriver
from muse2api.errors import (
    UpstreamAuthError,
    UpstreamError,
    UpstreamQuotaError,
    UpstreamTimeout,
)

# Trimmed from a real reply (2026-12-23).
REPLY = """<div class="markdown"><ol start="1"><li><p>Chạy <code>print("hi")</code> với <b>đậm</b>, xem <response-element><link-block><a href="https://www.python.org">Python.org</a></link-block></response-element>.</p></li>
<li><response-element><code-block><div class="code-block"><div class="code-block-decoration header-formatted">
<span>Python</span><div class="buttons"><gem-icon-button><button>Sao chép</button></gem-icon-button></div></div>
<pre><code class="code-container language-python"><span>def</span> f(x):
    <span>return</span> "&lt;a&gt; &amp; b"
</code></pre></div></code-block></response-element></li>
<li><div class="table-block-component"><response-element><table-block><div class="table-content"><table>
<thead><tr><th><span>Tên</span></th><th><span>Tuổi</span></th></tr></thead>
<tbody><tr><td><span>An</span></td><td><span>24</span></td></tr></tbody></table></div>
<div class="table-footer">Xuất</div></table-block></response-element></div></li>
<li><p>Có <span class="math-inline" data-math="E=mc^2"><span class="katex">E=mc2</span></span>:</p>
<div><div class="math-block" data-math="\\int e^{-x^2}\\,dx"><span class="katex">junk</span></div></div></li></ol></div>"""


def test_reply_to_markdown_keeps_code_table_links_and_math():
    md = reply_to_markdown(REPLY)
    assert "[Python.org](https://www.python.org)" in md
    assert '```python\n   def f(x):\n       return "<a> & b"\n   ```' in md
    assert "| Tên | Tuổi |" in md
    assert "| An | 24 |" in md
    assert "$E=mc^2$" in md
    assert "$$\\int e^{-x^2}\\,dx$$" in md
    for junk in ("Sao chép", "Xuất", "junk", "E=mc2", "Python\n"):
        assert junk not in md


def test_raw_newline_in_a_paragraph_is_a_line_break():
    assert reply_to_markdown("<div>\n<p>một,\n<b>hai</b>\nba</p>\n<p>bốn</p></div>") == "một,\n**hai**\nba\n\nbốn"


class FakeTab:
    """Answers the driver's page scripts; ``states`` is the sequence of reply snapshots."""

    def __init__(self, states: list[Any], **over: Any) -> None:
        self.states = states
        self.page = {"url": page.HOME, "editor": True, "files": True, "account": True}
        self.held: str | None = None
        self.mode = "ok"
        self.clicks = 0
        self.mode_js = ""
        self.__dict__.update(over)

    async def evaluate(self, js: str, **_: Any) -> Any:
        if js == page.PAGE:
            return self.page
        if js == page.HAS_SEND:
            return True
        if js == page.SEND:
            self.clicks += 1
            return "clicked"
        if js == page.STATE:
            st = self.states.pop(0) if len(self.states) > 1 else self.states[0]
            if isinstance(st, Exception):
                raise st
            return st
        if "gem-menu-item" in js:
            self.mode_js = js
            return self.mode
        assert "setText" in js
        return "hello" if self.held is None else self.held


def state(html: str = "", *, complete: bool = False, stopping: bool = True, notice: str = "") -> dict[str, Any]:
    return {"url": "", "asked": 1, "html": html, "complete": complete,
            "stopping": stopping, "notice": notice}


@pytest.fixture
def run(settings: Settings, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(gd, "POLL_INTERVAL", 0)
    monkeypatch.setattr(gd, "SIGN_IN_GRACE", 0)
    monkeypatch.setattr(gd, "SETTLE", 0)
    closed: list[bool] = []

    def start(tab: FakeTab, *, stream: bool = False, **req: Any):
        drv = gd.GeminiDriver(settings)

        async def open_tab(_: Account) -> tuple[Any, Any, str]:
            return None, tab, "t"

        async def close_tab(*_: Any) -> None:
            closed.append(True)

        monkeypatch.setattr(drv, "_open_tab", open_tab)
        monkeypatch.setattr(drv, "_close_tab", close_tab)
        request = ChatRequest(**{"prompt": "hello", "model": "gemini-web", **req})
        acc = Account(id="g")
        return drv.chat_stream(acc, request) if stream else drv.chat_complete(acc, request)

    start.closed = closed  # type: ignore[attr-defined]
    return start


async def test_complete_returns_final_snapshot_and_closes_the_tab(run):
    tab = FakeTab([state(), state("<p>Xin</p>"), state("<p>Xin chào</p>", stopping=False),
                   state("<p>Xin chào bạn</p>", complete=True, stopping=False)])
    # The stop button vanishes before the text is fully shown; that alone is not the end.
    assert await run(tab) == "Xin chào bạn"
    assert run.closed == [True]
    assert page.MODES["gemini-web"] in tab.mode_js


async def test_stream_deltas_join_to_the_reply(run):
    tab = FakeTab([state("<p>a</p>"), state("<p>a b</p>"), state("<p>a b c</p>", complete=True)])
    assert "".join([d async for d in run(tab, stream=True)]) == "a b c"


async def test_reply_mentioning_a_limit_is_an_ordinary_reply(run):
    tab = FakeTab([state("<p>The speed limit, quota, giới hạn</p>", complete=True)])
    assert await run(tab) == "The speed limit, quota, giới hạn"


async def test_prompt_mismatch_is_never_sent(run):
    tab = FakeTab([state()], held="hellohello")
    with pytest.raises(UpstreamError) as err:
        await run(tab)
    assert tab.clicks == 0
    assert err.value.retryable


@pytest.mark.parametrize("failure", [
    [CDPError("gone")], [state(complete=True)],
])
async def test_failure_after_sending_is_not_retried(run, failure):
    tab = FakeTab(failure)
    with pytest.raises(UpstreamError) as err:
        await run(tab)
    assert tab.clicks == 1
    assert not err.value.retryable
    assert run.closed == [True]


async def test_first_token_timeout_reports_what_the_page_shows(run):
    with pytest.raises(UpstreamTimeout, match="Something went wrong") as err:
        await run(FakeTab([state(notice="Something went wrong")]), first_token_timeout=-1)
    assert not err.value.retryable


async def test_limit_notice_is_a_quota_error(run):
    with pytest.raises(UpstreamQuotaError) as err:
        await run(FakeTab([state(notice="Bạn đã đạt đến hạn mức")]))
    assert err.value.retryable


@pytest.mark.parametrize("found", [
    {"url": "https://accounts.google.com/v3/signin"},
    {"url": page.HOME, "editor": True, "account": False},
])
async def test_signed_out(run, found):
    tab = FakeTab([state()], page=found)
    with pytest.raises(UpstreamAuthError):
        await run(tab)
    assert tab.clicks == 0


async def test_captcha_stops_before_sending(run):
    tab = FakeTab([state()], page={"url": "https://www.google.com/sorry/index"})
    with pytest.raises(UpstreamError) as err:
        await run(tab)
    assert (err.value.code, tab.clicks) == ("captcha_required", 0)


async def test_missing_mode_fails_only_for_an_explicit_mode(run):
    done = state("<p>ok</p>", complete=True)
    assert await run(FakeTab([done], mode="no-button")) == "ok"
    with pytest.raises(UpstreamError, match="not offered"):
        await run(FakeTab([done], mode="no-mode"), model="gemini-web-thinking")


class FakeGemini(gd.GeminiDriver):
    opened: list[str]

    async def open_window(self, account: Account) -> str:
        self.opened.append(account.id)
        return ""

    async def check(self, account: Account) -> None:
        if account.label.startswith("out"):
            raise UpstreamAuthError("not signed in")

    async def close_window(self, account: Account) -> None:
        self.opened.remove(account.id)

    async def chat_stream(self, account: Account, req: ChatRequest) -> AsyncIterator[str]:
        yield f"gemini:{account.id}"

    async def chat_complete(self, account: Account, req: ChatRequest) -> str:
        return f"gemini:{account.id}"


@pytest.fixture
def gemini(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setattr("muse2api.services.gemini.GeminiDriver", FakeGemini)
    monkeypatch.setattr(FakeGemini, "opened", [], raising=False)
    settings = Settings(_env_file=None, data_dir=tmp_path, api_key="test-key", admin_key="admin-key",  # type: ignore[call-arg]
                        driver="mock", gemini_enabled=True)
    with TestClient(create_app(settings, MockDriver(delay=0))) as c:
        yield c


def _chat(client: TestClient, key: dict[str, str], model: str, path: str = "chat/completions"):
    body = {"messages": [{"role": "user", "content": "hi"}]} if "chat" in path else {"input": "hi"}
    return client.post(f"/v1/{path}", headers=key, json={"model": model, **body})


@pytest.mark.parametrize("path", ["chat/completions", "responses"])
def test_only_the_admin_key_reaches_gemini(gemini: TestClient, auth, admin, path: str):
    assert _chat(gemini, admin, "gemini-web", path).status_code == 503  # no account yet
    acc = gemini.post("/admin/gemini/accounts", headers=admin, json={"profile": "g1"}).json()["account"]
    assert f"gemini:{acc['id']}" in _chat(gemini, admin, "gemini-web", path).text

    customer = gemini.post("/admin/keys", headers=admin, json={"name": "customer"}).json()
    for key in (auth, {"Authorization": f"Bearer {customer['api_key']}"}):
        for model in page.MODES:
            r = _chat(gemini, key, model, path)
            assert (r.status_code, r.json()["error"]["code"]) == (403, "model_not_allowed")
        assert "gemini" not in gemini.get("/v1/models", headers=key).text
    assert set(page.MODES) <= {m["id"] for m in gemini.get("/v1/models", headers=admin).json()["data"]}


def test_muse_is_untouched_by_gemini_accounts(gemini: TestClient, auth, admin):
    gemini.post("/admin/gemini/accounts", headers=admin, json={})
    for key in (auth, admin):
        r = _chat(gemini, key, "muse-chat")
        assert r.status_code == 200
        assert "gemini:" not in r.text
    assert gemini.get("/admin/accounts", headers=admin).json()["data"] == []


def test_gemini_disabled(client: TestClient, auth, admin):
    assert _chat(client, auth, "gemini-web").status_code == 403
    assert _chat(client, admin, "gemini-web").status_code == 501
    assert client.get("/admin/gemini/accounts", headers=admin).status_code == 501
    assert "gemini" not in client.get("/v1/models", headers=admin).text
    assert _chat(client, admin, "gemini-web-typo").status_code == 400


def test_admin_manages_gemini_accounts(gemini: TestClient, auth, admin):
    url = "/admin/gemini/accounts"
    assert gemini.get(url, headers=auth).status_code == 401
    first = gemini.post(url, headers=admin, json={"profile": "g1"}).json()["account"]
    second = gemini.post(url, headers=admin, json={}).json()["account"]
    assert first["meta"] == {"profile": "g1", "cdp_port": 19310}
    assert second["meta"] == {"profile": second["id"], "cdp_port": 19311, "signed_in": False}
    for bad in ("g1", "../x"):
        assert gemini.post(url, headers=admin, json={"profile": bad}).status_code == 400
    assert gemini.post(f"{url}/{first['id']}/open", headers=admin).status_code == 200
    assert FakeGemini.opened == [first["id"], second["id"], first["id"]]
    assert gemini.post(f"{url}/{first['id']}/reset", headers=admin).status_code == 200
    assert gemini.delete(f"{url}/{second['id']}", headers=admin).status_code == 200
    assert [a["id"] for a in gemini.get(url, headers=admin).json()["data"]] == [first["id"]]
    assert second["id"] not in FakeGemini.opened  # its window is closed, its port free again
    assert gemini.post(url, headers=admin, json={}).json()["account"]["meta"]["cdp_port"] == 19311


def test_new_profile_serves_only_after_sign_in(gemini: TestClient, admin):
    url = "/admin/gemini/accounts"
    acc = gemini.post(url, headers=admin, json={"label": "out"}).json()["account"]
    one = f"{url}/{acc['id']}"
    assert _chat(gemini, admin, "gemini-web").status_code == 503
    r = gemini.post(f"{one}/check", headers=admin).json()
    assert (r["signed_in"], r["account"]["status"], r["account"]["enabled"]) == (False, "invalid", False)

    assert gemini.patch(one, headers=admin, json={"label": "in"}).json()["account"]["label"] == "in"
    r = gemini.post(f"{one}/check", headers=admin).json()
    assert (r["signed_in"], r["account"]["status"], r["account"]["enabled"]) == (True, "active", True)
    assert _chat(gemini, admin, "gemini-web").status_code == 200

    # A later check does not switch an account back on that the admin switched off.
    gemini.patch(one, headers=admin, json={"enabled": False})
    assert gemini.post(f"{one}/check", headers=admin).json()["account"]["enabled"] is False
    assert _chat(gemini, admin, "gemini-web").status_code == 503


def test_dashboard_is_told_whether_gemini_is_on(gemini: TestClient, client: TestClient, admin):
    assert gemini.get("/admin/status", headers=admin).json()["features"]["gemini_enabled"] is True
    assert client.get("/admin/status", headers=admin).json()["features"]["gemini_enabled"] is False


def test_profiles_dir(settings: Settings, tmp_path: Path):
    assert gd.GeminiDriver(settings)._profiles_dir == (settings.data_dir / "gemini-profiles").resolve()
    other = settings.model_copy(update={"gemini_profiles_dir": tmp_path / "p"})
    assert gd.GeminiDriver(other)._profiles_dir == (tmp_path / "p").resolve()


async def test_attach_waits_for_the_upload(settings: Settings):
    seen: list[Any] = []

    class Tab:
        async def send(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
            if method == "DOM.setFileInputFiles":
                seen.extend(Path(f).read_bytes() for f in params["files"])  # noqa: ASYNC240 - tiny temp files
            return {"root": {"nodeId": 1}, "nodeId": 2}

        async def evaluate(self, js: str) -> bool:
            return js == page.ATTACHED

    await gd.GeminiDriver(settings)._attach(Tab(), [InputImage(b"x"), InputImage(b"y")])  # type: ignore[arg-type]
    assert seen == [b"x", b"y"]
