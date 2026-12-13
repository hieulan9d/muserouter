# -*- coding: utf-8 -*-
"""
Portable Muse Image & Video Driver (`muse-image` -> 9:16 Keyframes, `muse-video` -> 5-10s Lip-Sync & Foley).
Reads API configuration from environment variables (`MUSE_API_BASE`, `MUSE_API_KEY`)
or `muse-api.json` in the current directory / `%APPDATA%\infinite-canvas-flow\muse-api.json`.
"""
import base64
import io
import json
import os
import shutil
import subprocess
import time
import urllib.error
import urllib.request
import urllib.parse
from PIL import Image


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
                return base, key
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


def to_durl(path: str, max_side: int = 1280) -> str:
    im = Image.open(path).convert("RGB")
    im.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=92)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def http_json(method: str, url: str, api_key: str, body=None, timeout: int = 300) -> dict:
    headers = {
        "Authorization": f"Bearer {api_key}",
        "User-Agent": "FullStudio/1.0",
    }
    data = None
    if body is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8")
    payload = json.loads(raw) if raw else {}
    if isinstance(payload, dict) and "code" in payload and payload["code"] not in (0, "0", None):
        raise RuntimeError(str(payload.get("msg") or payload.get("message") or payload))
    if isinstance(payload, dict) and isinstance(payload.get("data"), dict) and "code" in payload:
        return payload["data"]
    return payload


def download_binary(url: str, origin_root: str, api_key: str, out_path: str, timeout: int = 300) -> int:
    u = url.strip()
    if u.startswith("/"):
        u = origin_root + u
    headers = {"User-Agent": "FullStudio/1.0"}
    if u.startswith(origin_root):
        headers["Authorization"] = f"Bearer {api_key}"
    req = urllib.request.Request(u, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp, open(out_path, "wb") as f:
        f.write(resp.read())
    return os.path.getsize(out_path)


def muse_gen_keyframe(sid: str, prompt: str, ref_paths: list[str], out_jpg: str, retries: int = 5) -> str:
    intent = out_jpg+".request.json"
    if os.path.isfile(out_jpg):
        with Image.open(out_jpg) as image:
            image.verify()
        return out_jpg
    if os.path.isfile(intent):
        raise RuntimeError(f"{sid}: cần đối soát lần tạo ảnh trước khi gửi lại")
    api_base, api_key = load_muse_config()
    origin_root = api_base.replace("/v1", "")
    body = {
        "model": "muse-image",
        "prompt": prompt,
        "size": "9:16",
        "aspect_ratio": "9:16",
        "n": 1,
        "image": [to_durl(p) for p in ref_paths[:4]],
    }
    checkpoint(intent,dict(status="submitting",scene=sid))
    try:
        res = http_json("POST", f"{api_base}/images/generations", api_key, body, timeout=300)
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
            raise RuntimeError(f"{sid}: {reason} Đã gửi {len(body['image'])} ảnh mẫu.") from None
        if isinstance(error, dict) and error.get("code") == "upstream_refused":
            os.replace(intent, intent + ".refused-" + str(time.time_ns()))
            raise RuntimeError(
                f"{sid}: dịch vụ ảnh không tạo được ảnh (HTTP {exc.code}). "
                f"Đã gửi {len(body['image'])} ảnh mẫu. Kiểm tra mô tả và ảnh tham chiếu trước khi chạy lại bước này."
            ) from None
        raise RuntimeError(
            f"{sid}: HTTP {exc.code} khi tạo ảnh. Chưa xác định kết quả, cần đối soát trước khi gửi lại."
        ) from None
    items = res.get("data") if isinstance(res.get("data"),list) else [res]
    item = items[0] if items else {}
    if item.get("b64_json"):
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
    checkpoint(intent,dict(status="artifact_ready",scene=sid))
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


def muse_gen_video(sid, prompt, kf_jpg, duration_s, out_mp4, retries=4):
    import hashlib
    from pathlib import Path
    file = Path(out_mp4)
    state_file = out_mp4 + ".scene.json"
    state = json.loads(Path(state_file).read_text(encoding="utf8")) if os.path.exists(state_file) else {}
    duration = max(1, min(10, round(duration_s)))
    signature = hashlib.sha256(json.dumps([prompt,duration]).encode() + Path(kf_jpg).read_bytes()).hexdigest()
    def mark(status, **data):
        state.update(status=status, scene=sid, signature=signature, **data)
        checkpoint(state_file,state)
        print(json.dumps(dict(event=status,scene=sid,taskId=state.get("taskId")),ensure_ascii=False),flush=True)

    if state.get("signature",signature) != signature:
        raise RuntimeError(f"{sid}: đầu vào đã đổi, cần duyệt phiên bản mới")
    if file.exists() and file.stat().st_size:
        info=clip_info(file)
        if info and (not state.get("sha256") or state["sha256"]==hashlib.sha256(file.read_bytes()).hexdigest()):
            mark("artifact_ready",sha256=hashlib.sha256(file.read_bytes()).hexdigest(),bytes=file.stat().st_size,media=info)
            return info
    if state.get("status") in ("submitting","needs_review","remote_failed"):
        raise RuntimeError(f"{sid}: chưa xác minh lượt gửi trước hoặc tác vụ bị từ chối. Cần kiểm tra trước khi tạo lại.")
    api_base, api_key = load_muse_config()
    origin_root = api_base.removesuffix("/v1")
    tid=state.get("taskId")
    vurl=""
    if not tid:
        if state:
            raise RuntimeError(f"{sid}: thiếu mã tác vụ, cần kiểm tra")
        body=dict(model="muse-video",prompt=prompt,size="9:16",aspect_ratio="9:16",
                  seconds=duration,duration=duration,image=to_durl(kf_jpg))
        mark("submitting")
        try:
            created=http_json("POST",api_base+"/videos",api_key,body,timeout=120)
            tid=str(created.get("id") or created.get("task_id") or "").strip()
            vurl=pick_video_url(created)
            if not tid and not vurl:
                raise RuntimeError("Router không trả mã tác vụ")
        except Exception:
            mark("needs_review")
            raise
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
                for poll in range(132):
                    result=http_json("GET",api_base+"/videos/"+urllib.parse.quote(tid,safe=""),api_key,None,timeout=60)
                    status=str(result.get("status","")).lower()
                    if status in ("failed","cancelled","canceled","error"):
                        mark("remote_failed")
                        raise RuntimeError(f"{sid}: Router báo {status}")
                    vurl=pick_video_url(result)
                    if not vurl and status in ("completed","succeeded","done","success"):
                        vurl=api_base+"/videos/"+urllib.parse.quote(tid,safe="")+"/content"
                    if vurl:
                        break
                    time.sleep(5)
                if not vurl:
                    raise RuntimeError(f"{sid}: hết thời gian chờ, tiếp tục bằng mã đã lưu")
            temp=out_mp4+".partial"
            download_binary(vurl,origin_root,api_key,temp,timeout=300)
            info=clip_info(temp)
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
                reply=http_json("POST",api_base+"/chat/completions",api_key,request,timeout=90)
                text=reply["choices"][0]["message"]["content"]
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
