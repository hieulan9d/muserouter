#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""
multi_model_director_critique_v50.py — Hệ Thống Phản Biện Đạo Diễn Chuyên Sâu 4 Model (Claude · Codex · ChatGPT · Gemini)

Cơ chế phản biện 2 vòng (Round 1 Chuyên Sâu Độc Lập -> Round 2 Đối Chất Chéo & Tổng Hợp Chốt Bản):
  1. Claude  (Psychology · Subtext · Dialect · Breath & Pacing):
       Soi tâm lý Weston Moment Before, Playable Verb, khẩu ngữ Bắc/Nam đời thật (diệt văn AI),
       nhịp thở & ngắt nghỉ 0.5-1.5s, cú lật McKee Turn + Status Seesaw, khóa tính cách gia phả.
  2. Codex   (Spatial Geometry · Causality · Family Tree & 20-Gate Auditor):
       Soi logic nhân-quả 5 nhịp, mặt bằng 3D 4 góc BO-xA..D, khóa trục 180° / Eyeline đối đầu,
       Continuity 5 điểm, khóa gia phả G01..G06 (0% ghép chéo cặp), lip-sync <= 2.75 chữ/s, G01..G19.
  3. ChatGPT (Flow Cluster Packaging · Prompt Craft · Optical & Prop Continuity — :18620 Project K4/HTPM):
       Tối ưu chia Cụm Flow 8-15s vs Shot đơn 4-6s, neo tail_anchor 1.0-1.5s, chuốt Prompt Flow
       chuẩn 3 lớp chiều sâu, khóa đạo cụ PR-* / SKU_REF / "mặt bàn trống gọn gàng", Bruce Block 1..10 & 9 DP Lighting.
  4. Gemini  (Multimodal Video+Audio · Sample Film · Chion Audio-Vision & Match-Cut — Ultra-First):
       Đối chiếu Video Mẫu (hình+tiếng) + nhạc Shazam/Demucs, thiết kế âm-hình Chion tiền kỳ
       (Synchresis 0ms, Acousmêtre, Anempathetic, 0% BGM trong prompt AI), Match-Cut Park/Wright,
       9-Shot 1-Story, tỷ lệ 70-80% CU/ECU + 20-30% WS/MLS và lực kéo Trailer 0% VO / 0% Title Card.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import copy
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from typing import Any

for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8", errors="replace")

REQUIRED_MODELS = ("claude", "codex", "chatgpt", "gemini")

