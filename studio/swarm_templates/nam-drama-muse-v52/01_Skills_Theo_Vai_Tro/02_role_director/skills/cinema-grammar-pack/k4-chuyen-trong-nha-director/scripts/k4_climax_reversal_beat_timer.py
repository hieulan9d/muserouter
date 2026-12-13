# -*- coding: utf-8 -*-
"""K4 Climax Reversal & Reconciliation Beat Timer (Siêu Kỹ Năng #61 — V23).

Công cụ căn nhịp thời gian khung hình (frame-accurate @ 24fps mặc định) cho
cao trào **Lật Kèo Hồi 4** & **Hóa Giải Hồi 5** của phim ngắn gia đình K4
(*Chuyện Trong Nhà / Mẹ Chồng Nàng Dâu — HTPM / AVPM*):

  1. Chuẩn hóa timeline từng cảnh theo `--fps` (mặc định 24fps): `start_s`, `end_s`,
     `start_frame`, `end_frame`, `duration_frames`, timecode `HH:MM:SS:FF` và
     mốc phần trăm tiến độ (`start_pct`, `end_pct`).
  2. Kiểm định & phân rã nhịp **Lật Kèo Hồi 4**:
     - Đan xen nhịp sóng giữa **cận mặt sững sờ / phản ứng / thu tang vật**
       (`CU`/`ECU`/`MCU`) với **cảnh Toàn `WS`/`MLS` di chuyển (`move` `walk`/`run`)
       bắt quả tang vật lý tại trận (`catch`)**.
     - Chặn lỗi thiếu cận mặt sững sờ, thiếu cảnh Toàn bắt quả tang vật lý,
       bắt quả tang không có di chuyển vật lý hoặc chuỗi ≥ 3 shot cùng cỡ
       không đan xen.
     - Gắn mốc nhịp Micro-SFX xúc giác (`0ms` trúng frame bắt quả tang/chấn động,
       `-110ms` tiếng gió lướt chuyển cỡ cảnh).
  3. Kiểm định tỷ lệ **25%–35% cảnh Toàn (`WS`/`MLS`/`EWS`/`LS`)** toàn tập.
  4. Kiểm định & căn nhịp **Hóa Giải Hồi 5 & Khóa Sản Phẩm (`SKU_REF`)**:
     - Hồi 5 bắt buộc đứng sau Hồi 4, có nhịp hạ nhiệt xin lỗi/bài học gia đình
       và **chỉ được lồng ghép sản phẩm sau mốc `70%` tổng thời lượng**.
     - Khóa cứng mã `SP_<TEN>_CUTOUT.png`, chặn tuyệt đối hộp trắng không nhãn,
       kiểm định câu thoại không khẳng định chữa bệnh.
  5. Kiểm định chuẩn Studio V23:
     - `0% Bling` cho nhãn hàng An Vượng Pharma (`AVPM`).
     - 5 Vùng Đen Cấm `9:16` (`1080×1920`, vùng trắng `X=54..884, Y=250..1545`).
     - Chuẩn đặt tên bàn giao `<YYMMDD> <Thương hiệu> <tên tiếng Việt> final.mp4`
       (dọc `9:16`) & `Ngang\\<YYMMDD> <Thương hiệu> <tên tiếng Việt> final.mp4`
       (ngang `16:9`).

Cách dùng (Python 3.11, UTF-8, thư viện chuẩn):
  python -X utf8 scripts/k4_climax_reversal_beat_timer.py --self-test
  python -X utf8 scripts/k4_climax_reversal_beat_timer.py ^
      --acts-json examples/sample_k4_episode.json --fps 24 ^
      --out-timed-json timed_beats.json
"""
from __future__ import annotations

import argparse
import contextlib
import copy
import datetime as _dt
import io
import json
import math
import os
import re
import sys
import tempfile
from pathlib import Path
from typing import Any

for _stream in (sys.stdout, sys.stderr):
    if _stream is not None and hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception:
            pass

VERSION = "V23"
SCHEMA_VERSION = "K4_CLIMAX_REVERSAL_BEAT_TIMER_V23"

DEFAULT_FPS = 24.0
PRODUCT_TAIL_RATIO = 0.70
WIDE_MIN_RATIO = 0.25
WIDE_MAX_RATIO = 0.35

ACT_NAMES = {
    1: "Hồi 1 — Hook & Mồi xung đột",
    2: "Hồi 2 — Gài bẫy / Giấu đồ",
    3: "Hồi 3 — Leo thang oan ức & Chỉ điểm",
    4: "Hồi 4 — Cao trào Lật Kèo / Bắt quả tang tại trận",
    5: "Hồi 5 — Hóa giải, Bài học & Lồng ghép sản phẩm (SKU_REF)",
}

SHOT_SIZES = {"EWS", "WS", "LS", "MLS", "MS", "MCU", "CU", "ECU", "OTS", "INSERT"}
WIDE_SHOTS = {"EWS", "WS", "LS", "MLS"}
CLOSEUP_SHOTS = {"CU", "ECU", "MCU"}
MOVE_MODES = {"walk", "run", "step", "bước", "chạy", "đi"}

SKU_RE = re.compile(r"^SP_[A-Za-z0-9][A-Za-z0-9_\-]*_CUTOUT\.png$")
DELIVERY_BASENAME_RE = re.compile(r"^\d{6}\s+[A-Za-z0-9À-ỹ\-_]+\s+.+\s+final\.mp4$")
SCREAMING_NAME_RE = re.compile(r"^[A-Z0-9_]+(?:_FINAL)?\.mp4$")

# 5 Vùng Đen Cấm 9:16 (Canvas 1080x1920)
CANVAS_W = 1080
CANVAS_H = 1920
SAFE_X_MIN = 54
SAFE_X_MAX_LOWER = 884
SAFE_X_MAX_UPPER = 1024
SAFE_Y_MIN = 250
SAFE_Y_MAX = 1545
LOWER_HALF_Y = 860

AVPM_BLING_PATTERNS = (
    re.compile(r"\bbling\b", re.IGNORECASE),
    re.compile(r"\bglitter\b", re.IGNORECASE),
    re.compile(r"\bsparkle_burst\b", re.IGNORECASE),
    re.compile(r"\bgold_bling\b", re.IGNORECASE),
    re.compile(r"kim\s+tuyến", re.IGNORECASE),
    re.compile(r"bling\s*text", re.IGNORECASE),
)

WHITE_BOX_PHRASES = (
    "hộp trắng",
    "hop trang",
    "hộp trơn",
    "hop tron",
    "hộp không nhãn",
    "hop khong nhan",
    "hộp trống chữ",
    "hop trong chu",
    "hộp giả",
    "hop gia",
    "hộp rỗng",
    "lọ trắng",
    "lo trang",
    "chai trắng",
    "chai trang",
    "white box",
    "blank box",
    "unlabeled box",
    "unlabelled box",
    "plain box",
    "dummy box",
    "placeholder box",
    "no-label box",
)

MEDICAL_CLAIM_PATTERNS = (
    re.compile(r"chữa\s+(?:khỏi|dứt|bệnh)", re.IGNORECASE),
    re.compile(r"trị\s+dứt\s+điểm", re.IGNORECASE),
    re.compile(r"đặc\s+trị", re.IGNORECASE),
    re.compile(r"cam\s+kết\s+khỏi\s+100%", re.IGNORECASE),
    re.compile(r"thần\s+dược", re.IGNORECASE),
)

STUNNED_CUES = (
    "sững sờ",
    "bàng hoàng",
    "chột dạ",
    "tái mặt",
    "đứng hình",
    "ngỡ ngàng",
    "giật mình",
    "lắp bắp",
    "hoảng hốt",
    "thất thần",
    "stunned",
    "shocked",
    "speechless",
    "frozen",
)


# --------------------------------------------------------------------------------------
# Tiện ích chuẩn hóa, thời gian khung hình & kiểm định quy chuẩn Studio V23
# --------------------------------------------------------------------------------------
def _norm(text: Any) -> str:
    return re.sub(r"\s+", " ", str(text or "").strip().lower())


def _frames_to_tc(frame_idx: int, fps: float) -> str:
    nom = max(1, round(fps))
    total_sec, ff = divmod(max(0, int(frame_idx)), nom)
    hh, rem = divmod(total_sec, 3600)
    mm, ss = divmod(rem, 60)
    return f"{hh:02d}:{mm:02d}:{ss:02d}:{ff:02d}"


def detect_brand(ep: dict[str, Any], cli_brand: str | None = None) -> str:
    raw = str(cli_brand or ep.get("brand") or "").strip()
    if raw:
        up = raw.upper().replace("-", "_").replace(" ", "_")
        if "AVPM" in up or "AN_VUONG" in up or "AN_VƯỢNG" in up:
            return "AVPM"
        if "HTPM" in up or "HANG_THU" in up or "HẰNG_THU" in up:
            return "HTPM"
        if "VH" in up or "VIET_HAN" in up or "VIỆT_HÀN" in up:
            return "VH-TT"
        return raw.strip()
    hay = " ".join(str(ep.get(k) or "") for k in ("sku_ref", "episode_id", "title")).upper()
    if "AVPM" in hay or "AN VƯỢNG" in hay or "AN VUONG" in hay:
        return "AVPM"
    if "VH_TT" in hay or "VIỆT HÀN" in hay or "VIET HAN" in hay:
        return "VH-TT"
    return "HTPM"


def resolve_date_yymmdd(ep: dict[str, Any], cli_date: str | None = None) -> str:
    val = str(cli_date or ep.get("date_yymmdd") or "").strip()
    if re.fullmatch(r"\d{6}", val):
        return val
    return _dt.datetime.now().strftime("%y%m%d")


