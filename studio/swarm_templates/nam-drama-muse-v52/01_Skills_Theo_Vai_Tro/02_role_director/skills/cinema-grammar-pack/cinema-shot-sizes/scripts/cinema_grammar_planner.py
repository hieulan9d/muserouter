#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
cinema_grammar_planner.py — Bộ Biên Dịch 5 Lớp Ngôn Ngữ Điện Ảnh Full Studio
Chuẩn hóa từ 5 video kiến thức điện ảnh @augracenter4804:
  1. Shot Sizes (9 cỡ cảnh)
  2. Shot Framing & Composition (7 bố cục + Parasite rhythm)
  3. Camera Angles (9 độ cao & góc máy)
  4. Depth of Field & Focus (6 kỹ thuật lấy nét)
  5. Color & Technicolor Palettes (6 ngôn ngữ màu sắc)

Sinh ra cấu hình cú máy hoàn chỉnh + Prompt Block chuẩn Google Flow (Omni 1.1/1.2, 0% Veo) & ChatGPT Image.
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")


SHOT_SIZES: dict[str, dict[str, str]] = {
    "establishing": {
        "vi": "Khung cảnh khái quát (Establishing Shot)",
        "range": "Địa lý, kiến trúc, thời gian, bối cảnh thế giới",
        "prompt": "sweeping establishing shot revealing full location geography, time of day, and atmospheric scale",
        "film": "Blade Runner 2049 / Interstellar",
    },
    "master": {
        "vi": "Khung cảnh chủ đạo (Master Shot)",
        "range": "Toàn bộ phòng và tất cả nhân vật trong 1 khung cố định",
        "prompt": "wide master shot holding all characters across the room in one continuous frame, clear spatial relationships",
        "film": "The Godfather Part II",
    },
    "wide": {
        "vi": "Khung cảnh rộng (Wide Shot / WS)",
        "range": "Chủ thể nhỏ đặt xa máy quay giữa không gian lớn",
        "prompt": "wide shot placing subjects small within an expansive environment to emphasize isolation and scale",
        "film": "Phantom Thread / The Shining",
    },
    "full": {
        "vi": "Khung cảnh toàn bộ (Full Shot / FS)",
        "range": "Trọn cơ thể từ đỉnh đầu tới gót chân",
        "prompt": "full-body shot from head to toe, complete wardrobe, posture and silhouette clearly visible",
        "film": "Moonrise Kingdom / It Follows",
    },
    "cowboy": {
        "vi": "Khung cảnh bán thân / Cao bồi (Medium Full / Cowboy Shot)",
        "range": "Từ đỉnh đầu xuống dưới hông / giữa đùi",
        "prompt": "medium full cowboy shot framed from mid-thigh up, confident confrontational stance",
        "film": "The Favourite / Once Upon a Time in Hollywood",
    },
    "medium": {
        "vi": "Khung cảnh trung bình (Medium Shot / MS)",
        "range": "Từ dưới ngực / ngang eo lên đỉnh đầu",
        "prompt": "medium shot from waist up, natural conversational distance preserving gestures and nearby props",
        "film": "Coco / No Country for Old Men",
    },
    "mcu": {
        "vi": "Khung cảnh cận trung bình (Medium Close-Up / MCU)",
        "range": "Từ ngang ngực lên đỉnh đầu",
        "prompt": "medium close-up from chest up, strong facial expression with hand/prop action still visible",
        "film": "Avengers: Endgame",
    },
    "cu": {
        "vi": "Khung cảnh cận cảnh (Close-Up / CU)",
        "range": "Khuôn mặt chiếm khung, căn ngang tầm mắt",
        "prompt": "intimate close-up framed on face and eyes at eye-line, vivid micro-expressions and emotional shift",
        "film": "The Grand Budapest Hotel / Star Wars",
    },
    "ecu": {
        "vi": "Khung cảnh cực cận (Extreme Close-Up / ECU)",
        "range": "Đôi mắt, môi, bàn tay hoặc chi tiết đạo cụ siêu cận",
        "prompt": "extreme close-up macro shot tightly isolating eyes or critical hand/prop detail in motion",
        "film": "Kill Bill Vol. 1 / First Man",
    },
}

