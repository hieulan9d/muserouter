#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Two-Shot, Over-the-Shoulder (OTS) & Eyeline Geometry Calculator — V19.

Công cụ tính toán hình học trục máy 180°, góc quay Qua Vai (OTS_A_to_B /
OTS_B_to_A), hướng ánh mắt (eyeline vector trái/phải khung hình & góc ngước/cúi),
và kiểm soát tỷ lệ 25%–35% cảnh Toàn (WS/MLS) cho kịch bản đối thoại phim AI
trên Google Flow.

Tích hợp đầy đủ chuẩn Studio V19:
  - Tính tọa độ máy 2D chính xác cho bản Dọc 9:16 (1080x1920) và bản Ngang 16:9
    (1920x1080, lưu tách thư mục Ngang\\), tính độ nghiêng dọc theo chênh lệch
    chiều cao tầm mắt (ngồi vs đứng) và kiểm tra rắc-co trục 180° / eyeline match.
  - Hỗ trợ cả 2 đầu vào: danh sách lượt thoại thô (`turns` — tự lên sơ đồ
    WS/MLS + OTS xen kẽ đúng 25%–35%) hoặc storyboard cảnh có sẵn (`shots`/`scenes`).
  - Tự động khóa mặt bàn trống (`KHÓA CHỐNG HỘP GIẢ`) khi thiếu ảnh thật
    `SKU_REF` / `SP_*_CUTOUT.png`, từ chối ảnh giả (`box.png`, `PR-1`), khử trùng
    tối đa 3 `@[node:...]` Thành phần (`videoMode: "reference"`).
  - Khóa `0% Bling` cho `AVPM`, kiểm định 5 Vùng Đen Cấm `9:16`
    (`X=54..884, Y=250..1545`) và chuẩn tên xuất bản
    `<YYMMDD> <Thương hiệu> <tên tiếng Việt> final.mp4` + `Ngang\\`.

Ví dụ:
  python -X utf8 two_shot_over_shoulder_eyeline_calculator.py --self-test
  python -X utf8 two_shot_over_shoulder_eyeline_calculator.py ^
      --dialogue-blocking-json blocking.json ^
      --out-prompts-json prompts_ots_out.json
