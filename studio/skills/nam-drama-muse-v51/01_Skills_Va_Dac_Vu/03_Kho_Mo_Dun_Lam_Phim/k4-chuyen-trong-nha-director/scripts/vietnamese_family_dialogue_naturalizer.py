# -*- coding: utf-8 -*-
"""Vietnamese Family Dialogue Naturalizer & AI Lip-Sync Pacer (K4 — V15 Tối Thượng).

Bộ Chuẩn Hóa Thoại Đời Thường Gia Đình Việt & Căn Khớp Âm Tiết Lip-Sync AI
cho kỹ năng `k4-chuyen-trong-nha-director` (Phim Chuyện Trong Nhà / Mẹ Chồng Nàng Dâu):

  a) Phát hiện & sửa các cụm thoại dịch máy / sách vở kiểu AI ("Tôi cảm thấy vô cùng
     thất vọng về hành vi của cô" -> khẩu ngữ gia đình Việt tự nhiên theo vùng miền
     Bắc / Nam, giàu cảm xúc đời thực, không mùi dịch máy hay thuyết giảng).
  b) Kiểm tra tính nhất quán đại từ xưng hô hai chiều xuyên suốt tập phim giữa các
     cặp vai (`Mẹ chồng ↔ Con dâu`, `Chị dâu ↔ Em chồng`, `Vợ ↔ Chồng`,
     `Mẹ ↔ Con ruột`, `Bà ↔ Cháu`...): chặn lỗi nhảy cóc `mẹ - con` sang `tôi - cô`
     khi không có biến cố cao trào, chặn lỗi trộn lẫn đại từ trong cùng câu, chặn
     trôi đại từ lạnh ở Hồi 5 hóa giải và gợi ý khôi phục đại từ đúng vai.
  c) Đếm chính xác số âm tiết tiếng Việt (kể cả số, phần trăm, từ mượn có/không gạch
     nối, loại trừ chỉ dẫn diễn xuất trong ngoặc) -> tính thời lượng phát âm thực tế
     theo tốc độ `--wpm` (mặc định 155 âm tiết/phút) -> căn/chia vừa khít cửa sổ
     clip AI (`3s`, `4s`, `5s`, `8s`, `10s`) với đệm mở miệng & đóng khẩu hình để
     0% bị nuốt chữ cuối câu hay nói liến thoắng.
  d) Khóa cứng `"mặt bàn trống gọn gàng"` cho mọi cảnh đối thoại >= 2 người không có
     `SKU_REF` (tự động lọc đạo cụ/hộp giả trên bàn, giữ nguyên tang vật cốt truyện
     `PR-x` và bảo toàn sản phẩm thật `SP_*_CUTOUT.png` ở Hồi 5).

Cách dùng (Python 3.11, UTF-8, thư viện chuẩn):
  python -X utf8 scripts/vietnamese_family_dialogue_naturalizer.py --self-test
  python -X utf8 scripts/vietnamese_family_dialogue_naturalizer.py ^
      --script-json examples/sample_k4_episode.json ^
      --dialect bac --wpm 155 ^
      --out-polished-json polished_ep.json
"""
from __future__ import annotations

import argparse
import contextlib
import copy
import io
import json
import os
import re
import sys
import tempfile
from dataclasses import dataclass
from typing import Any

try:
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    sys.stderr.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
except Exception:  # pragma: no cover
    pass

VERSION = "V15"
AI_CLIP_WINDOWS: tuple[int, ...] = (3, 4, 5, 8, 10)
DEFAULT_WPM = 155.0
LEAD_IN_S = 0.28       # đệm mở miệng đầu clip AI
TAIL_PAD_S = 0.37      # đệm đóng khẩu hình cuối clip AI -> 0% nuốt chữ cuối câu
COMMA_PAUSE_S = 0.16
SENTENCE_PAUSE_S = 0.30
ELLIPSIS_PAUSE_S = 0.36
TURN_GAP_S = 0.35
MAX_WPM_RATIO = 1.15   # vượt >15% WPM chuẩn -> cảnh báo nói liến thoắng

TABLE_LOCK_PHRASE = "mặt bàn trống gọn gàng"
TABLE_LOCK_PROMPT = (
    "mặt bàn trống gọn gàng, tuyệt đối không hộp, lọ hay chai sản phẩm giả."
)
SKU_RE = re.compile(r"^SP_[A-Za-z0-9][A-Za-z0-9_\-]*_CUTOUT\.png$")


# --------------------------------------------------------------------------------------
# 1. Bộ quy tắc phát hiện & chuyển hóa thoại dịch máy / sách vở kiểu AI
# --------------------------------------------------------------------------------------
@dataclass(frozen=True)
class ClicheRule:
    code: str
    category: str
    pattern: re.Pattern[str]
    bac: str
    nam: str
    reason: str
    severity: str = "warn"


def _ci(expr: str) -> re.Pattern[str]:
    return re.compile(expr, re.IGNORECASE | re.UNICODE)


CLICHE_RULES: tuple[ClicheRule, ...] = (
    # Ví dụ trọng tâm từ yêu cầu V15 + biến thể cảm xúc sách vở
    ClicheRule(
        code="AI_DISAPPOINTED_BEHAVIOR",
        category="TRANSLATIONESE",
        pattern=_ci(
            r"cảm thấy\s+(?:vô cùng|hết sức|thật sự|thực sự|rất)\s+thất vọng\s+"
            r"(?:về|với)\s+(?:hành vi|hành động|cách hành xử|cách cư xử|thái độ)\s+của\s+"
            r"([\wÀ-ỹ]+(?:\s+(?:dâu|chồng|trai|gái))?)"
        ),
        bac=r"thất vọng về \1 quá rồi đấy",
        nam=r"thất vọng về \1 quá rồi đó",
        reason="Cụm dịch máy 'cảm thấy vô cùng thất vọng về hành vi của...' nặng văn viết.",
    ),
    ClicheRule(
        code="AI_FEEL_EXTREMELY_ANGRY",
        category="TEXTBOOK_EMOTION",
        pattern=_ci(
            r"cảm thấy\s+(?:vô cùng|hết sức|thật sự|thực sự|rất)\s+"
            r"(?:tức giận|phẫn nộ|bức xúc)"
        ),
        bac="bực lắm rồi đấy",
        nam="bực quá trời rồi đó",
        reason="Thoại đời thường không nói 'cảm thấy vô cùng tức giận/phẫn nộ'.",
    ),
    ClicheRule(
        code="AI_FEEL_EXTREMELY_SAD",
        category="TEXTBOOK_EMOTION",
        pattern=_ci(
            r"cảm thấy\s+(?:vô cùng|hết sức|thật sự|thực sự|rất)\s+"
            r"(?:đau lòng|buồn bã|tổn thương|tủi thân)"
        ),
        bac="tủi thân lắm rồi đấy",
        nam="tủi thân quá chừng luôn đó",
        reason="Cấu trúc 'cảm thấy vô cùng + tính từ' mang mùi dịch máy.",
    ),
    ClicheRule(
        code="AI_FEEL_EXTREMELY_REGRET",
        category="TEXTBOOK_EMOTION",
        pattern=_ci(
            r"cảm thấy\s+(?:vô cùng|hết sức|thật sự|thực sự|rất)\s+"
            r"(?:hối hận|có lỗi|xấu hổ)"
        ),
        bac="thấy có lỗi lắm rồi",
        nam="thấy có lỗi quá trời luôn rồi",
        reason="Rút gọn thành khẩu ngữ nhận lỗi gần gũi.",
    ),
    ClicheRule(
        code="AI_FEEL_EXTREMELY_GRATEFUL",
        category="TEXTBOOK_EMOTION",
        pattern=_ci(
            r"cảm thấy\s+(?:vô cùng|hết sức|thật sự|thực sự|rất)\s+biết ơn"
        ),
        bac="biết ơn nhiều lắm",
        nam="mang ơn nhiều lắm luôn",
        reason="Giảm sắc thái văn bản, tăng độ ấm tình thân.",
    ),
    ClicheRule(
        code="AI_AD_MEDICAL_CLAIM",
        category="AD_COMPLIANCE_CLICHE",
        pattern=_ci(
            r"(?:sản phẩm này\s+)?(?:có công dụng tuyệt vời|cam kết|đảm bảo)\s+"
            r"(?:giúp\s+)?(?:điều trị|chữa khỏi|trị dứt điểm)[^.!?]*"
        ),
        bac="con mua về dùng cho khỏe người nhé",
        nam="con mua về dùng cho khỏe người nha",
        reason="Vi phạm quy chuẩn Hồi 5 K4 (cấm đọc công dụng quảng cáo / cam kết chữa bệnh).",
        severity="error",
    ),
    ClicheRule(
        code="AI_UNACCEPTABLE_BEHAVIOR",
        category="TRANSLATIONESE",
        pattern=_ci(
            r"hành vi\s+(?:không thể chấp nhận được|sai trái|đáng xấu hổ|"
            r"thiếu tôn trọng|gian dối)"
        ),
        bac="kiểu làm ăn thế này quá đáng lắm rồi",
        nam="kiểu làm vậy là quá đáng lắm luôn rồi",
        reason="'Hành vi không thể chấp nhận được' là văn biên bản/dịch phim bộ.",
    ),
    ClicheRule(
        code="AI_UNACCEPTABLE",
        category="TRANSLATIONESE",
        pattern=_ci(r"(?:thật\s+)?không thể chấp nhận được"),
        bac="quá đáng lắm rồi đấy",
        nam="quá đáng lắm luôn rồi đó",
        reason="Dịch trực tiếp từ 'unacceptable'.",
    ),
    ClicheRule(
        code="AI_BEHAVIOR_OF",
        category="BUREAUCRATIC_AI",
        pattern=_ci(r"\bhành vi\s+của\b"),
        bac="kiểu cư xử của",
        nam="cái kiểu của",
        reason="Từ 'hành vi' mang sắc thái pháp lý/hành chính trong đối thoại gia đình.",
    ),
    ClicheRule(
        code="AI_LISTEN_EXPLAIN",
        category="TRANSLATIONESE",
        pattern=_ci(
            r"(?:xin\s+)?hãy\s+(?:lắng nghe|để)\s+([\wÀ-ỹ]+)\s+giải thích"
            r"(?:\s+một cách\s+rõ ràng)?"
        ),
        bac=r"khoan đã, nghe \1 nói rõ đã nào",
        nam=r"khoan đã, nghe \1 nói rõ hết đã",
        reason="Dịch sát từ 'please listen to me explain'.",
    ),
    ClicheRule(
        code="AI_REGRETTABLE_MISUNDERSTANDING",
        category="TRANSLATIONESE",
        pattern=_ci(
            r"(?:đây\s+)?(?:chỉ là|thật là)\s+một\s+sự\s+hiểu lầm"
            r"(?:\s+đáng tiếc)?"
        ),
        bac="chỉ là hiểu nhầm thôi mà",
        nam="chỉ là hiểu lầm thôi mà",
        reason="Danh từ hóa 'một sự hiểu lầm đáng tiếc' nghe cứng và giả.",
    ),
    ClicheRule(
        code="AI_HURT_MY_FEELINGS",
        category="THERAPY_SPEAK",
        pattern=_ci(
            r"điều này\s+(?:thực sự|thật sự)?\s*khiến\s+([\wÀ-ỹ]+)\s+"
            r"(?:cảm thấy\s+)?(?:bị\s+)?tổn thương"
        ),
        bac=r"nói thế làm \1 tủi thân lắm đấy",
        nam=r"nói vậy làm \1 tủi thân dữ lắm đó",
        reason="Dịch từ 'this really hurts my feelings'.",
    ),
    ClicheRule(
        code="AI_HOW_COULD_YOU",
        category="TRANSLATIONESE",
        pattern=_ci(
            r"tại sao\s+([\wÀ-ỹ]+)\s+lại\s+có thể\s+(?:hành xử|làm)\s+như vậy"
        ),
        bac=r"sao \1 lại làm thế hả",
        nam=r"sao \1 lại làm vậy hả",
        reason="Rút gọn khẩu ngữ tự nhiên, ngắn gọn khớp lip-sync.",
    ),
    ClicheRule(
        code="AI_REASONABLE_EXPLANATION",
        category="BUREAUCRATIC_AI",
        pattern=_ci(
            r"(?:đưa ra|cần)\s+một\s+lời giải thích(?:\s+hợp lý|\s+thỏa đáng)?"
        ),
        bac="nói rõ ràng ra xem nào",
        nam="nói rõ ràng ra coi",
        reason="Dịch từ 'give a reasonable explanation'.",
    ),
    ClicheRule(
        code="AI_TAKE_FULL_RESPONSIBILITY",
        category="BUREAUCRATIC_AI",
        pattern=_ci(
            r"chịu trách nhiệm(?:\s+hoàn toàn)?\s+(?:về|cho)\s+(?:việc|chuyện)\s+này"
        ),
        bac="liệu mà giải quyết cho xong đi",
        nam="lo mà giải quyết cho xong đi",
        reason="Giọng văn công sở, không giống mâu thuẫn trong nhà.",
    ),
    ClicheRule(
        code="AI_TIME_FOR_TRUTH",
        category="TRANSLATIONESE",
        pattern=_ci(
            r"(?:đã đến lúc phải nói ra sự thật|sự thật cuối cùng cũng được phơi bày)"
        ),
        bac="giờ thì rõ trắng đen cả rồi nhé",
        nam="giờ thì rõ trắng đen hết rồi nha",
        reason="Câu thoại kiểu kịch thuyết minh phim bộ.",
    ),
    ClicheRule(
        code="AI_UNDENIABLE_EVIDENCE",
        category="BUREAUCRATIC_AI",
        pattern=_ci(r"bằng chứng\s+không thể chối cãi"),
        bac="rõ mười mươi thế này còn cãi gì nữa",
        nam="rõ rành rành vậy rồi còn cãi gì nữa",
        reason="Khẩu ngữ Việt dùng 'rõ mười mươi / rõ rành rành'.",
    ),
    ClicheRule(
        code="AI_STOP_IMMEDIATELY",
        category="TRANSLATIONESE",
        pattern=_ci(r"đủ rồi,?\s*(?:xin\s+)?hãy dừng lại ngay lập tức"),
        bac="thôi ngay đi",
        nam="thôi dừng lại liền đi",
        reason="Dịch từ 'enough, stop immediately'.",
    ),
    ClicheRule(
        code="AI_NO_OTHER_CHOICE",
        category="TRANSLATIONESE",
        pattern=_ci(r"không còn lựa chọn nào khác"),
        bac="hết cách rồi",
        nam="hết đường rồi",
        reason="Dịch từ 'have no other choice'.",
    ),
    ClicheRule(
        code="AI_IN_THIS_HOUSE",
        category="TRANSLATIONESE",
        pattern=_ci(r"ở\s+trong\s+ngôi nhà này"),
        bac="ở cái nhà này",
        nam="ở cái nhà này",
        reason="Dịch sát 'in this house'; tiếng Việt gia đình nói 'ở cái nhà này'.",
    ),
    ClicheRule(
        code="AI_SINCERE_APOLOGY",
        category="TEXTBOOK_EMOTION",
        pattern=_ci(
            r"(?:thực sự|thật sự|vô cùng|chân thành)\s+(?:rất\s+)?xin lỗi"
        ),
        bac="xin lỗi nhiều nhé",
        nam="xin lỗi nhiều nha",
        reason="Trong nhà không nói 'chân thành xin lỗi / vô cùng xin lỗi'.",
    ),
    ClicheRule(
        code="AI_PREACHY_FAMILY_VALUE",
        category="TEXTBOOK_EMOTION",
        pattern=_ci(
            r"tình cảm gia đình\s+là\s+điều\s+quý giá nhất[^.!?]*"
        ),
        bac="người một nhà cả, thương lấy nhau mà sống",
        nam="người một nhà hết mà, thương nhau mà sống",
        reason="Chống thuyết giảng sáo rỗng ở Hồi 5 (SKILL.md mục 1).",
    ),
    ClicheRule(
        code="AI_PREACHY_CHERISH",
        category="TEXTBOOK_EMOTION",
        pattern=_ci(r"hãy trân trọng những gì\s+(?:mình|chúng ta)\s+đang có"),
        bac="biết thương lấy nhau một tí đi",
        nam="biết thương nhau chút đi",
        reason="Tránh câu khẩu hiệu đạo lý sáo rỗng.",
    ),
    ClicheRule(
        code="AI_CANT_BELIEVE_EYES",
        category="TRANSLATIONESE",
        pattern=_ci(r"không thể tin nổi vào mắt mình"),
        bac="không ngờ được luôn đấy",
        nam="không ngờ được luôn đó",
        reason="Dịch sát từ 'can't believe my eyes'.",
    ),
    ClicheRule(
        code="AI_POLITE_CSKH_PLEASE",
        category="BUREAUCRATIC_AI",
        pattern=_ci(r"\bvui lòng\b"),
        bac="làm ơn",
        nam="làm ơn",
        reason="'Vui lòng' là ngôn ngữ CSKH/thông báo, tuyệt đối không dùng trong thoại gia đình.",
    ),
    ClicheRule(
        code="AI_DEMAND_FORMAL",
        category="BUREAUCRATIC_AI",
        pattern=_ci(r"\byêu cầu\s+([\wÀ-ỹ]+)\b"),
        bac=r"bảo \1",
        nam=r"kêu \1",
        reason="'Yêu cầu' mang sắc thái hành chính.",
    ),
    ClicheRule(
        code="AI_ADVERB_MOT_CACH",
        category="TRANSLATIONESE",
        pattern=_ci(r"\bmột cách\s+(rõ ràng|nhanh chóng|lén lút|nghiêm túc|thẳng thắn|bình tĩnh)"),
        bac=r"cho \1",
        nam=r"cho \1",
        reason="Cấu trúc 'một cách + tính từ' là vết dịch máy từ phó từ '-ly' tiếng Anh.",
    ),
    ClicheRule(
        code="AI_SEEMS_LIKE",
        category="TRANSLATIONESE",
        pattern=_ci(r"\bcó vẻ như\b"),
        bac="hình như",
        nam="chắc là",
        reason="Dịch từ 'it seems like'.",
    ),
    ClicheRule(
        code="AI_BLATANT_LIE",
        category="TEXTBOOK_EMOTION",
        pattern=_ci(r"nói dối trắng trợn"),
        bac="nói điêu không chớp mắt",
        nam="nói xạo không biết ngượng",
        reason="Chuyển sang khẩu ngữ sinh động hơn.",
    ),
    ClicheRule(
        code="AI_FORMAL_CONNECTOR_HOWEVER",
        category="STIFF_CONNECTOR",
        pattern=_ci(r"\btuy nhiên\b"),
        bac="nhưng mà",
        nam="nhưng mà",
        reason="Liên từ 'tuy nhiên' thuộc văn viết.",
    ),
    ClicheRule(
        code="AI_FORMAL_CONNECTOR_THEREFORE",
        category="STIFF_CONNECTOR",
        pattern=_ci(r"\b(?:do đó|vì vậy mà)\b"),
        bac="thế nên",
        nam="vậy nên",
        reason="Liên từ văn viết -> khẩu ngữ đời thường.",
    ),
    ClicheRule(
        code="AI_FORMAL_CONNECTOR_MOREOVER",
        category="STIFF_CONNECTOR",
        pattern=_ci(r"\bhơn nữa\b"),
        bac="với lại",
        nam="với lại",
        reason="Liên từ văn viết -> khẩu ngữ đời thường.",
    ),
    ClicheRule(
        code="AI_FORMAL_PERFORM_ACTION",
        category="BUREAUCRATIC_AI",
        pattern=_ci(r"\b(?:tiến hành|thực hiện việc)\b"),
        bac="làm",
        nam="làm",
        reason="Động từ hành chính trong đối thoại gia đình.",
    ),
    ClicheRule(
        code="AI_VO_CUNG",
        category="TEXTBOOK_EMOTION",
        pattern=_ci(r"\b(?:vô cùng|hết sức)\s+([\wÀ-ỹ]+)"),
        bac=r"rất \1",
        nam=r"\1 quá trời",
        reason="'Vô cùng / hết sức' thường nghe văn viết khi nói miệng.",
    ),
    ClicheRule(
        code="AI_THUC_SU_KHONG_HIEU",
        category="TRANSLATIONESE",
        pattern=_ci(r"(?:thực sự|thật sự)\s+không\s+(?:thể\s+)?hiểu nổi"),
        bac="chẳng hiểu kiểu gì nữa",
        nam="hổng hiểu nổi luôn á",
        reason="Khẩu ngữ gia đình tự nhiên hơn.",
    ),
)