FRAMINGS: dict[str, dict[str, str]] = {
    "clean_single": {
        "vi": "Đơn lẻ sạch (Clean Single)",
        "prompt": "clean single framing isolating only one subject in frame, strong solitude",
        "film": "The Dark Knight / Blade Runner",
    },
    "dirty_single": {
        "vi": "Đơn lẻ lồng tiền cảnh (Dirty Single)",
        "prompt": "dirty single shot focused on primary subject with soft-blurred edge of second person in foreground",
        "film": "Minority Report / Parasite",
    },
    "two_shot": {
        "vi": "Bố cục 2 nhân vật (Two Shot)",
        "prompt": "two shot framing both characters clearly together to convey emotional bond or confrontation",
        "film": "Mulholland Drive / Minority Report",
    },
    "group_shot": {
        "vi": "Bố cục nhóm 3-4 người (Three/Four Shot)",
        "prompt": "cohesive multi-character group framing showing unified family/team blocking across frame",
        "film": "Parasite / The Matrix",
    },
    "crowd": {
        "vi": "Bố cục đám đông (Crowd Shot)",
        "prompt": "expansive crowd framing filled with dozens of figures emphasizing scale",
        "film": "Gone with the Wind",
    },
    "ots": {
        "vi": "Qua vai (Over-the-Shoulder / OTS)",
        "prompt": "over-the-shoulder (OTS) shot past listener's blurred shoulder directly onto speaker's face",
        "film": "The Silence of the Lambs / Parasite",
    },
    "pov": {
        "vi": "Góc nhìn thứ nhất (POV + Audio POV)",
        "prompt": "subjective first-person POV directly through the character's eyes with matching subjective native audio",
        "film": "Saving Private Ryan / Jaws / Moonlight",
    },
    "insert": {
        "vi": "Cảnh chèn đặc tả (Insert Shot)",
        "prompt": "purposeful narrative insert shot highlighting critical prop or hands conveying key plot information",
        "film": "The Grand Budapest Hotel",
    },
}

ANGLES: dict[str, dict[str, str]] = {
    "low": {
        "vi": "Góc máy thấp (Low Angle)",
        "prompt": "low-angle camera placed below eye line looking upward, imposing power and dominance",
        "film": "The Lion King / Django Unchained",
    },
    "high": {
        "vi": "Góc máy cao (High Angle)",
        "prompt": "high-angle camera looking downward onto subject, evoking vulnerability and powerlessness",
        "film": "The Avengers / Blade Runner 2049",
    },
    "overhead": {
        "vi": "Góc đỉnh đầu 90° (Overhead / Bird's-Eye)",
        "prompt": "90-degree overhead bird's-eye camera looking straight down, detached geometric isolation",
        "film": "The Master / Amelie",
    },
    "dutch": {
        "vi": "Góc nghiêng trục ngang (Dutch Angle)",
        "prompt": "subtle 12-degree Dutch angle tilted horizon conveying unease, conflict, and psychological instability",
        "film": "Do the Right Thing / Mission: Impossible",
    },
    "eye": {
        "vi": "Góc ngang tầm mắt (Eye Level)",
        "prompt": "neutral eye-level camera aligned directly with subject's gaze, authentic human connection",
        "film": "The Wolf of Wall Street / Dunkirk",
    },
    "shoulder": {
        "vi": "Góc ngang vai (Shoulder Level)",
        "prompt": "shoulder-level camera height gently below eye line, natural conversational or tender upward gaze",
        "film": "Goodfellas / Taxi Driver",
    },
    "hip": {
        "vi": "Góc ngang hông (Hip Level)",
        "prompt": "hip-level camera capturing waist and ready hands, tense Western-style standoff energy",
        "film": "The Good, the Bad and the Ugly",
    },
    "knee": {
        "vi": "Góc ngang gối (Knee Level)",
        "prompt": "knee-level tracking camera emphasizing stride, footsteps, and low environmental detail",
        "film": "Forrest Gump / Kill Bill Vol. 1",
    },
    "ground": {
        "vi": "Góc sát mặt đất (Ground Level)",
        "prompt": "ground-level camera gliding right along the floor surface, visceral motion and floor texture",
        "film": "The Shining / Inglourious Basterds",
    },
}

