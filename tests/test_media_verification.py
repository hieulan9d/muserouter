"""Bootstrap and preflight against a wholly local, inert provider fixture."""
import asyncio
import hashlib
import io
import json
from contextlib import asynccontextmanager
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from PIL import Image

from muse2api.accounts.media import MediaDescriptor, MediaEvidence
from muse2api.accounts.model import Account
from muse2api.accounts.pool import AccountPool
from muse2api.accounts.store import JsonAccountStore
from muse2api.config import Settings
from muse2api.core.media import MediaStore
from muse2api.core.media_refs import MediaReference
from muse2api.core.models import IMAGE_V2, VIDEO_V2
from muse2api.drivers.base import ImageRequest, MediaResult, VideoRequest
from muse2api.drivers.browser import dom, media_v2, verification
from muse2api.drivers.browser.driver import BrowserDriver, Tab
from muse2api.drivers.mock import MockDriver, _mock_video
from muse2api.errors import AccountUnavailable, Conflict
from muse2api.services.tasks import TaskManager, TaskStatus


def png(color="gray"):
    buf = io.BytesIO()
    Image.new("RGB", (48, 48), color).save(buf, "PNG")
    return buf.getvalue()


class Stub:
    def __init__(self):
        self.b = verification.Basis("a" * 64, "b" * 64)
        self.uploads = []
        self.sends = 0
        self.mode = "ok"

    async def basis(self, tab):
        return self.b

    async def inspect_trial(self, tab, req):
        return self.b

    async def configure(self, tab, req):
        self.req = req

    async def upload(self, tab, ref, index):
        receipt = media_v2.UploadReceipt(f"ref_{index}", index, ref.kind, ref.role, ref.sha256)
        self.uploads.append(receipt)
        return replace(receipt, sha256="0" * 64) if self.mode == "bad_upload" else receipt

    async def selection(self, tab):
        req = self.req
        mode = "auto" if getattr(req, "duration_source", None) == "auto" else None
        if self.mode == "auto_forced":
            mode = "control"
        return media_v2.Selection(req.model, 10 if self.mode == "auto_forced" else None, req.size,
                                  hashlib.sha256(req.prompt.encode()).hexdigest(), tuple(self.uploads), mode)

    async def submit_trial_once(self, tab, selection, req, basis, ensure_current, accepted):
        ensure_current()
        self.sends += 1
        if self.mode != "missing_id":
            accepted("provider_task", basis.principal)
        if self.mode == "lost":
            raise ConnectionError("never expose provider data")
        model = "auto" if self.mode == "wrong_model" else req.model
        media = (MediaResult(await asyncio.to_thread(_mock_video, req.size, 7), "video/mp4", "video",
                             actual_model=model)
                 if req.model == VIDEO_V2 else MediaResult(png(), "image/png", "image", actual_model=model))
        return verification.ProviderResult(
            "provider_task", "provider_result", basis, media,
        )


@pytest.fixture
async def lab(tmp_path, monkeypatch):
    settings = Settings(_env_file=None, driver="browser", data_dir=tmp_path, warm_threads=0)
    stub = Stub()
    driver = BrowserDriver(settings, media_binding=stub)
    pool = AccountPool(JsonAccountStore(tmp_path / "accounts.json"))
    pool.readiness_enabled = True
    pool.readiness_scope = driver.readiness_scope
    account = await pool.upsert(Account(id="one", cookies={"fixture": "one"}))
    await pool.record_readiness(account, "eligible", None, pool.readiness_scope(account))

    @asynccontextmanager
    async def isolated(snapshot):
        assert snapshot is not account
        yield "fake-only"

    async def evaluate(script, **kwargs):
        if script == dom.PAGE_STATE:
            return {"ready": True, "path": "/thread/new", "inputEnabled": True}
        if script == dom.MEDIA_CONTROLS:
            return {"composer": True, "models": [IMAGE_V2]}
        pytest.fail("no external browser script permitted in fixture")

    tab = Tab(account.id, "fake-only", "fake", SimpleNamespace(send=AsyncMock(), evaluate=evaluate))
    monkeypatch.setattr(driver, "_isolated_probe_context", isolated)
    monkeypatch.setattr(driver, "_open_tab", AsyncMock(return_value=tab))
    monkeypatch.setattr(driver, "_close_probe_target", AsyncMock())
    tasks = TaskManager(tmp_path / "tasks.json", media=MediaStore(tmp_path / "legacy"))
    await tasks.load()
    private = MediaStore(tmp_path / "private")
    op = verification.VerificationOperator(driver, pool, tasks, private)
    req = ImageRequest("A synthetic reference screenshot fixture", IMAGE_V2, size="1:1",
                       references=[MediaReference(png(), "image/png", "image", "reference", "sample")])
    yield SimpleNamespace(op=op, stub=stub, tab=tab, pool=pool, driver=driver, req=req,
                          account=account, tasks=tasks, private=private)
    await tasks.shutdown()


