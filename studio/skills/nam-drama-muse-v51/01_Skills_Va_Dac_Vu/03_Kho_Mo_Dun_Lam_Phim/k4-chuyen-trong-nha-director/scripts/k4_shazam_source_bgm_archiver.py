#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
k4_shazam_source_bgm_archiver.py
================================
Công cụ chuẩn K4 Chuyện Trong Nhà (Bước 1 & Bước 5 bắt buộc cho mọi phim remake/lấy cảm hứng từ video mẫu):
1. Nhận đường dẫn video mẫu cục bộ (.mp4/.mkv/.mov/.wav) hoặc link YouTube/TikTok/Facebook (tự tải audio qua yt-dlp).
2. Tách nhạc nền sạch lời thoại (Demucs `htdemucs --two-stems=vocals` -> `no_vocals.wav` chuẩn 48kHz PCM16 stereo;
   có fallback lọc center-vocal stereo M/S + bandpass nếu cần chế độ nhanh `--fast-stem`).
3. Dò các cửa sổ âm nhạc có năng lượng nhạc nền rõ nhất và nhận diện bài hát bằng `shazamio`
   (song song Semaphore(3), timeout 11s/cửa sổ), khử trùng theo `shazam_key` và lưu đoạn nhạc nền đỉnh cao
   vào kho chuẩn Studio:
   - `D:/AI/full studio/BO_KIEN_THUC_TVC_AI_PORTABLE/03_TAI_NGUYEN_DUNG_CHUNG/bgm_k4_chuyen_trong_nha_shazam/`
   - Bản gương: `D:/AI/full studio/STUDIO_CHUAN/01_PHIM/00_Nhac_Nen_K4_Shazam/`
4. Sinh tự động bảng phối nhạc đa hồi (`hybrid_bgm_plan.json`) KẾT HỢP nhạc nền lấy từ chính video mẫu (Shazam/Demucs)
   với kho nhạc kịch tính/cảm động & bridging stingers có sẵn của Studio để phim có cao trào cuốn hút, không bị "bình bình".
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import wave
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

STUDIO_ROOT = Path(r"D:\AI\full studio")
DEFAULT_VAULT_DIR = (
    STUDIO_ROOT
    / "BO_KIEN_THUC_TVC_AI_PORTABLE"
    / "03_TAI_NGUYEN_DUNG_CHUNG"
    / "bgm_k4_chuyen_trong_nha_shazam"
)
MIRROR_VAULT_DIR = (
    STUDIO_ROOT / "STUDIO_CHUAN" / "01_PHIM" / "00_Nhac_Nen_K4_Shazam"
)
TLH_BGM_DIR = Path(r"Z:\Other computers\My Computer\Document HT Media\TLH\Edit")


def slugify(text: str) -> str:
    cleaned = re.sub(r"[^\w\s\-À-ỹ]", "", text, flags=re.UNICODE)
    cleaned = re.sub(r"[\s\-]+", "_", cleaned.strip())
    return cleaned[:72] or "k4_ref"


def run_cmd(cmd: List[str], timeout: int = 600) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


def ensure_local_audio_48k(source: str, work_dir: Path, slug: str) -> Path:
    """Download URL via yt-dlp if needed, then convert to 48kHz stereo WAV."""
    raw_media: Path
    if re.match(r"^https?://", source.strip(), flags=re.IGNORECASE):
        out_tmpl = str(work_dir / f"{slug}_dl.%(ext)s")
        cmd = [
            sys.executable,
            "-m",
            "yt_dlp",
            "--no-playlist",
            "-f",
            "bestaudio/best",
            "-o",
            out_tmpl,
            source.strip(),
        ]
        res = run_cmd(cmd, timeout=300)
        if res.returncode != 0:
            raise RuntimeError(f"yt-dlp tải thất bại: {res.stderr[-400:]}")
        candidates = list(work_dir.glob(f"{slug}_dl.*"))
        if not candidates:
            raise FileNotFoundError("Không tìm thấy file sau khi tải bằng yt-dlp.")
        raw_media = candidates[0]
    else:
        raw_media = Path(source)
        if not raw_media.exists():
            raise FileNotFoundError(f"Không tìm thấy video/audio nguồn: {raw_media}")

    wav_48k = work_dir / f"{slug}_full_48k.wav"
    cmd_ff = [
        "ffmpeg",
        "-y",
        "-i",
        str(raw_media),
        "-vn",
        "-ac",
        "2",
        "-ar",
        "48000",
        "-c:a",
        "pcm_s16le",
        str(wav_48k),
    ]
    res_ff = run_cmd(cmd_ff, timeout=180)
    if res_ff.returncode != 0 or not wav_48k.exists():
        raise RuntimeError(f"ffmpeg trích WAV thất bại: {res_ff.stderr[-400:]}")
    return wav_48k


