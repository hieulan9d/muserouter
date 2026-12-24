"""gemini-image: the page steps, send safety, and the images API (no live traffic)."""

from __future__ import annotations

import base64
import io
import time
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from muse2api.accounts.model import Account, AccountStatus
from muse2api.config import Settings
from muse2api.drivers.base import ImageRequest, InputImage, MediaResult
from muse2api.drivers.browser.cdp import CDPError
from muse2api.drivers.gemini import driver as gd
from muse2api.drivers.gemini import page
from muse2api.errors import (
    UpstreamAuthError,
    UpstreamError,
    UpstreamQuotaError,
    UpstreamRefused,
    UpstreamTimeout,
)
from test_gemini import PNG, FakeGemini, VideoTab, gemini  # noqa: F401 - gemini is a fixture

DATA = base64.b64decode(PNG)
DATA_URL = "data:image/png;base64," + PNG
SRC = "https://lh3.googleusercontent.com/gg/abc=s1024-rj"


def istate(src: str = "", text: str = "", **over: Any) -> dict[str, Any]:
    return {"url": "https://gemini.google.com/app/ab?hl=vi", "src": src, "text": text, "notice": "",
            "pending": bool(src), "complete": False, "stopping": True, **over}


READY = istate(SRC, complete=True, stopping=False)


class ImageTab(VideoTab):
    def __init__(self, *states: Any, **over: Any) -> None:
        self.chip = True
        self.ratio_menu = True
        self.in_page: Any = PNG
        super().__init__(*states, **{"items": ["ok"], "intro": ["none"], **over})

    async def evaluate(self, js: str, **kw: Any) -> Any:
        if js == page.IMAGE_ITEM:
            return self.items.pop(0) if len(self.items) > 1 else self.items[0]
        if js == page.IMAGE_ON:
            return self.chip
        if js == page.IMAGE_STATE:
            js = page.VIDEO_STATE
        if "menuitemradio" in js:
            if not self.ratio_menu:
                return ""
            self.ratio = next(r for r in ("9:16", "16:9", "3:4", "1:1") if f'"{r}"' in js)
            return f"Tỷ lệ khung hình, ({self.ratio})"
        if "toDataURL" in js:  # a fetch would fail: the blob address is revoked
            if isinstance(self.in_page, Exception):
                raise self.in_page
            return self.in_page
        return await super().evaluate(js, **kw)


@pytest.fixture
def image(settings: Settings, monkeypatch: pytest.MonkeyPatch):
    for name in ("POLL_INTERVAL", "SETTLE", "VIDEO_POLL", "SETTLED_SECONDS"):
        monkeypatch.setattr(gd, name, 0)
    monkeypatch.setattr(gd, "SEND_WAIT", 0.3)
    monkeypatch.setattr(gd, "NOTICED_WAIT", 0.1)

    async def start(tab: ImageTab, download: Any = None, **req: Any) -> MediaResult:
        drv = gd.GeminiDriver(settings)
        tab.asked, tab.attached = [], []  # type: ignore[attr-defined]

        async def open_tab(_: Account) -> tuple[Any, Any, str]:
            return object(), tab, "t"

        async def close_tab(*_: Any) -> None:
            tab.closed = True  # type: ignore[attr-defined]

        async def attach(_: Any, images: list[InputImage]) -> None:
            tab.attached = images  # type: ignore[attr-defined]

        async def ok(_: Any, src: str, kind: str, limit: int) -> tuple[bytes, str]:
            tab.asked.append(src)  # type: ignore[attr-defined]
            if download:
                raise download
            return DATA, "image/png"

        monkeypatch.setattr(drv, "_open_tab", open_tab)
        monkeypatch.setattr(drv, "_close_tab", close_tab)
        monkeypatch.setattr(drv, "_attach", attach)
        monkeypatch.setattr(drv, "_download", ok)
        made = await drv.generate_image(Account(id="g"), ImageRequest(
            **{"prompt": "a cat", "model": "gemini-image", **req}))
        assert len(made) == 1
        return made[0]

    return start


async def test_image_is_made_once_in_full_size(image):
    tab, progress = ImageTab(istate(text="Đang tạo"), istate(pending=True, complete=True), READY), []
    refs = [InputImage(b"1", "image/png"), InputImage(b"2", "image/png")]
    made = await image(tab, size="9:16", reference_images=refs, on_progress=progress.append)
    assert (made.data, made.mime, made.width, made.height, made.kind) == (DATA, "image/png", 8, 8, "image")
    assert tab.asked == ["https://lh3.googleusercontent.com/gg/abc=s0"]
    assert (tab.clicks, tab.ratio, tab.attached, tab.closed) == (1, "9:16", refs, True)
    assert "a cat\\n\\nImage aspect ratio: 9:16." in tab.prompt_js
    assert progress[0] == 10


