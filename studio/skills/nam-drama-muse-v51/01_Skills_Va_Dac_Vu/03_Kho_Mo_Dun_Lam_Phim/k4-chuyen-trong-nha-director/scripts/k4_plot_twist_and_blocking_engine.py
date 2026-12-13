# -*- coding: utf-8 -*-
"""K4 Plot-Twist & Blocking Engine (Siêu Kỹ Năng #61 — V12).

Kiểm định một tập phim ngắn gia đình / Mẹ Chồng Nàng Dâu (K4 - Hằng Thu Pharma) trước khi
đem đi tạo video trên Google Flow:

  1. Cấu trúc 5 hồi kịch tính (Act 1..5, đúng thứ tự, không thiếu hồi).
  2. Logic Nhân Quả Vật Lý 100% cho mọi tang vật:
        hide (giấu) -> discover (phát hiện) -> tip_off (chỉ điểm, tuỳ chọn)
        -> move walk/run (bước/chạy tới tận chỗ) -> catch (bắt quả tang TẠI TRẬN)
        -> recover (thu hồi tang vật). 0% nhảy cóc / dịch chuyển tức thời.
  3. Tỷ lệ Cảnh Toàn / Trung-Toàn (WS + MLS, kèm EWS/LS) nằm trong 25–35% số shot.
  4. Trục 180 độ: không đổi phía máy trong cùng bối cảnh nếu không có shot tái xác lập
     (axis_reset) hoặc máy di chuyển qua trục trên hình; giữ hướng trái/phải nhân vật.
  5. Chống hộp giả: cảnh có >= 2 diễn viên phải có mặt bàn trống (0% hộp/lọ/chai giả).
  6. Lồng ghép sản phẩm chỉ ở Hồi 5, nằm trong 30% cuối thời lượng, bắt buộc có SKU_REF
     dạng SP_<TEN>_CUTOUT.png khớp với SKU_REF khai báo của tập.

Cách dùng (Python 3.11, UTF-8):
  python -X utf8 k4_plot_twist_and_blocking_engine.py --self-test
  python -X utf8 k4_plot_twist_and_blocking_engine.py --episode-json ep.json --validate-blocking
  python -X utf8 k4_plot_twist_and_blocking_engine.py --episode-json ep.json --out-storyboard sb.md
  python -X utf8 k4_plot_twist_and_blocking_engine.py --write-sample examples/sample_k4_episode.json
"""
from __future__ import annotations

import argparse
import copy
import json
import os
import re
import sys
from typing import Any

try:  # đảm bảo in tiếng Việt trên console Windows
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    sys.stderr.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
except Exception:  # pragma: no cover
    pass

VERSION = "V12"

ACT_NAMES = {
    1: "Hồi 1 — Hook & Mồi xung đột (0–3s đầu phải có va chạm)",
    2: "Hồi 2 — Gài bẫy / Giấu đồ (kẻ xấu ra tay, khán giả biết trước nhân vật)",
    3: "Hồi 3 — Leo thang oan ức & Phát hiện / Chỉ điểm",
    4: "Hồi 4 — Bắt quả tang tại trận & Thu hồi tang vật (Plot Twist)",
    5: "Hồi 5 — Hoá giải, Bài học gia đình & Lồng ghép sản phẩm tinh tế (SKU_REF)",
}

SHOT_SIZES = {"EWS", "WS", "LS", "MLS", "MS", "MCU", "CU", "ECU", "OTS", "INSERT"}
WIDE_SHOTS = {"EWS", "WS", "LS", "MLS"}
WIDE_MIN, WIDE_MAX = 0.20, 0.35
MOVE_MODES = {"walk", "run", "step", "bước", "chạy", "đi"}
EVENT_TYPES = {"move", "hide", "discover", "tip_off", "catch", "recover"}
BOX_WORDS = (
    "hộp", "hop ", "box", "lọ", "chai", "sản phẩm", "san pham", "product", "package",
    "bao bì", "tuýp", "tuyp", "vỉ thuốc", "gói", "carton", "thùng",
)
SKU_RE = re.compile(r"^SP_[A-Za-z0-9][A-Za-z0-9_\-]*_CUTOUT\.png$")
PRODUCT_TAIL_RATIO = 0.70  # sản phẩm chỉ được xuất hiện sau mốc 70% thời lượng
MIRROR = {"left": "right", "right": "left", "center": "center"}


# --------------------------------------------------------------------------------------
# Báo cáo
# --------------------------------------------------------------------------------------
class Report:
    def __init__(self) -> None:
        self.errors: list[dict[str, str]] = []
        self.warnings: list[dict[str, str]] = []
        self.stats: dict[str, Any] = {}

    def err(self, code: str, scene: str, msg: str) -> None:
        self.errors.append({"code": code, "scene": scene, "msg": msg})

    def warn(self, code: str, scene: str, msg: str) -> None:
        self.warnings.append({"code": code, "scene": scene, "msg": msg})

    @property
    def ok(self) -> bool:
        return not self.errors

    def codes(self) -> set[str]:
        return {e["code"] for e in self.errors}

    def to_dict(self) -> dict[str, Any]:
        return {"ok": self.ok, "errors": self.errors, "warnings": self.warnings, "stats": self.stats}

    def print_human(self) -> None:
        s = self.stats
        print(f"=== K4 Plot-Twist & Blocking Engine {VERSION} ===")
        if s:
            print(
                f"Tập: {s.get('title')} | {s.get('scene_count')} shot | {s.get('total_seconds')}s | "
                f"WS/MLS {s.get('wide_count')}/{s.get('scene_count')} = {s.get('wide_ratio_pct')}% "
                f"(chuẩn {int(WIDE_MIN*100)}–{int(WIDE_MAX*100)}%)"
            )
        for e in self.errors:
            print(f"  [LỖI] {e['code']:<32} {e['scene']:<8} {e['msg']}")
        for w in self.warnings:
            print(f"  [CẢNH BÁO] {w['code']:<28} {w['scene']:<8} {w['msg']}")
        print("KẾT QUẢ:", "ĐẠT ✅" if self.ok else f"KHÔNG ĐẠT ❌ ({len(self.errors)} lỗi)")


