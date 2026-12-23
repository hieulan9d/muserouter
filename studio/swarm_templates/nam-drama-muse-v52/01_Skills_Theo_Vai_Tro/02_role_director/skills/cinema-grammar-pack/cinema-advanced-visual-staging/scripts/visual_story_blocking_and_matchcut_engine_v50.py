#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
visual_story_blocking_and_matchcut_engine_v50.py — Engine Đạo Diễn Nâng Cao V50 (cinema-advanced-visual-staging)

Biên dịch 3 trụ cột Đạo diễn Thị giác Nâng cao cho Phim AI Flow Omni 1.1->1.2 (0% Veo, 0% BGM), Gemini Ultra & Quay thực tế:
  1. Bruce Block Visual Story Arc (7 Visual Components x Contrast/Affinity theo cường độ 1..10, phát hiện đường cong phẳng)
  2. Spielberg Oner & Kurosawa Blocking-in-Depth (8 chiêu đổi quyền lực không cắt + 5 hệ Thời tiết/Khí quyển như nhân vật)
  3. Park Chan-wook & Edgar Wright Match-Cut Choreography (8 hệ chuyển cảnh in-camera + khóa tọa độ Eye-Trace + Sonic Weld)
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8", errors="replace")


VERSION = "V50-VISUAL-STORY-BLOCKING-MATCHCUT-ENGINE"

BLOCKING_MOVES: dict[str, dict[str, Any]] = {
    "foreground_takeover": {
        "name_vi": "Chiếm Tiền Cảnh Đảo Quyền Lực (Foreground Takeover)",
        "master_ref": "Akira Kurosawa / Steven Spielberg",
        "best_duration_s": "8-12s (Flow Omni Cluster)",
        "power_shift": "Yếu thế/Hậu cảnh -> Áp đảo/Tiền cảnh không cần cắt cảnh",
        "prompt_directive": "unbroken single-take staging in depth: character starts smaller in midground, deliberately steps forward along Z-axis into tight foreground dominating two-thirds of frame while rival remains trapped behind in softer focus, no cut",
    },
    "height_inversion_standup": {
        "name_vi": "Đảo Chiều Cao Đứng Dậy (Height Inversion — High and Low)",
        "master_ref": "Akira Kurosawa (High and Low)",
        "best_duration_s": "8-10s",
        "power_shift": "Ngang hàng -> Bất ngờ áp chế bằng hình học chiều cao",
        "prompt_directive": "continuous eye-level two-shot seated at table; dominant character abruptly stands upright towering into upper frame as camera tilts subtly upward keeping seated target small in lower third, instant power inversion without cutting",
    },
    "background_looming_reveal": {
        "name_vi": "Bóng Hậu Cảnh Tiến Tới Trong Deep Focus (Dramatic Irony)",
        "master_ref": "Steven Spielberg / Bong Joon-ho",
        "best_duration_s": "8-14s",
        "power_shift": "An toàn giả tạo -> Bị phát hiện tại trận ngay cùng 1 khung",
        "prompt_directive": "deep focus f/5.6-f/8.0 Z-axis staging: foreground character acts covertly unaware while distant hallway door silently opens in sharp background revealing witness stepping into doorway shadow watching everything",
    },
    "threshold_doorway_crossing": {
        "name_vi": "Vượt Ngưỡng Kiến Trúc Chia Phe (Threshold Crossing)",
        "master_ref": "Bong Joon-ho (Parasite)",
        "best_duration_s": "6-10s",
        "power_shift": "Do dự ngoài lề -> Vượt lằn ranh đối chất trực diện",
        "prompt_directive": "architectural doorway frame divides warm lit room from cool shadowed corridor; character pauses one beat at threshold then steps deliberately across light boundary into rival territory, motivated slow push-in",
    },
    "spielberg_oner_pivot": {
        "name_vi": "Cú Máy Dài Xoay Trục Theo Di Chuyển (Spielberg Oner Pivot)",
        "master_ref": "Steven Spielberg",
        "best_duration_s": "10-15s (Flow Omni Cluster)",
        "power_shift": "Two-Shot -> Dirty Single -> Tight Close-Up bằng 1 cú trượt liền mạch",
        "prompt_directive": "fluid Spielberg oner motivated strictly by actor movement: camera starts in balanced two-shot, glides organically around actor walking toward window so foreground shoulder frames rival then settles into intimate close-up at window light",
    },
    "mirror_window_ghost_double": {
        "name_vi": "Nhân Bản Phản Chiếu Gương / Kính (Mirror Ghost Double)",
        "master_ref": "Park Chan-wook / Wong Kar-wai",
        "best_duration_s": "6-10s",
        "power_shift": "Vỏ bọc lạnh lùng <-> Nội tâm thật hoặc kẻ rình rập hiện qua phản chiếu",
        "prompt_directive": "foreground character faces mirror/glass window showing calm back posture while reflection exposes true trembling expression and secondary figure approaching in background doorway, dual perspective in one frame",
    },
    "multi_directional_kinetic": {
        "name_vi": "Chuyển Động Đa Chiều 3 Lớp (Kurosawa Kinetic Chaos)",
        "master_ref": "Akira Kurosawa (Seven Samurai)",
        "best_duration_s": "5-8s",
        "power_shift": "Hỗn loạn có trật tự hình học — giữ rõ địa lý hành động",
        "prompt_directive": "multi-directional kinetic blocking across three clear depth layers: foreground silhouettes rush left-to-right, hero surges forward along Z-axis with real physical momentum, background movement counters opposite direction with crisp spatial clarity",
    },
    "stillness_anchor_in_motion": {
        "name_vi": "Đứng Lặng Giữa Dòng Chuyển Động (Stillness Anchor)",
        "master_ref": "Wong Kar-wai / Christopher Nolan",
        "best_duration_s": "5-8s",
        "power_shift": "Cô lập tuyệt đối & hút 100% đồng cảm giữa đám đông/biến cố",
        "prompt_directive": "hero stands completely frozen at center-axis while passersby, traffic, or wind-blown rain rush past in blurred foreground and background streaks, isolating inner shock",
    },
}

