#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""K4 Character Cast Bible Guard — V8.5.

Quản lý hồ sơ DNA nhân vật khóa cứng cho phim ngắn / drama K4 trên Google Flow:
  - Khóa cứng khuôn mặt, kiểu tóc, vóc dáng, trang phục và trục không gian
    cho dàn nhân vật chuẩn (Mẹ chồng, Con dâu, Chủ tịch Hằng, Chị Hằng, Cụ Bố…)
    cùng danh sách cast mở rộng nạp từ tệp JSON (--cast-json).
  - Tự động nhận diện nhân vật trong cảnh (theo mã CH-* hoặc tên tiếng Việt)
    và nhúng đầy đủ khối khóa không gian / trang phục / continuity vào prompt.
  - Kiểm tra nghiêm ngặt luật chống hộp giả (Anti-Fake Packshot Guard):
    bắt lỗi ngay (exit 1) nếu prompt nhắc đến hộp, lọ, chai, gói, bao bì,
    nhãn hiệu hoặc sản phẩm khi thiếu ảnh tham chiếu SKU_REF / SP_* trong --refs.

Ví dụ:
  python -X utf8 k4_character_cast_bible_guard.py --self-test
  python -X utf8 k4_character_cast_bible_guard.py ^
      --scene-text "CH-MC ngồi bên trái bàn trà, nhìn CH-CD đứng ở cửa." ^
      --refs CH-MC CH-CD BO-1 ^
      --out-prompt locked_prompt.txt
  python -X utf8 k4_character_cast_bible_guard.py ^
      --cast-json cast.json ^
      --scene-text "CH-CTH trao hộp sản phẩm cho CH-CD." ^
      --refs CH-CTH CH-CD BO-1 SKU_REF-HTPM01 ^
      --out-prompt locked_prompt.txt