def separate_bgm_stem(
    wav_48k: Path, work_dir: Path, slug: str, fast_stem: bool = False
) -> Tuple[Path, str]:
    """Separate clean BGM (`no_vocals`) using Demucs htdemucs (with stereo M/S fallback)."""
    out_stem = work_dir / f"remake_bgm_{slug}_novocals_48k.wav"
    if not fast_stem:
        demucs_out = work_dir / "demucs_out"
        cmd_demucs = [
            sys.executable,
            "-m",
            "demucs.separate",
            "-n",
            "htdemucs",
            "--two-stems",
            "vocals",
            "-o",
            str(demucs_out),
            str(wav_48k),
        ]
        try:
            res = run_cmd(cmd_demucs, timeout=900)
            cand = demucs_out / "htdemucs" / wav_48k.stem / "no_vocals.wav"
            if res.returncode == 0 and cand.exists():
                run_cmd(
                    [
                        "ffmpeg",
                        "-y",
                        "-i",
                        str(cand),
                        "-ac",
                        "2",
                        "-ar",
                        "48000",
                        "-af",
                        "highpass=f=45,lowpass=f=15500,loudnorm=I=-18:TP=-1.5:LRA=9",
                        "-c:a",
                        "pcm_s16le",
                        str(out_stem),
                    ],
                    timeout=180,
                )
                if out_stem.exists():
                    return out_stem, "demucs_htdemucs_no_vocals"
        except Exception:
            pass

    # Fallback: center-vocal suppression + smoothing
    run_cmd(
        [
            "ffmpeg",
            "-y",
            "-i",
            str(wav_48k),
            "-ac",
            "2",
            "-ar",
            "48000",
            "-af",
            "stereotools=mlev=0.18:slev=1.15,highpass=f=55,lowpass=f=13500,loudnorm=I=-18:TP=-1.5:LRA=9",
            "-c:a",
            "pcm_s16le",
            str(out_stem),
        ],
        timeout=180,
    )
    if not out_stem.exists():
        raise RuntimeError("Không thể tạo file nhạc nền tách lời.")
    return out_stem, "ffmpeg_ms_vocal_suppression"


def pick_active_bgm_windows(
    wav_path: Path, window_sec: float = 14.0, max_windows: int = 8
) -> Tuple[float, List[float]]:
    """Find top non-overlapping high-energy musical windows in a 48kHz WAV file."""
    with wave.open(str(wav_path), "rb") as wf:
        sr = wf.getframerate()
        nch = wf.getnchannels()
        nframes = wf.getnframes()
        raw = wf.readframes(nframes)

    dur = nframes / float(sr)
    if dur <= window_sec + 1.0:
        return dur, [0.0]

    samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    if nch > 1:
        samples = samples.reshape(-1, nch).mean(axis=1)

    step_sec = 2.0
    hop = int(step_sec * sr)
    win = int(window_sec * sr)
    candidates: List[Tuple[float, float]] = []
    for start in range(0, max(1, len(samples) - win), hop):
        chunk = samples[start : start + win]
        rms = float(np.sqrt(np.mean(chunk * chunk) + 1e-12))
        if rms >= 0.006:
            candidates.append((rms, round(start / float(sr), 2)))

    if not candidates:
        # Evenly spaced fallback
        pts = np.linspace(0.0, max(0.0, dur - window_sec), min(max_windows, 4))
        return dur, [round(float(p), 2) for p in pts]

    candidates.sort(key=lambda x: x[0], reverse=True)
    chosen: List[float] = []
    min_gap = window_sec * 0.65
    for _, start_sec in candidates:
        if all(abs(start_sec - prev) >= min_gap for prev in chosen):
            chosen.append(start_sec)
        if len(chosen) >= max_windows:
            break
    chosen.sort()
    return dur, chosen