WEATHER_CHARACTERS: dict[str, dict[str, str]] = {
    "heavy_rain_splash": {
        "name_vi": "Mưa Xối & Vũng Nước Bắn (Cản trở vật lý + Tuyệt vọng/Hành động)",
        "prompt_clause": "driving rain soaking hair and fabric with heavy physical drag, glistening wet pavement splashing sharply underfoot, crisp rain patter and splash foley",
    },
    "harsh_heat_sweat": {
        "name_vi": "Nắng Gắt & Mồ Hôi Bức Bối (Áp lực tra hỏi / Chột dạ)",
        "prompt_clause": "unforgiving high-contrast afternoon heat light carving hard shadows, subtle sheen of sweat along temple and collar, tense stifling stillness",
    },
    "volumetric_sunbeams": {
        "name_vi": "Luồng Nắng Cắt Bụi / Khói Bếp (Tách 3 lớp Spielberg · Sang/Đời thật)",
        "prompt_clause": "natural golden window sunbeams cutting diagonally through delicate kitchen steam and fine dust motes, carving luminous 3-layer spatial separation",
    },
    "sudden_wind_curtain": {
        "name_vi": "Gió Lùa Rèm Cửa / Tóc Bay (Điềm báo chuyển biến tâm lý)",
        "prompt_clause": "sudden cool draft billowing sheer curtains and lifting stray strands of hair right on the dramatic beat, subtle window rattle foley",
    },
    "practical_flicker_dusk": {
        "name_vi": "Chạng Vạng & Đèn Thực Dụng Nhấp Nháy (Bất an / Thriller / Lật mặt)",
        "prompt_clause": "blue-hour dusk outside contrasting with warm 3000K practical bulb casting dramatic chiaroscuro shadows on lifted #16151C floor, subtle electrical hum",
    },
}

