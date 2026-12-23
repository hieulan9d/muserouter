"""Synthetic no-submit observations, cancellation, and scoped freshness receipts."""
from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest

from muse2api.accounts import Account, AccountPool, JsonAccountStore
from muse2api.accounts.readiness import PROBE_TIMEOUT, safe_evidence
from muse2api.core.models import VIDEO_V2
from muse2api.drivers.base import VideoRequest
from muse2api.drivers.browser import dom
from muse2api.drivers.browser.driver import BrowserDriver
from muse2api.drivers.browser.readiness_probe import PAGE_BUDGET, poll_page
from muse2api.drivers.mock import MockDriver
from muse2api.services.events import current_job_id
from muse2api.services.gateway import Gateway
from muse2api.services.tasks import TaskManager, TaskStatus, note_media_phase


class Page:
    def __init__(self, ready_at=0.0):
        self.t = 0.0
        self.ready_at = ready_at
        self.page = dict(host="muse.ai", path="/thread/new", challenge=False, account=False,
                         targetVisible=True, targetEditable=True, alternatives=0,
                         text="private-body", url="https://example.invalid/private-url")
        self.state = {}
        self.errors = []
        self.events = []

    async def send(self, method, params):
        assert method == "Page.navigate"
        self.events.append(method)

    async def evaluate(self, expr, *, timeout):
        assert 0 < timeout <= 3
        if self.errors:
            raise self.errors.pop(0)
        if expr == dom.PROBE_SNAPSHOT:
            return self.page.copy()
        assert expr == dom.PAGE_STATE
        ready = self.t >= self.ready_at
        return dict(dict(ready=ready, readyState="complete" if ready else "interactive",
                         path="/thread/new", connecting=not ready, hasInput=True,
                         inputEnabled=True, hydration="hydrated" if ready else "pending",
                         history="private-history"), **self.state)

    async def sleep(self, seconds):
        self.t += seconds

    async def poll(self):
        return await poll_page(self, now=lambda: self.t, sleep=self.sleep)


async def test_cancellation_during_cleanup_keeps_probe_slot_until_join():
    from muse2api.drivers.browser.driver import _finish_probe_cleanup

    entered, release = asyncio.Event(), asyncio.Event()

    async def close_tab():
        entered.set()
        await release.wait()

    worker = asyncio.create_task(_finish_probe_cleanup(close_tab()))
    await entered.wait()
    worker.cancel()
    await asyncio.sleep(0)
    assert not worker.done()
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await worker


@pytest.mark.parametrize("when", [0, 0.5, 24, 27.5])
async def test_probe_early_return_and_slow_page(when):
    page = Page(when)
    state, reason, evidence = await page.poll()
    assert (state, reason, evidence["wait_ms"]) == ("eligible", None, when * 1000)
    assert evidence["sample_count"] == 1 + 2 * when
    assert evidence["unmet"] == [] and evidence["final_reason"] == "ready"
    assert evidence == safe_evidence(evidence)
    assert "private" not in json.dumps(evidence)
    assert 25 <= PAGE_BUDGET <= 30 and PROBE_TIMEOUT > PAGE_BUDGET + 3


@pytest.mark.parametrize(("field", "value", "gate"), [
    ("targetVisible", False, "target_visible"), ("targetEditable", False, "target_editable"),
    ("host", "other.invalid", "origin"), ("inputEnabled", False, "target_enabled"),
    ("readyState", "loading", "document"), ("hydration", "pending", "hydration"),
    ("connecting", True, "connection"), ("account", True, "auth_ui"),
])
async def test_incomplete_evidence_is_not_logout(field, value, gate):
    page = Page()
    (page.page if field in page.page else page.state)[field] = value
    state, reason, evidence = await page.poll()
    assert state == "unknown" and reason == "provider" and gate in evidence["unmet"]
    assert evidence["wait_ms"] == 28000 and evidence["final_reason"] == "page_timeout"


async def test_no_login_while_hydrating_or_redirecting():
    page = Page(45)
    page.page.update(path="/login", account=True, targetVisible=False)
    page.state.update(path="/login", hasInput=False)
    assert (await page.poll())[:2] == ("unknown", "provider")
    page = Page()
    page.page.update(path="/login", account=True, targetVisible=False)
    page.state.update(path="/", hasInput=False, ready=False)
    assert (await page.poll())[:2] == ("unknown", "provider")
    page.state.update(path="/login")
    assert (await page.poll())[:2] == ("signed_out", "account")
    page.page["challenge"] = True
    assert (await page.poll())[:2] == ("challenge", "account")


async def test_network_and_read_timeout_do_not_revoke_session():
    page = Page()
    page.errors = [TimeoutError("private-error")]
    state, _, details = await page.poll()
    assert state == "eligible" and details["transient_reads"] == 1 and page.t == .5
    page.errors = [ConnectionError("private-error")]
    state, reason, details = await page.poll()
    assert (state, reason, details["final_reason"]) == ("unknown", "network", "network")
    assert "private" not in json.dumps(details)
    page.errors = [TimeoutError("private-error")] * 60
    state, reason, details = await page.poll()
    assert (state, reason, details["final_reason"]) == ("unknown", "network", "read_timeout")
    assert details["wait_ms"] == 28000 and "read_failed" in details["unmet"]