def _clean_title_for_filename(title: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|]+', " ", str(title or "").strip())
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned or "Tập K4"


def build_delivery_spec(ep: dict[str, Any], brand: str, date_yymmdd: str) -> dict[str, Any]:
    title = _clean_title_for_filename(str(ep.get("title") or ep.get("episode_id") or "Tập K4"))
    vert = f"{date_yymmdd} {brand} {title} final.mp4"
    horiz = f"Ngang\\{vert}"
    return {
        "date_yymmdd": date_yymmdd,
        "brand": brand,
        "vietnamese_title": title,
        "vertical_9x16_filename": vert,
        "horizontal_16x9_relative_path": horiz,
        "safe_zone_9x16": {
            "canvas_width": CANVAS_W,
            "canvas_height": CANVAS_H,
            "safe_x_min": SAFE_X_MIN,
            "safe_x_max": SAFE_X_MAX_LOWER,
            "safe_y_min": SAFE_Y_MIN,
            "safe_y_max": SAFE_Y_MAX,
            "lower_half_y_threshold": LOWER_HALF_Y,
            "upper_right_x_max": SAFE_X_MAX_UPPER,
            "recommended_capcut_transform_x_lower": 0.0,
        },
        "avpm_zero_bling_active": brand == "AVPM",
    }


def validate_delivery_filename(path_str: str, aspect: str = "9:16") -> list[tuple[str, str]]:
    """Kiểm định chuẩn tên <YYMMDD> <Thương hiệu> <tên tiếng Việt> final.mp4 & Ngang\\."""
    issues: list[tuple[str, str]] = []
    norm_path = str(path_str or "").strip().replace("/", "\\")
    if not norm_path:
        return [("DELIVERY_NAMING_INVALID", "Đường dẫn file bàn giao bị rỗng.")]
    parts = [p for p in norm_path.split("\\") if p]
    base = parts[-1]
    if SCREAMING_NAME_RE.match(base):
        issues.append((
            "DELIVERY_NAMING_INVALID",
            f"Cấm đặt tên IN_HOA_GACH_DUOI ({base!r}); phải dùng '<YYMMDD> <Thương hiệu> <tên tiếng Việt> final.mp4'.",
        ))
    elif not DELIVERY_BASENAME_RE.match(base):
        issues.append((
            "DELIVERY_NAMING_INVALID",
            f"Tên file {base!r} chưa đúng mẫu '<YYMMDD> <Thương hiệu> <tên tiếng Việt> final.mp4'.",
        ))
    if aspect == "16:9":
        parent = parts[-2] if len(parts) >= 2 else ""
        if parent.lower() != "ngang":
            issues.append((
                "HORIZONTAL_DIR_INVALID",
                f"Bản ngang 16:9 ({norm_path!r}) bắt buộc nằm trong thư mục con 'Ngang\\'.",
            ))
    return issues


def validate_safe_zone_9x16_box(box: dict[str, Any]) -> list[tuple[str, str]]:
    """Kiểm định khung chữ/overlay 9:16 (1080x1920) chống chạm 5 Vùng Đen Cấm."""
    issues: list[tuple[str, str]] = []
    if "transform_y" in box or "transform_x" in box:
        ty = float(box.get("transform_y", 0.0))
        tx = float(box.get("transform_x", 0.0))
        width_px = float(box.get("width_px", 680.0))
        if ty > 0.74:
            issues.append(("SAFEZONE_9X16_TOP_BLACKOUT", f"CapCut transform_y={ty:.2f} > +0.74 lọt Vùng Đen Đỉnh (Y=0..248px)."))
        if ty < -0.61:
            issues.append(("SAFEZONE_9X16_BOTTOM_BLACKOUT", f"CapCut transform_y={ty:.2f} < -0.61 lọt Vùng Đen Đáy (Y=1548..1920px)."))
        if ty <= 0.10:
            center_x = 540.0 + tx * 540.0
            left_x = center_x - width_px / 2.0
            right_x = center_x + width_px / 2.0
            if left_x < SAFE_X_MIN:
                issues.append(("SAFEZONE_9X16_LEFT_MARGIN", f"Mép trái CapCut={left_x:.0f}px < {SAFE_X_MIN}px."))
            if right_x > SAFE_X_MAX_LOWER:
                issues.append(("SAFEZONE_9X16_RIGHT_BUTTON_COL", f"Mép phải CapCut={right_x:.0f}px > {SAFE_X_MAX_LOWER}px chạm Cột nút Phải-Dưới."))
        return issues

    x = float(box.get("x", 0.0))
    y = float(box.get("y", 0.0))
    w = float(box.get("width", box.get("w", 0.0)))
    h = float(box.get("height", box.get("h", 0.0)))
    if x < SAFE_X_MIN:
        issues.append(("SAFEZONE_9X16_LEFT_MARGIN", f"x={x:.0f} < {SAFE_X_MIN}px chạm Lề Trái (0..52px)."))
    if y < SAFE_Y_MIN:
        issues.append(("SAFEZONE_9X16_TOP_BLACKOUT", f"y={y:.0f} < {SAFE_Y_MIN}px chạm Đỉnh (0..248px)."))
    if y + h > SAFE_Y_MAX:
        issues.append(("SAFEZONE_9X16_BOTTOM_BLACKOUT", f"y+h={y+h:.0f} > {SAFE_Y_MAX}px chạm Đáy (1548..1920px)."))
    if y + h > LOWER_HALF_Y and x + w > SAFE_X_MAX_LOWER:
        issues.append((
            "SAFEZONE_9X16_RIGHT_BUTTON_COL",
            f"Nửa dưới (y+h={y+h:.0f}>860) có x+w={x+w:.0f} > {SAFE_X_MAX_LOWER}px chạm Cột nút Phải-Dưới (886..1080px).",
        ))
    elif y < LOWER_HALF_Y and x + w > SAFE_X_MAX_UPPER:
        issues.append((
            "SAFEZONE_9X16_RIGHT_MARGIN",
            f"Nửa trên có x+w={x+w:.0f} > {SAFE_X_MAX_UPPER}px chạm Lề Phải (1026..1080px).",
        ))
    return issues


def clamp_box_to_safe_zone_9x16(
    x: int = 80, y: int = 1320, width: int = 760, height: int = 140
) -> dict[str, int]:
    """Kẹp tọa độ hộp đồ họa nằm trọn trong Vùng Trắng X=54..884, Y=250..1545."""
    w = max(40, min(width, SAFE_X_MAX_LOWER - SAFE_X_MIN))
    h = max(30, min(height, SAFE_Y_MAX - SAFE_Y_MIN))
    cx = max(SAFE_X_MIN, min(x, SAFE_X_MAX_LOWER - w))
    cy = max(SAFE_Y_MIN, min(y, SAFE_Y_MAX - h))
    return {"x": cx, "y": cy, "width": w, "height": h}


# --------------------------------------------------------------------------------------
# Chuẩn hóa cấu trúc Acts / Scenes đầu vào (--acts-json)
# --------------------------------------------------------------------------------------
def _normalize_acts_payload(raw: Any) -> dict[str, Any]:
    """Chấp nhận cả Episode JSON (`scenes`), Acts-grouped JSON (`acts`), hoặc mảng cảnh."""
    if isinstance(raw, list):
        return {"title": "Tập K4", "episode_id": "K4_EP", "scenes": list(raw)}
    if not isinstance(raw, dict):
        raise ValueError("Dữ liệu JSON đầu vào phải là object hoặc array các cảnh.")

    ep = copy.deepcopy(raw)
    if ep.get("scenes"):
        return ep

    scenes: list[dict[str, Any]] = []
    acts_node = ep.get("acts")
    if isinstance(acts_node, list):
        for idx, act_block in enumerate(acts_node, start=1):
            if not isinstance(act_block, dict):
                continue
            act_num = act_block.get("act", idx)
            for sc in act_block.get("scenes") or act_block.get("beats") or []:
                sc_copy = copy.deepcopy(sc)
                sc_copy.setdefault("act", act_num)
                scenes.append(sc_copy)
    elif isinstance(acts_node, dict):
        for act_key, act_val in acts_node.items():
            try:
                act_num = int(re.sub(r"\D+", "", str(act_key)) or 0)
            except ValueError:
                act_num = 0
            block_scenes = act_val.get("scenes") if isinstance(act_val, dict) else act_val
            if isinstance(block_scenes, list):
                for sc in block_scenes:
                    sc_copy = copy.deepcopy(sc)
                    if act_num:
                        sc_copy.setdefault("act", act_num)
                    scenes.append(sc_copy)
    ep["scenes"] = scenes
    return ep


class BeatTimerReport:
    def __init__(self) -> None:
        self.errors: list[dict[str, str]] = []
        self.warnings: list[dict[str, str]] = []

    def err(self, code: str, scene: str, msg: str) -> None:
        self.errors.append({"code": code, "scene": scene, "msg": msg})

    def warn(self, code: str, scene: str, msg: str) -> None:
        self.warnings.append({"code": code, "scene": scene, "msg": msg})

    @property
    def ok(self) -> bool:
        return not self.errors

    def codes(self) -> set[str]:
        return {e["code"] for e in self.errors}


def _find_white_box_phrase(text: str) -> str | None:
    low = f" {_norm(text)} "
    for phrase in WHITE_BOX_PHRASES:
        if phrase in low:
            return phrase
    return None


