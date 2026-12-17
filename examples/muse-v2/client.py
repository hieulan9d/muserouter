#!/usr/bin/env python3
"""Standalone MuseRouter V2 client; standard library, no Router/Studio imports."""

import argparse
import hashlib
import hmac
import json
import math
import os
import re
import sys
import tempfile
import time
import uuid
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

MODELS = {"muse-image-2.0": "/images/generations", "muse-video-2.0": "/videos"}
MIB = 1024 * 1024
SHA = re.compile(r"[a-f0-9]{64}\Z")
JOB = re.compile(r"task_[A-Za-z0-9_-]{1,80}\Z")


class Failure(Exception):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *_args, **_kwargs):
        return None


def config():
    url = os.environ.get("MUSE_ROUTER_BASE_URL", "http://127.0.0.1:18610/v1")
    p = urlsplit(url)
    if (p.scheme != "https" and not (p.scheme == "http" and p.hostname in ("127.0.0.1", "::1", "localhost"))
            or not p.hostname or p.username is not None or p.password is not None or not re.fullmatch(r"(?:/[A-Za-z0-9_~-]+)*/v1", p.path)
            or p.query or p.fragment or re.search(r"[\s\\]", url)):
        raise Failure("Use an HTTPS URL ending /v1, or HTTP on loopback only.")
    key = os.environ.get("MUSE_ROUTER_API_KEY", "")
    if not re.fullmatch(r"[\x21-\x7e]{1,256}", key):
        raise Failure("Set MUSE_ROUTER_API_KEY (no spaces).")
    return url, key


class Client:
    def __init__(self):
        self.base, self.key = config()
        self.scope = hmac.new(self.key.encode(), self.base.encode(), hashlib.sha256).hexdigest()
        self.opener = build_opener(ProxyHandler({}), NoRedirect())

    def call(self, path, *, data=None, idem=None, content="application/json", binary=False):
        headers = {"Authorization": "Bearer " + self.key, "Cache-Control": "no-store"}
        if idem:
            headers["Idempotency-Key"] = idem
        if data is not None:
            headers["Content-Type"] = content
        try:
            response = self.opener.open(Request(self.base + path, headers=headers, data=data), timeout=35)
        except HTTPError as exc:
            with exc:
                try:
                    code = json.loads(exc.read(65536))["error"]["code"]
                except (ValueError, KeyError, TypeError):
                    code = None
            if not isinstance(code, str) or not re.fullmatch(r"[a-z0-9_]{1,80}", code):
                code = "request_failed"
            raise Failure(f"HTTP {exc.code}: {code}") from None
        except (URLError, TimeoutError, ConnectionError):
            raise Failure("No confirmed reply from Router.") from None
        if binary:
            return response
        with response:
            raw = response.read(2 * MIB + 1)
        if len(raw) > 2 * MIB:
            raise Failure("Metadata response too large.")
        try:
            return json.loads(raw)
        except ValueError:
            raise Failure("Invalid Router metadata.") from None


def read_request(path):
    with path.open("rb") as f:
        raw = f.read(140 * MIB + 1)
    if len(raw) > 140 * MIB:
        raise Failure("Request larger than 140 MiB.")
    data = json.loads(raw)
    if not isinstance(data, dict) or data.get("model") not in MODELS:
        raise Failure("Use one explicit V2 model.")
    data.pop("describe_only", None)
    if data["model"] == "muse-image-2.0":
        data["async"] = True
        data["response_format"] = "url"
    return data


def encode(data):
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()


def journal_write(path, record):
    # O_EXCL protects one operation even if two local processes launch together.
    # An empty/truncated journal after a crash is NOT safe to overwrite.
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(encode(record) + b"\n")
        stream.flush()
        os.fsync(stream.fileno())


def journal_read(path, client):
    with path.open("rb") as f:
        record = json.loads(f.read(8192))
    if (not isinstance(record, dict) or record.get("scope") != client.scope
            or record.get("model") not in MODELS or record.get("verification") not in {"mock", "verified"}
            or not re.fullmatch(r"muse-[0-9a-f]{32}", str(record.get("key")))):
        raise Failure("Journal invalid, or Base URL/API key changed. Do not submit again.")
    return record