MODEL_CHARTER: dict[str, dict[str, Any]] = {
    "claude": {
        "display": "Claude (Opus/Sonnet — Tâm lý, Subtext, Khẩu ngữ & Nhịp thở)",
        "focus": [
            "Judith Weston Moment Before (Frame 0 sống giữa hành động, 0% đứng đơ chờ nói)",
            "Diệt 100% Result Direction & thoại kể lể Mackendrick Info-Dump -> Playable Verb + Đạn xung đột",
            "Khẩu ngữ vùng miền tự nhiên (Bắc/Nam chuẩn đời, không văn viết AI) & lip-sync <= 2.6 chữ/s",
            "Khoảng lặng ngắt nghỉ 0.5-1.5s, nhịp thở, McKee Scene Turn & Keith Johnstone Status Seesaw",
            "Kiểm khớp tính cách Gia Phả (vd Bà Hạnh G01_03 khóa cứng ác/ghê gớm từ Phim #02 trở đi)",
        ],
    },
    "codex": {
        "display": "Codex (gpt-6.2-sol — Logic 3D 4 Góc, Khóa Trục 180°, Gia Phả & 19 Cổng V50)",
        "focus": [
            "Kiến trúc nhân-quả 5 nhịp đầy đủ (không nhảy cóc, không teleport qua cửa/phòng)",
            "Mặt bằng 3D 4 góc BO-xA/B/C/D (cấm dùng 1 ảnh nền cho 2 chiều quay ngược/vuông góc)",
            "Khóa trục 180°, hướng nhìn Eyeline đối đầu (A phải <-> B trái) & Continuity 5 điểm qua từng cắt",
            "Khóa Gia Phả G01..G06 (0% bốc chéo cặp vợ chồng, đúng vai vế & tuổi) & K4 AssetBoard CH-*/BO-*/PR-*",
            "Kiểm định 20 cổng Pre-Shoot Auditor V50 (G01..G19) trước khi đốt credit Flow",
        ],
    },
    "chatgpt": {
        "display": "ChatGPT Plus (:18620 Thinking — Đóng gói Cụm Flow 8-15s, Prompt & Ánh sáng DP)",
        "focus": [
            "Phân tách Cụm hành động 8-15s (cùng bối cảnh + tail_anchor 1.0-1.5s) vs Shot đơn 4-6s (đổi góc/va chạm/SKU_REF)",
            "Prompt Điện Ảnh 3 lớp (Tiền-Trung-Hậu), Z-Axis Kenworthy 9:16, Lumet Lens 24->135mm",
            "Đạo cụ PR-* / SKU_REF xuyên suốt hoặc khóa 'mặt bàn trống gọn gàng' khi không truyền SKU_REF",
            "Bruce Block 7 thành phần (Visual Intensity Arc 1..10) & 9 sơ đồ DP Lighting Ratios (2:1 <-> 8:1)",
            "Khóa chặt Omni 1.1 Flash -> Omni 1.2 Flash (Ultra-First, 0% Veo) & tối đa 3 refs/lệnh Flow",
        ],
    },
    "gemini": {
        "display": "Gemini (Ultra-First Đa phương thức — Video Mẫu, Audio-Vision Chion & Match-Cut)",
        "focus": [
            "Đối chiếu Video Mẫu (hình+tiếng) & BGM tách từ Shazam/Demucs đúng điểm rơi cảm xúc",
            "Thiết kế âm-hình Michel Chion tiền kỳ (Synchresis 0ms, Added Value, Acousmêtre, Anempathetic, 0% BGM trong prompt)",
            "Biên đạo chuyển cảnh Match-Cut (Park/Wright) & cầu nối 9-Shot 1-Story (2+2+2+2+1)",
            "Tỷ lệ khung hình 70-80% CU/ECU + 20-30% WS/MLS, nhịp cắt 1.5-2.2s, reaction 0.8-1.5s",
            "Lực kéo 3s đầu & Trailer/Recap K4 chuẩn 0% VO, 0% Title Card, khung chuyển tối Lifted 35mm 0px black-bar",
        ],
    },
}


def _summarize_script_compact(script: dict[str, Any]) -> str:
    scenes = script.get("scenes") or []
    compact_scenes = []
    for idx, sc in enumerate(scenes, 1):
        compact_scenes.append({
            "idx": idx,
            "id": sc.get("id") or f"S{idx:02d}",
            "duration_s": sc.get("duration_s"),
            "setting": sc.get("setting"),
            "camera_angle_id": sc.get("camera_angle_id"),
            "shot_size": sc.get("shot_size"),
            "framing": sc.get("framing"),
            "lens_mm": sc.get("lens_mm"),
            "lighting_scheme": sc.get("lighting_scheme"),
            "visual_intensity": sc.get("visual_intensity"),
            "playable_verb": sc.get("playable_verb"),
            "action_micro_acting": sc.get("action_micro_acting"),
            "dialogue": sc.get("dialogue"),
            "native_foley": sc.get("native_foley"),
            "chion_audiovision_mode": sc.get("chion_audiovision_mode"),
            "transition_to_next": sc.get("transition_to_next"),
            "tail_anchor": sc.get("tail_anchor"),
        })
    payload = {
        "title": script.get("title"),
        "genre": script.get("genre"),
        "aspect": script.get("aspect"),
        "family_branch": script.get("family_branch"),
        "characters": script.get("characters"),
        "scenes": compact_scenes,
    }
    return json.dumps(payload, ensure_ascii=False, indent=2)


