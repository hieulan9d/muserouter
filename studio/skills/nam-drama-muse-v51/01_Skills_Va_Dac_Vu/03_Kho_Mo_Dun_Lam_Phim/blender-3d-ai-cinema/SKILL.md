---
name: blender-3d-ai-cinema
description: "Dựng sân khấu 3D thô trong Blender 5.3 bằng Python để khóa góc máy Toàn/Trung/Cận (0% lệch trục 180°, mặt bàn sạch), xuất ảnh bố cục 9:16 và 16:9 rồi đẩy qua ChatGPT Plus tạo ảnh phim/TVC chân thực và Gemini Pro / Google Flow Thành phần."
---

# Blender 3D × AI Cinema Pipeline (Full Studio)

Quy trình 4 bước kiểm soát tuyệt đối góc máy, vị trí nhân vật và đạo cụ cho **Phim K4 / K5** và **TVC Sản Phẩm (HTPM, An Vượng, MS Nội Thất)**:

1. **AI Đạo diễn:** Chia cảnh `T / Tr / C` (giữ `25%–35%` cảnh Toàn `WS` / `MLS`, khóa trục `180°`, không để hộp trắng giả trên bàn).
2. **Blender 5.3 Headless (`scripts/blender_scene_helper.py`):** Dựng nhanh không gian 3D (`k4_living_room`, `table_consultation`, `product_podium`), đặt nhân vật/sản phẩm và render `BLENDER_EEVEE` (`1080×1920` dọc & `1920×1080` ngang nếu cần vào `Ngang\`).
3. **ChatGPT Plus (`ai_ref_video.py`):** Mặc định dùng `chatgpt::chatgpt-image` trên Brave `:9333` kèm `reference_node_ids` là ảnh 3D Blender + ảnh mặt nhân vật / `SP_*_CUTOUT.png` thật để biến khối 3D thành ảnh phim chân thực (`ZERO text`, tự xóa chat tạm).
4. **Video AI (`Gemini Web Ultra-First → Pro u/0..u/9` → `Google Flow Thành phần Omni 1.1→1.2`):** Đưa ảnh chân thực vừa tạo làm `reference` để tạo clip `10s / 15s` hoặc `3s–8s` bám sát bố cục 3D.

---

## Công Cụ Tự Động Hóa

Script: [`scripts/blender_scene_helper.py`](scripts/blender_scene_helper.py)

### Kiểm tra nhanh
```powershell
python -X utf8 "scripts\blender_scene_helper.py" --self-test
```

### Render bộ 4 góc máy 3D đồng nhất cho bất kỳ bối cảnh nào (`--custom-scene-json`, xuất từ V49 Director OS)
```powershell
& "C:\Program Files\Blender Foundation\Blender 5.3\blender.exe" -b -P "scripts\blender_scene_helper.py" -- --custom-scene-json "bo1_3d.json" --ratio 9:16 --out-dir "d:\AI\full studio\03_Du_An\<slug>\3d_refs"
```

### Render bộ góc máy chuẩn từ preset có sẵn
```powershell
& "C:\Program Files\Blender Foundation\Blender 5.3\blender.exe" -b -P "scripts\blender_scene_helper.py" -- --preset k4_living_room --ratio 9:16 --out-dir "d:\AI\full studio\03_Du_An\<slug>\3d_refs"
```

Các preset có sẵn:
- `k4_living_room`: Phòng khách gia đình 2 nhân vật đối diện qua bàn trà trống + 3 góc máy (`WS` Toàn, `OTS_A` Qua vai trái, `OTS_B` Qua vai phải).
- `k4_restaurant_alley`: Hẻm sau nhà hàng có bồn rửa inox + 4 góc nhìn đồng nhất (`BO1A..D`).
- `table_consultation`: Bàn tư vấn dược sĩ ngồi đối diện camera (`MS` Trung + `CU` Cận bàn).
- `product_podium`: Bục trưng bày sản phẩm 3 góc (`FRONT`, `HERO_45`, `TOP_ANGLE`) cho TVC HTPM / AVPM.

---

## Quy Tắc Bắt Buộc Khi Kết Hợp AI
- **Mặt bàn luôn sạch trong blockout 3D** nếu cảnh thoại không truyền `SKU_REF` thật vào Google Flow/Gemini.
- **Ưu tiên ChatGPT Plus** chuyển ảnh 3D → ảnh thật trước khi đưa sang video AI.
- Khi xuất bản ngang `16:9` cho TVC/Phim, lưu vào thư mục `Ngang\` theo quy chuẩn Full Studio.