async def shazam_scan_windows(
    wav_list: List[Tuple[str, Path]],
    windows: List[float],
    window_sec: float = 14.0,
    work_dir: Optional[Path] = None,
) -> List[Dict[str, Any]]:
    """Run shazamio across active windows on separated BGM stem & original audio."""
    try:
        from shazamio import Shazam
    except ImportError:
        return []

    shazam = Shazam()
    sem = asyncio.Semaphore(3)
    tmp_dir = work_dir or Path(tempfile.mkdtemp(prefix="k4_shz_"))
    tasks = []

    async def recognize_one(tag: str, src_wav: Path, start_s: float) -> Optional[Dict[str, Any]]:
        clip_path = tmp_dir / f"win_{tag}_{int(start_s * 10)}.wav"
        run_cmd(
            [
                "ffmpeg",
                "-y",
                "-ss",
                f"{start_s:.2f}",
                "-t",
                f"{window_sec:.2f}",
                "-i",
                str(src_wav),
                "-ac",
                "1",
                "-ar",
                "44100",
                str(clip_path),
            ],
            timeout=30,
        )
        if not clip_path.exists():
            return None
        async with sem:
            try:
                out = await asyncio.wait_for(
                    shazam.recognize(str(clip_path)), timeout=11.0
                )
            except Exception:
                return None
        track = (out or {}).get("track")
        if not track:
            return None
        return {
            "probe_source": tag,
            "at_sec": round(start_s, 2),
            "seg_len": round(window_sec, 2),
            "title": track.get("title", "Unknown"),
            "artist": track.get("subtitle", "Unknown"),
            "shazam_key": str(track.get("key", "")),
            "url": track.get("url", ""),
        }

    for tag, src_wav in wav_list:
        for st in windows:
            tasks.append(recognize_one(tag, src_wav, st))

    results = await asyncio.gather(*tasks)
    return [r for r in results if r is not None]


def mirror_file_to_studio_chuan(src_file: Path, mirror_dir: Path) -> Optional[Path]:
    mirror_dir.mkdir(parents=True, exist_ok=True)
    dst = mirror_dir / src_file.name
    shutil.copy2(src_file, dst)
    return dst


def discover_existing_vault_bgm(vault_dir: Path) -> Dict[str, List[str]]:
    """Categorize existing BGM & Stingers in Studio vault to combine with the reference video's BGM."""
    vault_dir.mkdir(parents=True, exist_ok=True)
    wavs = sorted(
        [p.name for p in vault_dir.glob("*.wav") if p.is_file() and p.stat().st_size > 10000]
    )
    categories: Dict[str, List[str]] = {
        "shazam_hits": [w for w in wavs if w.startswith("shazam_hit_")],
        "tension_confrontation": [
            w
            for w in wavs
            if any(k in w.lower() for k in ["tension", "muon_vang", "chi_tieu", "commandment", "drama", "climax"])
        ],
        "warm_tearful_resolution": [
            w
            for w in wavs
            if any(k in w.lower() for k in ["thien_vi", "ngoài_ô_cửa", "ngoai_o_cua", "ga_que", "warm", "piano", "healing", "chao"])
        ],
        "stingers_and_bridges": [
            w
            for w in wavs
            if any(k in w.lower() for k in ["sfx_", "sting", "whoosh", "door", "footstep", "hit", "boom", "riser"])
        ],
        "all_vault_wavs": wavs,
    }
    if TLH_BGM_DIR.exists():
        tlh_samples = [
            str(p)
            for p in list(TLH_BGM_DIR.rglob("*.mp3"))[:12] + list(TLH_BGM_DIR.rglob("*.wav"))[:12]
        ]
        categories["shared_tlh_edit_samples"] = tlh_samples
    return categories


