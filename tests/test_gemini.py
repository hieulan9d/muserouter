"""Gemini driver: markdown conversion, send safety, and provider routing (no live traffic)."""

from __future__ import annotations

import base64
import io
import json
import time
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from muse2api.accounts.model import Account
from muse2api.api.routes.videos import _check_gemini
from muse2api.api.schemas import VideoCreateRequest
from muse2api.app import create_app
from muse2api.auth.keys import KeyStore
from muse2api.config import Settings
from muse2api.core.media_refs import _run, inspect_video
from muse2api.core.video_trim import trim_ready, trim_video
from muse2api.drivers.base import ChatRequest, InputImage, MediaResult, VideoRequest
from muse2api.drivers.browser.cdp import CDPError
from muse2api.drivers.gemini import driver as gd
from muse2api.drivers.gemini import page
from muse2api.drivers.gemini.markdown import reply_to_markdown
from muse2api.drivers.mock import MockDriver
from muse2api.errors import (
    FeatureNotImplemented,
    InvalidRequest,
    UpstreamAuthError,
    UpstreamError,
    UpstreamQuotaError,
    UpstreamRefused,
    UpstreamTimeout,
)

_png = io.BytesIO()
Image.new("RGB", (8, 8), "red").save(_png, "PNG")
PNG = base64.b64encode(_png.getvalue()).decode()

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

    async def read_quota(self, account: Account) -> dict[str, Any]:
        return {"used": 10, "week_used": 1, "resets_at": None, "week_resets_at": None,
                "overage": False, "video_locked": False}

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


def test_priority_decides_which_account_serves(gemini: TestClient, admin):
    url = "/admin/gemini/accounts"
    a, b = (gemini.post(url, headers=admin, json={"profile": p}).json()["account"]["id"] for p in ("g1", "g2"))

    def served() -> set[str]:
        replies = [_chat(gemini, admin, "gemini-web").json() for _ in range(4)]
        return {r["choices"][0]["message"]["content"].removeprefix("gemini:") for r in replies}

    def patch(acc: str, **body: Any) -> int:
        return gemini.patch(f"{url}/{acc}", headers=admin, json=body).status_code

    assert served() == {a, b}  # equal by default: they take turns
    assert patch(b, priority=1) == 200
    assert served() == {b}
    patch(b, label="renamed")
    assert {x["id"]: x["priority"] for x in gemini.get(url, headers=admin).json()["data"]} == {a: 3, b: 1}
    patch(b, enabled=False)
    assert served() == {a}  # the lower tier steps in
    for bad in (0, 6):
        assert patch(a, priority=bad) in (400, 422)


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

        shown = 0

        async def evaluate(self, js: str) -> int:
            if js != page.ATTACHED:
                return 0
            self.shown += 1  # one more preview each time it is asked
            return self.shown - 1

    tab = Tab()
    await gd.GeminiDriver(settings)._attach(tab, [InputImage(b"x"), InputImage(b"y")])  # type: ignore[arg-type]
    assert tab.shown == 3  # an empty or partial preview is not the end of the upload
    assert seen == [b"x", b"y"]


# ---- video ----
class VideoTab:
    """``states`` are the snapshots after sending; ``over`` replaces answers of the page."""

    def __init__(self, *states: Any, **over: Any) -> None:
        self.states, self.clicks, self.moves, self.ratio = list(states), 0, 0, ""
        self.items: list[Any] = [[5, 5], "ok"]
        self.on = True
        self.slow = 0  # how often choosing the ratio does nothing
        self.intro = ["closed", "none"]
        self.__dict__.update(over)

    async def send(self, method: str, params: dict[str, Any] | None = None, **_: Any) -> dict[str, Any]:
        self.moves += method == "Input.dispatchMouseEvent"
        return {"cookies": [{"name": "SID", "value": "secret"}]}

    async def evaluate(self, js: str, **_: Any) -> Any:
        fixed = {page.PAGE: {"url": page.HOME, "editor": True, "files": True, "account": True},
                 page.OPEN_TOOLS: True, page.HAS_SEND: True, page.VIDEO_ON: self.on,
                 "navigator.userAgent": "UA", "location.href": "https://gemini.google.com/app/ab?hl=vi"}
        if js in fixed:
            return fixed[js]
        if js in (page.VIDEO_ITEM, page.VIDEO_INTRO):
            answers = self.items if js == page.VIDEO_ITEM else self.intro
            return answers.pop(0) if len(answers) > 1 else answers[0]
        if js == page.SEND:
            self.clicks += 1
            return "clicked"
        if js == page.VIDEO_STATE:
            st = self.states.pop(0) if len(self.states) > 1 else self.states[0]
            if isinstance(st, Exception):
                raise st
            return st
        if "menuitemradio" in js:
            if self.slow:
                self.slow -= 1
                return "Tỷ lệ khung hình, (16:9)"
            self.ratio = "9:16" if '"9:16"' in js else "16:9"
            return f"Tỷ lệ khung hình, ({self.ratio})"
        assert "setText" in js
        self.prompt_js = js
        return json.loads(js.split("const text = ", 1)[1].split(";\n", 1)[0])


