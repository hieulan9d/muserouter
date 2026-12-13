# -*- coding: utf-8 -*-
"""
Quản lý Sổ Cái Đa Dạng Tập Phim (`SERIES_VARIETY_LEDGER.json`) cho Swarm Sản Xuất Phim V52.

Chức năng:
  1. `init <ledger.json> [--force]`
     Khởi tạo sổ cái rỗng cho series mới.
  2. `check --ledger <ledger.json> --blueprint <episode_blueprint.json>`
     Kiểm tra kịch bản tập mới trước khi giao @director:
       - `hook_mode` phải thuộc 1 trong 6 chế độ chuẩn V52.
       - Không trùng `hook_mode`, `setting`, hoặc `reveal_prop` với 2 tập gần nhất.
       - Tuân thủ luật thời lượng 60/120: `target_duration_sec` nằm trong `35..120`,
         trừ khi `part_info` tách phần hợp lệ theo quy tắc 60/120 (`is_split=true`,
         `total_parts >= 2`, thời lượng mỗi phần nằm trong `35..120`).
  3. `record --ledger <ledger.json> --blueprint <episode_blueprint.json> --score <int> --final-mp4 <path>`
     Ghi nhận tập đã đạt Gate 2 PASS vào `SERIES_VARIETY_LEDGER.json`.
  4. `--self-test`
     Chạy bộ kiểm thử tự động toàn bộ luật chống lặp & quy tắc 60/120 trong thư mục tạm.
"""
import argparse
import datetime
import json
import os
import re
import sys
import tempfile

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

HOOK_MODES = (
    "IN_MEDIA_RES",
    "COLD_LINE_ECU",
    "HITCHCOCK_SECRET",
    "CONFRONTATION_OPEN",
    "SILENT_CONTRAST",
    "CLIMAX_FLASH_FORWARD",
)


def _now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat()


def _norm(val: object) -> str:
    s = str(val or "").strip().lower()
    return re.sub(r"\s+", " ", s)


def _read_json(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise ValueError(f"Tệp JSON phải là object: {path}")
    return data


def _write_json(path: str, data: dict) -> None:
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp_path = path + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp_path, path)


def init_ledger(ledger_path: str, force: bool = False) -> dict:
    if os.path.exists(ledger_path) and not force:
        existing = _read_json(ledger_path)
        if existing.get("episodes"):
            raise RuntimeError(
                f"Sổ cái đã tồn tại và có {len(existing['episodes'])} tập: {ledger_path} (dùng --force để ghi đè)."
            )
    payload = {
        "schema_version": "v52_variety_ledger_1.0",
        "updated_at": _now_iso(),
        "allowed_hook_modes": list(HOOK_MODES),
        "episodes": [],
    }
    _write_json(ledger_path, payload)
    return payload


def validate_duration_60_120(bp: dict) -> tuple[bool, list[str], dict]:
    """Kiểm tra luật thời lượng 35..120s và cơ chế tách phần 60/120 qua `part_info`."""
    errors = []
    raw_dur = bp.get("target_duration_sec")
    try:
        target_dur = float(raw_dur)
    except (TypeError, ValueError):
        return False, [f"Thiếu hoặc sai định dạng `target_duration_sec`: {raw_dur!r}"], {}

    part_info = bp.get("part_info")
    if part_info is None:
        part_info = {}
    if not isinstance(part_info, dict):
        return False, ["`part_info` phải là JSON object."], {}

    is_split = bool(part_info.get("is_split", False))
    part = int(part_info.get("part", 1) or 1)
    total_parts = int(part_info.get("total_parts", 1) or 1)

    shots = bp.get("shots") or []
    shots_sum = None
    if isinstance(shots, list) and shots:
        try:
            shots_sum = round(sum(float(s.get("dur", 0)) for s in shots), 2)
        except (TypeError, ValueError):
            errors.append("Một hoặc nhiều shot có `dur` không hợp lệ.")

    meta = {
        "target_duration_sec": target_dur,
        "is_split": is_split,
        "part": part,
        "total_parts": total_parts,
        "shots_duration_sum_sec": shots_sum,
    }

    if is_split:
        if total_parts < 2:
            errors.append(f"`part_info.is_split=true` yêu cầu `total_parts >= 2` (nhận được {total_parts}).")
        if not (1 <= part <= max(1, total_parts)):
            errors.append(f"`part_info.part={part}` nằm ngoài phạm vi 1..{total_parts}.")

    if 35.0 <= target_dur <= 120.0:
        pass
    elif target_dur > 120.0:
        if not is_split or total_parts < 2:
            errors.append(
                f"Vi phạm luật 60/120: `target_duration_sec={target_dur}` > 120s nhưng chưa tách phần qua `part_info` (`is_split=true`, `total_parts>=2`)."
            )
        else:
            part_dur = part_info.get("part_duration_sec")
            if part_dur is not None:
                try:
                    effective_part_dur = float(part_dur)
                except (TypeError, ValueError):
                    effective_part_dur = -1.0
            elif shots_sum is not None and shots_sum > 0:
                effective_part_dur = shots_sum
            else:
                effective_part_dur = target_dur / total_parts
            meta["effective_part_duration_sec"] = round(effective_part_dur, 2)
            if not (35.0 <= effective_part_dur <= 120.0):
                errors.append(
                    f"Vi phạm luật 60/120 khi tách phần: thời lượng phần hiện tại ({effective_part_dur:.1f}s) phải nằm trong 35..120s."
                )
    else:
        errors.append(f"Vi phạm luật 60/120: `target_duration_sec={target_dur}` < 35s tối thiểu.")

    return (len(errors) == 0, errors, meta)


