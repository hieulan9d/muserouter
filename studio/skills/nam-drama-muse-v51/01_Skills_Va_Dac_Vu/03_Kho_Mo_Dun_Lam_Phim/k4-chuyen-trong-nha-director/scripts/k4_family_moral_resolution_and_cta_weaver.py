# -*- coding: utf-8 -*-
"""K4 Family Moral Resolution & Subtle Health Gift CTA Weaver (Siêu Kỹ Năng #61 — V27).

Biên kịch & kiểm định **Hồi 5 — Hóa Giải Tình Thân & Đưa Quà Sức Khỏe Tinh Tế**
cho dòng phim ngắn gia đình K4 (*Chuyện Trong Nhà / Mẹ Chồng Nàng Dâu — HTPM / AVPM*):

  1. Đọc tóm tắt Hồi 4 (`--act4-summary-json`: chấp nhận cả Summary JSON, Timed Beats
     V23, hoặc Tập K4 JSON Hồi 1..4), trích xuất vai vế (`elder`, `victim`, `culprit`),
     nút thắt/tang vật đã thu hồi và thời điểm kết thúc Hồi 4.
  2. Lên khung nhịp Hồi 5 theo khung hình (`--fps 24` mặc định) tới tổng thời lượng
     `--total-duration-sec` (mặc định `45s`):
     - Tách riêng nhịp **Hóa giải & Xin lỗi** (mặt bàn trống gọn gàng, 0% sản phẩm)
       trước nhịp **Trao quà sức khỏe tinh tế** & **Câu kết tình thân**.
     - Khóa cứng mọi cảnh có sản phẩm chỉ xuất hiện sau mốc **>= 70% tổng thời lượng**.
     - Căn tỷ lệ cảnh Toàn `WS/MLS` 25%–35% và nhịp sóng (Wave Pacing) khi ghép tập.
  3. Sinh lời thoại gia đình Việt ấm áp (`--dialect bac|nam`), căn khớp âm tiết Lip-Sync
     (`--wpm 155`) để 0% nuốt chữ cuối câu và **chặn tuyệt đối**:
     - Thoại quảng cáo cứng / bán hàng thô (`ACT5_HARD_SELL_AD_FORBIDDEN`).
     - Câu cam kết chữa bệnh / đặc trị (`ACT5_MEDICAL_CLAIM_FORBIDDEN`).
     - Văn dịch máy / thuyết giảng sáo rỗng (`ACT5_AI_TRANSLATIONESE_OR_PREACHY`).
  4. Bắt buộc đính kèm ảnh sản phẩm thật **`SP_<TEN>_CUTOUT.png`** trong mảng **`refs`**
     của mọi cảnh trao quà Hồi 5 (`ACT5_REFS_MISSING_SKU_CUTOUT`), chặn hộp trắng/giả.
  5. Tuân thủ chuẩn Studio V27:
     - `0% Bling` cho nhãn hàng An Vượng Pharma (`AVPM`).
     - 5 Vùng Đen Cấm `9:16` (`1080×1920`, vùng trắng `X=54..884, Y=250..1545`).
     - Tạo riêng 2 lượt Flow chế độ Thành phần (`9:16` + `16:9`) và tên bàn giao chuẩn
       `<YYMMDD> <Thương hiệu> <tên tiếng Việt> final.mp4` & `Ngang\\...`.

Cách dùng (Python 3.11, UTF-8, thư viện chuẩn):
  python -X utf8 scripts/k4_family_moral_resolution_and_cta_weaver.py --self-test
  python -X utf8 scripts/k4_family_moral_resolution_and_cta_weaver.py ^
      --act4-summary-json act4_summary.json ^
      --sku SP_HTPM_SAMPLE_CUTOUT.png --brand HTPM ^
      --total-duration-sec 45 --out-act5-json act5_out.json
"""
from __future__ import annotations

import argparse
import contextlib
import copy
import datetime as _dt
import io
import json
import math
import os
import re
import sys
import tempfile
from pathlib import Path
from typing import Any

for _stream in (sys.stdout, sys.stderr):
    if _stream is not None and hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception:
            pass

VERSION = "V27"
SCHEMA_VERSION = "K4_FAMILY_MORAL_RESOLUTION_CTA_V27"

SUPPORTED_BRANDS = ("HTPM", "AVPM")
SUPPORTED_DIALECTS = ("bac", "nam")
DEFAULT_FPS = 24.0
DEFAULT_TOTAL_DURATION_S = 45.0
DEFAULT_WPM = 155.0
PRODUCT_TAIL_RATIO = 0.70
MIN_ACT5_BUDGET_S = 4.0
FLOW_MAX_CLIP_S = 15.0

LEAD_IN_S = 0.28
TAIL_PAD_S = 0.37
COMMA_PAUSE_S = 0.16
SENTENCE_PAUSE_S = 0.28
ELLIPSIS_PAUSE_S = 0.34
MAX_WPM_RATIO = 1.15

WIDE_SHOTS = {"EWS", "WS", "LS", "MLS"}
SHOT_SIZES = {"EWS", "WS", "LS", "MLS", "MS", "MCU", "CU", "ECU", "OTS", "INSERT"}
TABLE_LOCK_PHRASE = "mặt bàn trống gọn gàng"
TABLE_LOCK_PROMPT = "mặt bàn trống gọn gàng, tuyệt đối không hộp, lọ hay chai sản phẩm giả."

SKU_RE = re.compile(r"^SP_[A-Za-z0-9][A-Za-z0-9_\-]*_CUTOUT\.png$")
DELIVERY_BASENAME_RE = re.compile(r"^\d{6}\s+[A-Za-z0-9À-ỹ\-_]+\s+.+\s+final\.mp4$")
SCREAMING_NAME_RE = re.compile(r"^[A-Z0-9_]+(?:_FINAL)?\.mp4$")

# 5 Vùng Đen Cấm 9:16 (Canvas 1080x1920)
CANVAS_W = 1080
CANVAS_H = 1920
SAFE_X_MIN = 54
SAFE_X_MAX_LOWER = 884
SAFE_X_MAX_UPPER = 1024
SAFE_Y_MIN = 250
SAFE_Y_MAX = 1545
LOWER_HALF_Y = 860

AVPM_BLING_PATTERNS = (
    re.compile(r"\bbling\b", re.IGNORECASE),
    re.compile(r"\bglitter\b", re.IGNORECASE),
    re.compile(r"\bsparkle_burst\b", re.IGNORECASE),
    re.compile(r"\bgold_bling\b", re.IGNORECASE),
    re.compile(r"kim\s+tuyến", re.IGNORECASE),
    re.compile(r"pháo\s+hoa", re.IGNORECASE),
    re.compile(r"bling\s*text", re.IGNORECASE),
)

WHITE_BOX_PHRASES = (
    "hộp trắng",
    "hop trang",
    "hộp trơn",
    "hop tron",
    "hộp không nhãn",
    "hop khong nhan",
    "hộp trống chữ",
    "hop trong chu",
    "hộp giả",
    "hop gia",
    "hộp rỗng",
    "lọ trắng",
    "lo trang",
    "chai trắng",
    "chai trang",
    "white box",
    "blank box",
    "unlabeled box",
    "unlabelled box",
    "plain box",
    "dummy box",
    "placeholder box",
    "no-label box",
)

MEDICAL_CLAIM_PATTERNS = (
    re.compile(r"chữa\s+(?:khỏi|dứt|bệnh)", re.IGNORECASE),
    re.compile(r"điều\s+trị\s+(?:dứt\s+điểm|khỏi|bệnh)", re.IGNORECASE),
    re.compile(r"trị\s+dứt\s+điểm", re.IGNORECASE),
    re.compile(r"\bđặc\s+trị\b", re.IGNORECASE),
    re.compile(r"cam\s+kết\s+khỏi\s+100%", re.IGNORECASE),
    re.compile(r"hết\s+(?:sạch|hẳn)\s+bệnh", re.IGNORECASE),
    re.compile(r"thần\s+dược", re.IGNORECASE),
)

HARD_SELL_PATTERNS = (
    re.compile(r"mua\s+ngay(?:\s+hôm\s+nay)?", re.IGNORECASE),
    re.compile(r"chốt\s+đơn(?:\s+ngay)?", re.IGNORECASE),
    re.compile(r"giỏ\s+hàng\s*(?:vàng|góc\s+trái)?", re.IGNORECASE),
    re.compile(r"giảm\s+(?:giá\s+)?\d+\s*%", re.IGNORECASE),
    re.compile(r"giá\s+(?:chỉ|ưu\s+đãi)\s*(?:còn)?\s*\d+", re.IGNORECASE),
    re.compile(r"(?:inbox|nhắn\s+tin|comment|bình\s+luận)\s+(?:đặt\s+hàng|sđt|số\s+điện\s+thoại|mua)", re.IGNORECASE),
    re.compile(r"link\s+(?:mua|sản\s+phẩm)\s+(?:ở\s+)?(?:bên\s+dưới|tiểu\s+sử|bio)", re.IGNORECASE),
    re.compile(r"(?:săn\s+deal|flash\s*sale|voucher|miễn\s+phí\s+ship|freeship)", re.IGNORECASE),
    re.compile(r"công\s+dụng\s+(?:vượt\s+trội|tuyệt\s+vời)\s+(?:giúp|gồm)", re.IGNORECASE),
    re.compile(r"thành\s+phần\s+(?:chính\s+)?gồm", re.IGNORECASE),
    re.compile(r"số\s*1\s+(?:việt\s+nam|thị\s+trường)", re.IGNORECASE),
    re.compile(r"hotline\s+(?:đặt\s+mua|tư\s+vấn)\s*\d", re.IGNORECASE),
    re.compile(r"ưu\s+đãi\s+duy\s+nhất", re.IGNORECASE),
    re.compile(r"bấm\s+(?:vào\s+)?(?:giỏ|link)", re.IGNORECASE),
)

AI_PREACHY_CLICHE_PATTERNS = (
    re.compile(r"cảm\s+thấy\s+(?:vô\s+cùng|hết\s+sức|rất)\s+(?:hối\s+hận|thất\s+vọng|biết\s+ơn)", re.IGNORECASE),
    re.compile(r"hành\s+vi\s+(?:của|không\s+thể\s+chấp\s+nhận)", re.IGNORECASE),
    re.compile(r"qua\s+câu\s+chuyện\s+này\s+chúng\s+ta", re.IGNORECASE),
    re.compile(r"rút\s+ra\s+bài\s+học\s+sâu\s+sắc", re.IGNORECASE),
    re.compile(r"sự\s+hiểu\s+lầm\s+đáng\s+tiếc", re.IGNORECASE),
    re.compile(r"một\s+cách\s+rõ\s+ràng", re.IGNORECASE),
)

SIDE_VI = {"left": "bên trái khung", "right": "bên phải khung", "center": "giữa khung"}
_TOKEN_RE = re.compile(r"[0-9A-Za-zÀ-ỹ]+(?:-[0-9A-Za-zÀ-ỹ]+)*", re.UNICODE)


# --------------------------------------------------------------------------------------
# Tiện ích chuẩn hóa, đếm âm tiết, vùng an toàn & đặt tên bàn giao
# --------------------------------------------------------------------------------------
def _norm(text: Any) -> str:
    return re.sub(r"\s+", " ", str(text or "").strip().lower())


def _frames_to_tc(frame_idx: int, fps: float) -> str:
    nom = max(1, round(fps))
    total_sec, ff = divmod(max(0, int(frame_idx)), nom)
    hh, rem = divmod(total_sec, 3600)
    mm, ss = divmod(rem, 60)
    return f"{hh:02d}:{mm:02d}:{ss:02d}:{ff:02d}"


def normalize_brand(cli_brand: str | None, payload: dict[str, Any] | None = None) -> str:
    raw = str(cli_brand or (payload or {}).get("brand") or "").strip()
    if not raw:
        hay = " ".join(
            str((payload or {}).get(k) or "") for k in ("sku_ref", "sku", "episode_id", "title")
        ).upper()
        if "AVPM" in hay or "AN VƯỢNG" in hay or "AN VUONG" in hay:
            return "AVPM"
        return "HTPM"
    up = raw.upper().replace("-", "_").replace(" ", "_")
    if "AVPM" in up or "AN_VUONG" in up or "AN_VƯỢNG" in up:
        return "AVPM"
    if "HTPM" in up or "HANG_THU" in up or "HẰNG_THU" in up:
        return "HTPM"
    raise ValueError(f"Thương hiệu chỉ hỗ trợ HTPM hoặc AVPM, nhận {raw!r}.")


def resolve_date_yymmdd(payload: dict[str, Any], cli_date: str | None = None) -> str:
    val = str(cli_date or payload.get("date_yymmdd") or "").strip()
    if re.fullmatch(r"\d{6}", val):
        return val
    return _dt.datetime.now().strftime("%y%m%d")


def _clean_title_for_filename(title: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|]+', " ", str(title or "").strip())
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned or "Tập K4"


def _find_white_box_phrase(text: str) -> str | None:
    raw = str(text or "")
    variants = (_norm(raw), _norm(raw.replace("_", " ").replace("-", " ")))
    for v in variants:
        low = f" {v} "
        for phrase in WHITE_BOX_PHRASES:
            if phrase in low:
                return phrase
    return None


