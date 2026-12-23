#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Trình Biên Dịch 6 Khối Khóa, Khử Trùng 3 Ingredients & Tách Kép V14.

Chuẩn hóa đường ống tạo video AI V14 Tối Thượng cho kỹ năng `phim-ai-flow-prompt`:
  - Giữ tương thích 100% với storyboard của `flow_storyboard_compiler.py`.
  - Nhúng đầy đủ 6 Khối Khóa Toàn Cục (Style, Character, Outfit, Product/Empty-Table,
    Space & Continuity, Negative Lock) theo từng nhãn hàng: K4, HTPM, AVPM, GENERAL.
  - Khử trùng `@[node:...]` Thành Phần (`Ingredients`), kẹp tối đa 3 slot mỗi cảnh,
    cưỡng bức `videoMode: "reference"` (tuyệt đối cấm `Khung hình` Start/End).
  - Điều phối xoay vòng tài khoản chuẩn: Gemini Web Ultra-First → Pro (u/0..u/9, 10s/15s cạn nick Ultra trước)
    -> Google Flow Thành phần (loại `capcut274` hết điểm, xoay khi `video < 20` hoặc
    `image < 5`) -> dự phòng Muse (`muse::muse-video`).
  - Cổng Chặn Thép Chống Hộp Giả: khi thiếu `SKU_REF` (`SP_*_CUTOUT.png`) — đặc biệt
    khi 3 slot `refs` đã kín bởi diễn viên + bối cảnh — tự động quét xóa từ mô tả
    bao bì/hộp/lọ/gói và chèn khóa cứng `"mặt bàn trống gọn gàng, tuyệt đối không có
    hộp giấy hay túi quà"`. Với `AVPM`, chặn sạch 100% từ khóa Bling/Sparkles/Nha Trang.
  - Tính giây tối ưu vừa khít thoại (`calc_optimal_flow_seconds`) và xuất 2 gói Batch
    JSON độc lập: `batch_9x16_vertical.json` (`1080x1920`) và `batch_16x9_ngang.json`
    (`1920x1080`, gắn cờ đích `Ngang\\`).
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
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
                _stream.reconfigure(encoding="utf-8", errors=_stream.errors)
            except (OSError, ValueError):
                pass


# ═══════════════════════════════════════════════════════════════════════
# 1. HẰNG SỐ CHUẨN V14
# ═══════════════════════════════════════════════════════════════════════

VALID_BRANDS = ("K4", "HTPM", "AVPM", "GENERAL")
MAX_INGREDIENTS = 3
MAX_SECONDS = 15
MIN_SECONDS = 1
SYLLABLES_PER_SECOND = 3.8

FLOW_MIN_VIDEO_QUOTA = 20
FLOW_MIN_IMAGE_QUOTA = 5
DEFAULT_FLOW_CLIP_COST = 10

IMAGE_BLOCK = "IMAGE XUẤT HIỆN"
SPACE_BLOCK = "CHỐT KHÔNG GIAN & VỊ TRÍ"
PROMPT_BLOCK = "BẮT ĐẦU PROMPT"

PACKSHOT_LOCK = "mặt bàn trống gọn gàng, tuyệt đối không có hộp giấy hay túi quà"

GEMINI_WEB_ACCOUNTS = [f"u/{i}" for i in range(10)]
PROVIDER_PRIORITY = (
    "gemini-web-pro",
    "google-flow-ingredients",
    "muse-video",
)

SHOT_SIZES = {"EWS", "WS", "MLS", "MS", "MCU", "CU", "ECU"}
WIDE_SHOT_SIZES = {"EWS", "WS", "MLS"}
SCREEN_SIDES = {
    "left": "bên trái khung hình",
    "center": "giữa khung hình",
    "right": "bên phải khung hình",
    "offscreen": "ngoài khung hình",
}

RE_NODE_MENTION = re.compile(r"@\[node:([^\]]+)\]", re.IGNORECASE)
RE_SHORT_MENTION = re.compile(r"(?<!\w)@node:([A-Za-z0-9_.-]+)", re.IGNORECASE)
RE_CHAR_CODE = re.compile(r"(?<!\w)(CH-[A-Z0-9][A-Z0-9_-]*)(?!\w)", re.IGNORECASE)
RE_SETTING_CODE = re.compile(r"(?<!\w)(BO-[A-Z0-9][A-Z0-9_-]*)(?!\w)", re.IGNORECASE)

# Chỉ chấp nhận ảnh sản phẩm thật (SKU_REF* hoặc SP_*_CUTOUT* / SP_<MÃ> hợp lệ)
RE_SKU_ID = re.compile(
    r"^(?:SKU_REF(?:[-_][A-Z0-9][A-Z0-9_-]*)?|SP_[A-Z0-9][A-Z0-9_-]*)$",
    re.IGNORECASE,
)
RE_SKU_CUTOUT_FILE = re.compile(
    r"^(?:SKU_REF(?:[-_][A-Z0-9_-]+)?|SP_[A-Z0-9_-]+_CUTOUT)(?:\.(?:png|webp|jpg|jpeg))?$",
    re.IGNORECASE,
)

# Từ khóa mô tả bao bì / hộp giả bị quét xóa khi không có SKU_REF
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

# Từ khóa cấm 100% cho thương hiệu AVPM (Bling / Sparkles / Nha Trang)
RE_AVPM_BLOCKED_TERMS = re.compile(
    r"(?<!\w)(?:"
    r"bling[\s-]*bling|bling(?:s|ing|ed)?|"
    r"sparkl(?:e[sd]?|ing|y)|"
    r"glitter(?:s|ing|ed|y)?|"
    r"kim\s+tuyến|lấp\s+lánh|ánh\s+kim\s+lấp\s+lánh|hạt\s+sao\s+lấp\s+lánh|"
    r"nhũ\s+lấp\s+lánh|"
    r"(?:(?:tại|ở)\s+)?(?:tp\.?\s+|thành\s+phố\s+|biển\s+|vịnh\s+)?nha\s+trang"
    r")(?!\w)",
    re.IGNORECASE | re.UNICODE,
)

FRAME_MODE_HINTS = {"frames", "frame", "khung hình", "khung_hinh", "start_end", "start-end"}

# Hồ sơ 6 Khối Khóa chuẩn theo thương hiệu
BRAND_LOCK_PROFILES: dict[str, dict[str, str]] = {
    "K4": {
        "style": (
            "Phim ngắn drama gia đình Việt Nam photorealistic live-action, ánh sáng tự nhiên ấm áp chân thực, "
            "cận cảnh biểu cảm làm chủ đạo (70-80%), màu da thật trung tính, 0% hoạt hình hay CGI giả."
        ),
        "outfit_default": "Giữ nguyên 100% trang phục theo từng ảnh tham chiếu nhân vật CH-*, không tự thay đồ giữa các cảnh.",
        "negative": (
            "no text, no letters, no subtitles, no watermark, no random logos, no CGI look, "
            "no distorted hands, no extra fingers, không thêm người lạ ngoài kịch bản."
        ),
    },
    "HTPM": {
        "style": (
            "Cinematic commercial wellness-beauty photography, ánh sáng high-key studio ấm ngọc trai & champagne-gold, "
            "làn da mịn tự nhiên giữ cấu trúc lỗ chân lông, photorealistic 8K commercial finish."
        ),
        "outfit_default": "Khóa đồng nhất trang phục doanh nhân / chuyên gia (blazer thanh lịch & lụa) xuyên suốt hồi cảnh.",
        "negative": (
            "no text, no letters, no numbers, no subtitles, no watermark, no random logos, "
            "no harsh clinical blue, no medical gore, no distorted hands, no extra fingers."
        ),
    },
    "AVPM": {
        "style": (
            "Video sinh hoạt đời thường Việt Nam sạch sẽ chân thực, ánh sáng ban ngày tự nhiên tại bếp/phòng khách, "
            "nhịp cắt gọn gàng, diễn xuất gần gũi tin cậy với nhân vật Chị Hằng."
        ),
        "outfit_default": "Giữ đồng nhất 100% bộ trang phục AVPM đã xoay vòng trong suốt video, không tự đổi màu áo hay kiểu tóc.",
        "negative": (
            "không chữ, không phụ đề, không logo lạ, không watermark, ánh sáng tự nhiên sạch sẽ, "
            "tuyệt đối không hiệu ứng hạt sáng nhân tạo, không ánh nhũ, không bối cảnh du lịch biển."
        ),
    },
    "GENERAL": {
        "style": (
            "Photorealistic live-action cinematography, ánh sáng điện ảnh tự nhiên nhất quán giữa các cảnh, "
            "chi tiết mắt và cử chỉ tay sắc nét."
        ),
        "outfit_default": "Giữ nguyên 100% trang phục, kiểu tóc và phụ kiện theo ảnh tham chiếu đầu vào.",
        "negative": (
            "no text, no letters, no subtitles, no watermark, no random logos, "
            "no distorted hands, no extra fingers, no sudden costume change."
        ),
    },
}

