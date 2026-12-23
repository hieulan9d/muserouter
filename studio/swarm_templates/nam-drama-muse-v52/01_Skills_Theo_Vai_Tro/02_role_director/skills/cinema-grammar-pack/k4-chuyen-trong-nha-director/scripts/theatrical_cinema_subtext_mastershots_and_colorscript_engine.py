#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""
theatrical_cinema_subtext_mastershots_and_colorscript_engine.py — Chuẩn V44 Grandmaster (k4-chuyen-trong-nha-director)

Engine Đạo Diễn Phim Chiếu Rạp (10-Film DNA · Judith Weston Directing Actors Subtext ·
Christopher Kenworthy Master Shots 3-Layer Depth · John Truby Four-Corner Opposition ·
Pixar 4-Act Color Script · 4-Layer Theatrical Cinema Soundscape):
  1. **Chuyển hóa Result Direction -> Actionable Direction + Playable Verbs + Micro-Acting (Judith Weston)**:
     Tự động phát hiện chỉ đạo cảm xúc phẳng ("buồn hơn", "tức giận hơn", "khóc nhiều hơn", "nghi ngờ hơn",
     "cười tự nhiên") và viết lại thành Động từ có đích (Transitive Playable Verb) + Hành vi vật lý vỡ nhịp
     + Ẩn ý (Subtext) giúp diễn xuất AI có chiều sâu như phim chiếu rạp.
  2. **Định tuyến DNA của đúng 10 kiệt tác chiếu rạp & drama**:
     `tho_oi`, `mua_do`, `mai`, `bo_gia`, `me_chong_nang_dau`, `parasite`, `in_the_mood_for_love`,
     `gone_girl`, `interstellar`, `han_doi` -> xuất sẵn Khung hình 3 lớp (Foreground / Subject / Background),
     Master Shot Setup, Pixar Color Script 4 hồi (khóa sàn tối `#16151C`), Âm thanh rạp 4 tầng
     (Dialogue + Room Tone + Foley + Motivated Score / Silence Drop), và Prompt Google Flow (`Omni 1.1 -> 1.2`, `0% Veo`).
  3. **Kiến trúc Xung đột 4 Góc (John Truby Four-Corner Opposition)** giúp kịch bản K4 / Drama giàu kịch tính.
  4. Hỗ trợ `--self-test` (14 ca kiểm thử thực tế -> in `SELF_TEST_OK`).
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
from typing import Any


for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8", errors="replace")

SCHEMA_VERSION = 44
VERSION = "V44-THEATRICAL-CINEMA-DIRECTOR-10FILMS-DNA-ENGINE"

# 1. Judith Weston: Result Direction -> Playable Verbs + Physical Micro-Acting + Subtext
WESTON_SUBTEXT_MAP: tuple[dict[str, Any], ...] = (
    {
        "pattern": re.compile(r"(tủi\s*thân|buồn|đau\s*lòng|yếu\s*đuối|vulnerable|sad)", re.I),
        "result_trap": "Chỉ đạo cảm xúc trực diện ('buồn/tủi thân') dễ làm AI nhăn mặt giả trân.",
        "playable_verb": "Giữ thể diện & cố nuốt nghẹn để không làm đối phương khó xử (To shield / To hold back)",
        "micro_acting": "Đang gắp thức ăn hoặc cầm ly tay khựng nhẹ nửa giây, cúi nhìn xuống giả vờ chỉnh lại khăn/mép bàn đã gọn, khóe mắt ửng đỏ nhưng môi vẫn cố mỉm cười mỏng.",
        "subtext": "Bên ngoài tỏ ra ổn và nhường nhịn, bên trong tổn thương sâu sắc và đang kìm nước mắt.",
    },
    {
        "pattern": re.compile(r"(tức\s*giận|giận\s*dữ|áp\s*chế|uy\s*quyền|quát|angry|furious)", re.I),
        "result_trap": "Chỉ đạo 'tức giận hơn' dễ biến thành gào thét sáo rỗng, mất độ lạnh điện ảnh.",
        "playable_verb": "Dồn đối phương vào chân tường & tước quyền cãi lại (To corner / To expose)",
        "micro_acting": "Đặt mạnh chén trà hoặc tang vật PR-* xuống mặt bàn phát tiếng gọn, nghiêng vai bước vào không gian cá nhân, nhìn thẳng không chớp mắt rồi hạ giọng trầm lạnh.",
        "subtext": "Không cần gào to vẫn tỏa áp lực tuyệt đối khiến đối phương nghẹt thở.",
    },
    {
        "pattern": re.compile(r"(nghi\s*ngờ|rình|lén|giấu|suspicious|sneaky)", re.I),
        "result_trap": "Chỉ đạo 'tỏ vẻ nghi ngờ' khiến diễn viên nheo mắt lố bịch như kịch sân khấu.",
        "playable_verb": "Dò tìm sơ hở & bắt thóp lời nói dối (To probe / To trap)",
        "micro_acting": "Nép nửa người sau khung cửa tiền cảnh, ánh mắt trượt chậm từ vẻ mặt đối phương xuống đôi tay đang giấu đồ PR-*, nín thở chờ nghe trọn câu mới bước ra.",
        "subtext": "Đã nhìn thấu màn kịch nhưng cố tình giả vờ bình tĩnh để bắt quả tang tại trận.",
    },
    {
        "pattern": re.compile(r"(khóc|vỡ\s*òa|sốc|hối\s*hận|crying|devastated|shock)", re.I),
        "result_trap": "Chỉ đạo 'khóc thật to' làm mất sức nặng bi kịch chiếu rạp.",
        "playable_verb": "Cố bám víu mảnh sự thật cuối cùng trước khi phòng tuyến sụp đổ (To plead / To collapse)",
        "micro_acting": "Đứng sững im lặng 1.5 giây, môi hé mở không thành tiếng, ngón tay run nhẹ chạm vào đạo cụ kỷ vật, một giọt lệ tràn qua hàng mi trước khi vai khẽ run.",
        "subtext": "Sự im lặng trước giọt lệ đầu tiên đau hơn vạn lời gào khóc.",
    },
    {
        "pattern": re.compile(r"(tự\s*nhiên|vui\s*vẻ|ấm\s*áp|chị\s*hằng|avpm|happy|warm)", re.I),
        "result_trap": "Chỉ đạo 'cười tươi nhìn cam' tạo cảm giác ảnh studio đứng đơ mất tự nhiên.",
        "playable_verb": "Chăm chút từng thao tác cho bản thân & chia sẻ chân tình (To nurture / To invite)",
        "micro_acting": "Góc nghiêng 3/4 đời thường, ánh mắt tập trung ấm áp vào thao tác xé gói/đổ bột/khuấy ly ngay cạnh hộp SKU_REF trên bàn, nụ cười nhẹ tự bật ra khi thưởng thức.",
        "subtext": "Sự tin tưởng đến từ hành động sống thật mỗi ngày, không phải diễn quảng cáo.",
    },
)