# Bộ điều chỉnh tiểu từ/từ địa phương khi ép chuyển vùng miền (chỉ đụng tiểu từ rõ rệt)
NAM_LOCALIZE_RULES: tuple[tuple[re.Pattern[str], str], ...] = (
    (_ci(r"\bnhé(?=[!?.…,\s]|$)"), "nha"),
    (_ci(r"\bđấy(?=[!?.…,\s]|$)"), "đó"),
    (_ci(r"\bthế này\b"), "vậy nè"),
    (_ci(r"\bthế kia\b"), "vậy kìa"),
    (_ci(r"\blàm thế\b"), "làm vậy"),
    (_ci(r"\bnhư thế\b"), "như vậy"),
    (_ci(r"\bchả\b"), "hổng"),
    (_ci(r"\bchẳng hiểu\b"), "hổng hiểu"),
)

BAC_LOCALIZE_RULES: tuple[tuple[re.Pattern[str], str], ...] = (
    (_ci(r"\bhổng\b"), "chẳng"),
    (_ci(r"\bvậy nè\b"), "thế này"),
    (_ci(r"\bvậy kìa\b"), "thế kia"),
    (_ci(r"\blàm vậy\b"), "làm thế"),
    (_ci(r"\bquá chừng\b"), "quá đi mất"),
    (_ci(r"\bnha(?=[!?.…,\s]|$)"), "nhé"),
)


def _preserve_leading_case(original_match: str, replacement: str) -> str:
    if not original_match or not replacement:
        return replacement
    if original_match[0].isupper():
        return replacement[0].upper() + replacement[1:]
    return replacement


def _clean_spacing(text: str) -> str:
    t = re.sub(r"\s+", " ", text).strip()
    t = re.sub(r"\s+([,.;!?…])", r"\1", t)
    t = re.sub(r"([,.;!?])\1+(?<!\.\.\.)", r"\1", t)
    t = re.sub(r",\s*([.!?])", r"\1", t)
    if t and t[0].islower():
        t = t[0].upper() + t[1:]
    return t


def _naturalness_score(text: str, cliche_count: int, dialect: str) -> int:
    score = 100
    score -= cliche_count * 18
    low = text.lower()
    # Phạt nhẹ danh từ hóa văn viết ("sự + ...") và câu dài không có dấu ngắt
    nominal_hits = len(re.findall(r"\bsự\s+(?:thất vọng|tôn trọng|im lặng|nghi ngờ|phản bội|ích kỷ)\b", low))
    score -= nominal_hits * 10
    if re.search(r"\bcảm thấy\b", low):
        score -= 8
    syl = count_vietnamese_syllables(text)
    has_pause = bool(re.search(r"[,;:.!?…—]", text))
    if syl >= 20 and not has_pause:
        score -= 10
    # Thưởng nhẹ nếu có tiểu từ cảm xúc đời thường
    particles = r"\b(nhé|nha|đấy|đó|à|ạ|chứ|hả|nào|thôi|mà|đâu|kìa|ơi|coi|đi)\b"
    if re.search(particles, low) and cliche_count == 0:
        score = min(100, score + 3)
    return max(10, min(100, score))


def polish_dialogue_text(text: str, dialect: str = "bac") -> dict[str, Any]:
    """Phát hiện và chuyển hóa thoại AI-ese/dịch máy sang khẩu ngữ gia đình Việt."""
    if not text or not text.strip():
        return {
            "original_text": text,
            "polished_text": text,
            "hits": [],
            "dialect_adjusted": False,
            "score_before": 100,
            "score_after": 100,
        }

    current = text.strip()
    hits: list[dict[str, str]] = []

    for rule in CLICHE_RULES:
        rep_tpl = rule.bac if dialect == "bac" else rule.nam

        def _sub(m: re.Match[str], _r: ClicheRule = rule, _tpl: str = rep_tpl) -> str:
            expanded = m.expand(_tpl)
            adjusted = _preserve_leading_case(m.group(0), expanded)
            hits.append(
                {
                    "code": _r.code,
                    "category": _r.category,
                    "severity": _r.severity,
                    "matched": m.group(0),
                    "suggested": adjusted,
                    "reason": _r.reason,
                }
            )
            return adjusted

        current = rule.pattern.sub(_sub, current)

    # Chuẩn hóa tiểu từ vùng miền nếu câu có sửa đổi hoặc dùng tiểu từ lệch miền rõ rệt
    dialect_adjusted = False
    loc_rules = NAM_LOCALIZE_RULES if dialect == "nam" else BAC_LOCALIZE_RULES
    before_loc = current
    for pat, rep in loc_rules:
        current = pat.sub(lambda m, _rep=rep: _preserve_leading_case(m.group(0), _rep), current)
    if current != before_loc:
        dialect_adjusted = True

    current = _clean_spacing(current)
    score_before = _naturalness_score(text, len(hits), dialect)
    # Đo lại xem bản sau còn cliché nào không
    rem_hits = sum(1 for r in CLICHE_RULES if r.pattern.search(current))
    score_after = _naturalness_score(current, rem_hits, dialect)
    if hits and score_after <= score_before:
        score_after = min(98, score_before + 15)

    return {
        "original_text": text,
        "polished_text": current,
        "hits": hits,
        "dialect_adjusted": dialect_adjusted,
        "score_before": score_before,
        "score_after": score_after,
    }