FOCUS_MODES: dict[str, dict[str, str]] = {
    "deep": {
        "vi": "Lấy nét sâu (Deep Focus)",
        "prompt": "deep focus 28mm f/11 cinematography keeping foreground, midground, and far background tack-sharp",
        "film": "Gravity / Atonement",
    },
    "shallow": {
        "vi": "Lấy nét nông + Bokeh (Shallow Focus)",
        "prompt": "shallow depth of field 50mm f/1.4 cinema prime, crisp subject eyes with creamy optical bokeh",
        "film": "Moonlight / The Grand Budapest Hotel",
    },
    "soft": {
        "vi": "Lấy nét mềm + Bloom (Soft Focus)",
        "prompt": "ethereal soft focus optical diffusion filter with gentle highlight bloom, nostalgic dreamlike texture",
        "film": "A.I. Artificial Intelligence / LOTR",
    },
    "rack": {
        "vi": "Chuyển nét động (Rack Focus)",
        "prompt": "decisive rack focus pull smoothly shifting sharpness from foreground to background reveal without cutting",
        "film": "The Host / Fight Club",
    },
    "split_diopter": {
        "vi": "Chia đôi tiêu cự (Split Diopter)",
        "prompt": "split-diopter lens framing extreme foreground and deep background both razor-sharp simultaneously, heightened thriller tension",
        "film": "The Hateful Eight / Cape Fear",
    },
    "tilt_shift": {
        "vi": "Thấu kính nghiêng (Tilt-Shift)",
        "prompt": "tilt-shift selective focal slice bending perspective for surreal disoriented or miniature perception",
        "film": "The Social Network / A Serious Man",
    },
}

COLOR_PALETTES: dict[str, dict[str, str]] = {
    "technicolor": {
        "vi": "Technicolor đa sắc xây thế giới (3-Strip Technicolor)",
        "prompt": "rich 3-strip Technicolor film palette with cohesive saturated jewel-toned art direction on 35mm stock",
        "film": "The Wizard of Oz / The Fall",
    },
    "selective_accent": {
        "vi": "Điểm nhấn đơn sắc (Selective Color Accent)",
        "prompt": "restrained desaturated slate environment punctuated by a single vivid focal accent color",
        "film": "The Red Shoes / Up",
    },
    "warm_cool_split": {
        "vi": "Tương phản Nóng – Lạnh (Warm vs. Cool Melodrama Split)",
        "prompt": "warm tungsten amber key light contrasting against cool teal-blue ambient shadows, lifted Kodak 2383 film floor",
        "film": "All That Heaven Allows / The Umbrellas of Cherbourg",
    },
    "geometric_blocking": {
        "vi": "Phân mảng màu hình học (Geometric Color Blocking)",
        "prompt": "clean editorial set with bold vertical color-blocked architectural planes framing subject motion",
        "film": "Funny Face / The Holy Mountain",
    },
    "chromatic_haze": {
        "vi": "Sương màu & Tán sắc ánh sáng (Atmospheric Chromatic Haze)",
        "prompt": "backlit silhouette against dense multicolor bokeh and luminous atmospheric haze with natural halation",
        "film": "Birdman / Dredd / Beyond the Black Rainbow",
    },
    "painterly": {
        "vi": "Hội họa Ấn tượng mềm mại (Painterly Impressionist)",
        "prompt": "impressionist Monet-inspired pastel daylight palette with painterly golden dusk softness and fine grain",
        "film": "Midnight in Paris / What Dreams May Come",
    },
}

PRESETS: dict[str, dict[str, str]] = {
    "villain_dominance": {
        "desc": "Phản diện / Mẹ chồng ác áp đảo uy quyền (kiểu Scar / K4)",
        "size": "mcu",
        "framing": "dirty_single",
        "angle": "low",
        "focus": "shallow",
        "color": "warm_cool_split",
    },
    "vulnerable_victim": {
        "desc": "Nhân vật bị oan / tổn thương nhỏ bé trước áp lực",
        "size": "cu",
        "framing": "clean_single",
        "angle": "high",
        "focus": "shallow",
        "color": "warm_cool_split",
    },
    "family_alienation": {
        "desc": "Bàn ăn gia đình rồi tách biệt cô độc (kiểu Godfather II)",
        "size": "master",
        "framing": "group_shot",
        "angle": "eye",
        "focus": "deep",
        "color": "warm_cool_split",
    },
    "confrontation_climax": {
        "desc": "Cao trào đối đầu / cãi vã bùng nổ (kiểu Do the Right Thing + Parasite)",
        "size": "mcu",
        "framing": "ots",
        "angle": "dutch",
        "focus": "rack",
        "color": "warm_cool_split",
    },
    "thriller_dual_reveal": {
        "desc": "Cảnh giật gân 2 tầng thông tin cùng lúc (kiểu Hateful Eight)",
        "size": "medium",
        "framing": "two_shot",
        "angle": "shoulder",
        "focus": "split_diopter",
        "color": "selective_accent",
    },
    "stalker_approach": {
        "desc": "Bám theo bước chân tiến tới bắt quả tang / hồi hộp (kiểu The Shining)",
        "size": "wide",
        "framing": "clean_single",
        "angle": "ground",
        "focus": "deep",
        "color": "warm_cool_split",
    },
    "dream_flashback": {
        "desc": "Hồi tưởng / giấc mơ / kỷ niệm ấm áp (kiểu A.I. / LOTR)",
        "size": "cu",
        "framing": "clean_single",
        "angle": "eye",
        "focus": "soft",
        "color": "painterly",
    },
    "product_hero_luxury": {
        "desc": "Đặc tả sản phẩm thật SKU_REF / AVPM / HTPM cao cấp",
        "size": "ecu",
        "framing": "insert",
        "angle": "eye",
        "focus": "shallow",
        "color": "selective_accent",
    },
    "candid_talking_direct": {
        "desc": "Nhân vật nhìn thẳng tâm sự khán giả / CTA hỏi khán giả & kêu gọi Follow kết phim K4",
        "size": "mcu",
        "framing": "clean_single",
        "angle": "eye",
        "focus": "shallow",
        "color": "painterly",
    },
}