DEFAULT_CAST_DNA: dict[str, dict[str, str]] = {
    "CH-MC": {
        "name": "Mẹ chồng",
        "face": "Phụ nữ Việt Nam 55-65 tuổi, khuôn mặt phúc hậu nhưng nghiêm nghị, ánh mắt sắc sảo",
        "hair": "Tóc ngắn ngang gáy hoặc búi thấp gọn gàng, nâu đen điểm bạc nhẹ",
        "outfit": "Áo bà ba lụa hoặc đồ trung niên nền nã tối màu, quần lụa đen",
    },
    "CH-CD": {
        "name": "Con dâu",
        "face": "Phụ nữ Việt Nam 25-32 tuổi, gương mặt trái xoan thanh tú, ánh mắt hiền nhẫn nhịn",
        "hair": "Tóc đen dài buộc thấp gọn hoặc xõa tự nhiên sau vai",
        "outfit": "Áo sơ mi hoặc áo kiểu màu pastel nhạt, quần vải sáng màu",
    },
    "CH-CTH": {
        "name": "Chủ tịch Hằng",
        "face": "Phụ nữ Việt Nam 38-48 tuổi sắc sảo rạng rỡ, thần thái doanh nhân điềm tĩnh tự tin",
        "hair": "Tóc uốn cúp gọn hoặc búi cao sang trọng màu nâu đen bóng mượt",
        "outfit": "Blazer thiết kế cao cấp (camel/kem/ruby) phối áo lụa bên trong",
    },
    "CH-CH": {
        "name": "Chị Hằng",
        "face": "Phụ nữ Việt Nam 30-38 tuổi hiền hòa tươi tắn, đúng anchor khuôn mặt & tỷ lệ cơ thể",
        "hair": "Tóc nâu hạt dẻ ngang vai hoặc buộc nửa đầu gọn gàng",
        "outfit": "Blouse trắng dược sĩ hoặc trang phục đời thường AVPM cố định theo vòng xoay",
    },
    "CH-CB": {
        "name": "Cụ Bố",
        "face": "Cụ ông Việt Nam 70-82 tuổi gầy phúc hậu, nếp nhăn tự nhiên, ánh mắt hiền từ",
        "hair": "Tóc bạc trắng chải lật gọn ra sau",
        "outfit": "Áo sơ mi cổ tàu màu xám/be nhạt, quần vải tối màu",
    },
    "CH-EC": {
        "name": "Em chồng",
        "face": "Phụ nữ Việt Nam 20-26 tuổi trẻ trung lanh lợi, biểu cảm nhanh nhạy",
        "hair": "Tóc dài ngang lưng màu nâu sáng hoặc đen",
        "outfit": "Áo thun trẻ trung hoặc áo kiểu gọn, quần dài",
    },
    "CH-BC": {
        "name": "Bố chồng",
        "face": "Đàn ông Việt Nam 58-68 tuổi mặt vuông trầm tính, lông mày rậm",
        "hair": "Tóc muối tiêu cắt ngắn gọn",
        "outfit": "Áo polo hoặc sơ mi trung tính, quần tây tối màu",
    },
    "CH-CTR": {
        "name": "Con trai trưởng",
        "face": "Đàn ông Việt Nam 28-35 tuổi hiền lành, ánh mắt giằng co",
        "hair": "Tóc đen ngắn gọn gàng",
        "outfit": "Áo sơ mi công sở giản dị hoặc áo thun trơn, quần tây tối màu",
    },
}


# ═══════════════════════════════════════════════════════════════════════
# 2. HÀM TIỆN ÍCH CHUẨN HÓA & TÍNH THỜI LƯỢNG TỐI ƯU
# ═══════════════════════════════════════════════════════════════════════


def nfc(value: object) -> str:
    """Chuẩn hóa chuỗi về Unicode NFC gọn khoảng trắng đầu cuối."""
    return normalize("NFC", value.strip()) if isinstance(value, str) else ""


def comparable(value: str) -> str:
    """Chuẩn hóa chuỗi để so khớp không phân biệt hoa/thường và khoảng trắng thừa."""
    return " ".join(normalize("NFC", value).casefold().split())


def count_syllables(dialogue: Any) -> int:
    """Đếm tổng số âm tiết tiếng Việt trong danh sách thoại hoặc chuỗi thoại."""
    if not dialogue:
        return 0
    if isinstance(dialogue, str):
        return len(re.findall(r"[^\W_]+", nfc(dialogue), flags=re.UNICODE))
    total = 0
    if isinstance(dialogue, list):
        for entry in dialogue:
            if isinstance(entry, dict):
                line = nfc(entry.get("text"))
            elif isinstance(entry, (tuple, list)) and len(entry) >= 2:
                line = nfc(entry[1])
            elif isinstance(entry, str):
                line = nfc(entry)
            else:
                line = ""
            total += len(re.findall(r"[^\W_]+", line, flags=re.UNICODE))
    return total


def estimate_scene_duration(
    dialogue: Any = None,
    action_seconds: float | int = 0.0,
    slot_dur_s: float | int | None = None,
    min_s: int = MIN_SECONDS,
    max_s: int = MAX_SECONDS,
) -> tuple[int, float, int]:
    """Tính thời lượng giây tối ưu vừa khít thoại + hành động (trả về optimal, raw, syllables)."""
    syllables = count_syllables(dialogue)
    act = float(action_seconds) if isinstance(action_seconds, (int, float)) and action_seconds >= 0 else 0.0

    if syllables > 0 or act > 0:
        raw_s = syllables / SYLLABLES_PER_SECOND + act
    elif isinstance(slot_dur_s, (int, float)) and slot_dur_s > 0:
        raw_s = float(slot_dur_s)
    else:
        raw_s = 3.0

    optimal = max(min_s, min(max_s, int(math.ceil(raw_s))))
    return optimal, round(raw_s, 2), syllables


def calc_optimal_flow_seconds(
    dialogue: Any = None,
    action_seconds: float | int = 0.0,
    slot_dur_s: float | int | None = None,
    min_s: int = MIN_SECONDS,
    max_s: int = MAX_SECONDS,
) -> int:
    """Tính số giây tối ưu vừa khít thoại + hành động cho Flow/Gemini (`[1..15]`)."""
    # Hỗ trợ gọi rút gọn kiểu calc_optimal_flow_seconds(4.2) như slot_dur_s
    if isinstance(dialogue, (int, float)) and slot_dur_s is None and action_seconds == 0.0:
        slot_dur_s = float(dialogue)
        dialogue = None
    optimal, _, _ = estimate_scene_duration(
        dialogue=dialogue,
        action_seconds=action_seconds,
        slot_dur_s=slot_dur_s,
        min_s=min_s,
        max_s=max_s,
    )
    return optimal


def to_gemini_web_seconds(optimal_seconds: int) -> int:
    """Ánh xạ thời lượng sang bậc chuẩn của Gemini Web Pro (`10s` hoặc `15s`)."""
    return 15 if optimal_seconds > 10 else 10


# ═══════════════════════════════════════════════════════════════════════
# 3. KHỬ TRÙNG @MENTION THÀNH PHẦN & CỔNG CHẶN THÉP CHỐNG HỘP GIẢ / AVPM
# ═══════════════════════════════════════════════════════════════════════


@dataclass
class RefItem:
    """Một tài nguyên tham chiếu đã chuẩn hóa."""

    id: str
    mention_id: str
    path: str = ""
    name: str = ""
    is_sku: bool = False
    kind: str = "other"  # sku | setting | character | prop | other


def _clean_punctuation_spacing(text: str) -> str:
    """Làm gọn khoảng trắng và dấu câu sau khi quét xóa từ bị chặn."""
    cleaned = re.sub(r"[ \t]{2,}", " ", text)
    cleaned = re.sub(r"\s+([,.;:!?])", r"\1", cleaned)
    cleaned = re.sub(r"([,.;:!?])\s*([,.;:!?])+", r"\1", cleaned)
    cleaned = re.sub(r"\(\s*\)", "", cleaned)
    lines = [line.strip(" ,") if line.strip() in {",", ";", "."} else line.strip() for line in cleaned.splitlines()]
    return "\n".join(line for line in lines if line).strip()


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
    """Xác thực mã hoặc đường dẫn có phải ảnh sản phẩm thật `SKU_REF` / `SP_*_CUTOUT.png` không."""
    candidates = [nfc(ref_id), Path(nfc(path)).name if path else "", nfc(name)]
    for cand in candidates:
        if not cand:
            continue
        stem = Path(cand).stem.upper() if "." in cand else cand.upper()
        if cand.upper().startswith("SKU_REF") or stem == "SKU_REF" or stem.startswith("SKU_REF"):
            return True
        if RE_SKU_CUTOUT_FILE.fullmatch(cand):
            return True
        # Nếu là mã node dạng SP_<MÃ> (không phải tệp đuôi lạ chưa cutout)
        if "." not in cand and RE_SKU_ID.fullmatch(stem) and stem.startswith("SP_"):
            return True
    return False


def _classify_ref_kind(ref_id: str, is_sku: bool) -> str:
    if is_sku:
        return "sku"
    up = ref_id.upper()
    if up.startswith("BO-") or up.startswith("BG-") or up.startswith("ENV-"):
        return "setting"
    if up.startswith("CH-"):
        return "character"
    if up.startswith("PR-"):
        return "prop"
    return "other"


def _normalize_single_ref(entry: Any) -> RefItem | None:
    if isinstance(entry, dict):
        raw_id = nfc(entry.get("id")) or nfc(entry.get("node_id")) or nfc(entry.get("name")) or nfc(entry.get("path"))
        if not raw_id:
            return None
        clean_id = _extract_raw_token(raw_id)
        if "." in clean_id and ("/" in clean_id or "\\" in clean_id or clean_id.lower().endswith((".png", ".jpg", ".jpeg", ".webp"))):
            ref_id = Path(clean_id).stem.upper()
        else:
            ref_id = clean_id.upper()
        path = nfc(entry.get("path"))
        name = nfc(entry.get("name")) or (Path(path).name if path else "")
        mention_id = _extract_raw_token(nfc(entry.get("node_id")) or clean_id)
        if not mention_id:
            mention_id = ref_id
        sku = is_authentic_sku_ref(ref_id, path, name)
        return RefItem(
            id=ref_id,
            mention_id=mention_id,
            path=path,
            name=name,
            is_sku=sku,
            kind=_classify_ref_kind(ref_id, sku),
        )

    if isinstance(entry, str):
        raw = nfc(entry)
        if not raw:
            return None
        token = _extract_raw_token(raw)
        is_file_like = any(sep in token for sep in ("/", "\\")) or token.lower().endswith((".png", ".jpg", ".jpeg", ".webp"))
        ref_id = Path(token).stem.upper() if is_file_like else token.upper()
        path = token if is_file_like else ""
        name = Path(token).name if is_file_like else ""
        mention_id = ref_id if is_file_like else token
        sku = is_authentic_sku_ref(ref_id, path, name)
        return RefItem(
            id=ref_id,
            mention_id=mention_id,
            path=path,
            name=name,
            is_sku=sku,
            kind=_classify_ref_kind(ref_id, sku),
        )
    return None


