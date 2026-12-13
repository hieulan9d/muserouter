#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Previously-On Recap 4.5s Rapid-Cut Opener Builder (V24 Apex Grandmaster).

Builds and independently audits a 4.5-second rapid-cut "Tóm Tắt Tập Trước"
opener for Episodes 2..N of Vietnamese short-drama mini-series (HTPM, AVPM, K4):
- Exact 4.50s 6-beat rapid-cut montage (108f @ 24fps / 135f @ 30fps) with Wave
  Pacing, zero consecutive same shot size, and 33.3% WS/MLS (within 25%-35%).
- Cross-episode character, wardrobe, lighting, and Chekhov's prop visual locks
  bridging Ep (k-1) closing_bridge_state directly into Ep k opening.
- Strict empty-tabletop lock across all recap beats and full missing-SKU_REF
  enforcement (only valid SP_*_CUTOUT.png unlocks subtle finale coda).
- Hard 0% Bling lock for AVPM, 5-zone 9:16 Safe Zone compliance (X=54..884,
  Y=250..1545), Bidirectional Blur-Focus overlays, Tactile Micro-SFX (-9..-14 dB
  below -14.0 LUFS voice, -110ms whoosh lead), Google Flow reference dual-aspect
  (9:16 + Ngang\\ 16:9), and standard YYMMDD Vietnamese deliverable filenames.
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
MIN_RECAP_CURRENT_EP = 2
MAX_SERIES_EPISODES = 10
RECAP_TOTAL_DURATION_SEC = 4.50
DEFAULT_FPS = 24
ALLOWED_FPS: tuple[int, ...] = (24, 30)
WS_MLS_MIN_RATIO = 0.25
WS_MLS_MAX_RATIO = 0.35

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
)

SHOT_SIZE_TO_VN: dict[str, str] = {
    "WS/MLS": "Toàn (T)",
    "MS": "Trung (Tr)",
    "CU": "Cận (C)",
}

# 6 rapid-cut montage beats totaling exactly 4.50s:
# - Shot sizes: WS/MLS, MS, CU, WS/MLS, CU, MS -> 2/6 = 33.33% WS/MLS, 0 jump-cuts
# - Durations:  0.75, 0.60, 0.70, 0.60, 0.80, 1.05 -> sum = 4.50s, Wave Pacing
RECAP_BEAT_TEMPLATE: tuple[dict[str, Any], ...] = (
    {
        "beat_index": 1,
        "role": "STING_WORLD_ESTABLISH",
        "shot_size": "WS/MLS",
        "duration_sec": 0.75,
        "camera_move": "whip_micro_push_establish",
        "micro_sfx": "sfx_whoosh_airy_soft.mp3",
        "sfx_offset_ms": -110,
        "pitch_shift_semitones": 0,
        "transition_out": "hard_cut_on_beat",
    },
    {
        "beat_index": 2,
        "role": "ESCALATION_CONFLICT_FLASH",
        "shot_size": "MS",
        "duration_sec": 0.60,
        "camera_move": "handheld_tight_reaction_cut",
        "micro_sfx": "sfx_card_riffle_light.mp3",
        "sfx_offset_ms": 0,
        "pitch_shift_semitones": 1,
        "transition_out": "hard_cut_on_beat",
    },
    {
        "beat_index": 3,
        "role": "PROP_LOCK_CLOSEUP",
        "shot_size": "CU",
        "duration_sec": 0.70,
        "camera_move": "locked_macro_prop_insert",
        "micro_sfx": "sfx_paper_rustle_sharp.mp3",
        "sfx_offset_ms": 0,
        "pitch_shift_semitones": 2,
        "transition_out": "hard_cut_on_beat",
    },
    {
        "beat_index": 4,
        "role": "CONFRONTATION_WIDE_LOCK",
        "shot_size": "WS/MLS",
        "duration_sec": 0.60,
        "camera_move": "axis_180_locked_two_shot",
        "micro_sfx": "sfx_clock_tick_soft.mp3",
        "sfx_offset_ms": 0,
        "pitch_shift_semitones": 3,
        "transition_out": "hard_cut_on_beat",
    },
    {
        "beat_index": 5,
        "role": "CLIFFHANGER_FLASHBACK_PEAK",
        "shot_size": "CU",
        "duration_sec": 0.80,
        "camera_move": "micro_push_eyes_cliff_freeze",
        "micro_sfx": "INHERIT_PREV_CLIFFHANGER_SFX",
        "sfx_offset_ms": 0,
        "pitch_shift_semitones": 0,
        "transition_out": "j_cut_audio_prelap",
    },
    {
        "beat_index": 6,
        "role": "BRIDGE_HANDOFF_LOCK",
        "shot_size": "MS",
        "duration_sec": 1.05,
        "camera_move": "continuity_match_cut_to_current_ep",
        "micro_sfx": "sfx_ping_glass_soft.mp3",
        "sfx_offset_ms": 0,
        "pitch_shift_semitones": 0,
        "transition_out": "seamless_match_cut_into_ep_scene_1",
    },
)

BRAND_PROFILES: dict[str, dict[str, Any]] = {
    "HTPM": {
        "brand_code": "HTPM",
        "brand_full": "Hằng Thu Pharma",
        "bling_allowed_in_recap": False,
        "voice_lufs_target": -14.0,
        "micro_sfx_db_below_voice": -10.5,
        "bgm_non_speech_rms_threshold_dbfs": -38.0,
        "recap_badge_bg_hex": "#1B2430",
        "recap_badge_accent_hex": "#D4A359",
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
        "bling_allowed_in_recap": False,
        "voice_lufs_target": -14.0,
        "micro_sfx_db_below_voice": -11.0,
        "bgm_non_speech_rms_threshold_dbfs": -38.0,
        "recap_badge_bg_hex": "#183028",
        "recap_badge_accent_hex": "#E6ECE8",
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
        "bling_allowed_in_recap": False,
        "voice_lufs_target": -14.0,
        "micro_sfx_db_below_voice": -10.5,
        "bgm_non_speech_rms_threshold_dbfs": -38.0,
        "recap_badge_bg_hex": "#14161A",
        "recap_badge_accent_hex": "#E0B44A",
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
    """Scan recap VO, titles, and captions against brand legal/ad rules."""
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


def _default_prev_episodes_payload(
    brand: str, current_ep: int, date_yymmdd: str
) -> dict[str, Any]:
    """Build a realistic multi-episode payload when --prev-episodes-json is omitted."""
    total_eps = max(5, current_ep)
    sku_default = "SP_HTPM_DIEU_KINH_CUTOUT.png" if brand == "HTPM" else ""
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
            "payoff_episode": total_eps,
        },
        {
            "prop_id": "prop_tach_tra_su",
            "name": "Tách trà sứ trắng men lì",
            "visual_lock": "Tách sứ trắng trơn không hoa văn đặt trên đế lót gỗ sồi",
            "introduced_episode": 1,
            "payoff_episode": total_eps,
        },
    ]
    wardrobe_map = {c["id"]: c["wardrobe_lock"] for c in characters}
    episode_templates = [
        (
            "Ánh đèn khuya phòng khách",
            "Hai vợ chồng lệch nhịp sinh hoạt, Minh Anh chờ cơm bên cuốn sổ cũ trên mặt bàn trống.",
            "DOORWAY_REVEAL",
            "sfx_door_latch_soft.mp3",
            "Sao người đứng ngoài cửa lại là...",
            "Phòng khách căn hộ buổi tối",
            "NIGHT_INTERIOR",
            3400,
        ),
        (
            "Trang giấy gấp mép",
            "Minh Anh mở ngăn tủ phát hiện dòng ghi chú ngày tháng lạ khiến nghi vấn dâng cao.",
            "MESSAGE_OR_DOCUMENT_SHOCK",
            "sfx_paper_rustle_sharp.mp3",
            "Khoan đã, ngày ghi trên đây không khớp với...",
            "Phòng khách căn hộ buổi tối",
            "NIGHT_INTERIOR",
            3400,
        ),
        (
            "Cuộc hẹn giấu tên",
            "Cuộc gọi bất ngờ lúc tối muộn đẩy căng thẳng hai người lên sát ngưỡng đối chất.",
            "EAVESDROP_REVERSAL",
            "sfx_breath_catch_roomtone.mp3",
            "Hóa ra suốt thời gian qua, chuyện đó vốn dĩ...",
            "Phòng khách căn hộ buổi tối",
            "NIGHT_INTERIOR",
            3400,
        ),
        (
            "Khoảng lặng sau cánh cửa",
            "Hai ánh mắt đối diện trực tiếp qua mặt bàn trống ngay trước lời thú nhận.",
            "FREEZE_ACTION_CONFRONTATION",
            "sfx_heartbeat_low_pulse.mp3",
            "Vậy tối hôm đó, anh đã giấu em điều gì?",
            "Phòng khách căn hộ buổi tối",
            "NIGHT_INTERIOR",
            3400,
        ),
        (
            "Hơi ấm căn bếp nhỏ",
            "Sự thật chăm lo thầm lặng được sáng tỏ, hai vợ chồng hòa giải bình yên.",
            "FINALE_PAYOFF_NO_CLIFFHANGER",
            "sfx_ping_glass_soft.mp3",
            "",
            "Phòng khách căn hộ buổi tối",
            "NIGHT_INTERIOR",
            3400,
        ),
    ]

    episodes: list[dict[str, Any]] = []
    for ep_num in range(1, total_eps + 1):
        tpl = episode_templates[min(ep_num - 1, len(episode_templates) - 1)]
        title, conflict, ctype, csfx, last_line, loc, tod, kelvin = tpl
        if ep_num > len(episode_templates):
            title = f"Nút thắt số {ep_num}"
        bridge_state = {
            "location": loc,
            "time_of_day": tod,
            "lighting_kelvin": kelvin,
            "wardrobe_map": copy.deepcopy(wardrobe_map),
            "active_prop_ids": [p["prop_id"] for p in recurring_props],
            "tabletop_state": "EMPTY_BARE_TABLE",
        }
        is_finale = ep_num == total_eps
        episodes.append(
            {
                "episode_number": ep_num,
                "title": title,
                "core_conflict": conflict,
                "opening_bridge_state": copy.deepcopy(bridge_state),
                "closing_bridge_state": copy.deepcopy(bridge_state),
                "cliffhanger": {
                    "enabled": not is_finale,
                    "duration_sec": 0.0 if is_finale else 2.5,
                    "type": "FINALE_PAYOFF_NO_CLIFFHANGER" if is_finale else ctype,
                    "last_line_cut_vi": last_line,
                    "micro_sfx": csfx,
                    "bridge_state": copy.deepcopy(bridge_state),
                },
            }
        )

    return {
        "schema_version": "V17_SHORT_DRAMA_SERIES_1.0",
        "series_title": "Nhịp Nhà Sau Giờ Tan Ca",
        "brand": brand,
        "date_yymmdd": date_yymmdd,
        "episodes_count": total_eps,
        "sku_ref": sku_default,
        "continuity_bible": {
            "characters": characters,
            "recurring_props": recurring_props,
        },
        "episodes": episodes,
    }