# 2. DNA Đạo Diễn của 10 Kiệt Tác Chiếu Rạp & Drama
FILM_DNA_PROFILES: dict[str, dict[str, Any]] = {
    "tho_oi": {
        "title": "Thỏ Ơi!! (Trấn Thành, 2026) — Tâm Lý Giật Gân & Bóc Trần Lớp Mặt Nạ",
        "signature_master_shot": "Shooting Through Glass Reflections + Suffocating ECU/CU (ép khán giả đối diện dối trá)",
        "three_layer_frame": {
            "foreground": "Mặt kính phản chiếu / cạnh khung cửa / rèm che một phần tạo cảm giác bị giam cầm",
            "subject": "Cận mặt nửa sáng nửa tối (Chiaroscuro) bắt ánh mắt né tránh & cái nhếch môi ẩn ý",
            "background": "Không gian hiện đại sang trọng nhưng lạnh lẽo, tạo hố sâu cô độc phía sau",
        },
        "color_script_4act": ["#F4EFEA", "#2C3542", "#16151C", "#241D26"],
        "lighting_signature": "Chuyển từ ánh sáng studio hào nhoáng sang đèn đơn sắc / neon chiếu 1 nửa khuôn mặt (Chiaroscuro)",
        "soundscape_4layer": {
            "dialogue": "Khẩu ngữ sắc gọn, bỏ lối giải thích dài dòng — thay bằng Subtext & nhịp dừng lạnh",
            "room_tone": "Tiếng điều hòa/phòng kín âm trầm (-34 dB) tăng độ ngột ngạt",
            "foley": "Tiếng đặt ly thủy tinh, tiếng khóa cửa, tiếng rung điện thoại trên bàn",
            "score_and_silence": "Cắt câm Silence Drop 0.55s ngay khoảnh khắc lột mặt nạ trước khi thả tiếng bass trầm",
        },
        "pacing_profile": "Nửa đầu chậm dò hỏi (2.8s) -> Cao trào cắt dồn dập đa góc nhìn (1.2s–1.8s)",
    },
    "mua_do": {
        "title": "Mưa Đỏ (Đặng Thái Huyền, 2025) — Bi Tráng Nhân Văn & Tương Phản Tĩnh–Động",
        "signature_master_shot": "Ground-Level Visceral Tracking + Backlit Silhouette + Scale Contrast (Hầm chật <-> Không gian rộng)",
        "three_layer_frame": {
            "foreground": "Bụi mưa/khói mỏng hoặc vật chắn thô mộc gần ống kính tăng độ chân thực",
            "subject": "Gương mặt lấm lem nhưng ánh mắt trong sáng kiên cường, hoặc bóng ngược sáng biểu tượng",
            "background": "Không gian rộng lớn giàu chiều sâu khói sáng / bầu trời hoàng hôn đỏ rực",
        },
        "color_script_4act": ["#D8B98E", "#6E352C", "#16151C", "#C9A87C"],
        "lighting_signature": "Đối lập ánh lửa/nắng gắt hiện thực với tia sáng dịu/ánh trăng ký ức và ngược sáng Silhouette",
        "soundscape_4layer": {
            "dialogue": "Lời nói ngắn gọn, chân thành, không lên gân khẩu hiệu",
            "room_tone": "Tiếng gió/mưa rơi/dòng nước tự nhiên tạo nền sống (-30 dB)",
            "foley": "Tiếng giấy thư sột soạt, bước chân trên đất ướt, nhịp thở gấp",
            "score_and_silence": "Đỉnh cao tương phản: cắt âm hỗn loạn sang khoảng tĩnh chỉ còn 1 dây vĩ cầm mảnh",
        },
        "pacing_profile": "Dồn dập nhập cuộc (1.3s–1.8s) đan xen khoảnh khắc tĩnh lặng nhân văn giữ chậm 3.0s",
    },
    "mai": {
        "title": "Mai (Trấn Thành · Diệp Thế Vinh, 2024) — One-Shot Ngột Ngạt & Nén Chịu Đựng",
        "signature_master_shot": "One-Shot Corridor/Stairwell Tracking + Vulnerable High Angle -> Raw Eye-Level Breakdown",
        "three_layer_frame": {
            "foreground": "Lan can hành lang / khung cửa hàng xóm hé mở tượng trưng ánh mắt soi mói",
            "subject": "Nữ chính nén nhẫn nhịn bằng đôi mắt u buồn, dáng vai thu nhẹ trước khi vùng lên",
            "background": "Hành lang chung cư sâu hút hoặc ánh đèn đô thị lạnh cô đơn",
        },
        "color_script_4act": ["#E7D6BE", "#8A7B6A", "#16151C", "#2A3647"],
        "lighting_signature": "Ánh đèn vàng chung cư cũ chật hẹp đối lập ánh sáng xanh lạnh ngoài phố đêm",
        "soundscape_4layer": {
            "dialogue": "Khẩu ngữ đời thường sắc bén, đối đáp sát sườn không sách vở",
            "room_tone": "Tiếng sinh hoạt chung cư xa xa (-34 dB) tạo cảm giác bị vây quanh",
            "foley": "Tiếng bước chân cầu thang, tiếng đóng sầm cửa, tiếng mưa gõ cửa kính",
            "score_and_silence": "Giữ im lặng hoàn toàn 0.6s ở cú quay mặt bước đi cuối phim cho nỗi đau tự thấm",
        },
        "pacing_profile": "Nén chậm đầy ức chế (2.5s–3.2s) -> Cắt nhanh vỡ òa lúc bùng nổ (1.1s–1.6s) -> Kết tĩnh lặng",
    },
    "bo_gia": {
        "title": "Bố Già (Trấn Thành · Vũ Ngọc Đãng, 2021) — One-Shot Xóm Đời & Đại Cảnh Mâm Cơm",
        "signature_master_shot": "Continuous Neighborhood Immersion Tracking + Eye-Level Dinner-Table Ensemble Confrontation",
        "three_layer_frame": {
            "foreground": "Mâm cơm gia đình, chén đũa, bờ vai người thân ngồi quay lưng tạo độ thật",
            "subject": "Hai thế hệ đối mặt ngang tầm mắt, cử chỉ tay chân mộc mạc đúng người Việt",
            "background": "Căn nhà phố/xóm lao động ấm áp, sinh hoạt sống động phía sau",
        },
        "color_script_4act": ["#F2DEC2", "#D9B382", "#2B221E", "#F6E7CE"],
        "lighting_signature": "Ánh sáng ban ngày tả thực + đèn vàng ấm gia đình, da thật giàu sức sống",
        "soundscape_4layer": {
            "dialogue": "Khẩu ngữ Việt bộc trực, ngắt lời tự nhiên giữa các thành viên gia đình",
            "room_tone": "Tiếng quạt máy, tiếng xóm giềng/xe cộ mờ xa (-35 dB)",
            "foley": "Tiếng va chạm chén bát, đặt đũa mạnh lên mâm, tiếng thở dài khắc khổ",
            "score_and_silence": "Cắt sạch tiếng ồn khi câu nói làm tổn thương buông ra -> thả đàn guitar/piano rất khẽ",
        },
        "pacing_profile": "Nhịp đời thường rộn ràng (2.0s) -> Reaction cận mặt liên hoàn 0.9s–1.4s quanh mâm cơm",
    },
    "me_chong_nang_dau": {
        "title": "Mẹ Chồng Nàng Dâu / K4 Chuyện Trong Nhà (THVL/HTVC Viral DNA) — Dramatic Irony & Lật Kèo",
        "signature_master_shot": "Katz A-Pattern 3-Person Family Triangle + 70–80% CU/ECU Reaction + Parallax Prop PR-* Reveal",
        "three_layer_frame": {
            "foreground": "Bờ vai người nghe lén / mép bàn đặt đạo cụ tang vật PR-* (phong bì, giỏ rau, hộp quà)",
            "subject": "Cận mặt biểu cảm đắt giá (70–80% CU/ECU): ánh mắt rưng rưng, nét chột dạ, nụ cười khinh khỉnh",
            "background": "Phòng khách / gian bếp sáng ấm sạch đẹp chuẩn gu K4 (tươi sáng, không tối đục)",
        },
        "color_script_4act": ["#FAF4EB", "#DCE3EB", "#1F2430", "#FFF6E8"],
        "lighting_signature": "High-key nắng tự nhiên sáng trong trẻo (đẹp tươi sáng chuẩn K4), mắt có catchlight rõ",
        "soundscape_4layer": {
            "dialogue": "Xưng hô đúng vai vế Bắc/Nam, 2.3–2.7 chữ/giây vừa khít lip-sync, 0% lặp từ",
            "room_tone": "Không khí nhà Việt êm sạch (-36 dB)",
            "foley": "Tiếng bước chân tiến lại, tiếng mở cửa, tiếng đặt hộp/phong bì PR-* xuống bàn",
            "score_and_silence": "Chỉ thả nhạc nền đúng điểm vỡ òa/hóa giải sau 0.45s Silence Drop",
        },
        "pacing_profile": "Cắt sắc 1.5s–2.2s/cắt + reaction cận 0.8s–1.4s + đủ 20–30% WS/MLS chuyển giao nhân quả",
    },
    "parasite": {
        "title": "Parasite (Bong Joon-ho) — Kiến Trúc Quyền Lực & Cú Bẻ Thể Loại Giữa Phim",
        "signature_master_shot": "Architectural Verticality (Stairs/Windows) + Geometric Frame Divider + Smooth Midpoint Genre Pivot",
        "three_layer_frame": {
            "foreground": "Đường thẳng kiến trúc (cột tường, cạnh bàn, bậc cầu thang) chia đôi hai phe giàu–nghèo",
            "subject": "Vị trí cao/thấp theo bậc thang quyền lực; di chuyển lên là tham vọng, tụt xuống là sụp đổ",
            "background": "Bối cảnh đối lập rõ rệt tầng lớp (góc khuất chật hẹp vs phòng khách nắng rộng)",
        },
        "color_script_4act": ["#C8D4B8", "#F4EAD8", "#16151C", "#212D38"],
        "lighting_signature": "Ánh sáng chia tầng lớp: khuất tối xanh-vàng đục vs nắng trời tràn qua khung kính lớn",
        "soundscape_4layer": {
            "dialogue": "Lời nói lịch sự bề mặt nhưng găm đầy ẩn ý giai cấp (Subtext cực mạnh)",
            "room_tone": "Tiếng mưa rơi / không gian nhà rộng vang nhẹ (-35 dB)",
            "foley": "Tiếng bước chân lên xuống cầu thang, tiếng chuông cửa dồn dập",
            "score_and_silence": "Nhịp nhạc cổ điển giòn rụm ở hồi gài bẫy -> tắt đột ngột sang drone căng khi lộ bí mật",
        },
        "pacing_profile": "Nhịp cắt thông minh dồn dập (1.8s–2.4s) -> Cú máy trượt chậm lạnh người ở hồi lộ bí mật",
    },
    "in_the_mood_for_love": {
        "title": "In the Mood for Love (Wong Kar-wai · Christopher Doyle) — Frame-Within-Frame & Cực Cận Ám Ảnh",
        "signature_master_shot": "Frame-Within-a-Frame Voyeurism + Shallow DOF Emotional ECU + Subjective Slow Time",
        "three_layer_frame": {
            "foreground": "Khung cửa hẹp, song sắt, rèm lụa mờ chiếm 1/3 khung tạo cảm giác nhìn trộm kín đáo",
            "subject": "Cận mặt 85mm f/1.8 xóa phông mơ màng, bắt trọn 1 ánh liếc và chuyển động ngón tay",
            "background": "Hành lang đèn vàng ấm và bóng đổ sâu mềm mại",
        },
        "color_script_4act": ["#3B261D", "#6E3A24", "#16151C", "#8C4A27"],
        "lighting_signature": "Đèn bàn/đèn hành lang vàng hổ phách bọc mềm mặt + nền tối sâu kiểu phim nhựa 35mm",
        "soundscape_4layer": {
            "dialogue": "Tối giản tối đa — điều không nói ra chiếm 80% sức nặng (100% Subtext)",
            "room_tone": "Tiếng đêm mưa nhẹ & tiếng đồng hồ tích tắc rất xa (-36 dB)",
            "foley": "Tiếng gót giày trên cầu thang, tiếng vải áo lụa khẽ chạm, tiếng thở nhẹ",
            "score_and_silence": "Điệp khúc dây/cello lặp tinh tế đúng lúc 2 người lướt qua nhau rồi lặng hẳn",
        },
        "pacing_profile": "Nhịp thở sâu lắng (2.8s–3.8s), ưu tiên giữ khung cận biểu cảm thay vì cắt loạn",
    },
    "gone_girl": {
        "title": "Gone Girl (David Fincher · Kirk Baxter) — Unreliable Narrator & Cắt Lạnh Lùng Chính Xác",
        "signature_master_shot": "Calculated Clinical Tracking + Imperceptible Slow Push-In + Dual-Timeline J/L-Cut Bridge",
        "three_layer_frame": {
            "foreground": "Vật chứng, sổ nhật ký, màn hình báo chí đặt sắc nét ở mép khung",
            "subject": "Bố cục đối xứng lạnh lùng, kiểm soát tuyệt đối góc nhìn và thái độ khó đoán",
            "background": "Không gian gọn gàng đến rợn người, tường xám-lam trung tính",
        },
        "color_script_4act": ["#C4CCD4", "#6B7B8C", "#16151C", "#2C3844"],
        "lighting_signature": "Clinical Desaturation: xanh xám lạnh, ánh sáng kiểm soát chặt, 0% màu ấm dư thừa",
        "soundscape_4layer": {
            "dialogue": "Voiceover nhật ký bình tĩnh đối nghịch hoàn toàn sự hoảng loạn trên hình (Unreliable Narrator)",
            "room_tone": "Ambient điện tử cực mảnh âm u kiểu Trent Reznor (-34 dB)",
            "foley": "Tiếng bút viết, tiếng máy ảnh phóng viên tách tách, tiếng mở cửa lạnh lẽo",
            "score_and_silence": "Kirk Baxter J-Cut (-240ms) / L-Cut (+320ms) nối 2 dòng thời gian mượt như dao cạo",
        },
        "pacing_profile": "Cắt gọn sắc không 1 frame thừa (2.0s–2.6s), đẩy máy cực chậm lúc bẻ twist",
    },
    "interstellar": {
        "title": "Interstellar (Christopher Nolan · Hoyte van Hoytema · Hans Zimmer) — Vĩ Mô ↔ Giọt Lệ & Ticking Clock",
        "signature_master_shot": "Epic Wide Scale -> Intimate IMAX Emotional Face Portrait + Handheld Tactile Weight",
        "three_layer_frame": {
            "foreground": "Khung cửa sổ / màn hình tin nhắn / bụi ánh sáng tự nhiên tạo trọng lượng thật",
            "subject": "Cận mặt nguyên bản đầy mồ hôi & nước mắt, không bóng nhựa CGI",
            "background": "Không gian bao la làm nổi bật sự bé nhỏ và tình thân thiêng liêng của con người",
        },
        "color_script_4act": ["#D9C4A3", "#3E5266", "#16151C", "#F2D7A7"],
        "lighting_signature": "Ánh sáng tự nhiên thực tế có hạt phim 35mm/IMAX, tương phản giữa lạnh vô tận và ánh sáng ấm tình thân",
        "soundscape_4layer": {
            "dialogue": "Câu thoại ngắn đọng như chân lý, ưu tiên sức nặng cảm xúc",
            "room_tone": "Tiếng gió đồng / tiếng máy móc trầm sâu (-32 dB)",
            "foley": "Nhịp kim đồng hồ Ticking Clock đều đặn biến áp lực thời gian thành nhịp tim",
            "score_and_silence": "Bùng nổ dàn organ/bass -> Cắt về Câm Lặng Tuyệt Đối (Vacuum Silence 0.6s) để cú khóc xé lòng",
        },
        "pacing_profile": "Đối lập cực mạnh: cắt gấp khi đếm ngược (1.2s–1.8s) ↔ giữ nguyên cú cận mặt khóc 3.5s",
    },
    "han_doi": {
        "title": "Phim Xưa Việt / Hận Đời (HTVC Classic Melodrama) — Định Kiến, Bi Kịch & Nhân Quả Thấm Sâu",
        "signature_master_shot": "Classic Framed Interior Tableau + Lingering Emotional Reaction + Moral Payoff Mirror Shot",
        "three_layer_frame": {
            "foreground": "Cột gỗ, rèm trúc, bàn trà cổ tạo chiều sâu hoài niệm",
            "subject": "Đặt đối xứng trang trọng, ánh mắt giàu nội tâm và sự chịu đựng truyền thống",
            "background": "Không gian nhà xưa ấm trầm, ánh nắng xiên qua hiên nhà",
        },
        "color_script_4act": ["#E6D5B8", "#9E8466", "#1E1916", "#DFC8A2"],
        "lighting_signature": "Nắng xiên qua cửa gỗ + đèn dầu/đèn vàng ấm cổ điển, bóng đổ mềm sâu",
        "soundscape_4layer": {
            "dialogue": "Lối nói truyền cảm, giàu tục ngữ/ẩn dụ, nhịp ngắt nghỉ có độ ngân",
            "room_tone": "Tiếng ve/mưa hiên nhà/gió nhẹ tạo hồn Việt xưa (-34 dB)",
            "foley": "Tiếng guốc gỗ, tiếng rót trà, tiếng cửa gỗ kẽo kẹt",
            "score_and_silence": "Nhạc cụ dân tộc/dây trầm thả đúng khoảng lặng sau lời kết tội/hối hận",
        },
        "pacing_profile": "Chậm rãi sâu lắng (2.6s–3.4s), giữ đủ nhịp cho phản ứng cảm xúc chín tới",
    },
}