def vstate(src: str = "", text: str = "", *, complete: bool = False, notice: str = "") -> dict[str, Any]:
    return {"url": "https://gemini.google.com/app/ab?hl=vi", "src": src, "text": text,
            "complete": complete, "notice": notice}


READY = vstate("https://video.test/a")


@pytest.fixture
def video(settings: Settings, monkeypatch: pytest.MonkeyPatch):
    for name in ("POLL_INTERVAL", "SETTLE", "VIDEO_POLL"):
        monkeypatch.setattr(gd, name, 0)
    monkeypatch.setattr(gd, "SEND_WAIT", 0.3)

    def start(tab: VideoTab, **req: Any):
        drv = gd.GeminiDriver(settings)

        async def open_tab(_: Account) -> tuple[Any, Any, str]:
            return object(), tab, "t"

        async def close_tab(*_: Any) -> None:
            tab.closed = True  # type: ignore[attr-defined]

        async def download(_: Any, src: str) -> tuple[bytes, str]:
            return src.encode(), "video/mp4"

        monkeypatch.setattr(drv, "_open_tab", open_tab)
        monkeypatch.setattr(drv, "_close_tab", close_tab)
        monkeypatch.setattr(drv, "_download", req.pop("download", download))
        return drv.generate_video(Account(id="g"), VideoRequest(**{"prompt": "hello", "model": "gemini-video", **req}))

    return start


async def test_video_is_made_in_the_asked_ratio(video):
    tab, progress = VideoTab(vstate(text="Tôi đang tạo video"), READY), []
    result = await video(tab, size="9:16", on_progress=progress.append)
    assert (result.data, result.kind, tab.ratio, tab.clicks) == (b"https://video.test/a", "video", "9:16", 1)
    assert tab.moves == 2  # the submenu needs a real pointer
    assert progress == [10, 10]
    assert tab.closed  # type: ignore[attr-defined]


async def test_video_ratio_is_chosen_again_on_a_slow_page(video):
    tab = VideoTab(READY, slow=2)
    await video(tab, size="9:16")
    assert (tab.ratio, tab.slow, tab.clicks) == ("9:16", 0, 1)
    tab = VideoTab(READY, slow=10**9)
    with pytest.raises(UpstreamError, match="could not select 9:16"):
        await video(tab, size="9:16")
    assert tab.clicks == 0


@pytest.mark.parametrize(("over", "error", "code"), [
    ({"items": ["locked"]}, UpstreamQuotaError, "upstream_quota_exhausted"),
    ({"items": [None]}, UpstreamError, "media_preflight_connection"),
    ({"intro": ["consent"]}, UpstreamError, "media_preflight_connection"),
    ({"on": False}, UpstreamError, "media_preflight_connection"),
])
async def test_video_failure_before_sending_may_use_another_account(video, over, error, code):
    tab = VideoTab(READY, **over)
    with pytest.raises(error) as err:
        await video(tab)
    assert (tab.clicks, err.value.code, err.value.retryable) == (0, code, True)


@pytest.mark.parametrize(("answer", "error", "code"), [
    (vstate(text="Tôi không thể tạo video này", complete=True), UpstreamRefused, "video_not_generated"),
    (CDPError("gone"), UpstreamTimeout, "media_submission_unknown"),
])
async def test_video_is_never_asked_for_twice(video, answer, error, code):
    tab = VideoTab(answer)
    with pytest.raises(error) as err:
        await video(tab)
    assert (tab.clicks, err.value.code, err.value.retryable) == (1, code, False)


async def test_video_quota_and_timeout_after_sending(video):
    with pytest.raises(UpstreamQuotaError):
        await video(VideoTab(vstate(text="Bạn đã đạt đến giới hạn tạo video", complete=True)))
    with pytest.raises(UpstreamTimeout, match="https://gemini.google.com/app/ab ") as err:
        await video(VideoTab(vstate()), timeout=-1)
    assert not err.value.retryable


async def test_video_download_failure_names_the_chat_and_hides_the_address(video, monkeypatch):
    calls = []

    async def broken(_: Any, src: str) -> tuple[bytes, str]:
        calls.append(src)
        raise httpx.ConnectError(f"failed {src}?token=secret")

    async def no_sleep(_: float) -> None:
        pass

    monkeypatch.setattr(gd.asyncio, "sleep", no_sleep)
    tab = VideoTab(READY)
    with pytest.raises(UpstreamError, match="https://gemini.google.com/app/ab$") as err:
        await video(tab, download=broken)
    assert (len(calls), tab.clicks, err.value.retryable) == (3, 1, False)
    assert "secret" not in str(err.value)


