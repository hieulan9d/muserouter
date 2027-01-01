"""skill_agent turns in a real Chromium against a stand-in for the muse.ai page.

muse.ai is mapped to a local server, so nothing here reaches Muse. The stand-in has the
traps of the real page: footage of the customer listed like a result, old results that load
late, a send button that is off while files upload, answers without a file.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import shutil
import socket
import ssl
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from muse2api.core.media_refs import _tool
from muse2api.drivers.browser.chromium import find_chromium
from muse2api.edit_v2 import browser_pool, muse_page
from muse2api.edit_v2.browser_pool import EditSandboxBrowserPool, RealCDPBackend
from muse2api.edit_v2.executor import MuseCloudV2Executor, RenderJobSpec
from muse2api.edit_v2.models import EditV2Error

pytestmark = pytest.mark.skipif(
    not (find_chromium() and shutil.which("openssl")), reason="needs Chromium and openssl")

PAGE = r"""<!doctype html><meta charset=utf-8><body><div id=log></div>
<form onsubmit="return false"><div id=chips></div><input type=file multiple hidden>
<textarea></textarea><button type=button aria-label="Send" id=send>go</button></form><script>
const $=q=>document.querySelector(q); let files=[], uploading=0;
if (LOGGED_OUT) { document.body.innerHTML='<button>Sign in</button>'; history.replaceState(0,'','/login'); }
const sha=async b=>[...new Uint8Array(await crypto.subtle.digest('SHA-256',b))].map(x=>x.toString(16).padStart(2,'0')).join('');
async function video(url,parent){const d=document.createElement('div');d.dataset.testid='hatch-chat-attachment-presentation-video';
  const v=document.createElement('video');v.src=URL.createObjectURL(await (await fetch(url)).blob());d.append(v);parent.append(d)}
async function show(m){const d=document.createElement('div');d.className=m.agent?'hatch-agent-bubble-bg-x':'user';d.textContent=m.text;
  $('#log').append(d);for(const u of m.videos)await video(u,$('#log'))}
function chips(){ $('#chips').replaceChildren(...files.map(f=>{const b=document.createElement('button');b.type='button';
  b.setAttribute('aria-label','Remove '+f.name);b.textContent='x';return b}));
  if(uploading){const p=document.createElement('i');p.setAttribute('role','progressbar');p.textContent='up';$('#chips').append(p)}
  $('#send').disabled=uploading>0}
$('input').onchange=e=>{for(const f of e.target.files)files.push(f);uploading++;chips();setTimeout(()=>{uploading--;chips()},500)};
$('#send').onclick=async()=>{const text=$('textarea').value;$('textarea').value='';const sent=files;files=[];chips();
  const stop=document.createElement('button');stop.setAttribute('aria-label','Stop');stop.textContent='stop';
  stop.onclick=()=>{fetch('/api/stop',{method:'POST'});stop.remove()};document.body.append(stop);
  const list=[];for(const f of sent){const b=await f.arrayBuffer();list.push({name:f.name,sha:await sha(b)});
    await fetch('/api/file/'+f.name,{method:'POST',body:b})}
  const r=await(await fetch('/api/send',{method:'POST',body:JSON.stringify({path:location.pathname,text,files:list})})).json();
  history.replaceState(0,'',r.path);await show(r.user);if(r.card){const c=document.createElement('div');
  c.className='hatch-agent-bubble-bg-x';c.innerHTML=r.card;$('#log').append(c)}await new Promise(d=>setTimeout(d,r.delay));
  if(stop.isConnected){await show(r.answer);stop.remove()}};
