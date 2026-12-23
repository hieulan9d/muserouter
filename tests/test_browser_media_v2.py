"""Offline V2 browser contract. No browser startup, credentials or web traffic."""

import asyncio
import hashlib
import json
import shutil
import subprocess
import time
from contextlib import asynccontextmanager
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from muse2api.accounts.keepalive import renew_account
from muse2api.accounts.media import MediaEvidence, VerifiedCombination, VerifiedSlot
from muse2api.accounts.model import Account, AccountStatus
from muse2api.accounts.pool import AccountPool
from muse2api.accounts.readiness import FRESH_SECONDS
from muse2api.accounts.store import JsonAccountStore
from muse2api.config import Settings
from muse2api.core.media_refs import MediaReference
from muse2api.core.models import IMAGE_V2, VIDEO_V2
from muse2api.drivers.base import ImageRequest, InputImage, MediaResult, SessionInfo, VideoRequest
from muse2api.drivers.browser import dom
from muse2api.drivers.browser.driver import BrowserDriver, ProfileRequired, Tab
from muse2api.drivers.browser.media_v2 import (
    Selection,
    SubmissionResult,
    UploadReceipt,
    api_duration_prompt,
)
from muse2api.errors import (
    AccountUnavailable,
    UpstreamAuthError,
    UpstreamQuotaError,
    UpstreamRefused,
    UpstreamTimeout,
)
from muse2api.services.browser_login import BrowserLoginManager, LoginJob, LoginStatus
from muse2api.services.gateway import Gateway
from muse2api.services.tasks import TaskManager

REFS = (
    MediaReference(b"one", "image/png", "image", "first_frame", "private name"),
    MediaReference(b"two", "video/mp4", "video", "motion", "private video", 3),
    MediaReference(b"three", "audio/wav", "audio", "voice", "private voice", 2),
)
MODE = VerifiedCombination(VIDEO_V2, 30, "16:9", (
    VerifiedSlot("image", "first_frame", "image/png", 3),
    VerifiedSlot("video", "motion", "video/mp4", 20, 3),
    VerifiedSlot("audio", "voice", "audio/wav", 20, 2),
))
PROOF = MediaEvidence(verified=(MODE, replace(MODE, duration=None), VerifiedCombination(IMAGE_V2)))
READY = {"path": "/thread/new", "ready": True, "inputEnabled": True, "hasInput": True}


def request():
    return VideoRequest(prompt="offline", model=VIDEO_V2, duration=30, size="16:9",
                        first_frame=InputImage(REFS[0].data), references=list(REFS))


async def grant(pool, account, proof=PROOF):
    await pool.record_readiness(account, "eligible", None, pool.readiness_scope(account),
                                {"_media": proof, "target_visible": True})


@pytest.fixture
async def pool(tmp_path):
    pool = AccountPool(JsonAccountStore(tmp_path / "test.json"), acquire_timeout=1)
    pool.readiness_enabled = True
    for name in ("a", "b"):
        acc = await pool.upsert(Account(id=name, cookies={"fake": name}))
        await grant(pool, acc)
    return pool


@pytest.mark.parametrize("raw,expected", [
    ({}, "untested"),
    ({"autoOnly": True}, "auto_only"),
    ({"models": [VIDEO_V2]}, "ui_seen"),
    ({"verified": [VIDEO_V2], "dispatchable": True}, "untested"),
])
async def test_passive_evidence_never_grants_dispatch(pool, raw, expected):
    account = pool.get("a")
    raw.update(composer=True, durations=[3, 4, 30, 31, "private"], ratios=["private", "9:16"],
               fileInputs=["audio", "private"], secret="private")
    await grant(pool, account, MediaEvidence.observed(raw))
    row = pool.readiness(account).public()["media_capabilities"][VIDEO_V2]
    assert row["state"] == expected
    assert (row["durations"], row["ratios"], row["file_inputs"]) == ([4, 30], ["9:16"], ["audio"])
    assert "private" not in json.dumps(row)
    assert not row["dispatchable"] and not pool.supports_media(account, request())
    assert not pool.has_alternative(["b"], "video", media_request=request())
    assert pool.has_alternative(["b"], "video")  # keeps legacy usable
    async with pool.lease(media_request=request()) as lease:
        assert lease.account.id == "b"
    with pytest.raises(AccountUnavailable):
        async with pool.lease_account(account.id, media_request=request()):
            pytest.fail("named jobs must respect media capabilities too")