def resolve_sku_spec(
    sku_arg: str | None,
    brand: str,
    sku_path_arg: str | None = None,
    payload: dict[str, Any] | None = None,
) -> tuple[str, str | None, list[tuple[str, str]]]:
    """Chuẩn hóa & khóa chặt mã ảnh tách nền SP_<TEN>_CUTOUT.png."""
    issues: list[tuple[str, str]] = []
    raw = str(
        sku_arg
        or (payload or {}).get("sku_ref")
        or (payload or {}).get("sku")
        or ""
    ).strip()
    explicit_path = str(sku_path_arg or (payload or {}).get("sku_ref_path") or "").strip() or None

    if not raw:
        issues.append(("PRODUCT_SKU_MISSING", "Thiếu tham số --sku (bắt buộc SP_<TEN>_CUTOUT.png)."))
        return "", explicit_path, issues

    wb = _find_white_box_phrase(raw)
    if wb:
        issues.append(("WHITE_BOX_NO_SKU", f"--sku chứa cụm hộp giả '{wb}' ({raw!r})."))
        return "", explicit_path, issues

    if not explicit_path and ("/" in raw or "\\" in raw):
        explicit_path = raw
    base = os.path.basename(raw)

    if SKU_RE.match(base):
        return base, explicit_path, issues

    # Nếu truyền có đuôi ảnh nhưng không đúng chuẩn SP_*_CUTOUT.png -> báo lỗi ngay
    if "." in base:
        issues.append((
            "PRODUCT_SKU_FORMAT",
            f"Tệp ảnh sản phẩm {base!r} không đúng mẫu bắt buộc SP_<TEN>_CUTOUT.png.",
        ))
        return base, explicit_path, issues

    # Cho phép truyền mã SKU gọn (vd: ROMANCE_LOVE -> SP_HTPM_ROMANCE_LOVE_CUTOUT.png)
    code = re.sub(r"[^A-Za-z0-9_\-]+", "_", base).strip("_-").upper()
    if not code or code in {"SP", "CUTOUT", "SP_CUTOUT"}:
        issues.append(("PRODUCT_SKU_FORMAT", f"Mã SKU {raw!r} không hợp lệ để tạo SP_<TEN>_CUTOUT.png."))
        return "", explicit_path, issues
    if code.startswith("SP_"):
        code = code[3:]
    if code.endswith("_CUTOUT"):
        code = code[:-7]
    if not code:
        issues.append(("PRODUCT_SKU_FORMAT", f"Mã SKU {raw!r} rỗng phần tên sản phẩm."))
        return "", explicit_path, issues
    if not (code.startswith(f"{brand}_") or code.startswith("HTPM_") or code.startswith("AVPM_")):
        code = f"{brand}_{code}"
    return f"SP_{code}_CUTOUT.png", explicit_path, issues


def sku_display_label(sku_basename: str) -> str:
    """Chuyển SP_HTPM_ROMANCE_LOVE_CUTOUT.png -> tên gọi tự nhiên gọn gàng."""
    core = re.sub(r"^SP_", "", sku_basename)
    core = re.sub(r"_CUTOUT\.png$", "", core, flags=re.IGNORECASE)
    core = re.sub(r"^(?:HTPM|AVPM)_", "", core, flags=re.IGNORECASE)
    words = [w for w in core.replace("-", "_").split("_") if w]
    if not words:
        return "quà sức khỏe"
    return " ".join(w.capitalize() if w.isalpha() else w for w in words)


def count_vietnamese_syllables(text: str) -> int:
    """Đếm số âm tiết thực tế trong câu thoại tiếng Việt (bỏ chỉ dẫn ngoặc)."""
    cleaned = re.sub(r"\[[^\]]*\]|\([^)]*\)", " ", str(text or ""))
    tokens = _TOKEN_RE.findall(cleaned)
    total = 0
    for tok in tokens:
        if "-" in tok:
            total += sum(1 for part in tok.split("-") if part)
        elif tok.isdigit():
            total += max(1, min(4, len(tok)))
        else:
            total += 1
    return total


def estimate_speech_timing(text: str, wpm: float = DEFAULT_WPM) -> dict[str, Any]:
    syl = count_vietnamese_syllables(text)
    if syl == 0:
        return {
            "syllables": 0,
            "speech_core_s": 0.0,
            "internal_pause_s": 0.0,
            "required_clip_s": 0.0,
        }
    cleaned = re.sub(r"\[[^\]]*\]|\([^)]*\)", " ", str(text or "")).strip()
    commas = len(re.findall(r"[,;—:]", cleaned))
    ellipses = len(re.findall(r"…|\.\.\.", cleaned))
    trimmed = re.sub(r"[.!?…]+$", "", cleaned)
    mid_stops = len(re.findall(r"[.!?]", trimmed))
    internal_pause_s = commas * COMMA_PAUSE_S + ellipses * ELLIPSIS_PAUSE_S + mid_stops * SENTENCE_PAUSE_S
    speech_core_s = round(syl * (60.0 / wpm) + internal_pause_s, 3)
    required_clip_s = round(LEAD_IN_S + speech_core_s + TAIL_PAD_S, 3)
    return {
        "syllables": syl,
        "speech_core_s": speech_core_s,
        "internal_pause_s": round(internal_pause_s, 3),
        "required_clip_s": required_clip_s,
    }


def build_delivery_spec(payload: dict[str, Any], brand: str, date_yymmdd: str) -> dict[str, Any]:
    title = _clean_title_for_filename(str(payload.get("title") or payload.get("episode_id") or "Tập K4"))
    vert = f"{date_yymmdd} {brand} {title} final.mp4"
    horiz = f"Ngang\\{vert}"
    return {
        "date_yymmdd": date_yymmdd,
        "brand": brand,
        "vietnamese_title": title,
        "vertical_9x16_filename": vert,
        "horizontal_16x9_relative_path": horiz,
        "safe_zone_9x16": {
            "canvas_width": CANVAS_W,
            "canvas_height": CANVAS_H,
            "safe_x_min": SAFE_X_MIN,
            "safe_x_max": SAFE_X_MAX_LOWER,
            "safe_y_min": SAFE_Y_MIN,
            "safe_y_max": SAFE_Y_MAX,
            "lower_half_y_threshold": LOWER_HALF_Y,
            "upper_right_x_max": SAFE_X_MAX_UPPER,
            "recommended_capcut_transform_x_lower": 0.0,
        },
        "avpm_zero_bling_active": brand == "AVPM",
    }


def validate_delivery_filename(path_str: str, aspect: str = "9:16") -> list[tuple[str, str]]:
    issues: list[tuple[str, str]] = []
    norm_path = str(path_str or "").strip().replace("/", "\\")
    if not norm_path:
        return [("DELIVERY_NAMING_INVALID", "Đường dẫn bàn giao bị rỗng.")]
    parts = [p for p in norm_path.split("\\") if p]
    base = parts[-1]
    if SCREAMING_NAME_RE.match(base):
        issues.append((
            "DELIVERY_NAMING_INVALID",
            f"Cấm đặt tên IN_HOA_GACH_DUOI ({base!r}); phải dùng '<YYMMDD> <Thương hiệu> <tên tiếng Việt> final.mp4'.",
        ))
    elif not DELIVERY_BASENAME_RE.match(base):
        issues.append((
            "DELIVERY_NAMING_INVALID",
            f"Tên file {base!r} chưa đúng mẫu '<YYMMDD> <Thương hiệu> <tên tiếng Việt> final.mp4'.",
        ))
    if aspect == "16:9":
        parent = parts[-2] if len(parts) >= 2 else ""
        if parent.lower() != "ngang":
            issues.append((
                "HORIZONTAL_DIR_INVALID",
                f"Bản ngang 16:9 ({norm_path!r}) bắt buộc đặt trong thư mục con 'Ngang\\'.",
            ))
    return issues


def validate_safe_zone_9x16_box(box: dict[str, Any]) -> list[tuple[str, str]]:
    """Kiểm định khung chữ/CTA 9:16 (1080×1920) chống chạm 5 Vùng Đen Cấm."""
    issues: list[tuple[str, str]] = []
    if "transform_y" in box or "transform_x" in box:
        ty = float(box.get("transform_y", 0.0))
        tx = float(box.get("transform_x", 0.0))
        width_px = float(box.get("width_px", 680.0))
        if ty > 0.74:
            issues.append(("SAFEZONE_9X16_TOP_BLACKOUT", f"CapCut transform_y={ty:.2f} > +0.74 lọt Vùng Đen Đỉnh (Y=0..248px)."))
        if ty < -0.61:
            issues.append(("SAFEZONE_9X16_BOTTOM_BLACKOUT", f"CapCut transform_y={ty:.2f} < -0.61 lọt Vùng Đen Đáy (Y=1548..1920px)."))
        if ty <= 0.10:
            center_x = 540.0 + tx * 540.0
            left_x = center_x - width_px / 2.0
            right_x = center_x + width_px / 2.0
            if left_x < SAFE_X_MIN:
                issues.append(("SAFEZONE_9X16_LEFT_MARGIN", f"Mép trái CapCut={left_x:.0f}px < {SAFE_X_MIN}px."))
            if right_x > SAFE_X_MAX_LOWER:
                issues.append(("SAFEZONE_9X16_RIGHT_BUTTON_COL", f"Mép phải CapCut={right_x:.0f}px > {SAFE_X_MAX_LOWER}px chạm Cột nút Phải-Dưới."))
        return issues

    x = float(box.get("x", 0.0))
    y = float(box.get("y", 0.0))
    w = float(box.get("width", box.get("w", 0.0)))
    h = float(box.get("height", box.get("h", 0.0)))
    if x < SAFE_X_MIN:
        issues.append(("SAFEZONE_9X16_LEFT_MARGIN", f"x={x:.0f} < {SAFE_X_MIN}px chạm Lề Trái (0..52px)."))
    if y < SAFE_Y_MIN:
        issues.append(("SAFEZONE_9X16_TOP_BLACKOUT", f"y={y:.0f} < {SAFE_Y_MIN}px chạm Đỉnh (0..248px)."))
    if y + h > SAFE_Y_MAX:
        issues.append(("SAFEZONE_9X16_BOTTOM_BLACKOUT", f"y+h={y+h:.0f} > {SAFE_Y_MAX}px chạm Đáy (1548..1920px)."))
    if y + h > LOWER_HALF_Y and x + w > SAFE_X_MAX_LOWER:
        issues.append((
            "SAFEZONE_9X16_RIGHT_BUTTON_COL",
            f"Nửa dưới (y+h={y+h:.0f}>860) có x+w={x+w:.0f} > {SAFE_X_MAX_LOWER}px chạm Cột nút Phải-Dưới (886..1080px).",
        ))
    elif y < LOWER_HALF_Y and x + w > SAFE_X_MAX_UPPER:
        issues.append((
            "SAFEZONE_9X16_RIGHT_MARGIN",
            f"Nửa trên có x+w={x+w:.0f} > {SAFE_X_MAX_UPPER}px chạm Lề Phải (1026..1080px).",
        ))
    return issues


def clamp_box_to_safe_zone_9x16(
    x: int = 80, y: int = 1350, width: int = 760, height: int = 120
) -> dict[str, Any]:
    """Kẹp hộp overlay 9:16 trọn trong Vùng Trắng X=54..884, Y=250..1545."""
    w = max(40, min(width, SAFE_X_MAX_LOWER - SAFE_X_MIN))
    h = max(30, min(height, SAFE_Y_MAX - SAFE_Y_MIN))
    cx = max(SAFE_X_MIN, min(x, SAFE_X_MAX_LOWER - w))
    cy = max(SAFE_Y_MIN, min(y, SAFE_Y_MAX - h))
    center_x = cx + w / 2.0
    center_y = cy + h / 2.0
    return {
        "x": cx,
        "y": cy,
        "width": w,
        "height": h,
        "capcut_transform_x": round((center_x - 540.0) / 540.0, 3),
        "capcut_transform_y": round((960.0 - center_y) / 960.0, 3),
    }


# --------------------------------------------------------------------------------------
# Báo cáo kiểm định & trích xuất ngữ cảnh Hồi 4
# --------------------------------------------------------------------------------------
class WeaverReport:
    def __init__(self) -> None:
        self.errors: list[dict[str, str]] = []
        self.warnings: list[dict[str, str]] = []

    def err(self, code: str, scene: str, msg: str) -> None:
        self.errors.append({"code": code, "scene": scene, "msg": msg})

    def warn(self, code: str, scene: str, msg: str) -> None:
        self.warnings.append({"code": code, "scene": scene, "msg": msg})

    @property
    def ok(self) -> bool:
        return not self.errors


def _scan_avpm_bling(val: Any, sid: str, field_name: str, rep: WeaverReport) -> int:
    hits = 0
    if isinstance(val, str):
        for pat in AVPM_BLING_PATTERNS:
            if pat.search(val):
                rep.err(
                    "AVPM_BLING_FORBIDDEN",
                    sid,
                    f"Nhãn hàng AVPM bắt buộc 0% Bling; phát hiện {pat.pattern!r} trong {field_name}={val!r}.",
                )
                return 1
    elif isinstance(val, list):
        for item in val:
            hits += _scan_avpm_bling(item, sid, field_name, rep)
    elif isinstance(val, dict):
        for k, v in val.items():
            hits += _scan_avpm_bling(v, sid, f"{field_name}.{k}", rep)
    return hits


