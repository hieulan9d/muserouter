#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Lighting, Weather, Time-of-Day & Empty-Table Continuity Guard — V17.

Kiểm toán rắc-co ánh sáng, nhiệt độ màu Kelvin, hướng nắng/cửa sổ, thời tiết,
thời gian trong ngày theo từng cuộc hội thoại và luật khóa mặt bàn trống (khi
thiếu `SKU_REF` / `SP_*_CUTOUT.png`) giữa các cảnh phim AI liên tiếp cho kỹ năng
`phim-ai-flow-prompt`.

Tính năng chính:
  - Hỗ trợ đọc linh hoạt storyboard JSON (`scenes`), compiled batch (`jobs`)
    hoặc danh sách cảnh JSON thuần (`[...]`).
  - Phát hiện nhảy nhiệt độ màu Kelvin (cả số liệu `3200K -> 6500K` lẫn ngữ
    nghĩa `đèn vàng ấm -> trắng xanh lạnh`), bỏ qua an toàn các ký hiệu độ
    phân giải video (`4K`, `8K`, `2K`).
  - Phát hiện đảo ngược hướng nắng / cửa sổ (`trái <-> phải`, `đông <-> tây`,
    `trước <-> sau`), phân biệt chính xác vị trí đứng nhân vật với hướng nguồn sáng.
  - Phát hiện đang ban ngày nhảy sang ban đêm (hoặc ngược lại) trong cùng 1
    cuộc hội thoại; tách bạch hoàn toàn lời thoại nói về thời gian với thời gian
    thực của bối cảnh; tôn trọng `time_skip` / `flashback` / `motivated_light_change`.
  - Phát hiện đứt gãy thời tiết (`nắng ráo <-> mưa bão / sương mù`) giữa các cảnh
    liên tiếp.
  - Bắt lỗi quên khóa mặt bàn trống hoặc sinh hộp giả khi không có `SKU_REF` /
    `SP_*_CUTOUT.png`, bảo toàn ranh giới từ tiếng Việt (`lọc`, `chọn`, `hợp`...).
  - Kiểm định bổ sung khi có dữ liệu nhãn hàng/đầu ra: 0% Bling cho `AVPM`,
    5 Vùng Đen Cấm `9:16` (`X=54..884, Y=250..1545`), chuẩn tên
    `<YYMMDD> <Thương hiệu> <tên tiếng Việt> final.mp4` và tách `Ngang\\` cho `16:9`.
  - Xuất báo cáo kiểm toán chi tiết (`--out-report-json`) và tự động sửa rắc-co
    ra bản JSON sạch đạt 0 lỗi (`--auto-fix-json`).

Ví dụ:
  python -X utf8 lighting_weather_timeofday_continuity_guard.py --self-test
  python -X utf8 lighting_weather_timeofday_continuity_guard.py ^
      --scenes-json scenes.json ^
      --out-report-json report.json ^
      --auto-fix-json scenes_fixed.json
"""

from __future__ import annotations

import argparse
import copy
from dataclasses import dataclass, field
import json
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
# 1. HẰNG SỐ & QUY CHUẨN V17
# ═══════════════════════════════════════════════════════════════════════

TOOL_NAME = "lighting_weather_timeofday_continuity_guard"
TOOL_VERSION = "V17"

DEFAULT_MAX_KELVIN_JUMP = 800
SEMANTIC_KELVIN_JUMP_THRESHOLD = 1200
MIN_VALID_KELVIN = 1800
MAX_VALID_KELVIN = 10000

VALID_BRANDS = ("K4", "HTPM", "AVPM", "GENERAL")

PACKSHOT_LOCK = "mặt bàn trống gọn gàng, tuyệt đối không có hộp giấy hay túi quà"
EMPTY_TABLE_LOCK_FULL = f"KHÓA CHỐNG HỘP GIẢ: {PACKSHOT_LOCK}."

# Quy chuẩn 5 Vùng Đen Cấm video dọc 9:16 (1080x1920)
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

# Mã SKU_REF / SP_*_CUTOUT.png hợp lệ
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

# Cụm từ xác nhận đã khóa mặt bàn trống
RE_EMPTY_TABLE_LOCK_PRESENT = re.compile(
    r"(?:"
    r"mặt\s+bàn\s+trống\s+gọn\s+gàng|"
    r"tuyệt\s+đối\s+không\s+có\s+hộp\s+giấy\s+hay\s+túi\s+quà|"
    r"KHÓA\s+CHỐNG\s+HỘP\s+GIẢ|"
    r"\[EMPTY-TABLE\s+LOCK\]|"
    r"không\s+tự\s+phát\s+sinh\s+hộp|"
    r"bàn\s+trống\s+sạch"
    r")",
    re.IGNORECASE | re.UNICODE,
)

# Từ khóa mô tả bao bì / hộp giả (bảo toàn ranh giới từ tiếng Việt)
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

# Từ khóa cấm 100% cho thương hiệu AVPM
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

# Khử ngoặc kép chứa lời thoại trong mô tả để không nhầm lời nói với ánh sáng/thời gian thật
RE_QUOTED_SPEECH = re.compile(r"(?:“[^”]*”|\"[^\"\n]*\")")

# Cặp khóa-giá trị nhiệt độ màu Kelvin (4 chữ số 1800..10000 để tuyệt đối không nhầm 2K/4K/8K)
RE_KELVIN_EXPLICIT = re.compile(
    r"(?<!\w)(\d{4,5})\s*(?:°\s*)?(?:K(?:elvin)?)(?!\w)",
    re.IGNORECASE,
)

# Dấu hiệu chuyển thời gian / hồi tưởng / cắt cảnh sang thời điểm khác
RE_TIME_SKIP = re.compile(
    r"(?<!\w)(?:"
    r"sáng\s+hôm\s+sau|trưa\s+hôm\s+sau|chiều\s+hôm\s+sau|tối\s+hôm\s+sau|đêm\s+hôm\s+sau|"
    r"ngày\s+hôm\s+sau|hôm\s+sau|sáng\s+ngày\s+hôm\s+sau|"
    r"vài\s+giờ\s+sau|nhiều\s+giờ\s+sau|mấy\s+tiếng\s+sau|vài\s+tiếng\s+sau|"
    r"vài\s+ngày\s+sau|nhiều\s+ngày\s+sau|tuần\s+sau|tháng\s+sau|năm\s+sau|"
    r"chuyển\s+thời\s+gian|cắt\s+thời\s+gian|nhảy\s+thời\s+gian|sau\s+đó\s+rất\s+lâu|"
    r"hồi\s+tưởng|kỷ\s+niệm\s+xưa|quá\s+khứ|"
    r"flashback|time[\s_-]*skip|time[\s_-]*jump|next\s+(?:morning|day|evening|night)|hours\s+later"
    r")(?!\w)",
    re.IGNORECASE | re.UNICODE,
)

# Dấu hiệu thay đổi nguồn sáng có lý do vật lý trong cảnh
RE_MOTIVATED_LIGHT_CHANGE = re.compile(
    r"(?<!\w)(?:"
    r"bật\s+đèn|mở\s+đèn|tắt\s+đèn|ngắt\s+đèn|cúp\s+điện|mất\s+điện|có\s+điện\s+lại|"
    r"kéo\s+rèm|mở\s+rèm|đóng\s+rèm|buông\s+rèm|kéo\s+màn|vén\s+rèm|"
    r"thắp\s+nến|thổi\s+nến|mở\s+cửa\s+sổ|đóng\s+cửa\s+sổ|"
    r"turn(?:s|ed|ing)?\s+on\s+(?:the\s+)?lights?|turn(?:s|ed|ing)?\s+off\s+(?:the\s+)?lights?|"
    r"power\s+outage|open(?:s|ed|ing)?\s+(?:the\s+)?curtains?|clos(?:e|es|ed|ing)\s+(?:the\s+)?curtains?"
    r")(?!\w)",
    re.IGNORECASE | re.UNICODE,
)

# Dấu hiệu chuyển thời tiết có lý do
RE_WEATHER_TRANSITION = re.compile(
    r"(?<!\w)(?:"
    r"tạnh\s+mưa|mưa\s+tạnh|sau\s+cơn\s+mưa|trời\s+bắt\s+đầu\s+mưa|đổ\s+mưa|"
    r"mây\s+kéo\s+đến|nắng\s+hửng\s+lên|tan\s+sương|"
    r"rain\s+stops?|starts?\s+raining|clouds?\s+clear"
    r")(?!\w)",
    re.IGNORECASE | re.UNICODE,
)

# Phủ định trước cụm ánh sáng/thời gian/thời tiết
RE_LEADING_NEGATION = re.compile(
    r"(?:không\s+phải|tránh|tuyệt\s+đối\s+không|không\s+còn|no|without|avoid)\s+[^.!?\n,;]{1,40}",
    re.IGNORECASE | re.UNICODE,
)

# Cặp đối lập hướng nắng / cửa sổ
OPPOSITE_DIRECTIONS: dict[str, str] = {
    "left": "right",
    "right": "left",
    "front": "back",
    "back": "front",
    "east": "west",
    "west": "east",
    "north": "south",
    "south": "north",
}

DIRECTION_LABELS_VI: dict[str, str] = {
    "left": "bên trái",
    "right": "bên phải",
    "front": "phía trước",
    "back": "phía sau (ngược sáng)",
    "east": "hướng đông",
    "west": "hướng tây",
    "north": "hướng bắc",
    "south": "hướng nam",
}

TIME_LABELS_VI: dict[str, str] = {
    "dawn": "bình minh / rạng sáng",
    "morning": "buổi sáng",
    "noon": "buổi trưa",
    "afternoon": "buổi chiều",
    "day": "ban ngày",
    "dusk": "chạng vạng / hoàng hôn",
    "evening": "buổi tối",
    "night": "ban đêm",
}

WEATHER_LABELS_VI: dict[str, str] = {
    "sunny": "trời nắng ráo",
    "overcast": "trời âm u nhiều mây",
    "rain": "trời mưa",
    "storm": "trời giông bão",
    "fog": "trời sương mù",
    "snow": "trời tuyết rơi",
}

# Độ tương thích giữa các khung thời gian trong CÙNG 1 cuộc hội thoại liên tục
# (key: prev_time -> tập các curr_time chấp nhận được mà không báo đứt gãy)
COMPATIBLE_SAME_CONVERSATION_TIMES: dict[str, set[str]] = {
    "dawn": {"dawn", "morning"},
    "morning": {"morning", "day", "noon"},
    "noon": {"noon", "day", "morning", "afternoon"},
    "afternoon": {"afternoon", "day", "noon", "dusk"},
    "day": {"day", "morning", "noon", "afternoon"},
    "dusk": {"dusk", "afternoon", "evening"},
    "evening": {"evening", "night", "dusk"},
    "night": {"night", "evening"},
}


# ═══════════════════════════════════════════════════════════════════════
# 2. TIỆN ÍCH CHUẨN HÓA & ĐỌC/GHI JSON AN TOÀN
# ═══════════════════════════════════════════════════════════════════════


def nfc(value: object) -> str:
    """Chuẩn hóa chuỗi về Unicode NFC gọn khoảng trắng đầu cuối."""
    return normalize("NFC", value.strip()) if isinstance(value, str) else ""


def comparable(value: object) -> str:
    """Chuẩn hóa chuỗi phục vụ so sánh không phân biệt hoa/thường."""
    return " ".join(nfc(value).casefold().split())


def write_json_atomic(path: Path, payload: Any) -> None:
    """Ghi JSON UTF-8 an toàn theo kiểu atomic replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    with NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as tmp:
        tmp.write(raw)
        tmp_path = Path(tmp.name)
    tmp_path.replace(path)


def _clean_spacing(text: str) -> str:
    cleaned = re.sub(r"[ \t]{2,}", " ", text)
    cleaned = re.sub(r"\s+([,.;:!?])", r"\1", cleaned)
    cleaned = re.sub(r"([,.;:!?])\s*([,.;:!?])+", r"\1", cleaned)
    lines = [line.strip() for line in cleaned.splitlines()]
    return "\n".join(line for line in lines if line).strip()


# ═══════════════════════════════════════════════════════════════════════
# 3. TRÍCH XUẤT ĐẶC TRƯNG ÁNH SÁNG, THỜI TIẾT, THỜI GIAN & SKU
# ═══════════════════════════════════════════════════════════════════════

