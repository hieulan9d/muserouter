# -*- coding: utf-8 -*-
"""
Quy chuan Vung An Toan Video Doc 9:16 (1080x1920) dung chung ca TikTok & Facebook/IG Reels.
Cam tuyet doi dat bat ky Text, Phu de, The UI, Sticker, Logo, Khung Showcase USP hay Endcard
cham vao 5 Vung Den Cam (UI che khuat cua TikTok + Reels) va BAT BUOC CAN GIUA DOI XUNG TRUC X = 540:
  - Tren dinh (Top Black):       Y = 0 .. 248 px      (CapCut Y > +0.742)
  - Duoi day (Bottom Black):     Y = 1548 .. 1920 px  (CapCut Y < -0.612, cao 372px tu day len)
  - Le trai (Left Black):        X = 0 .. 52 px       (CapCut X < -0.904)
  - Le phai nua tren (Y<860):    X = 1026 .. 1080 px  (CapCut X > +0.900)
  - Cot nut tuong tac Phai-Duoi (Y = 860 .. 1548 px):
                                 X = 886 .. 1080 px   (CapCut X > +0.641, rong 194px ben phai)

Khung Trang An Toan doi xung tam X = 540 (bo so duy nhat thong nhat toan Studio):
  - Nua tren (Y = 254 .. 856 px):    X = 110 .. 970 px (rong <= 860px, tam X = 540px / CapCut X = 0.0)
  - Nua duoi (Y = 864 .. 1542 px):   X = 200 .. 880 px (rong <= 680px, tam X = 540px / CapCut X = 0.0; <= 1460px khi gan Gio Hang Vang)
  - CAM TUYET DOI dat lech trai cx = 469 hay CapCut transform.x = -0.13!
"""
import json
import os
import sys
import numpy as np
from PIL import Image

W_9X16 = 1080
H_9X16 = 1920
CENTER_X_9X16 = 540

# 5 Vung Den Cam (bien vat ly cua UI TikTok & Reels)
FORBIDDEN_TOP_Y = 248
FORBIDDEN_BOTTOM_Y = 1548
FORBIDDEN_LEFT_X = 52
FORBIDDEN_RIGHT_UPPER_X = 1026
FORBIDDEN_RIGHT_LOWER_X = 886

# Khung An Toan Thong Nhat Toan Studio (tam doi xung X = 540)
SAFE_TOP_Y = 254
SAFE_SPLIT_Y = 860
SAFE_BOTTOM_Y = 1542
SAFE_BOTTOM_CART_Y = 1460
SAFE_LEFT_X = 54
SAFE_RIGHT_UPPER_X = 1024
SAFE_RIGHT_LOWER_X = 884  # Tranh cot Avatar/Tim/Comment/Share/Dia nhac TikTok & Reels

SYMMETRIC_UPPER_LEFT_X = 110
SYMMETRIC_UPPER_RIGHT_X = 970
SYMMETRIC_UPPER_MAX_W = 860

SYMMETRIC_LOWER_LEFT_X = 200
SYMMETRIC_LOWER_RIGHT_X = 880
SYMMETRIC_LOWER_MAX_W = 680


def max_safe_right_x(y2: float) -> int:
    """Tra ve toa do X phai toi da cho phep dua theo mep duoi y2 cua hop chu/lop phu."""
    return SAFE_RIGHT_LOWER_X if y2 > SAFE_SPLIT_Y else SAFE_RIGHT_UPPER_X


def max_symmetric_width_9x16(y2: float) -> int:
    """Tra ve be rong toi da de hop dat tam X=540 van khong cham cot nut ben phai."""
    return SYMMETRIC_LOWER_MAX_W if y2 > SAFE_SPLIT_Y else SYMMETRIC_UPPER_MAX_W


