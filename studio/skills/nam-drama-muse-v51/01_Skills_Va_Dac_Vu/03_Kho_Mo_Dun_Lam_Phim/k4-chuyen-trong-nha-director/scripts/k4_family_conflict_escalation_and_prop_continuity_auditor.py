# -*- coding: utf-8 -*-
"""K4 Family Conflict Escalation & Prop Continuity Auditor (Siêu Kỹ Năng #61 — V32).

Trạm kiểm định độc lập Kịch Bản & Prompt Phim Gia Đình K4 (*Chuyện Trong Nhà /
Mẹ Chồng Nàng Dâu — HTPM / AVPM*) chuẩn **V32 Omega Sovereign** trước khi sinh
video hàng loạt trên Google Flow (`Thành phần` / `videoMode: "reference"`):

  1. **Leo thang xung đột 5 Hồi & Chuỗi hành động nhân quả vật lý 100%**:
     - Đủ 5 hồi đúng thứ tự, có Hook xung đột trong 3 giây đầu, đỉnh xung đột
       tăng tiến tới Hồi 4 (không tụt/phẳng sớm).
     - Chuỗi nhân quả vật lý khép kín cho mọi tang vật (`PR-x`):
       `giấu đồ (hide)` -> `phát hiện (discover + method)` [-> `chỉ điểm (tip_off)`]
       -> `bước/chạy qua đối chất (move walk/run tới tận nơi + confront/catch tại trận)`
       -> `thu hồi (recover)`. Chặn dịch chuyển tức thời & nhảy cóc biết trước.
  2. **Liên tục đạo cụ & tang vật xuyên suốt từng cảnh (`prop_continuity`)**:
     - Theo dõi `holder`, `location`, `status` từng cảnh; chặn `PROP_VANISHED`,
       `PROP_TELEPORT`, `PROP_CUSTODY_CONFLICT` và `PROP_VISIBLE_WHILE_HIDDEN`.
  3. **Tỷ lệ `25%–35%` cảnh Toàn `WS`/`MLS` & Nhịp Sóng**:
     - Khóa tỷ lệ cảnh Toàn/Trung-Toàn (`WS`/`MLS`/`EWS`/`LS`) trong `25%–35%`
       tổng số cảnh, kiểm `duration_s` Flow (`1–15s`), Wave Pacing và cảnh Toàn
       mở bối cảnh / bắt quả tang Hồi 4.
  4. **Giữ Trục 180° & Hướng Nhìn Liên Mạch (`axis_180`)**:
     - Chặn nhảy trục 180° (`AXIS_JUMP_180`) khi đổi `camera_side` cùng bối cảnh
       mà không có `axis_reset` trên cảnh Toàn hoặc `camera_crosses_line_on_screen`,
       chặn `POSITION_JUMP`, `SCREEN_DIRECTION_FLIP` và lệch hướng nhìn (`EYELINE_MISMATCH_180`).
  5. **Mặt Bàn Sạch `0%` Hộp Trắng Giả Khi Thiếu `SKU_REF` Trong `refs`**:
     - Cảnh thiếu `SP_<TEN>_CUTOUT.png` trong `refs`: khóa mặt bàn sạch `0%` hộp
       trắng/hộp trơn/lọ giả trong cả `table_props`, `props` lẫn `prompt`/`flow_prompt`
       (có loại trừ mệnh đề phủ định như *"không hộp trắng giả"* để không báo nhầm).
     - Cảnh có sản phẩm: bắt buộc ở Hồi 5 sau mốc `>= 70%` thời lượng và đính kèm
       đúng `SP_<TEN>_CUTOUT.png` trong `refs` của chính cảnh đó.
  6. **Chuẩn Studio V32**:
     - `0% Bling` cho An Vượng Pharma (`AVPM`).
     - 5 Vùng Đen Cấm `9:16` (`1080×1920`, Vùng Trắng `X=54..884, Y=250..1545`).
     - Quy chuẩn tên bàn giao `<YYMMDD> <Thương hiệu> <tên tiếng Việt> final.mp4`
       (dọc `9:16`) và `Ngang\\<YYMMDD> <Thương hiệu> <tên tiếng Việt> final.mp4` (ngang `16:9`).

Cách dùng (Python 3.11, UTF-8, thuần thư viện chuẩn):
  python -X utf8 scripts/k4_family_conflict_escalation_and_prop_continuity_auditor.py --self-test
  python -X utf8 scripts/k4_family_conflict_escalation_and_prop_continuity_auditor.py ^
      --scenes-json scenes.json ^
      --out-verdict-json verdict_v32.json
"""
from __future__ import annotations

import argparse
import contextlib
import copy
import datetime as _dt
import io
import json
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

VERSION = "V32"
SCHEMA_VERSION = "K4_CONFLICT_ESCALATION_PROP_CONTINUITY_VERDICT_V32"

ACT_NAMES = {
    1: "Hồi 1 — Hook & Mồi xung đột (0–3s đầu)",
    2: "Hồi 2 — Gài bẫy / Giấu đồ",
    3: "Hồi 3 — Leo thang oan ức & Phát hiện / Chỉ điểm",
    4: "Hồi 4 — Bước qua đối chất, Bắt quả tang tại trận & Thu hồi tang vật",
    5: "Hồi 5 — Hóa giải tình thân & Lồng ghép sản phẩm tinh tế (SKU_REF)",
}

SHOT_SIZES = {"EWS", "WS", "LS", "MLS", "MS", "MCU", "CU", "ECU", "OTS", "INSERT"}
WIDE_SHOTS = {"EWS", "WS", "LS", "MLS"}
WS_MLS_EXACT = {"WS", "MLS"}
WIDE_MIN = 0.25
WIDE_MAX = 0.35
FLOW_MIN_S = 1.0
FLOW_MAX_S = 15.0
PRODUCT_TAIL_RATIO = 0.70

MIRROR_SIDE = {"left": "right", "right": "left", "center": "center"}
VALID_CAMERA_SIDES = {"A", "B"}
MOVE_MODES = {"walk", "run", "step", "bước", "chạy", "đi", "tiến"}

EVENT_TYPES = {
    "move",
    "pickup",
    "take",
    "handover",
    "give",
    "place",
    "put",
    "hide",
    "discover",
    "tip_off",
    "confront",
    "unhide",
    "retrieve",
    "catch",
    "recover",
    "dispose",
    "store",
}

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

WHITE_BOX_EXPLICIT_PHRASES = (
    "hộp trắng",
    "hop trang",
    "hộp trơn",
    "hop tron",
    "hộp không nhãn",
    "hop khong nhan",
    "hộp trống chữ",
    "hop trong chu",
    "hộp rỗng",
    "hop rong",
    "hộp giả",
    "hop gia",
    "lọ trắng",
    "lo trang",
    "chai trắng",
    "chai trang",
    "lọ không nhãn",
    "chai không nhãn",
    "bao bì trắng",
    "white box",
    "blank box",
    "unlabeled box",
    "unlabelled box",
    "plain box",
    "generic box",
    "generic bottle",
    "dummy box",
    "placeholder box",
    "no-label box",
)

TABLE_BOX_PACKAGE_WORDS = (
    "hộp",
    "hop ",
    "lọ",
    "chai",
    "tuýp",
    "tuyp",
    "vỉ thuốc",
    "gói sản phẩm",
    "sản phẩm",
    "san pham",
    "product",
    "package",
    "packaging",
    "carton",
    "bottle",
    "jar",
    "box",
)

PROMPT_COMMERCIAL_BOX_PATTERNS = (
    re.compile(
        r"\b(?:hộp\s+(?:thuốc|kem|mỹ\s+phẩm|thực\s+phẩm|sản\s+phẩm|chức\s+năng|trắng|trơn|giả|không\s+nhãn|trống\s+chữ|rỗng)"
        r"|lọ\s+(?:thuốc|kem|trắng|trơn|không\s+nhãn|sản\s+phẩm)"
        r"|chai\s+(?:serum|thuốc|trắng|trơn|không\s+nhãn|sản\s+phẩm)"
        r"|white\s+box|blank\s+box|unlabell?ed\s+box|plain\s+box|dummy\s+box|placeholder\s+box|generic\s+(?:box|bottle|jar))\b",
        re.IGNORECASE,
    ),
)

NEGATED_CLEAN_LOCK_CLAUSE_RE = re.compile(
    r"(?:0%\s*(?:hộp|lọ|chai|box|bling|glitter|kim\s+tuyến)[^.;,\n]*"
    r"|(?:tuyệt\s+đối\s+)?không\s+(?:có\s+)?(?:hộp|lọ|chai|bao\s+bì|sản\s+phẩm|đồ\s+vật|bling|glitter|kim\s+tuyến|pháo\s+hoa)[^.;\n]*"
    r"|(?:no|without|zero)\s+(?:any\s+)?(?:white\s+|blank\s+|plain\s+|unlabell?ed\s+|generic\s+|fake\s+|dummy\s+)?(?:box(?:es)?|bottle(?:s)?|jar(?:s)?|product(?:s)?|packaging|bling|glitter|sparkle)[^.;\n]*)",
    re.IGNORECASE,
)

CLEAN_TABLE_LOCK_PHRASES = (
    "mặt bàn trống",
    "mat ban trong",
    "bàn trống hoàn toàn",
    "bàn trống gọn gàng",
    "mặt bàn sạch",
    "không hộp",
    "empty table",
    "clean table",
    "bare table",
    "no boxes",
    "no white box",
)

TABLE_MENTION_RE = re.compile(r"\b(?:mặt\s+bàn|bàn\s+(?:trà|ăn|gỗ|khách|bếp)|trên\s+bàn|table\s+surface|on\s+the\s+table)\b", re.IGNORECASE)

AVPM_BLING_PATTERNS = (
    re.compile(r"\bbling\b", re.IGNORECASE),
    re.compile(r"\bglitter\b", re.IGNORECASE),
    re.compile(r"\bsparkle_burst\b", re.IGNORECASE),
    re.compile(r"\bgold_bling\b", re.IGNORECASE),
    re.compile(r"kim\s+tuyến", re.IGNORECASE),
    re.compile(r"pháo\s+hoa", re.IGNORECASE),
    re.compile(r"bling\s*text", re.IGNORECASE),
)

CONFLICT_TEXT_PATTERNS = (
    re.compile(r"(?:chưa\s+mua|không\s+ra\s+gì|lấy\s+trộm|ăn\s+cắp|trả\s+(?:lại|ngay)|vu\s+oan|dám|bất\s+hiếu|vô\s+tích\s+sự|mất\s+rồi|đâu\s+rồi|thì\s+ra|quát|mắng|trừng\s+mắt|cãi|đập\s+bàn|chỉ\s+tay|lườm|khóc|uất\s+ức)", re.IGNORECASE),
)

CAUSAL_LEAP_PROMPT_PATTERNS = (
    re.compile(r"(?:đột\s+nhiên\s+xuất\s+hiện\s+tại|tự\s+dưng\s+biết\s+(?:chỗ|nơi)\s+giấu|dịch\s+chuyển\s+tức\s+thời|teleport(?:s|ed)?\s+to)", re.IGNORECASE),
)


# --------------------------------------------------------------------------------------
# Tiện ích chuẩn hóa & phát hiện ngữ nghĩa
# --------------------------------------------------------------------------------------
def _norm(text: Any) -> str:
    return re.sub(r"\s+", " ", str(text or "").strip().lower())


def _strip_negated_clean_clauses(text: str) -> str:
    """Loại bỏ mệnh đề phủ định khóa sạch (vd: 'không hộp trắng giả', '0% bling') trước khi quét vi phạm."""
    return NEGATED_CLEAN_LOCK_CLAUSE_RE.sub(" ", str(text or ""))


def _find_white_box_phrase(text: str, *, allow_negation_strip: bool = True) -> str | None:
    raw = _strip_negated_clean_clauses(text) if allow_negation_strip else str(text or "")
    variants = (_norm(raw), _norm(raw.replace("_", " ").replace("-", " ")))
    for v in variants:
        low = f" {v} "
        for phrase in WHITE_BOX_EXPLICIT_PHRASES:
            if phrase in low:
                return phrase
    return None


def _looks_like_table_box_or_package(text: str) -> bool:
    t = f" {_norm(text)} "
    return any(w in t for w in TABLE_BOX_PACKAGE_WORDS)


def _find_prompt_commercial_box(text: str) -> str | None:
    cleaned = _strip_negated_clean_clauses(text)
    wb = _find_white_box_phrase(cleaned, allow_negation_strip=False)
    if wb:
        return wb
    for pat in PROMPT_COMMERCIAL_BOX_PATTERNS:
        m = pat.search(cleaned)
        if m:
            return m.group(0)
    return None


def detect_brand(ep: dict[str, Any], cli_brand: str | None = None) -> str:
    raw = str(cli_brand or ep.get("brand") or "").strip()
    if raw:
        up = raw.upper().replace("-", "_").replace(" ", "_")
        if "AVPM" in up or "AN_VUONG" in up or "AN_VƯỢNG" in up:
            return "AVPM"
        if "HTPM" in up or "HANG_THU" in up or "HẰNG_THU" in up:
            return "HTPM"
        if "VH" in up or "VIET_HAN" in up or "VIỆT_HÀN" in up:
            return "VH-TT"
        return raw
    hay = " ".join(
        str(ep.get(k) or "") for k in ("sku_ref", "sku", "episode_id", "title")
    ).upper()
    if "AVPM" in hay or "AN VƯỢNG" in hay or "AN VUONG" in hay:
        return "AVPM"
    if "VH_TT" in hay or "VIỆT HÀN" in hay or "VIET HAN" in hay:
        return "VH-TT"
    return "HTPM"


def resolve_date_yymmdd(ep: dict[str, Any], cli_date: str | None = None) -> str:
    val = str(cli_date or ep.get("date_yymmdd") or "").strip()
    if re.fullmatch(r"\d{6}", val):
        return val
    return _dt.datetime.now().strftime("%y%m%d")


def _clean_title_for_filename(title: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|]+', " ", str(title or "").strip())
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned or "Tập K4"


def build_delivery_spec(ep: dict[str, Any], brand: str, date_yymmdd: str) -> dict[str, Any]:
    title = _clean_title_for_filename(str(ep.get("title") or ep.get("episode_id") or "Tập K4"))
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
    """Kiểm định chuẩn tên <YYMMDD> <Thương hiệu> <tên tiếng Việt> final.mp4 & Ngang\\."""
    issues: list[tuple[str, str]] = []
    norm_path = str(path_str or "").strip().replace("/", "\\")
    if not norm_path:
        return [("DELIVERY_NAMING_INVALID", "Đường dẫn file bàn giao bị rỗng.")]
    parts = [p for p in norm_path.split("\\") if p]
    base = parts[-1]
    if SCREAMING_NAME_RE.match(base):
        issues.append(
            (
                "DELIVERY_NAMING_INVALID",
                f"Cấm đặt tên IN_HOA_GACH_DUOI ({base!r}); bắt buộc dùng '<YYMMDD> <Thương hiệu> <tên tiếng Việt> final.mp4'.",
            )
        )
    elif not DELIVERY_BASENAME_RE.match(base):
        issues.append(
            (
                "DELIVERY_NAMING_INVALID",
                f"Tên file {base!r} chưa đúng mẫu '<YYMMDD> <Thương hiệu> <tên tiếng Việt> final.mp4'.",
            )
        )
    if aspect == "16:9":
        parent = parts[-2] if len(parts) >= 2 else ""
        if parent.lower() != "ngang":
            issues.append(
                (
                    "HORIZONTAL_DIR_INVALID",
                    f"Bản ngang 16:9 ({norm_path!r}) bắt buộc nằm trong thư mục con 'Ngang\\'.",
                )
            )
    return issues