def video_duration_record(data, pre):
    """Pin the server's decision, never guess a duration or parse the prompt ourselves."""
    source = pre.get("duration_source")
    explicit = [data.get(field) for field in ("duration", "seconds") if data.get(field) is not None]
    if any(type(n) is not int or not 4 <= n <= 30 for n in explicit) or len(set(explicit)) > 1:
        raise Failure("Pass one integral V2 duration, or omit both fields.")
    if source is None:
        # Earlier Router preflight did not report a source and defaulted to 10s.
        # Only keep backward compatibility for an explicitly confirmed exact request.
        if not explicit or type(pre.get("duration")) is not int or pre["duration"] != explicit[0]:
            raise Failure("This Router cannot confirm prompt/automatic duration. No generation sent.")
        return {"duration": explicit[0]}
    requested = pre.get("requested_duration")
    if ("requested_duration" not in pre or "duration" not in pre or pre["duration"] != requested
            or source not in ("prompt", "api", "both", "auto")
            or source == "auto" and requested is not None
            or source != "auto" and (type(requested) is not int or not 4 <= requested <= 30)
            or explicit and (requested != explicit[0] or source not in ("api", "both"))
            or not explicit and source not in ("prompt", "auto")):
        raise Failure("Router duration proof does not match this request. No generation sent.")
    return {"duration": requested, "duration_source": source}


def checked_meta(task, record):
    if not JOB.fullmatch(str(task.get("id"))) or task.get("model") != record["model"]:
        raise Failure("Router did not return the original task.")
    if task.get("status") == "succeeded":
        if (task.get("verification") != record["verification"] or task.get("requested_model") != record["model"]
                or task.get("actual_model") != record["model"]):
            raise Failure("Output model or evidence status does not match request.")
        if record["model"] == "muse-video-2.0":
            result = task.get("result") or {}
            duration, requested = result.get("duration"), record.get("duration")
            source = record.get("duration_source")
            if (type(duration) not in (int, float) or not math.isfinite(duration) or duration <= 0
                    or requested is not None and (type(requested) is not int or not 4 <= requested <= 30
                                                  or abs(duration - requested) > 0.25)
                    or requested is None and source != "auto"):
                raise Failure("Measured duration does not match request.")
            if source is not None and (
                source not in ("prompt", "api", "both", "auto") or (source == "auto") != (requested is None)
                or any(field.get("duration_source") != source or "requested_duration" not in field
                       or field["requested_duration"] != requested or field.get("actual_duration") != duration
                       for field in (task, result))
            ):
                raise Failure("Router result duration evidence differs from the preflight receipt.")
    return task


def result(client, task, path):
    check = task.get("output_check") or {}
    sha, size = check.get("sha256"), check.get("size")
    if not isinstance(sha, str) or not SHA.fullmatch(sha) or type(size) is not int or not 0 < size <= 256 * MIB:
        raise Failure("Missing or oversized output receipt.")
    # Construct URL ourselves. Never follow returned media URLs or redirects.
    with client.call("/jobs/" + task["id"] + "/result", binary=True) as response:
        mime = response.headers.get_content_type()
        if (response.headers.get("X-Muse-SHA256") != sha or response.headers.get("Content-Length") != str(size)
                or response.headers.get("X-Muse-Artifact-State") != "verified"):
            raise Failure("Download headers do not match output receipt.")
        if mime not in {"image/png", "image/jpeg", "image/webp", "video/mp4", "video/webm", "video/quicktime"}:
            raise Failure("Unexpected output Content-Type.")
        fd, temp = tempfile.mkstemp(prefix=".muse-", dir=path.absolute().parent)
        try:
            with os.fdopen(fd, "wb") as f:
                digest = hashlib.sha256()
                count = 0
                while chunk := response.read(65536):
                    count += len(chunk)
                    if count > size:
                        raise Failure("Output byte count mismatch.")
                    digest.update(chunk)
                    f.write(chunk)
                if count != size or digest.hexdigest() != sha:
                    raise Failure("Output SHA-256 or size differs. Nothing exported.")
                f.flush()
                os.fsync(f.fileno())
            os.link(temp, path)  # atomic publication; never replace existing files
        finally:
            os.unlink(temp)
    return sha