def deduplicate_and_cap_ingredients(
    raw_refs: Sequence[Any] | None,
    raw_ingredients: Sequence[Any] | None,
    texts_to_scan: Sequence[str],
    max_ingredients: int = MAX_INGREDIENTS,
) -> dict[str, Any]:
    """Khử trùng tất cả `@mention` / `refs` / `ingredients` và kẹp cứng tối đa 3 slot."""
    merged: list[RefItem] = []
    seen_keys: set[str] = set()
    duplicates_removed: list[str] = []

    def _add(item: RefItem | None) -> None:
        if item is None:
            return
        canonical_id = item.id.casefold()
        canonical_mention = item.mention_id.casefold()
        if canonical_id in seen_keys or canonical_mention in seen_keys:
            duplicates_removed.append(item.mention_id or item.id)
            return
        seen_keys.add(canonical_id)
        seen_keys.add(canonical_mention)
        merged.append(item)

    for source_list in (raw_refs or (), raw_ingredients or ()):
        for entry in source_list:
            _add(_normalize_single_ref(entry))

    for text in texts_to_scan:
        if not text:
            continue
        for m in RE_NODE_MENTION.finditer(text):
            _add(_normalize_single_ref(m.group(0)))
        for m in RE_SHORT_MENTION.finditer(text):
            _add(_normalize_single_ref(m.group(1)))

    # Chọn tối đa `max_ingredients` slot: nếu có SKU_REF thật thì ưu tiên giữ 1 SKU + BO/CH
    sku_items = [r for r in merged if r.is_sku]
    non_sku_items = [r for r in merged if not r.is_sku]

    if len(merged) <= max_ingredients:
        selected = list(merged)
        dropped: list[RefItem] = []
    else:
        selected = []
        if sku_items:
            selected.append(sku_items[0])
        # Ưu tiên giữ 1 bối cảnh BO-* trước nếu còn chỗ
        settings = [r for r in non_sku_items if r.kind == "setting"]
        others = [r for r in non_sku_items if r.kind != "setting"]
        ordered_rest = settings[:1] + others + settings[1:] + sku_items[1:]
        for candidate in ordered_rest:
            if len(selected) >= max_ingredients:
                break
            if candidate not in selected:
                selected.append(candidate)
        selected_ids = {s.id for s in selected}
        dropped = [r for r in merged if r.id not in selected_ids]

    has_sku = any(r.is_sku for r in selected)
    non_sku_selected_count = sum(1 for r in selected if not r.is_sku)
    slots_full_no_sku = (not has_sku) and (non_sku_selected_count >= max_ingredients)

    return {
        "selected": selected,
        "dropped": dropped,
        "duplicates_removed": duplicates_removed,
        "has_sku_ref": has_sku,
        "sku_refs": [r.name or r.id for r in selected if r.is_sku],
        "slots_full_without_sku": slots_full_no_sku,
        "ingredient_ids": [r.id for r in selected],
        "reference_node_ids": [r.mention_id for r in selected],
        "ingredient_mentions": [f"@[node:{r.mention_id}]" for r in selected],
    }


def strip_inline_mentions(text: str) -> tuple[str, int]:
    """Xóa `@[node:...]` / `@node:...` lặp hoặc dư thừa trong thân prompt để tránh rối Flow."""
    count = 0

    def _replace_node(match: re.Match[str]) -> str:
        nonlocal count
        count += 1
        return nfc(match.group(1))

    cleaned = RE_NODE_MENTION.sub(_replace_node, text)
    cleaned = RE_SHORT_MENTION.sub(_replace_node, cleaned)
    return _clean_punctuation_spacing(cleaned), count


def scrub_packshot_terms(text: str) -> tuple[str, list[str]]:
    """Quét và xóa bỏ mọi từ mô tả hộp/lọ/gói sản phẩm khi thiếu `SKU_REF`."""
    found: list[str] = []

    def _sub(match: re.Match[str]) -> str:
        found.append(match.group(0))
        return " "

    scrubbed = RE_PACKSHOT_TERMS.sub(_sub, nfc(text))
    return _clean_punctuation_spacing(scrubbed), found


def scrub_avpm_blocked_terms(text: str) -> tuple[str, list[str]]:
    """Chặn và xóa bỏ 100% từ khóa Bling / Sparkles / Nha Trang cho nhãn hàng AVPM."""
    found: list[str] = []

    def _sub(match: re.Match[str]) -> str:
        found.append(match.group(0))
        return " "

    scrubbed = RE_AVPM_BLOCKED_TERMS.sub(_sub, nfc(text))
    return _clean_punctuation_spacing(scrubbed), found


# ═══════════════════════════════════════════════════════════════════════
# 4. ĐIỀU PHỐI THỨ TỰ NHÀ CUNG CẤP & XOAY VÒNG TÀI KHOẢN
# ═══════════════════════════════════════════════════════════════════════


def _normalize_gemini_pool(raw_pool: Any) -> list[dict[str, Any]]:
    if not isinstance(raw_pool, list) or not raw_pool:
        return [{"id": acc, "remaining": 5, "exhausted": False} for acc in GEMINI_WEB_ACCOUNTS]
    pool = []
    for item in raw_pool:
        if isinstance(item, str):
            pool.append({"id": item, "remaining": 5, "exhausted": False})
        elif isinstance(item, dict):
            acc_id = nfc(item.get("id") or item.get("account") or item.get("profile"))
            if not acc_id:
                continue
            rem = item.get("remaining", item.get("credits", item.get("quota", 5)))
            rem_int = int(rem) if isinstance(rem, (int, float)) else 0
            exh = bool(item.get("exhausted", False)) or rem_int <= 0
            pool.append({"id": acc_id, "remaining": max(0, rem_int), "exhausted": exh})
    return pool


def is_flow_account_eligible(account: dict[str, Any]) -> tuple[bool, str]:
    """Kiểm tra tài khoản Google Flow: loại ngay nếu hết điểm hoặc `video < 20` hay `image < 5`."""
    acc_id = nfc(account.get("id") or account.get("email") or account.get("account") or "unknown")
    if account.get("exhausted") or account.get("disabled"):
        return False, f"{acc_id}: hết điểm / bị đánh dấu loại"

    video_val = account.get("video", account.get("video_credits", account.get("video_quota", 0)))
    image_val = account.get("image", account.get("image_credits", account.get("image_quota", 0)))
    video_q = int(video_val) if isinstance(video_val, (int, float)) else 0
    image_q = int(image_val) if isinstance(image_val, (int, float)) else 0

    reasons: list[str] = []
    if video_q < FLOW_MIN_VIDEO_QUOTA:
        reasons.append(f"video={video_q} < {FLOW_MIN_VIDEO_QUOTA}")
    if image_q < FLOW_MIN_IMAGE_QUOTA:
        reasons.append(f"image={image_q} < {FLOW_MIN_IMAGE_QUOTA}")
    if reasons:
        return False, f"{acc_id}: loại ({', '.join(reasons)})"
    return True, f"{acc_id}: sẵn sàng (video={video_q}, image={image_q})"


def _normalize_flow_pool(raw_pool: Any) -> list[dict[str, Any]]:
    if not isinstance(raw_pool, list) or not raw_pool:
        return [
            {
                "id": "capcut274@gmail.com",
                "video": 0,
                "image": 0,
                "exhausted": True,
                "cost_per_scene": DEFAULT_FLOW_CLIP_COST,
            },
            {
                "id": "hangndna@gmail.com",
                "video": 1000,
                "image": 100,
                "exhausted": False,
                "cost_per_scene": DEFAULT_FLOW_CLIP_COST,
            },
        ]
    pool = []
    for item in raw_pool:
        if isinstance(item, str):
            is_capcut274 = "capcut274" in item.casefold() or "capcutvid274" in item.casefold()
            pool.append({
                "id": item,
                "video": 0 if is_capcut274 else 1000,
                "image": 0 if is_capcut274 else 100,
                "exhausted": is_capcut274,
                "cost_per_scene": DEFAULT_FLOW_CLIP_COST,
            })
        elif isinstance(item, dict):
            acc_id = nfc(item.get("id") or item.get("email") or item.get("account"))
            if not acc_id:
                continue
            pool.append({
                "id": acc_id,
                "video": item.get("video", item.get("video_credits", item.get("video_quota", 0))),
                "image": item.get("image", item.get("image_credits", item.get("image_quota", 0))),
                "exhausted": bool(item.get("exhausted", False)),
                "cost_per_scene": int(item.get("cost_per_scene", DEFAULT_FLOW_CLIP_COST)),
            })
    return pool


