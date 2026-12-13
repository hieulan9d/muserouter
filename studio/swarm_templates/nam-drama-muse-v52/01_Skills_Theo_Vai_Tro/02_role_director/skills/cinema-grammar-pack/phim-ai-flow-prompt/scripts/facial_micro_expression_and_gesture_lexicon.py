#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Facial Micro-Expression & Gesture Lexicon Director — V23.

Từ điển đạo diễn diễn xuất vi biểu cảm & cử chỉ tay chân tinh tế cho diễn viên AI
trên Google Flow (Omni 1.1→1.2) / Gemini Web (Ultra-First → Pro) / Muse (kỹ năng `phim-ai-flow-prompt`):
  - Chuyển đổi các nhãn cảm xúc trừu tượng (`tức giận`, `đau lòng`, `sững sờ`,
    `chột dạ`, `nghi ngờ`, `tự ái`, `bất lực`, `lo lắng`, `xúc động`, `vui mừng`,
    `tự hào`, `kiên quyết`, `đồng cảm`, `tư vấn chuyên gia`, `nhẫn nhịn`, `ngập ngừng`,
    `nhẹ nhõm`, `bình thản`...) sang mô tả giải phẫu học tinh tế theo 5 lớp:
      1. Chân mày & vùng trán (`brow_forehead`)
      2. Ánh mắt, đồng tử & mi mắt (`eyes_gaze`)
      3. Môi, khóe miệng & hàm (`mouth_jaw`)
      4. Nhịp thở, đầu & vai cổ (`breath_head_posture`)
      5. Cử chỉ bàn tay, ngón tay & chân (`hands_arms`, `feet_lower_body`)
  - Tự động điều chỉnh phạm vi cử chỉ theo cỡ cảnh (`WS`/`MLS` có dáng đứng/chân
    vs `MCU`/`CU`/`ECU` giữ cử chỉ bàn tay gọn trong khung cận mặt–vai) và theo
    trạng thái thoại (`dialogue` khớp môi, `inner_thought` / `voiceover` khép môi,
    `is_cta` nhìn thẳng ống kính).
  - Cổng khử diễn lố (`RE_EXAGGERATED_ACTING`): phát hiện và viết lại mô tả cường
    điệu gây lỗi AI nhăn mặt méo hàm (`trợn trừng mắt`, `gào thét méo mặt`,
    `vò đầu bứt tai`...) sang nhịp diễn tiết chế điện ảnh.
  - Tuân thủ đầy đủ chuẩn Studio V23:
      * Khóa mặt bàn trống (`KHÓA CHỐNG HỘP GIẢ: mặt bàn trống gọn gàng, tuyệt đối
        không có hộp giấy hay túi quà`) khi thiếu ảnh thật `SKU_REF` / `SP_*_CUTOUT.png`,
        từ chối ảnh giả (`box.png`, `packshot.jpg`), khóa cử chỉ tay không chạm bao bì giả.
      * Khi có `SKU_REF` / `SP_*_CUTOUT.png`, bật `[PRODUCT LOCK]` + cử chỉ nâng giữ
        sản phẩm sạch gọn hai bên cạnh không che mặt chữ.
      * Cưỡng bức `videoMode: "reference"` và khử trùng kẹp tối đa `3` `@[node:...]` Thành phần.
      * Khóa `0% Bling / Sparkles / Glitter / kim tuyến / Nha Trang` cho `AVPM`.
      * Kiểm định 5 Vùng Đen Cấm `9:16` (`X=54..884, Y=250..1545`) và sinh hộp an toàn
        cho mặt, cử chỉ tay và phụ đề.
      * Xuất 2 bộ prompt độc lập `9:16` (`1080x1920`) và `16:9` (`1920x1080`, `Ngang\\`)
        cùng chuẩn tên `<YYMMDD> <Thương hiệu> <tên tiếng Việt> final.mp4`.

Ví dụ:
  python -X utf8 facial_micro_expression_and_gesture_lexicon.py --self-test
  python -X utf8 facial_micro_expression_and_gesture_lexicon.py ^
      --script-beats-json beats.json ^
      --brand K4 ^
      --out-acting-prompts-json acting_prompts.json
