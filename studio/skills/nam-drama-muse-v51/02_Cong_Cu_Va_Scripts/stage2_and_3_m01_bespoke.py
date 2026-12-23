# -*- coding: utf-8 -*-
"""
Step 3 — Shoot 9 Bespoke `muse-video` Clips (5 Parallel Streams) & Assemble Benchmark M01 Master + `QC_TRANSITION_PAIRS.jpg`:
  - Meaningful Climax Cold-Open Hook (`H01` Tuấn bursting through glass door `S05` + `H02` Bà Hạnh & Linh horrified reaction `S07` + `H03` #1E1D26 Lifted Bokeh Bridge -> enters `S01` with ZERO repetition at `S02`!).
  - Exact Whisper word-level alignment (no syllable cutoffs, 0% word repetitions, eof_tail >= 0.7s).
  - Safe-Zone Centered `X=540` CTA Card on `S09_CTA` (`x0=210..870`, `y0=1332..1508`).
  - 4-Layer Audio Mix (`-14.0 LUFS` Two-Pass, `0.85s` Silence Drop into `S06`, `SyncDelta=0.0s`, `0px` black bars).
  - Runs `video_qc_gate.py inspect` + generates BOTH `QC_ENDCARD_6FRAMES_STRIP.jpg` AND `QC_TRANSITION_PAIRS.jpg`.
"""
from concurrent.futures import ThreadPoolExecutor
import json
import os
import re
import subprocess
import sys
import textwrap
import time

sys.modules.setdefault("torch", None)
import numpy as np
import soundfile as sf
from PIL import Image, ImageDraw, ImageFont
from faster_whisper import WhisperModel

sys.path.insert(0, r"C:\AI\full studio\output\k4-muse-cinema-261210")
from stage2_shoot_10_muse_cinema_shots import muse_gen_video, probe_clip

OUT_DIR = r"C:\AI\full studio\output\k4-muse-m01-bespoke-261211"
KF_DIR = os.path.join(OUT_DIR, "keyframes")
CLIPS_DIR = os.path.join(OUT_DIR, "clips_raw")
BUILD_DIR = os.path.join(OUT_DIR, "build_v51")
QC_DIR = os.path.join(OUT_DIR, "qc_inspect")
FINALS_DIR = os.path.join(OUT_DIR, "finals")
for d in (CLIPS_DIR, BUILD_DIR, QC_DIR, FINALS_DIR):
    os.makedirs(d, exist_ok=True)

FFMPEG = r"C:\Users\lmtcv\AppData\Local\Microsoft\WinGet\Packages\Gyan.FFmpeg_Microsoft.Winget.Source_8wekyb3d8bbwe\ffmpeg-9.1-full_build\bin\ffmpeg.EXE"
FFPROBE = r"C:\Users\lmtcv\AppData\Local\Microsoft\WinGet\Packages\Gyan.FFmpeg_Microsoft.Winget.Source_8wekyb3d8bbwe\ffmpeg-9.1-full_build\bin\ffprobe.EXE"
QC_GATE = r"C:\AI\full studio\edit\canvas-tools\video_qc_gate.py"
BGM_DIR = r"C:\AI\full studio\output\k4-20-reels-261204\bgm"
SFX_DIR = r"C:\AI\full studio\STUDIO_CHUAN\00_EDIT_DUNG_CHUNG\02_SFX_Va_Am_Thanh_TLH\02_Hiệu Ứng Âm Thanh (SFX)"

W, H, FPS, SR = 1080, 1920, 30, 48000

KODAK_2383_LIFTED_VF = (
    "eq=contrast=1.05:saturation=0.97,"
    "vignette=PI/7.0,"
    "curves=m='0/0.115 0.22/0.215 0.50/0.505 0.80/0.82 1/0.97':"
    "r='0/0.112 0.5/0.510 1/0.97':"
    "g='0/0.115 0.5/0.500 1/0.96':"
    "b='0/0.135 0.5/0.492 1/0.94',"
    "noise=alls=3:allf=t+u"
)