class AccountRouter:
    """Bộ điều phối xoay vòng tài khoản chuẩn: Gemini Web Pro -> Flow Thành phần -> Muse."""

    def __init__(self, accounts_config: Any = None) -> None:
        cfg = accounts_config if isinstance(accounts_config, dict) else {}
        self.gemini_pool = _normalize_gemini_pool(cfg.get("gemini_web_pro") or cfg.get("gemini"))
        self.flow_pool = _normalize_flow_pool(cfg.get("google_flow") or cfg.get("flow"))
        self.muse_account = nfc(cfg.get("muse_account")) or "muse-default"
        self.rotation_log: list[str] = []
        self.excluded_flow_accounts: list[dict[str, str]] = []

        for acc in self.flow_pool:
            ok, reason = is_flow_account_eligible(acc)
            if not ok:
                self.excluded_flow_accounts.append({"account": acc["id"], "reason": reason})
                self.rotation_log.append(f"[FLOW_FILTER] {reason}")

    def eligible_flow_accounts(self) -> list[dict[str, Any]]:
        eligible = []
        for acc in self.flow_pool:
            ok, _ = is_flow_account_eligible(acc)
            if ok:
                eligible.append(acc)
        return eligible

    def allocate_for_scene(self, scene_id: str, optimal_seconds: int) -> dict[str, Any]:
        """Cấp phát nhà cung cấp + tài khoản tối ưu cho một cảnh theo đúng thứ tự ưu tiên."""
        gemini_sec = to_gemini_web_seconds(optimal_seconds)

        # Tầng 1: Chạy cạn sạch Gemini Web Pro u/0..u/9 trước
        for acc in self.gemini_pool:
            if not acc["exhausted"] and acc["remaining"] > 0:
                acc["remaining"] -= 1
                if acc["remaining"] <= 0:
                    acc["exhausted"] = True
                    self.rotation_log.append(f"[GEMINI_DRAIN] {scene_id}: {acc['id']} vừa cạn lượt, sẵn sàng xoay nick kế.")
                eligible_flow = [a["id"] for a in self.eligible_flow_accounts()]
                return {
                    "active_tier": 1,
                    "active_provider": "gemini-web-pro",
                    "provider_id": "gemini::gemini-web-pro",
                    "active_account": acc["id"],
                    "active_clip_seconds": gemini_sec,
                    "videoMode": "reference",
                    "flow_fallback_accounts": eligible_flow,
                    "excluded_flow_accounts": list(self.excluded_flow_accounts),
                    "fallback_chain": [
                        {"tier": 2, "provider": "google-flow-ingredients", "provider_id": "flow::flow-omni-1.1-flash",
                         "videoMode": "reference", "accounts": eligible_flow, "seconds": optimal_seconds},
                        {"tier": 2, "provider": "google-flow-ingredients-fallback", "provider_id": "flow::flow-omni-1.2-flash",
                         "videoMode": "reference", "accounts": eligible_flow, "seconds": optimal_seconds},
                        {"tier": 3, "provider": "muse-video", "provider_id": "muse::muse-video",
                         "accounts": [self.muse_account], "seconds": optimal_seconds},
                    ],
                }

        # Tầng 2: Chuyển sang Google Flow chế độ Thành phần (videoMode: "reference")
        for acc in self.flow_pool:
            ok, reason = is_flow_account_eligible(acc)
            if not ok:
                if not any(x["account"] == acc["id"] for x in self.excluded_flow_accounts):
                    self.excluded_flow_accounts.append({"account": acc["id"], "reason": reason})
                    self.rotation_log.append(f"[FLOW_ROTATE] {scene_id}: {reason}")
                continue
            cost = max(0, int(acc.get("cost_per_scene", DEFAULT_FLOW_CLIP_COST)))
            acc["video"] = max(0, int(acc["video"]) - cost)
            if acc["video"] < FLOW_MIN_VIDEO_QUOTA or int(acc["image"]) < FLOW_MIN_IMAGE_QUOTA:
                acc["exhausted"] = True
                self.rotation_log.append(
                    f"[FLOW_THRESHOLD_HIT] {scene_id}: sau cảnh này {acc['id']} còn video={acc['video']}, "
                    f"image={acc['image']} (<20/<5) -> xoay nick kế."
                )
            eligible_flow = [a["id"] for a in self.eligible_flow_accounts()]
            return {
                "active_tier": 2,
                "active_provider": "google-flow-ingredients",
                "provider_id": "flow::flow-omni-1.1-flash",
                "active_account": acc["id"],
                "active_clip_seconds": optimal_seconds,
                "videoMode": "reference",
                "flow_fallback_accounts": eligible_flow,
                "excluded_flow_accounts": list(self.excluded_flow_accounts),
                "fallback_chain": [
                    {"tier": 2, "provider": "google-flow-ingredients-fallback", "provider_id": "flow::flow-omni-1.2-flash",
                     "videoMode": "reference", "accounts": eligible_flow, "seconds": optimal_seconds},
                    {"tier": 3, "provider": "muse-video", "provider_id": "muse::muse-video",
                     "accounts": [self.muse_account], "seconds": optimal_seconds},
                ],
            }

        # Tầng 3: Dự phòng cuối Muse (vẫn truyền referenceNodeIds)
        self.rotation_log.append(f"[MUSE_FALLBACK] {scene_id}: Gemini & Flow đều cạn -> chuyển Muse.")
        return {
            "active_tier": 3,
            "active_provider": "muse-video",
            "provider_id": "muse::muse-video",
            "active_account": self.muse_account,
            "active_clip_seconds": optimal_seconds,
            "videoMode": "reference",
            "flow_fallback_accounts": [],
            "excluded_flow_accounts": list(self.excluded_flow_accounts),
            "fallback_chain": [],
        }

    def snapshot(self) -> dict[str, Any]:
        return {
            "gemini_remaining_total": sum(a["remaining"] for a in self.gemini_pool if not a["exhausted"]),
            "gemini_exhausted_accounts": [a["id"] for a in self.gemini_pool if a["exhausted"]],
            "flow_eligible_accounts": [a["id"] for a in self.eligible_flow_accounts()],
            "flow_excluded_accounts": list(self.excluded_flow_accounts),
            "rotation_log": list(self.rotation_log),
        }


# ═══════════════════════════════════════════════════════════════════════
# 5. XÂY DỰNG 6 KHỐI KHÓA TOÀN CỤC & KIỂM TRA CONTINUITY
# ═══════════════════════════════════════════════════════════════════════


@dataclass
class CompiledScene:
    """Dữ liệu cảnh đã biên dịch đầy đủ khóa, thời lượng & audit."""

    id: str
    setting: str
    camera_axis: str
    shot_size: str
    optimal_seconds: int
    raw_seconds: float
    syllables: int
    gemini_seconds: int
    image_block: str
    space_block: str
    prompt_block: str
    dialogue: list[tuple[str, str]]
    refs: list[dict[str, str]]
    ingredients_info: dict[str, Any]
    six_locks: dict[str, str]
    routing: dict[str, Any]
    audit: dict[str, Any]
    start_positions: dict[str, tuple[str, str]] = field(default_factory=dict)
    end_positions: dict[str, tuple[str, str]] = field(default_factory=dict)


def _merge_cast_dna(document: dict[str, Any]) -> dict[str, dict[str, str]]:
    cast = {k: dict(v) for k, v in DEFAULT_CAST_DNA.items()}
    raw_cast = document.get("cast")
    if isinstance(raw_cast, dict):
        for code, entry in raw_cast.items():
            if not isinstance(entry, dict):
                continue
            key = nfc(code).upper()
            base = cast.get(key, {"name": key, "face": "", "hair": "", "outfit": ""})
            cast[key] = {
                "name": nfc(entry.get("name_vi") or entry.get("name") or entry.get("role") or base["name"]),
                "face": nfc(entry.get("face_lock") or base["face"]),
                "hair": nfc(entry.get("hair_lock") or base["hair"]),
                "outfit": nfc(entry.get("costume_default") or entry.get("outfit") or base["outfit"]),
            }
    return cast


def _parse_positions(raw_pos: Any) -> dict[str, tuple[str, str]]:
    if not isinstance(raw_pos, dict):
        return {}
    out: dict[str, tuple[str, str]] = {}
    for ch, val in raw_pos.items():
        if isinstance(val, dict):
            side = nfc(val.get("side")).lower()
            place = nfc(val.get("place"))
            if side in SCREEN_SIDES and place:
                out[nfc(ch).upper()] = (side, place)
    return out


def _render_positions(positions: dict[str, tuple[str, str]]) -> str:
    if not positions:
        return "Giữ đúng vị trí tham chiếu."
    return " | ".join(f"{ch} {SCREEN_SIDES[side]}, {place}" for ch, (side, place) in positions.items())


def _parse_dialogue(raw_dialogue: Any) -> list[tuple[str, str]]:
    if not isinstance(raw_dialogue, list):
        return []
    out: list[tuple[str, str]] = []
    for item in raw_dialogue:
        if isinstance(item, dict):
            spk = nfc(item.get("speaker"))
            txt = nfc(item.get("text"))
            if spk and txt:
                out.append((spk, txt))
        elif isinstance(item, (list, tuple)) and len(item) >= 2:
            spk, txt = nfc(item[0]), nfc(item[1])
            if spk and txt:
                out.append((spk, txt))
    return out


def _check_pair_continuity(prev: CompiledScene, curr: CompiledScene) -> list[str]:
    if not prev.setting or comparable(prev.setting) != comparable(curr.setting):
        return []
    errors: list[str] = []
    label = f"{prev.id} -> {curr.id} ({prev.setting})"
    if {prev.camera_axis, curr.camera_axis} == {"A", "B"}:
        errors.append(f"{label}: nhảy trục 180° (camera_axis {prev.camera_axis} -> {curr.camera_axis}).")

    if prev.end_positions and curr.start_positions:
        shared = prev.end_positions.keys() & curr.start_positions.keys()
        flips = {(prev.end_positions[c][0], curr.start_positions[c][0]) for c in shared}
        if {("left", "right"), ("right", "left")} <= flips:
            errors.append(f"{label}: nhảy trục 180° (nhân vật đảo trái/phải qua điểm cắt).")
        for ch in sorted(shared):
            b_side, b_place = prev.end_positions[ch]
            a_side, a_place = curr.start_positions[ch]
            if b_side != a_side or comparable(b_place) != comparable(a_place):
                errors.append(
                    f"{label}: {ch} lệch vị trí {b_side} ({b_place}) -> {a_side} ({a_place})."
                )
    return errors


def _build_six_locks(
    brand: str,
    scene_id: str,
    setting: str,
    camera_axis: str,
    cast_dna: dict[str, dict[str, str]],
    ingredients_info: dict[str, Any],
    start_pos: dict[str, tuple[str, str]],
    end_pos: dict[str, tuple[str, str]],
    has_dialogue: bool,
    outfit_override: str = "",
) -> dict[str, str]:
    profile = BRAND_LOCK_PROFILES[brand]
    selected: list[RefItem] = ingredients_info["selected"]

    # Khối 2 & 3: Character Lock & Outfit Lock
    char_items = [r for r in selected if r.kind == "character" or r.id in cast_dna]
    char_lines: list[str] = []
    outfit_lines: list[str] = []
    for ch in char_items:
        dna = cast_dna.get(ch.id)
        if dna:
            char_lines.append(f"{ch.id} ({dna['name']}): {dna['face']}; {dna['hair']}.")
            outfit_lines.append(f"{ch.id}: {outfit_override or dna['outfit']}.")
        else:
            char_lines.append(f"{ch.id}: giữ 100% khuôn mặt, ánh mắt, tóc và vóc dáng theo ảnh tham chiếu {ch.id}.")
            outfit_lines.append(f"{ch.id}: {outfit_override or profile['outfit_default']}")

    if not char_lines:
        char_lines.append("Giữ nguyên 100% nhận diện nhân vật theo ảnh tham chiếu, không thêm người lạ.")
    if not outfit_lines:
        outfit_lines.append(outfit_override or profile["outfit_default"])

    # Khối 4: Product Lock hoặc Empty-Table Lock
    if ingredients_info["has_sku_ref"]:
        sku_list = ", ".join(ingredients_info["sku_refs"])
        product_lock = (
            f"KHÓA BAO BÌ THẬT ({sku_list}): Giữ 100% màu sắc, tỷ lệ hộp/lọ và chữ tiếng Việt "
            f"y nguyên như ảnh tham chiếu thật {sku_list}; tuyệt đối không tự vẽ lại nhãn sai chữ."
        )
    else:
        product_lock = f"BẮT BUỘC: {PACKSHOT_LOCK}."

    # Khối 5: Space & Continuity Lock
    space_lock = (
        f"Bối cảnh {setting or 'theo tham chiếu'}, trục máy {camera_axis} nhất quán 180°. "
        f"Đầu cảnh: {_render_positions(start_pos)} | Cuối cảnh: {_render_positions(end_pos)}."
    )

    # Khối 6: Negative Lock (kết hợp quy tắc Lip-Sync)
    lip_rule = (
        "Khớp môi đúng nhân vật nói thoại, nhân vật nghe giữ miệng tự nhiên."
        if has_dialogue
        else "Cảnh không thoại trực tiếp: môi khép hoặc mỉm cười nhẹ tự nhiên, 0% lip-sync."
    )
    negative_lock = f"{profile['negative']} {lip_rule}"

    return {
        "[STYLE LOCK]": profile["style"],
        "[CHARACTER LOCK]": " ".join(char_lines),
        "[OUTFIT LOCK]": " ".join(outfit_lines),
        "[PRODUCT LOCK]" if ingredients_info["has_sku_ref"] else "[EMPTY-TABLE LOCK]": product_lock,
        "[SPACE & CONTINUITY LOCK]": space_lock,
        "[NEGATIVE LOCK]": negative_lock,
    }


