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
import hashlib
import math
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed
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

from muse_driver import (MAX_IMAGE_REFERENCES, IMAGE_V2, VIDEO_V2, checkpoint, media_model, muse_gen_keyframe,
                         muse_gen_video, probe_clip, video_seconds, video_signature, _role)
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


def _run_root(episode_dir):
    return Path(os.environ.get("SWARM_QC_RUN_DIR") or episode_dir).resolve()


def _scene_records(root):
    report = root / "04_qc_reports" / "scene_qc.json"
    rows = json.loads(report.read_text(encoding="utf8"))["scenes"]
    records = {item["id"]: item for item in rows}
    if len(records) != len(rows):
        raise ValueError("Duplicate approvals in scene_qc.json")
    return records


def _verified_frame(root, sid, record, current=None):
    if not record or record.get("status") != "locked":
        raise ValueError(f"{sid}: waiting for approved keyframe")
    rel = record.get("imagePath") or f"02_keyframes/kf_{sid}.jpg"
    source = (current or root / rel).resolve()
    if not source.is_relative_to(root) or source.name != f"kf_{sid}.jpg":
        raise ValueError(f"{sid}: invalid reference path")
    if not source.is_file() or hashlib.sha256(source.read_bytes()).hexdigest() != record.get("imageSha256"):
        raise ValueError(f"{sid}: missing or stale approved keyframe")
    return source


def _plan_references(shot, cast_dir, bp, episode_dir):
    """Explicit identities only. Reserve one slot per required input before extra views."""
    sid = shot["id"]
    root = _run_root(episode_dir)
    directory = Path(cast_dir).resolve()
    required, optional = [], []
    cast_ids = shot.get("cast_ids")
    if cast_ids is None:
        cast_ids = [shot["speaker"]] if shot.get("speaker") else bp.get("cast_ids", [])
    if not isinstance(cast_ids, list):
        raise ValueError(f"{sid}: cast_ids must be an array")
    ids = list(dict.fromkeys(str(v).strip() for v in cast_ids
                            if str(v).strip().upper() not in ("NONE", "NARRATOR", "SILENT")))
    manifest = directory / "cast.json"
    cast = json.loads(manifest.read_text(encoding="utf8")) if manifest.is_file() else []
    if cast and ids:
        selected = []
        for value in ids:
            matches = [c for c in cast if value.casefold() in (str(c["id"]).casefold(), str(c["name"]).casefold())]
            if len(matches) != 1 or not matches[0].get("files"):
                raise ValueError(f"{sid}: missing or ambiguous portrait for {value}")
            if matches[0] not in selected:
                selected.append(matches[0])
        for angle in range(3):
            for person in cast:
                if person in selected and len(person["files"]) > angle:
                    entry = (person["id"], directory / Path(person["files"][angle]).name, None)
                    (optional if angle else required).append(entry)
    elif not cast and shot.get("ref_paths") and shot.get("cast_ids") != []:
        # Explicit files have no inferred identity; never pick files by directory order.
        for name in shot["ref_paths"]:
            required.append(("file:" + Path(name).name, directory / Path(name).name, None))
        if len(required) < len(ids):
            raise ValueError(f"{sid}: missing explicit portraits")
    elif ids:
        for value in ids:
            if not re.fullmatch(r"[\w -]+", value):
                raise ValueError(f"{sid}: invalid cast id")
            file = next((directory / f"{value}_{tag}.jpg" for tag in ("2panel", "face", "body")
                         if (directory / f"{value}_{tag}.jpg").is_file()), None)
            if not file:
                raise ValueError(f"{sid}: missing portrait for {value}")
            required.append((value, file, None))
    portrait_count = len(required) if cast and ids else 0
    if shot.get("continuity_wait"):
        raise ValueError(f"{sid}: waiting for approved continuity references")
    if shot.get("location_image") and shot.get("continuity_replace_location") is not True:
        name = Path(shot["location_image"]).name
        required.append(("location:" + str(shot.get("location_id") or name), directory / "locations" / name,
                         shot.get("continuity_master_sha256")))
    continuity = shot.get("continuity_refs", [])
    if not isinstance(continuity, list) or (shot.get("continuity_replace_location") and not continuity):
        raise ValueError(f"{sid}: missing continuity references")
    for ref in continuity:
        if (not isinstance(ref, dict) or not isinstance(ref.get("id"), str) or not ref["id"].strip()
                or not isinstance(ref.get("path"), str) or Path(ref["path"]).is_absolute()
                or not re.fullmatch(r"[a-f0-9]{64}", str(ref.get("sha256", "")))):
            raise ValueError(f"{sid}: invalid approved reference")
        required.append((ref["id"], root / ref["path"], ref["sha256"]))
    deps = shot.get("depends_on", [])
    if isinstance(deps, str):
        deps = [deps]
    if not isinstance(deps, list) or not all(isinstance(i, str) for i in deps):
        raise ValueError(f"{sid}: invalid dependencies")
    if deps:
        prior = [s["id"] for s in bp["shots"]]
        if any(dep not in prior[:prior.index(sid)] for dep in deps):
            raise ValueError(f"{sid}: depends_on must select earlier shots")
        try:
            records = _scene_records(root)
            for dep in dict.fromkeys(deps):
                source = _verified_frame(root, dep, records.get(dep))
                required.append(("scene:" + dep, source, records[dep]["imageSha256"]))
        except (FileNotFoundError, KeyError, ValueError) as exc:
            print(json.dumps(dict(event="frame_waiting_dependency", scene=sid,
                                  status="waiting", dependencies=deps)), flush=True)
            raise ValueError(f"{sid}: waiting for approved dependency; missing or stale input") from exc
    limit = 10 if media_model("image") == IMAGE_V2 else MAX_IMAGE_REFERENCES
    overflow = len(required) - limit
    combine = overflow + 1 if overflow > 0 and shot.get("continuity_cast_sheet") is True else 0
    if overflow > 0 and not 2 <= combine <= min(4, portrait_count):
        raise ValueError(f"{sid}: too many mandatory references (max {limit})")
    paths, info = [], []
    from PIL import Image
    for rid, file, digest in required + optional[:max(0, limit - len(required))]:
        file = file.resolve()
        if not file.is_relative_to(root if digest else directory):
            raise ValueError(f"{sid}: invalid reference path")
        if not file.is_file():
            raise FileNotFoundError(f"{sid}: missing reference {rid}: {file.name}")
        with Image.open(file) as image:
            image.verify()
        entry = {"id": rid}
        if file.is_relative_to(root):
            entry["path"] = file.relative_to(root).as_posix()
        if digest:
            if hashlib.sha256(file.read_bytes()).hexdigest() != digest:
                raise ValueError(f"{sid}: stale approved reference: {rid}")
            entry["sourceSha256"] = digest
        paths.append(str(file))
        info.append(entry)
    if combine:
        originals = [{**m, "order": n + 1} for n, m in enumerate(info[:combine])]
        paths = [tuple(paths[:combine]), *paths[combine:]]
        info = [{"id": "cast-sheet", "sources": originals}, *info[combine:]]
    return paths, info