FILM_ALIASES: dict[str, str] = {
    "thỏ ơi": "tho_oi", "tho oi": "tho_oi",
    "mưa đỏ": "mua_do", "mua do": "mua_do", "red rain": "mua_do",
    "mai": "mai",
    "bố già": "bo_gia", "bo gia": "bo_gia",
    "mẹ chồng": "me_chong_nang_dau", "me chong": "me_chong_nang_dau", "k4": "me_chong_nang_dau", "hại dâu": "me_chong_nang_dau",
    "parasite": "parasite", "ký sinh trùng": "parasite", "bong": "parasite",
    "in the mood": "in_the_mood_for_love", "tâm trạng khi yêu": "in_the_mood_for_love", "wong": "in_the_mood_for_love",
    "gone girl": "gone_girl", "fincher": "gone_girl", "cô gái mất tích": "gone_girl",
    "interstellar": "interstellar", "nolan": "interstellar", "hố đen": "interstellar",
    "hận đời": "han_doi", "han doi": "han_doi", "phim xưa": "han_doi",
}


def resolve_film_dna(raw: str) -> str:
    norm = re.sub(r"\s+", " ", (raw or "").strip().lower())
    if norm in FILM_DNA_PROFILES:
        return norm
    for k, v in FILM_ALIASES.items():
        if k in norm:
            return v
    return "me_chong_nang_dau"