async def test_scopes_and_exact_verified_combinations(pool):
    account = pool.get("a")
    req = request()
    assert pool.media_available(VIDEO_V2)
    assert pool.supports_media(account, req)
    assert pool.supports_media(account, ImageRequest("img", IMAGE_V2))
    combo = pool.readiness(account).public()["media_capabilities"][VIDEO_V2]["combinations"][0]
    assert combo["kinds"] == ["image", "video", "audio"]
    assert combo["roles"] == ["first_frame", "motion", "voice"]
    assert "private" not in json.dumps(combo)
    assert not pool.supports_media(account, ImageRequest("img", IMAGE_V2, reference_images=[InputImage(b"one")]))
    for changed in [
        replace(req, duration=10), replace(req, size="9:16"), replace(req, size=None),
        replace(req, duration=30.0), replace(req, first_frame=InputImage(b"two")),
        replace(req, references=[]), replace(req, references=list(reversed(REFS))),
        replace(req, references=[replace(REFS[0], role="reference"), *REFS[1:]]),
        replace(req, references=[replace(REFS[0], mime="image/jpeg"), *REFS[1:]]),
        replace(req, references=[replace(REFS[0], data=b"oversize"), *REFS[1:]]),
        replace(req, references=[*REFS[:2], replace(REFS[2], duration_seconds=2.01)]),
    ]:
        with pytest.raises(AccountUnavailable) as caught:
            pool.require_media_ready(changed)
        assert caught.value.category == "model_unverified"
    pool.readiness(account).checked_monotonic -= FRESH_SECONDS
    assert not pool.supports_media(account, req)
    assert not pool.readiness(account).public()["media_capabilities"][VIDEO_V2]["dispatchable"]
    pool.get("b").cookies = {"fake": "refreshed"}
    assert not pool.media_available(VIDEO_V2)
    await grant(pool, account)
    account.meta["kind_blocked_until"] = {"video": time.time() + 60}
    assert not pool.media_available(VIDEO_V2)
    assert pool.media_available(IMAGE_V2)
    public = pool.readiness(account).public()["media_capabilities"]
    assert not public[VIDEO_V2]["dispatchable"] and not public[VIDEO_V2]["combinations"]
    assert public[IMAGE_V2]["dispatchable"]
    account.proxy_id = "another"
    assert not pool.media_available(IMAGE_V2)


async def test_long_video_lane_release_after_cancellation(pool):
    async def reserve():
        async with pool.lease(kind="video", media_request=request()) as second:
            return second.account.id

    async with pool.lease(kind="video", media_request=request()):
        queued = asyncio.create_task(reserve())
        await asyncio.sleep(0.01)
        assert not queued.done() and pool.stats()["inflight"] == 1
        queued.cancel()
        with pytest.raises(asyncio.CancelledError):
            await queued
    assert await reserve() in ("a", "b")
    assert not pool.stats()["inflight"]


async def test_stale_401_does_not_reset_a_newly_authenticated_session(pool):
    async with pool.lease(kind="video") as lease:
        account = lease.account
        account.cookies = {"fake": "new"}
        await pool.upsert(account)
        lease.fail(UpstreamAuthError("stale rejection"))
    assert account.status == AccountStatus.ACTIVE and account.last_error is None
    assert not pool.supports_media(account, request())
    assert not pool.stats()["inflight"]


async def test_reauth_excludes_account_from_probe_dispatch_and_keepalive(settings, pool):
    driver = BrowserDriver(settings)
    manager = BrowserLoginManager(settings, pool, SimpleNamespace(), driver)
    job = LoginJob(account_id="a")
    manager._jobs[job.id] = job
    manager._active_job_id = job.id
    a, b = pool.get("a"), pool.get("b")
    assert not pool.supports_media(a, request()) and pool.supports_media(b, request())
    assert pool._candidates([])[0] == [b]
    assert not (await renew_account(pool, driver, "a"))["ok"]
    async with pool.reserve_probe(a) as permitted:
        assert not permitted
    with pytest.raises(AccountUnavailable):
        async with pool.lease_account("a"):
            pytest.fail("no named lease while signing in")
    a.cookies = {"fake": "fresh"}
    job.status = LoginStatus.SUCCEEDED
    assert not pool.supports_media(a, request())
    await grant(pool, a)
    assert pool.supports_media(a, request())


