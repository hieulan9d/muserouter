# -*- coding: utf-8 -*-
"""
Step 2 — Bespoke Zero-Template Keyframe Generation for M01 (261210/261211 Benchmark Episode):
"Chén Thuốc Bắc Đắng Bị Đổ Đi Và Tờ Giấy Xét Nghiệm Dị Ứng Trong Túi Áo"
Strictly enforces:
  1. 1:1 Canonical G01 CHARACTER\ face crops (G01_03a Bà Hạnh, G01_05a Thảo, G01_08 Linh, G01_04b Tuấn).
  2. Two-way OTS eyeline lock on confrontation (S02 <-> S03): zero staring into empty space.
  3. Causal physical continuity for evidence arrival (S05 Walk-In Doorway holding report -> S06 45-deg Table Placement before Bà Hạnh -> S07 Horrified Reaction -> S08 28mm Static Wide Master).
  4. Persistent locked seating (Back-left = Bà Hạnh, Front-left = Linh, Right = Thảo, Standing = Tuấn).
"""
from concurrent.futures import ThreadPoolExecutor
import os
import sys

from PIL import Image, ImageDraw, ImageFilter, ImageFont

sys.path.insert(0, r"C:\AI\full studio\output\k4-muse-cinema-261210")
from stage2_shoot_10_muse_cinema_shots import muse_gen_keyframe

OUT_DIR = r"C:\AI\full studio\output\k4-muse-m01-bespoke-261211"
KF_DIR = os.path.join(OUT_DIR, "keyframes")
CAST_DIR = r"C:\AI\full studio\output\k4-muse-10eps-261210\cast_refs_hq"
os.makedirs(KF_DIR, exist_ok=True)

W, H = 1080, 1920

def rp(code: str, mode: str) -> str:
    p = os.path.join(CAST_DIR, f"{code}_{mode}.jpg")
    assert os.path.exists(p), f"Missing ref {p}"
    return p

ROOM_BASE = (
    "inside the SAME upscale warm Hanoi townhouse dining room with wooden-blind window casting golden 4800K afternoon light beams, "
    "dark polished rectangular walnut dining table, wood-and-glass hallway door in the background, and cream-and-brass chandelier overhead. "
    "BARE dark polished walnut tabletop with ONLY a dark ceramic herbal-medicine bowl on a saucer and a small brown kraft herbal sachet (ZERO tablecloth, ZERO extra food dishes). "
    "Kodak Vision3 500T 2383 35mm theatrical film texture, lifted #16151C shadows, natural skin texture, ZERO black bars, ZERO subtitles, ZERO watermarks"
)

D_HANH = "Bà Hạnh (sharp-featured 52yo mother-in-law, fair round face, wavy reddish-brown shoulder hair, pearl stud earrings, gold pendant, brown puff-sleeve dress with THREE 3D brown fabric roses on right shoulder)"
D_THAO = "Thảo (gentle 27yo daughter-in-law, soft wavy dark-brown hair, black four-leaf clover necklace, cream-white off-shoulder pleated dress)"
D_LINH = "Linh (stylish 24yo sister-in-law, long wavy honey-blonde hair, gold double-C pearl earring, white asymmetrical off-shoulder lace top and black shorts)"
D_TUAN = "Tuấn (handsome 30yo husband, youthful smooth face, short curly dark hair, crisp white long-sleeve button dress shirt and grey tailored trousers)"

SEAT_LOCK = "EXACT LOCKED SEATING: Bà Hạnh on back-left walnut chair, Linh on front-left walnut chair beside her mother, Thảo across on right walnut chair"

