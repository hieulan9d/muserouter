#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
suspense_kuleshov_and_audiovision_director_v50.py — Engine Đạo Diễn Hồi Hộp, Thông Tin Vũ Khí, Kuleshov & Âm-Hình Chion (V50)

Tích hợp 4 vũ khí Đạo diễn bậc thầy cho K4 Drama, Action/Thriller, TVC & Viral:
  1. Alfred Hitchcock Suspense Builder ("Bomb Under the Table" 5 nhịp vs lỗi Surprise rẻ tiền)
  2. Alexander Mackendrick "Exposition as Ammunition" Auditor (bắt 12 mẫu Info-Dump Việt/Anh -> gợi ý thoại vũ khí hóa)
  3. David Mamet "Uninflected Shot" + Lev Kuleshov Juxtaposition Compiler (diệt 100% AI diễn gồng/méo mặt)
  4. Michel Chion "Audio-Vision" Pre-Shoot Blueprint (Added Value, Synchresis 0ms, Acousmêtre/De-acousmatization, Anempathetic Sound; khóa 0% BGM trong prompt video)
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from typing import Any

for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8", errors="replace")


VERSION = "V50-SUSPENSE-KULESHOV-AUDIOVISION-DIRECTOR"

INFO_DUMP_PATTERNS: tuple[tuple[str, re.Pattern[str], str], ...] = (
    ("as_you_know_vi", re.compile(r"\b(như\s+(anh|chị|em|mẹ|bố|cô|bác|mọi\s+người)\s+đã\s+biết|quên\s+rồi\s+à)\b", re.I),
     "CẤM 'Như anh/mẹ đã biết / Quên rồi à' (kinh điển Info-Dump)! Biến quá khứ thành câu thách thức/cáo buộc trực diện ngay trong xung đột."),
    ("reason_explain_vi", re.compile(r"\b(lý\s+do\s+(con|em|anh|tôi|chị)\s+làm\s+vậy\s+là\s+vì|sở\s+dĩ\s+.*?\s+là\s+vì)\b", re.I),
     "Không giảng giải lý do bằng lời! Thay bằng 1 hành động vật lý đặt tang vật PR-* xuống bàn hoặc câu phản đòn ngắn <= 12 chữ."),
    ("emotion_explain_vi", re.compile(r"\b((con|em|anh|tôi)\s+(rất|quá|thật\s+sự)\s+(buồn|tủi\s+thân|tức\s+giận|thất\s+vọng|đau\s+lòng)\s+vì)\b", re.I),
     "Cấm nhân vật tự khai báo cảm xúc ('con rất buồn vì...')! Dùng Subtext đối nghịch + Kuleshov (miệng nói bình tĩnh nhưng tay khựng lại trên vật chứng)."),
    ("backstory_lecture_vi", re.compile(r"\b((hai|ba|mấy|nhiều)\s+năm\s+(nay|qua)\s+.*?\s+(lúc\s+nào\s+cũng|toàn\s+là)|hồi\s+xưa\s+.*?\s+đã\s+từng)\b", re.I),
     "Cắt bỏ đoạn kể lịch sử dài dòng; chỉ chọc thẳng vào 1 chi tiết vật thể cụ thể của quá khứ (hóa đơn, vết sẹo, chiếc chìa khóa) như đạn tấn công."),
    ("tell_audience_vi", re.compile(r"\b(con\s+nói\s+cho\s+mẹ\s+biết\s+nhé|để\s+tôi\s+giải\s+thích\s+cho\s+nghe|mọi\s+người\s+có\s+biết\s+không)\b", re.I),
     "Bỏ câu rào đón giải thích! Ném thẳng kết luận hoặc vật chứng trước rồi để đối phương hỏi ngược trong hoang mang."),
    ("as_you_know_en", re.compile(r"\b(as\s+you\s+know|the\s+reason\s+i\s+did\s+this\s+is\s+because|let\s+me\s+explain\s+why)\b", re.I),
     "Mackendrick Rule: Never explain facts passively; turn backstory into ammunition forced out during active conflict."),
)