def check_blueprint_against_ledger(ledger_path: str, blueprint_path: str) -> tuple[bool, dict]:
    if not os.path.exists(ledger_path):
        raise FileNotFoundError(f"Không tìm thấy ledger: {ledger_path} (hãy chạy `init` trước).")
    if not os.path.exists(blueprint_path):
        raise FileNotFoundError(f"Không tìm thấy blueprint: {blueprint_path}")

    ledger = _read_json(ledger_path)
    bp = _read_json(blueprint_path)

    ep_id = str(bp.get("episode_id") or "").strip()
    hook_mode = str(bp.get("hook_mode") or "").strip()
    setting = str(bp.get("setting") or "").strip()
    reveal_prop = str(bp.get("reveal_prop") or "").strip()

    violations = []
    if not ep_id:
        violations.append("Thiếu `episode_id` trong blueprint.")
    if hook_mode not in HOOK_MODES:
        violations.append(f"`hook_mode={hook_mode!r}` không hợp lệ. Phải thuộc: {list(HOOK_MODES)}")
    if not setting:
        violations.append("Thiếu `setting` (bối cảnh chính) trong blueprint.")
    if not reveal_prop:
        violations.append("Thiếu `reveal_prop` (vật chứng/đạo cụ mở khóa) trong blueprint.")

    dur_ok, dur_errors, dur_meta = validate_duration_60_120(bp)
    if not dur_ok:
        violations.extend(dur_errors)

    episodes = ledger.get("episodes") or []
    prior_entries = [e for e in episodes if _norm(e.get("episode_id")) != _norm(ep_id)]
    recent_two = prior_entries[-2:]

    for prev in recent_two:
        prev_id = prev.get("episode_id", "?")
        if hook_mode and _norm(prev.get("hook_mode")) == _norm(hook_mode):
            violations.append(
                f"Trùng `hook_mode` ({hook_mode}) với tập gần đây `{prev_id}` (cấm lặp trong 2 tập gần nhất)."
            )
        if setting and _norm(prev.get("setting")) == _norm(setting):
            violations.append(
                f"Trùng `setting` ({setting}) với tập gần đây `{prev_id}` (cấm lặp trong 2 tập gần nhất)."
            )
        if reveal_prop and _norm(prev.get("reveal_prop")) == _norm(reveal_prop):
            violations.append(
                f"Trùng `reveal_prop` ({reveal_prop}) với tập gần đây `{prev_id}` (cấm lặp trong 2 tập gần nhất)."
            )

    ok = len(violations) == 0
    report = {
        "status": "PASS" if ok else "FAIL",
        "ok": ok,
        "episode_id": ep_id,
        "hook_mode": hook_mode,
        "setting": setting,
        "reveal_prop": reveal_prop,
        "duration_check": dur_meta,
        "checked_against_recent_episodes": [e.get("episode_id") for e in recent_two],
        "violations": violations,
    }
    return ok, report