async def test_old_keepalive_cannot_write_to_reauthenticated_tab(settings, pool, monkeypatch):
    driver = BrowserDriver(settings)
    account = pool.get("a")
    fresh = SimpleNamespace(closed=False, send=AsyncMock())

    async def renewal(*args, **kwargs):
        account.cookies = {"fake": "fresh"}
        await pool.upsert(account)
        driver._tabs["a"] = [Tab("a", "ctx", "new", fresh)]
        return SessionInfo(ok=True, cookies={"fake": "stale"})

    monkeypatch.setattr("muse2api.drivers.browser.driver.muse.renew_session", renewal)
    assert await renew_account(pool, driver, "a") == {"ok": False, "error": "session changed"}
    fresh.send.assert_not_called()
    assert account.cookies == {"fake": "fresh"}


async def test_no_default_warmup_quota_use(monkeypatch, tmp_path):
    monkeypatch.delenv("MUSE2API_WARM_THREADS", raising=False)
    driver = BrowserDriver(Settings(_env_file=None, data_dir=tmp_path))
    driver._browser = SimpleNamespace()
    driver.prewarm(Account(id="closed"))
    assert driver.settings.warm_threads == 0 and not driver._warming
    monkeypatch.setenv("MUSE2API_WARM_THREADS", "2")
    assert Settings(_env_file=None, data_dir=tmp_path).warm_threads == 2


@pytest.mark.parametrize("url", [
    "http://127.0.0.1/clip.mp4", "https://localhost/clip.mp4?cdn.muse",
    "https://muse.ai.evil.invalid/clip.mp4", "https://user:pass@muse.ai/clip.mp4",
    "blob:https://evil.invalid/private", "https://muse.ai:8123/clip.mp4",
    "https://[::1]/clip.mp4?host=amazonaws.com", "file:///private.mp4",
])
async def test_untrusted_result_never_fetched_by_browser(settings, url):
    owner = BrowserDriver(settings)
    session = SimpleNamespace(evaluate=AsyncMock())
    with pytest.raises(UpstreamRefused) as caught:
        await owner._download(Tab("a", "ctx", "result", session), {"src": url}, "video")
    assert caught.value.code == "media_download_unverified" and url not in str(caught.value)
    session.evaluate.assert_not_called()


@pytest.mark.skipif(not shutil.which("node"), reason="offline DOM fixture requires node")
def test_in_page_fetch_bounds_stream_and_rejects_redirects():
    script = dom.fetch_as_base64("blob:https://muse.ai/file", "https://muse.ai", 7)
    js = """
const vm = require('node:vm'), assert = require('node:assert/strict');
const expr = require('node:fs').readFileSync(0,'utf8');
let cancel = 0;
const run = (n,redirected=false) => vm.runInNewContext(expr,{
  location:{origin:'https://muse.ai'}, URL, btoa,
  fetch:async (url,opts)=>{
    assert.equal(opts.redirect,'error'); assert.equal(opts.credentials,'same-origin');
    const parts=[Buffer.from([1]),Buffer.from([2,3]),Buffer.from([4,5,6,7]),Buffer.alloc(n)];
    return {redirected,status:200,headers:{get:()=>null},body:{
      cancel:async()=>cancel++,getReader:()=>({cancel:async()=>cancel++,
        read:async()=>parts.length ? {done:false,value:parts.shift()} : {done:true} })}};
  }});
(async()=>{
  assert.equal((await run(0)).b64,Buffer.from([1,2,3,4,5,6,7]).toString('base64'));
  assert.equal((await run(1)).ok,false);
  assert.equal((await run(0,true)).ok,false);
  assert.equal(cancel,2);
})().catch(e=>{console.error(e);process.exitCode=1});
"""
    subprocess.run(["node", "-e", js], input=script, text=True, check=True, timeout=10)