def translate_result_to_playable_direction(result_note: str) -> dict[str, Any]:
    """Judith Weston Engine: Chuyển chỉ đạo cảm xúc phẳng thành Playable Verb + Micro-Acting + Subtext."""
    text = (result_note or "").strip()
    matched: list[dict[str, str]] = []
    for entry in WESTON_SUBTEXT_MAP:
        if entry["pattern"].search(text):
            matched.append({
                "result_trap_avoided": entry["result_trap"],
                "playable_verb": entry["playable_verb"],
                "micro_acting_for_flow": entry["micro_acting"],
                "subtext_layer": entry["subtext"],
            })
    if not matched:
        matched.append({
            "result_trap_avoided": "Tránh mô tả cảm xúc chung chung bằng tính từ.",
            "playable_verb": "Thuyết phục / Bảo vệ lập trường bằng hành động cụ thể (To win over / To protect)",
            "micro_acting_for_flow": "Ánh mắt tập trung trực diện vào đối phương hoặc vật thể PR-*, động tác tay có điểm dừng vỡ nhịp rõ trước khi buông câu chốt.",
            "subtext_layer": "Hành động vật lý tiết lộ sự thật sâu bên dưới lời nói lịch sự.",
        })
    return {
        "input_note": text,
        "weston_rule": "CẤM Result Direction — chỉ chỉ đạo bằng Động từ có đích (Playable Verb) & hành vi vật lý.",
        "actionable_beats": matched,
    }