def _check_avpm_bling(ep: dict[str, Any], brand: str, rep: BeatTimerReport) -> int:
    if brand != "AVPM":
        return 0
    blocked = 0

    def _scan(val: Any, sid: str, field_name: str) -> None:
        nonlocal blocked
        if isinstance(val, str):
            for pat in AVPM_BLING_PATTERNS:
                if pat.search(val):
                    rep.err(
                        "AVPM_BLING_FORBIDDEN",
                        sid,
                        f"Nhãn hàng AVPM bắt buộc 0% Bling; phát hiện {pat.pattern!r} trong {field_name}={val!r}.",
                    )
                    blocked += 1
                    break
        elif isinstance(val, list):
            for item in val:
                _scan(item, sid, field_name)
        elif isinstance(val, dict):
            for k, v in val.items():
                _scan(v, sid, f"{field_name}.{k}")

    for key in ("style", "visual_style", "effects", "overlays"):
        if key in ep:
            _scan(ep[key], "-", key)
    for sc in ep.get("scenes") or []:
        sid = str(sc.get("id", "?"))
        for key in ("style", "effects", "overlays", "action", "prompt", "flow_prompt", "product"):
            if key in sc:
                _scan(sc[key], sid, key)
    return blocked


def _has_stunned_cue(sc: dict[str, Any]) -> bool:
    hay = " ".join(
        str(sc.get(k) or "")
        for k in ("emotion", "expression", "action", "beat_description", "beat_type", "blocking")
    )
    n_hay = _norm(hay)
    return any(cue in n_hay for cue in STUNNED_CUES)


def _scene_has_physical_move(sc: dict[str, Any], rep: BeatTimerReport, sid: str) -> tuple[bool, list[str]]:
    move_actors: list[str] = []
    for ev in sc.get("events") or []:
        if ev.get("type") == "move":
            mode = _norm(ev.get("mode"))
            actor = str(ev.get("actor") or "")
            if mode not in MOVE_MODES:
                rep.err(
                    "CAUSAL_MOVE_MODE",
                    sid,
                    f"Di chuyển của {actor or '?'} phải ghi rõ walk/run (bước/chạy), nhận {mode!r}.",
                )
            elif ev.get("to"):
                move_actors.append(actor or "actor")
    return bool(move_actors), move_actors