def build_hybrid_bgm_plan(
    slug: str,
    stem_vault_path: Path,
    extracted_hit_files: List[Path],
    vault_dir: Path,
) -> Dict[str, Any]:
    """
    Create a 5-Act Dramatic BGM Mix Plan that COMBINES:
    - The remade reference video's own Shazam/Demucs BGM stem (authentic viral soul)
    - Existing Studio dramatic BGM tracks & bridging SFX stingers (heightened contrast & emotion)
    """
    existing = discover_existing_vault_bgm(vault_dir)
    ref_primary = (
        str(extracted_hit_files[0]) if extracted_hit_files else str(stem_vault_path)
    )
    existing_tension = (
        str(vault_dir / existing["tension_confrontation"][0])
        if existing["tension_confrontation"]
        else str(stem_vault_path)
    )
    existing_warm = (
        str(vault_dir / existing["warm_tearful_resolution"][0])
        if existing["warm_tearful_resolution"]
        else ref_primary
    )
    stingers = [str(vault_dir / s) for s in existing["stingers_and_bridges"][:6]]

    return {
        "episode_slug": slug,
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "mix_philosophy": (
            "Kết hợp nhạc nền Shazam/Demucs tách trực tiếp từ video mẫu viral với kho nhạc kịch tính & cảm xúc có sẵn "
            "của Studio (Randy Thom Silence-Drop trước câu chốt + thả nhạc đúng điểm rơi cảm xúc, tổng thể -14.0 LUFS)."
        ),
        "reference_extracted_stem": str(stem_vault_path),
        "reference_shazam_tracks": [str(p) for p in extracted_hit_files],
        "acts": [
            {
                "act": "Hồi 1 — Hook Nghịch Lý (0%–12%)",
                "track": ref_primary,
                "source_type": "reference_shazam_bgm",
                "gain_under_dialog_db": -21.0,
                "note": "Vào ngay motif gốc của video mẫu hoặc giữ hiện trường mộc 2s đầu rồi điểm stinger mở nút thắt.",
            },
            {
                "act": "Hồi 2 & 3 — Gài Bẫy & Leo Thang Uất Ức (12%–58%)",
                "track": existing_tension,
                "source_type": "studio_vault_tension_bgm",
                "gain_under_dialog_db": -20.0,
                "note": "Phối kho nhạc gay cấn có sẵn nhịp pulse trầm, đệm SFX bước chân/cửa khi chuyển cảnh giao.",
            },
            {
                "act": "Điểm Gãy Cao Trào — Silence Drop 0.6s–1.2s (58%–62%)",
                "track": stingers[0] if stingers else "SILENCE_DROP_ONLY",
                "source_type": "bridging_stinger_sfx",
                "gain_under_dialog_db": -15.0,
                "note": "Ngắt nhạc nền đột ngột ngay trước câu bóc trần sự thật để lời thoại và ánh mắt ECU có sức nặng tối đa.",
            },
            {
                "act": "Hồi 4 — Bắt Quả Tang / Lật Kèo Vỡ Òa (62%–80%)",
                "track": ref_primary,
                "source_type": "reference_shazam_bgm_peak",
                "gain_under_dialog_db": -18.0,
                "gain_on_reaction_pause_db": -13.5,
                "note": "Bung lại đúng đoạn điệp khúc/cao trào nhạc nền Shazam của video mẫu ngay khoảnh khắc giọt nước mắt rơi.",
            },
            {
                "act": "Hồi 5 — Hóa Giải Tình Thân & Dư Âm (80%–100%)",
                "track": existing_warm,
                "source_type": "studio_vault_warm_resolution_bgm",
                "gain_under_dialog_db": -19.5,
                "gain_outro_db": -14.0,
                "note": "Chuyển crossfade mượt sang piano/strings ấm áp trong kho có sẵn, giữ dư âm cảm động tới khung cuối.",
            },
        ],
        "recommended_bridging_sfx": stingers,
    }


def update_vault_report(
    vault_dir: Path,
    mirror_dir: Path,
    slug: str,
    source: str,
    stem_vault_path: Path,
    stem_method: str,
    new_hits: List[Dict[str, Any]],
) -> Path:
    report_path = vault_dir / "SHAZAM_K4_ORIGINAL_BGM_REPORT.json"
    if report_path.exists():
        try:
            report = json.loads(report_path.read_text(encoding="utf-8"))
        except Exception:
            report = {}
    else:
        report = {}

    archived = report.get("archived_shazam_tracks", [])
    timeline_hits = report.get("timeline_hits", [])
    remake_stems = report.get("archived_remake_stems", [])

    known_keys = {str(it.get("shazam_key", "")) for it in archived if it.get("shazam_key")}
    for h in new_hits:
        timeline_hits.append(h)
        key = str(h.get("shazam_key", ""))
        if key and key not in known_keys:
            archived.append(h)
            known_keys.add(key)

    remake_entry = {
        "episode_slug": slug,
        "source": source,
        "stem_file": str(stem_vault_path),
        "separation_method": stem_method,
        "shazam_hits_found": len(new_hits),
        "archived_at": datetime.now().isoformat(timespec="seconds"),
    }
    remake_stems = [r for r in remake_stems if r.get("episode_slug") != slug] + [remake_entry]

    report["shazam_unique_count"] = len(archived)
    report["shazam_total_hits"] = len(timeline_hits)
    report["archived_shazam_tracks"] = archived
    report["archived_remake_stems"] = remake_stems
    report["timeline_hits"] = timeline_hits
    report["vault_dir"] = str(vault_dir)
    report["mirror_vault_dir"] = str(mirror_dir)
    report["updated_at"] = datetime.now().isoformat(timespec="seconds")

    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    mirror_file_to_studio_chuan(report_path, mirror_dir)
    return report_path