def audit_act5_dialogue_line(text: str) -> list[tuple[str, str]]:
    """Kiểm định câu thoại / CTA Hồi 5: cấm quảng cáo cứng, chữa bệnh & văn sáo rỗng."""
    issues: list[tuple[str, str]] = []
    txt = str(text or "").strip()
    if not txt:
        return issues
    for pat in HARD_SELL_PATTERNS:
        if pat.search(txt):
            issues.append((
                "ACT5_HARD_SELL_AD_FORBIDDEN",
                f"Thoại/CTA Hồi 5 sặc mùi quảng cáo cứng ({pat.pattern!r}): {txt!r}.",
            ))
            break
    for pat in MEDICAL_CLAIM_PATTERNS:
        if pat.search(txt):
            issues.append((
                "ACT5_MEDICAL_CLAIM_FORBIDDEN",
                f"Thoại Hồi 5 vi phạm quy chuẩn y tế (cấm cam kết chữa bệnh {pat.pattern!r}): {txt!r}.",
            ))
            break
    for pat in AI_PREACHY_CLICHE_PATTERNS:
        if pat.search(txt):
            issues.append((
                "ACT5_AI_TRANSLATIONESE_OR_PREACHY",
                f"Thoại Hồi 5 mang văn dịch máy/thuyết giảng ({pat.pattern!r}): {txt!r}.",
            ))
            break
    return issues


def _infer_roles_from_cast(cast: dict[str, Any], act4_node: dict[str, Any]) -> dict[str, str]:
    elder = str(act4_node.get("elder") or "").strip()
    victim = str(act4_node.get("victim") or "").strip()
    culprit = str(act4_node.get("culprit") or "").strip()
    setting_act5 = str(act4_node.get("setting_act5") or "").strip()

    for cid, meta in cast.items():
        if not isinstance(meta, dict):
            continue
        role = _norm(meta.get("role"))
        if cid.startswith("CH-"):
            if not elder and any(k in role for k in ("mẹ chồng", "me chong", "bố", "bà")):
                elder = cid
            elif not victim and any(k in role for k in ("nàng dâu", "con dâu", "chị dâu", "vợ")):
                victim = cid
            elif not culprit and any(k in role for k in ("em chồng", "kẻ xấu", "chị chồng", "em dâu")):
                culprit = cid
        elif cid.startswith("BO-") and not setting_act5:
            if any(k in role for k in ("phòng khách", "phong khach", "phòng ăn", "sân")):
                setting_act5 = cid

    return {
        "elder": elder or "CH-1",
        "victim": victim or "CH-2",
        "culprit": culprit or ("CH-3" if "CH-3" in cast else ""),
        "setting_act5": setting_act5 or "BO-1",
    }


def extract_act4_context(
    raw_payload: Any,
    total_duration_sec: float,
    brand: str,
) -> dict[str, Any]:
    """Chuẩn hóa mọi dạng đầu vào --act4-summary-json về ngữ cảnh thống nhất."""
    if not isinstance(raw_payload, dict):
        raise ValueError("Tệp --act4-summary-json phải là JSON object.")

    payload = copy.deepcopy(raw_payload)
    act4_node = dict(payload.get("act4_summary") or payload.get("climax_reversal_analysis") or {})
    cast = dict(payload.get("cast") or {})
    if not cast:
        cast = {
            "CH-1": {"role": "Mẹ chồng"},
            "CH-2": {"role": "Nàng dâu"},
            "CH-3": {"role": "Em chồng"},
            "BO-1": {"role": "Phòng khách"},
            "BO-2": {"role": "Bếp"},
        }

    # Hỗ trợ cả scenes (Act 1..4) hoặc timed_beats (từ V23)
    raw_scenes = list(payload.get("scenes_act1_to_4") or payload.get("scenes") or [])
    prior_scenes = [copy.deepcopy(sc) for sc in raw_scenes if int(sc.get("act") or 0) <= 4]
    if not prior_scenes and isinstance(payload.get("timed_beats"), list):
        prior_scenes = [
            {
                "id": b.get("scene_id") or f"K4_S{idx:02d}",
                "act": b.get("act"),
                "setting": b.get("setting") or "BO-1",
                "camera_side": "A",
                "shot_size": b.get("shot_size") or "MS",
                "duration_s": b.get("duration_s") or 3.0,
                "characters": [],
                "events": [{"type": et} for et in (b.get("event_types") or [])],
                "dialogue": b.get("dialogue") or [],
            }
            for idx, b in enumerate(payload["timed_beats"], start=1)
            if int(b.get("act") or 0) <= 4
        ]

    # Xác định thời điểm kết thúc Hồi 4
    act4_end_s: float | None = None
    for candidate in (
        payload.get("act4_end_s"),
        payload.get("act1_to_4_duration_s"),
        act4_node.get("end_s"),
        act4_node.get("act4_end_s"),
        (payload.get("summary") or {}).get("act4_end_s"),
    ):
        if isinstance(candidate, (int, float)):
            act4_end_s = float(candidate)
            break

    if act4_end_s is None and isinstance(payload.get("act_breakdown"), list):
        act4_blk = next((a for a in payload["act_breakdown"] if a.get("act") == 4), None)
        if act4_blk and isinstance(act4_blk.get("end_s"), (int, float)):
            act4_end_s = float(act4_blk["end_s"])

    if act4_end_s is None and prior_scenes:
        act4_end_s = round(sum(float(sc.get("duration_s") or 0.0) for sc in prior_scenes), 4)

    if act4_end_s is None:
        # Mặc định chuẩn K4 45s: Hồi 1..4 kết thúc quanh 70% (31.5s) để Hồi 5 vừa tròn 13.5s
        act4_end_s = round(total_duration_sec * PRODUCT_TAIL_RATIO, 2)

    roles = _infer_roles_from_cast(cast, act4_node)
    prior_wide_count = sum(
        1 for sc in prior_scenes if str(sc.get("shot_size") or "").upper() in WIDE_SHOTS
    )
    end_setting_act4 = str(
        act4_node.get("end_setting")
        or (prior_scenes[-1].get("setting") if prior_scenes else "")
        or "BO-2"
    )
    last_positions_act4 = (
        dict(prior_scenes[-1].get("end_positions") or {}) if prior_scenes else {}
    )
    recovered_item = str(act4_node.get("recovered_item") or "PR-1")
    recovered_item_name = str(
        act4_node.get("recovered_item_name")
        or (cast.get(recovered_item) or {}).get("role")
        or "kỷ vật gia đình"
    )
    conflict_theme = str(
        act4_node.get("conflict_theme")
        or payload.get("conflict_theme")
        or f"hiểu lầm quanh {recovered_item_name}"
    )
    wronged_by = str(
        act4_node.get("wronged_by")
        or ("elder" if "mẹ" in _norm(conflict_theme) or not roles["culprit"] else "culprit")
    )

    return {
        "raw_payload": payload,
        "title": str(payload.get("title") or "Hóa giải tình thân"),
        "episode_id": str(payload.get("episode_id") or f"K4_{brand}_EP"),
        "cast": cast,
        "prior_scenes": prior_scenes,
        "prior_scene_count": len(prior_scenes),
        "prior_wide_count": prior_wide_count,
        "act4_end_s": act4_end_s,
        "elder": roles["elder"],
        "victim": roles["victim"],
        "culprit": roles["culprit"],
        "wronged_by": wronged_by,
        "setting_act5": roles["setting_act5"],
        "setting_act5_name": str((cast.get(roles["setting_act5"]) or {}).get("role") or "Phòng khách"),
        "end_setting_act4": end_setting_act4,
        "last_positions_act4": last_positions_act4,
        "recovered_item": recovered_item,
        "recovered_item_name": recovered_item_name,
        "conflict_theme": conflict_theme,
        "resolution_tone": str(act4_node.get("resolution_tone") or "ấm áp, chân thành, không thuyết giảng"),
    }


# --------------------------------------------------------------------------------------
# Lập lịch Beat Hồi 5 (>= 70% sản phẩm), Shot-Size WS/MLS & Lời thoại ấm áp
# --------------------------------------------------------------------------------------
def _split_frames_without_monotone(
    total_frames: int,
    parts: int,
    fps: float,
) -> list[int]:
    """Chia tổng số frame thành `parts` beat hợp lệ (1s..12s) và không lặp >3 beat bằng nhau."""
    if parts <= 0 or total_frames <= 0:
        return []
    if parts == 1:
        return [total_frames]
    base = total_frames // parts
    rem = total_frames % parts
    arr = [base + (1 if i < rem else 0) for i in range(parts)]
    # Tạo nhịp sóng nhẹ nếu các beat dài bằng nhau và đủ biên độ
    if parts == 3 and len(set(arr)) == 1 and arr[0] >= round(3.5 * fps):
        delta = max(1, round(0.5 * fps))
        if arr[0] - delta >= round(2.0 * fps) and arr[1] + delta <= round(12.0 * fps):
            arr[0] -= delta
            arr[1] += delta
    return arr


def _plan_act5_beat_schedule(
    act4_end_frames: int,
    total_frames: int,
    threshold_70_frame: int,
    fps: float,
) -> list[dict[str, Any]]:
    """Lập lịch khung hình Hồi 5: Hóa giải trước, Sản phẩm chỉ mở sau mốc >= 70%."""
    budget_frames = total_frames - act4_end_frames
    min_gift_frames = round(2.5 * fps)
    max_clip_frames = round(12.0 * fps)

    if budget_frames < round(MIN_ACT5_BUDGET_S * fps):
        return []

    # Số frame tối thiểu cần đi qua từ cuối Hồi 4 tới ngưỡng 70%
    gap_to_70 = max(0, threshold_70_frame - act4_end_frames)
    has_room_for_three = budget_frames >= round(8.0 * fps)

    if not has_room_for_three:
        # 2 beat gọn: Beat 1 (Hóa giải, 0% SP) -> Beat 2 (Trao quà + Câu kết >= 70%)
        reconcile_frames = max(gap_to_70, round(budget_frames * 0.44))
        reconcile_frames = min(reconcile_frames, budget_frames - min_gift_frames)
        gift_frames = budget_frames - reconcile_frames
        return [
            {
                "kind": "RECONCILE",
                "beat_role": "ACT5_APOLOGY_RECONCILE",
                "start_frame": act4_end_frames,
                "end_frame": act4_end_frames + reconcile_frames,
                "has_product": False,
            },
            {
                "kind": "GIFT_AND_CLOSE",
                "beat_role": "ACT5_PRODUCT_GIFT_AND_CLOSE",
                "start_frame": act4_end_frames + reconcile_frames,
                "end_frame": total_frames,
                "has_product": True,
            },
        ]

    # 3+ beat tiêu chuẩn:
    # - Beat 5.1 (hoặc 5.1a + 5.1b nếu > 12s): Hóa giải tình thân (0% sản phẩm)
    # - Beat 5.2: Trao quà sức khỏe tinh tế (>= 70%, đính kèm SP_*_CUTOUT.png trong refs)
    # - Beat 5.3: Khoảnh khắc ấm áp + Bài học & CTA tinh tế (>= 70%)
    tail_min_frames = round(6.0 * fps)  # dành >= 6s cho Gift + Warm Close
    reconcile_frames = max(gap_to_70, round(budget_frames * 0.34))
    reconcile_frames = min(reconcile_frames, budget_frames - tail_min_frames)
    reconcile_frames = max(reconcile_frames, round(2.5 * fps))

    tail_frames = budget_frames - reconcile_frames
    gift_frames = round(tail_frames * 0.54)
    close_frames = tail_frames - gift_frames
    if gift_frames == close_frames and gift_frames >= round(3.5 * fps):
        gift_frames += round(0.5 * fps)
        close_frames -= round(0.5 * fps)

    schedule: list[dict[str, Any]] = []
    cursor = act4_end_frames
    if reconcile_frames > max_clip_frames:
        n_sub = math.ceil(reconcile_frames / max_clip_frames)
        for idx, df in enumerate(_split_frames_without_monotone(reconcile_frames, n_sub, fps), start=1):
            schedule.append({
                "kind": "RECONCILE",
                "beat_role": f"ACT5_APOLOGY_RECONCILE_{idx}",
                "start_frame": cursor,
                "end_frame": cursor + df,
                "has_product": False,
            })
            cursor += df
    else:
        schedule.append({
            "kind": "RECONCILE",
            "beat_role": "ACT5_APOLOGY_RECONCILE",
            "start_frame": cursor,
            "end_frame": cursor + reconcile_frames,
            "has_product": False,
        })
        cursor += reconcile_frames

    schedule.append({
        "kind": "GIFT",
        "beat_role": "ACT5_PRODUCT_GIFT_REVEAL",
        "start_frame": cursor,
        "end_frame": cursor + gift_frames,
        "has_product": True,
    })
    cursor += gift_frames

    schedule.append({
        "kind": "CLOSE",
        "beat_role": "ACT5_WARM_MORAL_CLOSE_CTA",
        "start_frame": cursor,
        "end_frame": total_frames,
        "has_product": True,
    })
    return schedule


