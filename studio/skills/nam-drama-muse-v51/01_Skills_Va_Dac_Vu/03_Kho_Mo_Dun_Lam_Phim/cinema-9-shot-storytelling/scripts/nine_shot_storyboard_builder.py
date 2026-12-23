#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
nine_shot_storyboard_builder.py — Trình Biên Dịch Công Thức 9 Shot Quay - 1 Câu Chuyện (2+2+2+2+1)

Chuẩn hóa từ Trần Mạnh Cường (Làm Phim Nghiệp Dư — jStDS4iVEkk) cho Full Studio:
  - Lưới Storyboard 3x3 (5 nhóm: x2 Establishing, x2 Wide, x2 Medium, x2 Close-Up, x1 Unique Perspective)
  - Hỗ trợ cả bản Đầy đủ (9 shot) & bản Rút gọn Reels/TikTok (6 shot, --cutdown)
  - Tự sinh prompt quay thật & prompt AI Video sạch cho Google Flow (Omni 1.1 Flash -> 1.2 Flash, 0% Veo, 0% BGM)
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")


GRID_SLOTS: list[dict[str, Any]] = [
    {"slot": 1, "grid_pos": "R1C1", "color": "green", "group": "establishing", "group_vi": "Cảnh giới thiệu (Establishing #1)", "question": "Cảnh gì? Ở đâu? (Không gian tổng thể)", "keep_in_cutdown": True},
    {"slot": 2, "grid_pos": "R1C2", "color": "green", "group": "establishing", "group_vi": "Cảnh giới thiệu (Establishing #2)", "question": "Không khí / thời điểm / góc kiến trúc phụ", "keep_in_cutdown": False},
    {"slot": 3, "grid_pos": "R1C3", "color": "yellow", "group": "wide", "group_vi": "Cảnh toàn / rộng (Wide #1)", "question": "Cảnh + Nhân vật bước vào khung (In-frame)", "keep_in_cutdown": True},
    {"slot": 4, "grid_pos": "R2C1", "color": "yellow", "group": "wide", "group_vi": "Cảnh toàn / rộng (Wide #2)", "question": "Cảnh + Nhân vật di chuyển (Tracking)", "keep_in_cutdown": False},
    {"slot": 5, "grid_pos": "R2C2", "color": "orange", "group": "medium", "group_vi": "Cảnh trung (Medium #1)", "question": "Nhân vật + Hành động chính mở đầu", "keep_in_cutdown": True},
    {"slot": 6, "grid_pos": "R2C3", "color": "orange", "group": "medium", "group_vi": "Cảnh trung (Medium #2)", "question": "Nhân vật + Hành động tiếp nối / tương tác", "keep_in_cutdown": False},
    {"slot": 7, "grid_pos": "R3C1", "color": "blue", "group": "closeup", "group_vi": "Cảnh cận / đặc tả (Close-Up #1)", "question": "Câu văn chi tiết #1 (bàn tay / chất liệu)", "keep_in_cutdown": True},
    {"slot": 8, "grid_pos": "R3C2", "color": "blue", "group": "closeup", "group_vi": "Cảnh cận / đặc tả (Close-Up #2)", "question": "Câu văn chi tiết #2 (trạng thái / kết quả)", "keep_in_cutdown": True},
    {"slot": 9, "grid_pos": "R3C3", "color": "magenta", "group": "unique", "group_vi": "Góc quay đặc biệt (Unique Perspective — WOW)", "question": "Quy tắc 30s: 1 góc nhìn độc đáo gây bất ngờ", "keep_in_cutdown": True},
]

UNIQUE_CATALOG: dict[str, str] = {
    "inside_object_pov": "Góc POV từ bên trong vật thể (lều, ba lô, hộp quà, tủ bếp, lò nướng, băng chuyền) nhìn ra khi nắp/cửa/khóa kéo mở đón ánh sáng",
    "extreme_surface": "Góc máy siêu thấp sát mặt đất/mặt bàn/dưới gầm xe để chủ thể hoặc bánh xe lướt thẳng qua trên ống kính",
    "specialty_optics": "Ống kính Tilt-Shift (mô hình thu nhỏ), mắt cá Fisheye / Action cam 360° gắn tay lái, hoặc nhúng máy bán phần dưới mặt nước",
    "kinetic_spin_match": "Góc Top-Down xoay tròn 360° theo đĩa/ly trung tâm hoặc Whip-Pan Match Cut nối cảnh mượt",
}

