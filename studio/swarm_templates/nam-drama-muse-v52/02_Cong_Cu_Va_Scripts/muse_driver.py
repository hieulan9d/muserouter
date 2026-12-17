# -*- coding: utf-8 -*-
r"""
Portable Muse Image & Video Driver (`muse-image` -> 9:16 Keyframes, `muse-video` -> 5-10s Lip-Sync & Foley).
Reads API configuration from environment variables (`MUSE_API_BASE`, `MUSE_API_KEY`)
or `muse-api.json` in the current directory / `%APPDATA%\infinite-canvas-flow\muse-api.json`.
"""
import base64
import hashlib
import hmac
import uuid
import io
import json
import os
import re
import shutil
import subprocess
import time
import urllib.error
import urllib.request
import urllib.parse
from PIL import Image, ImageDraw, ImageOps
from pathlib import Path


def load_muse_config() -> tuple[str, str]:
    api_base = (os.environ.get("MUSE_API_BASE") or os.environ.get("MUSE_BASE_URL") or "").strip().rstrip("/")
    api_key = os.environ.get("MUSE_API_KEY", "").strip()
    if api_base and api_key:
        if not api_base.endswith("/v1"):
            api_base = api_base + "/v1"
        return api_base, api_key

    candidates = [
        os.path.join(os.getcwd(), "muse-api.json"),
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "muse-api.json"),
        os.path.join(os.environ.get("APPDATA", ""), "infinite-canvas-flow", "muse-api.json"),
    ]
    for cfg_path in candidates:
        if cfg_path and os.path.exists(cfg_path):
            with open(cfg_path, "r", encoding="utf-8") as f:
                cfg = json.load(f)
            base = (cfg.get("baseUrl") or "").strip().rstrip("/")
            key = (cfg.get("apiKey") or "").strip()
            if base and key and "YOUR_MUSE_API_KEY" not in key:
                return (base if base.endswith("/v1") else base + "/v1"), key
    raise RuntimeError(
        "Chua cau hinh Muse API. Hay dat bien moi truong MUSE_API_BASE + MUSE_API_KEY "
        "hoac tao tep muse-api.json tu muse-api.example.json."
    )


def resolve_ffprobe() -> str:
    env_bin = os.environ.get("FFPROBE_BIN", "").strip()
    if env_bin and os.path.exists(env_bin):
        return env_bin
    found = shutil.which("ffprobe")
    if found:
        return found
    raise FileNotFoundError("Khong tim thay ffprobe trong PATH (hoac FFPROBE_BIN).")


def to_durl(path, max_side: int = 1280) -> str:
    with Image.open(path) as source:
        im = source.convert("RGB")
    im.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=92)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def http_json(method: str, url: str, api_key: str, body=None, timeout: int = 300, *, request_key=None) -> dict:
    headers = {
        "Authorization": f"Bearer {api_key}",
        "User-Agent": "FullStudio/1.0",
    }
    if request_key:
        headers["Idempotency-Key"] = request_key
    data = None
    if body is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    v2 = os.environ.get("SWARM_IMAGE_MODEL")=="muse-image-2.0" or os.environ.get("SWARM_VIDEO_MODEL")=="muse-video-2.0"
    open_router = urllib.request.build_opener(_LocalOnly).open if v2 else urllib.request.urlopen
    with open_router(req, timeout=timeout) as resp:
        if v2:
            limit=8*1024*1024
            blob=resp.read(limit+1)
            if len(blob)>limit:
                raise RuntimeError("Router V2 reply exceeded limit")
            raw=blob.decode("utf-8")
        else:
            raw=resp.read().decode("utf-8")
    payload = json.loads(raw) if raw else {}
    if isinstance(payload, dict) and "code" in payload and payload["code"] not in (0, "0", None):
        raise RuntimeError(str(payload.get("msg") or payload.get("message") or payload))
    if isinstance(payload, dict) and isinstance(payload.get("data"), dict) and "code" in payload:
        return payload["data"]
    return payload