ARC_PRESETS: dict[str, list[dict[str, str]]] = {
    "k4_10_angle_emotional_arc": [
        {"slot": "S01", "role": "Hitchcock Bomb Plant / Split-Diopter Fore+Back", "size": "ecu", "framing": "insert", "angle": "hip", "focus": "split_diopter", "color": "warm_cool_split", "lens": "35mm Split-Diopter"},
        {"slot": "S02", "role": "Steep Low-Angle -28° + 12° Dutch Dominance", "size": "mcu", "framing": "dirty_single", "angle": "dutch", "focus": "shallow", "color": "warm_cool_split", "lens": "28mm Low-Angle -28deg Dutch"},
        {"slot": "S03", "role": "Steep High-Angle +32° Vulnerable OTS CU", "size": "cu", "framing": "ots", "angle": "high", "focus": "shallow", "color": "warm_cool_split", "lens": "50mm f/1.8 High-Angle +32deg"},
        {"slot": "S04", "role": "Wong Kar-wai 135mm Extreme Eye/Face ECU (Silent)", "size": "ecu", "framing": "clean_single", "angle": "eye", "focus": "shallow", "color": "selective_accent", "lens": "135mm f/2.0 Venetian Light-Bars"},
        {"slot": "S05", "role": "75° Bird's-Eye Overhead Geometry (All Seated Cast Locked)", "size": "wide", "framing": "group_shot", "angle": "overhead", "focus": "deep", "color": "warm_cool_split", "lens": "28mm 75deg Overhead Top-Down"},
        {"slot": "S06", "role": "Through-Glass / Doorway Frame-within-Frame Interruption", "size": "medium", "framing": "dirty_single", "angle": "shoulder", "focus": "deep", "color": "warm_cool_split", "lens": "50mm Through-Glass Frame-in-Frame"},
        {"slot": "S07", "role": "90° First-Person Subjective POV Macro Hands", "size": "ecu", "framing": "pov", "angle": "overhead", "focus": "shallow", "color": "selective_accent", "lens": "35mm First-Person Subjective POV"},
        {"slot": "S08", "role": "135mm Chiaroscuro Half-Shadow Tight CU + 0.85s Silence Drop", "size": "cu", "framing": "clean_single", "angle": "low", "focus": "shallow", "color": "warm_cool_split", "lens": "135mm 8:1 Split Chiaroscuro"},
        {"slot": "S09", "role": "Single-Tear Profile ECU + Fore-to-Back Rack-Focus", "size": "ecu", "framing": "dirty_single", "angle": "shoulder", "focus": "rack", "color": "warm_cool_split", "lens": "85mm f/1.4 Rack-Focus"},
        {"slot": "S10", "role": "28mm Static Locked-Off Tripod Wide Master (0% Zoom, All Cast Visible)", "size": "master", "framing": "group_shot", "angle": "shoulder", "focus": "deep", "color": "painterly", "lens": "28mm Static Locked Tripod (zoom_crop=1.00)"},
        {"slot": "S11_CTA", "role": "Direct-to-Lens Intimate Audience Question & Follow CTA (X=540)", "size": "mcu", "framing": "clean_single", "angle": "eye", "focus": "shallow", "color": "painterly", "lens": "50mm f/1.8 Direct-to-Camera CTA"},
    ],
}