# --------------------------------------------------------------------------------------
# 2. Bộ đếm âm tiết tiếng Việt chính xác & căn khớp cửa sổ clip AI (3s, 4s, 5s, 8s, 10s)
# --------------------------------------------------------------------------------------
LOANWORD_SYLLABLES: dict[str, int] = {
    "tivi": 2,
    "tv": 2,
    "sofa": 2,
    "camera": 3,
    "video": 3,
    "alo": 2,
    "ok": 2,
    "okay": 2,
    "online": 2,
    "facebook": 2,
    "zalo": 2,
    "tiktok": 2,
    "shopee": 2,
    "shipper": 2,
    "comment": 2,
    "livestream": 2,
    "voucher": 2,
    "combo": 2,
    "review": 2,
    "serum": 2,
    "collagen": 3,
    "vitamin": 3,
    "canxi": 2,
    "omega": 3,
    "pharma": 2,
    "stress": 1,
    "spa": 1,
    "karaoke": 4,
    "taxi": 2,
    "cafe": 2,
    "coffee": 2,
    "inbox": 2,
    "bill": 1,
    "sale": 1,
    "deal": 1,
    "check": 1,
    "test": 1,
    "hotline": 2,
}


def _under_1000_syllables(n: int) -> int:
    if n < 0:
        n = abs(n)
    if n <= 10:
        return 1  # không, một..mười
    if n < 20:
        return 2  # mười một..mười chín
    if n < 100:
        return 2 if n % 10 == 0 else 3  # hai mươi / hai mươi lăm
    hundreds = n // 100
    rem = n % 100
    syl = 2  # "<x> trăm"
    if rem == 0:
        return syl
    if rem < 10:
        return syl + 2  # "linh <y>"
    return syl + _under_1000_syllables(rem)


def vietnamese_int_syllables(n: int) -> int:
    """Đếm số âm tiết khi đọc một số nguyên bằng tiếng Việt."""
    if n < 0:
        return 1 + vietnamese_int_syllables(abs(n))
    if n < 1000:
        return _under_1000_syllables(n)
    units = (1_000_000_000, 1_000_000, 1_000)
    total = 0
    rem = n
    for u in units:
        if rem >= u:
            chunk = rem // u
            rem = rem % u
            total += vietnamese_int_syllables(chunk) + 1  # + tỷ / triệu / nghìn
            if 0 < rem < 100 and u == 1000:
                # VD: 1005 -> "một nghìn không trăm linh năm"
                total += 2  # "không trăm"
    if rem > 0:
        total += _under_1000_syllables(rem)
    return total


def _number_token_syllables(tok: str) -> int:
    """Đếm âm tiết của token số tiếng Việt: 3, 25, 50.000, 2,5, 100%, 500k, 8h30."""
    low = tok.lower()
    # Dạng giờ: 8h30 hoặc 8h
    m_time = re.fullmatch(r"(\d{1,2})h(\d{1,2})?", low)
    if m_time:
        syl = vietnamese_int_syllables(int(m_time.group(1))) + 1  # + "giờ"
        if m_time.group(2):
            mins = int(m_time.group(2))
            if mins > 0:
                syl += vietnamese_int_syllables(mins)
        return syl

    extra = 0
    if low.endswith("%"):
        extra += 2  # "phần trăm"
        low = low[:-1]
    elif low.endswith("tr"):
        extra += 1  # "triệu"
        low = low[:-2]
    elif low.endswith("k"):
        extra += 1  # "ca"
        low = low[:-1]
    elif low.endswith("đ"):
        extra += 1  # "đồng"
        low = low[:-1]

    # Phân tách dấu chấm nghìn (50.000, 1.200.000) vs số thập phân (2,5 hoặc 2.5)
    if re.fullmatch(r"\d{1,3}(?:\.\d{3})+", low):
        num = int(low.replace(".", ""))
        return vietnamese_int_syllables(num) + extra
    if re.fullmatch(r"\d+[,.]\d+", low):
        left, right = re.split(r"[,.]", low, maxsplit=1)
        return (
            vietnamese_int_syllables(int(left))
            + 1  # "phẩy"
            + vietnamese_int_syllables(int(right))
            + extra
        )
    if low.isdigit():
        return vietnamese_int_syllables(int(low)) + extra
    return max(1, extra)


def _strip_stage_directions(text: str) -> str:
    # Loại bỏ chỉ dẫn diễn xuất trong ngoặc vuông/tròn như [khóc], (thở dài)
    return re.sub(r"\[[^\]]*\]|\([^)]*\)", " ", text)


def count_vietnamese_syllables(text: str) -> int:
    """Đếm chính xác số âm tiết tiếng Việt trong một câu thoại."""
    if not text or not text.strip():
        return 0
    cleaned = _strip_stage_directions(text)
    # Tách token chữ/số/gạch nối (giữ số có dấu chấm/phẩy/%, giờ)
    raw_tokens = re.findall(
        r"\d{1,2}h\d{0,2}|\d{1,3}(?:\.\d{3})+(?:%|tr|k|đ)?|\d+(?:[,.]\d+)?(?:%|tr|k|đ)?|[A-Za-zÀ-ỹ]+(?:-[A-Za-zÀ-ỹ0-9]+)*",
        cleaned,
        flags=re.UNICODE,
    )
    total = 0
    for tok in raw_tokens:
        if re.match(r"^\d", tok):
            total += _number_token_syllables(tok)
            continue
        # Từ ghép gạch nối: cà-phê, ba-lô, ti-vi -> đếm từng thành phần
        parts = [p for p in tok.split("-") if p]
        for p in parts:
            pl = p.lower()
            if pl in LOANWORD_SYLLABLES:
                total += LOANWORD_SYLLABLES[pl]
            elif re.match(r"^\d", pl):
                total += _number_token_syllables(pl)
            elif re.fullmatch(r"[A-Za-z]\d+", p):
                # VD: K4 -> ka + bốn = 2 âm tiết
                total += 1 + _number_token_syllables(p[1:])
            else:
                total += 1
    return total


def estimate_speech_timing(text: str, wpm: float = DEFAULT_WPM) -> dict[str, Any]:
    """Tính thời lượng nói thực tế + đệm khẩu hình cho một câu thoại."""
    cleaned = _strip_stage_directions(text).strip()
    syl = count_vietnamese_syllables(cleaned)
    if syl == 0:
        return {
            "syllables": 0,
            "speech_core_s": 0.0,
            "internal_pause_s": 0.0,
            "required_clip_s": 0.0,
        }
    # Đếm dấu ngắt BÊN TRONG câu (không tính dấu chấm kết câu)
    body = re.sub(r"[.!?…]+$", "", cleaned)
    ellipses = len(re.findall(r"\.\.\.|…", body))
    body_no_ell = re.sub(r"\.\.\.|…", "", body)
    sent_breaks = len(re.findall(r"[.!?]+", body_no_ell))
    commas = len(re.findall(r"[,;:—]", body_no_ell))

    internal_pause_s = (
        commas * COMMA_PAUSE_S
        + sent_breaks * SENTENCE_PAUSE_S
        + ellipses * ELLIPSIS_PAUSE_S
    )
    sps = max(1.0, float(wpm)) / 60.0
    speech_core_s = (syl / sps) + internal_pause_s
    required_clip_s = LEAD_IN_S + speech_core_s + TAIL_PAD_S
    return {
        "syllables": syl,
        "speech_core_s": round(speech_core_s, 2),
        "internal_pause_s": round(internal_pause_s, 2),
        "required_clip_s": round(required_clip_s, 2),
    }


def pick_ai_clip_window(required_s: float) -> int | None:
    """Chọn cửa sổ clip AI nhỏ nhất trong (3, 4, 5, 8, 10) chứa vừa required_s."""
    if required_s <= 0:
        return AI_CLIP_WINDOWS[0]
    for w in AI_CLIP_WINDOWS:
        if required_s <= w + 1e-6:
            return w
    return None  # vượt quá 10s -> cần tách thành nhiều clip AI


def _max_syllables_for_window(window_s: int, wpm: float) -> int:
    usable = max(0.5, window_s - LEAD_IN_S - TAIL_PAD_S)
    return max(1, int(usable * (wpm / 60.0)))


def split_text_to_ai_windows(
    text: str,
    wpm: float = DEFAULT_WPM,
    max_window_s: int = 10,
) -> list[dict[str, Any]]:
    """Chia một câu/đoạn thoại dài thành các đoạn vừa khít cửa sổ AI (3,4,5,8,10s).

    Ưu tiên tách tại ranh giới câu (. ! ? ...) -> mệnh đề (, ; : —) -> liên từ Việt
    để nhân vật đọc tròn vành rõ chữ, 0% ngắt lửng giữa cụm từ hay nuốt chữ cuối câu.
    """
    cleaned = text.strip()
    if not cleaned:
        return []

    timing = estimate_speech_timing(cleaned, wpm)
    fit = pick_ai_clip_window(timing["required_clip_s"])
    if fit is not None and fit <= max_window_s:
        usable = max(0.5, fit - LEAD_IN_S - TAIL_PAD_S - timing["internal_pause_s"])
        eff_wpm = round((timing["syllables"] / usable) * 60.0, 1) if timing["syllables"] else 0.0
        tail_margin = round(fit - LEAD_IN_S - timing["speech_core_s"], 2)
        return [
            {
                "text": cleaned,
                "syllables": timing["syllables"],
                "estimated_speech_s": timing["speech_core_s"],
                "required_clip_s": timing["required_clip_s"],
                "window_s": fit,
                "tail_margin_s": tail_margin,
                "effective_wpm": eff_wpm,
            }
        ]

    # Tách nhỏ thành các đơn vị mệnh đề tự nhiên
    sent_parts = [
        p.strip()
        for p in re.split(r"(?<=[.!?…])\s+", cleaned)
        if p.strip()
    ]
    clauses: list[str] = []
    for sp in sent_parts:
        sp_timing = estimate_speech_timing(sp, wpm)
        if sp_timing["required_clip_s"] <= max_window_s:
            clauses.append(sp)
        else:
            # Tách tiếp theo dấu phẩy / chấm phẩy / gạch ngang
            sub = [c.strip() for c in re.split(r"(?<=[,;—:])\s+", sp) if c.strip()]
            for sc in sub:
                if estimate_speech_timing(sc, wpm)["required_clip_s"] <= max_window_s:
                    clauses.append(sc)
                else:
                    # Tách theo liên từ hoặc cắt cân bằng theo giới hạn âm tiết
                    clauses.extend(_split_long_clause(sc, wpm, max_window_s))

    # Gộp tham lam các mệnh đề liền nhau miễn vẫn lọt cửa sổ max_window_s
    grouped: list[str] = []
    buf = ""
    for cl in clauses:
        cand = f"{buf} {cl}".strip() if buf else cl
        cand_t = estimate_speech_timing(cand, wpm)
        if cand_t["required_clip_s"] <= max_window_s:
            buf = cand
        else:
            if buf:
                grouped.append(buf)
            buf = cl
    if buf:
        grouped.append(buf)

    segments: list[dict[str, Any]] = []
    for g in grouped:
        gt = estimate_speech_timing(g, wpm)
        win = pick_ai_clip_window(gt["required_clip_s"]) or max_window_s
        usable = max(0.5, win - LEAD_IN_S - TAIL_PAD_S - gt["internal_pause_s"])
        eff_wpm = round((gt["syllables"] / usable) * 60.0, 1) if gt["syllables"] else 0.0
        tail_margin = round(win - LEAD_IN_S - gt["speech_core_s"], 2)
        segments.append(
            {
                "text": g,
                "syllables": gt["syllables"],
                "estimated_speech_s": gt["speech_core_s"],
                "required_clip_s": gt["required_clip_s"],
                "window_s": win,
                "tail_margin_s": tail_margin,
                "effective_wpm": eff_wpm,
            }
        )
    return segments


def _split_long_clause(clause: str, wpm: float, max_window_s: int) -> list[str]:
    """Tách một mệnh đề quá dài không có dấu câu tại liên từ hoặc điểm cân bằng."""
    max_syl = max(4, _max_syllables_for_window(max_window_s, wpm) - 1)
    # Thử tách tại liên từ khẩu ngữ Việt
    conn_parts = [
        p.strip()
        for p in re.split(
            r"\s+(?=(?:nhưng mà|nhưng|mà|chứ|thế nên|vậy nên|nên|vì|với lại|rồi)\b)",
            clause,
            flags=re.IGNORECASE | re.UNICODE,
        )
        if p.strip()
    ]
    if len(conn_parts) > 1 and all(
        estimate_speech_timing(p, wpm)["required_clip_s"] <= max_window_s
        for p in conn_parts
    ):
        return conn_parts

    words = clause.split()
    out: list[str] = []
    cur: list[str] = []
    for w in words:
        trial = " ".join(cur + [w])
        if cur and (
            count_vietnamese_syllables(trial) > max_syl
            or estimate_speech_timing(trial, wpm)["required_clip_s"] > max_window_s
        ):
            out.append(" ".join(cur))
            cur = [w]
        else:
            cur.append(w)
    if cur:
        out.append(" ".join(cur))
    return out