PRESETS: dict[str, dict[str, Any]] = {
    "travel_vlog": {
        "title": "Vlog Khám Phá / Cắm Trại Suối Rừng (Chuẩn Video Gốc)",
        "use_case": "Cinematic Montage / B-Roll Vlog",
        "model_route": "Google Flow (Omni 1.1 Flash -> 1.2 Flash, 0% Veo) hoặc quay thực tế Action Cam + Flycam",
        "shots": [
            ("Flycam cao bao quát thác nước & rừng xanh mướt, không có người", "sweeping high aerial establishing shot over lush green jungle canopy and waterfall, morning mist, no people, crisp ambient water roar"),
            ("Góc rộng tĩnh mặt suối trong và tán cây nắng xiên", "static wide establishing shot of clear forest stream with dappled golden sunlight on rocks, no people, rustling leaves and water sound"),
            ("Flycam hạ thấp bắt nhân vật chạy xe/đi bộ tiến vào khung hình dọc bờ suối", "low aerial wide shot tracking a traveler walking into frame along mossy forest trail beside stream, vast nature scale"),
            ("Góc rộng ngang nhân vật dừng chân bên thác nước & dựng lều", "wide shot showing traveler setting up camping tent beside boulders with towering waterfall in background, natural daylight"),
            ("Cảnh trung nhân vật mở ba lô rút cần câu / chuẩn bị đồ nghề", "medium shot waist-up of traveler unzipping backpack and assembling fishing rod calmly, natural candid posture, 35mm lens"),
            ("Cảnh trung nhân vật lội suối quăng cần / vục nước suối", "medium shot of traveler wading knee-deep in clear river casting fishing line, focused body language, natural water splashes"),
            ("Cảnh cận đôi ủng giẫm lên nền rêu có bướm bay quanh", "tight close-up shot of waterproof boots stepping onto mossy pebbles with tiny yellow butterflies fluttering up, shallow depth of field"),
            ("Cảnh cận macro chú cá nhỏ nằm gọn trong lòng bàn tay ướt / châu chấu trên lá", "macro close-up shot of wet cupped hands gently holding a tiny gleaming river fish with water droplets, natural daylight"),
            ("Góc đặc biệt: từ bên trong lều nhìn ra lúc kéo khóa mở hoặc nhúng máy thẳng xuống lòng suối", "unique perspective POV from inside camping tent looking out as hands unzip the tent flap revealing bright forest waterfall, crisp zipper foley"),
        ],
    },
    "liziqi_montage": {
        "title": "Chuỗi Montage Đời Thường Tĩnh Lặng (Phong Cách Lý Tử Thất)",
        "use_case": "Standalone Cinematic Montage (Không cần lời thoại)",
        "model_route": "Google Flow (Omni 1.1 Flash -> 1.2 Flash, 0% Veo) / Gemini Ultra",
        "shots": [
            ("Núi non sương sớm bao phủ mái ngói làng quê yên bình", "serene wide establishing shot of misty blue mountains and traditional tiled rooftops at dawn, wisps of hearth smoke, no people"),
            ("Khu vườn rau xanh đẫm sương dưới ánh nắng đầu ngày", "static establishing shot of dew-covered terraced vegetable garden bathed in soft golden sunrise light, birdsong ambiance"),
            ("Nhân vật bước ra sân gỗ / dắt thú nhỏ đi qua khu rừng trúc", "wide shot of artisan walking calmly through misty bamboo forest courtyard carrying woven basket, poetic natural scale"),
            ("Cảnh toàn sân bếp ngoài trời với nhân vật nhóm lửa cạnh hiên nhà", "wide shot of courtyard outdoor kitchen as artisan tends glowing wood stove under eaves, rising gentle smoke"),
            ("Cảnh trung nhân vật ngồi đan tre / sàng hạt bằng tay điêu luyện", "medium shot of artisan seated at rustic wooden table skillfully weaving bamboo strips, soft window side-light, calm rhythm"),
            ("Cảnh trung nhân vật nặn bánh / đảo nguyên liệu trên chảo gang", "medium shot waist-up of artisan rolling dough and cooking on cast-iron skillet over wood fire, authentic rustic steam"),
            ("Cảnh cận bàn tay bọc nhân bánh & tô bột mịn rơi nhẹ", "close-up shot of flour-dusted hands gently folding handmade pastry beside ceramic bowl, crisp tactile sound, f/2.0 shallow bokeh"),
            ("Cảnh cận miếng thịt/bánh xèo vàng rụm bốc khói trên chảo", "extreme close-up macro shot of golden-crisp traditional flatbread sizzling on oiled pan with rising steam, appetizing natural lighting"),
            ("Góc đặc biệt: máy đặt từ trong tủ gỗ/nồi hấp nhìn ra lúc nắp mở tràn làn khói thơm", "unique perspective shot from inside rustic wooden pantry looking out as artisan opens lattice door revealing smiling face in warm sunlight"),
        ],
    },
    "avpm_chi_hang": {
        "title": "An Vượng Pharma — 9 Shot Đời Thường Mẫu Chị Hằng + SKU_REF",
        "use_case": "B-Roll TVC / Video Đại Lý AVPM (100% Chị Hằng · 0% Chị Hậu · 0% Bling)",
        "model_route": "Gemini Web Ultra-First (10s/15s) -> Google Flow Omni 1.1/1.2 (truyền CHI_HANG_ANH_THAT_GOC.png + SP_*_CUTOUT.png)",
        "guardrails": [
            "100% duy nhất mẫu Chị Hằng (0% Chị Hậu, 0% mẫu lạ)",
            "Truyền SKU_REF (SP_*_CUTOUT.png) xuyên suốt bàn trà, mở hộp & 4 bước pha bột",
            "Góc nghiêng 3/4 candid đời thường, ánh sáng cửa sổ tự nhiên, 0% Bling/kim tuyến",
            "Voiceover liền mạch nguyên câu; CTA đại lý xưng 'mình'; đồ họa/sub căn tâm X=540",
        ],
        "shots": [
            ("Ánh nắng sáng chiếu xiên góc bếp gỗ sạch ấm áp, chưa có người", "warm morning establishing shot of tidy sunlit Vietnamese home kitchen counter with ceramic mug and gentle window shadows, no people"),
            ("Góc phòng khách thoáng sáng với bàn trà gỗ chuẩn bị đón ngày mới", "clean establishing shot of airy modern living room tea table bathed in natural window daylight, calm authentic atmosphere"),
            ("Chị Hằng bước tự nhiên vào bếp từ mép khung hình (in-frame)", "candid wide shot of Vietnamese woman Chi Hang walking naturally into sunlit kitchen in relaxed homewear, 35mm natural light, real skin texture"),
            ("Cảnh toàn Chị Hằng đặt hộp sản phẩm An Vượng (SKU_REF) và ly thủy tinh lên bàn", "wide shot of Chi Hang placing authentic An Vuong product box (SKU_REF) beside clear glass and warm carafe on wooden counter, natural morning light"),
            ("Cảnh trung góc nghiêng 3/4 Chị Hằng mở hộp lấy gói bột, cười dịu tự nhiên", "candid medium shot 3/4 angle of Chi Hang opening An Vuong box and taking out sachet with warm authentic expression, 50mm f/1.8 soft bokeh, no direct camera stare"),
            ("Cảnh trung góc nghiêng 3/4 Chị Hằng khuấy đều ly sữa và nâng ly thưởng thức", "candid medium shot 3/4 angle of Chi Hang stirring nutrition drink in glass with product box visible nearby, warm genuine smile, natural daylight"),
            ("Cảnh cận đôi tay xé gói bột & đổ bột mịn vào ly thủy tinh bên cạnh hộp SKU_REF", "close-up shot of hands tearing sachet and pouring fine creamy powder into clear glass with An Vuong product box sharply recognizable beside it, crisp foil tear foley"),
            ("Cảnh cận dòng nước ấm rót vào ly & thìa khuấy tan sóng sánh mịn mượt", "close-up macro shot of warm water pouring into glass and stainless spoon stirring smooth golden-creamy texture with gentle steam, authentic product box in soft mid-ground"),
            ("Góc đặc biệt: máy đặt bên trong tủ bếp / hộp quà nhìn lên gương mặt rạng rỡ của Chị Hằng khi mở ra", "unique perspective POV from inside clean kitchen cabinet looking out as Chi Hang opens cabinet door and reaches for An Vuong product box with gentle natural morning smile"),
        ],
    },
    "fnb_culinary": {
        "title": "TVC Ẩm Thực / F&B Macro — 9 Shot Đánh Thức Vị Giác",
        "use_case": "TVC Quán Ăn / Cafe / Đồ Uống / Brand Montage",
        "model_route": "Google Flow (Omni 1.1 Flash -> 1.2 Flash, 0% Veo) + Native Foley Audio",
        "shots": [
            ("Mặt tiền quán hoặc quầy bar ngập nắng sớm / ánh đèn vàng tối ấm", "establishing shot of cozy artisan cafe storefront with warm golden interior glow and soft morning street ambiance, no people"),
            ("Bàn gỗ trưng bày nguyên liệu tươi rói dưới luồng sáng xiên cửa sổ", "establishing table-level shot of fresh culinary ingredients neatly arranged on dark wood counter with sunlit dust motes"),
            ("Đầu bếp/barista bước vào sau quầy bắt đầu ca chế biến", "wide shot of barista walking into frame behind espresso bar switching on machine with soft steam rising, authentic cafe depth"),
            ("Góc rộng thực khách ngồi trò chuyện ấm cúng quanh bàn ăn", "wide shot of warm dining space showing chef plating dish at open counter while cozy ambiance glows in background"),
            ("Cảnh trung barista/đầu bếp thao tác rót chiết xuất / áp chảo dứt khoát", "medium shot 3/4 angle of chef searing dish over lively flame with practiced wrist motion, 50mm lens, rich motivated lighting"),
            ("Cảnh trung đầu bếp rưới nước sốt và hoàn thiện đĩa món ăn", "medium shot waist-up of chef gently garnishing plated dish with tweezers, focused craftsmanship, natural kitchen sounds"),
            ("Cảnh cận cực đại dòng cà phê/sốt sánh đặc đổ chậm & bọt crema mịn", "extreme close-up macro shot of velvety espresso crema pouring slowly into clear glass swirling with ice cubes, crisp liquid foley"),
            ("Cảnh cận dao cắt xuyên lớp vỏ giòn rụm lộ phần nhân mềm bốc khói", "macro close-up shot of knife slicing cleanly through crispy golden crust revealing steaming tender center, shallow f/2.0 DOF"),
            ("Góc đặc biệt: góc Top-Down xoay tròn 360° theo đĩa món ăn hoặc POV từ trong tủ lạnh/lò nướng nhìn ra", "unique perspective overhead 360-degree rotating shot locked onto center of signature dish as hands place garnish, seamless kinetic spin"),
        ],
    },
    "resort_hospitality": {
        "title": "TVC Resort / Khách Sạn / BĐS Nghỉ Dưỡng — 9 Shot Trải Nghiệm",
        "use_case": "TVC Du Lịch / Khách Sạn / BĐS Cao Cấp",
        "model_route": "Google Flow (Omni 1.1 Flash -> 1.2 Flash, 0% Veo)",
        "shots": [
            ("Flycam cao toàn cảnh khu resort ôm bờ biển / thung lũng lúc bình minh", "sweeping aerial establishing shot of luxury beachfront resort nestled between emerald hills and turquoise sea at golden sunrise, no people"),
            ("Cảnh giới thiệu kiến trúc hồ bơi vô cực phản chiếu mây trời yên tĩnh", "architectural establishing shot of mirror-still infinity pool reflecting dawn sky framed by tropical palms, gentle wave ambiance"),
            ("Cảnh toàn du khách bước qua sảnh gỗ đón gió biển (in-frame)", "wide shot of guest walking gracefully into frame across airy open-air timber lobby toward ocean horizon, natural sunlight"),
            ("Tracking theo du khách dạo bước dọc lối đi vườn nhiệt đới ra hồ bơi", "smooth tracking wide shot following guest strolling along sunlit stone pathway lined with frangipani trees toward infinity pool"),
            ("Cảnh trung du khách kéo rèm ban công đón nắng và hít thở không khí biển", "medium shot of guest drawing sheer linen curtains open on ocean-view balcony, warm morning breeze billowing fabric"),
            ("Cảnh trung du khách thư thả thưởng trà bên bàn gỗ nhìn ra vịnh", "medium shot 3/4 angle of guest sipping morning tea on terrace lounge chair with serene sea backdrop, soft cinematic bokeh"),
            ("Cảnh cận bàn tay lướt nhẹ trên mặt nước hồ bơi gợn sóng ánh nắng", "close-up shot of fingertips skimming shimmering sunlit infinity pool water creating delicate ripples, soothing water foley"),
            ("Cảnh cận giọt sương trên ly nước mát & chất liệu vải lanh / gỗ tự nhiên", "macro close-up shot of chilled welcome drink beading with condensation on natural travertine table beside woven linen detail"),
            ("Góc đặc biệt: hiệu ứng Tilt-Shift thu nhỏ toàn khu resort hoặc góc bán phần dưới mặt nước hồ bơi", "unique perspective half-submerged split-level shot right on the infinity pool waterline showing sparkling underwater light and palm skyline above"),
        ],
    },
    "interior_architecture": {
        "title": "MS Nội Thất / Kiến Trúc Cao Cấp — 9 Shot Không Gian Sống",
        "use_case": "Video Bàn Giao Công Trình / Showroom Nội Thất",
        "model_route": "Google Flow (Omni 1.1 Flash -> 1.2 Flash, 0% Veo) / Quay Gimbal 16-35mm + 50mm",
        "shots": [
            ("Mặt đứng công trình / toàn cảnh phòng khách tràn sáng tự nhiên, chưa có người", "architectural establishing shot of minimalist luxury living room with floor-to-ceiling sunlight, clean vertical lines, no people"),
            ("Góc đối xứng trục không gian bếp - bàn ăn đá tự nhiên ấm áp", "symmetrical establishing shot of open kitchen island in honed marble and warm oak cabinetry under recessed architectural lighting"),
            ("Gia chủ bước vào không gian phòng khách từ sảnh đón", "wide architectural shot as homeowner walks naturally into sunlit living room across warm herringbone wood floor"),
            ("Cảnh rộng gia chủ di chuyển từ sofa sang bàn đảo bếp kết nối không gian", "smooth dolly wide shot following homeowner walking from curved linen sofa to marble kitchen island, showing spacious layout"),
            ("Cảnh trung gia chủ chạm tay cảm nhận bề mặt gỗ óc chó / mở hệ tủ thông minh", "medium shot of homeowner gently gliding hand along fluted walnut cabinetry and opening concealed soft-close door"),
            ("Cảnh trung gia chủ pha trà & đặt tách lên bàn đá phòng khách", "medium shot 3/4 angle of homeowner pouring hot tea onto travertine coffee table, serene lived-in luxury"),
            ("Cảnh cận macro đường vân đá tự nhiên, nẹp đồng xước và ánh đèn LED hắt khe", "macro close-up slow glide across honed marble veining, brushed brass trim, and warm recessed architectural LED strip"),
            ("Cảnh cận chất liệu vải bouclé sofa & công tắc cảm ứng bật sáng dịu", "close-up shot of fingers pressing minimalist matte brass dimmer switch as warm cove light softly illuminates textured plaster wall"),
            ("Góc đặc biệt: máy trượt sát mặt bàn đá phản chiếu trần kiến trúc hoặc POV từ trong hộc tủ đèn cảm biến mở ra", "unique perspective ultra-low surface glide skimming millimeters above polished marble countertop reflecting warm architectural ceiling lights"),
        ],
    },
    "talking_head_broll": {
        "title": "B-Roll Minh Họa Cho Video Ngồi Bàn Tư Vấn / Review (A-Roll + 9-Shot B-Roll)",
        "use_case": "B-Roll Layer Cho Talking-Head (0% BGM khi ghép Ngồi Bàn V5)",
        "model_route": "Gemini Web Ultra-First -> Google Flow Omni 1.1/1.2 (0% Veo, tách thẻ B-Roll sau vai z-index < 20)",
        "shots": [
            ("Bối cảnh không gian làm việc / phòng khám / văn phòng chuẩn chuyên gia", "clean establishing shot of modern bright consultation studio desk with neat bookshelves and daylight window, no people"),
            ("Góc rộng ngoại cảnh đô thị / tòa nhà hiện đại xác lập bối cảnh ngành nghề", "crisp wide establishing shot of modern city skyline in clear daylight symbolizing professional scale, clean composition"),
            ("Chuyên gia bước tới bàn làm việc mở laptop / sắp xếp tài liệu", "wide shot of presenter walking into studio workspace and opening sleek laptop beside notebook and glass of water"),
            ("Cảnh toàn không gian làm việc nhóm / trao đổi thực tế cùng khách hàng", "wide shot of consultant reviewing project layout with client across clean bright desk, natural candid body language"),
            ("Cảnh trung nhân vật ghi chép kế hoạch / chỉ tay phân tích số liệu trên màn hình", "medium shot 3/4 angle of expert annotating key diagram in notebook beside monitor, calm authoritative hand gestures"),
            ("Cảnh trung nhân vật cầm trực tiếp sản phẩm/tài liệu kiểm tra kỹ lưỡng", "medium shot of expert inspecting tangible item/document attentively in natural window light, authentic trust"),
            ("Cảnh cận đầu bút gạch chân con số cốt lõi trên giấy", "tight close-up shot of pen underlining key insight on clean paper notebook, crisp pen scratch foley, shallow f/2.0 DOF"),
            ("Cảnh cận bàn tay gõ phím / chạm chọn mục quan trọng trên bảng điều khiển", "close-up shot of fingers tapping keyboard keys with clean UI reflection in shallow focus, tactile keystroke sound"),
            ("Góc đặc biệt: góc nhìn từ phía màn hình laptop/tài liệu ngước lên nét mặt tập trung của chuyên gia", "unique perspective low POV shot from laptop keyboard looking up at focused expert face framed by screen glow, engaging dynamic depth"),
        ],
    },
    "k4_scene_bridge": {
        "title": "Cầu Nối Chuyển Cảnh Phim AI K4 (Chống Nhảy Cóc / Teleport)",
        "use_case": "Scene Transition Bridge cho Phim AI K4 (Khuyên dùng bản --cutdown 5-6 shot, 70-80% CU/ECU)",
        "model_route": "Google Flow Omni 1.1 Flash -> 1.2 Flash (0% Veo · 0% BGM · AssetBoard BO-xA..D · Native Audio 48kHz)",
        "shots": [
            ("Ngoại cảnh ngõ/sân nhà mới xác lập không gian & thời điểm (`BO-xA`, không người)", "cinematic establishing shot of narrow sunlit Vietnamese alley and old family house gate at dusk, warm practical porch bulb, no people"),
            ("Cảnh giới thiệu hành lang / cửa phòng sắp diễn ra biến cố (`BO-xB`)", "tense establishing shot of dimly lit family hallway leading to ajar bedroom door with warm light spilling across tile floor, quiet clock ticking"),
            ("Nhân vật bước từ cổng vào sân mang theo túi đồ/tang vật `PR-*` (`in-frame`)", "wide shot of main character stepping through iron gate into courtyard carrying wrapped prop bag, deep focus showing house doorway ahead"),
            ("Cảnh toàn nhân vật đi dọc hành lang tiến sát cánh cửa hé mở", "wide tracking shot following character silently walking down hallway toward ajar room door, subtle 35mm handheld realism"),
            ("Cảnh trung nhân vật khựng lại trước ngưỡng cửa, tai lắng nghe tiếng động bên trong", "medium shot 3/4 angle of character freezing beside wooden doorframe, hand hovering near brass handle, tense restrained breathing"),
            ("Cảnh trung nhân vật đẩy cửa bước vào đối diện ánh mắt người trong phòng", "medium shot of character pushing door open slightly, sudden tension shifting across posture, natural interior practical lighting"),
            ("Cảnh cận cực gắt bàn tay siết chặt quai túi / nắm tay run nhẹ trên tay nắm cửa", "tight close-up shot of trembling fingers gripping brass doorknob then slowly turning it, crisp metallic click foley"),
            ("Cảnh cận đôi mắt mở lớn sững sờ dừng 1.0s neo biểu cảm (`tail_anchor`)", "tight close-up eye-level shot on wide shocked eyes glistening under warm tungsten side-light, silent frozen beat for 1.2 seconds, mouth closed"),
            ("Góc đặc biệt: góc nhìn từ khe cửa hẹp / phản chiếu gương soi bắt trọn hành động giấu tang vật bên trong", "unique perspective POV looking through narrow wooden door crack framing hidden hand slipping envelope into drawer in sharp rack focus"),
        ],
    },
}