LIGHTING_SCHEMES: dict[str, dict[str, Any]] = {
    "high_key_vietnamese_morning": {
        "name_vi": "High-Key Nắng Sáng Tự Nhiên (K4 Tươi Sáng / AVPM Chị Hằng)",
        "ratio": "2:1 (1 stop)",
        "kelvin": 5400,
        "genre_fit": ["k4_drama", "avpm_lifestyle", "htpm_tvc", "viral_commercial"],
        "prompt_clause": "2:1 low-contrast bright Vietnamese morning window daylight 5400K, clean luminous soft shadows, vivid natural eye catchlight, authentic skin pores, 0% artificial bling",
    },
    "book_light_soft_wrap": {
        "name_vi": "Book Light Soft Wrap (Roger Deakins — Bọc Mềm Da Thật)",
        "ratio": "2:1 (1 stop)",
        "kelvin": 5000,
        "genre_fit": ["avpm_lifestyle", "htpm_tvc", "k4_drama", "luxury_interior"],
        "prompt_clause": "Roger Deakins 2:1 large book-light bounce through silk diffusion wrapping softly around cheekbone with gentle shadow roll-off, natural real skin texture, Kodak 2383",
    },
    "rembrandt_45deg": {
        "name_vi": "Rembrandt 45° + Negative Fill (Tâm Lý Chiều Sâu)",
        "ratio": "4:1 (2 stops)",
        "kelvin": 4600,
        "genre_fit": ["k4_drama", "action_thriller", "luxury_interior"],
        "prompt_clause": "4:1 Rembrandt key light positioned 45 degrees side and 45 degrees above casting classic small light triangle on shadow cheek, black negative fill flag deepening shadow side cleanly on #16151C floor",
    },
    "dual_kelvin_warm_cool": {
        "name_vi": "Dual-Kelvin Ấm 3000K <-> Lạnh 6500K (Chia Phe Nội Tâm)",
        "ratio": "4:1 (2 stops)",
        "kelvin": 3200,
        "genre_fit": ["k4_drama", "action_thriller"],
        "prompt_clause": "4:1 dual-Kelvin motivated lighting: warm 3000K practical table lamp key on face contrasting against cool 6500K blue dusk window moonlight rim in background, natural color separation",
    },
    "deakins_practical_night": {
        "name_vi": "Deakins Practical-Only Night (Đèn Thực Dụng Thuần Túy)",
        "ratio": "6:1 (2.5 stops)",
        "kelvin": 3000,
        "genre_fit": ["action_thriller", "k4_drama"],
        "prompt_clause": "Roger Deakins motivated practical-only night interior 3000K tungsten pool from visible lamp/corridor light, heavy negative fill keeping shadows rich on lifted #16151C floor without artificial fill",
    },
    "split_half_face_90deg": {
        "name_vi": "Split Lighting 90° (Cắt Đôi Mặt — Hai Mặt / Lộ Âm Mưu)",
        "ratio": "8:1 (3 stops)",
        "kelvin": 4200,
        "genre_fit": ["action_thriller", "k4_drama"],
        "prompt_clause": "8:1 stark 90-degree side split lighting dividing face vertically down nose bridge—one half crisply lit, opposite half falling cleanly into lifted #16151C chiaroscuro shadow",
    },
    "gordon_willis_top_shadow": {
        "name_vi": "Gordon Willis Overhead Top-Shadow (The Godfather — Quyền Lực Bí Hiểm)",
        "ratio": "8:1 (3 stops)",
        "kelvin": 3400,
        "genre_fit": ["action_thriller", "k4_drama"],
        "prompt_clause": "Gordon Willis 8:1 motivated overhead top-down tungsten light sculpting cheekbones while partially shadowing eye sockets for chilling silent authority, lifted #16151C shadow floor",
    },
    "venetian_shadow_bars": {
        "name_vi": "Bóng Chấn Song Rèm Cửa (Giam Cầm Tâm Lý / Trinh Thám)",
        "ratio": "8:1 (3 stops)",
        "kelvin": 4800,
        "genre_fit": ["action_thriller", "k4_drama"],
        "prompt_clause": "8:1 hard directional sunlight slicing through slatted window blinds projecting crisp geometric shadow bars across character face and wall, psychological entrapment",
    },
    "backlight_silhouette_rim": {
        "name_vi": "Backlight Silhouette & Rim Light (Bi Tráng / Bí Ẩn / Lột Xác)",
        "ratio": "8:1 (3 stops)",
        "kelvin": 4500,
        "genre_fit": ["action_thriller", "k4_drama", "luxury_interior"],
        "prompt_clause": "8:1 dramatic motivated doorway/window backlight carving crisp hair and shoulder rim separation while keeping front silhouette atmospheric and grounded on #16151C floor",
    },
}

