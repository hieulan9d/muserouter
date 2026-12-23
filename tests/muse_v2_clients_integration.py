"""Run standalone Python/Node from empty dirs against a local MockDriver.

This optional integration harness requires project dev dependencies, Node.js,
FFmpeg and ffprobe; the clients themselves do not import the project.
"""
from __future__ import annotations

import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

from fastapi.testclient import TestClient

from muse2api.app import create_app
from muse2api.config import Settings
from muse2api.drivers.mock import MockDriver, _solid_png

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples" / "muse-v2"


def main(tmp: Path) -> None:
    key = secrets.token_hex(24)
    settings = Settings(
        _env_file=None, data_dir=tmp / "router", driver="mock", api_key=key,
        admin_key=secrets.token_hex(24), keepalive_enabled=False,
    )
    seen = Counter()
    drop_reply: set[str] = set()
    sent_generation: list[dict] = []
    corrupt = set()
    app = create_app(settings, MockDriver(delay=0))
    # Only host pressure sampling is synthetic. Other suites can consume RAM
    # concurrently; leave the actual admission queue and runner behavior intact.
    app.state.services.resources._metrics = lambda: {
        "cpu_percent": 5, "ram_percent": 30, "disk_percent": 10,
        "process_mb": 32, "children_mb": 0,
    }

    with TestClient(app, follow_redirects=False) as app_client:
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def proxy(self):
                path = self.path.removeprefix("/demo")
                seen[self.command, path] += 1
                n = int(self.headers.get("Content-Length", "0"))
                body = self.rfile.read(n) if n else None
                if self.command == "POST" and path in {"/v1/images/generations", "/v1/videos"}:
                    sent_generation.append(json.loads(body))
                headers = {k: v for k, v in self.headers.items() if k.lower() in {
                    "authorization", "content-type", "idempotency-key",
                }}
                r = app_client.request(self.command, path, content=body, headers=headers)
                assert "Set-Cookie" not in r.headers
                if self.command == "POST" and path in drop_reply and not r.is_error:
                    drop_reply.remove(path)
                    self.connection.shutdown(socket.SHUT_RDWR)
                    self.close_connection = True
                    return
                data = r.content
                if path in corrupt and r.is_success and data:
                    data = data[:-1] + bytes([data[-1] ^ 1])
                self.send_response(r.status_code)
                for header in ("Content-Type", "Retry-After", "X-Muse-SHA256", "X-Muse-Artifact-State"):
                    if header in r.headers:
                        self.send_header(header, r.headers[header])
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = proxy

        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            worker = Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                def env_for(token: str) -> dict[str, str]:
                    return dict(os.environ, MUSE_ROUTER_API_KEY=token,
                                PYTHONIOENCODING="cp1252",
                                MUSE_ROUTER_BASE_URL=f"http://127.0.0.1:{server.server_port}/demo/v1")

                # Exercise upload once; only opaque file_id(s) in client request files.
                response = app_client.post("/v1/files", headers={"Authorization": f"Bearer {key}"},
                                           data={"kind": "image"},
                                           files={"file": ("fixture.png", _solid_png(64, 64, (77, 80, 91)), "image/png")})
                response.raise_for_status()
                file_id = response.json()["id"]

                for label, exe, script, route, model, media_suffix, prompt, fields, source, requested in (
                    ("python-image", sys.executable, "client.py", "/v1/images/generations", "muse-image-2.0",
                     ".png", "Synthetic test lamp.", {}, None, None),
                    ("node-prompt", shutil.which("node"), "client.mjs", "/v1/videos", "muse-video-2.0",
                     ".mp4", "Tạo video dài 4 giây, máy quay tiến chậm.", {}, "prompt", 4),
                    ("python-auto", sys.executable, "client.py", "/v1/videos", "muse-video-2.0",
                     ".mp4", "Máy quay tiến chậm. Ba cảnh, mỗi cảnh 5s, 30 fps, 9:16.", {}, "auto", None),
                    ("node-explicit", shutil.which("node"), "client.mjs", "/v1/videos", "muse-video-2.0",
                     ".mp4", "Camera moves slowly.", {"seconds": 4}, "api", 4),
                ):
                    assert exe, label
                    cwd = tmp / label
                    cwd.mkdir()
                    assert not list(cwd.iterdir())
                    shutil.copyfile(EXAMPLES / script, cwd / script)
                    request = {"model": model, "size": "1:1", "prompt": prompt, **fields,
                               "reference_images": [{"file_id": file_id, "role": "reference", "order": 0}]}
                    (cwd / "request.json").write_text(json.dumps(request, ensure_ascii=False), encoding="utf-8")
                    before = seen["POST", route]
                    drop_reply.add(route)

                    def run(*args, code=0, token=key, exe=exe, script=script, cwd=cwd, label=label):
                        result = subprocess.run([exe, script, *args], cwd=cwd, env=env_for(token),
                                                timeout=70, text=True, encoding="utf-8",
                                                capture_output=True, check=False)
                        assert result.returncode == code, (label, args, result.stdout, result.stderr)
                        assert key not in result.stdout + result.stderr
                        return result.stdout

                    run()
                    assert seen["POST", route] == before
                    preflight_report = json.loads(run("--preflight", "request.json"))
                    assert any("mô phỏng" in warning for warning in preflight_report["warnings"])
                    if source:
                        assert preflight_report["duration_source"] == source
                        assert preflight_report["requested_duration"] == requested
                        assert preflight_report["duration"] == requested
                    if label == "node-prompt":
                        example = EXAMPLES / "payloads" / "prompt-duration-video.json"
                        (cwd / "30s.json").write_bytes(example.read_bytes())
                        long = json.loads(run("--preflight", "30s.json"))
                        assert long["duration_source"] == "prompt" and long["requested_duration"] == 30
                        collection = json.loads((EXAMPLES / "MuseRouter-V2.postman_collection.json").read_text(encoding="utf-8"))
                        for case_label, fixture in (
                            ("prompt-only 30s", "prompt-duration-video.json"), ("auto duration", "auto-duration-video.json"),
                        ):
                            items = [item for item in collection["item"] if case_label in item["name"]]
                            assert len(items) == 2
                            reference = json.loads((EXAMPLES / "payloads" / fixture).read_text(encoding="utf-8"))
                            for item in items:
                                assert json.loads(item["request"]["body"]["raw"]) == reference
                        invalid = {**request, "duration": 10}
                        (cwd / "conflict.json").write_text(json.dumps(invalid, ensure_ascii=False), encoding="utf-8")
                        run("--submit", "conflict.json", "--allow-mock", code=2)
                        assert not (cwd / ".muse-operation.json").exists()
                    assert seen["POST", route] == before
                    run("--submit", "request.json", "--allow-mock", code=2)
                    assert route not in drop_reply and seen["POST", route] == before + 1
                    observed = sent_generation[-1]
                    assert observed["prompt"] == prompt and observed["reference_images"] == request["reference_images"]
                    if source:
                        assert observed == request  # no default/new duration or submit-only mutation
                    journal = cwd / ".muse-operation.json"
                    saved = journal.read_text(encoding="utf-8")
                    assert key not in saved and file_id not in saved and request["prompt"] not in saved
                    if source:
                        summary = json.loads(saved)
                        assert summary["duration_source"] == source and summary["duration"] == requested
                    if label == "node-explicit":
                        # Simulate re-opening an older journal (prior client persisted integral duration only).
                        summary.pop("duration_source")
                        journal.write_text(json.dumps(summary), encoding="utf-8")
                    run("--submit", "request.json", "--allow-mock", code=2)  # original journal survives
                    run("--resume", code=2, token=secrets.token_hex(24))  # changed scope
                    assert seen["POST", route] == before + 1
                    command = json.loads(run("--resume").splitlines()[0])
                    assert command["status"] == "succeeded"
                    if source:
                        assert command["duration_source"] == source and command["requested_duration"] == requested
                        assert command["actual_duration"] > 0
                        if requested is not None:
                            assert abs(command["actual_duration"] - requested) <= 0.25
                    path = f"/v1/jobs/{command['id']}/result"
                    assert app_client.get(path).status_code in {401, 403, 404}
                    corrupt.add(path)
                    run("--resume", "--out", "wrong" + media_suffix, code=2)
                    assert not (cwd / ("wrong" + media_suffix)).exists()
                    corrupt.remove(path)
                    output = "result" + media_suffix
                    assert "sha256=" in run("--resume", "--out", output)
                    assert (cwd / output).stat().st_size > 0
                    assert seen["GET", path] == 2 and seen["POST", route] == before + 1
                    if source:
                        print(f"{label}: duration_source={source}, requested={requested}, actual={command['actual_duration']:.3f}s.")
                    print(f"{label}: default read-only, exact preflight, dropped generation reply, "
                          "new process resumes, authenticated SHA check (corrupt rejected), one generation POST.")
                curl_shell = shutil.which("pwsh")
                if curl_shell and shutil.which("curl.exe"):
                    cwd = tmp / "curl"
                    cwd.mkdir()
                    shutil.copyfile(EXAMPLES / "curl-client.ps1", cwd / "curl-client.ps1")
                    (cwd / "request.json").write_text(json.dumps({
                        "model":"muse-image-2.0","prompt":"A lamp in square frame.",
                        "size":"1:1","async":True,
                    }), encoding="utf-8")
                    for args in ([], ["-Preflight","request.json"]):
                        output = subprocess.run(
                            [curl_shell,"-NoProfile","-File","curl-client.ps1",*args],
                            cwd=cwd,env=env_for(key),capture_output=True,text=True,
                            encoding="utf-8",timeout=25,check=False,
                        )
                        assert output.returncode == 0 and key not in output.stdout + output.stderr, output.stderr
                    assert seen["POST", "/v1/images/generations"] == 1 and seen["POST", "/v1/videos"] == 3
                    auto = {"model":"muse-video-2.0","prompt":"A synthetic light on a wooden desk.","size":"1:1"}
                    (cwd / "auto.json").write_text(json.dumps(auto), encoding="utf-8")
                    drop_reply.add("/v1/videos")
                    failed = subprocess.run(
                        [curl_shell,"-NoProfile","-File","curl-client.ps1","-Submit","auto.json","-AllowMock"],
                        cwd=cwd, env=env_for(key), capture_output=True, text=True, encoding="utf-8", timeout=25,
                    )
                    assert failed.returncode != 0 and key not in failed.stdout + failed.stderr
                    assert "/v1/videos" not in drop_reply, failed.stderr
                    record = json.loads((cwd / ".muse-curl-operation.json").read_text(encoding="utf-8"))
                    assert record["duration"] is None and record["duration_source"] == "auto"
                    assert sent_generation[-1] == auto and seen["POST","/v1/videos"] == 4
                    # Poll status first via the fixture so cURL's read-only one-shot GET can report terminal metadata.
                    response = app_client.get("/v1/videos/by-key/current",
                                               headers={"Authorization": "Bearer " + key, "Idempotency-Key": record["key"]})
                    response.raise_for_status()
                    result = subprocess.run(
                        [curl_shell,"-NoProfile","-File","curl-client.ps1","-Resume"],
                        cwd=cwd, env=env_for(key), capture_output=True, text=True, encoding="utf-8", timeout=25,
                    )
                    assert result.returncode == 0 and key not in result.stdout + result.stderr, result.stderr
                    assert seen["POST","/v1/videos"] == 4
                    print("cURL wrapper: default/preflight read-only; Auto POST once, saved journal and GET-only resume.")
            finally:
                server.shutdown()
                worker.join(timeout=10)


if __name__ == "__main__":
    for env_key in list(os.environ):
        if env_key.upper().startswith("MUSE2API_"):
            del os.environ[env_key]
    with tempfile.TemporaryDirectory(prefix="muse-v2-external-") as directory:
        main(Path(directory))
