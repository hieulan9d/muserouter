# -*- coding: utf-8 -*-
"""
Máy chủ HTTP read-only cho Giao diện Văn phòng Phim trường 3D Swarm V52.

Chức năng:
  - Phục vụ `index.html` tại `/` và `/index.html`.
  - Cung cấp `GET /api/state` trả về JSON trạng thái live của Swarm
    (`title`, `goal`, `tasks`, `threads`, `members`, `messages`, `ledger`)
    được đọc hoàn toàn ở chế độ chỉ-đọc (read-only) từ thư mục `.system_generated/swarm`.
  - Tự động dò thư mục `.system_generated/swarm` mới nhất nếu không truyền `--swarm-dir`.
  - Không lưu trữ hoặc phát tán API key / secret / wildcard CORS.
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import sys
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

BASE_DIR = Path(__file__).resolve().parent
INDEX_HTML_PATH = BASE_DIR / "index.html"

MENTION_RE = re.compile(r"@([a-zA-Z0-9_-]+)")
FAIL_RE = re.compile(r"\b(?:HARD\s+FAIL|FAIL|FAILED|ERROR|STALL)\b", re.IGNORECASE)
PASS_RE = re.compile(r"\bPASS\b")
SECRET_KEY_RE = re.compile(r"(api[_-]?key|token|secret|password|authorization)", re.IGNORECASE)


def _now_utc_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat()


def _safe_read_json(path: Path) -> Any:
    if not path.is_file():
        return None
    try:
        with path.open("r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def _safe_read_jsonl(path: Path, limit: int = 80) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    items: list[dict[str, Any]] = []
    try:
        with path.open("r", encoding="utf-8", errors="replace") as f:
            for raw_line in f:
                line = raw_line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                    if isinstance(obj, dict):
                        items.append(obj)
                except json.JSONDecodeError:
                    # Bỏ qua dòng đang ghi dở nếu đọc đồng thời
                    continue
    except Exception:
        return []
    if limit > 0 and len(items) > limit:
        return items[-limit:]
    return items


def auto_detect_swarm_dir() -> Path | None:
    """Tìm thư mục `.system_generated/swarm` mới nhất trên máy hiện tại."""
    candidates: list[Path] = []
    home = Path.home()
    search_roots = [
        home / ".gemini" / "antigravity" / "brain",
    ]
    appdata = os.environ.get("APPDATA")
    localappdata = os.environ.get("LOCALAPPDATA")
    for env_root in (appdata, localappdata):
        if env_root:
            search_roots.append(Path(env_root) / ".gemini" / "antigravity" / "brain")

    for root in search_roots:
        if not root.is_dir():
            continue
        try:
            for child in root.iterdir():
                if not child.is_dir():
                    continue
                swarm_dir = child / ".system_generated" / "swarm"
                if swarm_dir.is_dir() and (
                    (swarm_dir / "members.json").is_file()
                    or (swarm_dir / "board.jsonl").is_file()
                ):
                    candidates.append(swarm_dir)
        except Exception:
            continue

    if not candidates:
        return None

    def _score_dir(p: Path) -> float:
        mtimes = [0.0]
        for fname in ("board.jsonl", "members.json", "plan.json", "swarm.json"):
            fp = p / fname
            if fp.is_file():
                try:
                    mtimes.append(fp.stat().st_mtime)
                except OSError:
                    pass
        return max(mtimes)

    candidates.sort(key=_score_dir, reverse=True)
    return candidates[0]


def auto_detect_ledger_path(explicit_ledger: str | None) -> Path | None:
    """Tìm file SERIES_VARIETY_LEDGER.json nếu được chỉ định hoặc nằm gần gói skill."""
    if explicit_ledger:
        p = Path(explicit_ledger).expanduser().resolve()
        return p if p.is_file() else None

    probe_paths = [
        BASE_DIR / "SERIES_VARIETY_LEDGER.json",
        BASE_DIR.parent / "SERIES_VARIETY_LEDGER.json",
        BASE_DIR.parent / "output" / "SERIES_VARIETY_LEDGER.json",
        Path.cwd() / "SERIES_VARIETY_LEDGER.json",
        Path.cwd() / "output" / "SERIES_VARIETY_LEDGER.json",
    ]
    for p in probe_paths:
        if p.is_file():
            return p
    return None


def _parse_message(raw: dict[str, Any]) -> dict[str, Any]:
    text = str(raw.get("text") or "")
    seen_mentions: list[str] = []
    for m in MENTION_RE.findall(text):
        low = m.lower()
        if low not in seen_mentions:
            seen_mentions.append(low)

    is_done = "[done]" in text.lower()
    is_fail = bool(FAIL_RE.search(text))
    is_pass = bool(PASS_RE.search(text)) and not is_fail

    return {
        "seq": int(raw.get("seq") or 0),
        "agent": str(raw.get("agent") or "unknown"),
        "text": text,
        "time": str(raw.get("time") or ""),
        "kind": str(raw.get("kind") or "post"),
        "mentions": seen_mentions,
        "is_done": is_done,
        "is_fail": is_fail,
        "is_pass": is_pass,
    }


def _sanitize_ledger(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    episodes = raw.get("episodes")
    if not isinstance(episodes, list):
        episodes = []
    safe_episodes = []
    for ep in episodes[-12:]:
        if not isinstance(ep, dict):
            continue
        safe_episodes.append(
            {
                "episode_id": str(ep.get("episode_id") or ""),
                "title": str(ep.get("title") or ""),
                "hook_mode": str(ep.get("hook_mode") or ""),
                "setting": str(ep.get("setting") or ""),
                "reveal_prop": str(ep.get("reveal_prop") or ""),
                "target_duration_sec": ep.get("target_duration_sec"),
                "score": ep.get("score"),
                "recorded_at": str(ep.get("recorded_at") or ""),
            }
        )
    return {
        "schema_version": str(raw.get("schema_version") or ""),
        "updated_at": str(raw.get("updated_at") or ""),
        "episode_count": len(episodes),
        "recent_episodes": safe_episodes,
    }


def build_swarm_state(swarm_dir: Path | None, ledger_path: Path | None = None) -> dict[str, Any]:
    """Đọc trạng thái Swarm ở chế độ pure read-only và chuẩn hóa JSON."""
    members_raw = _safe_read_json(swarm_dir / "members.json") if swarm_dir else None
    plan_raw = _safe_read_json(swarm_dir / "plan.json") if swarm_dir else None
    swarm_raw = _safe_read_json(swarm_dir / "swarm.json") if swarm_dir else None
    board_raw = _safe_read_jsonl(swarm_dir / "board.jsonl", limit=80) if swarm_dir else []

    messages = [_parse_message(m) for m in board_raw]
    head_seq = max((m["seq"] for m in messages), default=0)

    # Thống kê tin nhắn gần nhất theo từng agent
    latest_by_agent: dict[str, dict[str, Any]] = {}
    for msg in messages:
        agent_id = msg["agent"]
        latest_by_agent[agent_id] = msg

    raw_members_map = {}
    if isinstance(members_raw, dict) and isinstance(members_raw.get("members"), dict):
        raw_members_map = members_raw["members"]

    members: dict[str, dict[str, Any]] = {}
    for name, info in raw_members_map.items():
        if not isinstance(info, dict):
            continue
        killed = bool(info.get("killed", False))
        phase = str(info.get("phase") or "RUNNING")
        wake_mode = str(info.get("wake_mode") or "mentions")

        if killed:
            state = "killed"
        elif phase.upper() == "STOPPED":
            state = "stopped"
        elif wake_mode == "working":
            state = "working"
        else:
            state = "waiting"

        latest_msg = latest_by_agent.get(name)
        has_done = bool(latest_msg and latest_msg["is_done"])
        has_fail = bool(latest_msg and latest_msg["is_fail"] and not latest_msg["is_done"])

        members[name] = {
            "name": name,
            "role": str(info.get("role") or "worker"),
            "state": state,
            "phase": phase,
            "wake_mode": wake_mode,
            "model": str(info.get("applied_model") or info.get("model") or ""),
            "wait_since": int(info.get("wait_since") or 0),
            "last_read_seq": int(info.get("last_read_seq") or 0),
            "killed": killed,
            "has_done": has_done,
            "has_fail": has_fail,
            "latest_seq": latest_msg["seq"] if latest_msg else 0,
            "latest_time": latest_msg["time"] if latest_msg else "",
            "latest_text": (latest_msg["text"][:280] if latest_msg else ""),
        }

    goal_obj = plan_raw.get("goal") if isinstance(plan_raw, dict) else None
    if not isinstance(goal_obj, dict):
        goal_obj = {}

    tasks_obj = plan_raw.get("tasks") if isinstance(plan_raw, dict) else None
    if not isinstance(tasks_obj, dict):
        tasks_obj = {}

    threads_list = plan_raw.get("threads") if isinstance(plan_raw, dict) else None
    if not isinstance(threads_list, list):
        threads_list = []

    title = ""
    if isinstance(members_raw, dict) and members_raw.get("title"):
        title = str(members_raw["title"])
    elif goal_obj.get("title"):
        title = str(goal_obj["title"])
    else:
        title = "V52 Swarm Studio"

    swarm_meta: dict[str, Any] = {}
    if isinstance(swarm_raw, dict):
        for safe_k in ("version", "backend", "swarm_id", "created_at"):
            if safe_k in swarm_raw and not SECRET_KEY_RE.search(safe_k):
                swarm_meta[safe_k] = swarm_raw[safe_k]

    ledger_data = _sanitize_ledger(_safe_read_json(ledger_path)) if ledger_path else None

    return {
        "title": title,
        "goal": {
            "title": str(goal_obj.get("title") or title),
            "line": str(goal_obj.get("line") or ""),
        },
        "tasks": {str(k): str(v) for k, v in tasks_obj.items()},
        "threads": threads_list,
        "members": members,
        "messages": messages,
        "head_seq": head_seq,
        "swarm_meta": swarm_meta,
        "swarm_connected": bool(swarm_dir and (members or messages)),
        "ledger": ledger_data,
        "server_time": _now_utc_iso(),
    }


class ReusableThreadingHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


def create_handler(swarm_dir: Path | None, ledger_path: Path | None):
    class SwarmOfficeHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:
            # Giữ log gọn, chỉ in khi có lỗi HTTP >= 400
            if len(args) >= 2 and str(args[1]).startswith(("4", "5")):
                sys.stderr.write(f"[swarm-office] {self.address_string()} - {format % args}\n")

        def _send_bytes(self, status: int, content_type: str, body: bytes) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store, max-age=0")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            route = parsed.path

            if route in ("/", "/index.html"):
                if not INDEX_HTML_PATH.is_file():
                    self._send_bytes(
                        HTTPStatus.NOT_FOUND,
                        "text/plain; charset=utf-8",
                        b"index.html not found",
                    )
                    return
                body = INDEX_HTML_PATH.read_bytes()
                self._send_bytes(HTTPStatus.OK, "text/html; charset=utf-8", body)
                return

            if route == "/api/state":
                # Cho phép tự động dò lại nếu lúc khởi động chưa có swarm
                active_swarm = swarm_dir if (swarm_dir and swarm_dir.is_dir()) else auto_detect_swarm_dir()
                active_ledger = ledger_path if (ledger_path and ledger_path.is_file()) else auto_detect_ledger_path(None)
                payload = build_swarm_state(active_swarm, active_ledger)
                body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self._send_bytes(HTTPStatus.OK, "application/json; charset=utf-8", body)
                return

            if route == "/health":
                body = json.dumps({"status": "ok", "time": _now_utc_iso()}).encode("utf-8")
                self._send_bytes(HTTPStatus.OK, "application/json; charset=utf-8", body)
                return

            self._send_bytes(
                HTTPStatus.NOT_FOUND,
                "application/json; charset=utf-8",
                json.dumps({"error": "Not found"}).encode("utf-8"),
            )

    return SwarmOfficeHandler


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Máy chủ HTTP read-only cho Văn phòng 3D Swarm V52"
    )
    parser.add_argument("--host", default="127.0.0.1", help="Địa chỉ bind (mặc định 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8787, help="Cổng HTTP (mặc định 8787)")
    parser.add_argument(
        "--swarm-dir",
        default=None,
        help="Đường dẫn tới thư mục .system_generated/swarm (tự dò bản mới nhất nếu bỏ trống)",
    )
    parser.add_argument(
        "--ledger",
        default=None,
        help="Đường dẫn tùy chọn tới SERIES_VARIETY_LEDGER.json",
    )
    args = parser.parse_args(argv)

    if args.swarm_dir:
        swarm_dir = Path(args.swarm_dir).expanduser().resolve()
    else:
        swarm_dir = auto_detect_swarm_dir()

    ledger_path = auto_detect_ledger_path(args.ledger)
    handler_cls = create_handler(swarm_dir, ledger_path)
    server = ReusableThreadingHTTPServer((args.host, args.port), handler_cls)

    actual_port = server.server_address[1]
    print(f"[V52 Swarm 3D Office] Đang chạy tại http://{args.host}:{actual_port}")
    if swarm_dir:
        print(f"[V52 Swarm 3D Office] Swarm dir (read-only): {swarm_dir.name} ({swarm_dir.parent.parent.name})")
    else:
        print("[V52 Swarm 3D Office] Chưa phát hiện thư mục Swarm — sẵn sàng dùng chế độ Demo V52 hoặc tự dò khi có Swarm.")
    if ledger_path:
        print(f"[V52 Swarm 3D Office] Variety Ledger: {ledger_path.name}")

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[V52 Swarm 3D Office] Đã dừng máy chủ.")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