MATCH_CUT_RECIPES: dict[str, dict[str, Any]] = {
    "graphic_match": {
        "name_vi": "Graphic Match Cut (Khớp hình học & hình khối)",
        "master_ref": "Park Chan-wook / Stanley Kubrick",
        "eye_trace_rule": "Giữ cùng tâm hình học (X=540, Y=780 trên 9:16 hoặc trung tâm khung) và cùng đường kính tương đối giữa đuôi Clip A và đầu Clip B.",
        "sonic_weld": "Tiếng chuyển động mềm mượt nối liền nhịp (vòng xoáy nước -> tích tắc đồng hồ).",
        "end_a_tpl": "hold 1.2s tightening onto circular/geometric silhouette of {motif_a} locked precisely at screen anchor {anchor}, clean uninterrupted edges",
        "start_b_tpl": "open instantaneously on matching geometric contour and scale of {motif_b} at identical screen anchor {anchor} before smoothly pulling back to reveal new setting",
    },
    "action_match": {
        "name_vi": "Action Match Cut (Khớp nối động tác xuyên không gian)",
        "master_ref": "Edgar Wright / Joseph Mascelli",
        "eye_trace_rule": "Cắt đúng tại 45%-55% quãng đường động tác (đang đẩy cửa / đang hạ tách / đang xoay đầu) với cùng hướng chuyển động Left->Right.",
        "sonic_weld": "Đặt điểm va chạm Foley đúng frame 0ms của cú cắt (Synchresis) để đánh lừa não bộ liền mạch 100%.",
        "end_a_tpl": "capture first half of crisp kinetic action on {motif_a} moving steadily across anchor {anchor}, cut cleanly mid-motion at peak velocity",
        "start_b_tpl": "resume exact second half of matching motion vector on {motif_b} passing through anchor {anchor} in new space/time, seamless kinetic follow-through",
    },
    "eye_trace_lock": {
        "name_vi": "Eye-Trace Coordinate Lock (Khóa điểm nhìn chống giật mắt)",
        "master_ref": "Walter Murch / David Fincher",
        "eye_trace_rule": "Chủ thể hút mắt cuối Clip A dừng chính xác tại {anchor}; chủ thể quan trọng đầu Clip B xuất hiện đúng {anchor} ngay frame đầu.",
        "sonic_weld": "Room tone liên tục -34 dB kèm hơi thở/chuyển động nhẹ giữ mạch mượt.",
        "end_a_tpl": "end clip with clear focal point of {motif_a} resting steadily at coordinate {anchor} for 1.0s tail anchor",
        "start_b_tpl": "begin clip with primary focal detail of {motif_b} positioned identically at coordinate {anchor} so viewer gaze never jumps",
    },
    "reflective_time_slip": {
        "name_vi": "Reflective Mirror / Water Time-Slip (Trượt thời gian qua phản chiếu)",
        "master_ref": "Park Chan-wook (Decision to Leave)",
        "eye_trace_rule": "Đẩy chậm vào bề mặt gương/nước/kính rồi thoát ra từ bề mặt tương đương ở mốc thời gian khác.",
        "sonic_weld": "Âm thanh hiện trường mờ dần thành 1 tiếng nhỏ giọt/cạch gương rồi mở sang không gian âm thanh cảnh B.",
        "end_a_tpl": "slow motivated push-in onto clear reflection of {motif_a} across glass/mirror/water surface centered at {anchor}, crisp optical depth",
        "start_b_tpl": "seamless slow pull-out from matching reflective surface revealing {motif_b} in shifted timeline/emotional state at anchor {anchor}",
    },
    "foreground_wipe_whip": {
        "name_vi": "Foreground Wipe / Whip-Pan Invisible Cut (Quét tiền cảnh ẩn cú cắt)",
        "master_ref": "Edgar Wright / Steven Spielberg",
        "eye_trace_rule": "Vật tiền cảnh tối (cột, cánh cửa, bờ vai) quét kín 100% khung hình trong 4-6 frame theo đúng hướng trượt ngang.",
        "sonic_weld": "Micro cloth/air brush whoosh cực êm (-20 dB) đồng bộ chính xác khung che kín.",
        "end_a_tpl": "lateral tracking move on {motif_a} sweeping directly behind dark foreground pillar/doorframe that fills 100% of frame from right to left",
        "start_b_tpl": "continue identical right-to-left lateral glide emerging immediately from behind matching foreground pillar revealing {motif_b} in new location",
    },
    "sonic_match_bridge": {
        "name_vi": "Sonic Match Bridge (Cầu nối đồng âm hai thế giới)",
        "master_ref": "Edgar Wright / David Fincher",
        "eye_trace_rule": "Giữ cỡ cảnh tương đương (ECU -> ECU hoặc CU -> CU) khi âm thanh đồng tần số nối thẳng hai hành động.",
        "sonic_weld": "Khóa âm thanh đặc trưng đuôi Clip A (vd tiếng sôi/đập/chuông) biến hóa liền mạch thành âm thanh đầu Clip B.",
        "end_a_tpl": "tight shot on {motif_a} building toward a crisp resonant diegetic sound cue right before the cut, centered at {anchor}",
        "start_b_tpl": "cut precisely on acoustic peak into {motif_b} at {anchor} producing matching rhythmic diegetic sound in the next scene",
    },
    "scale_contrast_smash": {
        "name_vi": "Scale-Contrast Smash Cut (Cắt đập Vĩ mô <-> Cực cận)",
        "master_ref": "Christopher Nolan / Edgar Wright",
        "eye_trace_rule": "Tạo cú sốc nhận thức bằng độ tương phản cỡ cảnh tối đa (EWS tĩnh lặng -> ECU đột ngột).",
        "sonic_weld": "Khoảng lặng 0.45s cuối Clip A -> âm thanh Foley sắc nét bất ngờ ngay frame 0 của Clip B.",
        "end_a_tpl": "quiet expansive wide shot of {motif_a} holding still tension for 1.0s with minimal ambient hush",
        "start_b_tpl": "abrupt smash cut into visceral extreme close-up of {motif_b} centered at {anchor} with immediate sharp diegetic impact sound",
    },
    "prelapped_jl_cut": {
        "name_vi": "Pre-Lapped L/J-Cut Directing (Đạo diễn đuôi chờ gối âm)",
        "master_ref": "David Fincher / Kirk Baxter",
        "eye_trace_rule": "Ghi rõ 1.2s khoảng hành động không thoại ở đuôi A / đầu B để Editor gối âm J-Cut (-0.4s) hoặc L-Cut (+0.5s) mượt như rạp.",
        "sonic_weld": "J-Cut: tiếng cảnh B vào sớm -400ms; L-Cut: câu thoại cuối A vang đè +500ms trên biểu cảm câm đầu B.",
        "end_a_tpl": "hold 1.2s silent physical beat on {motif_a} at {anchor} with mouth closed, leaving clean visual runway for incoming audio J-cut",
        "start_b_tpl": "open with 1.2s attentive reaction beat on {motif_b} at {anchor} with room tone continuity receiving tail dialogue L-cut",
    },
}