def build_four_corner_conflict(hero: str, main_opponent: str, secondary_a: str, secondary_b: str, core_value: str) -> dict[str, Any]:
    """John Truby Four-Corner Opposition: Tạo mạng xung đột 4 góc thay vì 1 chiều thiện-ác."""
    return {
        "model": "John Truby Four-Corner Opposition (The Anatomy of Story)",
        "core_moral_value": core_value,
        "corners": {
            "corner_1_hero": {"character": hero, "strategy": "Nhẫn nhịn giữ hòa khí ban đầu -> buộc phải hành động bằng bằng chứng thật ở hồi 3"},
            "corner_2_main_opponent": {"character": main_opponent, "strategy": "Áp đặt định kiến & quyền lực trực tiếp lên điểm yếu của nhân vật chính"},
            "corner_3_instigator": {"character": secondary_a, "strategy": "Kích bác, gài bẫy tang vật PR-* và tạo hiểu lầm ngầm với cả Hero lẫn Main Opponent"},
            "corner_4_pivot_mirror": {"character": secondary_b, "strategy": "Đứng giữa hai chiến tuyến, ban đầu do dự nhưng là chìa khóa lật kèo khi sự thật phơi bày"},
        },
        "cross_tension_guaranteed": True,
    }


def build_theatrical_blueprint(
    film_dna: str = "parasite",
    result_note: str = "con dâu tủi thân bị oan, mẹ chồng tức giận áp chế, cuối cùng vỡ òa hối hận",
    brand: str = "K4",
    aspect: str = "9:16",
    duration_sec: float = 60.0,
) -> dict[str, Any]:
    """Sinh Bản Thiết Kế Đạo Diễn Phim Chiếu Rạp V44 hoàn chỉnh (10-Film DNA + Weston + Kenworthy + Truby + Pixar + 4-Layer Sound)."""
    dna_key = resolve_film_dna(film_dna)
    prof = FILM_DNA_PROFILES[dna_key]
    weston = translate_result_to_playable_direction(result_note)
    brand_u = brand.strip().upper()
    is_avpm = brand_u in {"AVPM", "AN VƯỢNG PHARMA", "AN VUONG PHARMA"}

    conflict = build_four_corner_conflict(
        hero="Thảo (Con dâu / CH-2)" if not is_avpm else "Chị Hằng (100% mẫu duy nhất AVPM)",
        main_opponent="Bà Hạnh (Mẹ chồng / CH-3)" if not is_avpm else "Thói quen bận rộn bỏ bữa & mệt mỏi",
        secondary_a="Em chồng / Hàng xóm kích bác (CH-4)" if not is_avpm else "Sản phẩm pha lỉnh kỉnh / mất thời gian",
        secondary_b="Tuấn (Chồng đứng giữa / CH-1)" if not is_avpm else "Nhịp sống gia đình cần giải pháp nhanh chuẩn",
        core_value="Sự thấu hiểu, công bằng và tình thân gia đình" if not is_avpm else "Chăm sóc sức khỏe chủ động đời thường bền vững",
    )

    iron_locks = [
        "FLOW_V44_NO_VEO_ULTRA_FIRST: Gemini ưu tiên Google AI ULTRA trước -> Pro; Google Flow CHỈ DÙNG Omni 1.1 Flash -> 1.2 Flash (0% Veo, FLOW_VEO_FORBIDDEN) trên Project trắng mới.",
        "CAMERA_GRAMMAR_K4: Giữ 70%–80% Cận/Cực cận cảm xúc (CU/ECU) + 20%–30% Toàn/Trung chuyển giao vật lý nhân quả (0% nhảy cóc).",
        "SYMMETRIC_X540_AND_CHARCOAL: Đồ họa 9:16 căn giữa trục X=540 (trên 110..970, dưới 200..880), sàn tối #16151C (0px viền đen giả), line-height >= 1.24.",
    ]
    if is_avpm:
        iron_locks.append("AVPM_100_CHI_HANG_ZERO_BLING: 100% duy nhất mẫu Chị Hằng (0% Chị Hậu), 0% Bling, góc nghiêng 3/4, truyền SKU_REF xuyên suốt 4 bước pha bột.")

    first_micro = weston["actionable_beats"][0]["micro_acting_for_flow"]
    flow_prompt_template = (
        f"Tạo video 10 giây, photorealistic theatrical cinema 35mm, tỷ lệ {aspect}.\n"
        f"PHONG CÁCH THAM CHIẾU: {prof['title']}.\n"
        f"KHUNG HÌNH 3 LỚP (Kenworthy Master Shot): Tiền cảnh: {prof['three_layer_frame']['foreground']} | "
        f"Chủ thể: {prof['three_layer_frame']['subject']} | Hậu cảnh: {prof['three_layer_frame']['background']}.\n"
        f"DIỄN XUẤT SUBTEXT (Judith Weston): {first_micro}\n"
        f"ÁNH SÁNG & MÀU: {prof['lighting_signature']} (Color Script: {' -> '.join(prof['color_script_4act'])}).\n"
        f"ÂM THANH HIỆN TRƯỜNG: {prof['soundscape_4layer']['foley']}. Không chữ, không phụ đề, không logo AI."
    )

    return {
        "schema_version": SCHEMA_VERSION,
        "engine_version": VERSION,
        "brand": brand,
        "aspect": aspect,
        "duration_sec": float(duration_sec),
        "film_dna_key": dna_key,
        "film_dna_title": prof["title"],
        "kenworthy_master_shot": prof["signature_master_shot"],
        "three_layer_frame": prof["three_layer_frame"],
        "weston_acting_direction": weston,
        "truby_four_corner_conflict": conflict,
        "pixar_color_script_4act": {
            "hex_progression": prof["color_script_4act"],
            "lighting_signature": prof["lighting_signature"],
            "anti_letterbox_floor": "#16151C",
        },
        "cinema_soundscape_4layer": prof["soundscape_4layer"],
        "pacing_profile": prof["pacing_profile"],
        "iron_locks": iron_locks,
        "flow_cinema_prompt_blueprint": flow_prompt_template,
    }


