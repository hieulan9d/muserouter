#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Multi-Episode Location & Prop Bible Builder — V27.

Xây dựng Từ Điển Bối Cảnh & Bày Trí Nội Thất Cố Định Xuyên Nhiều Tập Phim AI
cho kỹ năng `phim-ai-flow-prompt` trên Google Flow (Omni 1.1→1.2) / Gemini Web (Ultra-First → Pro) / Muse:
  - Chuẩn hóa và khóa cứng từng mã bối cảnh (`BO-1`, `BO-2`, `BO-HTPM`, `BO-AVPM`...):
      1. Hướng cửa sổ & nguồn sáng tự nhiên (`window_direction`, `curtain_state`,
         `color_temp_kelvin`) chống lật hướng trái/phải/đông/tây giữa các tập.
      2. Màu tường, phào chỉ & vật liệu sàn (`wall_color`, `floor_material`) chống
         trôi tông màu giữa tập trước và tập sau.
      3. Vị trí sofa, bàn trà/bàn ăn & cửa ra vào (`sofa_position`, `table_position`,
         `door_position`, `camera_axis_default`) giữ trục 180° bất biến.
      4. Danh sách đạo cụ cố định hợp lệ (`fixed_props`) và khóa cứng câu
         `"mặt bàn trống gọn gàng"` (`KHÓA CHỐNG HỘP GIẢ: mặt bàn trống gọn gàng,
         tuyệt đối không có hộp giấy hay túi quà.`) cho mọi cảnh thoại nhiều người
         không đính kèm ảnh sản phẩm thật `SKU_REF` / `SP_*_CUTOUT.png`.
  - Phát hiện sai lệch / xung đột giữa các tập (`EPISODE_WINDOW_DIRECTION_CONFLICT`,
    `EPISODE_WALL_COLOR_CONFLICT`, `EPISODE_SOFA_POSITION_CONFLICT`, `EPISODE_KELVIN_DRIFT`),
    kiểm tra thiếu neo cố định (`MISSING_WINDOW_DIRECTION`, `MISSING_WALL_COLOR`,
    `MISSING_SOFA_POSITION`), khóa `0% Bling` cho `AVPM`, khử trùng và kẹp tối đa `3`
    `@[node:...]` Thành phần (`videoMode: "reference"`), kiểm định 5 Vùng Đen Cấm `9:16`
    (`X=54..884, Y=250..1545`) và xuất 2 bộ định hướng khung hình `9:16` / `16:9` (`Ngang\\`)
    kèm chuẩn tên `<YYMMDD> <Thương hiệu> <tên tiếng Việt> final.mp4`.

Ví dụ:
  python -X utf8 multi_episode_location_and_prop_bible_builder.py --self-test
  python -X utf8 multi_episode_location_and_prop_bible_builder.py ^
      --locations-json locations.json ^
      --brand K4 ^
      --out-bible-json location_bible.json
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
from tempfile import TemporaryDirectory, NamedTemporaryFile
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
# 1. HẰNG SỐ & QUY CHUẨN STUDIO V27
# ═══════════════════════════════════════════════════════════════════════

TOOL_NAME = "multi_episode_location_and_prop_bible_builder"
TOOL_VERSION = "V27"

VALID_BRANDS = ("K4", "HTPM", "AVPM", "GENERAL")
MAX_INGREDIENTS = 3
DEFAULT_MAX_KELVIN_JUMP = 800
MIN_SECONDS = 1
MAX_SECONDS = 15
SYLLABLES_PER_SECOND = 3.8

GEMINI_WEB_ACCOUNTS = [f"u/{i}" for i in range(10)]
PROVIDER_PRIORITY = (
    "gemini-web-pro",
    "google-flow-ingredients",
    "muse-video",
)

# 5 Vùng Đen Cấm video dọc 9:16 (1080x1920)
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

# Câu khóa cứng mặt bàn trống & chống hộp giả
EMPTY_TABLE_CORE_PHRASE = "mặt bàn trống gọn gàng"
PACKSHOT_LOCK = f"{EMPTY_TABLE_CORE_PHRASE}, tuyệt đối không có hộp giấy hay túi quà"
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
    r"hộp\s+giấy|hộp\s+quà|hộp\s+sản\s+phẩm|hộp\s+thuốc|hộp\s+mẫu|hộp\s+trà|"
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
RE_SETTING_CODE = re.compile(r"(?<!\w)(BO-[A-Z0-9][A-Z0-9_-]*)(?!\w)", re.IGNORECASE)
RE_HEX_COLOR = re.compile(r"#[0-9A-Fa-f]{6}\b")
RE_KELVIN = re.compile(r"(?<!\w)(\d{4,5})\s*(?:°\s*)?(?:K(?:elvin)?)(?!\w)", re.IGNORECASE)

DIRECTION_LABELS_VI: dict[str, str] = {
    "left": "bên trái khung hình",
    "right": "bên phải khung hình",
    "front": "phía trước (hướng camera)",
    "back": "phía sau (tường hậu cảnh)",
    "center": "chính giữa",
    "east": "hướng đông",
    "west": "hướng tây",
    "north": "hướng bắc",
    "south": "hướng nam",
}

DIRECTION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("left", re.compile(r"(?<!\w)(?:bên\s+trái|phía\s+trái|tường\s+trái|mép\s+trái|left)(?!\w)", re.I | re.U)),
    ("right", re.compile(r"(?<!\w)(?:bên\s+phải|phía\s+phải|tường\s+phải|mép\s+phải|right)(?!\w)", re.I | re.U)),
    ("back", re.compile(r"(?<!\w)(?:phía\s+sau|đằng\s+sau|tường\s+sau|hậu\s+cảnh|back|rear)(?!\w)", re.I | re.U)),
    ("front", re.compile(r"(?<!\w)(?:phía\s+trước|đằng\s+trước|mặt\s+trước|front)(?!\w)", re.I | re.U)),
    ("east", re.compile(r"(?<!\w)(?:hướng\s+đông|phía\s+đông|chính\s+đông|east)(?!\w)", re.I | re.U)),
    ("west", re.compile(r"(?<!\w)(?:hướng\s+tây|phía\s+tây|chính\s+tây|west)(?!\w)", re.I | re.U)),
    ("north", re.compile(r"(?<!\w)(?:hướng\s+bắc|phía\s+bắc|north)(?!\w)", re.I | re.U)),
    ("south", re.compile(r"(?<!\w)(?:hướng\s+nam|phía\s+nam|south)(?!\w)", re.I | re.U)),
    ("center", re.compile(r"(?<!\w)(?:giữa\s+phòng|chính\s+giữa|trung\s+tâm|center)(?!\w)", re.I | re.U)),
)

WALL_COLOR_FAMILIES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("warm_cream", re.compile(r"(?<!\w)(?:kem|be|trắng\s+ngà|ngọc\s+trai|ivory|cream|beige)(?!\w)", re.I | re.U)),
    ("white", re.compile(r"(?<!\w)(?:trắng\s+tinh|trắng\s+sạch|trắng|white)(?!\w)", re.I | re.U)),
    ("grey", re.compile(r"(?<!\w)(?:xám|ghi|xi\s+măng|bê\s+tông|grey|gray)(?!\w)", re.I | re.U)),
    ("blue", re.compile(r"(?<!\w)(?:xanh\s+dương|xanh\s+lam|xanh\s+navy|xanh\s+than|blue|navy)(?!\w)", re.I | re.U)),
    ("green", re.compile(r"(?<!\w)(?:xanh\s+lá|xanh\s+rêu|xanh\s+bạc\s+hà|xanh\s+ngọc|green|sage|olive)(?!\w)", re.I | re.U)),
    ("yellow", re.compile(r"(?<!\w)(?:vàng\s+nhạt|vàng\s+ấm|vàng|mù\s+tạt|yellow|ochre)(?!\w)", re.I | re.U)),
    ("brown", re.compile(r"(?<!\w)(?:nâu|gỗ\s+óc\s+chó|cánh\s+gián|brown|walnut|terracotta)(?!\w)", re.I | re.U)),
    ("pink", re.compile(r"(?<!\w)(?:hồng|pastel\s+hồng|rose|blush|pink)(?!\w)", re.I | re.U)),
    ("dark", re.compile(r"(?<!\w)(?:đen|than\s+chì|tối\s+màu|charcoal|black|dark)(?!\w)", re.I | re.U)),
)

BRAND_LOCATION_PROFILES: dict[str, dict[str, str]] = {
    "K4": {
        "style": (
            "Không gian nhà ở Việt Nam photorealistic live-action chân thực, ánh sáng tự nhiên ấm áp, "
            "vật liệu gỗ và vải lanh có chiều sâu điện ảnh, 0% CGI giả."
        ),
        "negative": (
            "no text, no letters, no subtitles, no watermark, no random logos, "
            "không tự đổi hướng cửa sổ, không đổi màu tường, không di chuyển vị trí sofa."
        ),
    },
    "HTPM": {
        "style": (
            "Không gian tiếp khách / văn phòng doanh nhân sang trọng ánh sáng high-key ngọc trai & champagne-gold, "
            "bề mặt bàn gỗ sạch bóng tinh tế, photorealistic commercial look."
        ),
        "negative": (
            "no text, no letters, no subtitles, no watermark, no harsh clinical blue, "
            "không tự đổi hướng cửa sổ hay vị trí sofa giữa các cảnh/tập."
        ),
    },
    "AVPM": {
        "style": (
            "Không gian gia đình / phòng bếp đời thường Việt Nam sạch sẽ tin cậy, ánh sáng ban ngày tự nhiên, "
            "0% hiệu ứng hạt sáng nhân tạo, không ánh nhũ."
        ),
        "negative": (
            "không chữ, không phụ đề, không watermark, tuyệt đối không hiệu ứng hạt sáng nhân tạo, "
            "không ánh nhũ, không bối cảnh du lịch biển, không tự đổi bố cục nội thất."
        ),
    },
    "GENERAL": {
        "style": (
            "Photorealistic live-action interior set, ánh sáng tự nhiên nhất quán xuyên suốt các tập phim, "
            "bố cục kiến trúc và đồ nội thất cố định bất biến."
        ),
        "negative": (
            "no text, no subtitles, no watermark, no sudden wall color change, "
            "no window flip, no sofa relocation."
        ),
    },
}

