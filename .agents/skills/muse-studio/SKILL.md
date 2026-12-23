---
name: muse-studio
description: Operate Muse Studio (customized Infinite Canvas UI on port 18620 backed by MuseRouter on port 18610) via MCP to create and manage local media projects, import reference images, generate Muse AI images and videos (<=10s), chat with Muse AI, and orchestrate the realtime Infinite Canvas. Activate whenever the user asks to generate Muse AI images/videos, build storyboards, keep character/scene consistency with references, or arrange assets on the Muse Studio canvas.
---

# Muse Studio — AI Agent Skill

Use this skill whenever operating **Muse Studio** — the full customized **Infinite Canvas** (`basketikun/infinite-canvas`, MIT) creative workbench running on port **`18620`** and powered strictly by **Muse AI** via **MuseRouter** (`127.0.0.1:18610`).

---

## 1. Architecture & Endpoints

```text
AI Agent (MCP Client)
  ├── Built-in Infinite Canvas MCP:
  │     • Stdio: node d:\muserouter\studio\infinite_canvas\apps\cli\dist\index.js mcp
  │     • HTTP:  http://127.0.0.1:18620/mcp
  └── Muse Studio Server (Infinite Canvas CLI, 127.0.0.1:18620)
        ├── UI:        http://127.0.0.1:18620
        ├── Health:    http://127.0.0.1:18620/health  (200 {"ok":true,...})
        ├── Data Dir:  d:\muserouter\studio\projects (--data-dir)
        └── Upstream:  MuseRouter Gateway (http://127.0.0.1:18610/v1, key: sk-muse2api-local-secret)
```

- Start MuseRouter (18610): `d:\muserouter\start_all.bat`
- Start Muse Studio (18620): double-click `d:\muserouter\musestudio.exe` or run `d:\muserouter\start_studio.bat`
- Direct CLI command:
  ```powershell
  node d:\muserouter\studio\infinite_canvas\apps\cli\dist\index.js serve --port 18620 --data-dir d:\muserouter\studio\projects
  ```

---

## 2. Strict Hard Constraints (Muse AI Only)

Violating any of these rules is blocked at both UI and `model-runtime` (`muse-image` / `muse-video` call scripts & `executeModel()` guard):

1. **Models — Muse AI ONLY**:
   - Image generation: **`muse-image`** ONLY.
   - Video generation: **`muse-video`** ONLY.
   - Chat / Canvas Assistant: **`muse-chat`** ONLY.
   - Never pass third-party models (`dall-e-3`, `gpt-4o`, `sora-2`, `claude-*`, etc.).
2. **Image Resolutions — ONLY 3 Allowed**:
   - **`9:16`** ↔ `1152x2016` (vertical / Reels / Shorts)
   - **`16:9`** ↔ `1536x864` (widescreen / cinematic)
   - **`1:1`** ↔ `1024x1024` (square)
   - Any other size/ratio (`4:3`, `512x512`, `1920x1080`, etc.) is rejected.
   - Upstream behavior: `muse-image` normalizes to `9:16` / `16:9` / `1:1` and calls `POST /v1/images/generations` (0 refs) or multipart `POST /v1/images/edits` with `image[]` (1+ refs).
3. **Video Constraints**:
   - **Duration**: strictly **`1` to `10` seconds** (`1 <= duration <= 10`, default `5s`, max **10s**). Never request `duration > 10` or `<= 0`.
   - **Aspect Ratio (`size`)**: strictly **`16:9`**, **`9:16`**, or **`1:1`**.
   - Upstream behavior: `muse-video` sends JSON `POST /v1/videos` with `{model: "muse-video", prompt, size, duration, image?: "data:image/...;base64,..."}` (first attached reference image) and polls `GET /v1/videos/{id}`.

---

## 3. MCP Configuration

### Infinite Canvas Built-in MCP (Primary)
- **Stdio**:
  ```json
  {
    "mcpServers": {
      "muse-studio": {
        "command": "node",
        "args": [
          "d:\\muserouter\\studio\\infinite_canvas\\apps\\cli\\dist\\index.js",
          "mcp"
        ]
      }
    }
  }
  ```
- **HTTP**: `http://127.0.0.1:18620/mcp`

*(Optional legacy Python MCP bridge: `d:\muserouter\.venv\Scripts\python.exe d:\muserouter\studio\mcp_server.py` when running `python -m studio.run_studio`.)*

---

## 4. Standard Workflow Order

1. **Preflight Check**: Verify `http://127.0.0.1:18620/health` returns `200 {"ok":true,...}` and `muserouter` is listening on `127.0.0.1:18610`.
   - If unreachable, instruct the user to launch `musestudio.exe` (18620) and/or `start_all.bat` (18610).
2. **Select or Create Workspace / Project** in Infinite Canvas (persisted under `d:\muserouter\studio\projects`).
3. **Add Reference Images** (upload or place on canvas) when character/style/scene consistency is needed.
4. **Generate Media**:
   - Image: `muse-image`, size in `{9:16 (1152x2016), 16:9 (1536x864), 1:1 (1024x1024)}`, attach reference node(s) for I2I consistency.
   - Video: `muse-video`, `duration` in `1..10`, size in `{16:9, 9:16, 1:1}`, attach 1st-frame reference/image node for I2V.
   - Chat: `muse-chat` for prompt engineering & multimodal analysis.
5. **Arrange Canvas**: Place prompt/script notes, align generated media nodes cleanly without overlap, and connect source → output edges so the open Infinite Canvas UI updates live.
6. **Export Media to PC (`export_media`)**: Use the built-in `export_media` MCP tool (works via both HTTP `/mcp` and stdio, even without an open browser tab) to save any generated `.mp4` video or `.png`/`.jpg`/`.webp` image directly to a clean local path on the computer.

