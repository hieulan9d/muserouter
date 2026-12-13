#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Five-Episode Tension Arc Designer & Ep-End Cliffhanger Open-Loop Scorer (V32 Omega Sovereign).

Designs the overarching 5-episode dramatic tension curve for connected Vietnamese
short dramas (HTPM, AVPM, K4) and scores every episode-end Cliffhanger Open Loop
(0-100) for next-episode binge-click pull, while independently auditing all Full
Studio V32 locks:
- Exact 5-episode tension escalation (Ep1 < Ep2 < Ep3 < Ep4 peak cliff >= 90,
  Ep5 climax >= Ep4 and cathartic release >= 50, cross-ep momentum continuity <= 12).
- Weighted 6-dimension Cliffhanger Open Loop scoring (0-100) + Ep5 Finale Payoff
  closure score + Vietnamese rewrite suggestions when any cliffhanger scores < 85.
- 25%-35% WS/MLS (Toàn) ratio per episode and across the entire 5-episode series,
  zero consecutive jump-cuts, and Wave Pacing.
- 0% fake box (0% hộp giả) enforcement & strict SP_*_CUTOUT.png SKU validation
  (Ep 1-4 always EMPTY_TABLETOP_LOCKED; Ep 5 subtle coda ONLY when SKU_REF is valid,
  otherwise 100% empty tabletop lock even in Ep 5).
- Hard 0% Bling lock for AVPM across all episodes, shots, overlays, and text.
- 5 Black Zones 9:16 Safe Zone audit (X=54..884, Y=250..1545) including next-ep
  pull banners with Bidirectional Blur-Focus physics.
- Google Flow reference mode + dual-aspect (9:16 + Ngang\\ 16:9), standard
  '<YYMMDD> <Thương hiệu> Tập <NN> <tên tiếng Việt> final.mp4' naming, Vietnamese
  pharma/TPBS ad compliance scan, and -14.0 LUFS / Tactile Micro-SFX gain rules.