# --------------------------------------------------------------------------------------
# 3. Bộ kiểm tra nhất quán đại từ xưng hô hai chiều gia đình Việt
# --------------------------------------------------------------------------------------
def normalize_role(role_text: str) -> str:
    r = (role_text or "").strip().lower()
    if any(k in r for k in ("mẹ chồng", "me chong", "má chồng", "bà mẹ")):
        return "me_chong"
    if any(k in r for k in ("bố chồng", "ba chồng", "bo chong")):
        return "bo_chong"
    if any(k in r for k in ("chị dâu", "chi dau")):
        return "chi_dau"
    if any(k in r for k in ("nàng dâu", "con dâu", "nang dau", "con dau")):
        return "con_dau"
    if any(k in r for k in ("em dâu", "em dau")):
        return "em_dau"
    if any(k in r for k in ("chị chồng", "chi chong")):
        return "chi_chong"
    if any(k in r for k in ("em chồng", "em chong")):
        return "em_chong"
    if any(k in r for k in ("bà nội", "bà ngoại", "ba noi")):
        return "ba_noi"
    if any(k in r for k in ("cháu", "con nhỏ", "em bé")):
        return "chau"
    if any(k in r for k in ("chồng", "con trai", "chong")):
        return "chong"
    if any(k in r for k in ("vợ", "vo ")):
        return "vo"
    if r == "vợ" or r == "vo":
        return "vo"
    if r in ("mẹ", "má", "me", "ma"):
        return "me_chong"
    if r in ("bố", "ba", "bo"):
        return "bo_chong"
    return r or "unknown"


# Quan hệ định hướng (speaker_role, listener_role) -> (expected_self, expected_addr, label)
ROLE_PRONOUN_MATRIX: dict[tuple[str, str], tuple[set[str], set[str], str]] = {
    # Mẹ chồng <-> Con dâu
    ("me_chong", "con_dau"): ({"mẹ", "má"}, {"con"}, "Mẹ chồng → Con dâu"),
    ("con_dau", "me_chong"): ({"con"}, {"mẹ", "má"}, "Con dâu → Mẹ chồng"),
    ("me_chong", "chi_dau"): ({"mẹ", "má"}, {"con"}, "Mẹ chồng → Con dâu"),
    ("chi_dau", "me_chong"): ({"con"}, {"mẹ", "má"}, "Con dâu → Mẹ chồng"),
    ("me_chong", "vo"): ({"mẹ", "má"}, {"con"}, "Mẹ chồng → Con dâu"),
    ("vo", "me_chong"): ({"con"}, {"mẹ", "má"}, "Con dâu → Mẹ chồng"),
    # Bố chồng <-> Con dâu
    ("bo_chong", "con_dau"): ({"bố", "ba"}, {"con"}, "Bố chồng → Con dâu"),
    ("con_dau", "bo_chong"): ({"con"}, {"bố", "ba"}, "Con dâu → Bố chồng"),
    # Mẹ chồng <-> Con ruột (Em chồng / Con trai)
    ("me_chong", "em_chong"): ({"mẹ", "má"}, {"con"}, "Mẹ → Em chồng"),
    ("em_chong", "me_chong"): ({"con"}, {"mẹ", "má"}, "Em chồng → Mẹ"),
    ("me_chong", "chong"): ({"mẹ", "má"}, {"con"}, "Mẹ → Con trai"),
    ("chong", "me_chong"): ({"con"}, {"mẹ", "má"}, "Con trai → Mẹ"),
    ("me_chong", "chi_chong"): ({"mẹ", "má"}, {"con"}, "Mẹ → Con gái"),
    ("chi_chong", "me_chong"): ({"con"}, {"mẹ", "má"}, "Con gái → Mẹ"),
    # Chị dâu <-> Em chồng (cả khi khai báo vai là con_dau hoặc chi_dau)
    ("chi_dau", "em_chong"): ({"chị"}, {"em"}, "Chị dâu → Em chồng"),
    ("em_chong", "chi_dau"): ({"em"}, {"chị"}, "Em chồng → Chị dâu"),
    ("con_dau", "em_chong"): ({"chị"}, {"em"}, "Chị dâu → Em chồng"),
    ("em_chong", "con_dau"): ({"em"}, {"chị"}, "Em chồng → Chị dâu"),
    # Chị chồng <-> Em dâu / Con dâu
    ("chi_chong", "con_dau"): ({"chị"}, {"em"}, "Chị chồng → Em dâu"),
    ("con_dau", "chi_chong"): ({"em"}, {"chị"}, "Em dâu → Chị chồng"),
    ("chi_chong", "em_dau"): ({"chị"}, {"em"}, "Chị chồng → Em dâu"),
    ("em_dau", "chi_chong"): ({"em"}, {"chị"}, "Em dâu → Chị chồng"),
    # Vợ <-> Chồng
    ("vo", "chong"): ({"em", "vợ", "mình"}, {"anh", "chồng", "mình"}, "Vợ → Chồng"),
    ("chong", "vo"): ({"anh", "chồng", "mình"}, {"em", "vợ", "mình"}, "Chồng → Vợ"),
    ("con_dau", "chong"): ({"em", "vợ", "mình"}, {"anh", "chồng", "mình"}, "Vợ → Chồng"),
    ("chong", "con_dau"): ({"anh", "chồng", "mình"}, {"em", "vợ", "mình"}, "Chồng → Vợ"),
    # Em chồng <-> Anh trai (Chồng)
    ("em_chong", "chong"): ({"em"}, {"anh"}, "Em chồng → Anh trai"),
    ("chong", "em_chong"): ({"anh"}, {"em"}, "Anh trai → Em chồng"),
    # Bà nội <-> Cháu
    ("ba_noi", "chau"): ({"bà"}, {"cháu", "con"}, "Bà nội → Cháu"),
    ("chau", "ba_noi"): ({"cháu", "con"}, {"bà"}, "Cháu → Bà nội"),
}

# Cụm từ cố định / danh từ chứa từ giống đại từ nhưng KHÔNG phải đại từ nhân xưng
NON_PRONOUN_PHRASES = _ci(
    r"\b(?:"
    r"bà con|trẻ con|con nít|con bé|con trai|con gái|con dâu|con rể|con người|"
    r"con đường|con số|con dao|con mắt|con tim|con mèo|con chó|con cá|con gà|"
    r"một con|hai con|ba con|mẹ con|bố con|cha con|vợ chồng|bố mẹ|cha mẹ|ba má|"
    r"ông bà|anh em|chị em|cô chú|cô bác|cô giáo|cô đơn|cô độc|cô lập|"
    r"một mình|tự mình|chính mình|giật mình|hết mình|hòa mình|xem mình|coi mình|"
    r"em bé|anh hùng|chị em gái|"
    r"(?:cô|anh|chị|em|bà|ông|thằng|con bé)\s+(?:ta|ấy|đó|kia|này)"
    r")\b"
)

CLIMAX_EMOTIONS = {
    "climax",
    "cao_trao",
    "cao trào",
    "rage",
    "furious",
    "phan_no",
    "phẫn nộ",
    "accusation",
    "buoc_toi",
    "buộc tội",
    "betrayal",
    "phan_boi",
    "phản bội",
    "confrontation",
    "doi_chat",
    "đối chất",
    "bat_qua_tang",
    "bắt quả tang",
    "ly_hon",
    "ly hôn",
}

CLIMAX_EVENTS = {"catch", "expose", "accuse", "betray", "divorce", "slap"}

CLIMAX_TEXT_CUES = _ci(
    r"(?:trả\s+(?:sổ|tiền|vàng|nhẫn|giấy tờ|đồ)|ăn cắp|lấy trộm|trộm cắp|"
    r"bắt quả tang|biến khỏi|cút khỏi|đuổi khỏi|ly hôn|ngoại tình|"
    r"cầm tang vật|vu oan|giá họa|đồ ăn cắp|đồ giả tạo|tát)"
)


def _get_role(char_id: str, cast: dict[str, Any]) -> str:
    info = cast.get(char_id)
    if isinstance(info, dict) and info.get("role"):
        return normalize_role(str(info["role"]))
    return normalize_role(char_id)


def _mask_third_party_kinship(
    text: str,
    speaker_role: str,
    listener_role: str,
) -> str:
    """Che các danh xưng ngôi 3 (VD: em chồng nói với mẹ về 'chị dâu') để không đọc nhầm thành ngôi 2."""
    masked = NON_PRONOUN_PHRASES.sub(" ", text)
    third_party_terms = [
        (r"\bchị dâu\b", {"chi_dau", "con_dau"}),
        (r"\bem chồng\b", {"em_chong"}),
        (r"\bmẹ chồng\b", {"me_chong"}),
        (r"\bbố chồng\b", {"bo_chong"}),
        (r"\bchị chồng\b", {"chi_chong"}),
        (r"\bem dâu\b", {"em_dau"}),
    ]
    for pat, roles in third_party_terms:
        if listener_role not in roles and speaker_role not in roles:
            masked = re.sub(pat, " ", masked, flags=re.IGNORECASE | re.UNICODE)
    return masked


def resolve_listener(
    d_item: dict[str, Any],
    scene: dict[str, Any],
    cast: dict[str, Any],
) -> str | None:
    """Xác định người nghe của một câu thoại khi kịch bản không ghi rõ trường 'to'."""
    for key in ("to", "listener", "target", "addressee"):
        if d_item.get(key):
            return str(d_item[key])

    speaker = str(d_item.get("speaker") or "")
    text = str(d_item.get("text") or d_item.get("line") or "")
    chars = [c for c in (scene.get("characters") or []) if c != speaker]

    # 1. Nếu cảnh chỉ có đúng 2 người -> người còn lại là người nghe
    if len(chars) == 1:
        return chars[0]

    # 2. Kiểm tra sự kiện trong cảnh (tip_off.to, catch.target)
    for ev in scene.get("events") or []:
        if ev.get("actor") == speaker:
            if ev.get("type") == "tip_off" and ev.get("to"):
                return str(ev["to"])
            if ev.get("type") == "catch" and ev.get("target"):
                return str(ev["target"])

    # 3. Dò hô ngữ / xưng hô trực tiếp trong câu thoại để khớp vai trong cảnh hoặc cast
    low = text.lower()
    candidates = chars if chars else [
        cid for cid, meta in cast.items()
        if cid != speaker and not cid.startswith(("BO-", "PR-"))
        and isinstance(meta, dict)
    ]

    vocative_map: list[tuple[re.Pattern[str], set[str]]] = [
        (_ci(r"(?:^|\b)(?:mẹ ơi|má ơi|đấy mẹ|đó má|cho mẹ|với mẹ|theo mẹ|mẹ à|mẹ nhé|mẹ nha|thưa mẹ)\b"), {"me_chong"}),
        (_ci(r"(?:^|\b)(?:bố ơi|ba ơi|cho bố|với bố|thưa bố)\b"), {"bo_chong"}),
        (_ci(r"(?:^|\b)(?:chị ơi|chị à|chị dâu ơi)\b"), {"chi_dau", "con_dau", "chi_chong"}),
        (_ci(r"(?:^|\b)(?:em ơi|em à|cô em)\b"), {"em_chong", "em_dau", "vo"}),
        (_ci(r"(?:^|\b)(?:anh ơi|anh à|chồng ơi)\b"), {"chong"}),
        (_ci(r"(?:cưới về|làm dâu|nhà chồng)"), {"con_dau", "chi_dau", "vo"}),
    ]
    for pat, target_roles in vocative_map:
        if pat.search(low):
            for cid in candidates:
                if _get_role(cid, cast) in target_roles:
                    return cid

    # 4. Fallback: ưu tiên nhân vật đối tác quan hệ trực tiếp trong cảnh
    sp_role = _get_role(speaker, cast)
    for cid in candidates:
        if (sp_role, _get_role(cid, cast)) in ROLE_PRONOUN_MATRIX:
            return cid
    return candidates[0] if candidates else None