---

## 5. Exporting Media to Local Disk (`export_media`)

- **MCP Tool**: `export_media` (also available over HTTP at `POST http://127.0.0.1:18620/api/export-media`)
- **Parameters**:
  - `outputPath` (`string`, **required**): Destination file path or directory on PC (e.g. `D:\exports\scene1.mp4` or `D:\exports\`). Parent directories are created automatically; if a directory is given, filename defaults to `<nodeId || key>.<ext>`; if no extension is given, `.<ext>` is auto-appended from `mimeType`.
  - `nodeId` (`string`, optional): Canvas video or image node ID.
  - `key` (`string`, optional): Direct `storageKey` (provide at least one of `nodeId` or `key`).
  - `collection` (`"auto" | "media" | "images"`, default `"auto"`): Asset collection to search.
  - `projectId` (`string`, optional): Project ID containing `nodeId` (scans all saved projects if omitted).
  - `overwrite` (`boolean`, default `true`): Overwrite if destination file already exists.
- **Returns**: `{ ok: true, outputPath, bytes, mimeType, collection, key, nodeId }`.

---

## 6. Filmmaking Skills, SFX/BGM/Fonts, HyperFrames (`hf_*`), FFmpeg & Video QC Gate

Muse Studio ships with standalone `d:\muserouter\bin\ffmpeg.exe` & `d:\muserouter\bin\ffprobe.exe`, local **`hyperframes@0.10.29`** (`d:\muserouter\studio\hyperframes_runtime\`), **6 built-in filmmaking skills** in `d:\muserouter\studio\skills\`, `BeVietnamPro` Vietnamese cinema fonts (`studio\assets\fonts\BeVietnamPro-Bold.ttf` & `BeVietnamPro-SemiBold.ttf`), and a royalty-free audio pack (`13 SFX` + `7 BGM` in `studio\assets\sfx\` & `bgm\`, indexed by `audio_manifest.json`):

- **`skills_list`** (`GET /api/skills`): Lists available filmmaking skill folders (`phim-dien-anh`, `phim-hoat-hinh`, `tvc-san-pham`, `phim-ngan-tiktok`, `hyperframes-editor`, `nam-drama-muse-v51`, plus any user-added folders).
- **`skill_read({ id })`** (`GET /api/skills/:id`): Reads the top-level `SKILL.md` (and `subModules` list for multi-module kits like `nam-drama-muse-v51`).
- **`skill_read_file({ id, path })`** (`GET /api/skills/:id/file?path=...`): Progressive-disclosure reader for detailed sub-modules inside a skill folder (e.g., `01_Skills_Va_Dac_Vu/...` in `nam-drama-muse-v51`).
- **`sfx_list`** (`GET /api/audio-library`): Lists all available `sfx` (13 MP3s incl. V51 drama foley/impacts) and `bgm` (7 MP3s incl. `dram_quiet_tension.mp3`, `dram_thrill.mp3`, `piano_warm_family.mp3`) with Vietnamese descriptions & suggested uses.
- **HyperFrames HTML/GSAP Post-Production (`hf_*`, preferred for rich animated titles/captions with `BeVietnamPro` & frame-accurate editing)**:
  - `hf_compose` (`POST /api/hyperframes/compose`): Generates a contract-valid HyperFrames project (`index.html` + local assets + `BeVietnamPro` `@font-face`), runs `check --json`, and optionally renders `.mp4` (`quality`: `"draft"|"looks"|"delivery"`).
  - `hf_list_projects` (`GET /api/hyperframes/projects`): Lists HyperFrames projects in `projects/hyperframes/`.
  - `hf_read_file` / `hf_write_file`: Read/edit `.html`/`.css`/`.js`/`.json` inside a HyperFrames project for frame-accurate tweaks.
  - `hf_cli`: Run allowlisted HyperFrames CLI commands (`check`, `lint`, `timeline`, `info`, `compositions`, `snapshot`, `catalog`, `add`, `beats`, `normalize-audio`, `audio`, `docs`).
  - `hf_preview`: Launch/reuse HyperFrames Studio live preview server and return `previewUrl`.
  - `hf_render`: Render `.mp4` from an edited HyperFrames project (`quality`, optional `outputPath`), importing into `FsStorage` `media`.
- **`movie_render`** (`POST /api/movie/render`): Direct FFmpeg fast movie renderer (`xfade` transitions, `.ass` Vietnamese captions/titles, looped `bgm`, timed `sfx`), great as a lightweight/quick fallback.
- **`video_qc_inspect`** (`POST /api/qc/inspect`): Runs the independent V51 QC Gate (`video_qc_gate.py` with `ffprobe.exe` & `faster-whisper`) on a rendered video (`nodeId` or `key`, optional `hookEndSec` / `cuts`), generating 4 QC contact sheets (`QC_SPEAKER_LIPSYNC_STRIP.jpg`, `QC_TRANSITION_PAIRS.jpg`, etc.) and `.qc_audit.json`.

---

## 7. Common Pitfalls

- **Invalid image size**: Never pass `4:3`, `1920x1080`, or `512x512`. Always use `9:16` (`1152x2016`), `16:9` (`1536x864`), or `1:1` (`1024x1024`).
- **Video duration > 10s**: Always clamp `duration` to `1..10` (recommended: `5`, `8`, or `10`).
- **Non-Muse models**: Never specify non-Muse models; `executeModel()` and `normalizeChannelModels()` strictly enforce `muse-image`, `muse-video`, `muse-chat`.
- **Unreachable servers**: If port `18620` is down, run `musestudio.exe` or `start_studio.bat`; if port `18610` is down, run `start_all.bat`.

For step-by-step recipes and troubleshooting, see [`AI_GUIDE.md`](AI_GUIDE.md).
