# -*- coding: utf-8 -*-
"""K4 Prop & Evidence Tracking Ledger (Siêu Kỹ Năng #61 — V19).

Sổ cái theo dõi vị trí vật lý của mọi đạo cụ / tang vật qua từng cảnh phim K4
(Chuyện Trong Nhà / Mẹ Chồng Nàng Dâu — HTPM / AVPM):

  1. Theo dõi xuyên suốt từng cảnh: ai đang cầm (custody), đang giấu ở đâu,
     ai đã biết/chỉ điểm, bị bắt quả tang khi nào và thu hồi lúc nào.
  2. Chặn tuyệt đối lỗi đạo cụ tự biến mất (`PROP_VANISHED`), dịch chuyển
     tức thời qua phòng khác hoặc tự ý đổi tay không có giao nhận
     (`PROP_TELEPORT`, `PROP_CUSTODY_CONFLICT`), hoặc đạo cụ đang giấu kín
     nhưng tự lộ diện (`PROP_VISIBLE_WHILE_HIDDEN`).
  3. Chặn tuyệt đối lỗi xuất hiện hộp trắng / hộp trơn / hộp giả không có
     `SKU_REF` (`WHITE_BOX_NO_SKU`), khóa định dạng `SP_<TEN>_CUTOUT.png`,
     lồng ghép sản phẩm đúng Hồi 5 (>= 70% thời lượng).
  4. Kiểm định chuẩn Studio V19:
     - `0% Bling` đối với nhãn hàng An Vượng Pharma (`AVPM`).
     - 5 Vùng Đen Cấm `9:16` (`1080×1920`, Vùng Trắng An Toàn `X=54..884, Y=250..1545`).
     - Chuẩn đặt tên bàn giao `<YYMMDD> <Thương hiệu> <tên tiếng Việt> final.mp4`
       cho bản dọc `9:16` và `Ngang\\<YYMMDD> <Thương hiệu> <tên tiếng Việt> final.mp4`
       cho bản ngang `16:9`.

Cách dùng (Python 3.11, UTF-8, thư viện chuẩn):
  python -X utf8 scripts/k4_prop_and_evidence_tracking_ledger.py --self-test
  python -X utf8 scripts/k4_prop_and_evidence_tracking_ledger.py ^
      --episode-json examples/sample_k4_episode.json ^
      --out-ledger-json ledger_out.json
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

VERSION = "V19"

SKU_RE = re.compile(r"^SP_[A-Za-z0-9][A-Za-z0-9_\-]*_CUTOUT\.png$")
DELIVERY_BASENAME_RE = re.compile(r"^\d{6}\s+[A-Za-z0-9À-ỹ\-_]+\s+.+\s+final\.mp4$")
SCREAMING_NAME_RE = re.compile(r"^[A-Z0-9_]+(?:_FINAL)?\.mp4$")

MOVE_MODES = {"walk", "run", "step", "bước", "chạy", "đi"}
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
    "unhide",
    "retrieve",
    "catch",
    "recover",
    "dispose",
    "store",
}
WIDE_SHOTS = {"EWS", "WS", "LS", "MLS"}
PRODUCT_TAIL_RATIO = 0.70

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
    "hộp giả",
    "hop gia",
    "lọ trắng",
    "lo trang",
    "chai trắng",
    "chai trang",
    "bao bì trắng",
    "white box",
    "blank box",
    "unlabeled box",
    "unlabelled box",
    "plain box",
    "generic box",
    "dummy box",
    "placeholder box",
    "no-label box",
)

BOX_PACKAGE_WORDS = (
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
    "carton",
    "box",
)

COMMERCIAL_PACKAGE_WORDS = (
    "hộp thuốc",
    "lọ thuốc",
    "hộp kem",
    "hộp mỹ phẩm",
    "hộp thực phẩm",
    "hộp sản phẩm",
    "chai serum",
    "hộp chức năng",
    "hộp trắng",
    "white box",
    "blank box",
    "unlabeled box",
    "sản phẩm",
)

AVPM_BLING_PATTERNS = (
    re.compile(r"\bbling\b", re.IGNORECASE),
    re.compile(r"\bglitter\b", re.IGNORECASE),
    re.compile(r"\bsparkle_burst\b", re.IGNORECASE),
    re.compile(r"\bgold_bling\b", re.IGNORECASE),
    re.compile(r"kim\s+tuyến", re.IGNORECASE),
    re.compile(r"bling\s*text", re.IGNORECASE),
)

# 5 Vùng Đen Cấm 9:16 (Canvas 1080x1920)
CANVAS_W = 1080
CANVAS_H = 1920
SAFE_X_MIN = 54
SAFE_X_MAX_LOWER = 884
SAFE_X_MAX_UPPER = 1024
SAFE_Y_MIN = 250
SAFE_Y_MAX = 1545
LOWER_HALF_Y = 860


# --------------------------------------------------------------------------------------
# Tiện ích chuẩn hóa & phát hiện nhãn hàng / quy chuẩn Studio V19
# --------------------------------------------------------------------------------------
def _norm(text: Any) -> str:
    return re.sub(r"\s+", " ", str(text or "").strip().lower())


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
        return raw.strip()
    hay = " ".join(
        str(ep.get(k) or "") for k in ("sku_ref", "episode_id", "title")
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


def build_delivery_spec(
    ep: dict[str, Any], brand: str, date_yymmdd: str
) -> dict[str, Any]:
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


def validate_delivery_filename(
    path_str: str, aspect: str = "9:16"
) -> list[tuple[str, str]]:
    """Kiểm định quy chuẩn tên file <YYMMDD> <Thương hiệu> <tên tiếng Việt> final.mp4 & Ngang\\."""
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
                f"Cấm đặt tên IN_HOA_GACH_DUOI ({base!r}); phải dùng '<YYMMDD> <Thương hiệu> <tên tiếng Việt> final.mp4'.",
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
            right_x = center_x + width_px / 2.0
            left_x = center_x - width_px / 2.0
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
                        f"Mép phải CapCut={right_x:.0f}px > {SAFE_X_MAX_LOWER}px chạm Cột nút tương tác Phải-Dưới (giữ transform_x=0.0 (X=540) và thu rộng <= 680px).",
                    )
                )
        return issues

    x = float(box.get("x", 0.0))
    y = float(box.get("y", 0.0))
    w = float(box.get("width", box.get("w", 0.0)))
    h = float(box.get("height", box.get("h", 0.0)))
    if x < SAFE_X_MIN:
        issues.append(
            (
                "SAFEZONE_9X16_LEFT_MARGIN",
                f"x={x:.0f} < {SAFE_X_MIN}px chạm Lề Trái (Vùng Đen 0..52px).",
            )
        )
    if y < SAFE_Y_MIN:
        issues.append(
            (
                "SAFEZONE_9X16_TOP_BLACKOUT",
                f"y={y:.0f} < {SAFE_Y_MIN}px chạm Đỉnh (Vùng Đen 0..248px).",
            )
        )
    if y + h > SAFE_Y_MAX:
        issues.append(
            (
                "SAFEZONE_9X16_BOTTOM_BLACKOUT",
                f"y+h={y+h:.0f} > {SAFE_Y_MAX}px chạm Đáy (Vùng Đen 1548..1920px).",
            )
        )
    if y + h > LOWER_HALF_Y and x + w > SAFE_X_MAX_LOWER:
        issues.append(
            (
                "SAFEZONE_9X16_RIGHT_BUTTON_COL",
                f"Nửa dưới (y+h={y+h:.0f}>860) có x+w={x+w:.0f} > {SAFE_X_MAX_LOWER}px chạm Cột nút Phải-Dưới (886..1080px).",
            )
        )
    elif y < LOWER_HALF_Y and x + w > SAFE_X_MAX_UPPER:
        issues.append(
            (
                "SAFEZONE_9X16_RIGHT_MARGIN",
                f"Nửa trên có x+w={x+w:.0f} > {SAFE_X_MAX_UPPER}px chạm Lề Phải (1026..1080px).",
            )
        )
    return issues


def clamp_box_to_safe_zone_9x16(
    x: int = 80, y: int = 1340, width: int = 760, height: int = 140
) -> dict[str, int]:
    """Kẹp tọa độ hộp đồ họa nằm tuyệt đối bên trong Vùng Trắng X=54..884, Y=250..1545."""
    w = max(40, min(width, SAFE_X_MAX_LOWER - SAFE_X_MIN))
    h = max(30, min(height, SAFE_Y_MAX - SAFE_Y_MIN))
    cx = max(SAFE_X_MIN, min(x, SAFE_X_MAX_LOWER - w))
    cy = max(SAFE_Y_MIN, min(y, SAFE_Y_MAX - h))
    return {"x": cx, "y": cy, "width": w, "height": h}


# --------------------------------------------------------------------------------------
# Báo cáo
# --------------------------------------------------------------------------------------
class LedgerReport:
    def __init__(self) -> None:
        self.errors: list[dict[str, str]] = []
        self.warnings: list[dict[str, str]] = []

    def err(self, code: str, scene: str, prop_id: str, msg: str) -> None:
        self.errors.append({"code": code, "scene": scene, "prop": prop_id, "msg": msg})

    def warn(self, code: str, scene: str, prop_id: str, msg: str) -> None:
        self.warnings.append({"code": code, "scene": scene, "prop": prop_id, "msg": msg})

    @property
    def ok(self) -> bool:
        return not self.errors

    def codes(self) -> set[str]:
        return {e["code"] for e in self.errors}


# --------------------------------------------------------------------------------------
# Nhận diện hộp trắng / hộp giả không SKU_REF & kiểm tra AVPM 0% Bling
# --------------------------------------------------------------------------------------
def _has_explicit_white_box(text: str) -> str | None:
    low = f" {_norm(text)} "
    for phrase in WHITE_BOX_EXPLICIT_PHRASES:
        if phrase in low:
            return phrase
    return None


def _looks_like_box_package(text: str) -> bool:
    low = f" {_norm(text)} "
    return any(w in low for w in BOX_PACKAGE_WORDS)


def _looks_like_commercial_package(text: str) -> bool:
    low = f" {_norm(text)} "
    return any(w in low for w in COMMERCIAL_PACKAGE_WORDS)


def _check_avpm_bling(ep: dict[str, Any], brand: str, rep: LedgerReport) -> int:
    if brand != "AVPM":
        return 0
    blocked = 0

    def _scan_value(val: Any, sid: str, field_name: str) -> None:
        nonlocal blocked
        if isinstance(val, str):
            for pat in AVPM_BLING_PATTERNS:
                if pat.search(val):
                    rep.err(
                        "AVPM_BLING_FORBIDDEN",
                        sid,
                        field_name,
                        f"Nhãn hàng AVPM bắt buộc 0% Bling, phát hiện từ khóa cấm {pat.pattern!r} trong {field_name}={val!r}.",
                    )
                    blocked += 1
                    break
        elif isinstance(val, list):
            for item in val:
                _scan_value(item, sid, field_name)
        elif isinstance(val, dict):
            for k, v in val.items():
                _scan_value(v, sid, f"{field_name}.{k}")

    for key in ("style", "visual_style", "effects", "overlays"):
        if key in ep:
            _scan_value(ep[key], "-", key)
    for sc in ep.get("scenes") or []:
        sid = str(sc.get("id", "?"))
        for key in ("style", "effects", "overlays", "action", "prompt", "flow_prompt", "product"):
            if key in sc:
                _scan_value(sc[key], sid, key)
    return blocked


# --------------------------------------------------------------------------------------
# Bộ dựng Sổ Cái Theo Dõi Đạo Cụ & Tang Vật K4
# --------------------------------------------------------------------------------------
def _extract_held_by(sc: dict[str, Any]) -> dict[str, str]:
    """Chuẩn hóa sc['held_by'] về map {prop_id: actor_id}."""
    raw = sc.get("held_by")
    if not isinstance(raw, dict):
        return {}
    out: dict[str, str] = {}
    for k, v in raw.items():
        if isinstance(v, str) and v.strip():
            # Phân biệt {PR-1: CH-3} vs {CH-3: PR-1}
            if k.startswith("CH-") and v.startswith("PR-"):
                out[v] = k
            else:
                out[k] = v
        elif isinstance(v, list):
            for item in v:
                if isinstance(item, str) and item.strip():
                    out[item] = k
    return out


def _build_setting_maps(ep: dict[str, Any]) -> tuple[dict[str, str], dict[str, str]]:
    cast = ep.get("cast") or {}
    role_to_setting: dict[str, str] = {}
    for cid, meta in cast.items():
        if cid.startswith("BO-") and isinstance(meta, dict):
            role = _norm(meta.get("role"))
            if role:
                role_to_setting[role] = cid
    loc_to_setting: dict[str, str] = dict(ep.get("location_settings") or {})
    for role, bo in role_to_setting.items():
        loc_to_setting.setdefault(role, bo)
    return role_to_setting, loc_to_setting


def _infer_setting(
    location: str | None,
    fallback_setting: str | None,
    role_to_setting: dict[str, str],
    loc_to_setting: dict[str, str],
) -> str | None:
    if not location:
        return fallback_setting
    nloc = _norm(location)
    if nloc in loc_to_setting:
        return loc_to_setting[nloc]
    for role, bo in role_to_setting.items():
        if role and role in nloc:
            return bo
    return fallback_setting


def _clone_prop_snapshot(p: dict[str, Any]) -> dict[str, Any]:
    return {
        "status": p["status"],
        "holder": p["holder"],
        "location": p["location"],
        "setting": p["setting"],
        "hidden_by": p["hidden_by"],
        "knowers": list(p["knowers"]),
        "sku_ref": p["sku_ref"],
    }


def _collect_props(ep: dict[str, Any]) -> dict[str, dict[str, Any]]:
    cast = ep.get("cast") or {}
    init_props = ep.get("initial_props") or ep.get("prop_states") or {}
    role_to_setting, loc_to_setting = _build_setting_maps(ep)
    props: dict[str, dict[str, Any]] = {}

    def _ensure(pid: str, name: str = "", category: str = "story_prop") -> dict[str, Any]:
        if pid not in props:
            meta = cast.get(pid) if isinstance(cast.get(pid), dict) else {}
            init = init_props.get(pid) if isinstance(init_props.get(pid), dict) else {}
            role_name = name or str(meta.get("role") or init.get("name") or pid)
            init_loc = init.get("location")
            init_holder = init.get("holder")
            init_status = str(init.get("status") or ("held" if init_holder else ("placed" if init_loc else "unintroduced")))
            init_setting = init.get("setting") or _infer_setting(init_loc, None, role_to_setting, loc_to_setting)
            sku = init.get("sku_ref") or meta.get("sku_ref")
            props[pid] = {
                "prop_id": pid,
                "name": role_name,
                "category": str(init.get("category") or meta.get("category") or ("evidence" if pid.startswith("PR-") else category)),
                "sku_ref": sku,
                "decoy": bool(init.get("decoy") or meta.get("decoy")),
                "disposable": bool(init.get("disposable") or meta.get("disposable")),
                "status": init_status,
                "holder": init_holder,
                "location": init_loc,
                "setting": init_setting,
                "hidden_by": init.get("hidden_by"),
                "knowers": list(init.get("knowers") or []),
                "first_seen_scene": None,
                "hidden_scene": None,
                "hidden_location": None,
                "discovered_scenes": [],
                "tipped_off_scenes": [],
                "caught_scene": None,
                "caught_target": None,
                "recovered_scene": None,
                "recovered_by": None,
                "recovered_at_s": None,
                "custody_timeline": [],
                "initial_state": {
                    "status": init_status,
                    "holder": init_holder,
                    "location": init_loc,
                    "setting": init_setting,
                },
            }
        return props[pid]

    for cid, meta in cast.items():
        if cid.startswith("PR-") or (isinstance(meta, dict) and meta.get("type") == "prop"):
            _ensure(cid)
    for pid in init_props:
        _ensure(pid)
    for sc in ep.get("scenes") or []:
        for ev in sc.get("events") or []:
            item = ev.get("item")
            if isinstance(item, str) and item.strip():
                p = _ensure(item)
                if ev.get("decoy"):
                    p["decoy"] = True
        for pid in sc.get("props") or []:
            if isinstance(pid, str) and pid.strip():
                _ensure(pid)
        for pid in _extract_held_by(sc):
            _ensure(pid)
    return props


def build_prop_and_evidence_ledger(
    ep: dict[str, Any],
    *,
    brand: str | None = None,
    date_yymmdd: str | None = None,
) -> dict[str, Any]:
    """Phân tích tập phim K4 và dựng sổ cái vị trí vật lý cho toàn bộ đạo cụ/tang vật."""
    rep = LedgerReport()
    resolved_brand = detect_brand(ep, brand)
    resolved_date = resolve_date_yymmdd(ep, date_yymmdd)
    delivery_spec = build_delivery_spec(ep, resolved_brand, resolved_date)

    scenes = ep.get("scenes") or []
    if not scenes:
        rep.err("NO_SCENES", "-", "-", "Tập phim không có cảnh nào để lập sổ cái.")

    ep_sku = str(ep.get("sku_ref") or "").strip()
    sku_valid = bool(ep_sku and SKU_RE.match(os.path.basename(ep_sku)))
    if not ep_sku:
        rep.err("EPISODE_SKU_MISSING", "-", "-", "Tập K4 bắt buộc khai báo sku_ref dạng SP_<TEN>_CUTOUT.png.")
    elif not sku_valid:
        rep.err("PRODUCT_SKU_FORMAT", "-", "-", f"sku_ref {ep_sku!r} không đúng định dạng SP_<TEN>_CUTOUT.png.")
    ep_sku_path = ep.get("sku_ref_path")
    if ep_sku_path and not os.path.isfile(str(ep_sku_path)):
        rep.warn("SKU_FILE_NOT_FOUND", "-", "-", f"Không tìm thấy tệp ảnh sản phẩm thật: {ep_sku_path}")

    avpm_bling_blocked = _check_avpm_bling(ep, resolved_brand, rep)
    safezone_violations = 0
    white_box_blocked = 0
    teleport_blocked = 0
    vanished_blocked = 0

    delivery_files = ep.get("delivery_files")
    if isinstance(delivery_files, dict):
        if "vertical_9x16" in delivery_files:
            for code, msg in validate_delivery_filename(str(delivery_files["vertical_9x16"]), "9:16"):
                rep.err(code, "-", "-", msg)
        if "horizontal_16x9" in delivery_files:
            for code, msg in validate_delivery_filename(str(delivery_files["horizontal_16x9"]), "16:9"):
                rep.err(code, "-", "-", msg)

    role_to_setting, loc_to_setting = _build_setting_maps(ep)
    actor_loc: dict[str, str] = dict(ep.get("initial_locations") or {})
    actor_setting: dict[str, str | None] = {
        a: _infer_setting(loc_s, None, role_to_setting, loc_to_setting)
        for a, loc_s in actor_loc.items()
    }
    props = _collect_props(ep)

    # Kiểm tra các đạo cụ PR-* mang tính chất hộp/lọ thương mại nhưng thiếu SKU_REF
    for pid, p in props.items():
        wb_hit = _has_explicit_white_box(p["name"])
        if wb_hit and not p["sku_ref"]:
            rep.err(
                "WHITE_BOX_NO_SKU",
                "-",
                pid,
                f"Đạo cụ {pid} ({p['name']!r}) là '{wb_hit}' không có SKU_REF (SP_*_CUTOUT.png).",
            )
            white_box_blocked += 1
        elif _looks_like_commercial_package(p["name"]) and not p["sku_ref"]:
            rep.err(
                "WHITE_BOX_NO_SKU",
                "-",
                pid,
                f"Đạo cụ {pid} ({p['name']!r}) giống hộp/lọ sản phẩm thương mại nhưng thiếu SKU_REF.",
            )
            white_box_blocked += 1

    total_seconds = round(sum(float(s.get("duration_s") or 0) for s in scenes), 2)
    t = 0.0
    finale_product_ok = False
    product_entries: list[dict[str, Any]] = []
    scene_ledger: list[dict[str, Any]] = []
    prev_scene_setting: str | None = None

    for sc in scenes:
        sid = str(sc.get("id", "?"))
        act = sc.get("act")
        dur = float(sc.get("duration_s") or 0)
        start_s = round(t, 2)
        end_s = round(t + dur, 2)
        t += dur
        sc_setting = str(sc.get("setting") or "")
        shot_size = str(sc.get("shot_size", "")).upper()
        chars = list(sc.get("characters") or [])
        events = sc.get("events") or []

        states_in = {pid: _clone_prop_snapshot(p) for pid, p in props.items()}
        actions_by_prop: dict[str, list[str]] = {pid: [] for pid in props}
        handled_props_this_scene: set[str] = set()

        # Kiểm tra 5 Vùng Đen Cấm 9:16 cho bất kỳ overlay / prop_callout / subtitle khai báo trong cảnh
        for box_key in ("overlays", "prop_callouts", "subtitles", "safe_zone_boxes"):
            for box in sc.get(box_key) or []:
                if isinstance(box, dict):
                    for code, msg in validate_safe_zone_9x16_box(box):
                        rep.err(code, sid, box_key, msg)
                        safezone_violations += 1

        # Kiểm tra từ khóa hộp trắng / chữ chế trong mô tả hành động / prompt của cảnh
        for txt_key in ("action", "prompt", "flow_prompt"):
            txt_val = sc.get(txt_key)
            if isinstance(txt_val, str) and txt_val.strip():
                wb_hit = _has_explicit_white_box(txt_val)
                if wb_hit:
                    rep.err(
                        "WHITE_BOX_NO_SKU",
                        sid,
                        txt_key,
                        f"Phát hiện cụm '{wb_hit}' trong {txt_key} — Flow sẽ tự vẽ hộp trắng không nhãn!",
                    )
                    white_box_blocked += 1

        # Xử lý từng sự kiện vật lý trong cảnh
        for ev in events:
            etype = str(ev.get("type") or "").strip()
            actor = ev.get("actor")
            item = ev.get("item")
            if etype not in EVENT_TYPES:
                rep.err("CAUSAL_UNKNOWN_EVENT", sid, str(item or "-"), f"Sự kiện không hợp lệ: {etype!r}.")
                continue

            if etype == "move":
                mode = str(ev.get("mode") or "").lower()
                dest = ev.get("to")
                if mode not in MOVE_MODES:
                    rep.err("CAUSAL_MOVE_MODE", sid, "-", f"{actor} di chuyển thiếu mode walk/run, nhận {mode!r}.")
                if not dest:
                    rep.err("CAUSAL_MOVE_TARGET", sid, "-", f"{actor} di chuyển thiếu điểm đến 'to'.")
                    continue
                new_setting = _infer_setting(str(dest), sc_setting, role_to_setting, loc_to_setting)
                loc_to_setting.setdefault(_norm(dest), new_setting or sc_setting)
                actor_loc[str(actor)] = str(dest)
                actor_setting[str(actor)] = new_setting
                # Đạo cụ đang trên tay actor đi theo actor sang vị trí/bối cảnh mới
                for pid, p in props.items():
                    if p["holder"] == actor:
                        p["location"] = str(dest)
                        p["setting"] = new_setting
                        actions_by_prop[pid].append(f"di chuyển cùng {actor} ({mode}) tới {dest}")
                        handled_props_this_scene.add(pid)
                continue

            if not item or str(item) not in props:
                rep.err("CAUSAL_ITEM_MISSING", sid, str(item or "-"), f"Sự kiện {etype} thiếu 'item' hợp lệ.")
                continue

            pid = str(item)
            p = props[pid]
            handled_props_this_scene.add(pid)
            if p["first_seen_scene"] is None:
                p["first_seen_scene"] = sid

            if actor and actor not in actor_loc:
                rep.err("CAUSAL_ACTOR_UNPLACED", sid, pid, f"{actor} chưa có vị trí ban đầu (initial_locations).")

            if etype in ("pickup", "take"):
                from_loc = ev.get("from_location")
                cur_actor_loc = actor_loc.get(str(actor))
                if p["status"] == "unintroduced":
                    p["status"] = "held"
                    p["holder"] = str(actor)
                    p["location"] = cur_actor_loc or sc_setting
                    p["setting"] = actor_setting.get(str(actor), sc_setting)
                else:
                    if p["holder"] is not None and p["holder"] != actor:
                        rep.err(
                            "PROP_CUSTODY_CONFLICT",
                            sid,
                            pid,
                            f"{actor} muốn cầm {pid} nhưng {pid} đang nằm trên tay {p['holder']}.",
                        )
                    elif p["location"] and cur_actor_loc != p["location"]:
                        rep.err(
                            "PROP_TELEPORT",
                            sid,
                            pid,
                            f"{actor} đang ở '{cur_actor_loc}' nhưng nhặt {pid} đang nằm ở '{p['location']}' (dịch chuyển tức thời).",
                        )
                        teleport_blocked += 1
                    elif from_loc and p["location"] and from_loc != p["location"]:
                        rep.err(
                            "PROP_TELEPORT",
                            sid,
                            pid,
                            f"Khai báo nhặt {pid} từ '{from_loc}' nhưng sổ cái ghi nhận {pid} đang ở '{p['location']}'.",
                        )
                        teleport_blocked += 1
                    p["status"] = "held"
                    p["holder"] = str(actor)
                    p["location"] = cur_actor_loc or p["location"]
                    p["setting"] = actor_setting.get(str(actor), sc_setting)
                actions_by_prop[pid].append(f"{actor} cầm lấy {pid} tại {p['location']}")

            elif etype in ("handover", "give"):
                to_actor = ev.get("to")
                cur_actor_loc = actor_loc.get(str(actor))
                if p["status"] == "unintroduced":
                    p["location"] = cur_actor_loc
                    p["setting"] = actor_setting.get(str(actor), sc_setting)
                elif p["holder"] not in (None, actor):
                    rep.err(
                        "PROP_CUSTODY_CONFLICT",
                        sid,
                        pid,
                        f"{actor} không thể trao {pid} vì {pid} đang trên tay {p['holder']}.",
                    )
                elif p["holder"] is None and p["location"] and cur_actor_loc != p["location"]:
                    rep.err(
                        "PROP_TELEPORT",
                        sid,
                        pid,
                        f"{actor} ở '{cur_actor_loc}' không thể với lấy {pid} đang ở '{p['location']}' để trao.",
                    )
                    teleport_blocked += 1
                if not to_actor:
                    rep.err("PROP_HANDOVER_TARGET", sid, pid, f"{actor} trao {pid} nhưng thiếu người nhận 'to'.")
                else:
                    to_loc = actor_loc.get(str(to_actor))
                    if to_actor not in chars and to_loc != cur_actor_loc:
                        rep.err(
                            "PROP_TELEPORT",
                            sid,
                            pid,
                            f"{actor} ở '{cur_actor_loc}' trao {pid} cho {to_actor} đang ở '{to_loc}' (khác chỗ).",
                        )
                        teleport_blocked += 1
                    p["status"] = "held"
                    p["holder"] = str(to_actor)
                    p["location"] = to_loc or cur_actor_loc
                    p["setting"] = sc_setting
                    actions_by_prop[pid].append(f"{actor} trao {pid} sang tay {to_actor}")

            elif etype in ("place", "put"):
                where = str(ev.get("location") or actor_loc.get(str(actor)) or sc_setting)
                cur_actor_loc = actor_loc.get(str(actor))
                if cur_actor_loc != where:
                    rep.err(
                        "PROP_TELEPORT",
                        sid,
                        pid,
                        f"{actor} ở '{cur_actor_loc}' nhưng đặt {pid} tại '{where}' (thiếu bước di chuyển).",
                    )
                    teleport_blocked += 1
                if p["status"] != "unintroduced" and p["holder"] not in (None, actor):
                    rep.err(
                        "PROP_CUSTODY_CONFLICT",
                        sid,
                        pid,
                        f"{actor} đặt {pid} nhưng sổ cái ghi nhận {p['holder']} đang cầm.",
                    )
                elif p["status"] != "unintroduced" and p["holder"] is None and p["location"] and p["location"] != where:
                    rep.err(
                        "PROP_TELEPORT",
                        sid,
                        pid,
                        f"{pid} đang nằm ở '{p['location']}', tự nhảy sang '{where}' mà chưa có người cầm đi.",
                    )
                    teleport_blocked += 1
                inferred = _infer_setting(where, sc_setting, role_to_setting, loc_to_setting)
                loc_to_setting.setdefault(_norm(where), inferred or sc_setting)
                p["status"] = "placed"
                p["holder"] = None
                p["location"] = where
                p["setting"] = inferred
                actions_by_prop[pid].append(f"{actor} đặt {pid} tại {where}")

            elif etype == "hide":
                where = ev.get("location")
                cur_actor_loc = actor_loc.get(str(actor))
                if not where:
                    rep.err("CAUSAL_HIDE_LOCATION", sid, pid, f"Giấu {pid} nhưng thiếu 'location'.")
                    continue
                if cur_actor_loc != where:
                    rep.err(
                        "PROP_TELEPORT",
                        sid,
                        pid,
                        f"{actor} đang ở '{cur_actor_loc}' nhưng giấu {pid} tại '{where}' (thiếu bước tới chỗ giấu).",
                    )
                    teleport_blocked += 1
                if p["status"] != "unintroduced":
                    if p["holder"] is not None and p["holder"] != actor:
                        rep.err(
                            "PROP_CUSTODY_CONFLICT",
                            sid,
                            pid,
                            f"{actor} giấu {pid} nhưng {pid} đang do {p['holder']} cầm.",
                        )
                    elif p["holder"] is None and p["location"] and p["location"] != where:
                        rep.err(
                            "PROP_TELEPORT",
                            sid,
                            pid,
                            f"{pid} đang ở '{p['location']}', tự dịch chuyển sang '{where}' để {actor} giấu mà không có bước lấy đồ.",
                        )
                        teleport_blocked += 1
                inferred = _infer_setting(str(where), sc_setting, role_to_setting, loc_to_setting)
                loc_to_setting.setdefault(_norm(str(where)), inferred or sc_setting)
                p["status"] = "hidden"
                p["holder"] = None
                p["location"] = str(where)
                p["setting"] = inferred
                p["hidden_by"] = str(actor)
                p["hidden_scene"] = sid
                p["hidden_location"] = str(where)
                p["knowers"] = []
                actions_by_prop[pid].append(f"{actor} giấu {pid} tại {where}")

            elif etype == "discover":
                if p["status"] != "hidden":
                    rep.err("CAUSAL_DISCOVER_BEFORE_HIDE", sid, pid, f"{actor} phát hiện {pid} trước khi bị giấu.")
                    continue
                method = str(ev.get("method") or "").strip()
                if not method:
                    rep.err("CAUSAL_DISCOVER_METHOD", sid, pid, f"{actor} phát hiện {pid} nhưng thiếu cách nhìn thấy 'method'.")
                if str(actor) not in p["knowers"]:
                    p["knowers"].append(str(actor))
                p["discovered_scenes"].append({"scene": sid, "actor": str(actor), "method": method})
                actions_by_prop[pid].append(f"{actor} phát hiện {pid} ({method})")

            elif etype == "tip_off":
                to_actor = ev.get("to")
                if p["status"] != "hidden":
                    rep.err("CAUSAL_TIPOFF_BEFORE_HIDE", sid, pid, f"Chỉ điểm {pid} khi chưa có hành vi giấu.")
                    continue
                if str(actor) not in p["knowers"]:
                    rep.err("CAUSAL_TIPOFF_WITHOUT_KNOWLEDGE", sid, pid, f"{actor} chỉ điểm {pid} dù chưa từng phát hiện.")
                    continue
                if not to_actor:
                    rep.err("CAUSAL_TIPOFF_TARGET", sid, pid, "Sự kiện tip_off thiếu người nhận 'to'.")
                    continue
                if str(to_actor) not in p["knowers"]:
                    p["knowers"].append(str(to_actor))
                p["tipped_off_scenes"].append({"scene": sid, "from": str(actor), "to": str(to_actor)})
                actions_by_prop[pid].append(f"{actor} chỉ điểm {pid} cho {to_actor}")

            elif etype in ("unhide", "retrieve"):
                cur_actor_loc = actor_loc.get(str(actor))
                if p["status"] not in ("hidden", "placed"):
                    rep.err("PROP_INVALID_RETRIEVE", sid, pid, f"{actor} rút/lấy {pid} khi trạng thái đang là {p['status']!r}.")
                if p["location"] and cur_actor_loc != p["location"]:
                    rep.err(
                        "PROP_TELEPORT",
                        sid,
                        pid,
                        f"{actor} ở '{cur_actor_loc}' không thể rút {pid} đang giấu ở '{p['location']}'.",
                    )
                    teleport_blocked += 1
                p["status"] = "exposed_in_hand"
                p["holder"] = str(actor)
                actions_by_prop[pid].append(f"{actor} lấy {pid} ra khỏi {p['location']}")

            elif etype == "catch":
                target = ev.get("target")
                if p["status"] not in ("hidden", "exposed_in_hand"):
                    rep.err("CAUSAL_CATCH_BEFORE_HIDE", sid, pid, f"Bắt quả tang {pid} khi tang vật chưa được giấu.")
                    continue
                if str(actor) not in p["knowers"]:
                    rep.err("CAUSAL_CATCH_WITHOUT_KNOWLEDGE", sid, pid, f"{actor} bắt quả tang {pid} nhưng chưa được phát hiện/chỉ điểm.")
                if actor_loc.get(str(actor)) != p["location"]:
                    rep.err(
                        "PROP_TELEPORT",
                        sid,
                        pid,
                        f"{actor} ở '{actor_loc.get(str(actor))}' nhưng bắt quả tang {pid} tại '{p['location']}' (chưa bước tới).",
                    )
                    teleport_blocked += 1
                if target and actor_loc.get(str(target)) != p["location"]:
                    rep.err(
                        "CAUSAL_NOT_RED_HANDED",
                        sid,
                        pid,
                        f"{target} ở '{actor_loc.get(str(target))}', không có mặt tại '{p['location']}' lúc bị bắt quả tang.",
                    )
                p["status"] = "caught"
                p["holder"] = str(target or p["hidden_by"] or "")
                p["caught_scene"] = sid
                p["caught_target"] = str(target) if target else None
                actions_by_prop[pid].append(f"{actor} bắt quả tang {target} đang cầm {pid} tại {p['location']}")

            elif etype == "recover":
                if p["status"] != "caught":
                    rep.err("CAUSAL_RECOVER_BEFORE_CATCH", sid, pid, f"{actor} thu hồi {pid} khi chưa bắt quả tang.")
                    continue
                if actor_loc.get(str(actor)) != p["location"]:
                    rep.err(
                        "PROP_TELEPORT",
                        sid,
                        pid,
                        f"{actor} đang ở '{actor_loc.get(str(actor))}', không đứng tại '{p['location']}' để thu hồi {pid}.",
                    )
                    teleport_blocked += 1
                p["status"] = "recovered"
                p["holder"] = str(actor)
                p["recovered_scene"] = sid
                p["recovered_by"] = str(actor)
                p["recovered_at_s"] = start_s
                actions_by_prop[pid].append(f"{actor} thu hồi {pid} lúc {start_s:.1f}s")

            elif etype in ("dispose", "store"):
                cur_actor_loc = actor_loc.get(str(actor))
                if p["holder"] is not None and p["holder"] != actor:
                    rep.err(
                        "PROP_CUSTODY_CONFLICT",
                        sid,
                        pid,
                        f"{actor} cất/bỏ {pid} nhưng {pid} đang trên tay {p['holder']}.",
                    )
                elif p["holder"] is None and p["location"] and cur_actor_loc != p["location"]:
                    rep.err(
                        "PROP_TELEPORT",
                        sid,
                        pid,
                        f"{actor} ở '{cur_actor_loc}' không thể cất {pid} đang nằm ở '{p['location']}'.",
                    )
                    teleport_blocked += 1
                p["status"] = "disposed"
                p["holder"] = None
                actions_by_prop[pid].append(f"{actor} cất/thu dọn {pid}")

        # Kiểm định table_props & chống hộp trắng không SKU_REF
        table_props = sc.get("table_props") or []
        for tprop in table_props:
            ptxt = tprop if isinstance(tprop, str) else json.dumps(tprop, ensure_ascii=False)
            if isinstance(tprop, str) and tprop in props:
                # Tang vật nằm trên bàn trong bối cảnh hiện tại
                p = props[tprop]
                if p["status"] == "unintroduced":
                    p["status"] = "placed"
                    p["location"] = sc_setting
                    p["setting"] = sc_setting
                    p["first_seen_scene"] = p["first_seen_scene"] or sid
                elif p["setting"] and sc_setting and p["setting"] != sc_setting:
                    rep.err(
                        "PROP_TELEPORT",
                        sid,
                        tprop,
                        f"Đạo cụ {tprop} đang ở bối cảnh {p['setting']} nhưng lại xuất hiện trên bàn ở {sc_setting}.",
                    )
                    teleport_blocked += 1
                handled_props_this_scene.add(tprop)
                continue
            wb_hit = _has_explicit_white_box(ptxt)
            if wb_hit:
                rep.err(
                    "WHITE_BOX_NO_SKU",
                    sid,
                    "-",
                    f"Cảnh có '{wb_hit}' trên bàn ({ptxt!r}) mà không có SKU_REF.",
                )
                white_box_blocked += 1
            elif _looks_like_box_package(ptxt):
                rep.err(
                    "WHITE_BOX_NO_SKU",
                    sid,
                    "-",
                    f"Cảnh có vật dạng hộp/lọ/chai không SKU_REF trên bàn: {ptxt!r}.",
                )
                white_box_blocked += 1
            elif len(chars) >= 2:
                rep.err(
                    "TABLE_NOT_EMPTY",
                    sid,
                    "-",
                    f"Cảnh {len(chars)} diễn viên bắt buộc mặt bàn trống, đang có {ptxt!r}.",
                )

        if sc.get("fake_box"):
            rep.err("WHITE_BOX_NO_SKU", sid, "-", "Cờ fake_box=true — cấm hộp trắng/hộp giả không có SKU_REF.")
            white_box_blocked += 1

        # Kiểm định sc['props'] (chống dịch chuyển tức thời & chống lộ tang vật đang giấu kín)
        declared_props_list = sc.get("props")
        for pid_raw in declared_props_list or []:
            pid = str(pid_raw)
            if pid not in props:
                continue
            p = props[pid]
            if p["first_seen_scene"] is None:
                p["first_seen_scene"] = sid
            if pid not in handled_props_this_scene:
                if p["status"] == "unintroduced":
                    held_map = _extract_held_by(sc)
                    if pid in held_map:
                        h_actor = held_map[pid]
                        p["status"] = "held"
                        p["holder"] = h_actor
                        p["location"] = actor_loc.get(h_actor, sc_setting)
                        p["setting"] = sc_setting
                    elif len(chars) == 1:
                        p["status"] = "held"
                        p["holder"] = chars[0]
                        p["location"] = actor_loc.get(chars[0], sc_setting)
                        p["setting"] = sc_setting
                    else:
                        p["status"] = "placed"
                        p["location"] = sc_setting
                        p["setting"] = sc_setting
                elif p["status"] == "hidden":
                    if p["setting"] and sc_setting and p["setting"] != sc_setting:
                        rep.err(
                            "PROP_TELEPORT",
                            sid,
                            pid,
                            f"{pid} đang giấu kín ở '{p['location']}' ({p['setting']}), không thể xuất hiện tại {sc_setting}.",
                        )
                        teleport_blocked += 1
                    else:
                        rep.err(
                            "PROP_VISIBLE_WHILE_HIDDEN",
                            sid,
                            pid,
                            f"{pid} đang bị giấu kín tại '{p['location']}' nhưng vẫn liệt kê lộ trong khung hình mà không có sự kiện mở/rút/bắt.",
                        )
                elif p["status"] == "placed":
                    if p["setting"] and sc_setting and p["setting"] != sc_setting:
                        rep.err(
                            "PROP_TELEPORT",
                            sid,
                            pid,
                            f"{pid} đang đặt tại '{p['location']}' ({p['setting']}), bỗng dịch chuyển sang {sc_setting}.",
                        )
                        teleport_blocked += 1
                elif p["status"] in ("held", "exposed_in_hand", "caught"):
                    if p["holder"] and p["holder"] not in chars:
                        rep.err(
                            "PROP_TELEPORT",
                            sid,
                            pid,
                            f"{pid} đang nằm trên tay {p['holder']} nhưng cảnh chỉ có {chars}.",
                        )
                        teleport_blocked += 1

        # Kiểm định sc['held_by'] & chặn đạo cụ tự biến mất (PROP_VANISHED)
        held_map = _extract_held_by(sc)
        for pid, claimed_holder in held_map.items():
            p = props[pid]
            if claimed_holder not in chars:
                rep.err(
                    "PROP_TELEPORT",
                    sid,
                    pid,
                    f"held_by khai báo {claimed_holder} đang cầm {pid}, nhưng {claimed_holder} không có mặt trong cảnh.",
                )
                teleport_blocked += 1
            elif p["status"] == "unintroduced" and pid not in handled_props_this_scene:
                p["status"] = "held"
                p["holder"] = claimed_holder
                p["location"] = actor_loc.get(claimed_holder, sc_setting)
                p["setting"] = sc_setting
                p["first_seen_scene"] = p["first_seen_scene"] or sid
            elif p["holder"] != claimed_holder:
                if p["holder"] is not None:
                    rep.err(
                        "PROP_CUSTODY_CONFLICT",
                        sid,
                        pid,
                        f"Sổ cái ghi {p['holder']} đang cầm {pid}, nhưng held_by tự nhảy sang {claimed_holder} không qua giao nhận.",
                    )
                else:
                    rep.err(
                        "PROP_TELEPORT",
                        sid,
                        pid,
                        f"{pid} đang ở trạng thái {p['status']} tại '{p['location']}', tự nhảy lên tay {claimed_holder} không có sự kiện nhặt/rút.",
                    )
                    teleport_blocked += 1

        # Phát hiện đạo cụ đang cầm hoặc đặt lộ thiên nhưng đột ngột biến mất khỏi khung hình
        explicit_empty_hands = bool(sc.get("hands_empty")) or ("held_by" in sc and not held_map)
        explicit_props_key = "props" in sc and isinstance(declared_props_list, list)
        explicit_table_empty = "table_props" in sc and not table_props
        for pid, p in props.items():
            if p["disposable"] or pid in handled_props_this_scene:
                continue
            if p["status"] in ("held", "exposed_in_hand") and p["holder"] in chars:
                if explicit_empty_hands or (
                    explicit_props_key
                    and pid not in (declared_props_list or [])
                    and shot_size in WIDE_SHOTS | {"MS", "MLS"}
                ):
                    rep.err(
                        "PROP_VANISHED",
                        sid,
                        pid,
                        f"{pid} đang trên tay {p['holder']} từ cảnh trước nhưng đột ngột biến mất (không có hide/place/handover/recover/dispose).",
                    )
                    vanished_blocked += 1
                elif "held_by" in sc and pid not in held_map:
                    rep.err(
                        "PROP_VANISHED",
                        sid,
                        pid,
                        f"{pid} đang trên tay {p['holder']} nhưng bị rơi khỏi danh sách held_by mà không có hành động đặt/giấu/trao.",
                    )
                    vanished_blocked += 1
            elif p["status"] == "placed" and p["setting"] == sc_setting and shot_size in WIDE_SHOTS:
                # Đạo cụ đang đặt lộ thiên ngay trong bối cảnh này -> nếu cảnh Toàn khóa trống cả bàn lẫn props thì tức là tự biến mất!
                surface_is_table = any(
                    w in _norm(p["location"]) for w in ("bàn", "mặt bàn", "table")
                )
                if pid not in (declared_props_list or []) and (
                    (explicit_table_empty and explicit_props_key)
                    or (explicit_table_empty and surface_is_table)
                ):
                    rep.err(
                        "PROP_VANISHED",
                        sid,
                        pid,
                        f"{pid} đang đặt lộ thiên tại '{p['location']}' ({sc_setting}) nhưng biến mất ở cảnh Toàn tiếp theo.",
                    )
                    vanished_blocked += 1

        # Kiểm định sản phẩm lồng ghép (SKU_REF)
        product = sc.get("product")
        prod_record: dict[str, Any] | None = None
        if product is not None:
            prod_sku = str(product.get("sku_ref") or "").strip() if isinstance(product, dict) else ""
            prod_place = str(product.get("placement") or "").strip() if isinstance(product, dict) else ""
            wb_place = _has_explicit_white_box(prod_place)
            if wb_place:
                rep.err(
                    "WHITE_BOX_NO_SKU",
                    sid,
                    "PRODUCT",
                    f"Mô tả lồng ghép sản phẩm chứa '{wb_place}' — cấm hộp trắng, phải khóa ảnh thật {ep_sku or 'SP_*_CUTOUT.png'}.",
                )
                white_box_blocked += 1
            if act != 5:
                rep.err("PRODUCT_TOO_EARLY", sid, "PRODUCT", "Sản phẩm chỉ được xuất hiện ở Hồi 5 (cuối phim).")
            elif total_seconds > 0 and start_s / total_seconds < PRODUCT_TAIL_RATIO - 1e-9:
                rep.err(
                    "PRODUCT_TOO_EARLY",
                    sid,
                    "PRODUCT",
                    f"Sản phẩm xuất hiện ở {start_s / total_seconds * 100:.0f}% thời lượng, bắt buộc >= 70%.",
                )
            if not prod_sku:
                rep.err(
                    "WHITE_BOX_NO_SKU",
                    sid,
                    "PRODUCT",
                    "Cảnh sản phẩm thiếu sku_ref — dễ phát sinh hộp trắng không nhãn.",
                )
                white_box_blocked += 1
            elif not SKU_RE.match(os.path.basename(prod_sku)):
                rep.err(
                    "PRODUCT_SKU_FORMAT",
                    sid,
                    "PRODUCT",
                    f"sku_ref sản phẩm {prod_sku!r} phải có dạng SP_<TEN>_CUTOUT.png.",
                )
            elif ep_sku and os.path.basename(prod_sku) != os.path.basename(ep_sku):
                rep.err(
                    "PRODUCT_SKU_MISMATCH",
                    sid,
                    "PRODUCT",
                    f"sku_ref {prod_sku!r} không khớp SKU_REF của tập {ep_sku!r}.",
                )
            if act == 5 and prod_sku and SKU_RE.match(os.path.basename(prod_sku)):
                finale_product_ok = True
            prod_record = {
                "scene_id": sid,
                "sku_ref": prod_sku,
                "placement": prod_place,
                "timecode": f"{start_s:05.1f}s-{end_s:05.1f}s",
            }
            product_entries.append(prod_record)

        # Ghi nhận custody timeline cho từng đạo cụ xuất hiện hoặc có thay đổi trong cảnh
        states_out = {pid: _clone_prop_snapshot(p) for pid, p in props.items()}
        for pid, p in props.items():
            if actions_by_prop[pid] or states_in[pid] != states_out[pid] or pid in (declared_props_list or []):
                p["custody_timeline"].append(
                    {
                        "scene_id": sid,
                        "act": act,
                        "timecode": f"{start_s:05.1f}s-{end_s:05.1f}s",
                        "setting": sc_setting,
                        "state_in": states_in[pid],
                        "actions": actions_by_prop[pid] or [f"hiện diện ({p['status']})"],
                        "state_out": states_out[pid],
                    }
                )

        who_holds_what = {
            pid: p["holder"]
            for pid, p in props.items()
            if p["holder"] is not None
        }
        hidden_stash = {
            pid: {
                "location": p["location"],
                "setting": p["setting"],
                "hidden_by": p["hidden_by"],
                "knowers": list(p["knowers"]),
            }
            for pid, p in props.items()
            if p["status"] == "hidden"
        }
        table_status = (
            "product_showcase_sku"
            if prod_record
            else ("empty_locked" if len(chars) >= 2 and not table_props else "clear")
        )
        scene_ledger.append(
            {
                "scene_id": sid,
                "act": act,
                "timecode": f"{start_s:05.1f}s-{end_s:05.1f}s",
                "start_s": start_s,
                "end_s": end_s,
                "setting": sc_setting,
                "shot_size": shot_size,
                "characters": chars,
                "actor_locations_out": dict(actor_loc),
                "prop_states_out": states_out,
                "who_holds_what": who_holds_what,
                "hidden_stash": hidden_stash,
                "table_surface_status": table_status,
                "product_on_screen": prod_record,
                "recommended_callout_safezone_9x16": clamp_box_to_safe_zone_9x16(),
            }
        )
        prev_scene_setting = sc_setting

    if not finale_product_ok:
        rep.err("PRODUCT_MISSING_FINALE", "-", "PRODUCT", "Hồi 5 chưa có cảnh lồng ghép sản phẩm kèm SKU_REF hợp lệ.")

    # Kiểm tra kết tập: mọi tang vật bị giấu (trừ decoy) phải được thu hồi; mọi đạo cụ đang cầm/chưa khép không được biến mất cuối tập
    all_evidence_recovered = True
    for pid, p in props.items():
        if p["disposable"]:
            continue
        if p["status"] in ("hidden", "exposed_in_hand", "caught") and not p["decoy"]:
            all_evidence_recovered = False
            rep.err(
                "CAUSAL_CHAIN_INCOMPLETE",
                p["hidden_scene"] or p["first_seen_scene"] or "-",
                pid,
                f"Tang vật {pid} ({p['name']}) kết tập vẫn ở trạng thái '{p['status']}' — chưa thu hồi!",
            )
        elif p["status"] == "held" and p["category"] in ("evidence", "story_prop"):
            # Nếu đạo cụ được nhặt lên trong phim (khác recovered) mà không đặt xuống/giấu/thu hồi/cất trước hết phim -> biến mất lửng!
            if p["recovered_scene"] is None:
                rep.err(
                    "PROP_VANISHED",
                    p["first_seen_scene"] or "-",
                    pid,
                    f"Đạo cụ {pid} ({p['name']}) được {p['holder']} cầm từ {p['first_seen_scene']} nhưng hết phim không thấy đặt xuống/giấu/thu hồi/cất.",
                )
                vanished_blocked += 1

    props_master_index = {}
    for pid, p in props.items():
        props_master_index[pid] = {
            "prop_id": pid,
            "name": p["name"],
            "category": p["category"],
            "sku_ref": p["sku_ref"],
            "decoy": p["decoy"],
            "initial_state": p["initial_state"],
            "final_state": _clone_prop_snapshot(p),
            "milestones": {
                "first_seen_scene": p["first_seen_scene"],
                "hidden_scene": p["hidden_scene"],
                "hidden_location": p["hidden_location"],
                "hidden_by": p["hidden_by"],
                "discovered_scenes": p["discovered_scenes"],
                "tipped_off_scenes": p["tipped_off_scenes"],
                "caught_scene": p["caught_scene"],
                "caught_target": p["caught_target"],
                "recovered_scene": p["recovered_scene"],
                "recovered_by": p["recovered_by"],
                "recovered_at_s": p["recovered_at_s"],
            },
            "custody_timeline": p["custody_timeline"],
        }

    return {
        "schema_version": "K4_PROP_LEDGER_V19",
        "episode_id": ep.get("episode_id", ""),
        "title": ep.get("title", ""),
        "brand": resolved_brand,
        "sku_ref": ep_sku,
        "sku_ref_valid": sku_valid,
        "ok": rep.ok,
        "summary": {
            "total_scenes": len(scenes),
            "total_seconds": total_seconds,
            "tracked_props_count": len(props),
            "evidence_count": sum(1 for p in props.values() if p["category"] == "evidence"),
            "product_entries_count": len(product_entries),
            "all_evidence_recovered": all_evidence_recovered,
            "error_count": len(rep.errors),
            "warning_count": len(rep.warnings),
            "white_box_blocked_count": white_box_blocked,
            "teleport_blocked_count": teleport_blocked,
            "vanished_blocked_count": vanished_blocked,
            "avpm_bling_blocked_count": avpm_bling_blocked,
            "safezone_9x16_violation_count": safezone_violations,
        },
        "delivery_spec": delivery_spec,
        "props_master_index": props_master_index,
        "product_entries": product_entries,
        "scene_ledger": scene_ledger,
        "errors": rep.errors,
        "warnings": rep.warnings,
    }


def ledger_markdown(ledger: dict[str, Any]) -> str:
    """Xuất sổ cái đạo cụ & tang vật sang bảng Markdown trực quan."""
    s = ledger["summary"]
    d = ledger["delivery_spec"]
    lines = [
        f"# Sổ Cái Đạo Cụ & Tang Vật K4 — {ledger.get('title')} ({ledger.get('episode_id')})",
        "",
        f"- Công cụ: `k4_prop_and_evidence_tracking_ledger.py` {VERSION} — {'ĐẠT ✅' if ledger['ok'] else 'KHÔNG ĐẠT ❌'}",
        f"- Nhãn hàng: `{ledger['brand']}` | `SKU_REF`: `{ledger['sku_ref']}` | 0% Bling AVPM: `{d['avpm_zero_bling_active']}`",
        f"- Bàn giao dọc `9:16`: `{d['vertical_9x16_filename']}`",
        f"- Bàn giao ngang `16:9`: `{d['horizontal_16x9_relative_path']}`",
        f"- Tổng cảnh: `{s['total_scenes']}` ({s['total_seconds']}s) | Đạo cụ theo dõi: `{s['tracked_props_count']}` | Lỗi: `{s['error_count']}`",
        "",
    ]
    if ledger["errors"] or ledger["warnings"]:
        lines.append("## Lỗi & Cảnh Báo Vật Lý / V19")
        for e in ledger["errors"]:
            lines.append(f"- ❌ `{e['code']}` [{e['scene']} / {e['prop']}]: {e['msg']}")
        for w in ledger["warnings"]:
            lines.append(f"- ⚠️ `{w['code']}` [{w['scene']} / {w['prop']}]: {w['msg']}")
        lines.append("")

    lines += [
        "## Vòng Đời Tang Vật / Đạo Cụ",
        "",
        "| Mã | Tên đạo cụ | Giấu tại | Người giấu | Bắt quả tang | Thu hồi (ai / lúc) | Trạng thái cuối |",
        "| :-- | :-- | :-- | :-- | :-- | :-- | :-- |",
    ]
    for pid, info in ledger["props_master_index"].items():
        m = info["milestones"]
        fin = info["final_state"]
        rec = f"{m['recovered_by']} ({m['recovered_scene']} @ {m['recovered_at_s']}s)" if m["recovered_scene"] else "Chưa"
        lines.append(
            f"| `{pid}` | {info['name']} | {m['hidden_location'] or '-'} ({m['hidden_scene'] or '-'}) | "
            f"{m['hidden_by'] or '-'} | {m['caught_scene'] or '-'} ({m['caught_target'] or '-'}) | "
            f"{rec} | `{fin['status']}` (cầm: `{fin['holder'] or '-'}`) |"
        )

    lines += [
        "",
        "## Nhật Ký Theo Cảnh",
        "",
        "| Cảnh | Hồi | Thời gian | Bối cảnh | Ai đang cầm | Đang giấu ở đâu | Bàn & SKU |",
        "| :-- | :--: | :-- | :-- | :-- | :-- | :-- |",
    ]
    for sc in ledger["scene_ledger"]:
        holds = ", ".join(f"{k}←{v}" for k, v in sc["who_holds_what"].items()) or "-"
        hid = ", ".join(f"{k}@{v['location']}" for k, v in sc["hidden_stash"].items()) or "-"
        prod = sc["product_on_screen"]["sku_ref"] if sc["product_on_screen"] else sc["table_surface_status"]
        lines.append(
            f"| `{sc['scene_id']}` | {sc['act']} | {sc['timecode']} | {sc['setting']} | {holds} | {hid} | `{prod}` |"
        )
    lines.append("")
    return "\n".join(lines)


def print_human_summary(ledger: dict[str, Any]) -> None:
    s = ledger["summary"]
    print(f"=== K4 Prop & Evidence Tracking Ledger {VERSION} ===")
    print(
        f"Tập: {ledger.get('title')} ({ledger['brand']}) | {s['total_scenes']} cảnh ({s['total_seconds']}s) | "
        f"Đạo cụ: {s['tracked_props_count']} | SKU: {ledger['sku_ref']}"
    )
    print(f"Bàn giao 9:16: {ledger['delivery_spec']['vertical_9x16_filename']}")
    print(f"Bàn giao 16:9: {ledger['delivery_spec']['horizontal_16x9_relative_path']}")
    for e in ledger["errors"]:
        print(f"  [LỖI] {e['code']:<28} {e['scene']:<8} {e['prop']:<10} {e['msg']}")
    for w in ledger["warnings"]:
        print(f"  [CẢNH BÁO] {w['code']:<24} {w['scene']:<8} {w['prop']:<10} {w['msg']}")
    print("KẾT QUẢ:", "ĐẠT ✅" if ledger["ok"] else f"KHÔNG ĐẠT ❌ ({s['error_count']} lỗi)")


# --------------------------------------------------------------------------------------
# Bộ Kiểm Thử Nội Bộ (18 test cases thực tế)
# --------------------------------------------------------------------------------------
def _pos(**kw: tuple[str, str]) -> dict[str, dict[str, str]]:
    return {k: {"side": v[0], "place": v[1]} for k, v in kw.items()}


def _load_sample_episode() -> dict[str, Any]:
    skill_root = Path(__file__).resolve().parent.parent
    sample_path = skill_root / "examples" / "sample_k4_episode.json"
    if sample_path.is_file():
        return json.loads(sample_path.read_text(encoding="utf-8-sig"))
    # Fallback tối thiểu nếu tách file chạy độc lập
    P = _pos
    return {
        "title": "Cuốn sổ đỏ trong tủ bếp",
        "episode_id": "K4_EP_SAMPLE",
        "sku_ref": "SP_HTPM_SAMPLE_CUTOUT.png",
        "cast": {
            "CH-1": {"role": "Mẹ chồng"},
            "CH-2": {"role": "Nàng dâu"},
            "CH-3": {"role": "Em chồng"},
            "BO-1": {"role": "Phòng khách"},
            "BO-2": {"role": "Bếp"},
            "PR-1": {"role": "Sổ tiết kiệm bìa đỏ"},
        },
        "initial_locations": {"CH-1": "phòng khách", "CH-2": "phòng khách", "CH-3": "phòng khách"},
        "scenes": [
            {"id": "K4_S01", "act": 1, "setting": "BO-1", "shot_size": "WS", "duration_s": 4,
             "characters": ["CH-1", "CH-2", "CH-3"], "table_props": [], "events": []},
            {"id": "K4_S03", "act": 2, "setting": "BO-1", "shot_size": "MS", "duration_s": 3,
             "characters": ["CH-3"],
             "events": [{"type": "move", "actor": "CH-3", "to": "tủ bếp", "mode": "walk"}]},
            {"id": "K4_S04", "act": 2, "setting": "BO-2", "shot_size": "MLS", "duration_s": 4,
             "characters": ["CH-3"], "props": ["PR-1"],
             "events": [{"type": "hide", "actor": "CH-3", "item": "PR-1", "location": "tủ bếp"}]},
            {"id": "K4_S05", "act": 2, "setting": "BO-2", "shot_size": "MS", "duration_s": 3,
             "characters": ["CH-3", "CH-2"], "table_props": [],
             "events": [
                 {"type": "move", "actor": "CH-2", "to": "tủ bếp", "mode": "walk"},
                 {"type": "discover", "actor": "CH-2", "item": "PR-1", "method": "mép bìa đỏ lòi ra"},
                 {"type": "move", "actor": "CH-3", "to": "phòng khách", "mode": "walk"},
             ]},
            {"id": "K4_S07", "act": 3, "setting": "BO-1", "shot_size": "MCU", "duration_s": 3,
             "characters": ["CH-1", "CH-2"], "table_props": [],
             "events": [{"type": "move", "actor": "CH-2", "to": "phòng khách", "mode": "walk"}]},
            {"id": "K4_S08", "act": 3, "setting": "BO-1", "shot_size": "CU", "duration_s": 2,
             "characters": ["CH-2"],
             "events": [{"type": "tip_off", "actor": "CH-2", "to": "CH-1", "item": "PR-1"}]},
            {"id": "K4_S09", "act": 4, "setting": "BO-2", "shot_size": "MS", "duration_s": 3,
             "characters": ["CH-3"],
             "events": [{"type": "move", "actor": "CH-3", "to": "tủ bếp", "mode": "walk"}]},
            {"id": "K4_S10", "act": 4, "setting": "BO-2", "shot_size": "WS", "duration_s": 4,
             "characters": ["CH-1", "CH-2", "CH-3"], "table_props": [], "props": ["PR-1"],
             "events": [
                 {"type": "move", "actor": "CH-1", "to": "tủ bếp", "mode": "walk"},
                 {"type": "move", "actor": "CH-2", "to": "tủ bếp", "mode": "walk"},
                 {"type": "catch", "actor": "CH-1", "target": "CH-3", "item": "PR-1"},
             ]},
            {"id": "K4_S11", "act": 4, "setting": "BO-2", "shot_size": "CU", "duration_s": 2,
             "characters": ["CH-1"], "props": ["PR-1"],
             "events": [{"type": "recover", "actor": "CH-1", "item": "PR-1"}]},
            {"id": "K4_S12", "act": 5, "setting": "BO-1", "shot_size": "MS", "duration_s": 12,
             "characters": ["CH-1", "CH-2"], "table_props": [],
             "events": [
                 {"type": "move", "actor": "CH-1", "to": "phòng khách", "mode": "walk"},
                 {"type": "move", "actor": "CH-2", "to": "phòng khách", "mode": "walk"},
             ],
             "product": {"sku_ref": "SP_HTPM_SAMPLE_CUTOUT.png", "placement": "CH-2 trao hộp cho CH-1"}},
        ],
    }


def run_self_test() -> int:
    failures: list[str] = []

    def check(name: str, cond: bool, detail: str = "") -> None:
        if not cond:
            failures.append(f"{name}: {detail}")
        print(f"  {'PASS' if cond else 'FAIL'}  {name}")

    base = _load_sample_episode()

    def mut(fn):  # noqa: ANN001
        ep = copy.deepcopy(base)
        fn(ep)
        return ep

    def _sc(ep: dict[str, Any], sid: str) -> dict[str, Any]:
        return next(s for s in ep["scenes"] if s["id"] == sid)

    # TC01: Tập mẫu chuẩn K4 qua sạch 100%, ghi nhận đủ mốc giấu -> phát hiện -> chỉ điểm -> bắt -> thu hồi
    l01 = build_prop_and_evidence_ledger(base, date_yymmdd="261129")
    m01 = l01["props_master_index"]["PR-1"]["milestones"]
    check(
        "tc01_sample_k4_episode_ledger_pass",
        l01["ok"]
        and m01["hidden_scene"] == "K4_S04"
        and m01["hidden_location"] == "tủ bếp"
        and m01["caught_scene"] == "K4_S10"
        and m01["recovered_scene"] == "K4_S11"
        and m01["recovered_by"] == "CH-1"
        and m01["recovered_at_s"] == 33.0
        and l01["summary"]["all_evidence_recovered"],
        f"errors={l01['errors']}, m01={m01}",
    )

    # TC02: Đạo cụ được nhặt (pickup) ở BO-1 rồi di chuyển (move) cùng nhân vật sang BO-2 trước khi giấu -> hợp lệ
    def fn_carry(ep: dict[str, Any]) -> None:
        ep["initial_props"] = {
            "PR-1": {"status": "placed", "location": "ngăn kéo kệ tivi", "setting": "BO-1", "holder": None}
        }
        _sc(ep, "K4_S03")["events"] = [
            {"type": "move", "actor": "CH-3", "to": "ngăn kéo kệ tivi", "mode": "walk"},
            {"type": "pickup", "actor": "CH-3", "item": "PR-1"},
            {"type": "move", "actor": "CH-3", "to": "tủ bếp", "mode": "walk"},
        ]

    l02 = build_prop_and_evidence_ledger(mut(fn_carry))
    s03_state = next(s for s in l02["scene_ledger"] if s["scene_id"] == "K4_S03")["prop_states_out"]["PR-1"]
    check(
        "tc02_prop_custody_carried_across_rooms",
        l02["ok"] and s03_state["holder"] == "CH-3" and s03_state["setting"] == "BO-2",
        f"errors={l02['errors']}, s03={s03_state}",
    )

    # TC03: Giao nhận tay sang tay (handover) -> đặt xuống (place) -> cất (store)
    def fn_handover(ep: dict[str, Any]) -> None:
        ep["cast"]["PR-2"] = {"role": "Chìa khóa dự phòng"}
        _sc(ep, "K4_S01")["events"] = [
            {"type": "pickup", "actor": "CH-2", "item": "PR-2"},
            {"type": "handover", "actor": "CH-2", "to": "CH-1", "item": "PR-2"},
            {"type": "place", "actor": "CH-1", "item": "PR-2", "location": "phòng khách"},
            {"type": "store", "actor": "CH-1", "item": "PR-2"},
        ]

    l03 = build_prop_and_evidence_ledger(mut(fn_handover))
    check("tc03_prop_handover_place_store_valid", l03["ok"], f"errors={l03['errors']}")

    # TC04: Chặn lỗi đạo cụ đang cầm trên tay tự biến mất giữa 2 cảnh (PROP_VANISHED)
    def fn_vanish_hand(ep: dict[str, Any]) -> None:
        ep["cast"]["PR-2"] = {"role": "Chìa khóa nhà"}
        _sc(ep, "K4_S01")["events"] = [{"type": "pickup", "actor": "CH-2", "item": "PR-2"}]
        _sc(ep, "K4_S02")["hands_empty"] = True

    l04 = build_prop_and_evidence_ledger(mut(fn_vanish_hand))
    check(
        "tc04_block_prop_vanished_from_hand",
        any(e["code"] == "PROP_VANISHED" and e["prop"] == "PR-2" for e in l04["errors"]),
        f"errors={l04['errors']}",
    )

    # TC05: Chặn lỗi đạo cụ đặt lộ thiên trên bàn ở cảnh 1, cảnh 2 toàn cảnh trong cùng phòng lại biến mất (PROP_VANISHED)
    def fn_vanish_table(ep: dict[str, Any]) -> None:
        ep["cast"]["PR-2"] = {"role": "Phong bì"}
        _sc(ep, "K4_S01")["events"] = [
            {"type": "pickup", "actor": "CH-1", "item": "PR-2"},
            {"type": "place", "actor": "CH-1", "item": "PR-2", "location": "phòng khách"},
        ]
        _sc(ep, "K4_S06")["props"] = []  # cùng BO-1, shot WS, table_props=[], props=[] -> biến mất!

    l05 = build_prop_and_evidence_ledger(mut(fn_vanish_table))
    check(
        "tc05_block_prop_vanished_from_table",
        any(e["code"] == "PROP_VANISHED" and e["prop"] == "PR-2" for e in l05["errors"]),
        f"errors={l05['errors']}",
    )

    # TC06: Chặn lỗi đạo cụ được nhặt ở Hồi 2 nhưng hết phim biến mất luôn (chưa đặt/giấu/thu hồi/cất)
    def fn_unresolved(ep: dict[str, Any]) -> None:
        ep["cast"]["PR-2"] = {"role": "Chiếc nhẫn vàng"}
        _sc(ep, "K4_S03")["events"].insert(0, {"type": "pickup", "actor": "CH-3", "item": "PR-2"})

    l06 = build_prop_and_evidence_ledger(mut(fn_unresolved))
    check(
        "tc06_block_prop_unresolved_at_episode_end",
        any(e["code"] == "PROP_VANISHED" and e["prop"] == "PR-2" for e in l06["errors"]),
        f"errors={l06['errors']}",
    )

    # TC07: Chặn lỗi dịch chuyển tức thời: PR-1 đang đặt ở BO-1, CH-3 đi tay không sang BO-2 rồi tự nhiên giấu PR-1 (PROP_TELEPORT)
    def fn_teleport_hide(ep: dict[str, Any]) -> None:
        ep["initial_props"] = {
            "PR-1": {"status": "placed", "location": "ngăn kéo kệ tivi", "setting": "BO-1", "holder": None}
        }

    l07 = build_prop_and_evidence_ledger(mut(fn_teleport_hide))
    check(
        "tc07_block_prop_teleport_across_rooms",
        any(e["code"] == "PROP_TELEPORT" and e["scene"] == "K4_S04" for e in l07["errors"]),
        f"errors={l07['errors']}",
    )

    # TC08: Chặn lỗi tang vật đang giấu ở tủ bếp (BO-2) bỗng hiện ra ở phòng khách (BO-1) (PROP_TELEPORT)
    l08 = build_prop_and_evidence_ledger(
        mut(lambda ep: _sc(ep, "K4_S06").__setitem__("props", ["PR-1"]))
    )
    check(
        "tc08_block_hidden_prop_teleports_to_other_room",
        any(e["code"] == "PROP_TELEPORT" and e["scene"] == "K4_S06" for e in l08["errors"]),
        f"errors={l08['errors']}",
    )

    # TC09: Chặn lỗi xung đột cầm nắm: CH-3 đang cầm PR-2 nhưng CH-2 tự ý giấu/đặt không qua giao nhận (PROP_CUSTODY_CONFLICT)
    def fn_conflict(ep: dict[str, Any]) -> None:
        ep["cast"]["PR-2"] = {"role": "Chìa khóa"}
        _sc(ep, "K4_S03")["events"].insert(0, {"type": "pickup", "actor": "CH-3", "item": "PR-2"})
        _sc(ep, "K4_S05")["events"].append({"type": "place", "actor": "CH-2", "item": "PR-2", "location": "tủ bếp"})

    l09 = build_prop_and_evidence_ledger(mut(fn_conflict))
    check(
        "tc09_block_prop_custody_conflict",
        any(e["code"] == "PROP_CUSTODY_CONFLICT" and e["prop"] == "PR-2" for e in l09["errors"]),
        f"errors={l09['errors']}",
    )

    # TC10: Chặn lỗi tang vật đang giấu kín trong tủ bếp nhưng cảnh bếp kế tiếp lại lộ ra khung hình không có hành động mở/bắt
    def fn_visible_hidden(ep: dict[str, Any]) -> None:
        _sc(ep, "K4_S09")["props"] = ["PR-1"]  # K4_S09 chỉ có move CH-3 -> tủ bếp, chưa unhide/catch

    l10 = build_prop_and_evidence_ledger(mut(fn_visible_hidden))
    check(
        "tc10_block_prop_visible_while_hidden",
        any(e["code"] == "PROP_VISIBLE_WHILE_HIDDEN" and e["scene"] == "K4_S09" for e in l10["errors"]),
        f"errors={l10['errors']}",
    )

    # TC11: Chặn lỗi xuất hiện hộp trắng / hộp giả trên bàn không có SKU_REF (WHITE_BOX_NO_SKU)
    l11 = build_prop_and_evidence_ledger(
        mut(lambda ep: _sc(ep, "K4_S01").__setitem__("table_props", ["hộp trắng"]))
    )
    check(
        "tc11_block_white_box_on_table",
        any(e["code"] == "WHITE_BOX_NO_SKU" and e["scene"] == "K4_S01" for e in l11["errors"]),
        f"errors={l11['errors']}",
    )

    # TC12: Chặn lỗi hộp trắng trong mô tả sản phẩm hoặc đạo cụ hộp thuốc không gắn SKU_REF (WHITE_BOX_NO_SKU)
    def fn_white_box_prod(ep: dict[str, Any]) -> None:
        _sc(ep, "K4_S12")["product"] = {"sku_ref": "", "placement": "CH-2 cầm hộp trắng không nhãn đưa cho mẹ"}

    l12 = build_prop_and_evidence_ledger(mut(fn_white_box_prod))
    check(
        "tc12_block_white_box_missing_sku_in_product",
        any(e["code"] == "WHITE_BOX_NO_SKU" and e["scene"] == "K4_S12" for e in l12["errors"]),
        f"errors={l12['errors']}",
    )

    # TC13: Chặn lỗi sai định dạng hoặc sai mã SKU_REF
    l13a = build_prop_and_evidence_ledger(
        mut(lambda ep: _sc(ep, "K4_S12")["product"].__setitem__("sku_ref", "hop_thuoc_gia.png"))
    )
    l13b = build_prop_and_evidence_ledger(
        mut(lambda ep: _sc(ep, "K4_S12")["product"].__setitem__("sku_ref", "SP_KHAC_CUTOUT.png"))
    )
    check(
        "tc13_block_sku_format_and_mismatch",
        any(e["code"] == "PRODUCT_SKU_FORMAT" for e in l13a["errors"])
        and any(e["code"] == "PRODUCT_SKU_MISMATCH" for e in l13b["errors"]),
        f"a={l13a['errors']}, b={l13b['errors']}",
    )

    # TC14: Chặn lỗi sản phẩm xuất hiện sớm trước Hồi 5 hoặc trước mốc 70% thời lượng
    def fn_early_prod(ep: dict[str, Any]) -> None:
        _sc(ep, "K4_S06")["product"] = {"sku_ref": "SP_HTPM_SAMPLE_CUTOUT.png", "placement": "đặt trên bàn"}

    l14 = build_prop_and_evidence_ledger(mut(fn_early_prod))
    check(
        "tc14_block_product_before_act5_70pct",
        any(e["code"] == "PRODUCT_TOO_EARLY" and e["scene"] == "K4_S06" for e in l14["errors"]),
        f"errors={l14['errors']}",
    )

    # TC15: Kiểm định quy chuẩn 0% Bling cho An Vượng Pharma (AVPM)
    def fn_avpm_bling(ep: dict[str, Any]) -> None:
        ep["brand"] = "AVPM"
        ep["sku_ref"] = "SP_AVPM_DIEU_KINH_CUTOUT.png"
        _sc(ep, "K4_S12")["product"]["sku_ref"] = "SP_AVPM_DIEU_KINH_CUTOUT.png"
        _sc(ep, "K4_S12")["effects"] = ["3D Gold Glitter Bling Text"]

    l15_bad = build_prop_and_evidence_ledger(mut(fn_avpm_bling))
    def fn_avpm_clean(ep: dict[str, Any]) -> None:
        ep["brand"] = "AVPM"
        ep["sku_ref"] = "SP_AVPM_DIEU_KINH_CUTOUT.png"
        _sc(ep, "K4_S12")["product"]["sku_ref"] = "SP_AVPM_DIEU_KINH_CUTOUT.png"

    l15_ok = build_prop_and_evidence_ledger(mut(fn_avpm_clean))
    check(
        "tc15_avpm_zero_bling_enforced",
        any(e["code"] == "AVPM_BLING_FORBIDDEN" for e in l15_bad["errors"]) and l15_ok["ok"],
        f"bad={l15_bad['errors']}, ok={l15_ok['errors']}",
    )

    # TC16: Kiểm định 5 Vùng Đen Cấm 9:16 (X=54..884, Y=250..1545)
    def fn_safezone_bad(ep: dict[str, Any]) -> None:
        _sc(ep, "K4_S01")["overlays"] = [
            {"x": 20, "y": 100, "width": 920, "height": 120},      # chạm trái + đỉnh
            {"x": 600, "y": 1460, "width": 360, "height": 140},    # chạm đáy + cột nút phải dưới
        ]

    def fn_safezone_ok(ep: dict[str, Any]) -> None:
        _sc(ep, "K4_S01")["overlays"] = [clamp_box_to_safe_zone_9x16(80, 1340, 760, 140)]

    l16_bad = build_prop_and_evidence_ledger(mut(fn_safezone_bad))
    l16_ok = build_prop_and_evidence_ledger(mut(fn_safezone_ok))
    bad_codes16 = {e["code"] for e in l16_bad["errors"]}
    check(
        "tc16_9x16_5_blackout_safezone_enforced",
        {
            "SAFEZONE_9X16_LEFT_MARGIN",
            "SAFEZONE_9X16_TOP_BLACKOUT",
            "SAFEZONE_9X16_BOTTOM_BLACKOUT",
            "SAFEZONE_9X16_RIGHT_BUTTON_COL",
        }.issubset(bad_codes16)
        and l16_ok["ok"],
        f"bad_codes={bad_codes16}, ok={l16_ok['errors']}",
    )

    # TC17: Kiểm định chuẩn tên bàn giao <YYMMDD> <Thương hiệu> <tên tiếng Việt> final.mp4 & Ngang\
    def fn_delivery_bad(ep: dict[str, Any]) -> None:
        ep["delivery_files"] = {
            "vertical_9x16": "HTPM_CUON_SO_DO_FINAL.mp4",
            "horizontal_16x9": "261129 HTPM Cuốn sổ đỏ trong tủ bếp final.mp4",
        }

    def fn_delivery_ok(ep: dict[str, Any]) -> None:
        ep["delivery_files"] = {
            "vertical_9x16": "261129 HTPM Cuốn sổ đỏ trong tủ bếp final.mp4",
            "horizontal_16x9": "Ngang\\261129 HTPM Cuốn sổ đỏ trong tủ bếp final.mp4",
        }

    l17_bad = build_prop_and_evidence_ledger(mut(fn_delivery_bad))
    l17_ok = build_prop_and_evidence_ledger(mut(fn_delivery_ok))
    bad_codes17 = {e["code"] for e in l17_bad["errors"]}
    check(
        "tc17_delivery_naming_yymmdd_and_ngang_folder",
        {"DELIVERY_NAMING_INVALID", "HORIZONTAL_DIR_INVALID"}.issubset(bad_codes17)
        and l17_ok["ok"]
        and l17_ok["delivery_spec"]["horizontal_16x9_relative_path"].startswith("Ngang\\"),
        f"bad_codes={bad_codes17}, ok={l17_ok['errors']}",
    )

    # TC18: Kiểm định CLI đầu cuối (--episode-json, --out-ledger-json, --out-markdown)
    with tempfile.TemporaryDirectory() as tmpdir:
        in_json = os.path.join(tmpdir, "ep.json")
        out_json = os.path.join(tmpdir, "ledger.json")
        out_md = os.path.join(tmpdir, "ledger.md")
        with open(in_json, "w", encoding="utf-8") as fh:
            json.dump(base, fh, ensure_ascii=False, indent=2)
        with contextlib.redirect_stdout(io.StringIO()):
            rc = main([
                "--episode-json", in_json,
                "--out-ledger-json", out_json,
                "--out-markdown", out_md,
                "--date-yymmdd", "261129",
            ])
        loaded = json.loads(Path(out_json).read_text(encoding="utf-8"))
        md_text = Path(out_md).read_text(encoding="utf-8")
        check(
            "tc18_cli_end_to_end_json_and_markdown",
            rc == 0
            and loaded["ok"]
            and loaded["schema_version"] == "K4_PROP_LEDGER_V19"
            and "custody_timeline" in loaded["props_master_index"]["PR-1"]
            and "261129 HTPM Cuốn sổ đỏ trong tủ bếp final.mp4" in md_text,
            f"rc={rc}",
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
            "K4 Prop & Evidence Tracking Ledger (V19) — Sổ cái theo dõi vị trí vật lý "
            "của mọi đạo cụ/tang vật qua từng cảnh, chống biến mất/dịch chuyển tức thời "
            "và chặn hộp trắng không SKU_REF."
        )
    )
    ap.add_argument("--episode-json", help="Đường dẫn tệp JSON tập phim K4 đầu vào")
    ap.add_argument("--out-ledger-json", help="Đường dẫn xuất sổ cái đạo cụ dạng JSON")
    ap.add_argument("--out-markdown", help="Đường dẫn tùy chọn xuất báo cáo sổ cái dạng Markdown")
    ap.add_argument("--brand", help="Ghi đè mã thương hiệu (HTPM, AVPM, VH-TT...)")
    ap.add_argument("--date-yymmdd", help="Ngày bàn giao YYMMDD (vd: 261129)")
    ap.add_argument("--json-report", action="store_true", help="In toàn bộ sổ cái JSON ra stdout")
    ap.add_argument("--strict", action="store_true", help="Trả về exit 1 nếu có bất kỳ cảnh báo nào")
    ap.add_argument(
        "--self-test",
        action="store_true",
        help="Chạy bộ kiểm thử nội bộ (18 ca kiểm chứng thực tế), in SELF_TEST_OK",
    )
    args = ap.parse_args(argv)

    if args.self_test:
        return run_self_test()

    if not args.episode_json:
        ap.error("cần truyền --episode-json (hoặc --self-test)")

    with open(args.episode_json, "r", encoding="utf-8-sig") as fh:
        ep = json.load(fh)

    ledger = build_prop_and_evidence_ledger(
        ep,
        brand=args.brand,
        date_yymmdd=args.date_yymmdd,
    )

    if args.out_ledger_json:
        out_dir = os.path.dirname(os.path.abspath(args.out_ledger_json))
        if out_dir:
            os.makedirs(out_dir, exist_ok=True)
        with open(args.out_ledger_json, "w", encoding="utf-8") as fh:
            json.dump(ledger, fh, ensure_ascii=False, indent=2)

    if args.out_markdown:
        md_dir = os.path.dirname(os.path.abspath(args.out_markdown))
        if md_dir:
            os.makedirs(md_dir, exist_ok=True)
        with open(args.out_markdown, "w", encoding="utf-8") as fh:
            fh.write(ledger_markdown(ledger))

    if args.json_report:
        print(json.dumps(ledger, ensure_ascii=False, indent=2))
    else:
        print_human_summary(ledger)
        if args.out_ledger_json:
            print(f"Đã xuất sổ cái đạo cụ V19: {args.out_ledger_json}")
        if args.out_markdown:
            print(f"Đã xuất báo cáo Markdown: {args.out_markdown}")

    if not ledger["ok"]:
        return 1
    if args.strict and ledger["warnings"]:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