# --------------------------------------------------------------------------------------
# Bộ Căn Nhịp Cao Trào Lật Kèo Hồi 4 & Hóa Giải Hồi 5 (V23)
# --------------------------------------------------------------------------------------
def time_climax_reversal_and_reconciliation(
    raw_payload: Any,
    *,
    fps: float = DEFAULT_FPS,
    brand: str | None = None,
    date_yymmdd: str | None = None,
) -> dict[str, Any]:
    """Căn nhịp khung hình cho toàn tập K4, trọng tâm Lật Kèo Hồi 4 & Hóa Giải Hồi 5."""
    if fps <= 0:
        raise ValueError(f"fps phải > 0, nhận {fps!r}")

    ep = _normalize_acts_payload(raw_payload)
    rep = BeatTimerReport()
    resolved_brand = detect_brand(ep, brand)
    resolved_date = resolve_date_yymmdd(ep, date_yymmdd)
    delivery_spec = build_delivery_spec(ep, resolved_brand, resolved_date)

    scenes = ep.get("scenes") or []
    if not scenes:
        rep.err("NO_SCENES", "-", "Tệp JSON đầu vào không có cảnh nào.")

    # Kiểm tra SKU_REF cấp tập
    ep_sku = str(ep.get("sku_ref") or "").strip()
    sku_valid = bool(ep_sku and SKU_RE.match(os.path.basename(ep_sku)))
    if not ep_sku:
        rep.err("EPISODE_SKU_MISSING", "-", "Tập K4 bắt buộc khai báo sku_ref dạng SP_<TEN>_CUTOUT.png.")
    elif not sku_valid:
        rep.err("PRODUCT_SKU_FORMAT", "-", f"sku_ref {ep_sku!r} không đúng định dạng SP_<TEN>_CUTOUT.png.")

    ep_sku_path = ep.get("sku_ref_path")
    if ep_sku_path and not os.path.isfile(str(ep_sku_path)):
        rep.warn("SKU_FILE_NOT_FOUND", "-", f"Không tìm thấy tệp ảnh sản phẩm thật: {ep_sku_path}")

    # Kiểm tra tên bàn giao nếu có khai báo delivery_files
    delivery_files = ep.get("delivery_files")
    if isinstance(delivery_files, dict):
        if "vertical_9x16" in delivery_files:
            for code, msg in validate_delivery_filename(str(delivery_files["vertical_9x16"]), "9:16"):
                rep.err(code, "-", msg)
        if "horizontal_16x9" in delivery_files:
            for code, msg in validate_delivery_filename(str(delivery_files["horizontal_16x9"]), "16:9"):
                rep.err(code, "-", msg)

    # Kiểm tra AVPM 0% Bling & Vùng an toàn 9:16 cấp tập
    avpm_bling_blocked = _check_avpm_bling(ep, resolved_brand, rep)
    safezone_violations = 0
    for box in ep.get("overlays") or []:
        if isinstance(box, dict) and any(k in box for k in ("x", "y", "transform_x", "transform_y")):
            for code, msg in validate_safe_zone_9x16_box(box):
                rep.err(code, "-", msg)
                safezone_violations += 1

    # Bước 1: Định chuẩn từng cảnh & tích lũy khung hình theo fps
    timed_beats: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    acts_present: set[int] = set()
    last_act = 0
    wide_count = 0
    wide_frames_total = 0
    cursor_frame = 0

    for idx, sc in enumerate(scenes, start=1):
        sid = str(sc.get("id") or f"K4_S{idx:02d}")
        if sid in seen_ids:
            rep.err("DUPLICATE_SCENE_ID", sid, "Trùng mã cảnh.")
        seen_ids.add(sid)

        act = sc.get("act")
        if act not in ACT_NAMES:
            rep.err("ACT_INVALID", sid, f"act phải là 1..5, nhận {act!r}.")
        else:
            if act < last_act:
                rep.err("ACT_ORDER_INVALID", sid, f"Hồi {act} xuất hiện sau Hồi {last_act} (đảo thứ tự hồi).")
            last_act = max(last_act, act)
            acts_present.add(act)

        shot_size = str(sc.get("shot_size", "")).upper().strip()
        if shot_size not in SHOT_SIZES:
            rep.err("SHOT_SIZE_UNKNOWN", sid, f"shot_size {shot_size!r} không hợp lệ.")
        is_wide = shot_size in WIDE_SHOTS
        is_closeup = shot_size in CLOSEUP_SHOTS

        raw_dur = sc.get("duration_s")
        if raw_dur is None and sc.get("duration_frames") is not None:
            raw_dur = float(sc["duration_frames"]) / fps
        if not isinstance(raw_dur, (int, float)) or raw_dur <= 0 or raw_dur > 15:
            rep.err("DURATION_RANGE", sid, f"duration_s phải > 0 và <= 15s (giới hạn Flow), nhận {raw_dur!r}.")
            dur_s = 1.0
        else:
            dur_s = float(raw_dur)
            if dur_s < 1.0 and not sc.get("subbeat"):
                rep.err("DURATION_RANGE", sid, f"duration_s={dur_s}s < 1s; đặt >= 1s cho Flow hoặc đánh dấu subbeat=true.")

        dur_frames = max(1, round(dur_s * fps))
        snapped_dur_s = round(dur_frames / fps, 4)
        start_frame = cursor_frame
        end_frame = start_frame + dur_frames
        cursor_frame = end_frame

        if is_wide:
            wide_count += 1
            wide_frames_total += dur_frames

        # Kiểm tra Safe Zone 9:16 trên từng cảnh
        for key in ("overlays", "text_overlays", "subtitles", "captions"):
            for box in sc.get(key) or []:
                if isinstance(box, dict) and any(k in box for k in ("x", "y", "transform_x", "transform_y")):
                    for code, msg in validate_safe_zone_9x16_box(box):
                        rep.err(code, sid, msg)
                        safezone_violations += 1

        # Kiểm tra mặt bàn trống / hộp trắng
        for tp in sc.get("table_props") or []:
            wb = _find_white_box_phrase(str(tp))
            if wb:
                rep.err("WHITE_BOX_NO_SKU", sid, f"table_props chứa '{wb}' không có SKU_REF.")

        has_move, move_actors = _scene_has_physical_move(sc, rep, sid)
        ev_types = [str(ev.get("type") or "") for ev in (sc.get("events") or []) if ev.get("type")]

        timed_beats.append({
            "index": idx,
            "scene_id": sid,
            "act": act,
            "setting": str(sc.get("setting") or ""),
            "shot_size": shot_size,
            "is_wide_shot": is_wide,
            "is_closeup_shot": is_closeup,
            "has_physical_move": has_move,
            "move_actors": move_actors,
            "event_types": ev_types,
            "stunned_cue_detected": _has_stunned_cue(sc),
            "start_s": round(start_frame / fps, 4),
            "end_s": round(end_frame / fps, 4),
            "duration_s": snapped_dur_s,
            "requested_duration_s": dur_s,
            "flow_seconds": min(15, max(1, math.ceil(snapped_dur_s))),
            "start_frame": start_frame,
            "end_frame": end_frame,
            "duration_frames": dur_frames,
            "start_tc": _frames_to_tc(start_frame, fps),
            "end_tc": _frames_to_tc(end_frame, fps),
            "product_raw": sc.get("product"),
            "dialogue": sc.get("dialogue") or [],
            "action": str(sc.get("action") or ""),
            "recommended_safezone_9x16_box": clamp_box_to_safe_zone_9x16(),
        })

    total_frames = cursor_frame
    total_duration_s = round(total_frames / fps, 4) if total_frames else 0.0
    threshold_70_s = round(total_duration_s * PRODUCT_TAIL_RATIO, 4)
    threshold_70_frame = round(total_frames * PRODUCT_TAIL_RATIO)

    # Gán phần trăm tiến độ & đánh dấu ngưỡng 70%
    for b in timed_beats:
        if total_frames > 0:
            b["start_pct"] = round(b["start_frame"] / total_frames * 100, 2)
            b["end_pct"] = round(b["end_frame"] / total_frames * 100, 2)
        else:
            b["start_pct"] = 0.0
            b["end_pct"] = 0.0
        b["after_70_pct_threshold"] = (b["start_frame"] / total_frames >= PRODUCT_TAIL_RATIO - 1e-9) if total_frames else False

    # Kiểm tra đủ hồi (bắt buộc Hồi 4 & Hồi 5; cảnh báo nhẹ nếu thiếu hồi 1..3 ở bản cắt lẻ)
    if 4 not in acts_present:
        rep.err("ACT4_MISSING", "-", "Thiếu Hồi 4 (Cao trào Lật Kèo / Bắt quả tang tại trận).")
    if 5 not in acts_present:
        rep.err("ACT5_MISSING", "-", "Thiếu Hồi 5 (Hóa giải, Bài học & Lồng ghép sản phẩm).")
    for earlier_act in (1, 2, 3):
        if earlier_act not in acts_present:
            rep.warn("EARLIER_ACT_MISSING", "-", f"Thiếu {ACT_NAMES[earlier_act]} trong đầu vào.")

    # Bước 2: Kiểm tra tỷ lệ 25%-35% Cảnh Toàn (WS/MLS/EWS/LS)
    wide_ratio = (wide_count / len(timed_beats)) if timed_beats else 0.0
    wide_ratio_pct = round(wide_ratio * 100, 1)
    wide_duration_pct = round((wide_frames_total / total_frames) * 100, 1) if total_frames else 0.0
    wide_ratio_ok = bool(timed_beats) and (WIDE_MIN_RATIO - 1e-9 <= wide_ratio <= WIDE_MAX_RATIO + 1e-9)
    if timed_beats and not wide_ratio_ok:
        rep.err(
            "WS_MLS_RATIO_OUT_OF_RANGE",
            "-",
            f"Cảnh Toàn/Trung-Toàn (WS/MLS) = {wide_count}/{len(timed_beats)} ({wide_ratio_pct}%), bắt buộc 25%–35%.",
        )

    # Kiểm tra nhịp sóng (Wave Pacing): không quá 3 cảnh liên tiếp cùng thời lượng
    dur_run, prev_dur = 1, None
    for b in timed_beats:
        d = b["duration_frames"]
        dur_run = dur_run + 1 if d == prev_dur else 1
        prev_dur = d
        if dur_run > 3:
            rep.warn("WAVE_PACING_MONOTONE", b["scene_id"], "Quá 3 cảnh liên tiếp có cùng thời lượng.")

    # Bước 3: Phân tích & Kiểm định Cao Trào Lật Kèo Hồi 4
    act4_beats = [b for b in timed_beats if b["act"] == 4]
    act4_wide_physical_catch: list[str] = []
    act4_stunned_closeups: list[str] = []
    act4_has_catch = False
    act4_has_physical_move_before_or_at_catch = False
    act4_intercut_transitions = 0
    reversal_catch_s: float | None = None
    reversal_catch_frame: int | None = None
    recover_s: float | None = None
    recover_frame: int | None = None

    if act4_beats:
        seen_move_in_act4 = False
        prev_band: str | None = None
        cu_streak = 0
        wide_streak = 0

        for b in act4_beats:
            sid = b["scene_id"]
            if b["has_physical_move"]:
                seen_move_in_act4 = True
            has_catch_ev = "catch" in b["event_types"]
            has_recover_ev = "recover" in b["event_types"]

            if has_catch_ev:
                act4_has_catch = True
                if seen_move_in_act4:
                    act4_has_physical_move_before_or_at_catch = True
                if reversal_catch_s is None:
                    reversal_catch_s = b["start_s"]
                    reversal_catch_frame = b["start_frame"]

            if has_recover_ev and recover_s is None:
                recover_s = b["start_s"]
                recover_frame = b["start_frame"]

            if b["is_wide_shot"]:
                wide_streak += 1
                cu_streak = 0
                if wide_streak >= 3:
                    rep.err(
                        "ACT4_WIDE_STREAK_NO_INTERCUT",
                        sid,
                        f"Hồi 4 có {wide_streak} cảnh Toàn (WS/MLS) liên tiếp không đan xen cận mặt sững sờ.",
                    )
                if b["has_physical_move"] or has_catch_ev:
                    act4_wide_physical_catch.append(sid)
                band = "WIDE"
            elif b["is_closeup_shot"]:
                cu_streak += 1
                wide_streak = 0
                act4_stunned_closeups.append(sid)
                if cu_streak >= 3:
                    rep.err(
                        "ACT4_CLOSEUP_STREAK_NO_INTERCUT",
                        sid,
                        f"Hồi 4 có {cu_streak} cảnh cận (CU/ECU/MCU) liên tiếp không đan xen cảnh Toàn/Trung.",
                    )
                if b["duration_s"] > 5.0:
                    rep.warn(
                        "ACT4_STUNNED_CLOSEUP_TOO_LONG",
                        sid,
                        f"Cận mặt Hồi 4 dài {b['duration_s']}s (> 5s) dễ làm chùng nhịp lật kèo; khuyến nghị 1.2s–3.0s.",
                    )
                band = "CLOSE"
            else:
                cu_streak = 0
                wide_streak = 0
                band = "MEDIUM"

            if prev_band is not None and band != prev_band:
                act4_intercut_transitions += 1
            prev_band = band

            # Gắn vai trò nhịp & gợi ý SFX cho từng beat Hồi 4
            if b["is_wide_shot"] and has_catch_ev:
                b["beat_role"] = "ACT4_PHYSICAL_CATCH_WIDE"
                b["audio_sfx_cues"] = [
                    {"sfx": "Airy Whoosh", "offset_ms": -110, "frame": max(0, b["start_frame"] - round(0.11 * fps))},
                    {"sfx": "Tactile Impact/Pop", "offset_ms": 0, "frame": b["start_frame"]},
                ]
            elif b["is_closeup_shot"] and has_recover_ev:
                b["beat_role"] = "ACT4_EVIDENCE_RECOVER_CU"
                b["audio_sfx_cues"] = [
                    {"sfx": "Card Riffle / Cloth Grab", "offset_ms": 0, "frame": b["start_frame"]},
                ]
            elif b["is_closeup_shot"]:
                b["beat_role"] = "ACT4_STUNNED_CLOSEUP"
                b["audio_sfx_cues"] = [
                    {"sfx": "Soft Tension Ping", "offset_ms": 0, "frame": b["start_frame"]},
                ]
            elif b["has_physical_move"]:
                b["beat_role"] = "ACT4_APPROACH_MOVE"
                b["audio_sfx_cues"] = [
                    {"sfx": "Footstep / Airy Whoosh", "offset_ms": -110, "frame": max(0, b["start_frame"] - round(0.11 * fps))},
                ]
            else:
                b["beat_role"] = "ACT4_CONFRONTATION"
                b["audio_sfx_cues"] = []

        if not act4_wide_physical_catch:
            rep.err(
                "ACT4_MISSING_WIDE_PHYSICAL_CATCH",
                act4_beats[0]["scene_id"],
                "Hồi 4 bắt buộc có ít nhất 1 cảnh Toàn (WS/MLS) thể hiện di chuyển bắt quả tang vật lý.",
            )
        if act4_has_catch and not act4_has_physical_move_before_or_at_catch:
            rep.err(
                "ACT4_CATCH_WITHOUT_PHYSICAL_MOVE",
                act4_beats[0]["scene_id"],
                "Sự kiện bắt quả tang (catch) ở Hồi 4 thiếu cảnh/hành động di chuyển vật lý (move walk/run) tới chỗ giấu.",
            )
        if not act4_stunned_closeups:
            rep.err(
                "ACT4_MISSING_STUNNED_CLOSEUP",
                act4_beats[-1]["scene_id"],
                "Hồi 4 bắt buộc có ít nhất 1 cảnh cận mặt sững sờ / thu tang vật (CU/ECU/MCU) đan xen với cảnh Toàn.",
            )
        if len(act4_beats) >= 2 and act4_intercut_transitions == 0:
            rep.err(
                "ACT4_NO_INTERCUT_RHYTHM",
                act4_beats[0]["scene_id"],
                "Hồi 4 không có nhịp đan xen chuyển cỡ cảnh giữa cảnh Toàn di chuyển bắt quả tang và cận mặt.",
            )

    # Bước 4: Phân tích & Kiểm định Hóa Giải Hồi 5 & Khóa Sản Phẩm Sau Mốc 70%
    act5_beats = [b for b in timed_beats if b["act"] == 5]
    product_entries: list[dict[str, Any]] = []
    act5_valid_product_scenes: list[str] = []
    earliest_product_pct: float | None = None
    all_products_after_70 = True

    for b in timed_beats:
        sid = b["scene_id"]
        act = b["act"]
        if act in (1, 2, 3):
            b["beat_role"] = (
                "ACT1_HOOK_CONFLICT" if act == 1 else (
                    "ACT2_TRAP_HIDE" if act == 2 else "ACT3_ESCALATION_TIPOFF"
                )
            )
            b["audio_sfx_cues"] = []
        elif act == 5:
            b["beat_role"] = "ACT5_RECONCILE_WARM"
            b["audio_sfx_cues"] = []

        # Kiểm tra câu thoại Hồi 5 không mang từ cấm chữa bệnh
        if act == 5:
            for dline in b["dialogue"]:
                txt = str(dline.get("text") or "")
                for pat in MEDICAL_CLAIM_PATTERNS:
                    if pat.search(txt):
                        rep.err(
                            "ACT5_MEDICAL_CLAIM_FORBIDDEN",
                            sid,
                            f"Thoại Hồi 5 chứa cụm khẳng định chữa bệnh cấm ({pat.pattern!r}): {txt!r}.",
                        )
                        break

        prod = b.pop("product_raw", None)
        if prod is not None:
            if not isinstance(prod, dict):
                rep.err("PRODUCT_INVALID_SPEC", sid, "Trường product phải là object chứa sku_ref & placement.")
                continue
            prod_sku = str(prod.get("sku_ref") or "").strip()
            prod_place = str(prod.get("placement") or "").strip()
            offset_s = float(prod.get("offset_s") or 0.0)
            appear_s = round(b["start_s"] + max(0.0, offset_s), 4)
            appear_frame = b["start_frame"] + round(max(0.0, offset_s) * fps)
            appear_pct = round((appear_frame / total_frames) * 100, 2) if total_frames else 0.0

            if earliest_product_pct is None or appear_pct < earliest_product_pct:
                earliest_product_pct = appear_pct

            wb_place = _find_white_box_phrase(prod_place)
            if wb_place:
                rep.err("WHITE_BOX_NO_SKU", sid, f"Mô tả sản phẩm chứa '{wb_place}' — cấm hộp trắng, phải dùng {ep_sku or 'SP_*_CUTOUT.png'}.")

            if act != 5:
                rep.err("PRODUCT_OUTSIDE_ACT5", sid, f"Sản phẩm chỉ được xuất hiện ở Hồi 5 (hiện đang ở Hồi {act}).")

            after_70_ok = total_frames > 0 and (appear_frame / total_frames >= PRODUCT_TAIL_RATIO - 1e-9)
            if not after_70_ok:
                all_products_after_70 = False
                rep.err(
                    "PRODUCT_BEFORE_70_PCT",
                    sid,
                    f"Sản phẩm xuất hiện tại {appear_s:.2f}s ({appear_pct:.1f}% thời lượng), bắt buộc sau mốc 70% ({threshold_70_s:.2f}s).",
                )

            sku_ok = False
            if not prod_sku:
                rep.err("PRODUCT_SKU_MISSING", sid, "Cảnh sản phẩm bắt buộc có sku_ref dạng SP_<TEN>_CUTOUT.png.")
            elif not SKU_RE.match(os.path.basename(prod_sku)):
                rep.err("PRODUCT_SKU_FORMAT", sid, f"sku_ref sản phẩm {prod_sku!r} không đúng mẫu SP_<TEN>_CUTOUT.png.")
            elif ep_sku and os.path.basename(prod_sku) != os.path.basename(ep_sku):
                rep.err("PRODUCT_SKU_MISMATCH", sid, f"sku_ref {prod_sku!r} không khớp SKU_REF tập ({ep_sku!r}).")
            else:
                sku_ok = True

            if act == 5 and after_70_ok and sku_ok:
                act5_valid_product_scenes.append(sid)
                b["beat_role"] = "ACT5_PRODUCT_SKU_REVEAL"
                b["audio_sfx_cues"] = [
                    {"sfx": "Warm Glass Ping", "offset_ms": 0, "frame": appear_frame},
                ]

            prod_info = {
                "scene_id": sid,
                "act": act,
                "sku_ref": prod_sku,
                "placement": prod_place,
                "appear_s": appear_s,
                "appear_frame": appear_frame,
                "appear_pct": appear_pct,
                "after_70_pct": after_70_ok,
                "recommended_label_hold_frames": round(1.25 * fps),
            }
            b["product"] = prod_info
            product_entries.append(prod_info)

    if 5 in acts_present and not act5_valid_product_scenes and not any(
        e["code"] in {"PRODUCT_BEFORE_70_PCT", "PRODUCT_SKU_MISSING", "PRODUCT_SKU_FORMAT", "PRODUCT_SKU_MISMATCH", "PRODUCT_OUTSIDE_ACT5"}
        for e in rep.errors
    ):
        rep.err("ACT5_MISSING_PRODUCT_SKU", "-", "Hồi 5 bắt buộc có cảnh lồng ghép sản phẩm có SKU_REF sau mốc 70% thời lượng.")

    # Tổng hợp theo từng Hồi (Act 1..5)
    act_breakdown: list[dict[str, Any]] = []
    for a in sorted(acts_present):
        grp = [b for b in timed_beats if b["act"] == a]
        a_start_f = grp[0]["start_frame"]
        a_end_f = grp[-1]["end_frame"]
        a_dur_f = a_end_f - a_start_f
        act_breakdown.append({
            "act": a,
            "name": ACT_NAMES.get(a, f"Hồi {a}"),
            "scene_count": len(grp),
            "scene_ids": [g["scene_id"] for g in grp],
            "shot_sizes": [g["shot_size"] for g in grp],
            "start_s": round(a_start_f / fps, 4),
            "end_s": round(a_end_f / fps, 4),
            "duration_s": round(a_dur_f / fps, 4),
            "start_frame": a_start_f,
            "end_frame": a_end_f,
            "duration_frames": a_dur_f,
            "start_pct": round(a_start_f / total_frames * 100, 1) if total_frames else 0.0,
            "end_pct": round(a_end_f / total_frames * 100, 1) if total_frames else 0.0,
        })

    act4_summary_block = next((x for x in act_breakdown if x["act"] == 4), None)
    act5_summary_block = next((x for x in act_breakdown if x["act"] == 5), None)
    act4_intercutting_valid = (
        bool(act4_beats)
        and bool(act4_wide_physical_catch)
        and bool(act4_stunned_closeups)
        and (len(act4_beats) == 1 or act4_intercut_transitions >= 1)
        and not any(e["code"].startswith("ACT4_") for e in rep.errors)
    )
    act5_product_ok = bool(act5_valid_product_scenes) and all_products_after_70

    return {
        "schema_version": SCHEMA_VERSION,
        "version": VERSION,
        "episode_id": str(ep.get("episode_id") or ""),
        "title": str(ep.get("title") or ""),
        "brand": resolved_brand,
        "fps": fps,
        "sku_ref": ep_sku,
        "sku_ref_valid": sku_valid,
        "ok": rep.ok,
        "summary": {
            "total_scenes": len(timed_beats),
            "total_duration_s": total_duration_s,
            "total_frames": total_frames,
            "fps": fps,
            "wide_shot_count": wide_count,
            "wide_shot_ratio_pct": wide_ratio_pct,
            "wide_shot_duration_pct": wide_duration_pct,
            "wide_ratio_in_spec": wide_ratio_ok,
            "threshold_70_pct_s": threshold_70_s,
            "threshold_70_pct_frame": threshold_70_frame,
            "act4_start_s": act4_summary_block["start_s"] if act4_summary_block else None,
            "act4_end_s": act4_summary_block["end_s"] if act4_summary_block else None,
            "act4_duration_s": act4_summary_block["duration_s"] if act4_summary_block else 0.0,
            "act4_frames": act4_summary_block["duration_frames"] if act4_summary_block else 0,
            "act4_intercutting_valid": act4_intercutting_valid,
            "act5_start_s": act5_summary_block["start_s"] if act5_summary_block else None,
            "act5_end_s": act5_summary_block["end_s"] if act5_summary_block else None,
            "act5_duration_s": act5_summary_block["duration_s"] if act5_summary_block else 0.0,
            "act5_frames": act5_summary_block["duration_frames"] if act5_summary_block else 0,
            "act5_earliest_product_pct": earliest_product_pct,
            "act5_product_after_70_pct_ok": act5_product_ok,
            "avpm_bling_blocked_count": avpm_bling_blocked,
            "safezone_9x16_violation_count": safezone_violations,
            "error_count": len(rep.errors),
            "warning_count": len(rep.warnings),
        },
        "delivery_spec": delivery_spec,
        "act_breakdown": act_breakdown,
        "climax_reversal_analysis": {
            "act4_scene_ids": [b["scene_id"] for b in act4_beats],
            "intercut_pattern": " -> ".join(f"{b['scene_id']}({b['shot_size']})" for b in act4_beats),
            "intercut_transitions": act4_intercut_transitions,
            "wide_physical_catch_scenes": act4_wide_physical_catch,
            "stunned_or_reaction_closeup_scenes": act4_stunned_closeups,
            "reversal_catch_s": reversal_catch_s,
            "reversal_catch_frame": reversal_catch_frame,
            "recover_s": recover_s,
            "recover_frame": recover_frame,
            "recommended_stunned_hold_frames": round(1.5 * fps),
            "micro_sfx_whoosh_lead_frames": -round(0.11 * fps),
        },
        "reconciliation_finale_analysis": {
            "act5_scene_ids": [b["scene_id"] for b in act5_beats],
            "threshold_70_pct_s": threshold_70_s,
            "threshold_70_pct_frame": threshold_70_frame,
            "valid_product_scenes": act5_valid_product_scenes,
            "product_entries": product_entries,
            "recommended_label_reveal_frames": round(1.25 * fps),
        },
        "timed_beats": timed_beats,
        "errors": rep.errors,
        "warnings": rep.warnings,
    }