SHOTS = [
    {
        "id": "S01",
        "dur": 5,
        "speech": False,
        "zoom": 1.00,
        "vprompt": (
            "Photorealistic 9:16 28mm Establishing Three-Shot in the warm Hanoi walnut dining room (STATIC camera, NO camera cut, ZERO strangers): "
            "on the right chair, the daughter-in-law in cream-white dress lifts a spoonful of steaming black herbal medicine to smell it, winces subtly with nausea, sets the spoon down quietly, and pushes the dark ceramic bowl slightly away while the mother-in-law in brown narrows her eyes across the table and the honey-blonde sister-in-law watches slyly. "
            "Soft ceramic-on-saucer and wood foley, NO speech, NO background music, NO text, NO watermark."
        ),
    },
    {
        "id": "S02",
        "dur": 8,
        "speech": True,
        "zoom": 1.02,
        "vprompt": (
            "Photorealistic 9:16 steep -22 degree low-angle OTS shot past Thảo's cream-white right foreground shoulder looking directly at the mother-in-law in brown dress with three shoulder roses (NO camera cut, eye contact locked strictly down-right onto Thảo's shoulder): "
            "she slams her right palm sharply onto the walnut table beside the dark herbal bowl and scolds fiercely in Northern Vietnamese with accurate lip-sync: "
            "\"Thuốc bổ mẹ sắc cả buổi sao cô đẩy ra? Cô coi thường công mẹ đấy à?\" "
            "Clean diegetic voice and wooden palm-slam foley, NO background music, NO text, NO watermark."
        ),
    },
    {
        "id": "S03",
        "dur": 7,
        "speech": True,
        "zoom": 1.02,
        "vprompt": (
            "Photorealistic 9:16 steep +28 degree high-angle reverse OTS close-up past Bà Hạnh's blurred brown rose-sleeve left foreground shoulder looking directly down-right at the gentle daughter-in-law in cream-white dress (NO camera cut, eye contact locked strictly up-left toward Bà Hạnh): "
            "her eyes glisten as she clutches a white tissue and pleads softly in Northern Vietnamese with natural lip-sync: "
            "\"Con không dám phụ lòng mẹ, nhưng uống vào con chóng mặt khó thở lắm ạ.\" "
            "Clean diegetic voice, NO background music, NO text, NO watermark."
        ),
    },
    {
        "id": "S04",
        "dur": 7,
        "speech": True,
        "zoom": 1.00,
        "vprompt": (
            "Photorealistic 9:16 75-degree bird's-eye overhead top-down shot looking down at the three seated women in their exact walnut chairs around the bare table (NO camera cut): "
            "on the front-left chair, the honey-blonde sister-in-law smirks across at the right and speaks snidely in Northern Vietnamese with accurate lip-sync: "
            "\"Thuốc quý mẹ mua cả triệu bạc, chị khéo kiếm cớ thật đấy.\" "
            "In the final 1.5 seconds, brisk footsteps and a hallway door opening sound off-screen toward the top doorway and all three women turn their heads sharply toward the door. Clean diegetic audio, NO background music, NO text, NO watermark."
        ),
    },
    {
        "id": "S05",
        "dur": 7,
        "speech": True,
        "zoom": 1.02,
        "vprompt": (
            "Photorealistic 9:16 50mm Deep-Focus walk-in shot from inside the dining room looking toward the glass hallway doorway (NO camera cut): "
            "past the turned blurred shoulders of Bà Hạnh on left and Thảo on right, the curly-haired husband in a crisp white dress shirt strides briskly through the open door toward the dining table gripping a white hospital lab test paper firmly in his right hand and speaks loudly with urgent alarm in Northern Vietnamese with accurate lip-sync: "
            "\"Mẹ đừng ép Thảo uống nữa! Gói thuốc đó kỵ thai đấy!\" "
            "Brisk footsteps and clean diegetic voice, NO background music, NO text, NO watermark."
        ),
    },
    {
        "id": "S06",
        "dur": 10,
        "speech": True,
        "zoom": 1.00,
        "vprompt": (
            "COMPLETELY STATIONARY LOCKED-OFF TRIPOD CAMERA (0% pan, 0% zoom, 0% camera drift, NO camera cut) 9:16 32mm 45-degree tabletop medium-wide shot keeping the dark ceramic herbal bowl, white hospital report, Bà Hạnh (left), Thảo (right), and Tuấn (standing right) 100% INSIDE THE FRAME: "
            "immediately from the very start (within 0.3s), tapping his index finger beside the red seal on the white report and looking straight across at Bà Hạnh, ONLY Tuấn opens his mouth clearly and speaks firmly in Northern Vietnamese with crisp visible lip-sync: "
            "\"Bác sĩ vừa gọi báo thuốc này kỵ thai kỳ, cấm tuyệt đối mẹ ạ!\" "
            "Bà Hạnh and Thảo keep their mouths COMPLETELY CLOSED in silent shock. Clean paper-on-wood foley and diegetic voice, NO background music, NO text, NO watermark."
        ),
    },
    {
        "id": "S07",
        "dur": 8,
        "speech": True,
        "zoom": 1.01,
        "vprompt": (
            "STATIONARY 9:16 85mm reaction two-shot framing LEFT = honey-blonde Linh and RIGHT = Bà Hạnh in brown dress looking down at the dark herbal bowl and single-stamp white lab paper in lower foreground (NO camera cut): "
            "Linh (left) keeps her mouth COMPLETELY CLOSED in pale silent guilt staring down at the report; "
            "ONLY Bà Hạnh (right) pulls both hands back in horrified realization, opens her mouth clearly and whispers shocked in Northern Vietnamese with natural lip-sync: "
            "\"Trời ơi... sao người bán lại bảo thuốc bổ lành tính...\" "
            "Clean diegetic whisper voice, NO background music, NO text, NO watermark."
        ),
    },
    {
        "id": "S08",
        "dur": 8,
        "speech": True,
        "zoom": 1.00,
        "vprompt": (
            "COMPLETELY STATIONARY LOCKED-OFF TRIPOD CAMERA (0% zoom, 0% push-in, NO camera cut) 9:16 28mm wide master shot keeping all four family members 100% inside the frame: "
            "on front-left Linh bows her head silently in shame; back-left Bà Hạnh pushes the dark herbal bowl back aside and gently slides the warm glass of water across the bare walnut table toward Thảo; right chair Thảo nods once calmly with closed lips as Tuấn stands behind her resting his hands on her shoulders. "
            "ONLY Bà Hạnh (center-left in brown dress) opens her mouth and speaks softly in Northern Vietnamese with natural lip-sync: "
            "\"Mẹ nghe người ta mách bừa, tí nữa thì hại con hại cháu rồi.\" "
            "STRICT SILENCE LOCK ON ALL OTHER 3 PEOPLE: Linh (left), Thảo (right), and Tuấn (standing behind Thảo) MUST keep their lips COMPLETELY CLOSED and STILL throughout the entire clip (0% mouth opening, 0% talking) — Thảo only gives one small gentle closed-lip nod. Clean diegetic audio and glass-on-wood foley, NO background music, NO text, NO watermark."
        ),
    },
    {
        "id": "S09_CTA",
        "dur": 8,
        "speech": True,
        "zoom": 1.01,
        "cta_question": "Biết thuốc hại người, bạn có cố uống cho vừa lòng mẹ chồng?",
        "vprompt": (
            "Intimate 50mm f/1.8 solo direct-to-camera medium close-up of Thảo in cream-white off-shoulder dress and black clover necklace inside the warm golden-lit dining room (STATIC camera, NO camera cut, ZERO background people): "
            "she looks directly into the camera lens with gentle warm sincerity and speaks clearly in Northern Vietnamese with accurate lip-sync: "
            "\"Biết thuốc hại người thì có nên cố uống chiều lòng mẹ chồng không ạ? Nhớ bấm theo dõi kênh ủng hộ Thảo nhé!\" "
            "Clean diegetic voice, NO background music, NO text, NO watermark."
        ),
    },
]