DEFAULT_LOCATION_PRESETS: dict[str, dict[str, Any]] = {
    "BO-1": {
        "location_code": "BO-1",
        "name_vi": "Phòng khách gia đình K4",
        "room_type": "living_room",
        "window_direction": "left",
        "window_detail": "Cửa sổ lớn khung gỗ nâu mở tại tường bên trái khung hình, ánh sáng tự nhiên chiếu chếch từ trái sang phải.",
        "curtain_state": "Rèm vải lanh kem mở gọn hai bên mép cửa sổ.",
        "wall_color": "Sơn lì màu kem ấm dịu (#F3ECE1) phối chân tường gỗ nâu trầm.",
        "floor_material": "Sàn gạch giả gỗ sồi lì màu nâu ấm.",
        "sofa_position": "Sofa băng vải lanh màu xám be đặt tựa sát tường bên trái ngay dưới cửa sổ, quay mặt sang phải hướng về bàn trà.",
        "table_position": "Bàn trà gỗ sồi thấp hình chữ nhật đặt ở trung tâm trước sofa, cạnh bàn có một đèn bàn chao vải ấm.",
        "door_position": "Cửa ra vào gỗ nâu ở tường hậu cảnh bên phải.",
        "camera_axis_default": "A",
        "color_temp_kelvin": 3400,
        "fixed_props": [
            "Đèn bàn chao vải ấm đặt sát mép tường trái cạnh ghế chính",
            "Tranh tĩnh vật khung gỗ mảnh treo cân giữa tường hậu cảnh",
        ],
    },
    "BO-2": {
        "location_code": "BO-2",
        "name_vi": "Gian bếp & bàn ăn gia đình",
        "room_type": "kitchen_dining",
        "has_sofa": False,
        "window_direction": "right",
        "window_detail": "Cửa sổ lấy sáng khung nhôm trắng nằm bên tường phải phía trên bồn rửa, ánh sáng dịu hắt từ phải sang.",
        "curtain_state": "Mành sáo gỗ kéo nửa gọn gàng.",
        "wall_color": "Tường trắng ngà ấm (#F6F2EA) kết hợp gạch thẻ mờ sạch sẽ khu vực bếp.",
        "floor_material": "Sàn gạch men xám nhạt bề mặt lì chống chói.",
        "sofa_position": "Không đặt sofa (khu vực bếp ăn khóa cố định băng ghế/4 ghế gỗ tựa đối xứng hai bên bàn ăn dài trục giữa).",
        "table_position": "Bàn ăn gỗ mộc chữ nhật đặt chính giữa phòng theo trục dọc.",
        "door_position": "Lối thông sang phòng khách ở tường bên trái.",
        "camera_axis_default": "A",
        "color_temp_kelvin": 4200,
        "fixed_props": [
            "Tủ bếp gỗ sồi sáng áp sát tường hậu cảnh",
            "Đèn thả trần chao sứ trắng treo đúng tâm phía trên bàn ăn",
        ],
    },
    "BO-HTPM": {
        "location_code": "BO-HTPM",
        "name_vi": "Phòng tư vấn & tiếp khách Chủ tịch Hằng (HTPM)",
        "room_type": "executive_lounge",
        "window_direction": "left",
        "window_detail": "Vách kính lớn kèm cửa sổ sát trần ở tường bên trái khung hình, hắt sáng dịu nhẹ từ trái.",
        "curtain_state": "Rèm voan trắng mỏng buông nhẹ hai bên mép kính.",
        "wall_color": "Tường trắng ngọc trai ánh kem (#F7F4EE) chạy phào chỉ cổ điển thanh mảnh.",
        "floor_material": "Sàn gỗ xương cá nâu sẫm phối thảm dệt màu kem trung tính.",
        "sofa_position": "Sofa da kem sáng dài tựa sát tường bên phải chếch nhẹ 15 độ hướng về bàn tiếp khách.",
        "table_position": "Bàn tiếp khách mặt đá kem chân kim loại vàng đồng đặt giữa vùng trung tâm.",
        "door_position": "Cửa gỗ hai cánh màu óc chó ở góc tường hậu cảnh bên phải.",
        "camera_axis_default": "A",
        "color_temp_kelvin": 4400,
        "fixed_props": [
            "Kệ sách âm tường phào chỉ phía sau bàn làm việc",
            "Đèn sàn chân đồng đứng gọn ở góc tường trái",
        ],
    },
    "BO-AVPM": {
        "location_code": "BO-AVPM",
        "name_vi": "Phòng khách liền bếp đời thường Chị Hằng (AVPM)",
        "room_type": "living_room",
        "window_direction": "left",
        "window_detail": "Cửa sổ thoáng mở tại tường bên trái phòng khách, ánh sáng ban ngày tự nhiên đều mặt 0% lóa giả.",
        "curtain_state": "Rèm vải cotton màu be nhạt vén gọn sang trái.",
        "wall_color": "Tường sơn mịn màu trắng kem tự nhiên (#F5F1E8), ánh sáng sạch không ánh nhũ.",
        "floor_material": "Sàn gạch giả gỗ sáng màu sạch gọn.",
        "sofa_position": "Sofa vải bố màu be nhạt tựa sát tường bên trái, hướng mặt về phía bàn tiếp khách và lối bếp bên phải.",
        "table_position": "Bàn gỗ sáng thấp đặt trước sofa ở trung tâm khung hình.",
        "door_position": "Cửa chính mở ra hiên nhà ở tường hậu cảnh bên phải.",
        "camera_axis_default": "A",
        "color_temp_kelvin": 5000,
        "fixed_props": [
            "Chậu cây xanh nhỏ đặt sát chân tủ tường hậu cảnh bên trái",
            "Đồng hồ treo tường mặt tròn tối giản chính giữa mảng tường sau",
        ],
    },
}


# ═══════════════════════════════════════════════════════════════════════
# 2. TIỆN ÍCH CHUẨN HÓA, ĐỌC/GHI JSON & TÍNH GIÂY
# ═══════════════════════════════════════════════════════════════════════


def nfc(value: object) -> str:
    """Chuẩn hóa chuỗi về Unicode NFC gọn khoảng trắng đầu cuối."""
    return normalize("NFC", value.strip()) if isinstance(value, str) else ""


def comparable(value: object) -> str:
    """Chuẩn hóa chuỗi để so khớp không phân biệt hoa/thường."""
    return " ".join(nfc(value).casefold().split())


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


def _clean_spacing(text: str) -> str:
    cleaned = re.sub(r"[ \t]{2,}", " ", text)
    cleaned = re.sub(r"\s+([,.;:!?])", r"\1", cleaned)
    cleaned = re.sub(r"([,.;:!?])\s*([,.;:!?])+", r"\1", cleaned)
    cleaned = re.sub(r"\(\s*\)", "", cleaned)
    lines = [line.strip(" ,") if line.strip() in {",", ";", "."} else line.strip() for line in cleaned.splitlines()]
    return "\n".join(line for line in lines if line).strip()


def calc_optimal_flow_seconds(dialogue: Any = None, action_seconds: float | int = 0.0) -> tuple[int, int]:
    """Tính số giây tối ưu `[1..15]` dựa trên âm tiết tiếng Việt + hành động."""
    syllables = 0
    if isinstance(dialogue, str):
        syllables = len(re.findall(r"[^\W_]+", nfc(dialogue), flags=re.UNICODE))
    elif isinstance(dialogue, list):
        for item in dialogue:
            if isinstance(item, dict):
                line = nfc(item.get("text") or item.get("line"))
            elif isinstance(item, (tuple, list)) and len(item) >= 2:
                line = nfc(item[1])
            elif isinstance(item, str):
                line = nfc(item)
            else:
                line = ""
            syllables += len(re.findall(r"[^\W_]+", line, flags=re.UNICODE))
    act = float(action_seconds) if isinstance(action_seconds, (int, float)) and action_seconds >= 0 else 0.0
    if syllables == 0 and act == 0.0:
        act = 3.0
    raw = syllables / SYLLABLES_PER_SECOND + act
    return max(MIN_SECONDS, min(MAX_SECONDS, int(math.ceil(raw)))), syllables


# ═══════════════════════════════════════════════════════════════════════
# 3. KIỂM ĐỊNH SKU / CHỐNG HỘP GIẢ / AVPM / VÙNG AN TOÀN 9:16 / TÊN TỆP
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
    """Xác nhận ảnh sản phẩm thật mang mã `SKU_REF*` hoặc `SP_*_CUTOUT.png`."""
    tokens = [_extract_raw_token(ref_id), Path(path).name if path else "", Path(name).name if name else ""]
    for tok in tokens:
        if not tok:
            continue
        stem = Path(tok).stem
        if RE_SKU_ID.fullmatch(stem) or RE_SKU_CUTOUT_FILE.fullmatch(tok):
            return True
    return False


def is_suspicious_fake_product_ref(ref_id: str, path: str = "", name: str = "") -> bool:
    """Phát hiện ảnh giống sản phẩm/hộp nhưng không đúng chuẩn cutout `SP_*_CUTOUT.png`."""
    if is_authentic_sku_ref(ref_id, path, name):
        return False
    for val in (ref_id, path, name):
        s = nfc(val)
        if not s:
            continue
        if RE_PRODUCT_LIKE_FILE.search(s):
            return True
        if s.upper().startswith("SP_") and "_CUTOUT" not in s.upper():
            return True
    return False


def detect_packshot_terms(text: str) -> list[str]:
    """Phát hiện từ khóa mô tả hộp/bao bì bằng ranh giới từ tiếng Việt."""
    norm = comparable(text)
    if not norm:
        return []
    return sorted({m.group(0) for m in RE_PACKSHOT_TERMS.finditer(norm)})


def scrub_packshot_terms(text: str) -> tuple[str, list[str]]:
    """Quét xóa từ khóa bao bì giả khi không có `SKU_REF` (giữ nguyên từ sạch như 'lọc nước')."""
    hits: list[str] = []

    def _sub(match: re.Match[str]) -> str:
        hits.append(match.group(0))
        return " "

    out = RE_PACKSHOT_TERMS.sub(_sub, nfc(text))
    return _clean_spacing(out), hits


def detect_avpm_blocked_terms(text: str) -> list[str]:
    """Phát hiện Bling/Sparkles/kim tuyến/Nha Trang cho AVPM (bỏ qua cụm phủ định an toàn)."""
    cleaned = RE_AVPM_SAFE_NEGATIONS.sub(" ", nfc(text))
    return sorted({m.group(0).casefold() for m in RE_AVPM_BLOCKED_TERMS.finditer(cleaned)})


def scrub_avpm_blocked_terms(text: str) -> tuple[str, list[str]]:
    """Quét bỏ từ khóa Bling/Sparkles/Nha Trang cho AVPM nhưng giữ nguyên cụm phủ định."""
    found: list[str] = []
    preserved: dict[str, str] = {}

    def _hold(match: re.Match[str]) -> str:
        tok = f"__AVPM_SAFE_{len(preserved)}__"
        preserved[tok] = match.group(0)
        return tok

    def _sub(match: re.Match[str]) -> str:
        found.append(match.group(0))
        return " "

    staged = RE_AVPM_SAFE_NEGATIONS.sub(_hold, nfc(text))
    out = RE_AVPM_BLOCKED_TERMS.sub(_sub, staged)
    for tok, orig in preserved.items():
        out = out.replace(tok, orig)
    return _clean_spacing(out), found


def analyze_refs_and_ingredients(
    raw_refs: Sequence[Any],
    raw_ingredients: Sequence[Any] | None = None,
    extra_texts: Sequence[str] = (),
) -> dict[str, Any]:
    """Khử trùng `@[node:...]` Thành phần, kẹp tối đa 3 và xác định `SKU_REF`."""
    candidates: list[tuple[str, str, str]] = []

    def _push(item: Any) -> None:
        if isinstance(item, dict):
            rid = _extract_raw_token(str(item.get("id") or item.get("nodeId") or item.get("name") or ""))
            path = nfc(item.get("path"))
            name = nfc(item.get("name"))
            if rid or path or name:
                candidates.append((rid or Path(path or name).stem, path, name))
        elif isinstance(item, str) and nfc(item):
            tok = _extract_raw_token(item)
            if tok:
                candidates.append((tok, item if ("/" in item or "\\" in item or "." in item) else "", ""))

    for x in raw_refs or ():
        _push(x)
    for x in raw_ingredients or ():
        _push(x)
    for txt in extra_texts:
        for pat in (RE_NODE_MENTION, RE_SHORT_MENTION):
            for m in pat.finditer(nfc(txt)):
                candidates.append((_extract_raw_token(m.group(1)), "", ""))

    deduped: list[dict[str, Any]] = []
    duplicates_removed: list[str] = []
    suspicious_non_cutout: list[str] = []
    seen: set[str] = set()

    for rid, path, name in candidates:
        clean_id = Path(rid).stem if rid.lower().endswith((".png", ".jpg", ".jpeg", ".webp")) else rid
        key = clean_id.casefold()
        if not key:
            continue
        if key in seen:
            duplicates_removed.append(clean_id)
            continue
        seen.add(key)

        if is_suspicious_fake_product_ref(clean_id, path, name):
            suspicious_non_cutout.append(path or name or clean_id)
            continue

        is_sku = is_authentic_sku_ref(clean_id, path, name)
        deduped.append({
            "id": clean_id,
            "is_sku": is_sku,
            "priority": 0 if is_sku else (1 if clean_id.upper().startswith("CH-") else (2 if clean_id.upper().startswith("BO-") else 3)),
        })

    # Ưu tiên giữ SKU_REF + nhân vật + bối cảnh trong giới hạn tối đa 3 Thành phần
    ordered = sorted(deduped, key=lambda x: x["priority"])
    kept = ordered[:MAX_INGREDIENTS]
    dropped = [x["id"] for x in ordered[MAX_INGREDIENTS:]]

    sku_refs = [x["id"] for x in kept if x["is_sku"]]
    return {
        "ingredient_ids": [x["id"] for x in kept],
        "ingredient_mentions": [f"@[node:{x['id']}]" for x in kept],
        "sku_refs": sku_refs,
        "has_sku_ref": bool(sku_refs),
        "duplicates_removed": duplicates_removed,
        "dropped_excess_ingredients": dropped,
        "suspicious_non_cutout_refs": suspicious_non_cutout,
    }