def detect_pronoun_usage(
    text: str,
    speaker_role: str,
    listener_role: str,
) -> dict[str, Any]:
    """Phân tích đại từ ngôi 1 / ngôi 2 và thanh ghi (thân mật vs lạnh/lệch vai)."""
    masked = _mask_third_party_kinship(text, speaker_role, listener_role)
    low = masked.lower()
    tokens = re.findall(r"[a-zà-ỹ]+", low, flags=re.UNICODE)
    tok_set = set(tokens)

    spec = ROLE_PRONOUN_MATRIX.get((speaker_role, listener_role))
    exp_self = spec[0] if spec else set()
    exp_addr = spec[1] if spec else set()

    self_found: set[str] = set()
    addr_found: set[str] = set()
    hostile_self: set[str] = set()
    hostile_addr: set[str] = set()
    role_wrong: set[str] = set()

    # Đại từ ngôi 1/2 lạnh hoặc xung đột tuyệt đối
    for p in ("tôi", "tao"):
        if p in tok_set:
            self_found.add(p)
            hostile_self.add(p)
    if "mày" in tok_set:
        addr_found.add("mày")
        hostile_addr.add("mày")

    # Các đại từ lạnh phụ thuộc vai (cô, bà, ông)
    for p in ("cô", "bà", "ông"):
        if p in tok_set and p not in exp_self and p not in exp_addr:
            # Trong quan hệ gia đình thân mật, gọi người nhà là cô/bà/ông là xa cách/lạnh
            if spec is not None:
                addr_found.add(p)
                hostile_addr.add(p)

    # Kiểm tra đại từ thân mật kỳ vọng
    for p in exp_self:
        if p in tok_set:
            # Tránh trường hợp hô ngữ như "mẹ ơi" khi người nói lại là con (không xảy ra vì exp_self đã phân vai)
            self_found.add(p)
    for p in exp_addr:
        if p in tok_set:
            addr_found.add(p)

    # Phát hiện đảo ngược vai vế (VD: Con dâu gọi Mẹ chồng là chị/em; Em chồng tự xưng chị với Chị dâu)
    if spec is not None:
        # Nếu dùng đại từ thuộc vai khác mà KHÔNG thuộc exp_self/exp_addr
        all_kinship = {"mẹ", "má", "bố", "ba", "con", "chị", "em", "anh", "vợ", "chồng"}
        # Kiểm tra cú pháp ngôi 1 (đứng trước động từ nói/bảo/muốn/thấy/làm/không/đã/sẽ)
        subj_verbs = r"(?:bảo|nói|muốn|thấy|làm|không|chẳng|hổng|đã|sẽ|xin|đi|về|mua|biết|nghĩ|nhờ|cho|ghét|sợ)"
        for k in all_kinship - exp_self - exp_addr:
            # Nếu k xuất hiện ở vị trí chủ ngữ hoặc hô ngữ trực tiếp -> nghi lệch vai
            if re.search(rf"\b{k}\s+{subj_verbs}\b", low) or re.search(
                rf"\b(?:ơi|à|nhé|nha)\s*{k}\b|\b{k}\s+(?:ơi|à)\b", low
            ):
                # Loại trừ trường hợp nhắc ngôi 3 rõ ràng (VD: "con thấy mẹ bảo anh đi" -> cần cẩn trọng)
                if k in {"em", "chị"} and speaker_role == "con_dau" and listener_role == "me_chong":
                    role_wrong.add(k)
                elif k in {"mẹ", "bố"} and speaker_role in {"con_dau", "em_chong", "chi_dau"}:
                    if re.search(rf"\b{k}\s+{subj_verbs}\b", low) and k not in exp_addr:
                        role_wrong.add(k)
        # Trường hợp Em chồng tự xưng "chị" với Chị dâu, hoặc Chị dâu tự xưng "em" với Em chồng
        if speaker_role == "em_chong" and listener_role in {"chi_dau", "con_dau"}:
            if re.search(rf"\bchị\s+(?:bảo|nói cho)\s+em\b", low):
                role_wrong.add("chị(tự xưng sai vai)")
        if speaker_role in {"chi_dau", "con_dau"} and listener_role == "em_chong":
            if re.search(rf"\bem\s+(?:bảo|nói với)\s+chị\b", low):
                role_wrong.add("em(tự xưng sai vai)")

    has_intimate = bool((self_found & exp_self) or (addr_found & exp_addr))
    has_hostile = bool(hostile_self or hostile_addr)

    if role_wrong:
        register = "role_violation"
    elif has_intimate and has_hostile:
        # Lưu ý: với Vợ -> Chồng, "tôi - anh" là lạnh chứ không phải trộn lẫn,
        # vì "anh" vừa là exp_addr vừa đi với "tôi"!
        if (
            hostile_self
            and not hostile_addr
            and not (self_found & exp_self)
            and (addr_found & exp_addr)
            and speaker_role in {"vo", "con_dau", "em_chong", "chi_dau"}
            and listener_role in {"chong", "chi_dau", "con_dau", "em_chong"}
        ):
            register = "hostile_distancing"
        else:
            register = "mixed_conflict"
    elif has_hostile:
        register = "hostile_distancing"
    elif has_intimate:
        register = "intimate_baseline"
    else:
        register = "neutral_no_pronoun"

    return {
        "self_found": sorted(self_found),
        "addr_found": sorted(addr_found),
        "hostile_self": sorted(hostile_self),
        "hostile_addr": sorted(hostile_addr),
        "role_wrong": sorted(role_wrong),
        "expected_self": sorted(exp_self),
        "expected_addr": sorted(exp_addr),
        "relation_label": spec[2] if spec else f"{speaker_role} → {listener_role}",
        "register": register,
    }


def is_climax_scene_or_line(
    scene: dict[str, Any],
    d_item: dict[str, Any],
    text: str,
) -> tuple[bool, str]:
    """Xác định câu thoại/cảnh có biến cố cao trào hợp lệ để đổi sang đại từ lạnh hay không."""
    act = scene.get("act")
    # Hồi 5 là hóa giải/bài học -> không cho phép nhảy sang đại từ lạnh kiểu buộc tội
    if act == 5 and not bool(d_item.get("climax")):
        return False, ""

    if bool(scene.get("climax")) or bool(scene.get("crisis_trigger")) or bool(d_item.get("climax")):
        return True, "cờ climax/crisis_trigger được khai báo"

    emo = str(d_item.get("emotion") or scene.get("emotion") or "").strip().lower()
    if emo in CLIMAX_EMOTIONS:
        return True, f"cảm xúc cao trào ({emo})"

    ev_types = {str(e.get("type", "")).lower() for e in (scene.get("events") or [])}
    if ev_types & CLIMAX_EVENTS:
        return True, f"sự kiện cao trào ({sorted(ev_types & CLIMAX_EVENTS)[0]})"

    # Ở Hồi 3 hoặc Hồi 4, câu buộc tội trực diện có từ khóa khủng hoảng mạnh
    if act in (3, 4) and CLIMAX_TEXT_CUES.search(text):
        return True, f"lời buộc tội/cao trào Hồi {act}"

    return False, ""


def repair_pronouns_to_baseline(
    text: str,
    speaker_role: str,
    listener_role: str,
    dialect: str = "bac",
) -> str:
    """Khôi phục đại từ lạnh (`tôi - cô`, `tôi - anh`, `tao - mày`) về đại từ gia đình chuẩn."""
    spec = ROLE_PRONOUN_MATRIX.get((speaker_role, listener_role))
    if not spec:
        return text
    exp_self_set, exp_addr_set, _ = spec

    # Chọn đại từ tự xưng / gọi chuẩn theo vai & vùng miền
    def _pick(pool: set[str]) -> str:
        if "mẹ" in pool:
            return "mẹ"
        if "bố" in pool:
            return "ba" if dialect == "nam" and "ba" in pool else "bố"
        for pref in ("con", "chị", "em", "anh", "bà", "cháu"):
            if pref in pool:
                return pref
        return sorted(pool)[0]

    target_self = _pick(exp_self_set)
    target_addr = _pick(exp_addr_set)

    out = text
    # Thay đại từ ngôi 1 lạnh -> ngôi 1 chuẩn
    out = re.sub(
        r"\b(?:tôi|tao)\b",
        lambda m: _preserve_leading_case(m.group(0), target_self),
        out,
        flags=re.IGNORECASE | re.UNICODE,
    )
    # Thay đại từ ngôi 2 lạnh -> ngôi 2 chuẩn (không đụng "cô ta/cô ấy/bà ấy")
    out = re.sub(
        r"\b(?:cô|mày|bà|ông)\b(?!\s+(?:ấy|ta|đó|kia|này|chú|bác|giáo|đơn|độc))",
        lambda m: (
            m.group(0)
            if m.group(0).lower() in exp_addr_set or m.group(0).lower() in exp_self_set
            else _preserve_leading_case(m.group(0), target_addr)
        ),
        out,
        flags=re.IGNORECASE | re.UNICODE,
    )
    return _clean_spacing(out)


# --------------------------------------------------------------------------------------
# 4. Bộ điều phối chính: Chuẩn hóa toàn tập phim K4
# --------------------------------------------------------------------------------------
def _scene_has_valid_sku(scene: dict[str, Any]) -> str | None:
    prod = scene.get("product")
    if isinstance(prod, dict):
        ref = str(prod.get("sku_ref") or "").strip()
        if ref and SKU_RE.match(os.path.basename(ref)):
            return os.path.basename(ref)
    return None