def archive_reference_bgm(
    source: str,
    slug: str,
    vault_dir: Path = DEFAULT_VAULT_DIR,
    mirror_dir: Path = MIRROR_VAULT_DIR,
    plan_out: Optional[Path] = None,
    fast_stem: bool = False,
) -> Dict[str, Any]:
    vault_dir.mkdir(parents=True, exist_ok=True)
    mirror_dir.mkdir(parents=True, exist_ok=True)
    clean_slug = slugify(slug)

    with tempfile.TemporaryDirectory(prefix=f"k4_bgm_{clean_slug}_") as tmp:
        work_dir = Path(tmp)
        wav_48k = ensure_local_audio_48k(source, work_dir, clean_slug)
        stem_tmp, stem_method = separate_bgm_stem(
            wav_48k, work_dir, clean_slug, fast_stem=fast_stem
        )

        # Save full clean instrumental BGM stem of the reference video into vault + mirror
        stem_vault_path = vault_dir / f"remake_bgm_{clean_slug}_48k.wav"
        shutil.copy2(stem_tmp, stem_vault_path)
        mirror_file_to_studio_chuan(stem_vault_path, mirror_dir)

        dur, windows = pick_active_bgm_windows(stem_vault_path, window_sec=14.0, max_windows=8)
        raw_hits = asyncio.run(
            shazam_scan_windows(
                [("novocals", stem_vault_path), ("fullmix", wav_48k)],
                windows,
                window_sec=14.0,
                work_dir=work_dir,
            )
        )

        # Deduplicate hits by shazam_key within this run & extract clean 45s peak slices
        unique_run_hits: Dict[str, Dict[str, Any]] = {}
        extracted_hit_files: List[Path] = []
        for h in raw_hits:
            key = h.get("shazam_key") or f"{h['title']}_{h['artist']}"
            if key not in unique_run_hits:
                safe_name = f"shazam_hit_{slugify(h['title'])}_{slugify(h['artist'])}.wav"
                hit_vault_path = vault_dir / safe_name
                clip_start = max(0.0, float(h["at_sec"]) - 10.0)
                clip_dur = min(48.0, max(15.0, dur - clip_start))
                if not hit_vault_path.exists():
                    run_cmd(
                        [
                            "ffmpeg",
                            "-y",
                            "-ss",
                            f"{clip_start:.2f}",
                            "-t",
                            f"{clip_dur:.2f}",
                            "-i",
                            str(stem_vault_path),
                            "-ac",
                            "2",
                            "-ar",
                            "48000",
                            "-af",
                            "afade=t=in:st=0:d=0.6,loudnorm=I=-18:TP=-1.5:LRA=9",
                            "-c:a",
                            "pcm_s16le",
                            str(hit_vault_path),
                        ],
                        timeout=60,
                    )
                if hit_vault_path.exists():
                    mirror_file_to_studio_chuan(hit_vault_path, mirror_dir)
                    extracted_hit_files.append(hit_vault_path)
                h["episode_slug"] = clean_slug
                h["vault_file"] = str(hit_vault_path)
                h["source"] = (
                    f"Extracted 48kHz {stem_method} stem from {Path(source).name} "
                    f"({clip_start:.1f}s..{clip_start + clip_dur:.1f}s)"
                )
                unique_run_hits[key] = h

        report_path = update_vault_report(
            vault_dir=vault_dir,
            mirror_dir=mirror_dir,
            slug=clean_slug,
            source=source,
            stem_vault_path=stem_vault_path,
            stem_method=stem_method,
            new_hits=list(unique_run_hits.values()),
        )

        hybrid_plan = build_hybrid_bgm_plan(
            slug=clean_slug,
            stem_vault_path=stem_vault_path,
            extracted_hit_files=extracted_hit_files,
            vault_dir=vault_dir,
        )
        final_plan_path = plan_out or (mirror_dir / f"hybrid_bgm_plan_{clean_slug}.json")
        final_plan_path.parent.mkdir(parents=True, exist_ok=True)
        final_plan_path.write_text(
            json.dumps(hybrid_plan, ensure_ascii=False, indent=2), encoding="utf-8"
        )

        return {
            "ok": True,
            "episode_slug": clean_slug,
            "duration_sec": round(dur, 2),
            "probed_windows_sec": windows,
            "separation_method": stem_method,
            "saved_stem_wav": str(stem_vault_path),
            "shazam_tracks_detected": list(unique_run_hits.values()),
            "vault_report_json": str(report_path),
            "hybrid_bgm_plan_json": str(final_plan_path),
        }