def validate_safe_zone_9x16_box(box: dict[str, Any]) -> list[tuple[str, str]]:
    """Kiểm định hộp đồ họa/phụ đề 9:16 (1080x1920) chống chạm 5 Vùng Đen Cấm."""
    issues: list[tuple[str, str]] = []
    if "transform_y" in box or "transform_x" in box:
        ty = float(box.get("transform_y", 0.0))
        tx = float(box.get("transform_x", 0.0))
        width_px = float(box.get("width_px", 680.0))
        if ty > 0.74:
            issues.append(
                (
                    "SAFEZONE_9X16_TOP_BLACKOUT",
                    f"CapCut transform_y={ty:.2f} > +0.74 lọt Vùng Đen Đỉnh (Y=0..248px).",
                )
            )
        if ty < -0.61:
            issues.append(
                (
                    "SAFEZONE_9X16_BOTTOM_BLACKOUT",
                    f"CapCut transform_y={ty:.2f} < -0.61 lọt Vùng Đen Đáy (Y=1548..1920px).",
                )
            )
        if ty <= 0.10:
            center_x = 540.0 + tx * 540.0
            left_x = center_x - width_px / 2.0
            right_x = center_x + width_px / 2.0
            if left_x < SAFE_X_MIN:
                issues.append(
                    (
                        "SAFEZONE_9X16_LEFT_MARGIN",
                        f"Mép trái CapCut={left_x:.0f}px < {SAFE_X_MIN}px.",
                    )
                )
            if right_x > SAFE_X_MAX_LOWER:
                issues.append(
                    (
                        "SAFEZONE_9X16_RIGHT_BUTTON_COL",
                        f"Mép phải CapCut={right_x:.0f}px > {SAFE_X_MAX_LOWER}px chạm Cột nút Phải-Dưới (giữ transform_x=0.0 (X=540) và thu rộng <= 680px).",
                    )
                )
        else:
            center_x = 540.0 + tx * 540.0
            left_x = center_x - width_px / 2.0
            right_x = center_x + width_px / 2.0
            if left_x < SAFE_X_MIN:
                issues.append(("SAFEZONE_9X16_LEFT_MARGIN", f"Mép trái CapCut={left_x:.0f}px < {SAFE_X_MIN}px."))
            if right_x > SAFE_X_MAX_UPPER:
                issues.append(("SAFEZONE_9X16_UPPER_RIGHT_MARGIN", f"Mép phải trên CapCut={right_x:.0f}px > {SAFE_X_MAX_UPPER}px."))
        return issues

    x1 = float(box.get("x1", box.get("x", SAFE_X_MIN)))
    y1 = float(box.get("y1", box.get("y", SAFE_Y_MIN)))
    if "x2" in box:
        x2 = float(box["x2"])
    else:
        x2 = x1 + float(box.get("w", box.get("width", 0.0)))
    if "y2" in box:
        y2 = float(box["y2"])
    else:
        y2 = y1 + float(box.get("h", box.get("height", 0.0)))

    if y1 < SAFE_Y_MIN:
        issues.append(("SAFEZONE_9X16_TOP_BLACKOUT", f"y1={y1:.0f}px < {SAFE_Y_MIN}px chạm Vùng Đen Đỉnh (0..248px)."))
    if y2 > SAFE_Y_MAX:
        issues.append(("SAFEZONE_9X16_BOTTOM_BLACKOUT", f"y2={y2:.0f}px > {SAFE_Y_MAX}px chạm Vùng Đen Đáy (1548..1920px)."))
    if x1 < SAFE_X_MIN:
        issues.append(("SAFEZONE_9X16_LEFT_MARGIN", f"x1={x1:.0f}px < {SAFE_X_MIN}px chạm Lề Trái cấm (0..52px)."))
    if y2 >= LOWER_HALF_Y:
        if x2 > SAFE_X_MAX_LOWER:
            issues.append(
                (
                    "SAFEZONE_9X16_RIGHT_BUTTON_COL",
                    f"x2={x2:.0f}px > {SAFE_X_MAX_LOWER}px ở nửa dưới (y2={y2:.0f}px >= {LOWER_HALF_Y}px) chạm Cột nút tương tác Phải-Dưới.",
                )
            )
    else:
        if x2 > SAFE_X_MAX_UPPER:
            issues.append(
                (
                    "SAFEZONE_9X16_UPPER_RIGHT_MARGIN",
                    f"x2={x2:.0f}px > {SAFE_X_MAX_UPPER}px ở nửa trên chạm Lề Phải cấm (1026..1080px).",
                )
            )
    return issues


def _extract_scene_refs(sc: dict[str, Any]) -> list[str]:
    """Trích xuất danh sách ref string chuẩn hóa từ scene['refs'] / reference_images / ref_images."""
    out: list[str] = []
    for key in ("refs", "reference_images", "ref_images"):
        raw = sc.get(key)
        if not isinstance(raw, list):
            continue
        for item in raw:
            if isinstance(item, str) and item.strip():
                out.append(item.strip())
            elif isinstance(item, dict):
                for fk in ("sku_ref", "filename", "path", "file", "id", "name"):
                    val = item.get(fk)
                    if isinstance(val, str) and val.strip():
                        out.append(val.strip())
                        break
    return out


def _extract_valid_sku_basenames(ref_list: list[str]) -> list[str]:
    skus: list[str] = []
    for r in ref_list:
        base = os.path.basename(r.replace("\\", "/"))
        if SKU_RE.match(base) and base not in skus:
            skus.append(base)
    return skus


def _scene_text_blob(sc: dict[str, Any]) -> str:
    parts: list[str] = []
    for k in ("prompt", "flow_prompt", "visual_prompt", "action", "scene_description", "visual_lock"):
        val = sc.get(k)
        if isinstance(val, str) and val.strip():
            parts.append(val.strip())
    return " ".join(parts)


def _scene_dialogue_blob(sc: dict[str, Any]) -> str:
    lines: list[str] = []
    for d in sc.get("dialogue") or []:
        if isinstance(d, dict) and d.get("text"):
            lines.append(str(d["text"]))
        elif isinstance(d, str):
            lines.append(d)
    return " ".join(lines)


def _chars(sc: dict[str, Any]) -> list[str]:
    return [str(c) for c in (sc.get("characters") or []) if str(c).strip()]


def normalize_input_payload(raw_data: Any) -> dict[str, Any]:
    """Chuẩn hóa --scenes-json (chấp nhận Episode dict, Combined V27 dict, hoặc list scenes thuần)."""
    if isinstance(raw_data, list):
        scenes = [s for s in raw_data if isinstance(s, dict)]
        ep: dict[str, Any] = {
            "title": "Kịch bản K4 kiểm định V32",
            "episode_id": "K4_SCENES_LIST",
            "scenes": scenes,
        }
        # Suy luận sku_ref & initial_locations từ danh sách scenes nếu không có header
        for sc in scenes:
            prod = sc.get("product")
            if isinstance(prod, dict) and prod.get("sku_ref"):
                ep["sku_ref"] = prod["sku_ref"]
                break
        if "sku_ref" not in ep:
            for sc in scenes:
                skus = _extract_valid_sku_basenames(_extract_scene_refs(sc))
                if skus:
                    ep["sku_ref"] = skus[0]
                    break
        return ep

    if isinstance(raw_data, dict):
        if isinstance(raw_data.get("combined_episode"), dict):
            merged = copy.deepcopy(raw_data["combined_episode"])
            for k in ("brand", "date_yymmdd", "delivery_files", "sku_ref", "title", "episode_id"):
                if k in raw_data and k not in merged:
                    merged[k] = raw_data[k]
            return merged
        ep = copy.deepcopy(raw_data)
        if "scenes" not in ep and isinstance(ep.get("act5_scenes"), list):
            ep["scenes"] = ep["act5_scenes"]
        return ep

    raise ValueError("Đầu vào --scenes-json phải là JSON object (có khóa 'scenes') hoặc JSON array các cảnh.")


# --------------------------------------------------------------------------------------
# Báo cáo kiểm định V32
# --------------------------------------------------------------------------------------
class AuditReport:
    def __init__(self) -> None:
        self.errors: list[dict[str, str]] = []
        self.warnings: list[dict[str, str]] = []

    def err(self, gate: str, code: str, scene: str, msg: str) -> None:
        self.errors.append({"gate": gate, "code": code, "scene": scene, "msg": msg})

    def warn(self, gate: str, code: str, scene: str, msg: str) -> None:
        self.warnings.append({"gate": gate, "code": code, "scene": scene, "msg": msg})

    def gate_ok(self, gate: str) -> bool:
        return not any(e["gate"] == gate for e in self.errors)

    def error_codes(self) -> set[str]:
        return {e["code"] for e in self.errors}

    def warning_codes(self) -> set[str]:
        return {w["code"] for w in self.warnings}


# --------------------------------------------------------------------------------------
# Gate 1 & 2: Leo Thang Xung Đột 5 Hồi, Chuỗi Nhân Quả Vật Lý & Liên Tục Đạo Cụ
# --------------------------------------------------------------------------------------
def _infer_setting_location_alias(ep: dict[str, Any]) -> dict[str, set[str]]:
    """Ánh xạ mã bối cảnh BO-x -> các từ khóa vị trí hợp lệ trong bối cảnh đó."""
    cast = ep.get("cast") or {}
    aliases: dict[str, set[str]] = {}
    for k, v in cast.items():
        if not str(k).startswith("BO-"):
            continue
        role = _norm(v.get("role") if isinstance(v, dict) else v)
        s: set[str] = {_norm(k)}
        if role:
            s.add(role)
        aliases[str(k)] = s
    return aliases


def _location_matches_setting(location: str, setting: str, setting_aliases: dict[str, set[str]]) -> bool:
    """Kiểm tra tương thích lỏng giữa location (vd 'tủ bếp') và setting ('BO-2' -> 'bếp')."""
    loc_n = _norm(location)
    if not loc_n or not setting:
        return True
    keys = setting_aliases.get(setting)
    if not keys:
        return True
    for k in keys:
        if not k or k.startswith("bo-"):
            continue
        if k in loc_n or loc_n in k:
            return True
    # Kiểm tra rõ ràng xung đột sang bối cảnh KHÁC đã biết
    for other_st, other_keys in setting_aliases.items():
        if other_st == setting:
            continue
        for ok in other_keys:
            if not ok or ok.startswith("bo-"):
                continue
            if ok in loc_n or loc_n in ok:
                return False
    return True