CHION_PRESETS: dict[str, dict[str, Any]] = {
    "k4_anempathetic_betrayal": {
        "title": "K4 Bi Kịch Trong Im Lặng — Âm Thanh Vô Cảm (Anempathetic Counterpoint)",
        "added_value": "Tiếng phòng khách cười nói vô tư hoặc tiếng đồng hồ tích tắc đều đặn làm căn bếp yên tĩnh trở nên lạnh gáy và xót xa gấp bội.",
        "synchresis_0ms": "Đặt chính xác tiếng đặt mảnh giấy/chén sứ *cạch* xuống bàn gỗ ở frame chạm tay `0ms`.",
        "acousmetre": "Giọng mẹ chồng/em chồng chê bai vọng ra từ phòng khách sau vách ngăn trong `5s` đầu trong khi camera khóa chặt cận mặt con dâu câm lặng trong bếp.",
        "de_acousmatization": "Đúng giây thứ 6, cánh cửa đẩy mở lộ người nói bước vào đối mặt trực diện — chuyển từ Acousmêtre sang đối đầu.",
        "anempathetic_sound": "Tiếng ấm nước sôi reo đều hoặc tiếng chương trình hài trên TV phòng khách thản nhiên chạy suốt khoảnh khắc vỡ vụn.",
        "ai_video_audio_prompt": "pure diegetic native audio 48kHz: distant muffled living-room chatter and steady mechanical wall-clock ticking contrasting against quiet kitchen breathing, crisp ceramic cup tap at exact contact frame, no background music",
    },
    "thriller_acousmetre_stalk": {
        "title": "Thriller / Hành Động — Tiếng Nói & Bước Chân Vô Hình Ngoài Khung (Acousmêtre)",
        "added_value": "Hành lang hoàn toàn trống rỗng nhưng tiếng kéo kim loại & hơi thở vọng từ ngoài mép khung biến không gian thành cái bẫy.",
        "synchresis_0ms": "Tiếng khóa chốt cửa *tách* vang lên chính xác `0ms` lúc ánh đèn hành lang nhấp nháy tắt.",
        "acousmetre": "Giọng kẻ đe dọa phát qua loa điện thoại / sau cánh cửa thép chưa hề lộ diện trong suốt 2 cảnh đầu.",
        "de_acousmatization": "Chiếc gương hành lang phản chiếu bóng kẻ nói đúng lúc máy Rack Focus ra hậu cảnh.",
        "anempathetic_sound": "Tiếng nhạc chuông điện thoại vui tươi/nhịp đều reo vang không dứt giữa hiện trường hỗn loạn.",
        "ai_video_audio_prompt": "pure diegetic native audio 48kHz: echoing off-screen footsteps on wet concrete, distant metallic scrape, sharp door-latch click synchronized to exact impact frame, muffled phone voice off-screen, no background music",
    },
    "avpm_tactile_synchresis": {
        "title": "AVPM Đời Thường (100% Chị Hằng + SKU_REF) — Synchresis Giác Quan Tự Nhiên",
        "added_value": "Tiếng nắng gió ban mai nhẹ, tiếng xé gói giấy sạch và tiếng rót nước ấm róc rách tạo cảm giác dinh dưỡng tinh khiết có thể chạm thấy.",
        "synchresis_0ms": "Đồng bộ chính xác `0ms` 4 điểm chạm: xé gói (*xoẹt*) → bột rơi mềm → nước ấm rót (*róc rách*) → thìa chạm ly thủy tinh (*leng keng nhẹ*).",
        "acousmetre": "Không dùng đe dọa; có thể dùng giọng người thân gọi ấm áp từ phòng khách để Chị Hằng mỉm cười nghiêng góc 3/4 mang ly sữa ra.",
        "de_acousmatization": "Cắt sang cảnh rộng Chị Hằng đặt ly sữa ấm cạnh hộp `SKU_REF` trên bàn trà cùng người thân.",
        "anempathetic_sound": "Không áp dụng (AVPM giữ cảm xúc ấm áp đồng điệu, `0%` Bling).",
        "ai_video_audio_prompt": "pure diegetic native audio 48kHz: crisp sachet foil tear, gentle soft powder pour, warm water streaming smoothly into clear glass, delicate stainless spoon clink against glass, calm bright morning room tone, no background music",
    },
}


