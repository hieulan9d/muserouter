#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""
director_master_breakdown_and_preshoot_auditor_v50.py — Chuẩn V50 GRANDMASTER DIRECTOR OS (19-Gate Pre-Shoot Auditor)

Kế thừa 100% 12 Cổng V49 (`director_master_breakdown_and_preshoot_auditor_v49.py`) và nâng cấp thêm 7 Cổng Đạo Diễn Nâng Cao V50:
  - G13: Bruce Block Visual Intensity Arc Guard (biểu đồ Contrast <-> Affinity 1..10, chặn đường cong thị giác phẳng)
  - G14: Alexander Mackendrick Exposition-as-Ammunition Guard (chặn 100% thoại kể lể Info-Dump)
  - G15: Michel Chion Audio-Vision Pre-Shoot Guard (bắt buộc thiết kế Native Diegetic Audio / Synchresis / Acousmêtre / Anempathetic, 0% BGM)
  - G16: Park Chan-wook / Edgar Wright Match-Cut & Cross-Location Transition Choreography Guard
  - G17: Judith Weston Moment Before & Anti-Idle Frame-0 Guard
  - G18: DP Lighting Ratio & Genre Motivation Fit Guard
  - G19: 4-Model Deep Director Critique & Cross-Rebuttal Guard (Claude · Codex · ChatGPT · Gemini)

Đồng thời gắn gói biên dịch V50 (`v50_advanced_directing_pack`):
  - Biểu đồ 7 thành phần thị giác Bruce Block cho từng cảnh
  - Gợi ý Spielberg/Kurosawa No-Cut Blocking cho các cụm 8–15s
  - Bộ ba Mamet Uninflected x Kuleshov chống AI diễn gồng ở cảnh phản ứng câm
  - Thiết kế âm-hình Michel Chion, cặp chuyển cảnh Match-Cut / 9-Shot Bridge & Bộ Prompt Phản Biện 4 Model (Claude · Codex · ChatGPT · Gemini)