def compile_storyboard(
    document: Any,
    brand: str = "GENERAL",
    out_dir: Path | None = None,
) -> dict[str, Any]:
    """Biên dịch storyboard JSON sang 2 gói Batch JSON độc lập V14 + báo cáo kiểm tra."""
    brand_key = nfc(brand).upper() or "GENERAL"
    if brand_key not in VALID_BRANDS:
        raise ValueError(f"Brand không hợp lệ: {brand!r}. Hợp lệ: {', '.join(VALID_BRANDS)}")
    if not isinstance(document, dict) or not isinstance(document.get("scenes"), list) or not document["scenes"]:
        raise ValueError("Storyboard JSON phải là object có mảng 'scenes' không rỗng.")

    cast_dna = _merge_cast_dna(document)
    router = AccountRouter(document.get("accounts") or document.get("account_quotas"))
    title = nfc(document.get("title") or document.get("project") or "Storyboard V14")
    if brand_key == "AVPM":
        title, _ = scrub_avpm_blocked_terms(title)
        title = title or "Storyboard AVPM V14"
    global_outfit = nfc(document.get("outfit_lock"))
    if brand_key == "AVPM" and global_outfit:
        global_outfit, _ = scrub_avpm_blocked_terms(global_outfit)

    compiled_scenes: list[CompiledScene] = []
    continuity_errors: list[str] = []
    seen_ids: set[str] = set()
    previous_scene: CompiledScene | None = None

    for idx, raw in enumerate(document["scenes"], 1):
        if not isinstance(raw, dict):
            raise ValueError(f"Cảnh #{idx} phải là object JSON.")

        scene_id = nfc(raw.get("id")) or f"SCENE_{idx:02d}"
        if scene_id.casefold() in seen_ids:
            raise ValueError(f"Trùng mã cảnh: {scene_id}")
        seen_ids.add(scene_id.casefold())

        setting = nfc(raw.get("setting") or "BO-1")
        camera_axis = nfc(raw.get("camera_axis") or "A").upper()
        if camera_axis not in {"A", "B"}:
            camera_axis = "A"
        shot_size = nfc(raw.get("shot_size") or "MCU").upper()
        if shot_size not in SHOT_SIZES:
            shot_size = "MCU"

        raw_image_block = nfc(raw.get(IMAGE_BLOCK))
        raw_space_block = nfc(raw.get(SPACE_BLOCK))
        raw_prompt_block = nfc(raw.get(PROMPT_BLOCK) or raw.get("prompt"))
        if not raw_prompt_block:
            raise ValueError(f"Cảnh {scene_id}: thiếu nội dung '{PROMPT_BLOCK}' hoặc 'prompt'.")

        start_pos = _parse_positions(raw.get("start_positions"))
        end_pos = _parse_positions(raw.get("end_positions"))
        dialogue = _parse_dialogue(raw.get("dialogue"))

        action_sec = raw.get("action_seconds", 0.0)
        slot_hint = raw.get("duration_s", raw.get("seconds", raw.get("slot_dur_s")))
        optimal_s, raw_s, syllables = estimate_scene_duration(dialogue, action_sec, slot_hint)
        gemini_s = to_gemini_web_seconds(optimal_s)

        # Kiểm tra ép chế độ Thành phần (tuyệt đối cấm Khung hình Start/End)
        requested_mode = nfc(raw.get("videoMode") or raw.get("mode") or "reference").lower()
        forced_ref_mode = (
            requested_mode in FRAME_MODE_HINTS
            or "start_frame" in raw
            or "end_frame" in raw
            or "khung hình" in comparable(raw_prompt_block)
        )

        # Thu thập & khử trùng tối đa 3 @mention Ingredients
        raw_refs_list = list(raw.get("refs") or [])
        if raw.get("sku_ref") and str(raw.get("sku_ref")).strip():
            raw_refs_list.append(str(raw.get("sku_ref")).strip())
        raw_ingredients_list = list(raw.get("ingredients") or [])

        ing_info = deduplicate_and_cap_ingredients(
            raw_refs=raw_refs_list,
            raw_ingredients=raw_ingredients_list,
            texts_to_scan=[raw_image_block, raw_space_block, raw_prompt_block],
            max_ingredients=MAX_INGREDIENTS,
        )

        # Dọn @mention thừa/trùng trong các trường văn bản
        clean_image, inline_cnt_1 = strip_inline_mentions(raw_image_block)
        clean_space, inline_cnt_2 = strip_inline_mentions(raw_space_block)
        clean_prompt, inline_cnt_3 = strip_inline_mentions(raw_prompt_block)

        # Cổng Chặn Thép Chống Hộp Giả: khi không có SKU_REF (kể cả khi đã kín 3 slot refs)
        removed_packshot: list[str] = []
        clean_dialogue: list[tuple[str, str]] = []
        clean_start_pos: dict[str, tuple[str, str]] = {}
        clean_end_pos: dict[str, tuple[str, str]] = {}

        if not ing_info["has_sku_ref"]:
            setting, fs = scrub_packshot_terms(setting)
            clean_image, f1 = scrub_packshot_terms(clean_image)
            clean_space, f2 = scrub_packshot_terms(clean_space)
            clean_prompt, f3 = scrub_packshot_terms(clean_prompt)
            removed_packshot.extend(fs + f1 + f2 + f3)
            for ch, (side, place) in start_pos.items():
                p_clean, fp = scrub_packshot_terms(place)
                removed_packshot.extend(fp)
                clean_start_pos[ch] = (side, p_clean or place)
            for ch, (side, place) in end_pos.items():
                p_clean, fp = scrub_packshot_terms(place)
                removed_packshot.extend(fp)
                clean_end_pos[ch] = (side, p_clean or place)
            for spk, line in dialogue:
                l_clean, fl = scrub_packshot_terms(line)
                removed_packshot.extend(fl)
                clean_dialogue.append((spk, l_clean or line))
        else:
            clean_start_pos = dict(start_pos)
            clean_end_pos = dict(end_pos)
            clean_dialogue = list(dialogue)

        # Cổng Chặn Thương Hiệu AVPM: 100% Bling / Sparkles / Nha Trang
        blocked_avpm: list[str] = []
        if brand_key == "AVPM":
            setting, as_term = scrub_avpm_blocked_terms(setting)
            clean_image, a1 = scrub_avpm_blocked_terms(clean_image)
            clean_space, a2 = scrub_avpm_blocked_terms(clean_space)
            clean_prompt, a3 = scrub_avpm_blocked_terms(clean_prompt)
            blocked_avpm.extend(as_term + a1 + a2 + a3)
            avpm_dialogue: list[tuple[str, str]] = []
            for spk, line in clean_dialogue:
                l_clean, al = scrub_avpm_blocked_terms(line)
                blocked_avpm.extend(al)
                avpm_dialogue.append((spk, l_clean or line))
            clean_dialogue = avpm_dialogue
            for pos_map in (clean_start_pos, clean_end_pos):
                for ch, (side, place) in list(pos_map.items()):
                    p_clean, ap = scrub_avpm_blocked_terms(place)
                    blocked_avpm.extend(ap)
                    pos_map[ch] = (side, p_clean or place)

        setting = setting or "BO-1"

        if not clean_image:
            clean_image = ", ".join(
                f"Image {i} — {item.id}" for i, item in enumerate(ing_info["selected"], 1)
            ) or "Theo ảnh tham chiếu cảnh."
        if not clean_space:
            clean_space = f"Bối cảnh {setting}, trục máy {camera_axis}."

        six_locks = _build_six_locks(
            brand=brand_key,
            scene_id=scene_id,
            setting=setting,
            camera_axis=camera_axis,
            cast_dna=cast_dna,
            ingredients_info=ing_info,
            start_pos=clean_start_pos,
            end_pos=clean_end_pos,
            has_dialogue=bool(clean_dialogue),
            outfit_override=global_outfit,
        )

        routing = router.allocate_for_scene(scene_id, optimal_s)
        refs_serialized = [
            {
                "id": r.id,
                "node_id": r.mention_id,
                "kind": r.kind,
                "is_sku": r.is_sku,
                **({"path": r.path} if r.path else {}),
                **({"name": r.name} if r.name else {}),
            }
            for r in ing_info["selected"]
        ]

        audit = {
            "brand": brand_key,
            "forced_reference_mode": forced_ref_mode,
            "deduplicated_refs_removed": ing_info["duplicates_removed"],
            "inline_mentions_stripped": inline_cnt_1 + inline_cnt_2 + inline_cnt_3,
            "dropped_excess_ingredients": [r.id for r in ing_info["dropped"]],
            "slots_full_without_sku": ing_info["slots_full_without_sku"],
            "anti_fake_packshot_locked": not ing_info["has_sku_ref"],
            "removed_packshot_terms": removed_packshot,
            "avpm_blocked_terms": blocked_avpm,
            "exceeds_15s_raw": raw_s > MAX_SECONDS,
        }

        compiled = CompiledScene(
            id=scene_id,
            setting=setting,
            camera_axis=camera_axis,
            shot_size=shot_size,
            optimal_seconds=optimal_s,
            raw_seconds=raw_s,
            syllables=syllables,
            gemini_seconds=gemini_s,
            image_block=clean_image,
            space_block=clean_space,
            prompt_block=clean_prompt,
            dialogue=clean_dialogue,
            refs=refs_serialized,
            ingredients_info=ing_info,
            six_locks=six_locks,
            routing=routing,
            audit=audit,
            start_positions=clean_start_pos,
            end_positions=clean_end_pos,
        )

        if previous_scene is not None:
            continuity_errors.extend(_check_pair_continuity(previous_scene, compiled))
        compiled_scenes.append(compiled)
        previous_scene = compiled

    total = len(compiled_scenes)
    wide_count = sum(1 for sc in compiled_scenes if sc.shot_size in WIDE_SHOT_SIZES)
    ws_mls_ratio = round(wide_count / total, 4) if total else 0.0

    account_snapshot = router.snapshot()
    base_dir = out_dir or Path(".")

    vertical_batch = _build_batch_package(
        title=title,
        brand=brand_key,
        scenes=compiled_scenes,
        ratio="9:16",
        base_dir=base_dir,
        account_snapshot=account_snapshot,
        continuity_errors=continuity_errors,
        wide_count=wide_count,
        ws_mls_ratio=ws_mls_ratio,
    )
    horizontal_batch = _build_batch_package(
        title=title,
        brand=brand_key,
        scenes=compiled_scenes,
        ratio="16:9",
        base_dir=base_dir,
        account_snapshot=account_snapshot,
        continuity_errors=continuity_errors,
        wide_count=wide_count,
        ws_mls_ratio=ws_mls_ratio,
    )
    return {
        "vertical": vertical_batch,
        "horizontal": horizontal_batch,
        "continuity_errors": continuity_errors,
        "account_snapshot": account_snapshot,
    }