"""

from __future__ import annotations

import argparse
import copy
import datetime as dt
import json
import re
import sys
import tempfile
from pathlib import Path
from typing import Any, Optional

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")


ALLOWED_BRANDS: tuple[str, ...] = ("HTPM", "AVPM", "K4")
REQUIRED_EPISODES = 5
CLIFFHANGER_DURATION_SEC = 2.5
WS_MLS_MIN_RATIO = 0.25
WS_MLS_MAX_RATIO = 0.35
DEFAULT_SHOTS_PER_EPISODE = 10
DEFAULT_FPS = 24
ALLOWED_FPS: tuple[int, ...] = (24, 30)
DEFAULT_MIN_OPEN_LOOP_SCORE = 75.0
MAX_CROSS_EP_MOMENTUM_GAP = 12.0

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

BLING_EFFECT_KEYWORDS: tuple[str, ...] = (
    "bling",
    "glitter",
    "sparkle",
    "gold_dust",
    "kim tuyến",
    "lấp lánh",
    "chói lòa",
    "pháo hoa",
)

CHEAP_BOOM_SFX_KEYWORDS: tuple[str, ...] = (
    "boom",
    "explosion",
    "nổ to",
    "bass_drop_heavy",
    "vine_boom",
)

# Affirmative fake-box / hallucinated-packaging patterns (checked only when not negated)
FAKE_BOX_PATTERNS: tuple[str, ...] = (
    "hộp giả",
    "hộp thuốc giả",
    "hộp trắng trơn",
    "hộp không nhãn",
    "chai không nhãn",
    "lọ không nhãn",
    "bao bì giả",
    "tự bịa hộp",
    "chai lọ ngẫu nhiên",
    "fake box",
    "fake packaging",
    "blank box",
    "blank pharma box",
    "unbranded bottle",
    "unbranded supplement bottle",
    "generic bottle",
    "generic packaging",
    "mock box",
    "placeholder box",
    "ai generated box",
    "random pill jar",
)

NEGATION_PREFIXES: tuple[str, ...] = (
    "no ",
    "without ",
    "zero ",
    "0% ",
    "không ",
    "cấm ",
    "tránh ",
    "tuyệt đối không ",
    "chặn ",
    "loại bỏ ",
)

# Open-loop linguistic signals (Vietnamese + structural cues)
OPEN_LOOP_SUSPENSE_CUES: tuple[str, ...] = (
    "khoan đã",
    "tại sao",
    "sao lại",
    "sao người",
    "hóa ra",
    "không khớp",
    "giấu",
    "sự thật",
    "bí mật",
    "chính là",
    "người đứng",
    "bên trong",
    "ai đã",
    "từ đầu",
    "đừng mở",
    "chưa từng",
    "thực ra",
    "tờ giấy",
    "cuộc gọi",
    "ngăn kéo",
    "tối hôm đó",
    "suốt thời gian qua",
)

CLOSED_LOOP_SPOILER_PHRASES: tuple[str, ...] = (
    "cuối cùng đã hiểu",
    "cuối cùng hai người cũng hiểu",
    "mọi chuyện ổn rồi",
    "mọi chuyện đã xong",
    "hòa giải xong",
    "hết rồi nhé",
    "cảm ơn mọi người đã xem",
    "nhớ follow nhé",
    "hẹn gặp lại ở tập sau nhé",
    "tạm biệt mọi người",
    "đăng ký kênh nhé",
    "vậy là kết thúc",
)

SHOT_SIZE_TO_VN: dict[str, str] = {
    "WS/MLS": "Toàn (T)",
    "MS": "Trung (Tr)",
    "CU": "Cận (C)",
}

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
        "banner_bg_hex": "#1B2430",
        "banner_accent_hex": "#D4A359",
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
            "no generic packaging on table, no fake box, clean bare tabletop"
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
        "banner_bg_hex": "#183028",
        "banner_accent_hex": "#E6ECE8",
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
            "no unbranded bottle, no blank pharma box, no fake box, "
            "no sparkling particles, no glitter bling effect, clean bare tabletop"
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
        "banner_bg_hex": "#14161A",
        "banner_accent_hex": "#E0B44A",
        "tone_style": "Phim ngắn kịch tính chân thực điện ảnh, nhịp chắc và cảm xúc sâu",
        "forbidden_claims": [
            "cam kết khỏi 100%",
            "trị dứt điểm",
            "thần dược",
        ],
        "empty_tabletop_negative": (
            "no generic packaging, no blank product box, no fake box, "
            "no random bottle on desk, clean empty tabletop"
        ),
    },
}

CLIFFHANGER_TEMPLATES: tuple[dict[str, str], ...] = (
    {
        "type": "DOORWAY_REVEAL",
        "preferred_shot_size": "MS",
        "camera_move": "slow_dolly_in_freeze_door_gap",
        "micro_sfx": "sfx_door_latch_soft.mp3",
        "visual_action_vi": (
            "Tiếng chốt cửa khẽ vang giữa khoảng lặng; nhân vật quay đầu nhìn khe cửa "
            "hé mở lộ bóng người bất ngờ ngay khung hình khóa mặt bàn trống."
        ),
        "last_line_cut_vi": "Sao người đứng ngoài cửa tối nay lại là...",
        "pull_question_vi": "Ai vừa bất ngờ bước vào đúng khoảnh khắc căng thẳng nhất?",
    },
    {
        "type": "MESSAGE_OR_DOCUMENT_SHOCK",
        "preferred_shot_size": "CU",
        "camera_move": "micro_push_in_to_hands_and_eyes",
        "micro_sfx": "sfx_paper_rustle_sharp.mp3",
        "visual_action_vi": (
            "Ngón tay khựng lại trên trang sổ gấp mép; ánh mắt giãn nhẹ khi dòng ngày "
            "tháng bất ngờ hiện rõ dưới ánh đèn ấm 3400K."
        ),
        "last_line_cut_vi": "Khoan đã, ngày ghi trên tờ giấy này không khớp với...",
        "pull_question_vi": "Dòng sự thật nào bị che giấu trên trang giấy gấp mép?",
    },
    {
        "type": "EAVESDROP_REVERSAL",
        "preferred_shot_size": "CU",
        "camera_move": "rack_focus_foreground_shoulder_to_face",
        "micro_sfx": "sfx_breath_catch_roomtone.mp3",
        "visual_action_vi": (
            "Nhân vật đứng khựng sau vách cửa hành lang, lấy nét chuyển từ vai sang đôi "
            "mắt khi nghe trọn một câu nói đảo ngược hoàn toàn góc nhìn."
        ),
        "last_line_cut_vi": "Hóa ra suốt thời gian qua, bí mật anh giấu vốn dĩ...",
        "pull_question_vi": "Bí mật nào đằng sau cuộc gọi vừa làm đảo lộn mọi suy đoán?",
    },
    {
        "type": "FREEZE_ACTION_CONFRONTATION",
        "preferred_shot_size": "MS",
        "camera_move": "locked_two_shot_eye_line_tension",
        "micro_sfx": "sfx_heartbeat_low_pulse.mp3",
        "visual_action_vi": (
            "Hai ánh mắt chạm thẳng nhau qua mặt bàn gỗ trống hoàn toàn; câu chất vấn "
            "buông xuống đúng lúc môi đối phương khẽ mở chuẩn bị thú nhận."
        ),
        "last_line_cut_vi": "Vậy tối hôm đó, anh đã giấu em sự thật gì bên trong?",
        "pull_question_vi": "Lời thú nhận nào sẽ làm vỡ òa toàn bộ câu chuyện ở Tập 05?",
    },
    {
        "type": "PROP_DISCOVERY",
        "preferred_shot_size": "CU",
        "camera_move": "top_down_tilt_reveal_prop",
        "micro_sfx": "sfx_drawer_slide_click.mp3",
        "visual_action_vi": (
            "Ngăn kéo bật mở lộ đúng đạo cụ khóa continuity nằm khuất dưới đáy kèm ánh "
            "nhìn sững sờ."
        ),
        "last_line_cut_vi": "Tại sao món đồ này lại nằm ở đây từ đầu?",
        "pull_question_vi": "Món đạo cụ thất lạc sẽ mở ra bí mật nào ở tập kế tiếp?",
    },
)

VALID_CLIFFHANGER_TYPES: frozenset[str] = frozenset(t["type"] for t in CLIFFHANGER_TEMPLATES)

# Five-Episode Master Tension Arc Blueprint (0..100 scale)
FIVE_EPISODE_ARC_BLUEPRINT: tuple[dict[str, Any], ...] = (
    {
        "episode_number": 1,
        "arc_stage": "EXPOSITION_AND_INCITING_RUPTURE",
        "stage_label_vi": "Tập 01 — Mở Màn & Vết Nứt Khởi Phát",
        "target_opening": 32.0,
        "opening_range": (20.0, 48.0),
        "target_midpoint": 52.0,
        "midpoint_range": (38.0, 66.0),
        "target_peak": 72.0,
        "target_exit": 72.0,
        "exit_range": (62.0, 80.0),
        "min_lift_within_ep": 20.0,
        "pacing_profile": "ESTABLISH_THEN_ACCELERATE",
        "emotional_shift_vi": "Ấm áp thường nhật -> Lạnh nhạt ngầm -> Bất ngờ rạn nứt",
        "product_rule": "FORBIDDEN_EMPTY_TABLETOP_100",
        "cliffhanger_required": True,
    },
    {
        "episode_number": 2,
        "arc_stage": "COMPLICATION_AND_FALSE_LEAD",
        "stage_label_vi": "Tập 02 — Leo Thang & Manh Mối Tầng Hai",
        "target_opening": 68.0,
        "opening_range": (56.0, 82.0),
        "target_midpoint": 60.0,
        "midpoint_range": (48.0, 74.0),
        "target_peak": 80.0,
        "target_exit": 80.0,
        "exit_range": (72.0, 88.0),
        "min_lift_within_ep": 6.0,
        "pacing_profile": "WAVE_DIP_AND_SPIKE",
        "emotional_shift_vi": "Giải tỏa tức thì -> Lắng nhẹ đánh lừa -> Nghi vấn leo thang",
        "product_rule": "FORBIDDEN_EMPTY_TABLETOP_100",
        "cliffhanger_required": True,
    },
    {
        "episode_number": 3,
        "arc_stage": "MIDPOINT_REVERSAL_AND_STAKES_DOUBLING",
        "stage_label_vi": "Tập 03 — Đảo Chiều Giữa Mạch & Nhân Đôi Hệ Lụy",
        "target_opening": 76.0,
        "opening_range": (66.0, 88.0),
        "target_midpoint": 69.0,
        "midpoint_range": (56.0, 82.0),
        "target_peak": 88.0,
        "target_exit": 88.0,
        "exit_range": (80.0, 94.0),
        "min_lift_within_ep": 6.0,
        "pacing_profile": "REVERSAL_WHIPLASH",
        "emotional_shift_vi": "Căng thẳng nối tiếp -> Chạm manh mối -> Cú lật ngược góc nhìn",
        "product_rule": "FORBIDDEN_EMPTY_TABLETOP_100",
        "cliffhanger_required": True,
    },
    {
        "episode_number": 4,
        "arc_stage": "DARKEST_HOUR_CRISIS_CLIFF",
        "stage_label_vi": "Tập 04 — Khủng Hoảng Đỉnh Điểm Tiền Tập Kết",
        "target_opening": 84.0,
        "opening_range": (74.0, 94.0),
        "target_midpoint": 86.0,
        "midpoint_range": (74.0, 94.0),
        "target_peak": 96.0,
        "target_exit": 96.0,
        "exit_range": (90.0, 100.0),
        "min_lift_within_ep": 6.0,
        "pacing_profile": "PRESSURE_COOKER_MAX_CLIFF",
        "emotional_shift_vi": "Dồn nén -> Đối chất trực diện -> Bờ vực sự thật vỡ òa",
        "product_rule": "FORBIDDEN_EMPTY_TABLETOP_100",
        "cliffhanger_required": True,
    },
    {
        "episode_number": 5,
        "arc_stage": "CLIMAX_CATHARSIS_AND_SUBTLE_CODA",
        "stage_label_vi": "Tập 05 — Cao Trào Tháo Nút & Hậu Kết Ấm Áp",
        "target_opening": 92.0,
        "opening_range": (82.0, 98.0),
        "target_midpoint": 98.0,
        "midpoint_range": (92.0, 100.0),
        "target_peak": 98.0,
        "target_exit": 26.0,
        "exit_range": (14.0, 42.0),
        "min_catharsis_drop": 50.0,
        "pacing_profile": "CLIMAX_PEAK_THEN_WARM_RELEASE",
        "emotional_shift_vi": "Đỉnh điểm nghẹt thở -> Sự thật vỡ òa -> Bình yên & chăm lo bền bỉ",
        "product_rule": "SUBTLE_FINALE_CODA_IF_SP_CUTOUT_ELSE_EMPTY_TABLETOP",
        "cliffhanger_required": False,
    },
)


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
    """Check a 1080x1920 overlay box against all 5 TikTok/Reels black zones."""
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
    """Validate Studio final naming: '<YYMMDD> <Brand> <tên tiếng Việt> final.mp4'."""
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


def scan_forbidden_claims(texts: list[str], brand: str) -> list[dict[str, str]]:
    """Scan dialogue/title/open-loop texts against Vietnamese pharma/TPBS rules."""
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


def scan_affirmative_fake_boxes(texts: list[tuple[str, str]]) -> list[dict[str, str]]:
    """Detect affirmative mentions of fake/unbranded boxes while ignoring negations."""
    findings: list[dict[str, str]] = []
    for source_label, text in texts:
        low = text.lower()
        for pattern in FAKE_BOX_PATTERNS:
            start = 0
            while True:
                pos = low.find(pattern, start)
                if pos == -1:
                    break
                prefix_window = low[max(0, pos - 24) : pos]
                # Check if immediately preceded by a prohibition/negation clause
                is_negated = any(
                    prefix_window.rstrip().endswith(neg.strip())
                    or neg in prefix_window
                    for neg in NEGATION_PREFIXES
                )
                if not is_negated:
                    findings.append(
                        {
                            "source": source_label,
                            "pattern": pattern,
                            "excerpt": text[max(0, pos - 25) : pos + len(pattern) + 35],
                        }
                    )
                    break
                start = pos + len(pattern)
    return findings


def compute_ws_mls_count(shot_count: int) -> int:
    """Return WS/MLS shot count within [25%, 35%], preferring closest to 30%."""
    if shot_count < 6 and shot_count != 4:
        raise ValueError(
            f"shot_count={shot_count} không thể thỏa 25%–35% WS/MLS; hãy dùng >= 6."
        )
    candidates = [
        k
        for k in range(1, shot_count)
        if WS_MLS_MIN_RATIO - 1e-9 <= (k / shot_count) <= WS_MLS_MAX_RATIO + 1e-9
    ]
    if not candidates:
        raise ValueError(
            f"Không có số nguyên cảnh Toàn WS/MLS thỏa 25%–35% cho shot_count={shot_count}."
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
        span = shot_count - 2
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

    toggle = 0
    for i in range(1, last_ws):
        if seq[i] is None:
            seq[i] = "MS" if toggle % 2 == 0 else "CU"
            toggle += 1
        else:
            toggle = 0

    for i in range(shot_count - 2, last_ws, -1):
        if seq[i] is None:
            nxt = seq[i + 1]
            seq[i] = "CU" if nxt == "MS" else "MS"

    return [str(s) for s in seq]


def build_wave_durations(
    shot_count: int, has_cliffhanger: bool, is_finale: bool
) -> list[float]:
    """Generate Wave Pacing durations (zero 4+ consecutive identical durations)."""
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


def _default_five_episode_payload(
    brand: str, date_yymmdd: str, sku_override: Optional[str] = None
) -> dict[str, Any]:
    """Create a realistic 5-episode Vietnamese drama payload when --series-json is omitted."""
    sku_default = (
        sku_override
        if sku_override is not None
        else ("SP_HTPM_DIEU_KINH_CUTOUT.png" if brand == "HTPM" else "")
    )
    characters = [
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
    ]
    recurring_props = [
        {
            "prop_id": "prop_so_ghi_chu",
            "name": "Cuốn sổ tay bìa vải xám",
            "visual_lock": "Sổ A5 bìa vải xám nhạt, mép trên kẹp bút kim loại bạc",
            "introduced_episode": 1,
            "payoff_episode": 5,
        },
        {
            "prop_id": "prop_tach_tra_su",
            "name": "Tách trà sứ trắng men lì",
            "visual_lock": "Tách sứ trắng trơn không hoa văn đặt trên đế lót gỗ sồi",
            "introduced_episode": 1,
            "payoff_episode": 5,
        },
    ]
    beats = [
        (
            "Ánh đèn khuya phòng khách",
            "Hai vợ chồng lệch nhịp sinh hoạt; Minh Anh chờ cơm bên cuốn sổ cũ trên bàn gỗ trống.",
        ),
        (
            "Trang giấy gấp mép",
            "Minh Anh thu dọn bàn làm việc và phát hiện dòng ghi chú ngày tháng lạ trên cuốn sổ xám.",
        ),
        (
            "Cuộc gọi sau vách cửa",
            "Một cuộc gọi lúc tối muộn làm đảo ngược toàn bộ suy đoán về những đêm tăng ca của Quang Huy.",
        ),
        (
            "Khoảng lặng trước lời thú nhận",
            "Hai người đối diện trực tiếp qua mặt bàn trống, mọi nghi vấn dồn đến sát bờ vực đối chất.",
        ),
        (
            "Hơi ấm căn bếp nhỏ",
            "Sự thật chăm lo thầm lặng sáng tỏ trọn vẹn; hai vợ chồng tháo nút cảm xúc và giữ thói quen sống khỏe.",
        ),
    ]
    return {
        "series_title": "Nhịp Nhà Sau Giờ Tan Ca",
        "premise": (
            "Chuỗi 5 tập phim ngắn đời thực từ hiểu lầm im lặng đến thấu hiểu và "
            "chăm lo sức khỏe bền vững trong gia đình."
        ),
        "brand": brand,
        "date_yymmdd": date_yymmdd,
        "sku_ref": sku_default,
        "shots_per_episode": DEFAULT_SHOTS_PER_EPISODE,
        "continuity_bible": {
            "characters": characters,
            "recurring_props": recurring_props,
        },
        "episodes": [
            {
                "episode_number": idx + 1,
                "title": title,
                "core_conflict": conflict,
            }
            for idx, (title, conflict) in enumerate(beats)
        ],
    }


def _extract_sku_raw(payload: dict[str, Any], sku_override: Optional[str]) -> Optional[str]:
    if sku_override is not None:
        return sku_override
    if "sku_ref" in payload:
        return payload.get("sku_ref")
    sku_val = payload.get("sku_validation")
    if isinstance(sku_val, dict):
        return sku_val.get("raw_ref") or sku_val.get("filename")
    return None


def _build_default_overlays_for_ep(
    ep_num: int,
    title: str,
    brand_profile: dict[str, Any],
    has_subtle_sku: bool,
    has_cliffhanger: bool,
    ep_total_dur: float,
) -> list[dict[str, Any]]:
    """Construct Safe-Zone 9:16 overlays including Ep-End Next-Episode Pull Banner."""
    overlays = [
        clamp_box_to_universal_safe_zone(
            {
                "id": f"ep{ep_num}_badge",
                "role": "EPISODE_BADGE",
                "text": f"TẬP {ep_num:02d}/{REQUIRED_EPISODES:02d}",
                "x": 64,
                "y": 270,
                "width": 230,
                "height": 58,
                "style": {
                    "bg_hex": brand_profile["banner_bg_hex"],
                    "accent_hex": brand_profile["banner_accent_hex"],
                    "bling_enabled": False,
                },
                "motion_physics": {
                    "enter": "bidirectional_blur_focus_in(blur:18px->0px,scale:0.92->1.0,dur:0.26s)",
                    "exit": "bidirectional_blur_focus_out(blur:0px->14px,opacity:1->0,dur:0.20s)",
                },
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
                "style": {
                    "bg_hex": brand_profile["banner_bg_hex"],
                    "accent_hex": brand_profile["banner_accent_hex"],
                    "bling_enabled": False,
                },
                "motion_physics": {
                    "enter": "bidirectional_blur_focus_in(blur:18px->0px,scale:0.92->1.0,dur:0.26s)",
                    "exit": "bidirectional_blur_focus_out(blur:0px->14px,opacity:1->0,dur:0.20s)",
                },
            }
        ),
        clamp_box_to_universal_safe_zone(
            {
                "id": f"ep{ep_num}_subtitle",
                "role": "DIALOGUE_SUBTITLE",
                "text": "Phụ đề thoại chuẩn 2 dòng gọn (5-7 từ/dòng)",
                "x": 84,
                "y": 1365,
                "width": 760,
                "height": 140,
                "style": {
                    "bling_enabled": False,
                },
            }
        ),
    ]
    if has_cliffhanger:
        cliff_start = round(max(0.0, ep_total_dur - CLIFFHANGER_DURATION_SEC), 2)
        overlays.append(
            clamp_box_to_universal_safe_zone(
                {
                    "id": f"ep{ep_num}_next_ep_pull_banner",
                    "role": "CLIFFHANGER_NEXT_EP_PULL_BANNER",
                    "text": f"Bấm xem tiếp Tập {ep_num + 1:02d} →",
                    "x": 64,
                    "y": 1245,
                    "width": 520,
                    "height": 74,
                    "start_sec": cliff_start,
                    "end_sec": round(ep_total_dur, 2),
                    "style": {
                        "bg_hex": brand_profile["banner_bg_hex"],
                        "accent_hex": brand_profile["banner_accent_hex"],
                        "bling_enabled": False,
                    },
                    "motion_physics": {
                        "enter": "bidirectional_blur_focus_in(blur:18px->0px,scale:0.92->1.0,dur:0.26s)",
                        "exit": "bidirectional_blur_focus_out(blur:0px->14px,opacity:1->0,dur:0.20s)",
                    },
                }
            )
        )
    if has_subtle_sku:
        overlays.append(
            clamp_box_to_universal_safe_zone(
                {
                    "id": f"ep{ep_num}_finale_sku_card",
                    "role": "SUBTLE_FINALE_SKU_OVERLAY",
                    "text": "Hiển thị SP_*_CUTOUT.png tinh tế ở cảnh Coda cuối Tập 05",
                    "x": 580,
                    "y": 1040,
                    "width": 280,
                    "height": 260,
                    "style": {
                        "bling_enabled": False,
                    },
                }
            )
        )
    return overlays


def _build_default_shots_for_ep(
    ep_num: int,
    shots_per_ep: int,
    brand_profile: dict[str, Any],
    cliff_tpl: Optional[dict[str, str]],
    sku_info: dict[str, Any],
    active_prop_ids: list[str],
    location: str,
    lighting_kelvin: int,
    fps: int,
) -> list[dict[str, Any]]:
    """Build V32-compliant shots when an input episode lacks explicit shot breakdown."""
    is_finale = ep_num == REQUIRED_EPISODES
    allow_finale_sku = bool(is_finale and sku_info["is_valid"])
    ws_count = compute_ws_mls_count(shots_per_ep)
    end_size = cliff_tpl["preferred_shot_size"] if cliff_tpl else "MS"
    shot_sizes = build_shot_size_sequence(shots_per_ep, ws_count, end_size)
    durations = build_wave_durations(
        shots_per_ep, has_cliffhanger=not is_finale, is_finale=is_finale
    )

    shots: list[dict[str, Any]] = []
    t_cursor = 0.0
    for idx, (ssize, dur) in enumerate(zip(shot_sizes, durations)):
        shot_no = idx + 1
        is_last = idx == len(shot_sizes) - 1
        is_cliff = (not is_finale) and is_last
        is_coda = is_finale and is_last

        if idx == 0 and ep_num > 1:
            purpose = "CONTINUITY_BRIDGE_PAYOFF_FROM_PREV_CLIFFHANGER"
            visual = (
                f"Nối khớp trực tiếp rắc-co từ điểm treo Tập {ep_num - 1:02d} tại {location} "
                f"({lighting_kelvin}K), giữ nguyên trang phục và mặt bàn trống."
            )
        elif is_cliff and cliff_tpl is not None:
            purpose = f"CLIFFHANGER_2_5S_{cliff_tpl['type']}"
            visual = cliff_tpl["visual_action_vi"]
        elif is_coda and allow_finale_sku:
            purpose = "FINALE_EMOTIONAL_CODA_WITH_SUBTLE_SKU"
            visual = (
                f"Khung cảnh ấm áp sau khi tháo nút; đặt tinh tế ảnh sản phẩm thật "
                f"({sku_info['filename']}) ở góc bàn tự nhiên, không phóng đại."
            )
        elif is_coda:
            purpose = "FINALE_EMOTIONAL_RESOLUTION_EMPTY_TABLETOP"
            visual = (
                "Cảnh kết ấm áp trọn vẹn cảm xúc; mặt bàn giữ trống hoàn toàn vì thiếu SKU_REF."
            )
        else:
            purpose = (
                "SPATIAL_ESTABLISH_AND_BLOCKING"
                if ssize == "WS/MLS"
                else "STORY_ESCALATION_BEAT"
            )
            visual = (
                f"Cỡ cảnh {ssize} ({SHOT_SIZE_TO_VN[ssize]}) giữ trục 180° tại {location}, "
                f"khóa đạo cụ {active_prop_ids} và mặt bàn trống."
            )

        shot_has_sku = bool(is_coda and allow_finale_sku)
        tabletop_lock = (
            "LOCKED_TO_VALIDATED_SKU_REF" if shot_has_sku else "EMPTY_TABLETOP_LOCKED"
        )
        prompt_neg = "" if shot_has_sku else brand_profile["empty_tabletop_negative"]

        shots.append(
            {
                "shot_index": shot_no,
                "shot_size": ssize,
                "shot_size_vn": SHOT_SIZE_TO_VN[ssize],
                "duration_sec": round(dur, 2),
                "duration_frames": round(dur * fps),
                "start_sec": round(t_cursor, 2),
                "end_sec": round(t_cursor + dur, 2),
                "beat_purpose": purpose,
                "visual_direction_vi": visual,
                "camera_move": (
                    cliff_tpl["camera_move"]
                    if is_cliff and cliff_tpl
                    else ("slow_push_establish" if ssize == "WS/MLS" else "locked_eye_line")
                ),
                "tabletop_lock": tabletop_lock,
                "sku_cutout_ref": sku_info["filename"] if shot_has_sku else None,
                "bling_effect_enabled": False,
                "prompt_negative_lock": prompt_neg,
                "flow_generation": {
                    "video_mode": "reference",
                    "aspect_targets": ["9:16", "16:9"],
                    "seconds_requested": max(3, int(round(dur))),
                },
                "micro_sfx": (
                    cliff_tpl["micro_sfx"]
                    if is_cliff and cliff_tpl
                    else ("sfx_pop_clean.mp3" if idx in (2, 5) else None)
                ),
            }
        )
        t_cursor += dur
    return shots


def _normalize_five_episode_series(
    raw_payload: Optional[Any],
    brand_code: str,
    date_yymmdd: str,
    sku_override: Optional[str],
    fps: int,
) -> dict[str, Any]:
    """Normalize input series JSON (V17 plan or custom brief) without masking defects."""
    if raw_payload is None:
        payload = _default_five_episode_payload(brand_code, date_yymmdd, sku_override)
    elif isinstance(raw_payload, dict):
        payload = copy.deepcopy(raw_payload)
    else:
        raise ValueError("series_json phải là một JSON object chứa danh sách 5 tập ('episodes').")

    raw_eps = payload.get("episodes")
    if not isinstance(raw_eps, list):
        raise ValueError("series_json thiếu danh sách 'episodes'.")
    if len(raw_eps) != REQUIRED_EPISODES:
        raise ValueError(
            f"Công cụ V32 yêu cầu đúng chuỗi {REQUIRED_EPISODES} tập liên hoàn "
            f"(nhận được: {len(raw_eps)} tập)."
        )

    brand_profile = BRAND_PROFILES[brand_code]
    yymmdd = str(date_yymmdd or payload.get("date_yymmdd") or dt.datetime.now().strftime("%y%m%d")).strip()
    raw_sku = _extract_sku_raw(payload, sku_override)
    sku_info = validate_sku_ref(raw_sku)
    shots_per_ep = int(payload.get("shots_per_episode", DEFAULT_SHOTS_PER_EPISODE))

    # Normalize continuity bible (characters & recurring props)
    cb = payload.get("continuity_bible") or {}
    default_sample = _default_five_episode_payload(brand_code, yymmdd, raw_sku)
    characters = copy.deepcopy(
        cb.get("characters")
        or payload.get("characters")
        or default_sample["continuity_bible"]["characters"]
    )
    recurring_props = copy.deepcopy(
        cb.get("recurring_props")
        or payload.get("recurring_props")
        or default_sample["continuity_bible"]["recurring_props"]
    )
    wardrobe_map = {
        str(ch.get("id", f"char_{i + 1}")): str(
            ch.get("wardrobe_lock", "Trang phục tông trung tính cố định")
        )
        for i, ch in enumerate(characters)
    }
    all_prop_ids = [str(p.get("prop_id", f"prop_{i + 1}")) for i, p in enumerate(recurring_props)]

    # Sort episodes by episode_number if provided
    sorted_raw_eps = sorted(
        enumerate(raw_eps),
        key=lambda pair: int(pair[1].get("episode_number", pair[0] + 1)),
    )

    normalized_eps: list[dict[str, Any]] = []
    prev_closing_state: Optional[dict[str, Any]] = None

    for idx, (_, raw_ep) in enumerate(sorted_raw_eps):
        ep_num = int(raw_ep.get("episode_number", idx + 1))
        is_finale = ep_num == REQUIRED_EPISODES
        ep_copy = copy.deepcopy(raw_ep)
        ep_copy["episode_number"] = ep_num
        ep_title = str(ep_copy.get("title") or f"Tập {ep_num:02d}")
        ep_copy["title"] = ep_title
        ep_copy.setdefault(
            "core_conflict",
            default_sample["episodes"][min(idx, REQUIRED_EPISODES - 1)]["core_conflict"],
        )
        ep_copy.setdefault("fps", fps)

        # Bridge states: preserve if author supplied them, else synthesize locked continuity
        if "opening_bridge_state" in ep_copy and isinstance(ep_copy["opening_bridge_state"], dict):
            opening_state = ep_copy["opening_bridge_state"]
        elif prev_closing_state is not None:
            opening_state = copy.deepcopy(prev_closing_state)
        else:
            opening_state = {
                "location": "Phòng khách căn hộ buổi tối",
                "time_of_day": "NIGHT_INTERIOR",
                "lighting_kelvin": 3400,
                "wardrobe_map": copy.deepcopy(wardrobe_map),
                "active_prop_ids": list(all_prop_ids),
                "tabletop_state": "EMPTY_BARE_TABLE",
            }
        ep_copy["opening_bridge_state"] = opening_state

        loc = str(opening_state.get("location") or "Phòng khách căn hộ buổi tối")
        tod = str(opening_state.get("time_of_day") or "NIGHT_INTERIOR")
        kelvin = int(opening_state.get("lighting_kelvin", 3400))
        allow_finale_sku = bool(is_finale and sku_info["is_valid"])

        if "closing_bridge_state" in ep_copy and isinstance(ep_copy["closing_bridge_state"], dict):
            closing_state = ep_copy["closing_bridge_state"]
        else:
            closing_state = {
                "location": loc,
                "time_of_day": tod,
                "lighting_kelvin": kelvin,
                "wardrobe_map": copy.deepcopy(opening_state.get("wardrobe_map", wardrobe_map)),
                "active_prop_ids": list(opening_state.get("active_prop_ids", all_prop_ids)),
                "tabletop_state": (
                    f"SUBTLE_SKU_{sku_info['filename']}"
                    if allow_finale_sku
                    else "EMPTY_BARE_TABLE"
                ),
            }
        ep_copy["closing_bridge_state"] = closing_state

        # Cliffhanger block: preserve author-supplied fields, fill missing defaults cleanly
        cliff_tpl = (
            CLIFFHANGER_TEMPLATES[(ep_num - 1) % len(CLIFFHANGER_TEMPLATES)]
            if not is_finale
            else None
        )
        if "cliffhanger" in ep_copy and isinstance(ep_copy["cliffhanger"], dict):
            cliff_obj = ep_copy["cliffhanger"]
            if not is_finale and cliff_tpl is not None:
                cliff_obj.setdefault("enabled", True)
                cliff_obj.setdefault("duration_sec", CLIFFHANGER_DURATION_SEC)
                cliff_obj.setdefault("type", cliff_tpl["type"])
                cliff_obj.setdefault("last_line_cut_vi", cliff_tpl["last_line_cut_vi"])
                cliff_obj.setdefault("pull_question_vi", cliff_tpl["pull_question_vi"])
                cliff_obj.setdefault("micro_sfx", cliff_tpl["micro_sfx"])
                cliff_obj.setdefault("visual_action_vi", cliff_tpl["visual_action_vi"])
                cliff_obj.setdefault("bridge_state", copy.deepcopy(closing_state))
            else:
                cliff_obj.setdefault("enabled", False)
                cliff_obj.setdefault("duration_sec", 0.0)
                cliff_obj.setdefault("type", "FINALE_PAYOFF_NO_CLIFFHANGER")
                cliff_obj.setdefault(
                    "resolution_note_vi",
                    "Đóng trọn vòng cung cảm xúc 5 tập và trả toàn bộ đạo cụ xuyên tập.",
                )
                cliff_obj.setdefault("bridge_state", copy.deepcopy(closing_state))
        else:
            if not is_finale and cliff_tpl is not None:
                cliff_obj = {
                    "enabled": True,
                    "duration_sec": CLIFFHANGER_DURATION_SEC,
                    "type": cliff_tpl["type"],
                    "last_line_cut_vi": cliff_tpl["last_line_cut_vi"],
                    "pull_question_vi": cliff_tpl["pull_question_vi"],
                    "micro_sfx": cliff_tpl["micro_sfx"],
                    "visual_action_vi": cliff_tpl["visual_action_vi"],
                    "bridge_state": copy.deepcopy(closing_state),
                }
            else:
                cliff_obj = {
                    "enabled": False,
                    "duration_sec": 0.0,
                    "type": "FINALE_PAYOFF_NO_CLIFFHANGER",
                    "resolution_note_vi": "Đóng trọn vòng cung cảm xúc 5 tập và trả toàn bộ đạo cụ xuyên tập.",
                    "bridge_state": copy.deepcopy(closing_state),
                }
        ep_copy["cliffhanger"] = cliff_obj

        # Shots: preserve author-supplied shots verbatim; synthesize only if absent
        if "shots" not in ep_copy or not isinstance(ep_copy["shots"], list) or not ep_copy["shots"]:
            ep_copy["shots"] = _build_default_shots_for_ep(
                ep_num=ep_num,
                shots_per_ep=shots_per_ep,
                brand_profile=brand_profile,
                cliff_tpl=cliff_tpl,
                sku_info=sku_info,
                active_prop_ids=list(closing_state.get("active_prop_ids", all_prop_ids)),
                location=loc,
                lighting_kelvin=kelvin,
                fps=int(ep_copy["fps"]),
            )

        shots = ep_copy["shots"]
        ep_total_dur = round(sum(float(s.get("duration_sec", 0.0)) for s in shots), 2)
        ep_copy["total_duration_sec"] = ep_total_dur
        ws_actual = sum(1 for s in shots if s.get("shot_size") == "WS/MLS")
        ep_copy["shot_count"] = len(shots)
        ep_copy["ws_mls_count"] = ws_actual
        ep_copy["ws_mls_ratio"] = round(ws_actual / len(shots), 4) if shots else 0.0

        # Product integration block
        if "product_integration" not in ep_copy or not isinstance(
            ep_copy["product_integration"], dict
        ):
            if not is_finale:
                ep_copy["product_integration"] = {
                    "allowed": False,
                    "mode": "FORBIDDEN_BEFORE_FINALE",
                    "empty_tabletop_lock": True,
                    "sku_cutout_file": None,
                    "reason": "Khóa 100% mặt bàn trống ở các tập dẫn chuyện (Tập 01–04), 0% hộp giả.",
                }
            elif sku_info["is_valid"]:
                ep_copy["product_integration"] = {
                    "allowed": True,
                    "mode": "SUBTLE_FINALE_STORY_PAYOFF",
                    "empty_tabletop_lock": False,
                    "sku_cutout_file": sku_info["filename"],
                    "placement_shot_index": len(shots),
                    "reason": "Chỉ lồng tinh tế ở cảnh Coda cuối Tập 05 sau khi tháo nút cảm xúc.",
                }
            else:
                ep_copy["product_integration"] = {
                    "allowed": False,
                    "mode": "LOCKED_EMPTY_TABLETOP_MISSING_SKU",
                    "empty_tabletop_lock": True,
                    "sku_cutout_file": None,
                    "reason": (
                        f"Thiếu/sai SKU_REF ({sku_info['reason']}) -> khóa cứng mặt bàn trống "
                        "ngay cả ở Tập 05, 0% hộp giả."
                    ),
                }

        ep_copy.setdefault("bling_allowed", False)

        # Safe Zone 9:16 overlays (preserve if provided, ensure next-ep pull banner spec exists)
        if (
            "safe_zone_9x16_overlays" not in ep_copy
            or not isinstance(ep_copy["safe_zone_9x16_overlays"], list)
            or not ep_copy["safe_zone_9x16_overlays"]
        ):
            ep_copy["safe_zone_9x16_overlays"] = _build_default_overlays_for_ep(
                ep_num=ep_num,
                title=ep_title,
                brand_profile=brand_profile,
                has_subtle_sku=allow_finale_sku,
                has_cliffhanger=not is_finale,
                ep_total_dur=ep_total_dur,
            )
        elif not is_finale:
            # Ensure a Safe-Zone next-episode pull banner is attached for V17 imports
            has_pull_banner = any(
                o.get("role") == "CLIFFHANGER_NEXT_EP_PULL_BANNER"
                for o in ep_copy["safe_zone_9x16_overlays"]
            )
            if not has_pull_banner:
                cliff_start = round(max(0.0, ep_total_dur - CLIFFHANGER_DURATION_SEC), 2)
                ep_copy["safe_zone_9x16_overlays"].append(
                    clamp_box_to_universal_safe_zone(
                        {
                            "id": f"ep{ep_num}_next_ep_pull_banner",
                            "role": "CLIFFHANGER_NEXT_EP_PULL_BANNER",
                            "text": f"Bấm xem tiếp Tập {ep_num + 1:02d} →",
                            "x": 64,
                            "y": 1245,
                            "width": 520,
                            "height": 74,
                            "start_sec": cliff_start,
                            "end_sec": ep_total_dur,
                            "style": {
                                "bg_hex": brand_profile["banner_bg_hex"],
                                "accent_hex": brand_profile["banner_accent_hex"],
                                "bling_enabled": False,
                            },
                            "motion_physics": {
                                "enter": "bidirectional_blur_focus_in(blur:18px->0px,scale:0.92->1.0,dur:0.26s)",
                                "exit": "bidirectional_blur_focus_out(blur:0px->14px,opacity:1->0,dur:0.20s)",
                            },
                        }
                    )
                )

        # Audio spec
        ep_copy.setdefault(
            "audio_spec",
            {
                "voice_lufs_target": brand_profile["voice_lufs_target"],
                "micro_sfx_db_below_voice": brand_profile["micro_sfx_db_below_voice"],
                "bgm_rule": "skip_if_non_speech_rms_gt_-38_dbfs",
                "allow_cheap_boom_sfx": False,
            },
        )

        # Deliverables (9:16 + Ngang\ 16:9)
        base_file = f"{yymmdd} {brand_code} Tập {ep_num:02d} {ep_title} final.mp4"
        if "deliverables" not in ep_copy or not isinstance(ep_copy["deliverables"], dict):
            ep_copy["deliverables"] = {
                "vertical_9x16": base_file,
                "horizontal_16x9": f"Ngang\\{base_file}",
                "flow_video_mode": "reference",
            }
        else:
            ep_copy["deliverables"].setdefault("flow_video_mode", "reference")

        # Tension points: preserve explicit user tension_curve if given, else assign blueprint target
        bp = FIVE_EPISODE_ARC_BLUEPRINT[idx]
        if "tension_curve" in ep_copy and isinstance(ep_copy["tension_curve"], dict):
            tc = ep_copy["tension_curve"]
            opening_t = float(tc.get("opening", bp["target_opening"]))
            midpoint_t = float(tc.get("midpoint", bp["target_midpoint"]))
            peak_t = float(tc.get("peak", bp["target_peak"]))
            exit_t = float(tc.get("exit", bp["target_exit"]))
        else:
            opening_t = bp["target_opening"]
            midpoint_t = bp["target_midpoint"]
            peak_t = bp["target_peak"]
            exit_t = bp["target_exit"]
        ep_copy["tension_curve"] = {
            "arc_stage": bp["arc_stage"],
            "stage_label_vi": bp["stage_label_vi"],
            "opening": round(opening_t, 1),
            "midpoint": round(midpoint_t, 1),
            "peak": round(peak_t, 1),
            "exit": round(exit_t, 1),
            "pacing_profile": bp["pacing_profile"],
            "emotional_shift_vi": bp["emotional_shift_vi"],
        }

        normalized_eps.append(ep_copy)
        prev_closing_state = closing_state

    return {
        "series_title": str(payload.get("series_title") or "Phim Ngắn Liên Hoàn 5 Tập"),
        "premise": str(payload.get("premise") or ""),
        "brand": brand_code,
        "brand_profile": brand_profile,
        "date_yymmdd": yymmdd,
        "fps": fps,
        "sku_validation": sku_info,
        "continuity_bible": {
            "characters": characters,
            "recurring_props": recurring_props,
        },
        "episodes": normalized_eps,
    }


def evaluate_five_episode_tension_curve(
    episodes: list[dict[str, Any]],
) -> dict[str, Any]:
    """Evaluate the overarching 5-episode tension curve shape, escalation & catharsis."""
    issues: list[str] = []
    recommendations_vi: list[str] = []
    nodes: list[dict[str, Any]] = []

    if len(episodes) != REQUIRED_EPISODES:
        return {
            "arc_shape_score": 0.0,
            "grade": "INVALID_LENGTH",
            "issues": [f"EPISODE_COUNT_NOT_5: got {len(episodes)}"],
            "recommendations_vi": ["Cần đúng 5 tập liên hoàn để chấm Đường Cong Căng Thẳng V32."],
            "nodes": [],
            "metrics": {},
        }

    score = 100.0
    for idx, ep in enumerate(episodes):
        ep_num = int(ep["episode_number"])
        bp = FIVE_EPISODE_ARC_BLUEPRINT[idx]
        tc = ep["tension_curve"]
        op = float(tc["opening"])
        mid = float(tc["midpoint"])
        pk = float(tc["peak"])
        ex = float(tc["exit"])

        node_issues: list[str] = []
        op_lo, op_hi = bp["opening_range"]
        ex_lo, ex_hi = bp["exit_range"]

        if not (op_lo <= op <= op_hi):
            node_issues.append(f"EP{ep_num}_OPENING_TENSION_OUT_OF_BAND ({op} not in {op_lo}..{op_hi})")
            score -= 6.0
        if not (ex_lo <= ex <= ex_hi):
            node_issues.append(f"EP{ep_num}_EXIT_TENSION_OUT_OF_BAND ({ex} not in {ex_lo}..{ex_hi})")
            score -= 8.0
        if pk < max(op, mid, ex) - 1e-6:
            node_issues.append(f"EP{ep_num}_PEAK_BELOW_INTERNAL_POINTS (peak={pk})")
            score -= 6.0

        if ep_num < REQUIRED_EPISODES:
            lift = round(ex - op, 1)
            min_lift = float(bp["min_lift_within_ep"])
            if lift < min_lift:
                node_issues.append(
                    f"EP{ep_num}_WEAK_INTERNAL_ESCALATION (lift={lift} < +{min_lift})"
                )
                score -= 7.0
                recommendations_vi.append(
                    f"Tập {ep_num:02d}: Tăng biên độ leo thang cuối tập thêm ít nhất "
                    f"+{round(min_lift - lift, 1)} điểm để cú chốt Cliffhanger bật rõ."
                )
        else:
            catharsis_drop = round(pk - ex, 1)
            min_drop = float(bp["min_catharsis_drop"])
            if catharsis_drop < min_drop:
                node_issues.append(
                    f"EP5_INSUFFICIENT_CATHARSIS_RELEASE (drop={catharsis_drop} < {min_drop})"
                )
                score -= 12.0
                recommendations_vi.append(
                    "Tập 05: Cần hạ nhiệt rõ hơn sau đỉnh cao trào (giảm >= 50 điểm về cảnh hậu kết ấm áp)."
                )

        issues.extend(node_issues)
        nodes.append(
            {
                "episode_number": ep_num,
                "title": ep["title"],
                "arc_stage": bp["arc_stage"],
                "stage_label_vi": bp["stage_label_vi"],
                "opening_tension": op,
                "midpoint_tension": mid,
                "peak_tension": pk,
                "exit_tension": ex,
                "target_band": {
                    "opening": list(bp["opening_range"]),
                    "exit": list(bp["exit_range"]),
                },
                "within_target_band": len(node_issues) == 0,
                "issues": node_issues,
            }
        )

    # 1. Monotonic escalation across Ep 1 -> Ep 2 -> Ep 3 -> Ep 4 cliffhanger exits
    exits_1_to_4 = [nodes[i]["exit_tension"] for i in range(4)]
    monotonic_ok = all(exits_1_to_4[i] < exits_1_to_4[i + 1] for i in range(3))
    if not monotonic_ok:
        issues.append(f"NON_MONOTONIC_CLIFFHANGER_ESCALATION: exits={exits_1_to_4}")
        score -= 18.0
        recommendations_vi.append(
            "Đường cong 4 điểm treo Tập 01→04 phải tăng tiến nghiêm ngặt (Tập 01 < 02 < 03 < 04) "
            "để khán giả không bị hẫng nhịp giữa series."
        )

    # 2. Ep 4 Darkest-Hour Peak Cliff >= 90 and highest cliffhanger
    ep4_exit = nodes[3]["exit_tension"]
    if ep4_exit < 90.0 or ep4_exit <= max(exits_1_to_4[:3]):
        issues.append(f"EP4_CLIFFHANGER_NOT_SERIES_CRISIS_PEAK (ep4_exit={ep4_exit})")
        score -= 12.0
        recommendations_vi.append(
            "Tập 04 là đỉnh khủng hoảng tiền Tập Kết: đẩy mức căng thẳng cuối Tập 04 lên >= 90."
        )

    # 3. Ep 5 Climax zenith >= Ep 4 cliff exit
    ep5_peak = nodes[4]["peak_tension"]
    if ep5_peak < ep4_exit:
        issues.append(f"EP5_CLIMAX_LOWER_THAN_EP4_CLIFF (ep5_peak={ep5_peak} < ep4_exit={ep4_exit})")
        score -= 12.0
        recommendations_vi.append(
            "Cao trào Tập 05 phải đạt mức >= điểm treo Tập 04 để xứng đáng với kỳ vọng khán giả."
        )

    # 4. Cross-episode momentum bridge: abs(ep[k+1].opening - ep[k].exit) <= 12
    momentum_gaps: list[dict[str, Any]] = []
    for i in range(4):
        prev_exit = nodes[i]["exit_tension"]
        next_open = nodes[i + 1]["opening_tension"]
        gap = round(abs(next_open - prev_exit), 1)
        gap_ok = gap <= MAX_CROSS_EP_MOMENTUM_GAP
        momentum_gaps.append(
            {
                "bridge": f"EP{i + 1}_TO_EP{i + 2}",
                "prev_exit": prev_exit,
                "next_opening": next_open,
                "abs_delta": gap,
                "within_limit": gap_ok,
            }
        )
        if not gap_ok:
            issues.append(
                f"CROSS_EP_MOMENTUM_DROP_EP{i + 1}_TO_EP{i + 2} "
                f"(prev_exit={prev_exit}, next_open={next_open}, delta={gap} > {MAX_CROSS_EP_MOMENTUM_GAP})"
            )
            score -= 10.0
            recommendations_vi.append(
                f"Nối Tập {i + 1:02d}→{i + 2:02d}: Giữ độ lệch căng thẳng mở đầu <= 12 điểm "
                "(giải đáp ngay điểm treo trong 3s đầu, không reset lạnh mạch cảm xúc)."
            )

    # 5. Wave Tension breathing check (at least one controlled midpoint dip in Ep 2 or Ep 3)
    ep2_dip = nodes[1]["opening_tension"] - nodes[1]["midpoint_tension"]
    ep3_dip = nodes[2]["opening_tension"] - nodes[2]["midpoint_tension"]
    has_breathing_trough = (ep2_dip >= 4.0) or (ep3_dip >= 4.0)
    if not has_breathing_trough:
        issues.append(
            f"MISSING_WAVE_TENSION_BREATHING_TROUGH (ep2_dip={ep2_dip:.1f}, ep3_dip={ep3_dip:.1f})"
        )
        score -= 6.0
        recommendations_vi.append(
            "Chèn 1 nhịp lắng nhẹ giữa Tập 02 hoặc Tập 03 (giảm 5–8 điểm rồi bật lại) "
            "để khán giả kịp thở trước cú lật giữa series."
        )

    final_score = round(max(0.0, min(100.0, score)), 1)
    if final_score >= 90.0:
        grade = "S_TIER_MASTER_ARC"
    elif final_score >= 80.0:
        grade = "A_TIER_SOLID_ARC"
    elif final_score >= 65.0:
        grade = "B_TIER_UNEVEN_ARC"
    else:
        grade = "C_TIER_BROKEN_ARC"

    return {
        "arc_shape_score": final_score,
        "grade": grade,
        "monotonic_cliff_escalation": monotonic_ok,
        "has_breathing_trough": has_breathing_trough,
        "momentum_bridges": momentum_gaps,
        "issues": issues,
        "recommendations_vi": recommendations_vi,
        "nodes": nodes,
        "metrics": {
            "ep1_to_ep4_exits": exits_1_to_4,
            "ep4_crisis_peak": ep4_exit,
            "ep5_climax_peak": ep5_peak,
            "ep5_catharsis_drop": round(ep5_peak - nodes[4]["exit_tension"], 1),
        },
    }


def score_episode_open_loop(
    episode: dict[str, Any],
    ep_num: int,
    prev_cliff_type: Optional[str],
    seen_cliff_types: set[str],
    next_episode: Optional[dict[str, Any]],
    brand_profile: dict[str, Any],
    recurring_props: list[dict[str, Any]],
    sku_info: dict[str, Any],
) -> dict[str, Any]:
    """Score Ep 1..4 Cliffhanger Open Loop on a 100-point 6-rubric next-ep click model."""
    cliff = episode.get("cliffhanger") or {}
    shots = episode.get("shots") or []
    last_shot = shots[-1] if shots else {}
    overlays = episode.get("safe_zone_9x16_overlays") or []
    brand_code = brand_profile["brand_code"]

    last_line = str(cliff.get("last_line_cut_vi") or "").strip()
    pull_q = str(cliff.get("pull_question_vi") or "").strip()
    visual_act = str(
        cliff.get("visual_action_vi") or last_shot.get("visual_direction_vi") or ""
    ).strip()
    combined_lower = f"{last_line} {pull_q} {visual_act}".lower()

    deductions: list[str] = []
    rewrite_suggestions_vi: list[str] = []

    # ------------------------------------------------------------------
    # Rubric 1: Open Loop Linguistic Hook & Unresolved Curiosity (25 pts)
    # ------------------------------------------------------------------
    r1 = 0.0
    if cliff.get("enabled") and last_line:
        # 1a. Truncated cut ("..." / "…") or direct urgent question ("?") -> 10 pts
        if last_line.endswith("...") or last_line.endswith("…"):
            r1 += 10.0
        elif last_line.endswith("?"):
            r1 += 9.5
        else:
            r1 += 3.0
            deductions.append("OPEN_LOOP_NOT_TRUNCATED_OR_QUESTION")
            rewrite_suggestions_vi.append(
                f"Tập {ep_num:02d}: Cắt lửng lời thoại bằng dấu '...' hoặc câu hỏi gắt ngay trước từ khóa tiết lộ."
            )

        # 1b. Suspense / information-gap trigger cues -> up to 9 pts
        cue_hits = sum(1 for cue in OPEN_LOOP_SUSPENSE_CUES if cue in combined_lower)
        if cue_hits >= 2:
            r1 += 9.0
        elif cue_hits == 1:
            r1 += 6.5
        else:
            r1 += 2.0
            deductions.append("LOW_CURIOSITY_GAP_LEXICON")
            rewrite_suggestions_vi.append(
                f"Tập {ep_num:02d}: Bổ sung từ khóa tạo khoảng trống thông tin ('Khoan đã...', 'Hóa ra...', 'Tại sao...')."
            )

        # 1c. Optimal concise spoken length for 2.5s window (5..16 words) -> 6 pts
        words = [w for w in re.split(r"\s+", last_line) if w]
        w_cnt = len(words)
        if 5 <= w_cnt <= 16:
            r1 += 6.0
        elif 3 <= w_cnt <= 20:
            r1 += 3.5
            deductions.append(f"OPEN_LOOP_WORD_COUNT_SUBOPTIMAL ({w_cnt} words)")
        else:
            r1 += 1.0
            deductions.append(f"OPEN_LOOP_WORD_COUNT_OUT_OF_WINDOW ({w_cnt} words)")
            rewrite_suggestions_vi.append(
                f"Tập {ep_num:02d}: Rút gọn câu bỏ lửng còn 6–14 từ để khớp khít nhịp 2.5s cuối tập."
            )

        # Heavy penalty for closed-loop / premature resolution / goodbye phrasing
        closed_hits = [p for p in CLOSED_LOOP_SPOILER_PHRASES if p in combined_lower]
        if closed_hits:
            r1 = max(0.0, r1 - 18.0)
            deductions.append(f"CLOSED_LOOP_SPOILER_PHRASE_DETECTED: {closed_hits[0]}")
            rewrite_suggestions_vi.append(
                f"Tập {ep_num:02d}: XÓA ngay câu đóng vòng lặp/chào tạm biệt ('{closed_hits[0]}'); "
                "cắt thẳng ngay đỉnh câu hỏi để kéo bấm xem Tập kế tiếp."
            )
    else:
        deductions.append("MISSING_CLIFFHANGER_LINE_OR_DISABLED")
        rewrite_suggestions_vi.append(
            f"Tập {ep_num:02d}: Bắt buộc kích hoạt điểm treo Cliffhanger 2.5s kèm câu thoại bỏ lửng."
        )

    # ------------------------------------------------------------------
    # Rubric 2: 2.5s Precision, Freeze Framing & Tactile SFX (20 pts)
    # ------------------------------------------------------------------
    r2 = 0.0
    cliff_dur = float(cliff.get("duration_sec", 0.0))
    if abs(cliff_dur - CLIFFHANGER_DURATION_SEC) <= 1e-4:
        r2 += 9.0
    elif 2.2 <= cliff_dur <= 2.8:
        r2 += 5.0
        deductions.append(f"CLIFF_DURATION_SLIGHT_DRIFT ({cliff_dur}s != 2.5s)")
    else:
        deductions.append(f"CLIFF_DURATION_OFF_TARGET ({cliff_dur}s != 2.5s)")
        rewrite_suggestions_vi.append(
            f"Tập {ep_num:02d}: Khóa đúng thời lượng shot Cliffhanger = 2.50s (60f @ 24fps / 75f @ 30fps)."
        )

    last_size = str(last_shot.get("shot_size", ""))
    if last_size in ("CU", "MS"):
        r2 += 6.0
    else:
        r2 += 1.5
        deductions.append(f"CLIFF_FINAL_SHOT_SIZE_TOO_WIDE ({last_size})")
        rewrite_suggestions_vi.append(
            f"Tập {ep_num:02d}: Đổi shot cuối sang Cận (CU) hoặc Trung (MS) để khóa trọn ánh mắt/đạo cụ gây hụt hẫng."
        )

    cliff_sfx = str(cliff.get("micro_sfx") or last_shot.get("micro_sfx") or "").strip()
    if cliff_sfx and not any(kw in cliff_sfx.lower() for kw in CHEAP_BOOM_SFX_KEYWORDS):
        r2 += 5.0
    elif any(kw in cliff_sfx.lower() for kw in CHEAP_BOOM_SFX_KEYWORDS):
        deductions.append(f"CHEAP_BOOM_SFX_ON_CLIFFHANGER ({cliff_sfx})")
        rewrite_suggestions_vi.append(
            f"Tập {ep_num:02d}: Thay '{cliff_sfx}' bằng Tactile Micro-SFX tinh tế (-10.5 dB dưới Voice) như tiếng chốt cửa/sột soạt giấy/nhịp tim trầm."
        )
    else:
        r2 += 1.5
        deductions.append("MISSING_CLIFFHANGER_MICRO_SFX")

    # ------------------------------------------------------------------
    # Rubric 3: Continuity Bridge & Chekhov Prop Anchor (20 pts)
    # ------------------------------------------------------------------
    r3 = 0.0
    curr_close = episode.get("closing_bridge_state") or {}
    next_open = (next_episode or {}).get("opening_bridge_state") or {}
    bridge_fields = ("location", "time_of_day", "lighting_kelvin", "wardrobe_map", "active_prop_ids")
    matched_fields = sum(
        1 for f in bridge_fields if curr_close.get(f) is not None and curr_close.get(f) == next_open.get(f)
    )
    r3 += round((matched_fields / len(bridge_fields)) * 14.0, 2)
    if matched_fields < len(bridge_fields):
        deductions.append(f"BRIDGE_CONTINUITY_PARTIAL ({matched_fields}/{len(bridge_fields)} fields)")
        rewrite_suggestions_vi.append(
            f"Tập {ep_num:02d}→{ep_num + 1:02d}: Đồng bộ 100% bối cảnh, ánh sáng Kelvin, trang phục và đạo cụ qua cầu nối rắc-co."
        )

    active_props = set(curr_close.get("active_prop_ids") or [])
    known_prop_ids = {str(p.get("prop_id")) for p in recurring_props}
    if active_props and active_props.intersection(known_prop_ids):
        r3 += 6.0
    else:
        deductions.append("NO_LOCKED_CHEKHOV_PROP_ANCHOR")

    # ------------------------------------------------------------------
    # Rubric 4: Cliffhanger Archetype Diversity & Non-Repetition (15 pts)
    # ------------------------------------------------------------------
    r4 = 0.0
    ctype = str(cliff.get("type") or "")
    if ctype in VALID_CLIFFHANGER_TYPES:
        r4 += 6.0
        if ctype != prev_cliff_type:
            r4 += 6.0
        else:
            deductions.append(f"REPEATED_CONSECUTIVE_CLIFFHANGER_TYPE ({ctype})")
            rewrite_suggestions_vi.append(
                f"Tập {ep_num:02d}: Đổi mẫu Cliffhanger khác với Tập {ep_num - 1:02d} ({ctype}) trong 5 mẫu chuẩn Studio."
            )
        if ctype not in seen_cliff_types:
            r4 += 3.0
        else:
            deductions.append(f"DUPLICATE_CLIFFHANGER_ARCHETYPE_IN_SERIES ({ctype})")
    else:
        deductions.append(f"UNKNOWN_CLIFFHANGER_ARCHETYPE ({ctype!r})")

    # ------------------------------------------------------------------
    # Rubric 5: Tension Alignment & Safe-Zone Next-Ep Pull Banner (10 pts)
    # ------------------------------------------------------------------
    r5 = 0.0
    bp = FIVE_EPISODE_ARC_BLUEPRINT[ep_num - 1]
    ex_t = float(episode["tension_curve"]["exit"])
    ex_lo, ex_hi = bp["exit_range"]
    if ex_lo <= ex_t <= ex_hi:
        r5 += 5.0
    else:
        deductions.append(f"CLIFF_TENSION_OUT_OF_STAGE_BAND ({ex_t} not in {ex_lo}..{ex_hi})")

    pull_banners = [o for o in overlays if o.get("role") == "CLIFFHANGER_NEXT_EP_PULL_BANNER"]
    if pull_banners and all(validate_safe_zone_box(b)["strict_universal_ok"] for b in pull_banners):
        r5 += 5.0
    else:
        r5 += 1.0
        deductions.append("MISSING_OR_UNSAFE_NEXT_EP_PULL_BANNER")
        rewrite_suggestions_vi.append(
            f"Tập {ep_num:02d}: Gắn thẻ dẫn 'Bấm xem tiếp Tập {ep_num + 1:02d} →' nằm gọn trong Vùng Trắng An Toàn 9:16 (X=54..884, Y=250..1545)."
        )

    # ------------------------------------------------------------------
    # Rubric 6: Brand Cleanliness, 0% Fake Box & Zero Premature SKU (10 pts)
    # ------------------------------------------------------------------
    r6 = 10.0
    prod = episode.get("product_integration") or {}
    if prod.get("allowed") or last_shot.get("sku_cutout_ref"):
        r6 -= 5.0
        deductions.append("PREMATURE_SKU_AT_NON_FINALE_CLIFFHANGER")
    if last_shot.get("tabletop_lock") != "EMPTY_TABLETOP_LOCKED":
        r6 -= 3.0
        deductions.append("CLIFF_SHOT_TABLETOP_NOT_EMPTY_LOCKED")

    fake_hits = scan_affirmative_fake_boxes(
        [
            (f"ep{ep_num}_cliff_line", last_line),
            (f"ep{ep_num}_cliff_visual", visual_act),
            (f"ep{ep_num}_tabletop_state", str(curr_close.get("tabletop_state", ""))),
        ]
    )
    if fake_hits:
        r6 -= 6.0
        deductions.append(f"FAKE_BOX_DETECTED_IN_CLIFFHANGER ({fake_hits[0]['pattern']})")

    if brand_code == "AVPM":
        if (
            episode.get("bling_allowed")
            or last_shot.get("bling_effect_enabled")
            or any(kw in combined_lower for kw in BLING_EFFECT_KEYWORDS)
        ):
            r6 -= 6.0
            deductions.append("AVPM_BLING_VIOLATION_IN_CLIFFHANGER")

    claim_hits = scan_forbidden_claims([last_line, pull_q, visual_act], brand_code)
    if claim_hits:
        r6 -= 6.0
        deductions.append(f"FORBIDDEN_AD_CLAIM_IN_CLIFFHANGER ({claim_hits[0]['phrase']})")

    r6 = max(0.0, r6)

    total_score = round(min(100.0, r1 + r2 + r3 + r4 + r5 + r6), 1)
    if total_score >= 90.0:
        tier = "S_TIER_INSTANT_BINGE"
        verdict_vi = "Kéo bấm xem Tập tiếp theo cực mạnh"
    elif total_score >= 80.0:
        tier = "A_TIER_STRONG_PULL"
        verdict_vi = "Đủ lực giữ chân kéo sang Tập tiếp theo"
    elif total_score >= 65.0:
        tier = "B_TIER_NEEDS_SHARPENING"
        verdict_vi = "Cần siết câu cắt lửng hoặc tăng lực tò mò cuối tập"
    else:
        tier = "C_TIER_WEAK_OR_CLOSED_LOOP"
        verdict_vi = "Cảnh báo tụt view — câu bỏ lửng quá yếu hoặc lỡ đóng vòng lặp"

    # Provide a crisp upgraded template line whenever score < 85
    if total_score < 85.0 and not rewrite_suggestions_vi:
        fallback_tpl = CLIFFHANGER_TEMPLATES[(ep_num - 1) % len(CLIFFHANGER_TEMPLATES)]
        rewrite_suggestions_vi.append(
            f"Gợi ý câu bỏ lửng chuẩn Tập {ep_num:02d}: \"{fallback_tpl['last_line_cut_vi']}\""
        )

    return {
        "episode_number": ep_num,
        "title": episode["title"],
        "cliffhanger_type": ctype,
        "duration_sec": cliff_dur,
        "last_line_cut_vi": last_line,
        "pull_question_vi": pull_q,
        "open_loop_score": total_score,
        "tier": tier,
        "verdict_vi": verdict_vi,
        "rubric_breakdown": {
            "open_loop_hook_strength_25": round(r1, 2),
            "timing_and_freeze_precision_20": round(r2, 2),
            "continuity_and_prop_anchor_20": round(r3, 2),
            "template_diversity_15": round(r4, 2),
            "escalation_and_next_ep_banner_10": round(r5, 2),
            "brand_cleanliness_zero_fake_box_10": round(r6, 2),
        },
        "deductions": deductions,
        "suggested_open_loop_upgrades_vi": rewrite_suggestions_vi,
    }


def score_finale_payoff(
    finale_ep: dict[str, Any],
    ep1_to_4_scores: list[dict[str, Any]],
    recurring_props: list[dict[str, Any]],
    sku_info: dict[str, Any],
    brand_profile: dict[str, Any],
) -> dict[str, Any]:
    """Evaluate Ep 5 Finale payoff closure, prop return, catharsis & subtle SKU/empty lock."""
    score = 100.0
    notes: list[str] = []

    cliff = finale_ep.get("cliffhanger") or {}
    if cliff.get("enabled"):
        score -= 25.0
        notes.append("FINALE_SHOULD_RESOLVE_NOT_END_WITH_UNRESOLVED_CLIFFHANGER")

    tc = finale_ep["tension_curve"]
    catharsis_drop = round(float(tc["peak"]) - float(tc["exit"]), 1)
    if catharsis_drop < 50.0:
        score -= 20.0
        notes.append(f"FINALE_CATHARSIS_DROP_LOW ({catharsis_drop} < 50)")

    # Verify all recurring props pay off by Ep 5
    unpaid_props = [
        p.get("prop_id")
        for p in recurring_props
        if int(p.get("payoff_episode", REQUIRED_EPISODES)) != REQUIRED_EPISODES
        and int(p.get("payoff_episode", REQUIRED_EPISODES)) > REQUIRED_EPISODES
    ]
    if unpaid_props:
        score -= 15.0
        notes.append(f"FINALE_UNPAID_PROPS: {unpaid_props}")

    # Verify Finale SKU / Empty Tabletop discipline
    prod = finale_ep.get("product_integration") or {}
    shots = finale_ep.get("shots") or []
    last_shot = shots[-1] if shots else {}
    if sku_info["is_valid"]:
        if prod.get("allowed") and last_shot.get("sku_cutout_ref") == sku_info["filename"]:
            sku_mode = f"SUBTLE_CODA_VERIFIED ({sku_info['filename']})"
        elif not prod.get("allowed") and prod.get("empty_tabletop_lock"):
            sku_mode = "OPTIONAL_EMPTY_TABLETOP_CLEAN"
        else:
            score -= 20.0
            sku_mode = "FINALE_SKU_MISMATCH"
            notes.append("FINALE_SKU_NOT_MATCHING_VALIDATED_SP_CUTOUT")
    else:
        if (not prod.get("allowed")) and prod.get("empty_tabletop_lock") and all(
            s.get("tabletop_lock") == "EMPTY_TABLETOP_LOCKED" for s in shots
        ):
            sku_mode = "LOCKED_EMPTY_TABLETOP_100_ZERO_FAKE_BOX"
        else:
            score -= 30.0
            sku_mode = "VIOLATION_MISSING_SKU_TABLETOP_UNLOCKED"
            notes.append("FINALE_MISSING_SKU_MUST_LOCK_EMPTY_TABLETOP_100")

    # Verify AVPM 0% Bling in Finale
    if brand_profile["brand_code"] == "AVPM":
        if finale_ep.get("bling_allowed") or any(s.get("bling_effect_enabled") for s in shots):
            score -= 25.0
            notes.append("AVPM_BLING_FORBIDDEN_IN_FINALE")

    resolved_loops = [
        {
            "from_episode": s["episode_number"],
            "cliffhanger_type": s["cliffhanger_type"],
            "question_resolved_vi": s["pull_question_vi"] or s["last_line_cut_vi"],
            "resolved_in_ep5": True,
        }
        for s in ep1_to_4_scores
    ]

    return {
        "episode_number": REQUIRED_EPISODES,
        "title": finale_ep["title"],
        "finale_payoff_score": round(max(0.0, score), 1),
        "catharsis_drop": catharsis_drop,
        "sku_coda_status": sku_mode,
        "resolved_open_loops": resolved_loops,
        "notes": notes,
    }


def audit_five_episode_arc(
    report: dict[str, Any],
    min_open_loop_score: float = DEFAULT_MIN_OPEN_LOOP_SCORE,
) -> dict[str, Any]:
    """Independently audit the complete 5-episode arc, open loops & Studio V32 locks."""
    errors: list[str] = []
    warnings: list[str] = []

    brand = str(report.get("brand", "")).upper()
    if brand not in ALLOWED_BRANDS:
        errors.append(f"INVALID_BRAND: {brand!r}")
        return {"status": "FAIL", "errors": errors, "warnings": warnings, "metrics": {}}

    episodes = report.get("episodes") or []
    if len(episodes) != REQUIRED_EPISODES:
        errors.append(f"EPISODE_COUNT_MUST_BE_5: got {len(episodes)}")
        return {"status": "FAIL", "errors": errors, "warnings": warnings, "metrics": {}}

    sku_raw = report.get("sku_validation", {}).get("raw_ref")
    sku_info = validate_sku_ref(sku_raw)
    if not sku_info["is_valid"]:
        warnings.append(
            f"SKU_REF_MISSING_OR_INVALID ({sku_info['reason']}): locked 100% empty tabletop across all 5 episodes."
        )

    # 1. Tension Arc Audit
    arc_eval = evaluate_five_episode_tension_curve(episodes)
    for arc_issue in arc_eval["issues"]:
        errors.append(f"TENSION_ARC: {arc_issue}")

    # 2. Per-episode Cliffhanger Open Loop, Shot Ratio, Fake Box, Bling, Safe Zone, Filename, Audio
    total_shots = 0
    total_ws = 0
    prev_cliff_type: Optional[str] = None
    seen_cliff_types: set[str] = set()
    yymmdd = str(report.get("date_yymmdd", ""))
    all_claim_texts: list[str] = [
        str(report.get("series_title", "")),
        str(report.get("premise", "")),
    ]
    affirmative_box_texts: list[tuple[str, str]] = []
    recurring_props = report.get("continuity_bible", {}).get("recurring_props", [])
    for p in recurring_props:
        affirmative_box_texts.append((f"prop_{p.get('prop_id')}_name", str(p.get("name", ""))))
        affirmative_box_texts.append(
            (f"prop_{p.get('prop_id')}_visual", str(p.get("visual_lock", "")))
        )

    recomputed_open_loop_scores: list[float] = []

    for idx, ep in enumerate(episodes):
        ep_num = int(ep.get("episode_number", idx + 1))
        if ep_num != idx + 1:
            errors.append(f"EPISODE_NUMBER_SEQUENCE_BROKEN: expected {idx + 1}, got {ep_num}")
        is_finale = ep_num == REQUIRED_EPISODES
        shots = ep.get("shots") or []
        if not shots:
            errors.append(f"EP{ep_num}_NO_SHOTS")
            continue

        # 2a. 25%-35% WS/MLS per episode + zero jump cuts + Wave Pacing
        ws_ep = sum(1 for s in shots if s.get("shot_size") == "WS/MLS")
        ep_ws_ratio = ws_ep / len(shots)
        total_shots += len(shots)
        total_ws += ws_ep
        if not (WS_MLS_MIN_RATIO - 1e-9 <= ep_ws_ratio <= WS_MLS_MAX_RATIO + 1e-9):
            errors.append(
                f"EP{ep_num}_WS_MLS_OUT_OF_RANGE: {ep_ws_ratio:.3f} (require 0.25..0.35)"
            )
        for s_i in range(1, len(shots)):
            if shots[s_i].get("shot_size") == shots[s_i - 1].get("shot_size"):
                errors.append(
                    f"EP{ep_num}_JUMP_CUT_SAME_SHOT_SIZE at shot {s_i + 1}: {shots[s_i].get('shot_size')}"
                )
        durs = [float(s.get("duration_sec", 0.0)) for s in shots]
        for s_i in range(len(durs) - 3):
            if durs[s_i] == durs[s_i + 1] == durs[s_i + 2] == durs[s_i + 3]:
                errors.append(f"EP{ep_num}_MONOTONE_PACING at shot {s_i + 1}")

        # 2b. Cliffhanger Open Loop rules (Ep 1..4)
        cliff = ep.get("cliffhanger") or {}
        if not is_finale:
            if not cliff.get("enabled"):
                errors.append(f"EP{ep_num}_MISSING_CLIFFHANGER")
            if abs(float(cliff.get("duration_sec", 0.0)) - CLIFFHANGER_DURATION_SEC) > 1e-6:
                errors.append(
                    f"EP{ep_num}_CLIFFHANGER_DURATION_NOT_2_5S: {cliff.get('duration_sec')}"
                )
            ctype = str(cliff.get("type") or "")
            if ctype not in VALID_CLIFFHANGER_TYPES:
                errors.append(f"EP{ep_num}_INVALID_CLIFFHANGER_TYPE: {ctype!r}")
            if ctype and ctype == prev_cliff_type:
                errors.append(f"EP{ep_num}_REPEATED_CLIFFHANGER_TYPE: {ctype}")

            next_ep = episodes[idx + 1] if idx + 1 < len(episodes) else None
            ol_res = score_episode_open_loop(
                episode=ep,
                ep_num=ep_num,
                prev_cliff_type=prev_cliff_type,
                seen_cliff_types=seen_cliff_types,
                next_episode=next_ep,
                brand_profile=BRAND_PROFILES[brand],
                recurring_props=recurring_props,
                sku_info=sku_info,
            )
            recomputed_open_loop_scores.append(ol_res["open_loop_score"])
            if ol_res["open_loop_score"] < min_open_loop_score:
                errors.append(
                    f"EP{ep_num}_OPEN_LOOP_SCORE_BELOW_THRESHOLD: "
                    f"{ol_res['open_loop_score']} < {min_open_loop_score}"
                )
            for ded in ol_res["deductions"]:
                if ded.startswith("CLOSED_LOOP_SPOILER_PHRASE_DETECTED"):
                    errors.append(f"EP{ep_num}_{ded}")
                if ded.startswith("CHEAP_BOOM_SFX_ON_CLIFFHANGER"):
                    errors.append(f"EP{ep_num}_{ded}")

            prev_cliff_type = ctype
            if ctype:
                seen_cliff_types.add(ctype)

        # 2c. Cross-episode continuity bridge match
        if idx > 0:
            prev_close = episodes[idx - 1].get("closing_bridge_state") or {}
            curr_open = ep.get("opening_bridge_state") or {}
            for field in ("location", "time_of_day", "lighting_kelvin", "wardrobe_map"):
                if prev_close.get(field) != curr_open.get(field):
                    errors.append(
                        f"CONTINUITY_BRIDGE_MISMATCH_EP{ep_num - 1}_TO_EP{ep_num}: field={field}"
                    )

        # 2d. 0% Fake Box & SP_*_CUTOUT.png tabletop lock
        prod = ep.get("product_integration") or {}
        if not is_finale and prod.get("allowed"):
            errors.append(f"EP{ep_num}_PREMATURE_PRODUCT_PLACEMENT")
        if is_finale and not sku_info["is_valid"]:
            if prod.get("allowed") or not prod.get("empty_tabletop_lock"):
                errors.append(f"EP{ep_num}_MISSING_SKU_MUST_LOCK_EMPTY_TABLETOP")
        if is_finale and prod.get("allowed"):
            prod_file = str(prod.get("sku_cutout_file") or "")
            if not validate_sku_ref(prod_file)["is_valid"]:
                errors.append(f"EP{ep_num}_INVALID_SKU_CUTOUT_FILE: {prod_file!r}")

        closing_tstate = str(ep.get("closing_bridge_state", {}).get("tabletop_state", ""))
        affirmative_box_texts.append((f"ep{ep_num}_tabletop_state", closing_tstate))

        for shot in shots:
            s_idx = shot.get("shot_index")
            s_sku = shot.get("sku_cutout_ref")
            if not is_finale and s_sku:
                errors.append(f"EP{ep_num}_SHOT{s_idx}_SKU_BEFORE_FINALE")
            if s_sku and not validate_sku_ref(str(s_sku))["is_valid"]:
                errors.append(f"EP{ep_num}_SHOT{s_idx}_INVALID_SKU_CUTOUT_REF: {s_sku!r}")
            if not sku_info["is_valid"] and shot.get("tabletop_lock") != "EMPTY_TABLETOP_LOCKED":
                errors.append(f"EP{ep_num}_SHOT{s_idx}_TABLETOP_NOT_LOCKED_EMPTY")
            if not is_finale and shot.get("tabletop_lock") != "EMPTY_TABLETOP_LOCKED":
                errors.append(f"EP{ep_num}_SHOT{s_idx}_PRE_FINALE_TABLETOP_NOT_EMPTY")
            if shot.get("tabletop_lock") == "EMPTY_TABLETOP_LOCKED" and not str(
                shot.get("prompt_negative_lock", "")
            ).strip():
                errors.append(f"EP{ep_num}_SHOT{s_idx}_MISSING_EMPTY_TABLETOP_NEGATIVE_PROMPT")

            # Flow reference mode & dual aspect
            fcfg = shot.get("flow_generation") or {}
            if fcfg.get("video_mode") != "reference":
                errors.append(f"EP{ep_num}_SHOT{s_idx}_FLOW_MODE_NOT_REFERENCE")
            if set(fcfg.get("aspect_targets", [])) != {"9:16", "16:9"}:
                errors.append(f"EP{ep_num}_SHOT{s_idx}_MISSING_DUAL_ASPECT_TARGETS")

            vdir = str(shot.get("visual_direction_vi", ""))
            affirmative_box_texts.append((f"ep{ep_num}_shot{s_idx}_visual", vdir))
            all_claim_texts.append(vdir)

            # AVPM 0% Bling hard lock on shots
            if brand == "AVPM":
                if shot.get("bling_effect_enabled"):
                    errors.append(f"AVPM_BLING_FORBIDDEN_EP{ep_num}_SHOT{s_idx}")
                if any(kw in vdir.lower() for kw in BLING_EFFECT_KEYWORDS):
                    errors.append(f"AVPM_BLING_KEYWORD_DETECTED_EP{ep_num}_SHOT{s_idx}")

        if brand == "AVPM" and ep.get("bling_allowed"):
            errors.append(f"AVPM_BLING_ALLOWED_MUST_BE_FALSE_EP{ep_num}")

        # 2e. 9:16 Safe Zone check (all 5 black zones) + AVPM Bling on overlays
        for box in ep.get("safe_zone_9x16_overlays", []):
            res = validate_safe_zone_box(box)
            if not res["valid"]:
                errors.extend([f"EP{ep_num}_SAFEZONE: {v}" for v in res["violations"]])
            btxt = str(box.get("text", ""))
            all_claim_texts.append(btxt)
            affirmative_box_texts.append((f"ep{ep_num}_overlay_{box.get('id')}", btxt))
            if brand == "AVPM":
                if box.get("style", {}).get("bling_enabled"):
                    errors.append(f"AVPM_BLING_OVERLAY_FORBIDDEN_EP{ep_num}: {box.get('id')}")
                if any(kw in btxt.lower() for kw in BLING_EFFECT_KEYWORDS):
                    errors.append(f"AVPM_BLING_KEYWORD_OVERLAY_EP{ep_num}: {box.get('id')}")

        # 2f. Audio spec check (-14.0 LUFS, Micro-SFX -14..-9 dB, zero cheap boom)
        aspec = ep.get("audio_spec") or {}
        if abs(float(aspec.get("voice_lufs_target", 0.0)) - (-14.0)) > 0.1:
            errors.append(f"EP{ep_num}_AUDIO_VOICE_LUFS_NOT_-14: {aspec.get('voice_lufs_target')}")
        sfx_db = float(aspec.get("micro_sfx_db_below_voice", 0.0))
        if not (-14.0 <= sfx_db <= -9.0):
            errors.append(f"EP{ep_num}_AUDIO_MICRO_SFX_OUT_OF_RANGE: {sfx_db}")
        if aspec.get("allow_cheap_boom_sfx") is not False:
            errors.append(f"EP{ep_num}_AUDIO_CHEAP_BOOM_SFX_FORBIDDEN")

        # 2g. Deliverable filename checks (<YYMMDD> <Brand> <Vietnamese> final.mp4 & Ngang\)
        deliv = ep.get("deliverables") or {}
        for key in ("vertical_9x16", "horizontal_16x9"):
            fname = str(deliv.get(key, ""))
            fn_res = validate_deliverable_filename(fname, brand, yymmdd)
            if not fn_res["valid"]:
                errors.extend([f"EP{ep_num}_{key}: {e}" for e in fn_res["errors"]])
        if not str(deliv.get("horizontal_16x9", "")).startswith("Ngang\\"):
            errors.append(f"EP{ep_num}_HORIZONTAL_MUST_START_WITH_NGANG_DIR")

        # Collect remaining texts
        ep_title = str(ep.get("title", ""))
        ep_conf = str(ep.get("core_conflict", ""))
        c_line = str(cliff.get("last_line_cut_vi", ""))
        c_q = str(cliff.get("pull_question_vi", ""))
        all_claim_texts.extend([ep_title, ep_conf, c_line, c_q])
        affirmative_box_texts.extend(
            [
                (f"ep{ep_num}_conflict", ep_conf),
                (f"ep{ep_num}_cliff_line", c_line),
            ]
        )
        if brand == "AVPM":
            ep_bl_str = f"{ep_title} {ep_conf} {c_line} {c_q}".lower()
            if any(kw in ep_bl_str for kw in BLING_EFFECT_KEYWORDS):
                errors.append(f"AVPM_BLING_KEYWORD_IN_EP{ep_num}_TEXT")

    # 3. Series-wide WS/MLS 25%-35% check
    series_ws_ratio = (total_ws / total_shots) if total_shots > 0 else 0.0
    if not (WS_MLS_MIN_RATIO - 1e-9 <= series_ws_ratio <= WS_MLS_MAX_RATIO + 1e-9):
        errors.append(
            f"SERIES_WS_MLS_OUT_OF_RANGE: {series_ws_ratio:.3f} (require 0.25..0.35)"
        )

    # 4. 0% Fake Box scan across all affirmative texts
    fake_box_hits = scan_affirmative_fake_boxes(affirmative_box_texts)
    for hit in fake_box_hits:
        errors.append(
            f"FAKE_BOX_DETECTED ({hit['source']}): '{hit['pattern']}' -> {hit['excerpt']}"
        )

    # 5. Vietnamese Pharma/TPBS Forbidden Claims scan
    for hit in scan_forbidden_claims(all_claim_texts, brand):
        errors.append(f"FORBIDDEN_AD_CLAIM ({brand}): '{hit['phrase']}'")

    avg_open_loop = (
        round(sum(recomputed_open_loop_scores) / len(recomputed_open_loop_scores), 1)
        if recomputed_open_loop_scores
        else 0.0
    )

    return {
        "status": "PASS" if not errors else "FAIL",
        "errors": errors,
        "warnings": warnings,
        "metrics": {
            "episodes_count": len(episodes),
            "total_shots": total_shots,
            "total_ws_mls_shots": total_ws,
            "series_ws_mls_ratio": round(series_ws_ratio, 4),
            "arc_shape_score": arc_eval["arc_shape_score"],
            "avg_ep1_to_ep4_open_loop_score": avg_open_loop,
            "min_ep1_to_ep4_open_loop_score": (
                min(recomputed_open_loop_scores) if recomputed_open_loop_scores else 0.0
            ),
            "fake_box_hits_count": len(fake_box_hits),
            "sku_valid": sku_info["is_valid"],
            "bling_policy": "0_PERCENT_HARD_LOCKED" if brand == "AVPM" else "STORY_DISABLED",
        },
    }


def build_and_score_five_episode_arc(
    series_payload: Optional[Any],
    brand: str = "HTPM",
    date_yymmdd: Optional[str] = None,
    sku_ref_override: Optional[str] = None,
    fps: int = DEFAULT_FPS,
    min_open_loop_score: float = DEFAULT_MIN_OPEN_LOOP_SCORE,
) -> dict[str, Any]:
    """Design the 5-episode tension arc, score Ep 1..4 Cliffhanger Open Loops & audit V32."""
    brand_code = brand.strip().upper()
    if brand_code not in ALLOWED_BRANDS:
        raise ValueError(
            f"Thương hiệu không hợp lệ: {brand!r}. Chỉ hỗ trợ: {ALLOWED_BRANDS}."
        )
    if fps not in ALLOWED_FPS:
        raise ValueError(f"FPS không hợp lệ: {fps}. Chỉ hỗ trợ: {ALLOWED_FPS}.")

    yymmdd = str(date_yymmdd or dt.datetime.now().strftime("%y%m%d")).strip()
    normalized = _normalize_five_episode_series(
        raw_payload=series_payload,
        brand_code=brand_code,
        date_yymmdd=yymmdd,
        sku_override=sku_ref_override,
        fps=fps,
    )

    episodes = normalized["episodes"]
    brand_profile = normalized["brand_profile"]
    sku_info = normalized["sku_validation"]
    recurring_props = normalized["continuity_bible"]["recurring_props"]

    tension_arc = evaluate_five_episode_tension_curve(episodes)

    ep_open_loop_scores: list[dict[str, Any]] = []
    prev_cliff_type: Optional[str] = None
    seen_cliff_types: set[str] = set()

    for idx in range(REQUIRED_EPISODES - 1):
        ep = episodes[idx]
        nxt_ep = episodes[idx + 1]
        scored = score_episode_open_loop(
            episode=ep,
            ep_num=idx + 1,
            prev_cliff_type=prev_cliff_type,
            seen_cliff_types=seen_cliff_types,
            next_episode=nxt_ep,
            brand_profile=brand_profile,
            recurring_props=recurring_props,
            sku_info=sku_info,
        )
        ep_open_loop_scores.append(scored)
        ctype = scored["cliffhanger_type"]
        prev_cliff_type = ctype
        if ctype:
            seen_cliff_types.add(ctype)

    finale_payoff = score_finale_payoff(
        finale_ep=episodes[REQUIRED_EPISODES - 1],
        ep1_to_4_scores=ep_open_loop_scores,
        recurring_props=recurring_props,
        sku_info=sku_info,
        brand_profile=brand_profile,
    )

    avg_ol = round(
        sum(s["open_loop_score"] for s in ep_open_loop_scores) / len(ep_open_loop_scores),
        1,
    )
    composite_binge_index = round(
        0.40 * tension_arc["arc_shape_score"]
        + 0.45 * avg_ol
        + 0.15 * finale_payoff["finale_payoff_score"],
        1,
    )

    report: dict[str, Any] = {
        "schema_version": "V32_FIVE_EPISODE_ARC_AND_OPEN_LOOP_SCORER_1.0",
        "series_title": normalized["series_title"],
        "premise": normalized["premise"],
        "brand": brand_code,
        "brand_profile": brand_profile,
        "date_yymmdd": normalized["date_yymmdd"],
        "fps": fps,
        "episodes_count": REQUIRED_EPISODES,
        "sku_validation": sku_info,
        "zero_fake_box_policy": {
            "fake_box_allowed": False,
            "ep1_to_ep4_tabletop_lock": "EMPTY_TABLETOP_LOCKED_100",
            "ep5_tabletop_policy": (
                f"SUBTLE_CODA_ONLY_WITH_{sku_info['filename']}"
                if sku_info["is_valid"]
                else "LOCKED_EMPTY_TABLETOP_100_MISSING_SKU"
            ),
        },
        "continuity_bible": normalized["continuity_bible"],
        "five_episode_tension_arc": tension_arc,
        "cliffhanger_open_loop_scorecard": {
            "min_pass_threshold": min_open_loop_score,
            "average_open_loop_score": avg_ol,
            "strongest_cliffhanger_episode": max(
                ep_open_loop_scores, key=lambda x: x["open_loop_score"]
            )["episode_number"],
            "weakest_cliffhanger_episode": min(
                ep_open_loop_scores, key=lambda x: x["open_loop_score"]
            )["episode_number"],
            "episodes_1_to_4": ep_open_loop_scores,
            "episode_5_finale_payoff": finale_payoff,
            "composite_binge_retention_index": composite_binge_index,
        },
        "episodes": episodes,
    }
    report["audit"] = audit_five_episode_arc(
        report, min_open_loop_score=min_open_loop_score
    )
    return report


def render_arc_markdown(report: dict[str, Any]) -> str:
    """Render a Vietnamese V32 Tension Arc & Cliffhanger Open-Loop Scorecard report."""
    arc = report["five_episode_tension_arc"]
    sc = report["cliffhanger_open_loop_scorecard"]
    audit = report["audit"]
    sku = report["sku_validation"]
    lines = [
        f"# Báo Cáo Đường Cong Căng Thẳng 5 Tập & Chấm Điểm Bỏ Lửng Cuối Tập (V32)",
        "",
        f"- **Series**: {report['series_title']} (`{report['brand']}` — {report['brand_profile']['brand_full']})",
        f"- **Chỉ số Giữ Chân Bấm Xem Tiếp (`Binge Retention Index`)**: `{sc['composite_binge_retention_index']}/100`",
        f"- **Điểm Đường Cong Căng Thẳng 5 Tập**: `{arc['arc_shape_score']}/100` (`{arc['grade']}`)",
        f"- **Điểm Trung Bình Câu Bỏ Lửng Tập 01→04**: `{sc['average_open_loop_score']}/100`",
        f"- **Tỷ lệ Cảnh Toàn `WS/MLS` toàn chuỗi**: `{audit['metrics']['series_ws_mls_ratio'] * 100:.1f}%` (chuẩn `25%–35%`)",
        f"- **Khóa `0%` Hộp Giả & `SKU_REF`**: `{sku['filename'] or 'KHÔNG CÓ'}` -> `{report['zero_fake_box_policy']['ep5_tabletop_policy']}`",
        f"- **Kiểm định V32**: `{audit['status']}`",
        "",
        "## 1. Biểu Đồ Đường Cong Căng Thẳng Xuyên Suốt 5 Tập",
        "| Tập | Vai trò đường dây | Mở tập | Giữa tập | Đỉnh tập | Kết tập | Biểu đồ căng thẳng |",
        "| :--- | :--- | :---: | :---: | :---: | :---: | :--- |",
    ]
    for node in arc["nodes"]:
        bar_len = max(1, int(round(node["exit_tension"] / 5.0)))
        bar = "█" * bar_len
        lines.append(
            f"| **Tập {node['episode_number']:02d}** | {node['stage_label_vi']} | "
            f"`{node['opening_tension']}` | `{node['midpoint_tension']}` | "
            f"`{node['peak_tension']}` | `{node['exit_tension']}` | `{bar}` ({node['exit_tension']}) |"
        )

    lines.extend(
        [
            "",
            "## 2. Bảng Chấm Điểm Câu Bỏ Lửng Cuối Tập (`Cliffhanger Open Loop` — Tập 01→04)",
            "| Tập | Mẫu Cliffhanger | Thời lượng | Câu bỏ lửng cuối tập | Điểm | Xếp hạng |",
            "| :--- | :--- | :---: | :--- | :---: | :--- |",
        ]
    )
    for item in sc["episodes_1_to_4"]:
        lines.append(
            f"| **Tập {item['episode_number']:02d}** | `{item['cliffhanger_type']}` | "
            f"`{item['duration_sec']}s` | \"{item['last_line_cut_vi']}\" | "
            f"**`{item['open_loop_score']}/100`** | `{item['tier']}` |"
        )

    fin = sc["episode_5_finale_payoff"]
    lines.extend(
        [
            "",
            "## 3. Nghiệm Thu Tập 05 (Tháo Nút & Hậu Kết)",
            f"- **Điểm Payoff Tập 05**: `{fin['finale_payoff_score']}/100` (biên độ giải tỏa cảm xúc `-{fin['catharsis_drop']}` điểm)",
            f"- **Chính sách sản phẩm / mặt bàn**: `{fin['sku_coda_status']}`",
            "",
            "## 4. Danh Sách Xuất Bản Chuẩn Studio (`9:16` + `Ngang\\` `16:9`)",
        ]
    )
    for ep in report["episodes"]:
        d = ep["deliverables"]
        lines.append(
            f"- **Tập {ep['episode_number']:02d}** (`WS/MLS={ep['ws_mls_ratio'] * 100:.1f}%`): "
            f"`{d['vertical_9x16']}` | `{d['horizontal_16x9']}`"
        )
    return "\n".join(lines) + "\n"


def _run_self_test() -> int:
    """Execute 20 realistic verification cases covering all V32 Studio rules."""
    cases: list[tuple[str, bool, str]] = []

    def record(name: str, passed: bool, detail: str = "") -> None:
        cases.append((name, passed, detail))

    # 1. Default 5-ep HTPM with valid SP_*_CUTOUT.png passes full arc, open-loop & audit
    r_htpm = build_and_score_five_episode_arc(
        None,
        brand="HTPM",
        date_yymmdd="261129",
        sku_ref_override="Z:\\Brand\\SP_HTPM_DIEU_KINH_CUTOUT.png",
    )
    ol_htpm = r_htpm["cliffhanger_open_loop_scorecard"]["episodes_1_to_4"]
    record(
        "01_htpm_5ep_default_arc_and_scores_pass",
        r_htpm["audit"]["status"] == "PASS"
        and r_htpm["five_episode_tension_arc"]["arc_shape_score"] >= 95.0
        and all(item["open_loop_score"] >= 88.0 for item in ol_htpm)
        and r_htpm["episodes"][4]["product_integration"]["allowed"] is True
        and all(not ep["product_integration"]["allowed"] for ep in r_htpm["episodes"][:4]),
        str(r_htpm["audit"]),
    )

    # 2. AVPM 5-ep locks 0% Bling everywhere with valid SP_AVPM SKU
    r_avpm = build_and_score_five_episode_arc(
        None,
        brand="AVPM",
        date_yymmdd="261129",
        sku_ref_override="SP_AVPM_AN_TAM_CUTOUT.png",
    )
    avpm_zero_bling = all(
        (not ep["bling_allowed"])
        and all(not s["bling_effect_enabled"] for s in ep["shots"])
        and all(not o.get("style", {}).get("bling_enabled", False) for o in ep["safe_zone_9x16_overlays"])
        for ep in r_avpm["episodes"]
    )
    record(
        "02_avpm_5ep_zero_bling_and_valid_sku",
        r_avpm["audit"]["status"] == "PASS" and avpm_zero_bling,
        str(r_avpm["audit"]),
    )

    # 3. K4 5-ep with missing SKU locks EMPTY_TABLETOP across ALL 5 episodes (0% fake box)
    r_k4_no_sku = build_and_score_five_episode_arc(
        None, brand="K4", date_yymmdd="261129", sku_ref_override=""
    )
    ep5_no_sku = r_k4_no_sku["episodes"][4]
    record(
        "03_k4_missing_sku_locks_empty_tabletop_all_5_eps",
        r_k4_no_sku["audit"]["status"] == "PASS"
        and ep5_no_sku["product_integration"]["allowed"] is False
        and ep5_no_sku["product_integration"]["empty_tabletop_lock"] is True
        and all(
            s["tabletop_lock"] == "EMPTY_TABLETOP_LOCKED"
            for ep in r_k4_no_sku["episodes"]
            for s in ep["shots"]
        ),
    )

    # 4. Reject non-5-episode series (4 eps and 6 eps)
    bad_len_rejected = True
    for bad_n in (4, 6):
        try:
            build_and_score_five_episode_arc(
                {"episodes": [{"episode_number": i + 1, "title": f"Tập {i + 1}"} for i in range(bad_n)]},
                brand="HTPM",
                date_yymmdd="261129",
            )
            bad_len_rejected = False
        except ValueError:
            pass
    record("04_reject_non_5_episode_series", bad_len_rejected)

    # 5. Tension curve monotonic escalation Ep1 < Ep2 < Ep3 < Ep4, Ep4 >= 90 & Ep5 catharsis >= 50
    arc_nodes = r_htpm["five_episode_tension_arc"]["nodes"]
    exits = [n["exit_tension"] for n in arc_nodes[:4]]
    record(
        "05_tension_curve_monotonic_escalation_and_ep5_catharsis",
        exits == [72.0, 80.0, 88.0, 96.0]
        and arc_nodes[3]["exit_tension"] >= 90.0
        and arc_nodes[4]["peak_tension"] >= arc_nodes[3]["exit_tension"]
        and (arc_nodes[4]["peak_tension"] - arc_nodes[4]["exit_tension"]) >= 50.0
        and r_htpm["five_episode_tension_arc"]["monotonic_cliff_escalation"] is True
        and r_htpm["five_episode_tension_arc"]["has_breathing_trough"] is True,
    )

    # 6. Detect flat or inverted tension curve (Ep3 exit drops below Ep2, Ep4 drops to 60)
    bad_arc_payload = copy.deepcopy(r_htpm)
    bad_arc_payload["episodes"][2]["tension_curve"]["exit"] = 65.0
    bad_arc_payload["episodes"][3]["tension_curve"]["exit"] = 60.0
    bad_arc_audit = audit_five_episode_arc(bad_arc_payload)
    record(
        "06_detect_flat_or_inverted_tension_curve",
        bad_arc_audit["status"] == "FAIL"
        and any("NON_MONOTONIC_CLIFFHANGER_ESCALATION" in e for e in bad_arc_audit["errors"])
        and any("EP4_CLIFFHANGER_NOT_SERIES_CRISIS_PEAK" in e for e in bad_arc_audit["errors"]),
    )

    # 7. Detect cold-start tension drop between Ep1 exit and Ep2 opening (> 12 pts)
    bad_momentum = copy.deepcopy(r_htpm)
    bad_momentum["episodes"][1]["tension_curve"]["opening"] = 30.0
    audit_mom = audit_five_episode_arc(bad_momentum)
    record(
        "07_detect_cold_start_tension_drop_between_episodes",
        audit_mom["status"] == "FAIL"
        and any("CROSS_EP_MOMENTUM_DROP_EP1_TO_EP2" in e for e in audit_mom["errors"]),
    )

    # 8. Open-loop scorer rewards strong truncated Vietnamese cliffhanger (>= 90 S-tier)
    strong_ep2 = r_htpm["cliffhanger_open_loop_scorecard"]["episodes_1_to_4"][1]
    record(
        "08_open_loop_scorer_rewards_strong_truncated_cliffhanger",
        strong_ep2["open_loop_score"] >= 90.0
        and strong_ep2["tier"] == "S_TIER_INSTANT_BINGE"
        and strong_ep2["rubric_breakdown"]["open_loop_hook_strength_25"] >= 24.0,
        str(strong_ep2),
    )

    # 9. Open-loop scorer penalizes closed-loop spoiler, wrong duration & cheap Boom SFX
    weak_payload = copy.deepcopy(r_htpm)
    weak_payload["episodes"][1]["cliffhanger"]["last_line_cut_vi"] = (
        "Cuối cùng hai người cũng hiểu nhau rồi, hẹn gặp lại ở tập sau nhé!"
    )
    weak_payload["episodes"][1]["cliffhanger"]["duration_sec"] = 5.0
    weak_payload["episodes"][1]["cliffhanger"]["micro_sfx"] = "heavy_vine_boom.mp3"
    weak_score = score_episode_open_loop(
        episode=weak_payload["episodes"][1],
        ep_num=2,
        prev_cliff_type="DOORWAY_REVEAL",
        seen_cliff_types={"DOORWAY_REVEAL"},
        next_episode=weak_payload["episodes"][2],
        brand_profile=BRAND_PROFILES["HTPM"],
        recurring_props=weak_payload["continuity_bible"]["recurring_props"],
        sku_info=weak_payload["sku_validation"],
    )
    weak_audit = audit_five_episode_arc(weak_payload)
    record(
        "09_open_loop_scorer_penalizes_closed_loop_and_weak_ending",
        weak_score["open_loop_score"] < 65.0
        and weak_score["tier"] == "C_TIER_WEAK_OR_CLOSED_LOOP"
        and len(weak_score["suggested_open_loop_upgrades_vi"]) >= 2
        and weak_audit["status"] == "FAIL"
        and any("CLOSED_LOOP_SPOILER_PHRASE_DETECTED" in e for e in weak_audit["errors"])
        and any("CHEAP_BOOM_SFX_ON_CLIFFHANGER" in e for e in weak_audit["errors"]),
        f"score={weak_score['open_loop_score']}",
    )

    # 10. Detect repeated consecutive cliffhanger archetype (Ep1 & Ep2 both DOORWAY_REVEAL)
    dup_cliff = copy.deepcopy(r_htpm)
    dup_cliff["episodes"][1]["cliffhanger"]["type"] = "DOORWAY_REVEAL"
    dup_audit = audit_five_episode_arc(dup_cliff)
    record(
        "10_detect_repeated_consecutive_cliffhanger_archetype",
        dup_audit["status"] == "FAIL"
        and any("EP2_REPEATED_CLIFFHANGER_TYPE" in e for e in dup_audit["errors"]),
    )

    # 11. WS/MLS 25%-35% holds across varied shot counts (6, 7, 8, 10, 12) + detects violation & jump-cut
    ws_counts_ok = True
    for sc in (6, 7, 8, 10, 12):
        sample_sc = _default_five_episode_payload("K4", "261129", sku_override="")
        sample_sc["shots_per_episode"] = sc
        res_sc = build_and_score_five_episode_arc(sample_sc, brand="K4", date_yymmdd="261129")
        if res_sc["audit"]["status"] != "PASS":
            ws_counts_ok = False
    bad_ws = copy.deepcopy(r_htpm)
    for s in bad_ws["episodes"][0]["shots"]:
        if s["shot_size"] == "WS/MLS":
            s["shot_size"] = "MS"
    audit_ws = audit_five_episode_arc(bad_ws)
    record(
        "11_ws_mls_25_to_35_and_jump_cut_detection",
        ws_counts_ok
        and audit_ws["status"] == "FAIL"
        and any("EP1_WS_MLS_OUT_OF_RANGE" in e for e in audit_ws["errors"])
        and any("EP1_JUMP_CUT_SAME_SHOT_SIZE" in e for e in audit_ws["errors"]),
    )

    # 12. 0% Fake Box detector catches affirmative fake packaging while allowing negated lock prompts
    neg_only_hits = scan_affirmative_fake_boxes(
        [("neg_lock", "no unbranded bottle, no blank pharma box, không hộp giả, clean bare tabletop")]
    )
    bad_fake = copy.deepcopy(r_k4_no_sku)
    bad_fake["episodes"][2]["shots"][3]["visual_direction_vi"] = (
        "Đặt một hộp thuốc giả màu trắng trơn bên cạnh tách trà sứ."
    )
    audit_fake = audit_five_episode_arc(bad_fake)
    bad_sku_fmt = build_and_score_five_episode_arc(
        None, brand="HTPM", date_yymmdd="261129", sku_ref_override="random_box.jpg"
    )
    record(
        "12_zero_fake_box_detector_and_invalid_sku_rejection",
        len(neg_only_hits) == 0
        and audit_fake["status"] == "FAIL"
        and any("FAKE_BOX_DETECTED" in e for e in audit_fake["errors"])
        and bad_sku_fmt["sku_validation"]["is_valid"] is False
        and bad_sku_fmt["episodes"][4]["product_integration"]["empty_tabletop_lock"] is True,
    )

    # 13. Audit catches premature SKU injection in Ep 2 / Ep 4 before Finale
    bad_prem = copy.deepcopy(r_htpm)
    bad_prem["episodes"][1]["product_integration"]["allowed"] = True
    bad_prem["episodes"][3]["shots"][-1]["sku_cutout_ref"] = "SP_HTPM_DIEU_KINH_CUTOUT.png"
    audit_prem = audit_five_episode_arc(bad_prem)
    record(
        "13_audit_catches_premature_sku_in_ep1_to_4",
        audit_prem["status"] == "FAIL"
        and any("EP2_PREMATURE_PRODUCT_PLACEMENT" in e for e in audit_prem["errors"])
        and any("EP4_SHOT10_SKU_BEFORE_FINALE" in e for e in audit_prem["errors"]),
    )

    # 14. Audit catches AVPM Bling injection (flag & Vietnamese keyword)
    bad_avpm_bling = copy.deepcopy(r_avpm)
    bad_avpm_bling["episodes"][4]["shots"][9]["bling_effect_enabled"] = True
    bad_avpm_bling["episodes"][2]["safe_zone_9x16_overlays"][0]["text"] = "Tập 03 kim tuyến lấp lánh"
    audit_avpm_bling = audit_five_episode_arc(bad_avpm_bling)
    record(
        "14_audit_catches_avpm_bling_injection",
        audit_avpm_bling["status"] == "FAIL"
        and any("AVPM_BLING_FORBIDDEN_EP5_SHOT10" in e for e in audit_avpm_bling["errors"])
        and any("AVPM_BLING_KEYWORD_OVERLAY_EP3" in e for e in audit_avpm_bling["errors"]),
    )

    # 15. Audit catches forbidden Vietnamese medical/TPBS claims
    bad_claim = copy.deepcopy(r_avpm)
    bad_claim["episodes"][1]["cliffhanger"]["last_line_cut_vi"] = (
        "Khoan đã, bác sĩ cam kết 100% trị dứt điểm sao lại..."
    )
    audit_claim = audit_five_episode_arc(bad_claim)
    record(
        "15_audit_catches_forbidden_vn_medical_claims",
        audit_claim["status"] == "FAIL"
        and any("FORBIDDEN_AD_CLAIM (AVPM)" in e for e in audit_claim["errors"]),
    )

    # 16. Safe Zone 9:16 validates all 5 black zones + Ep1..4 next-ep pull banner
    all_overlays_safe = all(
        validate_safe_zone_box(o)["strict_universal_ok"]
        for ep in r_htpm["episodes"]
        for o in ep["safe_zone_9x16_overlays"]
    )
    has_4_pull_banners = all(
        any(o.get("role") == "CLIFFHANGER_NEXT_EP_PULL_BANNER" for o in ep["safe_zone_9x16_overlays"])
        for ep in r_htpm["episodes"][:4]
    )
    top_bad = not validate_safe_zone_box({"id": "t", "x": 80, "y": 180, "width": 400, "height": 90})["valid"]
    bot_bad = not validate_safe_zone_box({"id": "b", "x": 80, "y": 1480, "width": 400, "height": 90})["valid"]
    left_bad = not validate_safe_zone_box({"id": "l", "x": 20, "y": 400, "width": 300, "height": 90})["valid"]
    ur_bad = not validate_safe_zone_box({"id": "ur", "x": 700, "y": 400, "width": 350, "height": 90})["valid"]
    lr_bad = not validate_safe_zone_box({"id": "lr", "x": 550, "y": 1150, "width": 380, "height": 150})["valid"]
    record(
        "16_safe_zone_9x16_5_black_zones_and_pull_banners",
        all_overlays_safe and has_4_pull_banners and top_bad and bot_bad and left_bad and ur_bad and lr_bad,
    )

    # 17. Deliverable naming conventions (<YYMMDD> <Brand> <Vietnamese> final.mp4 & Ngang\)
    fn_v_ok = validate_deliverable_filename(
        r_htpm["episodes"][0]["deliverables"]["vertical_9x16"], "HTPM", "261129"
    )["valid"]
    fn_h_ok = validate_deliverable_filename(
        r_htpm["episodes"][0]["deliverables"]["horizontal_16x9"], "HTPM", "261129"
    )["valid"]
    fn_bad_upper = not validate_deliverable_filename("HTPM_TAP_01_FINAL.mp4", "HTPM", "261129")["valid"]
    bad_ngang = copy.deepcopy(r_htpm)
    bad_ngang["episodes"][0]["deliverables"]["horizontal_16x9"] = (
        "261129 HTPM Tập 01 Ánh đèn khuya phòng khách final.mp4"
    )
    audit_ngang = audit_five_episode_arc(bad_ngang)
    record(
        "17_deliverable_filename_vietnamese_and_ngang_16x9",
        fn_v_ok
        and fn_h_ok
        and fn_bad_upper
        and audit_ngang["status"] == "FAIL"
        and any("HORIZONTAL_MUST_START_WITH_NGANG_DIR" in e for e in audit_ngang["errors"]),
    )

    # 18. Flow reference mode, dual aspect (9:16 + 16:9) & Audio -14.0 LUFS / Micro-SFX rules
    bad_tech = copy.deepcopy(r_htpm)
    bad_tech["episodes"][0]["shots"][0]["flow_generation"]["video_mode"] = "frame_start_end"
    bad_tech["episodes"][1]["audio_spec"]["voice_lufs_target"] = -9.0
    bad_tech["episodes"][2]["audio_spec"]["allow_cheap_boom_sfx"] = True
    audit_tech = audit_five_episode_arc(bad_tech)
    record(
        "18_flow_reference_dual_aspect_and_audio_rules",
        audit_tech["status"] == "FAIL"
        and any("FLOW_MODE_NOT_REFERENCE" in e for e in audit_tech["errors"])
        and any("AUDIO_VOICE_LUFS_NOT_-14" in e for e in audit_tech["errors"])
        and any("AUDIO_CHEAP_BOOM_SFX_FORBIDDEN" in e for e in audit_tech["errors"]),
    )

    # 19. Interoperability with V17 miniseries_arc_and_payoff_planner.py output schema
    v17_like = copy.deepcopy(r_htpm)
    v17_like["schema_version"] = "V17_SHORT_DRAMA_SERIES_1.0"
    for ep in v17_like["episodes"]:
        ep.pop("tension_curve", None)
        # Strip V32 pull banner to simulate pure V17 output
        ep["safe_zone_9x16_overlays"] = [
            o for o in ep["safe_zone_9x16_overlays"] if o.get("role") != "CLIFFHANGER_NEXT_EP_PULL_BANNER"
        ]
    r_from_v17 = build_and_score_five_episode_arc(v17_like, brand="HTPM", date_yymmdd="261129")
    record(
        "19_interop_with_v17_miniseries_planner_output",
        r_from_v17["audit"]["status"] == "PASS"
        and r_from_v17["cliffhanger_open_loop_scorecard"]["average_open_loop_score"] >= 88.0
        and all(
            any(o.get("role") == "CLIFFHANGER_NEXT_EP_PULL_BANNER" for o in ep["safe_zone_9x16_overlays"])
            for ep in r_from_v17["episodes"][:4]
        ),
        str(r_from_v17["audit"]),
    )

    # 20. Full CLI UTF-8 end-to-end round-trip (--series-json, --brand, --out-arc-json, --out-markdown)
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_path = Path(tmpdir)
        in_series = tmp_path / "series_5ep.json"
        out_arc = tmp_path / "arc_scored.json"
        out_md = tmp_path / "ARC_SCORECARD.md"

        sample_in = _default_five_episode_payload("AVPM", "261129", sku_override="SP_AVPM_AN_TAM_CUTOUT.png")
        sample_in["series_title"] = "Chiếc Chìa Khóa Phòng Khách"
        in_series.write_text(json.dumps(sample_in, ensure_ascii=False, indent=2), encoding="utf-8")

        rc = main(
            [
                "--series-json",
                str(in_series),
                "--brand",
                "AVPM",
                "--out-arc-json",
                str(out_arc),
                "--out-markdown",
                str(out_md),
            ]
        )
        loaded = json.loads(out_arc.read_text(encoding="utf-8"))
        md_text = out_md.read_text(encoding="utf-8")
        record(
            "20_cli_end_to_end_utf8_roundtrip",
            rc == 0
            and loaded["series_title"] == "Chiếc Chìa Khóa Phòng Khách"
            and loaded["brand"] == "AVPM"
            and loaded["audit"]["status"] == "PASS"
            and loaded["audit"]["metrics"]["fake_box_hits_count"] == 0
            and loaded["cliffhanger_open_loop_scorecard"]["composite_binge_retention_index"] >= 90.0
            and "Chiếc Chìa Khóa Phòng Khách" in md_text
            and "Cliffhanger Open Loop" in md_text,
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
            "V32 — Thiết kế Đường Cong Căng Thẳng Xuyên Suốt Chuỗi 5 Tập Phim Ngắn & "
            "Chấm Điểm Câu Bỏ Lửng Cuối Tập (Cliffhanger Open Loop 0–100) kèm kiểm định "
            "25%–35% cảnh Toàn, 0% hộp giả, SP_*_CUTOUT.png, 0% Bling AVPM & Safe Zone 9:16."
        )
    )
    parser.add_argument(
        "--series-json",
        type=str,
        default=None,
        help="Đường dẫn tệp JSON chuỗi 5 tập phim ngắn (tương thích đầu ra V17 hoặc brief 5 tập).",
    )
    parser.add_argument(
        "--brand",
        type=str,
        choices=list(ALLOWED_BRANDS),
        default="HTPM",
        help="Thương hiệu áp dụng quy chuẩn (HTPM, AVPM, K4).",
    )
    parser.add_argument(
        "--out-arc-json",
        type=str,
        default=None,
        help="Đường dẫn xuất hồ sơ Đường Cong Căng Thẳng 5 Tập & Điểm Open Loop dạng JSON UTF-8.",
    )
    parser.add_argument(
        "--out-markdown",
        type=str,
        default=None,
        help="Đường dẫn xuất báo cáo bảng điểm & biểu đồ căng thẳng dạng Markdown (tùy chọn).",
    )
    parser.add_argument(
        "--date-yymmdd",
        type=str,
        default=None,
        help="Ngày xuất bản dạng YYMMDD (ví dụ 261129) để sinh/kiểm chuẩn tên final.mp4.",
    )
    parser.add_argument(
        "--sku-ref",
        type=str,
        default=None,
        help="Ghi đè kiểm tra SKU_REF (bắt buộc SP_*_CUTOUT.png; rỗng sẽ khóa bàn trống 100%%, 0%% hộp giả).",
    )
    parser.add_argument(
        "--fps",
        type=int,
        choices=list(ALLOWED_FPS),
        default=DEFAULT_FPS,
        help="Tốc độ khung hình chuẩn (24 hoặc 30 fps; mặc định 24).",
    )
    parser.add_argument(
        "--min-open-loop-score",
        type=float,
        default=DEFAULT_MIN_OPEN_LOOP_SCORE,
        help="Ngưỡng điểm tối thiểu cho mỗi Câu Bỏ Lửng cuối tập 1..4 (mặc định 75.0).",
    )
    parser.add_argument(
        "--self-test",
        action="store_true",
        help="Chạy bộ kiểm thử tự động 20 ca thực tế chuẩn V32 và in SELF_TEST_OK.",
    )
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    if args.self_test:
        return _run_self_test()

    series_payload: Optional[Any] = None
    if args.series_json:
        in_path = Path(args.series_json)
        if not in_path.is_file():
            print(f"ERROR: Không tìm thấy tệp --series-json: {in_path}", file=sys.stderr)
            return 2
        try:
            series_payload = json.loads(in_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            print(f"ERROR: Tệp JSON không hợp lệ ({in_path}): {exc}", file=sys.stderr)
            return 2

    try:
        report = build_and_score_five_episode_arc(
            series_payload=series_payload,
            brand=args.brand,
            date_yymmdd=args.date_yymmdd,
            sku_ref_override=args.sku_ref,
            fps=args.fps,
            min_open_loop_score=args.min_open_loop_score,
        )
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    json_payload = json.dumps(report, ensure_ascii=False, indent=2)
    if args.out_arc_json:
        out_path = Path(args.out_arc_json)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json_payload, encoding="utf-8")
    else:
        print(json_payload)

    if args.out_markdown:
        md_path = Path(args.out_markdown)
        md_path.parent.mkdir(parents=True, exist_ok=True)
        md_path.write_text(render_arc_markdown(report), encoding="utf-8")

    return 0 if report["audit"]["status"] == "PASS" else 2


if __name__ == "__main__":
    raise SystemExit(main())