def audit_conflict_escalation_causality_and_props(
    ep: dict[str, Any], rep: AuditReport
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    scenes = ep.get("scenes") or []
    if not scenes:
        rep.err("conflict_escalation", "NO_SCENES", "-", "Kịch bản không có cảnh nào để kiểm định.")
        return (
            {"ok": False, "act_coverage": [], "hook_3s_ok": False, "tension_arc": {}},
            {"ok": False, "items": {}},
            {"ok": False, "props_ledger": {}, "scene_snapshots": []},
        )

    # 1) Cấu trúc 5 hồi & Leo thang xung đột
    seen_ids: set[str] = set()
    last_act = 0
    acts_present: set[int] = set()
    act_tensions: dict[int, list[float]] = {a: [] for a in ACT_NAMES}
    elapsed = 0.0
    hook_3s_found = False

    for sc in scenes:
        sid = str(sc.get("id", "?"))
        if sid in seen_ids:
            rep.err("conflict_escalation", "DUPLICATE_SCENE_ID", sid, f"Trùng mã cảnh {sid!r}.")
        seen_ids.add(sid)

        act = sc.get("act")
        if act not in ACT_NAMES:
            rep.err("conflict_escalation", "ACT_INVALID", sid, f"act phải nằm trong 1..5, nhận {act!r}.")
        else:
            if act < last_act:
                rep.err(
                    "conflict_escalation",
                    "ESCALATION_ACT_ORDER_INVALID",
                    sid,
                    f"Hồi {act} xuất hiện sau Hồi {last_act} (đảo ngược mạch leo thang 5 hồi).",
                )
            last_act = max(last_act, act)
            acts_present.add(act)

        dur = float(sc.get("duration_s") or 0.0)
        # Kiểm tra Hook xung đột trong 3 giây đầu (cảnh bắt đầu < 3.0s)
        if elapsed < 3.0 - 1e-9:
            dial = _scene_dialogue_blob(sc)
            txt = _scene_text_blob(sc)
            combined = f"{dial} {txt}".strip()
            has_hook_flag = bool(sc.get("is_hook") or sc.get("hook"))
            has_conflict_cue = bool(
                has_hook_flag
                or any(p.search(combined) for p in CONFLICT_TEXT_PATTERNS)
                or (len(dial.strip()) >= 8 and ("!" in dial or "?" in dial))
            )
            if has_conflict_cue:
                hook_3s_found = True

        # Ghi nhận đường cong căng thẳng (nếu có tension_level 1..10)
        tl = sc.get("tension_level")
        if isinstance(tl, (int, float)) and act in act_tensions:
            act_tensions[act].append(float(tl))

        # Kiểm tra câu prompt có dấu hiệu nhảy cóc nhân quả
        prompt_blob = _scene_text_blob(sc)
        for pat in CAUSAL_LEAP_PROMPT_PATTERNS:
            m = pat.search(prompt_blob)
            if m:
                rep.err(
                    "physical_causal_chain",
                    "PROMPT_CAUSAL_LEAP_FORBIDDEN",
                    sid,
                    f"Prompt chứa mô tả nhảy cóc vật lý {m.group(0)!r} — bắt buộc quay đủ cảnh di chuyển & phát hiện.",
                )

        elapsed += dur

    for a in ACT_NAMES:
        if a not in acts_present:
            rep.err("conflict_escalation", "ESCALATION_ACT_MISSING", "-", f"Thiếu {ACT_NAMES[a]}.")

    if not hook_3s_found:
        rep.err(
            "conflict_escalation",
            "ESCALATION_HOOK_MISSING_3S",
            str(scenes[0].get("id", "S01")),
            "3 giây đầu (Hồi 1) thiếu câu thoại/hành động Hook mồi xung đột gia đình.",
        )

    tension_peak_by_act: dict[str, float] = {}
    for a in sorted(act_tensions):
        if act_tensions[a]:
            tension_peak_by_act[f"act_{a}"] = max(act_tensions[a])

    # Nếu kịch bản khai báo tension_level -> xác minh leo thang Act 1 -> Act 3 -> Act 4 đỉnh cao trào
    if "act_1" in tension_peak_by_act and "act_4" in tension_peak_by_act:
        if tension_peak_by_act["act_4"] <= tension_peak_by_act["act_1"]:
            rep.err(
                "conflict_escalation",
                "ESCALATION_CONFLICT_PLATEAU_OR_DROP",
                "-",
                f"Đỉnh căng thẳng Hồi 4 ({tension_peak_by_act['act_4']}) không cao hơn Hồi 1 ({tension_peak_by_act['act_1']}).",
            )
    if "act_3" in tension_peak_by_act and "act_4" in tension_peak_by_act:
        if tension_peak_by_act["act_4"] < tension_peak_by_act["act_3"]:
            rep.err(
                "conflict_escalation",
                "ESCALATION_CONFLICT_PLATEAU_OR_DROP",
                "-",
                f"Căng thẳng Hồi 4 ({tension_peak_by_act['act_4']}) tụt thấp hơn Hồi 3 ({tension_peak_by_act['act_3']}) trước khi bắt quả tang.",
            )

    # 2) Chuỗi hành động nhân quả vật lý & Sổ cái liên tục đạo cụ từng cảnh
    setting_aliases = _infer_setting_location_alias(ep)
    actor_loc: dict[str, str] = dict(ep.get("initial_locations") or {})
    actor_moved_to: dict[str, set[str]] = {}
    for a, loc_init in actor_loc.items():
        actor_moved_to[a] = set()

    # Suy luận initial_locations cho kịch bản list thuần nếu tác giả không khai báo initial_locations
    if not actor_loc:
        for sc in scenes:
            st = str(sc.get("setting", ""))
            st_label = ""
            if st in setting_aliases:
                for cand in setting_aliases[st]:
                    if not cand.startswith("bo-"):
                        st_label = cand
                        break
            for ch in _chars(sc):
                if ch not in actor_loc and st_label:
                    actor_loc[ch] = st_label
                    actor_moved_to.setdefault(ch, set())

    # Trạng thái chuỗi nhân quả tang vật (PR-x) & sổ cái liên tục đạo cụ
    causal_items: dict[str, dict[str, Any]] = {}
    prop_ledger: dict[str, dict[str, Any]] = {}
    scene_snapshots: list[dict[str, Any]] = []
    held_last_seen_without: dict[str, int] = {}

    def _ensure_prop(item_id: str, sid: str) -> dict[str, Any]:
        if item_id not in prop_ledger:
            prop_ledger[item_id] = {
                "item": item_id,
                "status": "unplaced",
                "holder": None,
                "location": None,
                "first_scene": sid,
                "last_event_scene": sid,
                "history": [],
            }
        return prop_ledger[item_id]

    cur_t = 0.0
    for sc in scenes:
        sid = str(sc.get("id", "?"))
        act = sc.get("act")
        setting = str(sc.get("setting", ""))
        dur = float(sc.get("duration_s") or 0.0)
        events = sc.get("events") or []

        # Các item có sự kiện hợp lệ cho phép xuất hiện trong cảnh này
        legit_visible_events_items: set[str] = set()
        scene_event_items_touched: set[str] = set()

        for ev in events:
            t = str(ev.get("type") or "").strip().lower()
            actor = ev.get("actor")
            item = ev.get("item")

            if t not in EVENT_TYPES:
                rep.err("physical_causal_chain", "CAUSAL_UNKNOWN_EVENT", sid, f"Sự kiện không hợp lệ: {t!r}.")
                continue

            if actor and actor not in actor_loc and t != "move":
                rep.err(
                    "physical_causal_chain",
                    "CAUSAL_ACTOR_UNPLACED",
                    sid,
                    f"Nhân vật {actor} chưa khai báo vị trí ban đầu (initial_locations).",
                )

            if t == "move":
                mode = _norm(ev.get("mode"))
                if mode not in MOVE_MODES:
                    rep.err(
                        "physical_causal_chain",
                        "CAUSAL_MOVE_MODE_INVALID",
                        sid,
                        f"{actor} di chuyển phải ghi rõ walk/run/step (bước/chạy), nhận {ev.get('mode')!r}.",
                    )
                dest = str(ev.get("to") or "").strip()
                if not dest:
                    rep.err("physical_causal_chain", "CAUSAL_MOVE_TARGET_MISSING", sid, f"{actor} di chuyển nhưng thiếu điểm đến 'to'.")
                    continue
                actor_loc[actor] = dest
                actor_moved_to.setdefault(actor, set()).add(_norm(dest))
                # Mọi đạo cụ nhân vật này đang cầm trên tay di chuyển cùng nhân vật
                for pid, pst in prop_ledger.items():
                    if pst["status"] == "held" and pst["holder"] == actor:
                        pst["location"] = dest
                        pst["history"].append({"scene": sid, "event": "carry_move", "actor": actor, "location": dest})
                continue

            if not item:
                rep.err("physical_causal_chain", "CAUSAL_ITEM_MISSING", sid, f"Sự kiện '{t}' thiếu mã tang vật/đạo cụ 'item'.")
                continue

            item = str(item)
            scene_event_items_touched.add(item)
            pst = _ensure_prop(item, sid)
            cst = causal_items.get(item)

            if t in {"pickup", "take"}:
                if pst["status"] == "held" and pst["holder"] and pst["holder"] != actor:
                    rep.err(
                        "prop_continuity",
                        "PROP_CUSTODY_CONFLICT",
                        sid,
                        f"{actor} cầm {item} dù {pst['holder']} đang giữ mà chưa bàn giao/thu hồi.",
                    )
                if pst["status"] == "hidden":
                    # Chỉ cho phép rút đồ đang giấu nếu actor là culprit hoặc knower và đứng đúng chỗ giấu
                    where = pst["location"]
                    if where and actor_loc.get(actor) != where:
                        rep.err(
                            "prop_continuity",
                            "PROP_TELEPORT",
                            sid,
                            f"{actor} ở '{actor_loc.get(actor)}' nhưng lấy {item} đang giấu ở '{where}'.",
                        )
                pst["status"] = "held"
                pst["holder"] = actor
                pst["location"] = actor_loc.get(actor) or pst["location"]
                pst["last_event_scene"] = sid
                pst["history"].append({"scene": sid, "event": t, "actor": actor, "location": pst["location"]})
                legit_visible_events_items.add(item)

            elif t in {"handover", "give"}:
                to_actor = ev.get("to")
                if not to_actor:
                    rep.err("prop_continuity", "PROP_HANDOVER_TARGET_MISSING", sid, f"handover {item} thiếu người nhận 'to'.")
                    continue
                if pst["status"] == "held" and pst["holder"] and pst["holder"] != actor:
                    rep.err(
                        "prop_continuity",
                        "PROP_CUSTODY_CONFLICT",
                        sid,
                        f"{actor} trao {item} nhưng thực tế {pst['holder']} đang cầm.",
                    )
                pst["status"] = "held"
                pst["holder"] = to_actor
                pst["location"] = actor_loc.get(to_actor) or actor_loc.get(actor) or pst["location"]
                pst["last_event_scene"] = sid
                pst["history"].append({"scene": sid, "event": t, "from": actor, "to": to_actor, "location": pst["location"]})
                legit_visible_events_items.add(item)

            elif t in {"place", "put"}:
                where = str(ev.get("location") or actor_loc.get(actor) or "").strip()
                if pst["status"] == "held" and pst["holder"] and pst["holder"] != actor:
                    rep.err(
                        "prop_continuity",
                        "PROP_CUSTODY_CONFLICT",
                        sid,
                        f"{actor} đặt {item} nhưng {pst['holder']} đang cầm.",
                    )
                if where and actor_loc.get(actor) and actor_loc.get(actor) != where:
                    rep.err(
                        "prop_continuity",
                        "PROP_TELEPORT",
                        sid,
                        f"{actor} ở '{actor_loc.get(actor)}' nhưng đặt {item} tại '{where}'.",
                    )
                pst["status"] = "placed"
                pst["holder"] = None
                pst["location"] = where
                pst["last_event_scene"] = sid
                pst["history"].append({"scene": sid, "event": t, "actor": actor, "location": where})
                legit_visible_events_items.add(item)

            elif t == "hide":
                where = str(ev.get("location") or "").strip()
                if not where:
                    rep.err("physical_causal_chain", "CAUSAL_HIDE_LOCATION_MISSING", sid, f"Giấu {item} nhưng thiếu 'location'.")
                    continue
                if actor_loc.get(actor) != where:
                    rep.err(
                        "physical_causal_chain",
                        "CAUSAL_TELEPORT_HIDE",
                        sid,
                        f"{actor} đang ở '{actor_loc.get(actor)}' nhưng giấu {item} tại '{where}' (thiếu hành động bước/chạy tới).",
                    )
                if pst["status"] == "held" and pst["holder"] and pst["holder"] != actor:
                    rep.err(
                        "prop_continuity",
                        "PROP_CUSTODY_CONFLICT",
                        sid,
                        f"{actor} giấu {item} dù {pst['holder']} đang giữ.",
                    )
                causal_items[item] = {
                    "item": item,
                    "status": "hidden",
                    "location": where,
                    "culprit": actor,
                    "knowers": set(),
                    "decoy": bool(ev.get("decoy")),
                    "hide_scene": sid,
                    "discover_scene": None,
                    "tip_off_scene": None,
                    "confront_scene": None,
                    "catch_scene": None,
                    "recover_scene": None,
                    "recovered_at_s": None,
                    "stepped_to_confront": False,
                }
                pst["status"] = "hidden"
                pst["holder"] = None
                pst["location"] = where
                pst["last_event_scene"] = sid
                pst["history"].append({"scene": sid, "event": "hide", "actor": actor, "location": where})
                legit_visible_events_items.add(item)

            elif t == "discover":
                if not cst or cst["status"] != "hidden":
                    rep.err(
                        "physical_causal_chain",
                        "CAUSAL_DISCOVER_BEFORE_HIDE",
                        sid,
                        f"{actor} phát hiện {item} khi tang vật chưa bị giấu.",
                    )
                    continue
                if not str(ev.get("method") or "").strip():
                    rep.err(
                        "physical_causal_chain",
                        "CAUSAL_DISCOVER_METHOD_MISSING",
                        sid,
                        f"{actor} phát hiện {item} nhưng thiếu phương thức nhìn thấy vật lý cụ thể ('method').",
                    )
                cst["knowers"].add(actor)
                if cst["discover_scene"] is None:
                    cst["discover_scene"] = sid
                pst["last_event_scene"] = sid
                pst["history"].append({"scene": sid, "event": "discover", "actor": actor, "method": ev.get("method", "")})
                legit_visible_events_items.add(item)

            elif t == "tip_off":
                to_actor = ev.get("to")
                if not cst or cst["status"] != "hidden":
                    rep.err(
                        "physical_causal_chain",
                        "CAUSAL_TIPOFF_BEFORE_HIDE",
                        sid,
                        f"Chỉ điểm {item} khi chưa có hành vi giấu.",
                    )
                    continue
                if actor not in cst["knowers"]:
                    rep.err(
                        "physical_causal_chain",
                        "CAUSAL_TIPOFF_WITHOUT_KNOWLEDGE",
                        sid,
                        f"{actor} chỉ điểm {item} dù chưa từng phát hiện trước đó.",
                    )
                    continue
                if not to_actor:
                    rep.err("physical_causal_chain", "CAUSAL_TIPOFF_TARGET_MISSING", sid, "tip_off thiếu người nhận 'to'.")
                    continue
                cst["knowers"].add(to_actor)
                if cst["tip_off_scene"] is None:
                    cst["tip_off_scene"] = sid
                pst["last_event_scene"] = sid
                pst["history"].append({"scene": sid, "event": "tip_off", "actor": actor, "to": to_actor})

            elif t in {"unhide", "retrieve"}:
                if pst["status"] == "hidden" and pst["location"] and actor_loc.get(actor) != pst["location"]:
                    rep.err(
                        "prop_continuity",
                        "PROP_TELEPORT",
                        sid,
                        f"{actor} ở '{actor_loc.get(actor)}' nhưng lấy lại {item} đang giấu ở '{pst['location']}'.",
                    )
                pst["status"] = "held"
                pst["holder"] = actor
                pst["location"] = actor_loc.get(actor) or pst["location"]
                pst["last_event_scene"] = sid
                pst["history"].append({"scene": sid, "event": t, "actor": actor, "location": pst["location"]})
                legit_visible_events_items.add(item)

            elif t in {"confront", "catch"}:
                target = ev.get("target")
                if not cst or cst["status"] not in {"hidden", "confronted"}:
                    rep.err(
                        "physical_causal_chain",
                        "CAUSAL_CATCH_BEFORE_HIDE",
                        sid,
                        f"Đối chất / bắt quả tang {item} khi tang vật chưa được giấu.",
                    )
                    continue
                if actor not in cst["knowers"]:
                    rep.err(
                        "physical_causal_chain",
                        "CAUSAL_CATCH_WITHOUT_KNOWLEDGE",
                        sid,
                        f"{actor} đối chất/bắt quả tang {item} nhưng chưa từng phát hiện hoặc được chỉ điểm (nhảy cóc).",
                    )
                # Kiểm tra bước qua đối chất vật lý: phải đứng đúng nơi giấu VÀ đã di chuyển bước/chạy tới đó
                if actor_loc.get(actor) != cst["location"]:
                    rep.err(
                        "physical_causal_chain",
                        "CAUSAL_CONFRONT_NOT_AT_LOCATION",
                        sid,
                        f"{actor} đang ở '{actor_loc.get(actor)}' nhưng tang vật giấu ở '{cst['location']}' — phải bước/chạy qua đối chất tận nơi.",
                    )
                elif _norm(cst["location"]) not in actor_moved_to.get(actor, set()):
                    rep.err(
                        "physical_causal_chain",
                        "CAUSAL_CONFRONT_MISSING_PHYSICAL_MOVE",
                        sid,
                        f"{actor} đối chất/bắt quả tang tại '{cst['location']}' nhưng không có hành động move (walk/run) bước qua đối chất.",
                    )
                else:
                    cst["stepped_to_confront"] = True

                culprit_check = target or cst["culprit"]
                if culprit_check and actor_loc.get(culprit_check) != cst["location"]:
                    rep.err(
                        "physical_causal_chain",
                        "CAUSAL_NOT_RED_HANDED",
                        sid,
                        f"{culprit_check} đang ở '{actor_loc.get(culprit_check)}', không có mặt tại '{cst['location']}' lúc đối chất/bắt quả tang.",
                    )
                if target and target != cst["culprit"]:
                    rep.warn(
                        "physical_causal_chain",
                        "CAUSAL_WRONG_CULPRIT",
                        sid,
                        f"Đối tượng bị đối chất {target} khác người giấu {cst['culprit']}.",
                    )
                if act not in (3, 4):
                    rep.warn("conflict_escalation", "CATCH_ACT_OUTSIDE_CLIMAX", sid, "Đối chất/bắt quả tang nên đặt tại Hồi 4 cao trào.")

                if t == "confront":
                    cst["confront_scene"] = sid
                    if cst["status"] == "hidden":
                        cst["status"] = "confronted"
                    pst["status"] = "exposed"
                else:
                    cst["catch_scene"] = sid
                    if cst["confront_scene"] is None:
                        cst["confront_scene"] = sid
                    cst["status"] = "caught"
                    pst["status"] = "caught"
                pst["last_event_scene"] = sid
                pst["history"].append({"scene": sid, "event": t, "actor": actor, "target": target, "location": cst["location"]})
                legit_visible_events_items.add(item)

            elif t == "recover":
                if not cst or cst["status"] not in {"caught", "confronted"}:
                    rep.err(
                        "physical_causal_chain",
                        "CAUSAL_RECOVER_BEFORE_CATCH",
                        sid,
                        f"Thu hồi {item} khi chưa bước qua đối chất / bắt quả tang tại trận.",
                    )
                    continue
                if actor_loc.get(actor) != cst["location"]:
                    rep.err(
                        "physical_causal_chain",
                        "CAUSAL_RECOVER_NOT_AT_LOCATION",
                        sid,
                        f"{actor} không đứng tại '{cst['location']}' để thu hồi {item}.",
                    )
                cst["status"] = "recovered"
                cst["recover_scene"] = sid
                cst["recovered_at_s"] = round(cur_t, 2)
                pst["status"] = "recovered"
                pst["holder"] = actor
                pst["location"] = cst["location"]
                pst["last_event_scene"] = sid
                pst["history"].append({"scene": sid, "event": "recover", "actor": actor, "location": cst["location"]})
                legit_visible_events_items.add(item)

            elif t in {"store", "dispose"}:
                pst["status"] = "stored" if t == "store" else "disposed"
                pst["holder"] = None
                pst["location"] = str(ev.get("location") or actor_loc.get(actor) or pst["location"] or "")
                pst["last_event_scene"] = sid
                pst["history"].append({"scene": sid, "event": t, "actor": actor, "location": pst["location"]})

        # Kiểm tra liên tục hiển thị của mọi đạo cụ đã khai báo trong props / table_props của cảnh
        declared_visible = [str(p) for p in (sc.get("props") or []) if isinstance(p, str)]
        declared_visible += [str(p) for p in (sc.get("table_props") or []) if isinstance(p, str) and p in prop_ledger]
        for v_item in set(declared_visible):
            pst = prop_ledger.get(v_item)
            if not pst:
                continue
            # Nếu tang vật đang hidden mà vẫn hiện trong props cảnh không phải hide/discover/confront/catch/unhide
            if pst["status"] == "hidden" and v_item not in legit_visible_events_items:
                rep.err(
                    "prop_continuity",
                    "PROP_VISIBLE_WHILE_HIDDEN",
                    sid,
                    f"Tang vật {v_item} đang giấu kín tại '{pst['location']}' nhưng lại lộ diện trong cảnh {sid} dù chưa phát hiện/mở tủ/bắt quả tang.",
                )
            # Kiểm tra teleport phòng (setting xung đột với location vật lý của đạo cụ)
            if pst["location"] and not _location_matches_setting(pst["location"], setting, setting_aliases):
                rep.err(
                    "prop_continuity",
                    "PROP_TELEPORT",
                    sid,
                    f"Đạo cụ {v_item} đang ở '{pst['location']}' nhưng xuất hiện tại bối cảnh {setting} (dịch chuyển tức thời).",
                )

        # Kiểm tra đạo cụ đang cầm trên tay (held) tự biến mất khi người cầm xuất hiện lại mà không giữ & không cất
        scene_chars = set(_chars(sc))
        for pid, pst in prop_ledger.items():
            if pst["status"] == "held" and pst["holder"] in scene_chars and pid not in scene_event_items_touched:
                if pid in declared_visible or pid in _scene_text_blob(sc):
                    held_last_seen_without[pid] = 0
                else:
                    held_last_seen_without[pid] = held_last_seen_without.get(pid, 0) + 1
                    if held_last_seen_without[pid] >= 2:
                        rep.err(
                            "prop_continuity",
                            "PROP_VANISHED",
                            sid,
                            f"Đạo cụ {pid} đang do {pst['holder']} cầm từ {pst['last_event_scene']} nhưng biến mất qua {held_last_seen_without[pid]} cảnh liên tiếp không có sự kiện place/hide/handover/store.",
                        )

        scene_snapshots.append(
            {
                "scene": sid,
                "act": act,
                "setting": setting,
                "actor_locations": dict(actor_loc),
                "props_state": {
                    k: {"status": v["status"], "holder": v["holder"], "location": v["location"]}
                    for k, v in prop_ledger.items()
                },
            }
        )
        cur_t += dur

    # Kiểm tra khép chuỗi nhân quả cuối tập
    if not causal_items:
        rep.err(
            "physical_causal_chain",
            "CAUSAL_NO_EVIDENCE_CHAIN",
            "-",
            "Tập K4 không có chuỗi tang vật nhân quả (hide -> discover -> bước qua đối chất/catch -> recover).",
        )
    else:
        for item, cst in causal_items.items():
            if cst["status"] != "recovered" and not cst["decoy"]:
                rep.err(
                    "physical_causal_chain",
                    "CAUSAL_CHAIN_INCOMPLETE",
                    cst["hide_scene"],
                    f"Tang vật {item} dừng ở trạng thái '{cst['status']}' — thiếu bước khép chuỗi (giấu -> phát hiện -> bước qua đối chất -> thu hồi).",
                )

    # Kiểm tra đạo cụ cầm tay (pickup/take) bị bỏ lửng biến mất tới hết tập (nếu không phải tang vật đã thu hồi)
    for pid, pst in prop_ledger.items():
        if pst["status"] == "held" and pid not in causal_items:
            if held_last_seen_without.get(pid, 0) >= 1:
                if not any(e["code"] == "PROP_VANISHED" and pid in e["msg"] for e in rep.errors):
                    rep.err(
                        "prop_continuity",
                        "PROP_VANISHED",
                        pst["last_event_scene"],
                        f"Đạo cụ {pid} được {pst['holder']} cầm lên ở {pst['last_event_scene']} nhưng biến mất không rõ tung tích tới cuối tập.",
                    )

    causal_summary_items = {
        k: {
            "status": v["status"],
            "culprit": v["culprit"],
            "location": v["location"],
            "knowers": sorted(v["knowers"]),
            "decoy": v["decoy"],
            "hidden": True,
            "discovered": v["discover_scene"] is not None,
            "tipped_off": v["tip_off_scene"] is not None,
            "stepped_to_confront": v["stepped_to_confront"],
            "caught": v["catch_scene"] is not None,
            "recovered": v["recover_scene"] is not None,
            "milestones": {
                "hide": v["hide_scene"],
                "discover": v["discover_scene"],
                "tip_off": v["tip_off_scene"],
                "confront": v["confront_scene"],
                "catch": v["catch_scene"],
                "recover": v["recover_scene"],
                "recovered_at_s": v["recovered_at_s"],
            },
        }
        for k, v in causal_items.items()
    }

    conflict_gate = {
        "ok": rep.gate_ok("conflict_escalation"),
        "act_coverage": sorted(acts_present),
        "hook_3s_ok": hook_3s_found,
        "tension_arc": tension_peak_by_act,
    }
    causal_gate = {
        "ok": rep.gate_ok("physical_causal_chain"),
        "items": causal_summary_items,
    }
    prop_gate = {
        "ok": rep.gate_ok("prop_continuity"),
        "props_ledger": prop_ledger,
        "scene_snapshots": scene_snapshots,
    }
    return conflict_gate, causal_gate, prop_gate


# --------------------------------------------------------------------------------------
# Gate 3: Tỷ Lệ Cảnh Toàn 25%–35% WS/MLS & Nhịp Dựng
# --------------------------------------------------------------------------------------
def audit_wide_shot_ratio_and_pacing(ep: dict[str, Any], rep: AuditReport) -> dict[str, Any]:
    scenes = ep.get("scenes") or []
    if not scenes:
        return {"ok": False, "wide_count": 0, "ws_mls_count": 0, "scene_count": 0, "wide_ratio_pct": 0.0, "wide_seconds_pct": 0.0}

    wide_scenes: list[dict[str, Any]] = []
    ws_mls_count = 0
    total_s = 0.0
    wide_s = 0.0
    established: set[str] = set()
    act4_has_wide = False

    run_same_dur = 1
    prev_dur: float | None = None

    for idx, sc in enumerate(scenes):
        sid = str(sc.get("id", "?"))
        shot = str(sc.get("shot_size", "")).upper().strip()
        if shot not in SHOT_SIZES:
            rep.err("wide_shot_ratio", "SHOT_SIZE_UNKNOWN", sid, f"shot_size {shot!r} không hợp lệ ({sorted(SHOT_SIZES)}).")

        dur = sc.get("duration_s")
        if not isinstance(dur, (int, float)) or not (FLOW_MIN_S <= float(dur) <= FLOW_MAX_S):
            rep.err("wide_shot_ratio", "DURATION_OUT_OF_FLOW_RANGE", sid, f"duration_s phải từ 1–15s (giới hạn Flow), nhận {dur!r}.")
            dur_val = max(0.0, float(dur)) if isinstance(dur, (int, float)) else 0.0
        else:
            dur_val = float(dur)

        total_s += dur_val
        if shot in WIDE_SHOTS:
            wide_scenes.append(sc)
            wide_s += dur_val
            if shot in WS_MLS_EXACT:
                ws_mls_count += 1
            if sc.get("act") == 4:
                act4_has_wide = True

        st = str(sc.get("setting", ""))
        if idx == 0 and shot not in WIDE_SHOTS:
            rep.warn("wide_shot_ratio", "WARN_NO_OPENING_ESTABLISHING_WIDE", sid, "Cảnh mở đầu tập nên là WS/MLS để xác lập không gian phòng.")
        if st:
            if shot in WIDE_SHOTS:
                established.add(st)
            elif st not in established:
                rep.warn("wide_shot_ratio", "WARN_SETTING_UNESTABLISHED", sid, f"Bối cảnh {st} chưa có shot WS/MLS xác lập trước khi vào cận.")
                established.add(st)

        if len(_chars(sc)) > 3:
            rep.warn("wide_shot_ratio", "WARN_CROWDED_FRAME", sid, f"{len(_chars(sc))} nhân vật trong khung (>3 dễ méo mặt trên Flow).")

        if prev_dur is not None and abs(dur_val - prev_dur) < 1e-6:
            run_same_dur += 1
            if run_same_dur > 3:
                rep.warn("wide_shot_ratio", "WARN_WAVE_PACING_FLAT", sid, "Quá 3 cảnh liên tiếp cùng thời lượng (phẳng nhịp sóng Wave Pacing).")
        else:
            run_same_dur = 1
        prev_dur = dur_val

    ratio = len(wide_scenes) / len(scenes)
    ratio_pct = round(ratio * 100.0, 2)
    wide_sec_pct = round((wide_s / total_s) * 100.0, 2) if total_s > 0 else 0.0

    if ratio < WIDE_MIN - 1e-9:
        rep.err(
            "wide_shot_ratio",
            "WS_MLS_RATIO_TOO_LOW",
            "-",
            f"Tỷ lệ cảnh Toàn WS/MLS = {len(wide_scenes)}/{len(scenes)} ({ratio_pct:.1f}%) < 25.0% tối thiểu.",
        )
    elif ratio > WIDE_MAX + 1e-9:
        rep.err(
            "wide_shot_ratio",
            "WS_MLS_RATIO_TOO_HIGH",
            "-",
            f"Tỷ lệ cảnh Toàn WS/MLS = {len(wide_scenes)}/{len(scenes)} ({ratio_pct:.1f}%) > 35.0% tối đa.",
        )

    if any(sc.get("act") == 4 for sc in scenes) and not act4_has_wide:
        rep.warn(
            "wide_shot_ratio",
            "WARN_ACT4_CONFRONT_NO_WIDE",
            "-",
            "Hồi 4 đối chất/bắt quả tang nên có ít nhất 1 shot WS/MLS thấy đủ người bắt, kẻ xấu và tang vật.",
        )

    return {
        "ok": rep.gate_ok("wide_shot_ratio"),
        "wide_count": len(wide_scenes),
        "ws_mls_count": ws_mls_count,
        "scene_count": len(scenes),
        "wide_ratio_pct": ratio_pct,
        "wide_seconds_pct": wide_sec_pct,
        "target_pct": "25.0-35.0",
    }


# --------------------------------------------------------------------------------------
# Gate 4: Trục 180° & Hướng Nhìn Liên Mạch
# --------------------------------------------------------------------------------------
def audit_axis_180_and_screen_direction(ep: dict[str, Any], rep: AuditReport) -> dict[str, Any]:
    scenes = ep.get("scenes") or []
    side_by_setting: dict[str, str] = {}
    legal_resets: list[dict[str, Any]] = []
    prev_sc: dict[str, Any] | None = None

    for sc in scenes:
        sid = str(sc.get("id", "?"))
        setting = str(sc.get("setting", ""))
        cam = str(sc.get("camera_side", "A")).strip().upper()
        shot = str(sc.get("shot_size", "")).upper().strip()

        if cam not in VALID_CAMERA_SIDES:
            rep.err("axis_180", "AXIS_CAMERA_SIDE_INVALID", sid, f"camera_side phải là 'A' hoặc 'B', nhận {cam!r}.")
            cam = "A"

        axis_reset = bool(sc.get("axis_reset"))
        crosses_on_screen = bool(sc.get("camera_crosses_line_on_screen"))
        if axis_reset and shot not in WIDE_SHOTS:
            rep.err("axis_180", "AXIS_RESET_NOT_WIDE", sid, "axis_reset=true chỉ hợp lệ với shot Toàn WS/MLS tái xác lập trục 180°.")

        legal_reset = crosses_on_screen or (axis_reset and shot in WIDE_SHOTS)
        flipped = False

        if setting and setting in side_by_setting and side_by_setting[setting] != cam:
            if legal_reset:
                flipped = True
                legal_resets.append({"scene": sid, "setting": setting, "from": side_by_setting[setting], "to": cam})
            else:
                rep.err(
                    "axis_180",
                    "AXIS_JUMP_180",
                    sid,
                    f"Nhảy trục 180°: bối cảnh {setting} đổi phía máy {side_by_setting[setting]}->{cam} mà không có shot Toàn axis_reset hoặc máy băng trục trên hình.",
                )
                flipped = True
        if setting:
            side_by_setting[setting] = cam

        chars = _chars(sc)
        start_pos = sc.get("start_positions") or {}
        end_pos = sc.get("end_positions") or {}

        for key_name, pos_map in (("start_positions", start_pos), ("end_positions", end_pos)):
            for ch in chars:
                if ch not in pos_map:
                    rep.err("axis_180", "POSITION_MISSING", sid, f"Nhân vật {ch} thiếu khai báo {key_name}.")
                else:
                    side = (pos_map[ch] or {}).get("side")
                    if side not in MIRROR_SIDE:
                        rep.err("axis_180", "POSITION_SIDE_INVALID", sid, f"{ch}.{key_name}.side phải là left/center/right, nhận {side!r}.")

        movers = {ev.get("actor") for ev in (sc.get("events") or []) if str(ev.get("type", "")).lower() == "move"}
        movers |= set(sc.get("crossing_actors") or [])

        for ch in chars:
            s_side = (start_pos.get(ch) or {}).get("side")
            e_side = (end_pos.get(ch) or {}).get("side")
            if s_side in MIRROR_SIDE and e_side in MIRROR_SIDE and s_side != e_side and ch not in movers:
                rep.err(
                    "axis_180",
                    "POSITION_JUMP",
                    sid,
                    f"{ch} tự đổi vị trí khung hình {s_side}->{e_side} trong cùng cảnh mà không có move/crossing_actors.",
                )

        # Kiểm tra hướng nhìn eyeline (tùy chọn) giữa 2 nhân vật đối thoại trái-phải
        eyelines = sc.get("eyelines") or {}
        if isinstance(eyelines, dict) and len(chars) >= 2:
            for ch, look_dir in eyelines.items():
                pos_side = (start_pos.get(ch) or {}).get("side")
                ld = _norm(look_dir)
                if pos_side == "left" and ld == "left":
                    rep.err("axis_180", "EYELINE_MISMATCH_180", sid, f"{ch} đứng bên trái (left) nhưng nhìn ra mép trái (lệch trục đối thoại 180°).")
                elif pos_side == "right" and ld == "right":
                    rep.err("axis_180", "EYELINE_MISMATCH_180", sid, f"{ch} đứng bên phải (right) nhưng nhìn ra mép phải (lệch trục đối thoại 180°).")

        # Kiểm tra liền mạch trái/phải giữa 2 cảnh liên tiếp cùng bối cảnh
        if prev_sc is not None and setting and str(prev_sc.get("setting", "")) == setting:
            prev_end = prev_sc.get("end_positions") or {}
            for ch in sorted(set(chars) & set(_chars(prev_sc))):
                was = (prev_end.get(ch) or {}).get("side")
                now = (start_pos.get(ch) or {}).get("side")
                if was not in MIRROR_SIDE or now not in MIRROR_SIDE:
                    continue
                expect = MIRROR_SIDE[was] if flipped else was
                if now != expect:
                    rep.err(
                        "axis_180",
                        "SCREEN_DIRECTION_FLIP",
                        sid,
                        f"{ch} kết thúc cảnh trước bên '{was}' nhưng đầu cảnh này ở '{now}' (kỳ vọng '{expect}').",
                    )
        prev_sc = sc

    return {
        "ok": rep.gate_ok("axis_180"),
        "settings_tracked": sorted(side_by_setting.keys()),
        "legal_axis_resets": legal_resets,
    }


# --------------------------------------------------------------------------------------
# Gate 5: Mặt Bàn Sạch 0% Hộp Trắng Giả Khi Thiếu SKU_REF Trong refs
# --------------------------------------------------------------------------------------
def audit_clean_table_and_sku_refs(ep: dict[str, Any], rep: AuditReport) -> dict[str, Any]:
    scenes = ep.get("scenes") or []
    ep_sku = str(ep.get("sku_ref") or "").strip()
    if not ep_sku:
        rep.err("clean_table_and_sku_refs", "EPISODE_SKU_MISSING", "-", "Tập phim thiếu khai báo sku_ref (SP_<TEN>_CUTOUT.png).")
    elif not SKU_RE.match(os.path.basename(ep_sku.replace("\\", "/"))):
        rep.err("clean_table_and_sku_refs", "PRODUCT_SKU_FORMAT", "-", f"sku_ref tập {ep_sku!r} phải đúng mẫu SP_<TEN>_CUTOUT.png.")

    sku_path = str(ep.get("sku_ref_path") or "").strip()
    if sku_path and not os.path.isfile(sku_path):
        rep.warn("clean_table_and_sku_refs", "WARN_SKU_FILE_NOT_FOUND", "-", f"Không tìm thấy tệp ảnh sản phẩm thật trên đĩa: {sku_path}")

    story_props = {
        str(ev.get("item")) for sc in scenes for ev in (sc.get("events") or []) if ev.get("item")
    }
    cast_props = {k for k in (ep.get("cast") or {}) if str(k).startswith("PR-")}
    allowed_story_props = story_props | cast_props

    total_s = sum(max(0.0, float(sc.get("duration_s") or 0.0)) for sc in scenes)
    cur_t = 0.0

    clean_table_count = 0
    white_box_hits = 0
    product_scenes: list[str] = []
    earliest_product_pct: float | None = None
    has_valid_act5_product = False

    for sc in scenes:
        sid = str(sc.get("id", "?"))
        dur = max(0.0, float(sc.get("duration_s") or 0.0))
        start_t = cur_t
        cur_t += dur

        chars = _chars(sc)
        scene_refs = _extract_scene_refs(sc)
        valid_skus_in_refs = _extract_valid_sku_basenames(scene_refs)
        has_sku_in_refs = bool(valid_skus_in_refs)
        product = sc.get("product")
        prompt_blob = _scene_text_blob(sc)

        # Kiểm tra cờ fake_box tường minh
        if sc.get("fake_box"):
            white_box_hits += 1
            rep.err("clean_table_and_sku_refs", "FAKE_WHITE_BOX_NO_SKU_REF", sid, "Cờ fake_box=true — cấm tuyệt đối hộp giả/hộp trắng.")

        # Kiểm tra mode Flow nếu có khai báo
        vmode = str(sc.get("videoMode") or sc.get("flow_mode") or "").strip().lower()
        if vmode and vmode not in {"reference", "ingredients", "thành phần"}:
            rep.err(
                "clean_table_and_sku_refs",
                "FLOW_MODE_NOT_REFERENCE",
                sid,
                f"Cảnh dùng videoMode={vmode!r}; K4 bắt buộc chế độ Thành phần ('reference').",
            )

        # Kiểm tra table_props (mặt bàn sạch 0% hộp trắng giả khi thiếu SKU_REF trong refs)
        table_dirty = False
        for tp in sc.get("table_props") or []:
            tp_txt = tp if isinstance(tp, str) else json.dumps(tp, ensure_ascii=False)
            if isinstance(tp, str) and tp in allowed_story_props:
                continue
            table_dirty = True
            wb = _find_white_box_phrase(tp_txt, allow_negation_strip=False)
            if wb or (not has_sku_in_refs and _looks_like_table_box_or_package(tp_txt)):
                white_box_hits += 1
                rep.err(
                    "clean_table_and_sku_refs",
                    "FAKE_WHITE_BOX_NO_SKU_REF",
                    sid,
                    f"table_props chứa hộp/lọ sản phẩm giả ({tp_txt!r}) khi thiếu SP_*_CUTOUT.png trong refs.",
                )
            elif len(chars) >= 2:
                rep.err(
                    "clean_table_and_sku_refs",
                    "TABLE_NOT_EMPTY_MULTI_ACTOR",
                    sid,
                    f"Cảnh {len(chars)} diễn viên bắt buộc mặt bàn trống gọn gàng, đang đặt {tp_txt!r}.",
                )

        # Kiểm tra props ngoài cốt truyện PR-x khi thiếu SKU_REF trong refs
        for pr in sc.get("props") or []:
            if isinstance(pr, str) and pr in allowed_story_props:
                continue
            pr_txt = pr if isinstance(pr, str) else json.dumps(pr, ensure_ascii=False)
            wb = _find_white_box_phrase(pr_txt, allow_negation_strip=False)
            if wb or (not has_sku_in_refs and _looks_like_table_box_or_package(pr_txt)):
                white_box_hits += 1
                rep.err(
                    "clean_table_and_sku_refs",
                    "FAKE_WHITE_BOX_NO_SKU_REF",
                    sid,
                    f"props chứa hộp/lọ giả ({pr_txt!r}) khi thiếu SP_*_CUTOUT.png trong refs.",
                )

        # Kiểm tra prompt/flow_prompt/action khi thiếu SKU_REF trong refs
        if not has_sku_in_refs and prompt_blob:
            box_hit = _find_prompt_commercial_box(prompt_blob)
            if box_hit:
                white_box_hits += 1
                rep.err(
                    "clean_table_and_sku_refs",
                    "FAKE_WHITE_BOX_NO_SKU_REF",
                    sid,
                    f"Prompt mô tả hộp/lọ ({box_hit!r}) khi cảnh thiếu SKU_REF (SP_*_CUTOUT.png) trong refs.",
                )
            elif len(chars) >= 2 and TABLE_MENTION_RE.search(prompt_blob):
                low_p = _norm(prompt_blob)
                if not any(lock in low_p for lock in CLEAN_TABLE_LOCK_PHRASES):
                    rep.warn(
                        "clean_table_and_sku_refs",
                        "WARN_PROMPT_MISSING_CLEAN_TABLE_LOCK",
                        sid,
                        "Prompt cảnh >=2 diễn viên có nhắc tới mặt bàn nhưng chưa kèm câu khóa 'mặt bàn trống hoàn toàn, không hộp, lọ hay chai'.",
                    )

        if not table_dirty and (not has_sku_in_refs):
            clean_table_count += 1

        # Kiểm tra cảnh có lồng ghép sản phẩm (product != None hoặc có SP_*_CUTOUT.png trong refs)
        if product is not None or has_sku_in_refs:
            product_scenes.append(sid)
            pct = round((start_t / total_s) * 100.0, 2) if total_s > 0 else 0.0
            if earliest_product_pct is None or pct < earliest_product_pct:
                earliest_product_pct = pct

            if sc.get("act") != 5:
                rep.err(
                    "clean_table_and_sku_refs",
                    "PRODUCT_WRONG_ACT",
                    sid,
                    f"Sản phẩm chỉ được lồng ghép ở Hồi 5, đang đặt ở Hồi {sc.get('act')}.",
                )
            if total_s > 0 and (start_t / total_s) < PRODUCT_TAIL_RATIO - 1e-9:
                rep.err(
                    "clean_table_and_sku_refs",
                    "PRODUCT_BEFORE_70_PCT",
                    sid,
                    f"Sản phẩm xuất hiện sớm ở {pct:.1f}% thời lượng (< 70.0% cuối tập).",
                )

            prod_sku = ""
            if isinstance(product, dict):
                prod_sku = str(product.get("sku_ref") or "").strip()
                wb_place = _find_white_box_phrase(str(product.get("placement") or ""), allow_negation_strip=True)
                if wb_place:
                    white_box_hits += 1
                    rep.err(
                        "clean_table_and_sku_refs",
                        "FAKE_WHITE_BOX_NO_SKU_REF",
                        sid,
                        f"Mô tả lồng ghép sản phẩm chứa cụm hộp giả {wb_place!r}.",
                    )
            elif product is not None:
                rep.err("clean_table_and_sku_refs", "PRODUCT_INVALID_SPEC", sid, "Trường product phải là JSON object.")

            if not prod_sku and valid_skus_in_refs:
                prod_sku = valid_skus_in_refs[0]

            sku_valid = False
            if not prod_sku:
                rep.err("clean_table_and_sku_refs", "PRODUCT_SKU_MISSING", sid, "Cảnh sản phẩm thiếu sku_ref (SP_<TEN>_CUTOUT.png).")
            elif not SKU_RE.match(os.path.basename(prod_sku.replace("\\", "/"))):
                rep.err("clean_table_and_sku_refs", "PRODUCT_SKU_FORMAT", sid, f"sku_ref {prod_sku!r} không đúng dạng SP_<TEN>_CUTOUT.png.")
            elif ep_sku and os.path.basename(prod_sku.replace("\\", "/")) != os.path.basename(ep_sku.replace("\\", "/")):
                rep.err("clean_table_and_sku_refs", "PRODUCT_SKU_MISMATCH", sid, f"sku_ref cảnh ({prod_sku!r}) khác sku_ref tập ({ep_sku!r}).")
            else:
                sku_valid = True

            # Bắt buộc chính ảnh SP_*_CUTOUT.png phải nằm trong refs của cảnh sản phẩm
            expected_base = os.path.basename(prod_sku.replace("\\", "/")) if prod_sku else ""
            if not has_sku_in_refs or (expected_base and expected_base not in valid_skus_in_refs):
                rep.err(
                    "clean_table_and_sku_refs",
                    "SKU_REF_MISSING_IN_REFS",
                    sid,
                    f"Cảnh sản phẩm {sid} thiếu ảnh thật {expected_base or 'SP_*_CUTOUT.png'} trong mảng 'refs' (nguy cơ Flow vẽ hộp trắng giả).",
                )

            if sc.get("act") == 5 and sku_valid and has_sku_in_refs and (not total_s or start_t / total_s >= PRODUCT_TAIL_RATIO - 1e-9):
                has_valid_act5_product = True

    if scenes and not has_valid_act5_product and not any(
        e["code"] in {"PRODUCT_WRONG_ACT", "PRODUCT_BEFORE_70_PCT", "PRODUCT_SKU_MISSING", "PRODUCT_SKU_FORMAT", "PRODUCT_SKU_MISMATCH", "SKU_REF_MISSING_IN_REFS"}
        for e in rep.errors
    ):
        rep.err(
            "clean_table_and_sku_refs",
            "PRODUCT_MISSING_FINALE",
            "-",
            "Hồi 5 chưa có cảnh lồng ghép sản phẩm (>= 70% thời lượng) kèm SP_*_CUTOUT.png trong refs.",
        )

    return {
        "ok": rep.gate_ok("clean_table_and_sku_refs"),
        "clean_table_scenes": clean_table_count,
        "product_scenes": product_scenes,
        "earliest_product_pct": earliest_product_pct,
        "white_box_violations": white_box_hits,
    }


# --------------------------------------------------------------------------------------
# Gate 6: Chuẩn Studio V32 (AVPM 0% Bling, 5 Vùng Đen Cấm 9:16, Tên Bàn Giao & Ngang\)
# --------------------------------------------------------------------------------------
def _scan_avpm_bling(obj: Any, sid: str, field: str, rep: AuditReport) -> int:
    hits = 0
    if isinstance(obj, str):
        cleaned = _strip_negated_clean_clauses(obj)
        for pat in AVPM_BLING_PATTERNS:
            m = pat.search(cleaned)
            if m:
                hits += 1
                rep.err(
                    "studio_v32_compliance",
                    "AVPM_BLING_FORBIDDEN",
                    sid,
                    f"Nhãn hàng AVPM khóa cứng 0% Bling: phát hiện {m.group(0)!r} trong '{field}'.",
                )
                break
    elif isinstance(obj, list):
        for elem in obj:
            hits += _scan_avpm_bling(elem, sid, field, rep)
    elif isinstance(obj, dict):
        for k, v in obj.items():
            hits += _scan_avpm_bling(v, sid, f"{field}.{k}", rep)
    return hits


def audit_studio_v32_compliance(
    ep: dict[str, Any], brand: str, date_yymmdd: str, rep: AuditReport
) -> tuple[dict[str, Any], dict[str, Any]]:
    delivery_spec = build_delivery_spec(ep, brand, date_yymmdd)
    scenes = ep.get("scenes") or []

    avpm_bling_hits = 0
    safezone_hits = 0
    delivery_naming_ok = True

    # 1) AVPM 0% Bling
    if brand == "AVPM":
        for key in ("style", "effects", "overlays", "overlays_9x16", "visual_style", "notes"):
            if key in ep and ep[key] is not None:
                avpm_bling_hits += _scan_avpm_bling(ep[key], "-", key, rep)
        for sc in scenes:
            sid = str(sc.get("id", "?"))
            for key in ("style", "effects", "overlays", "overlays_9x16", "text_overlays", "prompt", "flow_prompt", "action", "product"):
                if key in sc and sc[key] is not None:
                    avpm_bling_hits += _scan_avpm_bling(sc[key], sid, key, rep)

    # 2) 5 Vùng Đen Cấm 9:16 (X=54..884, Y=250..1545)
    def _check_overlay_list(container: dict[str, Any], sid: str) -> None:
        nonlocal safezone_hits
        for key in ("overlays", "overlays_9x16", "text_overlays", "subtitles", "captions", "callouts"):
            items = container.get(key)
            if not isinstance(items, list):
                continue
            for box in items:
                if isinstance(box, dict) and any(k in box for k in ("x", "y", "x1", "y1", "transform_x", "transform_y")):
                    for code, msg in validate_safe_zone_9x16_box(box):
                        safezone_hits += 1
                        rep.err("studio_v32_compliance", code, sid, msg)

    _check_overlay_list(ep, "-")
    for sc in scenes:
        _check_overlay_list(sc, str(sc.get("id", "?")))

    # 3) Quy chuẩn tên bàn giao <YYMMDD> <Thương hiệu> <tên tiếng Việt> final.mp4 & Ngang\
    for df_key in ("delivery_files", "outputs", "output_files"):
        df = ep.get(df_key)
        if not isinstance(df, dict):
            continue
        for k_vert in ("vertical_9x16", "output_9x16", "vertical"):
            if k_vert in df and df[k_vert] is not None:
                for code, msg in validate_delivery_filename(str(df[k_vert]), "9:16"):
                    delivery_naming_ok = False
                    rep.err("studio_v32_compliance", code, "-", msg)
        for k_horiz in ("horizontal_16x9", "output_16x9", "horizontal"):
            if k_horiz in df and df[k_horiz] is not None:
                for code, msg in validate_delivery_filename(str(df[k_horiz]), "16:9"):
                    delivery_naming_ok = False
                    rep.err("studio_v32_compliance", code, "-", msg)

    # Kiểm tra aspect_ratios khuyến nghị đủ 2 lượt độc lập 9:16 + 16:9
    aspects = ep.get("aspect_ratios")
    if isinstance(aspects, list) and aspects:
        aset = {str(a).strip() for a in aspects}
        if not ({"9:16", "16:9"} <= aset):
            rep.warn(
                "studio_v32_compliance",
                "WARN_DUAL_ASPECT_INCOMPLETE",
                "-",
                f"aspect_ratios={sorted(aset)} chưa đủ cả 2 lượt Flow độc lập '9:16' và '16:9' (thư mục Ngang\\).",
            )

    compliance_gate = {
        "ok": rep.gate_ok("studio_v32_compliance"),
        "avpm_zero_bling_active": brand == "AVPM",
        "avpm_bling_violations": avpm_bling_hits,
        "safezone_9x16_violations": safezone_hits,
        "delivery_naming_ok": delivery_naming_ok,
    }
    return compliance_gate, delivery_spec


# --------------------------------------------------------------------------------------
# Hàm Kiểm Định Tổng Hợp (Audit Entrypoint)
# --------------------------------------------------------------------------------------
def audit_k4_episode(
    raw_payload: Any,
    *,
    cli_brand: str | None = None,
    cli_date_yymmdd: str | None = None,
    strict: bool = False,
) -> dict[str, Any]:
    ep = normalize_input_payload(raw_payload)
    brand = detect_brand(ep, cli_brand)
    date_yymmdd = resolve_date_yymmdd(ep, cli_date_yymmdd)
    rep = AuditReport()

    conflict_gate, causal_gate, prop_gate = audit_conflict_escalation_causality_and_props(ep, rep)
    wide_gate = audit_wide_shot_ratio_and_pacing(ep, rep)
    axis_gate = audit_axis_180_and_screen_direction(ep, rep)
    table_sku_gate = audit_clean_table_and_sku_refs(ep, rep)
    studio_gate, delivery_spec = audit_studio_v32_compliance(ep, brand, date_yymmdd, rep)

    scenes = ep.get("scenes") or []
    total_seconds = round(sum(max(0.0, float(s.get("duration_s") or 0.0)) for s in scenes), 2)

    ok = (len(rep.errors) == 0) and (not strict or len(rep.warnings) == 0)
    score = max(0, 100 - len(rep.errors) * 15 - len(rep.warnings) * 3)
    if ok and not rep.warnings:
        score = 100

    return {
        "schema_version": SCHEMA_VERSION,
        "version": VERSION,
        "verdict": "PASS" if ok else "FAIL",
        "ok": ok,
        "score": score,
        "episode": {
            "title": ep.get("title", "Tập K4"),
            "episode_id": ep.get("episode_id", ""),
            "brand": brand,
            "sku_ref": ep.get("sku_ref", ""),
            "scene_count": len(scenes),
            "total_seconds": total_seconds,
        },
        "gates": {
            "conflict_escalation": conflict_gate,
            "physical_causal_chain": causal_gate,
            "prop_continuity": prop_gate,
            "wide_shot_ratio": wide_gate,
            "axis_180": axis_gate,
            "clean_table_and_sku_refs": table_sku_gate,
            "studio_v32_compliance": studio_gate,
        },
        "delivery_spec": delivery_spec,
        "errors": rep.errors,
        "warnings": rep.warnings,
        "summary": {
            "error_count": len(rep.errors),
            "warning_count": len(rep.warnings),
            "strict_mode": strict,
            "failed_gates": sorted({e["gate"] for e in rep.errors}),
        },
    }


def verdict_markdown(v: dict[str, Any]) -> str:
    ep = v["episode"]
    g = v["gates"]
    d = v["delivery_spec"]
    w = g["wide_shot_ratio"]
    lines = [
        f"# Báo Cáo Kiểm Định K4 V32 — {ep['title']} ({ep['episode_id']})",
        "",
        f"- Kết luận: **{v['verdict']}** (`score={v['score']}/100`) | Thương hiệu: `{ep['brand']}` | `SKU_REF`: `{ep['sku_ref']}`",
        f"- Tổng quan: `{ep['scene_count']}` cảnh · `{ep['total_seconds']}s` · Cảnh Toàn WS/MLS: `{w['wide_count']}/{w['scene_count']}` (`{w['wide_ratio_pct']}%`, chuẩn `25%–35%`)",
        f"- Bàn giao `9:16`: `{d['vertical_9x16_filename']}` | `16:9`: `{d['horizontal_16x9_relative_path']}`",
        "",
        "## Trạng Thái 7 Cổng Kiểm Định V32",
        "",
        "| Cổng kiểm định | Trạng thái |",
        "| :-- | :--: |",
    ]
    for gname, gobj in g.items():
        lines.append(f"| `{gname}` | {'✅ PASS' if gobj.get('ok') else '❌ FAIL'} |")

    if v["errors"] or v["warnings"]:
        lines += ["", "## Chi Tiết Lỗi & Cảnh Báo", ""]
        for e in v["errors"]:
            lines.append(f"- ❌ `[{e['gate']}]` `{e['code']}` ({e['scene']}): {e['msg']}")
        for warn in v["warnings"]:
            lines.append(f"- ⚠️ `[{warn['gate']}]` `{warn['code']}` ({warn['scene']}): {warn['msg']}")
    lines.append("")
    return "\n".join(lines)


def print_human_verdict(v: dict[str, Any]) -> None:
    ep = v["episode"]
    w = v["gates"]["wide_shot_ratio"]
    print(f"=== K4 Family Conflict Escalation & Prop Continuity Auditor {VERSION} ({ep['brand']}) ===")
    print(
        f"Tập: {ep['title']} | {ep['scene_count']} cảnh | {ep['total_seconds']}s | "
        f"WS/MLS {w['wide_count']}/{w['scene_count']} = {w['wide_ratio_pct']}% (chuẩn 25%–35%) | Score: {v['score']}/100"
    )
    print(
        f"Bàn giao 9:16: {v['delivery_spec']['vertical_9x16_filename']} | "
        f"16:9: {v['delivery_spec']['horizontal_16x9_relative_path']}"
    )
    for e in v["errors"]:
        print(f"  [LỖI]      {e['code']:<36} {e['scene']:<8} {e['msg']}")
    for warn in v["warnings"]:
        print(f"  [CẢNH BÁO] {warn['code']:<36} {warn['scene']:<8} {warn['msg']}")
    print("KẾT LUẬN:", "PASS ✅" if v["ok"] else f"FAIL ❌ ({v['summary']['error_count']} lỗi)")


# --------------------------------------------------------------------------------------
# Kịch Bản Mẫu Chuẩn V32 (Phục vụ --write-sample & --self-test)
# --------------------------------------------------------------------------------------
def _pos(**kw: tuple[str, str]) -> dict[str, dict[str, str]]:
    return {k: {"side": v[0], "place": v[1]} for k, v in kw.items()}


def build_canonical_v32_episode(brand: str = "HTPM") -> dict[str, Any]:
    sku = "SP_AVPM_COLLAMELA_CUTOUT.png" if brand == "AVPM" else "SP_HTPM_ROMANCE_LOVE_CUTOUT.png"
    title = "Cuốn sổ đỏ trong tủ bếp"
    vert = f"261129 {brand} {title} final.mp4"
    return {
        "title": title,
        "episode_id": f"K4_{brand}_V32_SAMPLE",
        "brand": brand,
        "date_yymmdd": "261129",
        "aspect_ratios": ["9:16", "16:9"],
        "sku_ref": sku,
        "delivery_files": {
            "vertical_9x16": vert,
            "horizontal_16x9": f"Ngang\\{vert}",
        },
        "cast": {
            "CH-1": {"role": "Mẹ chồng"},
            "CH-2": {"role": "Nàng dâu"},
            "CH-3": {"role": "Em chồng"},
            "BO-1": {"role": "Phòng khách"},
            "BO-2": {"role": "Bếp"},
            "PR-1": {"role": "Sổ tiết kiệm bìa đỏ"},
        },
        "initial_locations": {
            "CH-1": "phòng khách",
            "CH-2": "phòng khách",
            "CH-3": "phòng khách",
        },
        "scenes": [
            {
                "id": "K4_S01",
                "act": 1,
                "setting": "BO-1",
                "camera_side": "A",
                "shot_size": "WS",
                "duration_s": 4,
                "tension_level": 4,
                "videoMode": "reference",
                "characters": ["CH-1", "CH-2", "CH-3"],
                "refs": ["CH-1", "CH-2", "CH-3", "BO-1"],
                "start_positions": _pos(**{"CH-1": ("left", "ngồi sofa"), "CH-3": ("center", "ngồi cạnh mẹ"), "CH-2": ("right", "đứng cửa bếp")}),
                "end_positions": _pos(**{"CH-1": ("left", "ngồi sofa"), "CH-3": ("center", "ngồi cạnh mẹ"), "CH-2": ("right", "đứng cửa bếp")}),
                "table_props": [],
                "events": [],
                "flow_prompt": "Phòng khách gia đình Việt. Mặt bàn trống hoàn toàn, không hộp trắng giả, không lọ hay chai. Mẹ chồng chỉ tay trách móc nàng dâu.",
                "dialogue": [{"speaker": "CH-1", "text": "Cưới về ba năm mà chưa mua nổi cho mẹ cái gì!"}],
                "overlays_9x16": [{"x": 80, "y": 280, "w": 720, "h": 110, "text": "Cưới 3 năm vẫn bị mẹ chồng mắng"}],
            },
            {
                "id": "K4_S02",
                "act": 1,
                "setting": "BO-1",
                "camera_side": "A",
                "shot_size": "CU",
                "duration_s": 3,
                "tension_level": 5,
                "videoMode": "reference",
                "characters": ["CH-2"],
                "refs": ["CH-2", "BO-1"],
                "start_positions": _pos(**{"CH-2": ("right", "đứng cửa bếp")}),
                "end_positions": _pos(**{"CH-2": ("right", "đứng cửa bếp")}),
                "events": [],
                "action": "CH-2 cúi mặt, mắt rưng rưng siết chặt vạt áo.",
                "dialogue": [],
            },
            {
                "id": "K4_S03",
                "act": 2,
                "setting": "BO-1",
                "camera_side": "A",
                "shot_size": "MS",
                "duration_s": 3,
                "tension_level": 5,
                "videoMode": "reference",
                "characters": ["CH-3"],
                "refs": ["CH-3", "BO-1"],
                "start_positions": _pos(**{"CH-3": ("center", "ngồi cạnh mẹ")}),
                "end_positions": _pos(**{"CH-3": ("left", "bước nhanh về phía bếp")}),
                "events": [{"type": "move", "actor": "CH-3", "to": "tủ bếp", "mode": "walk"}],
                "dialogue": [{"speaker": "CH-3", "text": "Con đi lấy nước cho mẹ."}],
            },
            {
                "id": "K4_S04",
                "act": 2,
                "setting": "BO-2",
                "camera_side": "A",
                "shot_size": "MLS",
                "duration_s": 4,
                "tension_level": 6,
                "videoMode": "reference",
                "characters": ["CH-3"],
                "refs": ["CH-3", "BO-2", "PR-1"],
                "start_positions": _pos(**{"CH-3": ("center", "đứng trước tủ bếp")}),
                "end_positions": _pos(**{"CH-3": ("center", "đứng trước tủ bếp")}),
                "props": ["PR-1"],
                "events": [{"type": "hide", "actor": "CH-3", "item": "PR-1", "location": "tủ bếp"}],
                "flow_prompt": "Bếp nhà Việt. CH-3 lén nhét cuốn sổ tiết kiệm bìa đỏ vào ngăn tủ bếp rồi đóng sập cửa.",
                "dialogue": [],
            },
            {
                "id": "K4_S05",
                "act": 2,
                "setting": "BO-2",
                "camera_side": "A",
                "shot_size": "MS",
                "duration_s": 3,
                "tension_level": 6,
                "videoMode": "reference",
                "characters": ["CH-3", "CH-2"],
                "refs": ["CH-3", "CH-2", "BO-2"],
                "start_positions": _pos(**{"CH-3": ("center", "đứng trước tủ bếp"), "CH-2": ("right", "bước tới cửa bếp")}),
                "end_positions": _pos(**{"CH-3": ("left", "lách ra phòng khách"), "CH-2": ("right", "đứng cạnh tủ bếp")}),
                "table_props": [],
                "events": [
                    {"type": "move", "actor": "CH-2", "to": "tủ bếp", "mode": "walk"},
                    {"type": "discover", "actor": "CH-2", "item": "PR-1", "method": "nhìn qua khe cửa thấy CH-3 đóng sập cánh tủ, mép bìa đỏ lòi ra"},
                    {"type": "move", "actor": "CH-3", "to": "phòng khách", "mode": "walk"},
                ],
                "dialogue": [],
            },
            {
                "id": "K4_S06",
                "act": 3,
                "setting": "BO-1",
                "camera_side": "A",
                "shot_size": "WS",
                "duration_s": 4,
                "tension_level": 7,
                "videoMode": "reference",
                "characters": ["CH-1", "CH-3"],
                "refs": ["CH-1", "CH-3", "BO-1"],
                "start_positions": _pos(**{"CH-1": ("left", "lục kệ tivi"), "CH-3": ("center", "đứng sau lưng mẹ")}),
                "end_positions": _pos(**{"CH-1": ("left", "lục kệ tivi"), "CH-3": ("center", "đứng sau lưng mẹ")}),
                "table_props": [],
                "events": [],
                "flow_prompt": "Phòng khách rộng. Mặt bàn trống gọn gàng, không hộp, lọ hay chai. CH-1 hốt hoảng tìm sổ tiết kiệm.",
                "dialogue": [{"speaker": "CH-3", "text": "Sáng nay con thấy chị dâu lảng vảng chỗ này đấy mẹ!"}],
            },
            {
                "id": "K4_S07",
                "act": 3,
                "setting": "BO-1",
                "camera_side": "A",
                "shot_size": "MCU",
                "duration_s": 3,
                "tension_level": 8,
                "videoMode": "reference",
                "characters": ["CH-1", "CH-2"],
                "refs": ["CH-1", "CH-2", "BO-1"],
                "start_positions": _pos(**{"CH-1": ("left", "đứng cạnh kệ tivi"), "CH-2": ("right", "bước từ bếp ra")}),
                "end_positions": _pos(**{"CH-1": ("left", "đứng cạnh kệ tivi"), "CH-2": ("right", "đứng đối diện mẹ")}),
                "eyelines": {"CH-1": "right", "CH-2": "left"},
                "table_props": [],
                "events": [{"type": "move", "actor": "CH-2", "to": "phòng khách", "mode": "walk"}],
                "dialogue": [{"speaker": "CH-1", "text": "Cô trả sổ tiết kiệm cho tôi ngay!"}],
            },
            {
                "id": "K4_S08",
                "act": 3,
                "setting": "BO-1",
                "camera_side": "A",
                "shot_size": "CU",
                "duration_s": 2,
                "tension_level": 8,
                "videoMode": "reference",
                "characters": ["CH-2"],
                "refs": ["CH-2", "BO-1"],
                "start_positions": _pos(**{"CH-2": ("right", "đứng đối diện mẹ")}),
                "end_positions": _pos(**{"CH-2": ("right", "ghé sát tai mẹ")}),
                "events": [{"type": "tip_off", "actor": "CH-2", "to": "CH-1", "item": "PR-1"}],
                "dialogue": [{"speaker": "CH-2", "text": "Mẹ đi theo con sang bếp ngay."}],
            },
            {
                "id": "K4_S09",
                "act": 4,
                "setting": "BO-2",
                "camera_side": "A",
                "shot_size": "MS",
                "duration_s": 3,
                "tension_level": 9,
                "videoMode": "reference",
                "characters": ["CH-3"],
                "refs": ["CH-3", "BO-2"],
                "start_positions": _pos(**{"CH-3": ("center", "lẻn vào bếp")}),
                "end_positions": _pos(**{"CH-3": ("center", "mở tủ bếp rút sổ")}),
                "events": [{"type": "move", "actor": "CH-3", "to": "tủ bếp", "mode": "walk"}],
                "dialogue": [],
            },
            {
                "id": "K4_S10",
                "act": 4,
                "setting": "BO-2",
                "camera_side": "A",
                "shot_size": "WS",
                "duration_s": 4,
                "tension_level": 10,
                "videoMode": "reference",
                "characters": ["CH-1", "CH-2", "CH-3"],
                "refs": ["CH-1", "CH-2", "CH-3", "BO-2", "PR-1"],
                "start_positions": _pos(**{"CH-1": ("left", "bước nhanh vào bếp"), "CH-3": ("center", "cầm sổ trước tủ bếp"), "CH-2": ("right", "theo sau mẹ")}),
                "end_positions": _pos(**{"CH-1": ("left", "đứng sát tủ bếp đối chất"), "CH-3": ("center", "khựng lại trước tủ bếp"), "CH-2": ("right", "đứng sau mẹ")}),
                "table_props": [],
                "props": ["PR-1"],
                "events": [
                    {"type": "move", "actor": "CH-1", "to": "tủ bếp", "mode": "walk"},
                    {"type": "move", "actor": "CH-2", "to": "tủ bếp", "mode": "walk"},
                    {"type": "catch", "actor": "CH-1", "target": "CH-3", "item": "PR-1"},
                ],
                "dialogue": [{"speaker": "CH-1", "text": "Thì ra là con!"}],
            },
            {
                "id": "K4_S11",
                "act": 4,
                "setting": "BO-2",
                "camera_side": "A",
                "shot_size": "CU",
                "duration_s": 2,
                "tension_level": 9,
                "videoMode": "reference",
                "characters": ["CH-1"],
                "refs": ["CH-1", "BO-2", "PR-1"],
                "start_positions": _pos(**{"CH-1": ("left", "đứng sát tủ bếp")}),
                "end_positions": _pos(**{"CH-1": ("left", "giữ chặt cuốn sổ")}),
                "props": ["PR-1"],
                "events": [{"type": "recover", "actor": "CH-1", "item": "PR-1"}],
                "dialogue": [],
            },
            {
                "id": "K4_S12",
                "act": 5,
                "setting": "BO-1",
                "camera_side": "A",
                "shot_size": "MS",
                "duration_s": 5,
                "tension_level": 3,
                "videoMode": "reference",
                "characters": ["CH-1", "CH-2"],
                "refs": ["CH-1", "CH-2", "BO-1", sku],
                "start_positions": _pos(**{"CH-1": ("left", "ngồi sofa"), "CH-2": ("right", "ngồi cạnh mẹ")}),
                "end_positions": _pos(**{"CH-1": ("left", "ngồi sofa"), "CH-2": ("right", "ngồi cạnh mẹ")}),
                "table_props": [],
                "events": [
                    {"type": "move", "actor": "CH-1", "to": "phòng khách", "mode": "walk"},
                    {"type": "move", "actor": "CH-2", "to": "phòng khách", "mode": "walk"},
                ],
                "product": {
                    "sku_ref": sku,
                    "placement": "CH-2 hai tay trao hộp quà sức khỏe cho CH-1, xoay đúng mặt nhãn thật về máy 1.5s.",
                },
                "flow_prompt": (
                    "Phòng khách ấm áp, ánh sáng sinh học tự nhiên, 0% bling. CH-2 trao hộp quà sức khỏe thật cho CH-1."
                    if brand == "AVPM"
                    else "Phòng khách ấm áp. CH-2 hai tay trao hộp quà sức khỏe thật cho CH-1."
                ),
                "dialogue": [{"speaker": "CH-1", "text": "Mẹ xin lỗi con. Mẹ già rồi nên nóng tính."}],
                "overlays_9x16": [{"x": 64, "y": 1320, "w": 780, "h": 140, "text": "Mẹ xin lỗi con."}],
            },
        ],
    }


# --------------------------------------------------------------------------------------
# Tự Kiểm Thử Nội Bộ (22 ca kiểm chứng thực tế chuẩn V32)
# --------------------------------------------------------------------------------------
def run_self_test() -> int:
    failures: list[str] = []

    def check(name: str, cond: bool, detail: str = "") -> None:
        if not cond:
            failures.append(f"{name}: {detail}")
        print(f"  {'PASS' if cond else 'FAIL'}  {name}")

    def _err_codes(v: dict[str, Any]) -> set[str]:
        return {e["code"] for e in v["errors"]}

    base = build_canonical_v32_episode("HTPM")

    # TC01: Tập K4 HTPM chuẩn V32 vượt qua trọn vẹn 7 cổng kiểm định (score=100)
    v01 = audit_k4_episode(base)
    check(
        "tc01_canonical_k4_htpm_pass",
        v01["ok"]
        and v01["verdict"] == "PASS"
        and v01["score"] == 100
        and v01["gates"]["wide_shot_ratio"]["wide_ratio_pct"] == 33.33
        and v01["gates"]["physical_causal_chain"]["items"]["PR-1"]["stepped_to_confront"] is True
        and v01["gates"]["physical_causal_chain"]["items"]["PR-1"]["recovered"] is True,
        f"errors={v01['errors']}, warnings={v01['warnings']}",
    )

    # TC02: Thiếu bước chân di chuyển (move walk/run) qua chỗ giấu trước khi đối chất/bắt quả tang
    e02 = copy.deepcopy(base)
    e02["scenes"][9]["events"] = [ev for ev in e02["scenes"][9]["events"] if not (ev.get("type") == "move" and ev.get("actor") == "CH-1")]
    v02 = audit_k4_episode(e02)
    check(
        "tc02_missing_physical_move_before_confront_catch",
        (not v02["ok"]) and "CAUSAL_CONFRONT_NOT_AT_LOCATION" in _err_codes(v02),
        f"codes={_err_codes(v02)}",
    )

    # TC03: Bắt quả tang khi chưa được phát hiện hoặc chỉ điểm (nhảy cóc)
    e03 = copy.deepcopy(base)
    e03["scenes"][7]["events"] = []  # xóa tip_off CH-2 -> CH-1
    v03 = audit_k4_episode(e03)
    check(
        "tc03_catch_without_discover_or_tipoff",
        (not v03["ok"]) and "CAUSAL_CATCH_WITHOUT_KNOWLEDGE" in _err_codes(v03),
        f"codes={_err_codes(v03)}",
    )

    # TC04: Giấu đồ dịch chuyển tức thời (chưa move tới tủ bếp đã hide ở tủ bếp)
    e04 = copy.deepcopy(base)
    e04["scenes"][2]["events"] = []
    v04 = audit_k4_episode(e04)
    check(
        "tc04_teleport_hide_without_move",
        (not v04["ok"]) and "CAUSAL_TELEPORT_HIDE" in _err_codes(v04),
        f"codes={_err_codes(v04)}",
    )

    # TC05: Không bắt quả tang tại trận (kẻ xấu không có mặt ở tủ bếp lúc bị bắt)
    e05 = copy.deepcopy(base)
    e05["scenes"][8]["events"] = []  # CH-3 không quay lại tủ bếp
    v05 = audit_k4_episode(e05)
    check(
        "tc05_not_red_handed_culprit_absent",
        (not v05["ok"]) and "CAUSAL_NOT_RED_HANDED" in _err_codes(v05),
        f"codes={_err_codes(v05)}",
    )

    # TC06: Chuỗi nhân quả chưa khép (thiếu thu hồi recover)
    e06 = copy.deepcopy(base)
    e06["scenes"][10]["events"] = []
    v06 = audit_k4_episode(e06)
    check(
        "tc06_causal_chain_incomplete_no_recover",
        (not v06["ok"]) and "CAUSAL_CHAIN_INCOMPLETE" in _err_codes(v06),
        f"codes={_err_codes(v06)}",
    )

    # TC07: Phát hiện tang vật không có phương thức nhìn thấy vật lý (method rỗng)
    e07 = copy.deepcopy(base)
    e07["scenes"][4]["events"][1]["method"] = ""
    v07 = audit_k4_episode(e07)
    check(
        "tc07_discover_missing_concrete_method",
        (not v07["ok"]) and "CAUSAL_DISCOVER_METHOD_MISSING" in _err_codes(v07),
        f"codes={_err_codes(v07)}",
    )

    # TC08: Đường cong xung đột tụt ở Hồi 4 & thiếu Hook xung đột trong 3 giây đầu
    e08 = copy.deepcopy(base)
    e08["scenes"][0]["dialogue"] = []
    e08["scenes"][0]["flow_prompt"] = "Phòng khách yên tĩnh, mặt bàn trống hoàn toàn."
    e08["scenes"][0]["tension_level"] = 8
    e08["scenes"][8]["tension_level"] = 5
    e08["scenes"][9]["tension_level"] = 5
    e08["scenes"][10]["tension_level"] = 4
    v08 = audit_k4_episode(e08)
    check(
        "tc08_conflict_escalation_drop_and_missing_3s_hook",
        (not v08["ok"])
        and {"ESCALATION_HOOK_MISSING_3S", "ESCALATION_CONFLICT_PLATEAU_OR_DROP"} <= _err_codes(v08),
        f"codes={_err_codes(v08)}",
    )

    # TC09: Đạo cụ đang giấu trong tủ bếp (BO-2) tự lộ diện & teleport về phòng khách (BO-1)
    e09 = copy.deepcopy(base)
    e09["scenes"][5]["props"] = ["PR-1"]  # K4_S06 ở BO-1 khi PR-1 đang giấu ở tủ bếp BO-2
    v09 = audit_k4_episode(e09)
    check(
        "tc09_prop_visible_while_hidden_and_teleport",
        (not v09["ok"]) and {"PROP_VISIBLE_WHILE_HIDDEN", "PROP_TELEPORT"} <= _err_codes(v09),
        f"codes={_err_codes(v09)}",
    )

    # TC10: Đạo cụ cầm trên tay (pickup) biến mất qua nhiều cảnh không cất/bàn giao
    e10 = copy.deepcopy(base)
    e10["cast"]["PR-2"] = {"role": "Chìa khóa tủ"}
    e10["scenes"][1]["events"].append({"type": "pickup", "actor": "CH-2", "item": "PR-2"})
    v10 = audit_k4_episode(e10)
    check(
        "tc10_prop_vanished_mid_episode",
        (not v10["ok"]) and "PROP_VANISHED" in _err_codes(v10),
        f"codes={_err_codes(v10)}",
    )

    # TC11: Tỷ lệ cảnh Toàn WS/MLS quá thấp (< 25%)
    e11 = copy.deepcopy(base)
    for idx in (3, 5, 9):
        e11["scenes"][idx]["shot_size"] = "MS"
    v11 = audit_k4_episode(e11)
    check(
        "tc11_wide_shot_ratio_too_low",
        (not v11["ok"]) and "WS_MLS_RATIO_TOO_LOW" in _err_codes(v11),
        f"codes={_err_codes(v11)}, pct={v11['gates']['wide_shot_ratio']['wide_ratio_pct']}",
    )

    # TC12: Tỷ lệ cảnh Toàn WS/MLS quá cao (> 35%)
    e12 = copy.deepcopy(base)
    for idx in (1, 2, 4):
        e12["scenes"][idx]["shot_size"] = "WS"
    v12 = audit_k4_episode(e12)
    check(
        "tc12_wide_shot_ratio_too_high",
        (not v12["ok"]) and "WS_MLS_RATIO_TOO_HIGH" in _err_codes(v12),
        f"codes={_err_codes(v12)}, pct={v12['gates']['wide_shot_ratio']['wide_ratio_pct']}",
    )

    # TC13: Nhảy trục 180° (đổi camera_side A -> B cùng bối cảnh BO-1 trên MCU không axis_reset)
    e13 = copy.deepcopy(base)
    e13["scenes"][6]["camera_side"] = "B"
    v13 = audit_k4_episode(e13)
    check(
        "tc13_axis_180_jump_without_reset",
        (not v13["ok"]) and "AXIS_JUMP_180" in _err_codes(v13),
        f"codes={_err_codes(v13)}",
    )

    # TC14: Đổi trục 180° HỢP LỆ trên shot WS có axis_reset=true kèm đảo gương left<->right
    e14 = copy.deepcopy(base)
    e14["scenes"][5]["camera_side"] = "B"
    e14["scenes"][5]["axis_reset"] = True  # K4_S06 là WS tại BO-1
    e14["scenes"][5]["start_positions"] = _pos(**{"CH-1": ("right", "lục kệ tivi"), "CH-3": ("center", "đứng sau lưng mẹ")})
    e14["scenes"][5]["end_positions"] = _pos(**{"CH-1": ("right", "lục kệ tivi"), "CH-3": ("center", "đứng sau lưng mẹ")})
    e14["scenes"][6]["camera_side"] = "B"
    e14["scenes"][6]["start_positions"] = _pos(**{"CH-1": ("right", "đứng cạnh kệ tivi"), "CH-2": ("left", "bước từ bếp ra")})
    e14["scenes"][6]["end_positions"] = _pos(**{"CH-1": ("right", "đứng cạnh kệ tivi"), "CH-2": ("left", "đứng đối diện mẹ")})
    e14["scenes"][6]["eyelines"] = {"CH-1": "left", "CH-2": "right"}
    e14["scenes"][7]["camera_side"] = "B"
    e14["scenes"][7]["start_positions"] = _pos(**{"CH-2": ("left", "đứng đối diện mẹ")})
    e14["scenes"][7]["end_positions"] = _pos(**{"CH-2": ("left", "ghé sát tai mẹ")})
    e14["scenes"][11]["camera_side"] = "B"
    e14["scenes"][11]["start_positions"] = _pos(**{"CH-1": ("right", "ngồi sofa"), "CH-2": ("left", "ngồi cạnh mẹ")})
    e14["scenes"][11]["end_positions"] = _pos(**{"CH-1": ("right", "ngồi sofa"), "CH-2": ("left", "ngồi cạnh mẹ")})
    v14 = audit_k4_episode(e14)
    check(
        "tc14_axis_180_legal_wide_reset_mirror_pass",
        v14["ok"] and len(v14["gates"]["axis_180"]["legal_axis_resets"]) == 1,
        f"errors={v14['errors']}",
    )

    # TC15: Lỗi đảo hướng khung hình (SCREEN_DIRECTION_FLIP) & nhảy vị trí không di chuyển (POSITION_JUMP)
    e15 = copy.deepcopy(base)
    e15["scenes"][0]["end_positions"]["CH-1"]["side"] = "right"  # tự nhảy không có move -> POSITION_JUMP
    e15["scenes"][6]["start_positions"]["CH-1"]["side"] = "right"  # cảnh trước K4_S06 kết thúc left -> SCREEN_DIRECTION_FLIP
    v15 = audit_k4_episode(e15)
    check(
        "tc15_screen_direction_flip_and_position_jump",
        (not v15["ok"]) and {"POSITION_JUMP", "SCREEN_DIRECTION_FLIP"} <= _err_codes(v15),
        f"codes={_err_codes(v15)}",
    )

    # TC16: Hộp trắng giả trên table_props & prompt khi cảnh thiếu SKU_REF trong refs
    e16 = copy.deepcopy(base)
    e16["scenes"][0]["table_props"] = ["hộp trắng không nhãn"]
    e16["scenes"][5]["flow_prompt"] = "Phòng khách, trên bàn đặt một hộp trắng trơn và lọ thuốc không nhãn."
    v16 = audit_k4_episode(e16)
    check(
        "tc16_fake_white_box_on_table_and_prompt_no_sku_ref",
        (not v16["ok"])
        and "FAKE_WHITE_BOX_NO_SKU_REF" in _err_codes(v16)
        and v16["gates"]["clean_table_and_sku_refs"]["white_box_violations"] >= 2,
        f"codes={_err_codes(v16)}, hits={v16['gates']['clean_table_and_sku_refs']['white_box_violations']}",
    )

    # TC17: Mệnh đề phủ định khóa mặt bàn sạch ('không hộp trắng giả, no white box') không bị báo oan
    e17 = copy.deepcopy(base)
    e17["scenes"][5]["flow_prompt"] = "Phòng khách rộng. Mặt bàn trống hoàn toàn, không hộp trắng giả, no white box, no bottles."
    v17 = audit_k4_episode(e17)
    check(
        "tc17_clean_table_negation_prompt_no_false_positive",
        v17["ok"] and v17["gates"]["clean_table_and_sku_refs"]["white_box_violations"] == 0,
        f"errors={v17['errors']}",
    )

    # TC18: Cảnh sản phẩm thiếu SP_*_CUTOUT.png trong refs & xuất hiện sớm <70% thời lượng
    e18 = copy.deepcopy(base)
    e18["scenes"][11]["refs"] = ["CH-1", "CH-2", "BO-1"]  # quên đính kèm SP_*_CUTOUT.png trong refs
    e18["scenes"][4]["product"] = {"sku_ref": "SP_HTPM_ROMANCE_LOVE_CUTOUT.png", "placement": "đặt trên bàn bếp"}
    e18["scenes"][4]["refs"].append("SP_HTPM_ROMANCE_LOVE_CUTOUT.png")
    v18 = audit_k4_episode(e18)
    check(
        "tc18_product_missing_sku_in_scene_refs_and_too_early",
        (not v18["ok"])
        and {"SKU_REF_MISSING_IN_REFS", "PRODUCT_WRONG_ACT", "PRODUCT_BEFORE_70_PCT"} <= _err_codes(v18),
        f"codes={_err_codes(v18)}",
    )

    # TC19: Nhãn hàng AVPM khóa cứng 0% Bling (chặn gold_bling/kim tuyến, cho qua '0% bling')
    e19_ok = build_canonical_v32_episode("AVPM")
    v19_ok = audit_k4_episode(e19_ok)
    e19_bad = copy.deepcopy(e19_ok)
    e19_bad["scenes"][11]["effects"] = ["gold_bling", "pháo hoa kim tuyến"]
    v19_bad = audit_k4_episode(e19_bad)
    check(
        "tc19_avpm_zero_bling_block_and_clean_pass",
        v19_ok["ok"]
        and v19_ok["gates"]["studio_v32_compliance"]["avpm_zero_bling_active"] is True
        and (not v19_bad["ok"])
        and "AVPM_BLING_FORBIDDEN" in _err_codes(v19_bad),
        f"ok_errs={v19_ok['errors']}, bad_codes={_err_codes(v19_bad)}",
    )

    # TC20: Kiểm định đủ 5 Vùng Đen Cấm 9:16 (X=54..884, Y=250..1545)
    e20 = copy.deepcopy(base)
    e20["scenes"][0]["overlays_9x16"] = [
        {"x": 100, "y": 120, "w": 400, "h": 80},    # Đỉnh Y<250
        {"x": 100, "y": 1500, "w": 400, "h": 120},  # Đáy Y2>1545
        {"x": 20, "y": 400, "w": 400, "h": 80},     # Lề trái X<54
        {"x": 600, "y": 400, "w": 450, "h": 80},    # Lề phải trên X2=1050>1024
        {"x": 500, "y": 1100, "w": 450, "h": 80},   # Cột nút phải dưới X2=950>884
    ]
    v20 = audit_k4_episode(e20)
    expected_sz = {
        "SAFEZONE_9X16_TOP_BLACKOUT",
        "SAFEZONE_9X16_BOTTOM_BLACKOUT",
        "SAFEZONE_9X16_LEFT_MARGIN",
        "SAFEZONE_9X16_UPPER_RIGHT_MARGIN",
        "SAFEZONE_9X16_RIGHT_BUTTON_COL",
    }
    check(
        "tc20_safezone_9x16_five_blackout_zones",
        (not v20["ok"]) and expected_sz <= _err_codes(v20),
        f"codes={_err_codes(v20)}",
    )

    # TC21: Quy chuẩn tên bàn giao <YYMMDD> <Thương hiệu> <tên tiếng Việt> final.mp4 & thư mục Ngang\
    e21 = copy.deepcopy(base)
    e21["delivery_files"] = {
        "vertical_9x16": "HTPM_K4_SO_DO_FINAL.mp4",
        "horizontal_16x9": "261129 HTPM Cuốn sổ đỏ trong tủ bếp final.mp4",  # thiếu thư mục Ngang\
    }
    v21 = audit_k4_episode(e21)
    check(
        "tc21_delivery_naming_and_ngang_directory",
        (not v21["ok"]) and {"DELIVERY_NAMING_INVALID", "HORIZONTAL_DIR_INVALID"} <= _err_codes(v21),
        f"codes={_err_codes(v21)}",
    )

    # TC22: Vòng lặp CLI thực tế (--scenes-json + --out-verdict-json + --out-markdown)
    with tempfile.TemporaryDirectory() as tmpdir:
        in_json = Path(tmpdir) / "scenes_v32.json"
        out_verdict = Path(tmpdir) / "out" / "verdict_v32.json"
        out_md = Path(tmpdir) / "out" / "verdict_v32.md"
        in_json.write_text(json.dumps(base, ensure_ascii=False, indent=2), encoding="utf-8")

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = main(
                [
                    "--scenes-json",
                    str(in_json),
                    "--out-verdict-json",
                    str(out_verdict),
                    "--out-markdown",
                    str(out_md),
                ]
            )
        loaded = json.loads(out_verdict.read_text(encoding="utf-8")) if out_verdict.is_file() else {}
        md_exists = out_md.is_file() and "PASS" in out_md.read_text(encoding="utf-8")

        # Kiểm thêm đầu vào là mảng JSON thuần các cảnh ([...])
        list_json = Path(tmpdir) / "scenes_raw_list.json"
        list_json.write_text(json.dumps(base["scenes"], ensure_ascii=False, indent=2), encoding="utf-8")
        out_list_verdict = Path(tmpdir) / "out" / "verdict_list.json"
        with contextlib.redirect_stdout(io.StringIO()):
            rc_list = main(["--scenes-json", str(list_json), "--out-verdict-json", str(out_list_verdict)])
        loaded_list = json.loads(out_list_verdict.read_text(encoding="utf-8")) if out_list_verdict.is_file() else {}

        check(
            "tc22_cli_scenes_json_and_out_verdict_json_roundtrip",
            rc == 0
            and loaded.get("verdict") == "PASS"
            and loaded.get("schema_version") == SCHEMA_VERSION
            and md_exists
            and rc_list == 0
            and loaded_list.get("verdict") == "PASS",
            f"rc={rc}, verdict={loaded.get('verdict')}, rc_list={rc_list}, list_errs={loaded_list.get('errors')}",
        )

    print(f"Tổng kết tự kiểm định: {22 - len(failures)}/22 ca đạt.")
    if failures:
        for f in failures:
            print(f"  [THẤT BẠI] {f}", file=sys.stderr)
        return 1
    print("SELF_TEST_OK")
    return 0


# --------------------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------------------
def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description=f"K4 Family Conflict Escalation & Prop Continuity Auditor ({VERSION}) — kiểm định kịch bản & prompt K4 Chuyện Trong Nhà."
    )
    p.add_argument("--scenes-json", type=str, help="Đường dẫn file JSON tập phim / danh sách cảnh K4 cần kiểm định.")
    p.add_argument("--out-verdict-json", type=str, help="Đường dẫn xuất báo cáo kết luận kiểm định JSON (V32).")
    p.add_argument("--out-markdown", type=str, help="Đường dẫn xuất báo cáo kiểm định dạng Markdown (tùy chọn).")
    p.add_argument("--brand", type=str, default=None, help="Ép nhãn hàng (HTPM / AVPM). Mặc định tự nhận diện từ JSON.")
    p.add_argument("--date-yymmdd", type=str, default=None, help="Ngày bàn giao dạng YYMMDD (vd: 261129).")
    p.add_argument("--strict", action="store_true", help="Chế độ nghiêm ngặt: cả cảnh báo (warnings) cũng làm FAIL.")
    p.add_argument("--json-report", action="store_true", help="In toàn bộ báo cáo JSON ra stdout.")
    p.add_argument("--write-sample", type=str, help="Ghi kịch bản mẫu đạt chuẩn V32 ra đường dẫn JSON.")
    p.add_argument("--self-test", action="store_true", help="Chạy bộ tự kiểm định 22 ca thực tế và in SELF_TEST_OK.")
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    if args.self_test:
        return run_self_test()

    if args.write_sample:
        sample = build_canonical_v32_episode(args.brand or "HTPM")
        out_p = Path(args.write_sample)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(sample, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"Đã ghi tập mẫu chuẩn {VERSION}: {out_p}")
        return 0

    if not args.scenes_json:
        parser.error("Cần truyền --scenes-json <file.json> (hoặc --self-test / --write-sample).")

    in_path = Path(args.scenes_json)
    if not in_path.is_file():
        print(f"Không tìm thấy tệp --scenes-json: {in_path}", file=sys.stderr)
        return 2

    raw_data = json.loads(in_path.read_text(encoding="utf-8-sig"))
    verdict = audit_k4_episode(
        raw_data,
        cli_brand=args.brand,
        cli_date_yymmdd=args.date_yymmdd,
        strict=args.strict,
    )

    if args.out_verdict_json:
        out_v = Path(args.out_verdict_json)
        out_v.parent.mkdir(parents=True, exist_ok=True)
        out_v.write_text(json.dumps(verdict, ensure_ascii=False, indent=2), encoding="utf-8")

    if args.out_markdown:
        out_m = Path(args.out_markdown)
        out_m.parent.mkdir(parents=True, exist_ok=True)
        out_m.write_text(verdict_markdown(verdict), encoding="utf-8")

    if args.json_report:
        print(json.dumps(verdict, ensure_ascii=False, indent=2))
    else:
        print_human_verdict(verdict)

    return 0 if verdict["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