def _normalize_prev_payload(
    raw_payload: Any, brand: str, current_ep: int, date_yymmdd: str
) -> dict[str, Any]:
    """Normalize either a V17 series JSON, custom dict, or list of episode dicts."""
    if raw_payload is None:
        return _default_prev_episodes_payload(brand, current_ep, date_yymmdd)

    if isinstance(raw_payload, list):
        payload: dict[str, Any] = {
            "series_title": "Phim Ngắn Liên Hoàn",
            "brand": brand,
            "date_yymmdd": date_yymmdd,
            "episodes": copy.deepcopy(raw_payload),
        }
    elif isinstance(raw_payload, dict):
        payload = copy.deepcopy(raw_payload)
    else:
        raise ValueError("prev_episodes_json phải là JSON object hoặc mảng các tập trước.")

    raw_eps = payload.get("episodes")
    if not isinstance(raw_eps, list) or not raw_eps:
        raise ValueError("prev_episodes_json thiếu danh sách 'episodes' hợp lệ.")

    # Normalize each episode entry
    normalized_eps: list[dict[str, Any]] = []
    for idx, ep in enumerate(raw_eps):
        ep_num = int(ep.get("episode_number", idx + 1))
        ep_copy = copy.deepcopy(ep)
        ep_copy["episode_number"] = ep_num
        ep_copy.setdefault("title", f"Tập {ep_num:02d}")
        ep_copy.setdefault("core_conflict", f"Mâu thuẫn chính tập {ep_num}.")
        normalized_eps.append(ep_copy)
    normalized_eps.sort(key=lambda item: int(item["episode_number"]))
    payload["episodes"] = normalized_eps

    # Normalize continuity_bible
    cb = payload.get("continuity_bible") or {}
    raw_chars = cb.get("characters") or payload.get("characters") or []
    raw_props = cb.get("recurring_props") or payload.get("recurring_props") or []

    if not raw_chars:
        # Synthesize from wardrobe_map if present in closing_bridge_state
        first_wmap = (
            normalized_eps[0].get("closing_bridge_state", {}).get("wardrobe_map")
            or normalized_eps[0].get("opening_bridge_state", {}).get("wardrobe_map")
            or {}
        )
        if first_wmap:
            for cid, wlock in first_wmap.items():
                raw_chars.append(
                    {
                        "id": str(cid),
                        "name": str(cid).replace("char_", "").replace("_", " ").title(),
                        "role": "Nhân vật chính",
                        "appearance_lock": "Khóa nguyên diện mạo từ tập trước",
                        "wardrobe_lock": str(wlock),
                        "accessories_lock": "Khóa nguyên phụ kiện từ tập trước",
                    }
                )
        else:
            raw_chars = _default_prev_episodes_payload(brand, current_ep, date_yymmdd)[
                "continuity_bible"
            ]["characters"]

    if not raw_props:
        prop_ids = (
            normalized_eps[-1].get("closing_bridge_state", {}).get("active_prop_ids")
            or []
        )
        if prop_ids:
            for pid in prop_ids:
                raw_props.append(
                    {
                        "prop_id": str(pid),
                        "name": str(pid).replace("prop_", "").replace("_", " ").title(),
                        "visual_lock": f"Khóa nguyên màu sắc và kích thước đạo cụ {pid}",
                        "introduced_episode": 1,
                        "payoff_episode": max(current_ep, len(normalized_eps)),
                    }
                )
        else:
            raw_props = _default_prev_episodes_payload(brand, current_ep, date_yymmdd)[
                "continuity_bible"
            ]["recurring_props"]

    payload["continuity_bible"] = {
        "characters": raw_chars,
        "recurring_props": raw_props,
    }
    return payload


def _extract_sku_raw(payload: dict[str, Any], sku_override: Optional[str]) -> Optional[str]:
    """Resolve SKU_REF from CLI override or series payload."""
    if sku_override is not None:
        return sku_override
    if "sku_ref" in payload:
        return payload.get("sku_ref")
    sku_val = payload.get("sku_validation")
    if isinstance(sku_val, dict):
        return sku_val.get("raw_ref") or sku_val.get("filename")
    return None


def _extract_bridge_state(
    ep: dict[str, Any],
    characters: list[dict[str, Any]],
    props: list[dict[str, Any]],
    prefer_closing: bool = True,
) -> dict[str, Any]:
    """Extract normalized bridge continuity state from an episode dict."""
    key = "closing_bridge_state" if prefer_closing else "opening_bridge_state"
    state = ep.get(key) or ep.get("cliffhanger", {}).get("bridge_state") or {}
    default_wardrobe = {
        str(c["id"]): str(c.get("wardrobe_lock", "Trang phục cố định"))
        for c in characters
    }
    default_props = [str(p["prop_id"]) for p in props]
    return {
        "location": str(state.get("location") or "Phòng khách căn hộ buổi tối"),
        "time_of_day": str(state.get("time_of_day") or "NIGHT_INTERIOR"),
        "lighting_kelvin": int(state.get("lighting_kelvin", 3400)),
        "wardrobe_map": copy.deepcopy(state.get("wardrobe_map") or default_wardrobe),
        "active_prop_ids": list(state.get("active_prop_ids") or default_props),
        "tabletop_state": str(state.get("tabletop_state") or "EMPTY_BARE_TABLE"),
    }