def _build_kf_prompt(bp: dict, shot: dict) -> str:
    if shot.get("kf_prompt"):
        return str(shot["kf_prompt"])
    setting = bp.get("setting", "Warm Hanoi townhouse interior")
    seat_lock = json.dumps(bp.get("seat_lock") or {}, ensure_ascii=False)
    return (
        f"Photorealistic vertical 9:16 cinema frame, {shot.get('shot_size', 'MS')}, "
        f"{shot.get('camera_angle', 'eye-level')}, eyeline: {shot.get('eyeline', 'natural')}. "
        f"Setting: {setting}. Seat lock: {seat_lock}. Action: {shot.get('action', '')}. "
        f"Visible prop: {shot.get('reveal_prop', '')}. "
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


def _skipped_shots(shots):
    requested = json.loads(os.environ.get("SWARM_SKIPPED_SHOTS", "{}"))
    valid = {shot["id"] for shot in shots}
    if not isinstance(requested, dict) or set(requested) - {"image", "video"}:
        raise ValueError("Invalid skipped media map")
    for ids in requested.values():
        if (not isinstance(ids, list) or not all(isinstance(s, str) and s in valid for s in ids)
                or len(ids) != len(set(ids))):
            raise ValueError("Invalid skipped media scene")
    return set(requested.get("image", [])), set(requested.get("video", []))


def _media_batch(stage, directory, shots, worker, workers, skipped=()):
    """Collect every independent job even if the first result is on hold.

    Only per-shot driver receipts authorize GET/resume; this manifest is a
    completion barrier and never itself grants permission to submit.
    """
    marker = str(Path(directory) / f"stage{stage}_media_state.json")
    states = {shot["id"]: {"status": "skipped" if shot["id"] in skipped else "pending"} for shot in shots}
    if not shots or len(states) != len(shots):
        raise ValueError("Invalid or duplicate media shot list")
    batch = {"stage": stage, "status": "in_progress", "scenes": states}
    checkpoint(marker, batch)
    results, errors = {}, {}
    for sid in skipped:
        if sid in states:
            errors[sid] = RuntimeError(f"{sid}: explicitly skipped; incomplete media")
    with ThreadPoolExecutor(max_workers=workers) as pool:
        tasks = {pool.submit(worker, shot): shot["id"] for shot in shots if shot["id"] not in skipped}
        for future in as_completed(tasks):
            sid = tasks[future]
            try:
                scene, result = future.result()
                if scene != sid:
                    raise ValueError("Unexpected scene output")
                results[sid] = result
                states[sid] = {"status": "ready"}
            except Exception as exc:
                errors[sid] = exc
                receipt = (Path(directory) / f"kf_{sid}.jpg.raw.jpg.request.json" if stage == 1 else
                           Path(directory) / "clips_raw" / f"{sid}_muse_raw.mp4.scene.json")
                try:
                    saved = json.loads(receipt.read_text(encoding="utf8"))
                except (OSError, ValueError):
                    saved = {}
                phase = saved.get("status") if isinstance(saved, dict) else None
                if phase in {"submitting", "submission_unknown", "submitted", "remote_submitted",
                             "retry_wait", "needs_review", "repair_review"} or hasattr(exc, "category"):
                    category = getattr(exc, "category", "network" if isinstance(exc, OSError) else "unknown")
                    if category not in {"network", "service", "account", "content", "reconciliation_required"}:
                        category = "unknown"
                    states[sid] = dict(status="paused_unknown", acceptance="unknown", category=category)
                    print(json.dumps(dict(event="scene_recovery", stage=stage, scene=sid, **states[sid])), flush=True)
                else:
                    states[sid] = {"status": "needs_review"}
                    if stage == 2:
                        print(json.dumps(dict(event="scene_failed", scene=sid, error=type(exc).__name__)), flush=True)
            checkpoint(marker, batch)
    if errors:
        batch["status"] = "blocked"
        checkpoint(marker, batch)
        failed = [sid for sid in states if sid in errors]
        if stage == 1 and len(failed) == 1:
            raise errors[failed[0]]
        raise RuntimeError("Incomplete media; review scenes: " + ", ".join(failed))
    batch["status"] = "media_ready" if stage == 2 else "complete"
    checkpoint(marker, batch)
    return results, batch


def _require_finished_batch(directory, stage):
    marker = Path(directory) / f"stage{stage}_media_state.json"
    if marker.exists() and json.loads(marker.read_text(encoding="utf8")).get("status") != "complete":
        raise RuntimeError(f"Stage {stage} incomplete; reconcile pending scenes first")


def run_stage1_keyframes(episode_dir: str, bp: dict, cast_dir: str, assets_dir: str, max_workers: int = 5) -> str:
    from PIL import Image, ImageDraw, ImageFilter, ImageFont

    kf_dir = os.path.join(episode_dir, "02_keyframes")
    os.makedirs(kf_dir, exist_ok=True)
    ep_id = bp["episode_id"]
    shots = bp["shots"]
    skipped, _ = _skipped_shots(shots)

    def _gen(shot: dict) -> tuple[str, str]:
        sid = shot["id"]
        out_jpg = os.path.join(kf_dir, f"kf_{sid}.jpg")
        if os.path.exists(out_jpg):
            try:
                with Image.open(out_jpg) as existing:
                    existing.load()
                if media_model("image") == IMAGE_V2:
                    try:
                        stored = json.loads(Path(out_jpg+".references.json").read_text(encoding="utf8"))
                    except OSError as e:
                        raise ValueError(f"{sid}: missing V2 proof; no resubmission") from e
                    proof = stored.get("v2Proof") or {}
                    if (proof.get("model") != IMAGE_V2 or proof.get("verification") != "verified"
                            or stored.get("imageSha256") != hashlib.sha256(Path(out_jpg).read_bytes()).hexdigest()):
                        raise ValueError(f"{sid}: saved keyframe lacks V2 proof; no resubmission")
                return sid, out_jpg
            except OSError:
                if media_model("image") == IMAGE_V2:
                    raise ValueError(f"{sid}: unreadable cached V2 keyframe; review required")
                os.replace(out_jpg,out_jpg+f".invalid-{time.time_ns()}")
        deps = shot.get("depends_on", [])
        deps = [deps] if isinstance(deps, str) else deps
        if isinstance(deps, list) and any(isinstance(dep, str) and dep in skipped for dep in deps):
            print(json.dumps(dict(event="frame_waiting_dependency", scene=sid,
                                  status="waiting", dependencies=deps)), flush=True)
            raise ValueError(f"{sid}: waiting for skipped image dependency")
        refs, meta = _plan_references(shot, cast_dir, bp, episode_dir)
        prompt = _build_kf_prompt(bp, shot)
        continuity = shot.get("continuity_prompt")
        if isinstance(continuity, str) and continuity.strip():
            prompt += "\n" + continuity.strip()
        for reference in meta:
            if reference.get("sources"):
                ordered = ", ".join("P" + str(s["order"]) + "=" + s["id"] for s in reference["sources"])
                prompt += "\nCast identity reference sheet only, not framing. " + ordered + ". Do not render labels."
        raw_jpg = out_jpg + ".raw.jpg"
        muse_gen_keyframe(f"{ep_id}_{sid}", prompt, refs, raw_jpg, retries=6, reference_info=meta)
        im = Image.open(raw_jpg).convert("RGB").resize((W, H), Image.Resampling.LANCZOS)
        im = im.filter(ImageFilter.UnsharpMask(radius=1.05, percent=60, threshold=2))
        im.save(out_jpg+".partial",format="JPEG",quality=94)
        intent = Path(raw_jpg + ".request.json")
        submission = json.loads(intent.read_text(encoding="utf8")) if intent.is_file() else {}
        partial = Path(out_jpg + ".partial")
        try:
            with Image.open(partial) as candidate:
                candidate.load()
                if candidate.format != "JPEG" or candidate.size != (W, H) or W * 16 != H * 9:
                    raise ValueError(f"{sid}: invalid keyframe dimensions")
            # Technical checks only. Visual and story approval is still Gate 1.
            if "references" in submission:
                records = submission["references"]
                if (submission.get("status") != "artifact_ready" or submission.get("scene") != f"{ep_id}_{sid}"
                        or submission.get("rawSha256") != hashlib.sha256(Path(raw_jpg).read_bytes()).hexdigest()
                        or not isinstance(records, list) or len(records) != len(meta)):
                    raise ValueError(f"{sid}: invalid media receipt")
                for index, (record, info, file) in enumerate(zip(records, meta, refs), 1):
                    if (record.get("id") != info["id"] or record.get("order") != index
                            or not re.fullmatch(r"[a-f0-9]{64}", str(record.get("sha256", "")))
                            or (not isinstance(file, tuple) and record.get("sourceSha256")
                                != hashlib.sha256(Path(file).read_bytes()).hexdigest())
                            or (isinstance(file, tuple) and (
                                len(record.get("sources", [])) != len(file) or any(
                                source.get("id") != expected["id"] or source.get("order") != expected["order"]
                                or source.get("sourceSha256") != hashlib.sha256(Path(original).read_bytes()).hexdigest()
                                for source, expected, original in zip(record["sources"], info["sources"], file))))):
                        raise ValueError(f"{sid}: stale reference receipt")
                pins = [submission.get(field) for field in ("scene", "key", "credentialScope", "endpointHash")]
                lineage = {}
                if (pins[0] == f"{ep_id}_{sid}"
                        and isinstance(pins[1], str) and pins[1]
                        and all(isinstance(value, str) and re.fullmatch(r"[a-f0-9]{64}", value)
                                for value in pins[2:])):
                    encoded = json.dumps(["image", *pins], ensure_ascii=False, separators=(",", ":")).encode("utf8")
                    lineage["lineage"] = hashlib.sha256(encoded).hexdigest()
                checkpoint(out_jpg + ".references.json", {
                    **lineage, "status": "attached", "scene": sid, "references": records,
                    **({"v2Proof":submission["v2Proof"]} if "v2Proof" in submission else {}),
                    "imageSha256": hashlib.sha256(partial.read_bytes()).hexdigest(),
                    "localQc": {"status": "passed", "width": W, "height": H,
                                "checks": ["decode", "dimensions", "rawSha256", "referenceReceipt"]},
                })
            elif os.environ.get("SWARM_QC_RUN_DIR"):
                raise ValueError(f"{sid}: no verified attachment receipt; review required")
        except (OSError, ValueError, TypeError, AttributeError) as exc:
            print(json.dumps(dict(event="frame_local_qc", scene=sid, status="needs_review",
                                  reason=str(exc)[:160])), flush=True)
            raise
        os.replace(partial, out_jpg)
        print(json.dumps(dict(event="frame_local_qc", scene=sid,
                              status="passed" if "references" in submission else "unknown")), flush=True)
        if os.path.exists(raw_jpg):
            os.remove(raw_jpg)
        if os.path.exists(raw_jpg+".request.json"):
            os.remove(raw_jpg+".request.json")
        return sid, out_jpg

    workers = max(1, min(MAX_MUSE_STREAMS, int(max_workers)))
    results, _ = _media_batch(1, kf_dir, shots, _gen, workers, skipped)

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


def _v52_scene_media(episode_dir, bp):
    """From an explicit sealed project policy. The Blueprint only declares cast/speaker."""
    snapshot = _run_root(episode_dir) / ".snapshot"
    policy = snapshot / "inputs" / "v52-audio.json"
    if not policy.is_file():
        return {}
    raw = policy.read_bytes()
    if len(raw) > 128*1024:
        raise ValueError("Oversized V52 project profile")
    profile = json.loads(raw)
    rows = [row for row in profile.get("library",[]) if row.get("scenes")]
    modes = [row for row in profile.get("shot_modes",[]) if row.get("mode")!="storyboard"]
    if not rows and not modes:
        return {}
    if media_model("video")!=VIDEO_V2:
        raise ValueError("Bound references and production modes require Muse Video 2")
    seals=json.loads((snapshot/"snapshot.json").read_text(encoding="utf8"))["files"]
    seals={key.replace(chr(92),"/"):value for key,value in seals.items()}

    def verified(rel,limit):
        file=snapshot/rel
        if (file.resolve()!=file or not file.is_file() or file.stat().st_size>limit
                or hashlib.sha256(file.read_bytes()).hexdigest()!=seals.get(rel)):
            raise ValueError("Missing or changed frozen media in V52")
        return file

    verified("inputs/v52-audio.json",128*1024)
    scenes={s["id"]:s for s in bp["shots"]}
    plan={}
    roster = json.loads(verified("inputs/cast.json", 1024*1024).read_text(encoding="utf8")) if rows else []

    def actor(label):
        key=str(label or "").strip().casefold()
        matches=[c["id"] for c in roster if key and key in (str(c["id"]).casefold(),str(c["name"]).casefold())]
        return matches[0] if len(matches)==1 else None

    def item(sid):
        if not isinstance(sid,str) or not re.fullmatch("[A-Za-z0-9_-]{1,80}",sid) or sid not in scenes:
            raise ValueError("Media profile scene does not exist in the Blueprint")
        return plan.setdefault(sid,dict(storyboard=True,refs=[]))

    for row in rows:
        kind,sha256=row.get("kind"),row.get("sha256")
        source_actor=actor(row.get("character"))
        if (kind not in ("voice","performance") or row.get("authorized") is not True or not source_actor
                or not re.fullmatch("[a-f0-9]{64}",str(sha256)) or not isinstance(row["scenes"],list)):
            raise ValueError("Invalid scoped media profile entry")
        file=verified("inputs/mix_"+sha256+(".wav" if kind=="voice" else ".mp4"),
                      (20 if kind=="voice" else 50)*1024*1024)
        if seals["inputs/"+file.name]!=sha256:
            raise ValueError("Frozen media SHA differs from the assigned original")
        for sid in row["scenes"]:
            p=item(sid)
            shot=scenes[sid]
            if kind=="voice":
                valid=bool(str(shot.get("dialogue") or "").strip()) and actor(shot.get("speaker"))==source_actor
            else:
                valid=(isinstance(shot.get("cast_ids"),list) and
                       source_actor in {actor(name) for name in shot["cast_ids"]})
            if not valid:
                raise ValueError(f"{sid}: assigned sample is not the approved speaker or visible cast")
            if any(r["sha256"]==sha256 or (kind=="voice" and r["role"]=="voice") for r in p["refs"]):
                raise ValueError(f"{sid}: conflicting scene sample assignment")
            p["refs"].append(dict(kind="audio" if kind=="voice" else "video",role=kind,
                                  name=("Voice_" if kind=="voice" else "Act_")+sha256[:12],
                                  sha256=sha256,path=str(file)))
    used=set()
    for row in modes:
        sid,mode=row["scene"],row["mode"]
        p=item(sid)
        previous=row.get("previous")
        if sid in used or mode not in ("storyboard","direct","continuation","hybrid"):
            raise ValueError("Invalid or duplicate V52 scene mode")
        used.add(sid)
        p["storyboard"]=mode in ("storyboard","hybrid")
        if mode=="continuation" and not previous:
            raise ValueError(f"{sid}: continuation requires a previously reviewed V2 clip")
        if previous:
            if mode not in ("continuation","hybrid"):
                raise ValueError("Prior clip does not match the scene mode")
            links=json.loads(verified("v52-links/links.json",128*1024).read_text(encoding="utf8"))
            link=links.get(sid)
            file=verified("v52-links/"+sid+".mp4",50*1024*1024)
            if (not link or link["sha256"]!=seals["v52-links/"+sid+".mp4"]
                    or link["runId"]!=previous["runId"] or link["scene"]!=previous["scene"]):
                raise ValueError(f"{sid}: continuation link differs from its approved receipt")
            p["refs"].append(dict(kind="video",role="previous_video",name="ApprovedPrevious",sha256=link["sha256"],path=str(file)))
    for p in plan.values():
        p["refs"].sort(key=lambda r:{"performance":0,"voice":1,"previous_video":2}[r["role"]])
    return plan


def _v52_scene_pins(images, scene_media):
    return ([{"role":ref["role"],"sha256":ref["sha256"]} for ref in images] +
            [{k:ref[k] for k in ("kind","role","name","sha256")} for ref in scene_media.get("refs",[])] +
            ([] if scene_media.get("storyboard",True) else [{"storyboard":False}]))


def run_stage2_shoot_and_whisper(episode_dir: str, bp: dict, max_workers: int = 5) -> dict:
    sys.modules.setdefault("torch", None)
    from faster_whisper import WhisperModel

    kf_dir = os.path.join(episode_dir, "02_keyframes")
    prod_dir = os.path.join(episode_dir, "03_production")
    clips_dir = os.path.join(prod_dir, "clips_raw")
    os.makedirs(clips_dir, exist_ok=True)

    ep_id = bp["episode_id"]
    shots = bp["shots"]

    skipped_images, skipped_videos = _skipped_shots(shots)
    if skipped_images:
        raise ValueError("Stage 1 incomplete; some source images explicitly skipped")
    _require_finished_batch(kf_dir, 1)
    # Check all approved source images before the first paid video submission.
    root = _run_root(episode_dir)
    report_dir = root / "04_qc_reports"
    approved = {}
    if os.environ.get("SWARM_QC_RUN_DIR") or (report_dir / "scene_qc.json").exists():
        gate = json.loads((report_dir / "gate1_score.json").read_text(encoding="utf8"))
        if (gate.get("verdict") != "PASS" or gate.get("hard_fails") != [] or gate.get("machineFail")
                or type(gate.get("score")) not in (int, float) or not 95 <= gate["score"] <= 100):
            raise ValueError("Gate 1 has not passed")
        approved = _scene_records(root)
        if set(approved) != {s["id"] for s in shots}:
            raise ValueError("Gate 1 scene list does not match the blueprint")
    from PIL import Image
    plans, extra_images = {}, {}
    scene_media = _v52_scene_media(episode_dir,bp)
    is_v2 = media_model("video") == VIDEO_V2
    if is_v2 and not approved:
        raise ValueError("Muse Video 2 requires approved Gate 1 source frames")
    for shot in shots:
        sid = shot["id"]
        if sid in skipped_videos:
            continue
        frame = Path(kf_dir) / f"kf_{sid}.jpg"
        if approved:
            _verified_frame(root, sid, approved[sid], frame)
            refs = approved[sid].get("references") or []
            for ref in [original for entry in refs for original in (entry.get("sources") or [entry])]:
                if not ref.get("path") or not ref.get("sourceSha256"):
                    continue  # Legacy render: do not invent a link to a source.
                source = (root / ref["path"]).resolve()
                if (not source.is_relative_to(root) or not source.is_file()
                        or hashlib.sha256(source.read_bytes()).hexdigest() != ref["sourceSha256"]):
                    raise ValueError(f"{sid}: changed reference; repeat Gate 1 for this shot")
        with Image.open(frame) as source:
            source.verify()
        raw = float(shot.get("dur", 6))
        if not math.isfinite(raw) or raw <= 0:
            raise ValueError(f"{sid}: invalid duration")
        duration = video_seconds(shot.get("dur", 10)) if is_v2 else video_seconds(raw)
        if is_v2:
            checks = approved[sid].get("checks") or []
            needed = {"identity","wardrobe","placement","environment","props","action"}
            if (len(checks) != len(needed) or {c["lock"] for c in checks} != needed
                    or any(c.get("status") not in ("pass","not_applicable")
                           or not isinstance(c.get("evidence"),str) or not c["evidence"].strip() for c in checks)):
                raise ValueError(f"{sid}: missing Gate 1 lock proof")
            # The still is always the first frame. Only reuse exact source images
            # already signed off in the Gate 1 record; never read paths from model text.
            extra = []
            for ref in refs:
                if (ref.get("sources") or not ref.get("sourceSha256") or not ref.get("path")
                        or not re.fullmatch("[a-f0-9]{64}",str(ref.get("sha256","")))):
                    raise ValueError(f"{sid}: cannot replay a legacy or composite reference in V2")
                extra.append(dict(path=str((root/ref["path"]).resolve()),role=_role(ref),sha256=ref["sha256"]))
            mode = scene_media.get(sid,{})
            if len(extra) + int(mode.get("storyboard",True)) > 10:
                raise ValueError(f"{sid}: frame plus references exceeds 10; no files dropped")
            if not mode.get("storyboard",True) and not extra:
                raise ValueError(f"{sid}: Direct/Continuation requires the approved image references")
            extra_images[sid] = extra
        plans[sid] = (str(frame), duration, approved.get(sid, {}).get("imageSha256"))

    selected = shots
    notes = json.loads(os.environ.get("SWARM_RETAKE_NOTES", "{}"))
    if not isinstance(notes, dict) or any(not isinstance(n, str) or not n.strip() or len(n) > 4000
                                           for n in notes.values()):
        raise ValueError("Invalid retake notes")

    def clip_prompt(shot, note=None):
        base = _build_video_prompt(bp, shot)
        media = scene_media.get(shot["id"],{}).get("refs",[])
        if media:
            for ref in media:
                usage = {"voice":"Only use this sample as voice reference for the designated speaker",
                         "performance":"Use as performance reference; retain the approved character identities",
                         "previous_video":"Continue from the approved preceding clip; preserve positions and props"}[ref["role"]]
                base += "\n" + usage + ": @" + ref["name"] + "."
        return base + "\nValidated repair (preserve other approved details): " + note if note else base

    if "SWARM_RETAKE_SHOTS" in os.environ:
        targets = json.loads(os.environ["SWARM_RETAKE_SHOTS"])
        if (not approved or not isinstance(targets, list) or not targets
                or not all(isinstance(s, str) and s in {shot["id"] for shot in shots} for s in targets)
                or len(targets) != len(set(targets))):
            raise ValueError("Invalid or unapproved retake list")
        if not set(notes) <= set(targets):
            raise ValueError("Retake notes contain unselected scenes")
        selected = [s for s in shots if s["id"] in targets]
        # Do not dispatch unselected clips, even if a cached clip was moved,
        # the workflow is interrupted, or its prompt/approved source changed.
        for shot in shots:
            sid = shot["id"]
            if sid in targets or sid in skipped_videos:
                continue
            file = Path(clips_dir) / f"{sid}_muse_raw.mp4"
            receipt = Path(str(file) + ".scene.json")
            if not file.is_file() or not receipt.is_file():
                raise ValueError(f"{sid}: missing unaffected clip or receipt")
            state = json.loads(receipt.read_text(encoding="utf8"))
            frame, duration, _ = plans[sid]
            pins = _v52_scene_pins(extra_images.get(sid,[]), scene_media.get(sid,{}))
            signature = video_signature(clip_prompt(shot,state.get("repairNote")),duration,Path(frame).read_bytes(),pins)
            if (state.get("status") != "artifact_ready" or state.get("signature") != signature
                    or state.get("sha256") != hashlib.sha256(file.read_bytes()).hexdigest()):
                raise ValueError(f"{sid}: stale unaffected clip; review required")

    elif notes:
        raise ValueError("Retake notes require selected scenes")

    def _shoot(shot: dict) -> tuple[str, dict]:
        sid = shot["id"]
        kf_p, dur, digest = plans[sid]
        mp4_p = os.path.join(clips_dir, f"{sid}_muse_raw.mp4")
        note = notes.get(sid)
        if not note and not os.environ.get("SWARM_RETAKE_SHOTS"):
            receipt = Path(mp4_p + ".scene.json")
            if receipt.is_file():
                note = json.loads(receipt.read_text(encoding="utf8")).get("repairNote")
        return sid, muse_gen_video(f"{ep_id}_{sid}", clip_prompt(shot, note), kf_p, dur, mp4_p,
                                   approved_sha256=digest, repair_note=note,
                                   **({"extra_images":extra_images[sid],
                                       "media_refs":scene_media.get(sid,{}).get("refs",[]),
                                       "storyboard":scene_media.get(sid,{}).get("storyboard",True)} if is_v2 else {}))

    workers = max(1, min(MAX_MUSE_STREAMS, int(max_workers)))
    print(f"=== STAGE 2: QUAY {len(selected)} CLIP MUSE ({workers} LUỒNG SONG SONG, TỐI ĐA 5) ===", flush=True)
    selected_ids = {shot["id"] for shot in selected}
    selected = selected + [shot for shot in shots if shot["id"] in skipped_videos - selected_ids]
    _, batch = _media_batch(2, prod_dir, selected, _shoot, workers, skipped_videos)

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
    batch["status"] = "complete"
    checkpoint(os.path.join(prod_dir, "stage2_media_state.json"), batch)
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
        ceiling = 30 if media_model("video") == VIDEO_V2 else 8.5
        target_min = max(3.6, min(ceiling, float(shot.get("dur", 5.5)) - 0.8))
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


def clip_frame_sheet(ffmpeg_bin, clips_dir, shots, qc_dir):
    """Gate 2 source evidence. Sample by presentation time, including VFR and the final frame."""
    import bisect
    from PIL import Image, ImageChops, ImageDraw, ImageStat

    w, h = 216, 384
    size = w * h * 3
    rows, evidence = [], []
    for shot in shots:
        sid = shot["id"]
        clip = Path(clips_dir) / f"{sid}_muse_raw.mp4"
        # Bound the same decoder budget as legacy, scaled over up to three 10s windows.
        limit = 3 * 650
        probe = subprocess.check_output([
            resolve_ffprobe(), "-v", "error", "-select_streams", "v:0",
            "-read_intervals", f"%+#{limit}", "-show_entries", "frame=best_effort_timestamp_time",
            "-of", "json", str(clip),
        ])
        times = [float(frame["best_effort_timestamp_time"]) for frame in json.loads(probe)["frames"]]
        if not times or len(times) >= limit or not all(math.isfinite(t) for t in times) or times != sorted(times):
            raise ValueError(f"{sid}: invalid frame timeline")
        times = [t - times[0] for t in times]
        span = times[-1]
        windows = min(3, max(1, math.ceil(span / 10)))
        selected = {0, len(times)-1}
        groups = []
        for n in range(windows):
            start = bisect.bisect_left(times, span * n / windows)
            end = bisect.bisect_left(times, span * (n + 1) / windows) - 1 if n+1 < windows else len(times)-1
            if end < start:
                raise ValueError(f"{sid}: empty review window")
            middle = min(end, bisect.bisect_left(times, (times[start]+times[end])/2))
            groups.append([("start", start), ("middle", middle), ("end", end)])
            selected.update([start, middle, end])
        actions = shot.get("action_times_sec", [])
        if (not isinstance(actions, list) or len(actions) > min(4*windows,len(times))
                or any(type(t) not in (float, int) or not math.isfinite(t) or t < 0 or t > span for t in actions)):
            raise ValueError(f"{sid}: invalid action_times_sec")
        action_frames = sorted({bisect.bisect_left(times,t) for t in actions})
        selected.update(action_frames)
        # Store only sampled frames and one running peak per window, never the RGB stream.
        command = [ffmpeg_bin, "-nostdin", "-v", "error", "-i", str(clip), "-map", "0:v:0", "-an", "-vf",
                   f"scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2",
                   "-fps_mode", "passthrough", "-f", "rawvideo", "-pix_fmt", "rgb24",
                   "-frames:v", str(limit), "pipe:1"]
        peaks, frames = {}, {}
        previous, count, group = None, 0, 0
        with subprocess.Popen(command, stdout=subprocess.PIPE) as proc:
            while True:
                data = proc.stdout.read(size)
                if not data:
                    break
                if len(data) != size or count >= len(times):
                    proc.kill()
                    raise ValueError(f"{sid}: inconsistent frame count")
                frame = Image.frombytes("RGB", (w, h), data)
                if count in selected:
                    frames[count] = frame
                if count > groups[group][-1][1]:
                    group += 1
                tiny = frame.convert("L").resize((40, 72))
                delta = ImageStat.Stat(ImageChops.difference(previous, tiny)).mean[0] if previous else 0
                if group not in peaks or delta > peaks[group][0]:
                    peaks[group] = (delta,count,frame)
                previous = tiny
                count += 1
            if proc.wait() or count != len(times):
                raise ValueError(f"{sid}: incomplete video frame review")
        for group, samples in enumerate(groups):
            _, index, peak_frame = peaks[group]
            frames[index] = peak_frame
            samples.append(("motion",index))
        for i in range(0, len(action_frames), 4):
            groups.append([("action",j) for j in action_frames[i:i+4]])
        hasher = hashlib.sha256()
        with clip.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024*1024), b""):
                hasher.update(chunk)
        digest = hasher.hexdigest()
        for samples in groups:
            rows.append((sid,[(label,times[index],frames[index]) for label,index in samples]))
            evidence.append({"scene":sid, "sha256":digest, "frames":[
                {"sample":label, "index":index, "seconds":round(times[index],6)} for label,index in samples
            ]})
    sheet = Image.new("RGB", (4*w, len(rows)*(h+26)), (20,19,26))
    draw = ImageDraw.Draw(sheet)
    for row, (sid, samples) in enumerate(rows):
        y = row * (h + 26)
        for col, (label, seconds, image) in enumerate(samples):
            draw.text((col*w+5, y+5), f"{sid} {label} {seconds:.2f}s", fill="white")
            sheet.paste(image, (col*w,y+26))
    target = os.path.join(qc_dir, "QC_CLIP_FRAMES.jpg")
    sheet.save(target + ".partial", format="JPEG", quality=90)
    os.replace(target + ".partial", target)
    checkpoint(os.path.join(qc_dir, "QC_CLIP_FRAMES.json"), {
        "schemaVersion":1, "rows":evidence, "sheetSha256":hashlib.sha256(Path(target).read_bytes()).hexdigest(),
    })
    return target