def timed_beats_markdown(timed: dict[str, Any]) -> str:
    s = timed["summary"]
    d = timed["delivery_spec"]
    c = timed["climax_reversal_analysis"]
    lines = [
        f"# Nhịp Cao Trào Lật Kèo Hồi 4 & Hóa Giải Hồi 5 — {timed.get('title')} ({timed.get('episode_id')})",
        "",
        f"- Công cụ: `k4_climax_reversal_beat_timer.py` {VERSION} @ `{timed['fps']}fps` — {'ĐẠT ✅' if timed['ok'] else 'KHÔNG ĐẠT ❌'}",
        f"- Nhãn hàng: `{timed['brand']}` | `SKU_REF`: `{timed['sku_ref']}` | 0% Bling AVPM: `{d['avpm_zero_bling_active']}`",
        f"- Bàn giao `9:16`: `{d['vertical_9x16_filename']}` | `16:9`: `{d['horizontal_16x9_relative_path']}`",
        f"- Tổng thời lượng: `{s['total_duration_s']}s` (`{s['total_frames']}` frames) | WS/MLS: `{s['wide_shot_count']}/{s['total_scenes']}` = `{s['wide_shot_ratio_pct']}%`",
        f"- Mốc 70% mở khóa sản phẩm: `{s['threshold_70_pct_s']}s` (frame `{s['threshold_70_pct_frame']}`)",
        f"- Chuỗi đan xen Hồi 4: `{c['intercut_pattern'] or '-'}` ({c['intercut_transitions']} chuyển cỡ)",
        "",
        "| Beat | Hồi | Cỡ cảnh | Vai trò nhịp | Khung hình (`Start-End`) | Thời gian (`%`) | Ghi chú |",
        "| :-- | :--: | :--: | :-- | :--: | :--: | :-- |",
    ]
    for b in timed["timed_beats"]:
        note = b["product"]["sku_ref"] if "product" in b else (", ".join(b["event_types"]) or "-")
        lines.append(
            f"| `{b['scene_id']}` | {b['act']} | `{b['shot_size']}` | `{b['beat_role']}` | "
            f"`{b['start_frame']}–{b['end_frame']}` | `{b['start_s']:.2f}s–{b['end_s']:.2f}s` ({b['start_pct']}%) | {note} |"
        )
    if timed["errors"] or timed["warnings"]:
        lines += ["", "## Lỗi & Cảnh Báo"]
        for e in timed["errors"]:
            lines.append(f"- ❌ `{e['code']}` [{e['scene']}]: {e['msg']}")
        for w in timed["warnings"]:
            lines.append(f"- ⚠️ `{w['code']}` [{w['scene']}]: {w['msg']}")
    lines.append("")
    return "\n".join(lines)