async def test_ratio_is_in_the_prompt_when_the_page_has_no_menu(image):
    tab = ImageTab(READY, ratio_menu=False)
    await image(tab, size="3:4")
    assert "3:4" in tab.prompt_js
    tab = ImageTab(READY)
    await image(tab)
    assert (tab.ratio, "ratio" in tab.prompt_js) == ("", False)


async def test_the_check_mark_proves_the_tool_when_the_chip_is_unknown(image):
    tab = ImageTab(READY, chip=False, items=["ok", "on"])
    await image(tab)
    assert tab.clicks == 1
    # Selected at first, but off again once the prompt is in: that click would send a plain chat.
    tab = ImageTab(READY, chip=False, items=["on", "ok"])
    with pytest.raises(UpstreamError, match="switched itself off") as err:
        await image(tab)
    assert (tab.clicks, err.value.acceptance) == (0, "not_created")


@pytest.mark.parametrize(("over", "error", "code"), [
    ({"items": ["locked"]}, UpstreamQuotaError, "upstream_quota_exhausted"),
    ({"items": [None]}, UpstreamError, "media_preflight_connection"),
    ({"intro": ["consent"]}, UpstreamError, "media_preflight_connection"),
    ({"chip": False}, UpstreamError, "media_preflight_connection"),
])
async def test_failure_before_sending_is_reported_as_not_created(image, over, error, code):
    tab = ImageTab(READY, **over)
    with pytest.raises(error) as err:
        await image(tab)
    assert (tab.clicks, err.value.code, err.value.retryable) == (0, code, True)
    assert err.value.to_body()["error"]["acceptance"] == "not_created"
    assert tab.closed


@pytest.mark.parametrize(("answer", "error", "code"), [
    (istate(text="Tôi không thể tạo hình ảnh này", complete=True), UpstreamRefused, "image_not_generated"),
    (CDPError("gone"), UpstreamTimeout, "media_submission_unknown"),
])
async def test_failure_after_sending_is_never_not_created(image, answer, error, code):
    tab = ImageTab(answer)
    with pytest.raises(error) as err:
        await image(tab)
    assert (tab.clicks, err.value.code, err.value.retryable) == (1, code, False)
    assert "acceptance" not in err.value.to_body()["error"]


@pytest.mark.parametrize("answer", [
    istate(text="Bạn đã đạt đến giới hạn tạo hình ảnh", complete=True),
    istate(notice="I can create more images tomorrow"),
])
async def test_quota_answer_blocks_images_only(image, answer):
    with pytest.raises(UpstreamQuotaError) as err:
        await image(ImageTab(answer))
    assert (err.value.image_only, err.value.video_only, err.value.acceptance) == (True, False, "not_created")


async def test_timeout_names_the_chat(image):
    with pytest.raises(UpstreamTimeout, match="https://gemini.google.com/app/ab ") as err:
        await image(ImageTab(istate()), timeout=-1)
    assert err.value.code == "media_submission_unknown"


async def test_image_is_read_in_the_page_when_it_cannot_be_downloaded(image, monkeypatch):
    tab = ImageTab(istate("blob:https://gemini.google.com/1", complete=True))
    assert (await image(tab)).data == DATA
    assert tab.asked == []
    broken = httpx.ConnectError("failed ?token=secret")
    tab = ImageTab(READY)
    assert (await image(tab, download=broken)).data == DATA
    assert tab.asked == ["https://lh3.googleusercontent.com/gg/abc=s0", SRC]

    async def no_sleep(_: float) -> None: ...

    monkeypatch.setattr(gd.asyncio, "sleep", no_sleep)
    for in_page in (CDPError("Failed to fetch"), "", base64.b64encode(b"<html>").decode()):
        tab = ImageTab(READY, in_page=in_page)
        with pytest.raises(UpstreamError, match="https://gemini.google.com/app/ab$") as err:
            await image(tab, download=broken)
        assert (tab.clicks, err.value.code, err.value.retryable) == (1, "media_download_failed", False)
        assert "secret" not in str(err.value)


def test_full_size_and_format():
    assert gd._full_size("https://lh3.googleusercontent.com/gg-dl/a_b-c") == "https://lh3.googleusercontent.com/gg-dl/a_b-c=s0"
    for other in ("blob:https://gemini.google.com/1", "https://googleusercontent.com.evil.test/a=s1"):
        assert gd._full_size(other) == other
    out = io.BytesIO()
    Image.new("RGB", (4, 2)).save(out, "BMP")  # a format the clients do not take
    made = gd._image_result(out.getvalue())
    assert (made.mime, made.data[:4], made.width, made.height) == ("image/png", b"\x89PNG", 4, 2)