"""

from __future__ import annotations

import argparse
import copy
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from typing import Any

for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8", errors="replace")

HERE = Path(__file__).resolve().parent
MODULES_ROOT = HERE.parents[1]
for _p in (
    HERE,
    MODULES_ROOT / "cinema-advanced-visual-staging" / "scripts",
    MODULES_ROOT / "cinema-suspense-subtext-audiovision" / "scripts",
):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import director_master_breakdown_and_preshoot_auditor_v49 as v49  # noqa: E402
import visual_story_blocking_and_matchcut_engine_v50 as vis50  # noqa: E402
import suspense_kuleshov_and_audiovision_director_v50 as susp50  # noqa: E402
import multi_model_director_critique_v50 as critique50  # noqa: E402

SCHEMA_VERSION = 50
VERSION = "V50-GRANDMASTER-AI-DIRECTOR-OS-19GATE-AUDITOR"

VALID_CHION_MODES = {"added_value", "synchresis", "acousmetre", "de_acousmatization", "anempathetic"}
VALID_TRANSITION_MODES = set(vis50.MATCH_CUT_RECIPES.keys()) | {"nine_shot_bridge", "causal_move_bridge"}
IDLE_START_RE = __import__("re").compile(
    r"\b(đứng\s+yên\s+chờ|đứng\s+đơ\s+chờ|ngồi\s+yên\s+chờ\s+nói|standing\s+still\s+waiting\s+to\s+speak|idle\s+before\s+speaking)\b",
    __import__("re").I,
)
DARK_NOIR_SCHEMES = {"split_half_face_90deg", "gordon_willis_top_shadow", "venetian_shadow_bars", "deakins_practical_night"}


def _infer_scene_intensity(scene: dict[str, Any]) -> int:
    if scene.get("visual_intensity") is not None:
        return max(1, min(10, int(scene["visual_intensity"])))
    score = 4
    ss = str(scene.get("shot_size") or "MS").upper()
    if ss in ("ECU", "INSERT"):
        score += 3
    elif ss == "CU":
        score += 2
    elif ss in ("EWS", "WS"):
        score -= 1
    ang = str(scene.get("camera_angle") or "eye_level").lower()
    if ang in ("dutch_angle", "ground_level", "low_angle"):
        score += 2
    elif ang == "high_angle":
        score += 1
    lens = int(scene.get("lens_mm") or 50)
    if lens >= 85:
        score += 1
    elif lens <= 28:
        score -= 1
    action_txt = f"{scene.get('action_micro_acting', '')} {scene.get('mckee_charge_out', '')}"
    if v49.CONFLICT_TRIGGER_RE.search(action_txt):
        score += 2
    return max(1, min(10, score))


def audit_and_compile_v50_director_pack(
    script: dict[str, Any],
    require_4model_critique: bool = False,
) -> dict[str, Any]:
    pack = v49.audit_and_compile_director_pack(script)
    scenes: list[dict[str, Any]] = script.get("scenes") or []
    blockers: list[dict[str, Any]] = list(pack["preshoot_audit"]["blockers"])
    warnings: list[dict[str, Any]] = list(pack["preshoot_audit"]["warnings"])
    genre = str(script.get("genre") or "k4_drama")

    # ------------------------------------------------------------------
    # G13: Bruce Block 7-Component Visual Intensity Arc Guard
    # ------------------------------------------------------------------
    beats = []
    for idx, sc in enumerate(scenes, 1):
        sid = str(sc.get("id") or f"S{idx:02d}")
        lvl = _infer_scene_intensity(sc)
        beats.append({
            "beat": sid,
            "label": str(sc.get("mckee_charge_out") or sc.get("playable_verb") or sid),
            "intensity": lvl,
        })
    arc_report = vis50.compile_bruce_block_visual_arc(beats, str(script.get("title") or "V50 Film Visual Arc")) if beats else {}
    if len(beats) >= 3:
        span = arc_report.get("intensity_span", 0)
        if span < 3:
            blockers.append({
                "gate": "G13_BRUCE_BLOCK_FLAT_VISUAL_ARC",
                "scene_id": "ALL",
                "message": (
                    f"Biểu đồ cường độ thị giác Bruce Block bị phẳng (curve={arc_report['intensity_curve']}, span={span} < 3). "
                    "Hãy phân tầng rõ Affinity (mở/xả 2-4) <-> Contrast (cao trào 8-10) bằng Space, Line, Tone & Lens."
                ),
            })

    # ------------------------------------------------------------------
    # G14: Alexander Mackendrick Anti-Info-Dump Exposition Guard
    # ------------------------------------------------------------------
    for idx, sc in enumerate(scenes, 1):
        sid = str(sc.get("id") or f"S{idx:02d}")
        dlg = str(sc.get("dialogue") or "").strip()
        if dlg:
            res = susp50.audit_exposition_dialogues([dlg])
            if not res["passed"]:
                for issue in res["results"][0]["issues"]:
                    blockers.append({
                        "gate": "G14_MACKENDRICK_INFO_DUMP_EXPOSITION",
                        "scene_id": sid,
                        "message": f"Lộ thoại kể lể Info-Dump ('{issue['matched']}'): {issue['mackendrick_fix']}",
                    })

    # ------------------------------------------------------------------
    # G15: Michel Chion Audio-Vision Pre-Shoot Design Guard
    # ------------------------------------------------------------------
    chion_cues_summary = []
    for idx, sc in enumerate(scenes, 1):
        sid = str(sc.get("id") or f"S{idx:02d}")
        foley = str(sc.get("native_foley") or "").strip()
        chion_mode = str(sc.get("chion_audiovision_mode") or "").strip().lower()
        if not foley and not chion_mode:
            blockers.append({
                "gate": "G15_CHION_AUDIOVISION_PRE_SHOOT_GAP",
                "scene_id": sid,
                "message": "Thiếu thiết kế âm thanh hiện trường tiền kỳ (native_foley / chion_audiovision_mode). Hãy cài Foley thật hoặc Acousmêtre/Synchresis/Anempathetic (0% BGM).",
            })
        elif chion_mode and chion_mode not in VALID_CHION_MODES:
            warnings.append({
                "gate": "G15_CHION_MODE_UNKNOWN",
                "scene_id": sid,
                "message": f"chion_audiovision_mode='{chion_mode}' ngoài chuẩn {sorted(VALID_CHION_MODES)}.",
            })
        chion_cues_summary.append({
            "scene_id": sid,
            "chion_mode": chion_mode or "synchresis",
            "native_foley": foley,
        })

    # ------------------------------------------------------------------
    # G16: Match-Cut & Cross-Location Transition Choreography Guard
    # ------------------------------------------------------------------
    match_cut_handoffs = []
    for idx in range(len(scenes) - 1):
        sc_a = scenes[idx]
        sc_b = scenes[idx + 1]
        sid_a = str(sc_a.get("id") or f"S{idx+1:02d}")
        sid_b = str(sc_b.get("id") or f"S{idx+2:02d}")
        set_a = str(sc_a.get("setting") or "").strip()
        set_b = str(sc_b.get("setting") or "").strip()
        is_jump = (set_a and set_b and set_a != set_b) or bool(sc_a.get("time_jump_to_next"))
        trans = str(sc_a.get("transition_to_next") or "").strip().lower()
        if is_jump and not trans:
            blockers.append({
                "gate": "G16_MATCH_CUT_TRANSITION_CHOREOGRAPHY",
                "scene_id": f"{sid_a}->{sid_b}",
                "message": (
                    f"Chuyển bối cảnh/thời gian ({set_a} -> {set_b}) chưa khai báo biên đạo chuyển cảnh `transition_to_next` "
                    "(vd: graphic_match, action_match, eye_trace_lock, reflective_time_slip, sonic_match_bridge, nine_shot_bridge, causal_move_bridge)."
                ),
            })
        elif trans:
            if trans not in VALID_TRANSITION_MODES:
                warnings.append({
                    "gate": "G16_TRANSITION_UNKNOWN",
                    "scene_id": f"{sid_a}->{sid_b}",
                    "message": f"transition_to_next='{trans}' ngoài chuẩn {sorted(VALID_TRANSITION_MODES)}.",
                })
            elif trans in vis50.MATCH_CUT_RECIPES:
                mc = vis50.compile_match_cut(
                    trans,
                    str(sc_a.get("tail_anchor") or f"đuôi {sid_a}"),
                    str(sc_b.get("action_micro_acting") or f"đầu {sid_b}")[:70],
                    str(script.get("aspect") or "9:16"),
                )
                match_cut_handoffs.append({"from": sid_a, "to": sid_b, **mc})

    # ------------------------------------------------------------------
    # G17: Judith Weston "Moment Before" & Anti-Idle Frame-0 Guard
    # ------------------------------------------------------------------
    for idx, sc in enumerate(scenes, 1):
        sid = str(sc.get("id") or f"S{idx:02d}")
        act_txt = str(sc.get("action_micro_acting") or "")
        m_idle = IDLE_START_RE.search(act_txt)
        if m_idle:
            blockers.append({
                "gate": "G17_MOMENT_BEFORE_IDLE_START",
                "scene_id": sid,
                "message": (
                    f"Phát hiện mở clip AI đứng chờ đơ ('{m_idle.group(0)}'). "
                    "Bắt buộc áp dụng Moment Before (Weston): mở ngay GIỮA một hành động đang diễn ra để Frame 0 sống thật!"
                ),
            })

    # ------------------------------------------------------------------
    # G18: DP Lighting Ratio & Genre Motivation Fit Guard
    # ------------------------------------------------------------------
    lighting_plans = []
    for idx, sc in enumerate(scenes, 1):
        sid = str(sc.get("id") or f"S{idx:02d}")
        lt_key = str(sc.get("lighting_scheme") or "").strip().lower()
        if lt_key:
            if lt_key not in vis50.LIGHTING_SCHEMES:
                warnings.append({
                    "gate": "G18_LIGHTING_SCHEME_UNKNOWN",
                    "scene_id": sid,
                    "message": f"lighting_scheme='{lt_key}' ngoài 9 sơ đồ chuẩn {sorted(vis50.LIGHTING_SCHEMES.keys())}.",
                })
            else:
                if genre == "avpm_lifestyle" and lt_key in DARK_NOIR_SCHEMES:
                    blockers.append({
                        "gate": "G18_LIGHTING_GENRE_MISMATCH",
                        "scene_id": sid,
                        "message": f"AVPM đời thường (Chị Hằng) CẤM dùng sơ đồ ánh sáng tối/noir '{lt_key}'. Hãy đổi sang 'high_key_vietnamese_morning' hoặc 'book_light_soft_wrap' (2:1 sáng trong tự nhiên).",
                    })
                lighting_plans.append({"scene_id": sid, **vis50.get_lighting_scheme(lt_key)})

    # ------------------------------------------------------------------
    # Assemble V50 Advanced Recommendations (Blocking + Status + Chion)
    # ------------------------------------------------------------------
    blocking_suggestions = []
    for sc in scenes:
        dur = float(sc.get("duration_s") or 5)
        sid = str(sc.get("id") or "S")
        if dur >= 8:
            move_key = str(sc.get("blocking_move") or ("background_looming_reveal" if genre == "k4_drama" else "spielberg_oner_pivot"))
            if move_key not in vis50.BLOCKING_MOVES:
                move_key = "spielberg_oner_pivot"
            weather_key = sc.get("weather_character")
            if weather_key not in vis50.WEATHER_CHARACTERS:
                weather_key = "volumetric_sunbeams" if genre in ("avpm_lifestyle", "luxury_interior") else None
            lt_key = sc.get("lighting_scheme") if sc.get("lighting_scheme") in vis50.LIGHTING_SCHEMES else (
                "high_key_vietnamese_morning" if genre == "avpm_lifestyle" else "rembrandt_45deg"
            )
            blocking_suggestions.append({
                "scene_id": sid,
                **vis50.compile_blocking_plan(move_key, weather_key, str(script.get("aspect") or "9:16"), lt_key),
            })

    chion_preset_key = (
        "avpm_tactile_synchresis" if genre == "avpm_lifestyle"
        else ("thriller_acousmetre_stalk" if genre == "action_thriller" else "k4_anempathetic_betrayal")
    )

    # ------------------------------------------------------------------
    # G19: 4-Model Deep Director Critique (Claude · Codex · ChatGPT · Gemini)
    # ------------------------------------------------------------------
    four_model_pack = critique50.build_four_model_critique_prompts(script)
    critique_data = script.get("four_model_critique")
    if critique_data is not None or require_4model_critique:
        if critique_data is None:
            blockers.append({
                "gate": "G19_FOUR_MODEL_CRITIQUE_MISSING",
                "scene_id": "ALL",
                "message": "Bắt buộc phản biện chuyên sâu đủ 4 model (Claude · Codex · ChatGPT · Gemini) + Đối chất chéo Vòng 2 (`four_model_critique`) trước khi chốt kịch bản.",
            })
        else:
            b19, w19 = critique50.validate_four_model_critique(critique_data)
            blockers.extend(b19)
            warnings.extend(w19)
    else:
        warnings.append({
            "gate": "G19_FOUR_MODEL_CRITIQUE_PENDING",
            "scene_id": "ALL",
            "message": "Khuyến nghị chạy `multi_model_director_critique_v50.py` phản biện chuyên sâu đủ 4 model (Claude · Codex · ChatGPT · Gemini) và đính kèm `four_model_critique`.",
        })

    # ------------------------------------------------------------------
    # G20: Emotional Camera Angle Diversity & Persistent Seating Continuity Guard
    # ------------------------------------------------------------------
    consec_eye = 0
    distinct_angles = set()
    for idx, sc in enumerate(scenes, 1):
        sid = str(sc.get("id") or f"S{idx:02d}")
        ang = str(sc.get("camera_angle") or "eye_level").strip().lower()
        distinct_angles.add(ang)
        if ang in ("eye_level", "eye"):
            consec_eye += 1
            if consec_eye > 2:
                blockers.append({
                    "gate": "G20_FLAT_REPEATED_EYE_LEVEL_ANGLES",
                    "scene_id": sid,
                    "message": (
                        f"Lặp quá 2 cảnh `eye_level` phẳng liên tiếp tại {sid}. "
                        "Bắt buộc phân tầng Cung Bậc 10 Góc Máy Cảm Xúc (Low-Angle Dutch, High-Angle OTS, Split-Diopter, 75° Overhead, POV, Chiaroscuro 135mm, Rack-Focus, Static 28mm Wide Master)."
                    ),
                })
        else:
            consec_eye = 0

    if len(scenes) >= 6 and len(distinct_angles) < 4:
        blockers.append({
            "gate": "G20_LOW_CAMERA_ANGLE_VARIETY",
            "scene_id": "ALL",
            "message": f"Phim có {len(scenes)} cảnh nhưng chỉ dùng {len(distinct_angles)} góc máy ({sorted(distinct_angles)}). Bắt buộc >= 4 góc máy cảm xúc khác biệt!",
        })

    seated_cast = [str(c).strip() for c in (script.get("persistent_seated_characters") or []) if str(c).strip()]
    if seated_cast:
        exited: set[str] = set()
        for idx, sc in enumerate(scenes, 1):
            sid = str(sc.get("id") or f"S{idx:02d}")
            for ex in (sc.get("exited_characters") or []):
                exited.add(str(ex).strip())
            ss_u = str(sc.get("shot_size") or "").strip().upper()
            ang_l = str(sc.get("camera_angle") or "").strip().lower()
            is_full_table = ss_u in ("MASTER", "WS", "EWS") or (
                ang_l in ("overhead", "birds_eye", "birdseye") and ss_u not in ("ECU", "CU", "INSERT")
            )
            if is_full_table and not sc.get("is_direct_cta"):
                present = {str(c).strip() for c in (sc.get("characters") or sc.get("characters_present") or [])}
                missing = [c for c in seated_cast if c not in exited and c not in present]
                if missing:
                    blockers.append({
                        "gate": "G20_MISSING_SEATED_CHARACTER_CONTINUITY",
                        "scene_id": sid,
                        "message": (
                            f"Lỗi Continuity 'lúc có lúc không': nhân vật đang ngồi tại bàn {missing} bị thiếu mặt trong cảnh góc rộng/toàn bàn {sid}! "
                            "Bắt buộc giữ cố định đúng ghế ngồi xuyên suốt và khóa STATIC LOCKED-OFF TRIPOD (0% zoom) ở cảnh Wide Master."
                        ),
                    })

    # Recompute 20-gate readiness score
    score = max(0, 100 - len(blockers) * 12 - len(warnings) * 3)
    pack["schema_version"] = SCHEMA_VERSION
    pack["version"] = VERSION
    pack["preshoot_audit"]["gates_checked"] = 20
    pack["preshoot_audit"]["blockers"] = blockers
    pack["preshoot_audit"]["warnings"] = warnings
    pack["preshoot_audit"]["passed"] = len(blockers) == 0
    pack["preshoot_audit"]["director_readiness_score"] = score
    pack["v50_advanced_directing_pack"] = {
        "bruce_block_visual_arc": arc_report,
        "spielberg_kurosawa_cluster_blocking": blocking_suggestions,
        "dp_lighting_plans": lighting_plans,
        "chion_audiovision_blueprint": susp50.get_chion_blueprint(chion_preset_key),
        "scene_chion_cues": chion_cues_summary,
        "match_cut_handoffs": match_cut_handoffs,
        "four_model_critique_pack": four_model_pack,
    }
    return pack


def make_v50_sample_script(genre: str = "k4_drama") -> dict[str, Any]:
    s = v49.make_sample_script(genre)
    if genre == "k4_drama":
        s["scenes"][0]["visual_intensity"] = 4
        s["scenes"][0]["chion_audiovision_mode"] = "synchresis"
        s["scenes"][1]["visual_intensity"] = 7
        s["scenes"][1]["chion_audiovision_mode"] = "anempathetic"
        s["scenes"][2]["visual_intensity"] = 8
        s["scenes"][2]["chion_audiovision_mode"] = "added_value"
        s["scenes"][3]["visual_intensity"] = 10
        s["scenes"][3]["chion_audiovision_mode"] = "de_acousmatization"
        s["scenes"][3]["blocking_move"] = "height_inversion_standup"
        s["scenes"][2]["transition_to_next"] = "eye_trace_lock"
    s["four_model_critique"] = critique50.make_sample_four_model_critique()
    return s


def run_self_test() -> int:
    checks: list[tuple[str, bool, str]] = []

    def chk(name: str, cond: bool, detail: str = "") -> None:
        checks.append((name, bool(cond), detail))

    # Verify V49 foundation still passes 20/20
    base = make_v50_sample_script("k4_drama")
    r_ok = audit_and_compile_v50_director_pack(base, require_4model_critique=True)
    chk("01_v50_clean_k4_20gates_score_100", r_ok["preshoot_audit"]["passed"] and r_ok["preshoot_audit"]["gates_checked"] == 20 and r_ok["preshoot_audit"]["director_readiness_score"] == 100, f"score={r_ok['preshoot_audit']['director_readiness_score']}")

    r_avpm = audit_and_compile_v50_director_pack(make_v50_sample_script("avpm_lifestyle"))
    chk("02_v50_clean_avpm_passes_18gates", r_avpm["preshoot_audit"]["passed"], f"blockers={r_avpm['preshoot_audit']['blockers']}")

    # G13: Bruce Block flat visual intensity arc
    s_flat_vis = copy.deepcopy(base)
    for sc in s_flat_vis["scenes"]:
        sc["visual_intensity"] = 5
    b13 = {b["gate"] for b in audit_and_compile_v50_director_pack(s_flat_vis)["preshoot_audit"]["blockers"]}
    chk("03_g13_blocks_flat_bruce_block_visual_arc", "G13_BRUCE_BLOCK_FLAT_VISUAL_ARC" in b13, str(b13))

    # G14: Mackendrick info-dump exposition
    s_exp = copy.deepcopy(base)
    s_exp["scenes"][3]["dialogue"] = "Như mẹ đã biết, lý do con làm vậy là vì con rất buồn vì mẹ không tin Thảo."
    b14 = [b for b in audit_and_compile_v50_director_pack(s_exp)["preshoot_audit"]["blockers"] if b["gate"] == "G14_MACKENDRICK_INFO_DUMP_EXPOSITION"]
    chk("04_g14_blocks_mackendrick_info_dump", len(b14) >= 2, f"hits={len(b14)}")

    # G15: Missing Chion Audio-Vision pre-shoot cue
    s_mute = copy.deepcopy(base)
    s_mute["scenes"][1]["native_foley"] = ""
    s_mute["scenes"][1]["chion_audiovision_mode"] = ""
    b15 = {b["gate"] for b in audit_and_compile_v50_director_pack(s_mute)["preshoot_audit"]["blockers"]}
    chk("05_g15_blocks_missing_chion_audiovision_cue", "G15_CHION_AUDIOVISION_PRE_SHOOT_GAP" in b15, str(b15))

    # G16: Unchoreographed location/time jump
    s_jmp = copy.deepcopy(base)
    s_jmp["scenes"][0]["time_jump_to_next"] = True
    s_jmp["scenes"][0]["transition_to_next"] = ""
    b16 = {b["gate"] for b in audit_and_compile_v50_director_pack(s_jmp)["preshoot_audit"]["blockers"]}
    chk("06_g16_blocks_unchoreographed_transition_jump", "G16_MATCH_CUT_TRANSITION_CHOREOGRAPHY" in b16, str(b16))

    # G16 pass with graphic_match compiles handoff
    s_mc = copy.deepcopy(base)
    s_mc["scenes"][0]["time_jump_to_next"] = True
    s_mc["scenes"][0]["transition_to_next"] = "graphic_match"
    r_mc = audit_and_compile_v50_director_pack(s_mc)
    chk("07_g16_compiles_match_cut_handoff_cleanly", r_mc["preshoot_audit"]["passed"] and len(r_mc["v50_advanced_directing_pack"]["match_cut_handoffs"]) >= 2, f"handoffs={len(r_mc['v50_advanced_directing_pack']['match_cut_handoffs'])}")

    # G17: Moment Before anti-idle clip start guard
    s_idle = copy.deepcopy(base)
    s_idle["scenes"][0]["action_micro_acting"] = "CH-1 đứng yên chờ bắt đầu nói câu đầu tiên."
    b17 = {b["gate"] for b in audit_and_compile_v50_director_pack(s_idle)["preshoot_audit"]["blockers"]}
    chk("08_g17_blocks_idle_frame0_start", "G17_MOMENT_BEFORE_IDLE_START" in b17, str(b17))

    # G18: DP lighting mismatch (noir dark lighting forbidden in warm AVPM lifestyle)
    s_lt = copy.deepcopy(make_v50_sample_script("avpm_lifestyle"))
    s_lt["scenes"][0]["lighting_scheme"] = "gordon_willis_top_shadow"
    b18 = {b["gate"] for b in audit_and_compile_v50_director_pack(s_lt)["preshoot_audit"]["blockers"]}
    chk("09_g18_blocks_noir_lighting_in_avpm", "G18_LIGHTING_GENRE_MISMATCH" in b18, str(b18))

    # Verify V49 regression protections still fire (Veo, BGM, Result Direction)
    s_reg = copy.deepcopy(base)
    s_reg["scenes"][0]["model_override"] = "Veo 3.1 - Fast"
    s_reg["scenes"][1]["action_micro_acting"] = "CH-2 trông buồn và khóc lóc thảm thiết."
    s_reg["scenes"][2]["native_foley"] = "Thêm nhạc nền sad piano background music"
    b_reg = {b["gate"] for b in audit_and_compile_v50_director_pack(s_reg)["preshoot_audit"]["blockers"]}
    chk("10_v49_gates_still_enforced_in_v50", {"G11_FLOW_VEO_FORBIDDEN", "G02_RESULT_DIRECTION_TRAP", "G09_BGM_PROMPT_CONTAMINATION"}.issubset(b_reg), str(b_reg))

    # Verify Spielberg/Kurosawa cluster blocking & JSON UTF-8 roundtrip
    with TemporaryDirectory() as td:
        outp = Path(td) / "pack_v50.json"
        outp.write_text(json.dumps(r_ok, ensure_ascii=False, indent=2), encoding="utf-8")
        loaded = json.loads(outp.read_text(encoding="utf-8"))
        adv = loaded["v50_advanced_directing_pack"]
        chk(
            "11_v50_pack_roundtrip_and_sub_engines",
            loaded["schema_version"] == 50
            and adv["bruce_block_visual_arc"]["arc_health"] == "PASS_DYNAMIC_ARC"
            and len(adv["spielberg_kurosawa_cluster_blocking"]) >= 1
            and "no background music" in adv["chion_audiovision_blueprint"]["ai_video_audio_prompt"].lower(),
            f"clusters={len(adv['spielberg_kurosawa_cluster_blocking'])}",
        )

    # G19: 4-model deep critique enforcement (Claude · Codex · ChatGPT · Gemini)
    s_no_crit = copy.deepcopy(base)
    s_no_crit.pop("four_model_critique", None)
    b19_miss = {b["gate"] for b in audit_and_compile_v50_director_pack(s_no_crit, require_4model_critique=True)["preshoot_audit"]["blockers"]}
    chk("12_g19_blocks_missing_4model_critique_when_required", "G19_FOUR_MODEL_CRITIQUE_MISSING" in b19_miss, str(b19_miss))

    s_part_crit = copy.deepcopy(base)
    s_part_crit["four_model_critique"]["reviews"].pop("chatgpt")
    b19_part = {b["gate"] for b in audit_and_compile_v50_director_pack(s_part_crit)["preshoot_audit"]["blockers"]}
    chk("13_g19_blocks_partial_3_of_4_models", "G19_FOUR_MODEL_CRITIQUE_INCOMPLETE" in b19_part, str(b19_part))

    # G20: Flat eye-level repetition & missing seated character continuity
    s_flat_ang = copy.deepcopy(base)
    for sc in s_flat_ang["scenes"][:3]:
        sc["camera_angle"] = "eye_level"
    b20_ang = {b["gate"] for b in audit_and_compile_v50_director_pack(s_flat_ang)["preshoot_audit"]["blockers"]}
    chk("14_g20_blocks_3_consecutive_eye_level_angles", "G20_FLAT_REPEATED_EYE_LEVEL_ANGLES" in b20_ang, str(b20_ang))

    s_seat = copy.deepcopy(base)
    s_seat["persistent_seated_characters"] = ["CH-1", "CH-2", "CH-3"]
    s_seat["scenes"][0]["shot_size"] = "MASTER"
    s_seat["scenes"][0]["characters"] = ["CH-1", "CH-2"]
    b20_seat = {b["gate"] for b in audit_and_compile_v50_director_pack(s_seat)["preshoot_audit"]["blockers"]}
    chk("15_g20_blocks_disappearing_seated_character", "G20_MISSING_SEATED_CHARACTER_CONTINUITY" in b20_seat, str(b20_seat))

    passed = sum(1 for _, ok, _ in checks if ok)
    for name, ok, detail in checks:
        print(f"[{'PASS' if ok else 'FAIL'}] {name} :: {detail}")
    print(f"Summary: {passed}/{len(checks)} V50 checks passed.")
    if passed == len(checks):
        print("SELF_TEST_OK")
        return 0
    return 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="V50 Grandmaster AI Director OS — 8-Layer Breakdown & 19-Gate Pre-Shoot Auditor")
    ap.add_argument("--script-json", type=Path, default=None)
    ap.add_argument("--init-template", type=Path, default=None)
    ap.add_argument("--genre", choices=sorted(v49.GENRE_PROFILES.keys()), default="k4_drama")
    ap.add_argument("--export-blender-json", type=Path, default=None)
    ap.add_argument("--out-pack-json", type=Path, default=None)
    ap.add_argument("--require-4model-critique", action="store_true")
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args(argv)

    if args.self_test:
        return run_self_test()
    if args.init_template:
        tpl = make_v50_sample_script(args.genre)
        args.init_template.parent.mkdir(parents=True, exist_ok=True)
        args.init_template.write_text(json.dumps(tpl, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"WROTE_V50_TEMPLATE: {args.init_template}")
        return 0

    script_data = json.loads(args.script_json.read_text(encoding="utf-8-sig")) if args.script_json else make_v50_sample_script(args.genre)
    pack = audit_and_compile_v50_director_pack(script_data, require_4model_critique=args.require_4model_critique)
    if args.export_blender_json and pack["spatial_3d_floor_plans"]:
        first_bo = next(iter(pack["spatial_3d_floor_plans"].values()))
        args.export_blender_json.parent.mkdir(parents=True, exist_ok=True)
        args.export_blender_json.write_text(json.dumps(first_bo["blender_custom_scene_payload"], ensure_ascii=False, indent=2), encoding="utf-8")
    if args.out_pack_json:
        args.out_pack_json.parent.mkdir(parents=True, exist_ok=True)
        args.out_pack_json.write_text(json.dumps(pack, ensure_ascii=False, indent=2), encoding="utf-8")

    print(json.dumps(pack, ensure_ascii=False, indent=2))
    return 0 if pack["preshoot_audit"]["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