"""

from __future__ import annotations

import argparse
import copy
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import dataclass, field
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
# 1. HẰNG SỐ & QUY CHUẨN ĐIỆN ẢNH / STUDIO V19
# ═══════════════════════════════════════════════════════════════════════

TOOL_NAME = "two_shot_over_shoulder_eyeline_calculator"
TOOL_VERSION = "V19"

VALID_BRANDS = ("K4", "HTPM", "AVPM", "GENERAL")
SHOT_SIZES = {"EWS", "WS", "MLS", "MS", "MCU", "CU", "ECU"}
WIDE_SHOT_SIZES = {"WS", "MLS"}
WS_MLS_MIN_RATIO = 0.25
WS_MLS_MAX_RATIO = 0.35
WS_MLS_TARGET_RATIO = 0.30

MAX_INGREDIENTS = 3
MIN_SECONDS = 1
MAX_SECONDS = 15
SYLLABLES_PER_SECOND = 3.8

# Cảm biến Full-Frame 35mm tương đương để tính HFOV riêng cho 16:9 và 9:16
SENSOR_WIDTH_16X9_MM = 36.0
SENSOR_WIDTH_9X16_MM = 20.25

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

POSTURE_EYE_HEIGHT_M = {
    "sitting": 1.15,
    "seated": 1.15,
    "ngồi": 1.15,
    "kneeling": 0.95,
    "quỳ": 0.95,
    "standing": 1.56,
    "đứng": 1.56,
}

SCREEN_SIDE_VI = {
    "left": "bên trái khung hình",
    "center": "giữa khung hình",
    "right": "bên phải khung hình",
    "offscreen": "ngoài khung hình",
}

EYELINE_DIR_VI = {
    "left": "hướng sang TRÁI khung hình",
    "right": "hướng sang PHẢI khung hình",
    "center": "nhìn thẳng ống kính",
    "offscreen": "ngoài trục khung hình",
}

DEFAULT_CHAR_NAMES = {
    "CH-1": "Nhân vật A",
    "CH-2": "Nhân vật B",
    "CH-MC": "Mẹ chồng",
    "CH-CD": "Con dâu",
    "CH-CTH": "Chủ tịch Hằng",
    "CH-CH": "Chị Hằng",
    "CH-CB": "Cụ Bố",
    "CH-BC": "Bố chồng",
    "CH-EC": "Em chồng",
    "CH-CU": "Cô Út",
    "CH-CTR": "Con trai trưởng",
}


# ═══════════════════════════════════════════════════════════════════════
# 2. TIỆN ÍCH CHUẨN HÓA & ĐỌC/GHI JSON AN TOÀN
# ═══════════════════════════════════════════════════════════════════════


def nfc(value: object) -> str:
    """Chuẩn hóa chuỗi về Unicode NFC gọn khoảng trắng."""
    return normalize("NFC", value.strip()) if isinstance(value, str) else ""


def comparable(value: object) -> str:
    """Chuẩn hóa chuỗi để so sánh không phân biệt hoa/thường."""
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
    """Tính số giây tối ưu `[1..15]` dựa trên âm tiết tiếng Việt + hành động."""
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
# 3. CẤU TRÚC NHÂN VẬT & HÌNH HỌC TRỤC MÁY 180° / OTS / EYELINE
# ═══════════════════════════════════════════════════════════════════════


@dataclass
class CharacterBlocking:
    """Trạng thái không gian 2D + chiều cao mắt của một nhân vật đối thoại."""

    code: str
    name: str
    x: float
    y: float
    posture: str = "standing"
    eye_height_m: float = 1.56

    def pos(self) -> tuple[float, float]:
        return (self.x, self.y)


def _vec_sub(a: tuple[float, float], b: tuple[float, float]) -> tuple[float, float]:
    return (a[0] - b[0], a[1] - b[1])


def _vec_add(a: tuple[float, float], b: tuple[float, float]) -> tuple[float, float]:
    return (a[0] + b[0], a[1] + b[1])


def _vec_scale(v: tuple[float, float], s: float) -> tuple[float, float]:
    return (v[0] * s, v[1] * s)


def _vec_dot(a: tuple[float, float], b: tuple[float, float]) -> float:
    return a[0] * b[0] + a[1] * b[1]


def _vec_cross(a: tuple[float, float], b: tuple[float, float]) -> float:
    return a[0] * b[1] - a[1] * b[0]


def _vec_len(v: tuple[float, float]) -> float:
    return math.hypot(v[0], v[1])


def _vec_norm(v: tuple[float, float]) -> tuple[float, float]:
    length = _vec_len(v)
    if length < 1e-9:
        return (1.0, 0.0)
    return (v[0] / length, v[1] / length)


def _tan_half_hfov(focal_mm: float, sensor_width_mm: float) -> float:
    return (sensor_width_mm / 2.0) / max(12.0, focal_mm)


def _project_point_screen_x(
    point: tuple[float, float],
    camera_pos: tuple[float, float],
    target: tuple[float, float],
    focal_mm: float,
    sensor_width_mm: float,
) -> tuple[float, float]:
    """Chiếu tọa độ 2D mặt bằng lên trục ngang màn hình `[0..1]`, trả về `(x_norm, depth_z)`."""
    fwd = _vec_norm(_vec_sub(target, camera_pos))
    right = (fwd[1], -fwd[0])
    rel = _vec_sub(point, camera_pos)
    depth_z = _vec_dot(rel, fwd)
    lat_x = _vec_dot(rel, right)
    if depth_z <= 0.05:
        return (-99.0 if lat_x < 0 else 99.0, round(depth_z, 3))
    half_span = depth_z * _tan_half_hfov(focal_mm, sensor_width_mm)
    x_norm = 0.5 + (lat_x / (2.0 * half_span))
    return (round(x_norm, 4), round(depth_z, 3))


def compute_line_of_action(
    char_a: CharacterBlocking,
    char_b: CharacterBlocking,
) -> dict[str, Any]:
    """Tính trục hành động 180° từ nhân vật A sang B trên mặt bằng 2D."""
    delta = _vec_sub(char_b.pos(), char_a.pos())
    dist = _vec_len(delta)
    degenerate = dist < 0.2
    if degenerate:
        u = (1.0, 0.0)
        dist = 2.0
    else:
        u = (delta[0] / dist, delta[1] / dist)
    # Bên A: n_A = (u_y, -u_x) -> khi máy đứng phía n_A, A ở bên TRÁI, B ở bên PHẢI.
    n_a = (u[1], -u[0])
    n_b = (-u[1], u[0])
    axis_deg = round(math.degrees(math.atan2(u[1], u[0])), 2)
    return {
        "char_a": char_a.code,
        "char_b": char_b.code,
        "pos_a": [round(char_a.x, 3), round(char_a.y, 3)],
        "pos_b": [round(char_b.x, 3), round(char_b.y, 3)],
        "distance_m": round(dist, 3),
        "axis_unit": [round(u[0], 4), round(u[1], 4)],
        "axis_angle_deg": axis_deg,
        "normal_side_a": [round(n_a[0], 4), round(n_a[1], 4)],
        "normal_side_b": [round(n_b[0], 4), round(n_b[1], 4)],
        "degenerate_distance": degenerate,
    }


def classify_camera_axis_side(
    camera_pos: tuple[float, float],
    char_a: CharacterBlocking,
    char_b: CharacterBlocking,
    eps: float = 0.08,
) -> tuple[str, float]:
    """Xác định vị trí máy thuộc phía trục `A`, `B` hay `ON_AXIS` dựa trên tích có hướng."""
    u = _vec_norm(_vec_sub(char_b.pos(), char_a.pos()))
    cross_val = _vec_cross(u, _vec_sub(camera_pos, char_a.pos()))
    if cross_val < -eps:
        return "A", round(cross_val, 4)
    if cross_val > eps:
        return "B", round(cross_val, 4)
    return "ON_AXIS", round(cross_val, 4)


def _solve_two_shot_camera(
    char_a: CharacterBlocking,
    char_b: CharacterBlocking,
    axis_info: dict[str, Any],
    camera_axis: str,
    shot_size: str,
    sensor_width_mm: float,
) -> dict[str, Any]:
    """Tính tọa độ máy cho cảnh Toàn/Trung rộng (WS / MLS / MS / TWO_SHOT)."""
    u = tuple(axis_info["axis_unit"])
    dist = float(axis_info["distance_m"])
    n_cam = tuple(axis_info["normal_side_a"] if camera_axis == "A" else axis_info["normal_side_b"])
    mid = (
        (char_a.x + char_b.x) / 2.0,
        (char_a.y + char_b.y) / 2.0,
    )

    if shot_size in {"EWS", "WS"}:
        focal_mm = 35.0 if sensor_width_mm > 25.0 else 28.0
        fill_fraction = 0.50 if sensor_width_mm > 25.0 else 0.58
    elif shot_size == "MLS":
        focal_mm = 40.0 if sensor_width_mm > 25.0 else 32.0
        fill_fraction = 0.62 if sensor_width_mm > 25.0 else 0.66
    else:
        focal_mm = 50.0 if sensor_width_mm > 25.0 else 35.0
        fill_fraction = 0.72 if sensor_width_mm > 25.0 else 0.74

    tan_half = _tan_half_hfov(focal_mm, sensor_width_mm)
    cam_dist = max(1.9, (dist / 2.0) / max(0.20, fill_fraction * tan_half))
    cam_pos = _vec_add(mid, _vec_scale(n_cam, cam_dist))
    target = mid

    x_a, z_a = _project_point_screen_x(char_a.pos(), cam_pos, target, focal_mm, sensor_width_mm)
    x_b, z_b = _project_point_screen_x(char_b.pos(), cam_pos, target, focal_mm, sensor_width_mm)

    fwd = _vec_norm(_vec_sub(target, cam_pos))
    yaw_deg = round(math.degrees(math.atan2(fwd[1], fwd[0])), 2)
    avg_eye = (char_a.eye_height_m + char_b.eye_height_m) / 2.0
    pitch_deg = round(math.degrees(math.atan2(0.0, cam_dist)), 2)

    return {
        "camera_pos": [round(cam_pos[0], 3), round(cam_pos[1], 3)],
        "target_pos": [round(target[0], 3), round(target[1], 3)],
        "camera_height_m": round(avg_eye, 2),
        "focal_mm": focal_mm,
        "distance_m": round(cam_dist, 3),
        "yaw_deg": yaw_deg,
        "pitch_deg": pitch_deg,
        "x_norm_a": x_a,
        "x_norm_b": x_b,
        "depth_a_m": z_a,
        "depth_b_m": z_b,
        "axis_unit": list(u),
    }


def _solve_ots_camera(
    fg_char: CharacterBlocking,
    subj_char: CharacterBlocking,
    axis_info: dict[str, Any],
    camera_axis: str,
    shot_size: str,
    sensor_width_mm: float,
    explicit_camera_pos: tuple[float, float] | None = None,
) -> dict[str, Any]:
    """Tính vị trí máy Qua Vai (`OTS_A_to_B` / `OTS_B_to_A`) bảo đảm 180° & rule-of-thirds."""
    n_cam = tuple(axis_info["normal_side_a"] if camera_axis == "A" else axis_info["normal_side_b"])
    w = _vec_norm(_vec_sub(subj_char.pos(), fg_char.pos()))
    dist = max(0.8, _vec_len(_vec_sub(subj_char.pos(), fg_char.pos())))

    # Xác định bên màn hình của nhân vật tiền cảnh và chủ thể theo trục 180°
    cam_right_axis = tuple(axis_info["axis_unit"]) if camera_axis == "A" else tuple(_vec_scale(tuple(axis_info["axis_unit"]), -1.0))
    fg_is_left = _vec_dot(w, cam_right_axis) > 0
    target_fg_x = 0.14 if fg_is_left else 0.86
    target_subj_x = 0.64 if fg_is_left else 0.36
    # Với khung dọc 9:16, giữ chủ thể gọn bên trong vùng tránh cột nút phải (<= 0.72)
    if sensor_width_mm < 25.0:
        target_fg_x = 0.14 if fg_is_left else 0.82
        target_subj_x = 0.61 if fg_is_left else 0.39

    is_tight = shot_size in {"CU", "ECU"}
    if sensor_width_mm > 25.0:
        focal_mm = 75.0 if is_tight else 50.0
    else:
        focal_mm = 50.0 if is_tight else 35.0

    best: tuple[float, tuple[float, float], tuple[float, float], float, float] | None = None
    if explicit_camera_pos is not None:
        cam_pos = explicit_camera_pos
        for step in range(45):
            lam = 0.55 + 0.43 * (step / 44.0)
            target = _vec_add(fg_char.pos(), _vec_scale(_vec_sub(subj_char.pos(), fg_char.pos()), lam))
            xfg, zfg = _project_point_screen_x(fg_char.pos(), cam_pos, target, focal_mm, sensor_width_mm)
            xs, zs = _project_point_screen_x(subj_char.pos(), cam_pos, target, focal_mm, sensor_width_mm)
            if zfg <= 0.35 or zs <= 0.5:
                continue
            cost = abs(xs - target_subj_x) * 1.4 + abs(xfg - target_fg_x)
            if best is None or cost < best[0]:
                best = (cost, cam_pos, target, xfg, xs)
    else:
        d_back_base = max(0.65, min(1.10, 0.42 * dist))
        side_candidates = [0.32, 0.40, 0.48, 0.56, 0.65, 0.75]
        back_candidates = [d_back_base * 0.85, d_back_base, d_back_base * 1.15]
        for d_back in back_candidates:
            for d_side in side_candidates:
                cam_pos = _vec_add(
                    _vec_sub(fg_char.pos(), _vec_scale(w, d_back)),
                    _vec_scale(n_cam, d_side),
                )
                for step in range(36):
                    lam = 0.55 + 0.42 * (step / 35.0)
                    target = _vec_add(fg_char.pos(), _vec_scale(_vec_sub(subj_char.pos(), fg_char.pos()), lam))
                    xfg, zfg = _project_point_screen_x(fg_char.pos(), cam_pos, target, focal_mm, sensor_width_mm)
                    xs, zs = _project_point_screen_x(subj_char.pos(), cam_pos, target, focal_mm, sensor_width_mm)
                    if zfg < 0.55 or zs < 1.0:
                        continue
                    if not (0.04 <= xfg <= 0.96 and 0.25 <= xs <= 0.75):
                        continue
                    cost = abs(xs - target_subj_x) * 1.5 + abs(xfg - target_fg_x)
                    if best is None or cost < best[0]:
                        best = (cost, cam_pos, target, xfg, xs)

    if best is None:
        cam_pos = explicit_camera_pos or _vec_add(
            _vec_sub(fg_char.pos(), _vec_scale(w, 0.85)),
            _vec_scale(n_cam, 0.50),
        )
        target = _vec_add(fg_char.pos(), _vec_scale(_vec_sub(subj_char.pos(), fg_char.pos()), 0.75))
        xfg, _ = _project_point_screen_x(fg_char.pos(), cam_pos, target, focal_mm, sensor_width_mm)
        xs, _ = _project_point_screen_x(subj_char.pos(), cam_pos, target, focal_mm, sensor_width_mm)
    else:
        _, cam_pos, target, xfg, xs = best

    fwd = _vec_norm(_vec_sub(target, cam_pos))
    yaw_deg = round(math.degrees(math.atan2(fwd[1], fwd[0])), 2)
    cam_to_subj_dist = max(0.5, _vec_len(_vec_sub(subj_char.pos(), cam_pos)))
    # Chiều cao máy đặt ngang tầm mắt chủ thể (hoặc hơi ngang vai tiền cảnh)
    cam_height = round(0.35 * fg_char.eye_height_m + 0.65 * subj_char.eye_height_m, 2)
    eye_delta_m = fg_char.eye_height_m - subj_char.eye_height_m
    pitch_deg = round(math.degrees(math.atan2(subj_char.eye_height_m - cam_height, cam_to_subj_dist)), 2)

    return {
        "camera_pos": [round(cam_pos[0], 3), round(cam_pos[1], 3)],
        "target_pos": [round(target[0], 3), round(target[1], 3)],
        "camera_height_m": cam_height,
        "focal_mm": focal_mm,
        "distance_to_subject_m": round(cam_to_subj_dist, 3),
        "yaw_deg": yaw_deg,
        "pitch_deg": pitch_deg,
        "fg_x_norm": xfg,
        "subject_x_norm": xs,
        "fg_screen_side": "left" if fg_is_left else "right",
        "subject_screen_side": "right" if fg_is_left else "left",
        "subject_vertical_gaze_delta_m": round(eye_delta_m, 3),
    }


def _solve_single_camera(
    fg_other: CharacterBlocking,
    subj_char: CharacterBlocking,
    axis_info: dict[str, Any],
    camera_axis: str,
    shot_size: str,
    sensor_width_mm: float,
    explicit_camera_pos: tuple[float, float] | None = None,
) -> dict[str, Any]:
    """Tính máy cho cảnh Single sạch (`MCU`/`CU`/`ECU`) giữ nguyên hướng nhìn như OTS tương ứng."""
    n_cam = tuple(axis_info["normal_side_a"] if camera_axis == "A" else axis_info["normal_side_b"])
    w = _vec_norm(_vec_sub(subj_char.pos(), fg_other.pos()))
    cam_right_axis = tuple(axis_info["axis_unit"]) if camera_axis == "A" else tuple(_vec_scale(tuple(axis_info["axis_unit"]), -1.0))
    other_is_left = _vec_dot(w, cam_right_axis) > 0

    focal_mm = {"MCU": 50.0, "CU": 75.0, "ECU": 100.0}.get(shot_size, 65.0)
    if sensor_width_mm < 25.0:
        focal_mm = max(35.0, focal_mm * 0.72)

    cam_dist = {"MCU": 1.65, "CU": 1.25, "ECU": 0.90}.get(shot_size, 1.35)
    # Đặt máy gần đường hướng nhìn từ phía người đối diện + lệch sang camera_axis để giữ đúng góc nhìn off-axis ~14°
    view_dir = _vec_norm(_vec_add(_vec_scale(w, 0.94), _vec_scale(_vec_scale(n_cam, -1.0), 0.34)))
    cam_pos = explicit_camera_pos or _vec_sub(subj_char.pos(), _vec_scale(view_dir, cam_dist))
    # Nhích target rất nhẹ về phía người nghe để tạo look-room tự nhiên
    look_room_shift = -0.14 if other_is_left else 0.14
    fwd_approx = _vec_norm(_vec_sub(subj_char.pos(), cam_pos))
    right_approx = (fwd_approx[1], -fwd_approx[0])
    target = _vec_add(subj_char.pos(), _vec_scale(right_approx, look_room_shift))

    xs, zs = _project_point_screen_x(subj_char.pos(), cam_pos, target, focal_mm, sensor_width_mm)
    yaw_deg = round(math.degrees(math.atan2(fwd_approx[1], fwd_approx[0])), 2)
    pitch_deg = round(math.degrees(math.atan2(subj_char.eye_height_m - fg_other.eye_height_m, max(0.5, zs))), 2)

    return {
        "camera_pos": [round(cam_pos[0], 3), round(cam_pos[1], 3)],
        "target_pos": [round(target[0], 3), round(target[1], 3)],
        "camera_height_m": round(subj_char.eye_height_m, 2),
        "focal_mm": round(focal_mm, 1),
        "distance_to_subject_m": round(zs, 3),
        "yaw_deg": yaw_deg,
        "pitch_deg": pitch_deg,
        "subject_x_norm": xs,
        "subject_screen_side": "right" if other_is_left else "left",
        "fg_screen_side": "offscreen",
    }


def compute_eyeline_vector(
    gaze_from: CharacterBlocking,
    gaze_to: CharacterBlocking | None,
    camera_pos: tuple[float, float],
    target_pos: tuple[float, float],
    is_cta: bool = False,
) -> dict[str, Any]:
    """Tính vector ánh mắt trong không gian màn hình `[ex, ey]`, hướng & góc lệch trục ống kính."""
    fwd = _vec_norm(_vec_sub(target_pos, camera_pos))
    right = (fwd[1], -fwd[0])
    to_cam = (-fwd[0], -fwd[1])

    if is_cta or gaze_to is None:
        return {
            "from": gaze_from.code,
            "to": "CAMERA_LENS" if is_cta else "OFFSCREEN",
            "eyeline_dir": "center" if is_cta else "offscreen",
            "eyeline_vector": [0.0, 0.0],
            "off_axis_deg": 0.0,
            "vertical_gaze": "level",
            "gaze_pitch_deg": 0.0,
            "look_room": "center",
        }

    horiz_delta = _vec_sub(gaze_to.pos(), gaze_from.pos())
    horiz_dist = max(0.2, _vec_len(horiz_delta))
    gaze_horiz = (horiz_delta[0] / horiz_dist, horiz_delta[1] / horiz_dist)
    dz = gaze_to.eye_height_m - gaze_from.eye_height_m
    pitch_rad = math.atan2(dz, horiz_dist)
    pitch_deg = round(math.degrees(pitch_rad), 2)

    ex = _vec_dot(gaze_horiz, right)
    ey = math.sin(pitch_rad)
    norm_xy = math.hypot(ex, ey) or 1.0
    vec_xy = [round(ex / norm_xy, 4), round(ey / norm_xy, 4)]

    # Góc ngang lệch khỏi tâm ống kính (0° = nhìn thẳng ống kính, 90° = nhìn ngang hoàn toàn)
    dot_cam = max(-1.0, min(1.0, _vec_dot(gaze_horiz, to_cam)))
    off_axis_deg = round(math.degrees(math.acos(dot_cam)), 2)

    if abs(ex) < 0.06 and off_axis_deg < 6.0:
        edir = "center"
    elif ex < 0:
        edir = "left"
    else:
        edir = "right"

    if pitch_deg > 4.0:
        vgaze = "up"
    elif pitch_deg < -4.0:
        vgaze = "down"
    else:
        vgaze = "level"

    return {
        "from": gaze_from.code,
        "to": gaze_to.code,
        "eyeline_dir": edir,
        "eyeline_vector": vec_xy,
        "off_axis_deg": off_axis_deg,
        "vertical_gaze": vgaze,
        "gaze_pitch_deg": pitch_deg,
        "look_room": edir if edir in {"left", "right"} else "center",
    }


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
    """Khử trùng `@[node:...]` Thành phần, kẹp tối đa 3 slot & kiểm tra SKU_REF."""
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
    """Loại bỏ từ khóa Bling/Sparkles/Nha Trang cho thương hiệu AVPM (bảo toàn cụm phủ định an toàn)."""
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


def check_9x16_safe_zone_boxes(boxes: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """Kiểm tra các hộp UI/Overlay/Text/PiP theo đúng 5 Vùng Đen Cấm 9:16 (1080x1920)."""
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
            reasons.append(f"Chạm cột nút tương tác Phải-Dưới (x2={x2} > {SAFE_9X16_X_MAX_LOWER} khi y2={y2} >= {SAFE_9X16_Y_SPLIT_INTERACTION})")

        if reasons:
            violations.append({
                "label": label,
                "box": [x1, y1, x2, y2],
                "reasons": reasons,
            })
    return violations


def compute_9x16_safe_framing_guides(
    shot_type: str,
    cam_9x16: dict[str, Any],
    eyeline_dir: str,
) -> dict[str, Any]:
    """Tính khung gợi ý vùng trắng an toàn 9:16 cho mặt chủ thể, vai tiền cảnh & phụ đề."""
    subj_x = cam_9x16.get("subject_x_norm", 0.5)
    if shot_type.startswith("OTS_") or shot_type.startswith("SINGLE_"):
        cx = int(max(240, min(680, round(subj_x * SAFE_9X16_WIDTH))))
        face_box = {"x1": max(SAFE_9X16_X_MIN, cx - 150), "y1": 360, "x2": min(SAFE_9X16_X_MAX_LOWER, cx + 150), "y2": 820}
    else:
        face_box = {"x1": 90, "y1": 380, "x2": SAFE_9X16_X_MAX_LOWER, "y2": 1060}

    subtitle_box = {"x1": 90, "y1": 1340, "x2": 770, "y2": 1520}
    return {
        "safe_zone_bounds": {
            "x_min": SAFE_9X16_X_MIN,
            "x_max_upper": SAFE_9X16_X_MAX_UPPER,
            "x_max_lower": SAFE_9X16_X_MAX_LOWER,
            "y_min": SAFE_9X16_Y_MIN,
            "y_max": SAFE_9X16_Y_MAX,
        },
        "subject_face_safe_box": face_box,
        "subtitle_safe_box": subtitle_box,
        "look_room_side": eyeline_dir,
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
    clean_title = nfc(title_vi) or "đối thoại phim ngắn"
    # Đảm bảo tên mặc định viết thường nội dung tiếng Việt có dấu (không in hoa toàn bộ gạch dưới)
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
# 5. PHÂN TÍCH BLOCKING & LẬP KẾ HOẠCH CẢNH ĐỐI THOẠI (AUTO + EXPLICIT)
# ═══════════════════════════════════════════════════════════════════════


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


def _parse_characters(document: dict[str, Any]) -> tuple[CharacterBlocking, CharacterBlocking, dict[str, CharacterBlocking]]:
    """Đọc cấu hình tọa độ 2D & tầm mắt của nhân vật đối thoại chính (A, B)."""
    raw_chars = document.get("characters")
    parsed: dict[str, CharacterBlocking] = {}

    def _eye_from(entry: dict[str, Any], default_posture: str = "standing") -> tuple[str, float]:
        posture = comparable(entry.get("posture") or default_posture) or "standing"
        raw_h = entry.get("eye_height_m")
        if isinstance(raw_h, (int, float)) and 0.4 <= float(raw_h) <= 2.3:
            return posture, round(float(raw_h), 2)
        return posture, POSTURE_EYE_HEIGHT_M.get(posture, 1.56)

    if isinstance(raw_chars, dict):
        items = list(raw_chars.items())
        for idx, (code, entry) in enumerate(items):
            code_u = nfc(code).upper()
            if not isinstance(entry, dict):
                continue
            default_x = -1.1 if idx == 0 else 1.1
            x_val = float(entry["x"]) if isinstance(entry.get("x"), (int, float)) else default_x
            y_val = float(entry["y"]) if isinstance(entry.get("y"), (int, float)) else 0.0
            pos_raw = entry.get("pos") or entry.get("position")
            if isinstance(pos_raw, (list, tuple)) and len(pos_raw) >= 2:
                x_val, y_val = float(pos_raw[0]), float(pos_raw[1])
            posture, eye_h = _eye_from(entry)
            name = nfc(entry.get("name") or entry.get("name_vi") or DEFAULT_CHAR_NAMES.get(code_u, code_u))
            parsed[code_u] = CharacterBlocking(code_u, name, x_val, y_val, posture, eye_h)
    elif isinstance(raw_chars, list):
        for idx, entry in enumerate(raw_chars):
            if not isinstance(entry, dict):
                continue
            code_u = nfc(entry.get("code") or entry.get("id") or f"CH-{idx + 1}").upper()
            default_x = -1.1 if idx == 0 else 1.1
            x_val = float(entry["x"]) if isinstance(entry.get("x"), (int, float)) else default_x
            y_val = float(entry["y"]) if isinstance(entry.get("y"), (int, float)) else 0.0
            posture, eye_h = _eye_from(entry)
            name = nfc(entry.get("name") or entry.get("name_vi") or DEFAULT_CHAR_NAMES.get(code_u, code_u))
            parsed[code_u] = CharacterBlocking(code_u, name, x_val, y_val, posture, eye_h)

    # Nếu chưa có characters, suy luận từ start_positions / refs của các scenes
    if len(parsed) < 2:
        scenes_or_turns = document.get("shots") or document.get("scenes") or document.get("turns") or []
        ordered_codes: list[str] = []
        side_hints: dict[str, str] = {}
        place_hints: dict[str, str] = {}
        for item in scenes_or_turns:
            if not isinstance(item, dict):
                continue
            sp = item.get("start_positions")
            if isinstance(sp, dict):
                for ch, val in sp.items():
                    cu = nfc(ch).upper()
                    if cu not in ordered_codes:
                        ordered_codes.append(cu)
                    if isinstance(val, dict):
                        side_hints.setdefault(cu, comparable(val.get("side")))
                        place_hints.setdefault(cu, nfc(val.get("place")))
            for key in ("speaker", "listener", "subject", "foreground"):
                val = nfc(item.get(key)).upper()
                if val.startswith("CH-") and val not in ordered_codes:
                    ordered_codes.append(val)
            if isinstance(item.get("refs"), list):
                for r in item["refs"]:
                    rid = nfc(r.get("id") if isinstance(r, dict) else r).upper()
                    if RE_CHAR_CODE.fullmatch(rid) and rid not in ordered_codes:
                        ordered_codes.append(rid)
        if not ordered_codes:
            ordered_codes = ["CH-1", "CH-2"]
        elif len(ordered_codes) == 1:
            ordered_codes.append("CH-2" if ordered_codes[0] != "CH-2" else "CH-1")

        for idx, cu in enumerate(ordered_codes):
            if cu in parsed:
                continue
            sh = side_hints.get(cu, "left" if idx == 0 else "right")
            x_val = -1.1 if sh == "left" else (1.1 if sh == "right" else 0.0)
            place = comparable(place_hints.get(cu, ""))
            posture = "sitting" if ("ngồi" in place or "ghế" in place) else "standing"
            eye_h = POSTURE_EYE_HEIGHT_M[posture]
            parsed[cu] = CharacterBlocking(cu, DEFAULT_CHAR_NAMES.get(cu, cu), x_val, 0.0, posture, eye_h)

    keys = list(parsed.keys())
    char_a = parsed[keys[0]]
    char_b = parsed[keys[1]]
    return char_a, char_b, parsed


def _normalize_turns_to_shots(
    turns: list[dict[str, Any]],
    char_a: CharacterBlocking,
    char_b: CharacterBlocking,
    default_setting: str,
    default_axis: str,
    base_refs: list[Any],
    auto_rebalance_ws: bool = True,
) -> list[dict[str, Any]]:
    """Chuyển danh sách lượt thoại (`turns`) thành chuỗi shot cân bằng 25%–35% WS/MLS."""
    shots: list[dict[str, Any]] = []
    n_turns = len(turns)
    for idx, turn in enumerate(turns, 1):
        sid = nfc(turn.get("id")) or f"S{idx:02d}"
        speaker = nfc(turn.get("speaker")).upper()
        listener = nfc(turn.get("listener")).upper()
        line = nfc(turn.get("line") or turn.get("text"))
        action = nfc(turn.get("action") or turn.get("BẮT ĐẦU PROMPT") or turn.get("prompt"))
        explicit_shot_type = nfc(turn.get("shot_type")).upper()
        explicit_shot_size = nfc(turn.get("shot_size")).upper()
        role = comparable(turn.get("shot_role") or turn.get("role"))
        is_cta = bool(turn.get("is_cta", False))

        # Xác định shot_type & shot_size mặc định cho lượt thoại
        if explicit_shot_type in {"TWO_SHOT", "OTS_A_TO_B", "OTS_B_TO_A", "SINGLE_A", "SINGLE_B", "REACTION"}:
            shot_type = explicit_shot_type.replace("TO", "to") if "TO" in explicit_shot_type else explicit_shot_type
        elif role in {"establishing", "closing", "master", "two_shot"} or (idx == 1 and not speaker and not explicit_shot_size):
            shot_type = "TWO_SHOT"
        elif speaker == char_a.code:
            shot_type = "OTS_B_to_A"
        elif speaker == char_b.code:
            shot_type = "OTS_A_to_B"
        else:
            shot_type = "TWO_SHOT"

        if explicit_shot_size in SHOT_SIZES:
            shot_size = explicit_shot_size
        elif shot_type == "TWO_SHOT":
            shot_size = "WS" if idx == 1 else "MLS"
        else:
            shot_size = "MCU" if idx % 3 == 0 else "CU"

        if not listener and speaker:
            listener = char_b.code if speaker == char_a.code else char_a.code

        dialogue = copy.deepcopy(turn.get("dialogue"))
        if not dialogue and speaker and line:
            dialogue = [{"speaker": speaker, "text": line}]

        shots.append({
            "id": sid,
            "setting": nfc(turn.get("setting")) or default_setting,
            "camera_axis": nfc(turn.get("camera_axis")).upper() or default_axis,
            "shot_type": shot_type,
            "shot_size": shot_size,
            "speaker": speaker,
            "listener": listener,
            "is_cta": is_cta,
            "refs": copy.deepcopy(turn.get("refs")) if turn.get("refs") is not None else list(base_refs),
            "action": action or (f"{speaker} đối thoại với {listener}." if speaker else f"Cảnh toàn hai nhân vật {char_a.code} và {char_b.code}."),
            "dialogue": dialogue or [],
            "action_seconds": turn.get("action_seconds", 1.2 if dialogue else 2.5),
            "overlays": copy.deepcopy(turn.get("overlays") or []),
            "videoMode": turn.get("videoMode"),
            "mode": turn.get("mode"),
            "axis_crossing_motivated": bool(turn.get("axis_crossing_motivated", False)),
            "camera_pos": turn.get("camera_pos"),
        })

    if auto_rebalance_ws and shots:
        rebalance_ws_mls_shots(shots)
    return shots


def rebalance_ws_mls_shots(shots: list[dict[str, Any]]) -> list[str]:
    """Điều chỉnh shot_size để đạt tỷ lệ WS/MLS trong khoảng 25%–35% khi khả thi."""
    notes: list[str] = []
    total = len(shots)
    if total == 0:
        return notes

    min_wide = math.ceil(WS_MLS_MIN_RATIO * total)
    max_wide = math.floor(WS_MLS_MAX_RATIO * total)
    # Với các N không có số nguyên trong [0.25N, 0.35N] (như N=1,2,5), chọn mức tiệm cận gần 30%
    if min_wide > max_wide:
        target_wide = max(1, round(WS_MLS_TARGET_RATIO * total))
        min_wide = max_wide = target_wide
    else:
        target_wide = max(min_wide, min(max_wide, round(WS_MLS_TARGET_RATIO * total)))

    def _wide_indices() -> list[int]:
        return [i for i, s in enumerate(shots) if nfc(s.get("shot_size")).upper() in WIDE_SHOT_SIZES]

    w_idxs = _wide_indices()
    # Nếu thiếu cảnh toàn -> ưu tiên nâng cảnh đầu, cảnh cuối hoặc điểm giãn cách đều thành WS/MLS
    if len(w_idxs) < min_wide:
        candidates = [0, total - 1]
        step = max(2, total // max(1, target_wide))
        candidates.extend(range(step, total - 1, step))
        candidates.extend(range(total))
        for idx in candidates:
            if len(_wide_indices()) >= target_wide:
                break
            cur_size = nfc(shots[idx].get("shot_size")).upper()
            if cur_size not in WIDE_SHOT_SIZES:
                shots[idx]["shot_size"] = "WS" if idx == 0 else "MLS"
                shots[idx]["shot_type"] = "TWO_SHOT"
                notes.append(f"{shots[idx].get('id')}: nâng lên {shots[idx]['shot_size']} để đạt 25%–35% WS/MLS")

    # Nếu thừa cảnh toàn -> hạ bớt các cảnh giữa (giữ cảnh đầu WS nếu có) thành OTS/MCU
    w_idxs = _wide_indices()
    if len(w_idxs) > max_wide:
        # Giữ cảnh đầu & cảnh cuối nếu cần, hạ từ giữa trước
        mid_first = sorted(w_idxs, key=lambda i: (i == 0, i == total - 1, -i))
        for idx in mid_first:
            if len(_wide_indices()) <= target_wide:
                break
            speaker = nfc(shots[idx].get("speaker")).upper()
            shots[idx]["shot_size"] = "MCU"
            if shots[idx].get("shot_type") == "TWO_SHOT":
                shots[idx]["shot_type"] = "OTS_B_to_A" if speaker else "MS"
            notes.append(f"{shots[idx].get('id')}: thu gọn từ WS/MLS về MCU để giữ <= 35%")
    return notes


def _infer_shot_type(raw_shot: dict[str, Any], char_a: CharacterBlocking, char_b: CharacterBlocking) -> str:
    explicit = nfc(raw_shot.get("shot_type")).upper()
    if explicit in {"TWO_SHOT", "OTS_A_TO_B", "OTS_B_TO_A", "SINGLE_A", "SINGLE_B", "REACTION"}:
        return explicit.replace("TO", "to") if "TO" in explicit else explicit

    shot_size = nfc(raw_shot.get("shot_size")).upper()
    if shot_size in {"EWS", "WS", "MLS"}:
        return "TWO_SHOT"

    prompt_txt = comparable(
        f"{raw_shot.get('CHỐT KHÔNG GIAN & VỊ TRÍ', '')} "
        f"{raw_shot.get('BẮT ĐẦU PROMPT', '')} {raw_shot.get('action', '')}"
    )
    speaker = nfc(raw_shot.get("speaker")).upper()
    if not speaker and isinstance(raw_shot.get("dialogue"), list) and raw_shot["dialogue"]:
        d0 = raw_shot["dialogue"][0]
        if isinstance(d0, dict):
            speaker = nfc(d0.get("speaker")).upper()

    # Nhận diện mô tả vai trong prompt ("Vai CH-1 thấp ở góc trái", "Vai CH-2 ở mép phải")
    if f"vai {char_a.code.casefold()}" in prompt_txt or f"qua vai {char_a.code.casefold()}" in prompt_txt:
        return "OTS_A_to_B"
    if f"vai {char_b.code.casefold()}" in prompt_txt or f"qua vai {char_b.code.casefold()}" in prompt_txt:
        return "OTS_B_to_A"

    if speaker == char_a.code:
        return "SINGLE_A" if shot_size in {"CU", "ECU"} else "OTS_B_to_A"
    if speaker == char_b.code:
        return "SINGLE_B" if shot_size in {"CU", "ECU"} else "OTS_A_to_B"
    return "TWO_SHOT"


# ═══════════════════════════════════════════════════════════════════════
# 6. BỘ MÁY TÍNH TOÁN, KIỂM TOÁN & BIÊN DỊCH PROMPT CHÍNH
# ═══════════════════════════════════════════════════════════════════════


def calculate_dialogue_blocking(
    document: dict[str, Any],
    brand_override: str | None = None,
    date_yymmdd: str = "261128",
    title_vi_override: str | None = None,
    auto_rebalance_ws: bool = False,
) -> dict[str, Any]:
    """Tính toán toàn diện hình học trục 180°, OTS, Eyeline, WS/MLS 25–35% & Prompt Flow."""
    if not isinstance(document, dict):
        raise ValueError("Tệp JSON đầu vào phải là object JSON.")

    brand = _resolve_brand(document, brand_override)
    title = nfc(title_vi_override or document.get("title_vi") or document.get("title") or "đối thoại phim ngắn")
    default_setting = nfc(document.get("setting") or "BO-1")
    default_axis = nfc(document.get("camera_axis") or "A").upper()
    if default_axis not in {"A", "B"}:
        default_axis = "A"
    base_refs = list(document.get("refs") or [])

    char_a, char_b, cast_map = _parse_characters(document)
    axis_info = compute_line_of_action(char_a, char_b)

    raw_shots = document.get("shots") or document.get("scenes")
    rebalance_notes: list[str] = []
    if isinstance(raw_shots, list) and raw_shots:
        shots_in = copy.deepcopy(raw_shots)
        if auto_rebalance_ws:
            rebalance_notes = rebalance_ws_mls_shots(shots_in)
    elif isinstance(document.get("turns"), list) and document["turns"]:
        shots_in = _normalize_turns_to_shots(
            document["turns"],
            char_a,
            char_b,
            default_setting,
            default_axis,
            base_refs,
            auto_rebalance_ws=True if not document.get("preserve_turns_shot_sizes") else auto_rebalance_ws,
        )
    else:
        raise ValueError("JSON phải có mảng 'shots', 'scenes' hoặc 'turns' không rỗng.")

    # Chuẩn tên đầu ra & tách Ngang\
    delivery = validate_delivery_names(
        brand=brand,
        title_vi=title,
        date_yymmdd=nfc(document.get("date_yymmdd") or date_yymmdd),
        custom_vertical=nfc(document.get("output_filename_9x16") or document.get("output_filename")),
        custom_horizontal=nfc(document.get("output_filename_16x9") or document.get("output_filename")),
        custom_horizontal_subdir=document.get("horizontal_subdir") if "horizontal_subdir" in document else None,
    )

    issues: list[dict[str, Any]] = []
    for err in delivery["errors"]:
        issues.append({"severity": "error", "code": "DELIVERY_NAMING_OR_NGANG_VIOLATION", "scene_id": "DELIVERY", "message": err})

    compiled_shots: list[dict[str, Any]] = []
    setting_anchor_axis: dict[str, str] = {}
    prev_eyeline_shot: dict[str, Any] | None = None
    prev_setting = ""

    for idx, raw in enumerate(shots_in, 1):
        if not isinstance(raw, dict):
            continue
        sid = nfc(raw.get("id")) or f"S{idx:02d}"
        setting = nfc(raw.get("setting")) or default_setting
        cam_axis = nfc(raw.get("camera_axis") or default_axis).upper()
        if cam_axis not in {"A", "B"}:
            cam_axis = default_axis
        shot_size = nfc(raw.get("shot_size")).upper()
        if shot_size not in SHOT_SIZES:
            shot_size = "WS" if idx == 1 else "MCU"

        shot_type = _infer_shot_type(raw, char_a, char_b)
        is_cta = bool(raw.get("is_cta", False))
        motivated_cross = bool(raw.get("axis_crossing_motivated", False))

        # Xác định tọa độ camera tường minh (nếu có) và kiểm tra trục 180°
        explicit_pos: tuple[float, float] | None = None
        raw_cpos = raw.get("camera_pos")
        if isinstance(raw_cpos, (list, tuple)) and len(raw_cpos) >= 2:
            explicit_pos = (float(raw_cpos[0]), float(raw_cpos[1]))
            geom_side, cross_val = classify_camera_axis_side(explicit_pos, char_a, char_b)
        else:
            geom_side, cross_val = cam_axis, (-1.0 if cam_axis == "A" else 1.0)

        skey = comparable(setting)
        if skey not in setting_anchor_axis or motivated_cross:
            setting_anchor_axis[skey] = geom_side if geom_side in {"A", "B"} else cam_axis
        anchor_side = setting_anchor_axis[skey]

        effective_side = geom_side if geom_side in {"A", "B"} else cam_axis
        if effective_side != anchor_side and geom_side != "ON_AXIS" and not motivated_cross:
            issues.append({
                "severity": "error",
                "code": "AXIS_180_VIOLATION",
                "scene_id": sid,
                "message": (
                    f"{sid}: Nhảy trục 180° trong bối cảnh {setting} (từ phía {anchor_side} sang phía {effective_side}, cross={cross_val}). "
                    "Hãy giữ nguyên phía trục hoặc đánh dấu chuyển trục có động cơ."
                ),
            })
        elif cam_axis != anchor_side and not motivated_cross:
            issues.append({
                "severity": "error",
                "code": "AXIS_180_VIOLATION",
                "scene_id": sid,
                "message": f"{sid}: camera_axis='{cam_axis}' đảo trục 180° so với trục neo '{anchor_side}' tại {setting}.",
            })

        # Tính hình học cho 16:9 và 9:16
        use_side = cam_axis
        if shot_type == "OTS_A_to_B":
            fg_char, subj_char = char_a, char_b
            cam_16x9 = _solve_ots_camera(fg_char, subj_char, axis_info, use_side, shot_size, SENSOR_WIDTH_16X9_MM, explicit_pos)
            cam_9x16 = _solve_ots_camera(fg_char, subj_char, axis_info, use_side, shot_size, SENSOR_WIDTH_9X16_MM, explicit_pos)
            gaze_to = None if is_cta else fg_char
            eye_16x9 = compute_eyeline_vector(subj_char, gaze_to, tuple(cam_16x9["camera_pos"]), tuple(cam_16x9["target_pos"]), is_cta)
            eye_9x16 = compute_eyeline_vector(subj_char, gaze_to, tuple(cam_9x16["camera_pos"]), tuple(cam_9x16["target_pos"]), is_cta)
            primary_speaker = subj_char.code
        elif shot_type == "OTS_B_to_A":
            fg_char, subj_char = char_b, char_a
            cam_16x9 = _solve_ots_camera(fg_char, subj_char, axis_info, use_side, shot_size, SENSOR_WIDTH_16X9_MM, explicit_pos)
            cam_9x16 = _solve_ots_camera(fg_char, subj_char, axis_info, use_side, shot_size, SENSOR_WIDTH_9X16_MM, explicit_pos)
            gaze_to = None if is_cta else fg_char
            eye_16x9 = compute_eyeline_vector(subj_char, gaze_to, tuple(cam_16x9["camera_pos"]), tuple(cam_16x9["target_pos"]), is_cta)
            eye_9x16 = compute_eyeline_vector(subj_char, gaze_to, tuple(cam_9x16["camera_pos"]), tuple(cam_9x16["target_pos"]), is_cta)
            primary_speaker = subj_char.code
        elif shot_type in {"SINGLE_A", "SINGLE_B"}:
            subj_char = char_a if shot_type == "SINGLE_A" else char_b
            other_char = char_b if shot_type == "SINGLE_A" else char_a
            fg_char = other_char
            cam_16x9 = _solve_single_camera(other_char, subj_char, axis_info, use_side, shot_size, SENSOR_WIDTH_16X9_MM, explicit_pos)
            cam_9x16 = _solve_single_camera(other_char, subj_char, axis_info, use_side, shot_size, SENSOR_WIDTH_9X16_MM, explicit_pos)
            gaze_to = None if is_cta else other_char
            eye_16x9 = compute_eyeline_vector(subj_char, gaze_to, tuple(cam_16x9["camera_pos"]), tuple(cam_16x9["target_pos"]), is_cta)
            eye_9x16 = compute_eyeline_vector(subj_char, gaze_to, tuple(cam_9x16["camera_pos"]), tuple(cam_9x16["target_pos"]), is_cta)
            primary_speaker = subj_char.code
        else:
            # TWO_SHOT (WS / MLS / MS)
            fg_char = char_a
            subj_char = char_b
            cam_16x9 = _solve_two_shot_camera(char_a, char_b, axis_info, use_side, shot_size, SENSOR_WIDTH_16X9_MM)
            cam_9x16 = _solve_two_shot_camera(char_a, char_b, axis_info, use_side, shot_size, SENSOR_WIDTH_9X16_MM)
            eye_a = compute_eyeline_vector(char_a, char_b, tuple(cam_16x9["camera_pos"]), tuple(cam_16x9["target_pos"]), is_cta=False)
            eye_b = compute_eyeline_vector(char_b, char_a, tuple(cam_16x9["camera_pos"]), tuple(cam_16x9["target_pos"]), is_cta=False)
            eye_16x9 = {
                "mode": "TWO_SHOT_MUTUAL",
                "eyeline_dir": f"{char_a.code}:{eye_a['eyeline_dir']} | {char_b.code}:{eye_b['eyeline_dir']}",
                "eyeline_vector": eye_a["eyeline_vector"],
                "char_a_eyeline": eye_a,
                "char_b_eyeline": eye_b,
                "vertical_gaze": eye_a["vertical_gaze"],
                "look_room": "mutual",
            }
            eye_9x16 = copy.deepcopy(eye_16x9)
            primary_speaker = nfc(raw.get("speaker")).upper() or char_a.code

        # Kiểm tra ghi đè hướng nhìn sai trong đầu vào (nếu người dùng khai báo forced_eyeline_dir)
        forced_eye = comparable(raw.get("eyeline_dir") or raw.get("forced_eyeline_dir"))
        reported_eye_dir = eye_16x9["eyeline_dir"]
        if forced_eye in {"left", "right", "center"} and shot_type != "TWO_SHOT":
            if forced_eye == "center" and not is_cta:
                issues.append({
                    "severity": "error",
                    "code": "EYELINE_MISMATCH",
                    "scene_id": sid,
                    "message": f"{sid}: Chủ thể {subj_char.code} nhìn thẳng ống kính ('center') trong cảnh đối thoại không phải CTA (is_cta=false).",
                })
            elif forced_eye != reported_eye_dir and not is_cta:
                issues.append({
                    "severity": "error",
                    "code": "EYELINE_MISMATCH",
                    "scene_id": sid,
                    "message": f"{sid}: Hướng mắt khai báo '{forced_eye}' ngược với hình học trục 180° (đúng phải là '{reported_eye_dir}').",
                })
            reported_eye_dir = forced_eye

        # Kiểm tra khớp eyeline đối xứng giữa 2 cảnh cắt OTS/Single liên tiếp trong cùng bối cảnh
        if (
            prev_eyeline_shot is not None
            and comparable(setting) == comparable(prev_setting)
            and shot_type in {"OTS_A_to_B", "OTS_B_to_A", "SINGLE_A", "SINGLE_B"}
            and prev_eyeline_shot["shot_type"] in {"OTS_A_to_B", "OTS_B_to_A", "SINGLE_A", "SINGLE_B"}
            and prev_eyeline_shot["subject"] != subj_char.code
            and not is_cta
            and not prev_eyeline_shot["is_cta"]
        ):
            if reported_eye_dir in {"left", "right"} and reported_eye_dir == prev_eyeline_shot["eyeline_dir"]:
                issues.append({
                    "severity": "error",
                    "code": "EYELINE_MISMATCH",
                    "scene_id": sid,
                    "message": (
                        f"{prev_eyeline_shot['id']} → {sid}: Lỗi khớp ánh mắt (cả {prev_eyeline_shot['subject']} và {subj_char.code} "
                        f"đều nhìn '{reported_eye_dir}'). Trong đối thoại trên cùng trục 180°, hai người phải nhìn đối nhau trái ↔ phải."
                    ),
                })

        if shot_type in {"OTS_A_to_B", "OTS_B_to_A", "SINGLE_A", "SINGLE_B"}:
            prev_eyeline_shot = {
                "id": sid,
                "shot_type": shot_type,
                "subject": subj_char.code,
                "eyeline_dir": reported_eye_dir,
                "is_cta": is_cta,
            }
        else:
            prev_eyeline_shot = None
        prev_setting = setting

        # Chuẩn hóa refs, VideoMode = "reference", tối đa 3 Ingredients, kiểm SKU_REF
        raw_refs = raw.get("refs") if raw.get("refs") is not None else base_refs
        raw_ing = raw.get("ingredients") or raw.get("referenceNodeIds")
        raw_prompt_txt = nfc(raw.get("BẮT ĐẦU PROMPT") or raw.get("action") or raw.get("prompt"))
        raw_space_txt = nfc(raw.get("CHỐT KHÔNG GIAN & VỊ TRÍ"))
        dialogue_entries = raw.get("dialogue") or []
        ing_info = analyze_refs_and_ingredients(raw_refs, raw_ing, [raw_prompt_txt, raw_space_txt])

        if ing_info["suspicious_non_cutout_refs"]:
            issues.append({
                "severity": "error",
                "code": "NON_CUTOUT_PRODUCT_REF",
                "scene_id": sid,
                "message": (
                    f"{sid}: Tệp sản phẩm '{', '.join(ing_info['suspicious_non_cutout_refs'])}' không phải mã chuẩn "
                    "SKU_REF hoặc SP_*_CUTOUT.png."
                ),
            })

        # Khóa mặt bàn trống khi thiếu SKU_REF & kiểm hộp giả
        dialogue_text_join = " ".join(
            nfc(d.get("text") if isinstance(d, dict) else (d[1] if isinstance(d, (list, tuple)) and len(d) > 1 else d))
            for d in (dialogue_entries if isinstance(dialogue_entries, list) else [dialogue_entries])
        )
        scan_text = "\n".join(p for p in (raw_prompt_txt, raw_space_txt, dialogue_text_join) if p)
        packshot_hits = detect_packshot_terms(scan_text)
        empty_table_locked = not ing_info["has_sku_ref"]
        if empty_table_locked and packshot_hits:
            issues.append({
                "severity": "error",
                "code": "FAKE_PACKSHOT_WITHOUT_SKU_REF",
                "scene_id": sid,
                "message": (
                    f"{sid}: Phát hiện từ mô tả bao bì ({', '.join(packshot_hits)}) khi thiếu SKU_REF / SP_*_CUTOUT.png; "
                    "đã tự động kích hoạt khóa mặt bàn trống."
                ),
            })
            clean_prompt_body, _ = scrub_packshot_terms(raw_prompt_txt)
            clean_space_body, _ = scrub_packshot_terms(raw_space_txt)
        else:
            clean_prompt_body = raw_prompt_txt
            clean_space_body = raw_space_txt

        # Kiểm AVPM 0% Bling
        clean_setting = setting
        avpm_hits = detect_avpm_blocked_terms(f"{setting}\n{scan_text}") if brand == "AVPM" else []
        if avpm_hits:
            issues.append({
                "severity": "error",
                "code": "AVPM_FORBIDDEN_BLING",
                "scene_id": sid,
                "message": f"{sid}: Nhãn hàng AVPM cấm tuyệt đối Bling/Sparkles/Nha Trang ({', '.join(avpm_hits)}).",
            })
            clean_setting, _ = scrub_avpm_blocked_terms(setting)
            clean_setting = clean_setting or "Bếp gia đình sạch sẽ"
            clean_prompt_body, _ = scrub_avpm_blocked_terms(clean_prompt_body)
            clean_space_body, _ = scrub_avpm_blocked_terms(clean_space_body)

        # Kiểm 5 Vùng Đen Cấm 9:16
        overlays = raw.get("overlays") or raw.get("safe_zone_boxes") or raw.get("ui_boxes") or []
        sz_violations = check_9x16_safe_zone_boxes(overlays if isinstance(overlays, list) else [])
        for v in sz_violations:
            issues.append({
                "severity": "error",
                "code": "SAFE_ZONE_9X16_VIOLATION",
                "scene_id": sid,
                "message": f"{sid}: Overlay '{v['label']}' {v['box']} vi phạm vùng cấm 9:16: {'; '.join(v['reasons'])}",
            })

        optimal_sec, syllables = calc_optimal_flow_seconds(dialogue_entries, raw.get("action_seconds", 1.5))
        safe_9x16_guides = compute_9x16_safe_framing_guides(shot_type, cam_9x16, reported_eye_dir)

        # Xây dựng prompt Flow cho cả 9:16 và 16:9 Ngang\
        lock_line = (
            f"[PRODUCT LOCK]: Giữ nguyên 100% thiết kế bao bì từ {', '.join(ing_info['sku_refs'])}."
            if ing_info["has_sku_ref"]
            else EMPTY_TABLE_LOCK_FULL
        )

        if shot_type == "TWO_SHOT":
            cam_desc_9x16 = (
                f"Cảnh {shot_size} hai nhân vật (trục {use_side}, góc trục {axis_info['axis_angle_deg']}°), "
                f"tiêu cự {cam_9x16['focal_mm']}mm, máy ở ({cam_9x16['camera_pos'][0]}, {cam_9x16['camera_pos'][1]})m, "
                f"{char_a.code} ở {SCREEN_SIDE_VI['left']} nhìn sang phải, {char_b.code} ở {SCREEN_SIDE_VI['right']} nhìn sang trái."
            )
            cam_desc_16x9 = (
                f"Cảnh {shot_size} hai nhân vật (trục {use_side}, góc trục {axis_info['axis_angle_deg']}°), "
                f"tiêu cự {cam_16x9['focal_mm']}mm, máy ở ({cam_16x9['camera_pos'][0]}, {cam_16x9['camera_pos'][1]})m, "
                f"{char_a.code} ở {SCREEN_SIDE_VI['left']} nhìn sang phải, {char_b.code} ở {SCREEN_SIDE_VI['right']} nhìn sang trái."
            )
        else:
            fg_side_vi = SCREEN_SIDE_VI.get(cam_16x9["fg_screen_side"], "ngoài khung")
            subj_side_vi = SCREEN_SIDE_VI.get(cam_16x9["subject_screen_side"], "giữa khung")
            eye_vi = EYELINE_DIR_VI.get(reported_eye_dir, reported_eye_dir)
            gaze_v_vi = {"up": "hơi ngước lên", "down": "hơi cúi xuống", "level": "ngang tầm mắt"}.get(eye_16x9["vertical_gaze"], "ngang tầm mắt")
            ots_prefix = (
                f"Góc Qua Vai {shot_type} (vai mờ {fg_char.code} ở mép {fg_side_vi}, lấy nét {subj_char.code} ở {subj_side_vi})"
                if shot_type.startswith("OTS_")
                else f"Cảnh đơn {shot_size} lấy nét {subj_char.code} ở {subj_side_vi}"
            )
            cam_desc_9x16 = (
                f"{ots_prefix}, trục {use_side}, tiêu cự {cam_9x16['focal_mm']}mm, "
                f"ánh mắt {subj_char.code} {eye_vi} ({gaze_v_vi}, lệch trục {eye_9x16['off_axis_deg']}°), "
                f"khóa mặt trong vùng trắng 9:16 X={safe_9x16_guides['subject_face_safe_box']['x1']}..{safe_9x16_guides['subject_face_safe_box']['x2']}."
            )
            cam_desc_16x9 = (
                f"{ots_prefix}, trục {use_side}, tiêu cự {cam_16x9['focal_mm']}mm, "
                f"ánh mắt {subj_char.code} {eye_vi} ({gaze_v_vi}, lệch trục {eye_16x9['off_axis_deg']}°), chừa khoảng thở mắt bên {reported_eye_dir}."
            )

        def _render_prompt(ratio: str, cam_desc: str) -> str:
            mentions = " ".join(ing_info["ingredient_mentions"])
            dialogue_lines = []
            if isinstance(dialogue_entries, list):
                for d in dialogue_entries:
                    if isinstance(d, dict) and nfc(d.get("text") or d.get("line")):
                        sp = nfc(d.get("speaker")) or primary_speaker
                        dialogue_lines.append(f"{sp}: \"{nfc(d.get('text') or d.get('line'))}\"")
            parts = [
                f"{mentions}".strip(),
                f"Tạo video {optimal_sec} giây, photorealistic live-action, tỷ lệ {ratio}, videoMode Thành phần (reference).",
                f"IMAGE XUẤT HIỆN: {', '.join(ing_info['ingredient_ids']) or f'{char_a.code}, {char_b.code}, {clean_setting}'}.",
                f"CHỐT KHÔNG GIAN & VỊ TRÍ: {clean_space_body or f'Bối cảnh {clean_setting}, trục máy 180° phía {use_side}.'}",
                f"CAMERA & EYELINE: {cam_desc}",
                f"BẮT ĐẦU PROMPT: {clean_prompt_body or 'Giữ nguyên khuôn mặt, tóc, trang phục theo ảnh tham chiếu.'}",
            ]
            if dialogue_lines:
                parts.append("THOẠI: " + " ".join(dialogue_lines) + " Khớp môi tiếng Việt tự nhiên.")
            parts.append(lock_line)
            if brand == "AVPM":
                parts.append("QUY CHUẨN AVPM: ánh sáng đời thường sạch sẽ, 0% Bling, không hạt sáng nhấp nháy.")
            parts.append("Không thêm chữ, không phụ đề, không watermark.")
            return "\n".join(p for p in parts if p)

        compiled_shots.append({
            "id": sid,
            "setting": setting,
            "camera_axis": use_side,
            "shot_type": shot_type,
            "shot_size": shot_size,
            "is_wide_ws_mls": shot_size in WIDE_SHOT_SIZES,
            "is_cta": is_cta,
            "videoMode": "reference",
            "videoModeLabel": "Thành phần",
            "ingredients": ing_info["ingredient_ids"],
            "ingredient_mentions": ing_info["ingredient_mentions"],
            "referenceNodeIds": ing_info["reference_node_ids"],
            "has_sku_ref": ing_info["has_sku_ref"],
            "empty_table_locked": empty_table_locked,
            "empty_table_lock_text": EMPTY_TABLE_LOCK_FULL if empty_table_locked else "",
            "optimal_seconds": optimal_sec,
            "syllables": syllables,
            "geometry_16x9": cam_16x9,
            "geometry_9x16": cam_9x16,
            "eyeline_16x9": eye_16x9,
            "eyeline_9x16": eye_9x16,
            "safe_zone_9x16": safe_9x16_guides,
            "prompts": {
                "9:16": {
                    "ratio": "9:16",
                    "resolution": "1080x1920",
                    "target_subdir": "",
                    "output_filename": delivery["vertical_9x16"]["filename"],
                    "prompt": _render_prompt("9:16", cam_desc_9x16),
                },
                "16:9": {
                    "ratio": "16:9",
                    "resolution": "1920x1080",
                    "target_subdir": delivery["horizontal_16x9"]["target_subdir"],
                    "output_filename": delivery["horizontal_16x9"]["filename"],
                    "prompt": _render_prompt("16:9", cam_desc_16x9),
                },
            },
            "audit": {
                "packshot_terms_flagged": packshot_hits,
                "avpm_blocked_terms_flagged": avpm_hits,
                "safe_zone_9x16_violations": sz_violations,
                "duplicates_removed": ing_info["duplicates_removed"],
                "dropped_excess_ingredients": ing_info["dropped"],
            },
        })

    total_shots = len(compiled_shots)
    wide_count = sum(1 for s in compiled_shots if s["is_wide_ws_mls"])
    wide_ratio = round(wide_count / total_shots, 4) if total_shots else 0.0
    strict_25_35_ok = WS_MLS_MIN_RATIO <= wide_ratio <= WS_MLS_MAX_RATIO
    min_int_wide = math.ceil(WS_MLS_MIN_RATIO * total_shots)
    max_int_wide = math.floor(WS_MLS_MAX_RATIO * total_shots)
    has_exact_integer_in_band = total_shots > 0 and min_int_wide <= max_int_wide
    nearest_feasible_count = max(1, round(WS_MLS_TARGET_RATIO * total_shots)) if total_shots else 0

    if total_shots > 0:
        if has_exact_integer_in_band and not strict_25_35_ok:
            issues.append({
                "severity": "error",
                "code": "WS_MLS_RATIO_OUT_OF_RANGE",
                "scene_id": "SUMMARY",
                "message": (
                    f"Tỷ lệ cảnh Toàn WS/MLS là {wide_count}/{total_shots} ({wide_ratio:.1%}), "
                    f"nằm ngoài chuẩn 25%–35% (cần {min_int_wide} đến {max_int_wide} cảnh WS/MLS). "
                    "Dùng --auto-rebalance-ws để tự cân bằng."
                ),
            })
        elif not has_exact_integer_in_band and wide_count != nearest_feasible_count:
            issues.append({
                "severity": "error",
                "code": "WS_MLS_RATIO_OUT_OF_RANGE",
                "scene_id": "SUMMARY",
                "message": (
                    f"Tỷ lệ WS/MLS là {wide_count}/{total_shots} ({wide_ratio:.1%}), "
                    f"với {total_shots} cảnh mức gần chuẩn 25%–35% nhất là {nearest_feasible_count}/{total_shots}."
                ),
            })

    error_count = sum(1 for i in issues if i["severity"] == "error")
    return {
        "schema": "phim-ai-flow-prompt/v19-two-shot-ots-eyeline",
        "tool": TOOL_NAME,
        "version": TOOL_VERSION,
        "brand": brand,
        "title": title,
        "delivery": delivery,
        "line_of_action": axis_info,
        "characters": {
            k: {
                "code": v.code,
                "name": v.name,
                "x": v.x,
                "y": v.y,
                "posture": v.posture,
                "eye_height_m": v.eye_height_m,
            }
            for k, v in cast_map.items()
        },
        "summary": {
            "total_shots": total_shots,
            "ws_mls_count": wide_count,
            "ws_mls_ratio": wide_ratio,
            "ws_mls_target_range": [WS_MLS_MIN_RATIO, WS_MLS_MAX_RATIO],
            "strict_25_35_pass": strict_25_35_ok,
            "has_exact_integer_in_25_35": has_exact_integer_in_band,
            "nearest_discrete_ws_mls_count": nearest_feasible_count,
            "rebalance_notes": rebalance_notes,
            "error_count": error_count,
            "passed": error_count == 0,
        },
        "issues": issues,
        "shots": compiled_shots,
    }


# ═══════════════════════════════════════════════════════════════════════
# 7. BỘ KIỂM THỬ TỰ ĐỘNG (--self-test: 18 CA CHUẨN V19)
# ═══════════════════════════════════════════════════════════════════════


def run_self_test() -> int:
    """Chạy 18 ca kiểm thử thực tế cho hình học 180°, OTS, Eyeline & chuẩn V19."""
    checks: list[tuple[str, bool, str]] = []

    def check(name: str, condition: bool, detail: str = "") -> None:
        checks.append((name, bool(condition), detail))

    ch_a = CharacterBlocking("CH-1", "Mẹ chồng", -1.0, 0.0, "sitting", 1.15)
    ch_b = CharacterBlocking("CH-2", "Con dâu", 1.0, 0.0, "standing", 1.56)
    axis = compute_line_of_action(ch_a, ch_b)

    # T01: Hình học trục 180° & Two-Shot chuẩn
    two = _solve_two_shot_camera(ch_a, ch_b, axis, "A", "WS", SENSOR_WIDTH_16X9_MM)
    check(
        "T01: Trục 180° & Two-Shot WS đặt CH-1 bên trái, CH-2 bên phải",
        axis["distance_m"] == 2.0 and two["x_norm_a"] < 0.45 and two["x_norm_b"] > 0.55 and two["camera_pos"][1] < 0,
        f"two={two}",
    )

    # T02: OTS_A_to_B -> vai A bên trái, chủ thể B bên phải, eyeline B sang trái
    ots_ab = _solve_ots_camera(ch_a, ch_b, axis, "A", "MCU", SENSOR_WIDTH_16X9_MM)
    eye_ab = compute_eyeline_vector(ch_b, ch_a, tuple(ots_ab["camera_pos"]), tuple(ots_ab["target_pos"]))
    check(
        "T02: OTS_A_to_B (vai CH-1 trái, mặt CH-2 phải, ánh mắt sang trái)",
        ots_ab["fg_screen_side"] == "left"
        and ots_ab["subject_screen_side"] == "right"
        and ots_ab["fg_x_norm"] < 0.30
        and ots_ab["subject_x_norm"] > 0.50
        and eye_ab["eyeline_dir"] == "left"
        and eye_ab["eyeline_vector"][0] < 0
        and 5.0 <= eye_ab["off_axis_deg"] <= 35.0,
        f"ots={ots_ab}, eye={eye_ab}",
    )

    # T03: OTS_B_to_A đảo chiều cùng trục 180° -> vai B phải, mặt A trái, eyeline A sang phải
    ots_ba = _solve_ots_camera(ch_b, ch_a, axis, "A", "MCU", SENSOR_WIDTH_16X9_MM)
    eye_ba = compute_eyeline_vector(ch_a, ch_b, tuple(ots_ba["camera_pos"]), tuple(ots_ba["target_pos"]))
    check(
        "T03: OTS_B_to_A (vai CH-2 phải, mặt CH-1 trái, ánh mắt đối xứng sang phải)",
        ots_ba["fg_screen_side"] == "right"
        and ots_ba["subject_screen_side"] == "left"
        and ots_ba["fg_x_norm"] > 0.70
        and ots_ba["subject_x_norm"] < 0.50
        and eye_ba["eyeline_dir"] == "right"
        and eye_ba["eyeline_vector"][0] > 0
        and eye_ab["eyeline_dir"] != eye_ba["eyeline_dir"],
        f"ots={ots_ba}, eye={eye_ba}",
    )

    # T04: Chênh lệch chiều cao tầm mắt (ngồi 1.15m vs đứng 1.56m) -> ngước lên / cúi xuống
    check(
        "T04: Chênh lệch tầm mắt (CH-1 ngồi nhìn lên CH-2 đứng, CH-2 nhìn xuống CH-1)",
        eye_ba["vertical_gaze"] == "up"
        and eye_ba["gaze_pitch_deg"] > 5.0
        and eye_ab["vertical_gaze"] == "down"
        and eye_ab["gaze_pitch_deg"] < -5.0,
        f"up={eye_ba['gaze_pitch_deg']}, down={eye_ab['gaze_pitch_deg']}",
    )

    # T05: Bắt lỗi nhảy trục 180° bằng cả camera_axis và tọa độ camera_pos vượt trục
    t05_doc = {
        "title": "Test nhảy trục",
        "characters": {"CH-1": {"x": -1.0, "y": 0.0}, "CH-2": {"x": 1.0, "y": 0.0}},
        "shots": [
            {"id": "S01", "shot_size": "WS", "camera_axis": "A", "refs": ["CH-1", "CH-2", "BO-1"], "camera_pos": [0.0, -3.0]},
            {"id": "S02", "shot_type": "OTS_A_to_B", "shot_size": "CU", "camera_axis": "A", "refs": ["CH-1", "CH-2", "BO-1"], "camera_pos": [-1.8, 0.7]},
        ],
    }
    r05 = calculate_dialogue_blocking(t05_doc)
    check(
        "T05: Bắt lỗi tọa độ máy vượt sang phía đối diện trục 180°",
        any(i["code"] == "AXIS_180_VIOLATION" and i["scene_id"] == "S02" for i in r05["issues"]),
        str(r05["issues"]),
    )

    # T06: Cho phép đổi trục khi có lý do vật lý (`axis_crossing_motivated: true`)
    t06_doc = copy.deepcopy(t05_doc)
    t06_doc["shots"][1]["axis_crossing_motivated"] = True
    t06_doc["shots"].extend([
        {"id": "S03", "shot_type": "OTS_B_to_A", "shot_size": "MCU", "camera_axis": "B", "refs": ["CH-1", "CH-2"]},
        {"id": "S04", "shot_type": "SINGLE_A", "shot_size": "CU", "camera_axis": "B", "refs": ["CH-1", "CH-2"]},
    ])
    r06 = calculate_dialogue_blocking(t06_doc)
    check(
        "T06: Cho phép chuyển trục 180° có động cơ (axis_crossing_motivated=true)",
        not any(i["code"] == "AXIS_180_VIOLATION" for i in r06["issues"]) and r06["summary"]["strict_25_35_pass"],
        str(r06["issues"]),
    )

    # T07: Bắt lỗi Eyeline Mismatch (2 nhân vật đối thoại nhìn cùng hướng hoặc nhìn ống kính khi không CTA)
    t07_doc = {
        "title": "Test sai eyeline",
        "characters": {"CH-1": {"x": -1.0, "y": 0.0}, "CH-2": {"x": 1.0, "y": 0.0}},
        "shots": [
            {"id": "S01", "shot_size": "WS", "refs": ["CH-1", "CH-2"]},
            {"id": "S02", "shot_type": "OTS_A_to_B", "shot_size": "CU", "forced_eyeline_dir": "left", "refs": ["CH-1", "CH-2"]},
            {"id": "S03", "shot_type": "OTS_B_to_A", "shot_size": "CU", "forced_eyeline_dir": "left", "refs": ["CH-1", "CH-2"]},
            {"id": "S04", "shot_type": "SINGLE_A", "shot_size": "MCU", "forced_eyeline_dir": "center", "is_cta": False, "refs": ["CH-1", "CH-2"]},
        ],
    }
    r07 = calculate_dialogue_blocking(t07_doc)
    eye_errs = [i for i in r07["issues"] if i["code"] == "EYELINE_MISMATCH"]
    check("T07: Bắt lỗi sai eyeline (cùng nhìn trái & nhìn thẳng ống kính phi-CTA)", len(eye_errs) >= 2, str(eye_errs))

    # T08: Cho phép nhìn thẳng ống kính (`center`, 0°) khi `is_cta=true`
    t08_doc = {
        "title": "Test CTA hợp lệ",
        "characters": {"CH-1": {"x": -1.0, "y": 0.0}, "CH-2": {"x": 1.0, "y": 0.0}},
        "shots": [
            {"id": "S01", "shot_size": "WS", "refs": ["CH-1", "CH-2"]},
            {"id": "S02", "shot_type": "OTS_A_to_B", "shot_size": "CU", "refs": ["CH-1", "CH-2"]},
            {"id": "S03", "shot_type": "OTS_B_to_A", "shot_size": "CU", "refs": ["CH-1", "CH-2"]},
            {"id": "S04", "shot_type": "SINGLE_A", "shot_size": "MCU", "forced_eyeline_dir": "center", "is_cta": True, "refs": ["CH-1", "CH-2"]},
        ],
    }
    r08 = calculate_dialogue_blocking(t08_doc)
    check(
        "T08: Hợp lệ nhìn thẳng ống kính khi is_cta=true",
        r08["summary"]["passed"] and r08["shots"][3]["eyeline_16x9"]["eyeline_dir"] == "center",
        str(r08["issues"]),
    )

    # T09: Tỷ lệ WS/MLS chuẩn 25%–35% (3/10 = 30.0%)
    t09_shots = [
        {"id": f"S{i:02d}", "shot_size": ("WS" if i == 1 else ("MLS" if i in (5, 10) else "MCU")), "shot_type": ("TWO_SHOT" if i in (1, 5, 10) else ("OTS_A_to_B" if i % 2 == 0 else "OTS_B_to_A")), "refs": ["CH-1", "CH-2", "BO-1"]}
        for i in range(1, 11)
    ]
    r09 = calculate_dialogue_blocking({"title": "Đủ 30 phần trăm", "shots": t09_shots})
    check(
        "T09: Tỷ lệ WS/MLS 3/10 = 30% đạt chuẩn 25%–35%",
        r09["summary"]["ws_mls_count"] == 3 and r09["summary"]["ws_mls_ratio"] == 0.3 and r09["summary"]["strict_25_35_pass"],
        str(r09["summary"]),
    )

    # T10: Bắt lỗi WS/MLS ngoài 25%–35% (1/10 = 10% và 6/10 = 60%) & auto-rebalance về 30%
    t10_low = [{"id": f"S{i:02d}", "shot_size": ("WS" if i == 1 else "CU"), "speaker": ("CH-1" if i % 2 else "CH-2"), "refs": ["CH-1", "CH-2"]} for i in range(1, 11)]
    r10_bad = calculate_dialogue_blocking({"title": "Thiếu cảnh toàn", "shots": t10_low}, auto_rebalance_ws=False)
    r10_fix = calculate_dialogue_blocking({"title": "Tự cân bằng toàn", "shots": t10_low}, auto_rebalance_ws=True)
    check(
        "T10: Bắt lỗi WS/MLS 10% & --auto-rebalance-ws cân về 25%–35%",
        any(i["code"] == "WS_MLS_RATIO_OUT_OF_RANGE" for i in r10_bad["issues"])
        and r10_fix["summary"]["strict_25_35_pass"]
        and 0.25 <= r10_fix["summary"]["ws_mls_ratio"] <= 0.35,
        f"bad={r10_bad['summary']['ws_mls_ratio']}, fix={r10_fix['summary']['ws_mls_ratio']}",
    )

    # T11: Lập lịch tự động từ mảng thoại `turns` (8 lượt -> WS/MLS tự động trong 25%–35%, OTS xen kẽ)
    t11_turns = {
        "title": "Đối thoại phòng khách",
        "brand": "K4",
        "setting": "BO-1",
        "refs": ["CH-MC", "CH-CD", "BO-1"],
        "characters": {
            "CH-MC": {"name": "Mẹ chồng", "x": -1.2, "y": 0.0, "posture": "sitting"},
            "CH-CD": {"name": "Con dâu", "x": 1.2, "y": 0.0, "posture": "standing"},
        },
        "turns": [
            {"speaker": "CH-MC", "listener": "CH-CD", "line": "Con ngồi xuống đây nói chuyện với mẹ."},
            {"speaker": "CH-CD", "listener": "CH-MC", "line": "Dạ con nghe đây ạ."},
            {"speaker": "CH-MC", "listener": "CH-CD", "line": "Sao hôm nay về muộn thế?"},
            {"speaker": "CH-CD", "listener": "CH-MC", "line": "Nay công ty con họp gấp ạ."},
            {"speaker": "CH-MC", "listener": "CH-CD", "line": "Mẹ giữ phần cơm nóng trong bếp rồi."},
            {"speaker": "CH-CD", "listener": "CH-MC", "line": "Con cảm ơn mẹ nhiều lắm."},
            {"speaker": "CH-MC", "listener": "CH-CD", "line": "Rửa tay rồi ra ăn kẻo nguội."},
            {"speaker": "CH-CD", "listener": "CH-MC", "line": "Vâng ạ, con ra ngay."},
        ],
    }
    r11 = calculate_dialogue_blocking(t11_turns)
    check(
        "T11: Tự chuyển turns -> blocking WS/MLS (25%–35%) + OTS đối đáp sạch lỗi",
        r11["summary"]["passed"]
        and r11["summary"]["strict_25_35_pass"]
        and any(s["shot_type"] == "OTS_B_to_A" for s in r11["shots"])
        and any(s["shot_type"] == "OTS_A_to_B" for s in r11["shots"]),
        f"summary={r11['summary']}, issues={r11['issues']}",
    )

    # T12: Tự khóa mặt bàn trống khi thiếu SKU_REF & không bắt nhầm 'lọc nước' / 'hợp đồng'
    t12_doc = {
        "title": "Khóa bàn trống",
        "shots": [
            {"id": "S01", "shot_size": "WS", "refs": ["CH-1", "CH-2", "BO-1"], "action": "CH-1 lọc nước sạch và xem hợp đồng trên bàn."},
            {"id": "S02", "shot_type": "OTS_A_to_B", "shot_size": "CU", "refs": ["CH-1", "CH-2", "BO-1"], "action": "CH-2 đặt hộp sản phẩm và lọ kem lên bàn."},
            {"id": "S03", "shot_type": "OTS_B_to_A", "shot_size": "CU", "refs": ["CH-1", "CH-2", "BO-1"], "action": "CH-1 mỉm cười nhẹ."},
            {"id": "S04", "shot_type": "SINGLE_B", "shot_size": "MCU", "refs": ["CH-1", "CH-2", "BO-1"], "action": "CH-2 gật đầu."},
        ],
    }
    r12 = calculate_dialogue_blocking(t12_doc)
    s01 = r12["shots"][0]
    s02 = r12["shots"][1]
    check(
        "T12: Tự khóa mặt bàn trống, không cắt nhầm lọc/hợp, bắt & quét hộp giả S02",
        s01["empty_table_locked"] is True
        and PACKSHOT_LOCK in s01["prompts"]["9:16"]["prompt"]
        and s01["audit"]["packshot_terms_flagged"] == []
        and "hộp sản phẩm" in s02["audit"]["packshot_terms_flagged"]
        and "hộp sản phẩm" not in s02["prompts"]["9:16"]["prompt"],
        f"s01_flags={s01['audit']['packshot_terms_flagged']}, s02_flags={s02['audit']['packshot_terms_flagged']}",
    )

    # T13: Chấp nhận SP_*_CUTOUT.png thật & từ chối ảnh giả box.png
    t13_doc = {
        "title": "Kiểm SKU thật và giả",
        "brand": "HTPM",
        "shots": [
            {"id": "S01", "shot_size": "WS", "refs": ["CH-CTH", "BO-1", "SP_LTPLUS_CUTOUT.png"], "action": "CH-CTH giới thiệu hộp sản phẩm."},
            {"id": "S02", "shot_type": "OTS_A_to_B", "shot_size": "MCU", "refs": ["CH-CTH", "CH-CD", "box.png"], "action": "CH-CD nhìn bàn."},
            {"id": "S03", "shot_type": "OTS_B_to_A", "shot_size": "MCU", "refs": ["CH-CTH", "CH-CD", "SP_LTPLUS_CUTOUT.png"], "action": "CH-CTH giải thích."},
            {"id": "S04", "shot_type": "SINGLE_B", "shot_size": "CU", "refs": ["CH-CTH", "CH-CD", "SP_LTPLUS_CUTOUT.png"], "action": "CH-CD gật đầu."},
        ],
    }
    r13 = calculate_dialogue_blocking(t13_doc)
    check(
        "T13: SP_LTPLUS_CUTOUT.png tắt khóa bàn trống ([PRODUCT LOCK]); từ chối box.png",
        r13["shots"][0]["has_sku_ref"] is True
        and r13["shots"][0]["empty_table_locked"] is False
        and "[PRODUCT LOCK]" in r13["shots"][0]["prompts"]["9:16"]["prompt"]
        and any(i["code"] == "NON_CUTOUT_PRODUCT_REF" and i["scene_id"] == "S02" for i in r13["issues"]),
        str(r13["issues"]),
    )

    # T14: Cưỡng bức videoMode="reference" & khử trùng tối đa 3 Ingredients
    t14_doc = {
        "title": "Dedup 3 Ingredients",
        "shots": [
            {
                "id": "S01", "shot_size": "WS", "videoMode": "frames",
                "refs": ["CH-1", "ch-1", "@[node:CH-2]", "BO-1", "PR-1", "SP_X_CUTOUT.png"],
                "action": "Hai người đối thoại.",
            }
        ],
    }
    r14 = calculate_dialogue_blocking(t14_doc)
    sh0 = r14["shots"][0]
    check(
        "T14: Khử trùng @mention, kẹp <= 3 Ingredients (ưu tiên SKU_REF) & videoMode=reference",
        sh0["videoMode"] == "reference"
        and len(sh0["ingredients"]) == 3
        and "SP_X_CUTOUT" in sh0["ingredients"]
        and len(sh0["audit"]["duplicates_removed"]) >= 1
        and len(sh0["audit"]["dropped_excess_ingredients"]) >= 2,
        f"ing={sh0['ingredients']}, dups={sh0['audit']['duplicates_removed']}",
    )

    # T15: AVPM khóa 0% Bling / Sparkles / Nha Trang
    t15_doc = {
        "title": "Kiểm AVPM",
        "brand": "AVPM",
        "shots": [
            {"id": "S01", "shot_size": "WS", "setting": "Bếp tại Nha Trang", "refs": ["CH-CH", "CH-2", "SP_AV_CUTOUT.png"], "action": "Ánh sáng Bling-Bling và kim tuyến lấp lánh sparkles."}
        ],
    }
    r15 = calculate_dialogue_blocking(t15_doc)
    low_p = r15["shots"][0]["prompts"]["9:16"]["prompt"].casefold()
    check(
        "T15: AVPM bắt & quét sạch Bling / Sparkles / kim tuyến / Nha Trang (chừa '0% Bling')",
        any(i["code"] == "AVPM_FORBIDDEN_BLING" for i in r15["issues"])
        and "sparkles" not in low_p
        and "kim tuyến" not in low_p
        and "nha trang" not in low_p
        and "0% bling" in low_p,
        f"flags={r15['shots'][0]['audit']['avpm_blocked_terms_flagged']}",
    )

    # T16: Kiểm 5 Vùng Đen Cấm 9:16 (X=54..884, Y=250..1545) + hộp an toàn tự sinh
    t16_doc = {
        "title": "Safe Zone 9:16",
        "shots": [
            {
                "id": "S01", "shot_size": "WS", "refs": ["CH-1", "CH-2"],
                "overlays": [{"label": "Nút phải dưới", "x1": 100, "y1": 900, "x2": 950, "y2": 1400}],
            },
            {
                "id": "S02", "shot_type": "OTS_A_to_B", "shot_size": "CU", "refs": ["CH-1", "CH-2"],
                "overlays": [{"label": "Chuẩn trắng", "x1": 90, "y1": 300, "x2": 860, "y2": 1500}],
            },
        ],
    }
    r16 = calculate_dialogue_blocking(t16_doc)
    sz_errs = [i for i in r16["issues"] if i["code"] == "SAFE_ZONE_9X16_VIOLATION"]
    fb = r16["shots"][1]["safe_zone_9x16"]["subject_face_safe_box"]
    sb = r16["shots"][1]["safe_zone_9x16"]["subtitle_safe_box"]
    check(
        "T16: Bắt vi phạm cột nút Phải-Dưới 9:16 & gợi ý khung mặt/sub nằm trong X=54..884, Y=250..1545",
        len(sz_errs) == 1
        and sz_errs[0]["scene_id"] == "S01"
        and check_9x16_safe_zone_boxes([fb, sb]) == []
        and fb["x1"] >= SAFE_9X16_X_MIN
        and fb["x2"] <= SAFE_9X16_X_MAX_LOWER
        and fb["y1"] >= SAFE_9X16_Y_MIN
        and fb["y2"] <= SAFE_9X16_Y_MAX,
        f"errs={sz_errs}, face_box={fb}",
    )

    # T17: Chuẩn tên <YYMMDD> <Thương hiệu> <tên tiếng Việt> final.mp4 & Ngang\ cho 16:9 + quang học riêng 9:16 vs 16:9
    t17_bad = calculate_dialogue_blocking({
        "title": "Ngọn đèn còn sáng", "brand": "HTPM",
        "output_filename": "HTPM_CHUAN_FINAL.mp4", "horizontal_subdir": "",
        "shots": [{"id": "S01", "shot_size": "WS", "refs": ["CH-1", "CH-2"]}],
    })
    t17_ok = calculate_dialogue_blocking({
        "title": "Ngọn đèn còn sáng", "brand": "HTPM", "date_yymmdd": "261128",
        "shots": [{"id": "S01", "shot_size": "WS", "refs": ["CH-1", "CH-2"]}],
    })
    p9 = t17_ok["shots"][0]["prompts"]["9:16"]
    p16 = t17_ok["shots"][0]["prompts"]["16:9"]
    check(
        "T17: Chuẩn tên YYMMDD tiếng Việt final.mp4 & tách Ngang\\ 16:9 + khoảng cách máy 9:16 > 16:9",
        any(i["code"] == "DELIVERY_NAMING_OR_NGANG_VIOLATION" for i in t17_bad["issues"])
        and p9["output_filename"] == "261128 HTPM Ngọn đèn còn sáng final.mp4"
        and p9["target_subdir"] == ""
        and p16["target_subdir"] == "Ngang\\"
        and t17_ok["shots"][0]["geometry_9x16"]["distance_m"] > t17_ok["shots"][0]["geometry_16x9"]["distance_m"],
        f"9x16={p9['output_filename']}, 16x9_dir={p16['target_subdir']}",
    )

    # T18: CLI end-to-end --dialogue-blocking-json + --out-prompts-json + --strict & sample_k4_storyboard.json
    sample_path = Path(__file__).resolve().parents[1] / "examples" / "sample_k4_storyboard.json"
    with TemporaryDirectory(prefix="v19-ots-test-") as td:
        tmp = Path(td)
        in_p = tmp / "blocking.json"
        out_p = tmp / "prompts.json"
        write_json_atomic(in_p, t11_turns)
        buf_out, buf_err = io.StringIO(), io.StringIO()
        with redirect_stdout(buf_out), redirect_stderr(buf_err):
            rc_ok = main(["--dialogue-blocking-json", str(in_p), "--out-prompts-json", str(out_p), "--strict"])
        written = json.loads(out_p.read_text(encoding="utf-8")) if out_p.is_file() else {}

        bad_in = tmp / "bad.json"
        write_json_atomic(bad_in, t05_doc)
        buf_out2, buf_err2 = io.StringIO(), io.StringIO()
        with redirect_stdout(buf_out2), redirect_stderr(buf_err2):
            rc_strict_fail = main(["--dialogue-blocking-json", str(bad_in), "--out-prompts-json", str(tmp / "bad_out.json"), "--strict"])

        sample_ok = True
        if sample_path.is_file():
            sample_doc = json.loads(sample_path.read_text(encoding="utf-8-sig"))
            r_sample = calculate_dialogue_blocking(sample_doc, brand_override="K4")
            sample_ok = (
                r_sample["summary"]["total_shots"] == 5
                and not any(i["code"] == "AXIS_180_VIOLATION" for i in r_sample["issues"])
                and all(s["empty_table_locked"] for s in r_sample["shots"])
            )

        check(
            "T18: CLI --dialogue-blocking-json + --out-prompts-json + --strict & tương thích sample_k4_storyboard.json",
            rc_ok == 0
            and written.get("summary", {}).get("passed") is True
            and rc_strict_fail == 1
            and sample_ok,
            f"rc_ok={rc_ok}, rc_strict_fail={rc_strict_fail}, sample_ok={sample_ok}",
        )

    print("=== V19 Two-Shot / Over-the-Shoulder & Eyeline Calculator — Self-Test ===")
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
# 8. CLI ARGPARSE
# ═══════════════════════════════════════════════════════════════════════


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Tính toán hình học trục 180°, góc Qua Vai (OTS_A_to_B / OTS_B_to_A), "
            "hướng ánh mắt (eyeline vector) & tỷ lệ 25%–35% WS/MLS cho đối thoại phim AI (V19)."
        ),
    )
    parser.add_argument(
        "--dialogue-blocking-json",
        type=Path,
        help="Đường dẫn tệp JSON blocking / lượt thoại / storyboard đầu vào.",
    )
    parser.add_argument(
        "--out-prompts-json",
        type=Path,
        help="Đường dẫn xuất tệp JSON hình học OTS, eyeline & bộ prompt kép 9:16 / 16:9.",
    )
    parser.add_argument(
        "--brand",
        type=str.upper,
        choices=list(VALID_BRANDS),
        default=None,
        help="Ghi đè nhãn hàng (K4, HTPM, AVPM, GENERAL).",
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
        "--auto-rebalance-ws",
        action="store_true",
        help="Tự động cân bằng lại shot_size để đạt tỷ lệ 25%–35% WS/MLS.",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Trả exit 1 nếu phát hiện lỗi rắc-co trục 180°, eyeline, hộp giả, vùng cấm hoặc tỷ lệ WS/MLS.",
    )
    parser.add_argument(
        "--self-test",
        action="store_true",
        help="Chạy 18 ca kiểm thử chuẩn V19 và in SELF_TEST_OK khi đạt.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    _ensure_utf8_streams()
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.self_test:
        return run_self_test()

    if not args.dialogue_blocking_json:
        parser.error("Cần truyền --dialogue-blocking-json hoặc --self-test.")

    source = args.dialogue_blocking_json.resolve()
    if not source.is_file():
        print(f"LỖI: Không tìm thấy tệp JSON đầu vào: {source}", file=sys.stderr)
        return 2

    try:
        document = json.loads(source.read_text(encoding="utf-8-sig"))
        result = calculate_dialogue_blocking(
            document,
            brand_override=args.brand,
            date_yymmdd=args.date_yymmdd,
            title_vi_override=args.title_vi,
            auto_rebalance_ws=args.auto_rebalance_ws,
        )
        out_path = (args.out_prompts_json or (source.with_name(f"{source.stem}_ots_prompts.json"))).resolve()
        write_json_atomic(out_path, result)
    except json.JSONDecodeError as exc:
        print(f"LỖI: JSON sai cú pháp dòng {exc.lineno}, cột {exc.colno}: {exc.msg}", file=sys.stderr)
        return 2
    except (OSError, UnicodeError, ValueError) as exc:
        print(f"LỖI: {exc}", file=sys.stderr)
        return 2

    s = result["summary"]
    print(
        f"Tính toán OTS & Eyeline V19 [{result['brand']}]: {s['total_shots']} cảnh, "
        f"WS/MLS {s['ws_mls_count']}/{s['total_shots']} ({s['ws_mls_ratio']:.1%}), "
        f"lỗi={s['error_count']} -> {out_path}"
    )
    for issue in result["issues"]:
        print(f"  [{issue['severity'].upper()}] {issue['code']}: {issue['message']}")

    if args.strict and not s["passed"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