async def probe(lab):
    scope = lab.pool.readiness_scope(lab.account)
    row = await media_v2.observe(lab.tab, lab.stub, trials=lab.driver.verified_trials, scope=scope)
    await lab.pool.record_readiness(lab.account, "eligible", None, scope, {"_media": row})
    return row


async def test_no_administrative_trial_with_browser_or_mock_until_binding_is_trusted(lab):
    assert lab.driver.media_binding is None and not lab.driver.capabilities.image_v2
    with pytest.raises(AccountUnavailable):
        await lab.op.plan(lab.account.id, lab.req)
    lab.driver._open_tab.assert_not_called()
    mock = verification.VerificationOperator(MockDriver(), lab.pool, lab.tasks, lab.private)
    with pytest.raises(AccountUnavailable):
        await mock.plan(lab.account.id, lab.req)
    assert not lab.tasks.list() and lab.stub.sends == 0


@pytest.mark.parametrize("mode,sends,expected_state", [
    ("ok", 1, "completed"),
    ("bad_upload", 0, "failed"),
    ("lost", 1, "paused_unknown"),
    ("missing_id", 1, "paused_unknown"),
    ("wrong_model", 1, "output_rejected"),
    ("wrong_revision", 0, "failed"),
    ("reauth", 0, "failed"),
])
async def test_one_use_exact_operator_trial_and_proof(lab, monkeypatch, mode, sends, expected_state):
    # Simulate a future registered adapter without registering a test binding in production.
    monkeypatch.setattr(verification, "_TRUSTED_TYPES", (Stub,))
    assert not lab.pool.media_available(IMAGE_V2)
    plan = await lab.op.plan(lab.account.id, lab.req)
    assert plan["max_jobs"] == 1 and plan["automatic_retries"] == 0
    assert not lab.tasks.list() and lab.stub.uploads == [] and lab.stub.sends == 0
    with pytest.raises(Conflict):
        lab.op.approve(plan["plan_id"], approved_max_jobs=2)
    ticket = lab.op.approve(plan["plan_id"], approved_max_jobs=1)
    if mode == "wrong_revision":
        lab.stub.b = replace(lab.stub.b, revision="c" * 64)
    elif mode == "reauth":
        lab.account.cookies = {"fixture": "other"}
    lab.stub.mode = mode
    task = lab.op.execute(ticket)
    with pytest.raises(Conflict):
        lab.op.execute(ticket)
    await lab.tasks.wait(task)
    assert lab.stub.sends == sends and len(lab.tasks.list()) == 1
    assert lab.req.prompt not in task.model_dump_json() and ticket not in task.model_dump_json()
    assert len(task.execution.get("dispatchHistory", [])) == sends
    if mode == "ok":
        assert task.status == TaskStatus.SUCCEEDED and task.execution["state"] == expected_state
        assert task.execution["remoteRef"] == "provider_task"
        assert task.execution["providerResultRef"] == "provider_result"
        assert lab.private.path_of(task.result["artifact_id"]).read_bytes() == png()
        assert not list(lab.tasks.media.root.iterdir())
        assert not lab.pool.media_available(IMAGE_V2)  # first fresh independent readiness probe needed
        row = await probe(lab)
        assert row.grants(IMAGE_V2)[0].public()["sample_only"]
        assert lab.pool.supports_media(lab.account, lab.req)
        ref = lab.req.references[0]
        descriptor = MediaDescriptor.from_ref(ref)
        assert lab.pool.preflight_media(IMAGE_V2, None, "1:1", (descriptor,))["state"] == "ready"
        assert lab.pool.preflight_media(IMAGE_V2, None, "1:1", (replace(descriptor, sha256=None),))[
            "reason"] == "combination_unsupported"
        assert ref.sha256 not in json.dumps(lab.pool.readiness(lab.account).public())
        lab.stub.b = replace(lab.stub.b, revision="d" * 64)
        assert not (await probe(lab)).grants(IMAGE_V2)
        lab.stub.b = replace(lab.stub.b, revision="b" * 64)
        assert not (await probe(lab)).grants(IMAGE_V2)  # old proof does not reappear
    else:
        assert task.status == TaskStatus.FAILED
        if expected_state != "failed":
            assert task.execution["state"] == expected_state
            assert task.error["retryable"] is False
        assert not (await probe(lab)).grants(IMAGE_V2)