class FixtureBinding:
    """A trusted synthetic provider; never installed in the browser registry."""

    def __init__(self, mode):
        self.mode = mode
        self.uploads = []
        self.sent = []

    async def inspect(self, tab, observed):
        if self.mode == "unsupported":
            return MediaEvidence(unsupported=(VIDEO_V2,))
        if self.mode == "network" and tab.account_id == "a":
            raise ConnectionError("private network details")
        return PROOF

    async def configure(self, tab, req):
        self.req = req

    async def upload(self, tab, ref, index):
        r = UploadReceipt(f"upload_{index}", index, ref.kind, ref.role, ref.sha256)
        self.uploads.append(r)
        if self.mode == "wrong_hash":
            return replace(r, sha256="0" * 64)
        if self.mode == "duplicate":
            return replace(r, id="upload_0")
        if self.mode == "url":
            return replace(r, id="https://example.invalid/private")
        return r

    async def selection(self, tab):
        req = self.req
        prompt, duration = req.prompt, getattr(req, "duration", None)
        source = getattr(req, "duration_source", None)
        mode = None
        if source in ("prompt", "both") and self.mode != "control":
            duration, mode = None, "prompt"
        elif source == "api" and self.mode in ("api_instruction", "api_twice"):
            prompt = api_duration_prompt(req)
            if self.mode == "api_twice":
                prompt += "\nRequested output video length: 30 seconds."
            duration, mode = None, "api_instruction"
        elif source == "auto":
            mode = "auto"
            if self.mode == "auto_forced":
                duration, mode = 10, "control"
            elif self.mode == "auto_unknown":
                mode = None
        elif source is not None:
            mode = "control"
        if self.mode == "prompt_changed":
            prompt = prompt.strip()
        s = Selection(req.model, duration, req.size,
                      hashlib.sha256(prompt.encode()).hexdigest(), tuple(self.uploads), mode)
        if self.mode == "reorder":
            return replace(s, uploads=tuple(reversed(self.uploads)))
        if self.mode == "model":
            return replace(s, model="Auto")
        if self.mode == "duration":
            return replace(s, duration=10)
        if self.mode == "relogin":
            self.relogin()
        return s

    async def submit_once(self, tab, selected, req, guard, accepted):
        if self.mode == "mutate_at_send":
            req.prompt += " unexpected text"
        if self.mode != "no_guard":
            guard()
        self.sent.append((tab.account_id, selected))
        if self.mode != "no_id":
            accepted("verified_job", "a" * 64)
        if self.mode == "post":
            raise UpstreamQuotaError("private error after click")
        result = MediaResult(b"synthetic", "video/mp4", "video", actual_model=req.model)
        return SubmissionResult(
            "wrong_job" if self.mode == "wrong_id" else "verified_job",
            "invalid/url" if self.mode == "malformed_result" else "verified_output",
            "b" * 64 if self.mode == "wrong_principal" else "a" * 64,
            result,
        )


def rig(settings, monkeypatch, mode):
    binding = FixtureBinding(mode)
    driver = BrowserDriver(settings, media_binding=binding)
    closed = []

    @asynccontextmanager
    async def isolated(account):
        yield "isolated"

    async def open_tab(account, *, context_id):
        assert context_id == "isolated"

        async def evaluate(expr, **kwargs):
            if expr == dom.PAGE_STATE:
                return READY
            if expr == dom.MEDIA_CONTROLS:
                return {"composer": True, "models": [VIDEO_V2]}
            pytest.fail("no legacy script or click")

        return Tab(account.id, context_id, "one", SimpleNamespace(evaluate=evaluate, send=AsyncMock()))

    async def close(target_id, session):
        closed.append(target_id)

    monkeypatch.setattr(driver, "_isolated_probe_context", isolated)
    monkeypatch.setattr(driver, "_open_tab", open_tab)
    monkeypatch.setattr(driver, "_close_probe_target", close)
    return driver, binding, closed


@pytest.mark.parametrize("mode", ["wrong_hash", "duplicate", "url", "model", "reorder", "duration",
                                  "unsupported", "relogin"])