def build_storyboard(
    preset_key: str | None,
    topic: str | None,
    location: str | None,
    subject: str | None,
    unique_idea: str | None,
    ratio: str,
    cutdown: bool,
) -> dict[str, Any]:
    aspect_hint = (
        "vertical 9:16 composition, Z-axis 3-layer depth staging, eyes in Y=28%-44%, center-safe X=540"
        if ratio == "9:16"
        else "cinematic 16:9 widescreen composition, balanced rule-of-thirds headroom and look room"
    )
    ai_suffix = f"{aspect_hint}, natural motivated lighting, authentic texture, realistic diegetic foley audio only, no background music, no artificial bling"

    if preset_key:
        if preset_key not in PRESETS:
            raise ValueError(f"Unknown preset '{preset_key}'. Available: {', '.join(sorted(PRESETS))}")
        p = PRESETS[preset_key]
        title = p["title"]
        use_case = p["use_case"]
        model_route = p["model_route"]
        guardrails = p.get("guardrails", [
            "Ưu tiên tài khoản Google AI Ultra trước; trên Flow CHỈ dùng Omni 1.1 Flash -> 1.2 Flash (0% Veo)",
            "Không viết từ khóa BGM/nhạc nền vào prompt video AI để lấy Native Audio 48kHz sạch",
            "Áp dụng Quy tắc 30 giây cho Shot #9 (Unique Perspective) để tạo điểm nhấn WOW",
        ])
        raw_shots = p["shots"]
    else:
        t = topic or "Câu chuyện đời thường"
        loc = location or "Không gian bối cảnh chính"
        sub = subject or "Nhân vật chính"
        uniq = unique_idea or "Góc POV từ bên trong vật thể/cửa mở nhìn ra gương mặt nhân vật"
        title = f"Bảng 9 Shot — {t}"
        use_case = "Custom 9-Shot Storytelling (B-Roll / Transition / Montage)"
        model_route = "Google Flow (Omni 1.1 Flash -> 1.2 Flash, 0% Veo) / Gemini Ultra / Quay thực tế"
        guardrails = [
            "Ưu tiên tài khoản Google AI Ultra trước; trên Flow CHỈ dùng Omni 1.1 Flash -> 1.2 Flash (0% Veo)",
            "Không viết từ khóa BGM/nhạc nền vào prompt video AI để lấy Native Audio 48kHz sạch",
            "Shot #1–#2 tuyệt đối chưa xuất hiện nhân vật (hoặc cực nhỏ) để khóa địa lý bối cảnh",
        ]
        raw_shots = [
            (f"Cảnh rộng/flycam giới thiệu trọn {loc}, chưa có nhân vật", f"sweeping establishing shot of {loc} showing full environment and time of day, no people, authentic ambient sound"),
            (f"Góc giới thiệu thứ 2 đặc tả không khí & ánh sáng tại {loc}", f"static establishing shot highlighting lighting, atmosphere and architectural details of {loc}, no people"),
            (f"Cảnh rộng {sub} bắt đầu bước vào khung hình (in-frame) giữa {loc}", f"wide shot of {sub} entering frame naturally inside {loc}, showing clear relationship between character and space"),
            (f"Cảnh rộng máy tracking theo hành trình di chuyển của {sub} trong {loc}", f"smooth tracking wide shot following {sub} moving through {loc}, natural environmental depth"),
            (f"Cảnh trung {sub} bắt đầu thực hiện hành động chính của '{t}'", f"medium shot 3/4 angle of {sub} performing primary action of {t}, clear posture and hand gestures, 35mm lens"),
            (f"Cảnh trung nối tiếp tương tác sâu hơn của {sub} với đạo cụ/không gian", f"medium shot waist-up of {sub} continuing hands-on action for {t}, natural candid expression, 50mm f/1.8"),
            (f"Cảnh cận đặc tả chi tiết tay & vật liệu quan trọng nhất của '{t}'", f"tight close-up shot capturing tactile hand detail and key texture during {t}, shallow f/2.0 depth of field"),
            (f"Cảnh cận đặc tả khoảnh khắc chuyển trạng thái / thành quả của '{t}'", f"extreme close-up macro shot emphasizing vivid sensory detail and finishing moment of {t}, crisp diegetic foley"),
            (f"Góc quay đặc biệt (Shot #9 WOW): {uniq}", f"unique perspective creative angle: {uniq}, cinematic surprise reveal for {t}"),
        ]

    shots_out: list[dict[str, Any]] = []
    for meta, (desc_vi, base_prompt) in zip(GRID_SLOTS, raw_shots):
        if cutdown and not meta["keep_in_cutdown"]:
            continue
        shots_out.append({
            "slot": meta["slot"],
            "grid_pos": meta["grid_pos"],
            "grid_color": meta["color"],
            "group": meta["group"],
            "group_vi": meta["group_vi"],
            "narrative_question": meta["question"],
            "duration_sec_suggest": 2.0 if meta["group"] in ("establishing", "closeup") else (2.5 if meta["group"] == "unique" else 2.2),
            "shot_vi": desc_vi,
            "ai_video_prompt": f"{base_prompt}, {ai_suffix}",
        })

    total_est_sec = round(sum(s["duration_sec_suggest"] for s in shots_out), 1)
    return {
        "formula": "9 Shot Quay - 1 Câu Chuyện (2 Establishing + 2 Wide + 2 Medium + 2 Close-Up + 1 Unique Perspective)",
        "source": "Trần Mạnh Cường (Làm Phim Nghiệp Dư — jStDS4iVEkk)",
        "mode": "cutdown_6_shots" if cutdown else "full_9_shots_3x3",
        "aspect_ratio": ratio,
        "title": title,
        "use_case": use_case,
        "model_route": model_route,
        "shot_count": len(shots_out),
        "estimated_montage_duration_sec": total_est_sec,
        "guardrails": guardrails,
        "unique_perspective_catalog": UNIQUE_CATALOG,
        "shots": shots_out,
    }