def audit_exposition_dialogues(dialogues: list[str]) -> dict[str, Any]:
    findings: list[dict[str, Any]] = []
    for idx, line in enumerate(dialogues, 1):
        hits = []
        for code, pat, advice in INFO_DUMP_PATTERNS:
            m = pat.search(line or "")
            if m:
                hits.append({"code": code, "matched": m.group(0), "mackendrick_fix": advice})
        findings.append({
            "line_index": idx,
            "dialogue": line,
            "status": "INFO_DUMP_DETECTED" if hits else "CLEAN_OR_ACTIVE",
            "issues": hits,
        })
    flagged = sum(1 for f in findings if f["status"] != "CLEAN_OR_ACTIVE")
    return {
        "version": VERSION,
        "engine": "Alexander Mackendrick — Exposition as Ammunition Auditor",
        "total_lines": len(dialogues),
        "flagged_info_dumps": flagged,
        "passed": flagged == 0,
        "results": findings,
    }


def build_hitchcock_suspense_blueprint(
    bomb_prop: str,
    victim: str,
    threat: str,
    genre: str = "k4_drama",
) -> dict[str, Any]:
    return {
        "version": VERSION,
        "engine": "Alfred Hitchcock — Bomb Under the Table Suspense Architecture",
        "genre": genre,
        "bomb_prop": bomb_prop,
        "unaware_character": victim,
        "hidden_threat": threat,
        "avoid_cheap_surprise": f"CẤM giấu sạch '{bomb_prop}' đến giây cuối mới bùng ra (chỉ tạo Surprise 1 giây rồi trôi tuột).",
        "five_stage_suspense_arc": [
            {
                "stage": 1,
                "name": "Plant the Bomb Early (0-8s)",
                "camera": "ECU / Insert (85mm f/2.0, 1.5-2.0s)",
                "direction": f"Cho KHÁN GIẢ thấy rõ '{bomb_prop}' ngay trước khi '{victim}' biết sự tồn tại của nó ({threat}).",
            },
            {
                "stage": 2,
                "name": "Normalcy Under Threat (8-20s)",
                "camera": "MS / Two-Shot Deep Focus (35-50mm)",
                "direction": f"Giữ '{victim}' sinh hoạt / trò chuyện bình thường ngay sát khu vực chứa '{bomb_prop}' — tạo Dramatic Irony căng cứng.",
            },
            {
                "stage": 3,
                "name": "Near-Miss Escalation (20-34s)",
                "camera": "MCU + Rack Focus sang vị trí giấu tang vật",
                "direction": f"'{victim}' gần chạm tay vào '{bomb_prop}' nhưng bị cắt ngang hoặc lỡ mất 1 nhịp trong gang tấc.",
            },
            {
                "stage": 4,
                "name": "Tightening Countdown (34-48s)",
                "camera": "CU 85mm cắt dồn 1.2s + tiếng nhịp đếm hiện trường (đồng hồ/bước chân)",
                "direction": f"Rút ngắn thời gian trước khi '{threat}' không thể cứu vãn; giữ Chion Acousmêtre ngoài khung tăng áp lực.",
            },
            {
                "stage": 5,
                "name": "Inevitable Payoff / Twist Defusal (48-60s)",
                "camera": "Silence Drop 0.55s -> CU Reaction 1.4s -> Payoff",
                "direction": f"'{bomb_prop}' lộ diện hoặc được gỡ đúng cách bất ngờ nhưng hợp lý 100% từ manh mối Nhịp 1.",
            },
        ],
    }