def _audio_profile(episode_dir, bp):
    """Only user inputs in the sealed run, never paths/URLs from model replies."""
    import wave
    inputs = _run_root(episode_dir) / ".snapshot" / "inputs"
    profile = inputs / "v52-audio.json"
    if not profile.exists():
        return dict(mode="hybrid", show_cta=True, tracks=[])
    if profile.resolve() != profile or profile.stat().st_size > 128 * 1024:
        raise ValueError("Invalid local audio profile")
    data = json.loads(profile.read_text(encoding="utf8"))
    # Reference-only media is never loaded as dialogue, mixed, or sent by this stage.
    if isinstance(data, dict):
        data.pop("library", None)
        data.pop("shot_modes", None)
    if (not isinstance(data, dict) or set(data) != {"schemaVersion", "mode", "show_cta", "tracks"}
            or type(data["schemaVersion"]) is not int or data["schemaVersion"] != 1
            or data["mode"] not in ("hybrid", "recorded", "muse") or type(data["show_cta"]) is not bool
            or not isinstance(data["tracks"], list) or len(data["tracks"]) > 48
            or (data["mode"] == "muse" and data["tracks"])):
        raise ValueError("Invalid local audio profile or Muse-only mode with local files")
    scenes = {s["id"]: s for s in bp["shots"]}
    spoken = {sid for sid, s in scenes.items() if str(s.get("dialogue") or "").strip()}
    slots, dialogue = set(), set()
    for track in data["tracks"]:
        if not isinstance(track, dict) or track.get("kind") not in ("music", "dialogue", "sfx"):
            raise ValueError("Unsupported original track (not a voice sample)")
        kind = track["kind"]
        fields = {"kind", "sha256", "offset_sec", "db"}
        if kind != "music":
            fields.add("scene")
        if kind == "dialogue":
            fields.update(["character", "line"])
        if set(track) != fields or not re.fullmatch("[0-9a-f]{64}", str(track["sha256"])):
            raise ValueError("Track requires a SHA-256 original, not a path")
        for key, low, high in (("db", -60, 6), ("offset_sec", 0, 120)):
            value = track[key]
            if type(value) not in (int, float) or not low <= value <= high:
                raise ValueError("Invalid audio " + key)
        sid = track.get("scene")
        if kind != "music" and (not isinstance(sid, str) or sid not in scenes):
            raise ValueError("Audio scene not in this episode")
        slot = (kind, sid, track["offset_sec"] if kind == "sfx" else None)
        if slot in slots:
            raise ValueError("Duplicate original track")
        slots.add(slot)
        if kind == "dialogue":
            if (sid not in spoken or not isinstance(track["character"], str) or not track["character"].strip()
                    or track["character"] != scenes[sid].get("speaker") or track["line"] != scenes[sid]["dialogue"]):
                raise ValueError("Original line or speaker does not match approved scene: " + sid)
            dialogue.add(sid)
        source = inputs / ("mix_" + track["sha256"] + ".wav")
        if (source.resolve() != source or not source.is_file() or source.stat().st_size > 32 * 1024 * 1024
                or hashlib.sha256(source.read_bytes()).hexdigest() != track["sha256"]):
            raise ValueError("Missing or changed original audio")
        with wave.open(str(source), "rb") as pcm:
            duration = pcm.getnframes() / pcm.getframerate()
            if (pcm.getnchannels() not in (1, 2) or not 8000 <= pcm.getframerate() <= 96000
                    or not 0.05 <= duration <= 120 or pcm.getcomptype() != "NONE"
                    or len(pcm.readframes(pcm.getnframes())) != pcm.getnframes()*pcm.getnchannels()*pcm.getsampwidth()):
                raise ValueError("Original must be a complete mono/stereo PCM WAV, 0.05 to 120s")
        if sid and duration + track["offset_sec"] > float(scenes[sid]["dur"]) + .001:
            raise ValueError("Original exceeds source scene: " + sid)
        track.update(wav=str(source), seconds=duration)
    if data["mode"] == "recorded" and spoken != dialogue:
        raise ValueError("Recorded mode requires each spoken line")
    return data