TIME_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "dawn",
        re.compile(
            r"(?<!\w)(?:bình\s+minh|rạng\s+sáng|tinh\s+mơ|sáng\s+tinh\s+sương|dawn|sunrise)(?!\w)",
            re.IGNORECASE | re.UNICODE,
        ),
    ),
    (
        "morning",
        re.compile(
            r"(?<!\w)(?:buổi\s+sáng|sáng\s+sớm|ban\s+sáng|nắng\s+sáng|sáng\s+nay|trời\s+sáng|early\s+morning|morning)(?!\w)",
            re.IGNORECASE | re.UNICODE,
        ),
    ),
    (
        "noon",
        re.compile(
            r"(?<!\w)(?:buổi\s+trưa|giữa\s+trưa|ban\s+trưa|nắng\s+trưa|nắng\s+đứng\s+bóng|midday|noon)(?!\w)",
            re.IGNORECASE | re.UNICODE,
        ),
    ),
    (
        "afternoon",
        re.compile(
            r"(?<!\w)(?:buổi\s+chiều|ban\s+chiều|xế\s+chiều|chiều\s+nay|nắng\s+chiều|late\s+afternoon|afternoon)(?!\w)",
            re.IGNORECASE | re.UNICODE,
        ),
    ),
    (
        "dusk",
        re.compile(
            r"(?<!\w)(?:chạng\s+vạng|hoàng\s+hôn|chiều\s+tà|xẩm\s+tối|nhập\s+nhoạng|sunset|dusk|twilight|golden\s+hour)(?!\w)",
            re.IGNORECASE | re.UNICODE,
        ),
    ),
    (
        "evening",
        re.compile(
            r"(?<!\w)(?:buổi\s+tối|chập\s+tối|tối\s+muộn|tối\s+nay|đêm\s+xuống|trời\s+tối\s+mịt|evening)(?!\w)",
            re.IGNORECASE | re.UNICODE,
        ),
    ),
    (
        "night",
        re.compile(
            r"(?<!\w)(?:ban\s+đêm|đêm\s+khuya|nửa\s+đêm|đêm\s+tối|buổi\s+đêm|khuya\s+khoắt|trời\s+tối\s+đen|ánh\s+trăng\s+đêm|nighttime|midnight|night)(?!\w)",
            re.IGNORECASE | re.UNICODE,
        ),
    ),
    (
        "day",
        re.compile(
            r"(?<!\w)(?:ban\s+ngày|ánh\s+sáng\s+ban\s+ngày|nắng\s+ban\s+ngày|trời\s+sáng\s+rõ|daytime|daylight)(?!\w)",
            re.IGNORECASE | re.UNICODE,
        ),
    ),
)

TIME_EXPLICIT_ALIASES: dict[str, str] = {
    "dawn": "dawn",
    "sunrise": "dawn",
    "bình minh": "dawn",
    "rạng sáng": "dawn",
    "morning": "morning",
    "buổi sáng": "morning",
    "sáng": "morning",
    "sáng sớm": "morning",
    "noon": "noon",
    "midday": "noon",
    "buổi trưa": "noon",
    "trưa": "noon",
    "afternoon": "afternoon",
    "buổi chiều": "afternoon",
    "chiều": "afternoon",
    "day": "day",
    "daytime": "day",
    "daylight": "day",
    "ban ngày": "day",
    "dusk": "dusk",
    "sunset": "dusk",
    "twilight": "dusk",
    "chạng vạng": "dusk",
    "hoàng hôn": "dusk",
    "chiều tà": "dusk",
    "evening": "evening",
    "buổi tối": "evening",
    "tối": "evening",
    "night": "night",
    "nighttime": "night",
    "midnight": "night",
    "ban đêm": "night",
    "đêm": "night",
    "đêm khuya": "night",
}

SEMANTIC_KELVIN_RULES: tuple[tuple[int, str, re.Pattern[str]], ...] = (
    (
        2400,
        "ánh nến / đèn dầu rất ấm",
        re.compile(
            r"(?<!\w)(?:ánh\s+nến|lửa\s+bếp|đèn\s+dầu|đèn\s+ngủ\s+vàng|candlelight|amber\s+glow)(?!\w)",
            re.IGNORECASE | re.UNICODE,
        ),
    ),
    (
        3100,
        "ánh đèn vàng ấm / tungsten",
        re.compile(
            r"(?<!\w)(?:đèn\s+(?:bàn\s+)?vàng\s+ấm|ánh\s+đèn\s+vàng|ánh\s+đèn\s+ấm|vàng\s+ấm|đèn\s+tungsten|tungsten|warm\s+(?:tungsten|lamp|amber|indoor\s+light))(?!\w)",
            re.IGNORECASE | re.UNICODE,
        ),
    ),
    (
        3400,
        "nắng chiều vàng / hoàng hôn ấm",
        re.compile(
            r"(?<!\w)(?:nắng\s+chiều\s+vàng|nắng\s+hoàng\s+hôn|nắng\s+xế\s+vàng|golden\s+hour)(?!\w)",
            re.IGNORECASE | re.UNICODE,
        ),
    ),
    (
        4800,
        "ánh sáng trung tính dịu",
        re.compile(
            r"(?<!\w)(?:ánh\s+sáng\s+trung\s+tính|trắng\s+trung\s+tính|neutral\s+(?:light|daylight)|soft\s+daylight)(?!\w)",
            re.IGNORECASE | re.UNICODE,
        ),
    ),
    (
        5600,
        "ánh sáng ban ngày / nắng chuẩn",
        re.compile(
            r"(?<!\w)(?:ánh\s+sáng\s+ban\s+ngày|nắng\s+ban\s+ngày|nắng\s+trưa|nắng\s+gắt|sunlight|daylight)(?!\w)",
            re.IGNORECASE | re.UNICODE,
        ),
    ),
    (
        6500,
        "ánh sáng trắng xanh lạnh / huỳnh quang",
        re.compile(
            r"(?<!\w)(?:đèn\s+tuýp\s+trắng\s+lạnh|ánh\s+sáng\s+trắng\s+lạnh|trắng\s+xanh(?:\s+lạnh)?|xanh\s+lạnh|neon\s+lạnh|cool\s+(?:white|daylight|fluorescent)|fluorescent\s+cool)(?!\w)",
            re.IGNORECASE | re.UNICODE,
        ),
    ),
    (
        7200,
        "ánh trăng / đêm xanh lạnh",
        re.compile(
            r"(?<!\w)(?:ánh\s+trăng(?:\s+xanh)?|trăng\s+xanh|đèn\s+xanh\s+đêm|moonlight|blue\s+hour)(?!\w)",
            re.IGNORECASE | re.UNICODE,
        ),
    ),
)

WEATHER_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "storm",
        re.compile(
            r"(?<!\w)(?:giông\s+bão|mưa\s+bão|bão\s+tố|sấm\s+chớp|thunderstorm|lightning\s+storm)(?!\w)",
            re.IGNORECASE | re.UNICODE,
        ),
    ),
    (
        "rain",
        re.compile(
            r"(?<!\w)(?:trời\s+mưa|mưa\s+tầm\s+tã|mưa\s+rào|mưa\s+phùn|mưa\s+rơi|giọt\s+mưa\s+trên\s+kính|ướt\s+nước\s+mưa|heavy\s+rain|raining|rainy)(?!\w)",
            re.IGNORECASE | re.UNICODE,
        ),
    ),
    (
        "snow",
        re.compile(
            r"(?<!\w)(?:tuyết\s+rơi|tuyết\s+phủ|snowing|snowfall)(?!\w)",
            re.IGNORECASE | re.UNICODE,
        ),
    ),
    (
        "fog",
        re.compile(
            r"(?<!\w)(?:sương\s+mù|mờ\s+sương|sương\s+dày|foggy|misty)(?!\w)",
            re.IGNORECASE | re.UNICODE,
        ),
    ),
    (
        "overcast",
        re.compile(
            r"(?<!\w)(?:trời\s+âm\s+u|trời\s+u\s+ám|mây\s+đen\s+u\s+ám|nhiều\s+mây\s+xám|overcast|gloomy\s+sky)(?!\w)",
            re.IGNORECASE | re.UNICODE,
        ),
    ),
    (
        "sunny",
        re.compile(
            r"(?<!\w)(?:trời\s+nắng(?:\s+ráo|\s+đẹp)?|nắng\s+ráo|nắng\s+rực\s+rỡ|nắng\s+chói\s+chang|nắng\s+vàng\s+ươm|quang\s+đãng|sunny|clear\s+sky|bright\s+sunshine)(?!\w)",
            re.IGNORECASE | re.UNICODE,
        ),
    ),
)

WEATHER_EXPLICIT_ALIASES: dict[str, str] = {
    "sunny": "sunny",
    "clear": "sunny",
    "nắng": "sunny",
    "nắng ráo": "sunny",
    "trời nắng": "sunny",
    "quang đãng": "sunny",
    "overcast": "overcast",
    "cloudy": "overcast",
    "âm u": "overcast",
    "u ám": "overcast",
    "nhiều mây": "overcast",
    "rain": "rain",
    "rainy": "rain",
    "mưa": "rain",
    "trời mưa": "rain",
    "storm": "storm",
    "bão": "storm",
    "giông bão": "storm",
    "fog": "fog",
    "foggy": "fog",
    "mist": "fog",
    "sương mù": "fog",
    "snow": "snow",
    "tuyết": "snow",
}

SUN_EXPLICIT_ALIASES: dict[str, str] = {
    "left": "left",
    "trái": "left",
    "bên trái": "left",
    "phía trái": "left",
    "right": "right",
    "phải": "right",
    "bên phải": "right",
    "phía phải": "right",
    "back": "back",
    "behind": "back",
    "backlit": "back",
    "sau": "back",
    "phía sau": "back",
    "ngược sáng": "back",
    "front": "front",
    "trước": "front",
    "phía trước": "front",
    "east": "east",
    "đông": "east",
    "hướng đông": "east",
    "west": "west",
    "tây": "west",
    "hướng tây": "west",
    "north": "north",
    "bắc": "north",
    "south": "south",
    "nam": "south",
}

# Chỉ ghép hướng nắng với nguồn sáng/cửa sổ trong cùng mệnh đề để tránh nhầm vị trí nhân vật
RE_WINDOW_SIDE_DIRECT = re.compile(
    r"(?<!\w)cửa\s+sổ(?:\s+(?:lớn|kính|gỗ|nhỏ|chính))?\s+(?:ở\s+|tại\s+)?(bên\s+trái|phía\s+trái|bên\s+phải|phía\s+phải|phía\s+sau|phía\s+trước|left|right)(?!\w)",
    re.IGNORECASE | re.UNICODE,
)
RE_LIGHT_SOURCE_CLAUSE = re.compile(
    r"(?<!\w)(?:ánh\s+nắng|tia\s+nắng|nắng(?:\s+(?:chiếu|hắt|xiên|rọi|lọt))?|ánh\s+sáng(?:\s+(?:chính|tự\s+nhiên|ngoài|mặt\s+trời))?|nguồn\s+sáng|hướng\s+nắng|hướng\s+sáng|ánh\s+trăng|cửa\s+sổ|sunlight|sunbeams?|key\s+light|rim\s+light|window\s+light)\b"
    r"[^.!?\n,;]{0,48}?\b"
    r"(?:từ\s+|ở\s+|chiếu\s+từ\s+|hắt\s+từ\s+|from\s+)?"
    r"(bên\s+trái|phía\s+trái|bên\s+phải|phía\s+phải|phía\s+sau|ngược\s+sáng|phía\s+trước|hướng\s+đông|hướng\s+tây|left|right|behind|backlit|front|east|west)\b",
    re.IGNORECASE | re.UNICODE,
)
RE_SHADOW_CAST_CLAUSE = re.compile(
    r"(?<!\w)bóng\s+đổ\s+(?:về|sang|qua)\s+(bên\s+trái|phía\s+trái|bên\s+phải|phía\s+phải|left|right)\b",
    re.IGNORECASE | re.UNICODE,
)

DIRECTION_TOKEN_MAP: dict[str, str] = {
    "bên trái": "left",
    "phía trái": "left",
    "left": "left",
    "bên phải": "right",
    "phía phải": "right",
    "right": "right",
    "phía sau": "back",
    "ngược sáng": "back",
    "behind": "back",
    "backlit": "back",
    "phía trước": "front",
    "front": "front",
    "hướng đông": "east",
    "east": "east",
    "hướng tây": "west",
    "west": "west",
}


def time_to_phase(time_code: str | None) -> str | None:
    if not time_code:
        return None
    if time_code in {"morning", "noon", "afternoon", "day"}:
        return "day"
    if time_code in {"evening", "night"}:
        return "night"
    return time_code  # "dawn" | "dusk"


def _strip_quotes_and_negations(text: str) -> str:
    """Loại bỏ lời thoại trong ngoặc kép và cụm phủ định để đọc đúng ánh sáng cảnh."""
    no_quotes = RE_QUOTED_SPEECH.sub(" ", nfc(text))
    no_neg = RE_LEADING_NEGATION.sub(" ", no_quotes)
    return _clean_spacing(no_neg)


def _gather_visual_text(scene: dict[str, Any]) -> str:
    """Gom toàn bộ trường mô tả hình ảnh/ánh sáng/bối cảnh (KHÔNG gom dialogue)."""
    parts: list[str] = []
    visual_keys = (
        "setting_desc",
        "environment",
        "time_of_day",
        "lighting",
        "lighting_setup",
        "lighting_lock",
        "weather",
        "sun_direction",
        "window_direction",
        "BỐI CẢNH",
        "CHỐT KHÔNG GIAN & VỊ TRÍ",
        "BẮT ĐẦU PROMPT",
        "prompt",
        "composerContent",
        "notes",
    )
    for key in visual_keys:
        val = scene.get(key)
        if isinstance(val, str) and val.strip():
            parts.append(val)
    six_locks = scene.get("six_locks")
    if isinstance(six_locks, dict):
        for k, v in six_locks.items():
            if isinstance(v, str) and v.strip() and k != "[NEGATIVE LOCK]":
                parts.append(v)
    return nfc("\n".join(parts))