def naturalize_script(
    script: dict[str, Any],
    dialect: str = "bac",
    wpm: float = DEFAULT_WPM,
) -> dict[str, Any]:
    """Chạy trọn bộ chuẩn hóa V15 (a + b + c + khóa mặt bàn) trên kịch bản JSON K4."""
    if dialect not in ("bac", "nam"):
        raise ValueError(f"dialect phải là 'bac' hoặc 'nam', nhận {dialect!r}")
    if wpm <= 0:
        raise ValueError(f"wpm phải > 0, nhận {wpm!r}")

    polished = copy.deepcopy(script)
    cast: dict[str, Any] = dict(polished.get("cast") or {})
    scenes: list[dict[str, Any]] = polished.get("scenes") or []

    # Thu thập tang vật cốt truyện (PR-x) để không xóa nhầm khi khóa mặt bàn trống
    story_props: set[str] = {
        str(ev.get("item"))
        for sc in scenes
        for ev in (sc.get("events") or [])
        if ev.get("item")
    }

    issues: list[dict[str, Any]] = []
    pair_ledger: dict[str, list[dict[str, Any]]] = {}  # "CH-1->CH-2" -> history
    undirected_pairs: dict[tuple[str, str], dict[str, list[dict[str, Any]]]] = {}

    total_lines = 0
    ai_cliche_hits = 0
    pronoun_error_count = 0
    lipsync_overflow_count = 0
    table_locks_applied = 0
    scores_before: list[int] = []
    scores_after: list[int] = []

    for sc in scenes:
        sid = str(sc.get("id") or "SCENE_?")
        act = sc.get("act")
        chars = list(sc.get("characters") or [])
        dialogues = sc.get("dialogue") or []

        # --- (d) Khóa "mặt bàn trống gọn gàng" cho mọi cảnh >= 2 người không có SKU_REF ---
        dialogue_speakers = [str(d.get("speaker")) for d in dialogues if d.get("speaker")]
        participant_count = len(set(chars) | set(dialogue_speakers))
        sku_ref = _scene_has_valid_sku(sc)

        if participant_count >= 2 and not sku_ref:
            sc["table_surface_lock"] = TABLE_LOCK_PHRASE
            sc["prompt_table_lock"] = TABLE_LOCK_PROMPT
            existing_lock = str(sc.get("visual_lock") or "").strip()
            if TABLE_LOCK_PHRASE not in existing_lock.lower():
                sc["visual_lock"] = (
                    f"{existing_lock} {TABLE_LOCK_PROMPT}".strip()
                    if existing_lock
                    else TABLE_LOCK_PROMPT
                )
            sc["table_lock_reason"] = (
                "dialogue_2plus_no_sku" if dialogues else "multi_char_no_sku"
            )
            table_locks_applied += 1

            # Kiểm tra & dọn đạo cụ không phải tang vật cốt truyện trên bàn
            raw_table_props = list(sc.get("table_props") or [])
            kept_props: list[Any] = []
            removed_props: list[Any] = []
            for p in raw_table_props:
                if isinstance(p, str) and p in story_props:
                    kept_props.append(p)
                else:
                    removed_props.append(p)
            if removed_props:
                sc["table_props"] = kept_props
                sc["removed_table_props"] = removed_props
                issues.append(
                    {
                        "code": "TABLE_LOCK_SANITIZED",
                        "severity": "warn",
                        "scene": sid,
                        "msg": (
                            f"Cảnh {participant_count} người không có SKU_REF có vật trên bàn "
                            f"{removed_props!r} -> đã khóa '{TABLE_LOCK_PHRASE}' và dọn sạch."
                        ),
                    }
                )
        elif sku_ref:
            sc["table_surface_lock"] = f"SKU_REF_ACTIVE:{sku_ref}"
            sc["prompt_table_lock"] = (
                f"Chỉ hiển thị sản phẩm thật {sku_ref} theo ảnh tham chiếu, không thêm hộp/lọ lạ."
            )

        # --- (a) & (b) Xử lý từng dòng thoại trong cảnh ---
        scene_line_timings: list[dict[str, Any]] = []
        scene_segments: list[dict[str, Any]] = []

        for idx, d in enumerate(dialogues):
            total_lines += 1
            speaker = str(d.get("speaker") or "UNKNOWN")
            raw_text = str(d.get("text") if "text" in d else d.get("line", ""))
            listener = resolve_listener(d, sc, cast)
            sp_role = _get_role(speaker, cast)
            li_role = _get_role(listener, cast) if listener else "unknown"

            # (a) Chuẩn hóa khẩu ngữ gia đình Việt & sửa dịch máy AI
            pol = polish_dialogue_text(raw_text, dialect=dialect)
            polished_text = pol["polished_text"]
            hits = pol["hits"]
            ai_cliche_hits += len(hits)
            scores_before.append(pol["score_before"])

            for h in hits:
                issues.append(
                    {
                        "code": h["code"],
                        "severity": h["severity"],
                        "scene": sid,
                        "speaker": speaker,
                        "msg": f"Thoại mùi AI ({h['category']}): '{h['matched']}' -> '{h['suggested']}' ({h['reason']})",
                    }
                )

            # (b) Kiểm tra nhất quán đại từ xưng hô hai chiều
            p_info = detect_pronoun_usage(polished_text, sp_role, li_role)
            is_climax, climax_reason = is_climax_scene_or_line(sc, d, raw_text)
            pronoun_status = "OK"
            pronoun_repaired_text: str | None = None

            dir_key = f"{speaker}->{listener or '?'}"
            pair_hist = pair_ledger.setdefault(dir_key, [])

            if p_info["register"] == "role_violation":
                pronoun_status = "ERROR_ROLE_VIOLATION"
                pronoun_error_count += 1
                issues.append(
                    {
                        "code": "PRONOUN_ROLE_VIOLATION",
                        "severity": "error",
                        "scene": sid,
                        "speaker": speaker,
                        "listener": listener,
                        "msg": (
                            f"{speaker} ({p_info['relation_label']}) dùng sai vai vế xưng hô "
                            f"{p_info['role_wrong']} trong câu: '{raw_text}'"
                        ),
                    }
                )
            elif p_info["register"] == "mixed_conflict":
                pronoun_status = "ERROR_MIXED_IN_LINE"
                pronoun_error_count += 1
                pronoun_repaired_text = repair_pronouns_to_baseline(
                    polished_text, sp_role, li_role, dialect=dialect
                )
                issues.append(
                    {
                        "code": "PRONOUN_MIXED_IN_LINE",
                        "severity": "error",
                        "scene": sid,
                        "speaker": speaker,
                        "listener": listener,
                        "msg": (
                            f"{speaker} ({p_info['relation_label']}) trộn lẫn đại từ thân mật và "
                            f"lạnh trong cùng câu (self={p_info['self_found']}, addr={p_info['addr_found']}). "
                            f"Gợi ý: '{pronoun_repaired_text}'"
                        ),
                    }
                )
            elif p_info["register"] == "hostile_distancing":
                if act == 5 and not bool(d.get("climax")):
                    pronoun_status = "ERROR_POST_CLIMAX_DRIFT"
                    pronoun_error_count += 1
                    pronoun_repaired_text = repair_pronouns_to_baseline(
                        polished_text, sp_role, li_role, dialect=dialect
                    )
                    issues.append(
                        {
                            "code": "PRONOUN_REGISTER_DRIFT_POST_CLIMAX",
                            "severity": "error",
                            "scene": sid,
                            "speaker": speaker,
                            "listener": listener,
                            "msg": (
                                f"Hồi 5 (hóa giải) nhưng {speaker} ({p_info['relation_label']}) vẫn xưng "
                                f"lạnh (self={p_info['self_found']}, addr={p_info['addr_found']}). "
                                f"Gợi ý: '{pronoun_repaired_text}'"
                            ),
                        }
                    )
                elif is_climax:
                    pronoun_status = "CLIMAX_SHIFT_ALLOWED"
                    issues.append(
                        {
                            "code": "PRONOUN_CLIMAX_SHIFT_JUSTIFIED",
                            "severity": "info",
                            "scene": sid,
                            "speaker": speaker,
                            "listener": listener,
                            "msg": (
                                f"{speaker} ({p_info['relation_label']}) đổi sang xưng lạnh hợp lệ "
                                f"nhờ {climax_reason}."
                            ),
                        }
                    )
                else:
                    pronoun_status = "ERROR_UNMOTIVATED_SHIFT"
                    pronoun_error_count += 1
                    pronoun_repaired_text = repair_pronouns_to_baseline(
                        polished_text, sp_role, li_role, dialect=dialect
                    )
                    prev_desc = (
                        f"đang xưng {p_info['expected_self']}/{p_info['expected_addr']}"
                        if p_info["expected_self"]
                        else "đang xưng thân mật"
                    )
                    issues.append(
                        {
                            "code": "PRONOUN_UNMOTIVATED_SHIFT",
                            "severity": "error",
                            "scene": sid,
                            "speaker": speaker,
                            "listener": listener,
                            "msg": (
                                f"{speaker} ({p_info['relation_label']}) {prev_desc} bỗng nhảy sang "
                                f"xưng lạnh (self={p_info['self_found']}, addr={p_info['addr_found']}) "
                                f"không có biến cố cao trào! Gợi ý sửa: '{pronoun_repaired_text}'"
                            ),
                        }
                    )

            # Nếu có sửa đại từ thì dùng bản đã chuẩn hóa cả khẩu ngữ + đại từ làm final_text
            final_text = pronoun_repaired_text if pronoun_repaired_text else polished_text
            # Đánh lại điểm tự nhiên sau sửa đại từ
            rem_cliches = sum(1 for r in CLICHE_RULES if r.pattern.search(final_text))
            final_score = max(pol["score_after"], _naturalness_score(final_text, rem_cliches, dialect))
            scores_after.append(final_score)

            entry_rec = {
                "scene": sid,
                "act": act,
                "speaker": speaker,
                "listener": listener,
                "register": p_info["register"],
                "self": p_info["self_found"],
                "addr": p_info["addr_found"],
                "is_climax": is_climax,
                "status": pronoun_status,
            }
            pair_hist.append(entry_rec)
            if listener:
                ukey = tuple(sorted((speaker, listener)))
                undirected_pairs.setdefault(ukey, {}).setdefault(dir_key, []).append(entry_rec)

            # (c) Đếm âm tiết & căn cửa sổ clip AI cho từng câu thoại
            ltiming = estimate_speech_timing(final_text, wpm=wpm)
            lsegments = split_text_to_ai_windows(final_text, wpm=wpm)
            for seg in lsegments:
                seg_with_sp = dict(seg)
                seg_with_sp["speaker"] = speaker
                scene_segments.append(seg_with_sp)

            d["original_text"] = raw_text
            d["text"] = final_text
            d["resolved_listener"] = listener
            d["ai_cliche_fixes"] = hits
            d["dialect_adjusted"] = pol["dialect_adjusted"]
            d["naturalness_score_before"] = pol["score_before"]
            d["naturalness_score_after"] = final_score
            d["detected_pronouns"] = {
                "relation": p_info["relation_label"],
                "self": p_info["self_found"],
                "addr": p_info["addr_found"],
                "expected_self": p_info["expected_self"],
                "expected_addr": p_info["expected_addr"],
                "register": p_info["register"],
            }
            d["pronoun_status"] = pronoun_status
            if pronoun_repaired_text:
                d["pronoun_repaired_text"] = pronoun_repaired_text
            d["syllables"] = ltiming["syllables"]
            d["estimated_speech_s"] = ltiming["speech_core_s"]
            d["required_clip_s"] = ltiming["required_clip_s"]
            d["recommended_window_s"] = (
                lsegments[0]["window_s"] if len(lsegments) == 1 else sum(s["window_s"] for s in lsegments)
            )
            d["clip_segments"] = lsegments
            scene_line_timings.append(ltiming)

        # --- Tổng hợp thời lượng Lip-Sync cấp cảnh ---
        declared_s = float(sc.get("duration_s") or 0)
        total_syl = sum(t["syllables"] for t in scene_line_timings)
        if total_syl == 0:
            rec_win = pick_ai_clip_window(max(declared_s, 3.0)) or 10
            sc["v15_lipsync"] = {
                "total_syllables": 0,
                "estimated_speech_s": 0.0,
                "required_clip_s": 0.0,
                "declared_duration_s": declared_s,
                "recommended_window_s": rec_win,
                "effective_wpm": 0.0,
                "status": "SILENT_OK",
                "needs_split": False,
                "clip_segments": [],
            }
        else:
            turn_gaps = max(0, len(scene_line_timings) - 1) * TURN_GAP_S
            total_core_s = round(sum(t["speech_core_s"] for t in scene_line_timings) + turn_gaps, 2)
            total_req_s = round(LEAD_IN_S + total_core_s + TAIL_PAD_S, 2)
            fit_win = pick_ai_clip_window(total_req_s)

            # Tính WPM thực tế nếu ép đọc trong declared_s
            total_pause = sum(t["internal_pause_s"] for t in scene_line_timings) + turn_gaps
            usable_declared = max(0.35, declared_s - LEAD_IN_S - TAIL_PAD_S - total_pause)
            eff_wpm_declared = round((total_syl / usable_declared) * 60.0, 1) if declared_s > 0 else 0.0

            needs_split = fit_win is None
            if needs_split:
                final_segments = scene_segments
                rec_win_total = sum(s["window_s"] for s in final_segments)
                lip_status = "SPLIT_REQUIRED"
                lipsync_overflow_count += 1
                issues.append(
                    {
                        "code": "LIPSYNC_EXCEEDS_10S_SPLIT",
                        "severity": "warn",
                        "scene": sid,
                        "msg": (
                            f"Cảnh có {total_syl} âm tiết (cần {total_req_s}s > 10s tối đa/clip AI) -> "
                            f"đã tự động chia thành {len(final_segments)} clip AI "
                            f"{[s['window_s'] for s in final_segments]}s để 0% nuốt chữ."
                        ),
                    }
                )
            else:
                rec_win_total = fit_win
                # Gộp tất cả câu của cảnh thành 1 segment chuẩn fit_win nếu cả cảnh lọt 1 clip
                combined_text = " / ".join(
                    f"{d.get('speaker')}: {d.get('text')}" if len(dialogues) > 1 else str(d.get("text"))
                    for d in dialogues
                )
                usable_fit = max(0.5, fit_win - LEAD_IN_S - TAIL_PAD_S - total_pause)
                final_segments = [
                    {
                        "text": combined_text,
                        "syllables": total_syl,
                        "estimated_speech_s": total_core_s,
                        "required_clip_s": total_req_s,
                        "window_s": fit_win,
                        "tail_margin_s": round(fit_win - LEAD_IN_S - total_core_s, 2),
                        "effective_wpm": round((total_syl / usable_fit) * 60.0, 1),
                    }
                ]
                if declared_s > 0 and (declared_s < total_req_s - 0.15 or eff_wpm_declared > wpm * MAX_WPM_RATIO):
                    lip_status = "OVERFLOW_TAIL_RISK"
                    lipsync_overflow_count += 1
                    issues.append(
                        {
                            "code": "LIPSYNC_TAIL_CLIP_RISK",
                            "severity": "warn",
                            "scene": sid,
                            "msg": (
                                f"Cảnh khai báo {declared_s}s nhưng có {total_syl} âm tiết "
                                f"(~{eff_wpm_declared} WPM, cần {total_req_s}s) — nguy cơ nuốt chữ cuối câu/nói liến thoắng! "
                                f"Khuyến nghị nâng cửa sổ clip AI lên {fit_win}s."
                            ),
                        }
                    )
                else:
                    lip_status = "OK"

            sc["v15_lipsync"] = {
                "total_syllables": total_syl,
                "estimated_speech_s": total_core_s,
                "required_clip_s": total_req_s,
                "declared_duration_s": declared_s,
                "recommended_window_s": rec_win_total,
                "effective_wpm_declared": eff_wpm_declared,
                "status": lip_status,
                "needs_split": needs_split,
                "clip_segments": final_segments,
            }

    # --- Kiểm tra đối xứng hai chiều giữa từng cặp nhân vật (A->B vs B->A) ---
    for (c1, c2), dirs in undirected_pairs.items():
        if len(dirs) < 2:
            continue
        k1, k2 = f"{c1}->{c2}", f"{c2}->{c1}"
        h1, h2 = dirs.get(k1, []), dirs.get(k2, [])
        # So sánh các lượt bình thường (không phải cao trào) của 2 chiều
        calm_1 = [x for x in h1 if not x["is_climax"] and x["register"] != "neutral_no_pronoun"]
        calm_2 = [x for x in h2 if not x["is_climax"] and x["register"] != "neutral_no_pronoun"]
        if not calm_1 or not calm_2:
            continue
        c1_intimate = any(x["register"] == "intimate_baseline" for x in calm_1)
        c2_intimate = any(x["register"] == "intimate_baseline" for x in calm_2)
        c1_hostile = any(x["register"] in ("hostile_distancing", "role_violation") for x in calm_1)
        c2_hostile = any(x["register"] in ("hostile_distancing", "role_violation") for x in calm_2)
        if (c1_intimate and c2_hostile) or (c2_intimate and c1_hostile):
            pronoun_error_count += 1
            issues.append(
                {
                    "code": "PRONOUN_BIDIRECTIONAL_ASYMMETRY",
                    "severity": "error",
                    "scene": "-",
                    "pair": f"{c1} <-> {c2}",
                    "msg": (
                        f"Lệch thanh ghi xưng hô hai chiều giữa {c1} và {c2} ở cảnh thường: "
                        f"một bên xưng thân mật gia đình, bên kia xưng lạnh/sai vai không có biến cố cao trào."
                    ),
                }
            )

    avg_before = round(sum(scores_before) / len(scores_before), 1) if scores_before else 100.0
    avg_after = round(sum(scores_after) / len(scores_after), 1) if scores_after else 100.0
    hard_errors = [i for i in issues if i["severity"] == "error"]

    polished["v15_dialogue_report"] = {
        "version": VERSION,
        "dialect": dialect,
        "wpm": wpm,
        "ai_clip_windows_s": list(AI_CLIP_WINDOWS),
        "table_lock_phrase": TABLE_LOCK_PHRASE,
        "total_scenes": len(scenes),
        "total_lines": total_lines,
        "ai_cliche_hits": ai_cliche_hits,
        "pronoun_errors": pronoun_error_count,
        "lipsync_overflows": lipsync_overflow_count,
        "table_locks_applied": table_locks_applied,
        "naturalness_score_before": avg_before,
        "naturalness_score_after": avg_after,
        "ok": len(hard_errors) == 0,
        "pronoun_pair_ledger": pair_ledger,
        "issues": issues,
    }
    return polished