def _build_recap_overlays_9x16(
    current_ep: int,
    prev_ep_num: int,
    total_episodes: int,
    brand_profile: dict[str, Any],
    caption_summary_vi: str,
) -> list[dict[str, Any]]:
    """Build 9:16 Safe-Zone-locked overlays with Bidirectional Blur-Focus physics."""
    badge_text = "TÓM TẮT TẬP TRƯỚC"
    ep_tag_text = f"TẬP {current_ep:02d}/{total_episodes:02d} • NỐI TỪ TẬP {prev_ep_num:02d}"

    overlays = [
        clamp_box_to_universal_safe_zone(
            {
                "id": f"ep{current_ep}_recap_stamp",
                "role": "RECAP_HEADER_STAMP",
                "text": badge_text,
                "x": 64,
                "y": 268,
                "width": 390,
                "height": 62,
                "start_sec": 0.0,
                "end_sec": 4.30,
                "style": {
                    "bg_hex": brand_profile["recap_badge_bg_hex"],
                    "accent_hex": brand_profile["recap_badge_accent_hex"],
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
                "id": f"ep{current_ep}_recap_ep_tag",
                "role": "EPISODE_CONTINUITY_TAG",
                "text": ep_tag_text,
                "x": 64,
                "y": 342,
                "width": 440,
                "height": 50,
                "start_sec": 0.15,
                "end_sec": 4.30,
                "style": {
                    "bg_hex": "#11151B",
                    "accent_hex": brand_profile["recap_badge_accent_hex"],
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
                "id": f"ep{current_ep}_recap_progress",
                "role": "RECAP_TIMELINE_HAIRLINE",
                "text": "Thanh tiến độ 4.5s Tóm Tắt Tập Trước",
                "x": 64,
                "y": 404,
                "width": 780,
                "height": 8,
                "start_sec": 0.0,
                "end_sec": RECAP_TOTAL_DURATION_SEC,
                "style": {
                    "accent_hex": brand_profile["recap_badge_accent_hex"],
                    "bling_enabled": False,
                },
                "motion_physics": {
                    "enter": "linear_progress_fill(0%->100%,dur:4.50s)",
                    "exit": "fade_out(dur:0.15s)",
                },
            }
        ),
        clamp_box_to_universal_safe_zone(
            {
                "id": f"ep{current_ep}_recap_caption",
                "role": "RECAP_VO_SUBTITLE",
                "text": caption_summary_vi,
                "x": 84,
                "y": 1355,
                "width": 760,
                "height": 136,
                "start_sec": 0.10,
                "end_sec": 4.35,
                "style": {
                    "max_words_per_line": 7,
                    "bling_enabled": False,
                },
                "motion_physics": {
                    "enter": "bidirectional_blur_focus_in(blur:14px->0px,scale:0.95->1.0,dur:0.22s)",
                    "exit": "bidirectional_blur_focus_out(blur:0px->12px,opacity:1->0,dur:0.18s)",
                },
            }
        ),
    ]
    return overlays


def build_previously_on_opener(
    prev_episodes_payload: Optional[Any],
    current_ep: int = 2,
    brand: str = "HTPM",
    fps: int = DEFAULT_FPS,
    date_yymmdd: Optional[str] = None,
    sku_ref_override: Optional[str] = None,
) -> dict[str, Any]:
    """Construct a complete, audited 4.5s 'Tóm Tắt Tập Trước' opener for Ep 2..N."""
    if not isinstance(current_ep, int) or current_ep < MIN_RECAP_CURRENT_EP or current_ep > MAX_SERIES_EPISODES:
        raise ValueError(
            f"current_ep phải từ {MIN_RECAP_CURRENT_EP} đến {MAX_SERIES_EPISODES} "
            f"(Tập 1 không có đoạn 'Tóm Tắt Tập Trước'; nhận được: {current_ep})."
        )
    brand_code = brand.strip().upper()
    if brand_code not in ALLOWED_BRANDS:
        raise ValueError(
            f"Thương hiệu không hợp lệ: {brand!r}. Chỉ hỗ trợ: {ALLOWED_BRANDS}."
        )
    if fps not in ALLOWED_FPS:
        raise ValueError(f"FPS không hợp lệ: {fps}. Chỉ hỗ trợ: {ALLOWED_FPS}.")

    yymmdd_fallback = dt.datetime.now().strftime("%y%m%d")
    payload = _normalize_prev_payload(
        prev_episodes_payload,
        brand=brand_code,
        current_ep=current_ep,
        date_yymmdd=date_yymmdd or yymmdd_fallback,
    )

    yymmdd = str(date_yymmdd or payload.get("date_yymmdd") or yymmdd_fallback).strip()
    brand_profile = BRAND_PROFILES[brand_code]

    all_eps: list[dict[str, Any]] = payload["episodes"]
    ep_by_num: dict[int, dict[str, Any]] = {int(e["episode_number"]): e for e in all_eps}

    prev_ep_nums = sorted(n for n in ep_by_num if n < current_ep)
    if not prev_ep_nums or (current_ep - 1) not in ep_by_num:
        raise ValueError(
            f"Thiếu dữ liệu Tập {current_ep - 1} trong prev_episodes_json để dựng Tóm Tắt cho Tập {current_ep}."
        )

    prev_ep = ep_by_num[current_ep - 1]
    origin_ep = ep_by_num[prev_ep_nums[0]]
    mid_prev_ep = ep_by_num[prev_ep_nums[-2]] if len(prev_ep_nums) >= 2 else prev_ep
    current_ep_obj = ep_by_num.get(current_ep)

    total_episodes = max(
        int(payload.get("episodes_count", 0)),
        max(ep_by_num.keys()),
        current_ep,
    )
    is_current_ep_finale = current_ep == total_episodes and total_episodes >= 3

    characters: list[dict[str, Any]] = copy.deepcopy(
        payload["continuity_bible"]["characters"]
    )
    recurring_props: list[dict[str, Any]] = copy.deepcopy(
        payload["continuity_bible"]["recurring_props"]
    )
    props_by_id = {str(p["prop_id"]): p for p in recurring_props}

    prev_closing_bridge = _extract_bridge_state(
        prev_ep, characters, recurring_props, prefer_closing=True
    )
    # Recap itself NEVER displays unverified/premature SKU on tabletop
    recap_bridge_handoff = copy.deepcopy(prev_closing_bridge)
    recap_bridge_handoff["tabletop_state"] = "EMPTY_BARE_TABLE"

    expected_current_opening: Optional[dict[str, Any]] = None
    if current_ep_obj and current_ep_obj.get("opening_bridge_state"):
        expected_current_opening = _extract_bridge_state(
            current_ep_obj, characters, recurring_props, prefer_closing=False
        )

    # Validate SKU_REF strictly (SP_*_CUTOUT.png)
    raw_sku = _extract_sku_raw(payload, sku_ref_override)
    sku_info = validate_sku_ref(raw_sku)
    finale_sku_eligible = bool(is_current_ep_finale and sku_info["is_valid"])

    if not sku_info["is_valid"]:
        handoff_tabletop_policy = {
            "sku_valid": False,
            "sku_reason": sku_info["reason"],
            "sku_cutout_file": None,
            "recap_empty_tabletop_lock": True,
            "current_episode_empty_tabletop_lock": True,
            "sku_allowed_in_recap": False,
            "sku_allowed_in_current_episode": False,
            "mode": "LOCKED_EMPTY_TABLETOP_MISSING_SKU",
            "reason_vi": (
                f"Thiếu/sai SKU_REF ({sku_info['reason']}) -> khóa cứng mặt bàn trống 100% "
                f"cả trong đoạn Tóm Tắt 4.5s lẫn toàn bộ Tập {current_ep:02d}."
            ),
        }
    else:
        handoff_tabletop_policy = {
            "sku_valid": True,
            "sku_reason": sku_info["reason"],
            "sku_cutout_file": sku_info["filename"],
            "recap_empty_tabletop_lock": True,
            "current_episode_empty_tabletop_lock": not finale_sku_eligible,
            "sku_allowed_in_recap": False,
            "sku_allowed_in_current_episode": finale_sku_eligible,
            "mode": (
                "RECAP_EMPTY_AND_FINALE_SUBTLE_SKU_READY"
                if finale_sku_eligible
                else "RECAP_AND_MID_EPISODE_EMPTY_TABLETOP_LOCKED"
            ),
            "reason_vi": (
                f"Giữ mặt bàn trống 100% suốt 4.5s Tóm Tắt; chỉ mở khóa lồng tinh tế "
                f"{sku_info['filename']} ở cảnh Coda cuối Tập Kết {current_ep:02d}."
                if finale_sku_eligible
                else f"Giữ mặt bàn trống 100% suốt 4.5s Tóm Tắt và toàn Tập {current_ep:02d} (chưa tới Tập Kết)."
            ),
        }

    # Resolve active props from previous closing state
    active_prop_ids = list(prev_closing_bridge["active_prop_ids"])
    locked_props: list[dict[str, Any]] = []
    for pid in active_prop_ids:
        if pid in props_by_id:
            locked_props.append(copy.deepcopy(props_by_id[pid]))
        else:
            locked_props.append(
                {
                    "prop_id": pid,
                    "name": pid,
                    "visual_lock": f"Khóa nguyên trạng đạo cụ {pid} từ Tập {prev_ep['episode_number']}",
                }
            )
    if not locked_props and recurring_props:
        locked_props = [copy.deepcopy(recurring_props[0])]
        active_prop_ids = [locked_props[0]["prop_id"]]

    primary_prop = locked_props[0]
    prev_cliff = prev_ep.get("cliffhanger") or {}
    prev_cliff_type = str(prev_cliff.get("type") or "FREEZE_ACTION_CONFRONTATION")
    prev_cliff_sfx = str(prev_cliff.get("micro_sfx") or "sfx_heartbeat_low_pulse.mp3")
    prev_cliff_line = str(
        prev_cliff.get("last_line_cut_vi")
        or "Khoan đã, sự thật đằng sau chuyện này là..."
    )

    # Assemble locked character profiles synchronized with prev_closing_bridge wardrobe
    locked_characters: list[dict[str, Any]] = []
    for ch in characters:
        cid = str(ch["id"])
        wlock = prev_closing_bridge["wardrobe_map"].get(
            cid, str(ch.get("wardrobe_lock", ""))
        )
        locked_characters.append(
            {
                "id": cid,
                "name": str(ch.get("name", cid)),
                "appearance_lock": str(ch.get("appearance_lock", "")),
                "wardrobe_lock": str(wlock),
                "accessories_lock": str(ch.get("accessories_lock", "")),
            }
        )
    all_char_ids = [c["id"] for c in locked_characters]

    # Build 6 rapid-cut montage beats totaling exactly 4.50s
    beats: list[dict[str, Any]] = []
    t_cursor = 0.0

    beat_source_map: dict[int, tuple[dict[str, Any], str, str]] = {
        1: (
            origin_ep,
            (
                f"Nhá nhanh không gian mở đầu Tập {origin_ep['episode_number']:02d} "
                f"({prev_closing_bridge['location']}, {prev_closing_bridge['lighting_kelvin']}K) "
                f"kèm chữ 'TÓM TẮT TẬP TRƯỚC' mở nét quang học; mặt bàn trống hoàn toàn."
            ),
            f"Ở tập trước: {origin_ep['title'].lower()}...",
        ),
        2: (
            mid_prev_ep,
            (
                f"Cắt gấp phản ứng đối thoại Tập {mid_prev_ep['episode_number']:02d}: "
                f"{mid_prev_ep['core_conflict']} Giữ nguyên trang phục và phụ kiện đã khóa."
            ),
            f"Nút thắt dâng cao ở Tập {mid_prev_ep['episode_number']:02d}...",
        ),
        3: (
            prev_ep,
            (
                f"Cận đặc tả đạo cụ khóa continuity '{primary_prop['name']}' "
                f"({primary_prop['visual_lock']}); cấm vật thể hay chai lọ lạ trên bàn."
            ),
            f"Manh mối xoay quanh {primary_prop['name'].lower()}...",
        ),
        4: (
            prev_ep,
            (
                f"Cảnh Toàn trục 180° tại {prev_closing_bridge['location']} "
                f"({prev_closing_bridge['lighting_kelvin']}K), khóa khoảng cách nhân vật "
                f"ngay trước điểm treo Tập {prev_ep['episode_number']:02d}."
            ),
            "Cả hai đối diện ngay trước giờ sự thật lộ diện...",
        ),
        5: (
            prev_ep,
            (
                f"Nhá đỉnh điểm Cliffhanger ({prev_cliff_type}) cuối Tập "
                f"{prev_ep['episode_number']:02d} với ánh mắt khựng lại đúng câu cắt lửng."
            ),
            prev_cliff_line,
        ),
        6: (
            prev_ep,
            (
                f"Khung nối rắc-co 100% từ closing Tập {prev_ep['episode_number']:02d} "
                f"vào Cảnh 1 Tập {current_ep:02d}: khóa nguyên trang phục, ánh sáng "
                f"{prev_closing_bridge['lighting_kelvin']}K và đạo cụ {active_prop_ids}."
            ),
            f"Và ngay lúc này, Tập {current_ep:02d} bắt đầu.",
        ),
    }

    for tpl in RECAP_BEAT_TEMPLATE:
        b_idx = int(tpl["beat_index"])
        dur = float(tpl["duration_sec"])
        start_sec = round(t_cursor, 4)
        end_sec = round(t_cursor + dur, 4)
        start_frame = round(start_sec * fps)
        end_frame = round(end_sec * fps)
        dur_frames = end_frame - start_frame

        src_ep, visual_dir_vi, vo_line_vi = beat_source_map[b_idx]
        sfx_name = (
            prev_cliff_sfx
            if tpl["micro_sfx"] == "INHERIT_PREV_CLIFFHANGER_SFX"
            else str(tpl["micro_sfx"])
        )
        ssize = str(tpl["shot_size"])

        beats.append(
            {
                "beat_index": b_idx,
                "role": str(tpl["role"]),
                "source_episode": int(src_ep["episode_number"]),
                "source_episode_title": str(src_ep["title"]),
                "shot_size": ssize,
                "shot_size_vn": SHOT_SIZE_TO_VN[ssize],
                "start_sec": round(start_sec, 2),
                "end_sec": round(end_sec, 2),
                "duration_sec": round(dur, 2),
                "start_frame": start_frame,
                "end_frame": end_frame,
                "duration_frames": dur_frames,
                "camera_move": str(tpl["camera_move"]),
                "transition_out": str(tpl["transition_out"]),
                "vo_line_vi": vo_line_vi,
                "visual_direction_vi": visual_dir_vi,
                "character_ids_locked": list(all_char_ids),
                "active_prop_ids": list(active_prop_ids),
                "prop_visual_locks": {
                    p["prop_id"]: p["visual_lock"] for p in locked_props
                },
                "wardrobe_map_locked": copy.deepcopy(prev_closing_bridge["wardrobe_map"]),
                "lighting_kelvin": prev_closing_bridge["lighting_kelvin"],
                "location": prev_closing_bridge["location"],
                "empty_tabletop_lock": True,
                "tabletop_lock": "EMPTY_TABLETOP_LOCKED",
                "sku_cutout_ref": None,
                "bling_effect_enabled": False,
                "prompt_negative_lock": brand_profile["empty_tabletop_negative"],
                "micro_sfx": {
                    "file": sfx_name,
                    "offset_ms": int(tpl["sfx_offset_ms"]),
                    "pitch_shift_semitones": int(tpl["pitch_shift_semitones"]),
                    "db_below_voice": brand_profile["micro_sfx_db_below_voice"],
                },
                "flow_generation": {
                    "video_mode": "reference",
                    "reuse_locked_prev_episode_clip": True,
                    "aspect_targets": ["9:16", "16:9"],
                    "seconds_requested": 3,
                },
            }
        )
        t_cursor = end_sec

    caption_summary_vi = f"Tập trước: {prev_cliff_line}"
    overlays_9x16 = _build_recap_overlays_9x16(
        current_ep=current_ep,
        prev_ep_num=int(prev_ep["episode_number"]),
        total_episodes=total_episodes,
        brand_profile=brand_profile,
        caption_summary_vi=caption_summary_vi,
    )

    current_ep_title = (
        str(current_ep_obj["title"])
        if current_ep_obj and current_ep_obj.get("title")
        else f"Nối tiếp Tập {current_ep - 1:02d}"
    )
    ep_base_file = f"{yymmdd} {brand_code} Tập {current_ep:02d} {current_ep_title} final.mp4"
    opener_base_file = (
        f"{yymmdd} {brand_code} Tập {current_ep:02d} Tóm tắt tập trước final.mp4"
    )

    ws_count = sum(1 for b in beats if b["shot_size"] == "WS/MLS")
    opener: dict[str, Any] = {
        "schema_version": "V24_PREVIOUSLY_ON_RECAP_OPENER_1.0",
        "series_title": str(payload.get("series_title") or "Phim Ngắn Liên Hoàn"),
        "brand": brand_code,
        "brand_profile": brand_profile,
        "date_yymmdd": yymmdd,
        "current_episode": current_ep,
        "total_episodes": total_episodes,
        "is_current_episode_finale": is_current_ep_finale,
        "recapped_episodes": prev_ep_nums,
        "opener_title_vi": "Tóm Tắt Tập Trước",
        "total_duration_sec": RECAP_TOTAL_DURATION_SEC,
        "fps": fps,
        "total_frames": round(RECAP_TOTAL_DURATION_SEC * fps),
        "beat_count": len(beats),
        "ws_mls_count": ws_count,
        "ws_mls_ratio": round(ws_count / len(beats), 4),
        "bling_allowed": False,
        "sku_validation": sku_info,
        "tabletop_policy": handoff_tabletop_policy,
        "continuity_locks": {
            "characters": locked_characters,
            "recurring_props": locked_props,
            "prev_episode_closing_state": prev_closing_bridge,
            "bridge_handoff_state": recap_bridge_handoff,
            "expected_current_episode_opening_state": expected_current_opening,
        },
        "vo_recap_script_vi": " ".join(b["vo_line_vi"] for b in beats),
        "audio_spec": {
            "voice_lufs_target": brand_profile["voice_lufs_target"],
            "micro_sfx_db_below_voice": brand_profile["micro_sfx_db_below_voice"],
            "whoosh_lead_ms": -110,
            "pitch_ramp_step_semitones": 1,
            "bgm_rule": "skip_if_non_speech_rms_gt_-38_dbfs",
            "allow_cheap_boom_sfx": False,
            "j_cut_into_episode_ms": 150,
        },
        "safe_zone_9x16_overlays": overlays_9x16,
        "deliverables": {
            "opener_vertical_9x16": opener_base_file,
            "opener_horizontal_16x9": f"Ngang\\{opener_base_file}",
            "episode_vertical_9x16": ep_base_file,
            "episode_horizontal_16x9": f"Ngang\\{ep_base_file}",
            "flow_video_mode": "reference",
        },
        "beats": beats,
    }
    opener["audit"] = audit_recap_opener(opener)
    return opener


def audit_recap_opener(opener: dict[str, Any]) -> dict[str, Any]:
    """Independently audit a 4.5s 'Tóm Tắt Tập Trước' opener against all V24 rules."""
    errors: list[str] = []
    warnings: list[str] = []

    brand = str(opener.get("brand", "")).upper()
    if brand not in ALLOWED_BRANDS:
        errors.append(f"INVALID_BRAND: {brand!r}")
        return {"status": "FAIL", "errors": errors, "warnings": warnings, "metrics": {}}

    current_ep = int(opener.get("current_episode", 0))
    if current_ep < MIN_RECAP_CURRENT_EP or current_ep > MAX_SERIES_EPISODES:
        errors.append(
            f"INVALID_CURRENT_EPISODE: {current_ep} (must be 2..{MAX_SERIES_EPISODES})"
        )

    recapped_eps = [int(n) for n in opener.get("recapped_episodes", [])]
    if not recapped_eps:
        errors.append("NO_RECAPPED_EPISODES")
    elif any(n >= current_ep or n < 1 for n in recapped_eps):
        errors.append(f"SPOILER_OR_INVALID_RECAPPED_EPISODES: {recapped_eps}")

    fps = int(opener.get("fps", DEFAULT_FPS))
    expected_total_frames = round(RECAP_TOTAL_DURATION_SEC * fps)
    beats = opener.get("beats", [])
    if not beats:
        errors.append("NO_RECAP_BEATS")
        return {"status": "FAIL", "errors": errors, "warnings": warnings, "metrics": {}}

    # 1. Exact 4.50s timing, frame continuity, rapid-cut range, and Wave Pacing
    sum_dur = round(sum(float(b.get("duration_sec", 0.0)) for b in beats), 4)
    if abs(sum_dur - RECAP_TOTAL_DURATION_SEC) > 1e-4:
        errors.append(
            f"OPENER_DURATION_NOT_4_5S: got {sum_dur}s (require {RECAP_TOTAL_DURATION_SEC}s)"
        )
    if abs(float(opener.get("total_duration_sec", 0.0)) - RECAP_TOTAL_DURATION_SEC) > 1e-4:
        errors.append(
            f"DECLARED_TOTAL_DURATION_NOT_4_5S: {opener.get('total_duration_sec')}"
        )

    sum_frames = sum(int(b.get("duration_frames", 0)) for b in beats)
    if sum_frames != expected_total_frames:
        errors.append(
            f"OPENER_FRAME_SUM_MISMATCH: got {sum_frames}f (require {expected_total_frames}f @ {fps}fps)"
        )

    prev_end_sec = 0.0
    prev_end_frame = 0
    for b in beats:
        bi = b.get("beat_index")
        s_sec = float(b.get("start_sec", -1.0))
        e_sec = float(b.get("end_sec", -1.0))
        dur = float(b.get("duration_sec", 0.0))
        sf = int(b.get("start_frame", -1))
        ef = int(b.get("end_frame", -1))
        if abs(s_sec - prev_end_sec) > 1e-3:
            errors.append(f"BEAT{bi}_TIME_GAP_OR_OVERLAP: start={s_sec} != prev_end={prev_end_sec}")
        if sf != prev_end_frame or (ef - sf) != int(b.get("duration_frames", -1)):
            errors.append(f"BEAT{bi}_FRAME_DISCONTINUITY: {sf}..{ef}")
        if dur < 0.45 or dur > 1.25:
            errors.append(f"BEAT{bi}_NOT_RAPID_CUT_CADENCE: {dur}s (require 0.45..1.25s)")
        src_ep = int(b.get("source_episode", 0))
        if src_ep >= current_ep or src_ep < 1:
            errors.append(f"BEAT{bi}_SPOILER_SOURCE_EPISODE: ep={src_ep} for current_ep={current_ep}")
        prev_end_sec = e_sec
        prev_end_frame = ef

    durs = [float(b.get("duration_sec", 0.0)) for b in beats]
    for i in range(len(durs) - 2):
        if durs[i] == durs[i + 1] == durs[i + 2]:
            errors.append(f"MONOTONE_RAPID_CUT_PACING at beat {i + 1}")

    # 2. Shot size ratio (25%-35% WS/MLS) and zero jump-cuts
    ws_count = sum(1 for b in beats if b.get("shot_size") == "WS/MLS")
    ws_ratio = ws_count / len(beats)
    if not (WS_MLS_MIN_RATIO - 1e-9 <= ws_ratio <= WS_MLS_MAX_RATIO + 1e-9):
        errors.append(f"OPENER_WS_MLS_OUT_OF_RANGE: {ws_ratio:.3f} (require 0.25..0.35)")
    for i in range(1, len(beats)):
        if beats[i].get("shot_size") == beats[i - 1].get("shot_size"):
            errors.append(
                f"OPENER_JUMP_CUT_SAME_SHOT_SIZE at beat {i + 1}: {beats[i].get('shot_size')}"
            )

    # 3. Character, wardrobe, prop, and bridge continuity locks
    clocks = opener.get("continuity_locks", {})
    prev_close = clocks.get("prev_episode_closing_state", {})
    handoff = clocks.get("bridge_handoff_state", {})
    expected_open = clocks.get("expected_current_episode_opening_state")
    locked_props = clocks.get("recurring_props", [])
    expected_prop_map = {
        str(p.get("prop_id")): str(p.get("visual_lock", "")) for p in locked_props
    }

    for field in ("location", "time_of_day", "lighting_kelvin", "wardrobe_map", "active_prop_ids"):
        if prev_close.get(field) != handoff.get(field):
            errors.append(f"BRIDGE_HANDOFF_MISMATCH_WITH_PREV_CLOSING: field={field}")
        if expected_open is not None and handoff.get(field) != expected_open.get(field):
            errors.append(f"BRIDGE_HANDOFF_MISMATCH_WITH_CURR_OPENING: field={field}")

    for b in beats:
        bi = b.get("beat_index")
        if b.get("wardrobe_map_locked") != prev_close.get("wardrobe_map"):
            errors.append(f"BEAT{bi}_WARDROBE_CONTINUITY_DRIFT")
        beat_prop_locks = b.get("prop_visual_locks", {})
        for pid, expected_vlock in expected_prop_map.items():
            if beat_prop_locks.get(pid) != expected_vlock:
                errors.append(f"BEAT{bi}_PROP_VISUAL_LOCK_DRIFT: {pid}")

    # 4. Empty tabletop & SKU_REF lock enforcement
    sku_info = validate_sku_ref(opener.get("sku_validation", {}).get("raw_ref"))
    tpolicy = opener.get("tabletop_policy", {})
    if not sku_info["is_valid"]:
        warnings.append(
            f"SKU_REF_MISSING_OR_INVALID ({sku_info['reason']}): tabletop locked empty."
        )
        if not tpolicy.get("current_episode_empty_tabletop_lock") or tpolicy.get(
            "sku_allowed_in_current_episode"
        ):
            errors.append("MISSING_SKU_MUST_LOCK_EMPTY_TABLETOP_IN_CURRENT_EPISODE")
    if tpolicy.get("sku_allowed_in_recap") or not tpolicy.get("recap_empty_tabletop_lock"):
        errors.append("RECAP_MUST_LOCK_EMPTY_TABLETOP")

    for b in beats:
        bi = b.get("beat_index")
        if b.get("sku_cutout_ref") is not None:
            errors.append(f"RECAP_BEAT{bi}_PREMATURE_SKU")
        if (not b.get("empty_tabletop_lock")) or b.get("tabletop_lock") != "EMPTY_TABLETOP_LOCKED":
            errors.append(f"RECAP_BEAT{bi}_TABLETOP_NOT_LOCKED_EMPTY")
        if not str(b.get("prompt_negative_lock", "")).strip():
            errors.append(f"RECAP_BEAT{bi}_MISSING_EMPTY_TABLETOP_NEGATIVE_PROMPT")

        # Flow reference mode & dual aspect
        fcfg = b.get("flow_generation", {})
        if fcfg.get("video_mode") != "reference":
            errors.append(f"RECAP_BEAT{bi}_FLOW_MODE_NOT_REFERENCE")
        if set(fcfg.get("aspect_targets", [])) != {"9:16", "16:9"}:
            errors.append(f"RECAP_BEAT{bi}_MISSING_DUAL_ASPECT_TARGETS")

    # 5. AVPM 0% Bling hard lock & forbidden ad claims scan
    all_texts: list[str] = [
        str(opener.get("series_title", "")),
        str(opener.get("opener_title_vi", "")),
        str(opener.get("vo_recap_script_vi", "")),
    ]
    if brand == "AVPM" and opener.get("bling_allowed"):
        errors.append("AVPM_BLING_ALLOWED_MUST_BE_FALSE")

    for b in beats:
        bi = b.get("beat_index")
        vtxt = str(b.get("visual_direction_vi", ""))
        votxt = str(b.get("vo_line_vi", ""))
        all_texts.extend([vtxt, votxt])
        if brand == "AVPM":
            if b.get("bling_effect_enabled"):
                errors.append(f"AVPM_BLING_FORBIDDEN_BEAT{bi}")
            low_b = f"{vtxt} {votxt}".lower()
            if any(kw in low_b for kw in BLING_EFFECT_KEYWORDS):
                errors.append(f"AVPM_BLING_KEYWORD_DETECTED_BEAT{bi}")

    for box in opener.get("safe_zone_9x16_overlays", []):
        res = validate_safe_zone_box(box)
        if not res["valid"]:
            errors.extend([f"SAFEZONE_9X16: {v}" for v in res["violations"]])
        btxt = str(box.get("text", ""))
        all_texts.append(btxt)
        if brand == "AVPM":
            if box.get("style", {}).get("bling_enabled"):
                errors.append(f"AVPM_BLING_OVERLAY_FORBIDDEN: {box.get('id')}")
            if any(kw in btxt.lower() for kw in BLING_EFFECT_KEYWORDS):
                errors.append(f"AVPM_BLING_KEYWORD_IN_OVERLAY: {box.get('id')}")

    for hit in scan_forbidden_claims(all_texts, brand):
        errors.append(f"FORBIDDEN_AD_CLAIM ({brand}): '{hit['phrase']}'")

    # 6. Audio spec check (-14.0 LUFS, Micro-SFX -9..-14 dB, no cheap boom, -110ms whoosh)
    aspec = opener.get("audio_spec", {})
    if abs(float(aspec.get("voice_lufs_target", 0.0)) - (-14.0)) > 0.1:
        errors.append(f"AUDIO_VOICE_LUFS_NOT_-14: {aspec.get('voice_lufs_target')}")
    sfx_db = float(aspec.get("micro_sfx_db_below_voice", 0.0))
    if not (-14.0 <= sfx_db <= -9.0):
        errors.append(f"AUDIO_MICRO_SFX_GAIN_OUT_OF_RANGE: {sfx_db} dB (require -14..-9 dB)")
    if aspec.get("allow_cheap_boom_sfx") is not False:
        errors.append("AUDIO_CHEAP_BOOM_SFX_FORBIDDEN")
    if int(aspec.get("whoosh_lead_ms", 0)) != -110:
        errors.append(f"AUDIO_WHOOSH_LEAD_MUST_BE_-110MS: {aspec.get('whoosh_lead_ms')}")

    # 7. Deliverable filename validation (9:16 + Ngang\ 16:9)
    yymmdd = str(opener.get("date_yymmdd", ""))
    deliv = opener.get("deliverables", {})
    for key in (
        "opener_vertical_9x16",
        "opener_horizontal_16x9",
        "episode_vertical_9x16",
        "episode_horizontal_16x9",
    ):
        fname = str(deliv.get(key, ""))
        fn_res = validate_deliverable_filename(fname, brand, yymmdd)
        if not fn_res["valid"]:
            errors.extend([f"{key}: {e}" for e in fn_res["errors"]])
    for hkey in ("opener_horizontal_16x9", "episode_horizontal_16x9"):
        if not str(deliv.get(hkey, "")).startswith("Ngang\\"):
            errors.append(f"{hkey}_MUST_START_WITH_NGANG_DIR")

    return {
        "status": "PASS" if not errors else "FAIL",
        "errors": errors,
        "warnings": warnings,
        "metrics": {
            "current_episode": current_ep,
            "recapped_episodes_count": len(recapped_eps),
            "total_duration_sec": sum_dur,
            "total_frames": sum_frames,
            "fps": fps,
            "beat_count": len(beats),
            "ws_mls_ratio": round(ws_ratio, 4),
            "sku_valid": sku_info["is_valid"],
            "recap_empty_tabletop_locked": True,
            "bling_policy": "0_PERCENT_HARD_LOCKED" if brand == "AVPM" else "RECAP_DISABLED",
        },
    }


def render_opener_markdown(opener: dict[str, Any]) -> str:
    """Render a concise Vietnamese edit sheet for the 4.5s recap opener."""
    sku = opener["sku_validation"]
    tpol = opener["tabletop_policy"]
    bridge = opener["continuity_locks"]["bridge_handoff_state"]
    lines = [
        f"# Tóm Tắt Tập Trước (4.5s Opener) — Tập {opener['current_episode']:02d}/{opener['total_episodes']:02d}",
        "",
        f"- **Series**: {opener['series_title']} (`{opener['brand']}` — {opener['brand_profile']['brand_full']})",
        f"- **Tóm tắt từ các tập**: `{opener['recapped_episodes']}`",
        f"- **Thời lượng chính xác**: `{opener['total_duration_sec']}s` (`{opener['total_frames']} frames @ {opener['fps']}fps`, `{opener['beat_count']}` nhịp cắt gấp)",
        f"- **Tỷ lệ cảnh Toàn `WS/MLS`**: `{opener['ws_mls_ratio'] * 100:.1f}%` (chuẩn `25%–35%`)",
        f"- **Khóa rắc-co nối vào Tập {opener['current_episode']:02d}**: `{bridge['location']}` | `{bridge['time_of_day']}` | `{bridge['lighting_kelvin']}K`",
        f"- **Chính sách mặt bàn & `SKU_REF`**: `{sku['filename'] or 'KHÔNG CÓ'}` -> `{tpol['mode']}`",
        f"- **Kiểm định V24**: `{opener['audit']['status']}`",
        "",
        "## 1. Khóa Nhân Vật & Đạo Cụ Xuyên Tập",
    ]
    for ch in opener["continuity_locks"]["characters"]:
        lines.append(
            f"- **{ch['name']}** (`{ch['id']}`): {ch['appearance_lock']} | "
            f"Trang phục: {ch['wardrobe_lock']} | Phụ kiện: {ch['accessories_lock']}"
        )
    for p in opener["continuity_locks"]["recurring_props"]:
        lines.append(
            f"- **Đạo cụ `{p['prop_id']}` ({p['name']})**: {p['visual_lock']}"
        )

    lines.extend(["", "## 2. Bảng Phân Nhịp Cắt Gấp 4.50s (6 Beats)"])
    lines.append("| Beat | Nguồn | Timecode | Frame | Cỡ cảnh | SFX | Nhiệm vụ & Thoại |")
    lines.append("| :--- | :--- | :--- | :--- | :--- | :--- | :--- |")
    for b in opener["beats"]:
        sfx = b["micro_sfx"]
        lines.append(
            f"| #{b['beat_index']} | Tập {b['source_episode']:02d} | "
            f"`{b['start_sec']:.2f}s–{b['end_sec']:.2f}s` | "
            f"`{b['start_frame']}–{b['end_frame']}` ({b['duration_frames']}f) | "
            f"`{b['shot_size']}` | `{sfx['file']}` ({sfx['offset_ms']}ms, +{sfx['pitch_shift_semitones']}st) | "
            f"**{b['role']}**: \"{b['vo_line_vi']}\" |"
        )

    lines.extend(
        [
            "",
            "## 3. Đầu Ra Xuất Bản Chuẩn Studio",
            f"- **Opener 9:16**: `{opener['deliverables']['opener_vertical_9x16']}`",
            f"- **Opener 16:9**: `{opener['deliverables']['opener_horizontal_16x9']}`",
            f"- **Tập {opener['current_episode']:02d} 9:16**: `{opener['deliverables']['episode_vertical_9x16']}`",
            f"- **Tập {opener['current_episode']:02d} 16:9**: `{opener['deliverables']['episode_horizontal_16x9']}`",
        ]
    )
    return "\n".join(lines) + "\n"


def _run_self_test() -> int:
    """Execute 18 realistic verification cases covering all V24 Studio rules."""
    cases: list[tuple[str, bool, str]] = []

    def record(name: str, passed: bool, detail: str = "") -> None:
        cases.append((name, passed, detail))

    # 1. Standard Ep 2 HTPM opener with valid SP_*_CUTOUT.png
    op_ep2 = build_previously_on_opener(
        None, current_ep=2, brand="HTPM", fps=24, date_yymmdd="261129"
    )
    record(
        "01_ep2_htpm_from_ep1_pass",
        op_ep2["audit"]["status"] == "PASS"
        and op_ep2["total_duration_sec"] == 4.5
        and op_ep2["total_frames"] == 108
        and op_ep2["recapped_episodes"] == [1]
        and len(op_ep2["beats"]) == 6,
        str(op_ep2["audit"]),
    )

    # 2. Ep 5 (Finale) opener pulling from Ep 1..4 without spoiler from Ep 5
    op_ep5 = build_previously_on_opener(
        None, current_ep=5, brand="HTPM", fps=24, date_yymmdd="261129"
    )
    beat_sources_ep5 = [b["source_episode"] for b in op_ep5["beats"]]
    record(
        "02_ep5_finale_multi_prev_no_spoiler",
        op_ep5["audit"]["status"] == "PASS"
        and op_ep5["is_current_episode_finale"] is True
        and op_ep5["recapped_episodes"] == [1, 2, 3, 4]
        and all(src < 5 for src in beat_sources_ep5)
        and beat_sources_ep5[0] == 1
        and beat_sources_ep5[1] == 3
        and beat_sources_ep5[-1] == 4
        and op_ep5["tabletop_policy"]["sku_allowed_in_current_episode"] is True
        and op_ep5["tabletop_policy"]["sku_allowed_in_recap"] is False,
        str(beat_sources_ep5),
    )

    # 3. Reject Ep 1 (and out-of-range Ep 0, Ep 11)
    bad_ep_rejected = True
    for bad_ep in (0, 1, 11):
        try:
            build_previously_on_opener(None, current_ep=bad_ep, brand="HTPM")
            bad_ep_rejected = False
        except ValueError:
            pass
    record("03_reject_ep1_and_out_of_range", bad_ep_rejected)

    # 4. Missing SKU_REF locks empty tabletop across recap AND Finale handoff
    op_no_sku = build_previously_on_opener(
        None,
        current_ep=5,
        brand="HTPM",
        date_yymmdd="261129",
        sku_ref_override="",
    )
    record(
        "04_missing_sku_locks_empty_tabletop_even_finale",
        op_no_sku["audit"]["status"] == "PASS"
        and op_no_sku["sku_validation"]["is_valid"] is False
        and op_no_sku["tabletop_policy"]["mode"] == "LOCKED_EMPTY_TABLETOP_MISSING_SKU"
        and op_no_sku["tabletop_policy"]["current_episode_empty_tabletop_lock"] is True
        and op_no_sku["tabletop_policy"]["sku_allowed_in_current_episode"] is False
        and all(
            b["empty_tabletop_lock"] and b["tabletop_lock"] == "EMPTY_TABLETOP_LOCKED"
            for b in op_no_sku["beats"]
        ),
    )

    # 5. Invalid SKU_REF format (non SP_*_CUTOUT.png) locks empty tabletop
    op_bad_sku = build_previously_on_opener(
        None,
        current_ep=5,
        brand="K4",
        date_yymmdd="261129",
        sku_ref_override="random_bottle.jpg",
    )
    record(
        "05_invalid_sku_format_locks_empty_tabletop",
        op_bad_sku["audit"]["status"] == "PASS"
        and op_bad_sku["sku_validation"]["is_valid"] is False
        and op_bad_sku["tabletop_policy"]["current_episode_empty_tabletop_lock"] is True,
    )

    # 6. AVPM 0% Bling hard lock across opener, beats, and overlays
    op_avpm = build_previously_on_opener(
        None,
        current_ep=3,
        brand="AVPM",
        date_yymmdd="261129",
        sku_ref_override="SP_AVPM_AN_TAM_CUTOUT.png",
    )
    avpm_zero_bling = (
        not op_avpm["bling_allowed"]
        and all(not b["bling_effect_enabled"] for b in op_avpm["beats"])
        and all(not o["style"]["bling_enabled"] for o in op_avpm["safe_zone_9x16_overlays"])
    )
    record(
        "06_avpm_zero_bling_hard_lock",
        op_avpm["audit"]["status"] == "PASS" and avpm_zero_bling,
    )

    # 7. Audit catches deliberate AVPM Bling injection (flag & keyword)
    bad_bling = copy.deepcopy(op_avpm)
    bad_bling["beats"][2]["bling_effect_enabled"] = True
    bad_bling["beats"][4]["visual_direction_vi"] += " thêm hạt kim tuyến lấp lánh"
    audit_bling = audit_recap_opener(bad_bling)
    record(
        "07_audit_catches_avpm_bling_injection",
        audit_bling["status"] == "FAIL"
        and any("AVPM_BLING_FORBIDDEN_BEAT3" in e for e in audit_bling["errors"])
        and any("AVPM_BLING_KEYWORD_DETECTED_BEAT5" in e for e in audit_bling["errors"]),
    )

    # 8. Audit catches forbidden Vietnamese medical/TPBS ad claims
    bad_claim = copy.deepcopy(op_avpm)
    bad_claim["beats"][1]["vo_line_vi"] = "Dùng là trị dứt điểm và cam kết khỏi 100%."
    audit_claim = audit_recap_opener(bad_claim)
    record(
        "08_audit_catches_forbidden_medical_claim",
        audit_claim["status"] == "FAIL"
        and any("FORBIDDEN_AD_CLAIM" in e for e in audit_claim["errors"]),
    )

    # 9. Exact 4.50s and frame sum integrity at 24fps (108f) and 30fps (135f) + tamper check
    op_30fps = build_previously_on_opener(
        None, current_ep=2, brand="K4", fps=30, date_yymmdd="261129"
    )
    bad_dur = copy.deepcopy(op_ep2)
    bad_dur["beats"][5]["duration_sec"] = 1.75
    audit_dur = audit_recap_opener(bad_dur)
    record(
        "09_exact_4_5s_and_frame_integrity_24_30fps",
        op_30fps["audit"]["status"] == "PASS"
        and op_30fps["total_frames"] == 135
        and sum(b["duration_frames"] for b in op_30fps["beats"]) == 135
        and audit_dur["status"] == "FAIL"
        and any("OPENER_DURATION_NOT_4_5S" in e for e in audit_dur["errors"]),
    )

    # 10. WS/MLS 25%-35% ratio and zero consecutive same shot size + tamper detection
    bad_ws = copy.deepcopy(op_ep2)
    bad_ws["beats"][0]["shot_size"] = "MS"  # causes WS/MLS=16.7% AND MS->MS jump cut
    audit_ws = audit_recap_opener(bad_ws)
    record(
        "10_ws_mls_25_to_35_and_no_jump_cuts",
        abs(op_ep2["ws_mls_ratio"] - (2 / 6)) < 1e-3
        and audit_ws["status"] == "FAIL"
        and any("OPENER_WS_MLS_OUT_OF_RANGE" in e for e in audit_ws["errors"])
        and any("OPENER_JUMP_CUT_SAME_SHOT_SIZE" in e for e in audit_ws["errors"]),
    )

    # 11. Character wardrobe & Chekhov prop visual lock integrity + drift detection
    bad_prop = copy.deepcopy(op_ep2)
    bad_prop["beats"][2]["prop_visual_locks"]["prop_so_ghi_chu"] = "Sổ bìa đỏ lạ"
    bad_prop["beats"][1]["wardrobe_map_locked"]["char_minh_anh"] = "Váy dạ hội tím"
    audit_prop = audit_recap_opener(bad_prop)
    record(
        "11_character_and_prop_continuity_lock",
        audit_prop["status"] == "FAIL"
        and any("PROP_VISUAL_LOCK_DRIFT" in e for e in audit_prop["errors"])
        and any("WARDROBE_CONTINUITY_DRIFT" in e for e in audit_prop["errors"]),
    )

    # 12. Bridge handoff matches prev closing & current opening + drift detection
    bad_bridge = copy.deepcopy(op_ep2)
    bad_bridge["continuity_locks"]["bridge_handoff_state"]["lighting_kelvin"] = 6500
    audit_bridge = audit_recap_opener(bad_bridge)
    record(
        "12_bridge_handoff_matches_prev_and_curr",
        audit_bridge["status"] == "FAIL"
        and any("BRIDGE_HANDOFF_MISMATCH" in e for e in audit_bridge["errors"]),
    )

    # 13. Audit catches premature SKU injection or unlocked tabletop inside a recap beat
    bad_recap_sku = copy.deepcopy(op_ep5)
    bad_recap_sku["beats"][2]["sku_cutout_ref"] = "SP_HTPM_DIEU_KINH_CUTOUT.png"
    bad_recap_sku["beats"][2]["tabletop_lock"] = "LOCKED_TO_VALIDATED_SKU_REF"
    audit_rsku = audit_recap_opener(bad_recap_sku)
    record(
        "13_audit_catches_premature_sku_in_recap_beat",
        audit_rsku["status"] == "FAIL"
        and any("RECAP_BEAT3_PREMATURE_SKU" in e for e in audit_rsku["errors"])
        and any("RECAP_BEAT3_TABLETOP_NOT_LOCKED_EMPTY" in e for e in audit_rsku["errors"]),
    )

    # 14. 9:16 Safe Zone covers all 5 TikTok/Reels black zones accurately
    all_overlays_ok = all(
        validate_safe_zone_box(o)["valid"] and validate_safe_zone_box(o)["strict_universal_ok"]
        for o in op_ep2["safe_zone_9x16_overlays"]
    )
    top_bad = not validate_safe_zone_box({"id": "t", "x": 100, "y": 200, "width": 400, "height": 80})["valid"]
    bot_bad = not validate_safe_zone_box({"id": "b", "x": 100, "y": 1480, "width": 400, "height": 100})["valid"]
    left_bad = not validate_safe_zone_box({"id": "l", "x": 20, "y": 400, "width": 300, "height": 80})["valid"]
    ur_bad = not validate_safe_zone_box({"id": "ur", "x": 700, "y": 350, "width": 350, "height": 80})["valid"]
    lr_bad = not validate_safe_zone_box({"id": "lr", "x": 550, "y": 1100, "width": 380, "height": 180})["valid"]
    record(
        "14_safe_zone_9x16_all_5_black_zones",
        all_overlays_ok and top_bad and bot_bad and left_bad and ur_bad and lr_bad,
    )

    # 15. Tactile Micro-SFX gain staging, -110ms whoosh lead, pitch ramp & no cheap boom
    sfx_ok = (
        op_ep2["audio_spec"]["voice_lufs_target"] == -14.0
        and -14.0 <= op_ep2["audio_spec"]["micro_sfx_db_below_voice"] <= -9.0
        and op_ep2["audio_spec"]["allow_cheap_boom_sfx"] is False
        and op_ep2["beats"][0]["micro_sfx"]["offset_ms"] == -110
        and [b["micro_sfx"]["pitch_shift_semitones"] for b in op_ep2["beats"][:4]] == [0, 1, 2, 3]
    )
    bad_boom = copy.deepcopy(op_ep2)
    bad_boom["audio_spec"]["allow_cheap_boom_sfx"] = True
    audit_boom = audit_recap_opener(bad_boom)
    record(
        "15_tactile_micro_sfx_and_no_cheap_boom",
        sfx_ok
        and audit_boom["status"] == "FAIL"
        and any("AUDIO_CHEAP_BOOM_SFX_FORBIDDEN" in e for e in audit_boom["errors"]),
    )

    # 16. Deliverable filename conventions (<YYMMDD> <Brand> <Vietnamese> final.mp4 & Ngang\)
    fn_v_ok = validate_deliverable_filename(
        op_ep2["deliverables"]["opener_vertical_9x16"], "HTPM", "261129"
    )["valid"]
    fn_h_ok = validate_deliverable_filename(
        op_ep2["deliverables"]["opener_horizontal_16x9"], "HTPM", "261129"
    )["valid"]
    fn_bad = not validate_deliverable_filename(
        "HTPM_RECAP_EP02_FINAL.mp4", "HTPM", "261129"
    )["valid"]
    record(
        "16_deliverable_filename_vietnamese_and_ngang",
        fn_v_ok
        and fn_h_ok
        and op_ep2["deliverables"]["opener_horizontal_16x9"].startswith("Ngang\\")
        and fn_bad,
    )

    # 17. Google Flow reference mode & dual aspect (9:16 + 16:9) + tamper detection
    flow_ok = all(
        b["flow_generation"]["video_mode"] == "reference"
        and set(b["flow_generation"]["aspect_targets"]) == {"9:16", "16:9"}
        for b in op_ep2["beats"]
    )
    bad_flow = copy.deepcopy(op_ep2)
    bad_flow["beats"][0]["flow_generation"]["video_mode"] = "frame_start_end"
    audit_flow = audit_recap_opener(bad_flow)
    record(
        "17_flow_reference_mode_and_dual_aspect",
        flow_ok
        and audit_flow["status"] == "FAIL"
        and any("FLOW_MODE_NOT_REFERENCE" in e for e in audit_flow["errors"]),
    )

    # 18. Full CLI end-to-end UTF-8 round-trip (JSON input -> JSON + Markdown output)
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_path = Path(tmpdir)
        prev_json = tmp_path / "prev_episodes.json"
        out_json = tmp_path / "opener_ep3.json"
        out_md = tmp_path / "OPENER_EP3.md"

        sample_prev = _default_prev_episodes_payload("AVPM", current_ep=3, date_yymmdd="261129")
        sample_prev["series_title"] = "Chiếc Chìa Khóa Căn Bếp Cũ"
        sample_prev["sku_ref"] = ""  # missing SKU -> must lock empty tabletop
        prev_json.write_text(
            json.dumps(sample_prev, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        rc = main(
            [
                "--prev-episodes-json",
                str(prev_json),
                "--current-ep",
                "3",
                "--brand",
                "AVPM",
                "--out-opener-json",
                str(out_json),
                "--out-markdown",
                str(out_md),
            ]
        )
        loaded = json.loads(out_json.read_text(encoding="utf-8"))
        md_text = out_md.read_text(encoding="utf-8")
        record(
            "18_cli_end_to_end_utf8_roundtrip",
            rc == 0
            and loaded["series_title"] == "Chiếc Chìa Khóa Căn Bếp Cũ"
            and loaded["current_episode"] == 3
            and loaded["total_duration_sec"] == 4.5
            and loaded["tabletop_policy"]["current_episode_empty_tabletop_lock"] is True
            and loaded["audit"]["status"] == "PASS"
            and "Tóm Tắt Tập Trước" in md_text
            and "Chiếc Chìa Khóa Căn Bếp Cũ" in md_text,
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
            "Dựng & kiểm định đoạn mở đầu 'Tóm Tắt Tập Trước' 4.5s nhịp cắt gấp "
            "cho Tập 2..N của phim ngắn dài kỳ (khóa nhân vật/đạo cụ & khóa bàn trống khi thiếu SKU_REF)."
        )
    )
    parser.add_argument(
        "--prev-episodes-json",
        type=str,
        default=None,
        help="Đường dẫn tệp JSON kế hoạch series hoặc danh sách các tập trước (1..k-1).",
    )
    parser.add_argument(
        "--current-ep",
        type=int,
        default=2,
        help="Số tập hiện tại cần dựng đoạn 'Tóm Tắt Tập Trước' (từ 2 đến 10; mặc định 2).",
    )
    parser.add_argument(
        "--brand",
        type=str,
        choices=list(ALLOWED_BRANDS),
        default="HTPM",
        help="Thương hiệu áp dụng quy chuẩn (HTPM, AVPM, K4).",
    )
    parser.add_argument(
        "--fps",
        type=int,
        choices=list(ALLOWED_FPS),
        default=DEFAULT_FPS,
        help="Tốc độ khung hình chuẩn (24 hoặc 30 fps; mặc định 24).",
    )
    parser.add_argument(
        "--date-yymmdd",
        type=str,
        default=None,
        help="Ngày xuất bản dạng YYMMDD (ví dụ 261129) để sinh chuẩn tên final.mp4.",
    )
    parser.add_argument(
        "--sku-ref",
        type=str,
        default=None,
        help="Ghi đè kiểm tra SKU_REF (bắt buộc SP_*_CUTOUT.png; rỗng sẽ khóa bàn trống 100%%).",
    )
    parser.add_argument(
        "--out-opener-json",
        type=str,
        default=None,
        help="Đường dẫn xuất kế hoạch đoạn mở đầu 4.5s dạng JSON UTF-8.",
    )
    parser.add_argument(
        "--out-markdown",
        type=str,
        default=None,
        help="Đường dẫn xuất bảng phân nhịp cắt gấp dạng Markdown (tùy chọn).",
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

    prev_payload: Optional[Any] = None
    if args.prev_episodes_json:
        in_path = Path(args.prev_episodes_json)
        if not in_path.is_file():
            print(f"ERROR: Không tìm thấy tệp prev-episodes-json: {in_path}", file=sys.stderr)
            return 2
        prev_payload = json.loads(in_path.read_text(encoding="utf-8"))

    try:
        opener = build_previously_on_opener(
            prev_episodes_payload=prev_payload,
            current_ep=args.current_ep,
            brand=args.brand,
            fps=args.fps,
            date_yymmdd=args.date_yymmdd,
            sku_ref_override=args.sku_ref,
        )
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    json_payload = json.dumps(opener, ensure_ascii=False, indent=2)
    if args.out_opener_json:
        out_path = Path(args.out_opener_json)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json_payload, encoding="utf-8")
    else:
        print(json_payload)

    if args.out_markdown:
        md_path = Path(args.out_markdown)
        md_path.parent.mkdir(parents=True, exist_ok=True)
        md_path.write_text(render_opener_markdown(opener), encoding="utf-8")

    return 0 if opener["audit"]["status"] == "PASS" else 2


if __name__ == "__main__":
    raise SystemExit(main())
