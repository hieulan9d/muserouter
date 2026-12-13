#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""
director_master_breakdown_and_preshoot_auditor_v49.py — Chuẩn V49 GRANDMASTER DIRECTOR OS (phim-ai-flow-prompt)

Hệ Điều Hành Đạo Diễn Thực Chiến & Cổng Kiểm Toán Tiền Kỳ 12 Cổng (Director Pre-Shoot Gate):
  Khắc phục triệt để bệnh kịch bản phẳng, diễn xuất gồng kiểu Result Direction, nhảy trục 180°,
  dịch chuyển tức thời do tái sử dụng 1 tấm nền BO-*, quên reaction shot của nhân chứng,
  quá tải lip-sync AI, lọt nhạc nền BGM vào prompt video và nhầm chế độ Cụm 8–15s vs Shot Đơn 4–6s.

  Chức năng cốt lõi:
    1. Nhận BẤT KỲ kịch bản JSON nào (`--script-json`) thuộc 6 thể loại của Trụ Cột #2:
       `k4_drama`, `action_thriller`, `avpm_lifestyle`, `htpm_tvc`, `luxury_interior`, `viral_commercial`.
    2. Tự động xây dựng Bản Đồ Không Gian 3D & Gói Cấu Hình 4 Góc Bối Cảnh Đồng Nhất (`BO-xA / B / C / D`)
       tương thích 100% với `blender_scene_helper.py --custom-scene-json`.
    3. Chạy 12 Cổng Kiểm Toán Đạo Diễn Tiền Kỳ (`G01..G12`) trước khi đốt credit AI Video:
         - G01: McKee Scene Turn (chặn cảnh phẳng charge_in == charge_out)
         - G02: Anti-Result Direction (bắt tính từ cảm xúc rỗng -> gợi ý Playable Verb + Micro-Acting)
         - G03: Lip-Sync Budget (đếm chữ tiếng Việt <= 2.75 từ/s + khóa chế độ SILENT/INTERNAL_THOUGHT)
         - G04: Mandatory Reaction Shots (có xung đột/quát mắng trước mặt nhân chứng -> bắt buộc có reaction)
         - G05: Causal Bridge & Anti-Teleport (nhân vật đổi phòng/vị trí phải có bước di chuyển hợp lý)
         - G06: Multi-Angle BO-xA/B/C/D Guard (cấm dùng 1 ảnh nền cho 2 góc máy ngược/vuông chiều)
         - G07: 180° Axis & Eyeline Geometry (chặn nhảy trục không có WS reset & chặn 2 người nhìn cùng phía)
         - G08: 3-Layer Depth & Genre Shot-Size Ratio (tiền/trung/hậu cảnh + tỷ lệ CU/WS đúng thể loại)
         - G09: Native Audio & 0% BGM Prompt Contamination (chặn từ khóa BGM/nhạc nền trong prompt video AI)
         - G10: Cluster 8–15s vs Precision Single 4–6s & Tail-Frame Anchor Guard
         - G11: Studio Iron Locks (Ultra-First, 0% Veo, K4 Bà Hạnh ác, AVPM 100% Chị Hằng/0% Bling/SKU_REF,
                HTPM Nghị định 15/2018, Trailer K4 0% VO & 0% Title Card)
         - G12: 5-Point Cut Continuity Handoff giữa cảnh N và cảnh N+1
    4. Biên dịch Prompt Đạo Diễn Hoàn Chỉnh + Hybrid Model Routing (`Flow Omni 1.1→1.2` / `Gemini Ultra` / `Muse`).
    5. Hỗ trợ `--init-template`, `--export-blender-json`, `--out-pack-json` và `--self-test` (18 test cases).