async def test_upload_or_selection_mismatch_blocks_before_spend(settings, pool, monkeypatch, mode, tmp_path):
    driver, binding, closed = rig(settings, monkeypatch, mode)
    binding.relogin = lambda: pool.get("a").cookies.update(fake="new")
    manager = TaskManager(tmp_path / "tasks.json")
    await manager.load()
    task = manager.start_sync("video", {"model": VIDEO_V2})
    with manager.track_phase(task), pytest.raises(AccountUnavailable) as caught:
        await Gateway(pool, driver).generate_video(request())
    await manager.finish_sync(task, error=caught.value.to_body()["error"])
    assert not task.execution.get("dispatchHistory")
    await manager.shutdown()
    assert not binding.sent and closed == ["one"]
    assert caught.value.to_body()["error"]["acceptance"] == "not_created"
    assert "private" not in str(caught.value)


async def test_no_reference_upload_or_send_without_tracking(settings, pool, monkeypatch):
    driver, binding, closed = rig(settings, monkeypatch, "success")
    with pytest.raises(AccountUnavailable) as caught:
        await Gateway(pool, driver).generate_video(request())
    assert caught.value.category == "tracking_unavailable"
    assert not binding.uploads and not binding.sent and not closed


async def test_profile_on_attachment_followup_does_not_forget_prior_dispatch(settings, pool, monkeypatch):
    driver = BrowserDriver(settings)
    tab = Tab("a", "ctx", "t", SimpleNamespace())
    monkeypatch.setattr(driver, "_checkout", AsyncMock(return_value=tab))
    monkeypatch.setattr(driver, "_checkin", AsyncMock())
    monkeypatch.setattr(driver, "_prepare", AsyncMock(return_value={}))
    monkeypatch.setattr(driver, "_wait_media", AsyncMock(side_effect=ProfileRequired()))
    with pytest.raises(UpstreamTimeout) as caught:
        await driver._generate(pool.get("a"), "offline", [], "video", 1, on_progress=None, cancel=None)
    assert caught.value.code == "media_submission_unknown" and not caught.value.retryable
    assert tab.stale


@pytest.mark.parametrize("mode", ["success", "post", "network", "no_id", "wrong_id",
                                      "no_guard", "malformed_result", "wrong_principal"])
async def test_bound_dispatch_persists_exact_receipts_and_never_replays(settings, pool, monkeypatch,
                                                                       tmp_path, mode):
    driver, binding, closed = rig(settings, monkeypatch, mode)
    manager = TaskManager(tmp_path / "tasks.json")
    await manager.load()
    task = manager.start_sync("video", {"model": VIDEO_V2})
    with manager.track_phase(task):
        gateway = Gateway(pool, driver)
        if mode not in ("success", "network"):
            with pytest.raises(UpstreamTimeout) as caught:
                await gateway.generate_video(request())
            assert caught.value.code == "media_submission_unknown" and not caught.value.retryable
            await manager.finish_sync(task, error={"code": caught.value.code})
        else:
            result = await gateway.generate_video(request())
            assert result.actual_model == VIDEO_V2
            await manager.finish_sync(task, result={"ok": True})
    await manager.shutdown()
    reopened = TaskManager(tmp_path / "tasks.json")
    await reopened.load()
    record = reopened.get(task.id)
    assert len(binding.sent) == 1
    assert len(closed) == (2 if mode == "network" else 1)
    assert record.execution["accountId"] == ("b" if mode == "network" else "a")
    assert record.execution["remoteRef"] == (None if mode in ("no_id", "no_guard") else "verified_job")
    assert record.execution.get("providerResultRef") == ("verified_output" if mode in ("success", "network") else None)
    assert len(record.execution["dispatchHistory"]) == 1
    assert record.execution["referenceReceipts"] == [
        dict(id=f"upload_{index}", kind=r.kind, role=r.role, sha256=r.sha256, order=index)
        for index, r in enumerate(REFS)
    ]
    assert "private" not in json.dumps(record.execution)
    if mode not in ("success", "network"):
        assert record.execution["state"] == "paused_unknown" and record.error["acceptance"] == "unknown"
    await reopened.shutdown()