def run_self_test() -> int:
    assert len(GRID_SLOTS) == 9, "Must define exactly 9 grid slots"
    counts = {}
    for s in GRID_SLOTS:
        counts[s["group"]] = counts.get(s["group"], 0) + 1
    assert counts == {"establishing": 2, "wide": 2, "medium": 2, "closeup": 2, "unique": 1}, f"Bad formula counts: {counts}"

    for key in PRESETS:
        full_sb = build_storyboard(key, None, None, None, None, "9:16", False)
        cut_sb = build_storyboard(key, None, None, None, None, "9:16", True)
        assert full_sb["shot_count"] == 9, f"{key} full must have 9 shots"
        assert cut_sb["shot_count"] == 6, f"{key} cutdown must have 6 shots"
        for sh in full_sb["shots"]:
            p_low = sh["ai_video_prompt"].lower()
            assert "veo" not in p_low, f"Forbidden Veo reference in {key}"
            assert "no background music" in p_low, f"Missing no-BGM lock in {key}"
            if key == "avpm_chi_hang":
                assert "chi hau" not in p_low, "Forbidden Chi Hau leak"

    custom_sb = build_storyboard(
        None,
        "Pha trà sáng",
        "Hiên nhà gỗ ngập nắng",
        "Cô gái áo linen",
        "POV từ đáy ấm nhìn lên khi rót nước sôi",
        "16:9",
        False,
    )
    assert custom_sb["shot_count"] == 9
    assert "16:9" in custom_sb["shots"][0]["ai_video_prompt"]
    print(f"SELF-TEST PASS: {len(PRESETS)} presets + custom builder validated (9-shot 3x3 & 6-shot cutdown, 0% Veo, 0% BGM).")
    return 0