KFS = [
    {
        "id": "S01",
        "label": "28mm Establishing Three-Shot",
        "refs": [rp("G01_03a", "2panel"), rp("G01_08", "2panel"), rp("G01_05a", "2panel")],
        "prompt": (
            f"Photorealistic vertical 9:16 28mm cinema Establishing Three-Shot {ROOM_BASE}. "
            f"{SEAT_LOCK} (Reference 1=Bà Hạnh back-left, Reference 2=Linh front-left, Reference 3=Thảo right). "
            "Right side: Thảo holds a ceramic spoon hovering over the dark ceramic herbal-medicine bowl, winces subtly with slight nausea, and gently pushes the saucer two inches away across the bare walnut wood while Bà Hạnh narrows her eyes across the table and Linh watches slyly. ZERO strangers, ZERO text."
        ),
    },
    {
        "id": "S02",
        "label": "Low-Angle -22deg OTS Past Thảo -> Bà Hạnh",
        "refs": [rp("G01_03a", "face"), rp("G01_03a", "body"), rp("G01_05a", "2panel")],
        "prompt": (
            f"Photorealistic vertical 9:16 cinema frame — STEEP LOW-ANGLE (-22 degrees looking UP) OVER-THE-SHOULDER SHOT {ROOM_BASE}. "
            f"FOREGROUND RIGHT EDGE (out-of-focus bokeh back of head and cream-white off-shoulder sleeve of Thảo Reference 3 framing 25% right edge). "
            f"MAIN SUBJECT LEFT-CENTER IN SHARP FOCUS looking DIRECTLY down-right into Thảo's eyes (exact 2-way OTS eyeline match): {D_HANH} (100% match to Reference 1 & 2) slamming her right palm sharply onto the bare walnut wood right next to the dark ceramic herbal bowl and brown herbal sachet with fierce accusing glare. ZERO other strangers, ZERO text."
        ),
    },
    {
        "id": "S03",
        "label": "High-Angle +28deg Reverse OTS -> Thảo",
        "refs": [rp("G01_05a", "face"), rp("G01_05a", "body"), rp("G01_03a", "2panel")],
        "prompt": (
            f"Photorealistic vertical 9:16 cinema frame — STEEP HIGH-ANGLE (+28 degrees looking DOWNWARD, 50mm f/1.8) REVERSE OVER-THE-SHOULDER CLOSE-UP {ROOM_BASE}. "
            f"FOREGROUND LEFT EDGE (out-of-focus bokeh brown puff-sleeve shoulder with brown roses and wavy reddish hair of Bà Hạnh Reference 3 framing 25% left edge). "
            f"MAIN SUBJECT RIGHT-CENTER IN SHARP FOCUS looking DIRECTLY up-left at Bà Hạnh (exact 2-way OTS eyeline match): {D_THAO} (100% match to Reference 1 & 2) seated by the walnut table with moist glistening eyes beside the dark ceramic herbal bowl, holding a tissue near her chest in quiet hurt. ZERO other strangers, ZERO text."
        ),
    },
    {
        "id": "S04",
        "label": "75deg Bird's-Eye Overhead Table",
        "refs": [rp("G01_03a", "2panel"), rp("G01_08", "2panel"), rp("G01_05a", "2panel")],
        "prompt": (
            f"Photorealistic vertical 9:16 28mm 75-DEGREE BIRD'S-EYE OVERHEAD TOP-DOWN SHOT looking down onto the dining table {ROOM_BASE}. "
            f"{SEAT_LOCK} — ALL THREE WOMEN clearly seated at the BARE walnut table (Reference 1=Bà Hạnh back-left arms resting tensely beside the brown sachet, Reference 2=Linh front-left leaning inward smirking mockingly across at Thảo, Reference 3=Thảo right seated with hands clasped humbly beside the dark herbal bowl). Notice warm light spilling from the wood-glass hallway door at top of frame. ZERO strangers, ZERO text."
        ),
    },
    {
        "id": "S05",
        "label": "Through-Glass Doorway Walk-In (Tuấn Enters Holding Sheet)",
        "refs": [rp("G01_04b", "2panel"), rp("G01_03a", "2panel"), rp("G01_05a", "2panel")],
        "prompt": (
            f"Photorealistic vertical 9:16 50mm Deep-Focus CAUSAL ENTRANCE SHOT from inside the dining room looking toward the wood-and-glass hallway doorway {ROOM_BASE}. "
            f"FOREGROUND BLURRED CORNERS: partial back of Bà Hạnh's brown shoulder on far left edge and Thảo's cream dress on far right edge seated at the walnut table turning their heads toward the doorway. "
            f"CENTER MAIN FOCUS stepping briskly forward through the open doorway toward the dining table: {D_TUAN} (100% match to Reference 1: youthful 30yo face, curly dark hair, white dress shirt, grey trousers), clearly gripping a folded white hospital lab report sheet in his raised right hand with urgent protective alarm. ZERO strangers, ZERO text."
        ),
    },
    {
        "id": "S06",
        "label": "28-32mm Static 45deg Tabletop Placement (Bowl + Paper + Tuan + Hanh)",
        "refs": [rp("G01_04b", "2panel"), rp("G01_03a", "2panel"), rp("G01_05a", "2panel")],
        "prompt": (
            f"Photorealistic vertical 9:16 28mm-32mm STATIC 45-DEGREE TABLETOP MEDIUM-WIDE SHOT keeping ALL elements comfortably inside the center 75% of frame with generous margins (NO disembodied floating hands!) {ROOM_BASE}. "
            f"LEFT SIDE OF FRAME: {D_HANH} (Reference 2) seated on back-left chair staring down at the table in stunned shock with mouth closed. "
            f"CENTER-BOTTOM WALNUT TABLETOP IN FULL VIEW: BOTH the dark ceramic herbal-medicine bowl on its saucer + brown kraft herbal sachet AND immediately beside it a clean crisp white A4 hospital lab report sheet with ONE single round red hospital stamp at bottom-right and soft slightly out-of-focus neutral gray printed form lines (ZERO legible tiny body text, ZERO gibberish paragraphs, ZERO Chinese characters). "
            f"RIGHT SIDE OF FRAME: {D_TUAN} (Reference 1 in crisp white dress shirt) standing behind {D_THAO} (Reference 3 seated right) leaning forward well inside the right margin, tapping his right index finger beside the single round red stamp while looking straight across the table at Bà Hạnh. ZERO strangers."
        ),
    },
    {
        "id": "S07",
        "label": "85mm Horrified Reaction Two-Shot (Linh Left + Bà Hạnh Right)",
        "refs": [rp("G01_08", "2panel"), rp("G01_03a", "2panel")],
        "prompt": (
            f"Photorealistic vertical 9:16 85mm REACTION TWO-SHOT focusing on the left side of the bare walnut dining table {ROOM_BASE}. "
            f"EXACT LEFT-RIGHT COMPOSITION LOCK: "
            f"LEFT HALF OF FRAME = {D_LINH} (Reference 1, honey-blonde hair, white lace top, seated on front-left chair) pale and silent with mouth completely closed in speechless guilt looking down at the paper; "
            f"RIGHT HALF OF FRAME = {D_HANH} (Reference 2, brown puff-sleeve dress with 3 shoulder roses, seated beside Linh) freezing wide-eyed in horrified realization pulling both hands back above the table. "
            f"LOWER FOREGROUND TABLETOP: the dark ceramic herbal-medicine bowl beside the SAME clean white hospital report paper showing ONLY ONE single round red hospital stamp matching Scene 6 (NOT two red stamps, ZERO gibberish text, ZERO Chinese characters). ZERO strangers."
        ),
    },
    {
        "id": "S08",
        "label": "28mm Static Wide Master Spatial Release (All 4 Cast)",
        "refs": [rp("G01_03a", "2panel"), rp("G01_08", "2panel"), rp("G01_05a", "2panel"), rp("G01_04b", "2panel")],
        "prompt": (
            f"Photorealistic vertical 9:16 28mm STATIC WIDE MASTER SHOT {ROOM_BASE}. "
            f"ALL FOUR FAMILY MEMBERS 100% VISIBLE INSIDE LOCKED FRAME with generous margins from left/right walls: "
            f"front-left chair = {D_LINH} (Reference 2) seated bowing her head quietly in remorse; "
            f"back-left chair = {D_HANH} (Reference 1) seated pushing the dark herbal bowl back aside and gently sliding a clear glass of warm water toward the right across the bare walnut wood beside the white lab sheet; "
            f"right chair = {D_THAO} (Reference 3) seated calmly nodding with soft relief; "
            f"standing right behind Thảo's chair = {D_TUAN} (Reference 4) resting both hands gently and protectively on Thảo's shoulders. ZERO strangers, ZERO text."
        ),
    },
    {
        "id": "S09_CTA",
        "label": "50mm f/1.8 Direct-to-Lens Solo CTA",
        "refs": [rp("G01_05a", "face"), rp("G01_05a", "body")],
        "prompt": (
            f"Photorealistic vertical 9:16 50mm f/1.8 INTIMATE SOLO DIRECT-TO-CAMERA MEDIUM CLOSE-UP {ROOM_BASE}. "
            f"ONLY ONE SINGLE PERSON IN FRAME (ZERO background extras, warm soft-focus wooden blinds and dining room behind her): "
            f"{D_THAO} (100% exact match to Reference 1 & 2) looking directly into the camera lens with gentle warm eye contact and sincere dignity. ZERO text, ZERO watermarks."
        ),
    },
]