def compile_kuleshov_uninflected_triplet(
    subject: str,
    concrete_object: str,
    emotion_goal: str,
    ratio: str = "9:16",
) -> dict[str, Any]:
    frame_hint = "vertical 9:16, hero eyes Y=30%-42%, center X=540" if ratio == "9:16" else "16:9 widescreen, eye-line upper third"
    return {
        "version": VERSION,
        "engine": "David Mamet Uninflected Shot x Lev Kuleshov Juxtaposition",
        "subject": subject,
        "concrete_object": concrete_object,
        "target_audience_emotion": emotion_goal,
        "anti_ai_overacting_rule": "CẤM bắt AI diễn khóc gồng/méo mặt trong Shot A! Giữ mặt trung tính hoàn toàn, để sự va chạm với Shot B tự sinh cảm xúc trong tâm trí khán giả.",
        "model_route": "Google Flow Omni 1.1 Flash -> 1.2 Flash (hoặc Muse 6s cho cận mặt sắc nét; 0% Veo)",
        "triplet_shots": [
            {
                "shot": "A_UNINFLECTED_LOOK",
                "duration_s": 3.0,
                "shot_size": "CU (85mm f/1.8)",
                "speech_mode": "SILENT (mouth closed, 0% lip movement)",
                "ai_prompt": f"uninflected objective close-up of {subject} looking steadily off-frame toward lower right, completely still neutral restrained expression, no crying, no exaggerated frown, mouth closed, one subtle blink and quiet inhale, {frame_hint}, natural window side-light, realistic skin texture, quiet room tone only, no background music",
            },
            {
                "shot": "B_CONCRETE_OBJECT_COLLISION",
                "duration_s": 2.2,
                "shot_size": "ECU / Insert (85mm Macro)",
                "speech_mode": "SILENT",
                "ai_prompt": f"stark uninflected insert close-up of {concrete_object} resting motionless in natural light, crisp tactile detail telling the entire story without dialogue, {frame_hint}, subtle ambient stillness, no background music",
            },
            {
                "shot": "C_REFRAMED_MICRO_SHIFT",
                "duration_s": 3.0,
                "shot_size": "CU (85mm f/1.8)",
                "speech_mode": "SILENT (mouth closed)",
                "ai_prompt": f"return to close-up of {subject} holding still for 0.8s then eyes lowering gently by 10 degrees as fingers softly fold/withdraw, restrained unspoken gravity evoking '{emotion_goal}' purely through Kuleshov context, {frame_hint}, quiet inhale foley only, no background music",
            },
        ],
    }


def get_chion_blueprint(preset_key: str) -> dict[str, Any]:
    if preset_key not in CHION_PRESETS:
        raise ValueError(f"Unknown Chion preset '{preset_key}'. Choices: {', '.join(sorted(CHION_PRESETS))}")
    return {
        "version": VERSION,
        "engine": "Michel Chion Audio-Vision Pre-Shoot Sound Directing",
        "preset": preset_key,
        **CHION_PRESETS[preset_key],
    }


def build_status_seesaw_plan(
    high_char: str,
    low_char: str,
    invert_at_turn: bool = True,
    moment_before: str = "đang lau dở tách trà trên mặt bàn gỗ",
) -> dict[str, Any]:
    return {
        "version": VERSION,
        "engine": "Keith Johnstone Status Seesaw & Judith Weston Moment Before",
        "moment_before_opening": f"BẮT ĐẦU GIỮA HÀNH ĐỘNG (chống Frame 0 đơ): '{low_char}' {moment_before} ngay trước khi '{high_char}' bước vào áp chế.",
        "phase_1_initial_balance": {
            "high_status_character": high_char,
            "high_status_physical_cues": "Đầu giữ hoàn toàn bất động khi nói, giữ ánh mắt không chớp, đặt tay chiếm giữa mặt bàn, dám thả khoảng lặng 1.0s đầy áp lực.",
            "low_status_character": low_char,
            "low_status_physical_cues": "Vai hơi thu gọn, ánh mắt né xuống trước, tay vô thức chạm mép áo/khăn, vội đáp nhanh khi bị chất vấn.",
            "ai_prompt_phase_1": f"Keith Johnstone status blocking: {high_char} holds head remarkably still with unblinking steady gaze leaning calmly over table center, while {low_char} starts mid-action ({moment_before}) with tucked shoulders breaking eye contact downward first, pure natural diegetic room tone, no background music",
        },
        "phase_2_status_inversion": {
            "enabled": invert_at_turn,
            "turn_mechanics": (
                f"Tại McKee Turn: '{low_char}' ngừng vội vã, giữ đầu bất động tuyệt đối, đặt bằng chứng xuống và im lặng 1.0s; "
                f"'{high_char}' lập tức mất địa vị — đồng tử liếc lệch trước 0.4s, tay chạm cổ/mép bàn, giọng hụt nửa nhịp."
                if invert_at_turn
                else "Giữ nguyên chênh lệch địa vị để tích tụ áp lực cho tập sau."
            ),
            "ai_prompt_phase_2": (
                f"status inversion beat: {low_char} freezes mid-motion, keeps head completely still holding calm unblinking gaze after placing proof on table in 1.0s silence; {high_char} breaks eye contact first with micro-twitch of hand near collar, realistic diegetic silence only, no background music"
                if invert_at_turn
                else ""
            ),
        },
    }