async def test_download_follows_redirects_and_rejects_a_web_page(settings: Settings, monkeypatch):
    seen = []

    def answer(req: httpx.Request) -> httpx.Response:
        seen.append((req.url.host, req.headers["cookie"]))
        if req.url.host == "a.test":
            return httpx.Response(302, headers={"location": "https://b.test/v"})
        kind = "text/html" if req.url.path == "/login" else "video/mp4"
        return httpx.Response(200, headers={"content-type": kind}, content=b"mp4")

    real = httpx.AsyncClient
    monkeypatch.setattr(gd.httpx, "AsyncClient", lambda **_: real(transport=httpx.MockTransport(answer)))
    drv = gd.GeminiDriver(settings)
    assert await drv._download(VideoTab(), "https://a.test/v") == (b"mp4", "video/mp4")  # type: ignore[arg-type]
    assert seen == [("a.test", "SID=secret"), ("b.test", "SID=secret")]
    for bad in ("https://b.test/login", "http://b.test/v", "blob:x"):
        with pytest.raises(UpstreamError):
            await drv._download(VideoTab(), bad)  # type: ignore[arg-type]


def test_video_api(gemini: TestClient, auth, admin, monkeypatch):
    got: list[VideoRequest] = []

    async def generate(_: Any, account: Account, req: VideoRequest) -> MediaResult:
        got.append(req)
        return MediaResult(data=b"mp4", mime="video/mp4", kind="video")

    monkeypatch.setattr(FakeGemini, "generate_video", generate)
    gemini.post("/admin/gemini/accounts", headers=admin, json={"profile": "g1"})

    def ask(key: dict[str, str], **body: Any):
        return gemini.post("/v1/videos", headers=key, json={"model": "gemini-video", "prompt": "a cat", **body})

    assert ask(auth).status_code == 403
    for bad in ({"duration": 11}, {"seconds": 0}, {"prompt": "video dài 30 giây"}, {"size": "1:1"}, {"aspect_ratio": "21:9"},
                {"reference_audios": ["data:audio/wav;base64,AA=="]}):
        assert ask(admin, **bad).status_code == 400
    assert ask(admin, model="gemini-video-2").status_code == 400
    assert _chat(gemini, admin, "gemini-video").status_code == 400
    assert not got

    job = ask(admin, size="9:16", seconds=4, image="data:image/png;base64," + PNG).json()
    for _ in range(100):
        job = gemini.get(f"/v1/videos/{job['id']}", headers=admin).json()
        if job["status"] not in ("queued", "running"):
            break
        time.sleep(0.02)
    assert job["status"] == "succeeded", job
    assert (got[0].size, got[0].duration, got[0].first_frame is not None) == ("9:16", 4, True)
    assert (job["result"]["requested_duration"], job["result"]["duration_match"]) == (4, None)  # not a real MP4
    assert gemini.get(job["result"]["url"], headers=admin).content == b"mp4"


@pytest.mark.parametrize(("body", "seconds"), [
    ({"prompt": "a cat"}, None), ({"prompt": "a cat", "duration": 1}, 1), ({"prompt": "a cat", "seconds": 10}, 10),
    ({"prompt": "Tạo video dài 5 giây, con mèo"}, 5), ({"prompt": "Tạo video dài 5 giây", "duration": 5}, 5),
])
def test_gemini_length_comes_from_the_field_or_the_prompt(body, seconds):
    checked = _check_gemini(VideoCreateRequest(**body))
    assert (checked.duration, checked.seconds) == (seconds, None)


def test_gemini_length_conflict_is_refused():
    with pytest.raises(InvalidRequest) as err:
        _check_gemini(VideoCreateRequest(prompt="Tạo video dài 5 giây", duration=3))
    assert err.value.code == "duration_conflict"


async def test_shorter_video_is_cut_and_ten_seconds_is_left_alone(video, monkeypatch):
    monkeypatch.setattr(gd, "trim_ready", lambda: True)
    monkeypatch.setattr(gd, "trim_video", lambda data, seconds: b"cut %d" % seconds)
    for seconds, data in ((3, b"cut 3"), (10, b"https://video.test/a"), (None, b"https://video.test/a")):
        tab = VideoTab(READY)
        assert (await video(tab, duration=seconds, prompt="hello" if seconds != 3 else "")).data == data
        assert ("first 3 seconds" in tab.prompt_js) == (seconds == 3)
    monkeypatch.setattr(gd, "trim_ready", lambda: False)
    tab = VideoTab(READY)
    with pytest.raises(FeatureNotImplemented):
        await video(tab, duration=3)
    assert tab.clicks == 0


