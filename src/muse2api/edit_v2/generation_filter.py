"""Does a text ask Muse for NEW footage, pictures, music or voice?

Muse Edit only cuts what the customer uploaded. This reads Vietnamese (with or without
diacritics, composed or decomposed) and English. A paying customer is waiting behind every
false alarm and the page guard is a second layer, so an ambiguous wish passes:
- a wish that names material that is already there ("từ các clip đã tải lên") is an edit;
- a wish that is refused ("không thêm cảnh mới") or is text to show on screen passes.
"""

from __future__ import annotations

import re
import unicodedata

_INVISIBLE = re.compile("[\u00ad\u200b-\u200f\u2060\ufeff]")


def plain(text: str) -> str:
    """Lower case, composed letters, single spaces; line breaks stay."""
    text = _INVISIBLE.sub("", unicodedata.normalize("NFKC", text)).lower()
    return re.sub(r"[^\S\n]+", " ", text)


def _bare(word: str) -> str:
    parts = unicodedata.normalize("NFD", word.replace("đ", "d"))
    return "".join(c for c in parts if not unicodedata.combining(c))


def _vi(pattern: str) -> str:
    """Let every Vietnamese word of a pattern also match without its diacritics.

    ``@word`` keeps its diacritics: "vẽ" (draw) and "về" (about) are both "ve" without them.
    """
    def either(m: re.Match[str]) -> str:
        word = m.group(2)
        bare = _bare(word)
        return word if bare == word or m.group(1) else f"(?:{word}|{bare})"
    return re.sub(r"(?<!\\)(@?)([^\W\d_]+)", either, unicodedata.normalize("NFC", pattern))


# ---------------------------------------------------------------- Vietnamese
# Words between the verb and its object: "tạo giúp tôi một đoạn ..."
_F = (r"(?:(?:thêm|ra|giúp|hộ|cho|tôi|mình|em|anh|chị|tớ|một|hai|ba|vài|mấy|nhiều|các|những|số|đoạn|bức|"
      r"tấm|chiếc|ngay|luôn|hoàn toàn|\d{1,2}) )*")
_VIDEO = r"(?:video|vidéo|clip|phim|footage|b-?roll)"
_PICTURE = r"(?:hình ảnh|ảnh|hình|tranh)"
_MUSIC = r"(?:bài nhạc|bản nhạc|nhạc nền|nhạc|bài hát|ca khúc|giai điệu)"
_VOICE = r"(?:giọng đọc|giọng nói|giọng|lồng tiếng|thuyết minh|lời thoại|voice ?over|voice)"
_ANY = rf"(?:{_VIDEO}|{_PICTURE}|{_MUSIC}|{_VOICE}|cảnh|nhân vật)"
# "ai" is also Vietnamese for "who": "video ai cũng thích"; "video AI này" is one that exists.
_AI = (r"(?:a\.?i\b\.?|trí tuệ nhân tạo)(?! (?:cũng|đó|đấy|mà|nấy|biết|xem|ngờ|là|muốn|thích|này|kia|trên|"
       r"đã|vừa|của|có sẵn|ngắn|dài|nét|mượt|sáng|rõ|nhanh|chậm|gọn|hay hơn|đẹp hơn)\b)")
# What follows "cảnh" when it is a scene of the material, or not a scene at all ("cảnh báo").
_SCENE_OK = (r"(?: ?(?:$|[^\w\s])| (?:\d|số|thứ|hai|ba|bốn|năm|đầu|cuối|kết|mở đầu|này|đó|đấy|kia|trên|dưới|trước|"
             r"sau|giữa|chính|quay(?! mới)|gốc|cũ|từ|đã|vừa|có sẵn|trong|vào|và|của|cho|để|ở|báo|quan|chậm|nhanh|slow|zoom|"
             r"fade|mờ|chuyển|giới thiệu|nóng|cận|toàn|trung|tôi|mình|a|b)\b)")