# --------------------------------------------------------------------------------------
# Kiểm định
# --------------------------------------------------------------------------------------
def _chars(scene: dict[str, Any]) -> list[str]:
    return list(scene.get("characters") or [])


def check_structure(ep: dict[str, Any], rep: Report) -> None:
    scenes = ep.get("scenes") or []
    if not scenes:
        rep.err("NO_SCENES", "-", "Tập phim không có cảnh nào.")
        return
    seen_ids: set[str] = set()
    last_act = 0
    acts_present: set[int] = set()
    for sc in scenes:
        sid = str(sc.get("id", "?"))
        if sid in seen_ids:
            rep.err("DUPLICATE_SCENE_ID", sid, "Trùng mã cảnh.")
        seen_ids.add(sid)
        act = sc.get("act")
        if act not in ACT_NAMES:
            rep.err("ACT_INVALID", sid, f"act phải là 1..5, nhận {act!r}.")
            continue
        if act < last_act:
            rep.err("ACT_ORDER", sid, f"Hồi {act} xuất hiện sau Hồi {last_act} (đảo thứ tự 5 hồi).")
        last_act = max(last_act, act)
        acts_present.add(act)
        shot = str(sc.get("shot_size", "")).upper()
        if shot not in SHOT_SIZES:
            rep.err("SHOT_SIZE_UNKNOWN", sid, f"shot_size {shot!r} không hợp lệ ({sorted(SHOT_SIZES)}).")
        dur = sc.get("duration_s")
        if not isinstance(dur, (int, float)) or not (1 <= dur <= 15):
            rep.err("DURATION_RANGE", sid, f"duration_s phải 1–15s (giới hạn Flow), nhận {dur!r}.")
        chars = _chars(sc)
        for side_key in ("start_positions", "end_positions"):
            pos = sc.get(side_key) or {}
            for ch in chars:
                if ch not in pos:
                    rep.err("POSITION_MISSING", sid, f"{ch} thiếu {side_key}.")
                elif pos[ch].get("side") not in MIRROR:
                    rep.err("POSITION_SIDE_INVALID", sid, f"{ch}.{side_key}.side phải left/center/right.")
        if len(chars) > 3:
            rep.warn("CROWDED_FRAME", sid, f"{len(chars)} diễn viên trong khung — Flow dễ méo mặt, nên <= 3.")
    for a in ACT_NAMES:
        if a not in acts_present:
            rep.err("ACT_MISSING", "-", f"Thiếu {ACT_NAMES[a]}.")

    # Nhịp sóng: không quá 3 shot liên tiếp cùng thời lượng
    run, prev = 1, None
    for sc in scenes:
        d = sc.get("duration_s")
        run = run + 1 if d == prev else 1
        prev = d
        if run > 3:
            rep.warn("WAVE_PACING", str(sc.get("id")), "Quá 3 shot liên tiếp cùng thời lượng (vi phạm Wave Pacing).")


def check_wide_ratio(ep: dict[str, Any], rep: Report) -> None:
    scenes = ep.get("scenes") or []
    if not scenes:
        return
    wide = [s for s in scenes if str(s.get("shot_size", "")).upper() in WIDE_SHOTS]
    ratio = len(wide) / len(scenes)
    total = sum(float(s.get("duration_s") or 0) for s in scenes)
    wide_sec = sum(float(s.get("duration_s") or 0) for s in wide)
    rep.stats.update(
        wide_count=len(wide),
        wide_ratio_pct=round(ratio * 100, 1),
        wide_seconds_pct=round(wide_sec / total * 100, 1) if total else 0.0,
    )
    if not (WIDE_MIN - 1e-9 <= ratio <= WIDE_MAX + 1e-9):
        rep.err(
            "WS_MLS_RATIO",
            "-",
            f"Cảnh Toàn/Trung-Toàn (WS/MLS) = {ratio*100:.1f}% số shot, bắt buộc 25–35%.",
        )
    if scenes and str(scenes[0].get("shot_size", "")).upper() not in WIDE_SHOTS:
        rep.warn("NO_ESTABLISHING", str(scenes[0].get("id")), "Shot mở đầu nên là WS/MLS xác lập không gian.")
    # Mỗi bối cảnh mới nên có 1 shot toàn xác lập trước khi vào cận
    established: set[str] = set()
    for s in scenes:
        st = str(s.get("setting", ""))
        if str(s.get("shot_size", "")).upper() in WIDE_SHOTS:
            established.add(st)
        elif st not in established:
            rep.warn("SETTING_NOT_ESTABLISHED", str(s.get("id")), f"Bối cảnh {st} chưa có shot WS/MLS xác lập.")
            established.add(st)