def _render_job_prompt(scene: CompiledScene, ratio: str) -> str:
    framing = (
        "Bố cục dọc 9:16 độc lập (1080x1920), giữ trọn khuôn mặt và hành động chính trong khung."
        if ratio == "9:16"
        else "Bố cục ngang 16:9 độc lập (1920x1080), xuất thư mục Ngang\\, khai thác chiều rộng bối cảnh."
    )
    lines = [
        f"Tạo video {scene.optimal_seconds} giây, tỷ lệ {ratio}, photorealistic live-action, cỡ cảnh {scene.shot_size}. {framing}",
        "",
        IMAGE_BLOCK,
        scene.image_block,
        "",
        SPACE_BLOCK,
        scene.space_block,
        f"Trục máy {scene.camera_axis}.",
        "",
        "6 KHỐI KHÓA TOÀN CỤC (V14):",
    ]
    for lock_name, lock_val in scene.six_locks.items():
        lines.append(f"{lock_name} {lock_val}")
    lines.extend(["", PROMPT_BLOCK, scene.prompt_block])
    if scene.dialogue:
        lines.append("THOẠI:")
        lines.extend(f'{spk} — "{line}"' for spk, line in scene.dialogue)
    if not scene.ingredients_info["has_sku_ref"]:
        lines.append(PACKSHOT_LOCK)
    return "\n".join(lines)


def _build_batch_package(
    title: str,
    brand: str,
    scenes: list[CompiledScene],
    ratio: str,
    base_dir: Path,
    account_snapshot: dict[str, Any],
    continuity_errors: list[str],
    wide_count: int,
    ws_mls_ratio: float,
) -> dict[str, Any]:
    is_horizontal = ratio == "16:9"
    width, height = (1920, 1080) if is_horizontal else (1080, 1920)
    target_subdir = "Ngang\\" if is_horizontal else ""
    dest_dir = (base_dir / "Ngang") if is_horizontal else base_dir
    suffix = "16x9" if is_horizontal else "9x16"

    jobs: list[dict[str, Any]] = []
    for sc in scenes:
        job_id = f"{sc.id}_{suffix}"
        prompt_text = _render_job_prompt(sc, ratio)
        mentions = sc.ingredients_info["ingredient_mentions"]
        mention_prefix = " ".join(mentions)
        composer_content = f"{mention_prefix}\n{prompt_text}".strip() if mention_prefix else prompt_text

        jobs.append({
            "id": job_id,
            "scene": sc.id,
            "brand": brand,
            "ratio": ratio,
            "size": ratio,
            "width": width,
            "height": height,
            "resolution": f"{width}x{height}",
            "is_horizontal": is_horizontal,
            "target_subdir": target_subdir,
            "out_subdir": target_subdir,
            "seconds": sc.optimal_seconds,
            "optimal_seconds": sc.optimal_seconds,
            "raw_estimated_seconds": sc.raw_seconds,
            "syllables": sc.syllables,
            "gemini_duration_s": sc.gemini_seconds,
            "flow_duration_s": sc.optimal_seconds,
            "videoMode": "reference",
            "videoModeLabel": "Thành phần",
            "ingredients": sc.ingredients_info["ingredient_ids"],
            "ingredient_mentions": mentions,
            "referenceNodeIds": sc.ingredients_info["reference_node_ids"],
            "has_sku_ref": sc.ingredients_info["has_sku_ref"],
            "sku_refs": sc.ingredients_info["sku_refs"],
            "six_locks": sc.six_locks,
            "provider_routing": sc.routing,
            "audit": sc.audit,
            "prompt": prompt_text,
            "composerContent": composer_content,
            "refs": sc.refs,
            "outPath": str(dest_dir / f"{job_id}.mp4"),
        })

    return {
        "schema": "phim-ai-flow-prompt/v14-batch",
        "version": "V14",
        "title": title,
        "brand": brand,
        "ratio": ratio,
        "size": ratio,
        "resolution": f"{width}x{height}",
        "width": width,
        "height": height,
        "is_horizontal": is_horizontal,
        "target_subdir": target_subdir,
        "out_subdir": target_subdir,
        "videoMode": "reference",
        "videoModeLabel": "Thành phần",
        "max_ingredients": MAX_INGREDIENTS,
        "provider_priority": list(PROVIDER_PRIORITY),
        "account_state": account_snapshot,
        "summary": {
            "total_scenes": len(scenes),
            "compiled_jobs": len(jobs),
            "ws_mls_count": wide_count,
            "ws_mls_ratio": ws_mls_ratio,
            "continuity_errors": continuity_errors,
            "anti_fake_packshot_scenes": [s.id for s in scenes if s.audit["anti_fake_packshot_locked"]],
            "slots_full_without_sku_scenes": [s.id for s in scenes if s.audit["slots_full_without_sku"]],
            "avpm_blocked_scenes": [s.id for s in scenes if s.audit["avpm_blocked_terms"]],
        },
        "jobs": jobs,
    }