_SUBJECT = (r"(?:con (?!số|dấu|trỏ|chữ|logo|sticker|tem)|@chú (?!thích|ý|giải|trọng|thuật)|chu (?:meo|cho|chim|gau|tho|voi|ho|rong|khi|be)\b|cô gái|cô bé|chàng trai|cậu bé|"
            r"em bé|người mẫu|người đàn ông|người phụ nữ|phong cảnh)")
_SHAPE = r"(?! (?:tròn|vuông|chữ nhật|tam giác|mũi tên|trái tim|elip|oval|ngôi sao|dạng|thức|khối|nét|học))"

_SENTENCE, _CLAUSE = "sentence", "clause"
# (pattern, where material that is already there may be named, what it can be excused by)
_VI_RULES: list[tuple[str, str, str]] = [
    # AI is named
    (rf"(?:tạo|làm|dựng) {_F}{_VIDEO} (?:mới )?(?:bằng |với |từ )?{_AI}", _SENTENCE, "footage"),
    (rf"(?:tạo|sinh|làm|vẽ|dựng|thêm|chèn|lồng|ghép|dùng|đổi sang|thay bằng) {_F}(?:cảnh|nhân vật|{_PICTURE}|{_MUSIC}|{_VOICE}) "
     rf"(?:nền |minh họa |nói |mới )*(?:bằng |với |từ )?{_AI}", _CLAUSE, ""),
    (rf"(?:tạo|sinh|vẽ) {_F}{_ANY} (?:[\w-]+ ){{0,6}}(?:bằng|nhờ) {_AI}", _SENTENCE, "any"),
    (rf"(?:dùng|nhờ|sử dụng|cho|để|bảo|kêu) (?:công cụ )?(?:ai|a\.i\.?|trí tuệ nhân tạo|muse) (?:để )?(?:tự |tự động )?"
     rf"(?:tạo|sinh|vẽ|sáng tác) {_F}{_ANY}\b", _SENTENCE, "any"),
    (rf"(?:thành|bằng) {_F}(?:{_VIDEO}|cảnh|{_PICTURE}|{_MUSIC}|{_VOICE}) {_AI}", _CLAUSE, ""),
    # "sinh" only means to generate
    (rf"(?<!học )(?<!vệ )(?<!phát )(?<!thí )(?<!nữ )(?<!nam )(?<!khai )\bsinh {_F}{_ANY}\b", _CLAUSE, "any"),
    (r"sinh (?:thêm|ra) cảnh\b", _CLAUSE, "any"),
    # footage
    (rf"(?:tạo|làm|quay|dựng) {_F}{_VIDEO} (?:hoàn toàn )?mới (?:hoàn toàn )?(?:nói )?(?:về|cảnh|có cảnh|quay cảnh|một |{_SUBJECT})", _SENTENCE, "any"),
    (rf"(?:tạo|làm|quay) {_F}{_VIDEO} (?:về )?(?:một |hai |những |đàn |bầy )?{_SUBJECT}", _SENTENCE, "any"),
    (rf"tạo {_F}{_VIDEO} (?:[\w-]+ ){{0,3}}từ (?:đầu|con số (?:0|không)|văn bản|prompt|mô tả)\b", _CLAUSE, ""),
    (rf"(?:thêm|bổ sung|@vẽ|tạo) {_F}cảnh(?!{_SCENE_OK})", _CLAUSE, "any"),
    (rf"(?:tạo|sinh) (?:thêm|ra) {_F}cảnh(?= ?(?:$|[^\w\s]| (?:và|vào|cho)\b))", _CLAUSE, "any"),
    (rf"(?:chèn|làm|dựng|quay|nghĩ) {_F}(?:cảnh|cảnh quay) mới\b", _CLAUSE, "any"),
    (r"(?:thêm|tạo) (?:\w+ )?cảnh quay mới\b", _CLAUSE, "any"),
    (rf"thêm (?:một |vài |mấy )?đoạn phim(?!{_SCENE_OK})", _CLAUSE, "any"),
    # people and animals
    (rf"(?:thêm|cho thêm) (?:một |hai |vài |\d )?{_SUBJECT}", _CLAUSE, "any"),
    (rf"tạo {_F}nhân vật\b", _CLAUSE, "any"),
    (r"thêm (?:một |vài |\d )?nhân vật (?:mới|hoạt hình|phụ|khác|con|cô|chú)\b", _CLAUSE, "any"),
    # pictures
    (rf"(?<!\w)(?:@vẽ|ve(?= (?:them|cho|giup)\b)) {_F}(?:nhân vật|bức|tấm|tranh|ảnh|hình ảnh|hình{_SHAPE}|{_SUBJECT}|ngôi nhà|cái cây|bầu trời)", _CLAUSE, "any"),
    (r"(?<![^\n.,;:] )(?<![^\n.,;: ])ve (?:mot )?(?:con|nhan vat|buc|co gai) ", _CLAUSE, "any"),  # "vẽ" typed without its mark
    (rf"tạo {_F}(?:hình ảnh|ảnh|hình|tranh) (?:nền |minh họa |sản phẩm |bìa )*(?:mới|minh họa|về|(?:một |hai )?{_SUBJECT})", _CLAUSE, "any"),
    (r"tạo thêm (?:\w+ )?(?:hình ảnh|ảnh)\b", _CLAUSE, "any"),
    # music and voice
    (rf"(?:tạo|soạn|viết) {_F}{_MUSIC}(?! (?:nhỏ|to|lớn|êm dần|fade|mượt|đều|dần|theo))\b", _CLAUSE, "any"),
    (rf"sáng tác {_F}(?:{_MUSIC}|lời)\b", _CLAUSE, "any"),
    (rf"(?:làm|phối|thêm) {_F}(?:bài nhạc|bản nhạc|bài hát|nhạc nền|nhạc) mới (?:hoàn toàn|tự|do)\b", _CLAUSE, "any"),
    (rf"tạo {_F}{_VOICE}(?! (?:nói |đọc )?(?:rõ|to|nhỏ|vang|trầm|ấm))\b", _CLAUSE, "any"),
    (r"(?:nhân bản|clone|bắt chước|giả) giọng\b", _CLAUSE, ""),
    (r"(?:chuyển|đổi|biến) (?:văn bản|chữ|phụ đề|kịch bản)(?: \w+){0,2} thành (?:giọng|tiếng nói|lời nói)", _CLAUSE, ""),
]