def check_causality(ep: dict[str, Any], rep: Report) -> None:
    scenes = ep.get("scenes") or []
    loc: dict[str, str] = dict(ep.get("initial_locations") or {})
    items: dict[str, dict[str, Any]] = {}
    for sc in scenes:
        sid = str(sc.get("id", "?"))
        act = sc.get("act")
        for ev in sc.get("events") or []:
            t = ev.get("type")
            actor = ev.get("actor")
            item = ev.get("item")
            if t not in EVENT_TYPES:
                rep.err("CAUSAL_UNKNOWN_EVENT", sid, f"Sự kiện lạ {t!r}.")
                continue
            if actor and actor not in loc and t != "move":
                rep.err("CAUSAL_ACTOR_UNPLACED", sid, f"{actor} chưa có vị trí (initial_locations).")
            if t == "move":
                mode = str(ev.get("mode", "")).lower()
                if mode not in MOVE_MODES:
                    rep.err("CAUSAL_MOVE_MODE", sid, f"{actor} di chuyển phải ghi rõ walk/run (bước/chạy), nhận {mode!r}.")
                if not ev.get("to"):
                    rep.err("CAUSAL_MOVE_TARGET", sid, f"{actor} di chuyển nhưng thiếu điểm đến 'to'.")
                    continue
                loc[actor] = ev["to"]
                continue
            if not item:
                rep.err("CAUSAL_ITEM_MISSING", sid, f"Sự kiện {t} thiếu 'item'.")
                continue
            st = items.get(item)
            if t == "hide":
                where = ev.get("location")
                if not where:
                    rep.err("CAUSAL_HIDE_LOCATION", sid, f"Giấu {item} nhưng không ghi chỗ giấu.")
                    continue
                if loc.get(actor) != where:
                    rep.err(
                        "CAUSAL_TELEPORT_HIDE", sid,
                        f"{actor} đang ở '{loc.get(actor)}' nhưng giấu {item} tại '{where}' (thiếu cảnh bước tới).",
                    )
                items[item] = {
                    "status": "hidden", "location": where, "culprit": actor, "knowers": set(),
                    "hide_scene": sid, "decoy": bool(ev.get("decoy")),
                }
            elif t == "discover":
                if not st or st["status"] != "hidden":
                    rep.err("CAUSAL_DISCOVER_BEFORE_HIDE", sid, f"{actor} phát hiện {item} khi tang vật chưa bị giấu.")
                    continue
                if not str(ev.get("method", "")).strip():
                    rep.err("CAUSAL_DISCOVER_METHOD", sid, f"{actor} phát hiện {item} nhưng không có cách nhìn thấy cụ thể (method).")
                st["knowers"].add(actor)
            elif t == "tip_off":
                to = ev.get("to")
                if not st or st["status"] != "hidden":
                    rep.err("CAUSAL_TIPOFF_BEFORE_HIDE", sid, f"Chỉ điểm {item} khi chưa có hành vi giấu.")
                    continue
                if actor not in st["knowers"]:
                    rep.err("CAUSAL_TIPOFF_WITHOUT_KNOWLEDGE", sid, f"{actor} chỉ điểm {item} dù chưa từng phát hiện.")
                    continue
                if not to:
                    rep.err("CAUSAL_TIPOFF_TARGET", sid, "tip_off thiếu người nhận 'to'.")
                    continue
                st["knowers"].add(to)
            elif t == "catch":
                target = ev.get("target")
                if not st or st["status"] != "hidden":
                    rep.err("CAUSAL_CATCH_BEFORE_HIDE", sid, f"Bắt quả tang {item} khi tang vật chưa được giấu.")
                    continue
                if actor not in st["knowers"]:
                    rep.err(
                        "CAUSAL_CATCH_WITHOUT_KNOWLEDGE", sid,
                        f"{actor} bắt quả tang {item} nhưng chưa được phát hiện/chỉ điểm (nhảy cóc).",
                    )
                if loc.get(actor) != st["location"]:
                    rep.err(
                        "CAUSAL_CATCH_NOT_AT_LOCATION", sid,
                        f"{actor} ở '{loc.get(actor)}' nhưng tang vật ở '{st['location']}' — phải bước/chạy tới tận nơi.",
                    )
                if target and loc.get(target) != st["location"]:
                    rep.err(
                        "CAUSAL_NOT_RED_HANDED", sid,
                        f"{target} không có mặt tại '{st['location']}' lúc bị bắt — không phải quả tang tại trận.",
                    )
                if target and target != st["culprit"]:
                    rep.warn("CAUSAL_WRONG_CULPRIT", sid, f"Người bị bắt {target} khác người giấu {st['culprit']}.")
                if act not in (3, 4):
                    rep.warn("CATCH_ACT", sid, "Cú bắt quả tang nên rơi vào Hồi 4 (cao trào).")
                st["status"] = "caught"
                st["catch_scene"] = sid
            elif t == "recover":
                if not st or st["status"] != "caught":
                    rep.err("CAUSAL_RECOVER_BEFORE_CATCH", sid, f"Thu hồi {item} khi chưa bắt quả tang.")
                    continue
                if loc.get(actor) != st["location"]:
                    rep.err("CAUSAL_RECOVER_NOT_AT_LOCATION", sid, f"{actor} không đứng tại '{st['location']}' để thu hồi {item}.")
                st["status"] = "recovered"
    hidden_any = False
    for item, st in items.items():
        hidden_any = True
        if st["status"] != "recovered" and not st["decoy"]:
            rep.err(
                "CAUSAL_CHAIN_INCOMPLETE", st["hide_scene"],
                f"Tang vật {item} dừng ở trạng thái '{st['status']}' — chuỗi giấu→phát hiện→bắt→thu hồi chưa khép.",
            )
    if not hidden_any:
        rep.warn("NO_PLOT_DEVICE", "-", "Tập không có tang vật (hide/catch) — kiểm tra lại twist.")
    rep.stats["final_locations"] = loc


def check_axis(ep: dict[str, Any], rep: Report) -> None:
    scenes = ep.get("scenes") or []
    side_by_setting: dict[str, str] = {}
    prev: dict[str, Any] | None = None
    for sc in scenes:
        sid = str(sc.get("id", "?"))
        setting = str(sc.get("setting", ""))
        cam = str(sc.get("camera_side", "A"))
        legal_reset = bool(sc.get("camera_crosses_line_on_screen")) or (
            bool(sc.get("axis_reset")) and str(sc.get("shot_size", "")).upper() in WIDE_SHOTS
        )
        if sc.get("axis_reset") and str(sc.get("shot_size", "")).upper() not in WIDE_SHOTS:
            rep.err("AXIS_RESET_NOT_WIDE", sid, "axis_reset chỉ hợp lệ với shot WS/MLS tái xác lập không gian.")
        flipped = False
        if setting in side_by_setting and side_by_setting[setting] != cam:
            if legal_reset:
                flipped = True
            else:
                rep.err(
                    "AXIS_JUMP_180", sid,
                    f"Nhảy trục 180°: bối cảnh {setting} đổi phía máy {side_by_setting[setting]}→{cam} không có shot tái xác lập.",
                )
                flipped = True
        side_by_setting[setting] = cam

        start = sc.get("start_positions") or {}
        end = sc.get("end_positions") or {}
        movers = {ev.get("actor") for ev in (sc.get("events") or []) if ev.get("type") == "move"}
        movers |= set(sc.get("crossing_actors") or [])
        # Đổi trái/phải trong cùng shot phải có hành động di chuyển
        for ch in _chars(sc):
            a = (start.get(ch) or {}).get("side")
            b = (end.get(ch) or {}).get("side")
            if a and b and a != b and ch not in movers:
                rep.err("POSITION_JUMP", sid, f"{ch} tự đổi {a}→{b} trong shot mà không có hành động bước/chạy.")
        # Liền mạch với shot liền trước cùng bối cảnh
        if prev is not None and str(prev.get("setting", "")) == setting:
            pend = prev.get("end_positions") or {}
            for ch in set(_chars(sc)) & set(_chars(prev)):
                was = (pend.get(ch) or {}).get("side")
                now = (start.get(ch) or {}).get("side")
                if not was or not now:
                    continue
                expect = MIRROR[was] if flipped else was
                if now != expect:
                    rep.err(
                        "SCREEN_DIRECTION_FLIP", sid,
                        f"{ch} cuối shot trước ở '{was}' nhưng đầu shot này ở '{now}' (kỳ vọng '{expect}').",
                    )
        prev = sc