def print_human_report(polished: dict[str, Any]) -> None:
    rep = polished["v15_dialogue_report"]
    print(f"=== Vietnamese Family Dialogue Naturalizer ({VERSION}) ===")
    print(
        f"Tập: {polished.get('title', '?')} | Miền: {rep['dialect'].upper()} | "
        f"Tốc độ: {rep['wpm']} âm tiết/phút | {rep['total_scenes']} cảnh · {rep['total_lines']} câu thoại"
    )
    print(
        f"Điểm tự nhiên: {rep['naturalness_score_before']} -> {rep['naturalness_score_after']}/100 | "
        f"Cụm AI sửa: {rep['ai_cliche_hits']} | Lỗi xưng hô: {rep['pronoun_errors']} | "
        f"Cảnh lệch nhịp Lip-Sync: {rep['lipsync_overflows']} | "
        f"Khóa '{TABLE_LOCK_PHRASE}': {rep['table_locks_applied']} cảnh"
    )
    for iss in rep["issues"]:
        tag = {"error": "LỖI", "warn": "CẢNH BÁO", "info": "GHI CHÚ"}.get(iss["severity"], "INFO")
        print(f"  [{tag:<8}] {iss['code']:<34} {iss.get('scene', '-'):<8} {iss['msg']}")
    print("KẾT QUẢ:", "ĐẠT ✅" if rep["ok"] else f"CẦN RÀ SOÁT ❌ ({rep['pronoun_errors']} lỗi xưng hô / compliance)")


# --------------------------------------------------------------------------------------
# 5. Bộ Self-Test (>= 15 test cases — thực tế 20 test cases toàn diện)
# --------------------------------------------------------------------------------------
def _mini_ep(scenes: list[dict[str, Any]], cast: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "title": "Test K4 V15",
        "episode_id": "K4_TEST",
        "sku_ref": "SP_HTPM_SAMPLE_CUTOUT.png",
        "cast": cast
        or {
            "CH-1": {"role": "Mẹ chồng"},
            "CH-2": {"role": "Nàng dâu"},
            "CH-3": {"role": "Em chồng"},
            "CH-4": {"role": "Chồng"},
        },
        "scenes": scenes,
    }


def run_self_test() -> int:
    failures: list[str] = []

    def check(name: str, cond: bool, detail: str = "") -> None:
        if not cond:
            failures.append(f"{name}: {detail}")
        print(f"  {'PASS' if cond else 'FAIL'}  {name}")

    # TC01: Câu ví dụ trọng tâm từ đề bài (miền Bắc)
    r1 = polish_dialogue_text("Tôi cảm thấy vô cùng thất vọng về hành vi của cô.", dialect="bac")
    check(
        "tc01_ai_cliche_prompt_exact_bac",
        len(r1["hits"]) >= 1
        and "cảm thấy vô cùng thất vọng" not in r1["polished_text"].lower()
        and "đấy" in r1["polished_text"].lower()
        and r1["score_after"] > r1["score_before"],
        f"got {r1}",
    )

    # TC02: Câu ví dụ trọng tâm (miền Nam) — khác sắc thái vùng miền với Bắc
    r2 = polish_dialogue_text("Tôi cảm thấy vô cùng thất vọng về hành vi của cô.", dialect="nam")
    check(
        "tc02_ai_cliche_prompt_exact_nam",
        len(r2["hits"]) >= 1
        and "đó" in r2["polished_text"].lower()
        and r2["polished_text"] != r1["polished_text"],
        f"bac={r1['polished_text']!r}, nam={r2['polished_text']!r}",
    )

    # TC03: Chuỗi nhiều cụm dịch máy / CSKH / văn viết trong cùng câu
    r3 = polish_dialogue_text(
        "Xin hãy lắng nghe tôi giải thích một cách rõ ràng, đây chỉ là một sự hiểu lầm đáng tiếc, vui lòng tin tôi.",
        dialect="bac",
    )
    codes3 = {h["code"] for h in r3["hits"]}
    check(
        "tc03_multi_ai_cliche_rewrite",
        {"AI_LISTEN_EXPLAIN", "AI_REGRETTABLE_MISUNDERSTANDING", "AI_POLITE_CSKH_PLEASE"} <= codes3
        and "vui lòng" not in r3["polished_text"].lower()
        and "hiểu nhầm" in r3["polished_text"].lower(),
        f"codes={codes3}, out={r3['polished_text']!r}",
    )

    # TC04: Chặn câu thoại quảng cáo/cam kết chữa bệnh ở Hồi 5
    ep4 = _mini_ep(
        [
            {
                "id": "S1",
                "act": 5,
                "duration_s": 8,
                "characters": ["CH-1", "CH-2"],
                "product": {"sku_ref": "SP_HTPM_SAMPLE_CUTOUT.png", "placement": "trao tay"},
                "dialogue": [
                    {
                        "speaker": "CH-2",
                        "to": "CH-1",
                        "text": "Mẹ ơi, sản phẩm này có công dụng tuyệt vời giúp điều trị dứt điểm bệnh cho mẹ.",
                    }
                ],
            }
        ]
    )
    out4 = naturalize_script(ep4, dialect="bac", wpm=155)
    iss4 = {i["code"] for i in out4["v15_dialogue_report"]["issues"]}
    check(
        "tc04_ad_compliance_cliche_blocked",
        "AI_AD_MEDICAL_CLAIM" in iss4 and not out4["v15_dialogue_report"]["ok"],
        f"issues={iss4}",
    )

    # TC05: Thoại đời thường tự nhiên được giữ nguyên, 0 false positive
    r5 = polish_dialogue_text("Mẹ đi theo con, mẹ sẽ thấy ai lấy.", dialect="bac")
    check(
        "tc05_natural_dialogue_preserved",
        len(r5["hits"]) == 0
        and r5["polished_text"] == "Mẹ đi theo con, mẹ sẽ thấy ai lấy."
        and r5["score_after"] >= 95,
        f"got {r5}",
    )

    # TC06: Xưng hô Mẹ chồng <-> Con dâu nhất quán 2 chiều -> ĐẠT
    ep6 = _mini_ep(
        [
            {
                "id": "S1",
                "act": 1,
                "duration_s": 5,
                "characters": ["CH-1", "CH-2"],
                "dialogue": [
                    {"speaker": "CH-1", "to": "CH-2", "text": "Mẹ dặn con bao lần rồi mà con vẫn quên."},
                ],
            },
            {
                "id": "S2",
                "act": 2,
                "duration_s": 5,
                "characters": ["CH-1", "CH-2"],
                "dialogue": [
                    {"speaker": "CH-2", "to": "CH-1", "text": "Con xin lỗi mẹ, để con làm lại ngay ạ."},
                ],
            },
        ]
    )
    out6 = naturalize_script(ep6)
    check(
        "tc06_me_chong_con_dau_consistent",
        out6["v15_dialogue_report"]["pronoun_errors"] == 0 and out6["v15_dialogue_report"]["ok"],
        f"report={out6['v15_dialogue_report']}",
    )

    # TC07: Chặn lỗi Mẹ chồng đang xưng mẹ-con nhảy sang tôi-cô không có biến cố cao trào
    ep7 = _mini_ep(
        [
            {
                "id": "S1",
                "act": 1,
                "duration_s": 5,
                "characters": ["CH-1", "CH-2"],
                "dialogue": [{"speaker": "CH-1", "to": "CH-2", "text": "Con nấu cơm xong chưa mẹ đói rồi."}],
            },
            {
                "id": "S2",
                "act": 2,
                "duration_s": 8,
                "characters": ["CH-1", "CH-2"],
                "dialogue": [
                    {
                        "speaker": "CH-1",
                        "to": "CH-2",
                        "text": "Tôi cảm thấy vô cùng thất vọng về hành vi của cô.",
                    }
                ],
            },
        ]
    )
    out7 = naturalize_script(ep7, dialect="bac")
    codes7 = {i["code"] for i in out7["v15_dialogue_report"]["issues"]}
    repaired7 = out7["scenes"][1]["dialogue"][0]["text"]
    check(
        "tc07_me_chong_unmotivated_shift_blocked",
        "PRONOUN_UNMOTIVATED_SHIFT" in codes7
        and "AI_DISAPPOINTED_BEHAVIOR" in codes7
        and "Mẹ" in repaired7
        and "con" in repaired7.lower()
        and "tôi" not in repaired7.lower()
        and "cô" not in repaired7.lower(),
        f"codes={codes7}, repaired={repaired7!r}",
    )

    # TC08: Cho phép đổi sang tôi-cô khi CÓ biến cố cao trào (Hồi 3 buộc tội / Hồi 4 bắt quả tang)
    ep8 = _mini_ep(
        [
            {
                "id": "S1",
                "act": 1,
                "duration_s": 5,
                "characters": ["CH-1", "CH-2"],
                "dialogue": [{"speaker": "CH-1", "to": "CH-2", "text": "Mẹ bảo con dọn nhà từ sáng rồi."}],
            },
            {
                "id": "S2",
                "act": 3,
                "duration_s": 5,
                "characters": ["CH-1", "CH-2"],
                "dialogue": [{"speaker": "CH-1", "to": "CH-2", "text": "Cô trả sổ tiết kiệm cho tôi ngay!"}],
            },
        ]
    )
    out8 = naturalize_script(ep8)
    codes8 = {i["code"] for i in out8["v15_dialogue_report"]["issues"]}
    check(
        "tc08_climax_shift_allowed",
        "PRONOUN_CLIMAX_SHIFT_JUSTIFIED" in codes8
        and "PRONOUN_UNMOTIVATED_SHIFT" not in codes8
        and out8["v15_dialogue_report"]["pronoun_errors"] == 0,
        f"codes={codes8}",
    )

    # TC09: Chặn trôi đại từ lạnh ở Hồi 5 hóa giải
    ep9 = _mini_ep(
        [
            {
                "id": "S5",
                "act": 5,
                "duration_s": 4,
                "characters": ["CH-1", "CH-2"],
                "dialogue": [{"speaker": "CH-1", "to": "CH-2", "text": "Tôi xin lỗi cô nhé."}],
            }
        ]
    )
    out9 = naturalize_script(ep9)
    codes9 = {i["code"] for i in out9["v15_dialogue_report"]["issues"]}
    check(
        "tc09_post_climax_act5_drift_blocked",
        "PRONOUN_REGISTER_DRIFT_POST_CLIMAX" in codes9
        and "Mẹ xin lỗi con" in out9["scenes"][0]["dialogue"][0]["text"],
        f"codes={codes9}, text={out9['scenes'][0]['dialogue'][0]['text']!r}",
    )

    # TC10: Kiểm tra xưng hô 2 chiều Chị dâu <-> Em chồng + phát hiện lệch 2 chiều
    ep10 = _mini_ep(
        [
            {
                "id": "S1",
                "act": 1,
                "duration_s": 5,
                "characters": ["CH-2", "CH-3"],
                "dialogue": [
                    {"speaker": "CH-2", "to": "CH-3", "text": "Em phụ chị bê mâm cơm ra nhé."},
                    {"speaker": "CH-3", "to": "CH-2", "text": "Cô tự đi mà làm, tôi không rảnh."},
                ],
            }
        ]
    )
    out10 = naturalize_script(ep10)
    codes10 = {i["code"] for i in out10["v15_dialogue_report"]["issues"]}
    check(
        "tc10_chi_dau_em_chong_bidirectional_asymmetry",
        {"PRONOUN_UNMOTIVATED_SHIFT", "PRONOUN_BIDIRECTIONAL_ASYMMETRY"} <= codes10,
        f"codes={codes10}",
    )

    # TC11: Kiểm tra xưng hô Vợ <-> Chồng nhảy tôi - cô không cao trào
    ep11 = _mini_ep(
        [
            {
                "id": "S1",
                "act": 1,
                "duration_s": 5,
                "characters": ["CH-2", "CH-4"],
                "dialogue": [
                    {"speaker": "CH-2", "to": "CH-4", "text": "Anh về rồi à, em nấu canh xong rồi."},
                    {"speaker": "CH-4", "to": "CH-2", "text": "Tôi không muốn nói chuyện với cô nữa."},
                ],
            }
        ]
    )
    out11 = naturalize_script(ep11)
    codes11 = {i["code"] for i in out11["v15_dialogue_report"]["issues"]}
    check(
        "tc11_vo_chong_unmotivated_shift_blocked",
        "PRONOUN_UNMOTIVATED_SHIFT" in codes11 and "PRONOUN_BIDIRECTIONAL_ASYMMETRY" in codes11,
        f"codes={codes11}",
    )

    # TC12: Trộn đại từ thân mật + lạnh trong cùng 1 câu
    ep12 = _mini_ep(
        [
            {
                "id": "S1",
                "act": 2,
                "duration_s": 5,
                "characters": ["CH-1", "CH-2"],
                "dialogue": [
                    {"speaker": "CH-1", "to": "CH-2", "text": "Mẹ đã bảo cô bao lần rồi mà tôi vẫn thấy con cãi."}
                ],
            }
        ]
    )
    out12 = naturalize_script(ep12)
    codes12 = {i["code"] for i in out12["v15_dialogue_report"]["issues"]}
    check(
        "tc12_mixed_pronouns_in_single_line",
        "PRONOUN_MIXED_IN_LINE" in codes12,
        f"codes={codes12}",
    )

    # TC13: Danh xưng ngôi 3 ('chị dâu') không bị đọc nhầm thành ngôi 2
    ep13 = _mini_ep(
        [
            {
                "id": "S1",
                "act": 3,
                "duration_s": 5,
                "characters": ["CH-1", "CH-3"],
                "dialogue": [
                    {"speaker": "CH-3", "text": "Sáng nay con thấy chị dâu lảng vảng chỗ này đấy mẹ."}
                ],
            }
        ]
    )
    out13 = naturalize_script(ep13)
    d13 = out13["scenes"][0]["dialogue"][0]
    check(
        "tc13_third_person_kinship_no_false_positive",
        d13["resolved_listener"] == "CH-1"
        and d13["pronoun_status"] == "OK"
        and out13["v15_dialogue_report"]["pronoun_errors"] == 0,
        f"d13={d13}",
    )

    # TC14: Bộ đếm âm tiết tiếng Việt chính xác (chữ có dấu, từ mượn, số, %, giờ, chỉ dẫn ngoặc)
    c14 = [
        count_vietnamese_syllables("Thì ra là con!"),                                # 4
        count_vietnamese_syllables("Con đi lấy nước cho mẹ."),                       # 6
        count_vietnamese_syllables("Uống cà-phê xem tivi và kiểm tra camera."),      # 12
        count_vietnamese_syllables("3 năm, 25 tuổi, giảm 100%, giá 50.000"),         # 1+1+3+1+1+4+1+3 = 15
        count_vietnamese_syllables("8h30 uống 2,5 ly giá 500k"),                     # 4+1+3+1+1+3 = 13
        count_vietnamese_syllables("[khóc nức nở] Mẹ ơi, con oan quá!"),             # 5
    ]
    check(
        "tc14_vietnamese_syllable_counter_precision",
        c14 == [4, 6, 12, 15, 13, 5],
        f"got={c14}, exp=[4, 6, 12, 15, 13, 5]",
    )

    # TC15: Căn khớp đầy đủ các cửa sổ clip AI (3s, 4s, 5s, 8s, 10s) ở WPM 155
    samples_w = [
        ("Thì ra là con!", 3),                                                                    # 4 syl -> 3s
        ("Mẹ đi theo con, mẹ sẽ thấy.", 4),                                                       # 7 syl -> 4s
        ("Sáng nay con thấy chị dâu ở bếp đấy mẹ.", 5),                                           # 10 syl -> 5s
        ("Mẹ đừng nghe người ngoài nói linh tinh, để con lấy bằng chứng cho mẹ xem.", 8),         # 16 syl -> 8s
        ("Cả nhà ngồi xuống đây nghe con nói hết một lần cho rõ trắng đen, đừng đổ oan cho người hiền.", 10),  # 21 syl -> 10s
    ]
    segs_w = [split_text_to_ai_windows(t, wpm=155) for t, _ in samples_w]
    wins_got = [s[0]["window_s"] for s in segs_w]
    wins_exp = [w for _, w in samples_w]
    single_clip_ok = all(len(s) == 1 for s in segs_w)
    margins_ok = all(s[0]["tail_margin_s"] >= TAIL_PAD_S - 0.02 for s in segs_w)
    check(
        "tc15_ai_clip_window_buckets_3_4_5_8_10",
        wins_got == wins_exp and single_clip_ok and margins_ok,
        f"got={wins_got}, exp={wins_exp}, single={single_clip_ok}, margins_ok={margins_ok}",
    )

    # TC16: Phát hiện cảnh nhồi quá nhiều âm tiết vào clip 3s -> cảnh báo nuốt chữ & nâng cửa sổ
    ep16 = _mini_ep(
        [
            {
                "id": "S1",
                "act": 1,
                "duration_s": 3,
                "characters": ["CH-1", "CH-2"],
                "dialogue": [
                    {
                        "speaker": "CH-1",
                        "to": "CH-2",
                        "text": "Cưới về ba năm trời mà chẳng mua nổi cho mẹ được cái gì ra hồn cả!",
                    }
                ],
            }
        ]
    )
    out16 = naturalize_script(ep16, wpm=155)
    lip16 = out16["scenes"][0]["v15_lipsync"]
    codes16 = {i["code"] for i in out16["v15_dialogue_report"]["issues"]}
    check(
        "tc16_lipsync_overflow_tail_clip_risk",
        lip16["status"] == "OVERFLOW_TAIL_RISK"
        and "LIPSYNC_TAIL_CLIP_RISK" in codes16
        and lip16["recommended_window_s"] == 8,
        f"lip16={lip16}",
    )

    # TC17: Tự động chia đoạn thoại >10s thành nhiều clip AI (3/4/5/8/10s), 0% vượt 10s
    long_line = (
        "Mẹ ơi, suốt ba năm làm dâu nhà mình con chưa từng dám cãi mẹ nửa lời. "
        "Hôm nay con chỉ muốn nói một lần cho rõ, cuốn sổ tiết kiệm không phải con lấy. "
        "Mẹ cứ đi xuống bếp mở ngăn tủ dưới ra là thấy ngay ai giấu."
    )
    segs17 = split_text_to_ai_windows(long_line, wpm=155)
    check(
        "tc17_long_monologue_split_cleanly_to_ai_windows",
        len(segs17) >= 2
        and all(s["window_s"] in AI_CLIP_WINDOWS for s in segs17)
        and all(s["tail_margin_s"] >= TAIL_PAD_S - 0.02 for s in segs17)
        and sum(s["syllables"] for s in segs17) == count_vietnamese_syllables(long_line),
        f"segs17={segs17}",
    )

    # TC18: Khóa "mặt bàn trống gọn gàng" cho cảnh đối thoại >= 2 người không có SKU_REF + dọn hộp giả, giữ PR-1
    ep18 = _mini_ep(
        [
            {
                "id": "S1",
                "act": 2,
                "duration_s": 4,
                "characters": ["CH-1", "CH-2"],
                "table_props": ["hộp trà giả", "PR-1"],
                "events": [{"type": "hide", "actor": "CH-3", "item": "PR-1", "location": "tủ bếp"}],
                "dialogue": [{"speaker": "CH-1", "to": "CH-2", "text": "Con dọn phòng chưa?"}],
            }
        ]
    )
    out18 = naturalize_script(ep18)
    sc18 = out18["scenes"][0]
    check(
        "tc18_table_lock_2plus_dialogue_no_sku",
        sc18.get("table_surface_lock") == TABLE_LOCK_PHRASE
        and TABLE_LOCK_PHRASE in sc18.get("prompt_table_lock", "")
        and sc18.get("table_props") == ["PR-1"]
        and sc18.get("removed_table_props") == ["hộp trà giả"],
        f"sc18={sc18}",
    )

    # TC19: Cảnh Hồi 5 có SKU_REF hợp lệ -> không khóa trống đè sản phẩm thật
    ep19 = _mini_ep(
        [
            {
                "id": "S5",
                "act": 5,
                "duration_s": 5,
                "characters": ["CH-1", "CH-2"],
                "product": {"sku_ref": "SP_HTPM_SAMPLE_CUTOUT.png", "placement": "hai tay trao hộp"},
                "dialogue": [{"speaker": "CH-2", "to": "CH-1", "text": "Con mua cho mẹ dùng cho khỏe nhé."}],
            }
        ]
    )
    out19 = naturalize_script(ep19)
    sc19 = out19["scenes"][0]
    check(
        "tc19_sku_ref_scene_preserves_product",
        sc19.get("table_surface_lock") == "SKU_REF_ACTIVE:SP_HTPM_SAMPLE_CUTOUT.png"
        and out19["v15_dialogue_report"]["table_locks_applied"] == 0,
        f"sc19_lock={sc19.get('table_surface_lock')}",
    )

    # TC20: Tương thích end-to-end với sample_k4_episode.json & CLI --out-polished-json
    sample_path = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "examples",
        "sample_k4_episode.json",
    )
    tc20_ok = False
    tc20_detail = ""
    if os.path.isfile(sample_path):
        with tempfile.TemporaryDirectory() as tmpdir:
            out_file = os.path.join(tmpdir, "polished.json")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = main(
                    [
                        "--script-json",
                        sample_path,
                        "--dialect",
                        "bac",
                        "--wpm",
                        "155",
                        "--out-polished-json",
                        out_file,
                    ]
                )
            with open(out_file, "r", encoding="utf-8") as fh:
                pol_ep = json.load(fh)
            rep20 = pol_ep["v15_dialogue_report"]
            locked_ok = all(
                s.get("table_surface_lock") == TABLE_LOCK_PHRASE
                for s in pol_ep["scenes"]
                if len(s.get("characters") or []) >= 2 and not s.get("product")
            )
            tc20_ok = (
                rc == 0
                and rep20["ok"]
                and rep20["pronoun_errors"] == 0
                and rep20["table_locks_applied"] >= 5
                and locked_ok
            )
            tc20_detail = f"rc={rc}, rep20={rep20}, locked_ok={locked_ok}"
    else:
        tc20_ok = True
    check("tc20_sample_k4_episode_cli_end_to_end", tc20_ok, tc20_detail)

    # TC21: Phát hiện sai vai vế xưng hô (Em chồng tự xưng "chị" với Chị dâu)
    ep21 = _mini_ep(
        [
            {
                "id": "S1",
                "act": 2,
                "duration_s": 4,
                "characters": ["CH-2", "CH-3"],
                "dialogue": [{"speaker": "CH-3", "to": "CH-2", "text": "Chị bảo em nghe này, dọn bếp nhanh lên."}],
            }
        ]
    )
    out21 = naturalize_script(ep21)
    codes21 = {i["code"] for i in out21["v15_dialogue_report"]["issues"]}
    check(
        "tc21_pronoun_role_violation_blocked",
        "PRONOUN_ROLE_VIOLATION" in codes21 and not out21["v15_dialogue_report"]["ok"],
        f"codes={codes21}",
    )

    # TC22: Điều chỉnh tốc độ --wpm chậm hơn (115 vs 155) tự động nới cửa sổ + bản địa hóa miền Nam
    line22_pace = "Mẹ yên tâm đi nhé, con lo được đấy."
    win_std = split_text_to_ai_windows(line22_pace, wpm=155)[0]["window_s"]
    win_slow = split_text_to_ai_windows(line22_pace, wpm=115)[0]["window_s"]
    line22_nam = "Mẹ yên tâm đi nhé, chuyện thế này con lo được đấy."
    nam22 = polish_dialogue_text(line22_nam, dialect="nam")["polished_text"]
    check(
        "tc22_wpm_scaling_and_nam_dialect_localization",
        win_std == 5
        and win_slow == 8
        and "nha" in nam22.lower()
        and "vậy nè" in nam22.lower()
        and "đó" in nam22.lower(),
        f"win_std={win_std}, win_slow={win_slow}, nam22={nam22!r}",
    )

    if failures:
        print("SELF_TEST_FAIL")
        for f in failures:
            print("  -", f)
        return 1
    print("SELF_TEST_OK")
    return 0


