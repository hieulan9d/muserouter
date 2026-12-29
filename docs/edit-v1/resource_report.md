# Muse Edit V1 — R4 Hardware & Local Vietnamese ASR Resource Report

- **Measured on**: Staging host (`d:\muserouter_edit_v1_staging`)
- **Python runtime**: `d:\muserouter\.venv\Scripts\python.exe`
- **Local media binaries**: `d:\muserouter\bin\ffmpeg.exe` (`9.0.2`), `d:\muserouter\bin\ffprobe.exe` (`8.1.1`)

## 1. Host Hardware Measurements

| Resource | Measured Value | Notes |
|---|---|---|
| **CPU** | 12th Gen Intel(R) Core(TM) i5-12400 | 6 physical cores / 12 logical processors @ 2.50 GHz |
| **GPU** | NVIDIA GeForce RTX 2060 | **12,288 MiB** total VRAM, **11,423 MiB** free VRAM, Driver `595.79` |
| **CUDA (`ctranslate2`)** | `1` CUDA device detected (host missing `cublas64_12.dll`) | Runtime auto-detects missing `cublas64_12.dll` and falls back cleanly to **CPU `int8`** (`i5-12400`, verified live offline) |
| **System RAM** | 16,512,432 KB (~15.75 GiB) | ~8,000,556 KB (~7.63 GiB) free at measurement time |
| **Disk (`D:\`)** | 101.74 GB used / **136.72 GB free** | Sufficient for staging DB, temp WAV extraction, and bounded artifact streams |
| **OS** | Microsoft Windows 10 Pro | — |

## 2. Installed ASR Packages & Cached Local Models (Zero Auto-Download)

| Component | Status | Detail |
|---|---|---|
| `faster_whisper` | **Installed** | Available in `d:\muserouter\.venv` |
| `ctranslate2` | **Installed** | `cuda_devices = 1` |
| `onnxruntime` | **Installed** | Available in `d:\muserouter\.venv` |
| `openai-whisper` (`whisper`) | Not installed | Not required when `faster-whisper` is used |
| `torch` | Not installed | Not required for `faster-whisper` / `ctranslate2` |
| Local HF Cache (`~/.cache/huggingface/hub`) | **Present** | Pre-cached models: `models--Systran--faster-whisper-small`, `models--Systran--faster-whisper-base`, `models--Systran--faster-whisper-tiny` |

## 3. R4 Readiness Decision (`asr_vi`)

- **Decision**: **READY (Local Offline `faster-whisper` `small` with `local_files_only=True`)**, disabled by default until explicitly enabled or verified in staging (`MUSE2API_EDIT_ASR_ENABLED=1` or auto-detected when `faster-whisper` + cached local model exist).
- **Hard Guardrails Implemented in `src/muse2api/edit_v1/asr.py`**:
  1. **Zero external ASR calls**: Never calls Microsoft or any third-party cloud transcription API.
  2. **Zero auto-download of large models**: Always loads with `local_files_only=True`; if the requested model is not already cached locally, returns `ASR_UNAVAILABLE` gracefully without blocking basic video editing.
  3. **Concurrency = 1**: Enforced via `asyncio.Semaphore(1)` with immediate backpressure (`ASR_UNAVAILABLE` when busy or wait timeout exceeded).
  4. **Pipeline**: Local `ffmpeg` extracts 16 kHz mono WAV into an isolated temporary directory -> `faster-whisper` (`language="vi"`) -> `normalize_vietnamese_srt()` (UTF-8 NFC Vietnamese diacritics, monotonic millisecond timestamps, max 2 lines / max 42 chars per line) -> automatic temp directory cleanup in `finally`.
  5. **Independent of basic editing**: If `asr_vi.enabled` is `false` (or worker busy/unavailable), `/v1/edit/capabilities` reports `asr_vi.enabled = false` with reason, and non-ASR edit operations (`trim`, `concat`, `overlay`, `subtitle` with pre-supplied `.srt`, `export`, etc.) remain unaffected.
