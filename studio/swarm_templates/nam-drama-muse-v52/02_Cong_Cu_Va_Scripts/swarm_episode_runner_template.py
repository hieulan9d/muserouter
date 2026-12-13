# -*- coding: utf-8 -*-
"""
Template Thực Thi Tập Phim Cho Swarm V52 (`swarm_episode_runner_template.py`).

Đọc hợp đồng chuẩn `01_blueprint/episode_blueprint.json` và tách bạch ghi tệp theo đúng
vai trò trong Swarm:
  - Stage 1 (`--stage 1`, dành cho `@director`):
      Chỉ ghi vào `02_keyframes/` (`kf_<id>.jpg` + `Check_KFs.jpg`).
  - Stage 2 (`--stage 2`, dành cho `@producer` sau Gate 1 PASS):
      Quay clip `muse-video` tối đa 5 luồng song song vào `03_production/clips_raw/`,
      chạy `faster-whisper` kiểm tra chống lặp từ & cắt cụt cuối câu (`eof_tail >= 0.40s`),
      lưu `03_production/forensic_whisper.json`.
  - Stage 3 (`--stage 3`, dành cho `@producer`):
      Dựng hậu kỳ linh hoạt theo cả 6 chế độ `hook_mode` (`IN_MEDIA_RES`, `COLD_LINE_ECU`,
      `HITCHCOCK_SECRET`, `CONFRONTATION_OPEN`, `SILENT_CONTRAST`, `CLIMAX_FLASH_FORWARD`),
      màu `Kodak 2383 Lifted` (`0px` viền đen), mix audio 4 bus (`-14.0 LUFS` 2-pass),
      thẻ CTA căn giữa `X=540`, chạy `video_qc_gate.py inspect`, xuất `QC_TRANSITION_PAIRS.jpg`
      và `QC_ENDCARD_6FRAMES_STRIP.jpg` vào `03_production/qc_inspect/`.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
import re
import shutil
import subprocess
import sys
import textwrap
import time

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
PACKAGE_ROOT = os.path.abspath(os.path.join(SCRIPT_DIR, ".."))
DEFAULT_ASSETS_DIR = os.path.join(PACKAGE_ROOT, "03_Tai_Nguyen_Mau")
DEFAULT_QC_GATE = os.path.join(SCRIPT_DIR, "video_qc_gate.py")

if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from muse_driver import muse_gen_keyframe, muse_gen_video, probe_clip
from safe_zone_9x16 import audit_rgba_overlay_safe_zone, is_box_safe_9x16

W, H, FPS, SR = 1080, 1920, 30, 48000
MAX_MUSE_STREAMS = 5

HOOK_MODES = (
    "IN_MEDIA_RES",
    "COLD_LINE_ECU",
    "HITCHCOCK_SECRET",
    "CONFRONTATION_OPEN",
    "SILENT_CONTRAST",
    "CLIMAX_FLASH_FORWARD",
)

# Preset from cinema-post-mix-v52, applied before transitions.
KODAK_2383_LIFTED_VF = ("eq=contrast=1.05:saturation=0.97,vignette=PI/7.0,"
    "curves=m='0/0.115 0.22/0.215 0.50/0.505 0.80/0.82 1/0.97':r='0/0.112 0.5/0.510 1/0.97':"
    "g='0/0.115 0.5/0.500 1/0.96':b='0/0.135 0.5/0.492 1/0.94',noise=alls=3:allf=t+u")


def resolve_ffmpeg() -> str:
    env_bin = os.environ.get("FFMPEG_BIN", "").strip()
    if env_bin and os.path.exists(env_bin):
        return env_bin
    found = shutil.which("ffmpeg")
    if found:
        return found
    raise FileNotFoundError("Không tìm thấy ffmpeg trong PATH hoặc biến môi trường FFMPEG_BIN.")


def resolve_ffprobe() -> str:
    env_bin = os.environ.get("FFPROBE_BIN", "").strip()
    if env_bin and os.path.exists(env_bin):
        return env_bin
    found = shutil.which("ffprobe")
    if found:
        return found
    raise FileNotFoundError("Không tìm thấy ffprobe trong PATH hoặc biến môi trường FFPROBE_BIN.")


def detect_video_encoder(ffmpeg_bin: str) -> list[str]:
    """Ưu tiên `h264_nvenc`; tự động lùi sạch sang `libx264` nếu máy không có GPU/NVENC."""
    forced = os.environ.get("SWARM_VIDEO_CODEC", "").strip().lower()
    if forced == "libx264":
        print("[ENC] SWARM_VIDEO_CODEC=libx264 -> sử dụng bộ mã hóa phần mềm libx264.", flush=True)
        return ["-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p", "-profile:v", "main"]

    try:
        probe_cmd = [
            ffmpeg_bin, "-v", "error",
            "-f", "lavfi", "-i", "color=c=black:s=128x128:d=0.1:r=30",
            "-frames:v", "2", "-c:v", "h264_nvenc", "-preset", "p5", "-cq", "18",
            "-f", "null", "-",
        ]
        res = subprocess.run(probe_cmd, capture_output=True, text=True, timeout=15)
        if res.returncode == 0:
            print("[ENC] Đã xác minh phần cứng NVENC -> sử dụng h264_nvenc.", flush=True)
            return ["-c:v", "h264_nvenc", "-preset", "p5", "-cq", "18", "-pix_fmt", "yuv420p", "-profile:v", "main"]
    except Exception as exc:
        print(f"[ENC] Kiểm tra h264_nvenc gặp lỗi ({exc}) -> chuyển sang libx264.", flush=True)

    print("[ENC] Lưu ý Fallback: `h264_nvenc` không khả dụng trên máy này -> tự động chuyển sạch sang `libx264`.", flush=True)
    return ["-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p", "-profile:v", "main"]


def load_blueprint(episode_dir: str) -> dict:
    bp_path = os.path.join(episode_dir, "01_blueprint", "episode_blueprint.json")
    if not os.path.exists(bp_path):
        raise FileNotFoundError(f"Thiếu hợp đồng đầu vào: {bp_path}")
    with open(bp_path, "r", encoding="utf-8") as f:
        bp = json.load(f)
    if not bp.get("episode_id"):
        bp["episode_id"] = "EP01"
    if bp.get("hook_mode") not in HOOK_MODES:
        bp["hook_mode"] = "IN_MEDIA_RES"
    if not bp.get("shots") and isinstance(bp.get("scenes"), list):
        bp["shots"] = bp["scenes"]
    if not bp.get("shots"):
        raise ValueError("`episode_blueprint.json` thiếu danh sách `shots`.")
    ids=[shot.get("id","") for shot in bp["shots"]]
    if len(set(ids))!=len(ids) or not all(re.fullmatch(r"[\w-]+",i) for i in ids+[bp["episode_id"]]):
        raise ValueError("ID tập/cảnh trùng hoặc không hợp lệ")
    return bp


def _resolve_font(assets_dir: str, bold: bool = False) -> str | None:
    name = "BeVietnamPro-Bold.ttf" if bold else "BeVietnamPro-SemiBold.ttf"
    cand = os.path.join(assets_dir, "fonts", name)
    if os.path.exists(cand):
        return cand
    win_cand = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "Windows", "Fonts", name)
    if win_cand and os.path.exists(win_cand):
        return win_cand
    return None


def _resolve_cast_refs(shot: dict, cast_dir: str, default_cast_ids: list[str]) -> list[str]:
    refs: list[str] = []
    cast_ids = shot.get("cast_ids") or ([shot["speaker"]] if shot.get("speaker") else default_cast_ids)
    manifest=os.path.join(cast_dir,"cast.json")
    if os.path.isfile(manifest):
        with open(manifest,encoding="utf8") as stream:
            cast=json.load(stream)
        if cast and shot.get("cast_ids")==[]:
            return []
        names={str(cid).casefold() for cid in cast_ids}
        chosen=[c for c in cast if c["id"].casefold() in names or c["name"].casefold() in names]
        if chosen:
            for angle in range(3):
                for c in chosen:
                    if len(c["files"])>angle:
                        refs.append(os.path.join(cast_dir,os.path.basename(c["files"][angle])))
            return refs[:4]
    if shot.get("ref_paths"):
        return [os.path.join(cast_dir,os.path.basename(name)) for name in shot["ref_paths"][:4] if os.path.isfile(os.path.join(cast_dir,os.path.basename(name)))]
    for cid in cast_ids:
        if not cid or not re.fullmatch(r"[\w -]+",str(cid)) or str(cid).upper() in ("NONE", "NARRATOR", "SILENT"):
            continue
        for suffix in ("2panel", "face", "body"):
            cand = os.path.join(cast_dir, f"{cid}_{suffix}.jpg")
            if os.path.exists(cand):
                refs.append(cand)
                break
    if not refs and cast_dir and os.path.isdir(cast_dir):
        for fname in sorted(os.listdir(cast_dir)):
            if fname.lower().endswith((".jpg", ".jpeg", ".png", ".webp")):
                refs.append(os.path.join(cast_dir, fname))
                if len(refs) >= 4:
                    break
    return refs[:4]


def _build_kf_prompt(bp: dict, shot: dict) -> str:
    if shot.get("kf_prompt"):
        return str(shot["kf_prompt"])
    setting = bp.get("setting", "Warm Hanoi townhouse interior")
    seat_lock = json.dumps(bp.get("seat_lock") or {}, ensure_ascii=False)
    return (
        f"Photorealistic vertical 9:16 cinema frame, {shot.get('shot_size', 'MS')}, "
        f"{shot.get('camera_angle', 'eye-level')}, eyeline: {shot.get('eyeline', 'natural')}. "
        f"Setting: {setting}. Seat lock: {seat_lock}. Action: {shot.get('action', '')}. "
        f"Reveal prop: {bp.get('reveal_prop', '')}. "
        "Kodak Vision3 500T 2383 film texture, lifted #16151C shadows, ZERO black bars, ZERO text, ZERO watermarks."
    )


def _build_video_prompt(bp: dict, shot: dict) -> str:
    if shot.get("vprompt"):
        return str(shot["vprompt"])
    speaker = str(shot.get("speaker") or "").strip()
    dialogue = str(shot.get("dialogue") or "").strip()
    action = str(shot.get("action") or "").strip()
    shot_size = str(shot.get("shot_size") or "MS").strip()
    angle = str(shot.get("camera_angle") or "eye-level").strip()
    eyeline = str(shot.get("eyeline") or "locked eyeline").strip()
    base = (
        f"Photorealistic vertical 9:16 {shot_size} {angle} shot (NO camera cut, eyeline: {eyeline}): "
        f"{action}. "
    )
    if dialogue and speaker:
        return (
            base
            + f"ONLY {speaker} opens mouth and speaks clearly in Northern Vietnamese with natural lip-sync: "
            + f"\"{dialogue}\" "
            + "STRICT SILENCE LOCK ON ALL NON-SPEAKERS: all other people in frame MUST keep their lips COMPLETELY CLOSED and STILL. "
            + "Clean diegetic voice and natural foley, NO background music, NO text, NO watermark."
        )
    return base + "Natural foley only, STRICT SILENCE LOCK (0% speech), NO background music, NO text, NO watermark."


def run_stage1_keyframes(episode_dir: str, bp: dict, cast_dir: str, assets_dir: str, max_workers: int = 5) -> str:
    from PIL import Image, ImageDraw, ImageFilter, ImageFont

    kf_dir = os.path.join(episode_dir, "02_keyframes")
    os.makedirs(kf_dir, exist_ok=True)
    ep_id = bp["episode_id"]
    default_cast = bp.get("cast_ids") or []
    shots = bp["shots"]

    def _gen(shot: dict) -> tuple[str, str]:
        sid = shot["id"]
        out_jpg = os.path.join(kf_dir, f"kf_{sid}.jpg")
        if os.path.exists(out_jpg):
            try:
                with Image.open(out_jpg) as existing:
                    existing.load()
                return sid, out_jpg
            except OSError:
                os.replace(out_jpg,out_jpg+f".invalid-{time.time_ns()}")
        refs = _resolve_cast_refs(shot, cast_dir, default_cast)
        location=os.path.join(cast_dir,"locations",os.path.basename(str(shot.get("location_image") or "")))
        if os.path.isfile(location):
            refs=refs[:3]+[location]
        prompt = _build_kf_prompt(bp, shot)
        raw_jpg = out_jpg + ".raw.jpg"
        muse_gen_keyframe(f"{ep_id}_{sid}", prompt, refs, raw_jpg, retries=6)
        im = Image.open(raw_jpg).convert("RGB").resize((W, H), Image.Resampling.LANCZOS)
        im = im.filter(ImageFilter.UnsharpMask(radius=1.05, percent=60, threshold=2))
        im.save(out_jpg+".partial",format="JPEG",quality=94)
        os.replace(out_jpg+".partial",out_jpg)
        if os.path.exists(raw_jpg):
            os.remove(raw_jpg)
        if os.path.exists(raw_jpg+".request.json"):
            os.remove(raw_jpg+".request.json")
        return sid, out_jpg

    workers = max(1, min(MAX_MUSE_STREAMS, int(max_workers)))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = dict(pool.map(_gen, shots))

    cols = 5 if len(shots) >= 5 else max(1, len(shots))
    rows = max(1, (len(shots) + cols - 1) // cols)
    cw, ch = 360, 640
    sheet = Image.new("RGB", (cw * cols, ch * rows), (20, 19, 26))
    dr = ImageDraw.Draw(sheet)
    fp_font = _resolve_font(assets_dir, bold=False)
    font = ImageFont.truetype(fp_font, 16) if fp_font else ImageFont.load_default()
    for i, shot in enumerate(shots):
        sid = shot["id"]
        c, r = i % cols, i // cols
        im = Image.open(results[sid]).convert("RGB").resize((cw - 12, ch - 44), Image.Resampling.LANCZOS)
        sheet.paste(im, (c * cw + 6, r * ch + 6))
        lbl = f"{sid}: {shot.get('shot_size', '')} {shot.get('speaker', '')}".strip()
        dr.text((c * cw + 10, r * ch + ch - 32), lbl[:38], fill=(255, 224, 112), font=font)
    cs_p = os.path.join(kf_dir, "Check_KFs.jpg")
    sheet.save(cs_p, quality=93)
    print(f"[STAGE 1] Check_KFs.jpg -> {cs_p}", flush=True)
    return cs_p


def _norm_tok(w: str) -> str:
    return re.sub(
        r"[^\wàáảãạăắằẳẵặâấầẩẫậèéẻẽẹêếềểễệìíỉĩịòóỏõọôốồổỗộơớờởỡợùúủũụưứừửữựỳýỷỹỵđ]",
        "",
        w.lower(),
    ).strip()


def has_internal_repeat(words: list[dict]) -> tuple[bool, float | None]:
    toks = [(_norm_tok(w["w"]), w["s"], w["e"]) for w in words if len(_norm_tok(w["w"])) >= 2]
    for n in (4, 3, 2, 1):
        for i in range(len(toks) - 2 * n + 1):
            if [t[0] for t in toks[i : i + n]] == [t[0] for t in toks[i + n : i + 2 * n]]:
                if toks[i + n][1] - toks[i + n - 1][2] <= 1.55:
                    return True, max(0.5, toks[i + n][1] - 0.06)
    return False, None


def run_stage2_shoot_and_whisper(episode_dir: str, bp: dict, max_workers: int = 5) -> dict:
    sys.modules.setdefault("torch", None)
    from faster_whisper import WhisperModel

    kf_dir = os.path.join(episode_dir, "02_keyframes")
    prod_dir = os.path.join(episode_dir, "03_production")
    clips_dir = os.path.join(prod_dir, "clips_raw")
    os.makedirs(clips_dir, exist_ok=True)

    ep_id = bp["episode_id"]
    shots = bp["shots"]

    def _shoot(shot: dict) -> tuple[str, dict]:
        sid = shot["id"]
        kf_p = os.path.join(kf_dir, f"kf_{sid}.jpg")
        if not os.path.exists(kf_p):
            raise FileNotFoundError(f"Thiếu keyframe đầu vào từ Stage 1: {kf_p}")
        mp4_p = os.path.join(clips_dir, f"{sid}_muse_raw.mp4")
        vprompt = _build_video_prompt(bp, shot)
        dur = int(max(5, min(10, round(float(shot.get("dur", 6))))))
        return sid, muse_gen_video(f"{ep_id}_{sid}", vprompt, kf_p, dur, mp4_p)

    workers = max(1, min(MAX_MUSE_STREAMS, int(max_workers)))
    print(f"=== STAGE 2: QUAY {len(shots)} CLIP MUSE ({workers} LUỒNG SONG SONG, TỐI ĐA 5) ===", flush=True)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        tasks=[(s["id"],pool.submit(_shoot,s)) for s in shots]
        failures=[]
        for sid, future in tasks:
            try:
                future.result()
            except Exception as error:
                failures.append(sid)
                print(json.dumps(dict(event="scene_failed",scene=sid,error=str(error)[:250]),ensure_ascii=False),flush=True)
        if failures:
            raise RuntimeError("Cần kiểm tra các cảnh: "+", ".join(failures))

    import hashlib
    from muse_driver import checkpoint
    wm = None
    forensic: dict[str, dict] = {}
    for shot in shots:
        sid = shot["id"]
        mp4 = os.path.join(clips_dir, f"{sid}_muse_raw.mp4")
        with open(mp4,"rb") as stream:
            digest=hashlib.sha256(stream.read()).hexdigest()
        cache=mp4+".whisper.json"
        if os.path.isfile(cache):
            with open(cache,encoding="utf8") as stream:
                saved=json.load(stream)
            if saved.get("digest")==digest and saved.get("dialogue")==shot.get("dialogue"):
                forensic[sid]=saved["analysis"]
                continue
        raw_dur = float(probe_clip(mp4)["duration"])
        has_speech = bool(str(shot.get("dialogue") or "").strip())
        words: list[dict] = []
        if has_speech:
            vprompt = _build_video_prompt(bp, shot)
            dur = int(max(5, min(10, round(float(shot.get("dur", 6))))))
            if wm is None:
                wm = WhisperModel("small", device="cpu", compute_type="int8", cpu_threads=4)
            segs, _ = wm.transcribe(
                mp4,
                language="vi",
                word_timestamps=True,
                vad_filter=True,
                condition_on_previous_text=False,
                beam_size=3,
            )
            words = [
                {"s": round(float(w.start), 3), "e": round(float(w.end), 3), "w": w.word.strip()}
                for s in segs
                for w in (s.words or [])
                if w.word.strip()
            ]
            rep_found, cut_pt = has_internal_repeat(words)
            if rep_found and cut_pt:
                words = [w for w in words if w["e"] <= cut_pt]
                raw_dur = min(raw_dur, cut_pt)
            if len(words)<3 or raw_dur-words[-1]["e"]<.4:
                print(f"[QC {sid}] Kiểm tra lời thoại trước khi yêu cầu quay lại",flush=True)

        forensic[sid] = {
            "raw_dur": raw_dur,
            "words": words,
            "transcript": " ".join(w["w"] for w in words),
            "w0": words[0]["s"] if words else None,
            "we": words[-1]["e"] if words else None,
        }
        checkpoint(cache,dict(digest=digest,dialogue=shot.get("dialogue"),analysis=forensic[sid]))
        print(f"[Whisper {sid}] ({raw_dur:.2f}s) [{forensic[sid]['w0']}..{forensic[sid]['we']}] -> {forensic[sid]['transcript']}", flush=True)

    forensic_path = os.path.join(prod_dir, "forensic_whisper.json")
    checkpoint(forensic_path,forensic)
    return forensic


def build_hook_and_story_plan(bp: dict, forensic: dict) -> list[dict]:
    """
    Xây dựng danh sách segment dựng linh hoạt cho TẤT CẢ 6 chế độ `hook_mode` V52:
      - IN_MEDIA_RES
      - COLD_LINE_ECU
      - HITCHCOCK_SECRET
      - CONFRONTATION_OPEN
      - SILENT_CONTRAST
      - CLIMAX_FLASH_FORWARD
    Đảm bảo không lặp y nguyên cảnh mở đầu ngay sau Hook.
    """
    hook_mode = bp["hook_mode"]
    shots = bp["shots"]

    def _calc_win(sid: str, min_d: float, pad_pre: float = 0.35, pad_post: float = 0.72, force_ss0: bool = False) -> tuple[float, float]:
        inf = forensic[sid]
        rd = float(inf["raw_dur"])
        if inf.get("w0") is None:
            ss = 0.15
            return ss, round(min(max(2.2, rd - ss - 0.1), min_d), 3)
        ss = 0.0 if (force_ss0 or inf["w0"] < pad_pre + 0.1) else round(max(0.0, inf["w0"] - pad_pre), 3)
        end_t = min(rd, max(ss + min_d, (inf["we"] or ss + min_d) + pad_post))
        return ss, round(max(2.0, end_t - ss), 3)

    hook_candidates = [s for s in shots if s.get("is_hook_source")]
    non_opening_candidates = [s for s in hook_candidates if s["id"] != shots[0]["id"]]
    primary_hook = (non_opening_candidates or hook_candidates or [shots[min(1, len(shots) - 1)]])[0]

    segments: list[dict] = []
    skip_story_ids: set[str] = set()

    if hook_mode == "CLIMAX_FLASH_FORWARD":
        h1 = primary_hook
        h1_ss, h1_d = _calc_win(h1["id"], 3.0, force_ss0=True, pad_post=0.40)
        segments.append({
            "id": f"H01_flash_{h1['id']}",
            "src": h1["id"],
            "ss": h1_ss,
            "dur": min(3.6, h1_d),
            "speech": bool(str(h1.get("dialogue") or "").strip()),
            "j": 0.0, "l": 0.08, "fi": 0.14, "zoom": 1.02, "is_hook": True,
        })
        if len(non_opening_candidates) >= 2:
            h2 = non_opening_candidates[1]
            h2_ss, h2_d = _calc_win(h2["id"], 1.8, pad_pre=0.25, pad_post=0.35)
            segments.append({
                "id": f"H02_react_{h2['id']}",
                "src": h2["id"],
                "ss": h2_ss,
                "dur": min(2.1, h2_d),
                "speech": bool(str(h2.get("dialogue") or "").strip()),
                "j": 0.0, "l": 0.05, "zoom": 1.02, "is_hook": True,
            })
        segments.append({
            "id": "H03_lifted_dark_bridge",
            "src": "BRIDGE",
            "bridge_src": h1["id"],
            "ss": 0.0, "dur": 0.65, "speech": False, "j": 0.0, "l": 0.0, "zoom": 1.00, "is_hook_end": True,
        })

    elif hook_mode == "IN_MEDIA_RES":
        h1 = (hook_candidates or [shots[0]])[0]
        h1_ss, h1_d = _calc_win(h1["id"], 4.2, force_ss0=True, pad_post=0.55)
        segments.append({
            "id": f"H01_inmedia_{h1['id']}",
            "src": h1["id"],
            "ss": h1_ss,
            "dur": min(5.2, h1_d),
            "speech": bool(str(h1.get("dialogue") or "").strip()),
            "j": 0.0, "l": 0.10, "fi": 0.10, "zoom": 1.02, "is_hook_end": True,
        })
        if h1["id"] == shots[0]["id"]:
            skip_story_ids.add(h1["id"])

    elif hook_mode == "COLD_LINE_ECU":
        ecu_cands = [s for s in shots if str(s.get("shot_size", "")).upper() == "ECU" and str(s.get("dialogue") or "").strip()]
        h1 = (ecu_cands or hook_candidates or [shots[0]])[0]
        h1_ss, h1_d = _calc_win(h1["id"], 3.5, pad_pre=0.20, pad_post=0.45)
        segments.append({
            "id": f"H01_coldecu_{h1['id']}",
            "src": h1["id"],
            "ss": h1_ss,
            "dur": min(4.5, h1_d),
            "speech": bool(str(h1.get("dialogue") or "").strip()),
            "j": 0.0, "l": 0.06, "fi": 0.12, "zoom": 1.03, "is_hook": True,
        })
        segments.append({
            "id": "H02_ecu_lifted_bridge",
            "src": "BRIDGE",
            "bridge_src": h1["id"],
            "ss": 0.0, "dur": 0.45, "speech": False, "j": 0.0, "l": 0.0, "zoom": 1.00, "is_hook_end": True,
        })
        if h1["id"] == shots[0]["id"]:
            skip_story_ids.add(h1["id"])

    elif hook_mode == "HITCHCOCK_SECRET":
        h1 = primary_hook
        h1_ss, h1_d = _calc_win(h1["id"], 3.5, force_ss0=True, pad_post=0.45)
        segments.append({
            "id": f"H01_secret_{h1['id']}",
            "src": h1["id"],
            "ss": h1_ss,
            "dur": min(4.6, h1_d),
            "speech": bool(str(h1.get("dialogue") or "").strip()),
            "j": 0.0, "l": 0.08, "fi": 0.14, "zoom": 1.02, "is_hook_end": True, "secret_tick": True,
        })

    elif hook_mode == "CONFRONTATION_OPEN":
        spoken = [s for s in shots if str(s.get("dialogue") or "").strip()]
        h1 = (hook_candidates or spoken or [shots[0]])[0]
        h1_ss, h1_d = _calc_win(h1["id"], 4.0, force_ss0=True, pad_post=0.50)
        segments.append({
            "id": f"H01_confront_{h1['id']}",
            "src": h1["id"],
            "ss": h1_ss,
            "dur": min(5.0, h1_d),
            "speech": True,
            "j": 0.0, "l": 0.12, "fi": 0.08, "zoom": 1.02, "is_hook_end": True,
        })
        if h1["id"] == shots[0]["id"]:
            skip_story_ids.add(h1["id"])

    elif hook_mode == "SILENT_CONTRAST":
        silent_cands = [s for s in shots if not str(s.get("dialogue") or "").strip()]
        h1 = (silent_cands or hook_candidates or [shots[0]])[0]
        rd = float(forensic[h1["id"]]["raw_dur"])
        segments.append({
            "id": f"H01_silent_{h1['id']}",
            "src": h1["id"],
            "ss": 0.15,
            "dur": round(min(3.8, max(2.4, rd - 0.3)), 3),
            "speech": False,
            "j": 0.0, "l": 0.0, "fi": 0.18, "zoom": 1.00, "is_hook_end": True,
        })
        if h1["id"] == shots[0]["id"]:
            skip_story_ids.add(h1["id"])

    # Thân bài tuần tự theo `shots`
    for idx, shot in enumerate(shots):
        sid = shot["id"]
        if sid in skip_story_ids:
            continue
        is_last = idx == len(shots) - 1
        has_speech = bool(str(shot.get("dialogue") or "").strip())
        target_min = max(3.6, min(8.5, float(shot.get("dur", 5.5)) - 0.8))
        ss, dur = _calc_win(sid, target_min, pad_pre=0.35, pad_post=0.80 if is_last else 0.65)
        seg = {
            "id": f"{sid}_story",
            "src": sid,
            "ss": ss,
            "dur": dur,
            "speech": has_speech,
            "j": -0.14 if (has_speech and idx > 0 and not is_last) else 0.0,
            "l": 0.14 if (has_speech and not is_last) else 0.0,
            "fi": 0.16 if idx == 0 else 0.0,
            "fo": 0.35 if is_last else 0.0,
            "zoom": 1.02 if ("OTS" in str(shot.get("shot_size", "")).upper() or is_last) else 1.00,
            "is_cta": is_last,
            "silence_drop": bool(shot.get("silence_drop", False)),
        }
        segments.append(seg)
    return segments


def render_cta_overlay_png(question_vi: str, out_png: str, assets_dir: str, is_split_part1: bool = False) -> str:
    from PIL import Image, ImageDraw, ImageFont

    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    dr = ImageDraw.Draw(img)
    f_semi = _resolve_font(assets_dir, bold=False)
    f_bold = _resolve_font(assets_dir, bold=True) or f_semi
    font_q = ImageFont.truetype(f_semi, 23) if f_semi else ImageFont.load_default()
    font_btn = ImageFont.truetype(f_bold, 20) if f_bold else ImageFont.load_default()

    # Căn giữa tuyệt đối X=540, width=660 <= 680px, y2=1508 <= 1542px
    x0, x1 = 210, 870
    y0, y1 = 1332, 1508
    ok_box, reasons = is_box_safe_9x16(x0, y0, x1, y1, require_center_x540=True)
    if not ok_box:
        raise RuntimeError(f"CTA box vi phạm vùng an toàn 9:16: {reasons}")

    dr.rounded_rectangle([x0 + 3, y0 + 5, x1 + 3, y1 + 5], radius=22, fill=(0, 0, 0, 95))
    dr.rounded_rectangle([x0, y0, x1, y1], radius=22, fill=(22, 21, 28, 232), outline=(232, 193, 112, 245), width=2)

    lines = textwrap.wrap((question_vi or "Bạn nghĩ sao về tình huống này?").strip(), width=42)[:2]
    ty = y0 + 20 if len(lines) == 2 else y0 + 34
    for ln in lines:
        bb = dr.textbbox((0, 0), ln, font=font_q)
        dr.text((540 - (bb[2] - bb[0]) // 2, ty), ln, font=font_q, fill=(255, 248, 236, 255))
        ty += 32

    pill_w, pill_h = 516, 44
    px0, px1 = 540 - pill_w // 2, 540 + pill_w // 2
    py0, py1 = y1 - 58, y1 - 14
    dr.rounded_rectangle([px0, py0, px1, py1], radius=22, fill=(224, 170, 68, 255))
    cta_txt = "Bấm theo dõi xem tiếp Phần 2" if is_split_part1 else "Bình luận ý kiến  ·  + Bấm Theo Dõi Kênh"
    bb2 = dr.textbbox((0, 0), cta_txt, font=font_btn)
    dr.text((540 - (bb2[2] - bb2[0]) // 2, py0 + (pill_h - (bb2[3] - bb2[1])) // 2 - 3), cta_txt, font=font_btn, fill=(22, 21, 28, 255))

    ok_ov, ov_details = audit_rgba_overlay_safe_zone(img)
    if not ok_ov:
        raise RuntimeError(f"CTA RGBA vi phạm Safe Zone 9:16: {ov_details}")
    img.save(out_png)
    return out_png


def run_stage3_assemble_and_inspect(
    episode_dir: str,
    bp: dict,
    forensic: dict,
    assets_dir: str,
    qc_gate_py: str,
) -> dict:
    import numpy as np
    import soundfile as sf
    from PIL import Image, ImageDraw

    ffmpeg_bin = resolve_ffmpeg()
    ffprobe_bin = resolve_ffprobe()
    enc_args = detect_video_encoder(ffmpeg_bin)

    prod_dir = os.path.join(episode_dir, "03_production")
    clips_dir = os.path.join(prod_dir, "clips_raw")
    build_dir = os.path.join(prod_dir, "build_v52")
    qc_dir = os.path.join(prod_dir, "qc_inspect")
    for d in (build_dir, qc_dir):
        os.makedirs(d, exist_ok=True)

    def _dec_stereo(path: str, tag: str, start_s: float = 0.0, dur_s: float | None = None) -> np.ndarray:
        tmp_w = os.path.join(build_dir, f"_dec_{tag}.wav")
        cmd = [ffmpeg_bin, "-y", "-v", "error"]
        if start_s > 0:
            cmd += ["-ss", f"{start_s:.3f}"]
        cmd += ["-i", path]
        if dur_s is not None:
            cmd += ["-t", f"{dur_s:.3f}"]
        cmd += ["-vn", "-ac", "2", "-ar", str(SR), "-c:a", "pcm_f32le", tmp_w]
        subprocess.run(cmd, check=True)
        data, _ = sf.read(tmp_w, dtype="float32", always_2d=True)
        if os.path.exists(tmp_w):
            os.remove(tmp_w)
        return data

    def _fade(arr: np.ndarray, fi_s: float = 0.04, fo_s: float = 0.05) -> np.ndarray:
        out = arr.copy()
        n = len(out)
        fi, fo = min(n // 2, int(fi_s * SR)), min(n // 2, int(fo_s * SR))
        if fi > 1:
            out[:fi] *= np.linspace(0.0, 1.0, fi, dtype=np.float32)[:, None]
        if fo > 1:
            out[n - fo :] *= np.linspace(1.0, 0.0, fo, dtype=np.float32)[:, None]
        return out

    def _rms_norm(arr: np.ndarray, has_speech: bool, target_dbfs: float = -17.0) -> np.ndarray:
        if len(arr) == 0:
            return arr
        rms = float(np.sqrt(np.mean(np.square(arr)) + 1e-12))
        cur_db = 20.0 * np.log10(max(rms, 1e-6))
        gain_db = min(6.0, max(-12.0, -27.0 - cur_db)) if not has_speech else min(13.0, max(-10.0, target_dbfs - cur_db))
        out = arr * (10.0 ** (gain_db / 20.0))
        pk = float(np.max(np.abs(out)) + 1e-9)
        if pk > 0.89:
            out *= 0.89 / pk
        return out.astype(np.float32)

    def _mix_at(bus: np.ndarray, clip: np.ndarray, start_s: float, gain_db: float = 0.0) -> None:
        if len(clip) == 0:
            return
        idx = max(0, int(round(start_s * SR)))
        end = min(len(bus), idx + len(clip))
        if end > idx:
            bus[idx:end] += clip[: end - idx] * (10.0 ** (gain_db / 20.0))

    def _loop(path: str, n_samples: int) -> np.ndarray:
        base = _dec_stereo(path, os.path.basename(path))
        if len(base) == 0:
            return np.zeros((n_samples, 2), dtype=np.float32)
        return np.tile(base, ((n_samples // len(base)) + 2, 1))[:n_samples].astype(np.float32)

    part_info = bp.get("part_info") or {}
    is_split_p1 = bool(part_info.get("is_split")) and int(part_info.get("part", 1)) < int(part_info.get("total_parts", 1))
    cta_png = render_cta_overlay_png(bp.get("cta_question", ""), os.path.join(build_dir, "cta_x540.png"), assets_dir, is_split_part1=is_split_p1)

    from producer_edit import plan_edit
    segments, edit, sfx, bgm = plan_edit(prod_dir, assets_dir, bp, forensic,
        build_hook_and_story_plan(bp, forensic), ffmpeg_bin)
    print(f"Hook {bp['hook_mode']} | Kodak 2383 Lifted | FFmpeg", flush=True)
    v_files: list[str] = []
    cuts_manifest: list[dict] = []
    t_cur = 0.0
    hook_end_sec = 0.0

    for seg in segments:
        dur = round(int(round(seg["dur"] * FPS)) / FPS, 4)
        seg["exact_dur"], seg["t_start"], seg["t_end"] = dur, round(t_cur, 4), round(t_cur + dur, 4)
        out_seg = os.path.join(build_dir, f"v_{seg['id']}.mp4")
        nframes = int(round(dur * FPS))

        if seg["src"] == "BRIDGE":
            bg_src = os.path.join(clips_dir, f"{seg['bridge_src']}_muse_raw.mp4")
            vf = (
                f"fps={FPS},scale=1120:1990:flags=lanczos,crop={W}:{H}:20:35,"
                "gblur=sigma=34,eq=brightness=-0.24:contrast=0.88:saturation=0.55,"
                "curves=m='0/0.118 0.5/0.165 1/0.245':r='0/0.118 1/0.24':g='0/0.114 1/0.235':b='0/0.148 1/0.27',"
                "noise=alls=4:allf=t+u,format=yuv420p"
            )
            subprocess.run(
                [ffmpeg_bin, "-y", "-v", "error", "-ss", "0.5", "-i", bg_src, "-t", f"{dur:.3f}", "-vf", vf,
                 "-frames:v", str(nframes), "-r", str(FPS), *enc_args, "-an", out_seg],
                check=True,
            )
        else:
            src_mp4 = os.path.join(clips_dir, f"{seg['src']}_muse_raw.mp4")
            zoom = float(seg.get("zoom", 1.0))
            sw, sh = int(round(W * zoom / 2) * 2), int(round(H * zoom / 2) * 2)
            cx, cy = (sw - W) // 2, (sh - H) // 2
            base_vf = f"fps={FPS},scale={sw}:{sh}:flags=lanczos,crop={W}:{H}:{cx}:{cy},{KODAK_2383_LIFTED_VF}"
            fades = []
            if seg.get("fi", 0.0) > 0:
                fades.append(f"fade=t=in:st=0:d={seg['fi']:.2f}:color=#1E1D26")
            if seg.get("fo", 0.0) > 0:
                fades.append(f"fade=t=out:st={max(0.0, dur - seg['fo']):.2f}:d={seg['fo']:.2f}:color=#1E1D26")

            if seg.get("is_cta"):
                pf = ("," + ",".join(fades)) if fades else ""
                fc = f"[0:v]{base_vf}[bg];[1:v]format=rgba[ov];[bg][ov]overlay=0:0:enable='gte(t,0.22)'{pf},format=yuv420p[vout]"
                subprocess.run(
                    [ffmpeg_bin, "-y", "-v", "error", "-ss", f"{seg['ss']:.3f}", "-i", src_mp4, "-loop", "1", "-t", f"{dur:.3f}", "-i", cta_png,
                     "-filter_complex", fc, "-map", "[vout]", "-frames:v", str(nframes), "-r", str(FPS), *enc_args, "-an", out_seg],
                    check=True,
                )
            else:
                vf_all = base_vf + (("," + ",".join(fades)) if fades else "") + ",format=yuv420p"
                subprocess.run(
                    [ffmpeg_bin, "-y", "-v", "error", "-ss", f"{seg['ss']:.3f}", "-i", src_mp4, "-t", f"{dur:.3f}", "-vf", vf_all,
                     "-frames:v", str(nframes), "-r", str(FPS), *enc_args, "-an", out_seg],
                    check=True,
                )

        if seg.get("is_hook_end"):
            hook_end_sec = seg["t_end"]
        v_files.append(out_seg)
        cuts_manifest.append({"start": round(seg["t_start"], 3), "end": round(seg["t_end"], 3), "label": seg["id"]})
        t_cur += dur

    concat_txt = os.path.join(build_dir, "v_concat.txt")
    with open(concat_txt, "w", encoding="utf-8") as f:
        for vp in v_files:
            f.write(f"file '{vp}'\n")
    video_only_mp4 = os.path.join(build_dir, "video_master_noaudio.mp4")
    subprocess.run([ffmpeg_bin, "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", concat_txt, "-c", "copy", video_only_mp4], check=True)

    total_dur = round(
        float(
            subprocess.check_output(
                [ffprobe_bin, "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=duration", "-of", "default=noprint_wrappers=1:nokey=1", video_only_mp4],
                text=True,
            ).strip()
        ),
        4,
    )
    total_samples = int(round(total_dur * SR))

    cuts_json = os.path.join(prod_dir, f"cuts_{bp['episode_id']}.json")
    with open(cuts_json, "w", encoding="utf-8") as f:
        json.dump(cuts_manifest, f, ensure_ascii=False, indent=2)

    # Mix âm thanh 4 bus: Thoại + Room Tone + SFX + BGM ducking
    dlg_bus = np.zeros((total_samples, 2), dtype=np.float32)
    sfx_bus = np.zeros((total_samples, 2), dtype=np.float32)
    bgm_bus = np.zeros((total_samples, 2), dtype=np.float32)

    for seg in segments:
        if seg["src"] == "BRIDGE":
            continue
        src_mp4 = os.path.join(clips_dir, f"{seg['src']}_muse_raw.mp4")
        src_total = float(forensic[seg["src"]]["raw_dur"])
        a_ss = max(0.0, seg["ss"] + seg["j"])
        lead = a_ss - seg["ss"]
        want_d = min(max(0.2, src_total - a_ss), seg["exact_dur"] - lead + seg["l"])
        clip_a = _fade(_rms_norm(_dec_stereo(src_mp4, seg["id"], a_ss, want_d), seg["speech"]), 0.045, 0.055)
        _mix_at(dlg_bus, clip_a, max(0.0, seg["t_start"] + lead))

    rng = np.random.default_rng(26121101)
    pink = rng.normal(0.0, 0.0030, size=(total_samples, 2)).astype(np.float32)
    kernel = np.ones(32, dtype=np.float32) / 32.0
    room_bus = np.column_stack([np.convolve(pink[:, 0], kernel, mode="same"), np.convolve(pink[:, 1], kernel, mode="same")]).astype(np.float32)

    times = {seg["id"]: seg["t_start"] for seg in segments}
    for i, cue in enumerate(edit["sfx_cues"]):
        start = times[cue["id"]] + cue.get("offset", 0)
        audio = _dec_stereo(sfx[cue["file"]], f"sfx_{i}", 0, cue.get("duration", 1.2))
        _mix_at(sfx_bus, _fade(audio, .025, .09), start, cue["db"])
        print(f"SFX {start:.2f}s {cue['file']} {cue['db']} dB", flush=True)
    music = edit["music"]
    for i, cue in enumerate(music):
        start = round(times[cue["id"]] * SR)
        end = round(times[music[i+1]["id"]] * SR) if i+1<len(music) else total_samples
        track = _loop(bgm[cue["file"]], end-start)
        _mix_at(bgm_bus, _fade(track, .25, .35), start/SR, cue["db"])
        print(f"BGM {start/SR:.2f}s {cue['file']} {cue['db']} dB", flush=True)

    # Silence Drop (~0.8s) trước shot cao trào đánh dấu `silence_drop`
    for seg in segments:
        if seg.get("silence_drop"):
            d0 = max(0, int(round((seg["t_start"] - 0.80) * SR)))
            d1 = max(d0, int(round(seg["t_start"] * SR)))
            bgm_bus[d0:d1] *= 0.0

    dlg_env = np.convolve(np.abs(dlg_bus).mean(axis=1), np.ones(int(0.08 * SR), dtype=np.float32) / int(0.08 * SR), mode="same")
    duck_g = np.where(dlg_env > 0.015, 0.56, 1.0).astype(np.float32)
    bgm_bus *= np.convolve(duck_g, np.ones(int(0.18 * SR), dtype=np.float32) / int(0.18 * SR), mode="same")[:, None]

    dlg_w, room_w, sfx_w, bgm_w = [os.path.join(build_dir, f"stem_{x}.wav") for x in ("dlg", "room", "sfx", "bgm")]
    sf.write(dlg_w, dlg_bus, SR)
    sf.write(room_w, room_bus, SR)
    sf.write(sfx_w, sfx_bus, SR)
    sf.write(bgm_w, bgm_bus, SR)

    premix_w = os.path.join(build_dir, "premix.wav")
    fc = (
        "[0:a]highpass=f=80,equalizer=f=190:t=q:w=1.2:g=1.2,equalizer=f=3200:t=q:w=1.4:g=1.5,"
        "acompressor=threshold=-19dB:ratio=2.3:attack=12:release=130[d];"
        "[1:a]highpass=f=60[r];"
        "[2:a]highpass=f=90,equalizer=f=6500:t=q:w=1.4:g=-3.2[s];"
        "[3:a]highpass=f=50[b];"
        "[d][r][s][b]amix=inputs=4:duration=first:dropout_transition=0.035:normalize=0[p]"
    )
    subprocess.run([ffmpeg_bin, "-y", "-v", "error", "-i", dlg_w, "-i", room_w, "-i", sfx_w, "-i", bgm_w, "-filter_complex", fc, "-map", "[p]", "-t", f"{total_dur:.4f}", "-ar", str(SR), "-ac", "2", premix_w], check=True)

    # 2-pass loudnorm đạt chuẩn -14.0 LUFS
    p1 = subprocess.run([ffmpeg_bin, "-nostats", "-i", premix_w, "-af", "loudnorm=I=-14.0:TP=-1.0:LRA=7:print_format=json", "-f", "null", "-"], capture_output=True, text=True, encoding="utf-8", errors="replace")
    ln = json.loads(p1.stderr[p1.stderr.rfind("{") : p1.stderr.rfind("}") + 1])
    af2 = (
        f"loudnorm=I=-14.0:TP=-1.0:LRA=7:measured_I={ln['input_i']}:measured_TP={ln['input_tp']}:"
        f"measured_LRA={ln['input_lra']}:measured_thresh={ln['input_thresh']}:offset={ln['target_offset']}:"
        "linear=true:print_format=summary"
    )
    m_raw = os.path.join(build_dir, "master_raw.wav")
    subprocess.run([ffmpeg_bin, "-y", "-v", "error", "-i", premix_w, "-af", af2, "-ar", str(SR), "-ac", "2", m_raw], check=True)
    m_pcm, _ = sf.read(m_raw, dtype="float32", always_2d=True)
    if len(m_pcm) < total_samples:
        m_pcm = np.vstack([m_pcm, np.zeros((total_samples - len(m_pcm), 2), dtype=np.float32) + 1e-5])
    else:
        m_pcm = m_pcm[:total_samples]
    master_w = os.path.join(build_dir, "master_14lufs.wav")
    sf.write(master_w, m_pcm, SR)

    safe_title = re.sub(r'[\\/:*?"<>|]+', "", str(bp.get("title") or bp["episode_id"])).strip()
    final_mp4 = os.path.join(prod_dir, f"{bp['episode_id']}_{safe_title}_final.mp4")
    subprocess.run(
        [ffmpeg_bin, "-y", "-v", "error", "-i", video_only_mp4, "-i", master_w, "-map", "0:v:0", "-map", "1:a:0",
         "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-ar", str(SR), "-ac", "2", "-t", f"{total_dur:.4f}", "-movflags", "+faststart", final_mp4],
        check=True,
    )

    # Gọi trạm kiểm duyệt độc lập video_qc_gate.py inspect
    r_qc = subprocess.run(
        [sys.executable, "-X", "utf8", qc_gate_py, "inspect", final_mp4, "--cuts-json", cuts_json, "--hook-end-sec", f"{hook_end_sec:.3f}", "--out-dir", qc_dir],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    print(f"=== QC INSPECT RC={r_qc.returncode} ===\n{r_qc.stdout}", flush=True)

    # Xuất bảng QC_TRANSITION_PAIRS.jpg và QC_ENDCARD_6FRAMES_STRIP.jpg
    trans_p = os.path.join(qc_dir, "QC_TRANSITION_PAIRS.jpg")
    pairs = []
    for i in range(len(segments) - 1):
        a, b = segments[i], segments[i + 1]
        ta = max(0.05, round(a["t_end"] - 0.12, 2))
        tb = round(b["t_start"] + 0.12, 2)
        fa = os.path.join(qc_dir, f"_tp_{i}_a.jpg")
        fb = os.path.join(qc_dir, f"_tp_{i}_b.jpg")
        subprocess.run([ffmpeg_bin, "-y", "-v", "error", "-ss", f"{ta:.2f}", "-i", final_mp4, "-frames:v", "1", fa], check=True)
        subprocess.run([ffmpeg_bin, "-y", "-v", "error", "-ss", f"{tb:.2f}", "-i", final_mp4, "-frames:v", "1", fb], check=True)
        pairs.append((i + 1, a["id"], b["id"], ta, tb, fa, fb))

    cols = 2
    rows = max(1, (len(pairs) + 1) // 2)
    pw, ph = 240, 426
    cell_w, cell_h = pw * 2 + 24, ph + 44
    sheet = Image.new("RGB", (cols * cell_w + 20, rows * cell_h + 44), (18, 18, 24))
    dr = ImageDraw.Draw(sheet)
    for idx, (num, ida, idb, ta, tb, fa, fb) in enumerate(pairs):
        c, r = idx % cols, idx // cols
        x0, y0 = 10 + c * cell_w, 44 + r * cell_h
        sheet.paste(Image.open(fa).convert("RGB").resize((pw, ph), Image.Resampling.LANCZOS), (x0 + 8, y0 + 32))
        sheet.paste(Image.open(fb).convert("RGB").resize((pw, ph), Image.Resampling.LANCZOS), (x0 + 16 + pw, y0 + 32))
        dr.text((x0 + 10, y0 + 8), f"#{num:02d} ({ta:.2f}s {ida}) -> ({tb:.2f}s {idb})", fill=(150, 235, 255))
        os.remove(fa)
        os.remove(fb)
    sheet.save(trans_p, quality=92)

    end_strip_p = os.path.join(qc_dir, "QC_ENDCARD_6FRAMES_STRIP.jpg")
    strip = Image.new("RGB", (6 * 240, 456), (18, 18, 24))
    dr_end = ImageDraw.Draw(strip)
    for idx, off in enumerate([min(total_dur - 0.1, x) for x in (7.80, 6.20, 4.10, 2.30, 1.00, 0.12)]):
        ts = max(0.1, round(total_dur - off, 2))
        fp = os.path.join(qc_dir, f"_end_{idx}.jpg")
        subprocess.run([ffmpeg_bin, "-y", "-v", "error", "-ss", f"{ts:.2f}", "-i", final_mp4, "-frames:v", "1", fp], check=True)
        strip.paste(Image.open(fp).convert("RGB").resize((232, 412), Image.Resampling.LANCZOS), (idx * 240 + 4, 34))
        dr_end.text((idx * 240 + 8, 8), f"t={ts:.2f}s (-{off:.2f}s)", fill=(255, 224, 96))
        os.remove(fp)
    strip.save(end_strip_p, quality=92)

    audit_m = re.search(r"Audit JSON\s*:\s*(.+\.qc_audit\.json)", r_qc.stdout)
    audit_local = os.path.join(qc_dir, "qc_audit.json")
    if not audit_m or not os.path.isfile(audit_m.group(1).strip()):
        raise RuntimeError("QC không tạo audit: " + r_qc.stderr[-500:])
    shutil.copyfile(audit_m.group(1).strip(), audit_local)
    summary = {
        "edit_plan": "edit_plan.json",
        "episode_id": bp["episode_id"],
        "hook_mode": bp["hook_mode"],
        "final_mp4": final_mp4,
        "dur_sec": total_dur,
        "qc_rc": r_qc.returncode,
        "audit_json": audit_m.group(1).strip() if audit_m else "",
        "transition_pairs": trans_p,
        "endcard_strip": end_strip_p,
    }
    with open(os.path.join(prod_dir, "production_summary.json"), "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)
    return summary


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Swarm V52 Episode Runner Template")
    ap.add_argument("--episode-dir", required=True, help="Thư mục tập phim (chứa 01_blueprint/episode_blueprint.json)")
    ap.add_argument("--cast-dir", default="", help="Thư mục ảnh ref nhân vật (*_face.jpg, *_body.jpg, *_2panel.jpg)")
    ap.add_argument("--assets-dir", default=DEFAULT_ASSETS_DIR, help="Thư mục 03_Tai_Nguyen_Mau/")
    ap.add_argument("--qc-gate", default=DEFAULT_QC_GATE, help="Đường dẫn video_qc_gate.py")
    ap.add_argument("--stage", default="all", choices=["1", "2", "3", "23", "all"], help="Chọn giai đoạn chạy theo đúng vai trò")
    ap.add_argument("--max-workers", type=int, default=5, help="Số luồng Muse song song (tối đa 5)")
    ns = ap.parse_args(argv)

    ep_dir = os.path.abspath(ns.episode_dir)
    bp = load_blueprint(ep_dir)

    if ns.stage in ("1", "all"):
        cast_dir = os.path.abspath(ns.cast_dir) if ns.cast_dir else os.path.join(ep_dir, "01_blueprint", "cast_refs")
        run_stage1_keyframes(ep_dir, bp, cast_dir, ns.assets_dir, max_workers=ns.max_workers)

    forensic = None
    if ns.stage in ("2", "23", "all"):
        forensic = run_stage2_shoot_and_whisper(ep_dir, bp, max_workers=ns.max_workers)

    if ns.stage in ("3", "23", "all"):
        if forensic is None:
            f_path = os.path.join(ep_dir, "03_production", "forensic_whisper.json")
            if not os.path.exists(f_path):
                raise FileNotFoundError(f"Thiếu {f_path}; hãy chạy --stage 2 trước.")
            with open(f_path, "r", encoding="utf-8") as f:
                forensic = json.load(f)
        render_summary = run_stage3_assemble_and_inspect(ep_dir, bp, forensic, ns.assets_dir, ns.qc_gate)
        print(json.dumps(render_summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