def format_markdown(sb: dict[str, Any]) -> str:
    lines = [
        f"# {sb['title']}",
        f"- **Công thức:** {sb['formula']}",
        f"- **Chế độ:** `{sb['mode']}` ({sb['shot_count']} shot · ~{sb['estimated_montage_duration_sec']}s) · **Khung hình:** `{sb['aspect_ratio']}`",
        f"- **Ứng dụng:** {sb['use_case']}",
        f"- **Định tuyến thực thi:** {sb['model_route']}",
        "",
        "| Ô `3×3` | Nhóm Shot | Nội dung quay / dựng | Prompt AI Video (Flow Omni / Gemini Ultra · 0% BGM) |",
        "| :-: | :--- | :--- | :--- |",
    ]
    for sh in sb["shots"]:
        lines.append(
            f"| `#{sh['slot']}` ({sh['grid_pos']}) | **{sh['group_vi']}** | {sh['shot_vi']} | `{sh['ai_video_prompt']}` |"
        )
    lines.append("")
    lines.append("**Khóa kiểm soát:**")
    for g in sb["guardrails"]:
        lines.append(f"- {g}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Full Studio 9-Shot 1-Story (2+2+2+2+1) Storyboard & Prompt Builder")
    parser.add_argument("--preset", choices=sorted(PRESETS.keys()), default=None, help="Chọn preset dựng sẵn")
    parser.add_argument("--list-presets", action="store_true", help="Liệt kê toàn bộ preset")
    parser.add_argument("--topic", default=None, help="Chủ đề tùy chỉnh")
    parser.add_argument("--location", default=None, help="Địa điểm / bối cảnh tùy chỉnh")
    parser.add_argument("--subject", default=None, help="Nhân vật / chủ thể tùy chỉnh")
    parser.add_argument("--unique-idea", default=None, help="Ý tưởng góc quay đặc biệt Shot #9 (Quy tắc 30s)")
    parser.add_argument("--ratio", choices=["9:16", "16:9"], default="9:16", help="Tỷ lệ khung hình")
    parser.add_argument("--cutdown", action="store_true", help="Xuất bản rút gọn 6 shot cho Reels/TikTok nhịp nhanh")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Xuất JSON")
    parser.add_argument("--self-test", action="store_true", help="Chạy kiểm thử toàn bộ preset")
    args = parser.parse_args(argv)

    if args.self_test:
        return run_self_test()
    if args.list_presets:
        for k, v in PRESETS.items():
            print(f"- {k:22s}: {v['title']} [{v['use_case']}]")
        return 0

    sb = build_storyboard(
        preset_key=args.preset or ("travel_vlog" if not args.topic else None),
        topic=args.topic,
        location=args.location,
        subject=args.subject,
        unique_idea=args.unique_idea,
        ratio=args.ratio,
        cutdown=args.cutdown,
    )
    if args.as_json:
        print(json.dumps(sb, ensure_ascii=False, indent=2))
    else:
        print(format_markdown(sb))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