# ---- API ----
def ask(client: TestClient, key: dict[str, str], idem: str = "", **body: Any) -> httpx.Response:
    return client.post("/v1/images/generations", headers={**key, **({"Idempotency-Key": idem} if idem else {})},
                       json={"model": "gemini-image", "prompt": "a cat", "async": True, **body})


def finish(client: TestClient, key: dict[str, str], job: dict[str, Any]) -> dict[str, Any]:
    for _ in range(200):
        job = client.get(f"/v1/images/generations/{job['id']}", headers=key).json()
        if job["status"] not in ("queued", "running"):
            return job
        time.sleep(0.02)
    raise AssertionError(job)


def error(response: httpx.Response) -> tuple[int, str, Any]:
    err = response.json()["error"]
    return response.status_code, err["code"], err.get("acceptance")


@pytest.fixture
def made(monkeypatch: pytest.MonkeyPatch) -> list[ImageRequest]:
    got: list[ImageRequest] = []

    async def generate(_: Any, account: Account, req: ImageRequest) -> list[MediaResult]:
        got.append(req)
        return [MediaResult(data=DATA, mime="image/png", kind="image", width=8, height=8)]

    monkeypatch.setattr(FakeGemini, "generate_image", generate)
    return got


def add_account(client: TestClient, admin: dict[str, str], profile: str = "g1") -> str:
    return client.post("/admin/gemini/accounts", headers=admin, json={"profile": profile}).json()["account"]["id"]


def test_image_job_has_the_shape_and_retry_key_of_muse_image(gemini: TestClient, admin, made):  # noqa: F811
    add_account(gemini, admin)
    # What the MuseViral web sends for muse-image, with the other model name.
    body = {"n": 1, "aspect_ratio": "9:16", "response_format": "url", "image": [DATA_URL, DATA_URL]}
    first = ask(gemini, admin, "k1", **body)
    assert first.status_code == 200
    job = finish(gemini, admin, first.json())
    muse = finish(gemini, admin, ask(gemini, admin, "k2", model="muse-image").json())
    assert set(job) == set(muse)
    assert (job["status"], job["object"], job["model"]) == ("succeeded", "image.task", "gemini-image")
    item = job["result"]["data"][0]
    assert set(item) - {"width", "height"} == set(muse["result"]["data"][0])
    assert (item["width"], item["height"]) == (8, 8)
    assert gemini.get(item["url"], headers=admin).content == DATA
    assert (made[0].size, [r.data for r in made[0].reference_images], made[0].n) == ("9:16", [DATA, DATA], 1)

    # The key gets the same job, also when the request would be refused by now.
    for account in gemini.get("/admin/gemini/accounts", headers=admin).json()["data"]:
        gemini.delete(f"/admin/gemini/accounts/{account['id']}", headers=admin)
    assert ask(gemini, admin, "k1", **body).json()["id"] == job["id"]
    looked = gemini.get("/v1/images/generations/by-key/current", headers={**admin, "Idempotency-Key": "k1"})
    assert looked.json()["id"] == job["id"]
    assert len(made) == 1
    # A key belongs to one model.
    assert error(ask(gemini, admin, "k2")) == (409, "idempotency_conflict", None)
    assert error(ask(gemini, admin, "k1", model="muse-image")) == (409, "idempotency_conflict", None)


@pytest.mark.parametrize(("body", "code"), [
    ({"n": 2}, "unsupported_batch"), ({"aspect_ratio": "5:7"}, "invalid_ratio"), ({"size": "1024x1024"}, "invalid_ratio"),
    ({"size": "1:1", "aspect_ratio": "9:16"}, "ratio_conflict"), ({"image": [DATA_URL] * 3}, "reference_limit"),
    ({"reference_images": [DATA_URL] * 3}, "reference_limit"), ({"image": "data:text/plain;base64,AA=="}, "invalid_reference"),
    ({"image": DATA_URL, "reference_images": [DATA_URL]}, "reference_conflict"), ({"prompt": "..."}, "incomplete_prompt"),
])
def test_what_gemini_cannot_do_is_refused_before_sending(gemini: TestClient, admin, made, body, code):  # noqa: F811
    add_account(gemini, admin)
    for extra in ({}, {"async": False}):
        assert error(ask(gemini, admin, "k", **body, **extra)) == (400, code, "not_created")
    assert made == []
    assert finish(gemini, admin, ask(gemini, admin, "k").json())["status"] == "succeeded"  # the key is still free