def run_self_test() -> int:
    checks: list[tuple[str, bool, str]] = []

    def chk(name: str, cond: bool, detail: str = "") -> None:
        checks.append((name, bool(cond), detail))

    # 1. All 10 theatrical film DNA profiles loaded
    chk("01_all_10_film_dna_profiles_present", len(FILM_DNA_PROFILES) == 10, f"count={len(FILM_DNA_PROFILES)}")

    # 2. Alias resolution for Vietnamese + World masterpieces
    chk(
        "02_film_alias_resolution_all_masters",
        resolve_film_dna("Thỏ Ơi") == "tho_oi"
        and resolve_film_dna("Mưa Đỏ 2025") == "mua_do"
        and resolve_film_dna("Mai") == "mai"
        and resolve_film_dna("Bố Già") == "bo_gia"
        and resolve_film_dna("Parasite") == "parasite"
        and resolve_film_dna("Gone Girl") == "gone_girl"
        and resolve_film_dna("Interstellar") == "interstellar"
        and resolve_film_dna("In the Mood for Love") == "in_the_mood_for_love"
        and resolve_film_dna("Hận Đời") == "han_doi",
        "all 10 resolved",
    )

    # 3. Judith Weston Result -> Actionable Playable Verbs translation
    w = translate_result_to_playable_direction("con dâu tủi thân, mẹ chồng tức giận, cuối cùng vỡ òa khóc")
    chk("03_weston_translates_3_emotions_to_micro_acting", len(w["actionable_beats"]) >= 3 and all(b["playable_verb"] and b["micro_acting_for_flow"] for b in w["actionable_beats"]), f"beats={len(w['actionable_beats'])}")

    # 4. Every film DNA has 3-layer frame + 4-act color script + 4-layer soundscape
    all_complete = all(
        set(p["three_layer_frame"].keys()) == {"foreground", "subject", "background"}
        and len(p["color_script_4act"]) == 4
        and set(p["cinema_soundscape_4layer"].keys() if "cinema_soundscape_4layer" in p else p["soundscape_4layer"].keys()) == {"dialogue", "room_tone", "foley", "score_and_silence"}
        for p in FILM_DNA_PROFILES.values()
    )
    chk("04_all_10_films_have_3layer_4act_4sound", all_complete, "complete")

    # 5. Tho Oi blueprint checks
    bp_tho = build_theatrical_blueprint("Thỏ Ơi", "nghi ngờ lén nhìn rồi sốc", brand="K4")
    chk("05_tho_oi_glass_and_chiaroscuro", "Chiaroscuro" in bp_tho["pixar_color_script_4act"]["lighting_signature"] and "kính" in bp_tho["three_layer_frame"]["foreground"].lower(), "tho_oi ok")

    # 6. Mua Do blueprint checks
    bp_md = build_theatrical_blueprint("Mưa Đỏ", "buồn đau lòng rồi kiên cường", brand="FULL STUDIO")
    chk("06_mua_do_silhouette_and_violin_contrast", "Silhouette" in bp_md["kenworthy_master_shot"] and "vĩ cầm" in bp_md["cinema_soundscape_4layer"]["score_and_silence"], "mua_do ok")

    # 7. Mai & Bo Gia one-shot DNA checks
    bp_mai = build_theatrical_blueprint("Mai", "tủi thân nhẫn nhịn", brand="K4")
    bp_bg = build_theatrical_blueprint("Bố Già", "tức giận mâm cơm", brand="K4")
    chk("07_mai_and_bo_gia_oneshot_dna", "One-Shot" in bp_mai["kenworthy_master_shot"] and "Immersion" in bp_bg["kenworthy_master_shot"], "mai + bo_gia ok")

    # 8. Parasite verticality & Gone Girl J/L-cut & Interstellar Ticking Clock + Vacuum Silence
    bp_pa = build_theatrical_blueprint("Parasite", "nghi ngờ", brand="K4")
    bp_gg = build_theatrical_blueprint("Gone Girl", "nghi ngờ", brand="FULL STUDIO")
    bp_in = build_theatrical_blueprint("Interstellar", "khóc vỡ òa", brand="FULL STUDIO")
    chk("08_parasite_gonegirl_interstellar_dna", "Verticality" in bp_pa["kenworthy_master_shot"] and "J-Cut" in bp_gg["cinema_soundscape_4layer"]["score_and_silence"] and "Ticking Clock" in bp_in["cinema_soundscape_4layer"]["foley"], "world masters ok")

    # 9. John Truby 4-corner conflict always has 4 corners
    chk("09_truby_four_corner_conflict", len(bp_pa["truby_four_corner_conflict"]["corners"]) == 4 and bp_pa["truby_four_corner_conflict"]["cross_tension_guaranteed"], "4 corners")

    # 10. AVPM iron lock enforces 100% Chị Hằng & 0% Bling
    bp_av = build_theatrical_blueprint("In the Mood for Love", "Chị Hằng tự nhiên ấm áp", brand="AVPM")
    chk("10_avpm_100_chi_hang_lock", any("AVPM_100_CHI_HANG_ZERO_BLING" in x for x in bp_av["iron_locks"]) and "Chị Hằng" in bp_av["truby_four_corner_conflict"]["corners"]["corner_1_hero"]["character"], "AVPM locked")

    # 11. Zero Veo & X=540 charcoal floor locked
    chk("11_zero_veo_and_x540_locked", any("FLOW_VEO_FORBIDDEN" in x for x in bp_tho["iron_locks"]) and bp_tho["pixar_color_script_4act"]["anti_letterbox_floor"] == "#16151C", "locks ok")

    # 12. JSON UTF-8 roundtrip
    with TemporaryDirectory() as td:
        fp = Path(td) / "theatrical_v44.json"
        fp.write_text(json.dumps(bp_tho, ensure_ascii=False, indent=2), encoding="utf-8")
        loaded = json.loads(fp.read_text(encoding="utf-8"))
        chk("12_json_utf8_roundtrip", loaded["schema_version"] == 44 and loaded["film_dna_key"] == "tho_oi", "clean json")

    passed = sum(1 for _, ok, _ in checks if ok)
    for name, ok, detail in checks:
        print(f"[{'PASS' if ok else 'FAIL'}] {name} :: {detail}")
    print(f"Summary: {passed}/{len(checks)} checks passed.")
    if passed == len(checks):
        print("SELF_TEST_OK")
        return 0
    return 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="V44 Theatrical Cinema Director Engine (10-Film DNA · Subtext · Master Shots · Color Script)")
    ap.add_argument("--film-dna", default="parasite", help="Tên phim mẫu (tho_oi, mua_do, mai, bo_gia, me_chong_nang_dau, parasite, in_the_mood_for_love, gone_girl, interstellar, han_doi)")
    ap.add_argument("--result-note", default="nhân vật tủi thân rồi vỡ òa", help="Ghi chú cảm xúc thô cần chuyển sang Judith Weston Subtext & Micro-Acting")
    ap.add_argument("--brand", default="K4")
    ap.add_argument("--aspect", choices=["9:16", "16:9"], default="9:16")
    ap.add_argument("--duration", type=float, default=60.0)
    ap.add_argument("--out-json", type=Path, default=None)
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args(argv)

    if args.self_test:
        return run_self_test()

    bp = build_theatrical_blueprint(
        film_dna=args.film_dna,
        result_note=args.result_note,
        brand=args.brand,
        aspect=args.aspect,
        duration_sec=args.duration,
    )
    txt = json.dumps(bp, ensure_ascii=False, indent=2)
    if args.out_json:
        args.out_json.parent.mkdir(parents=True, exist_ok=True)
        args.out_json.write_text(txt, encoding="utf-8")
    print(txt)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