@pytest.mark.skipif(not trim_ready(), reason="ffmpeg is not installed")
@pytest.mark.parametrize("audio", [True, False])
async def test_trim_is_exact(tmp_path: Path, audio):
    source = tmp_path / "in.mp4"
    _run("ffmpeg", ["-f", "lavfi", "-i", "testsrc=size=64x64:rate=24:duration=4",
                    *(["-f", "lavfi", "-i", "sine=duration=4", "-c:a", "aac"] if audio else []),
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", str(source)])
    for seconds in (1, 3):
        info = await inspect_video(trim_video(source.read_bytes(), seconds))
        assert abs(info["duration"] - seconds) < 0.05
    assert trim_video(b"not a video", 2) == b"not a video"


def test_account_test_buttons_use_the_named_account(gemini: TestClient, auth, admin, monkeypatch):
    made: list[tuple[str, int | None, str]] = []

    async def generate(_: Any, account: Account, req: VideoRequest) -> MediaResult:
        made.append((account.id, req.duration, req.model))
        return MediaResult(data=b"mp4", mime="video/mp4", kind="video")

    async def refuse(*_: Any) -> str:
        raise UpstreamAuthError("not signed in")

    monkeypatch.setattr(FakeGemini, "generate_video", generate)
    ids = [gemini.post("/admin/gemini/accounts", headers=admin, json={"profile": p}).json()["account"]["id"]
           for p in ("g1", "g2")]
    for acc in ids:
        path = f"/admin/gemini/accounts/{acc}"
        assert gemini.post(f"{path}/test-chat", headers=admin).json()["reply"] == f"gemini:{acc}"
        task_id = gemini.post(f"{path}/test-video", headers=admin).json()["task_id"]
        for _ in range(100):
            job = gemini.get(f"/v1/videos/{task_id}", headers=admin).json()
            if job["status"] not in ("queued", "running"):
                break
            time.sleep(0.02)
        assert job["status"] == "succeeded", job
        for kind in ("test-chat", "test-video"):
            assert gemini.post(f"{path}/{kind}", headers=auth).status_code in (401, 403)
    assert made == [(acc, 3, "gemini-video") for acc in ids]

    monkeypatch.setattr(FakeGemini, "chat_complete", refuse)  # no failover to the other account
    assert gemini.post(f"/admin/gemini/accounts/{ids[0]}/test-chat", headers=admin).status_code >= 400
    status = {a["id"]: a["status"] for a in gemini.get("/admin/gemini/accounts", headers=admin).json()["data"]}
    assert status == {ids[0]: "invalid", ids[1]: "active"}
    assert gemini.post("/admin/gemini/accounts/nope/test-video", headers=admin).status_code == 404


def test_a_key_can_be_allowed_to_use_gemini(gemini: TestClient, admin):
    gemini.post("/admin/gemini/accounts", headers=admin, json={"profile": "g1"})
    made = gemini.post("/admin/keys", headers=admin, json={"name": "app", "gemini": True}).json()
    key, path = {"Authorization": f"Bearer {made['api_key']}"}, f"/admin/keys/{made['key']['id']}"

    def sees() -> bool:
        return "gemini-web" in [m["id"] for m in gemini.get("/v1/models", headers=key).json()["data"]]

    assert sees()
    assert _chat(gemini, key, "gemini-web").status_code == 200
    video = {"model": "gemini-video", "prompt": "a cat", "duration": 11}
    assert gemini.post("/v1/videos", headers=key, json=video).status_code == 400  # past the permission
    assert gemini.get("/admin/gemini/accounts", headers=key).status_code in (401, 403)

    assert gemini.patch(path, headers=admin, json={"name": "renamed"}).json()["key"]["gemini"] is True
    assert gemini.patch(path, headers=admin, json={"gemini": False}).json()["key"]["gemini"] is False
    assert not sees()
    assert _chat(gemini, key, "gemini-web").status_code == 403
    assert gemini.post("/v1/videos", headers=key, json=video).status_code == 403


async def test_gemini_permission_is_stored_and_off_for_older_keys(tmp_path: Path):
    path = tmp_path / "keys.json"
    store = KeyStore(path)
    allowed, _ = await store.create("a", gemini=True)
    old, _ = await store.create("b")
    rows = json.loads(path.read_text(encoding="utf-8"))
    for row in rows:
        if row["id"] == old.id:
            del row["gemini"]
    path.write_text(json.dumps(rows), encoding="utf-8")
    again = KeyStore(path)
    await again.load()
    assert {k.id: k.gemini for k in again.all()} == {allowed.id: True, old.id: False}