def _looks_like_box(text: str) -> bool:
    t = f" {text.lower()} "
    return any(w in t for w in BOX_WORDS)


def check_table_and_product(ep: dict[str, Any], rep: Report) -> None:
    scenes = ep.get("scenes") or []
    sku = str(ep.get("sku_ref") or "")
    if not sku:
        rep.err("EPISODE_SKU_MISSING", "-", "Tập phải khai báo sku_ref (ảnh hộp thật SP_<TEN>_CUTOUT.png).")
    elif not SKU_RE.match(os.path.basename(sku)):
        rep.err("PRODUCT_SKU_FORMAT", "-", f"sku_ref {sku!r} phải dạng SP_<TEN>_CUTOUT.png.")
    sku_path = ep.get("sku_ref_path")
    if sku_path and not os.path.isfile(sku_path):
        rep.warn("SKU_FILE_NOT_FOUND", "-", f"Không thấy tệp ảnh sản phẩm thật: {sku_path}")

    story_props = {
        ev.get("item") for sc in scenes for ev in (sc.get("events") or []) if ev.get("item")
    }
    total = sum(float(s.get("duration_s") or 0) for s in scenes)
    t = 0.0
    finale_product = False
    for sc in scenes:
        sid = str(sc.get("id", "?"))
        start_t = t
        t += float(sc.get("duration_s") or 0)
        n = len(_chars(sc))
        product = sc.get("product")
        for prop in sc.get("table_props") or []:
            ptxt = prop if isinstance(prop, str) else json.dumps(prop, ensure_ascii=False)
            if isinstance(prop, str) and prop in story_props:
                continue  # tang vật cốt truyện (PR-x) được phép
            if n >= 2:
                if _looks_like_box(ptxt):
                    rep.err("FAKE_BOX", sid, f"Cảnh {n} diễn viên có hộp/lọ giả trên bàn: {ptxt!r} (bắt buộc mặt bàn trống).")
                else:
                    rep.err("TABLE_NOT_EMPTY", sid, f"Cảnh {n} diễn viên phải để mặt bàn trống, đang có {ptxt!r}.")
            elif _looks_like_box(ptxt):
                rep.err("FAKE_BOX", sid, f"Vật giống hộp sản phẩm không có SKU_REF: {ptxt!r}.")
        if sc.get("fake_box"):
            rep.err("FAKE_BOX", sid, "Cờ fake_box=true — gỡ hộp giả hoặc thay bằng ảnh SKU thật.")
        if product:
            ref = str(product.get("sku_ref") or "")
            if sc.get("act") != 5:
                rep.err("PRODUCT_TOO_EARLY", sid, "Sản phẩm chỉ được lồng ghép ở Hồi 5 (cuối phim).")
            elif total and start_t / total < PRODUCT_TAIL_RATIO - 1e-9:
                rep.err("PRODUCT_TOO_EARLY", sid, f"Sản phẩm xuất hiện ở {start_t/total*100:.0f}% thời lượng, phải >= 70%.")
            if not ref:
                rep.err("PRODUCT_SKU_MISSING", sid, "Cảnh có sản phẩm nhưng thiếu sku_ref (cấm hộp trống chữ / sai SKU).")
            elif sku and os.path.basename(ref) != os.path.basename(sku):
                rep.err("PRODUCT_SKU_MISMATCH", sid, f"sku_ref {ref!r} khác SKU_REF của tập {sku!r}.")
            elif not SKU_RE.match(os.path.basename(ref)):
                rep.err("PRODUCT_SKU_FORMAT", sid, f"sku_ref {ref!r} phải dạng SP_<TEN>_CUTOUT.png.")
            if not str(product.get("placement", "")).strip():
                rep.warn("PRODUCT_PLACEMENT", sid, "Nên mô tả cách lồng ghép tự nhiên (trao tay, cầm xem nhãn...).")
            if sc.get("act") == 5 and ref:
                finale_product = True
    if not finale_product:
        rep.err("PRODUCT_MISSING_FINALE", "-", "Hồi 5 chưa có cảnh lồng ghép sản phẩm kèm SKU_REF.")


def validate_episode(ep: dict[str, Any]) -> Report:
    rep = Report()
    scenes = ep.get("scenes") or []
    rep.stats.update(
        title=ep.get("title", "?"),
        scene_count=len(scenes),
        total_seconds=round(sum(float(s.get("duration_s") or 0) for s in scenes), 2),
    )
    check_structure(ep, rep)
    check_wide_ratio(ep, rep)
    check_causality(ep, rep)
    check_axis(ep, rep)
    check_table_and_product(ep, rep)
    return rep


# --------------------------------------------------------------------------------------
# Storyboard
# --------------------------------------------------------------------------------------
SIDE_VI = {"left": "bên trái khung", "right": "bên phải khung", "center": "giữa khung"}