def render_cta_overlay_png(question_vi: str, out_png: str) -> str:
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    dr = ImageDraw.Draw(img)
    f_semi = r"C:\Users\lmtcv\AppData\Local\Microsoft\Windows\Fonts\BeVietnamPro-SemiBold.ttf"
    f_bold = r"C:\Users\lmtcv\AppData\Local\Microsoft\Windows\Fonts\BeVietnamPro-Bold.ttf"
    if not os.path.exists(f_bold):
        f_bold = f_semi
    font_q = ImageFont.truetype(f_semi, 23) if os.path.exists(f_semi) else ImageFont.load_default()
    font_btn = ImageFont.truetype(f_bold, 20) if os.path.exists(f_bold) else ImageFont.load_default()

    x0, x1 = 210, 870  # Exact center = 540
    y0, y1 = 1332, 1508
    dr.rounded_rectangle([x0 + 3, y0 + 5, x1 + 3, y1 + 5], radius=22, fill=(0, 0, 0, 95))
    dr.rounded_rectangle([x0, y0, x1, y1], radius=22, fill=(22, 21, 28, 232), outline=(232, 193, 112, 245), width=2)

    lines = textwrap.wrap(question_vi.strip(), width=42)[:2]
    ty = y0 + 20 if len(lines) == 2 else y0 + 34
    for ln in lines:
        bb = dr.textbbox((0, 0), ln, font=font_q)
        dr.text((540 - (bb[2] - bb[0]) // 2, ty), ln, font=font_q, fill=(255, 248, 236, 255))
        ty += 32

    pill_w, pill_h = 516, 44
    px0, px1 = 540 - pill_w // 2, 540 + pill_w // 2
    py0, py1 = y1 - 58, y1 - 14
    dr.rounded_rectangle([px0, py0, px1, py1], radius=22, fill=(224, 170, 68, 255))
    cta_txt = "Bình luận ý kiến  ·  + Bấm Theo Dõi Kênh"
    bb2 = dr.textbbox((0, 0), cta_txt, font=font_btn)
    dr.text((540 - (bb2[2] - bb2[0]) // 2, py0 + (pill_h - (bb2[3] - bb2[1])) // 2 - 3), cta_txt, font=font_btn, fill=(22, 21, 28, 255))
    img.save(out_png)
    return out_png


def decode_audio_stereo(path: str, tag: str, start_s: float = 0.0, dur_s: float | None = None) -> np.ndarray:
    tmp_wav = os.path.join(BUILD_DIR, f"_dec_{tag}.wav")
    cmd = [FFMPEG, "-y", "-v", "error"]
    if start_s > 0:
        cmd += ["-ss", f"{start_s:.3f}"]
    cmd += ["-i", path]
    if dur_s is not None:
        cmd += ["-t", f"{dur_s:.3f}"]
    cmd += ["-vn", "-ac", "2", "-ar", str(SR), "-c:a", "pcm_f32le", tmp_wav]
    subprocess.run(cmd, check=True)
    data, _ = sf.read(tmp_wav, dtype="float32", always_2d=True)
    if os.path.exists(tmp_wav):
        os.remove(tmp_wav)
    return data


def apply_fade_env(arr: np.ndarray, fi_s: float = 0.04, fo_s: float = 0.05) -> np.ndarray:
    out = arr.copy()
    n = len(out)
    fi, fo = min(n // 2, int(fi_s * SR)), min(n // 2, int(fo_s * SR))
    if fi > 1:
        out[:fi] *= np.linspace(0.0, 1.0, fi, dtype=np.float32)[:, None]
    if fo > 1:
        out[n - fo :] *= np.linspace(1.0, 0.0, fo, dtype=np.float32)[:, None]
    return out


def rms_norm(arr: np.ndarray, has_speech: bool, target_dbfs: float = -17.0) -> np.ndarray:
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


def mix_at(bus: np.ndarray, clip: np.ndarray, start_s: float, gain_db: float = 0.0):
    if len(clip) == 0:
        return
    idx = max(0, int(round(start_s * SR)))
    end = min(len(bus), idx + len(clip))
    if end > idx:
        bus[idx:end] += clip[: end - idx] * (10.0 ** (gain_db / 20.0))


def loop_audio(path: str, target_samples: int) -> np.ndarray:
    base = decode_audio_stereo(path, os.path.basename(path))
    if len(base) == 0:
        return np.zeros((target_samples, 2), dtype=np.float32)
    return np.tile(base, ((target_samples // len(base)) + 2, 1))[:target_samples].astype(np.float32)


def norm_tok(w: str) -> str:
    return re.sub(r"[^\wàáảãạăắằẳẵặâấầẩẫậèéẻẽẹêếềểễệìíỉĩịòóỏõọôốồổỗộơớờởỡợùúủũụưứừửữựỳýỷỹỵđ]", "", w.lower()).strip()


def has_internal_repeat(words: list[dict]) -> tuple[bool, float | None]:
    toks = [(norm_tok(w["w"]), w["s"], w["e"]) for w in words if len(norm_tok(w["w"])) >= 2]
    for n in (4, 3, 2, 1):
        for i in range(len(toks) - 2 * n + 1):
            if [t[0] for t in toks[i : i + n]] == [t[0] for t in toks[i + n : i + 2 * n]]:
                if toks[i + n][1] - toks[i + n - 1][2] <= 1.55:
                    return True, max(0.5, toks[i + n][1] - 0.06)
    return False, None


def render_v_seg(sid: str, src_mp4: str, ss: float, dur: float, zoom: float, fi: float = 0.0, fo: float = 0.0, ov_png: str | None = None) -> str:
    out_mp4 = os.path.join(BUILD_DIR, f"v_{sid}.mp4")
    sw, sh = int(round(W * zoom / 2) * 2), int(round(H * zoom / 2) * 2)
    cx, cy = (sw - W) // 2, (sh - H) // 2
    nframes = int(round(dur * FPS))
    base_vf = f"fps={FPS},scale={sw}:{sh}:flags=lanczos,crop={W}:{H}:{cx}:{cy},{KODAK_2383_LIFTED_VF}"
    fades = []
    if fi > 0:
        fades.append(f"fade=t=in:st=0:d={fi:.2f}:color=#1E1D26")
    if fo > 0:
        fades.append(f"fade=t=out:st={max(0.0, dur - fo):.2f}:d={fo:.2f}:color=#1E1D26")
    if ov_png and os.path.exists(ov_png):
        pf = ("," + ",".join(fades)) if fades else ""
        fc = f"[0:v]{base_vf}[bg];[1:v]format=rgba[ov];[bg][ov]overlay=0:0:enable='gte(t,0.22)'{pf},format=yuv420p[vout]"
        subprocess.run(
            [FFMPEG, "-y", "-v", "error", "-ss", f"{ss:.3f}", "-i", src_mp4, "-loop", "1", "-t", f"{dur:.3f}", "-i", ov_png,
             "-filter_complex", fc, "-map", "[vout]", "-frames:v", str(nframes), "-r", str(FPS),
             "-c:v", "h264_nvenc", "-preset", "p5", "-cq", "18", "-an", out_mp4],
            check=True,
        )
    else:
        vf_all = base_vf + (("," + ",".join(fades)) if fades else "") + ",format=yuv420p"
        subprocess.run(
            [FFMPEG, "-y", "-v", "error", "-ss", f"{ss:.3f}", "-i", src_mp4, "-t", f"{dur:.3f}", "-vf", vf_all,
             "-frames:v", str(nframes), "-r", str(FPS), "-c:v", "h264_nvenc", "-preset", "p5", "-cq", "18", "-an", out_mp4],
            check=True,
        )
    return out_mp4


def render_bridge(sid: str, bg_src: str, dur: float = 0.65) -> str:
    out_mp4 = os.path.join(BUILD_DIR, f"v_{sid}.mp4")
    nframes = int(round(dur * FPS))
    vf = (
        f"fps={FPS},scale=1120:1990:flags=lanczos,crop={W}:{H}:20:35,"
        "gblur=sigma=34,eq=brightness=-0.24:contrast=0.88:saturation=0.55,"
        "curves=m='0/0.118 0.5/0.165 1/0.245':r='0/0.118 1/0.24':g='0/0.114 1/0.235':b='0/0.148 1/0.27',"
        "noise=alls=4:allf=t+u,format=yuv420p"
    )
    subprocess.run(
        [FFMPEG, "-y", "-v", "error", "-ss", "1.0", "-i", bg_src, "-t", f"{dur:.3f}", "-vf", vf,
         "-frames:v", str(nframes), "-r", str(FPS), "-c:v", "h264_nvenc", "-preset", "p5", "-cq", "18", "-an", out_mp4],
        check=True,
    )
    return out_mp4


def build_transition_pairs_sheet(final_mp4: str, segs: list[dict], out_jpg: str):
    """Extract [Cut N End (-0.12s) | Cut N+1 Start (+0.12s)] for EVERY cut transition boundary!"""
    pairs = []
    for i in range(len(segs) - 1):
        a, b = segs[i], segs[i + 1]
        t_end_a = max(0.05, round(a["t_end"] - 0.12, 2))
        t_beg_b = round(b["t_start"] + 0.12, 2)
        fa = os.path.join(QC_DIR, f"_tp_{i}_a.jpg")
        fb = os.path.join(QC_DIR, f"_tp_{i}_b.jpg")
        subprocess.run([FFMPEG, "-y", "-v", "error", "-ss", f"{t_end_a:.2f}", "-i", final_mp4, "-frames:v", "1", fa], check=True)
        subprocess.run([FFMPEG, "-y", "-v", "error", "-ss", f"{t_beg_b:.2f}", "-i", final_mp4, "-frames:v", "1", fb], check=True)
        pairs.append((i + 1, a["id"], b["id"], t_end_a, t_beg_b, fa, fb))

    cols = 2
    rows = (len(pairs) + 1) // 2
    pw, ph = 240, 426
    cell_w, cell_h = pw * 2 + 24, ph + 44
    sheet = Image.new("RGB", (cols * cell_w + 20, rows * cell_h + 44), (18, 18, 24))
    dr = ImageDraw.Draw(sheet)
    fp_font = r"C:\Users\lmtcv\AppData\Local\Microsoft\Windows\Fonts\BeVietnamPro-SemiBold.ttf"
    f_hdr = ImageFont.truetype(fp_font, 18) if os.path.exists(fp_font) else ImageFont.load_default()
    f_lbl = ImageFont.truetype(fp_font, 14) if os.path.exists(fp_font) else ImageFont.load_default()
    dr.text((16, 10), "QC_TRANSITION_PAIRS — SOI TỪNG CẶP [KHUNG CUỐI CẢNH N | KHUNG ĐẦU CẢNH N+1] (EYELINE & NHÂN QUẢ)", fill=(255, 224, 110), font=f_hdr)

    for idx, (num, ida, idb, ta, tb, fa, fb) in enumerate(pairs):
        c, r = idx % cols, idx // cols
        x0, y0 = 10 + c * cell_w, 44 + r * cell_h
        dr.rectangle([x0 + 2, y0 + 2, x0 + cell_w - 6, y0 + cell_h - 6], outline=(80, 76, 92), width=1)
        ia = Image.open(fa).convert("RGB").resize((pw, ph), Image.Resampling.LANCZOS)
        ib = Image.open(fb).convert("RGB").resize((pw, ph), Image.Resampling.LANCZOS)
        sheet.paste(ia, (x0 + 8, y0 + 32))
        sheet.paste(ib, (x0 + 16 + pw, y0 + 32))
        dr.text((x0 + 10, y0 + 8), f"Cắt #{num:02d} ({ta:.2f}s {ida})  ==>  ({tb:.2f}s {idb})", fill=(150, 235, 255), font=f_lbl)
        os.remove(fa)
        os.remove(fb)
    sheet.save(out_jpg, quality=92)
    print("SAVED_TRANSITION_PAIRS ->", out_jpg, flush=True)


def main():
    # 1. Shoot 9 bespoke videos across 5 parallel Muse streams
    def _shoot(sh):
        sid = sh["id"]
        kf_p = os.path.join(KF_DIR, f"kf_{sid}.jpg")
        mp4_p = os.path.join(CLIPS_DIR, f"{sid}_muse_raw.mp4")
        for outer in range(1, 4):
            try:
                return sid, muse_gen_video(f"M01B_{sid}", sh["vprompt"], kf_p, sh["dur"], mp4_p, retries=5)
            except Exception as exc:
                print(f"[{sid} outer {outer}/3] {exc} -> wait 20s", flush=True)
                time.sleep(20)
        raise RuntimeError(f"Video {sid} failed")

    print("=== STAGE 2: SHOOTING 9 BESPOKE M01 VIDEOS (5 PARALLEL STREAMS) ===", flush=True)
    with ThreadPoolExecutor(max_workers=5) as pool:
        list(pool.map(_shoot, SHOTS))

    # 2. Whisper audit & retake guard
    wm = WhisperModel("small", device="cpu", compute_type="int8", cpu_threads=4)
    forensic = {}
    for sh in SHOTS:
        sid = sh["id"]
        mp4 = os.path.join(CLIPS_DIR, f"{sid}_muse_raw.mp4")
        raw_dur = float(probe_clip(mp4)["duration"])
        words = []
        if sh["speech"]:
            for rt in range(3):
                segs, _ = wm.transcribe(mp4, language="vi", word_timestamps=True, vad_filter=True, condition_on_previous_text=False, beam_size=3)
                words = [{"s": round(float(w.start), 3), "e": round(float(w.end), 3), "w": w.word.strip()} for s in segs for w in (s.words or []) if w.word.strip()]
                rep_found, cut_pt = has_internal_repeat(words)
                clipped_eof = bool(words) and ((raw_dur - words[-1]["e"]) < 0.40)
                if len(words) >= 4 and not rep_found and not clipped_eof:
                    break
                if rt < 2 and (len(words) < 4 or clipped_eof or (rep_found and cut_pt and cut_pt < 2.2)):
                    print(f"[RETAKE {sid} try {rt+1}] words={len(words)}, rep={rep_found}, clipped_eof={clipped_eof}", flush=True)
                    os.remove(mp4)
                    muse_gen_video(f"M01B_{sid}_rt{rt+1}", sh["vprompt"], os.path.join(KF_DIR, f"kf_{sid}.jpg"), sh["dur"], mp4, retries=5)
                    raw_dur = float(probe_clip(mp4)["duration"])
                elif rep_found and cut_pt:
                    words = [w for w in words if w["e"] <= cut_pt]
                    raw_dur = min(raw_dur, cut_pt)
                    break
        forensic[sid] = {
            "raw_dur": raw_dur,
            "words": words,
            "transcript": " ".join(w["w"] for w in words),
            "w0": words[0]["s"] if words else None,
            "we": words[-1]["e"] if words else None,
        }
        print(f"[Whisper {sid}] ({raw_dur:.2f}s) [{forensic[sid]['w0']}..{forensic[sid]['we']}] -> {forensic[sid]['transcript']}", flush=True)

    with open(os.path.join(OUT_DIR, "forensic_whisper.json"), "w", encoding="utf-8") as f:
        json.dump(forensic, f, ensure_ascii=False, indent=2)

    def calc_win(sid: str, min_d: float, pad_pre: float = 0.35, pad_post: float = 0.72, force_ss0: bool = False) -> tuple[float, float]:
        inf = forensic[sid]
        rd = inf["raw_dur"]
        if inf["w0"] is None:
            return 0.2, min(rd - 0.2, min_d)
        ss = 0.0 if (force_ss0 or inf["w0"] < pad_pre + 0.1) else round(max(0.0, inf["w0"] - pad_pre), 3)
        end_t = min(rd, max(ss + min_d, inf["we"] + pad_post))
        return ss, round(end_t - ss, 3)

    # Meaningful Climax Hook pulled from S05 (Tuấn bursting in shouting warning) + S07 (Bà Hạnh & Linh shocked reaction)!
    # Note: ZERO repetition with S01/S02 opening story!
    h1_ss, h1_d = calc_win("S05", 3.2, force_ss0=True, pad_post=0.40)
    # Grab tight shock reaction window from S07 (right around Mom's horrified gasp/whisper)
    h2_ss = max(0.2, round((forensic["S07"]["w0"] or 1.2) - 0.55, 3))
    h2_d = min(2.1, round(forensic["S07"]["raw_dur"] - h2_ss, 3))

    s02_ss, s02_d = calc_win("S02", 5.2)
    s03_ss, s03_d = calc_win("S03", 4.6)
    s04_ss, s04_d = calc_win("S04", 4.1, force_ss0=True, pad_post=0.65)
    s05_ss, s05_d = calc_win("S05", 4.8, force_ss0=True)
    s06_ss, s06_d = calc_win("S06", 5.2, pad_pre=0.55)  # Silence Drop into S06 truth reveal
    s07_ss, s07_d = calc_win("S07", 4.5, pad_pre=0.35, pad_post=0.70)
    s08_ss, s08_d = calc_win("S08", 5.8, force_ss0=True, pad_post=1.8)
    s09_ss, s09_d = calc_win("S09_CTA", 5.8, pad_pre=0.45, pad_post=0.85)

    cta_png = render_cta_overlay_png(SHOTS[8]["cta_question"], os.path.join(BUILD_DIR, "cta_x540.png"))

    SEGMENTS = [
        # MEANINGFUL CLIMAX HOOK (0% disembodied paper hands, 0% repeating at S02!)
        {"id": "H01_climax_tuan_burst", "src": "S05", "ss": h1_ss, "dur": min(3.6, h1_d), "speech": True, "j": 0.0, "l": 0.08, "fi": 0.14, "zoom": 1.02},
        {"id": "H02_climax_shock_react", "src": "S07", "ss": h2_ss, "dur": min(2.0, h2_d), "speech": True, "j": 0.0, "l": 0.05, "zoom": 1.02},
        {"id": "H03_lifted_dark_bridge", "src": "BRIDGE", "ss": 0.0, "dur": 0.65, "speech": False, "j": 0.0, "l": 0.0, "zoom": 1.00},
        # CAUSAL 9-SHOT BESPOKE STORY
        {"id": "S01_establish_push_bowl", "src": "S01", "ss": 0.15, "dur": 4.20, "speech": False, "j": 0.0, "l": 0.0, "fi": 0.18, "zoom": 1.00},
        {"id": "S02_low_ots_hanh_scold", "src": "S02", "ss": s02_ss, "dur": s02_d, "speech": True, "j": -0.15, "l": 0.15, "zoom": 1.02},
        {"id": "S03_high_ots_thao_plea", "src": "S03", "ss": s03_ss, "dur": s03_d, "speech": True, "j": -0.15, "l": 0.15, "zoom": 1.02},
        {"id": "S04_overhead_linh_door", "src": "S04", "ss": s04_ss, "dur": s04_d, "speech": True, "j": -0.12, "l": 0.12, "zoom": 1.00},
        {"id": "S05_doorway_tuan_enter", "src": "S05", "ss": s05_ss, "dur": s05_d, "speech": True, "j": 0.0, "l": 0.15, "zoom": 1.02},
        {"id": "S06_table45_place_paper", "src": "S06", "ss": s06_ss, "dur": s06_d, "speech": True, "j": 0.0, "l": 0.18, "zoom": 1.01},
        {"id": "S07_react_hanh_linh", "src": "S07", "ss": s07_ss, "dur": s07_d, "speech": True, "j": 0.0, "l": 0.12, "zoom": 1.02},
        {"id": "S08_static_wide_water", "src": "S08", "ss": s08_ss, "dur": s08_d, "speech": True, "j": 0.0, "l": 0.10, "zoom": 1.00},
        {"id": "S09_direct_cta_x540", "src": "S09_CTA", "ss": s09_ss, "dur": s09_d, "speech": True, "j": 0.0, "l": 0.0, "fo": 0.35, "zoom": 1.01, "ov": cta_png},
    ]

    v_files, cuts_manifest = [], []
    t_cur = 0.0
    hook_end_sec = 0.0
    for seg in SEGMENTS:
        dur = round(int(round(seg["dur"] * FPS)) / FPS, 4)
        seg["exact_dur"], seg["t_start"], seg["t_end"] = dur, round(t_cur, 4), round(t_cur + dur, 4)
        if seg["src"] == "BRIDGE":
            vp = render_bridge(seg["id"], os.path.join(CLIPS_DIR, "S05_muse_raw.mp4"), dur)
            hook_end_sec = seg["t_end"]
        else:
            vp = render_v_seg(seg["id"], os.path.join(CLIPS_DIR, f"{seg['src']}_muse_raw.mp4"), seg["ss"], dur, seg["zoom"], seg.get("fi", 0.0), seg.get("fo", 0.0), seg.get("ov"))
        v_files.append(vp)
        cuts_manifest.append({"start": round(seg["t_start"], 3), "end": round(seg["t_end"], 3), "label": seg["id"]})
        t_cur += dur

    concat_txt = os.path.join(BUILD_DIR, "v_concat.txt")
    with open(concat_txt, "w", encoding="utf-8") as f:
        for vp in v_files:
            f.write(f"file '{vp}'\n")
    video_only_mp4 = os.path.join(BUILD_DIR, "video_master_noaudio.mp4")
    subprocess.run([FFMPEG, "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", concat_txt, "-c", "copy", video_only_mp4], check=True)

    total_dur = round(float(subprocess.check_output([FFPROBE, "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=duration", "-of", "default=noprint_wrappers=1:nokey=1", video_only_mp4], text=True).strip()), 4)
    total_samples = int(round(total_dur * SR))

    cuts_json = os.path.join(OUT_DIR, "cuts_m01_bespoke.json")
    with open(cuts_json, "w", encoding="utf-8") as f:
        json.dump(cuts_manifest, f, ensure_ascii=False, indent=2)

    dlg_bus = np.zeros((total_samples, 2), dtype=np.float32)
    sfx_bus = np.zeros((total_samples, 2), dtype=np.float32)
    bgm_bus = np.zeros((total_samples, 2), dtype=np.float32)

    for seg in SEGMENTS:
        if seg["src"] == "BRIDGE":
            continue
        src_mp4 = os.path.join(CLIPS_DIR, f"{seg['src']}_muse_raw.mp4")
        src_total = forensic[seg["src"]]["raw_dur"]
        a_ss = max(0.0, seg["ss"] + seg["j"])
        lead = a_ss - seg["ss"]
        want_d = min(max(0.2, src_total - a_ss), seg["exact_dur"] - lead + seg["l"])
        clip_a = apply_fade_env(rms_norm(decode_audio_stereo(src_mp4, seg["id"], a_ss, want_d), seg["speech"]), 0.045, 0.055)
        mix_at(dlg_bus, clip_a, max(0.0, seg["t_start"] + lead))

    rng = np.random.default_rng(26121101)
    pink = rng.normal(0.0, 0.0030, size=(total_samples, 2)).astype(np.float32)
    k = np.ones(32, dtype=np.float32) / 32.0
    room_bus = np.column_stack([np.convolve(pink[:, 0], k, mode="same"), np.convolve(pink[:, 1], k, mode="same")]).astype(np.float32)

    by_id = {s["id"]: s for s in SEGMENTS}
    sfx_riser = os.path.join(SFX_DIR, "Riser - Day Cao Trao Dien Anh (riser_cinematic).mp3")
    sfx_boom = os.path.join(SFX_DIR, "Impact - Sub Boom Dien Anh (sub_impact_cinema).mp3")
    sfx_paper = os.path.join(SFX_DIR, "Foley - Truot Giay Tai Lieu (paper_slide).mp3")
    sfx_clock = os.path.join(SFX_DIR, "Clock - Kim Dong Ho Tich Tac (clock_tick_tock).mp3")

    if os.path.exists(sfx_riser):
        mix_at(sfx_bus, apply_fade_env(decode_audio_stereo(sfx_riser, "riser", 0.0, 1.8), 0.15, 0.08), max(0.0, by_id["H03_lifted_dark_bridge"]["t_start"] - 1.55), -16.5)
    if os.path.exists(sfx_boom):
        mix_at(sfx_bus, apply_fade_env(decode_audio_stereo(sfx_boom, "boom", 0.0, 1.4), 0.02, 0.25), by_id["H03_lifted_dark_bridge"]["t_start"], -15.5)
    if os.path.exists(sfx_paper):
        cp = apply_fade_env(decode_audio_stereo(sfx_paper, "paper", 0.0, 1.2), 0.04, 0.15)
        mix_at(sfx_bus, cp, by_id["S06_table45_place_paper"]["t_start"] + 0.15, -16.5)
    if os.path.exists(sfx_clock):
        mix_at(sfx_bus, apply_fade_env(decode_audio_stereo(sfx_clock, "clk", 0.0, 0.90), 0.04, 0.08), by_id["S06_table45_place_paper"]["t_start"] + 0.02, -15.0)

    bgm_hook = os.path.join(BGM_DIR, "dram_thrill.mp3")
    bgm_tens = os.path.join(BGM_DIR, "dram_quiet_tension.mp3")
    bgm_warm = os.path.join(BGM_DIR, "piano_warm_family.mp3")

    h_end_s = int(round(by_id["H03_lifted_dark_bridge"]["t_start"] * SR))
    if os.path.exists(bgm_hook) and h_end_s > 0:
        bgm_bus[:h_end_s] += apply_fade_env(loop_audio(bgm_hook, h_end_s), 0.15, 0.12) * (10.0 ** (-17.5 / 20.0))

    t_s01 = int(round(by_id["S01_establish_push_bowl"]["t_start"] * SR))
    t_s06_drop = int(round((by_id["S06_table45_place_paper"]["t_start"] - 0.08) * SR))
    if os.path.exists(bgm_tens) and t_s06_drop > t_s01:
        bgm_bus[t_s01:t_s06_drop] += apply_fade_env(loop_audio(bgm_tens, t_s06_drop - t_s01), 0.60, 0.08) * (10.0 ** (-19.0 / 20.0))

    t_s08 = int(round((by_id["S08_static_wide_water"]["t_start"] + 0.25) * SR))
    if os.path.exists(bgm_warm) and total_samples > t_s08:
        bgm_bus[t_s08:total_samples] += apply_fade_env(loop_audio(bgm_warm, total_samples - t_s08), 0.85, 1.00) * (10.0 ** (-18.2 / 20.0))

    dlg_env = np.convolve(np.abs(dlg_bus).mean(axis=1), np.ones(int(0.08 * SR), dtype=np.float32) / int(0.08 * SR), mode="same")
    duck_g = np.where(dlg_env > 0.015, 0.56, 1.0).astype(np.float32)
    bgm_bus *= np.convolve(duck_g, np.ones(int(0.18 * SR), dtype=np.float32) / int(0.18 * SR), mode="same")[:, None]

    dlg_w, room_w, sfx_w, bgm_w = [os.path.join(BUILD_DIR, f"stem_{x}.wav") for x in ("dlg", "room", "sfx", "bgm")]
    sf.write(dlg_w, dlg_bus, SR); sf.write(room_w, room_bus, SR); sf.write(sfx_w, sfx_bus, SR); sf.write(bgm_w, bgm_bus, SR)

    premix_w = os.path.join(BUILD_DIR, "premix.wav")
    fc = "[0:a]highpass=f=80,equalizer=f=190:t=q:w=1.2:g=1.2,equalizer=f=3200:t=q:w=1.4:g=1.5,acompressor=threshold=-19dB:ratio=2.3:attack=12:release=130[d];[1:a]highpass=f=60[r];[2:a]highpass=f=90,equalizer=f=6500:t=q:w=1.4:g=-3.2[s];[3:a]highpass=f=50[b];[d][r][s][b]amix=inputs=4:duration=first:dropout_transition=0.035:normalize=0[p]"
    subprocess.run([FFMPEG, "-y", "-v", "error", "-i", dlg_w, "-i", room_w, "-i", sfx_w, "-i", bgm_w, "-filter_complex", fc, "-map", "[p]", "-t", f"{total_dur:.4f}", "-ar", str(SR), "-ac", "2", premix_w], check=True)

    p1 = subprocess.run([FFMPEG, "-nostats", "-i", premix_w, "-af", "loudnorm=I=-14.0:TP=-1.0:LRA=7:print_format=json", "-f", "null", "-"], capture_output=True, text=True, encoding="utf-8", errors="replace")
    ln = json.loads(p1.stderr[p1.stderr.rfind("{") : p1.stderr.rfind("}") + 1])
    af2 = f"loudnorm=I=-14.0:TP=-1.0:LRA=7:measured_I={ln['input_i']}:measured_TP={ln['input_tp']}:measured_LRA={ln['input_lra']}:measured_thresh={ln['input_thresh']}:offset={ln['target_offset']}:linear=true:print_format=summary"
    m_raw = os.path.join(BUILD_DIR, "master_raw.wav")
    subprocess.run([FFMPEG, "-y", "-v", "error", "-i", premix_w, "-af", af2, "-ar", str(SR), "-ac", "2", m_raw], check=True)
    m_pcm, _ = sf.read(m_raw, dtype="float32", always_2d=True)
    if len(m_pcm) < total_samples:
        m_pcm = np.vstack([m_pcm, np.zeros((total_samples - len(m_pcm), 2), dtype=np.float32) + 1e-5])
    else:
        m_pcm = m_pcm[:total_samples]
    master_w = os.path.join(BUILD_DIR, "master_14lufs.wav")
    sf.write(master_w, m_pcm, SR)

    final_name = "261210 K4 Chén Thuốc Bắc Đắng Bị Đổ Đi Và Tờ Giấy Xét Nghiệm Dị Ứng Trong Túi Áo final.mp4"
    final_mp4 = os.path.join(FINALS_DIR, final_name)
    subprocess.run(
        [FFMPEG, "-y", "-v", "error", "-i", video_only_mp4, "-i", master_w, "-map", "0:v:0", "-map", "1:a:0",
         "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-ar", str(SR), "-ac", "2", "-t", f"{total_dur:.4f}", "-movflags", "+faststart", final_mp4],
        check=True,
    )

    r_qc = subprocess.run(
        [sys.executable, "-X", "utf8", QC_GATE, "inspect", final_mp4, "--cuts-json", cuts_json, "--hook-end-sec", f"{hook_end_sec:.3f}", "--out-dir", QC_DIR],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    print(f"=== QC INSPECT RC={r_qc.returncode} ===\n{r_qc.stdout}", flush=True)

    # Endcard 6-frame strip
    offsets = [7.80, 6.20, 4.10, 2.30, 1.00, 0.12]
    strip = Image.new("RGB", (6 * 240, 456), (18, 18, 24))
    dr = ImageDraw.Draw(strip)
    for idx, off in enumerate(offsets):
        ts = max(0.1, round(total_dur - off, 2))
        fp = os.path.join(QC_DIR, f"_end_{idx}.jpg")
        subprocess.run([FFMPEG, "-y", "-v", "error", "-ss", f"{ts:.2f}", "-i", final_mp4, "-frames:v", "1", fp], check=True)
        strip.paste(Image.open(fp).convert("RGB").resize((232, 412), Image.Resampling.LANCZOS), (idx * 240 + 4, 34))
        dr.text((idx * 240 + 8, 8), f"t={ts:.2f}s (-{off:.2f}s)", fill=(255, 224, 96))
        os.remove(fp)
    end_strip_p = os.path.join(QC_DIR, "QC_ENDCARD_6FRAMES_STRIP.jpg")
    strip.save(end_strip_p, quality=92)

    # Transition pairs strip!
    trans_p = os.path.join(QC_DIR, "QC_TRANSITION_PAIRS.jpg")
    build_transition_pairs_sheet(final_mp4, SEGMENTS, trans_p)

    audit_m = re.search(r"Audit JSON\s*:\s*(.+\.qc_audit\.json)", r_qc.stdout)
    res_obj = {
        "final_mp4": final_mp4,
        "dur_sec": total_dur,
        "qc_rc": r_qc.returncode,
        "audit_json": audit_m.group(1).strip() if audit_m else "",
        "full_sheet": os.path.join(QC_DIR, "QC_FINAL_ALL_CUTS_FULL.jpg"),
        "zoom_sheet": os.path.join(QC_DIR, "QC_FINAL_ALL_CUTS_ZOOM.jpg"),
        "trans_pairs": trans_p,
        "end_strip": end_strip_p,
    }
    with open(os.path.join(OUT_DIR, "m01_bespoke_summary.json"), "w", encoding="utf-8") as f:
        json.dump(res_obj, f, ensure_ascii=False, indent=2)
    print("M01_BESPOKE_MASTER_DONE", flush=True)


if __name__ == "__main__":
    main()