@pytest.mark.parametrize("source,seconds,fixture,observed,control", [
    ("prompt", 30, "success", "prompt", None),
    ("both", 30, "success", "prompt", None),
    ("both", 30, "control", "control", 30),
    ("api", 30, "control", "control", 30),
    ("api", 30, "api_instruction", "api_instruction", None),
    ("auto", None, "success", "auto", None),
])
async def test_exact_duration_transport_preserves_intent(settings, pool, monkeypatch, tmp_path,
                                                        source, seconds, fixture, observed, control):
    driver, binding, _ = rig(settings, monkeypatch, fixture)
    prompt = "  Tạo một video " + ("dài 30 giây, " if source in ("prompt", "both") else "") + "giới thiệu hoa.  "
    req = replace(request(), prompt=prompt, duration=seconds, duration_source=source)
    manager = TaskManager(tmp_path / "proof.json")
    await manager.load()
    task = manager.start_sync("video", {"model": VIDEO_V2, "duration_source": source, "duration": seconds})
    with manager.track_phase(task):
        await Gateway(pool, driver).generate_video(req)
        await manager.finish_sync(task, result={"proof": True})
    assert len(binding.sent) == 1 and req.prompt == prompt
    expected = api_duration_prompt(req) if observed == "api_instruction" else prompt
    assert task.execution["dispatchPrompt"] == prompt
    assert task.execution["dispatchPromptHash"] == hashlib.sha256(expected.encode()).hexdigest()
    assert task.execution["durationSource"] == source
    assert task.execution["selectedDurationMode"] == observed
    assert task.execution["requestedSeconds"] == seconds and task.execution["selectedSeconds"] == control
    await manager.shutdown()


@pytest.mark.parametrize("source,seconds,fixture", [
    ("auto", None, "auto_forced"),
    ("auto", None, "auto_unknown"),
    ("api", 30, "api_twice"),
    ("prompt", 30, "prompt_changed"),
])
async def test_unverified_duration_or_prompt_refuses_before_attachment_upload(settings, pool, monkeypatch, tmp_path,
                                                                               source, seconds, fixture):
    driver, binding, _ = rig(settings, monkeypatch, fixture)
    req = replace(request(), prompt=" video ", duration=seconds, duration_source=source)
    manager = TaskManager(tmp_path / "reject.json")
    await manager.load()
    task = manager.start_sync("video", {"model": VIDEO_V2})
    with manager.track_phase(task), pytest.raises(AccountUnavailable) as caught:
        await Gateway(pool, driver).generate_video(req)
    assert caught.value.category == "duration_unverified"
    assert not binding.uploads and not binding.sent and not task.execution.get("dispatchHistory")
    await manager.finish_sync(task, error=caught.value.to_body()["error"])
    await manager.shutdown()


async def test_mutated_request_after_readback_does_not_click_or_fail_over(settings, pool, monkeypatch, tmp_path):
    driver, binding, _ = rig(settings, monkeypatch, "mutate_at_send")
    manager = TaskManager(tmp_path / "guard.json")
    await manager.load()
    task = manager.start_sync("video", {"model": VIDEO_V2})
    with manager.track_phase(task), pytest.raises(UpstreamTimeout) as caught:
        await Gateway(pool, driver).generate_video(replace(request(), duration_source="prompt"))
    assert not binding.sent and caught.value.code == "media_submission_unknown" and not caught.value.retryable
    assert len(task.execution["dispatchHistory"]) == 1
    await manager.finish_sync(task, error=caught.value.to_body()["error"])
    await manager.shutdown()


@pytest.mark.parametrize("seconds", [None, 5, 10])
async def test_legacy_prompt_adds_only_explicit_numeric_hint(settings, pool, monkeypatch, seconds):
    driver = BrowserDriver(settings)
    fake = AsyncMock(return_value=MediaResult(b"fixture", "video/mp4", "video"))
    monkeypatch.setattr(driver, "_generate", fake)
    original = "Tạo video dài 30 giây."
    await driver.generate_video(pool.get("a"), VideoRequest(original, "muse-video", duration=seconds))
    expected = "Generate a video" + (f" ({seconds} seconds long)" if seconds is not None else "") + ": " + original
    assert fake.await_args.args[1] == expected