def is_box_safe_9x16(
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    require_center_x540: bool = False,
    has_yellow_cart: bool = False,
) -> tuple[bool, list[str]]:
    """Kiem tra khung chu nhat [x1, y1, x2, y2] tren canvas 1080x1920 co vi pham vung den hoac lech tam X=540 khong."""
    reasons = []
    bottom_lim = SAFE_BOTTOM_CART_Y if has_yellow_cart else SAFE_BOTTOM_Y
    if x1 < SAFE_LEFT_X:
        reasons.append(f"Vi pham le trai den: x1={x1:.0f} < {SAFE_LEFT_X}px")
    if y1 < SAFE_TOP_Y:
        reasons.append(f"Vi pham vung den tren dinh: y1={y1:.0f} < {SAFE_TOP_Y}px")
    if y2 > bottom_lim:
        reasons.append(f"Vi pham vung den day (Caption/Gio hang): y2={y2:.0f} > {bottom_lim}px")
    lim_rx = max_safe_right_x(y2)
    if x2 > lim_rx:
        zone_name = "cot nut TikTok/Reels ben phai" if y2 > SAFE_SPLIT_Y else "le phai tren"
        reasons.append(f"Vi pham {zone_name}: x2={x2:.0f} > {lim_rx}px (tai y2={y2:.0f})")
    if require_center_x540:
        cx = (x1 + x2) / 2.0
        if abs(cx - CENTER_X_9X16) > 8.0:
            reasons.append(f"Vi pham can giua doi xung X=540: cx={cx:.1f}px (cam lech trai 469px)")
    return (len(reasons) == 0, reasons)


def clamp_box_symmetric_9x16(
    cx: float,
    cy: float,
    w: float,
    h: float,
    has_yellow_cart: bool = False,
) -> tuple[int, int, int, int]:
    """
    Ep hop (cx, cy, w, h) nam gon 100% trong Vung Trang An Toan va LUON GIU TAM DOI XUNG X = 540
    (thu hep be rong ve <= 680px o nua duoi hoac <= 860px o nua tren thay vi keo tam lech sang 469px!).
    Tra ve (cx_540, cy_clamped, w_clamped, h_clamped).
    """
    bottom_lim = SAFE_BOTTOM_CART_Y if has_yellow_cart else SAFE_BOTTOM_Y
    max_h = bottom_lim - SAFE_TOP_Y
    h_out = min(float(h), float(max_h))
    half_h = h_out / 2.0
    cy_out = max(SAFE_TOP_Y + half_h, min(bottom_lim - half_h, float(cy)))
    max_w = max_symmetric_width_9x16(cy_out + half_h)
    w_out = min(float(w), float(max_w))
    return CENTER_X_9X16, int(round(cy_out)), int(round(w_out)), int(round(h_out))


def clamp_box_to_safe_zone_9x16(cx: float, cy: float, w: float, h: float) -> tuple[int, int]:
    """
    Giữ tương thích API (cx, cy) nhưng TUYỆT ĐỐI KHÔNG kéo tâm sang trái 469px cho hộp căn giữa:
    luôn trả về tâm đối xứng X = 540 (người gọi cần thu hẹp width về <= 680px ở nửa dưới qua clamp_box_symmetric_9x16).
    """
    cx_sym, cy_sym, _, _ = clamp_box_symmetric_9x16(cx, cy, w, h)
    return cx_sym, cy_sym


def px_to_capcut_norm(cx: float, cy: float) -> tuple[float, float]:
    """Chuyen tam pixel (1080x1920) sang toa do CapCut transform (x, y) trong doan [-1.0, +1.0]."""
    nx = (cx / (W_9X16 / 2.0)) - 1.0
    ny = 1.0 - (cy / (H_9X16 / 2.0))
    return round(nx, 4), round(ny, 4)


def audit_rgba_overlay_safe_zone(rgba_img: Image.Image, alpha_thresh: int = 16) -> tuple[bool, dict]:
    """Kiem tra anh PNG lop phu RGBA 1080x1920 xem co pixel hien thi nao tran vao 5 Vung Den Cam khong."""
    im = rgba_img.convert("RGBA")
    if im.size != (W_9X16, H_9X16):
        im = im.resize((W_9X16, H_9X16), Image.Resampling.NEAREST)
    alpha = np.array(im)[:, :, 3] > alpha_thresh

    forbidden = np.zeros((H_9X16, W_9X16), dtype=bool)
    forbidden[:SAFE_TOP_Y, :] = True
    forbidden[SAFE_BOTTOM_Y:, :] = True
    forbidden[:, :SAFE_LEFT_X] = True
    forbidden[:SAFE_SPLIT_Y, SAFE_RIGHT_UPPER_X:] = True
    forbidden[SAFE_SPLIT_Y:SAFE_BOTTOM_Y, SAFE_RIGHT_LOWER_X:] = True

    viol = int(np.sum(alpha & forbidden))
    total = int(np.sum(alpha))
    bbox = None
    cx_measured = None
    ys, xs = np.where(alpha)
    if len(xs) > 0:
        x1, x2 = int(xs.min()), int(xs.max())
        y1, y2 = int(ys.min()), int(ys.max())
        bbox = [x1, y1, x2, y2]
        cx_measured = round((x1 + x2) / 2.0, 1)
    return (
        viol == 0,
        {
            "violating_pixels": viol,
            "total_opaque_pixels": total,
            "bbox": bbox,
            "measured_cx": cx_measured,
        },
    )