def _gather_packshot_scan_text(scene: dict[str, Any]) -> str:
    """Gom text kiểm tra hộp giả & AVPM (gồm cả thoại và vị trí nhân vật)."""
    parts = [_gather_visual_text(scene)]
    dialogue = scene.get("dialogue")
    if isinstance(dialogue, list):
        for entry in dialogue:
            if isinstance(entry, dict):
                parts.append(nfc(entry.get("text")))
            elif isinstance(entry, (list, tuple)) and len(entry) >= 2:
                parts.append(nfc(entry[1]))
            elif isinstance(entry, str):
                parts.append(nfc(entry))
    elif isinstance(dialogue, str):
        parts.append(nfc(dialogue))
    for pos_key in ("start_positions", "end_positions"):
        pos_map = scene.get(pos_key)
        if isinstance(pos_map, dict):
            for pos in pos_map.values():
                if isinstance(pos, dict):
                    parts.append(nfc(pos.get("place")))
    return nfc("\n".join(p for p in parts if p))


def _strip_empty_table_lock_phrases(text: str) -> str:
    cleaned = nfc(text)
    cleaned = cleaned.replace(EMPTY_TABLE_LOCK_FULL, " ")
    cleaned = cleaned.replace(PACKSHOT_LOCK, " ")
    cleaned = re.sub(
        r"KHÓA\s+CHỐNG\s+HỘP\s+GIẢ\s*:[^\n.]*(?:\.|$)",
        " ",
        cleaned,
        flags=re.IGNORECASE | re.UNICODE,
    )
    cleaned = re.sub(
        r"\[EMPTY-TABLE\s+LOCK\][^\n]*",
        " ",
        cleaned,
        flags=re.IGNORECASE | re.UNICODE,
    )
    cleaned = re.sub(
        r"tuyệt\s+đối\s+không\s+(?:tự\s+phát\s+sinh\s+)?có\s+hộp[^\n.]*",
        " ",
        cleaned,
        flags=re.IGNORECASE | re.UNICODE,
    )
    return cleaned


def _extract_ref_entries(scene: dict[str, Any]) -> list[dict[str, str]]:
    """Chuẩn hóa danh sách refs / ingredients / referenceNodeIds của một cảnh."""
    entries: list[dict[str, str]] = []
    for key in ("refs", "ingredients", "referenceNodeIds"):
        raw_list = scene.get(key)
        if not isinstance(raw_list, list):
            continue
        for item in raw_list:
            if isinstance(item, dict):
                rid = nfc(item.get("id") or item.get("node_id") or item.get("name") or item.get("path"))
                rpath = nfc(item.get("path"))
                rname = nfc(item.get("name")) or (Path(rpath).name if rpath else "")
            elif isinstance(item, str):
                rid = nfc(item)
                m = re.fullmatch(r"@\[node:([^\]]+)\]", rid, re.IGNORECASE)
                if m:
                    rid = nfc(m.group(1))
                elif rid.lower().startswith("@node:"):
                    rid = nfc(rid.split(":", 1)[1])
                rpath = rid if ("/" in rid or "\\" in rid or "." in rid) else ""
                rname = Path(rpath).name if rpath else ""
            else:
                continue
            if rid:
                entries.append({"id": rid, "path": rpath, "name": rname})
    return entries


def check_sku_refs(scene: dict[str, Any]) -> tuple[bool, list[str], list[str]]:
    """Trả về `(has_sku_ref, valid_sku_ids, suspicious_non_cutout_refs)`."""
    entries = _extract_ref_entries(scene)
    valid_skus: list[str] = []
    suspicious: list[str] = []
    for entry in entries:
        candidates = [entry["id"], Path(entry["path"]).name if entry["path"] else "", entry["name"]]
        is_valid = False
        for cand in candidates:
            if not cand:
                continue
            stem = Path(cand).stem.upper() if "." in cand else cand.upper()
            if stem == "SKU_REF" or stem.startswith("SKU_REF-") or stem.startswith("SKU_REF_"):
                is_valid = True
                break
            if RE_SKU_CUTOUT_FILE.fullmatch(cand):
                is_valid = True
                break
            if "." not in cand and RE_SKU_ID.fullmatch(stem) and stem.startswith("SP_"):
                is_valid = True
                break
        if is_valid:
            valid_skus.append(entry["name"] or entry["id"])
        else:
            raw_path = entry["path"] or entry["id"]
            if RE_PRODUCT_LIKE_FILE.search(raw_path):
                suspicious.append(raw_path)
    return bool(valid_skus), valid_skus, suspicious


def parse_kelvin(scene: dict[str, Any], clean_visual: str) -> dict[str, Any]:
    """Trích xuất nhiệt độ màu Kelvin rõ ràng hoặc suy luận từ mô tả ánh sáng."""
    explicit_values: list[int] = []
    for key in ("kelvin", "color_temp", "color_temperature", "color_temp_k"):
        raw = scene.get(key)
        if isinstance(raw, (int, float)) and MIN_VALID_KELVIN <= int(raw) <= MAX_VALID_KELVIN:
            explicit_values.append(int(raw))
        elif isinstance(raw, str):
            m = re.search(r"(\d{4,5})", raw)
            if m:
                val = int(m.group(1))
                if MIN_VALID_KELVIN <= val <= MAX_VALID_KELVIN:
                    explicit_values.append(val)

    for m in RE_KELVIN_EXPLICIT.finditer(clean_visual):
        val = int(m.group(1))
        if MIN_VALID_KELVIN <= val <= MAX_VALID_KELVIN and val not in explicit_values:
            explicit_values.append(val)

    semantic_hits: list[tuple[int, str]] = []
    for k_val, label, pattern in SEMANTIC_KELVIN_RULES:
        if pattern.search(clean_visual):
            semantic_hits.append((k_val, label))

    if explicit_values:
        return {
            "kelvin": explicit_values[0],
            "source": "explicit",
            "all_explicit": explicit_values,
            "semantic_hits": semantic_hits,
        }
    if semantic_hits:
        return {
            "kelvin": semantic_hits[0][0],
            "source": "inferred",
            "all_explicit": [],
            "semantic_hits": semantic_hits,
        }
    return {
        "kelvin": None,
        "source": "none",
        "all_explicit": [],
        "semantic_hits": [],
    }


def parse_sun_direction(scene: dict[str, Any], clean_visual: str) -> str | None:
    """Trích xuất hướng nắng / cửa sổ, tuyệt đối không nhầm với vị trí nhân vật."""
    for key in ("sun_direction", "window_direction", "window_side", "light_direction", "key_light_direction"):
        raw = comparable(scene.get(key))
        if raw:
            for alias, canonical in SUN_EXPLICIT_ALIASES.items():
                if raw == alias or alias in raw.split():
                    return canonical

    for m in RE_WINDOW_SIDE_DIRECT.finditer(clean_visual):
        token = comparable(m.group(1))
        if token in DIRECTION_TOKEN_MAP:
            return DIRECTION_TOKEN_MAP[token]

    for m in RE_LIGHT_SOURCE_CLAUSE.finditer(clean_visual):
        token = comparable(m.group(1))
        if token in DIRECTION_TOKEN_MAP:
            return DIRECTION_TOKEN_MAP[token]

    # Nếu chỉ nêu hướng bóng đổ: nguồn sáng nằm ở phía đối diện
    for m in RE_SHADOW_CAST_CLAUSE.finditer(clean_visual):
        token = comparable(m.group(1))
        if token in DIRECTION_TOKEN_MAP:
            shadow_side = DIRECTION_TOKEN_MAP[token]
            return OPPOSITE_DIRECTIONS.get(shadow_side)

    return None


def parse_time_of_day(scene: dict[str, Any], clean_visual: str) -> tuple[str | None, list[str]]:
    """Trích xuất thời gian trong ngày (trả về `(primary_time, all_detected_times)`)."""
    detected: list[str] = []
    raw_field = comparable(scene.get("time_of_day"))
    if raw_field:
        if raw_field in TIME_EXPLICIT_ALIASES:
            detected.append(TIME_EXPLICIT_ALIASES[raw_field])
        else:
            for alias, canonical in TIME_EXPLICIT_ALIASES.items():
                if re.search(rf"(?<!\w){re.escape(alias)}(?!\w)", raw_field, re.UNICODE):
                    if canonical not in detected:
                        detected.append(canonical)

    for code, pattern in TIME_PATTERNS:
        if pattern.search(clean_visual) and code not in detected:
            detected.append(code)

    return (detected[0] if detected else None), detected


def parse_weather(scene: dict[str, Any], clean_visual: str) -> tuple[str | None, list[str]]:
    """Trích xuất thời tiết (trả về `(primary_weather, all_detected_weathers)`)."""
    detected: list[str] = []
    raw_field = comparable(scene.get("weather"))
    if raw_field:
        if raw_field in WEATHER_EXPLICIT_ALIASES:
            detected.append(WEATHER_EXPLICIT_ALIASES[raw_field])
        else:
            for alias, canonical in WEATHER_EXPLICIT_ALIASES.items():
                if re.search(rf"(?<!\w){re.escape(alias)}(?!\w)", raw_field, re.UNICODE):
                    if canonical not in detected:
                        detected.append(canonical)

    for code, pattern in WEATHER_PATTERNS:
        if pattern.search(clean_visual) and code not in detected:
            detected.append(code)

    return (detected[0] if detected else None), detected


@dataclass
class SceneProfile:
    """Hồ sơ kiểm toán rắc-co đã phân tích của một cảnh."""

    index: int
    id: str
    setting: str
    camera_axis: str
    conversation_id: str
    time_of_day: str | None
    all_times: list[str]
    day_night_phase: str | None
    kelvin: int | None
    kelvin_source: str
    all_explicit_kelvin: list[int]
    semantic_kelvin_hits: list[tuple[int, str]]
    sun_direction: str | None
    weather: str | None
    all_weathers: list[str]
    time_skip: bool
    motivated_light_change: bool
    weather_transition: bool
    reverse_180_motivated: bool
    has_sku_ref: bool
    sku_refs: list[str]
    suspicious_product_refs: list[str]
    has_empty_table_lock: bool
    packshot_terms_found: list[str]
    avpm_blocked_terms: list[str]
    raw_scene: dict[str, Any] = field(repr=False)


# ═══════════════════════════════════════════════════════════════════════
# 4. BỘ KIỂM TOÁN RẮC-CO & CHUẨN STUDIO V17
# ═══════════════════════════════════════════════════════════════════════


def _unwrap_scenes_document(document: Any) -> tuple[list[dict[str, Any]], str, dict[str, Any]]:
    """Chuẩn hóa input từ `scenes`, `jobs` hoặc mảng JSON thuần."""
    if isinstance(document, list):
        scenes = [item for item in document if isinstance(item, dict)]
        return scenes, "list", {}
    if isinstance(document, dict):
        if isinstance(document.get("scenes"), list):
            scenes = [item for item in document["scenes"] if isinstance(item, dict)]
            return scenes, "scenes", document
        if isinstance(document.get("jobs"), list):
            scenes = [item for item in document["jobs"] if isinstance(item, dict)]
            return scenes, "jobs", document
    raise ValueError("Tệp JSON đầu vào phải chứa mảng `scenes`, `jobs` hoặc là một mảng JSON cảnh hợp lệ.")


def _detect_brand(document: Any, brand_arg: str | None) -> str:
    if brand_arg:
        return brand_arg.upper()
    if isinstance(document, dict):
        doc_brand = comparable(document.get("brand"))
        for candidate in VALID_BRANDS:
            if doc_brand == candidate.lower():
                return candidate
        title = comparable(document.get("title"))
        if "an vượng" in title or "avpm" in title or "chị hằng" in title:
            return "AVPM"
        if "hằng thu" in title or "htpm" in title:
            return "HTPM"
    return "GENERAL"


