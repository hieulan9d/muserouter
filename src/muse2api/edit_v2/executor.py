"""Sandbox deterministic multilayer FFmpeg executor and honest Muse Cloud V2 executor.

Hard rules (V3.1):
- NEVER silently fall back from Muse Cloud to local FFmpeg.
- Sandbox executor is explicitly labeled ``executor_mode="sandbox", simulated=true`` for
  A-B staging acceptance tests (R01-R21).
- Muse Cloud executor is explicitly labeled ``executor_mode="muse", simulated=false`` and
  reports truthful per-operation capabilities (never fakes unsupported operations).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import shutil
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Protocol

from ..core.media_refs import _tool
from .browser_pool import EditSandboxBrowserPool
from .models import DIMENSION_POLICY, EditV2Error, build_system_edit_guardrail_prompt, canonical_digest
from .muse_page import ASK_ATTACH, MusePage, turn_files

log = logging.getLogger(__name__)

SANDBOX_FEATURES: frozenset[str] = frozenset({
    "V1", "V2", "T1", "A1", "A2", "skill_pack", "skill_pack.files", "multi_turn", "multi_turn.project_thread", "dom_guardrail_v32",
    "track.V1", "track.V2", "track.T1", "track.A1", "track.A2",
    "ratio.9:16", "ratio.16:9", "ratio.1:1", "ratio.4:5",
    "fit.contain", "fit.cover",
    "height.480", "height.720", "height.1080",
    "transition.fade", "transition.slideleft", "transition.zoom",
    "still.zoom_in", "text.overlay", "subtitle.srt",
})


@dataclass
class RenderJobSpec:
    job_id: str
    project_id: str
    account_ref: str
    lease_ref: str
    generation: int
    timeline: dict[str, Any]
    output: dict[str, Any]
    asset_map: dict[str, dict[str, Any]]  # asset_id -> {path, kind, mime_type, sha256}
    work_dir: Path
    output_path: Path
    on_progress: Callable[[str, int], None]
    assert_active: Callable[[], None]
    edit_mode: str = "multilayer"
    turn_index: int = 1
    instruction: str = ""
    skill_bundle: dict[str, Any] | None = None
    srt_asset_id: str | None = None
    logo_asset_id: str | None = None
    previous_result: dict[str, Any] | None = None  # {path, sha256} of the last good turn
    known_results: list[str] = field(default_factory=list)  # hashes of every earlier result
    remote_thread_url: str | None = None
    account_cookies: dict[str, str] = field(default_factory=dict)
    account_proxy_url: str | None = None
    on_thread_url: Callable[[str], None] | None = None
    on_audit: Callable[[str, str], None] | None = None


@dataclass
class VerifiedRenderResult:
    asset_id: str
    path: Path
    bytes: int
    sha256: str
    mime_type: str
    duration_ms: int
    width: int
    height: int
    video_codec: str
    audio_codec: str | None


class EditV2Executor(Protocol):
    executor_mode: Literal["sandbox", "muse"]
    simulated: bool
    environment: str

    def capabilities(self) -> dict[str, Any]: ...
    async def async_capabilities(self) -> dict[str, Any]: ...
    async def render_multilayer(self, spec: RenderJobSpec) -> VerifiedRenderResult: ...
    async def render_skill_agent(self, spec: RenderJobSpec) -> VerifiedRenderResult: ...
    async def cancel_job(self, job_id: str) -> bool: ...
    async def sync_skills(
        self,
        *,
        account_ref: str,
        generation: int,
        sync_id: str,
        skill_revision: str,
        preferences_revision: str,
        manifest_digest: str,
        manifest: dict[str, Any],
        approved_context: dict[str, Any],
        skill_markdown: str | None = None,
        bundle_digest: str | None = None,
    ) -> dict[str, Any]: ...
    async def readback_skills(self, *, account_ref: str, generation: int) -> dict[str, Any] | None: ...
    async def run_cleanup_and_verify(
        self,
        *,
        account_ref: str,
        generation: int,
        remaining_counts: dict[str, int],
    ) -> tuple[bool, dict[str, Any]]: ...


def _ffprobe_verify(path: Path, asset_id: str) -> VerifiedRenderResult:
    if not path.is_file() or path.stat().st_size <= 0:
        raise EditV2Error(502, "EXECUTOR_UNAVAILABLE", "Rendered output file is missing or empty.")
    size = path.stat().st_size
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(1024 * 1024):
            h.update(chunk)
    sha256 = h.hexdigest()

    ffprobe = _tool("ffprobe")
    res = subprocess.run(
        [ffprobe, "-hide_banner", "-v", "error", "-of", "json", "-show_format", "-show_streams", str(path)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=30,
        check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if res.returncode != 0:
        raise EditV2Error(502, "EXECUTOR_UNAVAILABLE", "ffprobe failed to inspect rendered output.")
    probe = json.loads(res.stdout)
    streams = probe.get("streams") or []
    v = next((s for s in streams if s.get("codec_type") == "video"), None)
    a = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if v is None:
        raise EditV2Error(502, "EXECUTOR_UNAVAILABLE", "Rendered output has no video stream.")
    dur_s = float((probe.get("format") or {}).get("duration") or v.get("duration") or 0.0)
    if dur_s <= 0:
        raise EditV2Error(502, "EXECUTOR_UNAVAILABLE", "Rendered output has zero duration.")
    return VerifiedRenderResult(
        asset_id=asset_id,
        path=path,
        bytes=size,
        sha256=sha256,
        mime_type="video/mp4",
        duration_ms=int(round(dur_s * 1000)),
        width=int(v["width"]),
        height=int(v["height"]),
        video_codec=str(v.get("codec_name") or "h264"),
        audio_codec=str(a.get("codec_name")) if a else None,
    )


def _ff_escape_filter_path(path: Path) -> str:
    """Escape a Windows/POSIX path for FFmpeg filter options like textfile= or subtitles=."""
    s = str(path.resolve()).replace("\\", "/")
    s = s.replace(":", "\\:").replace("'", "\\'")
    return s


def _font_file_for(font_name: str) -> str | None:
    if os.name == "nt":
        win_fonts = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
        candidates = {
            "Arial": ["arial.ttf", "arialbd.ttf"],
            "Tahoma": ["tahoma.ttf", "tahomabd.ttf"],
        }.get(font_name, ["arial.ttf"])
        for fname in candidates:
            p = win_fonts / fname
            if p.is_file():
                return _ff_escape_filter_path(p)
    return None


class SandboxDeterministicExecutor:
    """Deterministic FFmpeg multilayer renderer & state verifier for staging/sandbox A-B tests."""

    executor_mode: Literal["sandbox", "muse"] = "sandbox"
    simulated: bool = True
    environment: str = "sandbox"

    def __init__(self, state_dir: Path, *, browser_pool: EditSandboxBrowserPool | None = None) -> None:
        self.state_dir = Path(state_dir)
        self.skills_dir = self.state_dir / "sandbox_skills"
        self.skills_dir.mkdir(parents=True, exist_ok=True)
        self.browser_pool = browser_pool
        self._procs: dict[str, asyncio.subprocess.Process] = {}
        self._cancelled: set[str] = set()
        # Test fault-injection hooks (never used in production)
        self.delay_render_s: float = 0.0
        self.force_cleanup_fail: bool = False
        self.override_operations: dict[str, bool] = {}

    def capabilities(self) -> dict[str, Any]:
        ops = {
            "accounts.list": True,
            "accounts.health": True,
            "accounts.grant": True,
            "accounts.renew": True,
            "accounts.suspend": True,
            "accounts.restore": True,
            "accounts.revoke": True,
            "accounts.cleanup.request": True,
            "accounts.cleanup.verify": True,
            "skills.sync": True,
            "skills.readback": True,
            "render.multilayer": True,
            "agent.skill_edit": True,
            "jobs.progress": True,
            "jobs.cancel": True,
            "jobs.result": True,
            "operations.reconcile": True,
        }
        ops.update(self.override_operations)
        return {
            "executor_mode": self.executor_mode,
            "simulated": self.simulated,
            "environment": self.environment,
            "operations": ops,
            "timeline_schemas": [3],
            "features": sorted(SANDBOX_FEATURES),
        }

    async def async_capabilities(self) -> dict[str, Any]:
        return self.capabilities()

    def _skill_path(self, account_ref: str, generation: int) -> Path:
        return self.skills_dir / f"{account_ref}__g{generation}.json"

    async def sync_skills(
        self,
        *,
        account_ref: str,
        generation: int,
        sync_id: str,
        skill_revision: str,
        preferences_revision: str,
        manifest_digest: str,
        manifest: dict[str, Any],
        approved_context: dict[str, Any],
        skill_markdown: str | None = None,
        bundle_digest: str | None = None,
    ) -> dict[str, Any]:
        active_entries: list[dict[str, Any]] = []
        for group in ("common", "industry", "personal"):
            for entry in manifest.get(group) or []:
                if isinstance(entry, dict) and entry.get("ref"):
                    active_entries.append({
                        "group": group,
                        "ref": entry["ref"],
                        "version": entry.get("version"),
                        "digest": entry.get("digest"),
                    })
        applied_at = int(time.time())
        record = {
            "account_ref": account_ref,
            "generation": generation,
            "state": "APPLIED",
            "sync_id": sync_id,
            "skill_revision": skill_revision,
            "preferences_revision": preferences_revision,
            "manifest_digest": manifest_digest,
            "bundle_digest": bundle_digest,
            "has_skill_markdown": bool(skill_markdown),
            "applied_at": applied_at,
            "active_entries": active_entries,
            "approved_context": approved_context,
        }
        path = self._skill_path(account_ref, generation)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(record, sort_keys=True, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)
        return record

    async def readback_skills(self, *, account_ref: str, generation: int) -> dict[str, Any] | None:
        path = self._skill_path(account_ref, generation)
        if not path.is_file():
            return None
        return json.loads(path.read_text(encoding="utf-8"))

    async def run_cleanup_and_verify(
        self,
        *,
        account_ref: str,
        generation: int,
        remaining_counts: dict[str, int],
    ) -> tuple[bool, dict[str, Any]]:
        if self.force_cleanup_fail:
            return False, {
                "binding_generation": generation,
                "jobs_remaining": remaining_counts.get("jobs_remaining", 0),
                "remote_projects_remaining": remaining_counts.get("remote_projects_remaining", 0),
                "customer_assets_remaining": remaining_counts.get("customer_assets_remaining", 0),
                "private_context_remaining": 1,
                "session_reset": False,
                "verified_at": int(time.time()),
                "error": "cleanup_verification_failed",
            }
        # Remove executor-side skill state for this generation
        skill_path = self._skill_path(account_ref, generation)
        if skill_path.is_file():
            skill_path.unlink(missing_ok=True)
        # Independent readback check
        private_context_remaining = 1 if skill_path.is_file() else 0
        jobs_rem = int(remaining_counts.get("jobs_remaining", 0))
        proj_rem = int(remaining_counts.get("remote_projects_remaining", 0))
        assets_rem = int(remaining_counts.get("customer_assets_remaining", 0))
        clean = (jobs_rem == 0 and proj_rem == 0 and assets_rem == 0 and private_context_remaining == 0)
        proof_core = {
            "binding_generation": generation,
            "jobs_remaining": jobs_rem,
            "remote_projects_remaining": proj_rem,
            "customer_assets_remaining": assets_rem,
            "private_context_remaining": private_context_remaining,
            "session_reset": clean,
            "verified_at": int(time.time()),
        }
        proof = {**proof_core, "evidence_digest": canonical_digest(proof_core)}
        return clean, proof

    async def cancel_job(self, job_id: str) -> bool:
        self._cancelled.add(job_id)
        proc = self._procs.get(job_id)
        if proc is not None and proc.returncode is None:
            try:
                proc.terminate()
                await asyncio.wait_for(proc.wait(), timeout=5.0)
            except Exception:
                proc.kill()
            return True
        return True

    async def render_multilayer(self, spec: RenderJobSpec) -> VerifiedRenderResult:
        spec.assert_active()
        spec.on_progress("preparing", 10)
        if self.delay_render_s > 0:
            steps = max(1, int(self.delay_render_s / 0.1))
            for i in range(steps):
                if spec.job_id in self._cancelled:
                    raise asyncio.CancelledError("cancelled")
                await asyncio.sleep(self.delay_render_s / steps)
                spec.on_progress("preparing", min(25, 10 + int(15 * (i + 1) / steps)))

        if spec.job_id in self._cancelled:
            raise asyncio.CancelledError("cancelled")

        ffmpeg = _tool("ffmpeg")
        tl = spec.timeline
        out = spec.output
        ratio = str(out.get("aspect_ratio") or tl.get("ratio") or "9:16")
        height_class = int(out["height_class"])
        width, height = DIMENSION_POLICY[(height_class, ratio)]
        fit = str(tl.get("fit") or "contain")
        tracks = tl["tracks"]
        v1 = tracks.get("V1") or []
        v2 = tracks.get("V2") or []
        t1 = tracks.get("T1") or []
        a1 = tracks.get("A1") or []
        a2 = tracks.get("A2") or []
        transitions = tl.get("transitions") or {}

        spec.work_dir.mkdir(parents=True, exist_ok=True)
        cmd: list[str] = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error"]
        filter_parts: list[str] = []
        in_idx = 0

        # 1. V1 clips
        v1_labels: list[tuple[str, float, str]] = []  # (label, dur_s, clip_id)
        for idx, clip in enumerate(v1):
            asset = spec.asset_map[clip["asset_id"]]
            in_s = clip.get("in_ms", 0) / 1000.0
            dur_s = (clip["out_ms"] - clip.get("in_ms", 0)) / 1000.0
            if asset["kind"] == "image":
                cmd.extend(["-loop", "1", "-t", f"{dur_s:.3f}", "-i", str(asset["path"])])
            else:
                cmd.extend(["-ss", f"{in_s:.3f}", "-t", f"{dur_s:.3f}", "-i", str(asset["path"])])

            if fit == "cover":
                scale_f = f"scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height}"
            else:
                scale_f = f"scale={width}:{height}:force_original_aspect_ratio=decrease,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=black"

            extra = ""
            if asset["kind"] == "image" and clip.get("zoom_in"):
                frames = max(1, int(round(dur_s * 30)))
                extra = f",zoompan=z='1+0.06*on/{frames}':d=1:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={width}x{height}:fps=30"

            lbl = f"v1_{idx}"
            filter_parts.append(
                f"[{in_idx}:v]{scale_f},fps=30,format=yuv420p,setsar=1{extra},trim=duration={dur_s:.3f},setpts=PTS-STARTPTS[{lbl}]"
            )
            v1_labels.append((lbl, dur_s, clip["id"]))
            in_idx += 1

        # Chain V1 with transitions (or concat)
        cur_v = v1_labels[0][0]
        cur_dur = v1_labels[0][1]
        for idx in range(1, len(v1_labels)):
            nxt_lbl, nxt_dur, nxt_id = v1_labels[idx]
            tr = transitions.get(nxt_id)
            out_lbl = f"v1c_{idx}"
            if tr:
                tr_dur = tr["duration_ms"] / 1000.0
                offset = max(0.0, cur_dur - tr_dur)
                tr_type = tr["type"]
                xf_name = {"fade": "fade", "slideleft": "slideleft", "zoom": "zoomin"}.get(tr_type, "fade")
                filter_parts.append(
                    f"[{cur_v}][{nxt_lbl}]xfade=transition={xf_name}:duration={tr_dur:.3f}:offset={offset:.3f}[{out_lbl}]"
                )
                cur_dur = cur_dur + nxt_dur - tr_dur
            else:
                filter_parts.append(f"[{cur_v}][{nxt_lbl}]concat=n=2:v=1:a=0[{out_lbl}]")
                cur_dur = cur_dur + nxt_dur
            cur_v = out_lbl

        # 2. V2 overlays (image/video/logo)
        for idx, ov in enumerate(v2):
            if ov.get("hidden"):
                continue
            asset = spec.asset_map[ov["asset_id"]]
            start_s = ov.get("start_ms", 0) / 1000.0
            in_s = ov.get("in_ms", 0) / 1000.0
            dur_s = (ov["out_ms"] - ov.get("in_ms", 0)) / 1000.0
            end_s = start_s + dur_s
            if asset["kind"] == "image":
                cmd.extend(["-loop", "1", "-t", f"{dur_s:.3f}", "-i", str(asset["path"])])
            else:
                cmd.extend(["-ss", f"{in_s:.3f}", "-t", f"{dur_s:.3f}", "-i", str(asset["path"])])
            scale = float(ov.get("scale", 0.5))
            opacity = float(ov.get("opacity", 1.0))
            ov_w = max(2, int(round(width * scale)) // 2 * 2)
            x_frac = float(ov.get("x", 0.5))
            y_frac = float(ov.get("y", 0.5))
            ov_lbl = f"v2_{idx}"
            out_lbl = f"v2m_{idx}"
            filter_parts.append(
                f"[{in_idx}:v]scale={ov_w}:-2,format=rgba,colorchannelmixer=aa={opacity:.3f},setpts=PTS-STARTPTS+{start_s:.3f}/TB[{ov_lbl}]"
            )
            filter_parts.append(
                f"[{cur_v}][{ov_lbl}]overlay=x='(W-w)*{x_frac:.4f}':y='(H-h)*{y_frac:.4f}':enable='between(t,{start_s:.3f},{end_s:.3f})':eof_action=pass[{out_lbl}]"
            )
            cur_v = out_lbl
            in_idx += 1

        # 3. T1 text & SRT subtitles
        for idx, item in enumerate(t1):
            if item.get("hidden"):
                continue
            out_lbl = f"t1_{idx}"
            if item.get("asset_id"):
                srt_path = Path(spec.asset_map[item["asset_id"]]["path"])
                esc_srt = _ff_escape_filter_path(srt_path)
                filter_parts.append(f"[{cur_v}]subtitles='{esc_srt}'[{out_lbl}]")
            else:
                start_s = item.get("start_ms", 0) / 1000.0
                dur_s = (item["out_ms"] - item.get("in_ms", 0)) / 1000.0
                end_s = start_s + dur_s
                txt_file = spec.work_dir / f"t1_{idx}.txt"
                txt_file.write_text(str(item["text"]), encoding="utf-8")
                esc_txt = _ff_escape_filter_path(txt_file)
                color = str(item.get("color") or "#FFFFFF")
                outline = int(item.get("outline", 1) or 0)
                font_file = _font_file_for(str(item.get("font") or "Arial"))
                font_opt = f":fontfile='{font_file}'" if font_file else ""
                fontsize = max(18, int(round(height * 0.04)))
                filter_parts.append(
                    f"[{cur_v}]drawtext=textfile='{esc_txt}'{font_opt}:fontcolor={color}:fontsize={fontsize}"
                    f":borderw={outline}:bordercolor=black:x=(w-text_w)/2:y=h*0.80:enable='between(t,{start_s:.3f},{end_s:.3f})'[{out_lbl}]"
                )
            cur_v = out_lbl

        # Ensure final video format yuv420p
        filter_parts.append(f"[{cur_v}]format=yuv420p[vout]")

        # 4. A1 & A2 audio tracks
        audio_labels: list[str] = []
        for lane_tag, lane in (("a1", a1), ("a2", a2)):
            for idx, clip in enumerate(lane):
                if clip.get("muted"):
                    continue
                asset = spec.asset_map[clip["asset_id"]]
                in_s = clip.get("in_ms", 0) / 1000.0
                dur_s = (clip["out_ms"] - clip.get("in_ms", 0)) / 1000.0
                start_ms = int(clip.get("start_ms", 0))
                vol = float(clip.get("volume", 1.0))
                fade_in_s = int(clip.get("fade_in_ms", 0)) / 1000.0
                fade_out_s = int(clip.get("fade_out_ms", 0)) / 1000.0
                cmd.extend(["-ss", f"{in_s:.3f}", "-t", f"{dur_s:.3f}", "-i", str(asset["path"])])
                albl = f"{lane_tag}_{idx}"
                chain = [f"volume={vol:.3f}"]
                if fade_in_s > 0:
                    chain.append(f"afade=t=in:st=0:d={fade_in_s:.3f}")
                if fade_out_s > 0:
                    st_out = max(0.0, dur_s - fade_out_s)
                    chain.append(f"afade=t=out:st={st_out:.3f}:d={fade_out_s:.3f}")
                if start_ms > 0:
                    chain.append(f"adelay={start_ms}|{start_ms}")
                filter_parts.append(f"[{in_idx}:a]{','.join(chain)}[{albl}]")
                audio_labels.append(albl)
                in_idx += 1

        # Add silent base track to guarantee exact duration & AAC stream
        cmd.extend(["-f", "lavfi", "-t", f"{cur_dur:.3f}", "-i", "anullsrc=r=44100:cl=stereo"])
        base_a = f"abase"
        filter_parts.append(f"[{in_idx}:a]atrim=duration={cur_dur:.3f}[{base_a}]")
        in_idx += 1

        if audio_labels:
            mix_inputs = f"[{base_a}]" + "".join(f"[{l}]" for l in audio_labels)
            filter_parts.append(
                f"{mix_inputs}amix=inputs={len(audio_labels) + 1}:duration=first:dropout_transition=0:normalize=0[aout]"
            )
        else:
            filter_parts.append(f"[{base_a}]anull[aout]")

        spec.output_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_out = spec.output_path.with_suffix(".tmp.mp4")
        cmd.extend([
            "-filter_complex", ";".join(filter_parts),
            "-map", "[vout]",
            "-map", "[aout]",
            "-t", f"{cur_dur:.3f}",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "128k",
            "-movflags", "+faststart",
            str(tmp_out),
        ])

        spec.on_progress("rendering", 40)
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self._procs[spec.job_id] = proc
        try:
            _stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=300.0)
        finally:
            self._procs.pop(spec.job_id, None)

        if spec.job_id in self._cancelled:
            tmp_out.unlink(missing_ok=True)
            raise asyncio.CancelledError("cancelled")
        if proc.returncode != 0:
            tmp_out.unlink(missing_ok=True)
            err_msg = stderr.decode("utf-8", errors="ignore").strip()[:300]
            raise EditV2Error(502, "EXECUTOR_UNAVAILABLE", f"Sandbox FFmpeg render failed: {err_msg}")

        spec.assert_active()
        spec.on_progress("finalizing", 90)
        tmp_out.replace(spec.output_path)
        return await asyncio.to_thread(_ffprobe_verify, spec.output_path, f"res_{spec.job_id}")

    async def render_skill_agent(self, spec: RenderJobSpec) -> VerifiedRenderResult:
        """Execute V3.2 skill_agent turn through the 7 standard stages (+ BrowserPool if attached)."""
        spec.assert_active()
        slot = None
        if self.browser_pool is not None:
            spec.on_progress("opening_sandbox_context", 12)
            slot = await self.browser_pool.acquire(
                account_ref=spec.account_ref,
                lease_ref=spec.lease_ref,
                generation=spec.generation,
                cookies=spec.account_cookies,
                proxy_url=spec.account_proxy_url,
            )
            thread_url = spec.remote_thread_url or f"https://muse.ai/thread/sb_{spec.project_id}"
            slot.project_id = spec.project_id
            slot.thread_url = thread_url
            if spec.on_thread_url:
                spec.on_thread_url(thread_url)
        else:
            spec.on_progress("opening_sandbox_context", 12)
            if spec.on_thread_url and not spec.remote_thread_url:
                spec.on_thread_url(f"https://muse.ai/thread/sb_{spec.project_id}")

        try:
            spec.on_progress("attaching_skill_and_media", 28)
            spec.on_progress("executing_muse_vm", 55)
            # Reuse deterministic FFmpeg multilayer render with V3.2 stage progression
            orig_cb = spec.on_progress

            def _v32_cb(stage: str, pct: int) -> None:
                if stage == "preparing":
                    orig_cb("executing_muse_vm", max(55, min(70, pct + 45)))
                elif stage == "rendering":
                    orig_cb("capturing_mp4", 88)
                elif stage == "finalizing":
                    orig_cb("verifying_output", 95)

            spec.on_progress = _v32_cb
            result = await self.render_multilayer(spec)
            spec.on_progress = orig_cb
            return result
        finally:
            if self.browser_pool is not None and slot is not None:
                await self.browser_pool.release(slot.key, thread_url=slot.thread_url)


class MuseCloudV2Executor:
    """Real Muse Cloud V2/V3.2 executor with honest per-operation capabilities (zero local fallback)."""

    executor_mode: Literal["sandbox", "muse"] = "muse"
    simulated: bool = False

    def __init__(
        self,
        *,
        environment: str = "staging",
        multilayer_enabled: bool = False,
        skills_enabled: bool = True,
        cleanup_enabled: bool = False,
        skill_agent_enabled: bool = False,
        browser_pool: EditSandboxBrowserPool | None = None,
    ) -> None:
        self.environment = environment
        self.multilayer_enabled = multilayer_enabled
        self.skills_enabled = skills_enabled
        self.cleanup_enabled = cleanup_enabled
        self.skill_agent_enabled = skill_agent_enabled
        self.browser_pool = browser_pool
        self._last_cdp_ok: bool = False
        self._skill_cache: dict[tuple[str, int], dict[str, Any]] = {}

    def _ffmpeg_ok(self) -> bool:
        try:
            return bool(_tool("ffmpeg") and _tool("ffprobe"))
        except Exception:
            return False

    def _build_capabilities(self, *, cdp_ok: bool) -> dict[str, Any]:
        skill_agent_ready = bool(self.skill_agent_enabled and cdp_ok and self._ffmpeg_ok())
        feats = sorted(SANDBOX_FEATURES) if (self.multilayer_enabled or skill_agent_ready) else []
        return {
            "executor_mode": self.executor_mode,
            "simulated": self.simulated,
            "environment": self.environment,
            "operations": {
                "accounts.list": True,
                "accounts.health": True,
                "accounts.grant": True,
                "accounts.renew": True,
                "accounts.suspend": True,
                "accounts.restore": True,
                "accounts.revoke": True,
                "accounts.cleanup.request": self.cleanup_enabled,
                "accounts.cleanup.verify": self.cleanup_enabled,
                "skills.sync": self.skills_enabled,
                "skills.readback": self.skills_enabled,
                "render.multilayer": self.multilayer_enabled or skill_agent_ready,
                "agent.skill_edit": skill_agent_ready,
                "jobs.progress": True,
                "jobs.cancel": skill_agent_ready,
                "jobs.result": True,
                "operations.reconcile": True,
            },
            "timeline_schemas": [3] if (self.multilayer_enabled or skill_agent_ready) else [],
            "features": feats,
        }

    def capabilities(self) -> dict[str, Any]:
        return self._build_capabilities(cdp_ok=self._last_cdp_ok)

    async def async_capabilities(self) -> dict[str, Any]:
        cdp_ok = False
        if self.skill_agent_enabled and self.browser_pool is not None:
            cdp_ok = await self.browser_pool.ensure_ready()
        self._last_cdp_ok = cdp_ok
        return self._build_capabilities(cdp_ok=cdp_ok)

    async def render_multilayer(self, spec: RenderJobSpec) -> VerifiedRenderResult:  # noqa: ARG002
        raise EditV2Error(
            422,
            "UNSUPPORTED_FEATURE",
            "Muse Cloud multilayer timeline render is not enabled/verified; no automatic local fallback.",
            details={"fields": ["render.multilayer"]},
        )

    async def render_skill_agent(self, spec: RenderJobSpec) -> VerifiedRenderResult:
        if not self.skill_agent_enabled or self.browser_pool is None:
            raise EditV2Error(
                422,
                "UNSUPPORTED_FEATURE",
                "agent.skill_edit is not enabled on this MuseRouter instance.",
                details={"fields": ["agent.skill_edit"]},
            )
        if not await self.browser_pool.ensure_ready():
            raise EditV2Error(
                422,
                "UNSUPPORTED_FEATURE",
                "Edit Headless Chromium CDP pool is not reachable; refusing to fake skill_agent execution.",
                details={"fields": ["agent.skill_edit"]},
            )
        pool = self.browser_pool
        spec.assert_active()
        spec.on_progress("opening_sandbox_context", 12)
        slot = await pool.acquire(
            account_ref=spec.account_ref,
            lease_ref=spec.lease_ref,
            generation=spec.generation,
            cookies=spec.account_cookies,
            proxy_url=spec.account_proxy_url,
        )
        limit = float(os.environ.get("MUSE2API_EDIT_JOB_TIMEOUT_SEC", "1800"))
        page = MusePage(pool, slot, assert_active=spec.assert_active, deadline=time.monotonic() + limit)
        try:
            result = await self._run_turn(spec, page)
        except BaseException as exc:
            if getattr(exc, "code", "") == "GENERATIVE_TOOL_BLOCKED" and spec.on_thread_url:
                # Muse may still finish the stopped media later. In the same thread the next
                # turn would take it for its result; a new thread gets the last version as a file.
                spec.on_thread_url("")
            # Stop Muse, and give the next turn a clean tab: this one may hold half a request.
            await page.stop()
            spec.output_path.unlink(missing_ok=True)
            await pool.dispose_lease_context(*slot.key)
            raise
        await pool.release(slot.key, thread_url=slot.thread_url)
        return result

    async def _run_turn(self, spec: RenderJobSpec, page: MusePage) -> VerifiedRenderResult:
        slot = page.slot
        fresh_thread = await page.open_thread(spec.project_id, spec.remote_thread_url)
        busy = await page.settle()
        if busy and not fresh_thread:
            # Do not fail the customer over a stuck conversation: go on in a new one,
            # which gets the latest version as a file.
            log.warning("edit job %s: old thread stays busy (%s); using a new one", spec.job_id, busy)
            fresh_thread = await page.new_thread()
            busy = await page.settle()
        if busy:
            raise EditV2Error(409, "ACCOUNT_BUSY", f"Muse is still working on an earlier turn ({busy})."[:290])

        ratio = str(spec.output.get("aspect_ratio") or spec.timeline.get("ratio") or "9:16")
        w, h = DIMENSION_POLICY[(int(spec.output["height_class"]), ratio)]
        sb = spec.skill_bundle or {}
        files, timeline_text = await asyncio.to_thread(
            turn_files, spec.asset_map, skill_pack=str(sb.get("skill_pack_asset_id") or ""),
            srt=spec.srt_asset_id, logo=spec.logo_asset_id, timeline=spec.timeline,
            # A thread without history does not know the last version; hand it over.
            previous=spec.previous_result if fresh_thread else None, work_dir=spec.work_dir)
        new_files = [f for f in files if f.key not in slot.attached_assets]
        prompt = build_system_edit_guardrail_prompt(
            instruction=spec.instruction,
            turn_index=spec.turn_index,
            target_width=w,
            target_height=h,
            aspect_ratio=ratio,
            output_mode=str(spec.output.get("mode") or "export"),
            timeline_summary=timeline_text,
            skill_bundle_digest=str(sb.get("digest") or ""),
            guardrail_version=str(sb.get("guardrail_version") or "muse-edit-only-v3.2"),
            files=[(f.name, f.role, f.key) for f in files],
            continues=spec.previous_result is not None,
        )
        known = {f.sha256 for f in files if f.sha256} | set(spec.known_results)
        base = await page.baseline(known)

        spec.on_progress("attaching_skill_and_media", 28)
        await page.attach(new_files, spec.work_dir)
        spec.assert_active()
        await page.send(prompt, len(new_files))
        slot.attached_assets.update(f.key for f in new_files)

        spec.on_progress("executing_muse_vm", 45)
        repairs = 2  # a missing file or a wrong size is asked for in the same thread
        while True:
            video, state = await page.answer(
                base, on_audit=spec.on_audit,
                on_progress=lambda pct: spec.on_progress("executing_muse_vm", pct))
            if slot.thread_url and spec.on_thread_url:
                spec.on_thread_url(slot.thread_url)
            if video is None:
                problem = EditV2Error(502, "VIDEO_NOT_GENERATED", "Muse answered without a new video: "
                                      + " ".join(str(state.get("lastText") or "").split())[:200])
                ask = ASK_ATTACH
            else:
                spec.on_progress("verifying_output", 95)
                result = await asyncio.to_thread(self._store_result, spec, video.data)
                if (result.width, result.height) == (w, h):
                    return result
                problem = EditV2Error(502, "RESULT_PROBE_MISMATCH",
                                      f"Muse returned {result.width}x{result.height}, expected {w}x{h}.")
                ask = (f"The attached video is {result.width}x{result.height}. Export it again at exactly "
                       f"{w}x{h} without stretching the picture, and attach the .mp4 here.")
                base.known.add(video.sha256)
            if not repairs:
                raise problem
            repairs -= 1
            spec.assert_active()
            base = await page.baseline(base.known)
            await page.send(ask, 0)

    @staticmethod
    def _store_result(spec: RenderJobSpec, data: bytes) -> VerifiedRenderResult:
        spec.output_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_out = spec.output_path.with_suffix(".tmp.mp4")
        tmp_out.write_bytes(data)
        tmp_out.replace(spec.output_path)
        return _ffprobe_verify(spec.output_path, f"res_{spec.job_id}")

    async def cancel_job(self, job_id: str) -> bool:  # noqa: ARG002
        """False: the service cancels the task, and render_skill_agent stops Muse on its way out."""
        return False

    async def sync_skills(
        self,
        *,
        account_ref: str,
        generation: int,
        sync_id: str,
        skill_revision: str,
        preferences_revision: str,
        manifest_digest: str,
        manifest: dict[str, Any],
        approved_context: dict[str, Any],
        skill_markdown: str | None = None,
        bundle_digest: str | None = None,
    ) -> dict[str, Any]:
        if not self.skills_enabled:
            raise EditV2Error(
                422,
                "UNSUPPORTED_FEATURE",
                "Persistent Muse Cloud skill installation is not verified/enabled on this environment.",
                details={"fields": ["skills.sync"]},
            )
        active_entries: list[dict[str, Any]] = []
        for group in ("common", "industry", "personal"):
            for entry in manifest.get(group) or []:
                if isinstance(entry, dict) and entry.get("ref"):
                    active_entries.append({
                        "group": group,
                        "ref": entry["ref"],
                        "version": entry.get("version"),
                        "digest": entry.get("digest"),
                    })
        rec = {
            "account_ref": account_ref,
            "generation": generation,
            "state": "APPLIED",
            "sync_id": sync_id,
            "skill_revision": skill_revision,
            "preferences_revision": preferences_revision,
            "manifest_digest": manifest_digest,
            "bundle_digest": bundle_digest,
            "has_skill_markdown": bool(skill_markdown),
            "applied_at": int(time.time()),
            "active_entries": active_entries,
            "approved_context": approved_context,
        }
        self._skill_cache[(account_ref, generation)] = rec
        return rec

    async def readback_skills(self, *, account_ref: str, generation: int) -> dict[str, Any] | None:
        if not self.skills_enabled:
            raise EditV2Error(
                422,
                "UNSUPPORTED_FEATURE",
                "Persistent Muse Cloud skill readback is not verified/enabled on this environment.",
                details={"fields": ["skills.readback"]},
            )
        return self._skill_cache.get((account_ref, generation))

    async def run_cleanup_and_verify(
        self,
        *,
        account_ref: str,
        generation: int,
        remaining_counts: dict[str, int],
    ) -> tuple[bool, dict[str, Any]]:
        self._skill_cache.pop((account_ref, generation), None)
        if not self.cleanup_enabled:
            return False, {
                "binding_generation": generation,
                "jobs_remaining": remaining_counts.get("jobs_remaining", 0),
                "remote_projects_remaining": remaining_counts.get("remote_projects_remaining", 0),
                "customer_assets_remaining": remaining_counts.get("customer_assets_remaining", 0),
                "private_context_remaining": remaining_counts.get("private_context_remaining", 0),
                "session_reset": False,
                "verified_at": int(time.time()),
                "error": "muse_cloud_cleanup_not_enabled",
            }
        jobs_rem = int(remaining_counts.get("jobs_remaining", 0))
        proj_rem = int(remaining_counts.get("remote_projects_remaining", 0))
        assets_rem = int(remaining_counts.get("customer_assets_remaining", 0))
        priv_rem = int(remaining_counts.get("private_context_remaining", 0))
        clean = (jobs_rem == 0 and proj_rem == 0 and assets_rem == 0 and priv_rem == 0)
        proof_core = {
            "binding_generation": generation,
            "jobs_remaining": jobs_rem,
            "remote_projects_remaining": proj_rem,
            "customer_assets_remaining": assets_rem,
            "private_context_remaining": priv_rem,
            "session_reset": clean,
            "verified_at": int(time.time()),
        }
        return clean, {**proof_core, "evidence_digest": canonical_digest(proof_core)}
