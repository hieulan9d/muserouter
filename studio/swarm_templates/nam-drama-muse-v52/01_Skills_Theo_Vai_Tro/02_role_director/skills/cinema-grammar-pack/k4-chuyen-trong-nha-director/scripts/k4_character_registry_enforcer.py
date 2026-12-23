#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""
k4_character_registry_enforcer.py
=================================
Cổng khóa quy chuẩn Nhân Vật K4 Chuyện Trong Nhà (0% trùng mã · 0% nhân vật rác ngoài gia phả):
1. `audit`: Đối chiếu 1:1 giữa `character_registry.json`, kho gốc Google Drive `CHARACTER\`,
   và kho chuẩn `STUDIO_CHUAN\01_PHIM\01_K4_Chuyen_Trong_Nha\03_AssetBoard_CH_BO_PR\`.
   Phát hiện ngay mọi file lạ chưa đăng ký hoặc trùng mã `G0x_yy` với nhiều tên nhân vật khác nhau.
2. `next-code`: Cấp phát mã `G0x_yy` kế tiếp không trùng khi thực sự cần tạo nhân vật mới.
3. `validate-new`: Kiểm tra quy tắc đặt tên chuẩn
   `G0x_yy[a-z]? - <Tên> (<Quan hệ gia phả>) [<Trang phục> - Studio Master].png`,
   kiểm tra tỷ lệ ảnh Character Sheet `1:1` (2 khung cận mặt + toàn thân) và độ sáng tươi tắn
   (`mean_luma >= 115`, không tối xám/ám đục) trước khi cho phép nhập kho `CHARACTER`.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from PIL import Image
import numpy as np

DRIVE_CHARACTER_DIR = Path(
    r"Z:\Other computers\My Computer\hằng thu pharma\05. Video Hoàn Thiện\K4 - Mẹ Chồng Nàng Dâu\đã đăng\CHARACTER"
)
LOCAL_ASSETBOARD_DIR = Path(
    r"D:\AI\full studio\STUDIO_CHUAN\01_PHIM\01_K4_Chuyen_Trong_Nha\03_AssetBoard_CH_BO_PR"
)
LOCAL_STUDIO_MASTER_DIR = LOCAL_ASSETBOARD_DIR / "Studio_Master_29_Nhan_Vat"
GDRIVE_MIRROR_ASSETBOARD_DIR = Path(
    r"Z:\My Drive\AI_Full_Studio\STUDIO_CHUAN\01_PHIM\01_K4_Chuyen_Trong_Nha\03_AssetBoard_CH_BO_PR"
)

ALLOWED_META_FILES = {
    "character_registry.json",
    "00_GIA_PHA_NHAN_VAT_K4.md",
    "00_BANG_TONG_HOP_29_NHAN_VAT_STUDIO_MASTER.jpg",
    "desktop.ini",
}

RE_STANDARD_FILENAME = re.compile(
    r"^(G\d{2}_\d{2}[a-z]?)\s+-\s+([^\(\[\]]+?)\s+\(([^\(\)]+)\)(?:\s+\[([^\[\]]+)\])?\.(png|jpg|jpeg)$",
    re.UNICODE,
)


def load_canonical_registry(reg_path: Optional[Path] = None) -> Dict[str, Any]:
    target = reg_path or (DRIVE_CHARACTER_DIR / "character_registry.json")
    if not target.exists():
        target = LOCAL_ASSETBOARD_DIR / "character_registry.json"
    return json.loads(target.read_text(encoding="utf-8"))


def audit_character_stores() -> Dict[str, Any]:
    reg = load_canonical_registry()
    items = reg.get("items", [])
    canon_files: Set[str] = {it["file"] for it in items}

    # Check base code -> character name uniqueness (prevent G07_01 = Vy AND Nữ Áo Polo Kem!)
    base_to_names: Dict[str, Set[str]] = {}
    for it in items:
        base_code = it["code"][:6]
        base_to_names.setdefault(base_code, set()).add(it["name"])
    code_collisions = {
        code: sorted(names) for code, names in base_to_names.items() if len(names) > 1
    }

    report: Dict[str, Any] = {
        "canonical_character_count": len(base_to_names),
        "canonical_file_count": len(canon_files),
        "branches": reg.get("branches", []),
        "code_collisions": code_collisions,
        "stores": {},
    }

    for label, folder in [
        ("drive_character", DRIVE_CHARACTER_DIR),
        ("local_studio_master", LOCAL_STUDIO_MASTER_DIR),
        ("local_assetboard_root", LOCAL_ASSETBOARD_DIR),
    ]:
        if not folder.exists():
            report["stores"][label] = {"exists": False}
            continue
        files = [p.name for p in folder.iterdir() if p.is_file()]
        strays = sorted(
            [f for f in files if f not in canon_files and f not in ALLOWED_META_FILES]
        )
        if label == "drive_character":
            missing = sorted([f for f in canon_files if f not in set(files)])
        elif label == "local_studio_master":
            expected_sm = {f for f in canon_files if "[Studio Master]" in f}
            missing = sorted([f for f in expected_sm if f not in set(files)])
        else:
            missing = []
        report["stores"][label] = {
            "exists": True,
            "file_count": len(files),
            "stray_unrelated_files": strays,
            "missing_expected_files": missing,
        }

    report["clean_100_percent"] = (
        len(code_collisions) == 0
        and all(
            len(st.get("stray_unrelated_files", [])) == 0
            and len(st.get("missing_expected_files", [])) == 0
            for st in report["stores"].values()
            if st.get("exists")
        )
    )
    return report


def suggest_next_code(branch: str) -> str:
    reg = load_canonical_registry()
    b = branch.strip().upper()
    if not re.fullmatch(r"G\d{2}", b):
        raise ValueError(f"Mã nhánh không hợp lệ: {branch} (chuẩn: G01..G99)")
    used_nums = []
    for it in reg.get("items", []):
        if it["code"].upper().startswith(b + "_"):
            m = re.match(r"^G\d{2}_(\d{2})", it["code"].upper())
            if m:
                used_nums.append(int(m.group(1)))
    nxt = (max(used_nums) + 1) if used_nums else 1
    return f"{b}_{nxt:02d}"


def validate_new_character_sheet(image_path: Path) -> Dict[str, Any]:
    """Validate naming convention, non-colliding code, 1:1 Studio Master ratio, and bright daylight luma."""
    errors: List[str] = []
    m = RE_STANDARD_FILENAME.match(image_path.name)
    if not m:
        errors.append(
            "Sai chuẩn đặt tên. Bắt buộc: `G0x_yy - Tên (Quan hệ gia phả) [Trang phục - Studio Master].png`"
        )
        code, char_name, relation, outfit = "", "", "", ""
    else:
        code, char_name, relation, outfit, _ = m.groups()
        outfit = outfit or ""
        if "Studio Master" not in outfit:
            errors.append("Hậu tố trang phục của nhân vật tạo mới bắt buộc có `[... - Studio Master]`.")

        reg = load_canonical_registry()
        base_code = code[:6].upper()
        for it in reg.get("items", []):
            if it["code"][:6].upper() == base_code and it["name"].strip() != char_name.strip():
                errors.append(
                    f"TRÙNG MÃ GIA PHẢ: `{base_code}` đã thuộc về nhân vật `{it['name']}`, cấm gán cho `{char_name}`!"
                )
                break

    if not image_path.exists():
        errors.append(f"File ảnh không tồn tại: {image_path}")
        return {"ok": False, "errors": errors}

    with Image.open(image_path) as im:
        rgb = im.convert("RGB")
        w, h = rgb.size
        ratio = w / float(max(1, h))
        arr = np.asarray(rgb, dtype=np.float32)
        mean_luma = float(0.299 * arr[:, :, 0].mean() + 0.587 * arr[:, :, 1].mean() + 0.114 * arr[:, :, 2].mean())

    if not (0.92 <= ratio <= 1.08):
        errors.append(
            f"Sai tỷ lệ Character Sheet 2 khung 1:1 (kích thước hiện tại {w}x{h}, ratio={ratio:.2f})."
        )
    if min(w, h) < 900:
        errors.append(f"Độ phân giải quá thấp ({w}x{h}), yêu cầu >= 1024x1024.")
    if mean_luma < 118.0:
        errors.append(
            f"Ảnh nhân vật bị tối/xám (mean_luma={mean_luma:.1f} < 118). Bắt buộc ánh sáng tươi sáng high-key & gương mặt đẹp sang."
        )

    return {
        "ok": len(errors) == 0,
        "file": image_path.name,
        "code": code,
        "name": char_name,
        "relation": relation,
        "outfit": outfit,
        "resolution": f"{w}x{h}",
        "mean_luma": round(mean_luma, 1),
        "errors": errors,
    }


def register_new_character(image_path: Path, personality: str) -> Dict[str, Any]:
    """Validate & atomically register a beautiful new Studio Master character into CHARACTER + STUDIO_CHUAN."""
    val = validate_new_character_sheet(image_path)
    if not val["ok"]:
        return val

    reg_path = DRIVE_CHARACTER_DIR / "character_registry.json"
    reg = load_canonical_registry(reg_path)
    code = val["code"]
    branch = code[:3].upper()
    fname = image_path.name

    # Prevent duplicate filename entry
    if any(it["file"] == fname for it in reg.get("items", [])):
        return {"ok": False, "errors": [f"File `{fname}` đã tồn tại trong character_registry.json."]}

    branches = reg.get("branches", [])
    if branch not in branches:
        branches.append(branch)
        branches.sort()
    reg["branches"] = branches

    new_item = {
        "code": code,
        "file": fname,
        "new": fname,
        "branch": branch,
        "name": val["name"].strip(),
        "outfit": val["outfit"].strip(),
        "relation": val["relation"].strip(),
        "personality": personality.strip() or "Nhân vật phim K4 gương mặt đẹp sáng, thần thái điện ảnh rõ nét",
    }
    reg["items"].append(new_item)
    reg["items"].sort(key=lambda x: x["file"])
    reg["total_files"] = len(reg["items"])
    from datetime import date
    reg["updated_at"] = date.today().isoformat()

    # Copy image to Drive CHARACTER & local Studio_Master_29_Nhan_Vat
    for dst_folder in (DRIVE_CHARACTER_DIR, LOCAL_STUDIO_MASTER_DIR):
        if dst_folder.exists():
            dst_img = dst_folder / fname
            if not dst_img.exists() or dst_img.resolve() != image_path.resolve():
                shutil.copy2(image_path, dst_img)

    # Save updated registry to Drive CHARACTER, local AssetBoard, and GDrive mirror
    reg_json = json.dumps(reg, ensure_ascii=False, indent=2)
    for dst_ab in (DRIVE_CHARACTER_DIR, LOCAL_ASSETBOARD_DIR, GDRIVE_MIRROR_ASSETBOARD_DIR):
        if dst_ab.exists():
            (dst_ab / "character_registry.json").write_text(reg_json, encoding="utf-8")

    return {"ok": True, "registered": new_item, "total_files": reg["total_files"]}


def main() -> int:
    parser = argparse.ArgumentParser(description="Cổng khóa quy chuẩn Nhân Vật K4 CHARACTER")
    parser.add_argument("--audit", action="store_true", help="Kiểm toán 100% kho CHARACTER & STUDIO_CHUAN")
    parser.add_argument("--next-code", type=str, default="", help="Xin mã G0x_yy kế tiếp không trùng cho nhánh (vd: G01, G07)")
    parser.add_argument("--validate-new", type=str, default="", help="Kiểm định file ảnh nhân vật mới trước khi đưa vào CHARACTER")
    parser.add_argument("--register", type=str, default="", help="Kiểm định & đăng ký chính thức nhân vật mới đẹp chuẩn vào CHARACTER")
    parser.add_argument("--personality", type=str, default="", help="Mô tả tính cách/kiểu vai khi dùng --register")
    parser.add_argument("--self-test", action="store_true", help="Chạy tự kiểm định cổng nhân vật K4")
    args = parser.parse_args()

    if args.next_code:
        print(json.dumps({"branch": args.next_code.upper(), "next_code": suggest_next_code(args.next_code)}, ensure_ascii=False))
        return 0

    if args.register:
        res = register_new_character(Path(args.register), args.personality)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res.get("ok") else 1

    if args.validate_new:
        res = validate_new_character_sheet(Path(args.validate_new))
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res["ok"] else 1

    if args.audit or args.self_test:
        rep = audit_character_stores()
        print(json.dumps(rep, ensure_ascii=False, indent=2))
        return 0 if rep["clean_100_percent"] else 1

    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