# ---------------------------------------------------------------- English
_NEW = r"(?:an?|some|another|more|new|additional|extra|several|few|one|two|three|\d{1,2})"
_ADJ = (r"(?:(?!(?:fade|transition|title|text|cut|zoom|to|between|in|on|for|at|of|over|after|before|from|and|with|without|no|out|where|when|while|using|by|as|then|so|effect|"
        r"caption|captions|subtitle|subtitles|logo|the|this|that|my|our|your|each|every|per|sound|border|blur|filter|label|speed|"
        r"blurred|pause|break|marker|space|gap)\b)[\w'-]+ )")
_NOT_MEDIA = (r"(?![\w-]|['’]s| (?:subtitles?|captions?|thumbnails?|transcripts?|titles?|transitions?|effects?|cuts?|fades?|"
              r"overlays?|numbers?|labels?|changes?|list|order|breaks?|speed|volume|level|track|preview|file|export|version|"
              r"borders?|frames?|grid|collage|in picture|stabili[sz]ation|length|duration|quality|sync|mix|ducking)\b)")
_EN_RULES: list[tuple[str, str, str]] = [
    (rf"generat(?:e|ing) (?:me |us )?(?:{_NEW} )+{_ADJ}{{0,4}}(?:videos?|clips?|footage|scenes?|shots?|images?|pictures?|photos?|"
     rf"music|songs?|soundtracks?|voices?|voice-?overs?|narrations?|speech|b-?roll|characters?|backgrounds?){_NOT_MEDIA}", _SENTENCE, "any"),
    (rf"generat(?:e|ing) (?:videos?|footage|scenes|images|pictures|photos|music|songs?|speech|b-?roll){_NOT_MEDIA}", _SENTENCE, "any"),
    (rf"(?:create|make|produce|creating|making|compose|synthesi[sz]e) (?:me |us )?(?:{_NEW} )+{_ADJ}{{0,3}}(?:scenes?|footage|"
     rf"images?|pictures?|songs?|music|soundtracks?|voice-?overs?|narrations?|characters?|b-?roll){_NOT_MEDIA}", _SENTENCE, "any"),
    (rf"(?:create|make|produce|creating|making) (?:me |us )?(?:{_NEW} )*{_ADJ}{{0,3}}(?:videos?|clips?) (?:of|about|showing|featuring) "
     r"(?!the\b|my\b|our\b|this\b|these\b|those\b|that\b|each\b|only\b|all\b|just\b|scenes?\b|clips?\b|\d)", _SENTENCE, "any"),
    (rf"(?:add|insert|include|adding) (?:{_NEW} )+{_ADJ}{{0,2}}(?:scenes?|footage|characters?|b-?roll){_NOT_MEDIA}", _CLAUSE, "any"),
    (rf"(?:draw|paint) (?:me )?(?:{_NEW} )+{_ADJ}{{0,2}}(?:characters?|cats?|dogs?|person|people|scenes?|pictures?|images?|backgrounds?)\b", _CLAUSE, "any"),
    (rf"(?:add|use|insert|include|make|create|generate|put|produce)(?:ing)? (?:me |us )?(?:{_NEW} )*{_ADJ}{{0,2}}ai[- ](?:generated[- ])?"
     rf"(?:videos?|clips?|footage|scenes?|images?|pictures?|music|songs?|voices?|voice-?overs?|narrations?|b-?roll|characters?){_NOT_MEDIA}", _CLAUSE, ""),
    (r"(?:text|image|photo)[- ]to[- ](?:video|image|music|speech|voice)", _CLAUSE, ""),
    (r"compose (?:\w+ ){0,3}(?:music|song|soundtrack|melody)\b", _CLAUSE, "any"),
    (r"clone (?:\w+ ){0,2}voice\b", _CLAUSE, ""),
]