setTimeout(async()=>{for(const m of await(await fetch('/api/history'+location.pathname)).json())await show(m)},700);
</script>"""


def _mp4(path: Path, size: str, freq: int) -> bytes:
    subprocess.run([_tool("ffmpeg"), "-y", "-loglevel", "error", "-f", "lavfi", "-i", f"testsrc=s={size}:d=1",
                    "-f", "lavfi", "-i", f"sine=frequency={freq}:duration=1", "-c:v", "libx264", "-preset", "ultrafast",
                    "-pix_fmt", "yuv420p", "-c:a", "aac", str(path)], check=True)
    return path.read_bytes()


class FakeMuse:
    def __init__(self, tmp: Path) -> None:
        self.tmp, self.blobs, self.threads, self.sends, self.stops = tmp, {}, {}, [], 0
        self.logged_out = False
        self.card = ""  # markup of a step that Muse shows while it works
        self.extra: dict[str, str] = {}  # markup that a page of this path shows from the start
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-subj", "//CN=muse.ai"
                        if Path("C:/").exists() else "/CN=muse.ai", "-keyout", str(tmp / "k.pem"), "-out", str(tmp / "c.pem")],
                       check=True, capture_output=True)
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_: Any) -> None: ...

            def reply(self, body: bytes, kind: str) -> None:
                self.send_response(200)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self) -> None:
                if self.path.startswith("/blob/"):
                    self.reply(fake.blobs[self.path[6:]], "video/mp4")
                elif self.path.startswith("/api/history"):
                    self.reply(json.dumps(fake.threads.get(self.path[12:], [])).encode(), "application/json")
                else:
                    self.reply(PAGE.replace("LOGGED_OUT", json.dumps(fake.logged_out)).replace(
                        "<div id=log></div>", "<div id=log></div>" + fake.extra.get(self.path, "")).encode(), "text/html")

            def do_POST(self) -> None:
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                if self.path.startswith("/api/file/"):
                    fake.blobs[self.path[10:]] = body
                    return self.reply(b"{}", "application/json")
                if self.path == "/api/stop":
                    fake.stops += 1
                    return self.reply(b"{}", "application/json")
                self.reply(json.dumps(fake.answer(json.loads(body))).encode(), "application/json")

        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(tmp / "c.pem", tmp / "k.pem")
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.socket = ctx.wrap_socket(self.server.socket, server_side=True)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def answer(self, req: dict[str, Any]) -> dict[str, Any]:
        path = req["path"] if req["path"] != "/thread/new" else f"/thread/t{len(self.threads) + 1}"
        self.sends.append({**req, "path": path})
        user = {"agent": False, "text": "me", "videos": ["/blob/" + f["name"] for f in req["files"] if f["name"].endswith(".mp4")]}
        found = re.search(r"<CUSTOMER_EDIT_INSTRUCTION[^>]*>\n(.*)\n</CUSTOMER", req["text"], re.S)
        wish, videos, text = found.group(1) if found else req["text"], [], "Done."
        if "SILENT" in wish:
            text = "I saved it in my workspace."
        elif "QUOTA" in wish:
            text = "You've reached your weekly limit."
        else:
            size = "320x320" if "WRONGSIZE" in wish else "720x1280"
            name = f"out{len(self.sends)}.mp4"
            self.blobs[name] = _mp4(self.tmp / name, size, 300 + 40 * len(self.sends))
            videos = ["/blob/" + name]
        reply = {"agent": True, "text": f"{text} #{len(self.sends)}", "videos": videos}
        self.threads.setdefault(path, []).extend([user, reply])
        return {"path": path, "user": user, "answer": reply, "card": self.card, "delay": 60000 if "SLOW" in wish else 1200}


@pytest.fixture
async def muse(tmp_path, monkeypatch):
    monkeypatch.setattr(browser_pool, "TEXT_ONLY_SETTLE_S", 5.0)
    fake = FakeMuse(tmp_path)
    fake.rules = f"--host-resolver-rules=MAP * 127.0.0.1:{fake.server.server_port}"
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    real = subprocess.Popen

    def popen(args: list[str], **kw: Any) -> Any:
        if any(str(a).startswith("--remote-debugging-port") for a in args):
            args = [*args[:-1], fake.rules,
                    "--ignore-certificate-errors", "--no-sandbox", args[-1]]
        return real(args, **kw)

    monkeypatch.setattr(browser_pool.subprocess, "Popen", popen)
    pool = EditSandboxBrowserPool(backend=RealCDPBackend(cdp_port=port, profile_dir=tmp_path / "profile"))
    source = tmp_path / "source.mp4"
    _mp4(source, "720x1280", 200)
    pack = tmp_path / "pack.zip"
    pack.write_bytes(b"PK-demo")
    fake.executor = MuseCloudV2Executor(skill_agent_enabled=True, browser_pool=pool)
    fake.pool, fake.source, fake.pack, fake.urls = pool, source, pack, {}
    yield fake
    await pool.shutdown()
    fake.server.shutdown()


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


async def turn(muse: Any, wish: str, *, project: str = "p1", index: int = 1, previous: Any = None,
               known: tuple[str, ...] = (), active: Any = lambda: None, proxy: str | None = None,
               audit: Any = None) -> Any:
    job = f"job{time.monotonic_ns()}"
    return await muse.executor.render_skill_agent(RenderJobSpec(
        job_id=job, project_id=project, account_ref="acc", lease_ref="lease", generation=1,
        timeline={"ratio": "9:16", "tracks": {"V1": [{"id": "c", "asset_id": "ast_v", "in_ms": 0, "out_ms": 1000}]}},
        output={"height_class": 720, "aspect_ratio": "9:16", "mode": "export"},
        asset_map={"ast_v": {"path": muse.source, "kind": "video", "sha256": _sha(muse.source)},
                   "ast_p": {"path": muse.pack, "kind": "skill_pack", "sha256": _sha(muse.pack)}},
        work_dir=muse.tmp / "work" / job, output_path=muse.tmp / "results" / f"{job}.mp4",
        on_progress=lambda *_: None, assert_active=active, edit_mode="skill_agent", turn_index=index,
        instruction=wish, skill_bundle={"skill_pack_asset_id": "ast_p", "digest": "d"},
        remote_thread_url=muse.urls.get(project), previous_result=previous, known_results=list(known),
        account_proxy_url=proxy, account_cookies={"hatch_sess": "x", "__Host-id": "y"},
        on_audit=audit, on_thread_url=lambda url: muse.urls.__setitem__(project, url)))


def names(send: dict[str, Any]) -> list[str]:
    return [f["name"].split("_")[1] for f in send["files"]]


async def test_turns_stay_in_their_project_and_bring_their_own_video(muse):
    first = await turn(muse, "cut it")
    assert first.sha256 == hashlib.sha256(muse.blobs["out1.mp4"]).hexdigest() != _sha(muse.source)
    assert names(muse.sends[0]) == ["ast", "skill"]
    assert "input_ast_v.mp4 | video | ast_v" in muse.sends[0]["text"]
    prev = {"path": str(first.path), "sha256": first.sha256}

    second = await turn(muse, "bigger text", index=2, previous=prev, known=(first.sha256,))
    assert second.sha256 == hashlib.sha256(muse.blobs["out2.mp4"]).hexdigest()
    assert muse.sends[1]["files"] == [] and muse.sends[1]["path"] == muse.sends[0]["path"]
    assert "already has a delivered version" in muse.sends[1]["text"]

    await turn(muse, "other film", project="p2")
    assert muse.sends[2]["path"] != muse.sends[0]["path"] and names(muse.sends[2]) == ["ast", "skill"]

    # Back to the first project after its tab was closed: same thread, old results ignored.
    await muse.pool.dispose_lease_context("acc", "lease", 1)
    third = await turn(muse, "fade out", index=3, previous=prev, known=(first.sha256, second.sha256))
    assert muse.sends[3]["path"] == muse.sends[0]["path"]
    assert third.sha256 == hashlib.sha256(muse.blobs["out4.mp4"]).hexdigest()

    # The thread is gone on Muse: a new one gets the latest version as a file.
    muse.threads.pop(muse.sends[0]["path"])
    await muse.pool.dispose_lease_context("acc", "lease", 1)
    muse_page_wait, muse_page.PAGE_READY_S = muse_page.PAGE_READY_S, 10.0
    try:
        await turn(muse, "again", index=4, previous=prev, known=(first.sha256,))
    finally:
        muse_page.PAGE_READY_S = muse_page_wait
    assert names(muse.sends[4]) == ["ast", "skill", "previous"]


async def test_no_video_is_asked_for_then_reported(muse):
    muse_answer = muse.answer
    result = await turn(muse, "SILENT cut")  # the follow-up brings the file
    assert result.width == 720 and "attach the final .mp4" in muse.sends[1]["text"]
    muse.answer = lambda req: muse_answer({**req, "text": "SILENT"})
    with pytest.raises(EditV2Error) as failed:
        await turn(muse, "SILENT forever", project="p2")
    assert failed.value.code == "VIDEO_NOT_GENERATED" and len(muse.sends) == 5


async def test_wrong_size_is_exported_again_and_limit_is_named(muse):
    result = await turn(muse, "WRONGSIZE")
    assert (result.width, result.height) == (720, 1280) and "exactly 720x1280" in muse.sends[1]["text"]
    with pytest.raises(EditV2Error) as failed:
        await turn(muse, "QUOTA", index=2)
    assert failed.value.code == "MUSE_QUOTA_EXHAUSTED"


async def test_cancel_stops_muse_and_the_account_can_go_on(muse):
    task = asyncio.create_task(turn(muse, "SLOW"))
    while not muse.sends:  # noqa: ASYNC110
        await asyncio.sleep(0.1)
    await asyncio.sleep(1)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert muse.stops == 1 and muse.pool.active_count == 0
    assert (await turn(muse, "cut it")).width == 720


async def test_signed_out_account_is_named(muse):
    muse.logged_out = True
    with pytest.raises(EditV2Error) as failed:
        await turn(muse, "cut it")
    assert failed.value.code == "MUSE_LOGIN_REQUIRED" and not muse.sends


async def _socks(reader: Any, writer: Any, seen: list[str], muse_port: int, password: bytes) -> None:
    """SOCKS5 with a password that leads every name to the stand-in page."""
    await reader.readexactly(3)
    writer.write(b"\x05\x02")
    await reader.readexactly(1)
    user = await reader.readexactly((await reader.readexactly(1))[0])
    ok = await reader.readexactly((await reader.readexactly(1))[0]) == password and user == b"u"
    writer.write(b"\x01" + (b"\x00" if ok else b"\x01"))
    if not ok:
        return
    await reader.readexactly(4)
    seen.append((await reader.readexactly((await reader.readexactly(1))[0])).decode())
    await reader.readexactly(2)
    up_reader, up = await asyncio.open_connection("127.0.0.1", muse_port)
    writer.write(b"\x05\x00\x00\x01\x7f\x00\x00\x01\x00\x00")

    async def pump(a: Any, b: Any) -> None:
        while data := await a.read(65536):
            b.write(data)
            await b.drain()
        b.close()

    await asyncio.gather(pump(reader, up), pump(up_reader, writer), return_exceptions=True)


@pytest.fixture
async def socks(muse):
    # Without the proxy no name resolves, so a direct connection cannot pass unnoticed.
    muse.rules = "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"
    seen: list[str] = []
    server = await asyncio.start_server(
        lambda r, w: _socks(r, w, seen, muse.server.server_port, b"pw"), "127.0.0.1", 0)
    yield server.sockets[0].getsockname()[1], seen
    server.close()


async def test_sign_in_button_shown_while_loading_is_not_signed_out(muse, monkeypatch):
    real, first = muse_page.MusePage._page, time.monotonic()

    async def loading(self):
        return {"loginRequired": True, "path": "/"} if time.monotonic() - first < 6 else await real(self)

    monkeypatch.setattr(muse_page.MusePage, "_page", loading)
    assert (await turn(muse, "cut it")).width == 720


async def test_page_that_hangs_is_reloaded_then_described(muse, monkeypatch):
    real, opened = muse_page.MusePage._page, []
    navigate = muse_page.MusePage._navigate

    async def count(self, url):
        opened.append(url)
        return await navigate(self, url)

    async def hangs(self):
        return {"ready": False, "connecting": True, "path": "/thread/new"} if len(opened) < 2 else await real(self)

    monkeypatch.setattr(muse_page.MusePage, "_navigate", count)
    monkeypatch.setattr(muse_page.MusePage, "_page", hangs)
    monkeypatch.setattr(muse_page, "RELOAD_AFTER_S", 2.0)
    assert (await turn(muse, "cut it")).width == 720 and len(opened) == 2
    await muse.pool.dispose_lease_context("acc", "lease", 1)
    muse.urls.clear()
    opened.clear()

    async def always(self):
        return {"ready": False, "connecting": True}

    monkeypatch.setattr(muse_page.MusePage, "_page", always)
    monkeypatch.setattr(muse_page, "PAGE_READY_S", 2.0)
    with pytest.raises(EditV2Error) as failed:
        await turn(muse, "again", index=2)
    assert failed.value.code == "MUSE_PAGE_TIMEOUT" and "connecting=True" in str(failed.value)


SPINNER = '<aside><div class="animate-spin" style="width:9px;height:9px">o</div></aside>'


async def test_spinner_of_an_old_thread_is_not_a_running_turn(muse):
    first = await turn(muse, "cut it")
    await muse.pool.dispose_lease_context("acc", "lease", 1)
    muse.extra[muse.sends[0]["path"]] = SPINNER
    second = await turn(muse, "bigger text", index=2, known=(first.sha256,),
                        previous={"path": str(first.path), "sha256": first.sha256})
    assert second.sha256 == hashlib.sha256(muse.blobs["out2.mp4"]).hexdigest()
    assert muse.sends[1]["path"] == muse.sends[0]["path"]


async def test_stuck_old_thread_is_left_for_a_new_one_with_the_last_version(muse, monkeypatch):
    monkeypatch.setattr(muse_page, "SETTLE_S", 4.0)
    first = await turn(muse, "cut it")
    await muse.pool.dispose_lease_context("acc", "lease", 1)
    muse.extra[muse.sends[0]["path"]] = '<button aria-label="Stop generating">stop</button>'
    await turn(muse, "bigger text", index=2, known=(first.sha256,),
               previous={"path": str(first.path), "sha256": first.sha256})
    assert muse.sends[1]["path"] != muse.sends[0]["path"] and "previous" in names(muse.sends[1])
    assert muse.urls["p1"].endswith(muse.sends[1]["path"])
    await muse.pool.dispose_lease_context("acc", "lease", 1)
    muse.extra["/thread/new"] = muse.extra[muse.sends[0]["path"]]
    with pytest.raises(EditV2Error) as failed:
        await turn(muse, "other", project="p9")
    assert failed.value.code == "ACCOUNT_BUSY" and "stop button" in str(failed.value)


async def test_account_goes_out_through_its_own_proxy(muse, socks):
    port, seen = socks
    assert (await turn(muse, "cut it", proxy=f"socks5://u:pw@127.0.0.1:{port}")).width == 720
    assert "muse.ai" in seen and len(muse.sends) == 1
    relay = next(iter(muse.pool.backend._relays.values()))
    await muse.pool.dispose_lease_context("acc", "lease", 1)
    assert not muse.pool.backend._relays and relay._server is None


async def test_dead_proxy_never_falls_back_to_a_direct_connection(muse, socks):
    port, _ = socks
    with pytest.raises(EditV2Error) as failed:
        await turn(muse, "cut it", proxy=f"socks5://u:wrong@127.0.0.1:{port}")
    assert failed.value.code == "MUSE_PROXY_FAILED" and "wrong" not in str(failed.value)
    assert not muse.sends and muse.pool.active_count == 0 and not muse.pool.backend._relays


async def test_unreachable_muse_says_why(muse, socks):
    with pytest.raises(EditV2Error) as failed:
        await turn(muse, "cut it")
    assert failed.value.code == "MUSE_PAGE_TIMEOUT" and "net::ERR" in str(failed.value)


@pytest.mark.parametrize("card", [
    "<button>Generating video</button>",
    '<div data-testid="hatch-subagent-card"><span>SUBAGENT 01</span><p>Launched subagent to recreate realistic video</p></div>',
    '<div data-testid="hatch-tool-call"><code>media.generate_single_video(prompt="beach, no text")</code></div>',
    '<p>Started generating your 10-second video, please wait.</p>',
])
async def test_generation_shown_on_the_page_is_stopped_at_once(muse, card):
    muse.card = card
    seen: list[str] = []
    started = time.monotonic()
    with pytest.raises(EditV2Error) as failed:
        await turn(muse, "SLOW", audit=lambda event, detail: seen.append(detail))
    assert failed.value.code == "GENERATIVE_TOOL_BLOCKED" and "MuseViral" in str(failed.value)
    assert time.monotonic() - started < 50 and len(seen) == 1 and muse.stops == 1
    assert muse.pool.active_count == 0
    # A video that was still on its way must not become the result of the next turn.
    muse.card = ""
    await turn(muse, "cut it", index=2)
    assert muse.sends[1]["path"] != muse.sends[0]["path"]


async def test_steps_of_an_edit_and_an_old_generation_do_not_stop_the_turn(muse):
    muse.card = ('<div data-testid="hatch-tool-call"><button>Generating final video</button><code>ffmpeg -i a.mp4 out.mp4</code></div>'
                 "<button>Creating the output video</button><button>Generating subtitle images</button>"
                 "<p>As the policy says, I will not call <code>generate_video</code>. Creating your video with ffmpeg.</p>")
    first = await turn(muse, "cut it")
    muse.threads[muse.sends[0]["path"]][-1]["text"] = "Started generating your 10-second video"
    await muse.pool.dispose_lease_context("acc", "lease", 1)
    await turn(muse, "bigger text", index=2, known=(first.sha256,), previous={"path": str(first.path), "sha256": first.sha256})
    assert muse.sends[1]["path"] == muse.sends[0]["path"]