"""

from __future__ import annotations

import argparse
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import dataclass
import io
import json
import math
from pathlib import Path
import re
import sys
from tempfile import NamedTemporaryFile, TemporaryDirectory
from typing import Any, Sequence
from unicodedata import normalize


def _ensure_utf8_streams() -> None:
    """Bảo đảm stdout/stderr xuất UTF-8 an toàn trên Windows."""
    for _stream in (sys.stdout, sys.stderr):
        if hasattr(_stream, "reconfigure"):
            try:
                _stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


# ═══════════════════════════════════════════════════════════════════════
# 1. HẰNG SỐ & QUY CHUẨN STUDIO V23
# ═══════════════════════════════════════════════════════════════════════

TOOL_NAME = "facial_micro_expression_and_gesture_lexicon"
TOOL_VERSION = "V23"

VALID_BRANDS = ("K4", "HTPM", "AVPM", "GENERAL")
VALID_INTENSITIES = ("subtle", "moderate", "restrained_peak")
SHOT_SIZES = {"EWS", "WS", "MLS", "MS", "MCU", "CU", "ECU"}
WIDE_SHOT_SIZES = {"EWS", "WS", "MLS"}
TIGHT_SHOT_SIZES = {"MCU", "CU", "ECU"}

MAX_INGREDIENTS = 3
MIN_SECONDS = 1
MAX_SECONDS = 15
SYLLABLES_PER_SECOND = 3.8

GEMINI_WEB_ACCOUNTS = [f"u/{i}" for i in range(10)]
PROVIDER_PRIORITY = (
    "gemini-web-pro",
    "google-flow-ingredients",
    "muse-video",
)

# Quy chuẩn 5 Vùng Đen Cấm video dọc 9:16 (1080x1920)
SAFE_9X16_WIDTH = 1080
SAFE_9X16_HEIGHT = 1920
SAFE_9X16_X_MIN = 54
SAFE_9X16_X_MAX_UPPER = 1024
SAFE_9X16_X_MAX_LOWER = 884
SAFE_9X16_Y_MIN = 250
SAFE_9X16_Y_SPLIT_INTERACTION = 860
SAFE_9X16_Y_MAX = 1545

# Chuẩn tên xuất bản <YYMMDD> <Thương hiệu> <tên tiếng Việt> final.mp4
RE_DELIVERY_FILENAME = re.compile(
    r"^(?P<yymmdd>\d{6})\s+(?P<brand>\S+)(?:\s+\S+)+\s+final\.mp4$"
)

# Khóa mặt bàn trống & từ khóa chống hộp giả
PACKSHOT_LOCK = "mặt bàn trống gọn gàng, tuyệt đối không có hộp giấy hay túi quà"
EMPTY_TABLE_LOCK_FULL = f"KHÓA CHỐNG HỘP GIẢ: {PACKSHOT_LOCK}."

RE_SKU_ID = re.compile(
    r"^(?:SKU_REF(?:[-_][A-Z0-9][A-Z0-9_-]*)?|SP_[A-Z0-9][A-Z0-9_-]*)$",
    re.IGNORECASE,
)
RE_SKU_CUTOUT_FILE = re.compile(
    r"^(?:SKU_REF(?:[-_][A-Z0-9_-]+)?|SP_[A-Z0-9_-]+_CUTOUT)(?:\.(?:png|webp|jpg|jpeg))?$",
    re.IGNORECASE,
)
RE_PRODUCT_LIKE_FILE = re.compile(
    r"(?:^|[/\\])(?:product|packshot|box|hop|thuoc|kem|serum|chai|lo|goi|sp_[a-z0-9_-]+)\.(?:png|jpg|jpeg|webp)$",
    re.IGNORECASE,
)

RE_PACKSHOT_TERMS = re.compile(
    r"(?<!\w)(?:"
    r"hộp\s+giấy|hộp\s+quà|hộp\s+sản\s+phẩm|hộp\s+thuốc|hộp\s+mẫu|"
    r"lọ\s+thuốc|lọ\s+kem|lọ\s+serum|chai\s+nước|chai\s+lọ|"
    r"gói\s+bột|gói\s+stick|gói\s+sản\s+phẩm|"
    r"túi\s+quà|túi\s+giấy|bao\s+bì|vỏ\s+hộp|sản\s+phẩm|nhãn\s+hiệu|nhãn\s+mác|nhãn\s+sản\s+phẩm|"
    r"hộp|lọ|chai|gói|vỉ|tuýp|hũ|lon|nhãn|"
    r"product\s+box|gift\s+box|packshot|packaging|package|bottle|jar|tube|sachet|box"
    r")(?!\w)",
    re.IGNORECASE | re.UNICODE,
)

RE_AVPM_SAFE_NEGATIONS = re.compile(
    r"(?:"
    r"0%\s*bling(?:\s*[-–]\s*bling)?|"
    r"(?:tuyệt\s+đối\s+)?không\s+(?:hiệu\s+ứng\s+)?(?:hạt\s+sáng(?:\s+nhân\s+tạo)?|ánh\s+nhũ|kim\s+tuyến|lấp\s+lánh|bling|sparkles?|glitter)|"
    r"no\s+(?:bling|sparkles?|glitter)"
    r")",
    re.IGNORECASE | re.UNICODE,
)
RE_AVPM_BLOCKED_TERMS = re.compile(
    r"(?<!\w)(?:"
    r"bling[\s-]*bling|bling(?:s|ing|ed)?|"
    r"sparkl(?:e[sd]?|ing|y)|"
    r"glitter(?:s|ing|ed|y)?|"
    r"kim\s+tuyến|lấp\s+lánh|ánh\s+nhũ|nhũ\s+lấp\s+lánh|"
    r"(?:(?:tại|ở)\s+)?(?:tp\.?\s+|thành\s+phố\s+|biển\s+|vịnh\s+)?nha\s+trang"
    r")(?!\w)",
    re.IGNORECASE | re.UNICODE,
)

RE_NODE_MENTION = re.compile(r"@\[node:([^\]]+)\]", re.IGNORECASE)
RE_SHORT_MENTION = re.compile(r"(?<!\w)@node:([A-Za-z0-9_.-]+)", re.IGNORECASE)
RE_CHAR_CODE = re.compile(r"(?<!\w)(CH-[A-Z0-9][A-Z0-9_-]*)(?!\w)", re.IGNORECASE)

# Phủ định diễn xuất an toàn để không bắt nhầm cụm bảo vệ "không trợn mắt..."
RE_ACTING_SAFE_NEGATIONS = re.compile(
    r"(?:"
    r"(?:tuyệt\s+đối\s+)?(?:không|tránh|chống)\s+(?:nhăn\s+rúm\s+(?:mặt|trán)|trợn\s+(?:trừng|tròn)?\s*mắt|"
    r"nhe\s+răng|méo\s+(?:mặt|miệng|hàm)|gào\s+thét|la\s+hét|khóc\s+lóc\s+thảm\s+thiết|vò\s+đầu\s+bứt\s+tai|"
    r"đập\s+bàn|vung\s+tay\s+quá\s+khổ|cười\s+ngoác\s+miệng)|"
    r"(?:no|avoid)\s+(?:exaggerated\s+grimace|bulging\s+eyes|flailing\s+arms|screaming)"
    r")",
    re.IGNORECASE | re.UNICODE,
)

# Cụm diễn lố gây méo mặt / rụng ngón AI cần lọc và chuyển hóa
OVERACTING_REWRITE_RULES: tuple[tuple[re.Pattern[str], str, str], ...] = (
    (
        re.compile(r"(?<!\w)(?:gào\s+thét(?:\s+méo\s+mặt)?|la\s+hét(?:\s+om\s+sòm)?|screaming\s+hysterically)(?!\w)", re.I | re.U),
        "nén hơi thở trầm xuống, hàm siết nhẹ có kiểm soát và hạ tông giọng chắc",
        "Hành vi gào thét méo mặt làm vỡ khớp môi AI",
    ),
    (
        re.compile(r"(?<!\w)(?:trợn\s+(?:trừng|tròn|ngược)\s+mắt|mắt\s+trợn\s+ngược|bulging\s+eyes)(?!\w)", re.I | re.U),
        "mở nhẹ khe mắt thêm 10% giữ tròng mắt tĩnh, mi trên ổn định không lộ tròng trắng quá mức",
        "Trợn mắt gây biến dạng đồng tử và mí mắt AI",
    ),
    (
        re.compile(r"(?<!\w)(?:khóc\s+lóc\s+thảm\s+thiết|khóc\s+òa\s+lên|gào\s+khóc)(?!\w)", re.I | re.U),
        "khóe mắt hơi đỏ ửng, rơm rớm mỏng ở viền mi dưới và mím môi kìm nén nửa nhịp",
        "Khóc òa cường điệu làm méo mũi miệng trên video AI",
    ),
    (
        re.compile(r"(?<!\w)(?:nhăn\s+rúm\s+(?:mặt|trán)|méo\s+xệch\s+(?:mặt|miệng)|exaggerated\s+grimace)(?!\w)", re.I | re.U),
        "đầu chân mày khẽ kéo gần 2mm giữ vầng trán phẳng tự nhiên, khóe môi khẽ trễ nhẹ",
        "Nhăn rúm trán làm nứt nếp da giả trên AI",
    ),
    (
        re.compile(r"(?<!\w)(?:cười\s+ngoác\s+miệng|cười\s+hô\s+hố|cười\s+lớn\s+há\s+hốc)(?!\w)", re.I | re.U),
        "nâng khóe môi tự nhiên vừa phải, hé nhẹ nét răng trên gọn gàng và híp nhẹ đuôi mắt",
        "Cười há hốc gây biến dạng hàm răng AI",
    ),
    (
        re.compile(r"(?<!\w)(?:vò\s+đầu\s+bứt\s+tai|đập\s+bàn(?:\s+rầm\s+rầm)?|vung\s+tay\s+vung\s+chân|flailing\s+arms)(?!\w)", re.I | re.U),
        "hai bàn tay thu gọn ngang ngực, ngón tay khép tự nhiên rồi siết nhẹ vào mu bàn tay còn lại",
        "Động tác tay quá khổ gây rụng/dư ngón tay AI",
    ),
    (
        re.compile(r"(?<!\w)(?:nhảy\s+dựng\s+lên|run\s+bần\s+bật\s+toàn\s+thân|cartoonish\s+shock)(?!\w)", re.I | re.U),
        "thân người khựng yên 0.5 giây, vai khẽ nhích nhẹ 1cm theo nhịp hít vào ngắn",
        "Chuyển động giật toàn thân gây nhòe khung hình AI",
    ),
)


# ═══════════════════════════════════════════════════════════════════════
# 2. TỪ ĐIỂN VI BIỂU CẢM & CỬ CHỈ TAY CHÂN CHUẨN ĐẠO DIỄN (18 TRẠNG THÁI)
# ═══════════════════════════════════════════════════════════════════════


@dataclass(frozen=True)
class ActingLexiconEntry:
    """Một mục từ điển vi biểu cảm cơ mặt, ánh mắt và cử chỉ tay chân tinh tế."""

    key: str
    label_vi: str
    category: str
    keywords: tuple[str, ...]
    brow_forehead: str
    eyes_gaze: str
    mouth_jaw: str
    breath_head_posture: str
    hands_arms: str
    feet_lower_body: str
    sku_gesture: str
    anti_overacting: str


# Lưu ý an toàn từ điển: 100% mô tả tránh từ packshot (hộp/lọ/chai/gói/nhãn)
# và tránh từ cấm AVPM (bling/sparkles/lấp lánh/ánh nhũ/kim tuyến/Nha Trang).
MICRO_EXPRESSION_LEXICON: dict[str, ActingLexiconEntry] = {
    "tức_giận_kìm_nén": ActingLexiconEntry(
        key="tức_giận_kìm_nén",
        label_vi="Tức giận kìm nén (Suppressed Anger)",
        category="conflict",
        keywords=("tức giận", "giận dữ", "nổi nóng", "bực bội", "uất ức", "phẫn nộ", "cáu gắt", "suppressed anger", "angry"),
        brow_forehead="đầu hai chân mày khẽ kéo gần nhau khoảng 2mm, vầng trán vẫn phẳng tự nhiên không nhăn rúm",
        eyes_gaze="mi dưới hơi nâng căng 10%, đồng tử giữ tĩnh nhìn thẳng dứt khoát và giảm nhịp chớp mắt",
        mouth_jaw="hai môi khép chạm nhẹ, cơ hàm cắn khẽ tạo đường quai hàm gọn mà không bặm méo môi",
        breath_head_posture="hít một hơi chậm bằng mũi, giữ vai thẳng đứng và cằm hơi thu nhẹ 4 độ",
        hands_arms="bốn ngón tay khép gọn đặt phẳng trên mặt bàn trống hoặc đùi, ngón cái khẽ ấn nhẹ lên đốt ngón trỏ",
        feet_lower_body="hai mũi bàn chân đặt chắc trên sàn, gót chân giữ yên không rung giật",
        sku_gesture="hai tay đặt giữ cạnh bên bao chuẩn theo ảnh tham chiếu trên mặt bàn, ngón tay khép gọn không che mặt trước",
        anti_overacting="không trợn mắt, không nhăn nhúm toàn mặt, không đập bàn hay chỉ trỏ gay gắt",
    ),
    "đau_lòng_kìm_nước_mắt": ActingLexiconEntry(
        key="đau_lòng_kìm_nước_mắt",
        label_vi="Đau lòng kìm nước mắt (Restrained Heartbreak)",
        category="sorrow",
        keywords=("đau lòng", "đau khổ", "buồn bã", "tủi thân", "xót xa", "muốn khóc", "nghẹn ngào", "thương tâm", "heartbroken", "sad"),
        brow_forehead="phần đầu trong chân mày hơi nhướng lên nhẹ 2mm tạo nét trắc ẩn êm ái, đuôi mày thả mềm",
        eyes_gaze="viền mi dưới hơi ẩm đỏ nhẹ như sắp rơm rớm nhưng chưa rơi giọt, ánh nhìn chùng xuống 12 độ rồi khẽ ngước lên",
        mouth_jaw="giữa môi dưới khẽ mím vào trong 0.3 giây rồi thả lỏng nhẹ, khóe miệng hơi trễ rất tinh tế",
        breath_head_posture="nhịp ngực hạ xuống chậm theo hơi thở nén, đầu hơi nghiêng nhẹ 5 độ và vai thả xuôi",
        hands_arms="một bàn tay khẽ đặt lên mu bàn tay còn lại hoặc nắm nhẹ mép vạt áo trước ngực, ngón tay thả mềm",
        feet_lower_body="trọng tâm dồn nhẹ về sau, mũi bàn chân hơi khép sát vào nhau khi đứng hoặc khép gọn dưới ghế",
        sku_gesture="hai bàn tay ôm giữ nhẹ hai bên mẫu tham chiếu ngang tầm ngực dưới, giữ cổ tay ổn định",
        anti_overacting="không khóc nấc méo miệng, không nhíu rúm sống mũi, không lấy tay che kín toàn bộ mặt",
    ),
    "sững_sờ_ngỡ_ngàng": ActingLexiconEntry(
        key="sững_sờ_ngỡ_ngàng",
        label_vi="Sững sờ ngỡ ngàng (Subtle Shock)",
        category="reaction",
        keywords=("sững sờ", "bàng hoàng", "ngỡ ngàng", "bất ngờ", "sốc", "choáng váng", "đứng hình", "shocked", "stunned"),
        brow_forehead="cung chân mày khẽ nhướn lên đều khoảng 2–3mm, trán giữ độ mượt tự nhiên",
        eyes_gaze="mi trên mở rộng thêm 8–10% giữ nguyên nếp mí tự nhiên, đồng tử đứng yên trong 0.6 giây không chớp",
        mouth_jaw="hai môi hé tách nhẹ 2mm trong im lặng, cơ má giữ yên không rơi trễ cằm quá mức",
        breath_head_posture="cả đầu và thân trên khựng lại nửa nhịp, hơi thở dừng ngắn 0.4 giây trước khi khẽ thở ra",
        hands_arms="bàn tay đang cử động bỗng dừng khựng giữa nhịp trong 0.5 giây rồi hạ êm xuống cạnh thân",
        feet_lower_body="bàn chân giữ nguyên tư thế đứng hoặc hơi lùi nhẹ nửa bước chậm rãi khi giữ thăng bằng",
        sku_gesture="hai tay giữ yên mẫu tham chiếu đúng vị trí cũ trong 0.5 giây đứng nhịp, không làm rơi hay rung lắc",
        anti_overacting="không há hốc miệng tròn chữ O, không trợn tròn mắt lộ tròng trắng, không giật nảy cả thân người",
    ),
    "chột_dạ_áy_náy": ActingLexiconEntry(
        key="chột_dạ_áy_náy",
        label_vi="Chột dạ áy náy (Guilty Fluster)",
        category="tension",
        keywords=("chột dạ", "áy náy", "lúng túng", "bối rối", "ngại ngùng", "hối hận", "e ngại", "guilty", "flustered"),
        brow_forehead="chân mày khẽ chớp căng thoáng qua trong 0.2 giây rồi hạ về bình thường",
        eyes_gaze="ánh mắt né khỏi tầm nhìn đối phương 15 độ xuống dưới rồi quay lại nhanh, chớp mắt hai nhịp liên tiếp",
        mouth_jaw="khóe miệng hơi kéo ngang nhẹ kèm động tác nuốt nước bọt khẽ ở cổ họng",
        breath_head_posture="cằm hơi cúi xuống 6 độ, một bên vai hơi thu khép nhẹ vào trong",
        hands_arms="ngón cái tay phải khẽ miết nhẹ đốt ngón tay trái hoặc đầu ngón tay đặt gọn chạm nhẹ mép bàn",
        feet_lower_body="một mũi chân hơi xoay chéo vào trong 10 độ, trọng lượng chuyển êm từ chân trước sang chân sau",
        sku_gesture="đặt gọn mẫu tham chiếu xuống mặt bàn ngay ngắn rồi thu hai tay về đan hờ trước bụng",
        anti_overacting="không đảo mắt lia lịa, không gãi đầu cào tai, không cắn môi chảy máu hay nhăn mặt lố",
    ),
    "nghi_ngờ_dò_xét": ActingLexiconEntry(
        key="nghi_ngờ_dò_xét",
        label_vi="Nghi ngờ dò xét (Quiet Suspicion)",
        category="tension",
        keywords=("nghi ngờ", "hoài nghi", "dò xét", "cảnh giác", "dè chừng", "soi xét", "nghi hoặc", "suspicious"),
        brow_forehead="một bên chân mày khẽ hạ thấp hơn bên kia 1–2mm một cách tự nhiên tinh tế",
        eyes_gaze="khe mắt hơi nheo nhẹ 10% ở mi dưới, đồng tử lia chậm theo đường ngang quan sát thái độ đối phương",
        mouth_jaw="môi khép phẳng, một bên khóe miệng hơi nén lại giữ vẻ kín đáo dò xét",
        breath_head_posture="cằm hơi đẩy nhẹ về phía trước 1cm hoặc đầu nghiêng nhẹ 6 độ sang một bên lắng nghe",
        hands_arms="hai tay khoanh hờ thoải mái dưới ngực hoặc một bàn tay chạm nhẹ cổ tay kia, ngón tay giữ tĩnh",
        feet_lower_body="dáng đứng giữ trọng tâm hơi lùi về gót chân, hai chân đứng vững khoảng cách bằng vai",
        sku_gesture="một tay giữ vững đế mẫu tham chiếu trên bàn, mắt liếc đối chiếu chậm từ người đối diện xuống bàn",
        anti_overacting="không nheo tít mắt như nhắm, không nhếch mép cong quá đà, không hất hàm thô lỗ",
    ),
    "tự_ái_khinh_thường": ActingLexiconEntry(
        key="tự_ái_khinh_thường",
        label_vi="Tự ái lạnh nhạt (Cold Pride / Disdain)",
        category="conflict",
        keywords=("tự ái", "khinh thường", "coi thường", "lạnh nhạt", "hờ hững", "tự tôn", "lạnh lùng", "disdain", "cold"),
        brow_forehead="hai chân mày giữ phẳng ngang cao nhẹ, biểu cảm điềm tĩnh không biểu lộ dao động",
        eyes_gaze="mắt nhìn hơi chếch từ trên xuống 5 độ với mi trên thả hờ tự nhiên, ánh nhìn sắc lạnh gọn",
        mouth_jaw="môi khép gọn, một bên khóe môi nhích rất nhẹ dưới 2mm rồi dừng hẳn",
        breath_head_posture="sống lưng thẳng đứng, cằm hơi ngẩng 4 độ và xoay nhẹ đầu 10 độ sang phía khác sau khi dứt ý",
        hands_arms="cổ tay thả lỏng gọn bên hông hoặc đặt một bàn tay lên tay vịn ghế với các ngón khép thẳng",
        feet_lower_body="đứng thẳng giữ khoảng cách tôn nghiêm, chân trụ vững hoặc ngồi vắt chéo gối ngay ngắn",
        sku_gesture="chỉ chạm đầu ngón tay gọn vào cạnh mẫu tham chiếu rồi thu tay về giữ khoảng cách điềm tĩnh",
        anti_overacting="không bĩu môi cong vẹo, không trợn mắt khinh khỉnh kiểu hoạt hình, không khoanh tay cứng đơ",
    ),
    "bất_lực_buông_xuôi": ActingLexiconEntry(
        key="bất_lực_buông_xuôi",
        label_vi="Bất lực buông xuôi (Helpless Resignation)",
        category="sorrow",
        keywords=("bất lực", "tuyệt vọng", "mệt mỏi", "buông xuôi", "chán nản", "cạn lời", "bế tắc", "helpless", "resigned"),
        brow_forehead="vùng trán và chân mày thả lỏng trễ nhẹ, mất lực căng cơ mặt",
        eyes_gaze="ánh mắt rơi chậm xuống mặt bàn trống phía trước, nhịp chớp mắt kéo dài hơn bình thường nửa giây",
        mouth_jaw="môi hé nhẹ 1–2mm khi thở hắt ra êm không thành tiếng rồi khép lại chậm rãi",
        breath_head_posture="hai vai rũ nhẹ xuống 1.5cm trong nhịp thở dài chậm, đầu khẽ lắc nhẹ rất nhỏ rồi dừng",
        hands_arms="hai lòng bàn tay mở nhẹ úp xuống đùi hoặc thả buông dọc cạnh bàn, ngón tay cong thả tự nhiên",
        feet_lower_body="bàn chân thả lỏng chạm phẳng sàn nhà, gối hơi trùng khi đứng hoặc tựa lưng nhẹ vào thành ghế",
        sku_gesture="buông nhẹ hai bàn tay khỏi cạnh mẫu tham chiếu và đặt nằm yên ngay ngắn trên mặt bàn",
        anti_overacting="không gục mặt rũ rượi mất khuôn mặt anchor, không thở dốc phồng má, không vung tay bỏ cuộc",
    ),
    "lo_lắng_bất_an": ActingLexiconEntry(
        key="lo_lắng_bất_an",
        label_vi="Lo lắng bất an (Anxious Worry)",
        category="tension",
        keywords=("lo lắng", "bất an", "sốt ruột", "căng thẳng", "hồi hộp", "sợ hãi", "bồn chồn", "worried", "anxious"),
        brow_forehead="hai đầu chân mày hơi nhíu nhẹ hướng vào giữa tạo độ băn khoăn dịu mà không gấp nếp sâu",
        eyes_gaze="đồng tử chuyển chậm giữa đối phương và khoảng không phía trước 1–2 nhịp, mi mắt hơi chớp nhanh",
        mouth_jaw="môi dưới chạm nhẹ răng trên trong khoảnh khắc ngắn rồi nhả về trạng thái khép hờ",
        breath_head_posture="nhịp thở nông hơn bình thường ở phần ngực trên, vai hơi nhấc nhẹ 5mm rồi hạ",
        hands_arms="hai bàn tay đan nhẹ trước bụng hoặc các ngón tay chạm khẽ vào nhau ở cổ tay với biên độ nhỏ 1cm",
        feet_lower_body="trọng tâm hơi dồn về mũi bàn chân sẵn sàng di chuyển, hai chân đứng gần nhau tự nhiên",
        sku_gesture="một tay giữ nhẹ mẫu tham chiếu, tay còn lại khẽ đỡ dưới đáy gọn gàng ổn định",
        anti_overacting="không cắn móng tay, không run rẩy giật toàn thân, không mở mắt hoảng loạn quá mức",
    ),
    "xúc_động_biết_ơn": ActingLexiconEntry(
        key="xúc_động_biết_ơn",
        label_vi="Xúc động biết ơn (Moved Gratitude)",
        category="warmth",
        keywords=("xúc động", "cảm động", "biết ơn", "rưng rưng", "trân trọng", "ấm lòng", "thương cảm", "moved", "grateful"),
        brow_forehead="cung chân mày nâng nhẹ mềm mại ở phần trong, cơ trán thả thư giãn",
        eyes_gaze="ánh mắt nhìn thẳng ấm áp vào người đối diện, khóe mắt hơi ửng sáng tự nhiên và chớp chậm trân trọng",
        mouth_jaw="khóe miệng nhếch nhẹ thành nụ cười nhỏ kín đáo xen lẫn nhịp mím môi ấm áp",
        breath_head_posture="đầu gật chậm 1 nhịp dứt khoát khoảng 5 độ bày tỏ sự đón nhận chân thành",
        hands_arms="một tay khẽ đặt lên mu bàn tay người đối diện hoặc đặt nhẹ bàn tay mở lên vùng tim ngang ngực",
        feet_lower_body="thân người hơi nghiêng nhẹ 3 độ về phía người đối thoại, hai chân đứng êm giữ trục ổn định",
        sku_gesture="hai tay đón giữ trân trọng hai bên mẫu tham chiếu ở khoảng cách ngang ngực an toàn",
        anti_overacting="không khóc lóc òa vỡ mặt, không cúi gập người quá sâu mất khuôn mặt, không cười méo",
    ),
    "vui_mừng_tinh_tế": ActingLexiconEntry(
        key="vui_mừng_tinh_tế",
        label_vi="Vui mừng tinh tế (Warm Genuine Joy)",
        category="warmth",
        keywords=("vui mừng", "hạnh phúc", "phấn khởi", "rạng rỡ", "hân hoan", "mỉm cười", "tươi tắn", "cười nhẹ", "happy", "joyful"),
        brow_forehead="chân mày thả thoáng nâng nhẹ 1mm tạo thần thái tươi sáng rạng rỡ",
        eyes_gaze="khóe mắt cong nhẹ tự nhiên (Duchenne nhẹ ở cơ vòng mi), giữ nguyên hình dáng mắt anchor",
        mouth_jaw="hai khóe miệng nâng cân đối tự nhiên, mỉm cười nhẹ hoặc hé nụ cười gọn không lộ quá nhiều lợi",
        breath_head_posture="nhịp thở nhẹ nhàng, cằm nâng tự nhiên và đầu khẽ nghiêng ấm áp 4 độ",
        hands_arms="bàn tay mở lòng hướng lên nhẹ ở biên độ nhỏ 12cm trong vùng an toàn trước thân",
        feet_lower_body="dáng đứng thoải mái linh hoạt, mũi chân hướng tự nhiên về phía người đối thoại",
        sku_gesture="một tay nâng nhẹ đế, một tay đỡ bên hông mẫu tham chiếu hướng rõ mặt chính ra phía trước",
        anti_overacting="không cười ngoác miệng, không nhe răng cứng đơ, không vỗ tay nhảy nhót cường điệu",
    ),
    "tự_hào_tự_tin": ActingLexiconEntry(
        key="tự_hào_tự_tin",
        label_vi="Tự hào đĩnh đạc (Dignified Confidence)",
        category="authority",
        keywords=("tự hào", "tự tin", "bản lĩnh", "kiêu hãnh", "đĩnh đạc", "điềm tĩnh", "sang trọng", "proud", "confident"),
        brow_forehead="chân mày cân đối sắc nét, khoảng giữa hai mày thư giãn tạo khí chất làm chủ tình huống",
        eyes_gaze="ánh mắt nhìn thẳng ổn định với tốc độ chuyển hướng chậm rãi tự chủ, mi mắt rõ nét",
        mouth_jaw="nụ cười điềm tĩnh mỉm nhẹ cân xứng, giữ nét miệng sang trọng khi không thoại",
        breath_head_posture="cột sống vươn thẳng, hai vai mở rộng cân bằng, cổ và đầu giữ trục vững vàng",
        hands_arms="cử chỉ bàn tay mở ngang tầm ngực trên, đường di chuyển tay chậm và dừng lại dứt điểm gọn gàng",
        feet_lower_body="tư thế đứng vững chãi hai chân rộng vừa phải, giữ trục cơ thể ổn định tuyệt đối",
        sku_gesture="tay nâng mẫu tham chiếu ngang tầm vai trái/phải trong vùng an toàn, cổ tay thẳng trang nhã",
        anti_overacting="không hất cằm quá cao ngạo mạn, không cười gượng cứng, không vung tay ra ngoài khung hình",
    ),
    "kiên_quyết_dứt_khoát": ActingLexiconEntry(
        key="kiên_quyết_dứt_khoát",
        label_vi="Kiên quyết dứt khoát (Firm Resolve)",
        category="authority",
        keywords=("kiên quyết", "dứt khoát", "quả quyết", "nghiêm nghị", "cứng rắn", "khẳng định", "chắc chắn", "determined", "firm"),
        brow_forehead="chân mày hạ ổn định ngang vững, không nhíu gắt hay gồng cơ trán",
        eyes_gaze="đồng tử khóa thẳng điểm nhìn không dao động trong suốt nhịp câu nói",
        mouth_jaw="phát âm gọn tròn vành rõ chữ; khi dứt câu môi khép dứt khoát trong 0.3 giây",
        breath_head_posture="thân trên ổn định không lắc lư, đầu gật một nhịp nhỏ gọn gàng để nhấn ý cuối",
        hands_arms="cạnh bàn tay khép thẳng làm động tác nhấn nhịp xuống một lần gọn 8cm rồi dừng yên",
        feet_lower_body="hai bàn chân đặt bám phẳng sàn, không nhún hay đung đưa người",
        sku_gesture="đặt dứt khoát mẫu tham chiếu ngay ngắn vào tâm mặt bàn và giữ tay cạnh bên trong 0.5 giây",
        anti_overacting="không chỉ thẳng ngón tay vào mặt người xem, không bặm môi méo cằm, không đập bàn",
    ),
    "đồng_cảm_lắng_nghe": ActingLexiconEntry(
        key="đồng_cảm_lắng_nghe",
        label_vi="Đồng cảm lắng nghe (Empathetic Listening)",
        category="warmth",
        keywords=("đồng cảm", "lắng nghe", "thấu hiểu", "ân cần", "dịu dàng", "nhẫn nại", "gật đầu", "empathetic", "listening"),
        brow_forehead="chân mày thả mềm, đôi lúc khẽ nhướn 1mm ở đầu mày để thể hiện sự chú tâm",
        eyes_gaze="ánh mắt nhìn dịu vào vùng mắt người nói, chớp mắt chậm rãi đều đặn tự nhiên",
        mouth_jaw="môi khép tự nhiên mềm mại, khóe miệng giữ đường cong thân thiện nhẹ nhàng",
        breath_head_posture="đầu hơi nghiêng 4 độ lắng nghe và gật nhẹ 1–2 nhịp nhỏ êm ái đúng khoảng ngắt câu",
        hands_arms="hai bàn tay đan nhẹ đặt trên mặt bàn trống hoặc trên đùi, sẵn sàng mở nhẹ đáp lời",
        feet_lower_body="dáng ngồi hoặc đứng hướng 15 độ về phía người đối thoại, giữ trục cơ thể yên tĩnh",
        sku_gesture="một tay chạm nhẹ ổn định cạnh mẫu tham chiếu trên bàn trong lúc chăm chú gật đầu nghe",
        anti_overacting="không gật đầu liên tục như máy, không mở miệng cười toe toét khi người khác đang buồn",
    ),
    "tư_vấn_chuyên_gia": ActingLexiconEntry(
        key="tư_vấn_chuyên_gia",
        label_vi="Tư vấn chuyên gia tin cậy (Credible Expert)",
        category="authority",
        keywords=("tư vấn", "giải thích", "chuyên gia", "dược sĩ", "chuyên môn", "thuyết phục", "tin cậy", "hướng dẫn", "expert", "explain"),
        brow_forehead="trán sáng thư giãn, chân mày linh hoạt nhẹ theo các từ khóa trọng tâm",
        eyes_gaze="ánh nhìn sáng rõ, tập trung dứt khoát vào người nghe hoặc đúng tâm ống kính khi chia sẻ mẹo",
        mouth_jaw="khẩu hình rõ tiếng Việt tự nhiên, giữ nụ cười thân thiện nhẹ ở cuối câu chốt",
        breath_head_posture="vai thẳng cân đối, nhịp thở đều giúp câu nói mạch lạc không gấp gáp",
        hands_arms="hai bàn tay mở lòng hướng vào nhau khoảng cách 20cm trước ngực, đếm nhịp nhẹ 1–2–3 bằng động tác tay êm",
        feet_lower_body="tư thế đứng cân bằng hai chân hoặc ngồi ngay ngắn lưng thẳng cách tựa ghế 5cm",
        sku_gesture="tay trái đỡ gọn dưới đáy, tay phải chỉ nhẹ bằng hai ngón khép về phía cạnh bên mẫu tham chiếu mà không che chữ",
        anti_overacting="không vung tay quá vai che khuất cổ mặt, không chớp mắt liên hồi, không gồng cứng như người máy",
    ),
    "nhẫn_nhịn_lễ_phép": ActingLexiconEntry(
        key="nhẫn_nhịn_lễ_phép",
        label_vi="Nhẫn nhịn lễ phép (Patient Restraint)",
        category="restraint",
        keywords=("nhẫn nhịn", "chịu đựng", "nín nhịn", "lễ phép", "khép nép", "nhún nhường", "cam chịu", "patient", "humble"),
        brow_forehead="chân mày giữ êm hơi hạ nhẹ, không biểu lộ kháng cự trên trán",
        eyes_gaze="ánh mắt nhìn chếch xuống góc 15 độ trong 0.5 giây rồi mới khẽ ngước nhìn lại dịu dàng",
        mouth_jaw="môi khép êm không mím quá chặt, khóe miệng giữ bình tĩnh trước khi đáp lễ",
        breath_head_posture="đầu hơi cúi nhẹ 6 độ bày tỏ kính trọng, hai vai khép gọn giữ phong thái điềm đạm",
        hands_arms="hai bàn tay đặt chồng gọn lên nhau phía trước bụng hoặc trên đùi, ngón tay khép khít tự nhiên",
        feet_lower_body="hai chân khép gọn song song ngay ngắn trên sàn",
        sku_gesture="hai tay nâng giữ mẫu tham chiếu dâng nhẹ bằng cả hai bàn tay với cổ tay thu gọn",
        anti_overacting="không trợn mắt lườm nguýt sau lưng, không gù lưng sụp vai quá mức, không cắn môi méo",
    ),
    "ngập_ngừng_do_dự": ActingLexiconEntry(
        key="ngập_ngừng_do_dự",
        label_vi="Ngập ngừng do dự (Quiet Hesitation)",
        category="tension",
        keywords=("ngập ngừng", "do dự", "lưỡng lự", "chần chừ", "phân vân", "ngại nói", "khó nói", "hesitant", "hesitate"),
        brow_forehead="đầu chân mày khẽ nhấc rất nhẹ trong khoảnh khắc chuẩn bị mở lời",
        eyes_gaze="ánh nhìn dừng nửa nhịp ở vùng vai người đối diện rồi mới chuyển sang nhìn thẳng vào mắt",
        mouth_jaw="môi hơi hé chuẩn bị phát âm trong 0.3 giây rồi khép lại thoáng qua trước khi cất lời nhỏ",
        breath_head_posture="hít hơi ngắn nhẹ qua mũi, thân người hơi nghiêng tới rồi dừng lại nửa nhịp",
        hands_arms="bàn tay khẽ nhấc lên khỏi mặt bàn 2cm rồi lại đặt nhẹ xuống như đang cân nhắc lời nói",
        feet_lower_body="một chân bước nửa nhịp ngắn rồi chững lại giữ nguyên khoảng cách",
        sku_gesture="các ngón tay khẽ chạm nhẹ vào mép mẫu tham chiếu trên bàn rồi dừng lại nửa nhịp",
        anti_overacting="không ấp úng giật miệng liên hồi, không vung vẩy tay phân vân quá mức",
    ),
    "nhẹ_nhõm_thở_phào": ActingLexiconEntry(
        key="nhẹ_nhõm_thở_phào",
        label_vi="Nhẹ nhõm thở phào (Quiet Relief)",
        category="warmth",
        keywords=("nhẹ nhõm", "thở phào", "yên tâm", "thanh thản", "bình yên", "trút gánh", "relieved", "relief"),
        brow_forehead="các cơ vùng trán và giữa hai chân mày giãn phẳng ra rõ rệt",
        eyes_gaze="mi mắt trên hạ xuống một nhịp chớp chậm sâu 0.4 giây rồi mở lại trong sáng dịu êm",
        mouth_jaw="môi hé nhẹ 2mm thả hơi thở ra êm ái rồi khép thành đường cười nhẹ thanh thản",
        breath_head_posture="hai vai hạ xuôi 1.5cm theo nhịp thở ra dài, cổ và lưng thả thoải mái",
        hands_arms="các ngón tay đang khép khẽ duỗi thả mềm trên mặt bàn trống hoặc trên đầu gối",
        feet_lower_body="hai chân thả lỏng thoải mái trên mặt sàn, cơ bắp thư giãn",
        sku_gesture="đặt mẫu tham chiếu yên vị trên bàn, hai tay thu gọn thả lỏng nhẹ bên cạnh",
        anti_overacting="không ngửa cổ lên trời thở hắt phồng má, không thả người ngã ngửa ra ghế",
    ),
    "bình_thản_nội_tâm": ActingLexiconEntry(
        key="bình_thản_nội_tâm",
        label_vi="Bình thản nội tâm (Calm Inner Focus)",
        category="neutral",
        keywords=("bình thản", "nội tâm", "suy nghĩ", "trầm ngâm", "suy tư", "giữ yên", "lặng lẽ", "bình tĩnh", "calm", "contemplative"),
        brow_forehead="cơ trán và cung chân mày cân đối ở trạng thái nghỉ tự nhiên",
        eyes_gaze="ánh nhìn ổn định có chiều sâu, giữ nhịp chớp mắt tự nhiên mỗi 3–4 giây",
        mouth_jaw="môi khép tự nhiên, cơ hàm thả mềm không căng cứng",
        breath_head_posture="hơi thở đều đặn êm, đầu và vai giữ trục cân bằng ổn định theo hướng nhìn",
        hands_arms="hai bàn tay đặt gọn trên mặt bàn trống hoặc dọc thân với các ngón khép tự nhiên",
        feet_lower_body="tư thế đứng hoặc ngồi vững cân bằng, hai bàn chân giữ yên trên sàn",
        sku_gesture="hai tay đặt giữ ổn định cạnh mẫu tham chiếu trên bàn hoặc trước ngực trong vùng an toàn",
        anti_overacting="không đơ cứng như tượng sáp, giữ vi chuyển động nhịp thở tự nhiên",
    ),
}

BRAND_ACTING_PROFILES: dict[str, dict[str, str]] = {
    "K4": {
        "style": (
            "Phim ngắn drama gia đình Việt Nam photorealistic live-action, ánh sáng tự nhiên ấm áp chân thực, "
            "cận cảnh vi biểu cảm làm chủ đạo (70-80%), màu da thật trung tính, 0% hoạt hình hay CGI giả."
        ),
        "acting_tone": "Diễn xuất nội tâm tiết chế điện ảnh, ưu tiên ánh mắt và vi chuyển động môi/vai/tay thay cho biểu cảm cường điệu.",
        "negative": (
            "no text, no letters, no subtitles, no watermark, no random logos, no CGI look, "
            "no distorted hands, no extra fingers, no exaggerated grimace, không thêm người lạ ngoài kịch bản."
        ),
    },
    "HTPM": {
        "style": (
            "Cinematic commercial wellness-beauty photography, ánh sáng studio ngọc trai & champagne-gold ấm, "
            "làn da mịn tự nhiên giữ cấu trúc lỗ chân lông, photorealistic commercial finish."
        ),
        "acting_tone": "Thần thái Chủ tịch Hằng điềm tĩnh sang trọng, lưng vai thẳng chuẩn mực, cử chỉ tay gọn trong khung ngực và nụ cười kiểm soát tinh tế.",
        "negative": (
            "no text, no letters, no numbers, no subtitles, no watermark, no random logos, "
            "no harsh clinical blue, no distorted hands, no extra fingers, no exaggerated grimace."
        ),
    },
    "AVPM": {
        "style": (
            "Video sinh hoạt đời thường Việt Nam sạch sẽ chân thực, ánh sáng ban ngày tự nhiên tại bếp/phòng khách, "
            "nhịp cắt gọn gàng, diễn xuất gần gũi tin cậy với nhân vật Chị Hằng."
        ),
        "acting_tone": "Diễn xuất gần gũi chân thành chuẩn Dược sĩ Chị Hằng, gật đầu đồng cảm vừa phải, cử chỉ tay minh họa chậm rãi rõ ràng trong vùng trắng an toàn.",
        "negative": (
            "không chữ, không phụ đề, không logo lạ, không watermark, ánh sáng tự nhiên sạch sẽ, "
            "0% hiệu ứng hạt sáng nhân tạo, không ánh nhũ, không bối cảnh du lịch biển, không nhăn mặt quá lố."
        ),
    },
    "GENERAL": {
        "style": (
            "Photorealistic live-action cinematography, ánh sáng điện ảnh tự nhiên nhất quán giữa các cảnh, "
            "chi tiết mắt, vi biểu cảm và cử chỉ tay chân sắc nét."
        ),
        "acting_tone": "Diễn xuất tự nhiên tiết chế theo chuẩn điện ảnh thực tế, mọi cử chỉ có động cơ rõ ràng.",
        "negative": (
            "no text, no letters, no subtitles, no watermark, no random logos, "
            "no distorted hands, no extra fingers, no exaggerated grimace, no sudden costume change."
        ),
    },
}


# ═══════════════════════════════════════════════════════════════════════
# 3. TIỆN ÍCH CHUẨN HÓA, ĐỌC/GHI ATOMIC & TÍNH GIÂY TỐI ƯU
# ═══════════════════════════════════════════════════════════════════════


def nfc(value: object) -> str:
    """Chuẩn hóa chuỗi về Unicode NFC gọn khoảng trắng."""
    return normalize("NFC", value.strip()) if isinstance(value, str) else ""


def comparable(value: object) -> str:
    """Chuẩn hóa chuỗi để so khớp không phân biệt hoa/thường."""
    return " ".join(nfc(value).casefold().split())


def _clean_spacing(text: str) -> str:
    cleaned = re.sub(r"[ \t]{2,}", " ", text)
    cleaned = re.sub(r"\s+([,.;:!?])", r"\1", cleaned)
    cleaned = re.sub(r"([,.;:!?])\s*([,.;:!?])+", r"\1", cleaned)
    lines = [line.strip() for line in cleaned.splitlines()]
    return "\n".join(line for line in lines if line).strip()


def write_json_atomic(path: Path, payload: Any) -> None:
    """Ghi tệp JSON UTF-8 an toàn theo kiểu atomic replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    tmp_path: Path | None = None
    try:
        with NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="\n", dir=path.parent, delete=False
        ) as tmp:
            tmp_path = Path(tmp.name)
            tmp.write(raw)
        tmp_path.replace(path)
    finally:
        if tmp_path is not None and tmp_path.exists():
            tmp_path.unlink(missing_ok=True)