def test_reference_images_and_edits_and_sync(gemini: TestClient, admin, made):  # noqa: F811
    add_account(gemini, admin)
    r = ask(gemini, admin, **{"async": False}, response_format="b64_json", reference_images=[DATA_URL])
    assert base64.b64decode(r.json()["data"][0]["b64_json"]) == DATA
    form = {"model": "gemini-image", "prompt": "make it blue", "size": "1:1"}
    r = gemini.post("/v1/images/edits", headers=admin, data=form, files=[("image", ("a.png", DATA, "image/png"))])
    assert r.status_code == 200, r.text
    assert [(len(m.reference_images), m.size) for m in made] == [(1, None), (1, "1:1")]
    r = gemini.post("/v1/images/edits", headers=admin, data=form,
                    files=[("image", ("a.png", DATA, "image/png"))] * 3)
    assert error(r) == (400, "reference_limit", "not_created")


def test_only_keys_allowed_to_use_gemini(gemini: TestClient, auth, admin, made):  # noqa: F811
    add_account(gemini, admin)
    key = gemini.post("/admin/keys", headers=admin, json={"name": "app", "gemini": True}).json()
    allowed = {"Authorization": f"Bearer {key['api_key']}"}

    def listed(who: dict[str, str]) -> list[dict[str, Any]]:
        return [m for m in gemini.get("/v1/models", headers=who).json()["data"] if m["id"] == "gemini-image"]

    assert listed(auth) == []
    row = listed(allowed)[0]
    assert (row["kind"], row["contract"]["max_images"], row["contract"]["n"]) == ("image", 2, 1)
    assert error(ask(gemini, auth)) == (403, "model_not_allowed", "not_created")
    r = gemini.post("/v1/images/edits", headers=auth, data={"model": "gemini-image", "prompt": "blue"},
                    files={"image": ("a.png", DATA, "image/png")})
    assert error(r) == (403, "model_not_allowed", "not_created")
    assert made == []
    assert finish(gemini, allowed, ask(gemini, allowed).json())["status"] == "succeeded"
    # Never a silent fall-back to another model.
    assert ask(gemini, admin, model="gemini-image-9").status_code == 400
    assert gemini.post("/v1/videos", headers=admin, json={"model": "gemini-image", "prompt": "x"}).status_code == 400


def test_gemini_off(client: TestClient, admin):
    assert error(ask(client, admin)) == (501, "not_implemented", "not_created")


def test_quota_hides_images_but_not_chat(gemini: TestClient, admin, monkeypatch):  # noqa: F811
    assert error(ask(gemini, admin)) == (503, "no_account_available", "not_created")
    calls: list[str] = []

    async def out(_: Any, account: Account, req: ImageRequest) -> list[MediaResult]:
        calls.append(account.id)
        exc = gd._image_quota("limit")
        exc.acceptance = "not_created"
        raise exc

    monkeypatch.setattr(FakeGemini, "generate_image", out)
    ids = {add_account(gemini, admin, p) for p in ("g1", "g2")}
    job = finish(gemini, admin, ask(gemini, admin).json())
    assert set(calls) == ids  # the other account was tried as well
    assert (job["status"], job["error"]["code"], job["error"]["acceptance"]) == (
        "failed", "upstream_quota_exhausted", "not_created")
    assert error(ask(gemini, admin)) == (429, "upstream_quota_exhausted", "not_created")
    chat = {"model": "gemini-web", "messages": [{"role": "user", "content": "hi"}]}
    assert gemini.post("/v1/chat/completions", headers=admin, json=chat).status_code == 200
    rows = gemini.get("/admin/gemini/accounts", headers=admin).json()["data"]
    assert {a["status"] for a in rows} == {AccountStatus.ACTIVE.value}
    gemini.post(f"/admin/gemini/accounts/{rows[0]['id']}/reset", headers=admin)
    assert ask(gemini, admin).status_code == 200


@pytest.mark.parametrize(("raised", "acceptance"), [
    (UpstreamTimeout("lost", code="media_submission_unknown"), "unknown"),
    (UpstreamRefused("no", code="image_not_generated"), None),
    (UpstreamAuthError("not signed in"), "not_created"),
])
def test_job_error_tells_whether_it_may_be_sent_again(gemini: TestClient, admin, monkeypatch, raised, acceptance):  # noqa: F811
    async def fail(_: Any, account: Account, req: ImageRequest) -> list[MediaResult]:
        raised.retryable = isinstance(raised, UpstreamAuthError)
        if raised.retryable:
            raised.acceptance = "not_created"
        raise raised

    monkeypatch.setattr(FakeGemini, "generate_image", fail)
    add_account(gemini, admin)
    job = finish(gemini, admin, ask(gemini, admin).json())
    assert (job["status"], job["error"]["code"], job["error"].get("acceptance")) == ("failed", raised.code, acceptance)