def muse_chat_text(api_base, api_key, body, *, timeout=180):
    """Read one request-scoped MuseRouter text stream; never replay it."""
    import requests

    limit = 4 * 1024 * 1024
    deadline = time.monotonic() + timeout
    url = api_base.rstrip("/") + "/chat/completions"
    headers = {"Authorization": f"Bearer {api_key}", "User-Agent": "FullStudio/1.0",
               "Accept": "text/event-stream", "X-Muse-SSE-Keepalive": "1"}
    sse_enabled = os.environ.get("SWARM_MUSE_CHAT_SSE") != "0"
    if not sse_enabled:
        headers["Accept"] = "application/json"
        del headers["X-Muse-SSE-Keepalive"]
    with requests.post(url, headers=headers, json={**body, "stream": sse_enabled}, stream=True,
                       timeout=(10, min(timeout, 50)), allow_redirects=False) as response:
        if response.status_code != 200:
            raise RuntimeError(f"Muse chat HTTP {response.status_code}")
        if not sse_enabled:
            response.raw.decode_content = True
            raw = bytearray()
            for part in response.iter_content(chunk_size=16384):
                raw.extend(part)
                if len(raw) > limit or time.monotonic() >= deadline:
                    raise RuntimeError("Muse chat JSON exceeded bounds")
            payload = json.loads(raw)
            choices = payload.get("choices") if isinstance(payload, dict) and not payload.get("error") else None
            if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
                raise RuntimeError("Invalid Muse chat JSON response")
            choice = choices[0]
            message = choice.get("message")
            content = message.get("content") if isinstance(message, dict) else None
            if not isinstance(content, str) or not content or choice.get("finish_reason") not in (None, "stop"):
                raise RuntimeError("Muse chat JSON did not finish normally")
            return content
        if response.headers.get("Content-Type", "").split(";", 1)[0].strip().lower() != "text/event-stream":
            raise RuntimeError("Expected Muse chat event stream")
        response.raw.decode_content = True
        lines = []
        chunks = []
        total = 0
        finished = False
        event_type = ""
        while time.monotonic() < deadline:
            line = response.raw.readline(min(1024 * 1024, limit - total + 1))
            if not line or time.monotonic() >= deadline:
                break
            total += len(line)
            if total > limit or not line.endswith(b"\n"):
                raise RuntimeError("Muse chat stream exceeded bounds")
            line = line.rstrip(b"\r\n")
            if line.startswith(b":"):
                continue
            if line.startswith(b"event:"):
                event_type = line[6:].strip().decode("utf8")
            elif line.startswith(b"data:"):
                value = line[5:]
                lines.append(value[1:] if value.startswith(b" ") else value)
            elif not line:
                if event_type == "error":
                    raise RuntimeError("Muse chat returned a streaming error")
                event_type = ""
                if not lines:
                    continue
                event = b"\n".join(lines)
                lines.clear()
                if event.strip() == b"[DONE]":
                    if finished and chunks:
                        return "".join(chunks)
                    raise RuntimeError("Muse chat ended without a complete response")
                payload = json.loads(event)
                if not isinstance(payload, dict) or payload.get("error"):
                    raise RuntimeError("Muse chat returned a streaming error")
                choices = payload.get("choices") or []
                if not choices:
                    continue
                choice = choices[0]
                reason = choice.get("finish_reason")
                if reason not in (None, "stop"):
                    raise RuntimeError("Muse chat did not finish normally")
                if reason == "stop":
                    finished = True
                content = (choice.get("delta") or {}).get("content")
                if isinstance(content, str) and content:
                    chunks.append(content)
        raise RuntimeError("Incomplete Muse chat stream; request not retried")