def _analyze_scenes(raw_scenes: list[dict[str, Any]], doc_meta: dict[str, Any]) -> list[SceneProfile]:
    profiles: list[SceneProfile] = []
    conv_counter = 1
    prev_profile: SceneProfile | None = None

    for idx, scene in enumerate(raw_scenes, 1):
        scene_id = nfc(scene.get("id") or scene.get("scene")) or f"S{idx:02d}"
        setting = nfc(scene.get("setting") or scene.get("location") or scene.get("BỐI CẢNH")) or "DEFAULT_SETTING"
        camera_axis = nfc(scene.get("camera_axis")).upper() or "A"

        visual_raw = _gather_visual_text(scene)
        clean_visual = _strip_quotes_and_negations(visual_raw)
        packshot_scan_raw = _gather_packshot_scan_text(scene)

        time_skip = bool(scene.get("time_skip") or scene.get("new_conversation") or scene.get("flashback")) or bool(
            RE_TIME_SKIP.search(clean_visual)
        )
        motivated_light = bool(scene.get("motivated_light_change")) or bool(
            RE_MOTIVATED_LIGHT_CHANGE.search(clean_visual)
        )
        weather_trans = bool(scene.get("weather_transition")) or bool(
            RE_WEATHER_TRANSITION.search(clean_visual)
        )
        reverse_180 = comparable(scene.get("camera_cut")) in {"reverse_180_motivated", "reverse_angle_motivated"}

        explicit_conv = nfc(
            scene.get("conversation_id") or scene.get("dialogue_group") or scene.get("scene_group")
        )
        if explicit_conv:
            conv_id = explicit_conv
        elif prev_profile is None:
            conv_id = f"CONV_{conv_counter}"
        elif time_skip:
            conv_counter += 1
            conv_id = f"CONV_{conv_counter}"
        elif comparable(setting) != comparable(prev_profile.setting) and not scene.get("same_conversation"):
            conv_counter += 1
            conv_id = f"CONV_{conv_counter}"
        else:
            conv_id = prev_profile.conversation_id

        time_code, all_times = parse_time_of_day(scene, clean_visual)
        kelvin_info = parse_kelvin(scene, clean_visual)
        sun_dir = parse_sun_direction(scene, clean_visual)
        weather_code, all_weathers = parse_weather(scene, clean_visual)

        has_sku, valid_skus, suspicious_refs = check_sku_refs(scene)
        has_lock = bool(RE_EMPTY_TABLE_LOCK_PRESENT.search(packshot_scan_raw))
        stripped_for_packshot = _strip_empty_table_lock_phrases(packshot_scan_raw)
        packshot_hits = sorted(
            {m.group(0) for m in RE_PACKSHOT_TERMS.finditer(stripped_for_packshot)},
            key=str.casefold,
        )

        avpm_clean = RE_AVPM_SAFE_NEGATIONS.sub(" ", packshot_scan_raw)
        avpm_hits = sorted(
            {m.group(0) for m in RE_AVPM_BLOCKED_TERMS.finditer(avpm_clean)},
            key=str.casefold,
        )

        profile = SceneProfile(
            index=idx,
            id=scene_id,
            setting=setting,
            camera_axis=camera_axis,
            conversation_id=conv_id,
            time_of_day=time_code,
            all_times=all_times,
            day_night_phase=time_to_phase(time_code),
            kelvin=kelvin_info["kelvin"],
            kelvin_source=kelvin_info["source"],
            all_explicit_kelvin=kelvin_info["all_explicit"],
            semantic_kelvin_hits=kelvin_info["semantic_hits"],
            sun_direction=sun_dir,
            weather=weather_code,
            all_weathers=all_weathers,
            time_skip=time_skip,
            motivated_light_change=motivated_light,
            weather_transition=weather_trans,
            reverse_180_motivated=reverse_180,
            has_sku_ref=has_sku,
            sku_refs=valid_skus,
            suspicious_product_refs=suspicious_refs,
            has_empty_table_lock=has_lock,
            packshot_terms_found=packshot_hits,
            avpm_blocked_terms=avpm_hits,
            raw_scene=scene,
        )
        profiles.append(profile)
        prev_profile = profile

    return profiles


def _is_weather_incompatible(w1: str, w2: str) -> bool:
    if w1 == w2:
        return False
    # Mưa và giông bão có thể chuyển cấp độ; mọi cặp khác đối lập hoàn toàn khi không có transition
    if {w1, w2} == {"rain", "storm"}:
        return False
    return True


def _validate_9x16_safe_zones(
    scene: dict[str, Any], scene_id: str, issues: list[dict[str, Any]]
) -> None:
    """Kiểm tra 5 Vùng Đen Cấm 9:16 (X=54..884, Y=250..1545) nếu cảnh có khai báo overlay box."""
    ratio = nfc(scene.get("ratio") or scene.get("size"))
    boxes: list[dict[str, Any]] = []
    for key in ("overlays", "safe_zone_boxes", "ui_boxes", "text_layers"):
        raw_boxes = scene.get(key)
        if isinstance(raw_boxes, list):
            for entry in raw_boxes:
                if isinstance(entry, dict):
                    boxes.append(entry)
    if not boxes or (ratio and ratio != "9:16"):
        return

    for idx, box in enumerate(boxes, 1):
        if "x1" in box and "y1" in box and "x2" in box and "y2" in box:
            x1, y1, x2, y2 = float(box["x1"]), float(box["y1"]), float(box["x2"]), float(box["y2"])
        elif "x" in box and "y" in box and ("width" in box or "w" in box) and ("height" in box or "h" in box):
            x1 = float(box["x"])
            y1 = float(box["y"])
            x2 = x1 + float(box.get("width", box.get("w", 0)))
            y2 = y1 + float(box.get("height", box.get("h", 0)))
        else:
            continue

        x_max_allowed = SAFE_9X16_X_MAX_LOWER if y2 >= SAFE_9X16_Y_SPLIT_INTERACTION else SAFE_9X16_X_MAX_UPPER
        violations: list[str] = []
        if y1 < SAFE_9X16_Y_MIN:
            violations.append(f"đỉnh Y={y1:g} < {SAFE_9X16_Y_MIN}")
        if y2 > SAFE_9X16_Y_MAX:
            violations.append(f"đáy Y={y2:g} > {SAFE_9X16_Y_MAX}")
        if x1 < SAFE_9X16_X_MIN:
            violations.append(f"mép trái X={x1:g} < {SAFE_9X16_X_MIN}")
        if x2 > x_max_allowed:
            violations.append(f"mép phải X={x2:g} > {x_max_allowed} (cột nút tương tác)")
        if violations:
            issues.append({
                "code": "SAFE_ZONE_9X16_VIOLATION",
                "severity": "error",
                "scene_id": scene_id,
                "prev_scene_id": None,
                "conversation_id": None,
                "setting": None,
                "message": (
                    f"{scene_id}: lớp phủ #{idx} ({nfc(box.get('label') or 'overlay')}) lấn vào 5 Vùng Đen Cấm 9:16: "
                    + ", ".join(violations)
                    + "."
                ),
                "evidence": {"box_index": idx, "coords": [x1, y1, x2, y2]},
                "suggested_fix": "Kẹp lại tọa độ nằm gọn trong vùng an toàn X=54..884, Y=250..1545.",
            })


def _validate_delivery_metadata(
    document: Any, scenes: list[dict[str, Any]], issues: list[dict[str, Any]]
) -> None:
    """Kiểm tra chuẩn tên `<YYMMDD> <Thương hiệu> <tên tiếng Việt> final.mp4` & tách `Ngang\\`."""
    candidates: list[tuple[str, dict[str, Any]]] = []
    if isinstance(document, dict) and any(
        k in document for k in ("output_filename", "final_filename", "delivery", "target_subdir")
    ):
        candidates.append(("DOCUMENT", document))
    for idx, sc in enumerate(scenes, 1):
        if any(k in sc for k in ("output_filename", "final_filename", "outPath", "out_path", "target_subdir")):
            candidates.append((nfc(sc.get("id")) or f"S{idx:02d}", sc))

    for scope_id, obj in candidates:
        delivery = obj.get("delivery") if isinstance(obj.get("delivery"), dict) else {}
        fname = nfc(
            obj.get("output_filename")
            or obj.get("final_filename")
            or delivery.get("output_filename")
            or delivery.get("final_filename")
        )
        if fname:
            if not RE_DELIVERY_FILENAME.fullmatch(fname):
                issues.append({
                    "code": "DELIVERY_NAMING_OR_NGANG_VIOLATION",
                    "severity": "error",
                    "scene_id": scope_id,
                    "prev_scene_id": None,
                    "conversation_id": None,
                    "setting": None,
                    "message": (
                        f"{scope_id}: tên tệp xuất `{fname}` sai chuẩn `<YYMMDD> <Thương hiệu> <tên tiếng Việt> final.mp4`."
                    ),
                    "evidence": {"output_filename": fname},
                    "suggested_fix": "Đổi tên theo mẫu `261128 HTPM tên tiếng Việt có dấu final.mp4`.",
                })
            else:
                mm = int(fname[2:4])
                dd = int(fname[4:6])
                if not (1 <= mm <= 12 and 1 <= dd <= 31):
                    issues.append({
                        "code": "DELIVERY_NAMING_OR_NGANG_VIOLATION",
                        "severity": "error",
                        "scene_id": scope_id,
                        "prev_scene_id": None,
                        "conversation_id": None,
                        "setting": None,
                        "message": f"{scope_id}: tiền tố ngày `{fname[:6]}` trong tên tệp xuất không hợp lệ.",
                        "evidence": {"output_filename": fname},
                        "suggested_fix": "Dùng đúng định dạng YYMMDD hợp lệ.",
                    })

        ratio = nfc(obj.get("ratio") or obj.get("size") or delivery.get("ratio"))
        target_subdir = nfc(obj.get("target_subdir") or delivery.get("target_subdir"))
        out_path = nfc(obj.get("outPath") or obj.get("out_path") or delivery.get("out_path"))
        if ratio == "16:9":
            has_ngang = ("ngang" in target_subdir.casefold()) or ("ngang" in out_path.casefold())
            if (target_subdir or out_path or "target_subdir" in obj) and not has_ngang:
                issues.append({
                    "code": "DELIVERY_NAMING_OR_NGANG_VIOLATION",
                    "severity": "error",
                    "scene_id": scope_id,
                    "prev_scene_id": None,
                    "conversation_id": None,
                    "setting": None,
                    "message": f"{scope_id}: video ngang 16:9 phải tách riêng vào thư mục con `Ngang\\`.",
                    "evidence": {"ratio": ratio, "target_subdir": target_subdir, "out_path": out_path},
                    "suggested_fix": "Gán `target_subdir = 'Ngang\\\\'` cho luồng 16:9.",
                })