@pytest.mark.parametrize("outcome", ["success", "cancelled", "outer_timeout", "network", "unexpected"])
async def test_probe_owns_temporary_target_and_context_only(outcome):
    page = Page()
    started = asyncio.Event()
    if outcome in ("cancelled", "outer_timeout"):
        async def wait(*args, **kwargs):
            started.set()
            await asyncio.Event().wait()
        page.evaluate = wait
    elif outcome == "network":
        page.errors = [ConnectionError("private-network")]
    elif outcome == "unexpected":
        page.errors = [RuntimeError("private-error")]

    @asynccontextmanager
    async def isolated(account):
        try:
            yield "temporary-context"
        finally:
            page.events.append("dispose")

    async def open_tab(account, *, context_id):
        assert context_id == "temporary-context"
        return SimpleNamespace(session=page, target_id="temporary-target")

    async def close(target, session):
        assert target == "temporary-target" and session is page
        page.events.append("close")

    driver = SimpleNamespace(_isolated_probe_context=isolated, _open_tab=open_tab, _close_probe_target=close)
    job = asyncio.create_task(BrowserDriver.probe_readiness(driver, Account()))
    if outcome == "cancelled":
        await asyncio.wait_for(started.wait(), 2)
        job.cancel()
        with pytest.raises(asyncio.CancelledError):
            await job
    elif outcome == "outer_timeout":
        await asyncio.wait_for(started.wait(), 2)
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(job, .01)
    else:
        state, reason, diag = await job
        assert state == ("eligible" if outcome == "success" else "unknown")
        if outcome == "network":
            assert reason == "network"
        assert "private" not in str(diag)
    assert page.events == ["Page.navigate", "close", "dispose"]


@pytest.mark.parametrize("outcome", [
    "success", "failed", "cancelled", "stale", "swapped", "unproven", "mock", "no_receipt", "wrong_output",
])
async def test_fresh_generation_ticket_requires_terminal_success(tmp_path, outcome):
    """Exercise the internal proof consumer; no real adapter is installed or enabled."""
    pool = AccountPool(JsonAccountStore(tmp_path / "synthetic.json"), monotonic=lambda: 10.0)
    pool.readiness_enabled = True
    acc = await pool.upsert(Account(id="fictional"))
    scope = pool.readiness_scope(acc)
    await pool.record_readiness(acc, "eligible", None, scope)
    gw = Gateway(pool, MockDriver(delay=0))
    jobs = TaskManager(tmp_path / "synthetic.db")
    req = VideoRequest(prompt="test", model=VIDEO_V2, duration=4, duration_source="api")

    async def runner(progress):
        token = current_job_id.set(job.id)
        try:
            async with pool.lease_account(acc.id):
                note_media_phase(phase="dispatching", dispatchAt=1000, selectedModel=VIDEO_V2,
                                 actualModel=VIDEO_V2, accountId=acc.id, correlation="verified",
                                 remoteRef="job-demo", principalProof="1" * 64,
                                 providerResultRef=None if outcome == "unproven" else "result-demo")
                # The call site requires a reviewed browser adapter. Exercise
                # just the subsequent internal receipt path with a synthetic task.
                gw._defer_generation(acc, scope, req)
                assert "ticket" not in job.model_dump_json() and "fresh_generation" not in job.model_dump_json()
            if outcome == "stale":
                acc.cookies = {"demo": "rotated"}
            if outcome == "cancelled":
                raise asyncio.CancelledError
            if outcome == "failed":
                raise RuntimeError("test rejection")
            if outcome == "swapped":
                note_media_phase(remoteRef="unrelated")
            if outcome != "no_receipt":
                note_media_phase(outputCheck={"artifact_id": "result", "sha256": "2" * 64},
                                 localArtifact={"kind": "video", "routerResultId": "result",
                                                "sha256": ("3" if outcome == "wrong_output" else "2") * 64})
            return {"duration": 4}
        finally:
            current_job_id.reset(token)

    try:
        job = jobs.submit("video", {"model": VIDEO_V2, "simulated": outcome == "mock"}, runner)
        await jobs.wait(job)
        assert job._fresh_generation is None
        if outcome == "success":
            assert job.status == TaskStatus.SUCCEEDED
            assert pool.readiness(acc).next_monotonic == 910
            assert not pool._success_tickets
        else:
            assert pool.readiness(acc).generation_monotonic is None
        assert jobs.get_for_api(job.id)._fresh_generation is None
    finally:
        await jobs.shutdown()


async def test_mock_lease_cannot_emit_real_health_even_with_claimed_proof(tmp_path):
    pool = AccountPool(JsonAccountStore(tmp_path / "synthetic.json"), monotonic=lambda: 10.0)
    pool.readiness_enabled = True
    acc = await pool.upsert(Account(id="fictional"))
    await pool.record_readiness(acc, "eligible", None, pool.readiness_scope(acc))
    gw = Gateway(pool, MockDriver(delay=0))
    jobs = TaskManager(tmp_path / "synthetic.db")
    req = VideoRequest(prompt="test", model=VIDEO_V2, duration=4, duration_source="api")

    async def runner(progress):
        token = current_job_id.set(job.id)
        try:
            async with gw._lease([], None, "video", req):
                note_media_phase(phase="dispatching", dispatchAt=1000, selectedModel=VIDEO_V2,
                                 actualModel=VIDEO_V2, accountId=acc.id, correlation="verified",
                                 remoteRef="job-demo", principalProof="1" * 64, providerResultRef="result-demo")
            note_media_phase(outputCheck={"artifact_id": "result", "sha256": "2" * 64},
                             localArtifact={"kind": "video", "routerResultId": "result", "sha256": "2" * 64})
            return {"duration": 4}
        finally:
            current_job_id.reset(token)

    try:
        job = jobs.submit("video", {"model": VIDEO_V2, "simulated": False}, runner)
        await jobs.wait(job)
        assert job.status == TaskStatus.SUCCEEDED
        assert pool.readiness(acc).generation_monotonic is None and not pool._success_tickets
    finally:
        await jobs.shutdown()