def download_binary(url: str, origin_root: str, api_key: str, out_path: str, timeout: int = 300) -> int:
    u = url.strip()
    if u.startswith("/"):
        u = origin_root + u
    headers = {"User-Agent": "FullStudio/1.0"}
    if urllib.parse.urlsplit(u)[:2] == urllib.parse.urlsplit(origin_root)[:2]:
        headers["Authorization"] = f"Bearer {api_key}"
    req = urllib.request.Request(u, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp, open(out_path, "wb") as f:
        f.write(resp.read())
    return os.path.getsize(out_path)


MAX_IMAGE_REFERENCES = 4  # Legacy. V2 ceilings do not grant permission to submit.
IMAGE_V2, VIDEO_V2 = "muse-image-2.0", "muse-video-2.0"


def media_model(kind):
    legacy = "muse-" + kind
    chosen = os.environ.get("SWARM_" + kind.upper() + "_MODEL", legacy)
    if chosen not in (legacy, legacy + "-2.0"):
        raise ValueError("Unsupported Muse media model; no fallback")
    return chosen


def video_seconds(raw):
    if media_model("video") == VIDEO_V2:
        if type(raw) is not int or not 4 <= raw <= 30:
            raise ValueError("Muse Video 2 requires an integer duration of 4 to 30 seconds")
        return raw
    return max(1, min(10, round(float(raw))))


def _preflight_v2(base, key, body, manifest):
    result = http_json("POST", base + "/media/preflight", key, body, timeout=90)
    if (result.get("object") != "media.preflight" or result.get("model") != body["model"]
            or result.get("verification") != "verified" or result.get("available") is not True
            or result.get("size") != body["size"]
            or (body["model"] == VIDEO_V2 and result.get("duration") != body["duration"])):
        reason = result.get("reason", "unverified")
        if not isinstance(reason, str) or not re.fullmatch("[a-z0-9_]{1,80}", reason):
            reason = "unverified"
        raise RuntimeError("Router V2 preflight not eligible (" + reason + "); no generation sent")
    rows = result.get("references")
    if not isinstance(rows,list) or len(rows) != len(manifest):
        raise RuntimeError("Incomplete preflight references; no generation sent")
    for i, (row, ref) in enumerate(zip(rows, manifest)):
        if (not isinstance(row,dict) or row.get("order") != i or row.get("verification") != "verified"
                or row.get("kind") != ref.get("kind","image") or row.get("role") != ref["role"]
                or row.get("sha256") != ref["sha256"]):
            raise RuntimeError("Preflight reference differs from expected bytes; no generation sent")


def _upload_v2_reference(base, key, ref):
    # ref is from a verified project snapshot, never the model's paths.
    raw = Path(ref["path"]).read_bytes()
    kind = ref["kind"]
    if hashlib.sha256(raw).hexdigest() != ref["sha256"]:
        raise ValueError("V52 reference bytes changed")
    boundary = "v52" + uuid.uuid4().hex
    ext,mime = ("wav","audio/wav") if kind=="audio" else ("mp4","video/mp4")
    data = (f'--{boundary}\r\nContent-Disposition: form-data; name="kind"\r\n\r\n{kind}\r\n'
            f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="reference.{ext}"\r\n'
            f'Content-Type: {mime}\r\n\r\n').encode()+raw+f'\r\n--{boundary}--\r\n'.encode()
    req = urllib.request.Request(base+"/files", data=data, headers={"Authorization":"Bearer "+key,
        "Content-Type":"multipart/form-data; boundary="+boundary})
    with urllib.request.build_opener(_LocalOnly).open(req, timeout=90) as response:
        result = json.loads(response.read(65536))
    ident = result.get("id")
    if (not isinstance(ident,str) or not re.fullmatch("file_[a-f0-9]{32}", ident)
            or result.get("kind") != kind or result.get("sha256") != ref["sha256"]
            or result.get("size") != len(raw)):
        raise RuntimeError("Router reusable file metadata mismatch; no generation sent")
    return ident


def _role(ref):
    name = str(ref.get("id", ""))
    if name.startswith(("location:", "master:")):
        return "environment"
    if name.startswith("prop:"):
        return "prop"
    return "character" if name and ":" not in name else "reference"


def _v2_attachments(images, references):
    if len(images) != len(references) or len(images) > 10:
        raise ValueError("Invalid V2 image manifest")
    return [dict(source=src, role=_role(ref), order=i) for i, (src,ref) in enumerate(zip(images,references))]


def _v2_proof(task, task_id, model, references, seconds=None):
    """Copy only validated public receipts; never persist URLs, chats or file bodies."""
    rows = task.get("reference_receipts")
    info = task.get("output_check")
    if (not task_id or task.get("id") != task_id or task.get("status") != "succeeded"
            or task.get("requested_model") != model or task.get("actual_model") != model
            or task.get("verification") != "verified" or not isinstance(rows,list)
            or len(rows) != len(references) or not isinstance(info,dict)
            or not re.fullmatch(r"[a-f0-9]{64}", str(info.get("sha256", "")))):
        raise RuntimeError("Missing V2 model or artifact evidence; review required")
    ids, proof = set(), []
    for i, (row, expected) in enumerate(zip(rows, references)):
        rid = row.get("id") if isinstance(row,dict) else None
        if (not isinstance(rid,str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,160}", rid) or rid in ids
                or row.get("kind") != expected.get("kind","image") or row.get("role") != expected["role"]
                or type(row.get("order")) is not int or row["order"] != i
                or row.get("sha256") != expected["sha256"]):
            raise RuntimeError("Invalid V2 attachment receipts; review required")
        ids.add(rid)
        proof.append({key:row[key] for key in ("id","kind","role","order","sha256")})
    if seconds is not None and (info.get("requested_duration") != seconds
            or type(info.get("duration")) not in (int,float) or not abs(info["duration"] - seconds) <= .25):
        raise RuntimeError("V2 duration mismatch; review required")
    return dict(model=model, verification="verified", taskId=task_id, receipts=proof, sha256=info["sha256"])


class _LocalOnly(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise RuntimeError("Unexpected Router artifact redirect")


def _download_v2(base, api_key, task, proof, destination):
    # Address the configured Router, never the provider URL in a response.
    asset = task["output_check"].get("artifact_id")
    if not isinstance(asset,str) or not re.fullmatch(r"(?:img|vid)_[A-Za-z0-9_-]+\.[a-z0-9]+", asset):
        raise RuntimeError("Invalid V2 Router artifact")
    tid = proof.get("taskId")
    if not isinstance(tid,str) or not re.fullmatch("[A-Za-z0-9_-]{1,160}", tid):
        raise RuntimeError("Unverified V2 task identifier")
    result = task.get("result") or {}
    rows = result.get("data") or []
    declared = result.get("url") if proof["model"] == VIDEO_V2 else (rows[0].get("url") if rows else None)
    private = "/jobs/" + tid + "/result"
    # Support recovery of tasks persisted by the first V2 candidate, but only
    # their exact artifact on the configured origin. No URL from any other origin.
    old = "/media/" + asset
    if declared in ("/v1" + private, base + private):
        req = urllib.request.Request(base + private, headers={"Authorization":"Bearer " + api_key})
    elif declared in ("/v1" + old, base + old):
        req = urllib.request.Request(base + old)
    else:
        raise RuntimeError("Unknown Router artifact route; review required")
    maximum = (50 if proof["model"] == VIDEO_V2 else 20) * 1024 * 1024
    h = hashlib.sha256()
    with urllib.request.build_opener(_LocalOnly).open(req, timeout=300) as stream, open(destination,"wb") as out:
        for chunk in iter(lambda: stream.read(1024*1024), b""):
            if out.tell()+len(chunk) > maximum:
                raise RuntimeError("V2 artifact too large; review required")
            h.update(chunk)
            out.write(chunk)
    if h.hexdigest() != proof["sha256"]:
        raise RuntimeError("V2 artifact hash mismatch; review required")


def video_signature(prompt, duration, source, extra=()):
    if media_model("video") != VIDEO_V2:
        return hashlib.sha256(json.dumps([prompt,duration]).encode() + source).hexdigest()
    return hashlib.sha256(json.dumps([VIDEO_V2,prompt,duration,list(extra)], sort_keys=True).encode()+source).hexdigest()



def _attachment_payload(ref_paths, reference_info):
    """Read once so the audit describes the exact JPEG bytes in this request."""
    maximum = 10 if media_model("image") == IMAGE_V2 else MAX_IMAGE_REFERENCES
    if len(ref_paths) > maximum:
        raise ValueError(f"MuseRouter: toi da {maximum} anh tham chieu, khong tu bo anh")
    if reference_info is not None and len(reference_info) != len(ref_paths):
        raise ValueError("Reference manifest mismatch")
    images, records = [], []
    for index, file in enumerate(ref_paths):
        meta = reference_info[index] if reference_info is not None else {"id": Path(file).stem}
        if isinstance(file, tuple):
            sources = meta.get("sources", [])
            if not 2 <= len(file) == len(sources) <= 4 or len({s["id"] for s in sources}) != len(file):
                raise ValueError("Invalid cast sheet sources")
            sheet = Image.new("RGB", (1280, 1280), "#16151c")
            draw = ImageDraw.Draw(sheet)
            records_for_sheet = []
            for n, (original, source) in enumerate(zip(file, sources)):
                blob = Path(original).read_bytes()
                digest = hashlib.sha256(blob).hexdigest()
                if source.get("sourceSha256", digest) != digest:
                    raise RuntimeError("Cast reference changed after approval")
                cell_x, cell_y = (n % 2) * 640, (n // 2) * 640
                with Image.open(io.BytesIO(blob)) as image:
                    portrait = ImageOps.contain(ImageOps.exif_transpose(image).convert("RGB"), (616, 600))
                sheet.paste(portrait, (cell_x + (640 - portrait.width) // 2, cell_y + 24))
                draw.text((cell_x + 12, cell_y + 6), "P" + str(n + 1), fill="white")
                records_for_sheet.append({**source, "sourceSha256": digest})
            buffer = io.BytesIO()
            sheet.save(buffer, format="JPEG", quality=92)
            encoded = buffer.getvalue()
            images.append("data:image/jpeg;base64," + base64.b64encode(encoded).decode("ascii"))
            records.append(dict(id=meta["id"], order=index + 1, sources=records_for_sheet,
                                sha256=hashlib.sha256(encoded).hexdigest()))
            continue
        raw = Path(file).read_bytes()
        data = to_durl(io.BytesIO(raw))
        images.append(data)
        source_hash = hashlib.sha256(raw).hexdigest()
        if meta.get("sourceSha256", source_hash) != source_hash:
            raise RuntimeError("Reference changed after approval: " + meta["id"])
        record = dict(id=meta["id"], order=index + 1, sourceSha256=source_hash,
                      sha256=hashlib.sha256(base64.b64decode(data.split(",", 1)[1])).hexdigest())
        if meta.get("path"):
            record["path"] = meta["path"]
        records.append(record)
    return images, records


def _recover_submission(endpoint, api_key, request_key, sid):
    # The task store has bounded retention. Never POST again after a missing
    # response, not even with the same key: an old task may already be evicted.
    try:
        task = http_json("GET", endpoint + "/by-key/current", api_key, timeout=30, request_key=request_key)
    except (OSError, ValueError, RuntimeError) as exc:
        raise RuntimeError(f"{sid}: cannot reconcile prior submission; review required") from exc
    if not isinstance(task, dict) or not isinstance(task.get("id"), str) or not task["id"].strip():
        raise RuntimeError(f"{sid}: cannot reconcile prior submission; review required")
    return task["id"]


def _safe_category(category):
    return category if category in ("network", "account", "service", "content",
                                    "reconciliation_required") else "unknown"


class MediaHold(RuntimeError):
    """Persisted submission waiting for evidence; never permission for a new POST."""
    def __init__(self, sid, category="unknown"):
        self.category = _safe_category(category)
        super().__init__(f"{sid}: uncertain prior submission; review required")


def _recovery_info(task):
    error = task.get("error") or {}
    category = error.get("category") if isinstance(error, dict) else None
    execution = task.get("execution")
    return dict(category=_safe_category(category),
                # Legacy Router exposes no autonomous resolution. Do not poll
                # such terminal receipts repeatedly, or trust another scope.
                canReconcile=isinstance(execution, dict) and execution.get("state") == "paused_unknown")


def _uncertain(task):
    error = task.get("error") or {}
    return (str(task.get("status")).lower() in ("cancelled", "canceled") or
            isinstance(error, dict) and (error.get("acceptance") == "unknown"
                                           or error.get("code") in ("media_submission_unknown", "interrupted"))
            or _recovery_info(task)["canReconcile"])


def muse_gen_keyframe(sid: str, prompt: str, ref_paths: list[str], out_jpg: str,
                      retries: int = 5, *, reference_info=None) -> str:
    intent = out_jpg+".request.json"
    # Resuming this stage is not consent to pay for a second attempt. Terminal
    # outcomes are archived so Studio can isolate a deliberate retry in a new stage.
    if os.getenv("SWARM_REPAIR_RECEIPT") == "1" and not os.path.isfile(intent):
        previous = Path(intent)
        suffixes = tuple(previous.name + "." + kind + "-" for kind in ("failed", "rejected", "refused"))
        if previous.parent.is_dir() and any(p.name.startswith(suffixes) for p in previous.parent.iterdir()):
            raise RuntimeError(f"{sid}: terminal Router failure; start an explicit new attempt")
    if os.path.isfile(out_jpg) and not os.path.isfile(intent):
        if reference_info is not None:
            raise RuntimeError(f"{sid}: missing raw image receipt; review required")
        with Image.open(out_jpg) as image:
            image.verify()
        return out_jpg
    state = None
    if os.path.isfile(intent):
        with open(intent, encoding="utf8") as f:
            state = json.load(f)
    recovering = state is not None
    api_base, api_key = load_muse_config()
    origin_root = api_base.replace("/v1", "")
    images, references = _attachment_payload(ref_paths, reference_info)
    body = {
        "model": "muse-image",
        "prompt": prompt,
        "size": "9:16",
        "aspect_ratio": "9:16",
        "n": 1,
        "image": images,
    }
    body["async"] = True
    is_v2 = media_model("image") == IMAGE_V2
    if is_v2:
        body["model"] = IMAGE_V2
        body["reference_images"] = _v2_attachments(body.pop("image"), references)
        references = [dict(ref,role=entry["role"]) for ref,entry in zip(references,body["reference_images"])]
    signature = hashlib.sha256(json.dumps([api_base, body], sort_keys=True).encode()).hexdigest()
    # Router scopes idempotency to the caller. Salt each credential check with
    # the per-request UUID; never store the key used for Authorization.
    request_key = str(uuid.uuid4()) if state is None else state.get("key")
    if not isinstance(request_key, str) or not request_key:
        raise RuntimeError(f"{sid}: cần đối soát lần tạo ảnh trước khi gửi lại")
    scope = hmac.new(api_key.encode(), request_key.encode(), hashlib.sha256).hexdigest()
    if state is None:
        if is_v2:
            _preflight_v2(api_base, api_key, body, references)
        state = dict(status="submitting", scene=sid, key=request_key, signature=signature, credentialScope=scope,
                     endpointHash=hashlib.sha256(api_base.encode()).hexdigest(), references=references)
        checkpoint(intent, state)
    # Legacy requests may only poll a known task, never replay an ambiguous POST.
    if (("endpointHash" in state and state["endpointHash"] != hashlib.sha256(api_base.encode()).hexdigest())
            or state.get("signature") != signature) or (
        state.get("credentialScope") != scope and ("credentialScope" in state or not state.get("taskId"))
    ):
        raise RuntimeError(f"{sid}: cần đối soát lần tạo ảnh trước khi gửi lại")
    if state.get("scene") != sid or ("references" in state and state["references"] != references):
        raise RuntimeError(f"{sid}: inconsistent stored reference receipt; review required")
    if (os.path.isfile(out_jpg) and state.get("status") == "artifact_ready"
            and state.get("rawSha256") == hashlib.sha256(Path(out_jpg).read_bytes()).hexdigest()):
        with Image.open(out_jpg) as image:
            image.verify()
        return out_jpg
    endpoint = api_base + "/images/generations"
    tid = state.get("taskId")
    if state.get("status") == "submission_unknown" and not (
            tid and state.get("canReconcile") is True and state.get("credentialScope") == scope):
        raise MediaHold(sid, state.get("category"))
    if recovering and not tid and state.get("status") == "submitting":
        tid = _recover_submission(endpoint, api_key, state["key"], sid)
        state.update(status="submitted", taskId=tid)
        checkpoint(intent, state)
    if not tid and state.get("status") != "submitting":
        raise RuntimeError(f"{sid}: thiếu mã tác vụ ảnh, cần đối soát trước khi gửi lại")
    try:
        if not tid:
            res = http_json("POST", endpoint, api_key, body, timeout=60, request_key=state["key"])
            tid = res.get("id")
            if tid:
                state.update(status="submitted",taskId=tid)
                checkpoint(intent,state)
    except urllib.error.HTTPError as exc:
        try:
            error = json.loads(exc.read(16384)).get("error", {})
        except (ValueError, AttributeError, OSError):
            error = {}
        if isinstance(error, dict) and error.get("code") in (
            "content_refused", "missing_reference", "image_not_generated", "incomplete_prompt",
            "invalid_reference", "media_preflight_connection", "reference_connection_failed",
        ):
            os.replace(intent, intent + ".rejected-" + str(time.time_ns()))
            reason = str(error.get("message") or "Không nhận được ảnh")[:320]
            raise RuntimeError(f"{sid}: {reason} Đã gửi {len(images)} ảnh mẫu.") from None
        if isinstance(error, dict) and error.get("code") == "upstream_refused":
            os.replace(intent, intent + ".refused-" + str(time.time_ns()))
            raise RuntimeError(
                f"{sid}: dịch vụ ảnh không tạo được ảnh (HTTP {exc.code}). "
                f"Đã gửi {len(images)} ảnh mẫu. Kiểm tra mô tả và ảnh tham chiếu trước khi chạy lại bước này."
            ) from None
        raise RuntimeError(
            f"{sid}: HTTP {exc.code} khi tạo ảnh. Chưa xác định kết quả, cần đối soát trước khi gửi lại."
        ) from None
    if is_v2 and not tid:
        raise RuntimeError(f"{sid}: missing V2 image task id; reconcile first")
    if tid:
        deadline = time.monotonic() + 1800
        while time.monotonic() < deadline:
            try:
                task = http_json("GET", endpoint + "/" + urllib.parse.quote(tid, safe=""), api_key, timeout=30)
            except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
                if isinstance(exc, urllib.error.HTTPError) and exc.code not in (408,429,500,502,503,504):
                    raise
                time.sleep(5)
                continue
            if task.get("id", None if state.get("status") == "submission_unknown" else tid) != tid:
                raise MediaHold(sid)
            if _uncertain(task):
                state.update(status="submission_unknown", **_recovery_info(task))
                checkpoint(intent, state)
                raise MediaHold(sid, state["category"])
            if task.get("status") == "succeeded":
                res = task.get("result") or {}
                break
            if task.get("status") in ("failed", "cancelled", "canceled", "error"):
                os.replace(intent, intent + f".failed-{time.time_ns()}")
                raise RuntimeError(f"{sid}: Router báo {task['status']} cho ảnh {tid}")
            time.sleep(3)
        else:
            raise RuntimeError(f"{sid}: còn chờ ảnh {tid}. Chạy lại để tiếp tục tải.")
    items = res.get("data") if isinstance(res.get("data"),list) else [res]
    item = items[0] if items else {}
    if is_v2:
        proof = _v2_proof(task,tid,IMAGE_V2,references)
        source = out_jpg+".download"
        _download_v2(api_base,api_key,task,proof,source)
        state["v2Proof"] = proof
    elif item.get("b64_json"):
        source=io.BytesIO(base64.b64decode(item["b64_json"]))
    elif item.get("url"):
        source=out_jpg+".download"
        download_binary(item["url"],origin_root,api_key,source)
    else:
        raise RuntimeError(f"{sid}: thiếu ảnh từ Router")
    with Image.open(source) as image:
        image.convert("RGB").save(out_jpg+".partial",format="JPEG",quality=95)
    os.replace(out_jpg+".partial",out_jpg)
    if isinstance(source,str):
        os.remove(source)
    state.update(status="artifact_ready", rawSha256=hashlib.sha256(Path(out_jpg).read_bytes()).hexdigest())
    # A legacy request signature still binds every transmitted JPEG byte, but
    # does not establish which identity it came from. Do not invent metadata.
    checkpoint(intent, state)
    if os.getenv("SWARM_REPAIR_RECEIPT") == "1":
        # The runner deletes the temporary intent after resizing the image.
        checkpoint(out_jpg + ".receipt.json", state)
    return out_jpg


def pick_video_url(task: dict) -> str:
    if not isinstance(task, dict):
        return ""
    for cand in [
        (task.get("result") or {}).get("url") if isinstance(task.get("result"), dict) else None,
        (task.get("result") or {}).get("video_url") if isinstance(task.get("result"), dict) else None,
        task.get("video_url"),
        task.get("result_url"),
        task.get("url"),
        (task.get("video") or {}).get("url") if isinstance(task.get("video"), dict) else None,
        (task.get("content") or {}).get("video_url") if isinstance(task.get("content"), dict) else None,
        (task.get("content") or {}).get("url") if isinstance(task.get("content"), dict) else None,
    ]:
        if isinstance(cand, str) and cand.strip():
            return cand.strip()
    return ""


def probe_clip(mp4_path: str) -> dict:
    ffprobe = resolve_ffprobe()
    out = subprocess.check_output(
        [ffprobe, "-v", "error", "-show_entries", "format=duration:stream=codec_type,width,height,r_frame_rate", "-of", "json", mp4_path],
        text=True,
    )
    info = json.loads(out)
    streams = info.get("streams") or []
    v_st = next((s for s in streams if s.get("codec_type") == "video"), {})
    a_st = next((s for s in streams if s.get("codec_type") == "audio"), None)
    return {
        "duration": float((info.get("format") or {}).get("duration") or 0.0),
        "width": int(v_st.get("width") or 0),
        "height": int(v_st.get("height") or 0),
        "has_audio": a_st is not None,
    }


def checkpoint(file, data):
    temp = file + ".tmp"
    with open(temp, "w", encoding="utf8") as stream:
        json.dump(data, stream, ensure_ascii=False)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temp, file)


def clip_info(file):
    try:
        info = probe_clip(file)
        if info["duration"] >= .95 and info["width"] and info["height"]:
            return info
    except (ValueError, OSError, subprocess.SubprocessError):
        pass
    return None


def muse_gen_video(sid, prompt, kf_jpg, duration_s, out_mp4, retries=4, *, approved_sha256=None,
                   repair_note=None, extra_images=(), media_refs=(), storyboard=True):
    file = Path(out_mp4)
    state_file = out_mp4 + ".scene.json"
    state = json.loads(Path(state_file).read_text(encoding="utf8")) if os.path.exists(state_file) else {}
    duration = video_seconds(duration_s)
    is_v2 = media_model("video") == VIDEO_V2
    if (extra_images or media_refs or not storyboard) and not is_v2:
        raise ValueError("Additional video references require Muse Video 2")
    source = Path(kf_jpg).read_bytes()
    frame_sha = hashlib.sha256(source).hexdigest()
    if approved_sha256 and frame_sha != approved_sha256:
        raise RuntimeError(f"{sid}: keyframe changed since Gate 1")
    pins = [{"role":ref["role"], "sha256":ref["sha256"]} for ref in extra_images]
    media_pins = [{k:ref[k] for k in ("kind","role","name","sha256")} for ref in media_refs]
    signature = video_signature(prompt,duration,source,pins+media_pins+
                                ([{"storyboard":False}] if not storyboard else []))
    expected = []
    if is_v2:
        frame_url = to_durl(io.BytesIO(source))
        first = dict(role="first_frame",sha256=hashlib.sha256(base64.b64decode(frame_url.split(",")[1])).hexdigest())
        expected = ([first] if storyboard else []) + pins + media_pins
        if (len(pins)+int(storyboard)>10 or len({x["sha256"] for x in expected}) != len(expected)):
            raise ValueError("Duplicate or excessive V2 references; no file dropped")
        if (file.exists() or state) and (state.get("signature") != signature or state.get("v2Inputs") != expected):
            raise RuntimeError(f"{sid}: cannot verify saved V2 inputs")

    if approved_sha256 and (file.exists() or state) and state.get("signature") != signature:
        raise RuntimeError(f"{sid}: cannot verify existing clip source; review before retake")
    def mark(status, **data):
        if is_v2:
            state.update(v2Inputs=expected,requestedDuration=duration,requestedModel=VIDEO_V2)
        state.update(status=status, scene=sid, signature=signature, imageSha256=frame_sha, repairNote=repair_note, **data)
        checkpoint(state_file,state)
        print(json.dumps(dict(event=status,scene=sid,taskId=state.get("taskId")),ensure_ascii=False),flush=True)

    if state.get("signature",signature) != signature:
        raise RuntimeError(f"{sid}: đầu vào đã đổi, cần duyệt phiên bản mới")
    # A valid MP4 by itself is not evidence of a completed pending intent.
    # Cached scoped clips must be the exact artifact that the receipt certified.
    if file.exists() and file.stat().st_size and (not state or state.get("status") == "artifact_ready"):
        info=clip_info(file)
        if is_v2 and ((state.get("v2Proof") or {}).get("sha256") != state.get("sha256")
                      or not info or not abs(info["duration"]-duration) <= .25):
            raise RuntimeError(f"{sid}: cached V2 artifact not verified")
        if info and (not state or state.get("sha256")==hashlib.sha256(file.read_bytes()).hexdigest()):
            mark("artifact_ready",sha256=hashlib.sha256(file.read_bytes()).hexdigest(),bytes=file.stat().st_size,media=info)
            return info
    if state.get("status") == "submission_unknown" and not (
            state.get("taskId") and state.get("requestKey") and state.get("canReconcile") is True):
        raise MediaHold(sid, state.get("category"))
    if state.get("status") in ("needs_review", "remote_failed"):
        raise RuntimeError(f"{sid}: chưa xác minh lượt gửi trước hoặc tác vụ bị từ chối. Cần kiểm tra trước khi tạo lại.")
    api_base, api_key = load_muse_config()
    origin_root = api_base.removesuffix("/v1")
    tid=state.get("taskId")
    if state.get("requestKey"):
        expect = hmac.new(api_key.encode(), state["requestKey"].encode(), hashlib.sha256).hexdigest()
        if state.get("credentialScope") != expect or state.get("endpointHash") != hashlib.sha256(api_base.encode()).hexdigest():
            raise RuntimeError(f"{sid}: Router scope changed; review required")
    if not tid and state.get("status") == "submitting":
        if not state.get("requestKey"):
            raise RuntimeError(f"{sid}: cannot reconcile legacy submission")
        tid = _recover_submission(api_base + "/videos", api_key, state["requestKey"], sid)
        mark("remote_submitted", taskId=tid)
    vurl=""
    if not tid:
        if state:
            raise RuntimeError(f"{sid}: thiếu mã tác vụ, cần kiểm tra")
        body=dict(model=media_model("video"),prompt=prompt,size="9:16",aspect_ratio="9:16",
                  seconds=duration,duration=duration)
        if is_v2:
            refs = [dict(source=frame_url,role="first_frame",order=0)] if storyboard else []
            for i, ref in enumerate(extra_images,len(refs)):
                encoded = to_durl(ref["path"])
                if hashlib.sha256(base64.b64decode(encoded.split(",")[1])).hexdigest() != ref["sha256"]:
                    raise ValueError(f"{sid}: stale V2 attachment")
                refs.append(dict(source=encoded,role=ref["role"],order=i))
            # Validate local hashes first so an invalid profile does not upload
            # any related samples. The uploaded ID belongs only to this API key.
            for ref in media_refs:
                limit = (20 if ref["kind"]=="audio" else 50) * 1024 * 1024
                source_file = Path(ref["path"])
                if (not source_file.is_file() or source_file.stat().st_size > limit
                        or hashlib.sha256(source_file.read_bytes()).hexdigest() != ref["sha256"]):
                    raise ValueError(f"{sid}: missing, changed or oversized V2 profile attachment")
            body["reference_images"] = refs
            for i, ref in enumerate(media_refs,len(refs)):
                payload = dict(file_id=_upload_v2_reference(api_base,api_key,ref),role=ref["role"],name=ref["name"],order=i)
                if ref["role"]=="previous_video":
                    body["previous_video"] = payload
                else:
                    field = "reference_audios" if ref["kind"]=="audio" else "reference_videos"
                    body.setdefault(field,[]).append(payload)
            _preflight_v2(api_base, api_key, body, expected)
        else:
            body["image"] = to_durl(io.BytesIO(source))
        request_key = str(uuid.uuid4())
        mark("submitting", requestKey=request_key,
             endpointHash=hashlib.sha256(api_base.encode()).hexdigest(),
             credentialScope=hmac.new(api_key.encode(), request_key.encode(), hashlib.sha256).hexdigest())
        # Keep the pre-POST checkpoint on transport errors for read-only reconciliation.
        created=http_json("POST",api_base+"/videos",api_key,body,timeout=120,request_key=state["requestKey"])
        tid=str(created.get("id") or created.get("task_id") or "").strip()
        vurl="" if is_v2 else pick_video_url(created)
        if not tid and not vurl:
            raise RuntimeError("Router không trả mã tác vụ")
        mark("remote_submitted",taskId=tid)
    limit=min(4,max(1,retries))
    first=state.get("downloadAttempt",0)
    if state.get("status")=="retry_wait":
        time.sleep(max(0,state.get("retryAt",0)-time.time()))
    if first>=limit:
        raise RuntimeError(f"{sid}: đã hết lượt tải lại, cần kiểm tra thủ công")
    for attempt in range(first,limit+1):
        try:
            if not vurl:
                for poll in range(720):
                    result=http_json("GET",api_base+"/videos/"+urllib.parse.quote(tid,safe=""),api_key,None,timeout=60)
                    status=str(result.get("status","")).lower()
                    if result.get("id", None if state.get("status") == "submission_unknown" else tid) != tid:
                        raise MediaHold(sid)
                    if _uncertain(result):
                        mark("submission_unknown", **_recovery_info(result))
                        raise MediaHold(sid, state["category"])
                    if status in ("failed","cancelled","canceled","error"):
                        mark("remote_failed")
                        raise RuntimeError(f"{sid}: Router báo {status}")
                    if is_v2:
                        if status=="succeeded":
                            proof = _v2_proof(result,tid,VIDEO_V2,expected,duration)
                            state["v2Proof"] = proof
                            vurl = "validated"
                            break
                        time.sleep(5)
                        continue
                    vurl=pick_video_url(result)
                    if not vurl and status in ("completed","succeeded","done","success"):
                        vurl=api_base+"/videos/"+urllib.parse.quote(tid,safe="")+"/content"
                    if vurl:
                        break
                    time.sleep(5)
                if not vurl:
                    raise RuntimeError(f"{sid}: hết thời gian chờ, tiếp tục bằng mã đã lưu")
            temp=out_mp4+".partial"
            if is_v2:
                _download_v2(api_base,api_key,result,proof,temp)
            else:
                download_binary(vurl,origin_root,api_key,temp,timeout=300)
            info=clip_info(temp)
            if is_v2 and (not info or not abs(info["duration"]-duration) <= .25):
                mark("needs_review", media=info, reason="output_duration_or_decode_mismatch")
                raise RuntimeError(f"{sid}: video V2 không khớp; giữ tệp để đối soát, không tự quay lại")
            if not info:
                raise ValueError("Tệp tải xuống không phải video hợp lệ")
            if file.exists():
                os.replace(file,out_mp4+f".invalid-{time.time_ns()}")
            os.replace(temp,file)
            mark("artifact_ready",sha256=hashlib.sha256(file.read_bytes()).hexdigest(),bytes=file.stat().st_size,media=info)
            return info
        except (urllib.error.URLError,TimeoutError,ConnectionError,ValueError) as exc:
            if isinstance(exc,urllib.error.HTTPError) and exc.code not in (408,429,500,502,503,504):
                raise
            # Only a repeat download of an existing task is eligible for repair.
            if attempt>=limit-1:
                if not tid or state.get("repairUsed") or not os.getenv("SWARM_REPAIR_ROLE"):
                    mark("needs_review",downloadAttempt=limit)
                    raise
                mark("repair_review",repairUsed=True,downloadAttempt=limit)
                reason=type(exc).__name__
                request={"model":"muse-chat","stream":False,"temperature":0,
                    "messages":[{"role":"system","content":os.environ["SWARM_REPAIR_ROLE"]+
                        " Phân tích lỗi tải của tác vụ đã có mã. Không tạo lại. Trả JSON với diagnosis và action RETRY_DOWNLOAD hoặc REVIEW."},
                        {"role":"user","content":json.dumps(dict(scene=sid,error=reason,attempts=limit))}]}
                text=muse_chat_text(api_base,api_key,request,timeout=90)
                verdict=json.loads(text[text.index("{"):text.rindex("}")+1])
                diagnosis=str(verdict.get("diagnosis",""))[:350]
                if verdict.get("action")!="RETRY_DOWNLOAD":
                    mark("needs_review",diagnosis=diagnosis)
                    raise
                mark("retry_download",diagnosis=diagnosis)
                vurl=""
                continue
            wait=[15,45,120][attempt]
            if isinstance(exc,urllib.error.HTTPError):
                delay=exc.headers.get("Retry-After","")
                if delay.isdecimal():
                    wait=max(wait,int(delay))
            mark("retry_wait",retryAt=time.time()+wait,downloadAttempt=attempt+1)
            time.sleep(wait)
            if tid:
                vurl=""