"""

from __future__ import annotations

import argparse
import io
import json
import re
import sys
import tempfile
import textwrap
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple
from unicodedata import normalize


def _ensure_utf8_streams() -> None:
    """Bảo đảm stdout/stderr xuất UTF-8 an toàn trên Windows."""
    for _stream in (sys.stdout, sys.stderr):
        if hasattr(_stream, "reconfigure"):
            try:
                _stream.reconfigure(encoding="utf-8", errors=_stream.errors)
            except (OSError, ValueError):
                pass


def _nfc(text: str) -> str:
    return normalize("NFC", text.strip()) if isinstance(text, str) else ""


# ═══════════════════════════════════════════════════════════════════════
# 1. HỒ SƠ DNA NHÂN VẬT KHÓA CỨNG (CAST BIBLE)
# ═══════════════════════════════════════════════════════════════════════

@dataclass(frozen=True)
class CharacterDNA:
    """Hồ sơ DNA bất biến của một nhân vật phim ngắn AI K4."""

    code: str
    name_vi: str
    role: str
    gender: str
    age_range: str
    face_lock: str
    hair_lock: str
    build_lock: str
    costume_default: str
    costume_variants: Tuple[str, ...] = ()
    space_lock_default: str = ""
    mannerisms: str = ""
    voice_tone: str = ""
    aliases: Tuple[str, ...] = ()


DEFAULT_CAST: Dict[str, CharacterDNA] = {
    "CH-MC": CharacterDNA(
        code="CH-MC",
        name_vi="Mẹ chồng",
        role="Mẹ chồng — tuyến trung tâm drama gia đình K4",
        gender="Nữ",
        age_range="55-65",
        face_lock=(
            "Phụ nữ Việt Nam trung niên, khuôn mặt phúc hậu nhưng nghiêm nghị, "
            "nếp nhăn tự nhiên quanh khóe mắt, lông mày rõ nét, ánh mắt sắc sảo"
        ),
        hair_lock="Tóc ngắn ngang gáy hoặc búi thấp gọn gàng, màu nâu đen điểm sợi bạc nhẹ",
        build_lock="Thân hình trung bình đậm nhẹ, vai thẳng, tư thế đứng vững chãi",
        costume_default="Áo bà ba lụa hoặc bộ đồ trung niên nền nã tối màu (nâu trầm / xanh than), quần lụa đen",
        costume_variants=(
            "Áo khoác len mỏng màu be khi ở sân buổi sáng",
            "Đồ bộ lụa tối màu khi cảnh sinh hoạt đêm trong nhà",
        ),
        space_lock_default=(
            "Ưu tiên giữ trục ngồi/đứng ổn định tại ghế chính phòng khách hoặc bàn ăn; "
            "giữ nguyên hướng nhìn và khoảng cách giao tiếp trước–sau giữa các cảnh"
        ),
        mannerisms="Hay chắp tay sau lưng khi đi, nhíu mày suy nghĩ, nói chậm rãi dứt khoát",
        voice_tone="Giọng trầm chắc, uy quyền, đôi lúc lạnh nhưng ẩn nội tâm thương con",
        aliases=("Bà mẹ chồng",),
    ),
    "CH-CD": CharacterDNA(
        code="CH-CD",
        name_vi="Con dâu",
        role="Con dâu — nhân vật đối trọng giàu cảm xúc K4",
        gender="Nữ",
        age_range="25-32",
        face_lock=(
            "Phụ nữ Việt Nam trẻ, khuôn mặt trái xoan thanh tú, mắt to hiền, "
            "làn da tự nhiên trang điểm rất nhẹ, biểu cảm nhẫn nhịn"
        ),
        hair_lock="Tóc đen dài tự nhiên, buộc đuôi ngựa thấp hoặc xõa gọn sau vai",
        build_lock="Dáng người thanh mảnh, chiều cao trung bình",
        costume_default="Áo sơ mi cổ đức hoặc áo kiểu đơn giản màu pastel nhạt, quần vải sáng màu",
        costume_variants=(
            "Tạp dề vải đơn sắc mặc ngoài khi ở khu vực bếp",
            "Đầm công sở thanh lịch khi đi làm / tiếp khách",
            "Áo thun trơn dài tay ở nhà buổi tối",
        ),
        space_lock_default=(
            "Đứng hoặc ngồi ở phía đối diện trục giao tiếp với Mẹ chồng; "
            "giữ rõ vị trí vào cửa, bàn bếp hoặc mép ghế không đảo trục trái/phải"
        ),
        mannerisms="Hay cúi nhẹ đầu lắng nghe, mím môi kiềm nén cảm xúc, thao tác tay cẩn trọng",
        voice_tone="Giọng nhẹ, truyền cảm, hơi nghẹn khi ấm ức nhưng vẫn lễ phép",
        aliases=("Nàng dâu",),
    ),
    "CH-CTH": CharacterDNA(
        code="CH-CTH",
        name_vi="Chủ tịch Hằng",
        role="Chủ tịch Hằng — nữ doanh nhân lãnh đạo bản lĩnh (HTPM)",
        gender="Nữ",
        age_range="38-48",
        face_lock=(
            "Phụ nữ Việt Nam sắc sảo rạng rỡ, thần thái tự tin đĩnh đạc, "
            "nụ cười điềm tĩnh, trang điểm thanh lịch chuẩn doanh nhân"
        ),
        hair_lock="Tóc uốn cúp gọn hoặc búi cao sang trọng, màu nâu đen bóng mượt",
        build_lock="Thân hình cân đối, vai thẳng, phong thái đứng và ngồi chuẩn mực",
        costume_default="Blazer / vest thiết kế cao cấp (camel, kem, đen hoặc hồng ruby), sơ mi lụa bên trong",
        costume_variants=(
            "Áo dài cách tân thanh lịch trong cảnh sự kiện / tri ân",
            "Trang phục smart-casual tinh tế khi tư vấn chia sẻ gần gũi",
        ),
        space_lock_default=(
            "Tâm điểm khung hình hoặc ngồi ngay ngắn phía bàn làm việc / bàn tư vấn; "
            "giữ góc nhìn thẳng ống kính hoặc hướng về nhân vật đối thoại"
        ),
        mannerisms="Ánh mắt nhìn thẳng dứt khoát, cử chỉ tay mở vừa phải, giọng nói truyền lực",
        voice_tone="Giọng trung ấm, vang rõ, chắc nịch và truyền cảm hứng",
        aliases=("Chị Hằng", "CT Hằng"),
    ),
    "CH-CH": CharacterDNA(
        code="CH-CH",
        name_vi="Chị Hằng",
        role="Chị Hằng — dược sĩ / chuyên gia tư vấn sức khỏe tận tâm (AVPM)",
        gender="Nữ",
        age_range="30-38",
        face_lock=(
            "Phụ nữ Việt Nam hiền hòa tươi tắn, khuôn mặt cân đối đúng anchor face, "
            "ánh mắt thân thiện tin cậy, nụ cười tự nhiên không lố"
        ),
        hair_lock="Tóc dài ngang vai hoặc buộc nửa đầu gọn gàng, màu nâu hạt dẻ tự nhiên",
        build_lock="Vóc dáng cân đối khỏe mạnh đúng tỷ lệ body anchor",
        costume_default="Áo blouse trắng dược sĩ cài cúc gọn gàng bên ngoài áo thun/sơ mi sáng",
        costume_variants=(
            "Trang phục đời thường thanh lịch đồng bộ theo vòng xoay trang phục AVPM",
        ),
        space_lock_default=(
            "Đứng/ngồi tại quầy tư vấn hoặc gian bếp đời thường; ánh sáng tự nhiên sạch, "
            "0% kim tuyến bling-bling, giữ nguyên tỷ lệ cơ thể và bối cảnh"
        ),
        mannerisms="Gật đầu đồng cảm khi nghe, cử chỉ tay minh họa rõ ràng chậm rãi",
        voice_tone="Giọng ấm áp, rõ chữ, chân thành và dễ tạo niềm tin",
        aliases=("Dược sĩ Hậu",),
    ),
    "CH-CB": CharacterDNA(
        code="CH-CB",
        name_vi="Cụ Bố",
        role="Cụ Bố — bậc cao niên hiền hậu, điểm tựa cảm xúc gia đình",
        gender="Nam",
        age_range="70-82",
        face_lock=(
            "Cụ ông Việt Nam gầy phúc hậu, nếp nhăn sâu tự nhiên ở trán và khóe miệng, "
            "đôi mắt hiền từ sâu lắng"
        ),
        hair_lock="Tóc bạc trắng thưa gọn, chải lật tự nhiên ra sau",
        build_lock="Thân hình gầy nhỏ, lưng hơi còng nhẹ theo tuổi tác, bước đi chậm rãi",
        costume_default="Áo sơ mi vải thô hoặc áo cổ tàu màu xám/be nhạt, quần vải rộng tối màu, dép giản dị",
        costume_variants=(
            "Áo gile len mỏng màu nâu/xám khi cảnh sáng sớm hoặc trời lạnh",
        ),
        space_lock_default=(
            "Ngồi bên cạnh bàn trà hoặc hiên nhà ánh sáng ấm; giữ đúng chiều cao thấp hơn "
            "nhân vật đứng cạnh để đảm bảo tương quan tỷ lệ thật"
        ),
        mannerisms="Đặt hai tay lên gối khi ngồi, nói chậm, hay nhìn xa lắng nghe con cháu",
        voice_tone="Giọng hơi khàn ấm, chậm rãi, xúc động nhẹ ở câu chốt tình cảm",
        aliases=("Cụ ông", "Ông nội"),
    ),
    "CH-BC": CharacterDNA(
        code="CH-BC",
        name_vi="Bố chồng",
        role="Bố chồng — người chồng trầm tính, hay đứng ra hòa giải",
        gender="Nam",
        age_range="58-68",
        face_lock="Khuôn mặt vuông chữ điền khắc khổ, lông mày rậm, nếp nhăn vừa phải",
        hair_lock="Tóc muối tiêu cắt ngắn gọn gàng",
        build_lock="Thân hình trung bình vững, vai hơi xuôi",
        costume_default="Áo polo hoặc áo sơ mi cộc tay màu trung tính, quần tây tối màu",
        costume_variants=(),
        space_lock_default="Ngồi cạnh Mẹ chồng hoặc ở góc bàn gia đình, không che khuất tuyến chính",
        mannerisms="Hay thở dài nhẹ, đặt chén trà xuống bàn rồi mới cất lời",
        voice_tone="Giọng trầm ít lời nhưng nặng ký",
    ),
    "CH-EC": CharacterDNA(
        code="CH-EC",
        name_vi="Em chồng",
        role="Em chồng — trẻ trung, bộc trực, dễ tạo nút thắt drama",
        gender="Nữ",
        age_range="20-26",
        face_lock="Khuôn mặt trẻ trung lanh lợi, mắt sáng, biểu cảm nhanh nhạy",
        hair_lock="Tóc dài thẳng hoặc uốn lơi ngang lưng, màu nâu sáng hoặc đen",
        build_lock="Dáng người nhỏ nhắn nhanh nhẹn",
        costume_default="Áo thun trẻ trung hoặc áo kiểu gọn, quần jean dài, giày sneaker",
        costume_variants=("Đồ bộ ở nhà trẻ trung khi cảnh sinh hoạt tối",),
        space_lock_default="Xuất hiện lệch bên với trục Mẹ chồng–Con dâu, không lấn tâm khung hình chính",
        mannerisms="Khoanh tay, lắc nhẹ đầu, nói nhanh bộc trực",
        voice_tone="Giọng cao, nhanh, rõ cá tính trẻ",
    ),
    "CH-CU": CharacterDNA(
        code="CH-CU",
        name_vi="Cô Út",
        role="Cô Út — em gái mẹ chồng, sắc sảo, thực tế",
        gender="Nữ",
        age_range="45-55",
        face_lock="Nét mặt giống Mẹ chồng nhưng mềm hơn, ánh mắt quan sát tinh tường",
        hair_lock="Tóc ngang vai uốn gọn, nhuộm nâu trung",
        build_lock="Thân hình trung bình đầy đặn nhẹ",
        costume_default="Áo kiểu trung niên lịch sự, quần vải tối màu",
        costume_variants=(),
        space_lock_default="Ngồi ghế phụ phòng khách, giữ đúng bên khung hình so với Mẹ chồng",
        mannerisms="Liếc nhìn tinh ý, nhấp ngụm trà trước khi góp ý",
        voice_tone="Giọng trung mềm mỏng nhưng sắc sảo",
    ),
    "CH-CTR": CharacterDNA(
        code="CH-CTR",
        name_vi="Con trai trưởng",
        role="Con trai trưởng — người chồng đứng giữa mẹ và vợ",
        gender="Nam",
        age_range="28-35",
        face_lock="Khuôn mặt hiền lành, ánh mắt mệt mỏi giằng co, nét giống Mẹ chồng ở hàng mày",
        hair_lock="Tóc đen ngắn gọn gàng, rẽ ngôi tự nhiên",
        build_lock="Dáng người cao trung bình, vai hơi so khi căng thẳng",
        costume_default="Áo sơ mi công sở giản dị hoặc áo thun trơn, quần tây tối màu",
        costume_variants=("Áo thun cộc tay ở nhà khi cảnh buổi tối",),
        space_lock_default="Đứng ở giữa trục Mẹ chồng và Con dâu khi hòa giải, giữ trục 180° nhất quán",
        mannerisms="Hay xoa tay, nhìn lần lượt sang mẹ rồi sang vợ, giọng ngập ngừng",
        voice_tone="Giọng trung hiền, cố gắng hạ nhiệt căng thẳng",
    ),
}


# ═══════════════════════════════════════════════════════════════════════
# 2. LUẬT CHỐNG HỘP GIẢ & KHÓA KHÔNG GIAN / TRANG PHỤC
# ═══════════════════════════════════════════════════════════════════════

# Từ khóa nhắc đến bao bì / sản phẩm vật lý trên ảnh/video
RE_PACKSHOT_WORDS = re.compile(
    r"(?<!\w)(?:"
    r"hộp\s+giấy|hộp\s+quà|hộp\s+sản\s+phẩm|hộp\s+thuốc|"
    r"lọ\s+thuốc|lọ\s+kem|lọ\s+serum|chai\s+nước|gói\s+bột|"
    r"túi\s+quà|bao\s+bì|vỏ\s+hộp|sản\s+phẩm|nhãn\s+hiệu|nhãn\s+mác|"
    r"hộp|lọ|chai|gói|vỉ|tuýp|hũ|lon|nhãn|"
    r"packshot|packaging|package|product\s+box|gift\s+box"
    r")(?!\w)",
    re.IGNORECASE | re.UNICODE,
)

# Mã ảnh tham chiếu sản phẩm thật hợp lệ (SKU_REF, SKU_REF-xxx, SP_xxx)
RE_SKU_REF_TOKEN = re.compile(
    r"^(?:SKU_REF(?:[-_][A-Z0-9][A-Z0-9_-]*)?|SP_[A-Z0-9][A-Z0-9_-]*)$",
    re.IGNORECASE,
)

# Mã nhân vật CH-* và bối cảnh BO-*
RE_CHAR_CODE = re.compile(r"(?<!\w)(CH-[A-Z0-9][A-Z0-9_-]*)(?!\w)", re.IGNORECASE)
RE_SETTING_CODE = re.compile(r"(?<!\w)(BO-[A-Z0-9][A-Z0-9_-]*)(?!\w)", re.IGNORECASE)

PACKSHOT_EMPTY_TABLE_LOCK = (
    "KHÓA CHỐNG HỘP GIẢ: Mặt bàn và tay nhân vật trống gọn gàng, tuyệt đối không "
    "tự phát sinh hộp giấy, lọ thuốc, chai nhựa, gói bột hay túi quà giả nào."
)


def parse_refs(raw_refs: Sequence[str] | None) -> List[str]:
    """Chuẩn hóa danh sách --refs (hỗ trợ cách bởi khoảng trắng hoặc dấu phẩy)."""
    tokens: List[str] = []
    seen: set[str] = set()
    for item in raw_refs or ():
        for part in re.split(r"[\s,;]+", item.strip()):
            cleaned = _nfc(part)
            if not cleaned:
                continue
            key = cleaned.casefold()
            if key not in seen:
                seen.add(key)
                tokens.append(cleaned)
    return tokens


def _extract_ref_id(ref_token: str) -> str:
    """Trích xuất mã tham chiếu từ token dạng `ID`, `ID=path`, hoặc `path/SP_X.png`."""
    token = _nfc(ref_token)
    if "=" in token:
        token = token.split("=", 1)[0].strip()
    if any(sep in token for sep in ("/", "\\")):
        token = Path(token).stem
    elif "." in token and token.rsplit(".", 1)[-1].lower() in {"png", "jpg", "jpeg", "webp"}:
        token = Path(token).stem
    return token.upper()


def is_sku_ref(ref_token: str) -> bool:
    """Kiểm tra một mục trong refs có phải ảnh sản phẩm thật SKU_REF / SP_* không."""
    ref_id = _extract_ref_id(ref_token)
    return bool(RE_SKU_REF_TOKEN.fullmatch(ref_id))


def _format_character_locks(char: CharacterDNA) -> str:
    """Sinh khối khóa DNA nhân vật, trang phục và không gian chuẩn."""
    lines = [
        f"KHÓA NHÂN VẬT {char.code} ({char.name_vi}):",
        f"- Vai: {char.role} ({char.gender}, {char.age_range} tuổi).",
        f"- Khuôn mặt khóa cứng: {char.face_lock}.",
        f"- Tóc khóa cứng: {char.hair_lock}.",
        f"- Vóc dáng khóa cứng: {char.build_lock}.",
        f"- KHÓA TRANG PHỤC {char.code}: {char.costume_default}. "
        f"Giữ nguyên 100% trang phục theo ảnh tham chiếu {char.code}, không redesign, không tự đổi đồ hoặc thêm phụ kiện.",
    ]
    if char.costume_variants:
        lines.append("  Biến thể trang phục hợp lệ (chỉ dùng khi kịch bản ghi rõ): " + "; ".join(char.costume_variants) + ".")
    if char.space_lock_default:
        lines.append(f"- KHÓA KHÔNG GIAN {char.code}: {char.space_lock_default}.")
    if char.mannerisms:
        lines.append(f"- Cử chỉ đặc trưng: {char.mannerisms}.")
    if char.voice_tone:
        lines.append(f"- Sắc thái thoại: {char.voice_tone}.")
    return "\n".join(lines)


def _format_spatial_continuity_lock(setting_refs: List[str], char_codes: List[str]) -> str:
    """Sinh khối khóa trục không gian & continuity chung cho cảnh."""
    setting_label = ", ".join(setting_refs) if setting_refs else "theo bối cảnh kịch bản"
    cast_label = ", ".join(char_codes) if char_codes else "đúng danh sách ảnh tham chiếu"
    return (
        "KHÓA KHÔNG GIAN & CONTINUITY:\n"
        f"- Bối cảnh: {setting_label}. Giữ nguyên bố cục phòng, ánh sáng, màu tường và vị trí đồ vật.\n"
        f"- Nhân vật được phép xuất hiện: {cast_label}. Không tự thêm người lạ vào khung hình.\n"
        "- Giữ trục camera 180° nhất quán: không đảo trái/phải vị trí nhân vật giữa đầu cảnh và cuối cảnh, "
        "mọi dịch chuyển vị trí phải có động tác bước đi rõ ràng."
    )


# ═══════════════════════════════════════════════════════════════════════
# 3. NẠP CAST JSON & ENGINE KIỂM TRA
# ═══════════════════════════════════════════════════════════════════════

@dataclass
class GuardResult:
    """Kết quả kiểm tra luật và prompt đã nhúng khối khóa."""

    ok: bool = True
    errors: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    detected_characters: List[str] = field(default_factory=list)
    sku_refs: List[str] = field(default_factory=list)
    locked_prompt: str = ""


def _entry_to_dna(entry: dict, fallback_code: str = "") -> CharacterDNA:
    code = _nfc(str(entry.get("code") or fallback_code)).upper()
    if not code:
        raise ValueError("Mục nhân vật trong cast JSON thiếu trường 'code'.")
    variants = entry.get("costume_variants") or ()
    aliases = entry.get("aliases") or ()
    if isinstance(variants, str):
        variants = (variants,)
    if isinstance(aliases, str):
        aliases = (aliases,)
    return CharacterDNA(
        code=code,
        name_vi=_nfc(str(entry.get("name_vi") or entry.get("name") or code)),
        role=_nfc(str(entry.get("role") or "Nhân vật phim K4")),
        gender=_nfc(str(entry.get("gender") or "Không rõ")),
        age_range=_nfc(str(entry.get("age_range") or "Không rõ")),
        face_lock=_nfc(str(entry.get("face_lock") or f"Giữ nguyên 100% khuôn mặt theo ảnh tham chiếu {code}")),
        hair_lock=_nfc(str(entry.get("hair_lock") or f"Giữ nguyên kiểu tóc theo ảnh tham chiếu {code}")),
        build_lock=_nfc(str(entry.get("build_lock") or f"Giữ nguyên vóc dáng theo ảnh tham chiếu {code}")),
        costume_default=_nfc(str(entry.get("costume_default") or f"Trang phục cố định theo ảnh tham chiếu {code}")),
        costume_variants=tuple(_nfc(str(v)) for v in variants if _nfc(str(v))),
        space_lock_default=_nfc(str(entry.get("space_lock_default") or entry.get("space_lock") or "")),
        mannerisms=_nfc(str(entry.get("mannerisms") or "")),
        voice_tone=_nfc(str(entry.get("voice_tone") or "")),
        aliases=tuple(_nfc(str(a)) for a in aliases if _nfc(str(a))),
    )


def load_cast(cast_json_path: Optional[str]) -> Dict[str, CharacterDNA]:
    """Nạp hồ sơ nhân vật mặc định, sau đó gộp/ghi đè bằng cast JSON (nếu có)."""
    cast: Dict[str, CharacterDNA] = dict(DEFAULT_CAST)
    if not cast_json_path:
        return cast

    path = Path(cast_json_path)
    if not path.is_file():
        raise FileNotFoundError(f"Không tìm thấy tệp cast JSON: {path}")

    raw = json.loads(path.read_text(encoding="utf-8-sig"))
    if isinstance(raw, dict):
        if "cast" in raw and isinstance(raw["cast"], (list, dict)):
            raw = raw["cast"]
        elif "characters" in raw and isinstance(raw["characters"], (list, dict)):
            raw = raw["characters"]

    if isinstance(raw, list):
        for idx, item in enumerate(raw, 1):
            if not isinstance(item, dict):
                raise ValueError(f"Cast JSON mục #{idx} phải là object JSON.")
            dna = _entry_to_dna(item)
            cast[dna.code] = dna
    elif isinstance(raw, dict):
        for code, item in raw.items():
            if not isinstance(item, dict):
                raise ValueError(f"Cast JSON khóa {code!r} phải là object JSON.")
            dna = _entry_to_dna(item, fallback_code=str(code))
            cast[dna.code] = dna
    else:
        raise ValueError("Cast JSON phải là mảng nhân vật hoặc object {code: {...}}.")
    return cast


def _detect_characters(
    scene_text: str,
    ref_ids: List[str],
    cast: Dict[str, CharacterDNA],
) -> Tuple[List[str], List[str]]:
    """Tìm nhân vật xuất hiện trong scene_text hoặc refs (trả về: all_codes, text_codes)."""
    norm_scene = _nfc(scene_text)
    found_in_text: List[str] = []
    seen_text: set[str] = set()

    def _add_text(code: str) -> None:
        upper = code.upper()
        if upper not in seen_text:
            seen_text.add(upper)
            found_in_text.append(upper)

    # 1) Khớp theo mã CH-* trong văn bản
    for match in RE_CHAR_CODE.finditer(norm_scene):
        _add_text(match.group(1))

    # 2) Khớp theo tên tiếng Việt / bí danh trong cast
    for code, dna in cast.items():
        names = [dna.name_vi, *dna.aliases]
        for name in names:
            clean_name = _nfc(name)
            if not clean_name:
                continue
            pattern = re.compile(rf"(?<!\w){re.escape(clean_name)}(?!\w)", re.IGNORECASE | re.UNICODE)
            if pattern.search(norm_scene):
                _add_text(code)
                break

    # 3) Kết hợp thêm các mã CH-* có trong refs
    all_codes = list(found_in_text)
    seen_all = set(all_codes)
    for rid in ref_ids:
        if RE_CHAR_CODE.fullmatch(rid) and rid not in seen_all:
            seen_all.add(rid)
            all_codes.append(rid)

    return all_codes, found_in_text


def guard_and_lock(
    scene_text: str,
    refs: Sequence[str],
    cast: Dict[str, CharacterDNA],
) -> GuardResult:
    """Kiểm tra luật chống hộp giả và nhúng khối khóa DNA nhân vật/không gian/trang phục."""
    clean_scene = _nfc(scene_text)
    normalized_refs = parse_refs(refs)
    ref_ids = [_extract_ref_id(r) for r in normalized_refs]
    ref_id_set = set(ref_ids)

    result = GuardResult()
    sku_refs = [rid for rid, raw in zip(ref_ids, normalized_refs) if is_sku_ref(raw)]
    result.sku_refs = sku_refs

    # 1) Kiểm tra nghiêm ngặt luật chống hộp giả (Anti-Fake Packshot Guard)
    packshot_matches = sorted({m.group(0).casefold() for m in RE_PACKSHOT_WORDS.finditer(clean_scene)})
    if packshot_matches and not sku_refs:
        result.ok = False
        result.errors.append(
            "LỖI CHỐNG HỘP GIẢ: Nội dung cảnh nhắc tới bao bì/sản phẩm "
            f"({', '.join(packshot_matches)}) nhưng thiếu mã ảnh sản phẩm thật "
            "`SKU_REF` (hoặc `SP_*`) trong `--refs`. Hãy bổ sung ảnh sản phẩm thật "
            "vào `--refs` hoặc bỏ chi tiết bao bì khỏi cảnh."
        )

    # 2) Nhận diện nhân vật & kiểm tra ref nhân vật
    all_char_codes, text_char_codes = _detect_characters(clean_scene, ref_ids, cast)
    result.detected_characters = all_char_codes

    for cc in text_char_codes:
        if cc not in ref_id_set:
            result.warnings.append(
                f"CẢNH BÁO: Nhân vật {cc} xuất hiện trong nội dung cảnh nhưng chưa có "
                f"trong `--refs`. Cần đính kèm ảnh tham chiếu {cc}."
            )
        if cc not in cast:
            result.warnings.append(
                f"CẢNH BÁO: Mã nhân vật {cc} chưa có hồ sơ DNA trong cast bible (có thể bổ sung qua --cast-json)."
            )

    # 3) Nhận diện bối cảnh BO-*
    setting_refs = [rid for rid in ref_ids if RE_SETTING_CODE.fullmatch(rid)]
    for match in RE_SETTING_CODE.finditer(clean_scene):
        code = match.group(1).upper()
        if code not in setting_refs:
            setting_refs.append(code)

    # 4) Nhúng khối khóa chuẩn vào prompt
    lock_sections: List[str] = []
    for cc in all_char_codes:
        if cc in cast:
            lock_sections.append(_format_character_locks(cast[cc]))
        else:
            lock_sections.append(
                f"KHÓA NHÂN VẬT {cc}:\n"
                f"- Giữ nguyên 100% khuôn mặt, kiểu tóc, vóc dáng và trang phục theo ảnh tham chiếu {cc}."
            )

    lock_sections.append(_format_spatial_continuity_lock(setting_refs, all_char_codes))

    if sku_refs:
        lock_sections.append(
            "KHÓA BAO BÌ THẬT (SKU_REF):\n"
            f"- Sử dụng đúng ảnh sản phẩm tham chiếu {', '.join(sku_refs)} ở chế độ Thành phần.\n"
            "- Giữ nguyên 100% thiết kế, logo, màu sắc và chữ trên bao bì thật; cấm tự bịa hộp trắng hoặc đổi nhãn."
        )
    else:
        lock_sections.append(PACKSHOT_EMPTY_TABLE_LOCK)

    parts = [clean_scene] if clean_scene else []
    parts.extend(
        [
            "",
            "=" * 64,
            "KHỐI KHÓA TỰ ĐỘNG (K4 Character Cast Bible Guard V8.5)",
            "=" * 64,
        ]
    )
    for section in lock_sections:
        parts.append("")
        parts.append(section)
    parts.append("")

    result.locked_prompt = "\n".join(parts).lstrip("\n")
    return result


# ═══════════════════════════════════════════════════════════════════════
# 4. SELF-TEST
# ═══════════════════════════════════════════════════════════════════════

def _run_self_test() -> bool:
    """Chạy kiểm định toàn diện logic DNA cast, khóa không gian/trang phục, chống hộp giả & CLI."""
    passed = 0
    failed = 0
    total = 0

    def check(label: str, condition: bool, detail: str = "") -> None:
        nonlocal passed, failed, total
        total += 1
        if condition:
            passed += 1
            print(f"  [PASS] {label}")
        else:
            failed += 1
            msg = f"  [FAIL] {label}"
            if detail:
                msg += f" — {detail}"
            print(msg)

    print("=== K4 Character Cast Bible Guard V8.5 — Self-Test ===")

    # 1. Đủ 5 nhân vật chủ chốt được yêu cầu + cast gia đình mở rộng
    required_names = {"Mẹ chồng", "Con dâu", "Chủ tịch Hằng", "Chị Hằng", "Cụ Bố"}
    present_names = {dna.name_vi for dna in DEFAULT_CAST.values()}
    check(
        "T1: Cast mặc định có đủ 5 nhân vật chủ chốt",
        required_names <= present_names,
        f"missing={required_names - present_names}",
    )

    # 2. Nhắc bao bì/hộp sản phẩm khi thiếu SKU_REF -> BẮT LỖI NGAY
    r_fail_box = guard_and_lock(
        "CH-MC đặt hộp sản phẩm lên bàn rồi nhìn CH-CD.",
        ["CH-MC", "CH-CD", "BO-1"],
        DEFAULT_CAST,
    )
    check(
        "T2: Bắt lỗi ngay khi nhắc 'hộp sản phẩm' mà thiếu SKU_REF",
        not r_fail_box.ok and any("CHỐNG HỘP GIẢ" in e for e in r_fail_box.errors),
        f"ok={r_fail_box.ok}, errors={r_fail_box.errors}",
    )

    # 3. Nhắc bao bì với đạo cụ chung PR-1 (KHÔNG phải SKU_REF) -> VẪN BẮT LỖI
    r_fail_pr = guard_and_lock(
        "CH-CD cầm lọ kem đưa cho Mẹ chồng.",
        ["CH-MC", "CH-CD", "BO-1", "PR-1"],
        DEFAULT_CAST,
    )
    check(
        "T3: PR-1 không thay thế được SKU_REF (vẫn bắt lỗi)",
        not r_fail_pr.ok,
        f"ok={r_fail_pr.ok}",
    )

    # 4. Nhắc bao bì CÓ SKU_REF -> ĐẠT
    r_ok_sku = guard_and_lock(
        "CH-CTH trao hộp sản phẩm cho CH-CD tại bàn.",
        ["CH-CTH", "CH-CD", "BO-1", "SKU_REF-HTPM01"],
        DEFAULT_CAST,
    )
    check(
        "T4: Cho phép khi có SKU_REF trong refs + nhúng khóa bao bì thật",
        r_ok_sku.ok and "KHÓA BAO BÌ THẬT (SKU_REF)" in r_ok_sku.locked_prompt,
        f"ok={r_ok_sku.ok}, errors={r_ok_sku.errors}",
    )

    # 5. Nhận diện qua tên tiếng Việt trực tiếp (không ghi mã CH-*) + nhúng khối khóa
    r_vn_names = guard_and_lock(
        "Cụ Bố chậm rãi ngồi bên bàn trà, lắng nghe Chị Hằng giải thích.",
        ["CH-CB", "CH-CH", "BO-2"],
        DEFAULT_CAST,
    )
    check(
        "T5: Nhận diện tên Việt 'Cụ Bố' & 'Chị Hằng' và nhúng đủ khóa DNA/không gian/trang phục",
        r_vn_names.ok
        and "KHÓA NHÂN VẬT CH-CB (Cụ Bố)" in r_vn_names.locked_prompt
        and "KHÓA NHÂN VẬT CH-CH (Chị Hằng)" in r_vn_names.locked_prompt
        and "KHÓA KHÔNG GIAN & CONTINUITY" in r_vn_names.locked_prompt
        and "KHÓA CHỐNG HỘP GIẢ" in r_vn_names.locked_prompt,
    )

    # 6. Cảnh báo thiếu ref nhân vật không để sót {cc} literal
    r_warn = guard_and_lock(
        "Mẹ chồng nhìn Con dâu đứng ở cửa.",
        ["CH-MC", "BO-1"],
        DEFAULT_CAST,
    )
    check(
        "T6: Cảnh báo thiếu ref CH-CD (không lỗi format {cc})",
        len(r_warn.warnings) == 1 and "CH-CD" in r_warn.warnings[0] and "{cc}" not in r_warn.warnings[0],
        f"warnings={r_warn.warnings}",
    )

    # 7. CLI end-to-end với --cast-json, --scene-text, --refs, --out-prompt
    with tempfile.TemporaryDirectory(prefix="k4-guard-test-") as tmpdir:
        tmp = Path(tmpdir)
        cast_path = tmp / "cast.json"
        out_path = tmp / "locked.txt"
        cast_path.write_text(
            json.dumps(
                [
                    {
                        "code": "CH-1",
                        "name_vi": "Mẹ chồng bản K4",
                        "role": "Mẹ chồng",
                        "gender": "Nữ",
                        "age_range": "60",
                        "face_lock": "Mặt phúc hậu, tóc búi thấp",
                        "hair_lock": "Tóc búi thấp màu nâu bạc",
                        "build_lock": "Dáng trung bình",
                        "costume_default": "Áo bà ba nâu trầm",
                        "space_lock_default": "Ngồi bên trái bàn gỗ",
                    }
                ],
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )

        # 7a. CLI pass case -> writes out_prompt & exits 0
        buf_out, buf_err = io.StringIO(), io.StringIO()
        with redirect_stdout(buf_out), redirect_stderr(buf_err):
            rc_ok = main([
                "--cast-json", str(cast_path),
                "--scene-text", "CH-1 rót trà trên bàn gỗ.",
                "--refs", "CH-1,BO-1",
                "--out-prompt", str(out_path),
            ])
        check(
            "T7: CLI exit 0 và xuất tệp --out-prompt UTF-8",
            rc_ok == 0 and out_path.is_file() and "KHÓA NHÂN VẬT CH-1" in out_path.read_text(encoding="utf-8"),
            f"rc={rc_ok}, stderr={buf_err.getvalue()}",
        )

        # 7b. CLI fail case -> missing SKU_REF exits 1 and does not overwrite out_prompt
        fail_out = tmp / "should_not_exist.txt"
        buf_out2, buf_err2 = io.StringIO(), io.StringIO()
        with redirect_stdout(buf_out2), redirect_stderr(buf_err2):
            rc_fail = main([
                "--cast-json", str(cast_path),
                "--scene-text", "CH-1 mở gói sản phẩm trên bàn.",
                "--refs", "CH-1", "BO-1",
                "--out-prompt", str(fail_out),
            ])
        check(
            "T8: CLI exit 1 khi vi phạm luật chống hộp giả (không xuất file lỗi)",
            rc_fail == 1 and not fail_out.exists() and "CHỐNG HỘP GIẢ" in buf_err2.getvalue(),
            f"rc={rc_fail}, stderr={buf_err2.getvalue()}",
        )

    # 8. CLI --help không bị lỗi format argparse
    buf_help = io.StringIO()
    help_ok = False
    try:
        with redirect_stdout(buf_help):
            main(["--help"])
    except SystemExit as exc:
        help_ok = exc.code == 0 and "--cast-json" in buf_help.getvalue()
    check("T9: CLI --help hiển thị đầy đủ các tham số", help_ok)

    print(f"=== Tổng kết: {passed}/{total} đạt, {failed} lỗi ===")
    if failed == 0:
        print("SELF_TEST_OK")
        return True
    print("SELF_TEST_FAIL")
    return False


# ═══════════════════════════════════════════════════════════════════════
# 5. CLI ENTRYPOINT
# ═══════════════════════════════════════════════════════════════════════

def main(argv: Sequence[str] | None = None) -> int:
    _ensure_utf8_streams()
    parser = argparse.ArgumentParser(
        description="K4 Character Cast Bible Guard V8.5 — Khóa DNA nhân vật, không gian/trang phục & chống hộp giả.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=textwrap.dedent("""\
            Ví dụ:
              python -X utf8 k4_character_cast_bible_guard.py --self-test
              python -X utf8 k4_character_cast_bible_guard.py --scene-text "CH-MC nhìn CH-CD" --refs CH-MC CH-CD BO-1 --out-prompt locked.txt
        """),
    )
    parser.add_argument(
        "--cast-json",
        help="Đường dẫn tệp JSON cast tùy chỉnh (mảng hoặc object {code: {...}}).",
    )
    parser.add_argument(
        "--scene-text",
        help="Nội dung mô tả cảnh / prompt Flow cần khóa và kiểm tra.",
    )
    parser.add_argument(
        "--refs",
        nargs="*",
        default=[],
        help="Danh sách mã/tệp ảnh tham chiếu (VD: CH-MC CH-CD BO-1 SKU_REF-01).",
    )
    parser.add_argument(
        "--out-prompt",
        help="Đường dẫn tệp xuất prompt đã nhúng khối khóa (mặc định in ra stdout).",
    )
    parser.add_argument(
        "--self-test",
        action="store_true",
        help="Chạy bộ kiểm định tự động và in SELF_TEST_OK khi đạt 100%%.",
    )

    args = parser.parse_args(list(argv) if argv is not None else None)
    if args.self_test:
        return 0 if _run_self_test() else 1

    if not args.scene_text:
        parser.error("Cần truyền --scene-text (hoặc chạy --self-test).")

    try:
        cast = load_cast(args.cast_json)
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        print(f"[LỖI] Không thể nạp --cast-json: {exc}", file=sys.stderr)
        return 2

    result = guard_and_lock(args.scene_text, args.refs, cast)
    for warning in result.warnings:
        print(f"[CẢNH BÁO] {warning}", file=sys.stderr)
    for err in result.errors:
        print(f"[LỖI] {err}", file=sys.stderr)

    if not result.ok:
        return 1

    if args.out_prompt:
        out_path = Path(args.out_prompt)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(result.locked_prompt, encoding="utf-8")
        print(f"OK: Đã xuất prompt khóa DNA -> {out_path}")
    else:
        print(result.locked_prompt)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