def compile_shot(
    size: str,
    framing: str,
    angle: str,
    focus: str,
    color: str,
    subject: str = "",
) -> dict[str, Any]:
    s = SHOT_SIZES[size]
    fr = FRAMINGS[framing]
    ang = ANGLES[angle]
    foc = FOCUS_MODES[focus]
    col = COLOR_PALETTES[color]

    prompt_parts = [
        s["prompt"],
        fr["prompt"],
        ang["prompt"],
        foc["prompt"],
        col["prompt"],
    ]
    if subject.strip():
        prompt_parts.insert(0, subject.strip())
    prompt_parts.append("35mm live-action cinema texture, natural skin pores, motivated lighting, no AI plastic look")

    return {
        "layers": {
            "1_shot_size": {"key": size, "vi": s["vi"], "range": s["range"], "ref": s["film"]},
            "2_framing": {"key": framing, "vi": fr["vi"], "ref": fr["film"]},
            "3_camera_angle": {"key": angle, "vi": ang["vi"], "ref": ang["film"]},
            "4_depth_of_field": {"key": focus, "vi": foc["vi"], "ref": foc["film"]},
            "5_color_palette": {"key": color, "vi": col["vi"], "ref": col["film"]},
        },
        "flow_model_guard": "Omni 1.1 Flash -> Omni 1.2 Flash (0% Veo)",
        "compiled_prompt": ", ".join(prompt_parts),
    }


def run_self_test() -> int:
    assert len(SHOT_SIZES) == 9
    assert len(FRAMINGS) == 8
    assert len(ANGLES) == 9
    assert len(FOCUS_MODES) == 6
    assert len(COLOR_PALETTES) == 6
    for pname, cfg in PRESETS.items():
        res = compile_shot(cfg["size"], cfg["framing"], cfg["angle"], cfg["focus"], cfg["color"], subject="Test character")
        assert "0% Veo" in res["flow_model_guard"]
        assert "veo" not in res["compiled_prompt"].lower()
        assert len(res["compiled_prompt"]) > 120, f"Prompt too short for {pname}"
    for aname, beats in ARC_PRESETS.items():
        assert len(beats) >= 10, f"Arc {aname} must have >=10 beats"
        for b in beats:
            r_b = compile_shot(b["size"], b["framing"], b["angle"], b["focus"], b["color"], subject=b["lens"])
            assert len(r_b["compiled_prompt"]) > 120
    print(f"SELF-TEST PASS: {len(PRESETS)} presets + {len(ARC_PRESETS)} emotional arcs x 5 cinema layers validated (9 sizes, 8 framings, 9 angles, 6 DoF, 6 color palettes).")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="Full Studio 5-Layer Cinema Grammar Planner (@augracenter4804)")
    ap.add_argument("--preset", choices=sorted(PRESETS.keys()), help="Chọn tình huống điện ảnh dựng sẵn")
    ap.add_argument("--arc-preset", choices=sorted(ARC_PRESETS.keys()), help="Xuất trọn bộ cung bậc 10+ góc quay cảm xúc điện ảnh")
    ap.add_argument("--size", choices=sorted(SHOT_SIZES.keys()), default="mcu")
    ap.add_argument("--framing", choices=sorted(FRAMINGS.keys()), default="clean_single")
    ap.add_argument("--angle", choices=sorted(ANGLES.keys()), default="eye")
    ap.add_argument("--focus", choices=sorted(FOCUS_MODES.keys()), default="shallow")
    ap.add_argument("--color", choices=sorted(COLOR_PALETTES.keys()), default="warm_cool_split")
    ap.add_argument("--subject", default="", help="Mô tả chủ thể / hành động (tiếng Anh hoặc Việt)")
    ap.add_argument("--list-presets", action="store_true", help="Liệt kê toàn bộ preset tình huống")
    ap.add_argument("--self-test", action="store_true", help="Chạy kiểm định tự động")
    args = ap.parse_args()

    if args.self_test:
        return run_self_test()

    if args.list_presets:
        for k, v in PRESETS.items():
            print(f"- {k:22s}: {v['desc']} [{v['size']} | {v['framing']} | {v['angle']} | {v['focus']} | {v['color']}]")
        return 0

    if args.arc_preset:
        arc_out = []
        for b in ARC_PRESETS[args.arc_preset]:
            c = compile_shot(b["size"], b["framing"], b["angle"], b["focus"], b["color"], subject=b["lens"])
            arc_out.append({"slot": b["slot"], "role": b["role"], "lens": b["lens"], **c})
        print(json.dumps({"arc_preset": args.arc_preset, "shots": arc_out}, ensure_ascii=False, indent=2))
        return 0

    if args.preset:
        p = PRESETS[args.preset]
        out = compile_shot(p["size"], p["framing"], p["angle"], p["focus"], p["color"], subject=args.subject)
        out["preset"] = args.preset
        out["preset_desc"] = p["desc"]
    else:
        out = compile_shot(args.size, args.framing, args.angle, args.focus, args.color, subject=args.subject)

    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