ARC_PRESETS: dict[str, dict[str, Any]] = {
    "k4_family_betrayal": {
        "title": "K4 Drama Gia Đình — Bị Oan -> Rình Rập -> Bắt Quả Tang -> Hóa Giải",
        "beats": [
            {"beat": "B1_Setup", "label": "Mâm cơm tưởng yên ấm", "intensity": 3},
            {"beat": "B2_Inciting", "label": "Bị vu oan / gạt đồ bất ngờ", "intensity": 6},
            {"beat": "B3_Escalation", "label": "Âm thầm lần manh mối / rình qua khe cửa", "intensity": 8},
            {"beat": "B4_Climax", "label": "Đối chất lật tẩy tang vật trước cả nhà", "intensity": 10},
            {"beat": "B5_Resolution", "label": "Hóa giải & mở không gian thở", "intensity": 2},
        ],
    },
    "thriller_twist": {
        "title": "Action / Thriller Trailer — Bất An -> Truy Đuổi -> Twist Gương",
        "beats": [
            {"beat": "B1_Hook", "label": "Khoảng lặng bất thường trong hành lang tối", "intensity": 4},
            {"beat": "B2_Stalk", "label": "Phát hiện bóng người sau lưng trong gương", "intensity": 7},
            {"beat": "B3_Chase", "label": "Truy đuổi va chạm vật lý dưới mưa", "intensity": 9},
            {"beat": "B4_Silence_Twist", "label": "Câm lặng 0.55s -> Lộ danh tính thật", "intensity": 10},
        ],
    },
    "avpm_warm_trust": {
        "title": "AVPM Đời Thường (100% Chị Hằng + SKU_REF) — Nỗi Đau Nhẹ -> Thao Tác Pha -> Tỏa Sáng Tự Nhiên",
        "beats": [
            {"beat": "B1_Relatable", "label": "Buổi sáng vội vã / mệt mỏi đời thường", "intensity": 5},
            {"beat": "B2_Discovery", "label": "Chị Hằng mở hộp SKU_REF bên ánh nắng cửa sổ", "intensity": 4},
            {"beat": "B3_Craft_4Step", "label": "Cận macro 4 bước pha bột sóng sánh mịn mượt", "intensity": 7},
            {"beat": "B4_Warm_Payoff", "label": "Thưởng thức thư thái & Showcase Floating Bubbles X=540", "intensity": 3},
        ],
    },
}