def print_human_summary(timed: dict[str, Any]) -> None:
    s = timed["summary"]
    print(f"=== K4 Climax Reversal Beat Timer {VERSION} @ {timed['fps']}fps ===")
    print(
        f"Tập: {timed.get('title')} ({timed['brand']}) | {s['total_scenes']} cảnh | "
        f"{s['total_duration_s']}s ({s['total_frames']}f) | WS/MLS {s['wide_shot_ratio_pct']}%"
    )
    print(
        f"Hồi 4 Lật Kèo: {s['act4_start_s']}s..{s['act4_end_s']}s | "
        f"Mốc 70%: {s['threshold_70_pct_s']}s (f{s['threshold_70_pct_frame']}) | "
        f"Bàn giao 9:16: {timed['delivery_spec']['vertical_9x16_filename']}"
    )
    for e in timed["errors"]:
        print(f"  [LỖI] {e['code']:<32} {e['scene']:<8} {e['msg']}")
    for w in timed["warnings"]:
        print(f"  [CẢNH BÁO] {w['code']:<28} {w['scene']:<8} {w['msg']}")
    print("KẾT QUẢ:", "ĐẠT ✅" if timed["ok"] else f"KHÔNG ĐẠT ❌ ({s['error_count']} lỗi)")


# --------------------------------------------------------------------------------------
# Bộ Tự Kiểm Thử Nội Bộ (18 ca kiểm chứng thực tế)
# --------------------------------------------------------------------------------------
def _load_sample_episode() -> dict[str, Any]:
    skill_root = Path(__file__).resolve().parent.parent
    sample_path = skill_root / "examples" / "sample_k4_episode.json"
    if sample_path.is_file():
        return json.loads(sample_path.read_text(encoding="utf-8-sig"))
    return {
        "title": "Cuốn sổ đỏ trong tủ bếp",
        "episode_id": "K4_EP_SAMPLE",
        "sku_ref": "SP_HTPM_SAMPLE_CUTOUT.png",
        "scenes": [
            {"id": "K4_S01", "act": 1, "setting": "BO-1", "shot_size": "WS", "duration_s": 4, "events": []},
            {"id": "K4_S02", "act": 1, "setting": "BO-1", "shot_size": "CU", "duration_s": 3, "events": []},
            {"id": "K4_S03", "act": 2, "setting": "BO-1", "shot_size": "MS", "duration_s": 3,
             "events": [{"type": "move", "actor": "CH-3", "to": "tủ bếp", "mode": "walk"}]},
            {"id": "K4_S04", "act": 2, "setting": "BO-2", "shot_size": "MLS", "duration_s": 4,
             "events": [{"type": "hide", "actor": "CH-3", "item": "PR-1", "location": "tủ bếp"}]},
            {"id": "K4_S05", "act": 2, "setting": "BO-2", "shot_size": "MS", "duration_s": 3, "events": []},
            {"id": "K4_S06", "act": 3, "setting": "BO-1", "shot_size": "WS", "duration_s": 4, "events": []},
            {"id": "K4_S07", "act": 3, "setting": "BO-1", "shot_size": "MCU", "duration_s": 3, "events": []},
            {"id": "K4_S08", "act": 3, "setting": "BO-1", "shot_size": "CU", "duration_s": 2, "events": []},
            {"id": "K4_S09", "act": 4, "setting": "BO-2", "shot_size": "MS", "duration_s": 3,
             "events": [{"type": "move", "actor": "CH-3", "to": "tủ bếp", "mode": "walk"}]},
            {"id": "K4_S10", "act": 4, "setting": "BO-2", "shot_size": "WS", "duration_s": 4,
             "events": [
                 {"type": "move", "actor": "CH-1", "to": "tủ bếp", "mode": "walk"},
                 {"type": "catch", "actor": "CH-1", "target": "CH-3", "item": "PR-1"},
             ]},
            {"id": "K4_S11", "act": 4, "setting": "BO-2", "shot_size": "CU", "duration_s": 2,
             "events": [{"type": "recover", "actor": "CH-1", "item": "PR-1"}]},
            {"id": "K4_S12", "act": 5, "setting": "BO-1", "shot_size": "MS", "duration_s": 5,
             "product": {"sku_ref": "SP_HTPM_SAMPLE_CUTOUT.png", "placement": "CH-2 hai tay trao hộp cho CH-1"}},
        ],
    }


