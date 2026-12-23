"""Offline V2 input/output, egress and body limit checks. Never contact a provider."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import json
import socket
import wave
from pathlib import Path

import pytest
from PIL import Image

from muse2api.api import middleware
from muse2api.core import media
from muse2api.core import media_refs as refs
from muse2api.errors import InvalidRequest, NotFound


def test_new_public_id_old_reads_and_replaced_links(tmp_path, monkeypatch):
    store = media.MediaStore(tmp_path / "mock-media")
    legacy = "img_0123456789abcdef.png"
    (store.root / legacy).write_bytes(b"legacy")
    name = store.save(b"current", "image/png", prefix="img")
    assert len(name.removeprefix("img_").removesuffix(".png")) == 32
    assert store.path_of(legacy).read_bytes() == b"legacy"
    assert store.path_of(name).read_bytes() == b"current"
    original = Path.is_symlink
    monkeypatch.setattr(Path, "is_symlink", lambda p: p.name == name or original(p))
    for alias in (name, legacy + "\n", "missing.png"):
        with pytest.raises(NotFound, match="^media not found$"):
            store.path_of(alias)


def _png(index=0, size=(8, 6)):
    out = io.BytesIO()
    Image.new("RGB", size, color=(index, 42, 16)).save(out, format="PNG")
    return out.getvalue()


def _item(source, kind="image", role="reference", name="sample", **options):
    return dict(source=source, kind=kind, role=role, name=name, **options)


async def test_images_preserve_wire_order_original_bytes_and_no_payload_in_repr():
    data = [_png(i) for i in range(10)]
    items = [_item(f"data:image/png;base64,{base64.b64encode(raw).decode()}", name=f"private-{i}")
             for i, raw in enumerate(data)]
    result = await refs.load_references(items)
    assert [ref.data for ref in result] == data
    assert [ref.sha256 for ref in result] == [hashlib.sha256(raw).hexdigest() for raw in data]
    assert [ref.name for ref in result] == [f"private-{i}" for i in range(10)]
    assert all((ref.width, ref.height, ref.mime) == (8, 6, "image/png") for ref in result)
    assert "private-" not in repr(result) and "PNG" not in repr(result)
    assert await refs.load_references([]) == []
    with pytest.raises(InvalidRequest, match="Duplicate"):
        await refs.load_references([items[0], _item(data[0], role="character")])


@pytest.mark.parametrize(("kind", "count"), [("image", 11), ("video", 6), ("audio", 6)])
async def test_count_checked_before_any_url_reads(monkeypatch, kind, count):
    monkeypatch.setattr(refs, "fetch_public_media", lambda *_: pytest.fail("must not fetch"))
    with pytest.raises(InvalidRequest, match="Too many"):
        await refs.load_references([_item("https://example.test/media", kind)] * count)


async def test_reference_guards(monkeypatch):
    img = _png()
    for item in [
        _item(b""), _item(img[:30]), _item(img, mime="image/jpeg"),
        _item(img, kind="video"), _item(img, kind="audio"),
        _item("file:///sample.png"), _item("data:image/png;base64,not-valid!"),
        _item("data:image/jpeg;base64," + base64.b64encode(img).decode()),
        _item(_png(size=(8193, 1))),
    ]:
        with pytest.raises(InvalidRequest):
            await refs.load_references([item])
    monkeypatch.setattr(refs, "MAX_TOTAL_BYTES", len(img))
    with pytest.raises(InvalidRequest, match="size"):
        await refs.load_references([_item(img), _item(_png(2))])
    with pytest.raises(InvalidRequest, match="size"):
        await refs.load_references([_item(base64.b64encode(img * 2).decode())])


def test_chunked_base64_boundary():
    raw = bytes(256 * 1024 + 1)
    encoded = base64.b64encode(raw).decode()
    assert refs._decode(encoded, len(raw))[0] == raw
    with pytest.raises(InvalidRequest, match="size"):
        refs._decode(encoded, len(raw) - 1)
    with pytest.raises(InvalidRequest):
        refs._decode("AA==" + encoded, len(raw) + 50)


async def test_pcm_wav_full_decode_and_mixed_order():
    try:
        refs._tool("ffprobe")
        refs._tool("ffmpeg")
    except InvalidRequest:
        pytest.skip("FFmpeg tools unavailable; V2 AV must fail closed")
    out = io.BytesIO()
    with wave.open(out, "wb") as wav:
        wav.setparams((1, 2, 8000, 0, "NONE", ""))
        wav.writeframes(bytes(16000))
    pcm = out.getvalue()
    loaded = await refs.load_references([
        _item(pcm, "audio", "dialogue", mime="audio/x-wav"),
        _item(_png(), "image", "first_frame"),
    ])
    assert [(r.kind, r.role) for r in loaded] == [("audio", "dialogue"), ("image", "first_frame")]
    assert (loaded[0].duration_seconds, loaded[0].mime) == (1.0, "audio/wav")
    with pytest.raises(InvalidRequest):
        await refs.load_references([_item(pcm, "audio", mime="audio/mpeg")])


def _probe(seconds=10, codec="h264", fps="24/1", attached=0):
    video = {"codec_type": "video", "codec_name": codec, "duration": str(seconds),
             "width": 1280, "height": 720, "avg_frame_rate": fps,
             "disposition": {"attached_pic": attached}}
    audio = {"codec_type": "audio", "codec_name": "aac", "sample_rate": "44100", "channels": 2}
    return {"format": {"duration": "30.0"}, "streams": [video, audio]}


@pytest.mark.parametrize("params", [{"seconds": "nan"}, {"seconds": 0}, {"seconds": 61},
                                    {"fps": "121/1"}, {"codec": "unknown"}, {"attached": 1}])
def test_reject_invalid_video_stream(params):
    with pytest.raises(InvalidRequest):
        refs._stream_info(_probe(**params), "video")


async def test_verify_real_video_stream_not_longer_audio_and_cleanup(monkeypatch):
    tempfiles = []
    declared = _probe()
    data = b"\0\0\0\x18ftypisom0000"

    def run(tool, args):
        assert args[args.index("-protocol_whitelist") + 1] == "file"
        path = Path(args[args.index("-i") + 1])
        tempfiles.append(path)
        assert path.read_bytes() == data
        if tool == "ffprobe":
            return json.dumps(declared).encode()
        assert "-xerror" in args and "null" in args
        return b"out_time_us=30000000\nframe=240\nprogress=end\n"

    monkeypatch.setattr(refs, "_run", run)
    info = await refs.inspect_video(data)
    assert info == {"duration": 10., "audio": True, "mime": "video/mp4",
                    "width": 1280, "height": 720, "fps": 24.}
    declared["streams"][0]["duration"] = "30"
    with pytest.raises(InvalidRequest, match="frame count"):
        await refs.inspect_video(data)
    assert len(tempfiles) == 4 and not any(path.parent.exists() for path in tempfiles)


async def test_no_unverified_probe_or_combined_duration(monkeypatch):
    monkeypatch.setattr(refs, "_run", lambda *_: b"{}")
    with pytest.raises(InvalidRequest, match="metadata"):
        await refs.inspect_video(b"\0\0\0\x18ftypisom0000")
    monkeypatch.setattr(refs, "_inspect_av", lambda *_: {"mime": "audio/wav", "duration": 41})
    with pytest.raises(InvalidRequest, match="Combined audio duration"):
        await refs.load_references([_item(bytes(i), "audio") for i in (1, 2, 3)])


class _Sink:
    def __init__(self):
        self.closed = False
        self.data = bytearray()

    def write(self, chunk):
        self.data.extend(chunk)

    async def drain(self):
        pass

    def close(self):
        self.closed = True


def _transport(monkeypatch, answers, replies):
    """Synthetic DNS and connection. Nothing binds or connects to a socket."""
    requests = []

    async def lookup(hostname, *args, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 0)) for ip in answers[hostname]]

    async def connect(ip, port, **kwargs):
        assert kwargs["flags"] == socket.AI_NUMERICHOST
        reader, writer = asyncio.StreamReader(), _Sink()
        requests.append((ip, port, kwargs.get("server_hostname"), writer))
        reader.feed_data(replies.pop(0))
        reader.feed_eof()
        return reader, writer

    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", lookup)
    monkeypatch.setattr(asyncio, "open_connection", connect)
    return requests


async def test_pinned_public_fetch_sni_host_and_redirect(monkeypatch, caplog):
    requests = _transport(monkeypatch, {"origin.test": ["8.8.8.8"], "cdn.test": ["1.1.1.1"]}, [
        b"HTTP/1.1 302 Found\r\nLocation: https://cdn.test/pic?token=dummy\r\n\r\n",
        b"HTTP/1.1 200 OK\r\nContent-Type: image/png\r\nContent-Length: 4\r\n\r\ntest",
    ])
    assert await media.load_image_ref("https://origin.test/pic") == (b"test", "image/png")
    assert [r[:3] for r in requests] == [
        ("8.8.8.8", 443, "origin.test"), ("1.1.1.1", 443, "cdn.test"),
    ]
    assert b"Host: cdn.test" in requests[-1][3].data
    assert all(r[-1].closed for r in requests)
    assert "token=dummy" not in caplog.text


async def test_mixed_answers_refused_on_redirect_without_second_connection(monkeypatch):
    calls = _transport(monkeypatch, {"origin.test": ["1.1.1.1"], "other.test": ["8.8.8.8", "192.0.2.2"]}, [
        b"HTTP/1.1 302 Found\r\nLocation: https://other.test/pic\r\n\r\n",
    ])
    with pytest.raises(InvalidRequest, match="public IP"):
        await media.fetch_public_media("https://origin.test/pic", 8)
    assert len(calls) == 1 and calls[0][3].closed


@pytest.mark.parametrize("response", [
    b"200 OK\r\nContent-Length: 5\r\n\r\nhello",
    b"200 OK\r\n\r\nhello",
    b"200 OK\r\nContent-Encoding: gzip\r\n\r\n",
    b"206 Partial Content\r\nContent-Length: 2\r\n\r\nok",
    b"302 Found\r\nLocation: http://origin.test/pic\r\n\r\n",
])
async def test_public_download_is_bounded_and_no_source_in_error(monkeypatch, response):
    calls = _transport(monkeypatch, {"origin.test": ["1.1.1.1"]}, [b"HTTP/1.1 " + response])
    with pytest.raises(InvalidRequest) as exc:
        await media.fetch_public_media("https://origin.test/pic?token=dummy", 4)
    assert "dummy" not in str(exc.value)
    assert len(calls) == 1 and calls[0][3].closed


@pytest.mark.parametrize("route", ["/v1/videos", "/v1/images/generations", "/v1/images/edits"])
@pytest.mark.parametrize("chunked", [True, False])
def test_media_envelope_limit_before_task(client, auth, route, chunked, monkeypatch):
    monkeypatch.setattr(middleware, "MAX_MEDIA_BODY_BYTES", 10)
    svc = client.app.state.services
    monkeypatch.setattr(svc.tasks, "submit", lambda *a, **kw: pytest.fail("must not submit"))
    monkeypatch.setattr(svc.gateway, "generate_image", lambda *a, **kw: pytest.fail("must not generate"))
    data, mime = b'{"prompt":"sample"}', "application/json"
    if route.endswith("edits"):
        data = b'--test\r\nContent-Disposition: form-data; name="prompt"\r\n\r\nsample\r\n--test--\r\n'
        mime = "multipart/form-data; boundary=test"
    response = client.post(route, headers={**auth, "Content-Type": mime},
                           content=iter([data[:7], data[7:]]) if chunked else data)
    assert response.status_code == 413
    assert response.json()["error"]["code"] == "media_body_too_large"