def _pick_act5_shot_sizes(
    schedule: list[dict[str, Any]],
    prior_scene_count: int,
    prior_wide_count: int,
) -> list[str]:
    """Chọn cỡ cảnh cho từng beat Hồi 5 để giữ WS/MLS 25%–35% toàn tập."""
    n = len(schedule)
    if n == 0:
        return []
    if n == 2:
        base = ["MS", "MCU"]
    else:
        base = ["MS"] * max(1, n - 2) + ["MCU", "MS"]

    # Quyết định có dùng 1 shot WS ở beat đầu/cuối để cân bằng tỷ lệ 25%-35% hay không
    total_after = prior_scene_count + n
    if prior_scene_count == 0:
        # Khi chỉ có Hồi 5 độc lập, đặt 1 cảnh Toàn ở beat cuối để đạt ~33% (n=3)
        if n >= 3:
            base[-1] = "WS"
        return base

    r0 = prior_wide_count / total_after
    r1 = (prior_wide_count + 1) / total_after
    if 0.25 - 1e-9 <= r1 <= 0.35 + 1e-9 and (abs(r1 - 0.30) <= abs(r0 - 0.30) or r0 < 0.25):
        base[-1] = "WS"
    elif r0 < 0.25 and abs(r1 - 0.30) < abs(r0 - 0.30):
        base[-1] = "WS"
    return base


def _fit_best_line(
    candidates: list[tuple[str, str]],
    beat_duration_s: float,
    wpm: float,
) -> dict[str, Any]:
    """Chọn câu thoại tự nhiên nhất vừa khít cửa sổ giây beat (0% nuốt chữ cuối câu)."""
    best_line = candidates[-1]
    best_timing = estimate_speech_timing(best_line[1], wpm)
    best_usable = max(0.35, beat_duration_s - LEAD_IN_S - TAIL_PAD_S - best_timing["internal_pause_s"])
    best_wpm = (best_timing["syllables"] / best_usable) * 60.0 if best_timing["syllables"] else 0.0

    for spk, txt in candidates:
        t = estimate_speech_timing(txt, wpm)
        usable = max(0.35, beat_duration_s - LEAD_IN_S - TAIL_PAD_S - t["internal_pause_s"])
        cand_wpm = (t["syllables"] / usable) * 60.0 if t["syllables"] else 0.0
        if t["required_clip_s"] <= beat_duration_s and cand_wpm <= wpm * MAX_WPM_RATIO:
            best_line = (spk, txt)
            best_timing = t
            best_wpm = cand_wpm
            break

    eff_wpm = round(best_wpm, 1) if best_timing["syllables"] else 0.0
    margin = round(beat_duration_s - LEAD_IN_S - best_timing["speech_core_s"], 2)
    return {
        "speaker": best_line[0],
        "text": best_line[1],
        "syllables": best_timing["syllables"],
        "estimated_speech_s": best_timing["speech_core_s"],
        "required_clip_s": best_timing["required_clip_s"],
        "beat_duration_s": round(beat_duration_s, 3),
        "tail_margin_s": margin,
        "effective_wpm": eff_wpm,
    }


def _compose_act5_dialogues(
    beat_kind: str,
    beat_duration_s: float,
    ctx: dict[str, Any],
    brand: str,
    dialect: str,
    wpm: float,
    sku_basename: str,
) -> dict[str, Any]:
    elder = ctx["elder"]
    victim = ctx["victim"]
    culprit = ctx["culprit"]
    sku_name = sku_display_label(sku_basename)

    if beat_kind == "RECONCILE":
        if dialect == "nam":
            cands = [
                (elder, "Má sai rồi con ơi, má già rồi nên nóng tánh quá."),
                (elder, "Má xin lỗi con, tại má nóng tánh mà trách nhầm con."),
                (elder, "Má sai rồi, má xin lỗi con nha."),
                (elder, "Má xin lỗi con nha."),
                (elder, "Má xin lỗi con."),
                (elder, "Xin lỗi con."),
            ]
            if culprit and ctx["wronged_by"] == "culprit":
                cands = [
                    (culprit, "Em biết lỗi rồi chị ơi, cho em xin lỗi chị nha."),
                    (elder, "Má xin lỗi con dâu nhiều lắm, tại má tin lầm người."),
                    (elder, "Má xin lỗi con nha."),
                    (culprit, "Em xin lỗi chị nha."),
                    (elder, "Má xin lỗi con."),
                    (elder, "Xin lỗi con."),
                ]
        else:
            cands = [
                (elder, "Mẹ sai rồi con ạ, mẹ già rồi nên nóng tính quá."),
                (elder, "Mẹ xin lỗi con, tại mẹ nóng tính mà trách nhầm con."),
                (elder, "Mẹ sai rồi, mẹ xin lỗi con nhé."),
                (elder, "Mẹ xin lỗi con nhé."),
                (elder, "Mẹ xin lỗi con."),
                (elder, "Xin lỗi con."),
            ]
            if culprit and ctx["wronged_by"] == "culprit":
                cands = [
                    (culprit, "Em biết lỗi rồi chị ạ, lần sau em không dám thế nữa."),
                    (elder, "Mẹ xin lỗi con dâu nhé, tại mẹ không hỏi cho rõ."),
                    (elder, "Mẹ xin lỗi con nhé."),
                    (culprit, "Em xin lỗi chị nhé."),
                    (elder, "Mẹ xin lỗi con."),
                    (elder, "Xin lỗi con."),
                ]
        return _fit_best_line(cands, beat_duration_s, wpm)

    if beat_kind in {"GIFT", "GIFT_AND_CLOSE"}:
        if brand == "AVPM":
            if dialect == "nam":
                cands = [
                    (victim, "Con hổng giận đâu, con mua hộp này biếu má dùng cho khỏe nha."),
                    (victim, "Con mua hộp này biếu má, sáng nào má cũng uống cho khỏe nha."),
                    (victim, "Con mua biếu má hộp này dùng cho khỏe nha."),
                    (victim, "Con biếu má hộp này cho khỏe nha."),
                    (victim, "Con biếu má dùng cho khỏe nha."),
                    (victim, "Con biếu má cho khỏe."),
                    (victim, "Con biếu má."),
                ]
            else:
                cands = [
                    (victim, "Con không giận đâu, con mua hộp này biếu mẹ dùng cho khỏe nhé."),
                    (victim, "Con mua hộp này biếu mẹ, mỗi ngày mẹ uống cho khỏe nhé."),
                    (victim, "Con mua biếu mẹ hộp này dùng cho khỏe nhé."),
                    (victim, "Con biếu mẹ hộp này cho khỏe nhé."),
                    (victim, "Con biếu mẹ dùng cho khỏe nhé."),
                    (victim, "Con biếu mẹ cho khỏe."),
                    (victim, "Con biếu mẹ."),
                ]
        else:
            if dialect == "nam":
                cands = [
                    (victim, "Con thương má lắm, con mua hộp này biếu má dùng cho khỏe nha."),
                    (victim, "Con mua hộp này biếu má giữ gìn sức khỏe nha."),
                    (victim, "Con mua biếu má hộp này dùng cho khỏe nha."),
                    (victim, "Con biếu má hộp này cho khỏe nha."),
                    (victim, "Con biếu má dùng cho khỏe nha."),
                    (victim, "Con biếu má cho khỏe."),
                    (victim, "Con biếu má."),
                ]
            else:
                cands = [
                    (victim, "Con thương mẹ lắm, con mua hộp này biếu mẹ dùng cho khỏe nhé."),
                    (victim, "Con mua hộp này biếu mẹ giữ gìn sức khỏe nhé."),
                    (victim, "Con mua biếu mẹ hộp này dùng cho khỏe nhé."),
                    (victim, "Con biếu mẹ hộp này cho khỏe nhé."),
                    (victim, "Con biếu mẹ dùng cho khỏe nhé."),
                    (victim, "Con biếu mẹ cho khỏe."),
                    (victim, "Con biếu mẹ."),
                ]
        return _fit_best_line(cands, beat_duration_s, wpm)

    # CLOSE (Moral Resonance + Soft Brand Memory)
    if dialect == "nam":
        cands = [
            (elder, "Nhà yên ấm là quý nhất, có con hiếu thảo má mừng lắm."),
            (victim, "Cả nhà thương nhau, má khỏe là con mừng nhất rồi."),
            (victim, "Má khỏe là nhà mình vui nhất rồi."),
            (victim, "Má khỏe là con mừng lắm."),
            (elder, "Cảm ơn con nhiều nha."),
            (elder, "Cảm ơn con."),
        ]
    else:
        cands = [
            (elder, "Nhà yên ấm là quý nhất, có con hiếu thảo mẹ mừng lắm."),
            (victim, "Cả nhà thương nhau, mẹ khỏe là con mừng nhất rồi."),
            (victim, "Mẹ khỏe là nhà mình vui nhất rồi."),
            (victim, "Mẹ khỏe là con mừng lắm."),
            (elder, "Cảm ơn con nhiều nhé."),
            (elder, "Cảm ơn con."),
        ]
    chosen = _fit_best_line(cands, beat_duration_s, wpm)
    chosen["soft_cta_caption"] = (
        f"Thương mẹ sớm mỗi ngày · {sku_name}"
        if brand == "HTPM"
        else f"Chăm sức khỏe cả nhà · {sku_name}"
    )
    return chosen


def _build_scene_refs(
    characters: list[str],
    setting_id: str,
    cast: dict[str, Any],
    *,
    sku_basename: str | None = None,
    sku_path: str | None = None,
) -> list[dict[str, Any]]:
    refs: list[dict[str, Any]] = []
    for ch in characters:
        role = str((cast.get(ch) or {}).get("role") or ch)
        refs.append({
            "id": ch,
            "type": "character",
            "role": role,
            "video_mode": "reference",
        })
    setting_role = str((cast.get(setting_id) or {}).get("role") or setting_id)
    refs.append({
        "id": setting_id,
        "type": "setting",
        "role": setting_role,
        "video_mode": "reference",
    })
    if sku_basename:
        refs.append({
            "id": "SKU_REF",
            "type": "product_cutout",
            "sku_ref": sku_basename,
            "filename": sku_basename,
            "path": sku_path or sku_basename,
            "role": "Ảnh sản phẩm thật tách nền (0% hộp giả / trống chữ)",
            "video_mode": "reference",
            "required": True,
        })
    return refs