def run_self_test() -> int:
    failures: list[str] = []

    def check(name: str, cond: bool, detail: str = "") -> None:
        if not cond:
            failures.append(f"{name}: {detail}")
        print(f"  {'PASS' if cond else 'FAIL'}  {name}")

    base = _load_sample_episode()

    def mut(fn):  # noqa: ANN001
        ep = copy.deepcopy(base)
        fn(ep)
        return ep

    def _sc(ep: dict[str, Any], sid: str) -> dict[str, Any]:
        return next(s for s in ep["scenes"] if s["id"] == sid)

    # TC01: Tập mẫu chuẩn K4 ở 24fps qua sạch 100%, đúng mốc khung hình & 70%
    r01 = time_climax_reversal_and_reconciliation(base, fps=24, date_yymmdd="261129")
    s01 = r01["summary"]
    check(
        "tc01_sample_k4_episode_24fps_pass",
        r01["ok"]
        and s01["total_frames"] == 960
        and s01["total_duration_s"] == 40.0
        and s01["wide_shot_ratio_pct"] == 33.3
        and s01["threshold_70_pct_s"] == 28.0
        and s01["threshold_70_pct_frame"] == 672
        and s01["act4_intercutting_valid"]
        and s01["act5_product_after_70_pct_ok"],
        f"errors={r01['errors']}, summary={s01}",
    )

    # TC02: Đầu vào dạng acts-grouped JSON ở 30fps
    acts_grouped = {
        "title": base["title"],
        "episode_id": base["episode_id"],
        "sku_ref": base["sku_ref"],
        "acts": [
            {"act": a, "scenes": [sc for sc in base["scenes"] if sc["act"] == a]}
            for a in range(1, 6)
        ],
    }
    r02 = time_climax_reversal_and_reconciliation(acts_grouped, fps=30, date_yymmdd="261129")
    check(
        "tc02_acts_grouped_json_input_at_30fps",
        r02["ok"] and r02["summary"]["total_frames"] == 1200 and r02["summary"]["threshold_70_pct_frame"] == 840,
        f"errors={r02['errors']}, summary={r02['summary']}",
    )

    # TC03: Chặn lỗi Hồi 4 thiếu cảnh cận mặt sững sờ / thu hồi (CU/ECU/MCU)
    r03 = time_climax_reversal_and_reconciliation(
        mut(lambda ep: _sc(ep, "K4_S11").__setitem__("shot_size", "MS"))
    )
    check(
        "tc03_block_act4_missing_stunned_closeup",
        any(e["code"] == "ACT4_MISSING_STUNNED_CLOSEUP" for e in r03["errors"]),
        f"errors={r03['errors']}",
    )

    # TC04: Chặn lỗi Hồi 4 thiếu cảnh Toàn WS/MLS di chuyển bắt quả tang vật lý
    r04 = time_climax_reversal_and_reconciliation(
        mut(lambda ep: _sc(ep, "K4_S10").__setitem__("shot_size", "MS"))
    )
    check(
        "tc04_block_act4_missing_wide_physical_catch",
        any(e["code"] == "ACT4_MISSING_WIDE_PHYSICAL_CATCH" for e in r04["errors"]),
        f"errors={r04['errors']}",
    )

    # TC05: Chặn lỗi bắt quả tang (catch) ở Hồi 4 không có di chuyển vật lý (move walk/run)
    def fn_no_move_act4(ep: dict[str, Any]) -> None:
        _sc(ep, "K4_S09")["events"] = []
        _sc(ep, "K4_S10")["events"] = [{"type": "catch", "actor": "CH-1", "target": "CH-3", "item": "PR-1"}]

    r05 = time_climax_reversal_and_reconciliation(mut(fn_no_move_act4))
    check(
        "tc05_block_act4_catch_without_physical_move",
        any(e["code"] == "ACT4_CATCH_WITHOUT_PHYSICAL_MOVE" for e in r05["errors"]),
        f"errors={r05['errors']}",
    )

    # TC06: Chặn lỗi Hồi 4 nhồi >= 3 cảnh cận liên tiếp không đan xen cảnh Toàn/Trung
    def fn_cu_streak(ep: dict[str, Any]) -> None:
        _sc(ep, "K4_S11")["duration_s"] = 1.5
        ep["scenes"].insert(11, {"id": "K4_S11B", "act": 4, "setting": "BO-2", "shot_size": "ECU", "duration_s": 1.5, "events": []})
        ep["scenes"].insert(12, {"id": "K4_S11C", "act": 4, "setting": "BO-2", "shot_size": "MCU", "duration_s": 1.5, "events": []})

    r06 = time_climax_reversal_and_reconciliation(mut(fn_cu_streak))
    check(
        "tc06_block_act4_closeup_streak_no_intercut",
        any(e["code"] == "ACT4_CLOSEUP_STREAK_NO_INTERCUT" for e in r06["errors"]),
        f"errors={r06['errors']}",
    )

    # TC07: Chặn lỗi Hồi 4 nhồi >= 3 cảnh Toàn liên tiếp không đan xen cận mặt sững sờ
    def fn_wide_streak(ep: dict[str, Any]) -> None:
        _sc(ep, "K4_S09")["shot_size"] = "MLS"
        ep["scenes"].insert(10, {"id": "K4_S10B", "act": 4, "setting": "BO-2", "shot_size": "WS", "duration_s": 2, "events": []})

    r07 = time_climax_reversal_and_reconciliation(mut(fn_wide_streak))
    check(
        "tc07_block_act4_wide_streak_no_intercut",
        any(e["code"] == "ACT4_WIDE_STREAK_NO_INTERCUT" for e in r07["errors"]),
        f"errors={r07['errors']}",
    )

    # TC08: Kiểm chứng Hồi 4 đan xen giàu nhịp (MS -> WS bắt quả tang -> CU cận mặt sững sờ -> CU thu tang vật) & SFX cues
    def fn_rich_act4(ep: dict[str, Any]) -> None:
        ep["scenes"].insert(
            10,
            {
                "id": "K4_S10B",
                "act": 4,
                "setting": "BO-2",
                "shot_size": "CU",
                "duration_s": 1.5,
                "action": "Cận mặt CH-3 sững sờ tái mặt, mắt mở to đánh rơi chìa khóa.",
                "events": [],
            },
        )
        _sc(ep, "K4_S12")["duration_s"] = 6

    r08 = time_climax_reversal_and_reconciliation(mut(fn_rich_act4), fps=24)
    s10b = next(b for b in r08["timed_beats"] if b["scene_id"] == "K4_S10B")
    s10 = next(b for b in r08["timed_beats"] if b["scene_id"] == "K4_S10")
    check(
        "tc08_act4_rich_intercutting_stunned_face_and_sfx",
        r08["ok"]
        and r08["climax_reversal_analysis"]["intercut_transitions"] >= 2
        and s10b["beat_role"] == "ACT4_STUNNED_CLOSEUP"
        and s10b["stunned_cue_detected"]
        and s10["beat_role"] == "ACT4_PHYSICAL_CATCH_WIDE"
        and any(c["offset_ms"] == 0 for c in s10["audio_sfx_cues"]),
        f"errors={r08['errors']}, s10b={s10b['beat_role']}",
    )

    # TC09: Chặn lỗi tỷ lệ WS/MLS dưới 25% và trên 35%
    def fn_too_few_wide(ep: dict[str, Any]) -> None:
        for sid in ("K4_S01", "K4_S04", "K4_S06"):
            _sc(ep, sid)["shot_size"] = "MS"

    def fn_too_many_wide(ep: dict[str, Any]) -> None:
        for sid in ("K4_S05", "K4_S09"):
            _sc(ep, sid)["shot_size"] = "MLS"

    r09_low = time_climax_reversal_and_reconciliation(mut(fn_too_few_wide))
    r09_high = time_climax_reversal_and_reconciliation(mut(fn_too_many_wide))
    check(
        "tc09_block_wide_ratio_below_25_and_above_35",
        any(e["code"] == "WS_MLS_RATIO_OUT_OF_RANGE" for e in r09_low["errors"])
        and any(e["code"] == "WS_MLS_RATIO_OUT_OF_RANGE" for e in r09_high["errors"]),
        f"low={r09_low['errors']}, high={r09_high['errors']}",
    )

    # TC10: Chặn lỗi sản phẩm xuất hiện ở Hồi 5 nhưng sớm hơn mốc 70% thời lượng
    def fn_act5_early_prod(ep: dict[str, Any]) -> None:
        _sc(ep, "K4_S12")["duration_s"] = 15
        ep["scenes"].append({
            "id": "K4_S13",
            "act": 5,
            "setting": "BO-1",
            "shot_size": "MCU",
            "duration_s": 5,
            "events": [],
        })

    r10 = time_climax_reversal_and_reconciliation(mut(fn_act5_early_prod))
    check(
        "tc10_block_act5_product_before_70_pct",
        any(e["code"] == "PRODUCT_BEFORE_70_PCT" and e["scene"] == "K4_S12" for e in r10["errors"]),
        f"errors={r10['errors']}",
    )

    # TC11: Hồi 5 có 2 cảnh — cảnh xin lỗi bắt đầu trước 70% (không sản phẩm), cảnh sản phẩm bắt đầu sau 70% -> ĐẠT
    def fn_act5_split_ok(ep: dict[str, Any]) -> None:
        prod = _sc(ep, "K4_S12").pop("product")
        _sc(ep, "K4_S12")["duration_s"] = 4
        ep["scenes"].append({
            "id": "K4_S13",
            "act": 5,
            "setting": "BO-1",
            "shot_size": "CU",
            "duration_s": 10,
            "events": [],
            "product": prod,
        })

    r11 = time_climax_reversal_and_reconciliation(mut(fn_act5_split_ok))
    check(
        "tc11_act5_apology_then_product_after_70_pct_pass",
        r11["ok"] and r11["summary"]["act5_earliest_product_pct"] >= 70.0,
        f"errors={r11['errors']}, pct={r11['summary']['act5_earliest_product_pct']}",
    )

    # TC12: Chặn sản phẩm đặt ở Hồi 3 & Hồi 5 thiếu cảnh sản phẩm + câu thoại chữa bệnh cấm
    def fn_prod_act3_and_claim(ep: dict[str, Any]) -> None:
        prod = _sc(ep, "K4_S12").pop("product")
        _sc(ep, "K4_S06")["product"] = prod
        _sc(ep, "K4_S12")["dialogue"] = [{"speaker": "CH-1", "text": "Thuốc này chữa khỏi dứt điểm 100%."}]

    r12 = time_climax_reversal_and_reconciliation(mut(fn_prod_act3_and_claim))
    codes12 = {e["code"] for e in r12["errors"]}
    check(
        "tc12_block_product_outside_act5_and_medical_claim",
        {"PRODUCT_OUTSIDE_ACT5", "PRODUCT_BEFORE_70_PCT", "ACT5_MEDICAL_CLAIM_FORBIDDEN"}.issubset(codes12),
        f"codes={codes12}",
    )

    # TC13: Khóa SP_*_CUTOUT.png & chặn hộp trắng không nhãn
    r13a = time_climax_reversal_and_reconciliation(
        mut(lambda ep: _sc(ep, "K4_S12")["product"].__setitem__("sku_ref", ""))
    )
    r13b = time_climax_reversal_and_reconciliation(
        mut(lambda ep: _sc(ep, "K4_S12")["product"].__setitem__("sku_ref", "hop_gia.png"))
    )
    r13c = time_climax_reversal_and_reconciliation(
        mut(lambda ep: _sc(ep, "K4_S12")["product"].__setitem__("sku_ref", "SP_KHAC_CUTOUT.png"))
    )
    r13d = time_climax_reversal_and_reconciliation(
        mut(lambda ep: _sc(ep, "K4_S12")["product"].__setitem__("placement", "cầm hộp trắng không nhãn"))
    )
    check(
        "tc13_lock_sku_cutout_and_block_white_box",
        any(e["code"] == "PRODUCT_SKU_MISSING" for e in r13a["errors"])
        and any(e["code"] == "PRODUCT_SKU_FORMAT" for e in r13b["errors"])
        and any(e["code"] == "PRODUCT_SKU_MISMATCH" for e in r13c["errors"])
        and any(e["code"] == "WHITE_BOX_NO_SKU" for e in r13d["errors"]),
        "SKU/white-box validation mismatch",
    )

    # TC14: Thiếu Hồi 4 / Hồi 5 và đảo thứ tự hồi
    def fn_drop_act4(ep: dict[str, Any]) -> None:
        ep["scenes"] = [s for s in ep["scenes"] if s["act"] != 4]

    def fn_swap_acts(ep: dict[str, Any]) -> None:
        _sc(ep, "K4_S10")["act"] = 5
        _sc(ep, "K4_S11")["act"] = 4

    r14a = time_climax_reversal_and_reconciliation(mut(fn_drop_act4))
    r14b = time_climax_reversal_and_reconciliation(mut(fn_swap_acts))
    check(
        "tc14_block_missing_act4_and_act_order_invalid",
        any(e["code"] == "ACT4_MISSING" for e in r14a["errors"])
        and any(e["code"] == "ACT_ORDER_INVALID" for e in r14b["errors"]),
        f"a={r14a['errors']}, b={r14b['errors']}",
    )

    # TC15: Kiểm định 0% Bling cho nhãn hàng AVPM
    def fn_avpm_bling(ep: dict[str, Any]) -> None:
        ep["brand"] = "AVPM"
        ep["sku_ref"] = "SP_AVPM_DIEU_KINH_CUTOUT.png"
        _sc(ep, "K4_S12")["product"]["sku_ref"] = "SP_AVPM_DIEU_KINH_CUTOUT.png"
        _sc(ep, "K4_S12")["effects"] = ["3D Gold Glitter Bling Text"]

    def fn_avpm_clean(ep: dict[str, Any]) -> None:
        ep["brand"] = "AVPM"
        ep["sku_ref"] = "SP_AVPM_DIEU_KINH_CUTOUT.png"
        _sc(ep, "K4_S12")["product"]["sku_ref"] = "SP_AVPM_DIEU_KINH_CUTOUT.png"

    r15_bad = time_climax_reversal_and_reconciliation(mut(fn_avpm_bling))
    r15_ok = time_climax_reversal_and_reconciliation(mut(fn_avpm_clean))
    check(
        "tc15_avpm_zero_bling_enforced",
        any(e["code"] == "AVPM_BLING_FORBIDDEN" for e in r15_bad["errors"]) and r15_ok["ok"],
        f"bad={r15_bad['errors']}, ok={r15_ok['errors']}",
    )

    # TC16: Kiểm định 5 Vùng Đen Cấm 9:16 (X=54..884, Y=250..1545)
    def fn_sz_bad(ep: dict[str, Any]) -> None:
        _sc(ep, "K4_S10")["overlays"] = [
            {"x": 20, "y": 120, "width": 1030, "height": 100},
            {"x": 600, "y": 1460, "width": 360, "height": 140},
        ]

    def fn_sz_ok(ep: dict[str, Any]) -> None:
        _sc(ep, "K4_S10")["overlays"] = [clamp_box_to_safe_zone_9x16(80, 1320, 760, 140)]

    r16_bad = time_climax_reversal_and_reconciliation(mut(fn_sz_bad))
    r16_ok = time_climax_reversal_and_reconciliation(mut(fn_sz_ok))
    codes16 = {e["code"] for e in r16_bad["errors"]}
    check(
        "tc16_9x16_5_blackout_safezone_enforced",
        {
            "SAFEZONE_9X16_LEFT_MARGIN",
            "SAFEZONE_9X16_TOP_BLACKOUT",
            "SAFEZONE_9X16_RIGHT_MARGIN",
            "SAFEZONE_9X16_BOTTOM_BLACKOUT",
            "SAFEZONE_9X16_RIGHT_BUTTON_COL",
        }.issubset(codes16)
        and r16_ok["ok"],
        f"codes={codes16}, ok={r16_ok['errors']}",
    )

    # TC17: Kiểm định chuẩn tên <YYMMDD> <Thương hiệu> <tên tiếng Việt> final.mp4 & Ngang\
    def fn_name_bad(ep: dict[str, Any]) -> None:
        ep["delivery_files"] = {
            "vertical_9x16": "HTPM_K4_FINAL.mp4",
            "horizontal_16x9": "261129 HTPM Cuốn sổ đỏ trong tủ bếp final.mp4",
        }

    def fn_name_ok(ep: dict[str, Any]) -> None:
        ep["delivery_files"] = {
            "vertical_9x16": "261129 HTPM Cuốn sổ đỏ trong tủ bếp final.mp4",
            "horizontal_16x9": "Ngang\\261129 HTPM Cuốn sổ đỏ trong tủ bếp final.mp4",
        }

    r17_bad = time_climax_reversal_and_reconciliation(mut(fn_name_bad))
    r17_ok = time_climax_reversal_and_reconciliation(mut(fn_name_ok))
    codes17 = {e["code"] for e in r17_bad["errors"]}
    check(
        "tc17_delivery_naming_yymmdd_and_ngang_folder",
        {"DELIVERY_NAMING_INVALID", "HORIZONTAL_DIR_INVALID"}.issubset(codes17) and r17_ok["ok"],
        f"codes={codes17}, ok={r17_ok['errors']}",
    )

    # TC18: Kiểm định CLI đầu cuối (--acts-json, --fps 24, --out-timed-json, --out-markdown)
    with tempfile.TemporaryDirectory() as tmpdir:
        in_json = os.path.join(tmpdir, "acts.json")
        out_json = os.path.join(tmpdir, "timed_beats.json")
        out_md = os.path.join(tmpdir, "timed_beats.md")
        with open(in_json, "w", encoding="utf-8") as fh:
            json.dump(base, fh, ensure_ascii=False, indent=2)
        with contextlib.redirect_stdout(io.StringIO()):
            rc = main([
                "--acts-json", in_json,
                "--fps", "24",
                "--out-timed-json", out_json,
                "--out-markdown", out_md,
                "--date-yymmdd", "261129",
            ])
        loaded = json.loads(Path(out_json).read_text(encoding="utf-8"))
        md_text = Path(out_md).read_text(encoding="utf-8")
        check(
            "tc18_cli_end_to_end_acts_json_and_out_timed_json",
            rc == 0
            and loaded["ok"]
            and loaded["schema_version"] == SCHEMA_VERSION
            and loaded["fps"] == 24.0
            and loaded["timed_beats"][-1]["start_tc"] == "00:00:35:00"
            and "261129 HTPM Cuốn sổ đỏ trong tủ bếp final.mp4" in md_text,
            f"rc={rc}",
        )

    if failures:
        print("SELF_TEST_FAIL")
        for f in failures:
            print("  -", f)
        return 1
    print("SELF_TEST_OK")
    return 0