def main():
    def _gen(item):
        sid = item["id"]
        out_jpg = os.path.join(KF_DIR, f"kf_{sid}.jpg")
        if os.path.exists(out_jpg) and os.path.getsize(out_jpg) > 75000:
            return sid, out_jpg
        raw_jpg = out_jpg + ".raw.jpg"
        muse_gen_keyframe(f"M01B_{sid}", item["prompt"], item["refs"], raw_jpg, retries=6)
        im = Image.open(raw_jpg).convert("RGB").resize((W, H), Image.Resampling.LANCZOS)
        im = im.filter(ImageFilter.UnsharpMask(radius=1.05, percent=60, threshold=2))
        im.save(out_jpg, quality=94)
        if os.path.exists(raw_jpg):
            os.remove(raw_jpg)
        return sid, out_jpg

    with ThreadPoolExecutor(max_workers=5) as pool:
        results = dict(pool.map(_gen, KFS))

    # Build Check_M01_Bespoke_9KFs.jpg contact sheet (5 cols x 2 rows)
    cw, ch = 360, 640
    sheet = Image.new("RGB", (cw * 5, ch * 2), (20, 19, 26))
    dr = ImageDraw.Draw(sheet)
    fp_font = r"C:\Users\lmtcv\AppData\Local\Microsoft\Windows\Fonts\BeVietnamPro-SemiBold.ttf"
    font = ImageFont.truetype(fp_font, 16) if os.path.exists(fp_font) else ImageFont.load_default()
    for i, item in enumerate(KFS):
        sid = item["id"]
        c, r = i % 5, i // 5
        im = Image.open(results[sid]).convert("RGB").resize((cw - 12, ch - 44), Image.Resampling.LANCZOS)
        sheet.paste(im, (c * cw + 6, r * ch + 6))
        dr.text((c * cw + 10, r * ch + ch - 32), f"{sid}: {item['label'][:36]}", fill=(255, 224, 112), font=font)
    cs_p = os.path.join(OUT_DIR, "Check_M01_Bespoke_9KFs.jpg")
    sheet.save(cs_p, quality=93)
    print("CHECK_9KFS_DONE ->", cs_p, flush=True)


if __name__ == "__main__":
    main()