def record_episode(
    ledger_path: str,
    blueprint_path: str,
    score: int,
    final_mp4: str,
) -> dict:
    if not os.path.exists(blueprint_path):
        raise FileNotFoundError(f"Không tìm thấy blueprint: {blueprint_path}")
    if not (0 <= int(score) <= 100):
        raise ValueError(f"`--score` phải nằm trong 0..100, nhận được: {score}")

    if os.path.exists(ledger_path):
        ledger = _read_json(ledger_path)
    else:
        ledger = {
            "schema_version": "v52_variety_ledger_1.0",
            "updated_at": _now_iso(),
            "allowed_hook_modes": list(HOOK_MODES),
            "episodes": [],
        }

    bp = _read_json(blueprint_path)
    ep_id = str(bp.get("episode_id") or "").strip()
    if not ep_id:
        raise ValueError("Blueprint thiếu `episode_id`.")

    entry = {
        "episode_id": ep_id,
        "title": str(bp.get("title") or "").strip(),
        "part_info": bp.get("part_info") or {"part": 1, "total_parts": 1, "is_split": False},
        "target_duration_sec": bp.get("target_duration_sec"),
        "hook_mode": str(bp.get("hook_mode") or "").strip(),
        "setting": str(bp.get("setting") or "").strip(),
        "reveal_prop": str(bp.get("reveal_prop") or "").strip(),
        "qc_score": int(score),
        "final_mp4": str(final_mp4),
        "recorded_at": _now_iso(),
    }

    episodes = list(ledger.get("episodes") or [])
    replaced = False
    for idx, old in enumerate(episodes):
        if _norm(old.get("episode_id")) == _norm(ep_id):
            episodes[idx] = entry
            replaced = True
            break
    if not replaced:
        episodes.append(entry)

    ledger["episodes"] = episodes
    ledger["updated_at"] = _now_iso()
    _write_json(ledger_path, ledger)
    return {"status": "RECORDED", "replaced": replaced, "total_episodes": len(episodes), "entry": entry}


def _make_bp(
    ep_id: str,
    hook_mode: str,
    setting: str,
    reveal_prop: str,
    target_dur: float,
    part_info: dict | None = None,
    shots: list | None = None,
) -> dict:
    return {
        "episode_id": ep_id,
        "title": f"Episode {ep_id}",
        "part_info": part_info or {"part": 1, "total_parts": 1, "is_split": False},
        "target_duration_sec": target_dur,
        "hook_mode": hook_mode,
        "setting": setting,
        "reveal_prop": reveal_prop,
        "shots": shots or [{"id": "S01", "dur": 8}, {"id": "S02", "dur": 8}],
    }