def _audio_cues(profile, segments, duration):
    """Bind to an actual edit; never cut a line or play a duplicated hook twice."""
    cues = []
    for track in profile["tracks"]:
        at = track["offset_sec"]
        if track["kind"] == "music":
            if at >= duration:
                raise ValueError("Music starts after the film")
        else:
            takes = [seg for seg in segments if seg["src"] == track["scene"]]
            if len(takes) > 1:
                takes = [s for s in takes if s["id"].endswith("_story")]
            if len(takes) != 1 or at + track["seconds"] > takes[0]["exact_dur"] + .001:
                raise ValueError("Edit would lose original audio on " + track["scene"])
            at += takes[0]["t_start"]
            if at + track["seconds"] > duration + .001:
                raise ValueError("Audio outside encoded timeline")
        cues.append(dict(track, at=round(at, 5)))
    return cues


def _inspect_master(ffmpeg, mp4):
    # Separate from identity/dialogue evidence. A peak at/above 0 dBFS or silence
    # is a review flag, not an invented content verdict or authority to regenerate.
    result = subprocess.run(
        [ffmpeg, "-nostdin", "-nostats", "-hide_banner", "-xerror", "-i", mp4,
         "-map", "0:v:0", "-map", "0:a:0", "-vf", "blackdetect=d=0.2:pix_th=0.06",
         "-af", "silencedetect=n=-55dB:d=1,astats=metadata=0:reset=0", "-f", "null", "-"],
        capture_output=True, text=True, encoding="utf8", errors="replace", timeout=240, check=True)
    peaks = re.findall(r"Peak level dB: ([-+.\d]+|-inf)", result.stderr)
    if not peaks:
        raise ValueError("Cannot measure final audio peak")
    peak = max(map(float, peaks))
    return dict(decoded=True, peakDbFS=peak if math.isfinite(peak) else None,
                clippingRisk=peak >= 0, silent=not math.isfinite(peak),
                silenceStarts=list(map(float, re.findall(r"silence_start: ([-.\d]+)", result.stderr))),
                blackStarts=list(map(float, re.findall(r"black_start:([-.\d]+)", result.stderr))))