def map_intensity_to_bruce_block(intensity: int) -> dict[str, str]:
    lvl = max(1, min(10, int(intensity)))
    if lvl <= 3:
        return {
            "polarity": "HIGH AFFINITY (Bình yên / Mở thở)",
            "space": "Deep open space (28-35mm), thoáng khí & rõ địa lý",
            "line": "Đường ngang & dọc cân bằng, ổn định (khung cửa, mặt bàn thẳng)",
            "shape": "Hình khối mềm, đường cong tự nhiên đồng nhất",
            "tone": "Low-to-medium contrast sáng trong tự nhiên, không bóng gắt",
            "color": "Analogous warm-neutral harmony, bão hòa dịu",
            "movement": "Tĩnh hoặc trượt chậm 1 hướng êm mượt",
            "rhythm": "Nhịp cắt khoan thai 2.4-3.5s/cảnh",
            "prompt_tokens": "visual affinity 28-35mm open deep space, balanced horizontal-vertical lines, soft natural low-contrast lighting, harmonious warm-neutral palette, calm unhurried motion",
        }
    if lvl <= 6:
        return {
            "polarity": "BALANCED SHIFT (Chuyển trạng thái / Nhen nhóm xung đột)",
            "space": "Limited Z-axis 3-layer depth (35-50mm), bắt đầu phân tách tiền-hậu cảnh",
            "line": "Xuất hiện đường dẫn chéo nhẹ (ánh mắt lệch trục / góc 3/4)",
            "shape": "Tương phản nhẹ giữa chủ thể và khung kiến trúc bao quanh",
            "tone": "Medium contrast với 1 nguồn sáng chính có động cơ + Negative Fill vừa",
            "color": "Nền trung tính hạ nhẹ bão hòa để làm nổi chủ thể/đạo cụ PR-* hoặc SKU_REF",
            "movement": "Di chuyển có chủ đích vào khung, slow push-in tiết chế",
            "rhythm": "Nhịp cắt chuẩn 1.8-2.4s/cảnh, chèn reaction 1.0s",
            "prompt_tokens": "moderate visual contrast 35-50mm 3-layer Z-depth, subtle diagonal leading lines, motivated directional side-light with gentle negative fill, controlled deliberate camera push-in",
        }
    if lvl <= 8:
        return {
            "polarity": "HIGH CONTRAST (Căng thẳng leo thang / Dồn ép)",
            "space": "Compressed telephoto space (75-85mm) hoặc Deep Focus lộ mối đe dọa hậu cảnh",
            "line": "Đường chéo mạnh, khung lồng khung (khe cửa/vai mờ), góc máy lệch quyền lực",
            "shape": "Hình khối góc cạnh/tam giác đè nén chủ thể",
            "tone": "High contrast Chiaroscuro, bóng sâu trên sàn Kodak Charcoal #16151C",
            "color": "Tương phản bổ túc nóng-lạnh (Teal/Cold shadow vs Amber/Red accent)",
            "movement": "Chuyển động đối nghịch hoặc đóng băng căng thẳng chuẩn bị bùng nổ",
            "rhythm": "Nhịp cắt tăng tốc 1.2-1.8s, tăng tỷ lệ CU/ECU",
            "prompt_tokens": "high visual contrast 75-85mm compressed space, strong diagonal framing and frame-within-frame tension, high-contrast chiaroscuro on lifted #16151C shadow floor, complementary cool-warm color contrast",
        }
    return {
        "polarity": "PEAK CONTRAST (Cao trào cực đại / Bẻ lái quyết định)",
        "space": "Extreme Flat Telephoto (85-135mm ECU) hoặc Scale Contrast Jump (WS <-> ECU)",
        "line": "Đường chéo cắt mạnh / trục đối đầu trực diện I-blocking không lối thoát",
        "shape": "Va chạm hình khối gắt, chủ thể bị ép sát mép hoặc chiếm trọn khung",
        "tone": "Maximum tonal contrast (highlight gắt phơi bày sự thật vs bóng sâu #16151C)",
        "color": "Điểm màu nóng/tang vật đơn độc bùng nổ trên nền khử bão hòa",
        "movement": "Đột ngột va chạm có quán tính mạnh -> đóng băng tuyệt đối 1.0s (Freeze Beat)",
        "rhythm": "Cắt dồn 0.7-1.2s rồi thả 1 cú tĩnh kéo dài 1.2s ngay khoảnh khắc đinh",
        "prompt_tokens": "peak visual contrast 85-100mm tight emotional frame, stark chiaroscuro key light revealing truth on lifted #16151C shadow floor, isolated focal accent color, decisive impact then 1.2s frozen tension hold",
    }


def compile_bruce_block_visual_arc(beats: list[dict[str, Any]], title: str = "Custom Visual Arc") -> dict[str, Any]:
    if not beats:
        raise ValueError("beats must be non-empty")
    intensities = [int(b["intensity"]) for b in beats]
    span = max(intensities) - min(intensities)
    peak = max(intensities)
    warnings: list[str] = []
    if span < 3:
        warnings.append(f"FLAT_VISUAL_ARC: Biên độ cường độ thị giác quá hẹp (min={min(intensities)}, max={peak}, span={span} < 3). Hãy kéo rõ tương phản Affinity đầu phim <-> Contrast cao trào!")
    if peak < 7:
        warnings.append(f"WEAK_CLIMAX_CONTRAST: Đỉnh cường độ chỉ đạt {peak}/10 (< 7). Cần tăng tương phản Tone/Space/Line ở cao trào.")

    compiled_beats = []
    for idx, b in enumerate(beats, 1):
        spec = map_intensity_to_bruce_block(b["intensity"])
        compiled_beats.append({
            "index": idx,
            "beat": b.get("beat", f"B{idx}"),
            "label": b.get("label", f"Beat {idx}"),
            "intensity_1_to_10": int(b["intensity"]),
            "bruce_block_7_components": spec,
        })

    return {
        "version": VERSION,
        "engine": "Bruce Block 7-Component Visual Story Arc",
        "title": title,
        "intensity_curve": intensities,
        "intensity_span": span,
        "peak_intensity": peak,
        "arc_health": "PASS_DYNAMIC_ARC" if not warnings else "NEEDS_MORE_CONTRAST_VARIATION",
        "warnings": warnings,
        "beats": compiled_beats,
    }