_RULES = [(re.compile(r"(?<!\w)" + _vi(p)), scope, excuse) for p, scope, excuse in _VI_RULES] + [
    (re.compile(r"(?<![\w-])" + p), scope, excuse) for p, scope, excuse in _EN_RULES]
# Only what names AI or a generation tool: for skill files, which talk about media a lot.
_NAMED_AI = re.compile(
    _vi(rf"(?<!\w)(?:tạo|sinh|vẽ|thêm|dùng|làm) {_F}{_ANY} (?:mới )?(?:bằng )?{_AI}")
    + r"|\bmedia\.(?:generate|create)_\w+|\b(?:generate|create)_(?:\w+_)?(?:video|image|music|audio|speech)\b"
    r"|\b(?:text|image)_to_(?:video|image|speech|music)\b"
    rf"|(?<![\w-])(?:generate|create|make|use) (?:{_NEW} )*{_ADJ}{{0,2}}ai[- ](?:generated[- ])?(?:video|clip|footage|scene|image|music|voice)")

_FOOTAGE = (r"(?:tư liệu|nguyên liệu|(?:từ|trong|the|my|our|raw|original|this|these) footage|(?:video|clip|phim|cảnh quay)s? (?:gốc|cũ|này|trên|đó|đã|vừa|tôi|mình|em|có sẵn|đính kèm|của (?:tôi|mình|em|shop|chúng))|"
            r"(?:từ|trong) (?:các |những |một |mấy |hai |ba |\d+ )?(?:video|clip|phim|cảnh|đoạn|file)|(?:my|the|these|uploaded|attached|existing) (?:\w+ )?(?:clips?|videos?|footage))")