# --------------------------------------------------------------------------------------
# Bộ Sinh Hồi 5 & Kiểm Định Đầu Cuối V27
# --------------------------------------------------------------------------------------
def weave_act5_resolution_and_cta(
    raw_payload: Any,
    *,
    sku: str | None,
    brand: str | None = None,
    total_duration_sec: float = DEFAULT_TOTAL_DURATION_S,
    fps: float = DEFAULT_FPS,
    dialect: str = "bac",
    wpm: float = DEFAULT_WPM,
    date_yymmdd: str | None = None,
    sku_path: str | None = None,
) -> dict[str, Any]:
    """Biên kịch & kiểm định hoàn chỉnh Hồi 5 (Hóa giải + Quà sức khỏe tinh tế >= 70%)."""
    if fps <= 0:
        raise ValueError(f"fps phải > 0, nhận {fps!r}")
    if total_duration_sec <= 0:
        raise ValueError(f"total-duration-sec phải > 0, nhận {total_duration_sec!r}")
    if dialect not in SUPPORTED_DIALECTS:
        raise ValueError(f"dialect phải là bac hoặc nam, nhận {dialect!r}")
    if wpm <= 0:
        raise ValueError(f"wpm phải > 0, nhận {wpm!r}")

    payload = raw_payload if isinstance(raw_payload, dict) else {}
    resolved_brand = normalize_brand(brand, payload)
    resolved_date = resolve_date_yymmdd(payload, date_yymmdd)
    ctx = extract_act4_context(payload, total_duration_sec, resolved_brand)
    delivery_spec = build_delivery_spec(ctx["raw_payload"], resolved_brand, resolved_date)

    rep = WeaverReport()
    sku_basename, resolved_sku_path, sku_issues = resolve_sku_spec(
        sku, resolved_brand, sku_path_arg=sku_path, payload=payload
    )
    for code, msg in sku_issues:
        rep.err(code, "-", msg)
    if resolved_sku_path and not os.path.isfile(resolved_sku_path):
        rep.warn("SKU_FILE_NOT_FOUND", "-", f"Không thấy tệp ảnh sản phẩm thật trên đĩa: {resolved_sku_path}")

    # Kiểm tra delivery_files nếu input khai báo sẵn
    delivery_files = payload.get("delivery_files")
    if isinstance(delivery_files, dict):
        if "vertical_9x16" in delivery_files:
            for code, msg in validate_delivery_filename(str(delivery_files["vertical_9x16"]), "9:16"):
                rep.err(code, "-", msg)
        if "horizontal_16x9" in delivery_files:
            for code, msg in validate_delivery_filename(str(delivery_files["horizontal_16x9"]), "16:9"):
                rep.err(code, "-", msg)

    # Kiểm tra AVPM 0% Bling & Safe Zone 9:16 cấp tập từ input
    avpm_bling_blocked = 0
    if resolved_brand == "AVPM":
        for k in ("style", "visual_style", "effects", "overlays"):
            if k in payload:
                avpm_bling_blocked += _scan_avpm_bling(payload[k], "-", k, rep)

    safezone_violations = 0
    for box in payload.get("overlays") or []:
        if isinstance(box, dict) and any(k in box for k in ("x", "y", "transform_x", "transform_y")):
            for code, msg in validate_safe_zone_9x16_box(box):
                rep.err(code, "-", msg)
                safezone_violations += 1

    total_frames = max(1, round(total_duration_sec * fps))
    act4_end_s = ctx["act4_end_s"]
    act4_end_frames = round(act4_end_s * fps)
    threshold_70_frame = math.ceil(total_frames * PRODUCT_TAIL_RATIO - 1e-9)
    threshold_70_s = round(threshold_70_frame / fps, 4)

    act5_budget_s = round((total_frames - act4_end_frames) / fps, 4)
    if act4_end_frames >= total_frames:
        rep.err(
            "ACT5_NO_TIME_REMAINING",
            "-",
            f"Hồi 4 kết thúc tại {act4_end_s:.2f}s >= tổng thời lượng {total_duration_sec:.2f}s.",
        )
    elif act5_budget_s < MIN_ACT5_BUDGET_S:
        rep.err(
            "ACT5_BUDGET_TOO_SHORT",
            "-",
            f"Quỹ thời gian Hồi 5 chỉ còn {act5_budget_s:.2f}s (< {MIN_ACT5_BUDGET_S}s), không đủ hóa giải + trao quà sau mốc 70%.",
        )

    schedule = _plan_act5_beat_schedule(act4_end_frames, total_frames, threshold_70_frame, fps)
    shot_sizes = _pick_act5_shot_sizes(schedule, ctx["prior_scene_count"], ctx["prior_wide_count"])

    elder = ctx["elder"]
    victim = ctx["victim"]
    setting_act5 = ctx["setting_act5"]
    setting_name = ctx["setting_act5_name"]
    cast = ctx["cast"]
    chars_act5 = [elder, victim]
    next_scene_num = ctx["prior_scene_count"] + 1
    need_return_move = bool(ctx["prior_scenes"] and ctx["end_setting_act4"] != setting_act5)

    act5_scenes: list[dict[str, Any]] = []
    safe_cta_box = clamp_box_to_safe_zone_9x16(76, 1340, 760, 120)
    sku_label_pretty = sku_display_label(sku_basename) if sku_basename else "quà sức khỏe"

    for i, item in enumerate(schedule):
        sid = f"K4_S{next_scene_num + i:02d}"
        sf = item["start_frame"]
        ef = item["end_frame"]
        df = ef - sf
        dur_s = round(df / fps, 4)
        start_s = round(sf / fps, 4)
        end_s = round(ef / fps, 4)
        start_pct = round(sf / total_frames * 100, 2)
        end_pct = round(ef / total_frames * 100, 2)
        shot_size = shot_sizes[i]
        has_prod = item["has_product"]
        kind = item["kind"]

        dial_info = _compose_act5_dialogues(
            kind, dur_s, ctx, resolved_brand, dialect, wpm, sku_basename
        )
        dialogue_list = [{"speaker": dial_info["speaker"], "text": dial_info["text"]}]

        events: list[dict[str, Any]] = []
        if i == 0 and need_return_move:
            target_place = setting_name.lower()
            events = [
                {"type": "move", "actor": ch, "to": target_place, "mode": "walk"}
                for ch in chars_act5
            ]

        start_pos = {
            elder: {"side": "left", "place": "ngồi ghế sofa"},
            victim: {"side": "right", "place": "ngồi cạnh mẹ"},
        }
        end_pos = copy.deepcopy(start_pos)

        refs = _build_scene_refs(
            chars_act5,
            setting_act5,
            cast,
            sku_basename=(sku_basename if has_prod else None),
            sku_path=(resolved_sku_path if has_prod else None),
        )

        # Prompt & mô tả hành động nhất quán Flow (0% chữ/logo/bling cho AVPM)
        if kind == "RECONCILE":
            action_vi = (
                f"{elder} nắm nhẹ tay {victim} xin lỗi chân thành, ánh mắt dịu lại, cái ôm hòa giải ấm áp trong {setting_name.lower()}."
            )
            product_block = None
            table_lock = TABLE_LOCK_PHRASE
            visual_lock = TABLE_LOCK_PROMPT
            sfx_cues = [
                {"sfx": "Warm Acoustic Swell", "offset_ms": 0, "frame": sf, "gain_db_below_voice": -13.0},
            ]
            overlays_9x16: list[dict[str, Any]] = []
        elif kind in {"GIFT", "GIFT_AND_CLOSE"}:
            placement = (
                f"{victim} bước nhẹ lấy từ túi xách và dùng hai tay trao hộp {sku_basename} cho {elder}; "
                f"{elder} đỡ lấy, khẽ xoay mặt nhãn hướng về máy quay 1.25s với nụ cười ấm áp."
            )
            action_vi = (
                f"{victim} hai tay trao quà sức khỏe {sku_basename} cho {elder} với cử chỉ kính trọng, ấm áp tình thân."
            )
            product_block = {
                "sku_ref": sku_basename,
                "refs": [sku_basename] if sku_basename else [],
                "placement": placement,
                "appear_s": start_s,
                "appear_frame": sf,
                "appear_pct": start_pct,
                "after_70_pct": sf >= threshold_70_frame,
                "label_hold_s": 1.25,
                "label_hold_frames": round(1.25 * fps),
            }
            table_lock = ""
            visual_lock = f"Khóa nguyên mẫu hộp thật theo {sku_basename} trong refs, 0% hộp trắng giả."
            sfx_cues = [
                {"sfx": "Airy Whoosh", "offset_ms": -110, "frame": max(0, sf - round(0.11 * fps)), "gain_db_below_voice": -12.0},
                {"sfx": "Warm Glass Ping", "offset_ms": 0, "frame": sf, "gain_db_below_voice": -10.5},
            ]
            overlays_9x16 = [
                {
                    **safe_cta_box,
                    "role": "SUBTLE_PRODUCT_TAG",
                    "text": f"Quà hiếu thảo · {sku_label_pretty}",
                    "style": "clean_warm_satin" if resolved_brand == "AVPM" else "warm_gold_satin",
                }
            ]
        else:
            # CLOSE
            placement = (
                f"Hộp {sku_basename} đặt gọn trong tay {elder} bên tách trà ấm, cả nhà mỉm cười gắn kết."
            )
            action_vi = (
                f"Cả nhà quây quần bên {setting_name.lower()} ánh nắng chiều dịu, {elder} mỉm cười giữ {sku_basename} gọn trong tay."
            )
            product_block = {
                "sku_ref": sku_basename,
                "refs": [sku_basename] if sku_basename else [],
                "placement": placement,
                "appear_s": start_s,
                "appear_frame": sf,
                "appear_pct": start_pct,
                "after_70_pct": sf >= threshold_70_frame,
                "label_hold_s": 1.0,
                "label_hold_frames": round(1.0 * fps),
            }
            table_lock = ""
            visual_lock = f"Giữ đúng sản phẩm {sku_basename} trong refs, ánh sáng ấm tự nhiên."
            sfx_cues = [
                {"sfx": "Soft Chime Resolve", "offset_ms": 0, "frame": sf, "gain_db_below_voice": -12.5},
            ]
            overlays_9x16 = [
                {
                    **safe_cta_box,
                    "role": "SUBTLE_MORAL_CTA",
                    "text": dial_info.get("soft_cta_caption") or f"Thương mẹ sớm mỗi ngày · {sku_label_pretty}",
                    "style": "clean_warm_satin" if resolved_brand == "AVPM" else "warm_gold_satin",
                }
            ]

        if resolved_brand == "AVPM":
            visual_lock += " Ánh sáng sinh học ấm tự nhiên dịu mượt, khung hình sạch thoáng."

        image_refs_str = ". ".join(
            f"Image {idx} — {r['id']} ({r.get('sku_ref') or r.get('role')})"
            for idx, r in enumerate(refs, start=1)
        )
        blocking_str = (
            f"Máy phía A của trục 180°, shot {shot_size}. "
            f"{elder}: ngồi ghế sofa bên trái khung; {victim}: ngồi cạnh mẹ bên phải khung. {visual_lock}"
        )
        flow_prompt = {
            "videoMode": "reference",
            "aspect_ratios": ["16:9 (Ngang\\)", "9:16"],
            "seconds": min(15, max(1, math.ceil(dur_s))),
            "IMAGE XUẤT HIỆN": image_refs_str,
            "CHỐT KHÔNG GIAN & VỊ TRÍ": blocking_str,
            "HÀNH ĐỘNG": action_vi,
            "THOẠI": f"{dial_info['speaker']}: \"{dial_info['text']}\"",
            "SẢN PHẨM": (
                f"Sản phẩm thật theo ảnh {sku_basename}: {product_block['placement']} Giữ đúng nhãn, màu hộp, không chữ chế."
                if product_block
                else "0% sản phẩm trong cảnh hóa giải này; mặt bàn trống hoàn toàn."
            ),
            "FLOW": "videoMode=reference (Thành phần) · tạo riêng 2 lượt 16:9 (thư mục Ngang\\) + 9:16 · không chữ/logo/phụ đề",
        }

        scene_obj: dict[str, Any] = {
            "id": sid,
            "act": 5,
            "beat_kind": kind,
            "beat_role": item["beat_role"],
            "setting": setting_act5,
            "camera_side": "A",
            "shot_size": shot_size,
            "duration_s": dur_s,
            "duration_frames": df,
            "start_s": start_s,
            "end_s": end_s,
            "start_frame": sf,
            "end_frame": ef,
            "start_tc": _frames_to_tc(sf, fps),
            "end_tc": _frames_to_tc(ef, fps),
            "start_pct": start_pct,
            "end_pct": end_pct,
            "after_70_pct_threshold": sf >= threshold_70_frame,
            "characters": list(chars_act5),
            "start_positions": start_pos,
            "end_positions": end_pos,
            "table_props": [],
            "props": [],
            "events": events,
            "refs": refs,
            "dialogue": dialogue_list,
            "lip_sync_timing": dial_info,
            "action": action_vi,
            "table_surface_lock": table_lock,
            "visual_lock": visual_lock,
            "product": product_block,
            "overlays_9x16": overlays_9x16,
            "audio_sfx_cues": sfx_cues,
            "flow_prompt": flow_prompt,
        }
        act5_scenes.append(scene_obj)

    # Xây dựng bundle kết quả
    top_refs = [
        {
            "id": "SKU_REF",
            "type": "product_cutout",
            "sku_ref": sku_basename,
            "filename": sku_basename,
            "path": resolved_sku_path or sku_basename,
            "video_mode": "reference",
            "required": True,
        }
    ] if sku_basename else []

    combined_episode = None
    if ctx["prior_scenes"]:
        combined_scenes = copy.deepcopy(ctx["prior_scenes"])
        for sc in act5_scenes:
            ep_sc = {
                k: sc[k]
                for k in (
                    "id", "act", "setting", "camera_side", "shot_size", "duration_s",
                    "characters", "start_positions", "end_positions", "table_props",
                    "props", "events", "refs", "dialogue", "action",
                )
            }
            if sc["product"] is not None:
                ep_sc["product"] = {
                    "sku_ref": sc["product"]["sku_ref"],
                    "placement": sc["product"]["placement"],
                    "refs": sc["product"]["refs"],
                }
            combined_scenes.append(ep_sc)
        combined_episode = {
            "title": ctx["title"],
            "episode_id": ctx["episode_id"],
            "brand": resolved_brand,
            "aspect_ratios": ["9:16", "16:9"],
            "sku_ref": sku_basename,
            "cast": cast,
            "initial_locations": ctx["raw_payload"].get("initial_locations")
            or {ch: setting_name.lower() for ch in cast if ch.startswith("CH-")},
            "scenes": combined_scenes,
        }
        if resolved_sku_path:
            combined_episode["sku_ref_path"] = resolved_sku_path

    bundle: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "version": VERSION,
        "episode_id": ctx["episode_id"],
        "title": ctx["title"],
        "brand": resolved_brand,
        "dialect": dialect,
        "fps": fps,
        "wpm": wpm,
        "total_duration_sec": total_duration_sec,
        "total_frames": total_frames,
        "act4_end_s": round(act4_end_frames / fps, 4),
        "act4_end_frame": act4_end_frames,
        "threshold_70_pct_s": threshold_70_s,
        "threshold_70_pct_frame": threshold_70_frame,
        "sku_ref": sku_basename,
        "sku_ref_path": resolved_sku_path,
        "refs": top_refs,
        "act4_context_used": {
            "elder": elder,
            "victim": victim,
            "culprit": ctx["culprit"],
            "wronged_by": ctx["wronged_by"],
            "conflict_theme": ctx["conflict_theme"],
            "recovered_item": ctx["recovered_item"],
            "recovered_item_name": ctx["recovered_item_name"],
            "setting_act5": setting_act5,
        },
        "moral_resolution_summary": {
            "emotional_arc": "Hối lỗi chân thành -> Cái ôm hóa giải -> Trao quà sức khỏe tinh tế -> Gắn kết gia đình",
            "tone": ctx["resolution_tone"],
            "anti_hard_sell_policy": "0% giá/giảm giá/chốt đơn/giỏ hàng; 0% cam kết chữa bệnh; 100% khẩu ngữ tình thân",
            "avpm_zero_bling_enforced": resolved_brand == "AVPM",
        },
        "delivery_spec": delivery_spec,
        "act5_scenes": act5_scenes,
        "combined_episode": combined_episode,
    }

    # Kiểm định tự động toàn bộ Hồi 5 vừa sinh
    validate_act5_bundle(
        bundle,
        rep=rep,
        avpm_bling_preblocked=avpm_bling_blocked,
        safezone_previolations=safezone_violations,
    )
    return bundle