def build_parallel_crosscut_convergence(
    thread_a: str,
    thread_b: str,
    collision_event: str,
) -> dict[str, Any]:
    schedule = [
        {"beat": 1, "thread": "A", "duration_s": 3.0, "eisenstein_method": "Tonal", "content": f"Mở không khí yên bình tuyến A: {thread_a}"},
        {"beat": 2, "thread": "B", "duration_s": 2.6, "eisenstein_method": "Tonal Contrast", "content": f"Cắt song song tuyến B đầy đe dọa: {thread_b}"},
        {"beat": 3, "thread": "A", "duration_s": 2.0, "eisenstein_method": "Rhythmic", "content": f"Tuyến A tiến sát ngưỡng nguy mà chưa hay biết ({thread_a})"},
        {"beat": 4, "thread": "B", "duration_s": 1.6, "eisenstein_method": "Metric Acceleration", "content": f"Tuyến B tăng tốc cận cảnh bàn tay/bước chân ({thread_b})"},
        {"beat": 5, "thread": "A+B", "duration_s": 1.1, "eisenstein_method": "Overtonal + Intellectual", "content": "Cắt chéo ECU ánh mắt <-> ECU tang vật / tay nắm cửa sát 0.2s trước va chạm"},
        {"beat": 6, "thread": "COLLISION", "duration_s": 2.8, "eisenstein_method": "Silence Drop 0.55s -> Impact", "content": f"HỘI TỤ BÙNG NỔ CÙNG 1 KHÔNG GIAN: {collision_event}"},
    ]
    return {
        "version": VERSION,
        "engine": "Sergei Eisenstein 5-Method Montage & Griffith/Nolan Parallel Cross-Cutting",
        "thread_a": thread_a,
        "thread_b": thread_b,
        "collision_event": collision_event,
        "accelerating_metric_durations_s": [b["duration_s"] for b in schedule],
        "beats": schedule,
    }


