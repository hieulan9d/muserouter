"""Tests for muse.ai web DOM underscore/backtick-stripped tool-call extraction."""

from __future__ import annotations

import json

from muse2api.core.tools import extract_tool_calls, format_tools_prompt

MUSE_STUDIO_TOOLS = [
    "canvas_create_generation_flow",
    "generation_get_status",
    "hf_compose",
    "video_qc_inspect",
    "sfx_list",
    "skill_read_file",
]


def test_extract_stripped_json_prefix_and_toolcalls_alias() -> None:
    raw = (
        'json {"toolcalls": [{"name": "canvascreategenerationflow", '
        '"arguments": {"mode": "image", "autoRun": true, "prompt": "Cảnh 1"}}]}'
    )
    calls, remaining = extract_tool_calls(raw, MUSE_STUDIO_TOOLS)
    assert calls is not None and len(calls) == 1
    assert calls[0]["function"]["name"] == "canvas_create_generation_flow"
    assert json.loads(calls[0]["function"]["arguments"]) == {
        "mode": "image",
        "autoRun": True,
        "prompt": "Cảnh 1",
    }
    assert remaining is None


def test_extract_bare_toolcalls_generation_get_status() -> None:
    raw = '{"toolcalls": [{"name": "generationgetstatus", "arguments": {"nodeIds": ["n1"]}}]}'
    calls, remaining = extract_tool_calls(raw, MUSE_STUDIO_TOOLS)
    assert calls is not None and len(calls) == 1
    assert calls[0]["function"]["name"] == "generation_get_status"
    assert json.loads(calls[0]["function"]["arguments"]) == {"nodeIds": ["n1"]}
    assert remaining is None


def test_extract_hf_compose_and_preserve_clean_prose() -> None:
    raw = (
        "Đang dựng phim HyperFrames.\n"
        'json {"toolcalls": [{"name": "hfcompose", "arguments": {"title": "Test"}}]}'
    )
    calls, remaining = extract_tool_calls(raw, MUSE_STUDIO_TOOLS)
    assert calls is not None and len(calls) == 1
    assert calls[0]["function"]["name"] == "hf_compose"
    assert json.loads(calls[0]["function"]["arguments"]) == {"title": "Test"}
    assert remaining == "Đang dựng phim HyperFrames."


def test_extract_additional_underscore_stripped_tools() -> None:
    raw = (
        '{"toolcalls": ['
        '{"name": "videoqcinspect", "arguments": {"key": "video:123"}},'
        '{"name": "sfxlist", "arguments": {}},'
        '{"name": "skillreadfile", "arguments": {"id": "nam-drama-muse-v51", "path": "a.md"}}'
        "]}"
    )
    calls, remaining = extract_tool_calls(raw, MUSE_STUDIO_TOOLS)
    assert calls is not None and len(calls) == 3
    assert [c["function"]["name"] for c in calls] == [
        "video_qc_inspect",
        "sfx_list",
        "skill_read_file",
    ]
    assert remaining is None


def test_format_tools_prompt_discourages_prose_only_and_web_media() -> None:
    prompt = format_tools_prompt([
        {"function": {"name": "canvas_create_generation_flow", "description": "Create flow", "parameters": {}}},
    ])
    assert "prose-only" in prompt
    assert "Never generate images or videos directly" in prompt