async def test_approval_expiry_and_restart_do_not_replay(lab, monkeypatch):
    monkeypatch.setattr(verification, "_TRUSTED_TYPES", (Stub,))
    plan = await lab.op.plan(lab.account.id, lab.req)
    grant = lab.op.approve(plan["plan_id"], approved_max_jobs=1)
    started = verification.time.monotonic()
    monkeypatch.setattr(verification, "time", SimpleNamespace(monotonic=lambda: started + 1000))
    replacement = verification.VerificationOperator(lab.driver, lab.pool, lab.tasks, lab.private)
    for runner in (lab.op, replacement):
        with pytest.raises(Conflict):
            runner.execute(grant)
    assert lab.stub.sends == 0 and not lab.tasks.list()


async def test_auto_observation_revokes_cached_proof(lab, monkeypatch):
    monkeypatch.setattr(verification, "_TRUSTED_TYPES", (Stub,))
    plan = await lab.op.plan(lab.account.id, lab.req)
    task = lab.op.execute(lab.op.approve(plan["plan_id"], approved_max_jobs=1))
    await lab.tasks.wait(task)
    assert (await probe(lab)).grants(IMAGE_V2)
    real = lab.tab.session.evaluate
    lab.tab.session.evaluate = AsyncMock(return_value={"composer": True, "autoOnly": True})
    assert (await probe(lab)).auto_only
    lab.tab.session.evaluate = real
    assert not (await probe(lab)).grants(IMAGE_V2)


@pytest.mark.parametrize("forced", [False, True])
async def test_operator_auto_scope_uses_no_seconds_and_only_grants_auto(lab, monkeypatch, forced):
    monkeypatch.setattr(verification, "_TRUSTED_TYPES", (Stub,))
    req = VideoRequest("Nước mưa trên mặt kính", VIDEO_V2, size="1:1", duration_source="auto",
                       references=lab.req.references)
    plan = await lab.op.plan(lab.account.id, req)
    assert plan["combination"]["duration"] is None and plan["duration_source"] == "auto"
    if forced:
        lab.stub.mode = "auto_forced"
    task = lab.op.execute(lab.op.approve(plan["plan_id"], approved_max_jobs=1))
    await lab.tasks.wait(task)
    assert task.request["duration"] is None and task.request["duration_source"] == "auto"
    row = await probe(lab)
    if forced:
        assert task.status == TaskStatus.FAILED
        assert not lab.stub.sends and not lab.stub.uploads and not row.grants(VIDEO_V2)
    else:
        assert task.status == TaskStatus.SUCCEEDED and lab.stub.sends == 1
        assert task.execution["selectedDurationMode"] == "auto" and task.execution["selectedSeconds"] is None
        assert task.result["requested_duration"] is None and abs(task.result["duration"] - 7) < 0.25
        assert row.supports(req) and not row.supports(replace(req, duration=7, duration_source="api"))