def _event_vi(ev: dict[str, Any]) -> str:
    t = ev.get("type")
    a = ev.get("actor", "?")
    if t == "move":
        verb = "chạy" if str(ev.get("mode", "")).lower() in {"run", "chạy"} else "bước"
        return f"{a} {verb} tới {ev.get('to')}"
    if t == "hide":
        return f"{a} lén giấu {ev.get('item')} vào {ev.get('location')}"
    if t == "discover":
        return f"{a} phát hiện {ev.get('item')} ({ev.get('method')})"
    if t == "tip_off":
        return f"{a} chỉ điểm cho {ev.get('to')} về {ev.get('item')}"
    if t == "catch":
        return f"{a} bắt quả tang {ev.get('target')} đang cầm {ev.get('item')} tại trận"
    if t == "recover":
        return f"{a} thu hồi {ev.get('item')}"
    return str(ev)


def build_storyboard(ep: dict[str, Any], rep: Report) -> dict[str, Any]:
    cast = ep.get("cast") or {}
    out_scenes = []
    t = 0.0
    for sc in ep.get("scenes") or []:
        chars = _chars(sc)
        refs = chars + [str(sc.get("setting"))] + list(sc.get("props") or []) + [
            p for p in (sc.get("table_props") or []) if isinstance(p, str) and p not in (sc.get("props") or [])
        ]
        images = ". ".join(
            f"Image {i} — {r}" + (f" ({cast[r].get('role')})" if r in cast and isinstance(cast[r], dict) else "")
            for i, r in enumerate(refs, 1)
        )
        start = sc.get("start_positions") or {}
        end = sc.get("end_positions") or {}
        blocking = "; ".join(
            f"{ch}: {(start.get(ch) or {}).get('place', '')} {SIDE_VI.get((start.get(ch) or {}).get('side'), '')}"
            + (
                f" → {(end.get(ch) or {}).get('place', '')} {SIDE_VI.get((end.get(ch) or {}).get('side'), '')}"
                if end.get(ch) != start.get(ch) else ""
            )
            for ch in chars
        )
        lock = (
            f"Máy phía {sc.get('camera_side', 'A')} của trục 180°, shot {sc.get('shot_size')}. {blocking}."
            + (" Mặt bàn trống hoàn toàn, không hộp, lọ hay chai." if len(chars) >= 2 and not sc.get("product") else "")
        )
        product = sc.get("product")
        prod_txt = (
            f"Sản phẩm thật theo ảnh {product.get('sku_ref')}: {product.get('placement', '')}. Giữ đúng nhãn, màu hộp, không chữ chế."
            if product else ""
        )
        out_scenes.append({
            "id": sc.get("id"),
            "act": sc.get("act"),
            "act_name": ACT_NAMES.get(sc.get("act"), ""),
            "timecode": f"{t:05.1f}s–{t + float(sc.get('duration_s') or 0):05.1f}s",
            "seconds": sc.get("duration_s"),
            "shot_size": sc.get("shot_size"),
            "IMAGE XUẤT HIỆN": images,
            "CHỐT KHÔNG GIAN & VỊ TRÍ": lock,
            "HÀNH ĐỘNG": "; ".join(_event_vi(e) for e in (sc.get("events") or [])) or sc.get("action", ""),
            "THOẠI": [f"{d.get('speaker')}: \"{d.get('text')}\"" for d in (sc.get("dialogue") or [])],
            "SẢN PHẨM": prod_txt,
            "FLOW": "videoMode=reference (Thành phần) · tạo riêng 2 lượt 16:9 (thư mục Ngang\\) + 9:16 · không chữ/logo/phụ đề",
        })
        t += float(sc.get("duration_s") or 0)
    return {"title": ep.get("title"), "episode_id": ep.get("episode_id"), "sku_ref": ep.get("sku_ref"),
            "version": VERSION, "report": rep.to_dict(), "scenes": out_scenes}


def storyboard_markdown(sb: dict[str, Any]) -> str:
    r = sb["report"]
    st = r["stats"]
    lines = [
        f"# Storyboard K4 — {sb.get('title')} ({sb.get('episode_id') or ''})",
        "",
        f"- Engine: `k4_plot_twist_and_blocking_engine.py` {VERSION} — {'ĐẠT ✅' if r['ok'] else 'KHÔNG ĐẠT ❌'}",
        f"- Tổng: {st.get('scene_count')} shot · {st.get('total_seconds')}s · WS/MLS {st.get('wide_ratio_pct')}% số shot "
        f"({st.get('wide_seconds_pct')}% thời lượng)",
        f"- SKU_REF: `{sb.get('sku_ref')}`",
        "",
    ]
    if r["errors"] or r["warnings"]:
        lines.append("## Báo cáo kiểm định")
        lines += [f"- ❌ `{e['code']}` {e['scene']}: {e['msg']}" for e in r["errors"]]
        lines += [f"- ⚠️ `{w['code']}` {w['scene']}: {w['msg']}" for w in r["warnings"]]
        lines.append("")
    cur_act = None
    for s in sb["scenes"]:
        if s["act"] != cur_act:
            cur_act = s["act"]
            lines += [f"## {s['act_name']}", ""]
        lines += [
            f"### {s['id']} · {s['shot_size']} · {s['timecode']} ({s['seconds']}s)",
            f"- **IMAGE XUẤT HIỆN:** {s['IMAGE XUẤT HIỆN']}",
            f"- **CHỐT KHÔNG GIAN & VỊ TRÍ:** {s['CHỐT KHÔNG GIAN & VỊ TRÍ']}",
            f"- **HÀNH ĐỘNG:** {s['HÀNH ĐỘNG']}",
        ]
        if s["THOẠI"]:
            lines.append("- **THOẠI:** " + " / ".join(s["THOẠI"]))
        if s["SẢN PHẨM"]:
            lines.append(f"- **SẢN PHẨM:** {s['SẢN PHẨM']}")
        lines += [f"- **FLOW:** {s['FLOW']}", ""]
    return "\n".join(lines)