_MATERIAL = re.compile(_vi(
    rf"(?<!\w)(?:{_FOOTAGE}|tải lên|up lên|đính kèm|gửi kèm|có sẵn|sẵn có|(?:tôi|mình|em|đã|vừa|anh|chị) (?:đã |vừa )?(?:gửi|up|quay|chụp|thu|tải|upload)|"
    rf"của (?:tôi|mình|em|shop|chúng tôi|bên mình)|(?:ảnh|hình|nhạc|file|logo) (?:gốc|cũ|này|trên|đó|đã|vừa)|"
    rf"từ (?:các |những |một |mấy |hai |ba |\d+ )?(?:ảnh|hình|khung hình|frame|phần|timeline|dự án|project)|trong (?:dự án|project|kho|timeline|thư mục))"
    r"|upload|\battached|\bexisting\b|\bprovided\b|\bi (?:sent|shot|recorded|have)\b|\bmy (?:\w+ )?(?:photos?|images?|pictures?|music|songs?|voice|files?|assets?)\b"
    r"|\bfrom (?:the|my|our|this|these|those|scenes?|clips?)\b"))
_FOOTAGE_RE = re.compile(r"(?<!\w)" + _vi(_FOOTAGE))
_REFUSED = re.compile(_vi(
    r"(?:(?<!\w)(?:không|đừng|@chớ|cấm|ko|kh?|@tránh|chưa|chẳng|@khỏi)(?: (?:được|cần|cần phải|muốn|phải|nên|có|bao giờ|ai|tự|tự ý|tự động|gọi|dùng|công cụ))*"
    r"|(?:\b(?:not|never|without|no|avoid|stop)|n['’]?t)(?: (?:to|ever|any|need|want|please|try|have|you|be|been|use))*) ?$"))
_SHOWN = re.compile(_vi(
    r"(?:(?<!\w)(?:chữ|tiêu đề|phụ đề|dòng|câu|nội dung|ghi|hiện|hiển thị|text|title|caption|subtitle|says?|saying|reads?|reading)(?: là| ghi| chữ)?) ?:? ?$"))
_QUOTED = re.compile(r"\"[^\"\n]*\"|“[^”\n]*”|«[^»\n]*»|‘[^’\n]*’|(?<!\w)'[^'\n]*'(?!\w)")
_NEGATION = re.compile(_vi(
    r"(?<!\w)(?:không|đừng|cấm|chặn|tránh|0 ?%|tuyệt đối không|no|not|never|without|forbidden|prohibit\w*|disallow\w*|blocked|avoid|instead of)(?!\w)|n['’]t\b"))


def _part(text: str, start: int, end: int, scope: str) -> str:
    """The sentence, or the clause, around a hit."""
    stop = r"[.!?;](?=\s|$)|\n" + (r"|," if scope == _CLAUSE else "")
    left = max((m.end() for m in re.finditer(stop, text[:start])), default=0)
    right = re.search(stop, text[end:])
    return text[left:end + right.start() if right else len(text)]


def negated(text: str, start: int, reach: int = 300) -> bool:
    """A prohibition stands before this place, or on its line."""
    line_end = text.find("\n", start)
    line_start = text.rfind("\n", 0, start) + 1
    return bool(_NEGATION.search(text[max(0, start - reach):start])
                or _NEGATION.search(text[line_start:line_end if line_end >= 0 else len(text)]))


def find_generation_request(text: str) -> str | None:
    """The words that ask for new media, or None."""
    said = plain(text)
    # A quoted title is shown on screen, it is not a wish. A wish that is all quote is read.
    unquoted = _QUOTED.sub(" \u2026 ", said)
    if len(re.findall(r"\w+", unquoted)) >= 2:
        said = re.sub(r" {2,}", " ", unquoted)
    for rule, scope, excuse in _RULES:
        for m in rule.finditer(said):
            before = said[max(0, m.start() - 60):m.start()]
            if _REFUSED.search(before) or _SHOWN.search(before):
                continue
            where = _part(said, m.start(), m.end(), scope)
            if (excuse == "any" and _MATERIAL.search(where)) or (excuse == "footage" and _FOOTAGE_RE.search(where)):
                continue
            return m.group(0).strip()
    return None


def find_named_ai(text: str) -> str | None:
    """A skill file that orders AI media by name, outside of a prohibition."""
    said = plain(text)
    return next((m.group(0) for m in _NAMED_AI.finditer(said) if not negated(said, m.start())), None)