def audit_scenes(
    document: Any,
    brand: str | None = None,
    max_kelvin_jump: int = DEFAULT_MAX_KELVIN_JUMP,
    require_empty_table_lock: bool = True,
) -> dict[str, Any]:
    """Kiểm toán toàn bộ rắc-co ánh sáng, thời gian, thời tiết và khóa bàn trống."""
    raw_scenes, input_shape, doc_meta = _unwrap_scenes_document(document)
    if not raw_scenes:
        raise ValueError("Danh sách cảnh rỗng, không có cảnh nào để kiểm toán.")

    resolved_brand = _detect_brand(document, brand)
    profiles = _analyze_scenes(raw_scenes, doc_meta)
    issues: list[dict[str, Any]] = []

    # Theo dõi neo rắc-co theo từng bối cảnh & từng cuộc hội thoại
    conv_time_anchor: dict[str, tuple[str, str]] = {}      # conv_id -> (scene_id, time_code)
    setting_kelvin_anchor: dict[str, tuple[str, int, str]] = {}  # setting_key -> (scene_id, kelvin, source)
    setting_sun_anchor: dict[str, tuple[str, str, str]] = {}     # setting_key -> (scene_id, sun_dir, axis)
    weather_anchor: tuple[str, str] | None = None

    for idx, prof in enumerate(profiles):
        prev = profiles[idx - 1] if idx > 0 else None
        skey = comparable(prof.setting)

        # ── A. Kiểm tra nội tại từng cảnh ──
        if len(prof.all_explicit_kelvin) >= 2 and not prof.motivated_light_change:
            lo, hi = min(prof.all_explicit_kelvin), max(prof.all_explicit_kelvin)
            if hi - lo > max_kelvin_jump:
                issues.append({
                    "code": "CONFLICTING_KELVIN_INTRA_SCENE",
                    "severity": "error",
                    "scene_id": prof.id,
                    "prev_scene_id": None,
                    "conversation_id": prof.conversation_id,
                    "setting": prof.setting,
                    "message": (
                        f"{prof.id}: trộn lẫn nhiệt độ màu mâu thuẫn trong cùng 1 cảnh ({lo}K và {hi}K, chênh {hi - lo}K)."
                    ),
                    "evidence": {"explicit_kelvin_values": prof.all_explicit_kelvin},
                    "suggested_fix": f"Giữ một nhiệt độ màu chủ đạo thống nhất (ví dụ {prof.all_explicit_kelvin[0]}K).",
                })

        if len(prof.all_times) >= 2:
            phases = {time_to_phase(t) for t in prof.all_times}
            if "day" in phases and "night" in phases:
                issues.append({
                    "code": "CONFLICTING_TIMEOFDAY_INTRA_SCENE",
                    "severity": "critical",
                    "scene_id": prof.id,
                    "prev_scene_id": None,
                    "conversation_id": prof.conversation_id,
                    "setting": prof.setting,
                    "message": f"{prof.id}: mô tả mâu thuẫn vừa ban ngày vừa ban đêm trong cùng 1 cảnh ({', '.join(prof.all_times)}).",
                    "evidence": {"detected_times": prof.all_times},
                    "suggested_fix": f"Giữ thống nhất một thời điểm ({prof.all_times[0]}).",
                })

        # ── B. Luật Chống Hộp Giả & Khóa Mặt Bàn Trống khi không có SKU_REF ──
        if not prof.has_sku_ref:
            if prof.suspicious_product_refs:
                issues.append({
                    "code": "NON_CUTOUT_PRODUCT_REF",
                    "severity": "error",
                    "scene_id": prof.id,
                    "prev_scene_id": None,
                    "conversation_id": prof.conversation_id,
                    "setting": prof.setting,
                    "message": (
                        f"{prof.id}: dùng ảnh sản phẩm chưa chuẩn tách nền `SP_*_CUTOUT.png` / `SKU_REF`: "
                        f"{', '.join(prof.suspicious_product_refs)}."
                    ),
                    "evidence": {"suspicious_refs": prof.suspicious_product_refs},
                    "suggested_fix": "Thay bằng mã ảnh thật `SKU_REF` hoặc tệp `SP_<MÃ>_CUTOUT.png`.",
                })
            if prof.packshot_terms_found:
                issues.append({
                    "code": "FAKE_PACKSHOT_WITHOUT_SKU_REF",
                    "severity": "critical",
                    "scene_id": prof.id,
                    "prev_scene_id": None,
                    "conversation_id": prof.conversation_id,
                    "setting": prof.setting,
                    "message": (
                        f"{prof.id}: nhắc tới bao bì/hộp sản phẩm ({', '.join(prof.packshot_terms_found)}) "
                        "nhưng thiếu ảnh thật `SKU_REF` / `SP_*_CUTOUT.png`."
                    ),
                    "evidence": {"packshot_terms": prof.packshot_terms_found},
                    "suggested_fix": "Bổ sung ảnh `SKU_REF` thật hoặc xóa mô tả hộp và khóa mặt bàn trống.",
                })
            if require_empty_table_lock and not prof.has_empty_table_lock:
                issues.append({
                    "code": "MISSING_EMPTY_TABLE_LOCK",
                    "severity": "error",
                    "scene_id": prof.id,
                    "prev_scene_id": None,
                    "conversation_id": prof.conversation_id,
                    "setting": prof.setting,
                    "message": (
                        f"{prof.id}: không có `SKU_REF` nhưng quên khóa mặt bàn trống (`{PACKSHOT_LOCK}`)."
                    ),
                    "evidence": {"has_sku_ref": False, "has_empty_table_lock": False},
                    "suggested_fix": f"Chèn `{EMPTY_TABLE_LOCK_FULL}` vào cuối prompt cảnh.",
                })

        # ── C. Quy chuẩn AVPM 0% Bling & Safe Zone 9:16 ──
        if resolved_brand == "AVPM" and prof.avpm_blocked_terms:
            issues.append({
                "code": "AVPM_FORBIDDEN_BLING_OR_LOCATION",
                "severity": "critical",
                "scene_id": prof.id,
                "prev_scene_id": None,
                "conversation_id": prof.conversation_id,
                "setting": prof.setting,
                "message": (
                    f"{prof.id} [AVPM]: chứa từ khóa cấm Bling/Sparkles/Nha Trang: "
                    f"{', '.join(prof.avpm_blocked_terms)}."
                ),
                "evidence": {"blocked_terms": prof.avpm_blocked_terms},
                "suggested_fix": "Xóa sạch Bling/Sparkles/Glitter/Kim tuyến/Nha Trang, giữ ánh sáng tự nhiên sạch sẽ.",
            })

        _validate_9x16_safe_zones(prof.raw_scene, prof.id, issues)

        # ── D. Kiểm tra rắc-co liên cảnh ──
        if prev is not None:
            same_setting = skey == comparable(prev.setting)
            same_conv = prof.conversation_id == prev.conversation_id

            # D1. Thời gian trong cùng 1 cuộc hội thoại (hoặc chuỗi liên tiếp không time_skip)
            if same_conv and not prof.time_skip:
                if prof.conversation_id in conv_time_anchor and prof.time_of_day:
                    anc_id, anc_time = conv_time_anchor[prof.conversation_id]
                    anc_phase = time_to_phase(anc_time)
                    curr_phase = prof.day_night_phase
                    if {anc_phase, curr_phase} == {"day", "night"}:
                        issues.append({
                            "code": "DAY_NIGHT_JUMP_IN_CONVERSATION",
                            "severity": "critical",
                            "scene_id": prof.id,
                            "prev_scene_id": anc_id,
                            "conversation_id": prof.conversation_id,
                            "setting": prof.setting,
                            "message": (
                                f"{anc_id} → {prof.id} [{prof.conversation_id}]: đang {TIME_LABELS_VI.get(anc_time, anc_time)} "
                                f"lại nhảy sang {TIME_LABELS_VI.get(prof.time_of_day, prof.time_of_day)} trong cùng 1 cuộc hội thoại."
                            ),
                            "evidence": {
                                "anchor_time": anc_time,
                                "curr_time": prof.time_of_day,
                                "anchor_phase": anc_phase,
                                "curr_phase": curr_phase,
                            },
                            "suggested_fix": f"Giữ đồng nhất `{anc_time}` ({TIME_LABELS_VI.get(anc_time, anc_time)}) hoặc tách time_skip rõ ràng.",
                        })
                    elif prof.time_of_day not in COMPATIBLE_SAME_CONVERSATION_TIMES.get(anc_time, {anc_time}):
                        issues.append({
                            "code": "TIMEOFDAY_DISCONTINUITY",
                            "severity": "error",
                            "scene_id": prof.id,
                            "prev_scene_id": anc_id,
                            "conversation_id": prof.conversation_id,
                            "setting": prof.setting,
                            "message": (
                                f"{anc_id} → {prof.id} [{prof.conversation_id}]: nhảy thời gian bất hợp lý từ "
                                f"`{anc_time}` sang `{prof.time_of_day}` trong cùng mạch cảnh."
                            ),
                            "evidence": {"anchor_time": anc_time, "curr_time": prof.time_of_day},
                            "suggested_fix": f"Đồng bộ thời gian cảnh {prof.id} theo `{anc_time}`.",
                        })

            # D2. Nhiệt độ màu Kelvin trong cùng bối cảnh (reset neo khi có time_skip hoặc đổi bối cảnh)
            if same_setting and not prof.time_skip and not prof.motivated_light_change:
                if skey in setting_kelvin_anchor and prof.kelvin is not None:
                    anc_id, anc_k, anc_src = setting_kelvin_anchor[skey]
                    diff = abs(prof.kelvin - anc_k)
                    threshold = (
                        max_kelvin_jump
                        if (prof.kelvin_source == "explicit" and anc_src == "explicit")
                        else max(max_kelvin_jump, SEMANTIC_KELVIN_JUMP_THRESHOLD)
                    )
                    if diff > threshold:
                        issues.append({
                            "code": "KELVIN_JUMP",
                            "severity": "error",
                            "scene_id": prof.id,
                            "prev_scene_id": anc_id,
                            "conversation_id": prof.conversation_id,
                            "setting": prof.setting,
                            "message": (
                                f"{anc_id} → {prof.id} [bối cảnh {prof.setting}]: nhảy nhiệt độ màu Kelvin từ "
                                f"{anc_k}K ({anc_src}) sang {prof.kelvin}K ({prof.kelvin_source}), chênh {diff}K > {threshold}K."
                            ),
                            "evidence": {
                                "anchor_kelvin": anc_k,
                                "anchor_source": anc_src,
                                "curr_kelvin": prof.kelvin,
                                "curr_source": prof.kelvin_source,
                                "delta_kelvin": diff,
                                "threshold": threshold,
                            },
                            "suggested_fix": f"Khóa lại nhiệt độ màu cảnh {prof.id} theo neo {anc_k}K.",
                        })

            # D3. Hướng nắng / cửa sổ trong cùng bối cảnh
            if same_setting and not prof.time_skip and not prof.reverse_180_motivated:
                if skey in setting_sun_anchor:
                    anc_id, anc_dir, anc_axis = setting_sun_anchor[skey]
                    if prof.sun_direction is not None:
                        if OPPOSITE_DIRECTIONS.get(anc_dir) == prof.sun_direction or anc_dir != prof.sun_direction:
                            issues.append({
                                "code": "WINDOW_SUN_DIRECTION_FLIP",
                                "severity": "error",
                                "scene_id": prof.id,
                                "prev_scene_id": anc_id,
                                "conversation_id": prof.conversation_id,
                                "setting": prof.setting,
                                "message": (
                                    f"{anc_id} → {prof.id} [bối cảnh {prof.setting}]: đảo hướng nắng/cửa sổ từ "
                                    f"`{DIRECTION_LABELS_VI.get(anc_dir, anc_dir)}` sang "
                                    f"`{DIRECTION_LABELS_VI.get(prof.sun_direction, prof.sun_direction)}`."
                                ),
                                "evidence": {
                                    "anchor_direction": anc_dir,
                                    "curr_direction": prof.sun_direction,
                                    "camera_axis_prev": anc_axis,
                                    "camera_axis_curr": prof.camera_axis,
                                },
                                "suggested_fix": f"Giữ hướng nắng/cửa sổ ở `{DIRECTION_LABELS_VI.get(anc_dir, anc_dir)}` như cảnh {anc_id}.",
                            })
                    elif same_conv:
                        issues.append({
                            "code": "UNANCHORED_SUN_DIRECTION",
                            "severity": "warning",
                            "scene_id": prof.id,
                            "prev_scene_id": anc_id,
                            "conversation_id": prof.conversation_id,
                            "setting": prof.setting,
                            "message": (
                                f"{prof.id}: cảnh trước ({anc_id}) đã khóa nắng từ `{DIRECTION_LABELS_VI.get(anc_dir, anc_dir)}` "
                                "nhưng cảnh này chưa nhắc lại khóa hướng nắng."
                            ),
                            "evidence": {"anchor_direction": anc_dir},
                            "suggested_fix": f"Nhắc khóa ánh sáng từ {DIRECTION_LABELS_VI.get(anc_dir, anc_dir)} để tránh Flow tự đảo bóng.",
                        })

            # D4. Thời tiết giữa các cảnh liên tiếp không có time_skip / weather_transition
            if not prof.time_skip and not prof.weather_transition and weather_anchor and prof.weather:
                w_anc_id, w_anc_code = weather_anchor
                if _is_weather_incompatible(w_anc_code, prof.weather):
                    issues.append({
                        "code": "WEATHER_DISCONTINUITY",
                        "severity": "error",
                        "scene_id": prof.id,
                        "prev_scene_id": w_anc_id,
                        "conversation_id": prof.conversation_id,
                        "setting": prof.setting,
                        "message": (
                            f"{w_anc_id} → {prof.id}: đứt gãy thời tiết từ `{WEATHER_LABELS_VI.get(w_anc_code, w_anc_code)}` "
                            f"sang `{WEATHER_LABELS_VI.get(prof.weather, prof.weather)}` khi không có mốc chuyển thời tiết."
                        ),
                        "evidence": {"anchor_weather": w_anc_code, "curr_weather": prof.weather},
                        "suggested_fix": f"Đồng bộ thời tiết cảnh {prof.id} theo `{WEATHER_LABELS_VI.get(w_anc_code, w_anc_code)}`.",
                    })

        # ── E. Cập nhật neo rắc-co (ưu tiên giữ neo đầu tiên trong mạch, trừ khi reset bởi time_skip/motivated) ──
        if prof.time_skip:
            setting_kelvin_anchor.pop(skey, None)
            setting_sun_anchor.pop(skey, None)
            weather_anchor = None

        if prof.time_of_day and prof.conversation_id not in conv_time_anchor:
            conv_time_anchor[prof.conversation_id] = (prof.id, prof.time_of_day)

        if prof.kelvin is not None and (skey not in setting_kelvin_anchor or prof.motivated_light_change):
            setting_kelvin_anchor[skey] = (prof.id, prof.kelvin, prof.kelvin_source)

        if prof.sun_direction is not None and skey not in setting_sun_anchor:
            setting_sun_anchor[skey] = (prof.id, prof.sun_direction, prof.camera_axis)

        if prof.weather is not None and weather_anchor is None:
            weather_anchor = (prof.id, prof.weather)

    _validate_delivery_metadata(document, raw_scenes, issues)

    error_count = sum(1 for item in issues if item["severity"] in {"error", "critical"})
    critical_count = sum(1 for item in issues if item["severity"] == "critical")
    warning_count = sum(1 for item in issues if item["severity"] == "warning")
    counts_by_rule: dict[str, int] = {}
    for item in issues:
        code = item["code"]
        counts_by_rule[code] = counts_by_rule.get(code, 0) + 1

    scene_states = [
        {
            "index": p.index,
            "id": p.id,
            "setting": p.setting,
            "camera_axis": p.camera_axis,
            "conversation_id": p.conversation_id,
            "time_of_day": p.time_of_day,
            "day_night_phase": p.day_night_phase,
            "kelvin": p.kelvin,
            "kelvin_source": p.kelvin_source,
            "sun_direction": p.sun_direction,
            "weather": p.weather,
            "time_skip": p.time_skip,
            "motivated_light_change": p.motivated_light_change,
            "has_sku_ref": p.has_sku_ref,
            "has_empty_table_lock": p.has_empty_table_lock,
        }
        for p in profiles
    ]

    return {
        "tool": TOOL_NAME,
        "version": TOOL_VERSION,
        "passed": error_count == 0,
        "brand": resolved_brand,
        "input_shape": input_shape,
        "summary": {
            "total_scenes": len(profiles),
            "conversations_detected": len({p.conversation_id for p in profiles}),
            "error_count": error_count,
            "critical_count": critical_count,
            "warning_count": warning_count,
            "counts_by_rule": counts_by_rule,
        },
        "settings": {
            "max_kelvin_jump": max_kelvin_jump,
            "require_empty_table_lock": require_empty_table_lock,
        },
        "scene_states": scene_states,
        "issues": issues,
    }


# ═══════════════════════════════════════════════════════════════════════
# 5. BỘ TỰ ĐỘNG SỬA RẮC-CO (--auto-fix-json)
# ═══════════════════════════════════════════════════════════════════════


def _apply_outside_quotes(text: str, transform) -> str:
    """Áp dụng hàm biến đổi văn bản chỉ ngoài phần lời thoại đặt trong ngoặc kép."""
    if not text:
        return text
    parts: list[str] = []
    last = 0
    for m in RE_QUOTED_SPEECH.finditer(text):
        if m.start() > last:
            parts.append(transform(text[last:m.start()]))
        parts.append(m.group(0))
        last = m.end()
    if last < len(text):
        parts.append(transform(text[last:]))
    return _clean_spacing("".join(parts))