def poll(client, record, task, wait):
    root = MODELS[record["model"]]
    if task is None:
        task = client.call(root + "/by-key/current", idem=record["key"])
    checked_meta(task, record)
    task_id = task["id"]
    deadline = time.monotonic() + wait
    while task.get("status") in {"queued", "running"} and time.monotonic() < deadline:
        delay = task.get("poll_after_seconds")
        time.sleep(min(max(1, int(delay) if isinstance(delay, (int, float)) and math.isfinite(delay) else 1), 10))
        task = checked_meta(client.call(root + "/" + task_id), record)
        if task["id"] != task_id:
            raise Failure("Polling returned another task.")
    return task


def run():
    ap = argparse.ArgumentParser(description=__doc__)
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--preflight", type=Path, metavar="REQUEST_JSON")
    mode.add_argument("--submit", type=Path, metavar="REQUEST_JSON")
    mode.add_argument("--resume", action="store_true", help="GET only: look up the original key and poll")
    ap.add_argument("--journal", type=Path, default=Path(".muse-operation.json"))
    ap.add_argument("--out", type=Path)
    ap.add_argument("--allow-mock", action="store_true")
    ap.add_argument("--wait", type=int, default=150)
    args = ap.parse_args()
    client = Client()
    if not (args.preflight or args.submit or args.resume):
        print(json.dumps(client.call("/models")))
        return 0
    if args.preflight or args.submit:
        data = read_request(args.preflight or args.submit)
        body = encode(data)
        pre = client.call("/media/preflight", data=body)
        # Keep stdout JSON portable through Windows pipes with legacy encodings;
        # JSON parsing restores the original Vietnamese text. Request bytes are UTF-8.
        print(json.dumps({k: pre.get(k) for k in ("model", "available", "verification", "reason", "checked_at", "limits", "warnings", "duration", "requested_duration", "duration_source")}))
        if args.preflight:
            return 0
        allowed = {"mock", "verified"} if args.allow_mock else {"verified"}
        if (pre.get("model") != data["model"] or pre.get("available") is not True
                or pre.get("verification") not in allowed):
            raise Failure("Preflight did not authorize this exact request.")
        record = {"scope": client.scope, "model": data["model"], "key": "muse-" + uuid.uuid4().hex,
                  "verification": pre["verification"]}
        if record["model"] == "muse-video-2.0":
            record.update(video_duration_record(data, pre))
        journal_write(args.journal, record)
        try:
            task = checked_meta(client.call(MODELS[data["model"]], data=body, idem=record["key"]), record)
        except (Failure, OSError):
            raise Failure("Original operation recorded. Use --resume with the same journal/key; never resubmit after loss.") from None
    else:
        record, task = journal_read(args.journal, client), None
    task = poll(client, record, task, max(0, min(args.wait, 600)))
    print(json.dumps({k: task.get(k) for k in ("id", "status", "verification", "requested_model", "actual_model",
                                             "requested_duration", "duration_source", "actual_duration")}))
    if task.get("status") != "succeeded":
        code = (task.get("error") or {}).get("code")
        if isinstance(code, str) and re.fullmatch(r"[a-z0-9_]{1,80}", code):
            print(code, file=sys.stderr)
        print("Journal kept. Never create again solely because the outcome is unknown.", file=sys.stderr)
        return 3
    if args.out:
        print("sha256=" + result(client, task, args.out))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(run())
    except (Failure, ValueError, OSError) as exc:
        print(str(exc) if isinstance(exc, Failure) else "Local operation or network failed; keep any original journal.", file=sys.stderr)
        sys.exit(2)