def audit_media_path(media_path: str) -> tuple[bool, dict]:
    """Kiem tra tep anh hoac video 9:16 truyen tu CLI / MCP audit_safe_zone_9x16."""
    if not media_path or not os.path.isfile(media_path):
        return False, {"error": f"Khong tim thay tep: {media_path}"}
    ext = os.path.splitext(media_path)[1].lower()
    if ext in (".png", ".webp", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff"):
        with Image.open(media_path) as raw_im:
            orig_size = list(raw_im.size)
            ok, details = audit_rgba_overlay_safe_zone(raw_im)
        details["media_type"] = "image"
        details["orig_size"] = orig_size
        details["path"] = media_path
        return ok, details

    if ext in (".mp4", ".mov", ".mkv", ".webm"):
        try:
            import cv2  # type: ignore
        except Exception as exc:
            return False, {"error": f"Khong the doc video (thieu cv2): {exc}", "path": media_path}
        cap = cv2.VideoCapture(media_path)
        if not cap.isOpened():
            return False, {"error": f"Khong mo duoc video: {media_path}"}
        try:
            w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
            h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
            frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        finally:
            cap.release()
        is_9x16 = (w > 0 and h > 0 and abs((w / h) - (9.0 / 16.0)) <= 0.03)
        return is_9x16, {
            "media_type": "video",
            "path": media_path,
            "width": w,
            "height": h,
            "frames": frames,
            "is_9x16": is_9x16,
            "note": "Video 9:16 hop le ve khung hinh; dung video_qc_gate.py inspect de soi overlay chi tiet tung cu cat.",
        }

    return False, {"error": f"Dinh dang khong ho tro: {ext}", "path": media_path}


def _run_self_test() -> int:
    # 1. Kiem thu clamp_box_to_safe_zone_9x16 KHONG BAO GIO keo tam ve 469
    for w in (600, 680, 700, 800, 900):
        cx, cy = clamp_box_to_safe_zone_9x16(540, 1400, w, 140)
        assert cx == 540, f"Expected cx=540 for w={w}, got {cx}"
        assert SAFE_TOP_Y <= cy <= SAFE_BOTTOM_Y
        scx, scy, sw, sh = clamp_box_symmetric_9x16(540, 1400, w, 140)
        assert scx == 540 and sw <= SYMMETRIC_LOWER_MAX_W, f"Got ({scx},{scy},{sw},{sh})"
        ok_b, reasons = is_box_safe_9x16(scx - sw / 2, scy - sh / 2, scx + sw / 2, scy + sh / 2, require_center_x540=True)
        assert ok_b, f"Symmetric clamped box failed: {reasons}"

    # 2. Kiem thu anh do phu kin toan khung -> BAT BUOC FAIL
    red_full = Image.new("RGBA", (W_9X16, H_9X16), (255, 0, 0, 255))
    ok_red, det_red = audit_rgba_overlay_safe_zone(red_full)
    assert not ok_red and det_red["violating_pixels"] > 0

    # 3. Kiem thu anh overlay trong suot chi ve trong vung an toan X=200..880, Y=1100..1300 -> PASS
    clean = Image.new("RGBA", (W_9X16, H_9X16), (0, 0, 0, 0))
    arr = np.array(clean)
    arr[1100:1300, 200:880] = (255, 255, 255, 255)
    ok_clean, det_clean = audit_rgba_overlay_safe_zone(Image.fromarray(arr, "RGBA"))
    assert ok_clean and det_clean["violating_pixels"] == 0 and abs(det_clean["measured_cx"] - 540.0) <= 1.0

    print(json.dumps({"self_test": "PASS", "red_violating_pixels": det_red["violating_pixels"], "clean_cx": det_clean["measured_cx"]}, ensure_ascii=False))
    return 0


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    args = sys.argv[1:]
    if not args or args[0] in ("-h", "--help"):
        print("Usage: python safe_zone_9x16.py <media_path> | --self-test")
        return 2
    if args[0] == "--self-test":
        return _run_self_test()
    ok, details = audit_media_path(args[0])
    print(json.dumps({"ok": ok, **details}, ensure_ascii=False, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