def run_self_test() -> int:
    # 1. Info-dump auditor catches bad Vietnamese exposition & passes clean weaponized lines
    bad = audit_exposition_dialogues([
        "Như mẹ đã biết, hai năm qua con lúc nào cũng nhịn nhục.",
        "Lý do con làm vậy là vì con rất buồn vì anh không tin con.",
    ])
    assert not bad["passed"] and bad["flagged_info_dumps"] == 2
    good = audit_exposition_dialogues([
        "Mẹ cầm chìa khóa đi — xem tối nay bố lên cơn đau ai thức tới ba giờ sáng!",
        "Đặt tờ giấy đó xuống bàn đi rồi hãy nói chuyện tiếp.",
    ])
    assert good["passed"] and good["flagged_info_dumps"] == 0

    # 2. Hitchcock 5-stage bomb blueprint
    hb = build_hitchcock_suspense_blueprint("Tờ bệnh án giấu dưới đáy hộp trà", "Tuấn", "Thảo sắp rời đi")
    assert len(hb["five_stage_suspense_arc"]) == 5

    # 3. Kuleshov Mamet triplet enforces silent neutral Shot A & 0% Veo / 0% BGM
    kt = compile_kuleshov_uninflected_triplet("Thảo", "Bát canh nguội đổ trên sàn", "Tủi thân nén sâu", "9:16")
    assert len(kt["triplet_shots"]) == 3
    for sh in kt["triplet_shots"]:
        low = sh["ai_prompt"].lower()
        assert "no background music" in low and "veo" not in low

    # 4. All Chion presets validate 4 pillars & 0% BGM
    assert len(CHION_PRESETS) == 3
    for pk in CHION_PRESETS:
        cb = get_chion_blueprint(pk)
        assert "no background music" in cb["ai_video_audio_prompt"].lower()
        assert cb["acousmetre"] and cb["synchresis_0ms"] and cb["added_value"]

    # 5. Keith Johnstone Status Seesaw & Moment Before
    st = build_status_seesaw_plan("Bà Hạnh", "Thảo", invert_at_turn=True)
    assert "no background music" in st["phase_1_initial_balance"]["ai_prompt_phase_1"].lower()
    assert "veo" not in st["phase_2_status_inversion"]["ai_prompt_phase_2"].lower()

    # 6. Eisenstein Parallel Cross-Cutting Convergence (accelerating beats)
    cc = build_parallel_crosscut_convergence("Thảo pha trà", "Em chồng giấu nhẫn", "Tuấn mở cửa bắt quả tang")
    durs = cc["accelerating_metric_durations_s"]
    assert len(cc["beats"]) == 6 and durs[0] > durs[1] > durs[2] > durs[3] > durs[4]

    print(
        f"SELF-TEST PASS: Mackendrick ({len(INFO_DUMP_PATTERNS)} rules), Hitchcock 5-stage suspense, "
        f"Mamet/Kuleshov triplet, Johnstone Status Seesaw, Eisenstein 6-beat Cross-Cut, and {len(CHION_PRESETS)} Chion Audio-Vision blueprints validated (0% Veo, 0% BGM)."
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="V50 Suspense (Hitchcock), Exposition (Mackendrick), Kuleshov (Mamet), Status Seesaw (Johnstone), Eisenstein Cross-Cut & Audio-Vision (Chion)")
    ap.add_argument("--audit-dialogue", action="append", default=[], help="Kiểm tra 1 hoặc nhiều câu thoại có bị lỗi Info-Dump không")
    ap.add_argument("--hitchcock-bomb", default=None, help="Vật thể/bí mật đóng vai 'quả bom dưới gầm bàn'")
    ap.add_argument("--victim", default="Nhân vật chính")
    ap.add_argument("--threat", default="Biến cố sắp nổ ra")
    ap.add_argument("--kuleshov-subject", default=None, help="Nhân vật cho bộ ba Mamet x Kuleshov")
    ap.add_argument("--kuleshov-object", default="Tang vật PR-* trên bàn")
    ap.add_argument("--kuleshov-emotion", default="Nỗi đau nén sâu không cần gào khóc")
    ap.add_argument("--status-high", default=None, help="Nhân vật giữ High Status ban đầu (Keith Johnstone)")
    ap.add_argument("--status-low", default="Nhân vật yếu thế")
    ap.add_argument("--status-invert", action="store_true", help="Kích hoạt cú đảo địa vị tại McKee Turn")
    ap.add_argument("--crosscut-a", default=None, help="Tuyến A (Parallel Cross-Cutting)")
    ap.add_argument("--crosscut-b", default="Mối nguy tuyến B đang tiến gần")
    ap.add_argument("--crosscut-collision", default="Hai tuyến đụng độ trực diện cùng 1 phòng")
    ap.add_argument("--chion-preset", choices=sorted(CHION_PRESETS.keys()), default=None)
    ap.add_argument("--ratio", choices=["9:16", "16:9"], default="9:16")
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args(argv)

    if args.self_test:
        return run_self_test()

    out: dict[str, Any] = {}
    if args.audit_dialogue:
        out["mackendrick_exposition_audit"] = audit_exposition_dialogues(args.audit_dialogue)
    if args.hitchcock_bomb:
        out["hitchcock_suspense"] = build_hitchcock_suspense_blueprint(args.hitchcock_bomb, args.victim, args.threat)
    if args.kuleshov_subject:
        out["kuleshov_triplet"] = compile_kuleshov_uninflected_triplet(args.kuleshov_subject, args.kuleshov_object, args.kuleshov_emotion, args.ratio)
    if args.status_high:
        out["johnstone_status_seesaw"] = build_status_seesaw_plan(args.status_high, args.status_low, args.status_invert)
    if args.crosscut_a:
        out["eisenstein_parallel_crosscut"] = build_parallel_crosscut_convergence(args.crosscut_a, args.crosscut_b, args.crosscut_collision)
    if args.chion_preset:
        out["chion_audiovision"] = get_chion_blueprint(args.chion_preset)
    if not out:
        out["chion_audiovision"] = get_chion_blueprint("k4_anempathetic_betrayal")
        out["hitchcock_suspense"] = build_hitchcock_suspense_blueprint("Tờ giấy chứng cứ giấu dưới khay trà", "Chồng", "Vợ bị vu oan")

    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