def calc_optimal_flow_seconds(
    dialogue: Any = None,
    action_seconds: float | int = 0.0,
) -> tuple[int, int]:
    """Tính số giây tối ưu `[1..15]` dựa trên âm tiết tiếng Việt + nhịp hành động."""
    syllables = 0
    if isinstance(dialogue, str):
        syllables = len(re.findall(r"[^\W_]+", nfc(dialogue), flags=re.UNICODE))
    elif isinstance(dialogue, list):
        for entry in dialogue:
            if isinstance(entry, dict):
                line = nfc(entry.get("text") or entry.get("line"))
            elif isinstance(entry, (tuple, list)) and len(entry) >= 2:
                line = nfc(entry[1])
            elif isinstance(entry, str):
                line = nfc(entry)
            else:
                line = ""
            syllables += len(re.findall(r"[^\W_]+", line, flags=re.UNICODE))
    act = float(action_seconds) if isinstance(action_seconds, (int, float)) and action_seconds >= 0 else 0.0
    if syllables == 0 and act == 0.0:
        act = 3.0
    raw = syllables / SYLLABLES_PER_SECOND + act
    return max(MIN_SECONDS, min(MAX_SECONDS, int(math.ceil(raw)))), syllables


# ═══════════════════════════════════════════════════════════════════════
# 4. KIỂM ĐỊNH SKU_REF, 3 INGREDIENTS, AVPM 0% BLING, SAFE ZONE & ĐẦU RA
# ═══════════════════════════════════════════════════════════════════════


