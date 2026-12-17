"""Output-duration gates, local decoder fixtures, and no-replay persistence."""

from __future__ import annotations

import hashlib

import pytest

from muse2api.accounts.media import VerifiedCombination
from muse2api.accounts.pool import AccountPool
from muse2api.accounts.store import JsonAccountStore
from muse2api.core.media import MediaStore
from muse2api.core.media_refs import _tool
from muse2api.core.models import VIDEO_V2
from muse2api.drivers.base import MediaResult, VideoRequest
from muse2api.drivers.mock import _mock_video
from muse2api.errors import Conflict, InvalidRequest, NoAccountAvailable, UpstreamTimeout
from muse2api.services.media_output import verify_output
from muse2api.services.tasks import TaskManager, TaskStatus, note_media_phase


def _req(duration):
    return VideoRequest(prompt="A blue mug at dawn", model=VIDEO_V2, size="1:1", duration=duration)


def test_verified_auto_matches_only_auto_without_weakening_other_fields():
    auto = VerifiedCombination(VIDEO_V2, None, "1:1")
    timed = VerifiedCombination(VIDEO_V2, 10, "1:1")
    assert auto.accepts(_req(None)) and auto.public()["duration"] is None
    assert timed.accepts(_req(10))
    for wrong in (0, 5, 10, 30, True):
        assert not auto.accepts(_req(wrong))
    assert not auto.accepts(VideoRequest(prompt="test", model=VIDEO_V2, size="16:9"))
    assert not timed.accepts(_req(None)) and not timed.accepts(_req(10.0))


async def test_auto_shares_long_video_lane_without_substituting_seconds(tmp_path):
    pool = AccountPool(JsonAccountStore(tmp_path / "accounts.json"), acquire_timeout=0.01)
    candidate = _req(None)
    async with pool._media_limit(candidate):
        async with pool._media_limit(_req(10)):
            pass  # short requests do not reserve the long lane
        for seconds in (None, 30):
            with pytest.raises(NoAccountAvailable):
                async with pool._media_limit(_req(seconds)):
                    pytest.fail("Exactly one potential long video at a time")
    async with pool._media_limit(_req(30)):
        assert candidate.duration is None


def _requires_local_decoder():
    try:
        _tool("ffprobe")
        _tool("ffmpeg")
    except InvalidRequest:
        pytest.skip("A local FFmpeg fixture requires ffmpeg and ffprobe")


@pytest.mark.parametrize(("requested", "source", "measured", "error"), [
    (None, "auto", 12, None),
    (30, "prompt", 30, None),
    (10, "both", 9.75, None),
    (10, "api", 10.25, None),
    (10, None, 10, None),
    (None, None, 10, "output_duration_unverified"),
    (30, "prompt", 10, "output_duration_mismatch"),
    (10, "api", 11, "output_duration_mismatch"),
    (None, "auto", None, "output_invalid"),
])
async def test_ffprobe_output_and_restart_never_replay(tmp_path, requested, source, measured, error):
    _requires_local_decoder()
    path = tmp_path / "tasks.json"
    media = MediaStore(tmp_path / "private")
    manager = TaskManager(path, private_media=media)
    await manager.load()
    # Tiny synthetic motion and audio. Neither mock nor verifier calls Muse.
    data = _mock_video("1:1", measured) if measured is not None else b"broken video fixture"
    calls = []
    req = {"model": VIDEO_V2, "duration": requested, "simulated": True,
           "size": "1:1", "private_output": True, "input_manifest": []}
    if source is not None:
        req["duration_source"] = source

    async def run(_):
        calls.append(1)
        note_media_phase(phase="dispatching")
        return await verify_output(task, media, MediaResult(data, "video/mp4", "video", actual_model=VIDEO_V2))

    task = manager.submit("video", req, run, idempotency_key="duration-fixture")
    await manager.wait(task)
    try:
        metrics = task.execution["outputCheck"]
        assert metrics["requested_duration"] == requested
        assert metrics.get("duration_source") == source
        assert metrics["sha256"] == hashlib.sha256(data).hexdigest()
        assert media.path_of(metrics["artifact_id"]).read_bytes() == data
        if measured is not None:
            assert metrics["duration"] == metrics["actual_duration"] == pytest.approx(measured, abs=0.001)
        if error is None:
            assert task.status == TaskStatus.SUCCEEDED and task.result == metrics
        else:
            assert task.status == TaskStatus.FAILED and task.error["code"] == error
            assert task.error["retryable"] is False and task.error["acceptance"] == "accepted"
            assert task.execution["state"] == "output_rejected"
    finally:
        await manager.shutdown()
    reopened = TaskManager(path, private_media=media)
    await reopened.load()
    try:
        copy = reopened.find_persisted_by_key("video", "duration-fixture")
        assert copy.id == task.id and copy.execution["outputCheck"] == metrics and calls == [1]
        with pytest.raises(Conflict, match="reserved this operation"):
            reopened.submit("video", req, run, idempotency_key="duration-fixture")
        reopened.clear()
        with pytest.raises(Conflict, match="Prior V2 submission history removed"):
            reopened.submit("video", req, run, idempotency_key="duration-fixture")
    finally:
        await reopened.shutdown()


async def test_uncertain_auto_keeps_original_null_and_dispatch_id_after_reopen(tmp_path):
    path = tmp_path / "tasks.json"
    manager = TaskManager(path)
    calls = []

    async def run(_):
        calls.append(1)
        note_media_phase(phase="dispatching", requestedSeconds=None)
        raise UpstreamTimeout("No known provider response", code="media_submission_unknown")

    req = {"model": VIDEO_V2, "duration": None, "duration_source": "auto", "private_output": True}
    await manager.load()
    try:
        task = manager.submit("video", req, run, idempotency_key="same-logical-request")
        await manager.wait(task)
        assert task.execution["state"] == "paused_unknown"
    finally:
        await manager.shutdown()
    reopened = TaskManager(path)
    await reopened.load()
    try:
        retry = reopened.find_persisted_by_key("video", "same-logical-request")
        assert retry.id == task.id and calls == [1]
        with pytest.raises(Conflict, match="reserved this operation"):
            reopened.submit("video", req, run, idempotency_key="same-logical-request")
        assert retry.request["duration_source"] == "auto" and retry.request["duration"] is None
        assert retry.execution["requestedSeconds"] is None
        assert retry.error["acceptance"] == "unknown" and retry.error["retryable"] is False
    finally:
        await reopened.shutdown()