# --------------------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description=(
            "K4 Climax Reversal Beat Timer (V23) — Căn nhịp khung hình cao trào Lật Kèo "
            "Hồi 4 (đan xen cận mặt sững sờ với 25–35% WS/MLS di chuyển bắt quả tang) & "
            "Hóa Giải Hồi 5 (khóa SKU_REF sau mốc 70% thời lượng)."
        )
    )
    ap.add_argument("--acts-json", help="Đường dẫn tệp JSON tập phim / các hồi K4 đầu vào")
    ap.add_argument("--fps", type=float, default=DEFAULT_FPS, help="Tốc độ khung hình (mặc định: 24)")
    ap.add_argument("--out-timed-json", help="Đường dẫn xuất lịch nhịp khung hình JSON")
    ap.add_argument("--out-markdown", help="Đường dẫn tùy chọn xuất bảng nhịp Markdown")
    ap.add_argument("--brand", help="Ghi đè mã thương hiệu (HTPM, AVPM, VH-TT...)")
    ap.add_argument("--date-yymmdd", help="Ngày bàn giao YYMMDD (vd: 261129)")
    ap.add_argument("--json-report", action="store_true", help="In toàn bộ JSON kết quả ra stdout")
    ap.add_argument("--strict", action="store_true", help="Trả về exit 1 nếu có bất kỳ cảnh báo nào")
    ap.add_argument(
        "--self-test",
        action="store_true",
        help="Chạy bộ kiểm thử nội bộ (18 ca kiểm chứng thực tế), in SELF_TEST_OK",
    )
    args = ap.parse_args(argv)

    if args.self_test:
        return run_self_test()

    if not args.acts_json:
        ap.error("cần truyền --acts-json (hoặc --self-test)")

    with open(args.acts_json, "r", encoding="utf-8-sig") as fh:
        payload = json.load(fh)

    timed = time_climax_reversal_and_reconciliation(
        payload,
        fps=args.fps,
        brand=args.brand,
        date_yymmdd=args.date_yymmdd,
    )

    if args.out_timed_json:
        out_dir = os.path.dirname(os.path.abspath(args.out_timed_json))
        if out_dir:
            os.makedirs(out_dir, exist_ok=True)
        with open(args.out_timed_json, "w", encoding="utf-8") as fh:
            json.dump(timed, fh, ensure_ascii=False, indent=2)

    if args.out_markdown:
        md_dir = os.path.dirname(os.path.abspath(args.out_markdown))
        if md_dir:
            os.makedirs(md_dir, exist_ok=True)
        with open(args.out_markdown, "w", encoding="utf-8") as fh:
            fh.write(timed_beats_markdown(timed))

    if args.json_report:
        print(json.dumps(timed, ensure_ascii=False, indent=2))
    else:
        print_human_summary(timed)
        if args.out_timed_json:
            print(f"Đã xuất lịch nhịp cao trào V23: {args.out_timed_json}")
        if args.out_markdown:
            print(f"Đã xuất báo cáo Markdown: {args.out_markdown}")

    if not timed["ok"]:
        return 1
    if args.strict and timed["warnings"]:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