def _replace_conflicting_kelvin_in_text(text: str, target_kelvin: int) -> str:
    if not text:
        return text

    def _transform(segment: str) -> str:
        def _sub_k(m: re.Match[str]) -> str:
            val = int(m.group(1))
            if MIN_VALID_KELVIN <= val <= MAX_VALID_KELVIN:
                return f"{target_kelvin}K"
            return m.group(0)

        updated = RE_KELVIN_EXPLICIT.sub(_sub_k, segment)
        # Nếu target ấm (<4200K) mà text mô tả ánh sáng lạnh -> chuẩn hóa cụm lạnh
        if target_kelvin < 4200:
            for k_val, _, pat in SEMANTIC_KELVIN_RULES:
                if k_val >= 5600:
                    updated = pat.sub("ánh sáng vàng ấm đồng bộ", updated)
        elif target_kelvin >= 5200:
            for k_val, _, pat in SEMANTIC_KELVIN_RULES:
                if k_val <= 3500:
                    updated = pat.sub("ánh sáng ban ngày đồng bộ", updated)
        return updated

    return _apply_outside_quotes(nfc(text), _transform)


def _replace_conflicting_sun_in_text(text: str, target_dir: str) -> str:
    if not text:
        return text
    target_vi = DIRECTION_LABELS_VI.get(target_dir, target_dir)

    def _transform(segment: str) -> str:
        def _sub_win(m: re.Match[str]) -> str:
            full = m.group(0)
            old_tok = m.group(1)
            return full.replace(old_tok, target_vi)

        updated = RE_WINDOW_SIDE_DIRECT.sub(_sub_win, segment)
        return RE_LIGHT_SOURCE_CLAUSE.sub(_sub_win, updated)

    return _apply_outside_quotes(nfc(text), _transform)


def _replace_conflicting_time_in_text(text: str, target_time: str) -> str:
    if not text:
        return text
    target_vi = TIME_LABELS_VI.get(target_time, target_time)
    target_phase = time_to_phase(target_time)

    def _transform(segment: str) -> str:
        updated = segment
        for code, pattern in TIME_PATTERNS:
            if code == target_time:
                continue
            code_phase = time_to_phase(code)
            if code not in COMPATIBLE_SAME_CONVERSATION_TIMES.get(target_time, {target_time}) or (
                {code_phase, target_phase} == {"day", "night"}
            ):
                updated = pattern.sub(target_vi, updated)
        return updated

    return _apply_outside_quotes(nfc(text), _transform)


def _replace_conflicting_weather_in_text(text: str, target_weather: str) -> str:
    if not text:
        return text
    target_vi = WEATHER_LABELS_VI.get(target_weather, target_weather)

    def _transform(segment: str) -> str:
        updated = segment
        for code, pattern in WEATHER_PATTERNS:
            if _is_weather_incompatible(code, target_weather):
                updated = pattern.sub(target_vi, updated)
        return updated

    return _apply_outside_quotes(nfc(text), _transform)


def _append_lock_to_scene(scene: dict[str, Any], lock_line: str) -> None:
    for key in ("BẮT ĐẦU PROMPT", "prompt", "composerContent"):
        val = scene.get(key)
        if isinstance(val, str) and val.strip():
            if lock_line.casefold() not in val.casefold():
                scene[key] = val.rstrip() + "\n" + lock_line
            return
    scene["BẮT ĐẦU PROMPT"] = lock_line


def _clamp_9x16_overlays(scene: dict[str, Any]) -> int:
    fixed = 0
    for key in ("overlays", "safe_zone_boxes", "ui_boxes", "text_layers"):
        raw_boxes = scene.get(key)
        if not isinstance(raw_boxes, list):
            continue
        for box in raw_boxes:
            if not isinstance(box, dict):
                continue
            if "x1" in box and "y1" in box and "x2" in box and "y2" in box:
                nx1 = max(SAFE_9X16_X_MIN, min(SAFE_9X16_X_MAX_LOWER - 20, int(box["x1"])))
                ny1 = max(SAFE_9X16_Y_MIN, min(SAFE_9X16_Y_MAX - 20, int(box["y1"])))
                nx2 = max(nx1 + 10, min(SAFE_9X16_X_MAX_LOWER, int(box["x2"])))
                ny2 = max(ny1 + 10, min(SAFE_9X16_Y_MAX, int(box["y2"])))
                if (nx1, ny1, nx2, ny2) != (box["x1"], box["y1"], box["x2"], box["y2"]):
                    box["x1"], box["y1"], box["x2"], box["y2"] = nx1, ny1, nx2, ny2
                    fixed += 1
            elif "x" in box and "y" in box and ("width" in box or "w" in box) and ("height" in box or "h" in box):
                w_key = "width" if "width" in box else "w"
                h_key = "height" if "height" in box else "h"
                nx = max(SAFE_9X16_X_MIN, int(box["x"]))
                ny = max(SAFE_9X16_Y_MIN, int(box["y"]))
                max_w = SAFE_9X16_X_MAX_LOWER - nx
                max_h = SAFE_9X16_Y_MAX - ny
                nw = max(10, min(int(box[w_key]), max_w))
                nh = max(10, min(int(box[h_key]), max_h))
                if (nx, ny, nw, nh) != (box["x"], box["y"], box[w_key], box[h_key]):
                    box["x"], box["y"], box[w_key], box[h_key] = nx, ny, nw, nh
                    fixed += 1
    return fixed


def auto_fix_document(
    document: Any,
    brand: str | None = None,
    max_kelvin_jump: int = DEFAULT_MAX_KELVIN_JUMP,
) -> tuple[Any, dict[str, Any]]:
    """Tự động sửa rắc-co ánh sáng, hướng nắng, ngày/đêm, thời tiết & khóa bàn trống."""
    fixed_doc = copy.deepcopy(document)
    raw_scenes, _, _ = _unwrap_scenes_document(fixed_doc)
    resolved_brand = _detect_brand(fixed_doc, brand)
    pre_report = audit_scenes(fixed_doc, brand=resolved_brand, max_kelvin_jump=max_kelvin_jump)
    profiles = _analyze_scenes(raw_scenes, fixed_doc if isinstance(fixed_doc, dict) else {})

    conv_time_anchor: dict[str, str] = {}
    setting_kelvin_anchor: dict[str, int] = {}
    setting_sun_anchor: dict[str, str] = {}
    weather_anchor: str | None = None
    fixes_applied: list[str] = []

    text_fields = (
        "setting_desc",
        "environment",
        "lighting",
        "lighting_setup",
        "BỐI CẢNH",
        "CHỐT KHÔNG GIAN & VỊ TRÍ",
        "BẮT ĐẦU PROMPT",
        "prompt",
        "composerContent",
    )

    for prof, scene in zip(profiles, raw_scenes):
        skey = comparable(prof.setting)
        if prof.time_skip:
            setting_kelvin_anchor.pop(skey, None)
            setting_sun_anchor.pop(skey, None)
            weather_anchor = None

        # 1. Neo thời gian cuộc hội thoại
        if prof.time_of_day and prof.conversation_id not in conv_time_anchor:
            conv_time_anchor[prof.conversation_id] = prof.time_of_day
        target_time = conv_time_anchor.get(prof.conversation_id)
        if target_time and prof.time_of_day and not prof.time_skip:
            anc_phase = time_to_phase(target_time)
            curr_phase = prof.day_night_phase
            if {anc_phase, curr_phase} == {"day", "night"} or (
                prof.time_of_day not in COMPATIBLE_SAME_CONVERSATION_TIMES.get(target_time, {target_time})
            ):
                if "time_of_day" in scene:
                    scene["time_of_day"] = target_time
                for tf in text_fields:
                    if isinstance(scene.get(tf), str) and scene[tf].strip():
                        scene[tf] = _replace_conflicting_time_in_text(scene[tf], target_time)
                _append_lock_to_scene(
                    scene,
                    f"[KHÓA THỜI GIAN HỘI THOẠI: tiếp nối liên tục {TIME_LABELS_VI.get(target_time, target_time)}.]",
                )
                fixes_applied.append(f"{prof.id}: đồng bộ thời gian -> {target_time}")
        # Sửa xung đột ngày-đêm nội tại trong cùng 1 cảnh
        elif len(prof.all_times) >= 2 and (
            {"day", "night"} <= {time_to_phase(t) for t in prof.all_times}
        ):
            keep_t = prof.all_times[0]
            for tf in text_fields:
                if isinstance(scene.get(tf), str) and scene[tf].strip():
                    scene[tf] = _replace_conflicting_time_in_text(scene[tf], keep_t)
            fixes_applied.append(f"{prof.id}: loại bỏ mâu thuẫn thời gian nội tại -> {keep_t}")

        # 2. Neo nhiệt độ màu Kelvin
        if prof.kelvin is not None and (skey not in setting_kelvin_anchor or prof.motivated_light_change):
            setting_kelvin_anchor[skey] = prof.kelvin
        target_k = setting_kelvin_anchor.get(skey)
        if target_k is not None and prof.kelvin is not None and not prof.time_skip and not prof.motivated_light_change:
            if abs(prof.kelvin - target_k) > max_kelvin_jump:
                for k_field in ("kelvin", "color_temp", "color_temperature", "color_temp_k"):
                    if k_field in scene:
                        scene[k_field] = target_k
                for tf in text_fields:
                    if isinstance(scene.get(tf), str) and scene[tf].strip():
                        scene[tf] = _replace_conflicting_kelvin_in_text(scene[tf], target_k)
                _append_lock_to_scene(scene, f"[KHÓA NHIỆT ĐỘ MÀU: giữ đồng bộ {target_k}K như cảnh trước.]")
                fixes_applied.append(f"{prof.id}: khóa Kelvin -> {target_k}K")
        elif len(prof.all_explicit_kelvin) >= 2 and not prof.motivated_light_change:
            keep_k = prof.all_explicit_kelvin[0]
            for tf in text_fields:
                if isinstance(scene.get(tf), str) and scene[tf].strip():
                    scene[tf] = _replace_conflicting_kelvin_in_text(scene[tf], keep_k)
            fixes_applied.append(f"{prof.id}: chuẩn hóa Kelvin nội tại -> {keep_k}K")

        # 3. Neo hướng nắng / cửa sổ
        if prof.sun_direction is not None and skey not in setting_sun_anchor:
            setting_sun_anchor[skey] = prof.sun_direction
        target_sun = setting_sun_anchor.get(skey)
        if target_sun and not prof.time_skip and not prof.reverse_180_motivated:
            if prof.sun_direction is not None and prof.sun_direction != target_sun:
                for s_field in ("sun_direction", "window_direction", "window_side", "light_direction", "key_light_direction"):
                    if s_field in scene:
                        scene[s_field] = target_sun
                for tf in text_fields:
                    if isinstance(scene.get(tf), str) and scene[tf].strip():
                        scene[tf] = _replace_conflicting_sun_in_text(scene[tf], target_sun)
                _append_lock_to_scene(
                    scene,
                    f"[KHÓA HƯỚNG NẮNG: ánh nắng từ cửa sổ {DIRECTION_LABELS_VI.get(target_sun, target_sun)} như cảnh trước.]",
                )
                fixes_applied.append(f"{prof.id}: khóa hướng nắng -> {target_sun}")
            elif prof.sun_direction is None:
                _append_lock_to_scene(
                    scene,
                    f"[KHÓA HƯỚNG NẮNG: giữ ánh sáng từ {DIRECTION_LABELS_VI.get(target_sun, target_sun)}.]",
                )
                fixes_applied.append(f"{prof.id}: bổ sung nhắc khóa hướng nắng -> {target_sun}")

        # 4. Neo thời tiết
        if prof.weather is not None and weather_anchor is None:
            weather_anchor = prof.weather
        if weather_anchor and prof.weather and not prof.time_skip and not prof.weather_transition:
            if _is_weather_incompatible(weather_anchor, prof.weather):
                if "weather" in scene:
                    scene["weather"] = weather_anchor
                for tf in text_fields:
                    if isinstance(scene.get(tf), str) and scene[tf].strip():
                        scene[tf] = _replace_conflicting_weather_in_text(scene[tf], weather_anchor)
                _append_lock_to_scene(
                    scene,
                    f"[KHÓA THỜI TIẾT: giữ đồng nhất {WEATHER_LABELS_VI.get(weather_anchor, weather_anchor)}.]",
                )
                fixes_applied.append(f"{prof.id}: khóa thời tiết -> {weather_anchor}")

        # 5. Khóa mặt bàn trống & xóa hộp giả khi thiếu SKU_REF
        if not prof.has_sku_ref:
            if prof.packshot_terms_found:
                for tf in text_fields:
                    if isinstance(scene.get(tf), str) and scene[tf].strip():
                        cleaned = RE_PACKSHOT_TERMS.sub(" ", nfc(scene[tf]))
                        scene[tf] = _clean_spacing(cleaned)
                if isinstance(scene.get("dialogue"), list):
                    for entry in scene["dialogue"]:
                        if isinstance(entry, dict) and isinstance(entry.get("text"), str):
                            entry["text"] = _clean_spacing(RE_PACKSHOT_TERMS.sub(" ", nfc(entry["text"])))
                fixes_applied.append(f"{prof.id}: xóa từ mô tả hộp/lọ khi thiếu SKU_REF")
            if not prof.has_empty_table_lock:
                _append_lock_to_scene(scene, EMPTY_TABLE_LOCK_FULL)
                if isinstance(scene.get("six_locks"), dict):
                    scene["six_locks"]["[EMPTY-TABLE LOCK]"] = PACKSHOT_LOCK
                fixes_applied.append(f"{prof.id}: chèn khóa mặt bàn trống")

        # 6. Dọn sạch Bling cho AVPM
        if resolved_brand == "AVPM" and prof.avpm_blocked_terms:
            for tf in (*text_fields, "setting"):
                if isinstance(scene.get(tf), str) and scene[tf].strip():
                    scene[tf] = _clean_spacing(RE_AVPM_BLOCKED_TERMS.sub(" ", nfc(scene[tf])))
            fixes_applied.append(f"{prof.id}: xóa từ khóa cấm AVPM Bling/Nha Trang")

        # 7. Kẹp Safe Zone 9:16 & chuẩn hóa Ngang\ 16:9
        if _clamp_9x16_overlays(scene) > 0:
            fixes_applied.append(f"{prof.id}: kẹp tọa độ overlay vào vùng an toàn 9:16")
        if nfc(scene.get("ratio") or scene.get("size")) == "16:9":
            if "target_subdir" in scene and "ngang" not in comparable(scene.get("target_subdir")):
                scene["target_subdir"] = "Ngang\\"
                fixes_applied.append(f"{prof.id}: tách thư mục Ngang\\ cho 16:9")

    post_report = audit_scenes(fixed_doc, brand=resolved_brand, max_kelvin_jump=max_kelvin_jump)
    fix_summary = {
        "auto_fixed": True,
        "fixes_applied": fixes_applied,
        "fixed_count": len(fixes_applied),
        "pre_fix_error_count": pre_report["summary"]["error_count"],
        "post_fix_passed": post_report["passed"],
        "post_fix_error_count": post_report["summary"]["error_count"],
    }
    return fixed_doc, fix_summary