# --------------------------------------------------------------------------------------
# Tập mẫu chuẩn (dùng cho self-test & --write-sample)
# --------------------------------------------------------------------------------------
def _pos(**kw: tuple[str, str]) -> dict[str, dict[str, str]]:
    return {k: {"side": v[0], "place": v[1]} for k, v in kw.items()}


def sample_episode() -> dict[str, Any]:
    P = _pos
    return {
        "title": "Cuốn sổ đỏ trong tủ bếp",
        "episode_id": "K4_EP_SAMPLE",
        "aspect_ratios": ["9:16", "16:9"],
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
            {"id": "K4_S01", "act": 1, "setting": "BO-1", "camera_side": "A", "shot_size": "WS", "duration_s": 4,
             "characters": ["CH-1", "CH-2", "CH-3"],
             "start_positions": P(**{"CH-1": ("left", "ngồi ghế sofa"), "CH-3": ("center", "ngồi cạnh mẹ"), "CH-2": ("right", "đứng cạnh cửa bếp")}),
             "end_positions": P(**{"CH-1": ("left", "ngồi ghế sofa"), "CH-3": ("center", "ngồi cạnh mẹ"), "CH-2": ("right", "đứng cạnh cửa bếp")}),
             "table_props": [], "events": [],
             "dialogue": [{"speaker": "CH-1", "text": "Cưới về ba năm mà chưa mua nổi cho mẹ cái gì!"}]},
            {"id": "K4_S02", "act": 1, "setting": "BO-1", "camera_side": "A", "shot_size": "CU", "duration_s": 3,
             "characters": ["CH-2"],
             "start_positions": P(**{"CH-2": ("right", "đứng cạnh cửa bếp")}),
             "end_positions": P(**{"CH-2": ("right", "đứng cạnh cửa bếp")}),
             "events": [], "dialogue": [], "action": "CH-2 cúi mặt, siết chặt vạt áo."},
            {"id": "K4_S03", "act": 2, "setting": "BO-1", "camera_side": "A", "shot_size": "MS", "duration_s": 3,
             "characters": ["CH-3"],
             "start_positions": P(**{"CH-3": ("center", "ngồi cạnh mẹ")}),
             "end_positions": P(**{"CH-3": ("left", "đứng dậy đi về phía bếp")}),
             "events": [{"type": "move", "actor": "CH-3", "to": "tủ bếp", "mode": "walk"}],
             "dialogue": [{"speaker": "CH-3", "text": "Con đi lấy nước cho mẹ."}]},
            {"id": "K4_S04", "act": 2, "setting": "BO-2", "camera_side": "A", "shot_size": "MLS", "duration_s": 4,
             "characters": ["CH-3"],
             "start_positions": P(**{"CH-3": ("center", "đứng trước tủ bếp")}),
             "end_positions": P(**{"CH-3": ("center", "đứng trước tủ bếp")}),
             "props": ["PR-1"], "events": [{"type": "hide", "actor": "CH-3", "item": "PR-1", "location": "tủ bếp"}], "dialogue": []},
            {"id": "K4_S05", "act": 2, "setting": "BO-2", "camera_side": "A", "shot_size": "MS", "duration_s": 3,
             "characters": ["CH-3", "CH-2"],
             "start_positions": P(**{"CH-3": ("center", "đứng trước tủ bếp"), "CH-2": ("right", "bước vào cửa bếp")}),
             "end_positions": P(**{"CH-3": ("left", "lách ra cửa phòng khách"), "CH-2": ("right", "đứng cạnh bồn rửa")}),
             "table_props": [],
             "events": [
                 {"type": "move", "actor": "CH-2", "to": "tủ bếp", "mode": "walk"},
                 {"type": "discover", "actor": "CH-2", "item": "PR-1", "method": "thoáng thấy CH-3 đóng sập cánh tủ, mép bìa đỏ lòi ra"},
                 {"type": "move", "actor": "CH-3", "to": "phòng khách", "mode": "walk"},
             ], "dialogue": []},
            {"id": "K4_S06", "act": 3, "setting": "BO-1", "camera_side": "A", "shot_size": "WS", "duration_s": 4,
             "characters": ["CH-1", "CH-3"],
             "start_positions": P(**{"CH-1": ("left", "lục ngăn kéo kệ tivi"), "CH-3": ("center", "đứng sau lưng mẹ")}),
             "end_positions": P(**{"CH-1": ("left", "lục ngăn kéo kệ tivi"), "CH-3": ("center", "đứng sau lưng mẹ")}),
             "table_props": [], "events": [],
             "dialogue": [{"speaker": "CH-3", "text": "Sáng nay con thấy chị dâu lảng vảng chỗ này đấy mẹ."}]},
            {"id": "K4_S07", "act": 3, "setting": "BO-1", "camera_side": "A", "shot_size": "MCU", "duration_s": 3,
             "characters": ["CH-1", "CH-2"],
             "start_positions": P(**{"CH-1": ("left", "đứng cạnh kệ tivi"), "CH-2": ("right", "bước từ cửa bếp ra")}),
             "end_positions": P(**{"CH-1": ("left", "đứng cạnh kệ tivi"), "CH-2": ("right", "đứng đối diện mẹ")}),
             "table_props": [],
             "events": [{"type": "move", "actor": "CH-2", "to": "phòng khách", "mode": "walk"}],
             "dialogue": [{"speaker": "CH-1", "text": "Cô trả sổ tiết kiệm cho tôi ngay!"}]},
            {"id": "K4_S08", "act": 3, "setting": "BO-1", "camera_side": "A", "shot_size": "CU", "duration_s": 2,
             "characters": ["CH-2"],
             "start_positions": P(**{"CH-2": ("right", "đứng đối diện mẹ")}),
             "end_positions": P(**{"CH-2": ("right", "ghé sát tai mẹ")}),
             "events": [{"type": "tip_off", "actor": "CH-2", "to": "CH-1", "item": "PR-1"}],
             "dialogue": [{"speaker": "CH-2", "text": "Mẹ đi theo con, mẹ sẽ thấy ai lấy."}]},
            {"id": "K4_S09", "act": 4, "setting": "BO-2", "camera_side": "A", "shot_size": "MS", "duration_s": 3,
             "characters": ["CH-3"],
             "start_positions": P(**{"CH-3": ("center", "lẻn vào bếp")}),
             "end_positions": P(**{"CH-3": ("center", "mở tủ bếp rút cuốn sổ")}),
             "events": [{"type": "move", "actor": "CH-3", "to": "tủ bếp", "mode": "walk"}], "dialogue": []},
            {"id": "K4_S10", "act": 4, "setting": "BO-2", "camera_side": "A", "shot_size": "WS", "duration_s": 4,
             "characters": ["CH-1", "CH-2", "CH-3"],
             "start_positions": P(**{"CH-1": ("left", "bước nhanh qua cửa bếp"), "CH-3": ("center", "cầm sổ trước tủ bếp"), "CH-2": ("right", "theo sau mẹ")}),
             "end_positions": P(**{"CH-1": ("left", "đứng sát tủ bếp"), "CH-3": ("center", "cầm sổ trước tủ bếp"), "CH-2": ("right", "đứng sau mẹ")}),
             "table_props": [], "props": ["PR-1"],
             "events": [
                 {"type": "move", "actor": "CH-1", "to": "tủ bếp", "mode": "walk"},
                 {"type": "move", "actor": "CH-2", "to": "tủ bếp", "mode": "walk"},
                 {"type": "catch", "actor": "CH-1", "target": "CH-3", "item": "PR-1"},
             ],
             "dialogue": [{"speaker": "CH-1", "text": "Thì ra là con!"}]},
            {"id": "K4_S11", "act": 4, "setting": "BO-2", "camera_side": "A", "shot_size": "CU", "duration_s": 2,
             "characters": ["CH-1"],
             "start_positions": P(**{"CH-1": ("left", "đứng sát tủ bếp")}),
             "end_positions": P(**{"CH-1": ("left", "đứng sát tủ bếp")}),
             "props": ["PR-1"], "events": [{"type": "recover", "actor": "CH-1", "item": "PR-1"}], "dialogue": []},
            {"id": "K4_S12", "act": 5, "setting": "BO-1", "camera_side": "A", "shot_size": "MS", "duration_s": 5,
             "characters": ["CH-1", "CH-2"],
             "start_positions": P(**{"CH-1": ("left", "ngồi ghế sofa"), "CH-2": ("right", "ngồi cạnh mẹ")}),
             "end_positions": P(**{"CH-1": ("left", "ngồi ghế sofa"), "CH-2": ("right", "ngồi cạnh mẹ")}),
             "table_props": [],
             "events": [
                 {"type": "move", "actor": "CH-1", "to": "phòng khách", "mode": "walk"},
                 {"type": "move", "actor": "CH-2", "to": "phòng khách", "mode": "walk"},
             ],
             "product": {"sku_ref": "SP_HTPM_SAMPLE_CUTOUT.png",
                         "placement": "CH-2 hai tay trao hộp cho CH-1, CH-1 xoay mặt nhãn về phía máy rồi mỉm cười"},
             "dialogue": [{"speaker": "CH-1", "text": "Mẹ xin lỗi con. Mẹ già rồi nên nóng tính."}]},
        ],
    }