def compile_blocking_plan(move_key: str, weather_key: str | None, ratio: str, lighting_key: str | None = None) -> dict[str, Any]:
    if move_key not in BLOCKING_MOVES:
        raise ValueError(f"Unknown blocking move '{move_key}'")
    m = BLOCKING_MOVES[move_key]
    w = WEATHER_CHARACTERS.get(weather_key) if weather_key else None
    lt = LIGHTING_SCHEMES.get(lighting_key) if lighting_key else None
    ratio_clause = (
        "vertical 9:16 Z-axis depth staging, hero eyes Y=28%-44%, safe center X=540"
        if ratio == "9:16"
        else "cinematic 16:9 widescreen multi-plane depth staging"
    )
    prompt_parts = [m["prompt_directive"]]
    if lt:
        prompt_parts.append(lt["prompt_clause"])
    if w:
        prompt_parts.append(w["prompt_clause"])
    prompt_parts.append(f"{ratio_clause}, realistic natural foley audio only, no background music, 0% artificial bling")
    return {
        "version": VERSION,
        "engine": "Spielberg Oner, Kurosawa Blocking-in-Depth & Master DP Lighting",
        "move_key": move_key,
        "move_name": m["name_vi"],
        "master_ref": m["master_ref"],
        "best_duration_s": m["best_duration_s"],
        "power_shift": m["power_shift"],
        "weather_character": w["name_vi"] if w else "None",
        "lighting_scheme": f"{lt['name_vi']} [{lt['ratio']}, {lt['kelvin']}K]" if lt else "None",
        "model_route": "Google Flow Omni 1.1 Flash -> 1.2 Flash (Ultra-First, 0% Veo)",
        "compiled_ai_prompt": ", ".join(prompt_parts),
    }


def get_lighting_scheme(lighting_key: str) -> dict[str, Any]:
    if lighting_key not in LIGHTING_SCHEMES:
        raise ValueError(f"Unknown lighting scheme '{lighting_key}'. Choices: {', '.join(sorted(LIGHTING_SCHEMES))}")
    return {"version": VERSION, "scheme_key": lighting_key, **LIGHTING_SCHEMES[lighting_key]}


def compile_match_cut(
    cut_key: str,
    motif_a: str,
    motif_b: str,
    ratio: str,
    anchor: str | None = None,
) -> dict[str, Any]:
    if cut_key not in MATCH_CUT_RECIPES:
        raise ValueError(f"Unknown match cut '{cut_key}'")
    rcp = MATCH_CUT_RECIPES[cut_key]
    anc = anchor or ("X=540, Y=760 (center upper-mid 9:16)" if ratio == "9:16" else "center screen (50%, 45% 16:9)")
    end_a = rcp["end_a_tpl"].format(motif_a=motif_a, anchor=anc)
    start_b = rcp["start_b_tpl"].format(motif_b=motif_b, anchor=anc)
    tail_guard = "natural diegetic foley only, no background music, Kodak 2383 lifted #16151C shadow floor"
    return {
        "version": VERSION,
        "engine": "Mascelli / Park Chan-wook / Edgar Wright Match-Cut Choreography",
        "cut_key": cut_key,
        "cut_name": rcp["name_vi"],
        "master_ref": rcp["master_ref"],
        "aspect_ratio": ratio,
        "eye_trace_anchor": anc,
        "eye_trace_rule": rcp["eye_trace_rule"].format(anchor=anc),
        "sonic_weld": rcp["sonic_weld"],
        "clip_a_tail_prompt": f"{end_a}, {tail_guard}",
        "clip_b_head_prompt": f"{start_b}, {tail_guard}",
        "model_route": "Google Flow Omni 1.1 Flash -> 1.2 Flash (Ultra-First, 0% Veo)",
    }