def build_four_model_critique_prompts(script: dict[str, Any]) -> dict[str, Any]:
    """Biên dịch bộ prompt phản biện chuyên sâu 2 vòng cho đủ 4 model (Claude · Codex · ChatGPT · Gemini)."""
    script_json_txt = _summarize_script_compact(script)
    prompts: dict[str, str] = {}
    for key in REQUIRED_MODELS:
        spec = MODEL_CHARTER[key]
        checklist = "\n".join(f"  - {item}" for item in spec["focus"])
        prompts[key] = (
            f"VAI TRÒ PHẢN BIỆN ĐẠO DIỄN CHUYÊN SÂU V50 — {spec['display']}\n"
            "Hãy soi cực gắt kịch bản/storyboard dưới đây theo đúng 5 trục chuyên môn của bạn (tuyệt đối không khen xã giao; chỉ ra lỗi cụ thể theo mã cảnh `Sxx` và đề xuất phương án sửa trực tiếp thay thế):\n"
            f"{checklist}\n\n"
            "ĐẦU RA YÊU CẦU (JSON hoặc bullet có mã cảnh):\n"
            "1. `blockers`: Lỗi chí mạng cần sửa ngay trước khi tạo video AI.\n"
            "2. `improvements`: Chỉnh sửa câu thoại / micro-acting / góc BO-xA..D / nhịp ngắt nghỉ / Foley cụ thể.\n"
            "3. `verdict`: PASS hoặc REVISE_REQUIRED.\n\n"
            f"KỊCH BẢN / STORYBOARD:\n```json\n{script_json_txt}\n```"
        )
    cross_rebuttal = (
        "VÒNG 2 — ĐỐI CHẤT CHÉO & CHỐT BẢN ĐẠO DIỄN 4 MODEL (Claude × Codex × ChatGPT × Gemini):\n"
        "Đối chiếu phản biện từ 4 model để giải quyết toàn bộ xung đột trước khi ký `four_model_critique`:\n"
        "  1. Nếu Codex bắt lỗi trục 180° / nhảy phòng / sai Gia Phả G01..G06 -> khóa lại bố cục BO-xA..D & nhân vật ngay.\n"
        "  2. Nếu Claude sửa khẩu ngữ / nhịp thở / Moment Before / Status Seesaw -> cập nhật nguyên văn dialogue & action_micro_acting.\n"
        "  3. Nếu ChatGPT tách lại Cụm 8-15s vs Shot đơn 4-6s / sửa ánh sáng DP / bổ sung tail_anchor -> chốt lại thời lượng & refs.\n"
        "  4. Nếu Gemini phát hiện thiếu reaction, lặp từ, BGM lọt prompt hoặc hổng Match-Cut/Chion -> vá triệt để trước khi chạy V50 20-Gate Auditor."
    )
    return {
        "panel_models": list(REQUIRED_MODELS),
        "model_charter": MODEL_CHARTER,
        "round1_prompts": prompts,
        "round2_cross_rebuttal_prompt": cross_rebuttal,
    }


def validate_four_model_critique(critique: Any) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    """Kiểm tra hồ sơ phản biện 4 model (`Claude · Codex · ChatGPT · Gemini`) cho Cổng G19."""
    blockers: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []
    if not isinstance(critique, dict):
        blockers.append({
            "gate": "G19_FOUR_MODEL_CRITIQUE_INCOMPLETE",
            "scene_id": "ALL",
            "message": "Trường `four_model_critique` phải là object JSON chứa đủ 4 model: claude, codex, chatgpt, gemini và cross_rebuttal_resolved=true.",
        })
        return blockers, warnings

    reviews = critique.get("reviews") if isinstance(critique.get("reviews"), dict) else critique
    missing = []
    weak = []
    for m in REQUIRED_MODELS:
        entry = reviews.get(m)
        if not entry:
            missing.append(m)
            continue
        if isinstance(entry, dict):
            summary = str(entry.get("summary") or entry.get("verdict") or entry.get("notes") or "").strip()
            fixes = entry.get("agreed_fixes") or entry.get("improvements") or entry.get("findings") or []
            if len(summary) < 8 and not fixes:
                weak.append(m)
        elif isinstance(entry, str):
            if len(entry.strip()) < 15:
                weak.append(m)
        else:
            weak.append(m)

    if missing:
        blockers.append({
            "gate": "G19_FOUR_MODEL_CRITIQUE_INCOMPLETE",
            "scene_id": "ALL",
            "message": f"Thiếu phản biện chuyên sâu từ model: {', '.join(missing)}. Bắt buộc đủ cả 4 model (Claude · Codex · ChatGPT · Gemini).",
        })
    if weak:
        blockers.append({
            "gate": "G19_FOUR_MODEL_CRITIQUE_SHALLOW",
            "scene_id": "ALL",
            "message": f"Phản biện của model còn trống/quá sơ sài ({', '.join(weak)}). Hãy ghi rõ nhận xét & chỉnh sửa cụ thể từng cảnh.",
        })
    if critique.get("cross_rebuttal_resolved") is not True:
        blockers.append({
            "gate": "G19_CROSS_REBUTTAL_UNRESOLVED",
            "scene_id": "ALL",
            "message": "Chưa hoàn tất Vòng 2 Đối Chất Chéo (`cross_rebuttal_resolved: true`) tổng hợp thống nhất giữa Claude, Codex, ChatGPT và Gemini.",
        })
    unresolved = int(critique.get("blocking_issues_remaining") or 0)
    if unresolved > 0:
        blockers.append({
            "gate": "G19_OPEN_CRITIQUE_ISSUES",
            "scene_id": "ALL",
            "message": f"Vẫn còn {unresolved} lỗi phản biện từ hội đồng 4 model chưa xử lý xong (`blocking_issues_remaining > 0`).",
        })
    return blockers, warnings