def validate_act5_bundle(
    bundle: dict[str, Any],
    *,
    rep: WeaverReport | None = None,
    avpm_bling_preblocked: int = 0,
    safezone_previolations: int = 0,
) -> dict[str, Any]:
    """Kiểm định độc lập bundle Hồi 5 theo đầy đủ chuẩn V27."""
    if rep is None:
        rep = WeaverReport()

    brand = normalize_brand(bundle.get("brand"), bundle)
    fps = float(bundle.get("fps") or DEFAULT_FPS)
    wpm = float(bundle.get("wpm") or DEFAULT_WPM)
    total_dur = float(bundle.get("total_duration_sec") or DEFAULT_TOTAL_DURATION_S)
    total_frames = int(bundle.get("total_frames") or max(1, round(total_dur * fps)))
    threshold_70_frame = int(bundle.get("threshold_70_pct_frame") or math.ceil(total_frames * PRODUCT_TAIL_RATIO - 1e-9))
    ep_sku = str(bundle.get("sku_ref") or "").strip()

    act5_scenes = list(bundle.get("act5_scenes") or bundle.get("scenes") or [])
    if not act5_scenes and rep.ok:
        rep.err("ACT5_SCENES_EMPTY", "-", "Hồi 5 không có cảnh nào.")

    # Kiểm tra delivery_files nếu có
    delivery_files = bundle.get("delivery_files")
    if isinstance(delivery_files, dict):
        if "vertical_9x16" in delivery_files:
            for code, msg in validate_delivery_filename(str(delivery_files["vertical_9x16"]), "9:16"):
                rep.err(code, "-", msg)
        if "horizontal_16x9" in delivery_files:
            for code, msg in validate_delivery_filename(str(delivery_files["horizontal_16x9"]), "16:9"):
                rep.err(code, "-", msg)

    # Kiểm tra top-level refs có SP_*_CUTOUT.png
    top_refs = bundle.get("refs") or []
    if ep_sku and not any(
        isinstance(r, dict) and os.path.basename(str(r.get("sku_ref") or r.get("filename") or "")) == os.path.basename(ep_sku)
        or (isinstance(r, str) and os.path.basename(r) == os.path.basename(ep_sku))
        for r in top_refs
    ):
        rep.err("ACT5_TOP_REFS_MISSING_SKU", "-", f"Mảng refs cấp Hồi 5 thiếu ảnh sản phẩm {ep_sku!r}.")

    valid_product_scenes: list[str] = []
    earliest_product_pct: float | None = None
    avpm_bling_hits = avpm_bling_preblocked
    safezone_hits = safezone_previolations
    hard_sell_hits = 0
    syllable_overflows = 0

    for sc in act5_scenes:
        sid = str(sc.get("id") or "K4_S_ACT5")
        act = sc.get("act", 5)
        if act != 5:
            rep.err("ACT5_INVALID_ACT_NUMBER", sid, f"Cảnh trong đầu ra Hồi 5 phải mang act=5, nhận {act!r}.")

        sf = int(sc.get("start_frame") if sc.get("start_frame") is not None else round(float(sc.get("start_s") or 0.0) * fps))
        dur_s = float(sc.get("duration_s") or 0.0)
        if dur_s <= 0 or dur_s > FLOW_MAX_CLIP_S:
            rep.err("DURATION_RANGE", sid, f"duration_s={dur_s}s ngoài giới hạn Flow (0 < d <= 15s).")

        # AVPM 0% Bling
        if brand == "AVPM":
            for key in ("style", "effects", "overlays", "overlays_9x16", "action", "visual_lock", "flow_prompt", "product"):
                if key in sc and sc[key] is not None:
                    avpm_bling_hits += _scan_avpm_bling(sc[key], sid, key, rep)

        # 5 Vùng Đen Cấm 9:16 trên overlays
        for key in ("overlays", "overlays_9x16", "text_overlays", "subtitles", "captions"):
            for box in sc.get(key) or []:
                if isinstance(box, dict) and any(k in box for k in ("x", "y", "transform_x", "transform_y")):
                    for code, msg in validate_safe_zone_9x16_box(box):
                        rep.err(code, sid, msg)
                        safezone_hits += 1
                if isinstance(box, dict) and box.get("text"):
                    for code, msg in audit_act5_dialogue_line(str(box["text"])):
                        rep.err(code, sid, msg)
                        hard_sell_hits += 1

        # Thoại: cấm hard-sell, cấm chữa bệnh, cấm AI translationese, kiểm âm tiết khớp giây
        for d in sc.get("dialogue") or []:
            txt = str(d.get("text") or "")
            for code, msg in audit_act5_dialogue_line(txt):
                rep.err(code, sid, msg)
                hard_sell_hits += 1
            timing = estimate_speech_timing(txt, wpm)
            if dur_s > 0 and timing["syllables"] > 0:
                usable = max(0.35, dur_s - LEAD_IN_S - TAIL_PAD_S - timing["internal_pause_s"])
                eff_wpm = (timing["syllables"] / usable) * 60.0
                if timing["required_clip_s"] > dur_s + 0.05 or eff_wpm > wpm * MAX_WPM_RATIO:
                    syllable_overflows += 1
                    rep.err(
                        "ACT5_SYLLABLE_PACING_OVERFLOW",
                        sid,
                        f"Thoại {timing['syllables']} âm tiết cần {timing['required_clip_s']:.2f}s > beat {dur_s:.2f}s (eff_wpm={eff_wpm:.0f}).",
                    )

        # Kiểm định mặt bàn trống cho cảnh không có sản phẩm
        prod = sc.get("product")
        if prod is None:
            for tp in sc.get("table_props") or []:
                wb = _find_white_box_phrase(str(tp))
                if wb:
                    rep.err("WHITE_BOX_NO_SKU", sid, f"table_props chứa hộp giả '{wb}' dù chưa có SKU_REF.")
            continue

        if not isinstance(prod, dict):
            rep.err("PRODUCT_INVALID_SPEC", sid, "product phải là object.")
            continue

        prod_sku = str(prod.get("sku_ref") or "").strip()
        appear_frame = int(prod.get("appear_frame") if prod.get("appear_frame") is not None else sf)
        appear_pct = round(appear_frame / total_frames * 100, 2) if total_frames else 0.0
        if earliest_product_pct is None or appear_pct < earliest_product_pct:
            earliest_product_pct = appear_pct

        wb = _find_white_box_phrase(str(prod.get("placement") or ""))
        if wb:
            rep.err("WHITE_BOX_NO_SKU", sid, f"Mô tả sản phẩm chứa '{wb}' — bắt buộc dùng SP_*_CUTOUT.png.")

        if appear_frame < threshold_70_frame:
            rep.err(
                "PRODUCT_BEFORE_70_PCT",
                sid,
                f"Sản phẩm xuất hiện ở frame {appear_frame}/{total_frames} ({appear_pct:.1f}% < 70.0%).",
            )

        sku_ok = False
        if not prod_sku:
            rep.err("PRODUCT_SKU_MISSING", sid, "Cảnh sản phẩm Hồi 5 thiếu sku_ref.")
        elif not SKU_RE.match(os.path.basename(prod_sku)):
            rep.err("PRODUCT_SKU_FORMAT", sid, f"sku_ref {prod_sku!r} không đúng dạng SP_<TEN>_CUTOUT.png.")
        elif ep_sku and os.path.basename(prod_sku) != os.path.basename(ep_sku):
            rep.err("PRODUCT_SKU_MISMATCH", sid, f"sku_ref {prod_sku!r} khác SKU_REF tập ({ep_sku!r}).")
        else:
            sku_ok = True

        # Bắt buộc đính kèm SP_*_CUTOUT.png trong mảng refs của chính cảnh đó
        sc_refs = sc.get("refs") or []
        has_sku_in_refs = any(
            (
                isinstance(r, dict)
                and SKU_RE.match(os.path.basename(str(r.get("sku_ref") or r.get("filename") or "")))
                and (not prod_sku or os.path.basename(str(r.get("sku_ref") or r.get("filename") or "")) == os.path.basename(prod_sku))
            )
            or (
                isinstance(r, str)
                and SKU_RE.match(os.path.basename(r))
                and (not prod_sku or os.path.basename(r) == os.path.basename(prod_sku))
            )
            for r in sc_refs
        )
        if not has_sku_in_refs:
            rep.err(
                "ACT5_REFS_MISSING_SKU_CUTOUT",
                sid,
                f"Cảnh sản phẩm {sid} bắt buộc đính kèm {prod_sku or 'SP_*_CUTOUT.png'} trong trường 'refs'.",
            )

        if sku_ok and has_sku_in_refs and appear_frame >= threshold_70_frame:
            valid_product_scenes.append(sid)

    if act5_scenes and not valid_product_scenes and not any(
        e["code"] in {
            "PRODUCT_BEFORE_70_PCT",
            "PRODUCT_SKU_MISSING",
            "PRODUCT_SKU_FORMAT",
            "PRODUCT_SKU_MISMATCH",
            "ACT5_REFS_MISSING_SKU_CUTOUT",
            "WHITE_BOX_NO_SKU",
        }
        for e in rep.errors
    ):
        rep.err("ACT5_MISSING_PRODUCT_SKU", "-", "Hồi 5 bắt buộc có ít nhất 1 cảnh trao quà sau mốc >= 70% kèm SP_*_CUTOUT.png trong refs.")

    act5_start_s = act5_scenes[0]["start_s"] if act5_scenes else None
    act5_end_s = act5_scenes[-1]["end_s"] if act5_scenes else None
    act5_dur_s = round((act5_end_s - act5_start_s), 4) if (act5_start_s is not None and act5_end_s is not None) else 0.0

    bundle["ok"] = rep.ok
    bundle["summary"] = {
        "act5_scene_count": len(act5_scenes),
        "act5_start_s": act5_start_s,
        "act5_end_s": act5_end_s,
        "act5_duration_s": act5_dur_s,
        "total_duration_sec": total_dur,
        "threshold_70_pct_s": round(threshold_70_frame / fps, 4),
        "threshold_70_pct_frame": threshold_70_frame,
        "earliest_product_pct": earliest_product_pct,
        "product_after_70_pct_ok": bool(valid_product_scenes) and not any(
            e["code"] == "PRODUCT_BEFORE_70_PCT" for e in rep.errors
        ),
        "valid_product_scenes": valid_product_scenes,
        "hard_sell_or_ad_violations": hard_sell_hits,
        "syllable_pacing_overflows": syllable_overflows,
        "avpm_bling_blocked_count": avpm_bling_hits,
        "safezone_9x16_violation_count": safezone_hits,
        "error_count": len(rep.errors),
        "warning_count": len(rep.warnings),
    }
    bundle["errors"] = rep.errors
    bundle["warnings"] = rep.warnings
    return bundle


def act5_markdown(bundle: dict[str, Any]) -> str:
    s = bundle["summary"]
    d = bundle["delivery_spec"]
    lines = [
        f"# Hồi 5 Hóa Giải Tình Thân & Quà Sức Khỏe Tinh Tế — {bundle.get('title')} ({bundle.get('episode_id')})",
        "",
        f"- Công cụ: `k4_family_moral_resolution_and_cta_weaver.py` {VERSION} @ `{bundle['fps']}fps` — {'ĐẠT ✅' if bundle['ok'] else 'KHÔNG ĐẠT ❌'}",
        f"- Thương hiệu: `{bundle['brand']}` | Phương ngữ: `{bundle['dialect']}` | `SKU_REF`: `{bundle['sku_ref']}` | 0% Bling AVPM: `{d['avpm_zero_bling_active']}`",
        f"- Tổng thời lượng tập: `{bundle['total_duration_sec']}s` | Ngưỡng 70%: `{s['threshold_70_pct_s']}s` (frame `{s['threshold_70_pct_frame']}`) | SP sớm nhất: `{s['earliest_product_pct']}%`",
        f"- Bàn giao `9:16`: `{d['vertical_9x16_filename']}` | `16:9`: `{d['horizontal_16x9_relative_path']}`",
        "",
        "| Cảnh | Vai trò nhịp | Cỡ cảnh | Timecode (`%`) | Refs (`SP_*_CUTOUT.png`) | Thoại ấm áp (`âm tiết`) |",
        "| :-- | :-- | :--: | :--: | :-- | :-- |",
    ]
    for sc in bundle["act5_scenes"]:
        ref_names = ", ".join(r.get("sku_ref") or r["id"] for r in sc["refs"])
        dial = sc["dialogue"][0] if sc["dialogue"] else {"speaker": "-", "text": ""}
        syl = sc["lip_sync_timing"]["syllables"]
        lines.append(
            f"| `{sc['id']}` | `{sc['beat_role']}` | `{sc['shot_size']}` | "
            f"`{sc['start_s']:.2f}s–{sc['end_s']:.2f}s` ({sc['start_pct']}%) | `{ref_names}` | "
            f"{dial['speaker']}: \"{dial['text']}\" ({syl} âm tiết) |"
        )
    if bundle["errors"] or bundle["warnings"]:
        lines += ["", "## Báo Cáo Kiểm Định"]
        for e in bundle["errors"]:
            lines.append(f"- ❌ `{e['code']}` [{e['scene']}]: {e['msg']}")
        for w in bundle["warnings"]:
            lines.append(f"- ⚠️ `{w['code']}` [{w['scene']}]: {w['msg']}")
    lines.append("")
    return "\n".join(lines)


