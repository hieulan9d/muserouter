import asyncio

import pytest

from muse2api.api.routes import videos
from muse2api.errors import InvalidRequest


@pytest.mark.parametrize("actual,match", [(30, True), (29.75, True), (10, False), (None, None)])
def test_prompt_only_chat_video(monkeypatch, actual, match):
    async def inspect(data):
        assert data == b"sample"
        if actual is None:
            raise InvalidRequest("invalid media")
        return {"duration": actual}

    monkeypatch.setattr(videos, "inspect_video", inspect)
    assert asyncio.run(videos._prompt_output("Tạo video dài 30 giây về một chú mèo", b"sample")) == {
        "requested_duration": 30, "actual_duration": actual, "duration_match": match,
    }


@pytest.mark.parametrize("prompt", ["Tạo video", "Tạo video dài 3 giây", "Video với nhạc 10s"])
def test_no_v2_constraints_on_legacy(prompt):
    assert asyncio.run(videos._prompt_output(prompt, b"")) == {}