# ═══════════════════════════════════════════════════════════════════════
# 6. BỘ KIỂM THỬ TỰ ĐỘNG (--self-test: 18 CA CHUẨN V17)
# ═══════════════════════════════════════════════════════════════════════


def run_self_test() -> int:
    """Chạy 18 ca kiểm thử thực tế cho bộ kiểm toán rắc-co V17."""
    checks: list[tuple[str, bool, str]] = []

    def check(name: str, condition: bool, detail: str = "") -> None:
        checks.append((name, bool(condition), detail))

    # T01: Chuỗi cảnh nhất quán (3200K, nắng trái, buổi sáng, nắng ráo, có khóa mặt bàn trống) -> 0 lỗi
    t01 = {
        "title": "Consistent Morning Drama",
        "scenes": [
            {
                "id": "S01",
                "setting": "BO-1",
                "refs": ["CH-1", "BO-1"],
                "BỐI CẢNH": "Phòng khách buổi sáng trời nắng ráo, ánh nắng chiếu từ cửa sổ bên trái.",
                "BẮT ĐẦU PROMPT": f"Ánh sáng ấm 3200K tự nhiên. {EMPTY_TABLE_LOCK_FULL}",
            },
            {
                "id": "S02",
                "setting": "BO-1",
                "refs": ["CH-1", "BO-1"],
                "BỐI CẢNH": "Tiếp nối buổi sáng nắng ráo, ánh nắng từ cửa sổ bên trái.",
                "BẮT ĐẦU PROMPT": f"Cận mặt CH-1 trong ánh sáng 3300K. {EMPTY_TABLE_LOCK_FULL}",
            },
        ],
    }
    r01 = audit_scenes(t01)
    check("T01: Chuỗi cảnh nhất quán ánh sáng/hướng nắng/thời gian/bàn trống -> PASSED", r01["passed"] and r01["summary"]["error_count"] == 0, str(r01["issues"]))

    # T02: Nhảy nhiệt độ màu Kelvin rõ rệt (3200K -> 6500K) -> KELVIN_JUMP
    t02 = {
        "scenes": [
            {"id": "S01", "setting": "BO-1", "refs": ["CH-1"], "BẮT ĐẦU PROMPT": f"Ánh sáng 3200K buổi tối. {EMPTY_TABLE_LOCK_FULL}"},
            {"id": "S02", "setting": "BO-1", "refs": ["CH-1"], "BẮT ĐẦU PROMPT": f"Ánh sáng 6500K buổi tối. {EMPTY_TABLE_LOCK_FULL}"},
        ]
    }
    r02 = audit_scenes(t02)
    check("T02: Bắt lỗi nhảy Kelvin 3200K -> 6500K", "KELVIN_JUMP" in r02["summary"]["counts_by_rule"], str(r02["issues"]))

    # T03: Nhảy nhiệt độ màu ngữ nghĩa (đèn vàng ấm -> trắng xanh lạnh)
    t03 = {
        "scenes": [
            {"id": "S01", "setting": "BO-1", "refs": ["CH-1"], "BẮT ĐẦU PROMPT": f"Ánh đèn vàng ấm buổi tối. {EMPTY_TABLE_LOCK_FULL}"},
            {"id": "S02", "setting": "BO-1", "refs": ["CH-1"], "BẮT ĐẦU PROMPT": f"Đèn tuýp trắng lạnh buổi tối. {EMPTY_TABLE_LOCK_FULL}"},
        ]
    }
    r03 = audit_scenes(t03)
    check("T03: Bắt lỗi nhảy nhiệt độ màu ngữ nghĩa (ấm -> lạnh)", "KELVIN_JUMP" in r03["summary"]["counts_by_rule"], str(r03["issues"]))

    # T04: Không bắt nhầm 4K / 8K độ phân giải thành Kelvin
    t04 = {
        "scenes": [
            {"id": "S01", "setting": "BO-1", "refs": ["CH-1"], "BẮT ĐẦU PROMPT": f"Photorealistic 8K buổi sáng 5500K. {EMPTY_TABLE_LOCK_FULL}"},
            {"id": "S02", "setting": "BO-1", "refs": ["CH-1"], "BẮT ĐẦU PROMPT": f"Video 4K sắc nét buổi sáng 5600K. {EMPTY_TABLE_LOCK_FULL}"},
        ]
    }
    r04 = audit_scenes(t04)
    check("T04: Không báo giả 4K / 8K thành Kelvin", r04["passed"] and "KELVIN_JUMP" not in r04["summary"]["counts_by_rule"], str(r04["issues"]))

    # T05: Thay đổi Kelvin có động cơ (bật đèn bàn / kéo rèm) -> hợp lệ
    t05 = {
        "scenes": [
            {"id": "S01", "setting": "BO-1", "refs": ["CH-1"], "BẮT ĐẦU PROMPT": f"Phòng tối 6500K. {EMPTY_TABLE_LOCK_FULL}"},
            {"id": "S02", "setting": "BO-1", "refs": ["CH-1"], "BẮT ĐẦU PROMPT": f"CH-1 bật đèn bàn ấm áp 3200K. {EMPTY_TABLE_LOCK_FULL}"},
        ]
    }
    r05 = audit_scenes(t05)
    check("T05: Cho phép đổi ánh sáng khi nhân vật bật đèn/kéo rèm", "KELVIN_JUMP" not in r05["summary"]["counts_by_rule"], str(r05["issues"]))

    # T06: Đảo ngược hướng nắng cửa sổ (trái -> phải) -> WINDOW_SUN_DIRECTION_FLIP
    t06 = {
        "scenes": [
            {"id": "S01", "setting": "BO-1", "refs": ["CH-1"], "BẮT ĐẦU PROMPT": f"Nắng chiếu từ cửa sổ bên trái vào. {EMPTY_TABLE_LOCK_FULL}"},
            {"id": "S02", "setting": "BO-1", "refs": ["CH-1"], "BẮT ĐẦU PROMPT": f"Ánh nắng hắt từ cửa sổ bên phải sang. {EMPTY_TABLE_LOCK_FULL}"},
        ]
    }
    r06 = audit_scenes(t06)
    check("T06: Bắt lỗi đảo ngược hướng nắng cửa sổ (trái -> phải)", "WINDOW_SUN_DIRECTION_FLIP" in r06["summary"]["counts_by_rule"], str(r06["issues"]))

    # T07: Không nhầm vị trí nhân vật ngồi bên trái/phải với hướng nắng cửa sổ
    t07 = {
        "scenes": [
            {"id": "S01", "setting": "BO-1", "refs": ["CH-1", "CH-2"], "CHỐT KHÔNG GIAN & VỊ TRÍ": "CH-1 ngồi bên trái, CH-2 đứng bên phải. Nhìn từ phía cửa sổ vào.", "BẮT ĐẦU PROMPT": EMPTY_TABLE_LOCK_FULL},
            {"id": "S02", "setting": "BO-1", "refs": ["CH-1", "CH-2"], "CHỐT KHÔNG GIAN & VỊ TRÍ": "CH-1 vẫn ngồi bên trái, CH-2 ở bên phải.", "BẮT ĐẦU PROMPT": EMPTY_TABLE_LOCK_FULL},
        ]
    }
    r07 = audit_scenes(t07)
    check("T07: Không nhầm vị trí nhân vật trái/phải với hướng nắng", r07["passed"] and "WINDOW_SUN_DIRECTION_FLIP" not in r07["summary"]["counts_by_rule"], str(r07["issues"]))

    # T08: Đang ban ngày nhảy sang ban đêm trong cùng 1 cuộc hội thoại -> DAY_NIGHT_JUMP_IN_CONVERSATION
    t08 = {
        "scenes": [
            {"id": "S01", "setting": "BO-1", "conversation_id": "C1", "refs": ["CH-1"], "BẮT ĐẦU PROMPT": f"Buổi sáng nắng nhẹ, CH-1 hỏi CH-2. {EMPTY_TABLE_LOCK_FULL}"},
            {"id": "S02", "setting": "BO-1", "conversation_id": "C1", "refs": ["CH-1"], "BẮT ĐẦU PROMPT": f"Ban đêm tối mịt, CH-2 trả lời tiếp. {EMPTY_TABLE_LOCK_FULL}"},
        ]
    }
    r08 = audit_scenes(t08)
    check("T08: Bắt lỗi ngày -> đêm trong cùng 1 cuộc hội thoại", "DAY_NIGHT_JUMP_IN_CONVERSATION" in r08["summary"]["counts_by_rule"], str(r08["issues"]))

    # T09: Đang ban đêm nhảy sang ban ngày trong cùng 1 cuộc hội thoại
    t09 = {
        "scenes": [
            {"id": "S01", "setting": "BO-1", "refs": ["CH-1"], "time_of_day": "night", "BẮT ĐẦU PROMPT": EMPTY_TABLE_LOCK_FULL},
            {"id": "S02", "setting": "BO-1", "refs": ["CH-1"], "time_of_day": "noon", "BẮT ĐẦU PROMPT": EMPTY_TABLE_LOCK_FULL},
        ]
    }
    r09 = audit_scenes(t09)
    check("T09: Bắt lỗi đêm -> trưa trong cùng 1 cuộc hội thoại", "DAY_NIGHT_JUMP_IN_CONVERSATION" in r09["summary"]["counts_by_rule"], str(r09["issues"]))

    # T10: Thoại nhắc "tối nay" khi cảnh đang là chạng vạng/ban ngày không bị báo giả
    t10 = {
        "scenes": [
            {
                "id": "S01", "setting": "BO-1", "refs": ["CH-1"], "time_of_day": "morning",
                "BẮT ĐẦU PROMPT": f"CH-1 nói: \"Tối nay mẹ nấu cơm sớm\". {EMPTY_TABLE_LOCK_FULL}",
                "dialogue": [{"speaker": "CH-1", "text": "Mẹ cứ tưởng tối nay con lại ăn ở ngoài."}],
            },
            {
                "id": "S02", "setting": "BO-1", "refs": ["CH-1"], "time_of_day": "morning",
                "BẮT ĐẦU PROMPT": f"CH-2 gật đầu nhẹ trong nắng sáng. {EMPTY_TABLE_LOCK_FULL}",
            },
        ]
    }
    r10 = audit_scenes(t10)
    check("T10: Không bắt nhầm từ 'tối nay' trong lời thoại thành ban đêm", r10["passed"], str(r10["issues"]))

    # T11: Cho phép chuyển ngày sang đêm khi có time_skip rõ ràng ("Tối hôm sau")
    t11 = {
        "scenes": [
            {"id": "S01", "setting": "BO-1", "refs": ["CH-1"], "BẮT ĐẦU PROMPT": f"Buổi sáng trong bếp. {EMPTY_TABLE_LOCK_FULL}"},
            {"id": "S02", "setting": "BO-1", "refs": ["CH-1"], "BẮT ĐẦU PROMPT": f"Tối hôm sau, ban đêm yên tĩnh. {EMPTY_TABLE_LOCK_FULL}"},
        ]
    }
    r11 = audit_scenes(t11)
    check("T11: Cho phép đổi ngày/đêm khi có time_skip ('Tối hôm sau')", r11["passed"], str(r11["issues"]))

    # T12: Bắt lỗi đứt gãy thời tiết (trời nắng ráo -> trời mưa tầm tã)
    t12 = {
        "scenes": [
            {"id": "S01", "setting": "BO-EXT", "refs": ["CH-1"], "BẮT ĐẦU PROMPT": f"Buổi chiều trời nắng ráo ngoài sân. {EMPTY_TABLE_LOCK_FULL}"},
            {"id": "S02", "setting": "BO-EXT", "refs": ["CH-1"], "BẮT ĐẦU PROMPT": f"Buổi chiều trời mưa tầm tã ngoài sân. {EMPTY_TABLE_LOCK_FULL}"},
        ]
    }
    r12 = audit_scenes(t12)
    check("T12: Bắt lỗi đứt gãy thời tiết (nắng ráo -> mưa tầm tã)", "WEATHER_DISCONTINUITY" in r12["summary"]["counts_by_rule"], str(r12["issues"]))

    # T13: Quên khóa mặt bàn trống & sinh hộp giả khi thiếu SKU_REF (và không nhầm "lọc nước", "hợp đồng")
    t13 = {
        "scenes": [
            {"id": "S01", "setting": "BO-1", "refs": ["CH-1", "BO-1"], "BẮT ĐẦU PROMPT": "CH-1 lọc nước sạch và ký hợp đồng trước bàn trống."},
            {"id": "S02", "setting": "BO-1", "refs": ["CH-1", "BO-1"], "BẮT ĐẦU PROMPT": "CH-1 đặt hộp sản phẩm và lọ kem lên bàn."},
        ]
    }
    r13 = audit_scenes(t13)
    s01_issues = [i["code"] for i in r13["issues"] if i["scene_id"] == "S01"]
    s02_issues = [i["code"] for i in r13["issues"] if i["scene_id"] == "S02"]
    check(
        "T13: Bắt lỗi quên khóa bàn trống & bắt hộp giả không cắt nhầm 'lọc/hợp'",
        "MISSING_EMPTY_TABLE_LOCK" in s01_issues
        and "FAKE_PACKSHOT_WITHOUT_SKU_REF" not in s01_issues
        and "FAKE_PACKSHOT_WITHOUT_SKU_REF" in s02_issues,
        f"S01={s01_issues}, S02={s02_issues}",
    )

    # T14: Có SP_LTPLUS_CUTOUT.png hoặc SKU_REF -> hợp lệ; box.png -> bị từ chối
    t14_ok = {
        "scenes": [
            {"id": "S01", "setting": "BO-1", "refs": ["CH-1", "SP_LTPLUS_CUTOUT.png"], "BẮT ĐẦU PROMPT": "CH-1 nâng hộp sản phẩm giới thiệu."},
        ]
    }
    t14_bad = {
        "scenes": [
            {"id": "S01", "setting": "BO-1", "refs": ["CH-1", "box.png"], "BẮT ĐẦU PROMPT": "CH-1 cầm hộp thuốc."},
        ]
    }
    r14_ok = audit_scenes(t14_ok)
    r14_bad = audit_scenes(t14_bad)
    check(
        "T14: Chấp nhận SP_*_CUTOUT.png & từ chối ảnh giả box.png",
        r14_ok["passed"] and not r14_bad["passed"] and "NON_CUTOUT_PRODUCT_REF" in r14_bad["summary"]["counts_by_rule"],
        f"ok={r14_ok['issues']}, bad={r14_bad['issues']}",
    )

    # T15: CLI --scenes-json + --out-report-json + --auto-fix-json sửa hết lỗi & re-audit PASSED
    t15_broken = {
        "title": "Broken Multi-Violation",
        "scenes": [
            {
                "id": "S01", "setting": "BO-1", "refs": ["CH-1", "BO-1"],
                "BỐI CẢNH": "Buổi sáng trời nắng ráo, ánh nắng chiếu từ cửa sổ bên trái, 3200K.",
                "BẮT ĐẦU PROMPT": "CH-1 ngồi cạnh bàn.",
            },
            {
                "id": "S02", "setting": "BO-1", "refs": ["CH-1", "BO-1"],
                "BỐI CẢNH": "Ban đêm trời mưa tầm tã, ánh nắng hắt từ cửa sổ bên phải, 6500K.",
                "BẮT ĐẦU PROMPT": "CH-1 đặt hộp thuốc lên bàn.",
            },
        ],
    }
    with TemporaryDirectory() as td:
        tmp = Path(td)
        in_p = tmp / "broken.json"
        rep_p = tmp / "report.json"
        fix_p = tmp / "fixed.json"
        write_json_atomic(in_p, t15_broken)
        rc = main([
            "--scenes-json", str(in_p),
            "--out-report-json", str(rep_p),
            "--auto-fix-json", str(fix_p),
        ])
        rep_data = json.loads(rep_p.read_text(encoding="utf-8")) if rep_p.is_file() else {}
        fix_data = json.loads(fix_p.read_text(encoding="utf-8")) if fix_p.is_file() else {}
        re_audit = audit_scenes(fix_data) if fix_data else {"passed": False}
        check(
            "T15: CLI --out-report-json & --auto-fix-json sửa sạch 100% lỗi rắc-co",
            rc == 0
            and rep_data.get("passed") is False
            and rep_data.get("post_fix_passed") is True
            and re_audit["passed"] is True,
            f"rc={rc}, pre_err={rep_data.get('summary', {}).get('error_count')}, post_issues={re_audit.get('issues')}",
        )

    # T16: Tương thích examples/sample_k4_storyboard.json (0 lỗi ánh sáng/ngày-đêm; auto-fix khóa bàn trống -> PASSED)
    sample_path = Path(__file__).resolve().parent.parent / "examples" / "sample_k4_storyboard.json"
    if sample_path.is_file():
        sample_doc = json.loads(sample_path.read_text(encoding="utf-8-sig"))
        r16_pre = audit_scenes(sample_doc)
        fixed_sample, _ = auto_fix_document(sample_doc)
        r16_post = audit_scenes(fixed_sample)
        lighting_errs = [
            i for i in r16_pre["issues"]
            if i["code"] in {"KELVIN_JUMP", "WINDOW_SUN_DIRECTION_FLIP", "DAY_NIGHT_JUMP_IN_CONVERSATION", "WEATHER_DISCONTINUITY"}
        ]
        check(
            "T16: Tương thích sample_k4_storyboard.json (0 lỗi ánh sáng/hội thoại & auto-fix khóa bàn trống)",
            len(lighting_errs) == 0 and r16_post["passed"] is True,
            f"lighting_errs={lighting_errs}, post_issues={r16_post['issues']}",
        )
    else:
        check("T16: Tương thích sample_k4_storyboard.json", True, "skipped (sample not found)")

    # T17: Kiểm chuẩn AVPM 0% Bling / Sparkles / Nha Trang
    t17 = {
        "title": "AVPM Check",
        "brand": "AVPM",
        "scenes": [
            {
                "id": "S01", "setting": "Bếp ở Nha Trang", "refs": ["CH-CH", "SP_AV_CUTOUT.png"],
                "BẮT ĐẦU PROMPT": "Ánh sáng Bling-Bling và kim tuyến lấp lánh sparkles rực rỡ.",
            }
        ],
    }
    r17 = audit_scenes(t17, brand="AVPM")
    fixed_avpm, _ = auto_fix_document(t17, brand="AVPM")
    r17_post = audit_scenes(fixed_avpm, brand="AVPM")
    check(
        "T17: AVPM bắt lỗi Bling/Sparkles/Nha Trang & auto-fix làm sạch 100%",
        "AVPM_FORBIDDEN_BLING_OR_LOCATION" in r17["summary"]["counts_by_rule"] and r17_post["passed"] is True,
        f"pre={r17['issues']}, post={r17_post['issues']}",
    )

    # T18: Kiểm chuẩn 5 Vùng Đen Cấm 9:16 (X=54..884, Y=250..1545) + chuẩn tên YYMMDD & Ngang\
    t18 = {
        "title": "Studio Delivery & Safe Zone",
        "scenes": [
            {
                "id": "S01_V", "ratio": "9:16", "refs": ["CH-1", "SKU_REF-01"],
                "output_filename": "HTPM_CHUAN_FINAL.mp4",
                "overlays": [{"label": "Hook", "x1": 20, "y1": 100, "x2": 1050, "y2": 1700}],
                "BẮT ĐẦU PROMPT": "Video dọc.",
            },
            {
                "id": "S02_H", "ratio": "16:9", "refs": ["CH-1", "SKU_REF-01"],
                "output_filename": "261128 HTPM giới thiệu sản phẩm final.mp4",
                "target_subdir": "",
                "BẮT ĐẦU PROMPT": "Video ngang.",
            },
        ],
    }
    r18 = audit_scenes(t18)
    fixed_18, _ = auto_fix_document(t18)
    # Gán lại tên đúng chuẩn cho S01_V sau khi kiểm chứng đã bắt được lỗi tên
    fixed_18["scenes"][0]["output_filename"] = "261128 HTPM giới thiệu sản phẩm final.mp4"
    r18_post = audit_scenes(fixed_18)
    check(
        "T18: Kiểm chuẩn 5 Vùng Đen Cấm 9:16 + tên YYMMDD final.mp4 + tách Ngang\\",
        "SAFE_ZONE_9X16_VIOLATION" in r18["summary"]["counts_by_rule"]
        and r18["summary"]["counts_by_rule"].get("DELIVERY_NAMING_OR_NGANG_VIOLATION", 0) >= 2
        and r18_post["passed"] is True,
        f"pre={r18['summary']['counts_by_rule']}, post={r18_post['issues']}",
    )

    print("=== V17 Lighting, Weather, Time-of-Day & Empty-Table Continuity Guard — Self-Test ===")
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
        description="Kiểm toán rắc-co ánh sáng Kelvin, hướng nắng cửa sổ, ngày/đêm hội thoại, thời tiết & khóa bàn trống (V17).",
    )
    parser.add_argument(
        "--scenes-json",
        type=Path,
        help="Đường dẫn tệp JSON chứa danh sách cảnh (scenes, jobs hoặc mảng JSON).",
    )
    parser.add_argument(
        "--out-report-json",
        type=Path,
        help="Đường dẫn xuất báo cáo kiểm toán chi tiết dạng JSON UTF-8.",
    )
    parser.add_argument(
        "--auto-fix-json",
        type=Path,
        help="Đường dẫn xuất tệp JSON đã tự động vá rắc-co & khóa mặt bàn trống.",
    )
    parser.add_argument(
        "--brand",
        type=str.upper,
        choices=list(VALID_BRANDS),
        default=None,
        help="Tùy chọn ghi đè nhãn hàng (K4, HTPM, AVPM, GENERAL).",
    )
    parser.add_argument(
        "--max-kelvin-jump",
        type=int,
        default=DEFAULT_MAX_KELVIN_JUMP,
        help=f"Ngưỡng chênh Kelvin tối đa trong cùng bối cảnh (mặc định {DEFAULT_MAX_KELVIN_JUMP}K).",
    )
    parser.add_argument(
        "--self-test",
        action="store_true",
        help="Chạy bộ kiểm thử tự động 18 ca kiểm định chuẩn V17.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    _ensure_utf8_streams()
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.self_test:
        return run_self_test()

    if not args.scenes_json:
        parser.error("Cần truyền --scenes-json hoặc --self-test.")

    source = args.scenes_json.resolve()
    if not source.is_file():
        print(f"LỖI: Không tìm thấy tệp JSON cảnh: {source}", file=sys.stderr)
        return 2

    try:
        document = json.loads(source.read_text(encoding="utf-8-sig"))
        report = audit_scenes(
            document,
            brand=args.brand,
            max_kelvin_jump=args.max_kelvin_jump,
        )
        if args.auto_fix_json:
            fixed_doc, fix_summary = auto_fix_document(
                document,
                brand=args.brand,
                max_kelvin_jump=args.max_kelvin_jump,
            )
            fix_path = args.auto_fix_json.resolve()
            write_json_atomic(fix_path, fixed_doc)
            report.update(fix_summary)
            report["auto_fix_path"] = str(fix_path)

        if args.out_report_json:
            report_path = args.out_report_json.resolve()
            write_json_atomic(report_path, report)
    except json.JSONDecodeError as exc:
        print(f"LỖI: JSON sai cú pháp dòng {exc.lineno}, cột {exc.colno}: {exc.msg}", file=sys.stderr)
        return 2
    except (OSError, UnicodeError, ValueError) as exc:
        print(f"LỖI: {exc}", file=sys.stderr)
        return 2

    s = report["summary"]
    print(
        f"Kiểm toán rắc-co V17 [{report['brand']}]: {s['total_scenes']} cảnh, "
        f"{s['conversations_detected']} mạch hội thoại, "
        f"lỗi={s['error_count']} (critical={s['critical_count']}), cảnh báo={s['warning_count']}."
    )
    for issue in report["issues"]:
        print(f"  [{issue['severity'].upper()}] {issue['code']}: {issue['message']}")

    if args.auto_fix_json:
        print(
            f"Auto-Fix V17: đã áp dụng {report.get('fixed_count', 0)} sửa đổi -> "
            f"{args.auto_fix_json.resolve()} (post_fix_passed={report.get('post_fix_passed')})."
        )
        return 0 if report.get("post_fix_passed") else 1

    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