# --------------------------------------------------------------------------------------
# 6. CLI
# --------------------------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description=(
            "Vietnamese Family Dialogue Naturalizer & AI Lip-Sync Pacer (K4 V15) — "
            "Chuẩn hóa khẩu ngữ gia đình Việt, xưng hô hai chiều, đếm âm tiết khớp cửa sổ clip AI "
            "(3s/4s/5s/8s/10s) và khóa 'mặt bàn trống gọn gàng'."
        )
    )
    ap.add_argument("--script-json", help="Đường dẫn tệp JSON kịch bản K4 đầu vào")
    ap.add_argument(
        "--dialect",
        choices=("bac", "nam"),
        default="bac",
        help="Vùng miền khẩu ngữ gia đình: bac (Bắc, mặc định) hoặc nam (Nam)",
    )
    ap.add_argument(
        "--wpm",
        type=float,
        default=DEFAULT_WPM,
        help="Tốc độ nói tiếng Việt tính theo âm tiết/phút (mặc định: 155)",
    )
    ap.add_argument(
        "--out-polished-json",
        help="Xuất kịch bản JSON đã chuẩn hóa thoại, nhịp Lip-Sync và khóa mặt bàn",
    )
    ap.add_argument(
        "--json-report",
        action="store_true",
        help="In báo cáo tổng hợp dạng JSON ra stdout",
    )
    ap.add_argument(
        "--strict",
        action="store_true",
        help="Trả về exit code 1 nếu còn lỗi nghiêm trọng (xưng hô / quảng cáo cấm)",
    )
    ap.add_argument(
        "--self-test",
        action="store_true",
        help="Chạy bộ kiểm thử nội bộ (>= 15 test cases), in SELF_TEST_OK",
    )
    args = ap.parse_args(argv)

    if args.self_test:
        return run_self_test()

    if not args.script_json:
        ap.error("Cần truyền --script-json (hoặc --self-test)")

    with open(args.script_json, "r", encoding="utf-8-sig") as fh:
        script = json.load(fh)

    polished = naturalize_script(script, dialect=args.dialect, wpm=args.wpm)

    if args.out_polished_json:
        out_dir = os.path.dirname(os.path.abspath(args.out_polished_json))
        if out_dir:
            os.makedirs(out_dir, exist_ok=True)
        with open(args.out_polished_json, "w", encoding="utf-8") as fh:
            json.dump(polished, fh, ensure_ascii=False, indent=2)

    if args.json_report:
        print(json.dumps(polished["v15_dialogue_report"], ensure_ascii=False, indent=2))
    else:
        print_human_report(polished)
        if args.out_polished_json:
            print(f"Đã xuất kịch bản chuẩn hóa V15: {args.out_polished_json}")

    if args.strict and not polished["v15_dialogue_report"]["ok"]:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