def run_self_test() -> int:
    with tempfile.TemporaryDirectory(prefix="variety_ledger_test_") as tmp:
        ledger_p = os.path.join(tmp, "SERIES_VARIETY_LEDGER.json")

        # 1. init
        init_res = init_ledger(ledger_p)
        assert init_res["episodes"] == [] and os.path.exists(ledger_p)

        # 2. Ep 1 valid -> PASS & record
        bp1_p = os.path.join(tmp, "ep1.json")
        _write_json(bp1_p, _make_bp("M01", "CLIMAX_FLASH_FORWARD", "Hanoi Walnut Dining Room", "Lab Allergy Report", 58))
        ok1, rep1 = check_blueprint_against_ledger(ledger_p, bp1_p)
        assert ok1, f"Expected Ep1 PASS, got {rep1}"
        rec1 = record_episode(ledger_p, bp1_p, 98, os.path.join(tmp, "M01_final.mp4"))
        assert rec1["total_episodes"] == 1

        # 3. Ep 2 repeating hook_mode/setting/reveal_prop from Ep1 -> FAIL
        bp2_bad_p = os.path.join(tmp, "ep2_bad.json")
        _write_json(bp2_bad_p, _make_bp("M02", "CLIMAX_FLASH_FORWARD", "Hanoi Walnut Dining Room", "Lab Allergy Report", 62))
        ok2_bad, rep2_bad = check_blueprint_against_ledger(ledger_p, bp2_bad_p)
        assert not ok2_bad and len(rep2_bad["violations"]) == 3, f"Expected 3 repeat violations, got {rep2_bad}"

        # 4. >120s without split -> FAIL; >120s with clean 60/120 split -> PASS
        bp_long_bad_p = os.path.join(tmp, "ep_long_bad.json")
        _write_json(bp_long_bad_p, _make_bp("M02", "IN_MEDIA_RES", "Private Hospital Corridor", "Stamped Contract", 145))
        ok_long_bad, rep_long_bad = check_blueprint_against_ledger(ledger_p, bp_long_bad_p)
        assert not ok_long_bad, f"Expected >120s unsplit FAIL, got {rep_long_bad}"

        bp2_split_p = os.path.join(tmp, "ep2_split.json")
        _write_json(
            bp2_split_p,
            _make_bp(
                "M02_P1",
                "IN_MEDIA_RES",
                "Private Hospital Corridor",
                "Stamped Contract",
                140,
                part_info={"part": 1, "total_parts": 2, "is_split": True, "part_duration_sec": 60},
                shots=[{"id": f"S0{i}", "dur": 10} for i in range(1, 7)],
            ),
        )
        ok2_split, rep2_split = check_blueprint_against_ledger(ledger_p, bp2_split_p)
        assert ok2_split, f"Expected clean 60/120 split PASS, got {rep2_split}"
        record_episode(ledger_p, bp2_split_p, 96, os.path.join(tmp, "M02_P1_final.mp4"))

        # 5. Ep 3 distinct -> PASS & record; then Ep 4 reusing Ep 1 -> PASS (outside last 2!)
        bp3_p = os.path.join(tmp, "ep3.json")
        _write_json(bp3_p, _make_bp("M03", "SILENT_CONTRAST", "Rooftop Tea Terrace", "Gold Heirloom Ring", 75))
        ok3, rep3 = check_blueprint_against_ledger(ledger_p, bp3_p)
        assert ok3, f"Expected Ep3 PASS, got {rep3}"
        record_episode(ledger_p, bp3_p, 97, os.path.join(tmp, "M03_final.mp4"))

        bp4_p = os.path.join(tmp, "ep4.json")
        _write_json(bp4_p, _make_bp("M04", "CLIMAX_FLASH_FORWARD", "Hanoi Walnut Dining Room", "Lab Allergy Report", 55))
        ok4, rep4 = check_blueprint_against_ledger(ledger_p, bp4_p)
        assert ok4, f"Expected Ep4 (reusing Ep1 outside last 2) PASS, got {rep4}"

        # 6. Ep 4 repeating Ep 2_P1 (which is in last 2) -> FAIL
        bp4_bad_p = os.path.join(tmp, "ep4_bad.json")
        _write_json(bp4_bad_p, _make_bp("M04", "IN_MEDIA_RES", "Kitchen Pantry", "Voice Memo Phone", 55))
        ok4_bad, rep4_bad = check_blueprint_against_ledger(ledger_p, bp4_bad_p)
        assert not ok4_bad, f"Expected Ep4 repeating M02_P1 hook_mode FAIL, got {rep4_bad}"

    print(
        json.dumps(
            {
                "self_test": "PASS",
                "checked_rules": [
                    "init_ledger",
                    "6_hook_modes_validation",
                    "no_repeat_last_2_entries(hook_mode,setting,reveal_prop)",
                    "60_120_duration_and_part_info_split",
                    "record_episode_and_rolling_window",
                ],
            },
            ensure_ascii=False,
        )
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="SERIES_VARIETY_LEDGER.json manager (V52 Swarm)")
    ap.add_argument("--self-test", action="store_true", help="Chạy kiểm thử tự động toàn bộ quy tắc ledger.")
    sub = ap.add_subparsers(dest="cmd")

    p_init = sub.add_parser("init", help="Khởi tạo file SERIES_VARIETY_LEDGER.json")
    p_init.add_argument("ledger", help="Đường dẫn tới SERIES_VARIETY_LEDGER.json")
    p_init.add_argument("--force", action="store_true", help="Ghi đè nếu đã có dữ liệu")

    p_chk = sub.add_parser("check", help="Kiểm tra episode_blueprint.json với sổ cái")
    p_chk.add_argument("--ledger", required=True, help="Đường dẫn SERIES_VARIETY_LEDGER.json")
    p_chk.add_argument("--blueprint", required=True, help="Đường dẫn episode_blueprint.json")

    p_rec = sub.add_parser("record", help="Ghi nhận tập đã PASS Gate 2 vào sổ cái")
    p_rec.add_argument("--ledger", required=True, help="Đường dẫn SERIES_VARIETY_LEDGER.json")
    p_rec.add_argument("--blueprint", required=True, help="Đường dẫn episode_blueprint.json")
    p_rec.add_argument("--score", required=True, type=int, help="Điểm QC Gate 2 (0..100)")
    p_rec.add_argument("--final-mp4", required=True, help="Đường dẫn file MP4 thành phẩm")
    return ap


def main(argv: list[str] | None = None) -> int:
    ap = build_parser()
    ns = ap.parse_args(argv)
    if ns.self_test:
        return run_self_test()
    if not ns.cmd:
        ap.print_help()
        return 2
    if ns.cmd == "init":
        res = init_ledger(ns.ledger, force=ns.force)
        print(json.dumps({"status": "INITIALIZED", "ledger": os.path.abspath(ns.ledger), **res}, ensure_ascii=False, indent=2))
        return 0
    if ns.cmd == "check":
        ok, report = check_blueprint_against_ledger(ns.ledger, ns.blueprint)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if ok else 2
    if ns.cmd == "record":
        res = record_episode(ns.ledger, ns.blueprint, ns.score, ns.final_mp4)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