def print_human_summary(bundle: dict[str, Any]) -> None:
    s = bundle["summary"]
    print(f"=== K4 Family Moral Resolution & CTA Weaver {VERSION} ({bundle['brand']}) ===")
    print(
        f"Tập: {bundle.get('title')} | Hồi 5: {s['act5_start_s']}s..{s['act5_end_s']}s / {bundle['total_duration_sec']}s "
        f"| Mốc 70%: {s['threshold_70_pct_s']}s | SP sớm nhất: {s['earliest_product_pct']}%"
    )
    print(
        f"SKU: {bundle['sku_ref']} | Bàn giao 9:16: {bundle['delivery_spec']['vertical_9x16_filename']}"
    )
    for e in bundle["errors"]:
        print(f"  [LỖI] {e['code']:<34} {e['scene']:<10} {e['msg']}")
    for w in bundle["warnings"]:
        print(f"  [CẢNH BÁO] {w['code']:<30} {w['scene']:<10} {w['msg']}")
    print("KẾT QUẢ:", "ĐẠT ✅" if bundle["ok"] else f"KHÔNG ĐẠT ❌ ({s['error_count']} lỗi)")


# --------------------------------------------------------------------------------------
# Bộ Tự Kiểm Thử Nội Bộ (20 ca kiểm chứng thực tế)
# --------------------------------------------------------------------------------------
def _sample_act4_summary() -> dict[str, Any]:
    return {
        "title": "Nồi cháo khuya hóa giải hiểu lầm",
        "episode_id": "K4_HTPM_SAMPLE_ACT4",
        "brand": "HTPM",
        "fps": 24,
        "act4_end_s": 31.5,
        "cast": {
            "CH-1": {"role": "Mẹ chồng"},
            "CH-2": {"role": "Nàng dâu"},
            "CH-3": {"role": "Em chồng"},
            "BO-1": {"role": "Phòng khách"},
            "BO-2": {"role": "Bếp"},
            "PR-1": {"role": "Sổ tiết kiệm bìa đỏ"},
        },
        "act4_summary": {
            "elder": "CH-1",
            "victim": "CH-2",
            "culprit": "CH-3",
            "wronged_by": "elder",
            "conflict_theme": "vu oan lấy sổ tiết kiệm trong tủ bếp",
            "recovered_item": "PR-1",
            "recovered_item_name": "Sổ tiết kiệm bìa đỏ",
            "end_setting": "BO-2",
            "setting_act5": "BO-1",
            "end_s": 31.5,
        },
    }


def run_self_test() -> int:
    failures: list[str] = []

    def check(name: str, cond: bool, detail: str = "") -> None:
        if not cond:
            failures.append(f"{name}: {detail}")
        print(f"  {'PASS' if cond else 'FAIL'}  {name}")

    base = _sample_act4_summary()

    # TC01: Hồi 5 chuẩn HTPM 45s (Hồi 4 kết thúc 31.5s = 70%): đủ beat hóa giải, trao quà >=70% & SP_*_CUTOUT trong refs
    r01 = weave_act5_resolution_and_cta(
        base,
        sku="SP_HTPM_ROMANCE_LOVE_CUTOUT.png",
        brand="HTPM",
        total_duration_sec=45,
        date_yymmdd="261129",
    )
    prod_scenes01 = [sc for sc in r01["act5_scenes"] if sc["product"] is not None]
    check(
        "tc01_htpm_45s_act5_weave_pass",
        r01["ok"]
        and len(r01["act5_scenes"]) == 3
        and r01["act5_scenes"][0]["product"] is None
        and r01["summary"]["earliest_product_pct"] >= 70.0
        and all(
            any(ref.get("sku_ref") == "SP_HTPM_ROMANCE_LOVE_CUTOUT.png" for ref in sc["refs"])
            for sc in prod_scenes01
        ),
        f"errors={r01['errors']}, summary={r01['summary']}",
    )

    # TC02: AVPM với Hồi 4 kết thúc sớm (28s < 70% của 45s) -> beat hóa giải đi trước, sản phẩm vẫn chỉ mở sau 31.5s (>=70%), 0% Bling
    avpm_early = copy.deepcopy(base)
    avpm_early["act4_end_s"] = 28.0
    avpm_early["act4_summary"]["end_s"] = 28.0
    r02 = weave_act5_resolution_and_cta(
        avpm_early,
        sku="SP_AVPM_COLLAMELA_CUTOUT.png",
        brand="AVPM",
        total_duration_sec=45,
        date_yymmdd="261129",
    )
    check(
        "tc02_avpm_early_act4_still_locks_product_after_70_and_zero_bling",
        r02["ok"]
        and r02["act5_scenes"][0]["start_s"] == 28.0
        and r02["act5_scenes"][0]["product"] is None
        and r02["summary"]["earliest_product_pct"] >= 70.0
        and r02["delivery_spec"]["avpm_zero_bling_active"]
        and r02["summary"]["avpm_bling_blocked_count"] == 0,
        f"errors={r02['errors']}, summary={r02['summary']}",
    )

    # TC03: Phương ngữ miền Nam (--dialect nam) tự nhiên, không nuốt chữ @ 155 WPM
    r03 = weave_act5_resolution_and_cta(
        base,
        sku="SP_HTPM_DIET_KINH_CUTOUT.png",
        brand="HTPM",
        total_duration_sec=45,
        dialect="nam",
    )
    all_txt03 = " ".join(sc["dialogue"][0]["text"] for sc in r03["act5_scenes"])
    check(
        "tc03_southern_dialect_warm_natural_and_lipsync_fit",
        r03["ok"]
        and ("má" in all_txt03.lower() or "nha" in all_txt03.lower())
        and r03["summary"]["syllable_pacing_overflows"] == 0
        and r03["summary"]["hard_sell_or_ad_violations"] == 0,
        f"text={all_txt03!r}, errors={r03['errors']}",
    )

    # TC04: Quỹ thời gian Hồi 5 hẹp (Hồi 4 kết thúc 39s / 45s -> 6s -> 2 beat gọn vẫn >= 70%)
    tight = copy.deepcopy(base)
    tight["act4_end_s"] = 39.0
    tight["act4_summary"]["end_s"] = 39.0
    r04 = weave_act5_resolution_and_cta(
        tight,
        sku="SP_HTPM_SAMPLE_CUTOUT.png",
        brand="HTPM",
        total_duration_sec=45,
    )
    check(
        "tc04_tight_6s_budget_2beat_weave_pass",
        r04["ok"]
        and len(r04["act5_scenes"]) == 2
        and r04["act5_scenes"][0]["product"] is None
        and r04["act5_scenes"][1]["start_pct"] >= 70.0
        and any(ref.get("sku_ref") == "SP_HTPM_SAMPLE_CUTOUT.png" for ref in r04["act5_scenes"][1]["refs"]),
        f"errors={r04['errors']}, scenes={[s['start_pct'] for s in r04['act5_scenes']]}",
    )

    # TC05: Quỹ thời gian Hồi 5 dài (Hồi 4 kết thúc 18s / 45s -> tự tách sub-beat <= 12s & SP vẫn >= 70%)
    long_tail = copy.deepcopy(base)
    long_tail["act4_end_s"] = 18.0
    long_tail["act4_summary"]["end_s"] = 18.0
    r05 = weave_act5_resolution_and_cta(
        long_tail,
        sku="SP_AVPM_BOJOMI_CUTOUT.png",
        brand="AVPM",
        total_duration_sec=45,
    )
    check(
        "tc05_long_act5_splits_clips_under_flow_limit_and_delays_product",
        r05["ok"]
        and len(r05["act5_scenes"]) >= 4
        and all(sc["duration_s"] <= FLOW_MAX_CLIP_S for sc in r05["act5_scenes"])
        and r05["summary"]["earliest_product_pct"] >= 70.0,
        f"errors={r05['errors']}, durs={[s['duration_s'] for s in r05['act5_scenes']]}",
    )

    # TC06: Đọc trực tiếp examples/sample_k4_episode.json (Hồi 1..4 = 35s) -> ghép tập 1..5 đạt WS/MLS 25–35%
    sample_path = Path(__file__).resolve().parent.parent / "examples" / "sample_k4_episode.json"
    sample_ep = json.loads(sample_path.read_text(encoding="utf-8-sig"))
    r06 = weave_act5_resolution_and_cta(
        sample_ep,
        sku="SP_HTPM_SAMPLE_CUTOUT.png",
        brand="HTPM",
        total_duration_sec=45,
    )
    comb = r06["combined_episode"]
    wide_comb = sum(1 for sc in comb["scenes"] if sc["shot_size"] in WIDE_SHOTS)
    wide_ratio_comb = wide_comb / len(comb["scenes"])
    check(
        "tc06_merge_with_sample_k4_act1_to_4_preserves_wide_ratio_and_continuity",
        r06["ok"]
        and r06["act4_end_s"] == 35.0
        and comb is not None
        and len(comb["scenes"]) == 14
        and 0.25 <= wide_ratio_comb <= 0.35
        and any(ev.get("type") == "move" for ev in r06["act5_scenes"][0]["events"]),
        f"wide={wide_comb}/{len(comb['scenes'])}={wide_ratio_comb:.2f}, errors={r06['errors']}",
    )

    # TC07: Đọc định dạng timed_beats.json từ V23 (có act_breakdown & timed_beats)
    v23_like = {
        "title": "Hũ trà trong phòng mẹ",
        "episode_id": "K4_V23_PIPE",
        "brand": "AVPM",
        "act_breakdown": [{"act": 4, "end_s": 32.0}],
        "timed_beats": [
            {"scene_id": "S1", "act": 1, "setting": "BO-1", "shot_size": "WS", "duration_s": 4},
            {"scene_id": "S2", "act": 4, "setting": "BO-2", "shot_size": "WS", "duration_s": 4},
            {"scene_id": "S3", "act": 4, "setting": "BO-2", "shot_size": "CU", "duration_s": 2},
        ],
    }
    r07 = weave_act5_resolution_and_cta(
        v23_like,
        sku="SP_AVPM_CURCUMILK_CUTOUT.png",
        brand="AVPM",
        total_duration_sec=45,
    )
    check(
        "tc07_accept_v23_timed_beats_summary_shape",
        r07["ok"] and r07["act4_end_s"] == 32.0 and r07["summary"]["earliest_product_pct"] >= 70.0,
        f"errors={r07['errors']}",
    )

    # TC08: Chuẩn hóa mã SKU ngắn (--sku ROMANCE_LOVE -> SP_HTPM_ROMANCE_LOVE_CUTOUT.png)
    r08 = weave_act5_resolution_and_cta(
        base,
        sku="ROMANCE_LOVE",
        brand="HTPM",
        total_duration_sec=45,
    )
    check(
        "tc08_normalize_short_sku_to_sp_cutout_png",
        r08["ok"] and r08["sku_ref"] == "SP_HTPM_ROMANCE_LOVE_CUTOUT.png",
        f"sku={r08['sku_ref']}, errors={r08['errors']}",
    )

    # TC09: Chặn SKU sai định dạng, rỗng hoặc tên hộp giả
    r09a = weave_act5_resolution_and_cta(base, sku="", brand="HTPM", total_duration_sec=45)
    r09b = weave_act5_resolution_and_cta(base, sku="anh_san_pham.png", brand="HTPM", total_duration_sec=45)
    r09c = weave_act5_resolution_and_cta(base, sku="white_box_product", brand="HTPM", total_duration_sec=45)
    r09d = weave_act5_resolution_and_cta(base, sku="hop_gia.png", brand="HTPM", total_duration_sec=45)
    check(
        "tc09_block_missing_invalid_or_whitebox_sku",
        any(e["code"] == "PRODUCT_SKU_MISSING" for e in r09a["errors"])
        and any(e["code"] == "PRODUCT_SKU_FORMAT" for e in r09b["errors"])
        and any(e["code"] == "WHITE_BOX_NO_SKU" for e in r09c["errors"])
        and any(e["code"] == "WHITE_BOX_NO_SKU" for e in r09d["errors"]),
        f"a={r09a['errors']}, b={r09b['errors']}, c={r09c['errors']}, d={r09d['errors']}",
    )

    # TC10: Validator chặn sản phẩm xuất hiện trước mốc 70%
    bad10 = copy.deepcopy(r01)
    bad10["act5_scenes"][1]["product"]["appear_frame"] = 600  # 600/1080 = 55.6%
    res10 = validate_act5_bundle(bad10)
    check(
        "tc10_validator_blocks_product_before_70_pct",
        not res10["ok"] and any(e["code"] == "PRODUCT_BEFORE_70_PCT" for e in res10["errors"]),
        f"errors={res10['errors']}",
    )

    # TC11: Validator chặn cảnh sản phẩm thiếu SP_*_CUTOUT.png trong refs
    bad11 = copy.deepcopy(r01)
    bad11["act5_scenes"][1]["refs"] = [r for r in bad11["act5_scenes"][1]["refs"] if r.get("type") != "product_cutout"]
    res11 = validate_act5_bundle(bad11)
    check(
        "tc11_validator_blocks_missing_sp_cutout_in_refs",
        not res11["ok"] and any(e["code"] == "ACT5_REFS_MISSING_SKU_CUTOUT" for e in res11["errors"]),
        f"errors={res11['errors']}",
    )

    # TC12: Chặn lời thoại quảng cáo cứng (hard-sell: mua ngay, giảm 50%, chốt đơn, giỏ hàng vàng)
    bad12 = copy.deepcopy(r01)
    bad12["act5_scenes"][1]["dialogue"] = [
        {"speaker": "CH-2", "text": "Mua ngay hôm nay giảm giá 50%, bấm giỏ hàng vàng chốt đơn!"}
    ]
    res12 = validate_act5_bundle(bad12)
    check(
        "tc12_validator_blocks_hard_sell_ad_copy",
        not res12["ok"] and any(e["code"] == "ACT5_HARD_SELL_AD_FORBIDDEN" for e in res12["errors"]),
        f"errors={res12['errors']}",
    )

    # TC13: Chặn câu khẳng định chữa bệnh / đặc trị y tế cấm ở Hồi 5
    bad13 = copy.deepcopy(r01)
    bad13["act5_scenes"][1]["dialogue"] = [
        {"speaker": "CH-2", "text": "Thuốc này đặc trị chữa khỏi bệnh 100%."}
    ]
    res13 = validate_act5_bundle(bad13)
    check(
        "tc13_validator_blocks_medical_cure_claims",
        not res13["ok"] and any(e["code"] == "ACT5_MEDICAL_CLAIM_FORBIDDEN" for e in res13["errors"]),
        f"errors={res13['errors']}",
    )

    # TC14: Chặn thoại dịch máy / thuyết giảng sáo rỗng kiểu AI
    bad14 = copy.deepcopy(r01)
    bad14["act5_scenes"][0]["dialogue"] = [
        {"speaker": "CH-1", "text": "Tôi cảm thấy vô cùng hối hận về hành vi của mình."}
    ]
    res14 = validate_act5_bundle(bad14)
    check(
        "tc14_validator_blocks_ai_translationese_and_preachy_lines",
        not res14["ok"] and any(e["code"] == "ACT5_AI_TRANSLATIONESE_OR_PREACHY" for e in res14["errors"]),
        f"errors={res14['errors']}",
    )

    # TC15: Chặn Bling/Glitter/Kim tuyến/Pháo hoa cho AVPM
    r15_ok = weave_act5_resolution_and_cta(
        base, sku="SP_AVPM_DIEU_KINH_CUTOUT.png", brand="AVPM", total_duration_sec=45
    )
    bad15 = copy.deepcopy(r15_ok)
    bad15["act5_scenes"][1]["effects"] = ["3D Gold Glitter Bling Text"]
    res15 = validate_act5_bundle(bad15)
    check(
        "tc15_avpm_zero_bling_strictly_enforced",
        r15_ok["ok"] and not res15["ok"] and any(e["code"] == "AVPM_BLING_FORBIDDEN" for e in res15["errors"]),
        f"ok_err={r15_ok['errors']}, bad_err={res15['errors']}",
    )

    # TC16: Kiểm định 5 Vùng Đen Cấm 9:16 (X=54..884, Y=250..1545)
    bad16 = copy.deepcopy(r01)
    bad16["act5_scenes"][1]["overlays_9x16"] = [
        {"x": 20, "y": 120, "width": 1030, "height": 100},
        {"x": 620, "y": 1460, "width": 350, "height": 130},
    ]
    res16 = validate_act5_bundle(bad16)
    codes16 = {e["code"] for e in res16["errors"]}
    check(
        "tc16_9x16_5_blackout_safezone_enforced",
        {
            "SAFEZONE_9X16_LEFT_MARGIN",
            "SAFEZONE_9X16_TOP_BLACKOUT",
            "SAFEZONE_9X16_RIGHT_MARGIN",
            "SAFEZONE_9X16_BOTTOM_BLACKOUT",
            "SAFEZONE_9X16_RIGHT_BUTTON_COL",
        }.issubset(codes16),
        f"codes={codes16}",
    )

    # TC17: Kiểm định chuẩn tên bàn giao <YYMMDD> <Thương hiệu> <tên tiếng Việt> final.mp4 & Ngang\
    bad17 = copy.deepcopy(r01)
    bad17["delivery_files"] = {
        "vertical_9x16": "HTPM_K4_ACT5_FINAL.mp4",
        "horizontal_16x9": "261129 HTPM Nồi cháo khuya hóa giải hiểu lầm final.mp4",
    }
    good17 = copy.deepcopy(r01)
    good17["delivery_files"] = {
        "vertical_9x16": r01["delivery_spec"]["vertical_9x16_filename"],
        "horizontal_16x9": r01["delivery_spec"]["horizontal_16x9_relative_path"],
    }
    res17_bad = validate_act5_bundle(bad17)
    res17_ok = validate_act5_bundle(good17)
    check(
        "tc17_delivery_naming_yymmdd_and_ngang_folder",
        {"DELIVERY_NAMING_INVALID", "HORIZONTAL_DIR_INVALID"}.issubset({e["code"] for e in res17_bad["errors"]})
        and res17_ok["ok"],
        f"bad={res17_bad['errors']}, ok={res17_ok['errors']}",
    )

    # TC18: Chặn thiếu thời lượng còn lại cho Hồi 5 (< 4s hoặc vượt tổng thời lượng)
    too_late = copy.deepcopy(base)
    too_late["act4_end_s"] = 43.0
    too_late["act4_summary"]["end_s"] = 43.0
    r18 = weave_act5_resolution_and_cta(
        too_late, sku="SP_HTPM_SAMPLE_CUTOUT.png", brand="HTPM", total_duration_sec=45
    )
    check(
        "tc18_block_insufficient_act5_budget",
        not r18["ok"] and any(e["code"] == "ACT5_BUDGET_TOO_SHORT" for e in r18["errors"]),
        f"errors={r18['errors']}",
    )

    # TC19: Chặn tràn âm tiết Lip-Sync ở Hồi 5
    bad19 = copy.deepcopy(r01)
    bad19["act5_scenes"][0]["duration_s"] = 3.0
    bad19["act5_scenes"][0]["dialogue"] = [
        {"speaker": "CH-1", "text": "Mẹ xin lỗi con nhiều lắm vì mấy hôm trước mẹ cứ nóng nảy nghe lời người ngoài mà hiểu nhầm con."}
    ]
    res19 = validate_act5_bundle(bad19)
    check(
        "tc19_block_act5_syllable_lipsync_overflow",
        not res19["ok"] and any(e["code"] == "ACT5_SYLLABLE_PACING_OVERFLOW" for e in res19["errors"]),
        f"errors={res19['errors']}",
    )

    # TC20: Kiểm thử CLI đầu cuối (--act4-summary-json, --sku, --brand AVPM, --total-duration-sec 45, --out-act5-json)
    with tempfile.TemporaryDirectory() as tmpdir:
        in_json = os.path.join(tmpdir, "act4_summary.json")
        out_json = os.path.join(tmpdir, "act5_out.json")
        out_md = os.path.join(tmpdir, "act5_out.md")
        with open(in_json, "w", encoding="utf-8") as fh:
            json.dump(base, fh, ensure_ascii=False, indent=2)
        with contextlib.redirect_stdout(io.StringIO()):
            rc = main([
                "--act4-summary-json", in_json,
                "--sku", "SP_AVPM_RO_ME_CUTOUT.png",
                "--brand", "AVPM",
                "--total-duration-sec", "45",
                "--out-act5-json", out_json,
                "--out-markdown", out_md,
                "--date-yymmdd", "261129",
            ])
        loaded = json.loads(Path(out_json).read_text(encoding="utf-8"))
        md_text = Path(out_md).read_text(encoding="utf-8")
        check(
            "tc20_cli_end_to_end_act5_weaver",
            rc == 0
            and loaded["ok"]
            and loaded["brand"] == "AVPM"
            and loaded["schema_version"] == SCHEMA_VERSION
            and loaded["summary"]["earliest_product_pct"] >= 70.0
            and any(r.get("sku_ref") == "SP_AVPM_RO_ME_CUTOUT.png" for r in loaded["act5_scenes"][1]["refs"])
            and "261129 AVPM Nồi cháo khuya hóa giải hiểu lầm final.mp4" in md_text,
            f"rc={rc}, ok={loaded.get('ok')}",
        )

    if failures:
        print("SELF_TEST_FAIL")
        for f in failures:
            print("  -", f)
        return 1
    print("SELF_TEST_OK")
    return 0