def check_9x16_safe_zone_boxes(boxes: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """Kiểm định danh sách tọa độ khung theo đúng 5 Vùng Đen Cấm 9:16 (`1080x1920`)."""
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
            violations.append({"label": label, "box": [x1, y1, x2, y2], "reasons": reasons})
    return violations


def compute_9x16_location_safe_boxes(window_direction: str) -> dict[str, Any]:
    """Sinh bộ khung an toàn 9:16 (X=54..884, Y=250..1545) cho diễn viên, sofa & mặt bàn."""
    if window_direction == "right":
        sofa_box = {"label": "sofa_anchor_zone", "x1": 90, "y1": 520, "x2": 560, "y2": 1120}
        window_box = {"label": "window_light_zone", "x1": 620, "y1": 270, "x2": 870, "y2": 810}
    else:
        sofa_box = {"label": "sofa_anchor_zone", "x1": 310, "y1": 520, "x2": 850, "y2": 1120}
        window_box = {"label": "window_light_zone", "x1": 70, "y1": 270, "x2": 320, "y2": 810}

    return {
        "safe_zone_bounds": {
            "x_min": SAFE_9X16_X_MIN,
            "x_max_upper": SAFE_9X16_X_MAX_UPPER,
            "x_max_lower": SAFE_9X16_X_MAX_LOWER,
            "y_min": SAFE_9X16_Y_MIN,
            "y_max": SAFE_9X16_Y_MAX,
        },
        "window_light_zone": window_box,
        "sofa_anchor_zone": sofa_box,
        "dialogue_actors_safe_box": {"label": "dialogue_actors_safe_box", "x1": 100, "y1": 310, "x2": 840, "y2": 1180},
        "table_surface_safe_box": {"label": "table_surface_safe_box", "x1": 140, "y1": 1020, "x2": 820, "y2": 1340},
        "subtitle_safe_box": {"label": "subtitle_safe_box", "x1": 90, "y1": 1350, "x2": 770, "y2": 1520},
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
    clean_title = nfc(title_vi) or "bối cảnh phim nhiều tập"
    default_name = f"{date_yymmdd} {brand_label} {clean_title} final.mp4"
    v_name = nfc(custom_vertical) or default_name
    h_name = nfc(custom_horizontal) or default_name
    h_subdir = "Ngang\\" if custom_horizontal_subdir is None else nfc(custom_horizontal_subdir)

    errors: list[str] = []
    for ratio_lbl, fname in (("9:16", v_name), ("16:9", h_name)):
        if not RE_DELIVERY_FILENAME.fullmatch(fname) or "_" in fname:
            errors.append(
                f"Tên tệp {ratio_lbl} '{fname}' chưa đúng chuẩn '<YYMMDD> <Thương hiệu> <tên tiếng Việt> final.mp4' (không dùng dấu gạch dưới)."
            )
    if "ngang" not in h_subdir.casefold():
        errors.append(
            f"Bản ngang 16:9 bắt buộc lưu trong thư mục con 'Ngang\\' (hiện tại: {h_subdir!r})."
        )
    return {
        "vertical_9x16": {"filename": v_name, "target_subdir": "", "resolution": "1080x1920"},
        "horizontal_16x9": {"filename": h_name, "target_subdir": h_subdir, "resolution": "1920x1080"},
        "errors": errors,
    }


# ═══════════════════════════════════════════════════════════════════════
# 4. CHUẨN HÓA ĐẶC TRƯNG BỐI CẢNH (CỬA SỔ, MÀU TƯỜNG, SOFA, BÀN & ĐẠO CỤ)
# ═══════════════════════════════════════════════════════════════════════


def normalize_location_code(raw_code: object) -> str:
    """Chuẩn hóa mã bối cảnh về dạng `BO-*` viết hoa gọn gàng."""
    text = nfc(raw_code).upper().replace("_", "-")
    if not text:
        return "BO-1"
    if text.startswith("BO-"):
        return text
    if text.startswith("BO") and len(text) > 2 and text[2].isdigit():
        return f"BO-{text[2:]}"
    return f"BO-{text}"


def extract_direction_token(text: object) -> str:
    """Trích hướng không gian chuẩn (`left`, `right`, `front`, `back`, `east`, `west`...)."""
    norm = comparable(text)
    if not norm:
        return ""
    for token, pattern in DIRECTION_PATTERNS:
        if pattern.search(norm):
            return token
    return ""


def extract_wall_color_signature(text: object) -> dict[str, Any]:
    """Trích đặc trưng họ màu tường và mã hex để so khớp rắc-co giữa các tập."""
    norm = nfc(text)
    hex_codes = [m.group(0).upper() for m in RE_HEX_COLOR.finditer(norm)]
    families = [fam for fam, pat in WALL_COLOR_FAMILIES if pat.search(norm)]
    return {
        "raw": norm,
        "families": families,
        "hex_codes": hex_codes,
    }


def extract_kelvin(value: object) -> int | None:
    """Trích giá trị nhiệt độ màu Kelvin hợp lệ (`1800..10000`)."""
    if isinstance(value, (int, float)) and 1800 <= int(value) <= 10000:
        return int(value)
    if isinstance(value, str):
        m = RE_KELVIN.search(nfc(value))
        if m:
            k = int(m.group(1))
            if 1800 <= k <= 10000:
                return k
    return None


def _sofa_placement_conflict(base_pos: str, override_pos: str) -> bool:
    """Kiểm tra xem mô tả vị trí sofa ở tập mới có mâu thuẫn với từ điển chuẩn hay không."""
    if not override_pos:
        return False
    b_norm = comparable(base_pos)
    o_norm = comparable(override_pos)
    if b_norm == o_norm:
        return False

    b_dir = extract_direction_token(b_norm)
    o_dir = extract_direction_token(o_norm)
    if b_dir and o_dir and b_dir != o_dir:
        return True

    # Kiểm tra thay đổi tư thế bố trí sofa (tựa tường vs giữa phòng, góc L vs đối diện)
    b_center = "giữa phòng" in b_norm or "trung tâm" in b_norm
    o_center = "giữa phòng" in o_norm or "trung tâm" in o_norm
    if b_center != o_center:
        return True

    if o_norm not in b_norm and b_norm not in o_norm:
        # Nếu khác hẳn từ khóa định hướng thì coi là lệch bố trí
        b_words = set(re.findall(r"[^\W_]+", b_norm))
        o_words = set(re.findall(r"[^\W_]+", o_norm))
        overlap = len(b_words & o_words) / max(1, min(len(b_words), len(o_words)))
        if overlap < 0.55:
            return True
    return False


def _wall_color_conflict(base_wall: str, override_wall: str) -> bool:
    """Kiểm tra lệch màu tường giữa các tập phim."""
    if not override_wall:
        return False
    b_sig = extract_wall_color_signature(base_wall)
    o_sig = extract_wall_color_signature(override_wall)
    if comparable(b_sig["raw"]) == comparable(o_sig["raw"]):
        return False
    if b_sig["hex_codes"] and o_sig["hex_codes"] and set(b_sig["hex_codes"]) != set(o_sig["hex_codes"]):
        return True
    if b_sig["families"] and o_sig["families"]:
        return set(b_sig["families"]).isdisjoint(set(o_sig["families"]))
    return comparable(override_wall) not in comparable(base_wall)


@dataclass
class LocationRecord:
    """Hồ sơ một bối cảnh cố định trong Từ Điển Bối Cảnh & Nội Thất."""

    code: str
    name_vi: str
    room_type: str
    has_sofa: bool
    window_direction: str
    window_detail: str
    curtain_state: str
    wall_color: str
    floor_material: str
    sofa_position: str
    table_position: str
    door_position: str
    camera_axis_default: str
    color_temp_kelvin: int | None
    fixed_props: list[str]
    forbidden_props: list[str]
    missing_anchors: list[str]
    packshot_scrubbed_props: list[str]
    avpm_scrubbed_terms: list[str]
    safe_zone_9x16: dict[str, Any]
    master_lock_block_vi: str


def _resolve_brand(document: Any, cli_brand: str | None) -> str:
    if cli_brand and cli_brand in VALID_BRANDS:
        return cli_brand
    if isinstance(document, dict):
        raw = comparable(document.get("brand"))
        if "avpm" in raw or "an vượng" in raw:
            return "AVPM"
        if "htpm" in raw or "hằng thu" in raw:
            return "HTPM"
        if "k4" in raw:
            return "K4"
    return "GENERAL"


def _build_single_location_record(
    raw_code: str,
    raw_spec: dict[str, Any],
    brand: str,
    use_preset_fallback: bool,
    issues: list[dict[str, Any]],
) -> LocationRecord:
    """Chuẩn hóa một mục bối cảnh, bắt thiếu neo & khóa mặt bàn trống."""
    code = normalize_location_code(raw_spec.get("location_code") or raw_spec.get("code") or raw_spec.get("id") or raw_code)
    preset = DEFAULT_LOCATION_PRESETS.get(code) if use_preset_fallback else None
    if preset is None and use_preset_fallback:
        preset = DEFAULT_LOCATION_PRESETS["BO-1"]

    merged: dict[str, Any] = dict(preset) if preset else {}
    merged.update({k: v for k, v in raw_spec.items() if v is not None and v != ""})

    name_vi = nfc(merged.get("name_vi") or merged.get("name") or f"Bối cảnh {code}")
    room_type = comparable(merged.get("room_type") or "living_room") or "living_room"
    has_sofa = bool(merged.get("has_sofa", True))

    # 1. Khóa hướng cửa sổ
    raw_win_dir = nfc(merged.get("window_direction") or merged.get("window_side"))
    raw_win_detail = nfc(merged.get("window_detail") or merged.get("window") or merged.get("lighting_direction"))
    win_dir = extract_direction_token(raw_win_dir or raw_win_detail)
    missing_anchors: list[str] = []
    if not win_dir:
        missing_anchors.append("window_direction")
        issues.append({
            "severity": "error",
            "code": "MISSING_WINDOW_DIRECTION",
            "location_code": code,
            "message": f"Bối cảnh {code} ({name_vi}) thiếu neo hướng cửa sổ (`window_direction`: trái/phải/đông/tây...).",
        })
    win_label = DIRECTION_LABELS_VI.get(win_dir, "chưa khóa hướng")
    window_detail = raw_win_detail or (f"Cửa sổ cố định ở {win_label}, ánh sáng tự nhiên ổn định theo đúng hướng này." if win_dir else "")
    curtain_state = nfc(merged.get("curtain_state") or "Rèm cửa gọn hai bên mép cửa sổ, không tự đổi đóng/mở giữa cảnh.")

    # 2. Khóa màu tường & sàn
    wall_color = nfc(merged.get("wall_color") or merged.get("wall_finish"))
    if not wall_color:
        missing_anchors.append("wall_color")
        issues.append({
            "severity": "error",
            "code": "MISSING_WALL_COLOR",
            "location_code": code,
            "message": f"Bối cảnh {code} ({name_vi}) thiếu neo màu tường cố định (`wall_color`).",
        })
    floor_material = nfc(merged.get("floor_material") or "Sàn đồng nhất giữ nguyên vật liệu giữa các tập.")

    # 3. Khóa vị trí sofa (hoặc bố trí ghế phòng không sofa nếu khai báo has_sofa=False + seating_position)
    sofa_position = nfc(merged.get("sofa_position") or merged.get("sofa"))
    seating_alt = nfc(merged.get("seating_position"))
    if has_sofa and not sofa_position:
        missing_anchors.append("sofa_position")
        issues.append({
            "severity": "error",
            "code": "MISSING_SOFA_POSITION",
            "location_code": code,
            "message": f"Bối cảnh {code} ({name_vi}) thiếu neo vị trí sofa cố định (`sofa_position`).",
        })
    elif not has_sofa and not sofa_position:
        sofa_position = seating_alt or ""
        if not sofa_position:
            missing_anchors.append("sofa_position")
            issues.append({
                "severity": "error",
                "code": "MISSING_SOFA_POSITION",
                "location_code": code,
                "message": f"Bối cảnh {code} ({name_vi}) cần khai báo `seating_position` hoặc `sofa_position` cố định.",
            })

    table_position = nfc(merged.get("table_position") or merged.get("table") or "Bàn đặt cố định trục trung tâm trước ghế.")
    door_position = nfc(merged.get("door_position") or merged.get("door") or "Cửa ra vào giữ cố định đúng phía theo bản vẽ bối cảnh.")
    camera_axis_default = nfc(merged.get("camera_axis_default") or merged.get("camera_axis") or "A").upper()
    if camera_axis_default not in {"A", "B"}:
        camera_axis_default = "A"

    kelvin = extract_kelvin(merged.get("color_temp_kelvin") or merged.get("kelvin") or merged.get("lighting_kelvin"))

    # 4. Lọc đạo cụ cố định & AVPM Bling & hộp giả
    raw_fixed = merged.get("fixed_props") if isinstance(merged.get("fixed_props"), list) else []
    fixed_props: list[str] = []
    packshot_scrubbed_props: list[str] = []
    avpm_scrubbed_terms: list[str] = []
    has_location_sku = any(
        is_authentic_sku_ref(str(r))
        for r in (merged.get("authorized_sku_refs") or [])
    )

    for prop in raw_fixed:
        p_txt = nfc(prop)
        if not p_txt:
            continue
        if brand == "AVPM":
            av_hits = detect_avpm_blocked_terms(p_txt)
            if av_hits:
                avpm_scrubbed_terms.extend(av_hits)
                p_txt, _ = scrub_avpm_blocked_terms(p_txt)
                issues.append({
                    "severity": "error",
                    "code": "AVPM_FORBIDDEN_BLING",
                    "location_code": code,
                    "message": f"Bối cảnh {code} chứa từ cấm AVPM trong đạo cụ cố định: {av_hits}.",
                })
        if not has_location_sku:
            pk_hits = detect_packshot_terms(p_txt)
            if pk_hits:
                packshot_scrubbed_props.extend(pk_hits)
                p_txt, _ = scrub_packshot_terms(p_txt)
                issues.append({
                    "severity": "warning",
                    "code": "UNAUTHORIZED_TABLE_PROP",
                    "location_code": code,
                    "message": (
                        f"Bối cảnh {code}: loại bỏ đạo cụ bao bì giả {pk_hits} khỏi fixed_props khi chưa có SKU_REF; "
                        f"cưỡng bức '{EMPTY_TABLE_CORE_PHRASE}'."
                    ),
                })
        if p_txt:
            fixed_props.append(p_txt)

    # Quét AVPM trên các trường mô tả bối cảnh
    if brand == "AVPM":
        desc_fields = [
            ("name_vi", name_vi),
            ("window_detail", window_detail),
            ("curtain_state", curtain_state),
            ("wall_color", wall_color),
            ("floor_material", floor_material),
            ("sofa_position", sofa_position),
            ("table_position", table_position),
            ("door_position", door_position),
        ]
        cleaned_vals: dict[str, str] = {}
        found_in_desc: list[str] = []
        for fname, fval in desc_fields:
            hits = detect_avpm_blocked_terms(fval)
            if hits:
                found_in_desc.extend(hits)
                cleaned, _ = scrub_avpm_blocked_terms(fval)
                cleaned_vals[fname] = cleaned
            else:
                cleaned_vals[fname] = fval
        if found_in_desc:
            avpm_scrubbed_terms.extend(found_in_desc)
            name_vi = cleaned_vals["name_vi"]
            window_detail = cleaned_vals["window_detail"]
            curtain_state = cleaned_vals["curtain_state"]
            wall_color = cleaned_vals["wall_color"]
            floor_material = cleaned_vals["floor_material"]
            sofa_position = cleaned_vals["sofa_position"]
            table_position = cleaned_vals["table_position"]
            door_position = cleaned_vals["door_position"]
            issues.append({
                "severity": "error",
                "code": "AVPM_FORBIDDEN_BLING",
                "location_code": code,
                "message": f"Thương hiệu AVPM cấm Bling/Sparkles/Nha Trang trong mô tả bối cảnh {code}: {sorted(set(found_in_desc))}.",
            })

    # Kiểm tra 5 vùng đen cấm 9:16 nếu user truyền custom overlays cho location
    custom_boxes = merged.get("overlays") if isinstance(merged.get("overlays"), list) else []
    sz_violations = check_9x16_safe_zone_boxes(custom_boxes)
    for v in sz_violations:
        issues.append({
            "severity": "error",
            "code": "SAFE_ZONE_9X16_VIOLATION",
            "location_code": code,
            "message": f"Khung bố trí '{v['label']}' tại {code} vi phạm 5 Vùng Đen Cấm 9:16: {'; '.join(v['reasons'])}",
        })

    safe_boxes = compute_9x16_location_safe_boxes(win_dir or "left")
    forbidden_props = [
        "hộp giấy không có SKU_REF",
        "lọ/chai/gói sản phẩm tự phát sinh",
        "túi quà đặt ngẫu nhiên trên bàn",
        "cốc chén hoặc vật dụng thừa che khuất tay diễn viên",
    ]

    kelvin_note = f"Nhiệt độ màu khóa {kelvin}K." if kelvin else "Giữ nguyên nhiệt độ màu ánh sáng tự nhiên giữa các tập."
    master_lock = "\n".join([
        f"[LOCATION & FURNITURE LOCK — {code} ({name_vi})]:",
        f"- HƯỚNG CỬA SỔ & ÁNH SÁNG: Hướng {win_label} — {window_detail} {curtain_state} {kelvin_note}",
        f"- MÀU TƯỜNG & SÀN: {wall_color or '[CHƯA KHÓA]'}; sàn: {floor_material}.",
        f"- VỊ TRÍ SOFA & BÀN: {sofa_position or '[CHƯA KHÓA]'}; {table_position}; cửa: {door_position}; trục mặc định {camera_axis_default}.",
        f"- ĐẠO CỤ CỐ ĐỊNH: {', '.join(fixed_props) if fixed_props else 'Chỉ giữ nội thất kiến trúc nền tối giản'}.",
        f"- {EMPTY_TABLE_LOCK_FULL} Cấm mọi cảnh thoại nhiều người không có SKU_REF tự mọc đồ vật lạ trên bàn.",
    ])

    return LocationRecord(
        code=code,
        name_vi=name_vi,
        room_type=room_type,
        has_sofa=has_sofa,
        window_direction=win_dir,
        window_detail=window_detail,
        curtain_state=curtain_state,
        wall_color=wall_color,
        floor_material=floor_material,
        sofa_position=sofa_position,
        table_position=table_position,
        door_position=door_position,
        camera_axis_default=camera_axis_default,
        color_temp_kelvin=kelvin,
        fixed_props=fixed_props,
        forbidden_props=forbidden_props,
        missing_anchors=missing_anchors,
        packshot_scrubbed_props=sorted(set(packshot_scrubbed_props)),
        avpm_scrubbed_terms=sorted(set(avpm_scrubbed_terms)),
        safe_zone_9x16={**safe_boxes, "violations": sz_violations},
        master_lock_block_vi=master_lock,
    )


# ═══════════════════════════════════════════════════════════════════════
# 5. ĐỐI CHIẾU XUYÊN TẬP & BIÊN DỊCH PROMPT KHÓA BỐI CẢNH V27
# ═══════════════════════════════════════════════════════════════════════


def _collect_locations_and_episodes(document: Any) -> tuple[dict[str, Any], dict[str, dict[str, Any]], list[dict[str, Any]], bool]:
    """Tách đầu vào linh hoạt: `locations` (dict/list) + `episodes`/`scenes`/`beats`/`shots`."""
    if isinstance(document, list):
        return {}, {f"LOC_{i + 1}": item for i, item in enumerate(document) if isinstance(item, dict)}, [], False

    if not isinstance(document, dict):
        raise ValueError("Đầu vào JSON phải là object hoặc mảng danh sách bối cảnh.")

    raw_locs_obj = document.get("locations") or document.get("location_bible") or document.get("settings")
    locs_map: dict[str, dict[str, Any]] = {}
    if isinstance(raw_locs_obj, dict):
        for k, v in raw_locs_obj.items():
            if isinstance(v, dict):
                locs_map[normalize_location_code(k)] = v
    elif isinstance(raw_locs_obj, list):
        for idx, item in enumerate(raw_locs_obj, 1):
            if isinstance(item, dict):
                code = normalize_location_code(item.get("location_code") or item.get("code") or item.get("id") or f"BO-{idx}")
                locs_map[code] = item

    # Hỗ trợ nhập các tập phim (`episodes` chứa `scenes`) hoặc danh sách phẳng `scenes`/`beats`/`shots`
    flat_scenes: list[dict[str, Any]] = []
    episodes_list = document.get("episodes")
    if isinstance(episodes_list, list):
        for ep_idx, ep in enumerate(episodes_list, 1):
            if not isinstance(ep, dict):
                continue
            ep_id = nfc(ep.get("episode_id") or ep.get("id") or f"EP{ep_idx:02d}")
            ep_title = nfc(ep.get("title") or ep_id)
            ep_scenes = ep.get("scenes") or ep.get("beats") or ep.get("shots")
            if isinstance(ep_scenes, list) and ep_scenes:
                for sc in ep_scenes:
                    if isinstance(sc, dict):
                        copied = dict(sc)
                        copied.setdefault("episode_id", ep_id)
                        copied.setdefault("episode_title", ep_title)
                        flat_scenes.append(copied)
            else:
                # Cho phép mỗi mục trong `episodes` tự đại diện một cảnh/nhịp kiểm tra bối cảnh
                copied = dict(ep)
                copied.setdefault("episode_id", ep_id)
                copied.setdefault("episode_title", ep_title)
                flat_scenes.append(copied)

    for key in ("scenes", "beats", "shots"):
        arr = document.get(key)
        if isinstance(arr, list):
            for sc in arr:
                if isinstance(sc, dict):
                    copied = dict(sc)
                    copied.setdefault("episode_id", nfc(copied.get("episode_id") or "EP01"))
                    flat_scenes.append(copied)

    # Nếu không có `locations` riêng (ví dụ file storyboard như sample_k4_storyboard.json),
    # tự động thu thập mã `BO-*` từ `scenes` để dựng từ điển theo preset Studio.
    used_preset_fallback = not bool(locs_map)
    if used_preset_fallback:
        discovered: list[str] = []
        for sc in flat_scenes:
            code = normalize_location_code(sc.get("setting") or sc.get("location_code") or "BO-1")
            if code not in discovered:
                discovered.append(code)
        if not discovered:
            discovered = ["BO-1"]
        for code in discovered:
            preset = DEFAULT_LOCATION_PRESETS.get(code) or DEFAULT_LOCATION_PRESETS["BO-1"]
            locs_map[code] = {**preset, "location_code": code}

    return document, locs_map, flat_scenes, used_preset_fallback


def _is_multi_person_dialogue_scene(scene: dict[str, Any], ingredient_ids: Sequence[str], texts: Sequence[str]) -> tuple[bool, int]:
    """Xác định cảnh thoại nhiều người (2+ nhân vật tham gia hoặc 2+ người đối đáp)."""
    char_codes: set[str] = set()
    for ing in ingredient_ids:
        if ing.upper().startswith("CH-"):
            char_codes.add(ing.upper())

    for field_name in ("participants", "characters", "cast", "refs"):
        val = scene.get(field_name)
        if isinstance(val, list):
            for x in val:
                tok = _extract_raw_token(str(x.get("id") if isinstance(x, dict) else x)).upper()
                if tok.startswith("CH-"):
                    char_codes.add(tok)
        elif isinstance(val, dict):
            for k in val:
                if str(k).upper().startswith("CH-"):
                    char_codes.add(str(k).upper())

    for pos_key in ("start_positions", "end_positions"):
        pos = scene.get(pos_key)
        if isinstance(pos, dict):
            for k in pos:
                if str(k).upper().startswith("CH-"):
                    char_codes.add(str(k).upper())

    dialogue = scene.get("dialogue")
    speakers: set[str] = set()
    has_dialogue_lines = False
    if isinstance(dialogue, list) and dialogue:
        has_dialogue_lines = True
        for d in dialogue:
            if isinstance(d, dict) and d.get("speaker"):
                speakers.add(nfc(d["speaker"]).upper())
    elif isinstance(dialogue, str) and nfc(dialogue):
        has_dialogue_lines = True
    elif nfc(scene.get("line")):
        has_dialogue_lines = True

    if scene.get("speaker"):
        speakers.add(nfc(scene["speaker"]).upper())
    if scene.get("listener"):
        speakers.add(nfc(scene["listener"]).upper())

    for txt in texts:
        for m in RE_CHAR_CODE.finditer(nfc(txt)):
            char_codes.add(m.group(1).upper())

    all_people = char_codes | speakers
    speech_mode = comparable(scene.get("speech_mode") or "")
    explicit_silent = (
        isinstance(dialogue, list)
        and len(dialogue) == 0
        and not bool(scene.get("is_dialogue"))
        and not nfc(scene.get("line"))
        and speech_mode != "dialogue"
    )
    has_dialogue_context = (not explicit_silent) and (
        has_dialogue_lines
        or bool(scene.get("is_dialogue"))
        or speech_mode == "dialogue"
        or len(speakers) >= 2
        or bool(re.search(r"(?<!\w)(?:đối\s+thoại|hội\s+thoại|nói\s+chuyện|trò\s+chuyện|tranh\s+luận)(?!\w)", " ".join(texts), re.I | re.U))
    )
    # Trong phim thoại nhiều người: >= 2 nhân vật và có ngữ cảnh thoại
    is_multi = len(all_people) >= 2 and has_dialogue_context
    return is_multi, len(all_people)


def _audit_episode_against_bible(
    scene: dict[str, Any],
    loc: LocationRecord,
    episode_id: str,
    scene_id: str,
    issues: list[dict[str, Any]],
) -> list[str]:
    """Kiểm tra xung đột hướng cửa sổ, màu tường, vị trí sofa và Kelvin giữa tập này với Từ Điển."""
    conflicts: list[str] = []
    if bool(scene.get("renovation_motivated")):
        return conflicts

    # 1. Xung đột hướng cửa sổ
    ov_win = nfc(scene.get("window_direction") or scene.get("window_override") or scene.get("window_detail"))
    ov_win_dir = extract_direction_token(ov_win)
    if ov_win_dir and loc.window_direction and ov_win_dir != loc.window_direction:
        conflicts.append("EPISODE_WINDOW_DIRECTION_CONFLICT")
        issues.append({
            "severity": "error",
            "code": "EPISODE_WINDOW_DIRECTION_CONFLICT",
            "episode_id": episode_id,
            "scene_id": scene_id,
            "location_code": loc.code,
            "message": (
                f"[{episode_id}/{scene_id}] Bối cảnh {loc.code} đổi hướng cửa sổ "
                f"từ '{loc.window_direction}' sang '{ov_win_dir}' trái phép."
            ),
        })

    # 2. Xung đột màu tường
    ov_wall = nfc(scene.get("wall_color") or scene.get("wall_override"))
    if ov_wall and loc.wall_color and _wall_color_conflict(loc.wall_color, ov_wall):
        conflicts.append("EPISODE_WALL_COLOR_CONFLICT")
        issues.append({
            "severity": "error",
            "code": "EPISODE_WALL_COLOR_CONFLICT",
            "episode_id": episode_id,
            "scene_id": scene_id,
            "location_code": loc.code,
            "message": (
                f"[{episode_id}/{scene_id}] Bối cảnh {loc.code} trôi màu tường "
                f"('{loc.wall_color}' -> '{ov_wall}')."
            ),
        })

    # 3. Xung đột vị trí sofa
    ov_sofa = nfc(scene.get("sofa_position") or scene.get("sofa_override"))
    if ov_sofa and loc.sofa_position and _sofa_placement_conflict(loc.sofa_position, ov_sofa):
        conflicts.append("EPISODE_SOFA_POSITION_CONFLICT")
        issues.append({
            "severity": "error",
            "code": "EPISODE_SOFA_POSITION_CONFLICT",
            "episode_id": episode_id,
            "scene_id": scene_id,
            "location_code": loc.code,
            "message": (
                f"[{episode_id}/{scene_id}] Bối cảnh {loc.code} xê dịch vị trí sofa "
                f"('{loc.sofa_position}' -> '{ov_sofa}')."
            ),
        })

    # 4. Nhảy Kelvin vượt ngưỡng 800K
    ov_kelvin = extract_kelvin(scene.get("color_temp_kelvin") or scene.get("kelvin"))
    if ov_kelvin is not None and loc.color_temp_kelvin is not None:
        diff = abs(ov_kelvin - loc.color_temp_kelvin)
        if diff > DEFAULT_MAX_KELVIN_JUMP and not bool(scene.get("motivated_light_change")):
            conflicts.append("EPISODE_KELVIN_DRIFT")
            issues.append({
                "severity": "error",
                "code": "EPISODE_KELVIN_DRIFT",
                "episode_id": episode_id,
                "scene_id": scene_id,
                "location_code": loc.code,
                "message": (
                    f"[{episode_id}/{scene_id}] Bối cảnh {loc.code} nhảy nhiệt độ màu "
                    f"{loc.color_temp_kelvin}K -> {ov_kelvin}K (lệch {diff}K > {DEFAULT_MAX_KELVIN_JUMP}K)."
                ),
            })

    return conflicts


def build_location_and_prop_bible(
    document: Any,
    brand_override: str | None = None,
    date_yymmdd: str = "261128",
    title_vi_override: str | None = None,
) -> dict[str, Any]:
    """Biên dịch Từ Điển Bối Cảnh & Bày Trí Nội Thất Cố Định Xuyên Nhiều Tập V27."""
    meta, raw_locs_map, flat_scenes, used_preset_fallback = _collect_locations_and_episodes(document)
    brand = _resolve_brand(meta, brand_override)
    title_vi = nfc(title_vi_override or meta.get("title") or meta.get("title_vi") or "bối cảnh phim nhiều tập")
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

    # Xây dựng các bản ghi Location Bible chuẩn hóa
    bible_records: dict[str, LocationRecord] = {}
    for code, spec in raw_locs_map.items():
        rec = _build_single_location_record(
            raw_code=code,
            raw_spec=spec,
            brand=brand,
            use_preset_fallback=used_preset_fallback or bool(spec.get("use_preset_defaults")),
            issues=issues,
        )
        bible_records[rec.code] = rec

    brand_profile = BRAND_LOCATION_PROFILES[brand]
    default_refs = meta.get("refs") if isinstance(meta.get("refs"), list) else []

    # Nếu cảnh tham chiếu một mã BO-* chưa khai báo trong locations -> tự nạp từ preset hoặc tạo bản ghi cảnh báo
    compiled_scenes: list[dict[str, Any]] = []
    episodes_seen: set[str] = set()
    multi_dialogue_locked_count = 0

    for idx, scene in enumerate(flat_scenes):
        ep_id = nfc(scene.get("episode_id") or "EP01")
        episodes_seen.add(ep_id)
        scene_id = nfc(scene.get("id") or scene.get("scene_id") or f"{ep_id}_S{idx + 1:02d}")
        loc_code = normalize_location_code(scene.get("setting") or scene.get("location_code") or next(iter(bible_records)))

        if loc_code not in bible_records:
            preset = DEFAULT_LOCATION_PRESETS.get(loc_code) or DEFAULT_LOCATION_PRESETS["BO-1"]
            bible_records[loc_code] = _build_single_location_record(
                raw_code=loc_code,
                raw_spec={**preset, "location_code": loc_code},
                brand=brand,
                use_preset_fallback=True,
                issues=issues,
            )
        loc = bible_records[loc_code]

        raw_mode = comparable(scene.get("videoMode") or scene.get("video_mode") or "reference")
        if raw_mode in {"frames", "frame", "khung hình", "start_end"}:
            issues.append({
                "severity": "warning",
                "code": "FORCED_REFERENCE_MODE",
                "episode_id": ep_id,
                "scene_id": scene_id,
                "message": "Đã chuyển cưỡng bức từ chế độ Khung hình sang Thành phần (`videoMode: reference`).",
            })

        raw_space = nfc(scene.get("CHỐT KHÔNG GIAN & VỊ TRÍ") or scene.get("space_lock"))
        raw_action = nfc(scene.get("BẮT ĐẦU PROMPT") or scene.get("action") or scene.get("prompt"))
        raw_image = nfc(scene.get("IMAGE XUẤT HIỆN"))
        dialogue = scene.get("dialogue")

        # Hỗ trợ episode_overrides hoặc trường trực tiếp trên cảnh để đối chiếu rắc-co xuyên tập
        conflicts = _audit_episode_against_bible(scene, loc, ep_id, scene_id, issues)

        raw_refs = scene.get("refs") if isinstance(scene.get("refs"), list) else default_refs
        if not raw_refs:
            raw_refs = [loc.code]
        raw_ing = scene.get("ingredients") if isinstance(scene.get("ingredients"), list) else []
        ing_info = analyze_refs_and_ingredients(
            raw_refs=raw_refs,
            raw_ingredients=raw_ing,
            extra_texts=(raw_action, raw_space, raw_image),
        )
        has_sku_ref = bool(ing_info["has_sku_ref"])

        if ing_info["suspicious_non_cutout_refs"]:
            issues.append({
                "severity": "error",
                "code": "NON_CUTOUT_PRODUCT_REF",
                "episode_id": ep_id,
                "scene_id": scene_id,
                "message": (
                    f"[{ep_id}/{scene_id}] Từ chối ảnh sản phẩm chưa tách nền chuẩn SP_*_CUTOUT.png: "
                    f"{ing_info['suspicious_non_cutout_refs']}. Bắt buộc khóa '{EMPTY_TABLE_CORE_PHRASE}'."
                ),
            })

        is_multi_dialogue, participant_count = _is_multi_person_dialogue_scene(
            scene, ing_info["ingredient_ids"], (raw_action, raw_space, raw_image)
        )

        # Kiểm định & quét packshot giả khi không có SKU_REF
        packshot_hits: list[str] = []
        if not has_sku_ref:
            for part in (raw_action, raw_space):
                packshot_hits.extend(detect_packshot_terms(part))
            packshot_hits = sorted(set(packshot_hits))
            if packshot_hits:
                raw_action, _ = scrub_packshot_terms(raw_action)
                raw_space, _ = scrub_packshot_terms(raw_space)

        # Kiểm định & quét từ cấm AVPM
        avpm_hits: list[str] = []
        if brand == "AVPM":
            for part in (raw_action, raw_space, raw_image):
                avpm_hits.extend(detect_avpm_blocked_terms(part))
            avpm_hits = sorted(set(avpm_hits))
            if avpm_hits:
                raw_action, _ = scrub_avpm_blocked_terms(raw_action)
                raw_space, _ = scrub_avpm_blocked_terms(raw_space)
                raw_image, _ = scrub_avpm_blocked_terms(raw_image)
                issues.append({
                    "severity": "error",
                    "code": "AVPM_FORBIDDEN_BLING",
                    "episode_id": ep_id,
                    "scene_id": scene_id,
                    "message": f"[{ep_id}/{scene_id}] AVPM cấm tuyệt đối Bling/Sparkles/Nha Trang (đã quét: {avpm_hits}).",
                })

        # Kiểm 5 vùng đen cấm 9:16 nếu cảnh có overlays
        raw_overlays = scene.get("overlays") if isinstance(scene.get("overlays"), list) else []
        sc_sz_violations = check_9x16_safe_zone_boxes(raw_overlays)
        for v in sc_sz_violations:
            issues.append({
                "severity": "error",
                "code": "SAFE_ZONE_9X16_VIOLATION",
                "episode_id": ep_id,
                "scene_id": scene_id,
                "message": f"[{ep_id}/{scene_id}] Vùng '{v['label']}' vi phạm 5 Vùng Đen Cấm 9:16: {'; '.join(v['reasons'])}",
            })

        empty_table_locked = not has_sku_ref
        if is_multi_dialogue and empty_table_locked:
            multi_dialogue_locked_count += 1

        duration_sec, syllables = calc_optimal_flow_seconds(dialogue, scene.get("action_seconds", 1.5))
        mentions_str = " ".join(ing_info["ingredient_mentions"]) or f"@[node:{loc.code}]"

        if has_sku_ref:
            prop_table_line = (
                f"[PRODUCT LOCK]: Đính kèm đúng ảnh sản phẩm thật {', '.join(ing_info['sku_refs'])}; "
                "giữ nguyên 100% bao bì, không thêm đồ vật lạ khác trên bàn."
            )
        elif is_multi_dialogue:
            prop_table_line = (
                f"[KHÓA BÀN THOẠI NHIỀU NGƯỜI — {EMPTY_TABLE_LOCK_FULL}]: "
                f"Cảnh thoại {participant_count} người không đính kèm SKU_REF, bắt buộc giữ {PACKSHOT_LOCK}."
            )
        else:
            prop_table_line = f"[EMPTY-TABLE LOCK]: {EMPTY_TABLE_LOCK_FULL}"

        def _render_scene_prompt(ratio: str) -> str:
            if ratio == "9:16":
                sb = loc.safe_zone_9x16
                frame_txt = (
                    f"Khung dọc 9:16 (1080x1920). Đặt cụm nhân vật & bàn trong vùng trắng an toàn "
                    f"X={sb['dialogue_actors_safe_box']['x1']}..{sb['dialogue_actors_safe_box']['x2']}, "
                    f"Y={sb['dialogue_actors_safe_box']['y1']}..{sb['subtitle_safe_box']['y2']} "
                    "(tránh cột nút phải-dưới X>884 và vùng đáy Y>1545)."
                )
            else:
                frame_txt = (
                    "Khung ngang 16:9 (1920x1080, xuất vào thư mục Ngang\\). Khai thác trọn chiều rộng bối cảnh "
                    "thấy rõ hướng cửa sổ, màu tường, vị trí sofa và bàn trung tâm."
                )

            dialogue_txt = ""
            if isinstance(dialogue, list) and dialogue:
                lines = [
                    f"- {nfc(d.get('speaker'))}: “{nfc(d.get('text') or d.get('line'))}”"
                    for d in dialogue
                    if isinstance(d, dict) and nfc(d.get("text") or d.get("line"))
                ]
                if lines:
                    dialogue_txt = "THOẠI:\n" + "\n".join(lines)

            parts = [
                f"Tạo video {duration_sec} giây, photorealistic live-action, tỷ lệ {ratio} (Tập {ep_id} — Cảnh {scene_id}).",
                f"[STYLE LOCK]: {brand_profile['style']}",
                f"[REFERENCE INGREDIENTS]: {mentions_str} | {raw_image or ', '.join(ing_info['ingredient_ids'])} | videoMode=reference.",
                loc.master_lock_block_vi,
                prop_table_line,
                f"[CHỐT KHÔNG GIAN & CAMERA]: {frame_txt} {raw_space or ''}".strip(),
                f"[DIỄN BIẾN]: {raw_action or 'Diễn xuất tự nhiên, giữ nguyên vị trí nội thất và đạo cụ cố định.'}",
            ]
            if dialogue_txt:
                parts.append(dialogue_txt)
            parts.append(f"[NEGATIVE LOCK]: {brand_profile['negative']}")
            return "\n".join(parts)

        compiled_scenes.append({
            "episode_id": ep_id,
            "scene_id": scene_id,
            "location_code": loc.code,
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
            "ingredient_mentions": ing_info["ingredient_mentions"],
            "has_sku_ref": has_sku_ref,
            "is_multi_person_dialogue": is_multi_dialogue,
            "participant_count": participant_count,
            "empty_table_locked": empty_table_locked,
            "locked_empty_table_phrase": EMPTY_TABLE_CORE_PHRASE if empty_table_locked else "",
            "prompts": {
                "9:16": {
                    "ratio": "9:16",
                    "resolution": "1080x1920",
                    "target_subdir": delivery["vertical_9x16"]["target_subdir"],
                    "output_filename": delivery["vertical_9x16"]["filename"],
                    "prompt": _render_scene_prompt("9:16"),
                },
                "16:9": {
                    "ratio": "16:9",
                    "resolution": "1920x1080",
                    "target_subdir": delivery["horizontal_16x9"]["target_subdir"],
                    "output_filename": delivery["horizontal_16x9"]["filename"],
                    "prompt": _render_scene_prompt("16:9"),
                },
            },
            "audit": {
                "episode_continuity_conflicts": conflicts,
                "packshot_terms_flagged": packshot_hits,
                "avpm_blocked_terms_flagged": avpm_hits,
                "safe_zone_9x16_violations": sc_sz_violations,
                "duplicates_removed": ing_info["duplicates_removed"],
                "dropped_excess_ingredients": ing_info["dropped_excess_ingredients"],
            },
        })

    # Kiểm định bất biến chéo tập trong `episode_overrides` nếu khai báo trực tiếp trên từng location
    for code, spec in raw_locs_map.items():
        norm_code = normalize_location_code(spec.get("location_code") or spec.get("code") or spec.get("id") or code)
        loc = bible_records[norm_code]
        overrides = spec.get("episode_overrides") or spec.get("episodes")
        if isinstance(overrides, list):
            for ov_idx, ov in enumerate(overrides, 1):
                if isinstance(ov, dict):
                    ep_lbl = nfc(ov.get("episode_id") or ov.get("id") or f"EP{ov_idx:02d}")
                    episodes_seen.add(ep_lbl)
                    _audit_episode_against_bible(ov, loc, ep_lbl, f"{ep_lbl}_OVERRIDE", issues)

    bible_dict: dict[str, Any] = {}
    for code, loc in bible_records.items():
        bible_dict[code] = {
            "location_code": loc.code,
            "name_vi": loc.name_vi,
            "room_type": loc.room_type,
            "has_sofa": loc.has_sofa,
            "window_direction": loc.window_direction,
            "window_direction_vi": DIRECTION_LABELS_VI.get(loc.window_direction, ""),
            "window_detail": loc.window_detail,
            "curtain_state": loc.curtain_state,
            "wall_color": loc.wall_color,
            "floor_material": loc.floor_material,
            "sofa_position": loc.sofa_position,
            "table_position": loc.table_position,
            "door_position": loc.door_position,
            "camera_axis_default": loc.camera_axis_default,
            "color_temp_kelvin": loc.color_temp_kelvin,
            "fixed_props": loc.fixed_props,
            "forbidden_props": loc.forbidden_props,
            "multi_person_dialogue_empty_table_lock": EMPTY_TABLE_LOCK_FULL,
            "locked_empty_table_phrase": EMPTY_TABLE_CORE_PHRASE,
            "brand_style_lock": brand_profile["style"],
            "brand_negative_lock": brand_profile["negative"],
            "safe_zone_9x16": loc.safe_zone_9x16,
            "master_lock_block_vi": loc.master_lock_block_vi,
            "audit": {
                "missing_anchors": loc.missing_anchors,
                "packshot_scrubbed_props": loc.packshot_scrubbed_props,
                "avpm_scrubbed_terms": loc.avpm_scrubbed_terms,
            },
        }

    error_count = sum(1 for i in issues if i["severity"] == "error")
    warning_count = sum(1 for i in issues if i["severity"] == "warning")
    return {
        "schema": "phim-ai-flow-prompt/v27-multi-episode-location-prop-bible",
        "tool": TOOL_NAME,
        "version": TOOL_VERSION,
        "brand": brand,
        "title": title_vi,
        "delivery": delivery,
        "location_bible": bible_dict,
        "episode_scenes": compiled_scenes,
        "summary": {
            "total_locations": len(bible_dict),
            "total_episodes": len(episodes_seen),
            "total_scenes": len(compiled_scenes),
            "multi_person_dialogue_scenes_locked": multi_dialogue_locked_count,
            "empty_table_phrase_locked": EMPTY_TABLE_CORE_PHRASE,
            "error_count": error_count,
            "warning_count": warning_count,
            "passed": error_count == 0,
        },
        "issues": issues,
    }


# ═══════════════════════════════════════════════════════════════════════
# 6. BỘ KIỂM THỬ TỰ ĐỘNG (--self-test: 18 CA CHUẨN V27)
# ═══════════════════════════════════════════════════════════════════════


def run_self_test() -> int:
    """Chạy 18 ca kiểm thử thực tế cho Từ Điển Bối Cảnh & Nội Thất Xuyên Nhiều Tập V27."""
    checks: list[tuple[str, bool, str]] = []

    def check(name: str, condition: bool, detail: str = "") -> None:
        checks.append((name, bool(condition), detail))

    base_loc_bo1 = {
        "location_code": "BO-1",
        "name_vi": "Phòng khách nhà mẹ chồng",
        "window_direction": "left",
        "window_detail": "Cửa sổ gỗ 2 cánh ở tường bên trái khung hình, ánh sáng sớm hắt từ trái sang.",
        "wall_color": "Sơn lì kem ấm (#F3ECE1)",
        "floor_material": "Gạch giả gỗ nâu ấm",
        "sofa_position": "Sofa vải be tựa sát tường bên trái ngay dưới cửa sổ, quay mặt sang phải.",
        "table_position": "Bàn trà gỗ sồi đặt giữa phòng trước sofa.",
        "door_position": "Cửa ra vào gỗ nâu ở tường hậu cảnh bên phải.",
        "color_temp_kelvin": 3400,
        "fixed_props": ["Đèn bàn chao vải ấm cạnh mép ghế trái"],
    }

    # T01: Khóa chuẩn cửa sổ, màu tường, vị trí sofa và câu khóa mặt bàn trống trong Location Bible
    r01 = build_location_and_prop_bible({
        "title": "Bối cảnh phòng khách",
        "brand": "K4",
        "locations": [base_loc_bo1],
    })
    b01 = r01["location_bible"]["BO-1"]
    check(
        "T01: Khóa hướng cửa sổ, màu tường, vị trí sofa và câu 'mặt bàn trống gọn gàng'",
        r01["summary"]["passed"]
        and b01["window_direction"] == "left"
        and "kem ấm" in b01["wall_color"].casefold()
        and "tường bên trái" in b01["sofa_position"].casefold()
        and EMPTY_TABLE_CORE_PHRASE in b01["master_lock_block_vi"],
        str(b01),
    )

    # T02: Nhất quán xuyên nhiều tập EP01 -> EP02 -> EP03 cùng BO-1
    r02 = build_location_and_prop_bible({
        "title": "Drama nhiều tập",
        "brand": "K4",
        "locations": [base_loc_bo1],
        "episodes": [
            {
                "episode_id": "EP01",
                "scenes": [{
                    "id": "S01", "setting": "BO-1", "refs": ["CH-MC", "CH-CD", "BO-1"],
                    "dialogue": [{"speaker": "CH-MC", "text": "Con ngồi xuống đây mẹ nói chuyện."}],
                }],
            },
            {
                "episode_id": "EP02",
                "scenes": [{
                    "id": "S01", "setting": "BO-1", "refs": ["CH-MC", "CH-CD", "BO-1"],
                    "dialogue": [{"speaker": "CH-CD", "text": "Dạ hôm nay con về sớm ăn cơm với mẹ."}],
                }],
            },
            {
                "episode_id": "EP03",
                "scenes": [{
                    "id": "S01", "setting": "BO-1", "refs": ["CH-MC", "CH-CTR", "BO-1"],
                    "dialogue": [{"speaker": "CH-CTR", "text": "Mẹ bình tĩnh nghe vợ con giải thích đã."}],
                }],
            },
        ],
    })
    check(
        "T02: Giữ khóa bối cảnh đồng nhất xuyên 3 tập EP01–EP03 & khóa bàn trống tất cả cảnh thoại nhiều người",
        r02["summary"]["passed"]
        and r02["summary"]["total_episodes"] == 3
        and r02["summary"]["multi_person_dialogue_scenes_locked"] == 3
        and all(EMPTY_TABLE_CORE_PHRASE in sc["prompts"]["9:16"]["prompt"] for sc in r02["episode_scenes"]),
        str(r02["summary"]),
    )

    # T03: Bắt lỗi thiếu neo bắt buộc (window_direction, wall_color, sofa_position)
    r03 = build_location_and_prop_bible({
        "brand": "K4",
        "locations": [{"location_code": "BO-TEST", "name_vi": "Phòng thiếu neo"}],
    })
    codes03 = {i["code"] for i in r03["issues"]}
    check(
        "T03: Bắt lỗi thiếu hướng cửa sổ, thiếu màu tường & thiếu vị trí sofa",
        {"MISSING_WINDOW_DIRECTION", "MISSING_WALL_COLOR", "MISSING_SOFA_POSITION"} <= codes03,
        str(codes03),
    )

    # T04: Bắt lỗi xung đột xuyên tập (lật hướng cửa sổ, trôi màu tường, dời sofa, nhảy Kelvin)
    r04 = build_location_and_prop_bible({
        "brand": "K4",
        "locations": [base_loc_bo1],
        "episodes": [
            {
                "episode_id": "EP02",
                "scenes": [{
                    "id": "E2_S01",
                    "setting": "BO-1",
                    "window_direction": "right",
                    "wall_color": "Tường xanh dương đậm #112244",
                    "sofa_position": "Sofa da đặt tựa tường bên phải",
                    "color_temp_kelvin": 6500,
                    "refs": ["CH-MC", "CH-CD", "BO-1"],
                }],
            }
        ],
    })
    codes04 = {i["code"] for i in r04["issues"]}
    check(
        "T04: Bắt trọn 4 xung đột xuyên tập (cửa sổ, màu tường, vị trí sofa, nhảy Kelvin)",
        {
            "EPISODE_WINDOW_DIRECTION_CONFLICT",
            "EPISODE_WALL_COLOR_CONFLICT",
            "EPISODE_SOFA_POSITION_CONFLICT",
            "EPISODE_KELVIN_DRIFT",
        } <= codes04,
        str(codes04),
    )

    # T05: Cho phép thay đổi khi có lý do cải tạo (`renovation_motivated: true`) & đổi đèn hợp lệ
    r05 = build_location_and_prop_bible({
        "brand": "K4",
        "locations": [base_loc_bo1],
        "episodes": [{
            "episode_id": "EP10",
            "scenes": [{
                "id": "E10_S01", "setting": "BO-1",
                "renovation_motivated": True,
                "window_direction": "right",
                "wall_color": "Tường xanh pastel mới sơn",
                "refs": ["CH-MC", "CH-CD", "BO-1"],
            }],
        }],
    })
    check(
        "T05: Cho phép đổi nội thất khi đánh dấu `renovation_motivated=true`",
        r05["summary"]["passed"],
        str(r05["issues"]),
    )

    # T06: Cảnh thoại nhiều người không có SKU_REF tự động quét sạch hộp giả & nhúng "mặt bàn trống gọn gàng"
    r06 = build_location_and_prop_bible({
        "brand": "K4",
        "locations": [base_loc_bo1],
        "scenes": [{
            "id": "D_MULTI",
            "setting": "BO-1",
            "refs": ["CH-MC", "CH-CD", "BO-1"],
            "action": "CH-MC và CH-CD ngồi đối thoại, trên bàn đặt hộp trà và túi quà.",
            "dialogue": [
                {"speaker": "CH-MC", "text": "Chuyện này con tính sao?"},
                {"speaker": "CH-CD", "text": "Dạ để con thưa chuyện với mẹ."},
            ],
        }],
    })
    sc06 = r06["episode_scenes"][0]
    p06 = sc06["prompts"]["9:16"]["prompt"]
    action_line_06 = next((ln for ln in p06.splitlines() if ln.startswith("[DIỄN BIẾN]:")), "")
    check(
        "T06: Cảnh thoại nhiều người không SKU_REF tự quét 'hộp trà'/'túi quà' & khóa 'mặt bàn trống gọn gàng'",
        sc06["is_multi_person_dialogue"] is True
        and sc06["empty_table_locked"] is True
        and "hộp trà" in sc06["audit"]["packshot_terms_flagged"]
        and "túi quà" in sc06["audit"]["packshot_terms_flagged"]
        and "hộp trà" not in action_line_06
        and "túi quà" not in action_line_06
        and EMPTY_TABLE_CORE_PHRASE in p06,
        f"action_line={action_line_06}, audit={sc06['audit']}",
    )

    # T07: Không cắt nhầm từ tiếng Việt sạch ('lọc nước', 'hợp đồng', 'gói gọn')
    r07 = build_location_and_prop_bible({
        "brand": "K4",
        "locations": [base_loc_bo1],
        "scenes": [{
            "id": "CLEAN_VI",
            "setting": "BO-1",
            "refs": ["CH-MC", "CH-CD", "BO-1"],
            "action": "CH-CD đặt bình lọc nước sạch gọn góc bếp và đọc bản hợp đồng ngay ngắn.",
            "dialogue": [{"speaker": "CH-MC", "text": "Cứ làm đúng hợp đồng là được."}],
        }],
    })
    p07 = r07["episode_scenes"][0]["prompts"]["9:16"]["prompt"]
    check(
        "T07: Bảo toàn từ tiếng Việt sạch ('lọc nước', 'hợp đồng') không bắt nhầm packshot",
        r07["episode_scenes"][0]["audit"]["packshot_terms_flagged"] == []
        and "lọc nước" in p07
        and "hợp đồng" in p07,
        str(r07["episode_scenes"][0]["audit"]),
    )

    # T08: Chấp nhận ảnh sản phẩm thật SP_*_CUTOUT.png & từ chối ảnh giả box.png
    r08 = build_location_and_prop_bible({
        "brand": "HTPM",
        "locations": [{**DEFAULT_LOCATION_PRESETS["BO-HTPM"]}],
        "scenes": [
            {
                "id": "SKU_OK", "setting": "BO-HTPM",
                "refs": ["CH-CTH", "CH-CD", "SP_LTPLUS_CUTOUT.png"],
                "dialogue": [{"speaker": "CH-CTH", "text": "Đây là dòng sản phẩm mới."}],
            },
            {
                "id": "SKU_FAKE", "setting": "BO-HTPM",
                "refs": ["CH-CTH", "CH-CD", "box.png"],
                "dialogue": [{"speaker": "CH-CTH", "text": "Mình cùng xem qua nhé."}],
            },
        ],
    })
    check(
        "T08: Chấp nhận SP_LTPLUS_CUTOUT.png ([PRODUCT LOCK]) & bắt lỗi box.png (NON_CUTOUT_PRODUCT_REF)",
        r08["episode_scenes"][0]["has_sku_ref"] is True
        and "[PRODUCT LOCK]" in r08["episode_scenes"][0]["prompts"]["9:16"]["prompt"]
        and r08["episode_scenes"][1]["empty_table_locked"] is True
        and EMPTY_TABLE_CORE_PHRASE in r08["episode_scenes"][1]["prompts"]["9:16"]["prompt"]
        and any(i["code"] == "NON_CUTOUT_PRODUCT_REF" and i["scene_id"] == "SKU_FAKE" for i in r08["issues"]),
        str(r08["issues"]),
    )

    # T09: Khử trùng @[node:...], kẹp <= 3 Ingredients & ép videoMode=reference
    r09 = build_location_and_prop_bible({
        "brand": "K4",
        "locations": [base_loc_bo1],
        "scenes": [{
            "id": "ING_3", "setting": "BO-1", "videoMode": "frames",
            "refs": ["CH-MC", "ch-mc", "@[node:CH-CD]", "BO-1", "PR-1", "SP_X_CUTOUT.png"],
        }],
    })
    sc09 = r09["episode_scenes"][0]
    check(
        "T09: Khử trùng @mention, kẹp tối đa 3 Ingredients (ưu tiên SKU_REF) & ép videoMode=reference",
        sc09["videoMode"] == "reference"
        and len(sc09["ingredients"]) == 3
        and "SP_X_CUTOUT" in sc09["ingredients"]
        and len(sc09["audit"]["duplicates_removed"]) >= 1
        and len(sc09["audit"]["dropped_excess_ingredients"]) >= 2,
        str(sc09["audit"]),
    )

    # T10: Khóa 0% Bling / Sparkles / kim tuyến / Nha Trang cho AVPM trên cả Location lẫn Scene
    r10 = build_location_and_prop_bible({
        "brand": "AVPM",
        "locations": [{
            **DEFAULT_LOCATION_PRESETS["BO-AVPM"],
            "wall_color": "Tường trắng ánh nhũ lấp lánh tại Nha Trang",
            "fixed_props": ["Đèn chùm Bling-Bling kim tuyến sparkles"],
        }],
        "scenes": [{
            "id": "AV1", "setting": "BO-AVPM",
            "refs": ["CH-CH", "CH-2", "BO-AVPM"],
            "action": "Ánh sáng lấp lánh Bling-Bling ở Nha Trang.",
        }],
    })
    loc10_p = r10["location_bible"]["BO-AVPM"]["master_lock_block_vi"].casefold()
    sc10_p = r10["episode_scenes"][0]["prompts"]["9:16"]["prompt"].casefold()
    check(
        "T10: AVPM bắt & quét sạch Bling/Sparkles/kim tuyến/Nha Trang ở cả từ điển bối cảnh lẫn cảnh quay",
        any(i["code"] == "AVPM_FORBIDDEN_BLING" for i in r10["issues"])
        and "sparkles" not in loc10_p
        and "nha trang" not in loc10_p
        and "bling-bling" not in sc10_p
        and "0% hiệu ứng hạt sáng" in sc10_p,
        str(r10["issues"]),
    )

    # T11: Khác biệt hồ sơ phong cách theo thương hiệu (HTPM vs AVPM vs K4)
    r11_htpm = build_location_and_prop_bible({"locations": [{**DEFAULT_LOCATION_PRESETS["BO-HTPM"]}]}, brand_override="HTPM")
    r11_avpm = build_location_and_prop_bible({"locations": [{**DEFAULT_LOCATION_PRESETS["BO-AVPM"]}]}, brand_override="AVPM")
    check(
        "T11: Khóa đúng DNA thương hiệu HTPM vs AVPM",
        r11_htpm["brand"] == "HTPM"
        and r11_avpm["brand"] == "AVPM"
        and "champagne-gold" in r11_htpm["location_bible"]["BO-HTPM"]["brand_style_lock"].casefold()
        and "0% hiệu ứng hạt sáng" in r11_avpm["location_bible"]["BO-AVPM"]["brand_style_lock"].casefold(),
        "brand profile check",
    )

    # T12: Phát hiện & quét đạo cụ hộp giả cài trong `fixed_props` của bối cảnh
    r12 = build_location_and_prop_bible({
        "brand": "K4",
        "locations": [{
            **base_loc_bo1,
            "fixed_props": ["Đèn bàn chao vải ấm", "Hộp thuốc đặt sẵn giữa bàn trà"],
        }],
    })
    check(
        "T12: Bắt & loại bỏ 'Hộp thuốc' lén đưa vào fixed_props khi không có SKU_REF",
        any(i["code"] == "UNAUTHORIZED_TABLE_PROP" for i in r12["issues"])
        and "hộp thuốc" not in " ".join(r12["location_bible"]["BO-1"]["fixed_props"]).casefold(),
        str(r12["location_bible"]["BO-1"]["fixed_props"]),
    )

    # T13: Kiểm 5 Vùng Đen Cấm 9:16 (X=54..884, Y=250..1545) & khung gợi ý an toàn 100%
    r13 = build_location_and_prop_bible({
        "brand": "K4",
        "locations": [{
            **base_loc_bo1,
            "overlays": [
                {"label": "Thẻ Đỉnh", "x1": 100, "y1": 120, "x2": 700, "y2": 400},
                {"label": "Thẻ Nút Phải", "x1": 120, "y1": 900, "x2": 950, "y2": 1400},
            ],
        }],
    })
    sz13 = r13["location_bible"]["BO-1"]["safe_zone_9x16"]
    sz_errs = [i for i in r13["issues"] if i["code"] == "SAFE_ZONE_9X16_VIOLATION"]
    generated_boxes = [
        sz13["window_light_zone"],
        sz13["sofa_anchor_zone"],
        sz13["dialogue_actors_safe_box"],
        sz13["table_surface_safe_box"],
        sz13["subtitle_safe_box"],
    ]
    check(
        "T13: Bắt vi phạm Đỉnh & cột nút Phải-Dưới 9:16; toàn bộ khung gợi ý nằm gọn X=54..884, Y=250..1545",
        len(sz_errs) == 2 and check_9x16_safe_zone_boxes(generated_boxes) == [],
        str(sz_errs),
    )

    # T14: Chuẩn tên <YYMMDD> <Thương hiệu> <tên tiếng Việt> final.mp4 & tách Ngang\ cho 16:9
    r14_bad = build_location_and_prop_bible({
        "title": "Từ điển bối cảnh", "brand": "HTPM",
        "output_filename": "HTPM_BOI_CANH_FINAL.mp4", "horizontal_subdir": "",
        "locations": [{**DEFAULT_LOCATION_PRESETS["BO-HTPM"]}],
    })
    r14_ok = build_location_and_prop_bible({
        "title": "Từ điển bối cảnh", "brand": "HTPM", "date_yymmdd": "261128",
        "locations": [{**DEFAULT_LOCATION_PRESETS["BO-HTPM"]}],
        "scenes": [{"id": "S1", "setting": "BO-HTPM", "refs": ["CH-CTH", "CH-CD"]}],
    })
    p9 = r14_ok["episode_scenes"][0]["prompts"]["9:16"]
    p16 = r14_ok["episode_scenes"][0]["prompts"]["16:9"]
    check(
        "T14: Chuẩn tên YYMMDD tiếng Việt final.mp4 & tách Ngang\\ cho 16:9",
        any(i["code"] == "DELIVERY_NAMING_OR_NGANG_VIOLATION" for i in r14_bad["issues"])
        and p9["output_filename"] == "261128 HTPM Từ điển bối cảnh final.mp4"
        and p9["target_subdir"] == ""
        and p16["target_subdir"] == "Ngang\\",
        f"9x16={p9['output_filename']}, 16x9_dir={p16['target_subdir']}",
    )

    # T15: Chuẩn hóa ngữ nghĩa hướng & màu (không báo giả khi ghi đồng nghĩa, bắt lỗi khi đổi hướng)
    r15_same = build_location_and_prop_bible({
        "brand": "K4",
        "locations": [base_loc_bo1],
        "episodes": [{
            "episode_id": "EP04",
            "scenes": [{
                "id": "S1", "setting": "BO-1",
                "window_direction": "tường trái",
                "wall_color": "màu kem ấm #F3ECE1",
                "sofa_position": "sofa vải be tựa tường bên trái dưới cửa sổ",
            }],
        }],
    })
    check(
        "T15: Đồng nghĩa ngữ nghĩa ('left' == 'tường trái', cùng màu kem ấm) không báo lỗi giả",
        r15_same["summary"]["passed"] is True,
        str(r15_same["issues"]),
    )

    # T16: Chuẩn hóa Unicode NFD -> NFC tiếng Việt trong tên bối cảnh, màu tường & vị trí sofa
    r16 = build_location_and_prop_bible({
        "brand": "K4",
        "locations": [{
            "location_code": "BO-NFD",
            "name_vi": normalize("NFD", "Phòng khách tầng trệt"),
            "window_direction": normalize("NFD", "bên phải"),
            "wall_color": normalize("NFD", "màu kem ấm dịu"),
            "sofa_position": normalize("NFD", "sofa gỗ tựa tường bên phải"),
        }],
    })
    loc_nfd = r16["location_bible"]["BO-NFD"]
    check(
        "T16: Chuẩn hóa Unicode NFD -> NFC toàn bộ từ điển bối cảnh",
        loc_nfd["name_vi"] == "Phòng khách tầng trệt"
        and loc_nfd["window_direction"] == "right"
        and r16["summary"]["passed"],
        str(loc_nfd),
    )

    # T17: Tương thích trực tiếp với examples/sample_k4_storyboard.json
    sample_path = Path(__file__).resolve().parents[1] / "examples" / "sample_k4_storyboard.json"
    sample_ok = True
    if sample_path.is_file():
        s_doc = json.loads(sample_path.read_text(encoding="utf-8-sig"))
        r_sample = build_location_and_prop_bible(s_doc, brand_override="K4")
        sample_ok = (
            r_sample["summary"]["passed"] is True
            and r_sample["summary"]["total_scenes"] == 5
            and r_sample["summary"]["multi_person_dialogue_scenes_locked"] == 3
            and "BO-1" in r_sample["location_bible"]
            and all(sc["empty_table_locked"] and EMPTY_TABLE_CORE_PHRASE in sc["prompts"]["9:16"]["prompt"] for sc in r_sample["episode_scenes"])
        )
    check(
        "T17: Tương thích trọn vẹn sample_k4_storyboard.json & khóa bàn trống cả 5 cảnh",
        sample_ok,
        f"sample_exists={sample_path.is_file()}, sample_ok={sample_ok}",
    )

    # T18: CLI end-to-end (--locations-json, --brand, --out-bible-json, --strict)
    with TemporaryDirectory(prefix="v27-bible-test-") as td:
        tmp = Path(td)
        in_ok = tmp / "locations_ok.json"
        out_ok = tmp / "bible_ok.json"
        write_json_atomic(in_ok, {
            "title": "Từ điển bối cảnh K4",
            "locations": [base_loc_bo1],
            "episodes": [{
                "episode_id": "EP01",
                "scenes": [{"id": "S01", "setting": "BO-1", "refs": ["CH-MC", "CH-CD", "BO-1"], "dialogue": [{"speaker": "CH-MC", "text": "Ngồi xuống đây."}]}],
            }],
        })
        buf1, buf2 = io.StringIO(), io.StringIO()
        with redirect_stdout(buf1), redirect_stderr(buf2):
            rc_ok = main([
                "--locations-json", str(in_ok),
                "--brand", "K4",
                "--out-bible-json", str(out_ok),
                "--strict",
            ])
        loaded = json.loads(out_ok.read_text(encoding="utf-8")) if out_ok.is_file() else {}

        in_fail = tmp / "locations_fail.json"
        write_json_atomic(in_fail, {
            "title": "Xung đột tập phim",
            "locations": [base_loc_bo1],
            "episodes": [{
                "episode_id": "EP02",
                "scenes": [{"id": "S01", "setting": "BO-1", "window_direction": "right"}],
            }],
        })
        buf3, buf4 = io.StringIO(), io.StringIO()
        with redirect_stdout(buf3), redirect_stderr(buf4):
            rc_fail = main([
                "--locations-json", str(in_fail),
                "--brand", "K4",
                "--out-bible-json", str(tmp / "bible_fail.json"),
                "--strict",
            ])

        check(
            "T18: CLI --locations-json + --brand + --out-bible-json + --strict",
            rc_ok == 0
            and loaded.get("summary", {}).get("passed") is True
            and loaded.get("summary", {}).get("empty_table_phrase_locked") == EMPTY_TABLE_CORE_PHRASE
            and rc_fail == 1,
            f"rc_ok={rc_ok}, rc_fail={rc_fail}",
        )

    print("=== V27 Multi-Episode Location & Prop Bible Builder — Self-Test ===")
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
            "Xây dựng Từ Điển Bối Cảnh & Bày Trí Nội Thất Cố Định Xuyên Nhiều Tập Phim AI "
            "(khóa hướng cửa sổ, màu tường, vị trí sofa và 'mặt bàn trống gọn gàng' cho cảnh "
            "thoại nhiều người không có SKU_REF) chuẩn V27."
        ),
    )
    parser.add_argument(
        "--locations-json",
        type=Path,
        help="Đường dẫn tệp JSON bối cảnh / nội thất / tập phim (`locations`, `episodes`, `scenes`).",
    )
    parser.add_argument(
        "--brand",
        type=str.upper,
        choices=list(VALID_BRANDS),
        default=None,
        help="Ghi đè thương hiệu (K4, HTPM, AVPM, GENERAL).",
    )
    parser.add_argument(
        "--out-bible-json",
        type=Path,
        help="Đường dẫn xuất tệp JSON Từ Điển Bối Cảnh & Prompt khóa nội thất V27.",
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
        help="Trả exit 1 nếu thiếu neo bối cảnh, xung đột xuyên tập, Bling AVPM, hộp giả hoặc vi phạm vùng cấm.",
    )
    parser.add_argument(
        "--self-test",
        action="store_true",
        help="Chạy 18 ca kiểm thử chuẩn V27 và in SELF_TEST_OK khi đạt.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    _ensure_utf8_streams()
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.self_test:
        return run_self_test()

    if not args.locations_json:
        parser.error("Cần truyền --locations-json hoặc --self-test.")

    source = args.locations_json.resolve()
    if not source.is_file():
        print(f"LỖI: Không tìm thấy tệp JSON đầu vào: {source}", file=sys.stderr)
        return 2

    try:
        document = json.loads(source.read_text(encoding="utf-8-sig"))
        result = build_location_and_prop_bible(
            document,
            brand_override=args.brand,
            date_yymmdd=args.date_yymmdd,
            title_vi_override=args.title_vi,
        )
        out_path = (args.out_bible_json or source.with_name(f"{source.stem}_location_bible.json")).resolve()
        write_json_atomic(out_path, result)
    except json.JSONDecodeError as exc:
        print(f"LỖI: JSON sai cú pháp dòng {exc.lineno}, cột {exc.colno}: {exc.msg}", file=sys.stderr)
        return 2
    except (OSError, UnicodeError, ValueError) as exc:
        print(f"LỖI: {exc}", file=sys.stderr)
        return 2

    s = result["summary"]
    print(
        f"Từ Điển Bối Cảnh & Nội Thất V27 [{result['brand']}]: "
        f"{s['total_locations']} bối cảnh, {s['total_episodes']} tập, {s['total_scenes']} cảnh "
        f"(khóa bàn trống thoại nhiều người={s['multi_person_dialogue_scenes_locked']}), "
        f"lỗi={s['error_count']} -> {out_path}"
    )
    for issue in result["issues"]:
        print(f"  [{issue['severity'].upper()}] {issue['code']}: {issue['message']}")

    if args.strict and not s["passed"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
