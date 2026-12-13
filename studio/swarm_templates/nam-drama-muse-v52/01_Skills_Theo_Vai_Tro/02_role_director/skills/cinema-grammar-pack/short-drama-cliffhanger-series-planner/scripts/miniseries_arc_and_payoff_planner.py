#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Short Drama Cliffhanger Series Planner (3-10 Episodes).

Plans and audits connected multi-episode Vietnamese short dramas (HTPM, AVPM, K4)
with strict continuity locks, 2.5s cliffhangers, 25%-35% WS/MLS shot ratios,
empty-tabletop enforcement when SKU_REF is missing, subtle finale-only SKU
integration (SP_*_CUTOUT.png), 0% Bling enforcement for AVPM, 9:16 Safe Zone
verification, and standardized YYMMDD dual-aspect (9:16 + Ngang 16:9) naming.
"""

from __future__ import annotations

import argparse
import copy
import datetime as dt
import json
import os
import re
import sys
import tempfile
from pathlib import Path
from typing import Any, Optional

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")


ALLOWED_BRANDS: tuple[str, ...] = ("HTPM", "AVPM", "K4")
MIN_EPISODES = 3
MAX_EPISODES = 10
CLIFFHANGER_DURATION_SEC = 2.5
WS_MLS_MIN_RATIO = 0.25
WS_MLS_MAX_RATIO = 0.35
DEFAULT_SHOTS_PER_EPISODE = 10
DEFAULT_FPS = 24

# 9:16 TikTok & Reels Safe Zone (1080 x 1920)
CANVAS_9X16 = {"width": 1080, "height": 1920}
SAFE_BOX_UNIVERSAL_9X16 = {
    "x_min": 54,
    "x_max": 884,
    "y_min": 250,
    "y_max": 1545,
}
SAFE_UPPER_X_MAX = 1024
INTERACTION_ZONE_Y_START = 860

SKU_FILENAME_PATTERN = re.compile(r"^SP_[A-Za-z0-9_\-]+_CUTOUT\.png$")
UPPER_UNDERSCORE_FILENAME_RE = re.compile(r"^[A-Z0-9_]+(?:\.mp4)?$")

BLING_EFFECT_KEYWORDS = (
    "bling",
    "glitter",
    "sparkle",
    "gold_dust",
    "kim tuyến",
    "lấp lánh",
    "chói lòa",
)

BRAND_PROFILES: dict[str, dict[str, Any]] = {
    "HTPM": {
        "brand_code": "HTPM",
        "brand_full": "Hằng Thu Pharma",
        "bling_allowed_in_story": False,
        "bling_allowed_in_finale": False,
        "warm_sheen_finale_allowed": True,
        "voice_lufs_target": -14.0,
        "micro_sfx_db_below_voice": -10.5,
        "bgm_non_speech_rms_threshold_dbfs": -38.0,
        "tone_style": "Gia đình hiện đại, ấm áp, đồng cảm sức khỏe phụ nữ",
        "forbidden_claims": [
            "trị dứt điểm",
            "chữa khỏi hoàn toàn",
            "cam kết khỏi 100%",
            "khỏi vĩnh viễn",
            "thần dược",
            "thay thế thuốc chữa bệnh",
            "điều trị tận gốc",
        ],
        "empty_tabletop_negative": (
            "no unbranded supplement bottle, no blank pharma box, no random pill jar, "
            "no generic packaging on table, clean bare tabletop"
        ),
    },
    "AVPM": {
        "brand_code": "AVPM",
        "brand_full": "An Vượng Pharma",
        "bling_allowed_in_story": False,
        "bling_allowed_in_finale": False,
        "warm_sheen_finale_allowed": False,
        "voice_lufs_target": -14.0,
        "micro_sfx_db_below_voice": -11.0,
        "bgm_non_speech_rms_threshold_dbfs": -38.0,
        "tone_style": "Chân thực đời sống gia đình Việt, chuyên gia tin cậy, 0% Bling",
        "forbidden_claims": [
            "trị dứt điểm",
            "chữa khỏi hoàn toàn",
            "cam kết khỏi 100%",
            "khỏi vĩnh viễn",
            "thần dược",
            "thay thế thuốc chữa bệnh",
            "điều trị tận gốc",
            "bảo đảm khỏi",
            "bác sĩ cam kết 100%",
        ],
        "empty_tabletop_negative": (
            "no unbranded bottle, no blank pharma box, no sparkling particles, "
            "no glitter bling effect, clean bare tabletop"
        ),
    },
    "K4": {
        "brand_code": "K4",
        "brand_full": "K4",
        "bling_allowed_in_story": False,
        "bling_allowed_in_finale": False,
        "warm_sheen_finale_allowed": False,
        "voice_lufs_target": -14.0,
        "micro_sfx_db_below_voice": -10.5,
        "bgm_non_speech_rms_threshold_dbfs": -38.0,
        "tone_style": "Phim ngắn kịch tính chân thực điện ảnh, nhịp chắc và cảm xúc sâu",
        "forbidden_claims": [
            "cam kết khỏi 100%",
            "trị dứt điểm",
            "thần dược",
        ],
        "empty_tabletop_negative": (
            "no generic packaging, no blank product box, no random bottle on desk, "
            "clean empty tabletop"
        ),
    },
}

CLIFFHANGER_TEMPLATES: tuple[dict[str, str], ...] = (
    {
        "type": "DOORWAY_REVEAL",
        "preferred_shot_size": "MS",
        "camera_move": "slow_dolly_in_freeze_door_gap",
        "micro_sfx": "sfx_door_latch_soft.mp3",
        "visual_action_vi": "Tiếng gõ cửa vang lên giữa lúc im lặng; nhân vật quay đầu nhìn khe cửa hé mở lộ bóng người bất ngờ.",
        "last_line_cut_vi": "Sao người đứng ngoài cửa lại là...",
        "pull_question_vi": "Ai vừa bất ngờ bước vào đúng khoảnh khắc này?",
    },
    {
        "type": "MESSAGE_OR_DOCUMENT_SHOCK",
        "preferred_shot_size": "CU",
        "camera_move": "micro_push_in_to_hands_and_eyes",
        "micro_sfx": "sfx_paper_rustle_sharp.mp3",
        "visual_action_vi": "Ngón tay khựng lại trên tờ giấy/màn hình; đồng tử giãn nhẹ khi dòng thông tin bất ngờ hiện rõ.",
        "last_line_cut_vi": "Khoan đã, ngày ghi trên đây không khớp với...",
        "pull_question_vi": "Dòng sự thật bị che giấu trên tờ giấy là gì?",
    },
    {
        "type": "EAVESDROP_REVERSAL",
        "preferred_shot_size": "CU",
        "camera_move": "rack_focus_foreground_shoulder_to_face",
        "micro_sfx": "sfx_breath_catch_roomtone.mp3",
        "visual_action_vi": "Nhân vật đứng khựng sau vách cửa nghe trọn một câu nói làm đảo lộn toàn bộ suy đoán.",
        "last_line_cut_vi": "Hóa ra suốt thời gian qua, chuyện đó vốn dĩ...",
        "pull_question_vi": "Bí mật đằng sau cuộc trò chuyện vừa bị nghe lén là gì?",
    },
    {
        "type": "FREEZE_ACTION_CONFRONTATION",
        "preferred_shot_size": "MS",
        "camera_move": "locked_two_shot_eye_line_tension",
        "micro_sfx": "sfx_heartbeat_low_pulse.mp3",
        "visual_action_vi": "Hai ánh mắt chạm thẳng nhau qua mặt bàn trống; câu hỏi chất vấn buông xuống ngay trước giây trả lời.",
        "last_line_cut_vi": "Vậy tối hôm đó, anh đã giấu em điều gì?",
        "pull_question_vi": "Liệu nhân vật có nói ra sự thật ngay lúc đối chất?",
    },
    {
        "type": "PROP_DISCOVERY",
        "preferred_shot_size": "CU",
        "camera_move": "top_down_tilt_reveal_prop",
        "micro_sfx": "sfx_drawer_slide_click.mp3",
        "visual_action_vi": "Ngăn kéo bật mở lộ đúng đạo cụ khóa continuity nằm khuất dưới đáy cùng ánh nhìn sững sờ.",
        "last_line_cut_vi": "Tại sao món đồ này lại nằm ở đây?",
        "pull_question_vi": "Món đạo cụ thất lạc giải mã nút thắt nào ở tập sau?",
    },
)

SHOT_SIZE_TO_VN = {
    "WS/MLS": "Toàn (T)",
    "MS": "Trung (Tr)",
    "CU": "Cận (C)",
}


def validate_sku_ref(sku_ref: Optional[str]) -> dict[str, Any]:
    """Validate whether SKU_REF points to a genuine SP_*_CUTOUT.png asset."""
    if sku_ref is None:
        return {
            "is_valid": False,
            "filename": "",
            "raw_ref": "",
            "reason": "MISSING_SKU_REF",
        }
    raw = str(sku_ref).strip()
    if not raw or raw.upper() in {"NONE", "NULL", "N/A", "TBD", "MISSING"}:
        return {
            "is_valid": False,
            "filename": "",
            "raw_ref": raw,
            "reason": "MISSING_SKU_REF",
        }
    basename = raw.replace("\\", "/").split("/")[-1].strip()
    if not SKU_FILENAME_PATTERN.match(basename):
        return {
            "is_valid": False,
            "filename": basename,
            "raw_ref": raw,
            "reason": "INVALID_SKU_FORMAT_MUST_BE_SP_STAR_CUTOUT_PNG",
        }
    return {
        "is_valid": True,
        "filename": basename,
        "raw_ref": raw,
        "reason": "VALID_SKU_CUTOUT",
    }


def validate_safe_zone_box(box: dict[str, Any]) -> dict[str, Any]:
    """Check a 1080x1920 overlay box against the 5 TikTok/Reels black zones."""
    box_id = str(box.get("id", "overlay"))
    x = int(box["x"])
    y = int(box["y"])
    w = int(box["width"])
    h = int(box["height"])
    x2 = x + w
    y2 = y + h
    violations: list[str] = []

    if w <= 0 or h <= 0:
        violations.append(f"{box_id}: invalid non-positive size ({w}x{h})")
    if y < SAFE_BOX_UNIVERSAL_9X16["y_min"]:
        violations.append(f"{box_id}: overlaps TOP black zone (y={y} < 250)")
    if y2 > SAFE_BOX_UNIVERSAL_9X16["y_max"]:
        violations.append(f"{box_id}: overlaps BOTTOM black zone (y2={y2} > 1545)")
    if x < SAFE_BOX_UNIVERSAL_9X16["x_min"]:
        violations.append(f"{box_id}: overlaps LEFT black zone (x={x} < 54)")
    if y < INTERACTION_ZONE_Y_START and x2 > SAFE_UPPER_X_MAX:
        violations.append(
            f"{box_id}: overlaps UPPER-RIGHT black zone (x2={x2} > 1024 at y={y})"
        )
    if y2 > INTERACTION_ZONE_Y_START and x2 > SAFE_BOX_UNIVERSAL_9X16["x_max"]:
        violations.append(
            f"{box_id}: overlaps LOWER-RIGHT interaction column (x2={x2} > 884 at y2={y2})"
        )

    strict_universal_ok = (
        x >= SAFE_BOX_UNIVERSAL_9X16["x_min"]
        and x2 <= SAFE_BOX_UNIVERSAL_9X16["x_max"]
        and y >= SAFE_BOX_UNIVERSAL_9X16["y_min"]
        and y2 <= SAFE_BOX_UNIVERSAL_9X16["y_max"]
        and w > 0
        and h > 0
    )
    return {
        "id": box_id,
        "valid": len(violations) == 0,
        "strict_universal_ok": strict_universal_ok,
        "violations": violations,
    }


def clamp_box_to_universal_safe_zone(box: dict[str, Any]) -> dict[str, Any]:
    """Clamp any 9:16 overlay box strictly inside X=54..884, Y=250..1545."""
    max_w = SAFE_BOX_UNIVERSAL_9X16["x_max"] - SAFE_BOX_UNIVERSAL_9X16["x_min"]
    max_h = SAFE_BOX_UNIVERSAL_9X16["y_max"] - SAFE_BOX_UNIVERSAL_9X16["y_min"]
    w = max(1, min(int(box["width"]), max_w))
    h = max(1, min(int(box["height"]), max_h))
    x = max(
        SAFE_BOX_UNIVERSAL_9X16["x_min"],
        min(int(box["x"]), SAFE_BOX_UNIVERSAL_9X16["x_max"] - w),
    )
    y = max(
        SAFE_BOX_UNIVERSAL_9X16["y_min"],
        min(int(box["y"]), SAFE_BOX_UNIVERSAL_9X16["y_max"] - h),
    )
    clamped = dict(box)
    clamped.update({"x": x, "y": y, "width": w, "height": h})
    return clamped


def validate_deliverable_filename(
    filename: str, brand: str, date_yymmdd: str
) -> dict[str, Any]:
    """Validate Studio final naming convention: '<YYMMDD> <Brand> <tên tiếng Việt> final.mp4'."""
    norm = filename.replace("\\", "/")
    is_horizontal = norm.startswith("Ngang/")
    leaf = norm.split("/")[-1]
    errors: list[str] = []

    if UPPER_UNDERSCORE_FILENAME_RE.match(leaf):
        errors.append(f"Forbidden uppercase-underscore filename style: {leaf}")
    expected_prefix = f"{date_yymmdd} {brand} "
    if not leaf.startswith(expected_prefix):
        errors.append(f"Filename must start with '{expected_prefix}': {leaf}")
    if not leaf.endswith(" final.mp4"):
        errors.append(f"Filename must end with ' final.mp4': {leaf}")
    if "_" in leaf:
        errors.append(f"Filename must use Vietnamese spaces, not underscores: {leaf}")

    return {
        "filename": filename,
        "is_horizontal": is_horizontal,
        "valid": len(errors) == 0,
        "errors": errors,
    }


def compute_ws_mls_count(shot_count: int) -> int:
    """Return WS/MLS shot count within [25%, 35%], preferring closest to 30%."""
    if shot_count < 6 and shot_count != 4:
        raise ValueError(
            f"shot_count={shot_count} cannot mathematically satisfy 25%-35% WS/MLS; use >= 6."
        )
    candidates = [
        k
        for k in range(1, shot_count)
        if WS_MLS_MIN_RATIO - 1e-9 <= (k / shot_count) <= WS_MLS_MAX_RATIO + 1e-9
    ]
    if not candidates:
        raise ValueError(
            f"No integer WS/MLS count satisfies 25%-35% for shot_count={shot_count}."
        )
    return min(candidates, key=lambda k: (abs((k / shot_count) - 0.30), k))


def build_shot_size_sequence(
    shot_count: int, ws_count: int, end_shot_size: str
) -> list[str]:
    """Build shot-size sequence with exact WS/MLS count and zero consecutive repeats."""
    if end_shot_size not in ("MS", "CU"):
        end_shot_size = "CU"
    seq: list[Optional[str]] = [None] * shot_count
    seq[0] = "WS/MLS"
    last_ws = 0

    remaining_ws = ws_count - 1
    if remaining_ws > 0:
        span = shot_count - 2  # keep final shot non-WS/MLS for cliffhanger/coda
        for idx in range(1, remaining_ws + 1):
            pos = round(idx * span / (remaining_ws + 1))
            pos = max(2, min(shot_count - 2, pos))
            while seq[pos] is not None and pos < shot_count - 2:
                pos += 1
            while seq[pos] is not None and pos > 2:
                pos -= 1
            seq[pos] = "WS/MLS"
            if pos > last_ws:
                last_ws = pos

    seq[-1] = end_shot_size

    # Fill internal gaps between WS/MLS markers left-to-right alternating MS/CU
    toggle = 0
    for i in range(1, last_ws):
        if seq[i] is None:
            seq[i] = "MS" if toggle % 2 == 0 else "CU"
            toggle += 1
        else:
            toggle = 0

    # Fill final gap (last_ws .. shot_count - 2) right-to-left from end_shot_size
    for i in range(shot_count - 2, last_ws, -1):
        if seq[i] is None:
            nxt = seq[i + 1]
            seq[i] = "CU" if nxt == "MS" else "MS"

    return [str(s) for s in seq]


def build_wave_durations(
    shot_count: int, has_cliffhanger: bool, is_finale: bool
) -> list[float]:
    """Generate Wave Pacing durations (no 3+ identical consecutive durations)."""
    pattern = (3.6, 3.1, 2.4, 3.8, 2.9, 2.6, 3.4, 2.8, 3.3, 2.7)
    durations: list[float] = []
    for idx in range(shot_count):
        if idx == shot_count - 1:
            if has_cliffhanger:
                durations.append(CLIFFHANGER_DURATION_SEC)
            elif is_finale:
                durations.append(4.2)
            else:
                durations.append(3.2)
        else:
            durations.append(pattern[idx % len(pattern)])
    return durations


def scan_forbidden_claims(texts: list[str], brand: str) -> list[dict[str, str]]:
    """Scan dialogue/title/hook texts against brand compliance forbidden phrases."""
    profile = BRAND_PROFILES[brand]
    findings: list[dict[str, str]] = []
    for idx, text in enumerate(texts):
        low = text.lower()
        for phrase in profile["forbidden_claims"]:
            if phrase.lower() in low:
                findings.append(
                    {
                        "text_index": str(idx),
                        "phrase": phrase,
                        "excerpt": text[:120],
                    }
                )
    return findings


def _default_brief(brand: str, episodes: int) -> dict[str, Any]:
    """Provide an authentic domain brief when --series-brief-json is omitted."""
    sku_default = "SP_HTPM_DIEU_KINH_CUTOUT.png" if brand == "HTPM" else ""
    base_beats = [
        {
            "title": "Ánh đèn khuya phòng khách",
            "core_conflict": "Hai vợ chồng lệch nhịp sinh hoạt, người chờ cơm lặng lẽ bên cuốn sổ cũ.",
        },
        {
            "title": "Trang giấy gấp mép",
            "core_conflict": "Phát hiện ghi chú ngày tháng lạ khiến nghi vấn âm thầm dâng lên.",
        },
        {
            "title": "Cuộc hẹn giấu tên",
            "core_conflict": "Tin nhắn nhắc lịch bất ngờ làm mọi hiểu lầm chạm ngưỡng đối thoại.",
        },
        {
            "title": "Khoảng lặng sau cánh cửa",
            "core_conflict": "Nghe lén một câu trao đổi ngắn làm đảo ngược hoàn toàn góc nhìn.",
        },
        {
            "title": "Chiếc chìa khóa trong ngăn tủ",
            "core_conflict": "Manh mối trong tủ gỗ mở ra lý do thật sự của những đêm về muộn.",
        },
        {
            "title": "Bữa tối không lời trách móc",
            "core_conflict": "Cuộc đối chất dịu xuống khi chứng cứ chăm lo thầm lặng lộ diện.",
        },
        {
            "title": "Mảnh hóa đơn mờ chữ",
            "core_conflict": "Sự thật về lịch kiểm tra sức khỏe định kỳ được xác nhận rõ ràng.",
        },
        {
            "title": "Cơn mưa tạnh trước hiên",
            "core_conflict": "Cả hai đối diện trung thực với nỗi lo sức khỏe và áp lực gia đình.",
        },
        {
            "title": "Lời hứa giữ nhịp bình yên",
            "core_conflict": "Tháo bỏ rào cản im lặng, mở đầu thói quen quan tâm mỗi tối.",
        },
        {
            "title": "Hơi ấm căn bếp nhỏ",
            "core_conflict": "Hòa giải trọn vẹn, giữ thói quen chăm sóc sức khỏe bền bỉ bên nhau.",
        },
    ]
    selected_beats = base_beats[: episodes - 1] + [base_beats[-1]]
    return {
        "series_title": "Nhịp Nhà Sau Giờ Tan Ca",
        "premise": (
            "Chuyện gia đình hiện đại từ hiểu lầm im lặng đến thấu hiểu và chăm lo "
            "sức khỏe bền vững."
        ),
        "sku_ref": sku_default,
        "shots_per_episode": DEFAULT_SHOTS_PER_EPISODE,
        "characters": [
            {
                "id": "char_minh_anh",
                "name": "Minh Anh",
                "role": "Vợ / Nhân viên văn phòng",
                "appearance_lock": "Nữ 30 tuổi, tóc buộc gọn sau gáy, gương mặt tự nhiên",
                "wardrobe_lock": "Áo sơ mi lụa màu kem nhạt, quần âu nâu sáng",
                "accessories_lock": "Nhẫn cưới mảnh tay trái, đồng hồ dây da nâu",
            },
            {
                "id": "char_quang_huy",
                "name": "Quang Huy",
                "role": "Chồng / Kỹ sư dự án",
                "appearance_lock": "Nam 32 tuổi, tóc cắt gọn, dáng người cao vừa",
                "wardrobe_lock": "Áo polo xanh than đậm",
                "accessories_lock": "Túi vải xám đặt cố định cạnh giá giày",
            },
        ],
        "recurring_props": [
            {
                "prop_id": "prop_so_ghi_chu",
                "name": "Cuốn sổ tay bìa vải xám",
                "visual_lock": "Sổ A5 bìa vải xám nhạt, mép trên kẹp bút kim loại bạc",
                "introduced_episode": 1,
                "payoff_episode": episodes,
            },
            {
                "prop_id": "prop_tach_tra_su",
                "name": "Tách trà sứ trắng men lì",
                "visual_lock": "Tách sứ trắng trơn không hoa văn đặt trên đế lót gỗ sồi",
                "introduced_episode": 1,
                "payoff_episode": episodes,
            },
        ],
        "episode_beats": selected_beats,
    }


def _normalize_characters(raw_chars: list[dict[str, Any]]) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    for idx, ch in enumerate(raw_chars):
        cid = str(ch.get("id") or f"char_{idx + 1}")
        normalized.append(
            {
                "id": cid,
                "name": str(ch.get("name") or f"Nhân vật {idx + 1}"),
                "role": str(ch.get("role") or "Nhân vật chính"),
                "appearance_lock": str(
                    ch.get("appearance_lock")
                    or "Khóa nguyên khuôn mặt, kiểu tóc và dáng vóc xuyên suốt các tập"
                ),
                "wardrobe_lock": str(
                    ch.get("wardrobe_lock") or "Trang phục tông trung tính cố định"
                ),
                "accessories_lock": str(
                    ch.get("accessories_lock") or "Phụ kiện cố định không thay đổi"
                ),
            }
        )
    return normalized


def _normalize_props(
    raw_props: list[dict[str, Any]], total_episodes: int
) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    for idx, prop in enumerate(raw_props):
        intro_ep = max(1, min(total_episodes, int(prop.get("introduced_episode", 1))))
        payoff_ep = max(
            intro_ep, min(total_episodes, int(prop.get("payoff_episode", total_episodes)))
        )
        normalized.append(
            {
                "prop_id": str(prop.get("prop_id") or f"prop_{idx + 1}"),
                "name": str(prop.get("name") or f"Đạo cụ {idx + 1}"),
                "visual_lock": str(
                    prop.get("visual_lock")
                    or "Khóa nguyên màu sắc, chất liệu và kích thước"
                ),
                "introduced_episode": intro_ep,
                "payoff_episode": payoff_ep,
            }
        )
    return normalized


def _arc_role_for_episode(ep_num: int, total_episodes: int) -> str:
    if ep_num == 1:
        return "SETUP_AND_INCITING_HOOK"
    if ep_num == total_episodes:
        return "CLIMAX_RESOLUTION_AND_FINALE_PAYOFF"
    if ep_num == total_episodes - 1:
        return "CRISIS_PRE_FINALE"
    if ep_num == max(2, (total_episodes + 1) // 2):
        return "MIDPOINT_TWIST"
    return "ESCALATION_LAYER"


def _build_episode_overlays(
    ep_num: int, total_episodes: int, title: str, has_subtle_sku: bool
) -> list[dict[str, Any]]:
    """Build 9:16 Safe-Zone-compliant overlay boxes (X=54..884, Y=250..1545)."""
    overlays = [
        clamp_box_to_universal_safe_zone(
            {
                "id": f"ep{ep_num}_badge",
                "role": "EPISODE_BADGE",
                "text": f"TẬP {ep_num:02d}/{total_episodes:02d}",
                "x": 64,
                "y": 270,
                "width": 230,
                "height": 58,
            }
        ),
        clamp_box_to_universal_safe_zone(
            {
                "id": f"ep{ep_num}_title",
                "role": "EPISODE_TITLE_HOOK",
                "text": title,
                "x": 64,
                "y": 344,
                "width": 780,
                "height": 96,
            }
        ),
        clamp_box_to_universal_safe_zone(
            {
                "id": f"ep{ep_num}_subtitle",
                "role": "DIALOGUE_SUBTITLE",
                "text": "Phụ đề thoại chuẩn 2 dòng gọn (5-7 từ/dòng)",
                "x": 84,
                "y": 1350,
                "width": 760,
                "height": 145,
            }
        ),
    ]
    if has_subtle_sku:
        overlays.append(
            clamp_box_to_universal_safe_zone(
                {
                    "id": f"ep{ep_num}_finale_sku_card",
                    "role": "SUBTLE_FINALE_SKU_OVERLAY",
                    "text": "Hiển thị SP_*_CUTOUT.png tinh tế ở cảnh Coda cuối",
                    "x": 580,
                    "y": 1060,
                    "width": 280,
                    "height": 260,
                }
            )
        )
    return overlays


def _build_episode_shots(
    ep_num: int,
    total_episodes: int,
    shot_sizes: list[str],
    durations: list[float],
    brand_profile: dict[str, Any],
    cliffhanger_tpl: Optional[dict[str, str]],
    sku_info: dict[str, Any],
    active_prop_ids: list[str],
    location: str,
    lighting_kelvin: int,
    fps: int,
) -> list[dict[str, Any]]:
    is_finale = ep_num == total_episodes
    allow_finale_sku = is_finale and sku_info["is_valid"]
    shots: list[dict[str, Any]] = []
    t_cursor = 0.0

    for idx, (ssize, dur) in enumerate(zip(shot_sizes, durations)):
        shot_no = idx + 1
        is_last = idx == len(shot_sizes) - 1
        is_cliff_shot = (not is_finale) and is_last
        is_finale_coda = is_finale and is_last

        if idx == 0 and ep_num > 1:
            beat_purpose = "CONTINUITY_BRIDGE_PAYOFF_FROM_PREV_CLIFFHANGER"
            visual_note = (
                f"Nối khớp trực tiếp rắc-co từ điểm treo Tập {ep_num - 1} tại {location} "
                f"({lighting_kelvin}K), giải đáp ngay trong 3.0s đầu."
            )
        elif is_cliff_shot and cliffhanger_tpl is not None:
            beat_purpose = f"CLIFFHANGER_2_5S_{cliffhanger_tpl['type']}"
            visual_note = cliffhanger_tpl["visual_action_vi"]
        elif is_finale_coda and allow_finale_sku:
            beat_purpose = "FINALE_EMOTIONAL_CODA_WITH_SUBTLE_SKU"
            visual_note = (
                f"Khung cảnh ấm áp sau khi hóa giải mâu thuẫn; đặt tinh tế sản phẩm thật "
                f"({sku_info['filename']}) ở góc bàn tự nhiên, không phóng đại lộ liễu."
            )
        elif is_finale_coda:
            beat_purpose = "FINALE_EMOTIONAL_RESOLUTION_EMPTY_TABLETOP"
            visual_note = (
                "Cảnh kết ấm áp trọn vẹn cảm xúc; mặt bàn giữ trống hoàn toàn vì thiếu SKU_REF."
            )
        else:
            beat_purpose = "STORY_ESCALATION_BEAT" if ssize != "WS/MLS" else "SPATIAL_ESTABLISH_AND_BLOCKING"
            visual_note = (
                f"Cỡ cảnh {ssize} ({SHOT_SIZE_TO_VN[ssize]}) giữ đúng trục 180°, "
                f"khóa đạo cụ {active_prop_ids}."
            )

        shot_has_sku = bool(is_finale_coda and allow_finale_sku)
        tabletop_lock = "LOCKED_TO_VALIDATED_SKU_REF" if shot_has_sku else "EMPTY_TABLETOP_LOCKED"
        prompt_negative = "" if shot_has_sku else brand_profile["empty_tabletop_negative"]

        shots.append(
            {
                "shot_index": shot_no,
                "shot_size": ssize,
                "shot_size_vn": SHOT_SIZE_TO_VN[ssize],
                "duration_sec": round(dur, 2),
                "duration_frames": round(dur * fps),
                "start_sec": round(t_cursor, 2),
                "end_sec": round(t_cursor + dur, 2),
                "beat_purpose": beat_purpose,
                "visual_direction_vi": visual_note,
                "tabletop_lock": tabletop_lock,
                "sku_cutout_ref": sku_info["filename"] if shot_has_sku else None,
                "bling_effect_enabled": False,
                "prompt_negative_lock": prompt_negative,
                "flow_generation": {
                    "video_mode": "reference",
                    "aspect_targets": ["9:16", "16:9"],
                    "seconds_requested": max(3, int(round(dur))),
                },
                "micro_sfx": (
                    cliffhanger_tpl["micro_sfx"]
                    if is_cliff_shot and cliffhanger_tpl
                    else ("sfx_pop_clean.mp3" if idx in (2, 5) else None)
                ),
            }
        )
        t_cursor += dur

    return shots


def plan_miniseries(
    brief: Optional[dict[str, Any]],
    episodes: int = 5,
    brand: str = "HTPM",
    date_yymmdd: Optional[str] = None,
) -> dict[str, Any]:
    """Build a complete, audited 3-10 episode connected short-drama plan."""
    if not isinstance(episodes, int) or episodes < MIN_EPISODES or episodes > MAX_EPISODES:
        raise ValueError(
            f"Số tập phải nằm trong khoảng {MIN_EPISODES}–{MAX_EPISODES} (nhận được: {episodes})."
        )
    brand_code = brand.strip().upper()
    if brand_code not in ALLOWED_BRANDS:
        raise ValueError(
            f"Thương hiệu không hợp lệ: {brand!r}. Chỉ hỗ trợ: {ALLOWED_BRANDS}."
        )

    brand_profile = BRAND_PROFILES[brand_code]
    merged_brief = copy.deepcopy(_default_brief(brand_code, episodes))
    if brief:
        for key, value in brief.items():
            if value is not None:
                merged_brief[key] = value

    yymmdd = str(
        date_yymmdd
        or merged_brief.get("date_yymmdd")
        or dt.datetime.now().strftime("%y%m%d")
    ).strip()
    fps = int(merged_brief.get("fps", DEFAULT_FPS))
    shots_per_ep = int(merged_brief.get("shots_per_episode", DEFAULT_SHOTS_PER_EPISODE))
    ws_per_ep = compute_ws_mls_count(shots_per_ep)

    sku_info = validate_sku_ref(merged_brief.get("sku_ref"))
    characters = _normalize_characters(merged_brief.get("characters", []))
    props = _normalize_props(merged_brief.get("recurring_props", []), episodes)
    beats = list(merged_brief.get("episode_beats", []))

    wardrobe_map = {ch["id"]: ch["wardrobe_lock"] for ch in characters}
    day_locations = (
        ("Phòng khách căn hộ buổi tối", "NIGHT_INTERIOR", 3400),
        ("Bàn làm việc hành lang khuya", "NIGHT_INTERIOR", 3400),
        ("Phòng bếp ánh đèn vàng", "NIGHT_INTERIOR", 3200),
        ("Hiên nhà sáng sớm", "MORNING_INTERIOR", 5200),
    )

    planned_episodes: list[dict[str, Any]] = []
    prev_closing_bridge: Optional[dict[str, Any]] = None

    for ep_num in range(1, episodes + 1):
        is_finale = ep_num == episodes
        beat = beats[ep_num - 1] if ep_num - 1 < len(beats) else {}
        ep_title = str(beat.get("title") or f"Nút thắt số {ep_num}")
        ep_conflict = str(
            beat.get("core_conflict")
            or f"Đẩy cao mâu thuẫn tập {ep_num} và mở manh mối mới."
        )

        # Keep direct continuity from ep[k].closing -> ep[k+1].opening
        if prev_closing_bridge is not None:
            opening_state = copy.deepcopy(prev_closing_bridge)
            loc = opening_state["location"]
            tod = opening_state["time_of_day"]
            kelvin = opening_state["lighting_kelvin"]
        else:
            loc, tod, kelvin = day_locations[0]
            opening_state = {
                "location": loc,
                "time_of_day": tod,
                "lighting_kelvin": kelvin,
                "wardrobe_map": copy.deepcopy(wardrobe_map),
                "active_prop_ids": [p["prop_id"] for p in props if p["introduced_episode"] <= ep_num],
                "tabletop_state": "EMPTY_BARE_TABLE",
            }

        active_props = [
            p["prop_id"]
            for p in props
            if p["introduced_episode"] <= ep_num <= p["payoff_episode"]
        ]
        if not active_props and props:
            active_props = [props[0]["prop_id"]]

        # Rotate cliffhanger template for ep 1..N-1 (never repeat consecutive type)
        cliff_tpl = (
            CLIFFHANGER_TEMPLATES[(ep_num - 1) % len(CLIFFHANGER_TEMPLATES)]
            if not is_finale
            else None
        )
        end_shot_size = cliff_tpl["preferred_shot_size"] if cliff_tpl else "MS"
        shot_sizes = build_shot_size_sequence(shots_per_ep, ws_per_ep, end_shot_size)
        durations = build_wave_durations(
            shots_per_ep, has_cliffhanger=not is_finale, is_finale=is_finale
        )

        allow_finale_sku = bool(is_finale and sku_info["is_valid"])
        closing_state = {
            "location": loc,
            "time_of_day": tod,
            "lighting_kelvin": kelvin,
            "wardrobe_map": copy.deepcopy(wardrobe_map),
            "active_prop_ids": active_props,
            "tabletop_state": (
                f"SUBTLE_SKU_{sku_info['filename']}"
                if allow_finale_sku
                else "EMPTY_BARE_TABLE"
            ),
        }

        shots = _build_episode_shots(
            ep_num=ep_num,
            total_episodes=episodes,
            shot_sizes=shot_sizes,
            durations=durations,
            brand_profile=brand_profile,
            cliffhanger_tpl=cliff_tpl,
            sku_info=sku_info,
            active_prop_ids=active_props,
            location=loc,
            lighting_kelvin=kelvin,
            fps=fps,
        )

        overlays_9x16 = _build_episode_overlays(
            ep_num=ep_num,
            total_episodes=episodes,
            title=ep_title,
            has_subtle_sku=allow_finale_sku,
        )

        if not is_finale:
            prod_block = {
                "allowed": False,
                "mode": "FORBIDDEN_BEFORE_FINALE",
                "empty_tabletop_lock": True,
                "sku_cutout_file": None,
                "reason": "Khóa 100% không lồng sản phẩm ở các tập dẫn chuyện (1..N-1).",
            }
        elif sku_info["is_valid"]:
            prod_block = {
                "allowed": True,
                "mode": "SUBTLE_FINALE_STORY_PAYOFF",
                "empty_tabletop_lock": False,
                "sku_cutout_file": sku_info["filename"],
                "placement_shot_index": shots_per_ep,
                "reason": "Chỉ lồng tinh tế ở cảnh kết Tập Kết sau khi giải tỏa trọn vẹn drama.",
            }
        else:
            prod_block = {
                "allowed": False,
                "mode": "LOCKED_EMPTY_TABLETOP_MISSING_SKU",
                "empty_tabletop_lock": True,
                "sku_cutout_file": None,
                "reason": (
                    f"Thiếu/sai SKU_REF ({sku_info['reason']}) -> khóa cứng mặt bàn trống "
                    "ngay cả ở Tập Kết, cấm AI bịa chai lọ."
                ),
            }

        ws_actual = sum(1 for s in shots if s["shot_size"] == "WS/MLS")
        total_dur = round(sum(s["duration_sec"] for s in shots), 2)
        base_file = f"{yymmdd} {brand_code} Tập {ep_num:02d} {ep_title} final.mp4"

        ep_obj: dict[str, Any] = {
            "episode_number": ep_num,
            "title": ep_title,
            "arc_role": _arc_role_for_episode(ep_num, episodes),
            "core_conflict": ep_conflict,
            "total_duration_sec": total_dur,
            "fps": fps,
            "ws_mls_count": ws_actual,
            "shot_count": len(shots),
            "ws_mls_ratio": round(ws_actual / len(shots), 4),
            "opening_bridge_state": opening_state,
            "closing_bridge_state": closing_state,
            "opening_hook": {
                "duration_sec": 3.0,
                "inherited_bridge_state": copy.deepcopy(opening_state),
                "hook_note_vi": (
                    "Mở màn cuốn người xem trong 3 giây đầu bằng hành động và không khí."
                    if ep_num == 1
                    else f"Giải tỏa ngay điểm treo Tập {ep_num - 1} giữ nguyên trang phục & bối cảnh."
                ),
            },
            "cliffhanger": (
                {
                    "enabled": True,
                    "duration_sec": CLIFFHANGER_DURATION_SEC,
                    "type": cliff_tpl["type"],
                    "last_line_cut_vi": cliff_tpl["last_line_cut_vi"],
                    "pull_question_vi": cliff_tpl["pull_question_vi"],
                    "micro_sfx": cliff_tpl["micro_sfx"],
                    "bridge_state": copy.deepcopy(closing_state),
                }
                if cliff_tpl
                else {
                    "enabled": False,
                    "duration_sec": 0.0,
                    "type": "FINALE_PAYOFF_NO_CLIFFHANGER",
                    "resolution_note_vi": "Đóng trọn vòng cung cảm xúc và trả toàn bộ đạo cụ xuyên tập.",
                    "bridge_state": copy.deepcopy(closing_state),
                }
            ),
            "product_integration": prod_block,
            "bling_allowed": False,
            "safe_zone_9x16_overlays": overlays_9x16,
            "audio_spec": {
                "voice_lufs_target": brand_profile["voice_lufs_target"],
                "micro_sfx_db_below_voice": brand_profile["micro_sfx_db_below_voice"],
                "bgm_rule": "skip_if_non_speech_rms_gt_-38_dbfs",
                "allow_cheap_boom_sfx": False,
            },
            "deliverables": {
                "vertical_9x16": base_file,
                "horizontal_16x9": f"Ngang\\{base_file}",
                "flow_video_mode": "reference",
            },
            "shots": shots,
        }
        planned_episodes.append(ep_obj)
        prev_closing_bridge = closing_state

    plan = {
        "schema_version": "V17_SHORT_DRAMA_SERIES_1.0",
        "series_title": str(merged_brief.get("series_title") or "Phim Ngắn Liên Hoàn"),
        "premise": str(merged_brief.get("premise") or ""),
        "brand": brand_code,
        "brand_profile": brand_profile,
        "date_yymmdd": yymmdd,
        "episodes_count": episodes,
        "sku_validation": sku_info,
        "continuity_bible": {
            "characters": characters,
            "recurring_props": props,
            "bridge_continuity_policy": "LOCKED_CROSS_EPISODE_BRIDGE",
            "tabletop_policy": (
                "SUBTLE_FINALE_ONLY_WITH_SP_CUTOUT"
                if sku_info["is_valid"]
                else "EMPTY_TABLETOP_ALL_EPISODES_MISSING_SKU"
            ),
        },
        "episodes": planned_episodes,
    }
    plan["audit"] = audit_series_plan(plan)
    return plan


def audit_series_plan(plan: dict[str, Any]) -> dict[str, Any]:
    """Independently audit a series plan against all Studio & V17 short-drama rules."""
    errors: list[str] = []
    warnings: list[str] = []

    brand = str(plan.get("brand", "")).upper()
    if brand not in ALLOWED_BRANDS:
        errors.append(f"INVALID_BRAND: {brand!r}")
        return {"status": "FAIL", "errors": errors, "warnings": warnings, "metrics": {}}

    episodes_list = plan.get("episodes", [])
    ep_count = len(episodes_list)
    if ep_count < MIN_EPISODES or ep_count > MAX_EPISODES:
        errors.append(f"EPISODE_COUNT_OUT_OF_RANGE: {ep_count} (require 3..10)")

    sku_info = validate_sku_ref(plan.get("sku_validation", {}).get("raw_ref"))
    if not sku_info["is_valid"]:
        warnings.append(
            f"SKU_REF_MISSING_OR_INVALID ({sku_info['reason']}): tabletop locked empty."
        )

    total_shots = 0
    total_ws = 0
    prev_cliff_type: Optional[str] = None
    all_texts: list[str] = [str(plan.get("series_title", "")), str(plan.get("premise", ""))]
    yymmdd = str(plan.get("date_yymmdd", ""))

    for idx, ep in enumerate(episodes_list):
        ep_num = int(ep.get("episode_number", idx + 1))
        is_finale = ep_num == ep_count
        shots = ep.get("shots", [])
        if not shots:
            errors.append(f"EP{ep_num}_NO_SHOTS")
            continue

        ws_ep = sum(1 for s in shots if s.get("shot_size") == "WS/MLS")
        ep_ratio = ws_ep / len(shots)
        total_shots += len(shots)
        total_ws += ws_ep

        if not (WS_MLS_MIN_RATIO - 1e-9 <= ep_ratio <= WS_MLS_MAX_RATIO + 1e-9):
            errors.append(
                f"EP{ep_num}_WS_MLS_OUT_OF_RANGE: {ep_ratio:.3f} (require 0.25..0.35)"
            )

        # Zero consecutive identical shot sizes
        for s_i in range(1, len(shots)):
            if shots[s_i].get("shot_size") == shots[s_i - 1].get("shot_size"):
                errors.append(
                    f"EP{ep_num}_JUMP_CUT_SAME_SHOT_SIZE at shot {s_i + 1}: {shots[s_i].get('shot_size')}"
                )

        # Wave pacing: no 4 consecutive identical durations
        durs = [float(s.get("duration_sec", 0.0)) for s in shots]
        for s_i in range(len(durs) - 3):
            if durs[s_i] == durs[s_i + 1] == durs[s_i + 2] == durs[s_i + 3]:
                errors.append(f"EP{ep_num}_MONOTONE_PACING at shot {s_i + 1}")

        # Cliffhanger 2.5s check for episodes 1..N-1
        cliff = ep.get("cliffhanger", {})
        if not is_finale:
            if not cliff.get("enabled"):
                errors.append(f"EP{ep_num}_MISSING_CLIFFHANGER")
            if abs(float(cliff.get("duration_sec", 0.0)) - CLIFFHANGER_DURATION_SEC) > 1e-6:
                errors.append(
                    f"EP{ep_num}_CLIFFHANGER_DURATION_NOT_2_5S: {cliff.get('duration_sec')}"
                )
            ctype = cliff.get("type")
            if ctype and ctype == prev_cliff_type:
                errors.append(f"EP{ep_num}_REPEATED_CLIFFHANGER_TYPE: {ctype}")
            prev_cliff_type = ctype

        # Cross-episode continuity bridge check
        if idx > 0:
            prev_close = episodes_list[idx - 1].get("closing_bridge_state", {})
            curr_open = ep.get("opening_bridge_state", {})
            for field in ("location", "time_of_day", "lighting_kelvin", "wardrobe_map"):
                if prev_close.get(field) != curr_open.get(field):
                    errors.append(
                        f"CONTINUITY_BRIDGE_MISMATCH_EP{ep_num - 1}_TO_EP{ep_num}: field={field}"
                    )

        # Product placement & empty tabletop rules
        prod = ep.get("product_integration", {})
        if not is_finale and prod.get("allowed"):
            errors.append(f"EP{ep_num}_PREMATURE_PRODUCT_PLACEMENT")
        if is_finale and not sku_info["is_valid"]:
            if prod.get("allowed") or not prod.get("empty_tabletop_lock"):
                errors.append(
                    f"EP{ep_num}_MISSING_SKU_MUST_LOCK_EMPTY_TABLETOP"
                )
        for shot in shots:
            if not is_finale and shot.get("sku_cutout_ref"):
                errors.append(f"EP{ep_num}_SHOT{shot.get('shot_index')}_SKU_BEFORE_FINALE")
            if not sku_info["is_valid"] and shot.get("tabletop_lock") != "EMPTY_TABLETOP_LOCKED":
                errors.append(
                    f"EP{ep_num}_SHOT{shot.get('shot_index')}_TABLETOP_NOT_LOCKED_EMPTY"
                )
            flow_cfg = shot.get("flow_generation", {})
            if flow_cfg.get("video_mode") != "reference":
                errors.append(
                    f"EP{ep_num}_SHOT{shot.get('shot_index')}_FLOW_MODE_NOT_REFERENCE"
                )
            if set(flow_cfg.get("aspect_targets", [])) != {"9:16", "16:9"}:
                errors.append(
                    f"EP{ep_num}_SHOT{shot.get('shot_index')}_MISSING_DUAL_ASPECT_TARGETS"
                )

            # AVPM 0% Bling hard lock
            if brand == "AVPM":
                if shot.get("bling_effect_enabled"):
                    errors.append(f"AVPM_BLING_FORBIDDEN_EP{ep_num}_SHOT{shot.get('shot_index')}")
                shot_text = str(shot.get("visual_direction_vi", "")).lower()
                if any(kw in shot_text for kw in BLING_EFFECT_KEYWORDS):
                    errors.append(
                        f"AVPM_BLING_KEYWORD_DETECTED_EP{ep_num}_SHOT{shot.get('shot_index')}"
                    )

        if brand == "AVPM" and ep.get("bling_allowed"):
            errors.append(f"AVPM_BLING_ALLOWED_MUST_BE_FALSE_EP{ep_num}")

        # 9:16 Safe Zone audit
        for box in ep.get("safe_zone_9x16_overlays", []):
            res = validate_safe_zone_box(box)
            if not res["valid"]:
                errors.extend([f"EP{ep_num}_SAFEZONE: {v}" for v in res["violations"]])

        # Deliverables filename audit
        deliv = ep.get("deliverables", {})
        for key in ("vertical_9x16", "horizontal_16x9"):
            fname = str(deliv.get(key, ""))
            fn_res = validate_deliverable_filename(fname, brand, yymmdd)
            if not fn_res["valid"]:
                errors.extend([f"EP{ep_num}_{key}: {e}" for e in fn_res["errors"]])
        if not str(deliv.get("horizontal_16x9", "")).startswith("Ngang\\"):
            errors.append(f"EP{ep_num}_HORIZONTAL_MUST_START_WITH_NGANG_DIR")

        # Collect texts for compliance scan
        all_texts.append(str(ep.get("title", "")))
        all_texts.append(str(ep.get("core_conflict", "")))
        if cliff.get("last_line_cut_vi"):
            all_texts.append(str(cliff["last_line_cut_vi"]))
        for shot in shots:
            all_texts.append(str(shot.get("visual_direction_vi", "")))

    series_ws_ratio = (total_ws / total_shots) if total_shots > 0 else 0.0
    if not (WS_MLS_MIN_RATIO - 1e-9 <= series_ws_ratio <= WS_MLS_MAX_RATIO + 1e-9):
        errors.append(
            f"SERIES_WS_MLS_OUT_OF_RANGE: {series_ws_ratio:.3f} (require 0.25..0.35)"
        )

    claim_hits = scan_forbidden_claims(all_texts, brand)
    for hit in claim_hits:
        errors.append(f"FORBIDDEN_AD_CLAIM ({brand}): '{hit['phrase']}'")

    # Verify Chekhov props have valid payoff window
    for prop in plan.get("continuity_bible", {}).get("recurring_props", []):
        if int(prop.get("payoff_episode", 0)) < int(prop.get("introduced_episode", 1)):
            errors.append(f"PROP_PAYOFF_BEFORE_INTRO: {prop.get('prop_id')}")

    return {
        "status": "PASS" if not errors else "FAIL",
        "errors": errors,
        "warnings": warnings,
        "metrics": {
            "episodes_count": ep_count,
            "total_shots": total_shots,
            "total_ws_mls_shots": total_ws,
            "series_ws_mls_ratio": round(series_ws_ratio, 4),
            "sku_valid": sku_info["is_valid"],
            "bling_policy": "0_PERCENT_HARD_LOCKED" if brand == "AVPM" else "STORY_DISABLED",
        },
    }


def render_series_markdown(plan: dict[str, Any]) -> str:
    """Render a clean Vietnamese Series Bible & Episode Matrix in Markdown."""
    sku = plan["sku_validation"]
    lines = [
        f"# Series Bible: {plan['series_title']} ({plan['brand']})",
        "",
        f"- **Thương hiệu**: `{plan['brand']}` ({plan['brand_profile']['brand_full']})",
        f"- **Số tập**: `{plan['episodes_count']}` tập liên hoàn",
        f"- **Tỷ lệ cảnh Toàn `WS/MLS` toàn series**: `{plan['audit']['metrics']['series_ws_mls_ratio'] * 100:.1f}%` (chuẩn `25%–35%`)",
        f"- **Trạng thái `SKU_REF`**: `{sku['filename'] or 'KHÔNG CÓ'}` -> `{plan['continuity_bible']['tabletop_policy']}`",
        f"- **Kiểm định tổng hợp**: `{plan['audit']['status']}`",
        "",
        "## 1. Khóa Nhân Vật & Đạo Cụ Xuyên Tập",
    ]
    for ch in plan["continuity_bible"]["characters"]:
        lines.append(
            f"- **{ch['name']}** (`{ch['id']}` — {ch['role']}): {ch['appearance_lock']}; "
            f"Trang phục: {ch['wardrobe_lock']}; Phụ kiện: {ch['accessories_lock']}."
        )
    for prop in plan["continuity_bible"]["recurring_props"]:
        lines.append(
            f"- **Đạo cụ `{prop['prop_id']}` ({prop['name']})**: {prop['visual_lock']} "
            f"(Tập `{prop['introduced_episode']}` -> Payoff Tập `{prop['payoff_episode']}`)."
        )

    lines.extend(["", "## 2. Bảng Phân Tập & Điểm Treo Cliffhanger 2.5s"])
    for ep in plan["episodes"]:
        cliff = ep["cliffhanger"]
        cliff_desc = (
            f"`2.5s` ({cliff['type']}) — \"{cliff['last_line_cut_vi']}\""
            if cliff["enabled"]
            else f"Tập Kết Payoff ({ep['product_integration']['mode']})"
        )
        lines.append(
            f"### Tập {ep['episode_number']:02d}: {ep['title']} (`{ep['total_duration_sec']}s`, "
            f"`WS/MLS={ep['ws_mls_ratio']*100:.1f}%`)"
        )
        lines.append(f"- **Xung đột lõi**: {ep['core_conflict']}")
        lines.append(f"- **Kết tập**: {cliff_desc}")
        lines.append(
            f"- **Xuất bản**: `{ep['deliverables']['vertical_9x16']}` | "
            f"`{ep['deliverables']['horizontal_16x9']}`"
        )
    return "\n".join(lines) + "\n"


def _run_self_test() -> int:
    """Execute 18 realistic verification cases covering all Studio rules."""
    cases: list[tuple[str, bool, str]] = []

    def record(name: str, passed: bool, detail: str = "") -> None:
        cases.append((name, passed, detail))

    # 1. Standard 5-ep HTPM with valid SP_*_CUTOUT.png
    p_htpm = plan_miniseries(
        {"sku_ref": "Z:\\Brand\\SP_HTPM_DIEU_KINH_CUTOUT.png"},
        episodes=5,
        brand="HTPM",
        date_yymmdd="261129",
    )
    record(
        "01_htpm_5ep_valid_sku",
        p_htpm["audit"]["status"] == "PASS"
        and p_htpm["episodes_count"] == 5
        and p_htpm["episodes"][4]["product_integration"]["allowed"] is True
        and all(not ep["product_integration"]["allowed"] for ep in p_htpm["episodes"][:4]),
        str(p_htpm["audit"]),
    )

    # 2. Boundary 3 episodes
    p_3 = plan_miniseries({"sku_ref": "SP_HTPM_T1_CUTOUT.png"}, episodes=3, brand="HTPM", date_yymmdd="261129")
    record(
        "02_min_3_episodes",
        p_3["audit"]["status"] == "PASS" and len(p_3["episodes"]) == 3,
        str(p_3["audit"]),
    )

    # 3. Boundary 10 episodes + no consecutive cliffhanger repeats
    p_10 = plan_miniseries({"sku_ref": ""}, episodes=10, brand="K4", date_yymmdd="261129")
    cliffs_10 = [ep["cliffhanger"]["type"] for ep in p_10["episodes"][:9]]
    no_adj_repeat = all(cliffs_10[i] != cliffs_10[i + 1] for i in range(len(cliffs_10) - 1))
    record(
        "03_max_10_episodes_cliff_diversity",
        p_10["audit"]["status"] == "PASS" and len(p_10["episodes"]) == 10 and no_adj_repeat,
        str(p_10["audit"]),
    )

    # 4. Reject out-of-range episode counts (2 and 11)
    bad_ep_rejected = True
    for bad_n in (2, 11):
        try:
            plan_miniseries({}, episodes=bad_n, brand="HTPM")
            bad_ep_rejected = False
        except ValueError:
            pass
    record("04_reject_episodes_out_of_range", bad_ep_rejected)

    # 5. AVPM 0% Bling hard lock & valid SP_AVPM SKU
    p_avpm = plan_miniseries(
        {"sku_ref": "SP_AVPM_AN_TAM_CUTOUT.png"},
        episodes=5,
        brand="AVPM",
        date_yymmdd="261129",
    )
    avpm_zero_bling = all(
        (not ep["bling_allowed"]) and all(not s["bling_effect_enabled"] for s in ep["shots"])
        for ep in p_avpm["episodes"]
    )
    record("05_avpm_zero_bling_lock", p_avpm["audit"]["status"] == "PASS" and avpm_zero_bling)

    # 6. Audit catches deliberate AVPM Bling injection
    bad_bling = copy.deepcopy(p_avpm)
    bad_bling["episodes"][4]["shots"][9]["bling_effect_enabled"] = True
    audit_bling = audit_series_plan(bad_bling)
    record(
        "06_audit_catches_avpm_bling",
        audit_bling["status"] == "FAIL"
        and any("AVPM_BLING" in e for e in audit_bling["errors"]),
    )

    # 7. Audit catches forbidden medical/TPBS claims
    bad_claim = copy.deepcopy(p_avpm)
    bad_claim["episodes"][1]["core_conflict"] = "Sản phẩm giúp trị dứt điểm và cam kết khỏi 100%"
    audit_claim = audit_series_plan(bad_claim)
    record(
        "07_audit_catches_forbidden_claims",
        audit_claim["status"] == "FAIL"
        and any("FORBIDDEN_AD_CLAIM" in e for e in audit_claim["errors"]),
    )

    # 8. Missing SKU_REF locks empty tabletop even in Finale
    p_no_sku = plan_miniseries({"sku_ref": ""}, episodes=5, brand="HTPM", date_yymmdd="261129")
    finale_no_sku = p_no_sku["episodes"][4]
    record(
        "08_missing_sku_locks_empty_tabletop",
        p_no_sku["audit"]["status"] == "PASS"
        and finale_no_sku["product_integration"]["allowed"] is False
        and finale_no_sku["product_integration"]["empty_tabletop_lock"] is True
        and all(s["tabletop_lock"] == "EMPTY_TABLETOP_LOCKED" for s in finale_no_sku["shots"]),
    )

    # 9. Invalid SKU_REF format rejected -> locks empty tabletop
    p_bad_sku = plan_miniseries({"sku_ref": "generic_bottle.jpg"}, episodes=4, brand="K4", date_yymmdd="261129")
    record(
        "09_invalid_sku_format_locks_empty_tabletop",
        p_bad_sku["sku_validation"]["is_valid"] is False
        and p_bad_sku["episodes"][3]["product_integration"]["empty_tabletop_lock"] is True,
    )

    # 10. Audit catches premature product placement in Ep 2
    bad_premature = copy.deepcopy(p_htpm)
    bad_premature["episodes"][1]["product_integration"]["allowed"] = True
    audit_prem = audit_series_plan(bad_premature)
    record(
        "10_audit_catches_premature_sku",
        audit_prem["status"] == "FAIL"
        and any("PREMATURE_PRODUCT_PLACEMENT" in e for e in audit_prem["errors"]),
    )

    # 11. WS/MLS 25%-35% holds across varied shot counts (6, 7, 8, 9, 10, 12)
    ws_counts_ok = True
    for sc in (6, 7, 8, 9, 10, 12):
        p_sc = plan_miniseries({"shots_per_episode": sc, "sku_ref": ""}, episodes=3, brand="K4", date_yymmdd="261129")
        if p_sc["audit"]["status"] != "PASS":
            ws_counts_ok = False
    record("11_ws_mls_25_to_35_all_shot_counts", ws_counts_ok)

    # 12. Audit catches WS/MLS ratio violation (<25%)
    bad_ws = copy.deepcopy(p_htpm)
    for s in bad_ws["episodes"][0]["shots"]:
        if s["shot_size"] == "WS/MLS":
            s["shot_size"] = "MS"
    audit_ws = audit_series_plan(bad_ws)
    record(
        "12_audit_catches_ws_mls_violation",
        audit_ws["status"] == "FAIL"
        and any("WS_MLS_OUT_OF_RANGE" in e for e in audit_ws["errors"]),
    )

    # 13. Audit catches non-2.5s cliffhanger
    bad_cliff = copy.deepcopy(p_htpm)
    bad_cliff["episodes"][2]["cliffhanger"]["duration_sec"] = 4.0
    audit_cliff = audit_series_plan(bad_cliff)
    record(
        "13_audit_catches_cliffhanger_not_2_5s",
        audit_cliff["status"] == "FAIL"
        and any("CLIFFHANGER_DURATION_NOT_2_5S" in e for e in audit_cliff["errors"]),
    )

    # 14. Audit catches wardrobe/lighting continuity break across bridge
    bad_bridge = copy.deepcopy(p_htpm)
    bad_bridge["episodes"][2]["opening_bridge_state"]["lighting_kelvin"] = 6500
    audit_bridge = audit_series_plan(bad_bridge)
    record(
        "14_audit_catches_continuity_bridge_break",
        audit_bridge["status"] == "FAIL"
        and any("CONTINUITY_BRIDGE_MISMATCH" in e for e in audit_bridge["errors"]),
    )

    # 15. 9:16 Safe Zone checks all 5 black zones accurately
    safe_ok = validate_safe_zone_box({"id": "ok", "x": 64, "y": 300, "width": 800, "height": 1100})["valid"]
    top_bad = not validate_safe_zone_box({"id": "top", "x": 100, "y": 180, "width": 600, "height": 120})["valid"]
    bot_bad = not validate_safe_zone_box({"id": "bot", "x": 100, "y": 1460, "width": 600, "height": 140})["valid"]
    left_bad = not validate_safe_zone_box({"id": "left", "x": 20, "y": 400, "width": 400, "height": 120})["valid"]
    ur_bad = not validate_safe_zone_box({"id": "ur", "x": 600, "y": 400, "width": 450, "height": 120})["valid"]
    lr_bad = not validate_safe_zone_box({"id": "lr", "x": 500, "y": 1100, "width": 420, "height": 200})["valid"]
    record(
        "15_safe_zone_5_black_zones",
        safe_ok and top_bad and bot_bad and left_bad and ur_bad and lr_bad,
    )

    # 16. Deliverable filename convention checks YYMMDD + Brand + Vietnamese + final.mp4 & Ngang\
    fn_v_ok = validate_deliverable_filename("261129 HTPM Tập 01 Ánh đèn khuya final.mp4", "HTPM", "261129")["valid"]
    fn_h_ok = validate_deliverable_filename("Ngang\\261129 AVPM Tập 02 Ghi chú cũ final.mp4", "AVPM", "261129")["valid"]
    fn_bad = not validate_deliverable_filename("HTPM_TAP_01_FINAL.mp4", "HTPM", "261129")["valid"]
    record("16_deliverable_filename_conventions", fn_v_ok and fn_h_ok and fn_bad)

    # 17. Flow reference mode & dual aspect targets locked on every shot
    flow_ok = all(
        s["flow_generation"]["video_mode"] == "reference"
        and set(s["flow_generation"]["aspect_targets"]) == {"9:16", "16:9"}
        for ep in p_htpm["episodes"]
        for s in ep["shots"]
    )
    record("17_flow_reference_and_dual_aspect", flow_ok)

    # 18. Full CLI file I/O round-trip with Vietnamese UTF-8 diacritics
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_path = Path(tmpdir)
        brief_file = tmp_path / "brief.json"
        out_json = tmp_path / "series_out.json"
        out_md = tmp_path / "SERIES_BIBLE.md"
        brief_data = {
            "series_title": "Ngọn Đèn Bàn Ăn",
            "sku_ref": "SP_HTPM_VIEN_UONG_CUTOUT.png",
            "date_yymmdd": "261129",
        }
        brief_file.write_text(json.dumps(brief_data, ensure_ascii=False, indent=2), encoding="utf-8")
        exit_code = main(
            [
                "--series-brief-json",
                str(brief_file),
                "--episodes",
                "5",
                "--brand",
                "HTPM",
                "--out-series-json",
                str(out_json),
                "--out-markdown",
                str(out_md),
            ]
        )
        loaded = json.loads(out_json.read_text(encoding="utf-8"))
        md_text = out_md.read_text(encoding="utf-8")
        record(
            "18_cli_roundtrip_utf8_files",
            exit_code == 0
            and loaded["series_title"] == "Ngọn Đèn Bàn Ăn"
            and loaded["audit"]["status"] == "PASS"
            and "Ngọn Đèn Bàn Ăn" in md_text,
        )

    passed_count = sum(1 for _, ok, _ in cases if ok)
    for name, ok, detail in cases:
        status_tag = "PASS" if ok else "FAIL"
        suffix = f" ({detail})" if (not ok and detail) else ""
        print(f"[{status_tag}] {name}{suffix}")

    print(f"Summary: {passed_count}/{len(cases)} self-test cases passed.")
    if passed_count == len(cases):
        print("SELF_TEST_OK")
        return 0
    return 1


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Lập cấu trúc & kiểm định Phim Ngắn Dài Kỳ 3–10 tập liên hoàn "
            "(Continuity, Cliffhanger 2.5s, 25%-35% WS/MLS, Empty Tabletop/SKU Lock)."
        )
    )
    parser.add_argument(
        "--series-brief-json",
        type=str,
        default=None,
        help="Đường dẫn tệp JSON tóm tắt series, nhân vật, đạo cụ, SKU_REF và nhịp các tập.",
    )
    parser.add_argument(
        "--episodes",
        type=int,
        default=5,
        help="Số tập liên hoàn (từ 3 đến 10 tập; mặc định 5).",
    )
    parser.add_argument(
        "--brand",
        type=str,
        choices=list(ALLOWED_BRANDS),
        default="HTPM",
        help="Thương hiệu áp dụng quy chuẩn (HTPM, AVPM, K4).",
    )
    parser.add_argument(
        "--date-yymmdd",
        type=str,
        default=None,
        help="Ngày xuất bản dạng YYMMDD (ví dụ 261129) để tạo chuẩn tên final.mp4.",
    )
    parser.add_argument(
        "--out-series-json",
        type=str,
        default=None,
        help="Đường dẫn xuất kế hoạch series hoàn chỉnh dạng JSON UTF-8.",
    )
    parser.add_argument(
        "--out-markdown",
        type=str,
        default=None,
        help="Đường dẫn xuất Series Bible dạng Markdown (tùy chọn).",
    )
    parser.add_argument(
        "--self-test",
        action="store_true",
        help="Chạy bộ kiểm thử tự động 18 ca thực tế và in SELF_TEST_OK.",
    )
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    if args.self_test:
        return _run_self_test()

    brief: Optional[dict[str, Any]] = None
    if args.series_brief_json:
        brief_path = Path(args.series_brief_json)
        if not brief_path.is_file():
            print(f"ERROR: Không tìm thấy tệp brief: {brief_path}", file=sys.stderr)
            return 2
        brief = json.loads(brief_path.read_text(encoding="utf-8"))

    try:
        plan = plan_miniseries(
            brief=brief,
            episodes=args.episodes,
            brand=args.brand,
            date_yymmdd=args.date_yymmdd,
        )
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    json_payload = json.dumps(plan, ensure_ascii=False, indent=2)
    if args.out_series_json:
        out_path = Path(args.out_series_json)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json_payload, encoding="utf-8")
    else:
        print(json_payload)

    if args.out_markdown:
        md_path = Path(args.out_markdown)
        md_path.parent.mkdir(parents=True, exist_ok=True)
        md_path.write_text(render_series_markdown(plan), encoding="utf-8")

    return 0 if plan["audit"]["status"] == "PASS" else 2


if __name__ == "__main__":
    raise SystemExit(main())