def run_stage3_assemble_and_inspect(
    episode_dir: str,
    bp: dict,
    forensic: dict,
    assets_dir: str,
    qc_gate_py: str,
) -> dict:
    if any(_skipped_shots(bp["shots"])):
        raise RuntimeError("Stage 3 blocked: not all media was selected")
    _require_finished_batch(Path(episode_dir) / "03_production", 2)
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

    mix = _audio_profile(episode_dir, bp)
    part_info = bp.get("part_info") or {}
    is_split_p1 = bool(part_info.get("is_split")) and int(part_info.get("part", 1)) < int(part_info.get("total_parts", 1))
    cta_png = render_cta_overlay_png(bp.get("cta_question", ""), os.path.join(build_dir, "cta_x540.png"), assets_dir, is_split_part1=is_split_p1) if mix["show_cta"] else None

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

            if cta_png and seg.get("is_cta"):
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

    cues = _audio_cues(mix, segments, total_dur)
    local_lines = {c["scene"] for c in cues if c["kind"] == "dialogue"}
    local_fx = {c["scene"] for c in cues if c["kind"] == "sfx"}
    local_music = any(c["kind"] == "music" for c in cues)
    muse_only = mix["mode"] == "muse"
    # Mix âm thanh 4 bus: Thoại + Room Tone + SFX + BGM ducking
    dlg_bus = np.zeros((total_samples, 2), dtype=np.float32)
    sfx_bus = np.zeros((total_samples, 2), dtype=np.float32)
    bgm_bus = np.zeros((total_samples, 2), dtype=np.float32)

    for seg in segments:
        if seg["src"] == "BRIDGE" or seg["src"] in local_lines:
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
    if muse_only:
        room_bus.fill(0)
    sources = {seg["id"]: seg["src"] for seg in segments}
    for i, cue in enumerate([] if muse_only else edit["sfx_cues"]):
        if sources[cue["id"]] in local_fx:
            continue
        start = times[cue["id"]] + cue.get("offset", 0)
        audio = _dec_stereo(sfx[cue["file"]], f"sfx_{i}", 0, cue.get("duration", 1.2))
        _mix_at(sfx_bus, _fade(audio, .025, .09), start, cue["db"])
        print(f"SFX {start:.2f}s {cue['file']} {cue['db']} dB", flush=True)
    music = [] if local_music or muse_only else edit["music"]
    for i, cue in enumerate(music):
        start = round(times[cue["id"]] * SR)
        end = round(times[music[i+1]["id"]] * SR) if i+1<len(music) else total_samples
        track = _loop(bgm[cue["file"]], end-start)
        _mix_at(bgm_bus, _fade(track, .25, .35), start/SR, cue["db"])
        print(f"BGM {start/SR:.2f}s {cue['file']} {cue['db']} dB", flush=True)

    for i, cue in enumerate(cues):
        offset = cue["at"]
        kind = cue["kind"]
        if kind == "music":
            audio = _loop(cue["wav"], total_samples - round(offset * SR))
        else:
            audio = _dec_stereo(cue["wav"], f"local_{i}")
            if abs(len(audio) / SR - cue["seconds"]) > .001:
                raise ValueError("Local WAV lost samples")
        _mix_at({"music": bgm_bus, "sfx": sfx_bus, "dialogue": dlg_bus}[kind], audio, offset, cue["db"])

    # Silence Drop (~0.8s) trước shot cao trào đánh dấu `silence_drop`
    for seg in segments:
        if not local_music and seg.get("silence_drop"):
            d0 = max(0, int(round((seg["t_start"] - 0.80) * SR)))
            d1 = max(d0, int(round(seg["t_start"] * SR)))
            bgm_bus[d0:d1] *= 0.0

    dlg_env = np.convolve(np.abs(dlg_bus).mean(axis=1), np.ones(int(0.08 * SR), dtype=np.float32) / int(0.08 * SR), mode="same")
    duck_g = np.where(dlg_env > 0.015, 0.56, 1.0).astype(np.float32)
    bgm_bus *= np.convolve(duck_g, np.ones(int(0.18 * SR), dtype=np.float32) / int(0.18 * SR), mode="same")[:, None]

    dlg_w, room_w, sfx_w, bgm_w = [os.path.join(build_dir, f"stem_{x}.wav") for x in ("dlg", "room", "sfx", "bgm")]
    for file, bus in ((dlg_w, dlg_bus), (room_w, room_bus), (sfx_w, sfx_bus), (bgm_w, bgm_bus)):
        sf.write(file, bus, SR, subtype="FLOAT")  # avoid clipping before normalization

    premix_w = os.path.join(build_dir, "premix.wav")
    fc = (
        "[0:a]highpass=f=80,equalizer=f=190:t=q:w=1.2:g=1.2,equalizer=f=3200:t=q:w=1.4:g=1.5,"
        "acompressor=threshold=-19dB:ratio=2.3:attack=12:release=130[d];"
        "[1:a]highpass=f=60[r];"
        "[2:a]highpass=f=90,equalizer=f=6500:t=q:w=1.4:g=-3.2[s];"
        "[3:a]highpass=f=50[b];"
        "[d][r][s][b]amix=inputs=4:duration=first:dropout_transition=0.035:normalize=0[p]"
    )
    subprocess.run([ffmpeg_bin, "-y", "-v", "error", "-i", dlg_w, "-i", room_w, "-i", sfx_w, "-i", bgm_w, "-filter_complex", fc, "-map", "[p]", "-t", f"{total_dur:.4f}", "-ar", str(SR), "-ac", "2", "-c:a", "pcm_f32le", premix_w], check=True)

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

    technical = _inspect_master(ffmpeg_bin, final_mp4)
    receipt = dict(schemaVersion=1, mode=mix["mode"], show_cta=mix["show_cta"],
                   lipSync="not_verified", technical=technical,
                   tracks=[{k:c[k] for k in ("kind","sha256","scene","at","seconds","db") if k in c} for c in cues])
    checkpoint(str(Path(prod_dir) / "audio_mix.json"), receipt)
    if technical["silent"]:
        raise ValueError("Final audio is silent; check the mix, do not regenerate clips")

    # Gọi trạm kiểm duyệt độc lập video_qc_gate.py inspect
    r_qc = subprocess.run(
        [sys.executable, "-X", "utf8", qc_gate_py, "inspect", final_mp4, "--cuts-json", cuts_json, "--hook-end-sec", f"{hook_end_sec:.3f}", "--out-dir", qc_dir],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    print(f"=== QC INSPECT RC={r_qc.returncode} ===\n{r_qc.stdout}", flush=True)

    # Xuất bảng QC_TRANSITION_PAIRS.jpg và QC_ENDCARD_6FRAMES_STRIP.jpg
    clip_frame_sheet(ffmpeg_bin, clips_dir, bp["shots"], qc_dir)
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
    _audio_profile(ep_dir, bp)  # before calling any stage provider
    _v52_scene_media(ep_dir, bp)  # validate all explicit scene bindings before sending media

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