def _extract_raw_token(raw_value: str) -> str:
    text = nfc(raw_value)
    m_node = RE_NODE_MENTION.fullmatch(text)
    if m_node:
        text = nfc(m_node.group(1))
    elif text.lower().startswith("@node:"):
        text = nfc(text.split(":", 1)[1])
    if "=" in text:
        text = text.split("=", 1)[0].strip()
    return text


def is_authentic_sku_ref(ref_id: str, path: str = "", name: str = "") -> bool:
    """Xác thực mã hoặc đường dẫn có phải ảnh sản phẩm thật `SKU_REF` / `SP_*_CUTOUT.png`."""
    candidates = [nfc(ref_id), Path(nfc(path)).name if path else "", nfc(name)]
    for cand in candidates:
        if not cand:
            continue
        stem = Path(cand).stem.upper() if "." in cand else cand.upper()
        if stem == "SKU_REF" or stem.startswith("SKU_REF-") or stem.startswith("SKU_REF_"):
            return True
        if RE_SKU_CUTOUT_FILE.fullmatch(cand):
            return True
        if "." not in cand and RE_SKU_ID.fullmatch(stem) and stem.startswith("SP_"):
            return True
    return False


def analyze_refs_and_ingredients(
    raw_refs: Sequence[Any] | None,
    raw_ingredients: Sequence[Any] | None = None,
    extra_texts: Sequence[str] = (),
) -> dict[str, Any]:
    """Khử trùng `@[node:...]` Thành phần, kẹp tối đa 3 slot & kiểm tra `SKU_REF`."""
    merged: list[dict[str, Any]] = []
    seen: set[str] = set()
    dups_removed: list[str] = []
    suspicious_non_cutout: list[str] = []

    def _add(entry: Any) -> None:
        if isinstance(entry, dict):
            raw_id = nfc(entry.get("id") or entry.get("node_id") or entry.get("name") or entry.get("path"))
            rpath = nfc(entry.get("path"))
            rname = nfc(entry.get("name")) or (Path(rpath).name if rpath else "")
        elif isinstance(entry, str):
            raw_id = nfc(entry)
            rpath = raw_id if ("/" in raw_id or "\\" in raw_id or "." in raw_id) else ""
            rname = Path(rpath).name if rpath else ""
        else:
            return
        if not raw_id:
            return
        token = _extract_raw_token(raw_id)
        is_file = "/" in token or "\\" in token or token.lower().endswith((".png", ".jpg", ".jpeg", ".webp"))
        ref_id = Path(token).stem.upper() if is_file else token.upper()
        mention_id = ref_id if is_file else token
        key = ref_id.casefold()
        if key in seen:
            dups_removed.append(mention_id)
            return
        seen.add(key)
        is_sku = is_authentic_sku_ref(ref_id, rpath, rname)
        if not is_sku:
            probe = rpath or token
            if RE_PRODUCT_LIKE_FILE.search(probe):
                suspicious_non_cutout.append(probe)
        merged.append({
            "id": ref_id,
            "mention_id": mention_id,
            "path": rpath,
            "name": rname or ref_id,
            "is_sku": is_sku,
        })

    for src in (raw_refs or (), raw_ingredients or ()):
        for item in src:
            _add(item)
    for txt in extra_texts:
        if not txt:
            continue
        for m in RE_NODE_MENTION.finditer(txt):
            _add(m.group(0))
        for m in RE_SHORT_MENTION.finditer(txt):
            _add(m.group(1))

    skus = [r for r in merged if r["is_sku"]]
    others = [r for r in merged if not r["is_sku"]]
    if len(merged) <= MAX_INGREDIENTS:
        selected = merged
        dropped: list[dict[str, Any]] = []
    else:
        selected = []
        if skus:
            selected.append(skus[0])
        settings = [r for r in others if r["id"].startswith(("BO-", "BG-", "ENV-"))]
        rest = [r for r in others if not r["id"].startswith(("BO-", "BG-", "ENV-"))] + skus[1:]
        for cand in (settings[:1] + rest + settings[1:]):
            if len(selected) >= MAX_INGREDIENTS:
                break
            if cand not in selected:
                selected.append(cand)
        sel_ids = {s["id"] for s in selected}
        dropped = [r for r in merged if r["id"] not in sel_ids]

    return {
        "selected": selected,
        "dropped": [d["id"] for d in dropped],
        "duplicates_removed": dups_removed,
        "has_sku_ref": any(r["is_sku"] for r in selected),
        "sku_refs": [r["name"] for r in selected if r["is_sku"]],
        "suspicious_non_cutout_refs": suspicious_non_cutout,
        "ingredient_ids": [r["id"] for r in selected],
        "reference_node_ids": [r["mention_id"] for r in selected],
        "ingredient_mentions": [f"@[node:{r['mention_id']}]" for r in selected],
    }


def detect_packshot_terms(text: str) -> list[str]:
    """Phát hiện từ khóa mô tả bao bì/hộp/lọ (bảo toàn ranh giới từ tiếng Việt)."""
    cleaned = nfc(text).replace(EMPTY_TABLE_LOCK_FULL, " ").replace(PACKSHOT_LOCK, " ")
    return sorted({m.group(0).casefold() for m in RE_PACKSHOT_TERMS.finditer(cleaned)})


def scrub_packshot_terms(text: str) -> tuple[str, list[str]]:
    """Quét xóa từ khóa hộp/lọ/bao bì giả khi thiếu `SKU_REF`."""
    found: list[str] = []

    def _sub(match: re.Match[str]) -> str:
        found.append(match.group(0))
        return " "

    out = RE_PACKSHOT_TERMS.sub(_sub, nfc(text))
    return _clean_spacing(out), found


def detect_avpm_blocked_terms(text: str) -> list[str]:
    """Phát hiện từ khóa Bling/Sparkles/Nha Trang bị cấm trên thương hiệu AVPM."""
    cleaned = RE_AVPM_SAFE_NEGATIONS.sub(" ", nfc(text))
    return sorted({m.group(0).casefold() for m in RE_AVPM_BLOCKED_TERMS.finditer(cleaned)})


def scrub_avpm_blocked_terms(text: str) -> tuple[str, list[str]]:
    """Loại bỏ từ khóa Bling/Sparkles/Nha Trang cho AVPM (bảo toàn cụm phủ định an toàn)."""
    found: list[str] = []
    preserved: dict[str, str] = {}

    def _hold_safe(match: re.Match[str]) -> str:
        token = f"__AVPM_SAFE_{len(preserved)}__"
        preserved[token] = match.group(0)
        return token

    def _sub(match: re.Match[str]) -> str:
        found.append(match.group(0))
        return " "

    staged = RE_AVPM_SAFE_NEGATIONS.sub(_hold_safe, nfc(text))
    out = RE_AVPM_BLOCKED_TERMS.sub(_sub, staged)
    for token, original in preserved.items():
        out = out.replace(token, original)
    return _clean_spacing(out), found