def write_json_atomic(path: Path, payload: Any) -> None:
    """Ghi tệp JSON UTF-8 an toàn theo kiểu tạm rồi thay thế."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="\n", dir=path.parent, delete=False
        ) as handle:
            tmp_path = Path(handle.name)
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        tmp_path.replace(path)
    finally:
        if tmp_path is not None and tmp_path.exists():
            tmp_path.unlink(missing_ok=True)


# ═══════════════════════════════════════════════════════════════════════
# 6. SELF-TEST KHẮT KHE (>= 15 TEST CASES)
# ═══════════════════════════════════════════════════════════════════════


def run_self_test() -> int:
    """Kiểm chứng 18 test cases khắt khe cho toàn bộ chuẩn V14."""
    checks: list[tuple[str, bool, str]] = []

    def check(name: str, condition: bool, detail: str = "") -> None:
        checks.append((name, bool(condition), detail))

    sample_path = Path(__file__).resolve().parents[1] / "examples" / "sample_k4_storyboard.json"
    sample_doc = json.loads(sample_path.read_text(encoding="utf-8-sig"))

    # T1: 6 Khối Khóa Toàn Cục đầy đủ trên mỗi job
    res_k4 = compile_storyboard(sample_doc, brand="K4", out_dir=Path("out_k4"))
    j0 = res_k4["vertical"]["jobs"][0]
    required_lock_prefixes = ("[STYLE LOCK]", "[CHARACTER LOCK]", "[OUTFIT LOCK]", "[SPACE & CONTINUITY LOCK]", "[NEGATIVE LOCK]")
    has_product_or_empty = "[PRODUCT LOCK]" in j0["six_locks"] or "[EMPTY-TABLE LOCK]" in j0["six_locks"]
    check(
        "T1: Đủ 6 Khối Khóa Toàn Cục",
        len(j0["six_locks"]) == 6
        and all(k in j0["six_locks"] and k in j0["prompt"] for k in required_lock_prefixes)
        and has_product_or_empty,
        f"keys={list(j0['six_locks'].keys())}",
    )

    # T2: Nhận diện DNA nhân vật & tùy biến cast JSON
    dna_doc = {
        "title": "DNA Check",
        "cast": {"CH-CUSTOM": {"name_vi": "Cô Ba", "face_lock": "Mặt tròn hiền", "costume_default": "Áo dài xanh"}},
        "scenes": [{
            "id": "S01",
            "setting": "BO-1",
            "camera_axis": "A",
            "shot_size": "WS",
            "refs": ["CH-MC", "CH-CUSTOM", "BO-1"],
            "BẮT ĐẦU PROMPT": "CH-MC và CH-CUSTOM đứng trò chuyện.",
            "action_seconds": 3,
        }],
    }
    res_dna = compile_storyboard(dna_doc, brand="K4")
    dna_job = res_dna["vertical"]["jobs"][0]
    check(
        "T2: Khóa DNA CH-MC mặc định + CH-CUSTOM ghi đè",
        "Mẹ chồng" in dna_job["six_locks"]["[CHARACTER LOCK]"]
        and "Áo dài xanh" in dna_job["six_locks"]["[OUTFIT LOCK]"],
    )

    # T3: Khử trùng @mention Thành Phần trùng lặp
    dedup_doc = {
        "title": "Dedup Check",
        "scenes": [{
            "id": "S01",
            "setting": "BO-1",
            "camera_axis": "A",
            "shot_size": "MCU",
            "refs": ["CH-1", "ch-1", "@[node:CH-1]", "BO-1"],
            "ingredients": ["@[node:BO-1]", "CH-1"],
            "BẮT ĐẦU PROMPT": "@[node:CH-1] bước tới bàn cạnh @[node:CH-1] trong @[node:BO-1].",
            "action_seconds": 3,
        }],
    }
    res_dedup = compile_storyboard(dedup_doc, brand="GENERAL")
    dj = res_dedup["vertical"]["jobs"][0]
    mentions_in_comp = RE_NODE_MENTION.findall(dj["composerContent"])
    check(
        "T3: Khử trùng @mention trùng lặp (còn đúng 2, 0 trùng)",
        dj["ingredients"] == ["CH-1", "BO-1"]
        and mentions_in_comp == ["CH-1", "BO-1"]
        and len(dj["audit"]["deduplicated_refs_removed"]) >= 3
        and RE_NODE_MENTION.findall(dj["prompt"]) == [],
        f"mentions={mentions_in_comp}, removed={dj['audit']['deduplicated_refs_removed']}",
    )

    # T4: Kẹp cứng tối đa 3 Ingredients khi đưa 5 refs + giữ SKU_REF
    cap_doc = {
        "title": "Cap 3 Check",
        "scenes": [{
            "id": "S01",
            "setting": "BO-1",
            "camera_axis": "A",
            "shot_size": "CU",
            "refs": ["CH-1", "CH-2", "CH-3", "BO-1", "SP_LTPLUS_CUTOUT.png"],
            "BẮT ĐẦU PROMPT": "CH-1 giới thiệu sản phẩm trên bàn.",
            "action_seconds": 4,
        }],
    }
    res_cap = compile_storyboard(cap_doc, brand="HTPM")
    cj = res_cap["vertical"]["jobs"][0]
    check(
        "T4: Giới hạn tối đa 3 Ingredients & ưu tiên giữ SKU_REF",
        len(cj["ingredient_mentions"]) == 3
        and len(cj["ingredients"]) == 3
        and cj["has_sku_ref"] is True
        and "SP_LTPLUS_CUTOUT" in cj["ingredients"]
        and len(cj["audit"]["dropped_excess_ingredients"]) == 2,
        f"ingredients={cj['ingredients']}, dropped={cj['audit']['dropped_excess_ingredients']}",
    )

    # T5: Tuyệt đối cấm chế độ Khung hình (Start/End), cưỡng bức videoMode="reference"
    frame_doc = {
        "title": "Forbid Frame Mode",
        "scenes": [{
            "id": "S01",
            "videoMode": "frames",
            "mode": "Khung hình",
            "start_frame": "f1.png",
            "end_frame": "f2.png",
            "refs": ["CH-1", "BO-1"],
            "BẮT ĐẦU PROMPT": "Chạy theo khung hình từ đầu tới cuối.",
            "action_seconds": 3,
        }],
    }
    res_frame = compile_storyboard(frame_doc, brand="GENERAL")
    fj = res_frame["vertical"]["jobs"][0]
    check(
        "T5: Cấm chế độ Khung hình Start/End, cưỡng bức Thành phần (reference)",
        fj["videoMode"] == "reference"
        and fj["videoModeLabel"] == "Thành phần"
        and fj["audit"]["forced_reference_mode"] is True
        and res_frame["horizontal"]["jobs"][0]["videoMode"] == "reference",
    )

    # T6: Ưu tiên số 1 Gemini Web Pro (u/0..u/9, 10s/15s) chạy cạn trước
    gem_doc = {
        "title": "Gemini First",
        "accounts": {
            "gemini_web_pro": [
                {"id": "u/0", "remaining": 1},
                {"id": "u/1", "remaining": 2},
            ],
            "google_flow": [{"id": "hangndna@gmail.com", "video": 100, "image": 20}],
        },
        "scenes": [
            {"id": "S01", "refs": ["CH-1"], "BẮT ĐẦU PROMPT": "Cảnh ngắn.", "action_seconds": 4},
            {"id": "S02", "refs": ["CH-1"], "BẮT ĐẦU PROMPT": "Cảnh dài hơn.", "action_seconds": 12},
            {"id": "S03", "refs": ["CH-1"], "BẮT ĐẦU PROMPT": "Cảnh tiếp.", "action_seconds": 5},
        ],
    }
    res_gem = compile_storyboard(gem_doc, brand="GENERAL")
    gj = res_gem["vertical"]["jobs"]
    check(
        "T6: Chạy cạn Gemini Web Pro u/0 -> u/1 trước, đúng bậc 10s/15s",
        gj[0]["provider_routing"]["active_provider"] == "gemini-web-pro"
        and gj[0]["provider_routing"]["active_account"] == "u/0"
        and gj[0]["provider_routing"]["active_clip_seconds"] == 10
        and gj[1]["provider_routing"]["active_account"] == "u/1"
        and gj[1]["provider_routing"]["active_clip_seconds"] == 15
        and gj[2]["provider_routing"]["active_account"] == "u/1",
    )

    # T7: Khi u/0..u/9 cạn hết 100% -> chuyển sang Google Flow Thành phần
    exhaust_gem = {
        "title": "Cascade to Flow",
        "accounts": {
            "gemini_web_pro": [{"id": f"u/{i}", "remaining": 0, "exhausted": True} for i in range(10)],
        },
        "scenes": [{"id": "S01", "refs": ["CH-1", "BO-1"], "BẮT ĐẦU PROMPT": "Cảnh 1.", "action_seconds": 4}],
    }
    res_flow = compile_storyboard(exhaust_gem, brand="K4")
    flj = res_flow["vertical"]["jobs"][0]
    check(
        "T7: Cạn u/0..u/9 -> chuyển sang Google Flow Thành phần + loại capcut274 mặc định",
        flj["provider_routing"]["active_provider"] == "google-flow-ingredients"
        and flj["provider_routing"]["active_account"] == "hangndna@gmail.com"
        and flj["provider_routing"]["videoMode"] == "reference"
        and any("capcut274" in x["account"] for x in flj["provider_routing"]["excluded_flow_accounts"]),
    )

    # T8: Loại tài khoản Flow khi video < 20 hoặc image < 5 và xoay nick mid-batch
    rot_doc = {
        "title": "Flow Rotation Thresholds",
        "accounts": {
            "gemini_web_pro": [{"id": "u/0", "remaining": 0}],
            "google_flow": [
                {"id": "capcut274@gmail.com", "video": 0, "image": 0},
                {"id": "low_vid@gmail.com", "video": 19, "image": 50},
                {"id": "low_img@gmail.com", "video": 80, "image": 4},
                {"id": "nick_mid@gmail.com", "video": 25, "image": 10, "cost_per_scene": 10},
                {"id": "nick_backup@gmail.com", "video": 60, "image": 20, "cost_per_scene": 10},
            ],
        },
        "scenes": [
            {"id": "S01", "refs": ["CH-1"], "BẮT ĐẦU PROMPT": "Cảnh A.", "action_seconds": 4},
            {"id": "S02", "refs": ["CH-1"], "BẮT ĐẦU PROMPT": "Cảnh B.", "action_seconds": 4},
        ],
    }
    res_rot = compile_storyboard(rot_doc, brand="HTPM")
    rj = res_rot["vertical"]["jobs"]
    excluded_ids = {x["account"] for x in res_rot["account_snapshot"]["flow_excluded_accounts"]}
    check(
        "T8: Loại capcut274, video<20, image<5 và xoay nick mid-batch",
        rj[0]["provider_routing"]["active_account"] == "nick_mid@gmail.com"
        and rj[1]["provider_routing"]["active_account"] == "nick_backup@gmail.com"
        and {"capcut274@gmail.com", "low_vid@gmail.com", "low_img@gmail.com"} <= excluded_ids,
        f"accts={[rj[0]['provider_routing']['active_account'], rj[1]['provider_routing']['active_account']]}, excl={excluded_ids}",
    )

    # T9: Dự phòng cuối Muse khi cả Gemini lẫn Flow đều cạn / dưới ngưỡng
    muse_doc = {
        "title": "Muse Fallback",
        "accounts": {
            "gemini_web_pro": [{"id": "u/0", "remaining": 0}],
            "google_flow": [
                {"id": "capcut274@gmail.com", "video": 0, "image": 0},
                {"id": "hangndna@gmail.com", "video": 15, "image": 10},
            ],
        },
        "scenes": [{"id": "S01", "refs": ["CH-1", "BO-1"], "BẮT ĐẦU PROMPT": "Cảnh cuối.", "action_seconds": 4}],
    }
    res_muse = compile_storyboard(muse_doc, brand="GENERAL")
    mj = res_muse["vertical"]["jobs"][0]
    check(
        "T9: Cạn Gemini & Flow (<20) -> dự phòng Muse vẫn giữ referenceNodeIds",
        mj["provider_routing"]["active_provider"] == "muse-video"
        and mj["provider_routing"]["provider_id"] == "muse::muse-video"
        and mj["referenceNodeIds"] == ["CH-1", "BO-1"],
    )

    # T10: Cổng Chặn Thép Chống Hộp Giả khi đã kín 3 slot diễn viên + bối cảnh mà không có SKU_REF
    fake_box_doc = {
        "title": "Steel Packshot Gate",
        "scenes": [{
            "id": "S01",
            "setting": "BO-1",
            "camera_axis": "A",
            "shot_size": "WS",
            "refs": ["CH-MC", "CH-CD", "BO-1"],
            "BẮT ĐẦU PROMPT": "CH-MC đặt hộp sản phẩm và lọ kem bên cạnh túi quà trên bàn gỗ.",
            "CHỐT KHÔNG GIAN & VỊ TRÍ": "Có gói bột đặt góc bàn.",
            "dialogue": [{"speaker": "CH-MC", "text": "Cầm lọ thuốc này cất đi."}],
            "action_seconds": 2,
        }],
    }
    res_fb = compile_storyboard(fake_box_doc, brand="K4")
    fbj = res_fb["vertical"]["jobs"][0]
    prompt_without_lock = fbj["prompt"].replace(PACKSHOT_LOCK, "")
    check(
        "T10: Kín 3 slot không SKU_REF -> xóa sạch từ hộp/lọ/gói & chèn khóa mặt bàn trống",
        fbj["audit"]["slots_full_without_sku"] is True
        and fbj["audit"]["anti_fake_packshot_locked"] is True
        and PACKSHOT_LOCK in fbj["prompt"]
        and len(fbj["audit"]["removed_packshot_terms"]) >= 4
        and not RE_PACKSHOT_TERMS.search(prompt_without_lock),
        f"removed={fbj['audit']['removed_packshot_terms']}, leaked={RE_PACKSHOT_TERMS.findall(prompt_without_lock)}",
    )

    # T11: Có SKU_REF thật (SP_*_CUTOUT.png) -> giữ nguyên mô tả sản phẩm & không chèn câu bàn trống
    real_sku_doc = {
        "title": "Authentic SKU",
        "scenes": [{
            "id": "S01",
            "refs": ["CH-CTH", "BO-1", "SP_LTPLUS_CUTOUT.png"],
            "BẮT ĐẦU PROMPT": "CH-CTH nâng nhẹ hộp sản phẩm trên bục sáng.",
            "action_seconds": 4,
        }],
    }
    res_sku = compile_storyboard(real_sku_doc, brand="HTPM")
    sj = res_sku["vertical"]["jobs"][0]
    check(
        "T11: Có SP_*_CUTOUT.png -> giữ nguyên từ sản phẩm & không chèn khóa bàn trống",
        sj["has_sku_ref"] is True
        and sj["audit"]["anti_fake_packshot_locked"] is False
        and "hộp sản phẩm" in sj["prompt"]
        and PACKSHOT_LOCK not in sj["prompt"]
        and "[PRODUCT LOCK]" in sj["six_locks"],
    )

    # T12: Ảnh giả (box.png, PR-1) KHÔNG vượt qua kiểm tra SKU_REF
    trick_doc = {
        "title": "Fake Ref Rejection",
        "scenes": [{
            "id": "S01",
            "refs": ["CH-1", "BO-1", "box.png"],
            "BẮT ĐẦU PROMPT": "Đưa chai nước và hộp thuốc ra bàn.",
            "action_seconds": 3,
        }],
    }
    res_trick = compile_storyboard(trick_doc, brand="K4")
    tj = res_trick["vertical"]["jobs"][0]
    check(
        "T12: box.png không phải SKU_REF -> vẫn kích hoạt Cổng Chặn Hộp Giả",
        tj["has_sku_ref"] is False
        and tj["audit"]["anti_fake_packshot_locked"] is True
        and PACKSHOT_LOCK in tj["prompt"]
        and "chai nước" not in tj["prompt"],
    )

    # T13: Bảo toàn ranh giới từ tiếng Việt khi quét xóa từ bao bì
    scrubbed_safe, found_safe = scrub_packshot_terms("Nhân viên lọc nước, chọn lựa kỹ, gọi điện báo hợp đồng long lanh.")
    check(
        "T13: Không cắt nhầm từ Việt gần âm (lọc, chọn, gọi, hợp, long)",
        found_safe == [] and "lọc nước" in scrubbed_safe and "hợp đồng" in scrubbed_safe and "long lanh" in scrubbed_safe,
        f"found={found_safe}, text={scrubbed_safe}",
    )

    # T14: AVPM chặn 100% từ khóa Bling / Sparkles / Nha Trang
    avpm_doc = {
        "title": "AVPM Guard",
        "scenes": [{
            "id": "S01",
            "setting": "Bếp nhà sạch ở Nha Trang",
            "refs": ["CH-CH", "BO-1", "SP_AVPROTEIN_CUTOUT.png"],
            "BẮT ĐẦU PROMPT": "Chị Hằng pha gói bột dưới hiệu ứng Bling-Bling, sparkles, glitter và kim tuyến lấp lánh tại biển Nha Trang.",
            "dialogue": [{"speaker": "CH-CH", "text": "Sáng nay tại Nha Trang thật rạng rỡ bling."}],
            "action_seconds": 2.4,
        }],
    }
    res_avpm = compile_storyboard(avpm_doc, brand="AVPM")
    aj = res_avpm["vertical"]["jobs"][0]
    lower_out = (aj["prompt"] + "\n" + aj["composerContent"]).casefold()
    check(
        "T14: AVPM chặn 100% Bling / Sparkles / Glitter / Kim tuyến / Nha Trang",
        "bling" not in lower_out
        and "sparkle" not in lower_out
        and "glitter" not in lower_out
        and "kim tuyến" not in lower_out
        and "lấp lánh" not in lower_out
        and "nha trang" not in lower_out
        and len(aj["audit"]["avpm_blocked_terms"]) >= 5,
        f"blocked={aj['audit']['avpm_blocked_terms']}",
    )

    # T15: calc_optimal_flow_seconds tính chuẩn xác & kẹp [1..15]
    s_silent = calc_optimal_flow_seconds([], action_seconds=2)
    s_speech = calc_optimal_flow_seconds([("CH-1", "Con về rồi à? Mẹ cứ tưởng tối nay con lại ăn ở ngoài.")], action_seconds=0.6)
    s_clamp = calc_optimal_flow_seconds([("CH-1", " ".join(["tiếng"] * 80))], action_seconds=2)
    check(
        "T15: calc_optimal_flow_seconds khớp thoại (2s, 5s, clamp 15s)",
        s_silent == 2 and s_speech == 5 and s_clamp == 15,
        f"got=({s_silent}, {s_speech}, {s_clamp})",
    )

    # T16 & T17: Xuất 2 gói Batch JSON độc lập qua CLI trên sample_k4_storyboard.json
    with TemporaryDirectory() as td:
        tmp_dir = Path(td)
        rc = main([
            "--storyboard-json", str(sample_path),
            "--brand", "K4",
            "--out-dir", str(tmp_dir),
        ])
        v_file = tmp_dir / "batch_9x16_vertical.json"
        h_file = tmp_dir / "batch_16x9_ngang.json"
        v_data = json.loads(v_file.read_text(encoding="utf-8")) if v_file.is_file() else {}
        h_data = json.loads(h_file.read_text(encoding="utf-8")) if h_file.is_file() else {}

        check(
            "T16: Xuất 2 gói Batch JSON độc lập (9:16 1080x1920 & 16:9 Ngang\\ 1920x1080)",
            rc == 0
            and v_file.is_file()
            and h_file.is_file()
            and v_data.get("resolution") == "1080x1920"
            and v_data.get("target_subdir") == ""
            and h_data.get("resolution") == "1920x1080"
            and h_data.get("target_subdir") == "Ngang\\"
            and all("Ngang" in j["outPath"] for j in h_data.get("jobs", [])),
        )
        check(
            "T17: Tương thích 100% sample_k4_storyboard.json (5 cảnh, WS/MLS 2/5)",
            len(v_data.get("jobs", [])) == 5
            and len(h_data.get("jobs", [])) == 5
            and v_data.get("summary", {}).get("ws_mls_count") == 2
            and v_data.get("summary", {}).get("continuity_errors") == [],
        )

    # T18: Phát hiện lỗi nhảy trục 180° & lệch vị trí continuity
    axis_jump_doc = {
        "title": "Axis Jump Test",
        "scenes": [
            {
                "id": "S01", "setting": "BO-1", "camera_axis": "A", "shot_size": "WS",
                "refs": ["CH-1", "CH-2", "BO-1"],
                "BẮT ĐẦU PROMPT": "Cảnh 1.",
                "start_positions": {"CH-1": {"side": "left", "place": "ghế"}, "CH-2": {"side": "right", "place": "cửa"}},
                "end_positions": {"CH-1": {"side": "left", "place": "ghế"}, "CH-2": {"side": "right", "place": "cửa"}},
                "action_seconds": 2,
            },
            {
                "id": "S02", "setting": "BO-1", "camera_axis": "B", "shot_size": "CU",
                "refs": ["CH-1", "CH-2", "BO-1"],
                "BẮT ĐẦU PROMPT": "Cảnh 2 nhảy trục.",
                "start_positions": {"CH-1": {"side": "right", "place": "ghế"}, "CH-2": {"side": "left", "place": "cửa"}},
                "end_positions": {"CH-1": {"side": "right", "place": "ghế"}, "CH-2": {"side": "left", "place": "cửa"}},
                "action_seconds": 2,
            },
        ],
    }
    res_jump = compile_storyboard(axis_jump_doc, brand="K4")
    check(
        "T18: Phát hiện lỗi nhảy trục 180° & đảo trái/phải qua điểm cắt",
        len(res_jump["continuity_errors"]) >= 2
        and any("180°" in e for e in res_jump["continuity_errors"]),
        f"errors={res_jump['continuity_errors']}",
    )

    print("=== V14 Six-Lock & Ingredient Compiler — Self-Test ===")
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
        description="Trình biên dịch 6 Khối Khóa, Khử Trùng 3 Ingredients & Tách Kép 9:16 / Ngang 16:9 (V14).",
    )
    parser.add_argument(
        "--storyboard-json",
        type=Path,
        help="Đường dẫn tệp storyboard JSON UTF-8 (tương thích schema flow_storyboard_compiler.py).",
    )
    parser.add_argument(
        "--brand",
        type=str.upper,
        choices=list(VALID_BRANDS),
        default="GENERAL",
        help="Nhãn hàng áp dụng khóa & kiểm duyệt: K4, HTPM, AVPM, GENERAL.",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        help="Thư mục xuất 2 gói Batch JSON độc lập (batch_9x16_vertical.json và batch_16x9_ngang.json).",
    )
    parser.add_argument(
        "--self-test",
        action="store_true",
        help="Chạy bộ kiểm định tự động >= 15 test cases V14.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    _ensure_utf8_streams()
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.self_test:
        return run_self_test()

    if not args.storyboard_json:
        parser.error("Cần truyền --storyboard-json hoặc --self-test.")

    source = args.storyboard_json.resolve()
    if not source.is_file():
        print(f"LỖI: Không tìm thấy tệp storyboard JSON: {source}", file=sys.stderr)
        return 1

    try:
        document = json.loads(source.read_text(encoding="utf-8-sig"))
        out_dir = (args.out_dir or (source.parent / "compiled_v14")).resolve()
        result = compile_storyboard(document, brand=args.brand, out_dir=out_dir)
        vertical_path = out_dir / "batch_9x16_vertical.json"
        horizontal_path = out_dir / "batch_16x9_ngang.json"
        write_json_atomic(vertical_path, result["vertical"])
        write_json_atomic(horizontal_path, result["horizontal"])
    except json.JSONDecodeError as exc:
        print(f"LỖI: JSON sai cú pháp dòng {exc.lineno}, cột {exc.colno}: {exc.msg}", file=sys.stderr)
        return 1
    except (OSError, UnicodeError, ValueError) as exc:
        print(f"LỖI: {exc}", file=sys.stderr)
        return 1

    v_sum = result["vertical"]["summary"]
    print(
        f"Biên dịch V14 thành công [{args.brand}]: {v_sum['total_scenes']} cảnh, "
        f"WS/MLS {v_sum['ws_mls_count']}/{v_sum['total_scenes']} ({v_sum['ws_mls_ratio']:.1%})."
    )
    print(f"Batch 9:16 dọc (1080x1920): {vertical_path}")
    print(f"Batch 16:9 ngang (1920x1080, Ngang\\): {horizontal_path}")
    if result["continuity_errors"]:
        for err in result["continuity_errors"]:
            print(f"CẢNH BÁO CONTINUITY: {err}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