"""

from __future__ import annotations

import argparse
import copy
import json
import math
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
from typing import Any


for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8", errors="replace")


SCHEMA_VERSION = 49
VERSION = "V49-GRANDMASTER-AI-DIRECTOR-OS-PRESHOOT-AUDITOR"

GENRE_PROFILES: dict[str, dict[str, Any]] = {
    "k4_drama": {
        "label": "Phim Ngắn Gia Đình & Tâm Lý K4 (Chuyện Trong Nhà)",
        "cu_ecu_target": (0.65, 0.85),
        "ws_mls_target": (0.15, 0.35),
        "default_accent": "Northern Vietnamese Hanoi accent (tự nhiên, rõ đài từ)",
        "primary_video_model": "flow::flow-omni-1.1-flash -> fallback flow::flow-omni-1.2-flash (Ultra-First, 0% Veo)",
        "emotional_cu_fallback": "muse::muse-video (khi Flow chặn mặt cận false-positive hoặc cần K-drama khóc mạnh)",
        "lighting_default": "High-key nắng tự nhiên sáng trong trẻo (chuẩn gu K4 tươi sáng), mắt có eye catchlight rõ, Kodak 2383",
        "cadence_sec": "1.5s–2.2s/cắt + reaction cận 0.8s–1.5s",
    },
    "action_thriller": {
        "label": "Hành Động / Thriller / Kinh Dị / Trailer Điện Ảnh (Veramine Kinetic)",
        "cu_ecu_target": (0.40, 0.70),
        "ws_mls_target": (0.30, 0.60),
        "default_accent": "Northern Vietnamese Hanoi accent (gấp gáp, chân thực hiện trường)",
        "primary_video_model": "flow::flow-omni-1.1-flash -> fallback flow::flow-omni-1.2-flash (Ultra-First, 0% Veo · Giữ Native Audio 48kHz)",
        "emotional_cu_fallback": "muse::muse-video (6s cận mặt hoảng loạn/gắt tốc độ cao)",
        "lighting_default": "Deakins Motivated Single-Source 5:1 Chiaroscuro, Lifted Shadow Floor #16151C (0px viền đen), Kodak 2383 35mm",
        "cadence_sec": "0.9s–1.8s/cắt hành động, có nhịp Silence Drop 0.55s trước twist",
    },
    "avpm_lifestyle": {
        "label": "TVC Đời Thường An Vượng Pharma (100% Chị Hằng · SKU_REF Xuyên Suốt)",
        "cu_ecu_target": (0.55, 0.80),
        "ws_mls_target": (0.20, 0.45),
        "default_accent": "Giọng nữ Việt ấm áp tự nhiên (xưng 'mình' cho bản đại lý, thu liền mạch nguyên câu)",
        "primary_video_model": "gemini_web_ultra (10s/15s đời thường) -> flow::flow-omni-1.1-flash -> 1.2-flash (0% Veo)",
        "emotional_cu_fallback": "flow::flow-omni-1.1-flash (kèm ảnh SKU_REF SP_*_CUTOUT.png + CHI_HANG_ANH_THAT_GOC.png)",
        "lighting_default": "Nắng cửa sổ ban mai 35mm/50mm f/1.8 góc nghiêng 3/4, da thật tự nhiên, 0% Bling-Bling",
        "cadence_sec": "1.8s–2.7s/cảnh · đủ 4 bước pha bột có hộp SKU_REF cạnh ly + Showcase Spring Floating Bubbles X=540",
    },
    "htpm_tvc": {
        "label": "TVC Dược Phẩm Hằng Thu Pharma K6 (SKU_REF Thật · Nghị Định 15/2018)",
        "cu_ecu_target": (0.55, 0.82),
        "ws_mls_target": (0.18, 0.45),
        "default_accent": "Giọng Việt truyền cảm tự tin, rõ ràng, không dùng từ cấm TPBS",
        "primary_video_model": "flow::flow-omni-1.1-flash -> fallback flow::flow-omni-1.2-flash (Ultra-First, 0% Veo)",
        "emotional_cu_fallback": "gemini_web_ultra (cảnh đời thường gia đình/chuyên gia)",
        "lighting_default": "Ánh sáng thương mại sạch sang 45° + specular rim light tách cạnh hộp SP_*_CUTOUT.png",
        "cadence_sec": "1.8s–2.6s/cảnh · căn tâm đối xứng X=540",
    },
    "luxury_interior": {
        "label": "Phim Kiến Trúc / Nội Thất / BĐS / Resort Cao Cấp",
        "cu_ecu_target": (0.20, 0.45),
        "ws_mls_target": (0.55, 0.80),
        "default_accent": "Giọng trầm ấm sang trọng, tiết tấu thong thả",
        "primary_video_model": "flow::flow-omni-1.1-flash -> fallback flow::flow-omni-1.2-flash (Ultra-First, 0% Veo)",
        "emotional_cu_fallback": "gemini_web_ultra (chuyển động camera trượt kiến trúc êm)",
        "lighting_default": "Nắng xiên kiến trúc giờ vàng + practical lights ấm 3200K, vật liệu gỗ đá chuẩn quang học",
        "cadence_sec": "2.6s–3.5s/cảnh kiến trúc + 1.8s macro chất liệu",
    },
    "viral_commercial": {
        "label": "Video Viral 3-Hook & Bán Hàng Chuyển Đổi Cao (Việt-Hàn / TikTok Shop)",
        "cu_ecu_target": (0.60, 0.85),
        "ws_mls_target": (0.15, 0.40),
        "default_accent": "Giọng Việt năng lượng sắc gọn, nhịp thuyết phục cao",
        "primary_video_model": "gemini_web_ultra -> flow::flow-omni-1.1-flash -> 1.2-flash (0% Veo)",
        "emotional_cu_fallback": "muse::muse-video (hook cận mặt tốc độ cao)",
        "lighting_default": "High-key sáng rực bắt mắt, tương phản rõ chủ thể và sản phẩm SKU_REF",
        "cadence_sec": "1.6s–2.4s/cảnh · Open Loops mỗi 8–12s · X=540 (Y<=1460 khi gắn Giỏ Hàng Vàng)",
    },
}

VALID_SHOT_SIZES = {"EWS", "WS", "FS", "MWS", "MLS", "MS", "MCU", "CU", "ECU", "OTS", "POV", "INSERT"}
CLOSE_SHOTS = {"MCU", "CU", "ECU", "INSERT", "OTS", "POV"}
WIDE_SHOTS = {"EWS", "WS", "FS", "MWS", "MLS", "MS"}

VALID_COMPOSITIONS = {
    "clean_single", "dirty_single", "two_shot", "ots", "pov",
    "frame_within_frame", "depth_3layer", "hero_center_x540",
}
VALID_ANGLES = {
    "eye_level", "high_angle", "low_angle", "dutch_angle",
    "overhead", "ground_level", "hip_level",
}
VALID_DOF = {"shallow_dof", "deep_focus", "rack_focus"}

# Bắt các lỗi Result Direction kinh điển (tính từ cảm xúc rỗng không có hành vi vật lý)
RESULT_DIRECTION_RULES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\b(trông\s+buồn|tỏ\s+vẻ\s+buồn|vẻ\s+mặt\s+buồn\s+bã|look\s+sad|act\s+sad)\b", re.I),
     "Thay bằng hành vi vật lý (Weston): tay khựng 0.6s, đầu hơi cúi, mi dưới đỏ, nuốt khan trước khi mỉm cười gượng."),
    (re.compile(r"\b(tỏ\s+vẻ\s+tức\s+giận|trông\s+rất\s+giận|gào\s+thét\s+méo\s+mặt|act\s+angry|look\s+angry)\b", re.I),
     "Thay bằng Playable Verb 'Dồn ép': đặt mạnh vật lên bàn tạo lực dội, nghiêng vai bước vào không gian cá nhân, mắt không chớp."),
    (re.compile(r"\b(khóc\s+lóc\s+thảm\s+thiết|khóc\s+thật\s+to|cry\s+hard)\b", re.I),
     "Thay bằng nén vỡ òa: im lặng 1.2s, môi dưới run nhẹ, một giọt lệ tràn mi trước khi mu bàn tay quệt vội."),
    (re.compile(r"\b(vẻ\s+mặt\s+ngạc\s+nhiên|tỏ\s+vẻ\s+bất\s+ngờ|look\s+surprised)\b", re.I),
     "Thay bằng vỡ nhịp vật lý: toàn thân đóng băng 0.8s, tay cầm đồ lỏng trượt, đồng tử mở rộng, miệng hơi hé chưa kịp nói."),
    (re.compile(r"\b(cười\s+tươi\s+nhìn\s+cam|đứng\s+nhìn\s+chằm\s+chằm\s+ống\s+kính|stare\s+at\s+camera\s+smiling)\b", re.I),
     "Cấm đứng đơ nhìn ống kính! Đổi sang góc nghiêng 3/4 đang thao tác thật, nụ cười tự bật ra theo hành động."),
    (re.compile(r"\b(tỏ\s+vẻ\s+nghi\s+ngờ|look\s+suspicious)\b", re.I),
     "Thay bằng hành vi dò xét: nép nửa người sau khung cửa tiền cảnh, ánh mắt lia chậm từ mặt sang bàn tay giữ tang vật PR-*."),
)

BGM_CONTAMINATION_RE = re.compile(
    r"\b(nhạc\s*nền|background\s*music|\bbgm\b|sad\s*piano|epic\s*soundtrack|dramatic\s*music|violin\s*music|soundtrack)\b",
    re.I,
)
VEO_FORBIDDEN_RE = re.compile(r"\b(veo\s*2|veo\s*3|veo\s*3\.1|flow-veo)\b", re.I)
AVPM_FORBIDDEN_RE = re.compile(r"\b(chị\s*hậu|chi\s*hau|bling|sparkles|glitter|kim\s*tuyến|lấp\s*lánh\s*giả|nha\s*trang)\b", re.I)
PHARMA_FORBIDDEN_RE = re.compile(
    r"\b(chữa\s*khỏi|đặc\s*trị|trị\s*dứt\s*điểm|khỏi\s*hoàn\s*toàn|thần\s*dược|cam\s*kết\s*100%|thay\s*thế\s*thuốc)\b",
    re.I,
)
CONFLICT_TRIGGER_RE = re.compile(
    r"\b(quát|mắng|tát|đẩy|hất|đập\s*bàn|chỉ\s*mặt|lật\s*tẩy|bắt\s*quả\s*tang|rơi\s*thau|bắn\s*nước|bỏ\s*đi|vu\s*oan|đổ\s*lỗi)\b",
    re.I,
)
COMPLEX_PHYSICS_RE = re.compile(
    r"\b(đập\s*móp|nổ\s*tung|rơi\s*vỡ|tát|vật\s*lộn|đâm\s*xe|kẹp\s*tay|hất\s*đổ|bắn\s*nước|đổ\s*bột|xé\s*gói|rót\s*nước)\b",
    re.I,
)

OPPOSITE_YAW_BUCKETS: dict[str, set[str]] = {
    "front": {"reverse", "back"},
    "reverse": {"front"},
    "back": {"front"},
    "left_side": {"right_side"},
    "right_side": {"left_side"},
}


def count_vi_words(text: str) -> int:
    tokens = re.findall(r"[0-9A-Za-zÀ-ỹ]+", text or "")
    return len(tokens)


def normalize_angle_bucket(raw: str) -> str:
    s = (raw or "front").strip().lower()
    if any(k in s for k in ("reverse", "ngược", "back", "bo-1b", "bo-2b", "b_reverse")):
        return "reverse"
    if any(k in s for k in ("diag", "chéo", "3/4", "bo-1c", "bo-2c")):
        return "diagonal"
    if any(k in s for k in ("left", "trái")):
        return "left_side"
    if any(k in s for k in ("right", "phải")):
        return "right_side"
    if any(k in s for k in ("side", "ngang", "low", "bo-1d", "bo-2d")):
        return "side"
    return "front"


def build_spatial_floor_plan_and_blender_spec(script: dict[str, Any]) -> dict[str, Any]:
    """Tạo Bản Đồ Mặt Bằng 3D & Bộ 4 Góc Camera Đồng Nhất (BO-xA/B/C/D) cho mọi bối cảnh trong kịch bản."""
    locations = script.get("locations") or {}
    scenes = script.get("scenes") or []
    floor_plans: dict[str, Any] = {}

    if not locations:
        # Suy diễn bối cảnh từ scenes nếu người dùng chưa khai báo locations chi tiết
        seen_locs: dict[str, str] = {}
        for sc in scenes:
            base_bo = re.sub(r"[A-D]$", "", str(sc.get("bo_angle_id") or sc.get("setting") or "BO-1").upper())
            if base_bo not in seen_locs:
                seen_locs[base_bo] = str(sc.get("location_name") or f"Bối cảnh {base_bo}")
        locations = {k: {"name": v} for k, v in seen_locs.items()}

    for bo_code, meta in locations.items():
        if isinstance(meta, str):
            meta = {"name": meta}
        room_w = float(meta.get("width_m", 5.5))
        room_d = float(meta.get("depth_m", 6.5))
        door_xy = meta.get("door_xy", [0.0, round(room_d / 2.0 - 0.1, 2)])
        entry_xy = meta.get("entrance_xy", [0.0, round(-room_d / 2.0 + 0.2, 2)])
        anchor_xy = meta.get("anchor_prop_xy", [-0.9, 0.4])
        key_light_dir = str(meta.get("key_light_direction", "left_window_45deg"))
        kelvin = int(meta.get("kelvin", 5200))

        # Sắp xếp tọa độ nhân vật mặc định trong phòng nếu chưa cung cấp
        cast_coords = meta.get("characters_3d") or [
            {"id": "CH-1", "x": -0.75, "y": 0.45, "yaw_deg": -85.0, "seated": False, "color_rgba": [0.72, 0.28, 0.28, 1.0]},
            {"id": "CH-2", "x": 0.75, "y": 0.35, "yaw_deg": 85.0, "seated": False, "color_rgba": [0.22, 0.48, 0.72, 1.0]},
            {"id": "CH-3", "x": 0.10, "y": -1.60, "yaw_deg": 0.0, "seated": False, "color_rgba": [0.88, 0.84, 0.72, 1.0]},
        ]

        # 4 góc máy đồng nhất BO-xA/B/C/D khóa hình học không gian
        four_angles = [
            {
                "angle_id": f"{bo_code}A",
                "role": "Front Establishing (Nhìn thẳng vào tâm phòng & cửa hậu)",
                "camera_loc": [0.15, round(-room_d * 0.40, 2), 1.38],
                "target_xyz": [0.0, round(room_d * 0.25, 2), 1.15],
                "lens_mm": 28,
            },
            {
                "angle_id": f"{bo_code}B",
                "role": "Reverse Angle 180° (Từ phía cửa nhìn ngược ra lối vào)",
                "camera_loc": [0.10, round(room_d * 0.38, 2), 1.44],
                "target_xyz": [0.0, round(-room_d * 0.35, 2), 1.15],
                "lens_mm": 32,
            },
            {
                "angle_id": f"{bo_code}C",
                "role": "Diagonal Z-Depth 45° (Tiền cảnh nhân vật + Hậu cảnh thấy người tiến tới)",
                "camera_loc": [round(-room_w * 0.30, 2), round(room_d * 0.25, 2), 1.32],
                "target_xyz": [0.10, round(-room_d * 0.35, 2), 1.08],
                "lens_mm": 35,
            },
            {
                "angle_id": f"{bo_code}D",
                "role": "Side/Low Confrontation (Đối đầu góc ngang/thấp giữ trục Side A)",
                "camera_loc": [round(room_w * 0.32, 2), 0.15, 0.96],
                "target_xyz": [anchor_xy[0], anchor_xy[1], 1.02],
                "lens_mm": 50,
            },
        ]

        floor_plans[bo_code] = {
            "location_name": meta.get("name", bo_code),
            "dimensions_m": {"width": room_w, "depth": room_d, "height": 3.0},
            "landmarks": {
                "door_xy": door_xy,
                "entrance_xy": entry_xy,
                "anchor_prop_xy": anchor_xy,
                "key_light_direction": key_light_dir,
                "kelvin": kelvin,
            },
            "axis_180_default_side": "A",
            "characters_3d": cast_coords,
            "required_4_angles": four_angles,
            "blender_custom_scene_payload": {
                "scene_name": bo_code.lower().replace("-", "_"),
                "room": {"width": room_w, "depth": room_d, "height": 3.0},
                "props": [
                    {"name": "AnchorProp", "loc": [anchor_xy[0], anchor_xy[1], 0.42], "scale": [1.1, 0.65, 0.84], "rgba": [0.35, 0.24, 0.16, 1.0]},
                    {"name": "MainDoor", "loc": [door_xy[0], door_xy[1], 1.15], "scale": [1.2, 0.12, 2.3], "rgba": [0.86, 0.68, 0.34, 1.0]},
                    {"name": "EntranceOpening", "loc": [entry_xy[0], entry_xy[1], 1.25], "scale": [1.8, 0.12, 2.5], "rgba": [0.96, 0.92, 0.80, 1.0]},
                ],
                "characters": cast_coords,
                "cameras": [
                    {
                        "name": a["angle_id"],
                        "loc": a["camera_loc"],
                        "target": a["target_xyz"],
                        "lens_mm": a["lens_mm"],
                    }
                    for a in four_angles
                ],
            },
        }

    return floor_plans


def choose_shot_execution_mode(sc: dict[str, Any], prev_sc: dict[str, Any] | None, genre: str) -> dict[str, str]:
    """Giải quyết dứt điểm chiến lược Cụm 8–15s vs Shot Đơn 4–6s & Định tuyến Hybrid Model AI."""
    dur = float(sc.get("duration_s", 6.0))
    action = str(sc.get("action_micro_acting") or sc.get("action") or "")
    shot_size = str(sc.get("shot_size", "CU")).upper()
    has_sku = bool(sc.get("sku_ref"))
    changed_loc = prev_sc is not None and (str(sc.get("setting", "")) != str(prev_sc.get("setting", "")))
    changed_angle_flip = (
        prev_sc is not None
        and normalize_angle_bucket(str(sc.get("camera_direction", "front")))
        in OPPOSITE_YAW_BUCKETS.get(normalize_angle_bucket(str(prev_sc.get("camera_direction", "front"))), set())
    )
    has_heavy_physics = bool(COMPLEX_PHYSICS_RE.search(action))

    if changed_loc or changed_angle_flip or has_heavy_physics or (has_sku and shot_size in {"ECU", "INSERT"}) or dur <= 6.5:
        mode = "PRECISION_SINGLE_SHOT_4_6S"
        reason = "Tách shot đơn liền mạch 1 mục tiêu (chuyển bối cảnh / đảo góc nhìn / vật lý va chạm / đặc tả SKU_REF)."
    else:
        mode = "MULTI_BEAT_CLUSTER_8_15S"
        reason = "Gom cụm 8–15s cùng không gian & khóa trục 180°, cuối cụm neo biểu cảm tĩnh 1.0–1.5s nối Frame cuối."

    # Định tuyến model AI tối ưu (Ultra-First, 0% Veo)
    if sc.get("emotion_peak_kdrama_cu") and shot_size in {"CU", "ECU"} and not sc.get("dialogue"):
        model = "muse::muse-video (6s cận mặt K-drama cảm xúc mạnh) — dự phòng flow::flow-omni-1.1-flash"
    elif genre == "avpm_lifestyle" and not has_heavy_physics and dur >= 8.0:
        model = "gemini_web_ultra (10s/15s đời thường Chị Hằng) -> fallback flow::flow-omni-1.1-flash -> 1.2-flash (0% Veo)"
    else:
        model = "flow::flow-omni-1.1-flash -> fallback flow::flow-omni-1.2-flash (Ultra-First · 0% Veo · Giữ Native Audio 48kHz)"

    return {"execution_mode": mode, "mode_reason": reason, "recommended_ai_model": model}


def audit_and_compile_director_pack(script: dict[str, Any]) -> dict[str, Any]:
    """Chạy đủ 12 cổng Kiểm toán Đạo diễn Tiền kỳ (V49) và biên dịch Director Production Pack hoàn chỉnh."""
    title = str(script.get("title") or "Dự Án Phim AI")
    genre = str(script.get("genre") or "k4_drama").strip().lower()
    if genre not in GENRE_PROFILES:
        genre = "k4_drama"
    gprof = GENRE_PROFILES[genre]
    brand = str(script.get("brand") or ("AVPM" if genre == "avpm_lifestyle" else "K4")).strip()
    brand_u = brand.upper()
    is_avpm = brand_u in {"AVPM", "AN VƯỢNG PHARMA", "AN VUONG PHARMA"} or genre == "avpm_lifestyle"
    is_htpm = brand_u in {"HTPM", "HẰNG THU PHARMA", "HANG THU PHARMA"} or genre == "htpm_tvc"
    is_trailer_k4 = bool(script.get("is_k4_trailer", False))
    aspect = str(script.get("aspect") or "9:16")
    scenes = list(script.get("scenes") or [])
    cast = script.get("cast") or {}

    blockers: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []

    def add_blocker(gate: str, sid: str, msg: str) -> None:
        blockers.append({"gate": gate, "scene_id": sid, "message": msg})

    def add_warn(gate: str, sid: str, msg: str) -> None:
        warnings.append({"gate": gate, "scene_id": sid, "message": msg})

    if not scenes:
        add_blocker("G00_EMPTY_SCRIPT", "-", "Kịch bản không có cảnh nào để đạo diễn.")

    # Kiểm tra khóa tính cách gia phả K4 (Bà Hạnh G01_03 phải là vai mẹ chồng ác)
    if genre == "k4_drama" or brand_u == "K4":
        for cid, cmeta in cast.items():
            ctext = json.dumps(cmeta, ensure_ascii=False).lower() if isinstance(cmeta, dict) else str(cmeta).lower()
            if ("bà hạnh" in ctext or "g01_03" in ctext) and any(k in ctext for k in ("hiền lành", "mẹ chồng hiền", "hiền khổ", "nạn nhân đáng thương")):
                add_blocker(
                    "G11_K4_BA_HANH_PERSONALITY_LOCK",
                    cid,
                    "Khóa gia phả K4: Bà Hạnh (G01_03) BẮT BUỘC giữ vai mẹ chồng ác, ghê gớm, hay soi mói; muốn vai hiền khổ phải tạo nhân vật/nhánh khác.",
                )

    # Kiểm tra Trailer K4 0% VO / 0% Title Card
    if is_trailer_k4:
        if script.get("has_voiceover") or any(str(s.get("speech_mode", "")).lower() == "voiceover" for s in scenes):
            add_blocker("G11_K4_TRAILER_NO_VO", "-", "Trailer K4 chuẩn viral BẮT BUỘC 0% Voiceover (chỉ dùng thoại căng Native Audio thật).")
        if script.get("has_title_cards") or any(s.get("title_card_text") for s in scenes):
            add_blocker("G11_K4_TRAILER_NO_TITLE_CARD", "-", "Trailer K4 chuẩn viral BẮT BUỘC 0% Title Card chắn giữa nhịp.")

    # Theo dõi trạng thái xuyên suốt
    char_room: dict[str, str] = dict(script.get("initial_locations") or {})
    bo_dir_history: dict[str, set[str]] = {}
    axis_by_setting: dict[str, str] = {}
    close_count = 0
    wide_count = 0
    total_dur = 0.0
    compiled_prompts: list[dict[str, Any]] = []

    for idx, sc in enumerate(scenes):
        sid = str(sc.get("id") or f"S{idx + 1:02d}")
        prev_sc = scenes[idx - 1] if idx > 0 else None
        next_sc = scenes[idx + 1] if idx + 1 < len(scenes) else None

        dur = float(sc.get("duration_s") or 6.0)
        total_dur += dur
        shot_size = str(sc.get("shot_size") or "CU").upper()
        if shot_size in CLOSE_SHOTS:
            close_count += 1
        elif shot_size in WIDE_SHOTS:
            wide_count += 1
        else:
            add_blocker("G08_INVALID_SHOT_SIZE", sid, f"Cỡ cảnh '{shot_size}' không hợp lệ ({sorted(VALID_SHOT_SIZES)}).")

        action_txt = str(sc.get("action_micro_acting") or sc.get("action") or "")
        dialogue_txt = str(sc.get("dialogue") or "")
        foley_txt = str(sc.get("native_foley") or "")
        all_prompt_txt = " ".join([
            action_txt, dialogue_txt, foley_txt,
            str(sc.get("lighting") or ""), str(sc.get("camera_move") or ""),
            str(sc.get("model_override") or ""),
        ])

        # G01: McKee Scene Turn
        turn_in = str(sc.get("mckee_charge_in") or "").strip()
        turn_out = str(sc.get("mckee_charge_out") or "").strip()
        if not turn_in or not turn_out or turn_in.lower() == turn_out.lower():
            add_blocker(
                "G01_FLAT_SCENE_NO_MCKEE_TURN",
                sid,
                f"Cảnh phẳng thiếu đảo chiều cảm xúc McKee (in='{turn_in}', out='{turn_out}'). Mọi cảnh phải lật điện tích giá trị.",
            )

        # G02: Anti-Result Direction
        for pat, advice in RESULT_DIRECTION_RULES:
            m = pat.search(action_txt)
            if m:
                add_blocker(
                    "G02_RESULT_DIRECTION_TRAP",
                    sid,
                    f"Phát hiện chỉ đạo tính từ rỗng '{m.group(0)}'. {advice}",
                )
        if not str(sc.get("playable_verb") or "").strip():
            add_warn("G02_MISSING_PLAYABLE_VERB", sid, "Nên ghi rõ Judith Weston Playable Verb (động từ có đích ẩn ý) cho nhân vật chính trong cảnh.")

        # G03: Lip-Sync Budget & Speech Mode
        speech_mode = str(sc.get("speech_mode") or ("direct" if dialogue_txt.strip() else "silent")).lower()
        w_cnt = count_vi_words(dialogue_txt)
        wps = round(w_cnt / max(0.5, dur), 2) if w_cnt else 0.0
        if speech_mode == "direct" and w_cnt > 0:
            if wps > 2.75:
                add_blocker(
                    "G03_LIPSYNC_OVERLOAD",
                    sid,
                    f"Thoại quá dài ({w_cnt} chữ / {dur:.1f}s = {wps:.2f} chữ/giây > 2.75). AI sẽ nuốt chữ/méo miệng — cần rút gọn thoại hoặc tách cụm.",
                )
            if not str(sc.get("voice_accent") or gprof["default_accent"]).strip():
                add_warn("G03_MISSING_VOICE_ACCENT", sid, "Nên khóa rõ vùng miền & sắc thái giọng thoại.")
        elif speech_mode in {"silent", "internal_thought", "voiceover"}:
            if re.search(r"(lip[\s-]*sync\s*chính\s*xác|mở\s*miệng\s*nói)", action_txt, re.I):
                add_blocker(
                    "G03_SILENT_LIPSYNC_CONFLICT",
                    sid,
                    f"Cảnh chế độ '{speech_mode}' nhưng mô tả lại yêu cầu mở miệng/lip-sync.",
                )

        # G04: Mandatory Reaction Shots khi có va chạm/quát mắng trước mặt nhân chứng
        present_chars = list(sc.get("characters_present") or sc.get("characters") or [])
        if CONFLICT_TRIGGER_RE.search(action_txt + " " + dialogue_txt) and len(present_chars) >= 2:
            has_inline_react = bool(sc.get("reaction_by") or re.search(r"(reaction|phản\s*ứng|khựng|sững\s*sờ|nhíu\s*mày|xót\s*xa|chột\s*dạ|giật\s*mình)", action_txt, re.I))
            has_next_react = bool(
                next_sc
                and (
                    next_sc.get("is_reaction_shot")
                    or next_sc.get("reaction_by")
                    or str(next_sc.get("shot_size", "")).upper() in {"CU", "ECU"}
                )
            )
            if not has_inline_react and not has_next_react:
                add_blocker(
                    "G04_MISSING_MANDATORY_REACTION",
                    sid,
                    f"Cảnh có xung đột/tác động trước mặt {len(present_chars)} nhân vật ({', '.join(present_chars)}) nhưng thiếu Mandatory Reaction Shot (cận mặt phản ứng của người nghe/nhân chứng).",
                )

        # G05: Causal Bridge & Anti-Teleport
        setting = str(sc.get("setting") or "BO-1")
        moved_chars = set(sc.get("moving_characters") or [])
        for ch in present_chars:
            prev_room = char_room.get(ch)
            if prev_room and prev_room != setting and ch not in moved_chars and not sc.get("time_skip"):
                add_blocker(
                    "G05_SPATIAL_TELEPORT",
                    sid,
                    f"{ch} đang ở '{prev_room}' bỗng xuất hiện tại '{setting}' mà không có bước di chuyển (moving_characters) hoặc time_skip rõ ràng.",
                )
            char_room[ch] = setting

        # G06: Multi-Angle BO-xA/B/C/D Guard (Cấm dùng lại 1 ảnh nền cho 2 hướng camera ngược chiều)
        bo_angle_id = str(sc.get("bo_angle_id") or setting).upper()
        cam_dir = normalize_angle_bucket(str(sc.get("camera_direction") or "front"))
        seen_dirs = bo_dir_history.setdefault(bo_angle_id, set())
        if any(prev_d in OPPOSITE_YAW_BUCKETS.get(cam_dir, set()) for prev_d in seen_dirs):
            add_blocker(
                "G06_SINGLE_BG_REUSE_OPPOSITE_ANGLE",
                sid,
                f"Dùng chung 1 ảnh nền '{bo_angle_id}' cho 2 hướng camera ngược chiều ({sorted(seen_dirs)} vs '{cam_dir}') -> gây dịch chuyển tức thời & đứng ngược cửa! Bắt buộc tách {bo_angle_id}A / {bo_angle_id}B.",
            )
        seen_dirs.add(cam_dir)

        # G07: 180° Axis & Eyeline Geometry
        cam_side = str(sc.get("camera_side") or "A").upper()
        if setting in axis_by_setting and axis_by_setting[setting] != cam_side:
            if not (sc.get("axis_reset_motivated") and shot_size in {"EWS", "WS", "MLS"}):
                add_blocker(
                    "G07_AXIS_180_VIOLATION",
                    sid,
                    f"Nhảy trục 180° trong bối cảnh '{setting}' ({axis_by_setting[setting]} -> {cam_side}) không có cú WS/MLS tái xác lập.",
                )
        axis_by_setting[setting] = cam_side

        eyelines = sc.get("eyelines") or {}
        if len(eyelines) >= 2 and not sc.get("looking_at_shared_object"):
            dirs = [str(v).lower() for v in eyelines.values() if str(v).lower() in {"left", "right"}]
            if len(dirs) >= 2 and len(set(dirs)) == 1:
                add_blocker(
                    "G07_EYELINE_CLASH",
                    sid,
                    f"Hai nhân vật đối thoại đang nhìn cùng một phía ({eyelines}) — sai luật đối xứng Eyeline!",
                )

        # G08: 3-Layer Depth
        three_layer = sc.get("three_layer_frame") or {}
        if not three_layer.get("foreground") or not three_layer.get("background"):
            add_blocker(
                "G08_FLAT_FRAME_MISSING_3LAYER",
                sid,
                "Thiếu chiều sâu 3 lớp (Kenworthy): bắt buộc chỉ rõ cả 'foreground' (tiền cảnh) và 'background' (hậu cảnh kể chuyện).",
            )

        # G09: Native Audio & 0% BGM Prompt Contamination
        bgm_hit = BGM_CONTAMINATION_RE.search(all_prompt_txt)
        if bgm_hit:
            add_blocker(
                "G09_BGM_PROMPT_CONTAMINATION",
                sid,
                f"Phát hiện từ khóa nhạc nền '{bgm_hit.group(0)}' trong prompt video AI! Tuyệt đối cấm ghi BGM vào prompt video để giữ sạch track Native Audio hiện trường.",
            )
        if not foley_txt.strip():
            add_warn("G09_MISSING_NATIVE_FOLEY", sid, "Nên ghi rõ ít nhất 1 âm thanh Foley hiện trường thật để Flow Native Audio 48kHz có chiều sâu.")

        # G10: Duration Clamp & Tail Anchor
        if not (1.0 <= dur <= 15.0):
            add_blocker("G10_DURATION_OUT_OF_RANGE", sid, f"Thời lượng {dur}s vượt ngưỡng 1–15s của Google Flow.")
        exec_plan = choose_shot_execution_mode(sc, prev_sc, genre)
        if exec_plan["execution_mode"] == "MULTI_BEAT_CLUSTER_8_15S" and not str(sc.get("tail_anchor") or "").strip():
            add_blocker(
                "G10_CLUSTER_MISSING_TAIL_ANCHOR",
                sid,
                f"Cụm hành động {dur:.0f}s thiếu 'tail_anchor' (neo biểu cảm tĩnh 1.0–1.5s cuối clip chống Flow tự bịa cảnh thừa & để trích Frame cuối).",
            )

        # G11: Studio Iron Locks (0% Veo, AVPM, HTPM)
        if VEO_FORBIDDEN_RE.search(all_prompt_txt):
            add_blocker("G11_FLOW_VEO_FORBIDDEN", sid, "Phát hiện model cấm 'Veo' — 0% ngoại lệ, chỉ dùng Omni 1.1 Flash -> 1.2 Flash.")
        if is_avpm:
            avpm_bad = AVPM_FORBIDDEN_RE.search(all_prompt_txt + " " + json.dumps(present_chars, ensure_ascii=False))
            if avpm_bad:
                add_blocker("G11_AVPM_LOCK_VIOLATION", sid, f"Vi phạm khóa cứng AVPM (100% Chị Hằng, 0% Bling): phát hiện '{avpm_bad.group(0)}'.")
            if sc.get("is_brew_or_gift_scene") and not sc.get("sku_ref"):
                add_blocker("G11_AVPM_MISSING_SKU_REF", sid, "Cảnh pha sữa/tặng quà AVPM BẮT BUỘC truyền 'sku_ref' (SP_*_CUTOUT.png) để hộp sản phẩm hiện diện xuyên suốt.")
        if is_htpm or is_avpm:
            pharma_bad = PHARMA_FORBIDDEN_RE.search(dialogue_txt + " " + action_txt)
            if pharma_bad:
                add_blocker("G11_VN_PHARMA_NĐ15_VIOLATION", sid, f"Vi phạm Nghị định 15/2018 TPBS: phát hiện từ cấm '{pharma_bad.group(0)}'.")

        # G12: 5-Point Cut Continuity Handoff
        if prev_sc is not None and str(prev_sc.get("setting", "")) == setting and not sc.get("time_skip"):
            prev_k = prev_sc.get("kelvin")
            cur_k = sc.get("kelvin")
            if prev_k and cur_k and abs(int(prev_k) - int(cur_k)) >= 1400 and not sc.get("lighting_change_motivated"):
                add_blocker(
                    "G12_KELVIN_CONTINUITY_JUMP",
                    sid,
                    f"Nhảy nhiệt độ màu đột ngột {prev_k}K -> {cur_k}K trong cùng bối cảnh '{setting}' mà không có động cơ bật đèn/kéo rèm.",
                )
            prev_hand = prev_sc.get("end_prop_in_hand")
            cur_hand = sc.get("start_prop_in_hand")
            if prev_hand is not None and cur_hand is not None and prev_hand != cur_hand:
                add_blocker(
                    "G12_PROP_HAND_DISCONTINUITY",
                    sid,
                    f"Đạo cụ trên tay cuối cảnh trước là '{prev_hand}' nhưng đầu cảnh này đột ngột là '{cur_hand}'.",
                )

        # Biên dịch Prompt Đạo Diễn Hoàn Chỉnh cho cảnh này
        comp = str(sc.get("composition") or "depth_3layer")
        angle = str(sc.get("camera_angle") or "eye_level")
        lens_mm = int(sc.get("lens_mm") or (85 if shot_size in {"CU", "ECU"} else (50 if shot_size in {"MCU", "MS", "OTS"} else 28)))
        dof = str(sc.get("dof") or ("shallow_dof" if shot_size in {"CU", "ECU", "MCU"} else "deep_focus"))
        cam_move = str(sc.get("camera_move") or "Static locked-off / subtle motivated drift")
        lighting = str(sc.get("lighting") or gprof["lighting_default"])
        tail_anchor = str(sc.get("tail_anchor") or "Giữ tĩnh biểu cảm cuối 1.2s để cắt mượt hoặc trích Frame cuối nối cảnh sau.")
        z_staging = "Khung dọc 9:16 xếp chiều sâu trục Z (mắt chủ thể ở Y=30%–42%, căn giữa X=540 cho đồ họa nếu có)" if aspect == "9:16" else "Khung ngang 16:9 đối xứng điện ảnh (lưu Ngang\\)"

        refs_list = [f"{c}" for c in present_chars] + [f"{bo_angle_id} (Bối cảnh góc {cam_dir})"]
        if sc.get("props"):
            refs_list.extend(str(p) for p in sc["props"])
        if sc.get("sku_ref"):
            refs_list.append(f"SKU_REF: {sc['sku_ref']} (ảnh sản phẩm thật)")

        if speech_mode == "direct" and dialogue_txt.strip():
            speech_block = (
                f"THOẠI TRỰC TIẾP ({sc.get('voice_accent') or gprof['default_accent']} · {w_cnt} chữ / {dur:.0f}s = {wps:.2f} chữ/s):\n"
                f"  {sc.get('speaker') or (present_chars[0] if present_chars else 'CH-1')}: \"{dialogue_txt}\"\n"
                f"  Lip-sync tiếng Việt chính xác, đúng hướng ánh mắt, giữ nhịp thở tự nhiên."
            )
        elif speech_mode == "internal_thought":
            speech_block = "SUY NGHĨ TRONG ĐẦU — KHÔNG MỞ MIỆNG, KHÔNG LIP-SYNC. Môi khép tự nhiên, chỉ biểu đạt bằng mắt và hơi thở."
        else:
            speech_block = "CẢNH IM LẶNG / REACTION KHÔNG THOẠI — KHÔNG MỞ MIỆNG, KHÔNG LIP-SYNC."

        prev_chain_note = (
            f"Nối từ Frame cuối rõ nét của {prev_sc.get('id')} (khóa 5 điểm: vị trí, tay/đạo cụ, ánh sáng, trục {cam_side})."
            if (prev_sc is not None and str(prev_sc.get("setting", "")) == setting and not sc.get("time_skip"))
            else "Mở bối cảnh / phân đoạn mới trên Fresh Empty Project."
        )

        compiled_text = (
            f"Tạo video {dur:.0f} giây, photorealistic live-action điện ảnh 35mm, tỷ lệ {aspect}.\n"
            f"CHẾ ĐỘ QUAY: {exec_plan['execution_mode']} | MODEL: {exec_plan['recommended_ai_model']}\n"
            f"IMAGE XUẤT HIỆN:\n" + "\n".join(f"- image {i + 1}: {r}" for i, r in enumerate(refs_list)) + "\n\n"
            f"CHỐT KHÔNG GIAN 3D & TRỤC 180°:\n"
            f"- Bối cảnh: {bo_angle_id} (Camera hướng {cam_dir}, phía trục Side {cam_side}). {z_staging}.\n"
            f"- 3 Lớp chiều sâu (Kenworthy): Tiền cảnh: {three_layer.get('foreground', 'Chưa khai báo')} | "
            f"Chủ thể: {three_layer.get('subject', ', '.join(present_chars))} | "
            f"Hậu cảnh: {three_layer.get('background', 'Chưa khai báo')}.\n"
            f"- Liên kết rắc-co: {prev_chain_note}\n\n"
            f"CAMERA & QUANG HỌC (Lumet / Deakins):\n"
            f"- Cỡ cảnh: {shot_size} | Bố cục: {comp} | Góc máy: {angle} | Ống kính: {lens_mm}mm ({dof}) | Chuyển động: {cam_move}.\n"
            f"- Ánh sáng & Màu: {lighting}. Da thật có kết cấu tự nhiên, 0% nhựa AI, 0% hoạt hình, 0% chữ/logo/phụ đề.\n\n"
            f"DIỄN XUẤT SUBTEXT & HÀNH VI VẬT LÝ (Judith Weston):\n"
            f"- Scene Turn (McKee): {turn_in} → {turn_out}.\n"
            f"- Playable Verb: {sc.get('playable_verb', 'Tác động cụ thể lên đối phương/vật thể')}.\n"
            f"- Hành động chi tiết: {action_txt}\n\n"
            f"{speech_block}\n"
            f"NATIVE AUDIO HIỆN TRƯỜNG (48kHz — 0% BGM TRONG PROMPT): {foley_txt or 'Âm thanh môi trường tự nhiên, tiếng bước chân/vật chạm nhẹ thật.'}\n"
            f"NEO ĐUÔI CẢNH: {tail_anchor}"
        )

        compiled_prompts.append({
            "scene_id": sid,
            "duration_s": dur,
            "shot_size": shot_size,
            "bo_angle_id": bo_angle_id,
            "camera_direction": cam_dir,
            "camera_side": cam_side,
            "execution_mode": exec_plan["execution_mode"],
            "mode_reason": exec_plan["mode_reason"],
            "recommended_ai_model": exec_plan["recommended_ai_model"],
            "dialogue_words": w_cnt,
            "words_per_sec": wps,
            "prompt": compiled_text,
        })

    # G08: Tỷ lệ cỡ cảnh toàn tập theo đúng thể loại
    n_scenes = max(1, len(scenes))
    cu_ratio = round(close_count / n_scenes, 3)
    ws_ratio = round(wide_count / n_scenes, 3)
    cu_lo, cu_hi = gprof["cu_ecu_target"]
    if scenes and not (cu_lo - 0.05 <= cu_ratio <= cu_hi + 0.05):
        add_warn(
            "G08_GENRE_SHOT_RATIO_DRIFT",
            "-",
            f"Tỷ lệ cận cảnh (MCU/CU/ECU/OTS/POV) = {cu_ratio:.0%}, khuyến nghị cho '{genre}' là {cu_lo:.0%}–{cu_hi:.0%}.",
        )

    score = max(0, 100 - len(blockers) * 14 - len(warnings) * 4)
    floor_plans = build_spatial_floor_plan_and_blender_spec(script)

    return {
        "schema_version": SCHEMA_VERSION,
        "engine_version": VERSION,
        "title": title,
        "brand": brand,
        "genre": genre,
        "genre_label": gprof["label"],
        "aspect": aspect,
        "total_scenes": len(scenes),
        "total_duration_sec": round(total_dur, 2),
        "camera_grammar_summary": {
            "close_count": close_count,
            "wide_count": wide_count,
            "close_ratio": cu_ratio,
            "wide_ratio": ws_ratio,
            "genre_close_target": list(gprof["cu_ecu_target"]),
            "cadence_guide": gprof["cadence_sec"],
        },
        "preshoot_audit": {
            "passed": len(blockers) == 0,
            "director_readiness_score": score,
            "grade": "SUPREME_READY_TO_SHOOT" if (len(blockers) == 0 and len(warnings) == 0) else ("READY_WITH_MINOR_NOTES" if len(blockers) == 0 else "BLOCKED_FIX_DIRECTING_FIRST"),
            "blocker_count": len(blockers),
            "warning_count": len(warnings),
            "blockers": blockers,
            "warnings": warnings,
        },
        "spatial_3d_floor_plans": floor_plans,
        "compiled_prompts": compiled_prompts,
    }


def make_sample_script(genre: str = "k4_drama") -> dict[str, Any]:
    """Tạo kịch bản chuẩn mực V49 đạt 100/100 điểm kiểm toán cho thể loại bất kỳ."""
    if genre == "avpm_lifestyle":
        return {
            "title": "Buổi sáng năng lượng cùng AV Protein",
            "genre": "avpm_lifestyle",
            "brand": "AVPM",
            "aspect": "9:16",
            "cast": {"CH-HANG": {"name": "Chị Hằng", "ref": "CHI_HANG_ANH_THAT_GOC.png"}},
            "initial_locations": {"CH-HANG": "BO-BEP"},
            "locations": {"BO-BEP": {"name": "Gian bếp sáng nắng ban mai", "width_m": 4.8, "depth_m": 5.5, "kelvin": 5400}},
            "scenes": [
                {
                    "id": "AV01", "setting": "BO-BEP", "bo_angle_id": "BO-BEPA", "camera_direction": "diagonal",
                    "camera_side": "A", "shot_size": "MLS", "composition": "depth_3layer", "camera_angle": "eye_level",
                    "lens_mm": 35, "dof": "deep_focus", "duration_s": 5, "kelvin": 5400,
                    "characters_present": ["CH-HANG"], "sku_ref": "SP_AV_PROTEIN_CUTOUT.png", "is_brew_or_gift_scene": True,
                    "mckee_charge_in": "Sáng bận rộn uể oải", "mckee_charge_out": "Chủ động chuẩn bị bữa sáng gọn",
                    "playable_verb": "Chăm chút bản thân trong 1 phút (To nurture)",
                    "three_layer_frame": {"foreground": "Mép bàn bếp gỗ với hộp SP_AV_PROTEIN_CUTOUT.png", "subject": "CH-HANG góc nghiêng 3/4 mở gói bột", "background": "Cửa sổ nắng sáng ban mai xuyên rèm trắng"},
                    "action_micro_acting": "Góc nghiêng 3/4 tự nhiên, CH-HANG đặt hộp SP_AV_PROTEIN_CUTOUT.png ngay cạnh ly thủy tinh, hai tay xé gọn mép gói bột rồi đổ đều vào ly.",
                    "speech_mode": "silent", "native_foley": "Tiếng xé gói giấy giòn nhẹ, tiếng bột mịn rơi vào ly thủy tinh",
                    "end_prop_in_hand": "ly_thuy_tinh",
                    "tail_anchor": "Giữ 1.0s cảnh dòng bột trắng mịn rơi vào ly bên cạnh hộp sản phẩm rõ nhãn.",
                },
                {
                    "id": "AV02", "setting": "BO-BEP", "bo_angle_id": "BO-BEPC", "camera_direction": "front",
                    "camera_side": "A", "shot_size": "MCU", "composition": "depth_3layer", "camera_angle": "eye_level",
                    "lens_mm": 50, "dof": "shallow_dof", "duration_s": 10, "kelvin": 5400,
                    "characters_present": ["CH-HANG"], "sku_ref": "SP_AV_PROTEIN_CUTOUT.png", "is_brew_or_gift_scene": True,
                    "mckee_charge_in": "Đang pha chế tập trung", "mckee_charge_out": "Thư thái giàu năng lượng",
                    "playable_verb": "Tận hưởng hương vị dinh dưỡng (To savor)",
                    "three_layer_frame": {"foreground": "Hộp SP_AV_PROTEIN_CUTOUT.png đứng rõ nhãn góc phải thấp", "subject": "CH-HANG góc nghiêng 3/4 rót nước ấm, khuấy đều rồi nhấp ngụm sữa", "background": "Bếp sáng ấm bokeh mềm f/1.8"},
                    "action_micro_acting": "CH-HANG rót nước ấm từ bình thủy tinh vào ly, khuấy nhẹ muỗng cho bột tan sánh mịn rồi nâng ly nhấp một ngụm, khóe mắt cong nhẹ thư thái.",
                    "speech_mode": "silent", "native_foley": "Tiếng rót nước ấm róc rách, tiếng muỗng khuấy leng keng nhẹ",
                    "start_prop_in_hand": "ly_thuy_tinh", "end_prop_in_hand": "ly_thuy_tinh",
                    "tail_anchor": "Giữ 1.2s nụ cười nhẹ tự nhiên của CH-HANG sau khi nhấp ly bên cạnh hộp sản phẩm.",
                },
            ],
        }

    # Mặc định chuẩn K4 Drama đủ 4 góc BO-xA/B/C/D, nhân quả 5 nhịp & reaction shot đầy đủ
    return {
        "title": "Bát canh nguội ở gian bếp",
        "genre": genre,
        "brand": "K4",
        "aspect": "9:16",
        "cast": {
            "CH-1": {"name": "Bà Hạnh", "code": "G01_03a", "personality": "Mẹ chồng ác, ghê gớm, hay soi mói"},
            "CH-2": {"name": "Thảo", "code": "G01_05a", "personality": "Con dâu nhẫn nhịn nhưng khéo léo"},
            "CH-3": {"name": "Tuấn", "code": "G01_04b", "personality": "Chồng công tâm đứng giữa"},
        },
        "initial_locations": {"CH-1": "BO-1", "CH-2": "BO-1", "CH-3": "BO-1"},
        "locations": {
            "BO-1": {"name": "Phòng ăn nhà phố sáng ấm", "width_m": 5.2, "depth_m": 6.4, "kelvin": 5200},
        },
        "scenes": [
            {
                "id": "S01", "setting": "BO-1", "bo_angle_id": "BO-1C", "camera_direction": "diagonal",
                "camera_side": "A", "shot_size": "MLS", "composition": "depth_3layer", "camera_angle": "eye_level",
                "lens_mm": 35, "dof": "deep_focus", "duration_s": 5, "kelvin": 5200,
                "characters_present": ["CH-1", "CH-2", "CH-3"], "props": ["PR-1 (Bát canh)"],
                "mckee_charge_in": "Bữa cơm tưởng yên ả", "mckee_charge_out": "Căng thẳng bùng phát bất ngờ",
                "playable_verb": "CH-1: Gây áp lực phô uy quyền (To dominate)",
                "three_layer_frame": {"foreground": "Bình trà và mép bàn gỗ sắc nét", "subject": "CH-1 gạt mạnh bát canh PR-1 trước mặt CH-2", "background": "CH-3 đang bước từ cửa phòng khách tiến lại rõ nét trong deep focus"},
                "action_micro_acting": "CH-1 đặt mạnh thìa kêu cạch rồi đẩy bát canh PR-1 trượt sang mép bàn, vai đổ về trước nhìn thẳng không chớp; ở hậu cảnh CH-3 khựng bước chân lại.",
                "speech_mode": "direct", "speaker": "CH-1", "dialogue": "Cô nấu kiểu gì mà nguội tanh thế này?",
                "voice_accent": "Northern Vietnamese Hanoi accent, sắc lạnh gay gắt",
                "native_foley": "Tiếng thìa sứ chạm bát kêu cạch, tiếng đáy bát trượt trên mặt bàn gỗ",
                "eyelines": {"CH-1": "right", "CH-2": "left"},
                "end_prop_in_hand": "none",
                "tail_anchor": "Giữ 1.0s ánh mắt sắc lạnh của CH-1 khóa chặt vào CH-2.",
            },
            {
                "id": "S02", "setting": "BO-1", "bo_angle_id": "BO-1A", "camera_direction": "front",
                "camera_side": "A", "shot_size": "CU", "composition": "dirty_single", "camera_angle": "high_angle",
                "lens_mm": 85, "dof": "shallow_dof", "duration_s": 4, "kelvin": 5200,
                "characters_present": ["CH-2"], "is_reaction_shot": True, "reaction_by": ["CH-2"],
                "mckee_charge_in": "Sững sờ khi bị gạt bát", "mckee_charge_out": "Cố nuốt nghẹn giữ hòa khí",
                "playable_verb": "CH-2: Nuốt nghẹn giữ thể diện (To hold back)",
                "three_layer_frame": {"foreground": "Bờ vai mờ của CH-1 chiếm 20% mép trái", "subject": "Gương mặt CH-2 cúi nhẹ, mi dưới ửng đỏ", "background": "Tường phòng ăn sáng ấm mờ mịn f/1.8"},
                "action_micro_acting": "CH-2 đóng băng 0.8 giây, ngón tay khựng lại trên mép khăn ăn, nuốt khan một nhịp rồi vội cúi xuống định vơ khăn lau vết canh bắn.",
                "speech_mode": "direct", "speaker": "CH-2", "dialogue": "Dạ... để con đi hâm lại ngay ạ.",
                "voice_accent": "Northern Vietnamese Hanoi accent, nhỏ nhẹ run khẽ",
                "native_foley": "Tiếng thở nén rất khẽ, tiếng vải khăn sột soạt",
                "start_prop_in_hand": "none", "end_prop_in_hand": "khan_lau",
                "tail_anchor": "Giữ 1.0s bàn tay CH-2 vươn tới mép bàn.",
            },
            {
                "id": "S03", "setting": "BO-1", "bo_angle_id": "BO-1B", "camera_direction": "reverse",
                "camera_side": "A", "shot_size": "CU", "composition": "clean_single", "camera_angle": "eye_level",
                "lens_mm": 85, "dof": "shallow_dof", "duration_s": 4, "kelvin": 5200,
                "characters_present": ["CH-3"], "is_reaction_shot": True, "reaction_by": ["CH-3"],
                "mckee_charge_in": "Ngỡ ngàng chứng kiến", "mckee_charge_out": "Quyết tâm bước vào bảo vệ vợ",
                "playable_verb": "CH-3: Chấm dứt sự bất công (To intervene)",
                "three_layer_frame": {"foreground": "Khung cửa gỗ mờ mép phải", "subject": "Cận mặt CH-3 hàm siết chặt, chân mày nhíu sâu đầy xót xa", "background": "Lối vào phòng khách tràn nắng sáng"},
                "action_micro_acting": "CH-3 dừng hẳn bước chân, đồng tử tối lại đầy xót xa khi nhìn xuống bàn tay run của CH-2, hít sâu một hơi rồi bước dứt khoát tới bàn ăn.",
                "speech_mode": "silent",
                "native_foley": "Tiếng hít sâu, tiếng hai bước chân chắc nịch trên sàn gỗ",
                "tail_anchor": "Giữ 1.0s dáng CH-3 tiến vào giữa bàn ăn.",
            },
            {
                "id": "S04", "setting": "BO-1", "bo_angle_id": "BO-1D", "camera_direction": "side",
                "camera_side": "A", "shot_size": "MCU", "composition": "two_shot", "camera_angle": "low_angle",
                "lens_mm": 50, "dof": "shallow_dof", "duration_s": 9, "kelvin": 5200,
                "characters_present": ["CH-3", "CH-1", "CH-2"], "props": ["PR-1 (Bát canh)"],
                "mckee_charge_in": "Bà Hạnh còn đang thị uy", "mckee_charge_out": "Bà Hạnh khựng lại khi biết sự thật",
                "playable_verb": "CH-3: Phơi bày sự hy sinh của vợ (To expose truth)",
                "three_layer_frame": {"foreground": "Bát canh PR-1 trên bàn gỗ tiền cảnh", "subject": "CH-3 nhẹ nhàng giữ tay CH-2 lại rồi quay thẳng sang đối diện CH-1", "background": "Gian bếp sáng ấm chiều sâu rõ"},
                "action_micro_acting": "CH-3 đặt tay chặn nhẹ cổ tay đang cầm khăn của CH-2, sau đó quay thẳng mắt nhìn CH-1, giọng trầm nhưng dứt khoát từng chữ khiến CH-1 khựng lại chớp mắt.",
                "speech_mode": "direct", "speaker": "CH-3", "dialogue": "Mẹ ơi, Thảo đợi mẹ đi khám về hai tiếng rồi chưa ăn gì đâu.",
                "voice_accent": "Northern Vietnamese Hanoi accent, trầm ấm nhưng cương quyết",
                "native_foley": "Tiếng đặt tay lên cổ tay nhẹ, không gian phòng ăn lặng hẳn 0.6 giây sau câu nói",
                "eyelines": {"CH-3": "left", "CH-1": "right"},
                "tail_anchor": "Giữ chậm 1.4s gương mặt CH-1 khựng lại sững sờ khi nghe xong câu của con trai.",
            },
        ],
    }


def run_self_test() -> int:
    checks: list[tuple[str, bool, str]] = []

    def chk(name: str, cond: bool, detail: str = "") -> None:
        checks.append((name, bool(cond), detail))

    base = make_sample_script("k4_drama")
    r_ok = audit_and_compile_director_pack(base)
    chk("01_clean_k4_script_scores_100_supreme", r_ok["preshoot_audit"]["passed"] and r_ok["preshoot_audit"]["director_readiness_score"] == 100, f"score={r_ok['preshoot_audit']['director_readiness_score']}")

    r_avpm = audit_and_compile_director_pack(make_sample_script("avpm_lifestyle"))
    chk("02_clean_avpm_script_passes_all_gates", r_avpm["preshoot_audit"]["passed"], f"blockers={r_avpm['preshoot_audit']['blockers']}")

    # G01: Flat scene
    s_flat = copy.deepcopy(base)
    s_flat["scenes"][0]["mckee_charge_out"] = s_flat["scenes"][0]["mckee_charge_in"]
    chk("03_g01_blocks_flat_scene_no_mckee_turn", any(b["gate"] == "G01_FLAT_SCENE_NO_MCKEE_TURN" for b in audit_and_compile_director_pack(s_flat)["preshoot_audit"]["blockers"]), "g01 ok")

    # G02: Result direction trap
    s_res = copy.deepcopy(base)
    s_res["scenes"][1]["action_micro_acting"] = "CH-2 trông buồn và khóc lóc thảm thiết."
    chk("04_g02_blocks_result_direction_adjectives", sum(1 for b in audit_and_compile_director_pack(s_res)["preshoot_audit"]["blockers"] if b["gate"] == "G02_RESULT_DIRECTION_TRAP") >= 2, "g02 ok")

    # G03: Lip-sync overload
    s_lip = copy.deepcopy(base)
    s_lip["scenes"][1]["duration_s"] = 3
    s_lip["scenes"][1]["dialogue"] = "Dạ con xin lỗi mẹ nhiều lắm để con đi nấu lại bát canh mới nóng hổi ngay lập tức cho mẹ ăn ạ"
    chk("05_g03_blocks_lipsync_overload", any(b["gate"] == "G03_LIPSYNC_OVERLOAD" for b in audit_and_compile_director_pack(s_lip)["preshoot_audit"]["blockers"]), "g03 ok")

    # G03b: Silent lip-sync conflict
    s_sil = copy.deepcopy(base)
    s_sil["scenes"][2]["speech_mode"] = "internal_thought"
    s_sil["scenes"][2]["action_micro_acting"] = "CH-3 mở miệng nói lip-sync chính xác trong suy nghĩ."
    chk("06_g03_blocks_silent_lipsync_conflict", any(b["gate"] == "G03_SILENT_LIPSYNC_CONFLICT" for b in audit_and_compile_director_pack(s_sil)["preshoot_audit"]["blockers"]), "g03b ok")

    # G04: Missing mandatory reaction
    s_noreact = copy.deepcopy(base)
    s_noreact["scenes"] = [s_noreact["scenes"][0]]
    s_noreact["scenes"][0]["action_micro_acting"] = "CH-1 quát lớn chỉ mặt CH-2 trước mặt CH-3."
    chk("07_g04_blocks_missing_mandatory_reaction", any(b["gate"] == "G04_MISSING_MANDATORY_REACTION" for b in audit_and_compile_director_pack(s_noreact)["preshoot_audit"]["blockers"]), "g04 ok")

    # G05: Spatial teleport
    s_tele = copy.deepcopy(base)
    s_tele["scenes"][1]["setting"] = "BO-2"
    chk("08_g05_blocks_spatial_teleport", any(b["gate"] == "G05_SPATIAL_TELEPORT" for b in audit_and_compile_director_pack(s_tele)["preshoot_audit"]["blockers"]), "g05 ok")

    # G06: Single BG reuse for opposite angle
    s_bg = copy.deepcopy(base)
    s_bg["scenes"][2]["bo_angle_id"] = "BO-1A"  # S02 dùng BO-1A front, S03 dùng BO-1A reverse!
    chk("09_g06_blocks_single_bg_opposite_angle", any(b["gate"] == "G06_SINGLE_BG_REUSE_OPPOSITE_ANGLE" for b in audit_and_compile_director_pack(s_bg)["preshoot_audit"]["blockers"]), "g06 ok")

    # G07: Axis 180 flip & eyeline clash
    s_axis = copy.deepcopy(base)
    s_axis["scenes"][1]["camera_side"] = "B"
    s_axis["scenes"][0]["eyelines"] = {"CH-1": "right", "CH-2": "right"}
    b_axis = {b["gate"] for b in audit_and_compile_director_pack(s_axis)["preshoot_audit"]["blockers"]}
    chk("10_g07_blocks_axis_flip_and_eyeline_clash", {"G07_AXIS_180_VIOLATION", "G07_EYELINE_CLASH"}.issubset(b_axis), str(b_axis))

    # G08: Missing 3-layer frame
    s_flat3 = copy.deepcopy(base)
    s_flat3["scenes"][0]["three_layer_frame"] = {"subject": "CH-1"}
    chk("11_g08_blocks_missing_3layer_depth", any(b["gate"] == "G08_FLAT_FRAME_MISSING_3LAYER" for b in audit_and_compile_director_pack(s_flat3)["preshoot_audit"]["blockers"]), "g08 ok")

    # G09: BGM contamination in video prompt
    s_bgm = copy.deepcopy(base)
    s_bgm["scenes"][0]["native_foley"] = "Thêm nhạc nền sad piano background music cực buồn."
    chk("12_g09_blocks_bgm_in_video_prompt", any(b["gate"] == "G09_BGM_PROMPT_CONTAMINATION" for b in audit_and_compile_director_pack(s_bgm)["preshoot_audit"]["blockers"]), "g09 ok")

    # G10: Cluster missing tail anchor & >15s
    s_tail = copy.deepcopy(base)
    s_tail["scenes"][3]["tail_anchor"] = ""
    s_tail["scenes"][3]["duration_s"] = 18
    b_tail = {b["gate"] for b in audit_and_compile_director_pack(s_tail)["preshoot_audit"]["blockers"]}
    chk("13_g10_blocks_over15s_and_missing_tail_anchor", {"G10_DURATION_OUT_OF_RANGE", "G10_CLUSTER_MISSING_TAIL_ANCHOR"}.issubset(b_tail), str(b_tail))

    # G11: Veo + K4 Bà Hạnh lock + Trailer K4 VO/Title Card
    s_veo = copy.deepcopy(base)
    s_veo["scenes"][0]["model_override"] = "Veo 3.1 - Fast"
    s_veo["cast"]["CH-1"]["personality"] = "Mẹ chồng hiền lành đáng thương"
    s_veo["is_k4_trailer"] = True
    s_veo["has_voiceover"] = True
    s_veo["has_title_cards"] = True
    b_lock = {b["gate"] for b in audit_and_compile_director_pack(s_veo)["preshoot_audit"]["blockers"]}
    chk("14_g11_blocks_veo_bahanh_and_trailer_vo_title", {"G11_FLOW_VEO_FORBIDDEN", "G11_K4_BA_HANH_PERSONALITY_LOCK", "G11_K4_TRAILER_NO_VO", "G11_K4_TRAILER_NO_TITLE_CARD"}.issubset(b_lock), str(b_lock))

    # G11b: AVPM Chị Hậu / Bling / Missing SKU / Pharma ND15
    s_av = copy.deepcopy(make_sample_script("avpm_lifestyle"))
    s_av["scenes"][0]["action_micro_acting"] += " Chị Hậu cầm hộp với hiệu ứng bling sparkles chữa khỏi 100%."
    s_av["scenes"][0]["sku_ref"] = ""
    b_av = {b["gate"] for b in audit_and_compile_director_pack(s_av)["preshoot_audit"]["blockers"]}
    chk("15_g11_blocks_avpm_chihau_bling_sku_and_nd15", {"G11_AVPM_LOCK_VIOLATION", "G11_AVPM_MISSING_SKU_REF", "G11_VN_PHARMA_NĐ15_VIOLATION"}.issubset(b_av), str(b_av))

    # G12: Kelvin jump & prop hand discontinuity
    s_cont = copy.deepcopy(base)
    s_cont["scenes"][1]["kelvin"] = 3000
    s_cont["scenes"][1]["start_prop_in_hand"] = "dao_bep"
    b_cont = {b["gate"] for b in audit_and_compile_director_pack(s_cont)["preshoot_audit"]["blockers"]}
    chk("16_g12_blocks_kelvin_and_prop_hand_jumps", {"G12_KELVIN_CONTINUITY_JUMP", "G12_PROP_HAND_DISCONTINUITY"}.issubset(b_cont), str(b_cont))

    # Spatial 3D 4-angle Blender export verification
    fp_bo1 = r_ok["spatial_3d_floor_plans"]["BO-1"]
    cam_ids = [c["name"] for c in fp_bo1["blender_custom_scene_payload"]["cameras"]]
    chk("17_generates_4angle_blender_payload", cam_ids == ["BO-1A", "BO-1B", "BO-1C", "BO-1D"], str(cam_ids))

    # JSON UTF-8 roundtrip + hybrid execution mode distinction
    modes = {p["scene_id"]: p["execution_mode"] for p in r_ok["compiled_prompts"]}
    with TemporaryDirectory() as td:
        outp = Path(td) / "pack_v49.json"
        outp.write_text(json.dumps(r_ok, ensure_ascii=False, indent=2), encoding="utf-8")
        loaded = json.loads(outp.read_text(encoding="utf-8"))
        chk("18_roundtrip_and_cluster_vs_single_mode", loaded["schema_version"] == 49 and modes["S02"] == "PRECISION_SINGLE_SHOT_4_6S" and modes["S04"] == "MULTI_BEAT_CLUSTER_8_15S", str(modes))

    passed = sum(1 for _, ok, _ in checks if ok)
    for name, ok, detail in checks:
        print(f"[{'PASS' if ok else 'FAIL'}] {name} :: {detail}")
    print(f"Summary: {passed}/{len(checks)} checks passed.")
    if passed == len(checks):
        print("SELF_TEST_OK")
        return 0
    return 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="V49 Grandmaster AI Director OS — Breakdown, 3D Floor Plan & 12-Gate Pre-Shoot Auditor")
    ap.add_argument("--script-json", type=Path, default=None, help="Đường dẫn kịch bản JSON đầu vào")
    ap.add_argument("--init-template", type=Path, default=None, help="Xuất khung kịch bản JSON mẫu đạt chuẩn V49 ra tệp")
    ap.add_argument("--genre", choices=sorted(GENRE_PROFILES.keys()), default="k4_drama", help="Thể loại dự án")
    ap.add_argument("--export-blender-json", type=Path, default=None, help="Xuất cấu hình 4 góc 3D cho blender_scene_helper.py --custom-scene-json")
    ap.add_argument("--out-pack-json", type=Path, default=None, help="Lưu toàn bộ Director Pack & Prompt đã biên dịch ra JSON")
    ap.add_argument("--self-test", action="store_true", help="Chạy 18 test cases nội bộ")
    args = ap.parse_args(argv)

    if args.self_test:
        return run_self_test()

    if args.init_template:
        tpl = make_sample_script(args.genre)
        args.init_template.parent.mkdir(parents=True, exist_ok=True)
        args.init_template.write_text(json.dumps(tpl, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"WROTE_TEMPLATE: {args.init_template}")
        return 0

    if args.script_json:
        script_data = json.loads(args.script_json.read_text(encoding="utf-8-sig"))
    else:
        script_data = make_sample_script(args.genre)

    pack = audit_and_compile_director_pack(script_data)
    if args.export_blender_json and pack["spatial_3d_floor_plans"]:
        first_bo = next(iter(pack["spatial_3d_floor_plans"].values()))
        args.export_blender_json.parent.mkdir(parents=True, exist_ok=True)
        args.export_blender_json.write_text(
            json.dumps(first_bo["blender_custom_scene_payload"], ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    if args.out_pack_json:
        args.out_pack_json.parent.mkdir(parents=True, exist_ok=True)
        args.out_pack_json.write_text(json.dumps(pack, ensure_ascii=False, indent=2), encoding="utf-8")

    print(json.dumps(pack, ensure_ascii=False, indent=2))
    return 0 if pack["preshoot_audit"]["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