def run_self_test() -> int:
    """Verify dependencies, sync existing Shazam vault to STUDIO_CHUAN mirror, and validate hybrid planner."""
    checks: Dict[str, Any] = {}
    ff = shutil.which("ffmpeg")
    checks["ffmpeg"] = bool(ff)

    try:
        import shazamio  # noqa: F401

        checks["shazamio"] = True
    except ImportError:
        checks["shazamio"] = False

    try:
        import demucs  # noqa: F401

        checks["demucs"] = True
    except ImportError:
        checks["demucs"] = False

    DEFAULT_VAULT_DIR.mkdir(parents=True, exist_ok=True)
    MIRROR_VAULT_DIR.mkdir(parents=True, exist_ok=True)

    # Sync all existing Shazam BGM & SFX assets from portable vault into STUDIO_CHUAN\01_PHIM\00_Nhac_Nen_K4_Shazam
    synced = 0
    for item in DEFAULT_VAULT_DIR.iterdir():
        if item.is_file() and item.suffix.lower() in (".wav", ".mp3", ".json", ".md"):
            dst = MIRROR_VAULT_DIR / item.name
            if not dst.exists() or dst.stat().st_size != item.stat().st_size:
                shutil.copy2(item, dst)
                synced += 1

    categories = discover_existing_vault_bgm(DEFAULT_VAULT_DIR)
    sample_wavs = list(DEFAULT_VAULT_DIR.glob("*.wav"))
    checks["vault_wav_count"] = len(sample_wavs)
    checks["synced_to_studio_chuan"] = synced

    if sample_wavs:
        dur, wins = pick_active_bgm_windows(sample_wavs[0], window_sec=10.0, max_windows=4)
        checks["window_detector_ok"] = dur > 0 and len(wins) >= 1
        plan = build_hybrid_bgm_plan(
            slug="self_test_remake",
            stem_vault_path=sample_wavs[0],
            extracted_hit_files=[sample_wavs[0]],
            vault_dir=DEFAULT_VAULT_DIR,
        )
        checks["hybrid_5_act_plan_ok"] = len(plan.get("acts", [])) == 5
    else:
        checks["window_detector_ok"] = True
        checks["hybrid_5_act_plan_ok"] = True

    checks["shazam_hits_in_vault"] = len(categories["shazam_hits"])
    all_ok = checks["ffmpeg"] and checks["shazamio"] and checks["hybrid_5_act_plan_ok"]
    print(
        json.dumps(
            {"self_test_passed": all_ok, "checks": checks, "vault": str(DEFAULT_VAULT_DIR)},
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if all_ok else 1


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Shazam + Demucs BGM Archiver & Hybrid Vault Mixer cho Phim K4 Chuyện Trong Nhà"
    )
    parser.add_argument(
        "--source",
        type=str,
        help="Đường dẫn file video/audio mẫu (.mp4/.wav) hoặc URL YouTube/TikTok/FB",
    )
    parser.add_argument(
        "--slug",
        type=str,
        default="k4_remake_ref",
        help="Mã định danh tập phim/video mẫu (vd: y11_me_chong_thu_long)",
    )
    parser.add_argument(
        "--vault",
        type=str,
        default=str(DEFAULT_VAULT_DIR),
        help="Thư mục kho nhạc nền K4 Shazam",
    )
    parser.add_argument(
        "--plan-out",
        type=str,
        default="",
        help="Đường dẫn xuất file JSON kế hoạch phối nhạc 5 hồi",
    )
    parser.add_argument(
        "--fast-stem",
        action="store_true",
        help="Dùng bộ lọc M/S nhanh thay vì Demucs khi cần test gấp",
    )
    parser.add_argument(
        "--self-test",
        action="store_true",
        help="Chạy kiểm định hệ thống & đồng bộ kho nhạc Shazam sang STUDIO_CHUAN",
    )
    args = parser.parse_args()

    if args.self_test:
        return run_self_test()

    if not args.source:
        parser.error("Cần truyền --source <video_or_url> hoặc --self-test")

    result = archive_reference_bgm(
        source=args.source,
        slug=args.slug,
        vault_dir=Path(args.vault),
        plan_out=Path(args.plan_out) if args.plan_out else None,
        fast_stem=args.fast_stem,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