async def test_unbound_driver_never_falls_back_to_auto(settings, pool, monkeypatch):
    driver = BrowserDriver(settings)
    legacy = AsyncMock()
    monkeypatch.setattr(driver, "_generate", legacy)
    with pytest.raises(AccountUnavailable):
        await driver.generate_video(pool.get("a"), request())
    with pytest.raises(AccountUnavailable):
        await Gateway(pool, driver).generate_image(ImageRequest("prompt", IMAGE_V2))
    legacy.assert_not_called()


@pytest.mark.parametrize("extra,error", [
    ({"head": "A user asked how to sign in"}, UpstreamTimeout),
    ({"loginRequired": True, "connecting": True}, UpstreamTimeout),
    ({"loginRequired": True}, UpstreamAuthError),
    ({"profileRequired": True}, ProfileRequired),
])
async def test_only_real_account_controls_block_login(settings, monkeypatch, extra, error):
    settings.page_ready_timeout = 0.02
    driver = BrowserDriver(settings)
    monkeypatch.setattr(driver, "_soft_new_thread", AsyncMock(return_value=False))
    monkeypatch.setattr(driver, "_blame_proxy", AsyncMock())
    session = SimpleNamespace(send=AsyncMock(), evaluate=AsyncMock(return_value=extra))
    tab = Tab("a", "ctx", "one", session)
    with pytest.raises(error):
        await driver._new_thread(tab)
    assert all(call.args[0] == dom.PAGE_STATE for call in session.evaluate.call_args_list)
    assert [call.args[0] for call in session.send.call_args_list] == ["Page.navigate"]


@pytest.mark.skipif(not shutil.which("node"), reason="offline DOM fixture requires node")
def test_dom_observation_is_read_only_and_exposes_only_allowlisted_values():
    scripts = [dom.MEDIA_CONTROLS, dom.PAGE_STATE, dom.CHAT_STATE, dom.CLICK_SEND, dom.MEDIA_THREAD_ID,
               dom.fill_input("offline"), dom.attach_file("QQ==", "image/png", "a.png"), dom.SOFT_NEW_THREAD]
    harness = """
const vm = require('node:vm'), assert = require('node:assert/strict');
const scripts = JSON.parse(require('node:fs').readFileSync(0,'utf8'));
scripts.forEach(s => new vm.Script(s));
const el = (fields={}) => ({matches:()=>false,getClientRects:()=>[1],closest:()=>null,...fields});
const select = (label, values) => el({tagName:'SELECT',getAttribute:()=>label,
  options:values.map(innerText=>el({innerText}))});
let controls = [select('Model',['Muse Video 2','Muse Image 2.0','private']),
    select('Duration',['3s','4s','30 seconds','31s']),
    select('Aspect ratio',['16:9','private'])];
const scope = {querySelectorAll:q=>q.startsWith('select')?controls:[el({accept:'image/png,video/*,audio/*,private'})]};
const ta = el({closest:q=>q.startsWith('form') ? scope : null});
const location = {origin:'https://muse.ai',pathname:'/thread/new'};
const ctx = {location,getComputedStyle:()=>({visibility:'visible'}),document:{
  body:{innerText:'private'},querySelectorAll:q=>q==='textarea'?[ta]:[]}};
const observe = () => JSON.parse(JSON.stringify(vm.runInNewContext(scripts[0],ctx)));
assert.deepEqual(observe(), {composer:true,models:['muse-video-2.0','muse-image-2.0'],autoOnly:false,
  durations:[4,30],ratios:['16:9'],fileInputs:['image','video','audio']});
controls=[select('Model',['Auto'])]; assert.equal(observe().autoOnly,true);
location.pathname='/thread/ref_123'; assert.equal(observe(),null);
assert.equal(vm.runInNewContext(scripts[4],ctx),'ref_123');
location.origin='https://wrong.invalid'; assert.equal(vm.runInNewContext(scripts[4],ctx),null);
location.origin='https://notmuse.ai';
assert.equal(vm.runInNewContext(scripts[1],ctx).ready,false);
assert.equal(vm.runInNewContext(scripts[3],ctx),'wrong-origin');
for (const script of scripts.slice(5,7)) assert.equal(vm.runInNewContext(script,ctx).err,'wrong-origin');
assert.equal(vm.runInNewContext(scripts[7],ctx),false);
"""
    subprocess.run(["node", "-e", harness], input=json.dumps(scripts), text=True, check=True, timeout=10)