def scrub_exaggerated_acting(text: str) -> tuple[str, list[dict[str, str]]]:
    """Phát hiện và chuyển hóa mô tả diễn xuất cường điệu gây lỗi nhăn mặt AI."""
    preserved: dict[str, str] = {}

    def _hold_safe(match: re.Match[str]) -> str:
        token = f"__ACT_SAFE_{len(preserved)}__"
        preserved[token] = match.group(0)
        return token

    out = RE_ACTING_SAFE_NEGATIONS.sub(_hold_safe, nfc(text))
    flagged: list[dict[str, str]] = []

    for pattern, replacement, reason in OVERACTING_REWRITE_RULES:
        def _replace(match: re.Match[str], repl: str = replacement, rsn: str = reason) -> str:
            flagged.append({
                "matched": match.group(0),
                "rewritten_to": repl,
                "reason": rsn,
            })
            return repl

        out = pattern.sub(_replace, out)

    for token, original in preserved.items():
        out = out.replace(token, original)
    return _clean_spacing(out), flagged


def check_9x16_safe_zone_boxes(boxes: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """Kiểm tra tọa độ UI/Overlay/Face/Gesture theo đúng 5 Vùng Đen Cấm 9:16 (1080x1920)."""
    violations: list[dict[str, Any]] = []
    for idx, box in enumerate(boxes):
        if not isinstance(box, dict):
            continue
        label = nfc(box.get("label") or box.get("name") or f"overlay_{idx + 1}")
        if all(k in box for k in ("x1", "y1", "x2", "y2")):
            x1, y1, x2, y2 = int(box["x1"]), int(box["y1"]), int(box["x2"]), int(box["y2"])
        elif all(k in box for k in ("x", "y")) and ("width" in box or "w" in box) and ("height" in box or "h" in box):
            x1 = int(box["x"])
            y1 = int(box["y"])
            x2 = x1 + int(box.get("width", box.get("w", 0)))
            y2 = y1 + int(box.get("height", box.get("h", 0)))
        else:
            continue

        reasons: list[str] = []
        if y1 < SAFE_9X16_Y_MIN:
            reasons.append(f"Chạm vùng đen Đỉnh (y1={y1} < {SAFE_9X16_Y_MIN})")
        if y2 > SAFE_9X16_Y_MAX:
            reasons.append(f"Chạm vùng đen Đáy (y2={y2} > {SAFE_9X16_Y_MAX})")
        if x1 < SAFE_9X16_X_MIN:
            reasons.append(f"Chạm lề Trái (x1={x1} < {SAFE_9X16_X_MIN})")
        if y1 < SAFE_9X16_Y_SPLIT_INTERACTION and x2 > SAFE_9X16_X_MAX_UPPER:
            reasons.append(f"Chạm lề Phải trên (x2={x2} > {SAFE_9X16_X_MAX_UPPER})")
        if y2 >= SAFE_9X16_Y_SPLIT_INTERACTION and x2 > SAFE_9X16_X_MAX_LOWER:
            reasons.append(
                f"Chạm cột nút tương tác Phải-Dưới (x2={x2} > {SAFE_9X16_X_MAX_LOWER} khi y2={y2} >= {SAFE_9X16_Y_SPLIT_INTERACTION})"
            )

        if reasons:
            violations.append({
                "label": label,
                "box": [x1, y1, x2, y2],
                "reasons": reasons,
            })
    return violations


def compute_9x16_acting_safe_boxes(shot_size: str) -> dict[str, Any]:
    """Sinh khung an toàn 9:16 cho khuôn mặt, vùng cử chỉ tay và phụ đề."""
    if shot_size in TIGHT_SHOT_SIZES:
        face_box = {"x1": 210, "y1": 330, "x2": 780, "y2": 840}
        hand_box = {"x1": 150, "y1": 870, "x2": 820, "y2": 1310}
    else:
        face_box = {"x1": 230, "y1": 310, "x2": 760, "y2": 740}
        hand_box = {"x1": 140, "y1": 760, "x2": 840, "y2": 1290}
    subtitle_box = {"x1": 90, "y1": 1340, "x2": 770, "y2": 1520}
    return {
        "safe_zone_bounds": {
            "x_min": SAFE_9X16_X_MIN,
            "x_max_upper": SAFE_9X16_X_MAX_UPPER,
            "x_max_lower": SAFE_9X16_X_MAX_LOWER,
            "y_min": SAFE_9X16_Y_MIN,
            "y_max": SAFE_9X16_Y_MAX,
        },
        "face_safe_box": face_box,
        "hand_gesture_safe_box": hand_box,
        "subtitle_safe_box": subtitle_box,
    }


def validate_delivery_names(
    brand: str,
    title_vi: str,
    date_yymmdd: str,
    custom_vertical: str = "",
    custom_horizontal: str = "",
    custom_horizontal_subdir: str | None = None,
) -> dict[str, Any]:
    """Sinh và kiểm tra chuẩn tên `<YYMMDD> <Thương hiệu> <tên tiếng Việt> final.mp4` + `Ngang\\`."""
    brand_label = brand if brand != "GENERAL" else "Studio"
    clean_title = nfc(title_vi) or "diễn xuất vi biểu cảm"
    default_name = f"{date_yymmdd} {brand_label} {clean_title} final.mp4"
    v_name = nfc(custom_vertical) or default_name
    h_name = nfc(custom_horizontal) or default_name
    h_subdir = "Ngang\\" if custom_horizontal_subdir is None else nfc(custom_horizontal_subdir)

    errors: list[str] = []
    for ratio_lbl, fname in (("9:16", v_name), ("16:9", h_name)):
        if not RE_DELIVERY_FILENAME.fullmatch(fname) or "_" in fname:
            errors.append(
                f"Tên file {ratio_lbl} '{fname}' chưa đúng chuẩn '<YYMMDD> <Thương hiệu> <tên tiếng Việt> final.mp4' (không dùng dấu gạch dưới)."
            )
    if "ngang" not in h_subdir.casefold():
        errors.append(
            f"Bản ngang 16:9 phải đặt trong thư mục con 'Ngang\\' (hiện tại: {h_subdir!r})."
        )
    return {
        "vertical_9x16": {"filename": v_name, "target_subdir": "", "resolution": "1080x1920"},
        "horizontal_16x9": {"filename": h_name, "target_subdir": h_subdir, "resolution": "1920x1080"},
        "errors": errors,
    }


# ═══════════════════════════════════════════════════════════════════════
# 5. BỘ GIẢI MÃ CẢM XÚC SANG VI BIỂU CẢM & CỬ CHỈ V23
# ═══════════════════════════════════════════════════════════════════════


def _build_keyword_index() -> list[tuple[str, str, re.Pattern[str]]]:
    """Tạo bảng đối chiếu từ khóa (ưu tiên cụm dài trước) để nhận diện cảm xúc chính xác."""
    pairs: list[tuple[str, str]] = []
    for key, entry in MICRO_EXPRESSION_LEXICON.items():
        pairs.append((key.replace("_", " "), key))
        pairs.append((key, key))
        for kw in entry.keywords:
            pairs.append((nfc(kw), key))
    pairs.sort(key=lambda x: len(x[0]), reverse=True)
    return [
        (
            phrase,
            key,
            re.compile(rf"(?<!\w){re.escape(phrase)}(?!\w)", re.IGNORECASE | re.UNICODE),
        )
        for phrase, key in pairs
    ]


_KEYWORD_INDEX = _build_keyword_index()


def _resolve_brand(document: dict[str, Any], cli_brand: str | None) -> str:
    if cli_brand and cli_brand in VALID_BRANDS:
        return cli_brand
    raw_b = comparable(document.get("brand"))
    if "avpm" in raw_b or "an vượng" in raw_b:
        return "AVPM"
    if "htpm" in raw_b or "hằng thu" in raw_b:
        return "HTPM"
    if "k4" in raw_b:
        return "K4"
    return "GENERAL"


def _resolve_intensity(beat: dict[str, Any]) -> str:
    raw = comparable(beat.get("intensity") or beat.get("emotion_intensity") or "moderate")
    if raw in {"subtle", "nhe", "nhẹ", "low", "kín đáo"}:
        return "subtle"
    if raw in {"peak", "high", "restrained_peak", "cao trào", "mạnh"}:
        return "restrained_peak"
    return "moderate"


def _intensity_prefix(intensity: str) -> str:
    if intensity == "subtle":
        return "Mức độ RẤT NHẸ (15–25% biên độ): "
    if intensity == "restrained_peak":
        return "Mức độ CAO TRÀO TIẾT CHẾ (55–70% biên độ, tuyệt đối không quá lố): "
    return "Mức độ TỰ NHIÊN CÂN BẰNG (35–45% biên độ): "


def _detect_emotions_for_beat(beat: dict[str, Any]) -> tuple[list[str], list[str]]:
    """Nhận diện danh sách khóa cảm xúc hợp lệ và các nhãn cảm xúc chưa có trong từ điển."""
    explicit_raw = beat.get("emotions") if isinstance(beat.get("emotions"), list) else []
    if beat.get("emotion"):
        explicit_raw = [*explicit_raw, beat["emotion"]]
    if beat.get("feeling"):
        explicit_raw = [*explicit_raw, beat["feeling"]]

    matched_keys: list[str] = []
    unmapped_explicit: list[str] = []

    def _match_text(text: str) -> list[str]:
        hits: list[tuple[int, str]] = []
        norm_text = nfc(text)
        for _phrase, key, pattern in _KEYWORD_INDEX:
            m = pattern.search(norm_text)
            if m:
                hits.append((m.start(), key))
        hits.sort(key=lambda x: x[0])
        ordered: list[str] = []
        for _pos, k in hits:
            if k not in ordered:
                ordered.append(k)
        return ordered

    for token in explicit_raw:
        token_s = nfc(token)
        if not token_s:
            continue
        if token_s in MICRO_EXPRESSION_LEXICON:
            if token_s not in matched_keys:
                matched_keys.append(token_s)
            continue
        sub_hits = _match_text(token_s)
        if sub_hits:
            for k in sub_hits:
                if k not in matched_keys:
                    matched_keys.append(k)
        else:
            unmapped_explicit.append(token_s)

    if not matched_keys:
        probe_parts = [
            nfc(beat.get("mood")),
            nfc(beat.get("subtext")),
            nfc(beat.get("acting_note")),
            nfc(beat.get("action")),
            nfc(beat.get("BẮT ĐẦU PROMPT")),
            nfc(beat.get("prompt")),
        ]
        probe_text = " ".join(p for p in probe_parts if p)
        for k in _match_text(probe_text):
            if k not in matched_keys:
                matched_keys.append(k)

    if not matched_keys:
        # Nếu beat có thoại chuyên gia hoặc không rõ cảm xúc -> chọn trạng thái an toàn
        matched_keys = ["bình_thản_nội_tâm"]

    return matched_keys[:2], unmapped_explicit


def _resolve_speech_mode(beat: dict[str, Any]) -> tuple[str, str, str]:
    """Xác định chế độ thoại (`dialogue` | `inner_thought` | `voiceover` | `silent`)."""
    raw_mode = comparable(beat.get("speech_mode") or beat.get("voice_mode"))
    dialogue = beat.get("dialogue")
    line_text = ""
    speaker = nfc(beat.get("speaker") or beat.get("actor"))

    if isinstance(dialogue, str) and nfc(dialogue):
        line_text = nfc(dialogue)
    elif isinstance(dialogue, list) and dialogue:
        parts = []
        for item in dialogue:
            if isinstance(item, dict):
                if not speaker and item.get("speaker"):
                    speaker = nfc(item["speaker"])
                txt = nfc(item.get("text") or item.get("line"))
                if txt:
                    parts.append(txt)
            elif isinstance(item, str) and nfc(item):
                parts.append(nfc(item))
        line_text = " ".join(parts)
    elif isinstance(beat.get("line"), str) and nfc(beat.get("line")):
        line_text = nfc(beat.get("line"))

    if not speaker:
        for txt in (nfc(beat.get("action")), nfc(beat.get("BẮT ĐẦU PROMPT"))):
            m = RE_CHAR_CODE.search(txt)
            if m:
                speaker = m.group(1).upper()
                break
    if not speaker:
        speaker = "CH-1"

    if raw_mode in {"inner_thought", "thought", "suy_nghi", "suy nghĩ nội tâm", "internal"} or beat.get("inner_thought") is True:
        return "inner_thought", line_text, speaker
    if raw_mode in {"voiceover", "vo", "narrator"} or beat.get("is_voiceover") is True:
        return "voiceover", line_text, speaker
    if line_text:
        return "dialogue", line_text, speaker
    return "silent", "", speaker


def _compose_facial_and_gesture_direction(
    emotion_keys: list[str],
    intensity: str,
    shot_size: str,
    speech_mode: str,
    is_cta: bool,
    has_sku_ref: bool,
    brand: str,
) -> dict[str, Any]:
    """Tổng hợp chỉ dẫn vi biểu cảm 5 tầng & cử chỉ tay chân từ 1–2 cảm xúc."""
    primary = MICRO_EXPRESSION_LEXICON[emotion_keys[0]]
    secondary = MICRO_EXPRESSION_LEXICON[emotion_keys[1]] if len(emotion_keys) > 1 else None
    prefix = _intensity_prefix(intensity)

    brow = primary.brow_forehead
    eyes = primary.eyes_gaze
    mouth = primary.mouth_jaw
    breath = primary.breath_head_posture
    hands = primary.hands_arms
    feet = primary.feet_lower_body

    if secondary is not None:
        # Phối lớp: giữ chân mày + ánh mắt chính, ghép thêm nhịp miệng/tay từ cảm xúc phụ
        eyes = f"{primary.eyes_gaze}; đan xen {secondary.eyes_gaze}"
        hands = f"{primary.hands_arms}; chuyển nhịp sang {secondary.hands_arms}"

    # Điều chỉnh miệng/môi theo chế độ thoại
    if speech_mode == "dialogue":
        mouth_final = (
            f"{mouth}; khi cất lời chuyển sang khẩu hình khớp môi tiếng Việt gọn gàng tự nhiên, "
            "không há miệng quá lớn"
        )
    elif speech_mode == "inner_thought":
        mouth_final = (
            f"SUY NGHĨ TRONG ĐẦU — KHÔNG PHẢI LỜI NÓI: {mouth}; "
            "môi khép hoàn toàn tự nhiên, tuyệt đối không chuyển động môi và không lip-sync"
        )
    elif speech_mode == "voiceover":
        mouth_final = (
            f"VOICE-OVER BÊN NGOÀI: {mouth}; "
            "nhân vật không mở miệng nói và không lip-sync theo lời dẫn"
        )
    else:
        mouth_final = f"{mouth}; giữ môi tự nhiên không phát âm"

    # Điều chỉnh ánh mắt theo CTA
    if is_cta:
        eyes_final = (
            f"{eyes}; nhân vật quay ánh mắt nhìn thẳng vào tâm ống kính camera nói trực tiếp với khán giả"
        )
    else:
        eyes_final = eyes

    # Điều chỉnh cử chỉ tay chân theo cỡ cảnh & trạng thái SKU
    if shot_size in WIDE_SHOT_SIZES:
        framing_scope = "full_or_medium_wide"
        feet_final = feet
        hands_final = hands
    elif shot_size == "MS":
        framing_scope = "medium_torso_waist"
        feet_final = "chân nằm ngoài mép dưới khung MS, giữ cột sống và trọng tâm đứng/ngồi vững"
        hands_final = hands
    else:
        framing_scope = "tight_closeup_chest_up"
        feet_final = "phần thân dưới và bàn chân nằm ngoài khung cận, giữ vai cổ ổn định không nhún lắc"
        hands_final = (
            f"{hands} (giữ toàn bộ bàn tay ở nửa dưới khung ngực gần cổ trong biên độ nhỏ, "
            "đảm bảo 5 ngón tay rõ nét không che khuất cằm hay miệng)"
        )

    if has_sku_ref:
        sku_interaction = (
            f"[PRODUCT LOCK]: {primary.sku_gesture}; giữ nguyên 100% bao chuẩn theo ảnh tham chiếu cutout."
        )
    else:
        sku_interaction = (
            f"{EMPTY_TABLE_LOCK_FULL} Tay diễn viên chỉ tương tác với không gian sạch, mép ghế hoặc "
            "bàn tay còn lại, tuyệt đối không làm động tác cầm nắm đồ vật vô hình."
        )

    brand_profile = BRAND_ACTING_PROFILES[brand]
    anti_overacting = (
        f"{primary.anti_overacting}; giữ tỷ lệ khuôn mặt anchor nguyên vẹn, "
        f"{brand_profile['acting_tone']}"
    )

    return {
        "primary_emotion": primary.key,
        "emotion_label_vi": primary.label_vi,
        "detected_emotions": emotion_keys,
        "intensity": intensity,
        "speech_mode": speech_mode,
        "is_cta": is_cta,
        "facial_micro_expressions": {
            "brow_forehead": f"{prefix}{brow}.",
            "eyes_gaze": f"{eyes_final}.",
            "mouth_jaw": f"{mouth_final}.",
            "breath_head_posture": f"{breath}.",
        },
        "gesture_direction": {
            "hands_arms": f"{hands_final}.",
            "feet_lower_body": f"{feet_final}.",
            "sku_interaction": sku_interaction,
            "framing_scope": framing_scope,
        },
        "anti_overacting_guard": anti_overacting,
    }


def _normalize_beats_input(document: Any) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Chuẩn hóa đầu vào từ `beats`, `scenes`, `shots`, `turns` hoặc mảng thuần."""
    if isinstance(document, list):
        meta: dict[str, Any] = {}
        raw_list = [x for x in document if isinstance(x, dict)]
        return meta, raw_list
    if not isinstance(document, dict):
        raise ValueError("Đầu vào JSON phải là object hoặc mảng danh sách beats.")

    meta = document
    for key in ("beats", "scenes", "shots", "turns"):
        val = document.get(key)
        if isinstance(val, list):
            return meta, [x for x in val if isinstance(x, dict)]
    raise ValueError("Không tìm thấy mảng 'beats', 'scenes', 'shots' hoặc 'turns' trong JSON đầu vào.")


def compile_acting_prompts(
    document: Any,
    brand_override: str | None = None,
    date_yymmdd: str = "261128",
    title_vi_override: str | None = None,
) -> dict[str, Any]:
    """Biên dịch danh sách beats kịch bản thành bộ prompt diễn xuất vi biểu cảm & cử chỉ V23."""
    meta, raw_beats = _normalize_beats_input(document)
    brand = _resolve_brand(meta, brand_override)
    title_vi = nfc(title_vi_override or meta.get("title") or meta.get("title_vi") or "diễn xuất vi biểu cảm")
    date_code = nfc(meta.get("date_yymmdd") or date_yymmdd) or "261128"

    delivery = validate_delivery_names(
        brand=brand,
        title_vi=title_vi,
        date_yymmdd=date_code,
        custom_vertical=nfc(meta.get("output_filename_9x16") or meta.get("output_filename")),
        custom_horizontal=nfc(meta.get("output_filename_16x9") or meta.get("output_filename")),
        custom_horizontal_subdir=meta.get("horizontal_subdir"),
    )

    issues: list[dict[str, Any]] = []
    for err in delivery["errors"]:
        issues.append({
            "severity": "error",
            "code": "DELIVERY_NAMING_OR_NGANG_VIOLATION",
            "scene_id": "DELIVERY",
            "message": err,
        })

    brand_profile = BRAND_ACTING_PROFILES[brand]
    default_refs = meta.get("refs") if isinstance(meta.get("refs"), list) else []
    default_setting = nfc(meta.get("setting") or "BO-1")

    compiled_beats: list[dict[str, Any]] = []
    for idx, beat in enumerate(raw_beats):
        scene_id = nfc(beat.get("id") or beat.get("beat_id") or f"BEAT_{idx + 1:02d}")
        shot_size = comparable(beat.get("shot_size") or "MCU").upper()
        if shot_size not in SHOT_SIZES:
            shot_size = "MCU"

        raw_mode = comparable(beat.get("videoMode") or beat.get("video_mode") or "reference")
        if raw_mode in {"frames", "frame", "khung hình", "start_end"}:
            issues.append({
                "severity": "warning",
                "code": "FORCED_REFERENCE_MODE",
                "scene_id": scene_id,
                "message": "Đã chuyển cưỡng bức từ chế độ Khung hình sang Thành phần (`videoMode: reference`).",
            })

        raw_setting = nfc(beat.get("setting") or default_setting) or "BO-1"
        raw_space = nfc(beat.get("CHỐT KHÔNG GIAN & VỊ TRÍ") or beat.get("space_lock"))
        raw_action = nfc(beat.get("BẮT ĐẦU PROMPT") or beat.get("action") or beat.get("prompt"))
        raw_image_block = nfc(beat.get("IMAGE XUẤT HIỆN"))

        speech_mode, line_text, actor_code = _resolve_speech_mode(beat)
        is_cta = bool(beat.get("is_cta", False))
        intensity = _resolve_intensity(beat)

        raw_refs = beat.get("refs") if isinstance(beat.get("refs"), list) else default_refs
        raw_ing = beat.get("ingredients") if isinstance(beat.get("ingredients"), list) else []
        ing_info = analyze_refs_and_ingredients(
            raw_refs=raw_refs,
            raw_ingredients=raw_ing,
            extra_texts=(raw_action, raw_space, raw_image_block),
        )
        has_sku_ref = bool(ing_info["has_sku_ref"])

        if ing_info["suspicious_non_cutout_refs"]:
            issues.append({
                "severity": "error",
                "code": "NON_CUTOUT_PRODUCT_REF",
                "scene_id": scene_id,
                "message": (
                    f"Phát hiện ảnh không phải SKU_REF / SP_*_CUTOUT.png: {ing_info['suspicious_non_cutout_refs']}. "
                    "Bắt buộc tách nền chuẩn SP_*_CUTOUT.png hoặc khóa mặt bàn trống."
                ),
            })

        # Lọc chống hộp giả khi thiếu SKU_REF
        packshot_hits: list[str] = []
        if not has_sku_ref:
            for txt_part in (raw_action, raw_space, raw_setting):
                packshot_hits.extend(detect_packshot_terms(txt_part))
            packshot_hits = sorted(set(packshot_hits))
            if packshot_hits:
                raw_action, _ = scrub_packshot_terms(raw_action)
                raw_space, _ = scrub_packshot_terms(raw_space)
                raw_setting, _ = scrub_packshot_terms(raw_setting)

        # Lọc từ khóa Bling/Sparkles/Nha Trang cho AVPM
        avpm_hits: list[str] = []
        if brand == "AVPM":
            for txt_part in (raw_action, raw_space, raw_setting, line_text):
                avpm_hits.extend(detect_avpm_blocked_terms(txt_part))
            avpm_hits = sorted(set(avpm_hits))
            if avpm_hits:
                raw_action, _ = scrub_avpm_blocked_terms(raw_action)
                raw_space, _ = scrub_avpm_blocked_terms(raw_space)
                raw_setting, _ = scrub_avpm_blocked_terms(raw_setting)
                line_text, _ = scrub_avpm_blocked_terms(line_text)
                issues.append({
                    "severity": "error",
                    "code": "AVPM_FORBIDDEN_BLING",
                    "scene_id": scene_id,
                    "message": f"Nhãn hàng AVPM cấm tuyệt đối Bling/Sparkles/Nha Trang (đã quét: {avpm_hits}).",
                })

        # Nhận diện cảm xúc & lọc diễn xuất lố
        emotion_keys, unmapped_emotions = _detect_emotions_for_beat(beat)
        if unmapped_emotions:
            issues.append({
                "severity": "error",
                "code": "ABSTRACT_EMOTION_UNMAPPED",
                "scene_id": scene_id,
                "message": f"Cảm xúc chưa có trong từ điển vi biểu cảm: {unmapped_emotions}.",
            })

        raw_action, overacting_flagged = scrub_exaggerated_acting(raw_action)
        if overacting_flagged:
            issues.append({
                "severity": "warning",
                "code": "OVERACTING_REWRITTEN",
                "scene_id": scene_id,
                "message": (
                    f"Đã chuyển hóa {len(overacting_flagged)} cụm diễn lố gây méo mặt AI sang vi biểu cảm tinh tế."
                ),
            })

        acting_dir = _compose_facial_and_gesture_direction(
            emotion_keys=emotion_keys,
            intensity=intensity,
            shot_size=shot_size,
            speech_mode=speech_mode,
            is_cta=is_cta,
            has_sku_ref=has_sku_ref,
            brand=brand,
        )
        acting_dir["actor_code"] = actor_code
        acting_dir["unmapped_emotions"] = unmapped_emotions
        acting_dir["overacting_terms_scrubbed"] = overacting_flagged

        # Kiểm định 5 Vùng Đen Cấm 9:16
        raw_overlays = beat.get("overlays") if isinstance(beat.get("overlays"), list) else []
        sz_violations = check_9x16_safe_zone_boxes(raw_overlays)
        for v in sz_violations:
            issues.append({
                "severity": "error",
                "code": "SAFE_ZONE_9X16_VIOLATION",
                "scene_id": scene_id,
                "message": f"Vùng '{v['label']}' vi phạm 5 Vùng Đen Cấm 9:16: {'; '.join(v['reasons'])}",
            })
        safe_boxes = compute_9x16_acting_safe_boxes(shot_size)

        # Tính thời lượng tối ưu
        raw_act_sec = beat.get("action_seconds", 1.5 if not line_text else 0.8)
        duration_sec, syllables = calc_optimal_flow_seconds(line_text, raw_act_sec)

        mentions_str = " ".join(ing_info["ingredient_mentions"]) if ing_info["ingredient_mentions"] else "@[node:CH-1]"
        img_desc = raw_image_block or ", ".join(ing_info["ingredient_ids"]) or actor_code
        lock_line = (
            f"[PRODUCT LOCK]: Dùng đúng ảnh thật {', '.join(ing_info['sku_refs'])}, giữ 100% bao bì chuẩn."
            if has_sku_ref
            else f"[EMPTY-TABLE LOCK]: {EMPTY_TABLE_LOCK_FULL}"
        )

        fme = acting_dir["facial_micro_expressions"]
        gest = acting_dir["gesture_direction"]

        def _render_prompt(ratio: str) -> str:
            if ratio == "9:16":
                framing_guide = (
                    f"Khung dọc 9:16 (1080x1920), cỡ cảnh {shot_size}. Giữ trọn khuôn mặt ở vùng trắng "
                    f"X={safe_boxes['face_safe_box']['x1']}..{safe_boxes['face_safe_box']['x2']}, "
                    f"Y={safe_boxes['face_safe_box']['y1']}..{safe_boxes['face_safe_box']['y2']} và cử chỉ tay trong "
                    f"X={safe_boxes['hand_gesture_safe_box']['x1']}..{safe_boxes['hand_gesture_safe_box']['x2']}, "
                    f"Y={safe_boxes['hand_gesture_safe_box']['y1']}..{safe_boxes['hand_gesture_safe_box']['y2']} "
                    "(tuyệt đối tránh cột nút tương tác phải-dưới X>884 & vùng đáy Y>1545)."
                )
            else:
                framing_guide = (
                    f"Khung ngang 16:9 (1920x1080), cỡ cảnh {shot_size}. Giữ trục không gian rộng ngang, "
                    "khoảng thở ánh mắt (look-room) thoáng theo hướng nhìn và toàn bộ cử chỉ tay nằm gọn trong khung."
                )

            speech_block = (
                f"{actor_code}: “{line_text}” (lip-sync tiếng Việt chính xác, khẩu hình gọn)."
                if speech_mode == "dialogue"
                else (
                    f"SUY NGHĨ TRONG ĐẦU — KHÔNG PHẢI LỜI NÓI ({actor_code}): “{line_text}”"
                    if speech_mode == "inner_thought"
                    else (
                        f"VOICE-OVER BÊN NGOÀI: “{line_text}” (nhân vật không mở miệng)."
                        if speech_mode == "voiceover"
                        else "Không có lời thoại, diễn xuất hoàn toàn bằng ánh mắt và nhịp thở."
                    )
                )
            )

            parts = [
                f"Tạo video {duration_sec} giây, photorealistic live-action, tỷ lệ {ratio}.",
                f"[STYLE LOCK]: {brand_profile['style']}",
                f"[REFERENCE INGREDIENTS]: {mentions_str} | {img_desc} | videoMode=reference.",
                f"[SPACE & CONTINUITY]: {raw_setting}. {raw_space or 'Giữ nguyên trục nhân vật, không đảo trái/phải.'}",
                lock_line,
                f"[CAMERA & SAFE FRAMING]: {framing_guide}",
                f"[ACTING — VI BIỂU CẢM ({acting_dir['emotion_label_vi']})]:",
                f"- Chân mày & trán: {fme['brow_forehead']}",
                f"- Ánh mắt & đồng tử: {fme['eyes_gaze']}",
                f"- Môi & hàm: {fme['mouth_jaw']}",
                f"- Hơi thở & đầu cổ: {fme['breath_head_posture']}",
                f"[CỬ CHỈ TAY CHÂN TINH TẾ]:",
                f"- Tay & ngón tay: {gest['hands_arms']}",
                f"- Dáng đứng / chân: {gest['feet_lower_body']}",
                f"- Tương tác bàn / đạo cụ: {gest['sku_interaction']}",
                f"[HÀNH ĐỘNG KỊCH BẢN]: {raw_action or 'Thực hiện nhịp phản ứng tự nhiên liền mạch không cắt cảnh.'}",
                f"[THOẠI & KHẨU HÌNH]: {speech_block}",
                f"[ANTI-OVERACTING & NEGATIVE LOCK]: {acting_dir['anti_overacting_guard']}. {brand_profile['negative']}",
            ]
            return "\n".join(parts)

        compiled_beats.append({
            "id": scene_id,
            "index": idx + 1,
            "setting": raw_setting,
            "shot_size": shot_size,
            "duration_seconds": duration_sec,
            "syllable_count": syllables,
            "videoMode": "reference",
            "provider_routing": {
                "primary": PROVIDER_PRIORITY[0],
                "gemini_web_accounts": GEMINI_WEB_ACCOUNTS,
                "secondary": PROVIDER_PRIORITY[1],
                "skip_accounts": ["capcutvid274@gmail.com"],
                "fallback": PROVIDER_PRIORITY[2],
            },
            "ingredients": ing_info["ingredient_ids"],
            "reference_node_ids": ing_info["reference_node_ids"],
            "ingredient_mentions": ing_info["ingredient_mentions"],
            "has_sku_ref": has_sku_ref,
            "empty_table_locked": not has_sku_ref,
            "acting_direction": acting_dir,
            "safe_zone_9x16": {
                **safe_boxes,
                "violations": sz_violations,
            },
            "prompts": {
                "9:16": {
                    "ratio": "9:16",
                    "resolution": "1080x1920",
                    "target_subdir": delivery["vertical_9x16"]["target_subdir"],
                    "output_filename": delivery["vertical_9x16"]["filename"],
                    "prompt": _render_prompt("9:16"),
                },
                "16:9": {
                    "ratio": "16:9",
                    "resolution": "1920x1080",
                    "target_subdir": delivery["horizontal_16x9"]["target_subdir"],
                    "output_filename": delivery["horizontal_16x9"]["filename"],
                    "prompt": _render_prompt("16:9"),
                },
            },
            "audit": {
                "packshot_terms_flagged": packshot_hits,
                "avpm_blocked_terms_flagged": avpm_hits,
                "overacting_terms_flagged": [x["matched"] for x in overacting_flagged],
                "safe_zone_9x16_violations": sz_violations,
                "duplicates_removed": ing_info["duplicates_removed"],
                "dropped_excess_ingredients": ing_info["dropped"],
            },
        })

    error_count = sum(1 for i in issues if i["severity"] == "error")
    warning_count = sum(1 for i in issues if i["severity"] == "warning")
    return {
        "schema": "phim-ai-flow-prompt/v23-facial-micro-expression-lexicon",
        "tool": TOOL_NAME,
        "version": TOOL_VERSION,
        "brand": brand,
        "title": title_vi,
        "delivery": delivery,
        "lexicon_size": len(MICRO_EXPRESSION_LEXICON),
        "summary": {
            "total_beats": len(compiled_beats),
            "empty_table_locked_count": sum(1 for b in compiled_beats if b["empty_table_locked"]),
            "sku_locked_count": sum(1 for b in compiled_beats if b["has_sku_ref"]),
            "overacting_rewrites": sum(len(b["audit"]["overacting_terms_flagged"]) for b in compiled_beats),
            "error_count": error_count,
            "warning_count": warning_count,
            "passed": error_count == 0,
        },
        "issues": issues,
        "beats": compiled_beats,
    }


# ═══════════════════════════════════════════════════════════════════════
# 6. BỘ KIỂM THỬ TỰ ĐỘNG (--self-test: 18 CA CHUẨN V23)
# ═══════════════════════════════════════════════════════════════════════


def run_self_test() -> int:
    """Chạy 18 ca kiểm thử thực tế cho từ điển vi biểu cảm, cử chỉ & chuẩn Studio V23."""
    checks: list[tuple[str, bool, str]] = []

    def check(name: str, condition: bool, detail: str = "") -> None:
        checks.append((name, bool(condition), detail))

    # T01: Toàn bộ 18 mục từ điển sạch 100% từ khóa packshot & AVPM Bling
    lex_dirty = []
    for k, entry in MICRO_EXPRESSION_LEXICON.items():
        combined = " ".join([
            entry.brow_forehead, entry.eyes_gaze, entry.mouth_jaw,
            entry.breath_head_posture, entry.hands_arms, entry.feet_lower_body,
            entry.anti_overacting,
        ])
        if detect_packshot_terms(combined) or detect_avpm_blocked_terms(combined):
            lex_dirty.append(k)
    check(
        "T01: Từ điển đủ 18 trạng thái & sạch 100% từ packshot giả / Bling",
        len(MICRO_EXPRESSION_LEXICON) >= 18 and not lex_dirty,
        f"count={len(MICRO_EXPRESSION_LEXICON)}, dirty={lex_dirty}",
    )

    # T02: Cảm xúc trừu tượng "tức giận" -> cơ mặt/ánh mắt cụ thể & khóa bàn trống
    r02 = compile_acting_prompts({
        "title": "Biểu cảm tức giận",
        "beats": [{"id": "B01", "emotion": "tức giận", "shot_size": "CU", "refs": ["CH-MC", "BO-1"]}],
    }, brand_override="K4")
    b02 = r02["beats"][0]
    check(
        "T02: Chuyển 'tức giận' sang vi biểu cảm cơ mặt/ánh mắt & khóa bàn trống",
        b02["acting_direction"]["primary_emotion"] == "tức_giận_kìm_nén"
        and "2mm" in b02["acting_direction"]["facial_micro_expressions"]["brow_forehead"]
        and b02["empty_table_locked"] is True
        and PACKSHOT_LOCK in b02["prompts"]["9:16"]["prompt"],
        str(b02["acting_direction"]),
    )

    # T03: Cảm xúc "đau lòng / muốn khóc" -> rơm rớm mỏng, mím nhẹ, không khóc méo mặt
    r03 = compile_acting_prompts({
        "beats": [{"id": "B01", "emotion": "đau lòng", "intensity": "subtle", "shot_size": "ECU", "refs": ["CH-CD"]}],
    })
    b03 = r03["beats"][0]
    check(
        "T03: Chuyển 'đau lòng' (subtle) sang rơm rớm nhẹ & kiềm chế không méo mũi miệng",
        b03["acting_direction"]["primary_emotion"] == "đau_lòng_kìm_nước_mắt"
        and b03["acting_direction"]["intensity"] == "subtle"
        and "15–25%" in b03["acting_direction"]["facial_micro_expressions"]["brow_forehead"],
        str(b03["acting_direction"]),
    )

    # T04: Ghép đa cảm xúc ("vừa chột dạ vừa lo lắng")
    r04 = compile_acting_prompts({
        "beats": [{"id": "B01", "emotions": ["chột dạ", "lo lắng"], "shot_size": "MCU", "refs": ["CH-CD", "BO-1"]}],
    })
    b04 = r04["beats"][0]
    check(
        "T04: Phối lớp đa cảm xúc 'chột dạ' + 'lo lắng' thành ánh mắt & cử chỉ liên hoàn",
        b04["acting_direction"]["detected_emotions"] == ["chột_dạ_áy_náy", "lo_lắng_bất_an"]
        and "đan xen" in b04["acting_direction"]["facial_micro_expressions"]["eyes_gaze"]
        and "chuyển nhịp" in b04["acting_direction"]["gesture_direction"]["hands_arms"],
        str(b04["acting_direction"]["detected_emotions"]),
    )

    # T05: Lọc & viết lại cụm diễn xuất lố ("gào thét méo mặt", "trợn trừng mắt", "vò đầu bứt tai")
    r05 = compile_acting_prompts({
        "beats": [{
            "id": "B01", "emotion": "tức giận", "shot_size": "MCU",
            "refs": ["CH-MC", "BO-1"],
            "action": "CH-MC gào thét méo mặt, trợn trừng mắt rồi vò đầu bứt tai.",
        }],
    })
    b05 = r05["beats"][0]
    p05 = b05["prompts"]["9:16"]["prompt"].casefold()
    check(
        "T05: Quét sửa cụm diễn lố ('gào thét méo mặt', 'trợn trừng mắt', 'vò đầu bứt tai')",
        len(b05["audit"]["overacting_terms_flagged"]) == 3
        and "gào thét méo mặt" not in p05
        and "vò đầu bứt tai" not in p05,
        str(b05["audit"]["overacting_terms_flagged"]),
    )

    # T06: Phân biệt chế độ thoại (dialogue vs SUY NGHĨ TRONG ĐẦU vs VOICE-OVER vs CTA)
    r06 = compile_acting_prompts({
        "beats": [
            {"id": "D1", "emotion": "kiên quyết", "dialogue": [{"speaker": "CH-CTH", "text": "Chúng ta làm đúng quy trình."}], "is_cta": True},
            {"id": "T1", "emotion": "ngập ngừng", "speech_mode": "inner_thought", "line": "Mình có nên nói ra không?"},
            {"id": "V1", "emotion": "bình thản", "speech_mode": "voiceover", "line": "Đêm hôm ấy căn phòng lặng im."},
        ],
    })
    b6_d, b6_t, b6_v = r06["beats"]
    check(
        "T06: Phân biệt khẩu hình dialogue + CTA nhìn ống kính vs inner_thought/VO khép môi",
        "tâm ống kính" in b6_d["acting_direction"]["facial_micro_expressions"]["eyes_gaze"]
        and "không chuyển động môi" in b6_t["acting_direction"]["facial_micro_expressions"]["mouth_jaw"]
        and "không mở miệng nói" in b6_v["acting_direction"]["facial_micro_expressions"]["mouth_jaw"],
        str([x["acting_direction"]["speech_mode"] for x in r06["beats"]]),
    )

    # T07: Cỡ cảnh WS/MLS mô tả dáng đứng/bàn chân vs CU/ECU thu cử chỉ gọn vùng ngực
    r07 = compile_acting_prompts({
        "beats": [
            {"id": "W1", "emotion": "tự tin", "shot_size": "WS", "refs": ["CH-CTH", "BO-1"]},
            {"id": "C1", "emotion": "đồng cảm", "shot_size": "CU", "refs": ["CH-CTH", "BO-1"]},
        ],
    })
    check(
        "T07: Cử chỉ theo cỡ cảnh (WS giữ tư thế chân vs CU thu tay gọn vùng ngực)",
        r07["beats"][0]["acting_direction"]["gesture_direction"]["framing_scope"] == "full_or_medium_wide"
        and "vững chãi" in r07["beats"][0]["acting_direction"]["gesture_direction"]["feet_lower_body"]
        and r07["beats"][1]["acting_direction"]["gesture_direction"]["framing_scope"] == "tight_closeup_chest_up"
        and "nằm ngoài khung cận" in r07["beats"][1]["acting_direction"]["gesture_direction"]["feet_lower_body"],
        str([b["acting_direction"]["gesture_direction"] for b in r07["beats"]]),
    )

    # T08: Khóa mặt bàn trống khi thiếu SKU_REF & bảo toàn từ sạch ('lọc nước', 'hợp đồng')
    r08 = compile_acting_prompts({
        "beats": [
            {"id": "S1", "emotion": "bình thản", "refs": ["CH-1", "BO-1"], "action": "CH-1 lọc nước và đọc hợp đồng."},
            {"id": "S2", "emotion": "vui mừng", "refs": ["CH-1", "BO-1"], "action": "CH-1 đặt hộp sản phẩm và túi quà lên bàn."},
        ],
    })
    check(
        "T08: Khóa bàn trống khi thiếu SKU_REF, không cắt nhầm 'lọc'/'hợp', quét sạch 'hộp sản phẩm'/'túi quà'",
        r08["beats"][0]["audit"]["packshot_terms_flagged"] == []
        and "lọc nước" in r08["beats"][0]["prompts"]["9:16"]["prompt"]
        and "hộp sản phẩm" in r08["beats"][1]["audit"]["packshot_terms_flagged"]
        and "hộp sản phẩm" not in r08["beats"][1]["prompts"]["9:16"]["prompt"],
        str(r08["beats"][1]["audit"]),
    )

    # T09: Chấp nhận SP_*_CUTOUT.png thật & từ chối ảnh giả box.png
    r09 = compile_acting_prompts({
        "beats": [
            {"id": "OK", "emotion": "tư vấn chuyên gia", "refs": ["CH-CTH", "BO-1", "SP_LTPLUS_CUTOUT.png"]},
            {"id": "BAD", "emotion": "tư vấn chuyên gia", "refs": ["CH-CTH", "BO-1", "box.png"]},
        ],
    }, brand_override="HTPM")
    check(
        "T09: Chấp nhận SP_LTPLUS_CUTOUT.png ([PRODUCT LOCK]) & bắt lỗi box.png (NON_CUTOUT_PRODUCT_REF)",
        r09["beats"][0]["has_sku_ref"] is True
        and r09["beats"][0]["empty_table_locked"] is False
        and "[PRODUCT LOCK]" in r09["beats"][0]["prompts"]["9:16"]["prompt"]
        and any(i["code"] == "NON_CUTOUT_PRODUCT_REF" and i["scene_id"] == "BAD" for i in r09["issues"]),
        str(r09["issues"]),
    )

    # T10: Khử trùng @[node:...], kẹp <= 3 Ingredients & cưỡng bức videoMode=reference
    r10 = compile_acting_prompts({
        "beats": [{
            "id": "B01", "emotion": "tự tin", "videoMode": "frames",
            "refs": ["CH-1", "ch-1", "@[node:CH-2]", "BO-1", "PR-1", "SP_X_CUTOUT.png"],
        }],
    })
    b10 = r10["beats"][0]
    check(
        "T10: Dedup Ingredients <= 3 (ưu tiên SKU_REF) & ép videoMode=reference",
        b10["videoMode"] == "reference"
        and len(b10["ingredients"]) == 3
        and "SP_X_CUTOUT" in b10["ingredients"]
        and len(b10["audit"]["duplicates_removed"]) >= 1
        and len(b10["audit"]["dropped_excess_ingredients"]) >= 2,
        str(b10["audit"]),
    )

    # T11: AVPM khóa 0% Bling / Sparkles / kim tuyến / Nha Trang & giữ phủ định "0% Bling"
    r11 = compile_acting_prompts({
        "brand": "AVPM",
        "beats": [{
            "id": "AV1", "emotion": "tư vấn", "setting": "Gian bếp ở Nha Trang",
            "refs": ["CH-CH", "SP_AV_CUTOUT.png"],
            "action": "Ánh sáng Bling-Bling và sparkles kim tuyến lấp lánh.",
        }],
    })
    p11 = r11["beats"][0]["prompts"]["9:16"]["prompt"].casefold()
    check(
        "T11: AVPM bắt & quét sạch Bling / Sparkles / kim tuyến / Nha Trang (giữ '0% hiệu ứng')",
        any(i["code"] == "AVPM_FORBIDDEN_BLING" for i in r11["issues"])
        and "sparkles" not in p11
        and "kim tuyến" not in p11
        and "nha trang" not in p11,
        str(r11["beats"][0]["audit"]["avpm_blocked_terms_flagged"]),
    )

    # T12: Khác biệt chỉ dẫn thương hiệu HTPM vs K4 vs AVPM
    r12_htpm = compile_acting_prompts({"beats": [{"id": "B1", "emotion": "tự tin"}]}, brand_override="HTPM")
    r12_avpm = compile_acting_prompts({"beats": [{"id": "B1", "emotion": "đồng cảm"}]}, brand_override="AVPM")
    check(
        "T12: Áp đúng phong cách diễn xuất theo nhãn hàng (Chủ tịch Hằng HTPM vs Chị Hằng AVPM)",
        "Chủ tịch Hằng" in r12_htpm["beats"][0]["acting_direction"]["anti_overacting_guard"]
        and "Chị Hằng" in r12_avpm["beats"][0]["acting_direction"]["anti_overacting_guard"],
        "brand profile mismatch",
    )

    # T13: Kiểm định 5 Vùng Đen Cấm 9:16 (X=54..884, Y=250..1545) & hộp tự sinh an toàn
    r13 = compile_acting_prompts({
        "beats": [
            {"id": "BAD_TOP", "emotion": "bình thản", "overlays": [{"label": "Đỉnh", "x1": 100, "y1": 100, "x2": 700, "y2": 400}]},
            {"id": "BAD_BTN", "emotion": "bình thản", "overlays": [{"label": "Nút phải", "x1": 100, "y1": 900, "x2": 950, "y2": 1400}]},
            {"id": "OK_BOX", "emotion": "bình thản", "overlays": [{"label": "Chuẩn", "x1": 80, "y1": 300, "x2": 860, "y2": 1500}]},
        ],
    })
    sz_b = r13["beats"][2]["safe_zone_9x16"]
    sz_errs = [i for i in r13["issues"] if i["code"] == "SAFE_ZONE_9X16_VIOLATION"]
    check(
        "T13: Bắt vi phạm Đỉnh & cột nút Phải-Dưới 9:16, hộp gợi ý nằm gọn X=54..884, Y=250..1545",
        len(sz_errs) == 2
        and check_9x16_safe_zone_boxes([sz_b["face_safe_box"], sz_b["hand_gesture_safe_box"], sz_b["subtitle_safe_box"]]) == [],
        str(sz_errs),
    )

    # T14: Chuẩn tên <YYMMDD> <Thương hiệu> <tên tiếng Việt> final.mp4 & tách Ngang\ 16:9
    r14_bad = compile_acting_prompts({
        "title": "Diễn xuất chuẩn", "brand": "HTPM",
        "output_filename": "HTPM_DIEN_XUAT_FINAL.mp4", "horizontal_subdir": "",
        "beats": [{"id": "B1", "emotion": "tự tin"}],
    })
    r14_ok = compile_acting_prompts({
        "title": "Diễn xuất chuẩn", "brand": "HTPM", "date_yymmdd": "261128",
        "beats": [{"id": "B1", "emotion": "tự tin"}],
    })
    p9 = r14_ok["beats"][0]["prompts"]["9:16"]
    p16 = r14_ok["beats"][0]["prompts"]["16:9"]
    check(
        "T14: Chuẩn tên YYMMDD tiếng Việt final.mp4 & tách Ngang\\ cho 16:9",
        any(i["code"] == "DELIVERY_NAMING_OR_NGANG_VIOLATION" for i in r14_bad["issues"])
        and p9["output_filename"] == "261128 HTPM Diễn xuất chuẩn final.mp4"
        and p9["target_subdir"] == ""
        and p16["target_subdir"] == "Ngang\\",
        f"9x16={p9['output_filename']}, 16x9_dir={p16['target_subdir']}",
    )

    # T15: Tính thời lượng tối ưu theo âm tiết tiếng Việt [1..15s]
    sec_short, syl_short = calc_optimal_flow_seconds("Con xin lỗi mẹ.", 1.0)
    sec_cap, _ = calc_optimal_flow_seconds("Một " * 120, 5.0)
    check(
        "T15: Tính thời lượng khít thoại tiếng Việt (3.8 âm tiết/s) & kẹp trần 15s",
        syl_short == 4 and sec_short == 3 and sec_cap == 15,
        f"short=({sec_short}, {syl_short}), cap={sec_cap}",
    )

    # T16: Báo lỗi nhãn cảm xúc ngoài từ điển (ABSTRACT_EMOTION_UNMAPPED) nhưng vẫn xuất baseline an toàn
    r16 = compile_acting_prompts({
        "beats": [{"id": "U1", "emotion": "cảm xúc siêu thực hỗn độn xyz99"}],
    })
    check(
        "T16: Bắt nhãn cảm xúc lạ ngoài từ điển (ABSTRACT_EMOTION_UNMAPPED) + giữ baseline bình thản",
        any(i["code"] == "ABSTRACT_EMOTION_UNMAPPED" and i["scene_id"] == "U1" for i in r16["issues"])
        and r16["beats"][0]["acting_direction"]["primary_emotion"] == "bình_thản_nội_tâm",
        str(r16["issues"]),
    )

    # T17: Tương thích Unicode NFD (phân rã dấu tiếng Việt) & sample_k4_storyboard.json
    nfd_emotion = normalize("NFD", "ngập ngừng")
    r17_nfd = compile_acting_prompts({"beats": [{"id": "NFD1", "emotion": nfd_emotion}]})
    sample_path = Path(__file__).resolve().parents[1] / "examples" / "sample_k4_storyboard.json"
    sample_ok = True
    if sample_path.is_file():
        s_doc = json.loads(sample_path.read_text(encoding="utf-8-sig"))
        r_sample = compile_acting_prompts(s_doc, brand_override="K4")
        sample_ok = (
            r_sample["summary"]["total_beats"] == 5
            and r_sample["summary"]["passed"] is True
            and r_sample["beats"][1]["acting_direction"]["primary_emotion"] == "ngập_ngừng_do_dự"
            and r_sample["beats"][3]["acting_direction"]["primary_emotion"] == "vui_mừng_tinh_tế"
        )
    check(
        "T17: Chuẩn hóa Unicode NFD->NFC & tương thích trọn vẹn sample_k4_storyboard.json",
        r17_nfd["beats"][0]["acting_direction"]["primary_emotion"] == "ngập_ngừng_do_dự" and sample_ok,
        f"nfd={r17_nfd['beats'][0]['acting_direction']['primary_emotion']}, sample_ok={sample_ok}",
    )

    # T18: CLI end-to-end (--script-beats-json, --brand, --out-acting-prompts-json, --strict)
    with TemporaryDirectory(prefix="v23-acting-test-") as td:
        tmp = Path(td)
        in_ok = tmp / "beats_ok.json"
        out_ok = tmp / "out_ok.json"
        write_json_atomic(in_ok, {
            "title": "Hội thoại mẹ con",
            "beats": [
                {"id": "B1", "emotion": "ngập ngừng", "refs": ["CH-MC", "BO-1"], "dialogue": [{"speaker": "CH-MC", "text": "Con về rồi à?"}]},
                {"id": "B2", "emotion": "xúc động", "refs": ["CH-CD", "BO-1"], "dialogue": [{"speaker": "CH-CD", "text": "Dạ con về ăn cơm với mẹ."}]},
            ],
        })
        buf1, buf2 = io.StringIO(), io.StringIO()
        with redirect_stdout(buf1), redirect_stderr(buf2):
            rc_ok = main([
                "--script-beats-json", str(in_ok),
                "--brand", "K4",
                "--out-acting-prompts-json", str(out_ok),
                "--strict",
            ])
        loaded = json.loads(out_ok.read_text(encoding="utf-8")) if out_ok.is_file() else {}

        in_fail = tmp / "beats_fail.json"
        write_json_atomic(in_fail, {
            "title": "Lỗi AVPM",
            "beats": [{"id": "B1", "emotion": "vui mừng", "action": "Rắc kim tuyến Bling."}],
        })
        buf3, buf4 = io.StringIO(), io.StringIO()
        with redirect_stdout(buf3), redirect_stderr(buf4):
            rc_fail = main([
                "--script-beats-json", str(in_fail),
                "--brand", "AVPM",
                "--out-acting-prompts-json", str(tmp / "out_fail.json"),
                "--strict",
            ])

        check(
            "T18: CLI --script-beats-json + --brand + --out-acting-prompts-json + --strict",
            rc_ok == 0 and loaded.get("summary", {}).get("passed") is True and rc_fail == 1,
            f"rc_ok={rc_ok}, rc_fail={rc_fail}",
        )

    print("=== V23 Facial Micro-Expression & Gesture Lexicon Director — Self-Test ===")
    passed = 0
    for name, ok, detail in checks:
        status = "PASS" if ok else "FAIL"
        suffix = f" ({detail})" if (not ok and detail) else ""
        print(f"  [{status}] {name}{suffix}")
        if ok:
            passed += 1
    print(f"=== Tổng kết: {passed}/{len(checks)} đạt ===")
    if passed == len(checks):
        print("SELF_TEST_OK")
        return 0
    print("SELF_TEST_FAIL", file=sys.stderr)
    return 1


# ═══════════════════════════════════════════════════════════════════════
# 7. CLI ARGPARSE
# ═══════════════════════════════════════════════════════════════════════


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Từ điển đạo diễn diễn xuất vi biểu cảm cơ mặt, ánh mắt & cử chỉ tay chân tinh tế "
            "cho diễn viên AI, kèm khóa mặt bàn trống & chuẩn xuất bản kép 9:16 / Ngang\\ 16:9 (V23)."
        ),
    )
    parser.add_argument(
        "--script-beats-json",
        type=Path,
        help="Đường dẫn tệp JSON các nhịp kịch bản (`beats` / `scenes` / `shots` / `turns`).",
    )
    parser.add_argument(
        "--brand",
        type=str.upper,
        choices=list(VALID_BRANDS),
        default=None,
        help="Ghi đè thương hiệu (K4, HTPM, AVPM, GENERAL).",
    )
    parser.add_argument(
        "--out-acting-prompts-json",
        type=Path,
        help="Đường dẫn xuất tệp JSON bộ prompt diễn xuất vi biểu cảm 9:16 & 16:9.",
    )
    parser.add_argument(
        "--date-yymmdd",
        default="261128",
        help="Ngày chuẩn YYMMDD dùng sinh tên tệp xuất bản (mặc định 261128).",
    )
    parser.add_argument(
        "--title-vi",
        default=None,
        help="Ghi đè tiêu đề tiếng Việt có dấu cho tên tệp xuất bản.",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Trả exit 1 nếu có lỗi nghiêm trọng (AVPM Bling, hộp giả, vùng cấm 9:16, tên xuất bản, cảm xúc lạ).",
    )
    parser.add_argument(
        "--self-test",
        action="store_true",
        help="Chạy 18 ca kiểm thử chuẩn V23 và in SELF_TEST_OK khi đạt.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    _ensure_utf8_streams()
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.self_test:
        return run_self_test()

    if not args.script_beats_json:
        parser.error("Cần truyền --script-beats-json hoặc --self-test.")

    source = args.script_beats_json.resolve()
    if not source.is_file():
        print(f"LỖI: Không tìm thấy tệp JSON đầu vào: {source}", file=sys.stderr)
        return 2

    try:
        document = json.loads(source.read_text(encoding="utf-8-sig"))
        result = compile_acting_prompts(
            document,
            brand_override=args.brand,
            date_yymmdd=args.date_yymmdd,
            title_vi_override=args.title_vi,
        )
        out_path = (args.out_acting_prompts_json or source.with_name(f"{source.stem}_acting_prompts.json")).resolve()
        write_json_atomic(out_path, result)
    except json.JSONDecodeError as exc:
        print(f"LỖI: JSON sai cú pháp dòng {exc.lineno}, cột {exc.colno}: {exc.msg}", file=sys.stderr)
        return 2
    except (OSError, UnicodeError, ValueError) as exc:
        print(f"LỖI: {exc}", file=sys.stderr)
        return 2

    s = result["summary"]
    print(
        f"Biên dịch Diễn xuất Vi biểu cảm V23 [{result['brand']}]: {s['total_beats']} nhịp, "
        f"khóa bàn trống={s['empty_table_locked_count']}, sửa diễn lố={s['overacting_rewrites']}, "
        f"lỗi={s['error_count']} -> {out_path}"
    )
    for issue in result["issues"]:
        print(f"  [{issue['severity'].upper()}] {issue['code']}: {issue['message']}")

    if args.strict and not s["passed"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