def run_self_test() -> int:
    # 1. All arc presets validate dynamic visual curve
    for k, p in ARC_PRESETS.items():
        arc = compile_bruce_block_visual_arc(p["beats"], p["title"])
        assert arc["arc_health"] == "PASS_DYNAMIC_ARC", f"{k} failed arc health: {arc['warnings']}"
        assert len(arc["beats"]) == len(p["beats"])

    # 2. Flat visual arc must trigger warning
    flat = compile_bruce_block_visual_arc([
        {"beat": "B1", "intensity": 5},
        {"beat": "B2", "intensity": 5},
        {"beat": "B3", "intensity": 6},
    ])
    assert flat["arc_health"] != "PASS_DYNAMIC_ARC" and len(flat["warnings"]) >= 2

    # 3. All 8 blocking moves x weather x 9 DP lighting schemes compile cleanly with 0% Veo and 0% BGM
    assert len(BLOCKING_MOVES) == 8
    assert len(WEATHER_CHARACTERS) == 5
    assert len(LIGHTING_SCHEMES) == 9
    for mk in BLOCKING_MOVES:
        bp = compile_blocking_plan(mk, "volumetric_sunbeams", "9:16", "rembrandt_45deg")
        low = bp["compiled_ai_prompt"].lower()
        assert "veo" not in low and "no background music" in low and "x=540" in low and "rembrandt" in low
    for lk in LIGHTING_SCHEMES:
        lt = get_lighting_scheme(lk)
        assert lt["kelvin"] >= 2800 and "veo" not in lt["prompt_clause"].lower()

    # 4. All 8 match-cut recipes compile Clip A tail + Clip B head with eye-trace anchor
    assert len(MATCH_CUT_RECIPES) == 8
    for ck in MATCH_CUT_RECIPES:
        mc = compile_match_cut(ck, "vòng xoáy ly sữa", "mặt đồng hồ", "9:16")
        assert "no background music" in mc["clip_a_tail_prompt"].lower()
        assert "no background music" in mc["clip_b_head_prompt"].lower()
        assert "540" in mc["eye_trace_anchor"]

    print(
        f"SELF-TEST PASS: {len(ARC_PRESETS)} visual arcs (incl. flat-arc guard), "
        f"{len(BLOCKING_MOVES)} Spielberg/Kurosawa blocking moves, {len(WEATHER_CHARACTERS)} weather actors, "
        f"{len(LIGHTING_SCHEMES)} DP lighting plots, and {len(MATCH_CUT_RECIPES)} Park/Wright match-cuts validated (0% Veo, 0% BGM)."
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="V50 Advanced Visual Staging: Bruce Block Arc, Spielberg/Kurosawa Blocking, DP Lighting & Match-Cut Engine")
    ap.add_argument("--list-all", action="store_true", help="Liệt kê tất cả presets, blocking moves, weather, lighting & match cuts")
    ap.add_argument("--arc-preset", choices=sorted(ARC_PRESETS.keys()), default=None)
    ap.add_argument("--blocking-move", choices=sorted(BLOCKING_MOVES.keys()), default=None)
    ap.add_argument("--weather", choices=sorted(WEATHER_CHARACTERS.keys()), default=None)
    ap.add_argument("--lighting-scheme", choices=sorted(LIGHTING_SCHEMES.keys()), default=None)
    ap.add_argument("--match-cut", choices=sorted(MATCH_CUT_RECIPES.keys()), default=None)
    ap.add_argument("--motif-a", default="chủ thể cuối cảnh A")
    ap.add_argument("--motif-b", default="chủ thể đầu cảnh B")
    ap.add_argument("--ratio", choices=["9:16", "16:9"], default="9:16")
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args(argv)

    if args.self_test:
        return run_self_test()
    if args.list_all:
        print(json.dumps({
            "arc_presets": {k: v["title"] for k, v in ARC_PRESETS.items()},
            "blocking_moves": {k: v["name_vi"] for k, v in BLOCKING_MOVES.items()},
            "weather_characters": {k: v["name_vi"] for k, v in WEATHER_CHARACTERS.items()},
            "lighting_schemes": {k: f"{v['name_vi']} [{v['ratio']}]" for k, v in LIGHTING_SCHEMES.items()},
            "match_cuts": {k: v["name_vi"] for k, v in MATCH_CUT_RECIPES.items()},
        }, ensure_ascii=False, indent=2))
        return 0

    out: dict[str, Any] = {}
    if args.arc_preset:
        p = ARC_PRESETS[args.arc_preset]
        out["visual_arc"] = compile_bruce_block_visual_arc(p["beats"], p["title"])
    if args.blocking_move:
        out["blocking_plan"] = compile_blocking_plan(args.blocking_move, args.weather, args.ratio, args.lighting_scheme)
    elif args.lighting_scheme:
        out["lighting_plan"] = get_lighting_scheme(args.lighting_scheme)
    if args.match_cut:
        out["match_cut_plan"] = compile_match_cut(args.match_cut, args.motif_a, args.motif_b, args.ratio)
    if not out:
        p = ARC_PRESETS["k4_family_betrayal"]
        out["visual_arc"] = compile_bruce_block_visual_arc(p["beats"], p["title"])
        out["blocking_plan"] = compile_blocking_plan("background_looming_reveal", "volumetric_sunbeams", args.ratio, "rembrandt_45deg")
        out["match_cut_plan"] = compile_match_cut("graphic_match", args.motif_a, args.motif_b, args.ratio)

    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
