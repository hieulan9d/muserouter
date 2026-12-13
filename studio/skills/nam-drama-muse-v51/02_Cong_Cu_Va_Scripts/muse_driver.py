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
from PIL import Image


def load_muse_config() -> tuple[str, str]:
    api_base = os.environ.get("MUSE_API_BASE", "").strip().rstrip("/")
    api_key = os.environ.get("MUSE_API_KEY", "").strip()
    if api_base and api_key:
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
    if os.path.exists(out_jpg) and os.path.getsize(out_jpg) > 45000:
        print(f"[KF {sid}] Reusing existing {os.path.basename(out_jpg)}", flush=True)
        return out_jpg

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
    last_err = None
    for attempt in range(1, retries + 1):
        try:
            t0 = time.time()
            res = http_json("POST", f"{api_base}/images/generations", api_key, body, timeout=300)
            items = res.get("data") if isinstance(res.get("data"), list) else [res]
            d = items[0] if items else {}
            if d.get("b64_json"):
                raw = base64.b64decode(d["b64_json"])
                Image.open(io.BytesIO(raw)).convert("RGB").save(out_jpg, quality=95)
            elif d.get("url"):
                tmp = out_jpg + ".tmp"
                download_binary(d["url"], origin_root, api_key, tmp)
                Image.open(tmp).convert("RGB").save(out_jpg, quality=95)
                if os.path.exists(tmp):
                    os.remove(tmp)
            else:
                raise RuntimeError("Missing url/b64_json: " + json.dumps(res)[:300])
            im = Image.open(out_jpg)
            print(f"[KF {sid}] OK in {time.time()-t0:.1f}s -> {im.size} ({os.path.getsize(out_jpg)} bytes)", flush=True)
            return out_jpg
        except urllib.error.HTTPError as he:
            msg = he.read().decode("utf-8", "replace")[:300]
            last_err = f"HTTP {he.code}: {msg}"
            wait_s = 12 if he.code in (409, 429, 503) else 7
            print(f"[KF {sid}] attempt {attempt}/{retries} {last_err} -> wait {wait_s}s", flush=True)
            time.sleep(wait_s)
        except Exception as exc:
            last_err = str(exc)
            print(f"[KF {sid}] attempt {attempt}/{retries} err: {last_err} -> wait 8s", flush=True)
            time.sleep(8)
    raise RuntimeError(f"Keyframe {sid} failed after {retries} retries: {last_err}")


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


def muse_gen_video(sid: str, prompt: str, kf_jpg: str, duration_s: int, out_mp4: str, retries: int = 4) -> dict:
    if os.path.exists(out_mp4) and os.path.getsize(out_mp4) > 120000:
        pr = probe_clip(out_mp4)
        if pr["duration"] >= 3.0 and pr["width"] > 0:
            print(f"[VID {sid}] Reusing existing {os.path.basename(out_mp4)} -> {pr}", flush=True)
            return pr

    api_base, api_key = load_muse_config()
    origin_root = api_base.replace("/v1", "")
    dur_int = max(5, min(10, int(round(duration_s))))
    body = {
        "model": "muse-video",
        "prompt": prompt,
        "size": "9:16",
        "aspect_ratio": "9:16",
        "seconds": dur_int,
        "duration": dur_int,
        "image": to_durl(kf_jpg),
    }

    last_err = None
    for attempt in range(1, retries + 1):
        try:
            t0 = time.time()
            created = http_json("POST", f"{api_base}/videos", api_key, body, timeout=120)
            vurl = pick_video_url(created)
            tid = str(created.get("id") or created.get("task_id") or "").strip()
            if not vurl:
                if not tid:
                    raise RuntimeError("Muse /videos returned no task id or url: " + json.dumps(created)[:300])
                print(f"[VID {sid}] Task {tid} submitted (target {dur_int}s), polling...", flush=True)
                poll_t0 = time.time()
                while time.time() - poll_t0 < 660:
                    time.sleep(5)
                    st_obj = http_json("GET", f"{api_base}/videos/{tid}", api_key, None, timeout=60)
                    vurl = pick_video_url(st_obj)
                    if vurl:
                        break
                    st = str(st_obj.get("status") or "").lower()
                    if st in ("completed", "succeeded", "done", "success"):
                        vurl = f"{api_base}/videos/{tid}/content"
                        break
                    if st in ("failed", "cancelled", "canceled", "error"):
                        err_detail = st_obj.get("error") or st_obj.get("message") or st_obj
                        raise RuntimeError(f"Task {tid} failed: {err_detail}")
                if not vurl:
                    raise TimeoutError(f"Task {tid} timed out after 660s")

            sz = download_binary(vurl, origin_root, api_key, out_mp4, timeout=300)
            if sz < 80000:
                raise RuntimeError(f"Downloaded video too small ({sz} bytes)")
            pr = probe_clip(out_mp4)
            print(f"[VID {sid}] SUCCESS in {time.time()-t0:.1f}s -> {pr} ({sz} bytes)", flush=True)
            return pr
        except urllib.error.HTTPError as he:
            msg = he.read().decode("utf-8", "replace")[:350]
            last_err = f"HTTP {he.code}: {msg}"
            wait_s = 15 if he.code in (409, 429, 503) else 8
            print(f"[VID {sid}] attempt {attempt}/{retries} {last_err} -> wait {wait_s}s", flush=True)
            time.sleep(wait_s)
        except Exception as exc:
            last_err = str(exc)
            print(f"[VID {sid}] attempt {attempt}/{retries} err: {last_err} -> wait 10s", flush=True)
            time.sleep(10)
    raise RuntimeError(f"Muse video {sid} failed after {retries} retries: {last_err}")