# --------------------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description=(
            "K4 Family Moral Resolution & Subtle Health Gift CTA Weaver (V27) — "
            "Biên kịch Hồi 5 Hóa Giải Tình Thân & Đưa Quà Sức Khỏe Tinh Tế "
            "(chỉ mở sau mốc >= 70% thời lượng, 0% quảng cáo cứng, khóa SP_*_CUTOUT.png trong refs)."
        )
    )
    ap.add_argument("--act4-summary-json", help="Đường dẫn tệp JSON tóm tắt Hồi 4 (hoặc Tập/Timed Beats K4)")
    ap.add_argument("--sku", help="Mã SKU hoặc tên tệp ảnh tách nền SP_<TEN>_CUTOUT.png")
    ap.add_argument("--sku-path", help="Đường dẫn tùy chọn tới file ảnh SP_*_CUTOUT.png trên đĩa")
    ap.add_argument(
        "--brand",
        type=lambda s: s.strip().upper(),
        choices=list(SUPPORTED_BRANDS),
        default=None,
        help="Nhãn hàng mục tiêu (HTPM hoặc AVPM)",
    )
    ap.add_argument(
        "--total-duration-sec",
        type=float,
        default=DEFAULT_TOTAL_DURATION_S,
        help="Tổng thời lượng tập phim (giây, mặc định: 45)",
    )
    ap.add_argument("--out-act5-json", help="Đường dẫn xuất kịch bản & kiểm định Hồi 5 JSON")
    ap.add_argument("--out-markdown", help="Đường dẫn tùy chọn xuất bảng cảnh Hồi 5 Markdown")
    ap.add_argument("--fps", type=float, default=DEFAULT_FPS, help="Tốc độ khung hình (mặc định: 24)")
    ap.add_argument("--dialect", choices=list(SUPPORTED_DIALECTS), default="bac", help="Phương ngữ thoại (bac | nam)")
    ap.add_argument("--wpm", type=float, default=DEFAULT_WPM, help="Nhịp đọc âm tiết/phút để căn Lip-Sync (mặc định: 155)")
    ap.add_argument("--date-yymmdd", help="Ngày bàn giao YYMMDD (vd: 261129)")
    ap.add_argument("--validate-only", action="store_true", help="Kiểm định trực tiếp tệp Hồi 5 JSON có sẵn")
    ap.add_argument("--strict", action="store_true", help="Trả về exit 1 nếu có bất kỳ cảnh báo nào")
    ap.add_argument("--json-report", action="store_true", help="In toàn bộ JSON kết quả ra stdout")
    ap.add_argument(
        "--self-test",
        action="store_true",
        help="Chạy bộ kiểm thử nội bộ (20 ca kiểm chứng thực tế), in SELF_TEST_OK",
    )
    args = ap.parse_args(argv)

    if args.self_test:
        return run_self_test()

    if not args.act4_summary_json:
        ap.error("cần truyền --act4-summary-json (hoặc --self-test)")

    with open(args.act4_summary_json, "r", encoding="utf-8-sig") as fh:
        payload = json.load(fh)

    if args.validate_only:
        bundle = validate_act5_bundle(payload)
    else:
        bundle = weave_act5_resolution_and_cta(
            payload,
            sku=args.sku,
            brand=args.brand,
            total_duration_sec=args.total_duration_sec,
            fps=args.fps,
            dialect=args.dialect,
            wpm=args.wpm,
            date_yymmdd=args.date_yymmdd,
            sku_path=args.sku_path,
        )

    if args.out_act5_json:
        out_dir = os.path.dirname(os.path.abspath(args.out_act5_json))
        if out_dir:
            os.makedirs(out_dir, exist_ok=True)
        with open(args.out_act5_json, "w", encoding="utf-8") as fh:
            json.dump(bundle, fh, ensure_ascii=False, indent=2)

    if args.out_markdown:
        md_dir = os.path.dirname(os.path.abspath(args.out_markdown))
        if md_dir:
            os.makedirs(md_dir, exist_ok=True)
        with open(args.out_markdown, "w", encoding="utf-8") as fh:
            fh.write(act5_markdown(bundle))

    if args.json_report:
        print(json.dumps(bundle, ensure_ascii=False, indent=2))
    else:
        print_human_summary(bundle)
        if args.out_act5_json:
            print(f"Đã xuất kịch bản Hồi 5 V27: {args.out_act5_json}")
        if args.out_markdown:
            print(f"Đã xuất bảng cảnh Hồi 5 Markdown: {args.out_markdown}")

    if not bundle["ok"]:
        return 1
    if args.strict and bundle["warnings"]:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