def _run_codex_critique(prompt: str, timeout: int = 180) -> dict[str, Any]:
    codex_exe = shutil.which("codex")
    if not codex_exe:
        return {"status": "UNAVAILABLE_HOST_FALLBACK", "summary": "codex CLI not found on host; run via host/MCP."}
    try:
        proc = subprocess.run(
            [codex_exe, "exec", "--skip-git-repo-check", "-"],
            input=prompt,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        out = (proc.stdout or "").strip()
        if proc.returncode == 0 and out:
            return {"status": "LIVE_OK", "verdict": "REVIEWED", "summary": out[:4000]}
        return {"status": "ERROR_FALLBACK", "summary": (proc.stderr or out or f"exit={proc.returncode}")[-600:]}
    except Exception as e:
        return {"status": "ERROR_FALLBACK", "summary": str(e)}


def _run_chatgpt_critique(prompt: str, project: str = "K4") -> dict[str, Any]:
    tools_dir = Path(__file__).resolve().parents[3] / "edit" / "canvas-tools"
    if not (tools_dir / "chatgpt_plus.py").is_file():
        return {"status": "UNAVAILABLE_HOST_FALLBACK", "summary": "chatgpt_plus.py not found."}
    if str(tools_dir) not in sys.path:
        sys.path.insert(0, str(tools_dir))
    try:
        import chatgpt_plus  # type: ignore

        txt = chatgpt_plus.ask_plus(prompt=prompt, project=project, mode="thinking", keep_chat=False, timeout_min=6)
        return {"status": "LIVE_OK", "verdict": "REVIEWED", "summary": txt[:4000]}
    except Exception as e:
        return {"status": "UNAVAILABLE_HOST_FALLBACK", "summary": str(e)}


def _run_claude_critique(prompt: str) -> dict[str, Any]:
    tools_dir = Path(__file__).resolve().parents[3] / "edit" / "canvas-tools"
    if not (tools_dir / "claude_cli_bridge.py").is_file():
        return {"status": "HOST_OR_SUBAGENT_REQUIRED", "summary": "claude_cli_bridge.py missing; perform Claude role in Antigravity host/subagent."}
    if str(tools_dir) not in sys.path:
        sys.path.insert(0, str(tools_dir))
    try:
        import claude_cli_bridge  # type: ignore

        txt = claude_cli_bridge.ask_claude(prompt=prompt, model="sonnet", effort="high", timeout=180)
        return {"status": "LIVE_OK", "verdict": "REVIEWED", "summary": txt[:4000]}
    except Exception as e:
        return {"status": "HOST_OR_SUBAGENT_REQUIRED", "summary": f"Claude CLI unavailable locally ({e}); perform Claude role in Antigravity host/subagent."}


def _run_gemini_critique(prompt: str) -> dict[str, Any]:
    tools_dir = Path(__file__).resolve().parents[3] / "edit" / "canvas-tools"
    driver = Path(__file__).resolve().parents[3] / "canvas" / "desktop" / "gemini-driver.js"
    # Gemini Web driver is primarily for video/image/doc; Antigravity Gemini / subagent handles rapid structured script audit cleanly
    return {
        "status": "HOST_OR_SUBAGENT_REQUIRED" if driver.is_file() or tools_dir.is_dir() else "HOST_REQUIRED",
        "summary": "Thực hiện phản biện vai Gemini (Đa phương thức Video Mẫu + Chion Audio-Vision + Match-Cut) qua Antigravity Gemini / invoke_subagent(Model='pro') hoặc Gemini Web Ultra-First.",
        "prompt_ready": prompt[:500] + "...",
    }


def run_panel_live(script: dict[str, Any], models: list[str], project: str = "K4") -> dict[str, Any]:
    bundle = build_four_model_critique_prompts(script)
    r1 = bundle["round1_prompts"]
    runners = {
        "codex": lambda: _run_codex_critique(r1["codex"]),
        "chatgpt": lambda: _run_chatgpt_critique(r1["chatgpt"], project=project),
        "claude": lambda: _run_claude_critique(r1["claude"]),
        "gemini": lambda: _run_gemini_critique(r1["gemini"]),
    }
    selected = [m for m in models if m in runners]
    reviews: dict[str, Any] = {}
    with ThreadPoolExecutor(max_workers=max(1, len(selected))) as ex:
        futs = {m: ex.submit(runners[m]) for m in selected}
        for m, fut in futs.items():
            reviews[m] = fut.result()
    live_ok = [m for m, v in reviews.items() if v.get("status") == "LIVE_OK"]
    return {
        "schema_version": 50,
        "title": script.get("title"),
        "models_requested": selected,
        "live_completed": live_ok,
        "reviews": reviews,
        "round1_prompts": r1,
        "round2_cross_rebuttal_prompt": bundle["round2_cross_rebuttal_prompt"],
        "cross_rebuttal_resolved": False,
        "blocking_issues_remaining": 0 if len(live_ok) == 4 else len(REQUIRED_MODELS) - len(live_ok),
    }


def make_sample_four_model_critique() -> dict[str, Any]:
    return {
        "reviews": {
            "claude": {"verdict": "PASS", "summary": "Đã giữ khẩu ngữ Bắc tự nhiên, mở Frame 0 bằng hành động lau tay (Moment Before), khoảng lặng 0.9s trước lời đáp và Bà Hạnh đúng vai ác gia phả."},
            "codex": {"verdict": "PASS", "summary": "Đã khóa trục 180°, tách BO-1A/1B/1D tránh teleport, kiểm đủ 5 nhịp nhân-quả và đúng cặp vợ chồng G01."},
            "chatgpt": {"verdict": "PASS", "summary": "Đã chia cụm 8s + neo tail_anchor 1.2s cho Flow Omni 1.1->1.2, giữ 3 lớp chiều sâu & DP lighting 4:1."},
            "gemini": {"verdict": "PASS", "summary": "Khớp nhịp cắt Video Mẫu 1.8s, 75% CU/ECU, cài Foley đồng bộ Chion Synchresis 0ms và 0% BGM trong prompt Flow."},
        },
        "cross_rebuttal_resolved": True,
        "blocking_issues_remaining": 0,
        "agreed_revisions": [
            "Đảo góc S02 sang BO-1B để giữ chuẩn Eyeline đối đầu.",
            "Rút thoại S03 còn 12 chữ (2.4 chữ/giây) và chừa 1.0s im lặng cuối câu.",
        ],
    }


def run_self_test() -> int:
    checks: list[tuple[str, bool, str]] = []

    def chk(name: str, cond: bool, detail: str = "") -> None:
        checks.append((name, bool(cond), detail))

    sample_script = {
        "title": "Test Phim K4 V50",
        "genre": "k4_drama",
        "aspect": "9:16",
        "scenes": [{"id": "S01", "duration_s": 8, "setting": "Bếp", "dialogue": "Mẹ bỏ ra đi."}],
    }
    prompts = build_four_model_critique_prompts(sample_script)
    chk("01_4models_charter_complete", set(prompts["round1_prompts"].keys()) == set(REQUIRED_MODELS) and "round2_cross_rebuttal_prompt" in prompts, str(list(prompts["round1_prompts"].keys())))

    # Missing model rejected
    partial = make_sample_four_model_critique()
    partial["reviews"].pop("gemini")
    b1, _ = validate_four_model_critique(partial)
    chk("02_rejects_missing_model", any(x["gate"] == "G19_FOUR_MODEL_CRITIQUE_INCOMPLETE" for x in b1), str(b1))

    # Unresolved cross rebuttal rejected
    unres = make_sample_four_model_critique()
    unres["cross_rebuttal_resolved"] = False
    b2, _ = validate_four_model_critique(unres)
    chk("03_rejects_unresolved_cross_rebuttal", any(x["gate"] == "G19_CROSS_REBUTTAL_UNRESOLVED" for x in b2), str(b2))

    # Valid 4/4 signed passes cleanly
    ok_panel = make_sample_four_model_critique()
    b3, _ = validate_four_model_critique(ok_panel)
    chk("04_valid_4model_signed_passes", len(b3) == 0, str(b3))

    with TemporaryDirectory() as td:
        p = Path(td) / "panel.json"
        p.write_text(json.dumps(ok_panel, ensure_ascii=False, indent=2), encoding="utf-8")
        loaded = json.loads(p.read_text(encoding="utf-8"))
        b4, _ = validate_four_model_critique(loaded)
        chk("05_utf8_roundtrip_passes", len(b4) == 0, "ok")

    passed = sum(1 for _, ok, _ in checks if ok)
    for name, ok, detail in checks:
        print(f"[{'PASS' if ok else 'FAIL'}] {name} :: {detail}")
    print(f"Summary: {passed}/{len(checks)} checks passed.")
    if passed == len(checks):
        print("SELF_TEST_OK")
        return 0
    return 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="V50 4-Model Deep Director Critique Orchestrator (Claude · Codex · ChatGPT · Gemini)")
    ap.add_argument("--script-json", type=Path, default=None)
    ap.add_argument("--build-prompts", action="store_true")
    ap.add_argument("--out-prompts-json", type=Path, default=None)
    ap.add_argument("--run", action="store_true")
    ap.add_argument("--models", default="claude,codex,chatgpt,gemini")
    ap.add_argument("--project", default="K4")
    ap.add_argument("--out-report-json", type=Path, default=None)
    ap.add_argument("--record-panel-json", type=Path, default=None)
    ap.add_argument("--out-script-json", type=Path, default=None)
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args(argv)

    if args.self_test:
        return run_self_test()
    if not args.script_json:
        ap.error("--script-json is required unless --self-test is set.")
    script = json.loads(args.script_json.read_text(encoding="utf-8-sig"))

    if args.build_prompts:
        res = build_four_model_critique_prompts(script)
        if args.out_prompts_json:
            args.out_prompts_json.parent.mkdir(parents=True, exist_ok=True)
            args.out_prompts_json.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0

    if args.record_panel_json:
        panel = json.loads(args.record_panel_json.read_text(encoding="utf-8-sig"))
        blockers, _ = validate_four_model_critique(panel)
        if blockers:
            print(json.dumps({"ok": False, "blockers": blockers}, ensure_ascii=False, indent=2))
            return 1
        out_script = copy.deepcopy(script)
        out_script["four_model_critique"] = panel
        target = args.out_script_json or args.script_json
        target.write_text(json.dumps(out_script, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({"ok": True, "recorded_into": str(target)}, ensure_ascii=False, indent=2))
        return 0

    if args.run:
        models = [m.strip().lower() for m in args.models.split(",") if m.strip()]
        rep = run_panel_live(script, models=models, project=args.project)
        if args.out_report_json:
            args.out_report_json.parent.mkdir(parents=True, exist_ok=True)
            args.out_report_json.write_text(json.dumps(rep, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(rep, ensure_ascii=False, indent=2))
        return 0

    ap.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