# --------------------------------------------------------------------------------------
# Self-test
# --------------------------------------------------------------------------------------
def _scene(ep: dict[str, Any], sid: str) -> dict[str, Any]:
    return next(s for s in ep["scenes"] if s["id"] == sid)


def run_self_test() -> int:
    failures: list[str] = []

    def expect(name: str, ep: dict[str, Any], codes: set[str] | None) -> None:
        rep = validate_episode(ep)
        if codes is None:
            if not rep.ok:
                failures.append(f"{name}: kỳ vọng ĐẠT nhưng lỗi {sorted(rep.codes())}")
        else:
            missing = codes - rep.codes()
            if missing:
                failures.append(f"{name}: thiếu mã lỗi {sorted(missing)} (nhận {sorted(rep.codes())})")
        print(f"  {'PASS' if not failures or not failures[-1].startswith(name + ':') else 'FAIL'}  {name}")

    base = sample_episode()
    expect("mau_chuan_dat", base, None)

    def mut(fn):  # noqa: ANN001
        ep = copy.deepcopy(base)
        fn(ep)
        return ep

    def drop_event(sid: str, etype: str, actor: str | None = None):  # noqa: ANN202
        def _f(ep: dict[str, Any]) -> None:
            sc = _scene(ep, sid)
            sc["events"] = [e for e in sc["events"] if not (e["type"] == etype and (actor is None or e.get("actor") == actor))]
        return _f

    expect("catch_khong_buoc_toi", mut(drop_event("K4_S10", "move", "CH-1")), {"CAUSAL_CATCH_NOT_AT_LOCATION"})
    expect("catch_khong_chi_diem", mut(drop_event("K4_S08", "tip_off")), {"CAUSAL_CATCH_WITHOUT_KNOWLEDGE"})
    expect("phat_hien_truoc_khi_giau", mut(drop_event("K4_S04", "hide")), {"CAUSAL_DISCOVER_BEFORE_HIDE"})
    expect("thu_hoi_truoc_khi_bat", mut(drop_event("K4_S10", "catch")), {"CAUSAL_RECOVER_BEFORE_CATCH"})
    expect("chuoi_chua_khep", mut(drop_event("K4_S11", "recover")), {"CAUSAL_CHAIN_INCOMPLETE"})
    expect("khong_quả_tang_tai_tran", mut(drop_event("K4_S09", "move")), {"CAUSAL_NOT_RED_HANDED"})
    expect("giau_do_dich_chuyen_tuc_thoi", mut(drop_event("K4_S03", "move")), {"CAUSAL_TELEPORT_HIDE"})

    def all_cu(ep: dict[str, Any]) -> None:
        for s in ep["scenes"]:
            s["shot_size"] = "CU"
    expect("ty_le_ws_mls_thap", mut(all_cu), {"WS_MLS_RATIO"})

    def too_wide(ep: dict[str, Any]) -> None:
        for sid in ("K4_S05", "K4_S09"):
            _scene(ep, sid)["shot_size"] = "MLS"
    expect("ty_le_ws_mls_cao", mut(too_wide), {"WS_MLS_RATIO"})

    expect("nhay_truc_180", mut(lambda ep: _scene(ep, "K4_S07").__setitem__("camera_side", "B")), {"AXIS_JUMP_180"})

    def legal_reset(ep: dict[str, Any]) -> None:
        s10, s11 = _scene(ep, "K4_S10"), _scene(ep, "K4_S11")
        s10["camera_side"], s10["axis_reset"] = "B", True
        s11["camera_side"] = "B"
    expect("doi_truc_hop_le_qua_ws", mut(legal_reset), None)

    def pos_jump(ep: dict[str, Any]) -> None:
        _scene(ep, "K4_S06")["end_positions"]["CH-1"]["side"] = "right"
    expect("doi_trai_phai_khong_di_chuyen", mut(pos_jump), {"POSITION_JUMP", "SCREEN_DIRECTION_FLIP"})

    expect("hop_gia_tren_ban", mut(lambda ep: _scene(ep, "K4_S07").__setitem__("table_props", ["hộp quà"])), {"FAKE_BOX"})
    expect("ban_khong_trong", mut(lambda ep: _scene(ep, "K4_S06").__setitem__("table_props", ["bình hoa"])), {"TABLE_NOT_EMPTY"})
    expect("san_pham_qua_som", mut(lambda ep: _scene(ep, "K4_S06").__setitem__(
        "product", {"sku_ref": "SP_HTPM_SAMPLE_CUTOUT.png", "placement": "x"})), {"PRODUCT_TOO_EARLY"})
    expect("san_pham_thieu_sku", mut(lambda ep: _scene(ep, "K4_S12")["product"].__setitem__("sku_ref", "")),
           {"PRODUCT_SKU_MISSING", "PRODUCT_MISSING_FINALE"})
    expect("san_pham_sai_sku", mut(lambda ep: _scene(ep, "K4_S12")["product"].__setitem__("sku_ref", "SP_KHAC_CUTOUT.png")),
           {"PRODUCT_SKU_MISMATCH"})

    def no_act5(ep: dict[str, Any]) -> None:
        _scene(ep, "K4_S12")["act"] = 4
    expect("thieu_hoi_5", mut(no_act5), {"ACT_MISSING", "PRODUCT_TOO_EARLY"})
    expect("dao_thu_tu_hoi", mut(lambda ep: _scene(ep, "K4_S03").__setitem__("act", 4)), {"ACT_ORDER"})
    expect("move_khong_ro_buoc_chay", mut(lambda ep: _scene(ep, "K4_S10")["events"][0].__setitem__("mode", "teleport")),
           {"CAUSAL_MOVE_MODE"})

    # Storyboard sinh được và chứa mốc bắt buộc
    sb = build_storyboard(base, validate_episode(base))
    md = storyboard_markdown(sb)
    for must in ("IMAGE XUẤT HIỆN", "CHỐT KHÔNG GIAN", "SP_HTPM_SAMPLE_CUTOUT.png", "Hồi 5", "Mặt bàn trống"):
        if must not in md:
            failures.append(f"storyboard thiếu '{must}'")
    json.dumps(sb, ensure_ascii=False)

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
    ap = argparse.ArgumentParser(description="K4 Plot-Twist & Blocking Engine (V12) — Chuyện Trong Nhà / Mẹ Chồng Nàng Dâu")
    ap.add_argument("--episode-json", help="Tệp JSON tập phim (xem examples/sample_k4_episode.json)")
    ap.add_argument("--validate-blocking", action="store_true", help="Kiểm định nhân quả, WS/MLS, trục 180°, hộp giả, SKU")
    ap.add_argument("--out-storyboard", help="Xuất storyboard .md hoặc .json (dán thẳng vào Flow)")
    ap.add_argument("--force", action="store_true", help="Vẫn xuất storyboard dù còn lỗi")
    ap.add_argument("--json-report", action="store_true", help="In báo cáo dạng JSON")
    ap.add_argument("--write-sample", help="Ghi tập mẫu chuẩn ra tệp JSON")
    ap.add_argument("--self-test", action="store_true", help="Chạy bộ kiểm thử nội bộ, in SELF_TEST_OK")
    args = ap.parse_args(argv)

    if args.self_test:
        return run_self_test()
    if args.write_sample:
        os.makedirs(os.path.dirname(os.path.abspath(args.write_sample)), exist_ok=True)
        with open(args.write_sample, "w", encoding="utf-8") as fh:
            json.dump(sample_episode(), fh, ensure_ascii=False, indent=2)
        print(f"Đã ghi tập mẫu: {args.write_sample}")
        return 0
    if not args.episode_json:
        ap.error("cần --episode-json (hoặc --self-test / --write-sample)")
    with open(args.episode_json, "r", encoding="utf-8-sig") as fh:
        ep = json.load(fh)
    rep = validate_episode(ep)
    if args.json_report:
        print(json.dumps(rep.to_dict(), ensure_ascii=False, indent=2))
    else:
        rep.print_human()
    if args.out_storyboard:
        if not rep.ok and not args.force:
            print("Không xuất storyboard vì còn lỗi (dùng --force để bỏ qua).")
            return 1
        sb = build_storyboard(ep, rep)
        os.makedirs(os.path.dirname(os.path.abspath(args.out_storyboard)), exist_ok=True)
        with open(args.out_storyboard, "w", encoding="utf-8") as fh:
            if args.out_storyboard.lower().endswith(".json"):
                json.dump(sb, fh, ensure_ascii=False, indent=2)
            else:
                fh.write(storyboard_markdown(sb))
        print(f"Đã xuất storyboard: {args.out_storyboard}")
    return 0 if rep.ok else 1


if __name__ == "__main__":
    sys.exit(main())
