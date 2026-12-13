import { execFile, spawn, type ChildProcess } from "node:child_process";
import { randomUUID } from "node:crypto";
import { createReadStream, existsSync } from "node:fs";
import { copyFile, mkdir, readdir, readFile, stat, writeFile } from "node:fs/promises";
import net from "node:net";
import path from "node:path";
import { fileURLToPath } from "node:url";
import type { Express } from "express";
import { z } from "zod";
import type { CanvasDocument, CanvasNodeData } from "@infinite-canvas/shared/canvas/schema/canvas";
import type { FsStorage } from "../storage/fs-storage.js";
import { resolveAssetsDir } from "./audio-library.js";
import { resolveFfmpegPath } from "./movie-render.js";

const HERE = path.dirname(fileURLToPath(import.meta.url));

const HF_TRANSITIONS = ["cut", "fade", "zoom", "slide", "wipe", "flash"] as const;
const HF_TEXT_ANIMS = ["blur-in", "slide-up", "pop", "fade"] as const;
const HF_QUALITIES = ["draft", "looks", "delivery"] as const;
const HF_ALLOWED_CLI_SUBCOMMANDS = new Set([
    "lint",
    "check",
    "timeline",
    "info",
    "compositions",
    "snapshot",
    "catalog",
    "add",
    "beats",
    "normalize-audio",
    "audio",
    "docs",
]);
const HF_WRITABLE_EXTS = new Set([".html", ".css", ".js", ".json"]);

const TARGET_DIMENSIONS: Record<"16:9" | "9:16" | "1:1", { width: number; height: number }> = {
    "16:9": { width: 1280, height: 720 },
    "9:16": { width: 720, height: 1280 },
    "1:1": { width: 1024, height: 1024 },
};

// ---- Zod Schemas ----

export const hfClipSchema = z.object({
    nodeId: z.string().min(1).optional().describe("Canvas video node ID to include."),
    key: z.string().min(1).optional().describe("FsStorage media key (e.g. 'video:...') or '/api/storage/media/...' URL."),
    trimStart: z.number().min(0).optional().default(0).describe("Start trim offset in seconds (default 0)."),
    duration: z.number().min(0.3).optional().describe("Optional explicit clip duration in seconds (defaults to probed clip duration minus trimStart)."),
    transition: z.enum(HF_TRANSITIONS).optional().default("fade").describe("Transition style: cut, fade, zoom, slide, wipe, flash."),
    caption: z.string().optional().describe("Vietnamese subtitle shown during this clip."),
    volume: z.number().min(0).max(2).optional().default(1.0).describe("Clip audio volume (0..2, default 1.0)."),
});

export const hfTextSchema = z.object({
    id: z.string().min(1).optional().describe("Optional element ID for this text overlay."),
    text: z.string().min(1).describe("Text content (Vietnamese UTF-8 supported)."),
    start: z.number().min(0).describe("Start time in seconds."),
    duration: z.number().min(0.2).describe("Duration in seconds."),
    position: z.enum(["top", "center", "bottom"]).optional().default("center").describe("Vertical position: top, center, bottom."),
    animation: z.enum(HF_TEXT_ANIMS).optional().default("blur-in").describe("Animation style: blur-in, slide-up, pop, fade."),
    color: z.string().optional().default("#FFFFFF").describe("Text CSS color (default #FFFFFF)."),
    bgBox: z.boolean().optional().default(false).describe("Whether to render a translucent dark backdrop behind the text."),
});

export const hfBgmSchema = z.union([
    z.string().min(1),
    z.object({
        file: z.string().min(1).describe("BGM filename from studio/assets/bgm/ or absolute path."),
        volume: z.number().min(0).max(2).optional().default(0.25).describe("BGM volume (default 0.25)."),
        fadeIn: z.number().min(0).max(10).optional().default(0.5).describe("Fade-in duration in seconds (default 0.5)."),
        fadeOut: z.number().min(0).max(10).optional().default(2.0).describe("Fade-out duration in seconds (default 2.0)."),
    }),
]);

export const hfSfxSchema = z.object({
    file: z.string().min(1).describe("SFX filename from studio/assets/sfx/ or absolute path."),
    at: z.number().min(0).describe("Timestamp in seconds to trigger this SFX."),
    volume: z.number().min(0).max(2).optional().default(0.85).describe("SFX volume (default 0.85)."),
});

export const hfComposeInputSchema = z.object({
    hfProjectId: z.string().min(1).optional().describe("Optional HyperFrames project ID ([a-zA-Z0-9_-]+). Auto-generated if omitted."),
    title: z.string().optional().default("Bộ phim Muse AI").describe("Movie title."),
    aspectRatio: z.enum(["16:9", "9:16", "1:1"]).optional().default("16:9").describe("Target aspect ratio: 16:9, 9:16, or 1:1."),
    projectId: z.string().min(1).optional().describe("Optional canvas project ID to resolve clip nodeIds."),
    clips: z.array(hfClipSchema).min(1).describe("Ordered list of video clips."),
    texts: z.array(hfTextSchema).optional().default([]).describe("Optional animated Vietnamese title/text overlays."),
    bgm: hfBgmSchema.optional().describe("Optional background music track."),
    sfx: z.array(hfSfxSchema).optional().default([]).describe("Optional timed sound effects."),
    autoRender: z.boolean().optional().default(true).describe("Whether to render final.mp4 immediately after compose & check (default true)."),
    quality: z.enum(HF_QUALITIES).optional().default("looks").describe("Render quality: draft, looks (default), or delivery."),
    outputPath: z.string().min(1).optional().describe("Optional absolute local file path on PC to also copy the rendered .mp4."),
});

export const hfProjectIdSchema = z.object({
    hfProjectId: z.string().regex(/^[a-zA-Z0-9_-]{1,100}$/, "Invalid hfProjectId"),
});

export const hfReadFileInputSchema = z.object({
    hfProjectId: z.string().min(1).describe("HyperFrames project ID."),
    path: z.string().min(1).optional().default("index.html").describe("Relative file path inside the HyperFrames project (default 'index.html')."),
});

export const hfWriteFileInputSchema = z.object({
    hfProjectId: z.string().min(1).describe("HyperFrames project ID."),
    path: z.string().min(1).describe("Relative file path (.html, .css, .js, .json) inside the HyperFrames project."),
    content: z.string().describe("Full UTF-8 file contents to write."),
});

export const hfCliInputSchema = z.object({
    hfProjectId: z.string().min(1).describe("HyperFrames project ID."),
    args: z.array(z.string().min(1)).min(1).describe("HyperFrames CLI args, e.g. ['check', '--json'] or ['timeline', '--json']."),
});

export const hfPreviewInputSchema = z.object({
    hfProjectId: z.string().min(1).describe("HyperFrames project ID."),
});

export const hfRenderInputSchema = z.object({
    hfProjectId: z.string().min(1).describe("HyperFrames project ID."),
    quality: z.enum(HF_QUALITIES).optional().default("looks").describe("Render quality: draft, looks (default), or delivery."),
    outputPath: z.string().min(1).optional().describe("Optional absolute local file path on PC to also copy the rendered .mp4."),
});

// ---- Path & Environment Helpers ----

export function resolveHyperframesBin(storageDirectory?: string): string {
    const envBin = process.env.MUSE_HYPERFRAMES_BIN?.trim();
    if (envBin && existsSync(envBin)) return envBin;

    const candidates: string[] = [];
    if (storageDirectory) {
        candidates.push(path.resolve(storageDirectory, "..", "hyperframes_runtime", "node_modules", "hyperframes", "bin", "hyperframes.mjs"));
    }
    candidates.push(path.resolve(HERE, "../../../../../hyperframes_runtime/node_modules/hyperframes/bin/hyperframes.mjs"));
    candidates.push(path.resolve(process.cwd(), "studio", "hyperframes_runtime", "node_modules", "hyperframes", "bin", "hyperframes.mjs"));

    for (const candidate of candidates) {
        if (existsSync(candidate)) return candidate;
    }
    return path.resolve(HERE, "../../../../../hyperframes_runtime/node_modules/hyperframes/bin/hyperframes.mjs");
}

function buildHyperframesEnv(storageDirectory?: string): NodeJS.ProcessEnv {
    const ffmpegBin = resolveFfmpegPath(storageDirectory);
    const ffmpegDir = path.isAbsolute(ffmpegBin) ? path.dirname(ffmpegBin) : path.resolve(HERE, "../../../../../../bin");
    const existingPath = process.env.PATH || process.env.Path || "";
    const nextPath = existingPath ? `${ffmpegDir}${path.delimiter}${existingPath}` : ffmpegDir;
    return {
        ...process.env,
        PATH: nextPath,
        Path: nextPath,
        CI: "1",
    };
}

function assertValidProjectId(hfProjectId: string): string {
    const clean = hfProjectId.trim();
    if (!/^[a-zA-Z0-9_-]{1,100}$/.test(clean)) {
        throw new Error(`Invalid hfProjectId '${hfProjectId}'. Only letters, numbers, '-' and '_' are allowed.`);
    }
    return clean;
}

function hyperframesRootDir(storage: FsStorage): string {
    return path.join(storage.directory, "hyperframes");
}

function projectDirFor(storage: FsStorage, hfProjectId: string): string {
    const safeId = assertValidProjectId(hfProjectId);
    const root = path.resolve(hyperframesRootDir(storage));
    const dir = path.resolve(root, safeId);
    if (!dir.startsWith(root + path.sep)) {
        throw new Error("Invalid HyperFrames project path.");
    }
    return dir;
}

function resolveSafeProjectFile(projDir: string, relPath: string): string {
    const clean = relPath.trim().replace(/\\/g, "/");
    if (!clean || clean.startsWith("/") || clean.includes("..") || clean.includes("\0") || /^[a-zA-Z]:/.test(clean)) {
        throw new Error(`Invalid relative project file path '${relPath}'.`);
    }
    const base = path.resolve(projDir);
    const target = path.resolve(base, clean);
    if (!target.startsWith(base + path.sep)) {
        throw new Error(`Path escapes project directory: '${relPath}'.`);
    }
    return target;
}

function runExecFile(
    cmd: string,
    args: string[],
    options: { cwd: string; env: NodeJS.ProcessEnv; signal?: AbortSignal; allowNonZero?: boolean; timeoutMs?: number },
): Promise<{ code: number; stdout: string; stderr: string }> {
    return new Promise((resolve, reject) => {
        execFile(
            cmd,
            args,
            {
                cwd: options.cwd,
                env: options.env,
                signal: options.signal,
                timeout: options.timeoutMs ?? 10 * 60 * 1000,
                maxBuffer: 25 * 1024 * 1024,
                windowsHide: true,
            },
            (error, stdout, stderr) => {
                if (error) {
                    const exitCode = typeof (error as { code?: unknown }).code === "number" ? (error as { code: number }).code : 1;
                    if (options.allowNonZero) {
                        return resolve({ code: exitCode, stdout: String(stdout ?? ""), stderr: String(stderr ?? "") });
                    }
                    const tail = String(stderr || stdout || error.message).trim().split(/\r?\n/).slice(-15).join("\n");
                    return reject(new Error(`HyperFrames CLI failed (exit ${exitCode}): ${tail}`));
                }
                resolve({ code: 0, stdout: String(stdout ?? ""), stderr: String(stderr ?? "") });
            },
        );
    });
}

async function probeMediaWithFfmpeg(ffmpegBin: string, filePath: string, signal?: AbortSignal): Promise<{ duration: number; hasAudio: boolean }> {
    const { stderr } = await runExecFile(ffmpegBin, ["-hide_banner", "-i", filePath], {
        cwd: path.dirname(filePath),
        env: process.env,
        signal,
        allowNonZero: true,
        timeoutMs: 30_000,
    });
    const durMatch = stderr.match(/Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)/i);
    let duration = 5.0;
    if (durMatch) {
        const parsed = Number(durMatch[1]) * 3600 + Number(durMatch[2]) * 60 + Number(durMatch[3]);
        if (Number.isFinite(parsed) && parsed > 0) duration = parsed;
    }
    const hasAudio = /Stream #\d+:\d+(?:\([^)]*\))?:\s*Audio:/i.test(stderr);
    return { duration, hasAudio };
}

function normalizeMediaKey(raw: string): string {
    const trimmed = raw.trim();
    const apiMatch = trimmed.match(/\/api\/(?:storage|assets)\/(?:media|images)\/([^/?#]+)/i);
    if (apiMatch) return decodeURIComponent(apiMatch[1]);
    const storageProto = trimmed.match(/^storage:(?:media|images):(.+)$/i);
    if (storageProto) return storageProto[1];
    const assetProto = trimmed.match(/^asset:\/\/(?:media|images)\/(.+)$/i);
    if (assetProto) return decodeURIComponent(assetProto[1]);
    return trimmed;
}

function extractMediaKeysFromNode(node: CanvasNodeData): string[] {
    const keys: string[] = [];
    const push = (val: unknown) => {
        if (typeof val !== "string" || !val.trim()) return;
        const norm = normalizeMediaKey(val);
        if (norm && !keys.includes(norm)) keys.push(norm);
    };
    const meta = (node.metadata ?? {}) as Record<string, unknown>;
    push(meta.storageKey);
    push(meta.videoId);
    push(meta.mediaId);
    push(meta.assetId);
    push(meta.content);
    push(meta.url);
    push(meta.src);
    return keys;
}

function matchNodeById(nodes: CanvasNodeData[] | undefined, nodeId: string): CanvasNodeData | undefined {
    if (!nodes?.length) return undefined;
    const exact = nodes.find((n) => n.id === nodeId);
    if (exact) return exact;
    const stripped = nodeId.replace(/_/g, "");
    return nodes.find((n) => n.id.replace(/_/g, "") === stripped);
}

async function findNode(storage: FsStorage, nodeId: string, projectId?: string): Promise<CanvasNodeData | null> {
    if (projectId) {
        const rec = await storage.read<CanvasDocument>("projects", projectId);
        const found = matchNodeById(rec?.value?.nodes, nodeId);
        if (found) return found;
    }
    const projects = await storage.list("projects");
    for (const rec of projects) {
        const doc = rec?.value as CanvasDocument | null;
        const found = matchNodeById(doc?.nodes, nodeId);
        if (found) return found;
    }
    return null;
}

async function resolveClipFile(storage: FsStorage, clip: { nodeId?: string; key?: string }, projectId?: string): Promise<string> {
    const candidateKeys: string[] = [];
    if (clip.key) {
        if (path.isAbsolute(clip.key) && existsSync(clip.key)) return clip.key;
        candidateKeys.push(normalizeMediaKey(clip.key));
    }
    if (clip.nodeId) {
        const node = await findNode(storage, clip.nodeId, projectId);
        if (!node && candidateKeys.length === 0) {
            throw new Error(`Clip nodeId '${clip.nodeId}' not found in canvas projects.`);
        }
        if (node) {
            for (const k of extractMediaKeysFromNode(node)) {
                if (!candidateKeys.includes(k)) candidateKeys.push(k);
            }
        }
    }
    if (candidateKeys.length === 0) {
        throw new Error("Each clip must provide either 'nodeId' or 'key'.");
    }
    for (const key of candidateKeys) {
        const asset = await storage.resolveAssetFile("media", key);
        if (asset) return asset.filePath;
    }
    throw new Error(`Video media file not found in FsStorage (nodeId=${clip.nodeId ?? ""}, key=${clip.key ?? ""}).`);
}

function resolveAudioAssetPath(file: string, primaryKind: "bgm" | "sfx", storageDirectory: string): string {
    const trimmed = file.trim();
    if (path.isAbsolute(trimmed) && existsSync(trimmed)) return trimmed;
    if (trimmed.includes("..") || trimmed.includes("\0")) {
        throw new Error(`Invalid audio filename '${trimmed}'.`);
    }
    const assetsDir = resolveAssetsDir(storageDirectory);
    const secondaryKind = primaryKind === "bgm" ? "sfx" : "bgm";
    const candidates = [
        path.join(assetsDir, primaryKind, path.basename(trimmed)),
        path.join(assetsDir, secondaryKind, path.basename(trimmed)),
    ];
    for (const candidate of candidates) {
        if (existsSync(candidate)) return candidate;
    }
    throw new Error(`Audio file '${trimmed}' not found in ${path.join(assetsDir, primaryKind)}.`);
}

function escapeHtml(text: string): string {
    return text
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;")
        .replace(/'/g, "&#39;");
}

function parseJsonStdout(stdout: string): unknown {
    const trimmed = stdout.trim();
    if (!trimmed) return null;
    try {
        return JSON.parse(trimmed);
    } catch {
        const start = trimmed.indexOf("{");
        const end = trimmed.lastIndexOf("}");
        if (start >= 0 && end > start) {
            try {
                return JSON.parse(trimmed.slice(start, end + 1));
            } catch {
                return { raw: trimmed };
            }
        }
        return { raw: trimmed };
    }
}

async function copyVietnameseFonts(
    projDir: string,
    storageDirectory?: string,
): Promise<{ regularFile: string | null; boldFile: string | null }> {
    const fontsDir = path.join(projDir, "assets", "fonts");
    await mkdir(fontsDir, { recursive: true });
    let regularFile: string | null = null;
    let boldFile: string | null = null;

    // Prefer BeVietnamPro cinema fonts bundled in studio/assets/fonts/
    const assetsFontsDir = path.join(resolveAssetsDir(storageDirectory), "fonts");
    const beSemi = path.join(assetsFontsDir, "BeVietnamPro-SemiBold.ttf");
    const beBold = path.join(assetsFontsDir, "BeVietnamPro-Bold.ttf");
    if (existsSync(beSemi)) {
        await copyFile(beSemi, path.join(fontsDir, "BeVietnamPro-SemiBold.ttf"));
        regularFile = "assets/fonts/BeVietnamPro-SemiBold.ttf";
    }
    if (existsSync(beBold)) {
        await copyFile(beBold, path.join(fontsDir, "BeVietnamPro-Bold.ttf"));
        boldFile = "assets/fonts/BeVietnamPro-Bold.ttf";
    }

    // Fallback to Windows Segoe UI if BeVietnamPro is unavailable
    const winFonts = process.platform === "win32" ? path.join(process.env.WINDIR || "C:\\Windows", "Fonts") : "";
    if (winFonts) {
        if (!regularFile) {
            const regSrc = path.join(winFonts, "segoeui.ttf");
            if (existsSync(regSrc)) {
                await copyFile(regSrc, path.join(fontsDir, "segoeui.ttf"));
                regularFile = "assets/fonts/segoeui.ttf";
            }
        }
        if (!boldFile) {
            const boldSrc = path.join(winFonts, "segoeuib.ttf");
            if (existsSync(boldSrc)) {
                await copyFile(boldSrc, path.join(fontsDir, "segoeuib.ttf"));
                boldFile = "assets/fonts/segoeuib.ttf";
            }
        }
    }
    return { regularFile, boldFile };
}

type PreparedClip = {
    index: number;
    relSrc: string;
    start: number;
    duration: number;
    trimStart: number;
    hasAudio: boolean;
    volume: number;
    transition: (typeof HF_TRANSITIONS)[number];
    caption?: string;
};

type PreparedText = {
    id: string;
    varKey: string;
    text: string;
    start: number;
    duration: number;
    position: "top" | "center" | "bottom";
    animation: (typeof HF_TEXT_ANIMS)[number];
    color: string;
    bgBox: boolean;
};

type PreparedBgm = {
    relSrc: string;
    volume: number;
    fadeIn: number;
    fadeOut: number;
};

type PreparedSfx = {
    index: number;
    relSrc: string;
    at: number;
    duration: number;
    volume: number;
};

function generateHyperframesHtml(params: {
    title: string;
    width: number;
    height: number;
    totalDuration: number;
    regularFontFile: string | null;
    boldFontFile: string | null;
    clips: PreparedClip[];
    texts: PreparedText[];
    bgm: PreparedBgm | null;
    sfx: PreparedSfx[];
}): string {
    const { title, width, height, totalDuration, regularFontFile, boldFontFile, clips, texts, bgm, sfx } = params;
    const isPortrait = height > width;
    const fontFamilyCss = regularFontFile || boldFontFile ? '"MuseViet", sans-serif' : "sans-serif";

    const fontFaces: string[] = [];
    if (regularFontFile) {
        fontFaces.push(
            `@font-face { font-family: "MuseViet"; src: url("${regularFontFile}") format("truetype"); font-weight: 400; font-style: normal; font-display: block; }`,
        );
    }
    if (boldFontFile) {
        fontFaces.push(
            `@font-face { font-family: "MuseViet"; src: url("${boldFontFile}") format("truetype"); font-weight: 700; font-style: normal; font-display: block; }`,
        );
    }

    const variableDeclarations: Array<{ id: string; type: "string"; label: string; default: string }> = [
        { id: "title", type: "string", label: "Title", default: title },
    ];
    for (const clip of clips) {
        if (clip.caption && clip.caption.trim()) {
            variableDeclarations.push({
                id: `caption_${clip.index}`,
                type: "string",
                label: `Caption ${clip.index + 1}`,
                default: clip.caption.trim(),
            });
        }
    }
    for (const t of texts) {
        variableDeclarations.push({
            id: t.varKey,
            type: "string",
            label: `Text ${t.id}`,
            default: t.text,
        });
    }

    const videoElementsHtml = clips.map((clip) => {
        const audioAttrs = clip.hasAudio
            ? `data-has-audio="true" data-volume="${clip.volume.toFixed(2)}"`
            : `muted`;
        const trimAttr = clip.trimStart > 0 ? ` data-trim-start="${clip.trimStart.toFixed(3)}"` : "";
        return `    <video id="clip-${clip.index}" class="clip video-layer" src="${clip.relSrc}" data-start="${clip.start.toFixed(3)}" data-duration="${clip.duration.toFixed(3)}" data-track-index="0" preload="auto" playsinline ${audioAttrs}${trimAttr}></video>`;
    }).join("\n");

    const captionElementsHtml = clips
        .filter((clip) => clip.caption && clip.caption.trim())
        .map((clip) => {
            const capStart = clip.start + 0.1;
            const capDur = Math.max(0.25, clip.duration - 0.2);
            return `    <div id="caption-${clip.index}" class="clip caption-bar" data-start="${capStart.toFixed(3)}" data-duration="${capDur.toFixed(3)}" data-track-index="1" data-var="caption_${clip.index}">${escapeHtml(clip.caption!.trim())}</div>`;
        })
        .join("\n");

    const textElementsHtml = texts.map((t) => {
        const boxClass = t.bgBox ? " has-box" : "";
        return `    <div id="${escapeHtml(t.id)}" class="clip title-overlay pos-${t.position}${boxClass}" style="color: ${escapeHtml(t.color)};" data-start="${t.start.toFixed(3)}" data-duration="${t.duration.toFixed(3)}" data-track-index="2" data-var="${escapeHtml(t.varKey)}">${escapeHtml(t.text)}</div>`;
    }).join("\n");

    const audioElements: string[] = [];
    if (bgm) {
        audioElements.push(
            `    <audio id="bgm-track" class="clip" src="${bgm.relSrc}" data-start="0" data-duration="${totalDuration.toFixed(3)}" data-track-index="3" data-volume="${bgm.volume.toFixed(2)}" data-fade-in="${bgm.fadeIn.toFixed(2)}" data-fade-out="${bgm.fadeOut.toFixed(2)}" loop></audio>`,
        );
    }
    for (const item of sfx) {
        const sfxDur = Math.max(0.2, Math.min(item.duration, Math.max(0.2, totalDuration - item.at)));
        audioElements.push(
            `    <audio id="sfx-${item.index}" class="clip" src="${item.relSrc}" data-start="${item.at.toFixed(3)}" data-duration="${sfxDur.toFixed(3)}" data-track-index="4" data-volume="${item.volume.toFixed(2)}"></audio>`,
        );
    }

    const animConfig = {
        clips: clips.map((c) => ({
            id: `clip-${c.index}`,
            start: Number(c.start.toFixed(3)),
            duration: Number(c.duration.toFixed(3)),
            transition: c.transition,
            isFirst: c.index === 0,
        })),
        captions: clips
            .filter((c) => c.caption && c.caption.trim())
            .map((c) => ({
                id: `caption-${c.index}`,
                start: Number((c.start + 0.1).toFixed(3)),
                duration: Number(Math.max(0.25, c.duration - 0.2).toFixed(3)),
            })),
        texts: texts.map((t) => ({
            id: t.id,
            start: Number(t.start.toFixed(3)),
            duration: Number(t.duration.toFixed(3)),
            animation: t.animation,
        })),
    };

    const captionFontSize = isPortrait ? 30 : 32;
    const titleFontSize = isPortrait ? 48 : 56;
    const bottomOffset = isPortrait ? 110 : 48;

    return `<!DOCTYPE html>
<html lang="vi">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=${width}, height=${height}, initial-scale=1.0" />
  <title>${escapeHtml(title)}</title>
  <script src="https://cdn.jsdelivr.net/npm/gsap@3.15.0/dist/gsap.min.js"></script>
  <style>
    ${fontFaces.join("\n    ")}
    * { box-sizing: border-box; margin: 0; padding: 0; }
    html, body {
      width: ${width}px;
      height: ${height}px;
      overflow: hidden;
      background: #000000;
      font-family: ${fontFamilyCss};
      -webkit-font-smoothing: antialiased;
    }
    #root {
      position: relative;
      width: ${width}px;
      height: ${height}px;
      overflow: hidden;
      background: #000000;
    }
    .video-layer {
      position: absolute;
      inset: 0;
      width: 100%;
      height: 100%;
      object-fit: cover;
      display: block;
      opacity: 0;
    }
    .caption-bar {
      position: absolute;
      left: 64px;
      right: 64px;
      bottom: ${bottomOffset}px;
      text-align: center;
      font-size: ${captionFontSize}px;
      font-weight: 700;
      line-height: 1.35;
      color: #ffffff;
      text-shadow: 0 2px 10px rgba(0, 0, 0, 0.92), 0 0 3px rgba(0, 0, 0, 0.95);
      background: rgba(0, 0, 0, 0.45);
      padding: 10px 22px;
      border-radius: 12px;
      opacity: 0;
      z-index: 20;
    }
    .title-overlay {
      position: absolute;
      left: 64px;
      right: 64px;
      text-align: center;
      font-size: ${titleFontSize}px;
      font-weight: 700;
      line-height: 1.25;
      letter-spacing: 0.02em;
      text-shadow: 0 4px 18px rgba(0, 0, 0, 0.88), 0 0 4px rgba(0, 0, 0, 0.95);
      opacity: 0;
      z-index: 30;
    }
    .title-overlay.pos-top { top: ${isPortrait ? 110 : 54}px; }
    .title-overlay.pos-center { top: 50%; transform: translateY(-50%); }
    .title-overlay.pos-bottom { bottom: ${bottomOffset + 84}px; }
    .title-overlay.has-box {
      background: rgba(0, 0, 0, 0.58);
      padding: 16px 28px;
      border-radius: 16px;
    }
  </style>
</head>
<body>
  <div id="root" data-composition-id="main" data-start="0" data-duration="${totalDuration.toFixed(3)}" data-width="${width}" data-height="${height}" data-composition-variables='${escapeHtml(JSON.stringify(variableDeclarations))}'>
${videoElementsHtml}
${captionElementsHtml}
${textElementsHtml}
${audioElements.join("\n")}
  </div>
  <script>
    (function () {
      const root = document.getElementById("root");
      try {
        const decls = JSON.parse(root.getAttribute("data-composition-variables") || "[]");
        const varMap = {};
        if (Array.isArray(decls)) {
          for (const item of decls) {
            if (item && typeof item.id === "string" && typeof item.default === "string") {
              varMap[item.id] = item.default;
            }
          }
        }
        document.querySelectorAll("[data-var]").forEach((el) => {
          const k = el.getAttribute("data-var");
          if (k && typeof varMap[k] === "string") el.textContent = varMap[k];
        });
      } catch (_err) {}

      const cfg = ${JSON.stringify(animConfig)};
      const tl = gsap.timeline({ paused: true });

      for (const c of cfg.clips) {
        const el = document.getElementById(c.id);
        if (!el) continue;
        const enterDur = c.isFirst || c.transition === "cut" ? 0.01 : Math.min(0.45, c.duration * 0.3);
        const exitStart = Math.max(c.start + enterDur, c.start + c.duration - 0.02);

        if (c.isFirst || c.transition === "cut") {
          tl.fromTo(el, { opacity: 0 }, { opacity: 1, duration: 0.01, ease: "none" }, c.start);
        } else if (c.transition === "zoom") {
          tl.fromTo(el, { opacity: 0, scale: 1.12 }, { opacity: 1, scale: 1, duration: enterDur, ease: "power2.out" }, c.start);
        } else if (c.transition === "slide") {
          tl.fromTo(el, { opacity: 0, x: 96 }, { opacity: 1, x: 0, duration: enterDur, ease: "power2.out" }, c.start);
        } else if (c.transition === "wipe") {
          tl.fromTo(el, { opacity: 1, clipPath: "inset(0 100% 0 0)" }, { opacity: 1, clipPath: "inset(0 0% 0 0)", duration: enterDur, ease: "power2.inOut" }, c.start);
        } else if (c.transition === "flash") {
          tl.fromTo(el, { opacity: 0, filter: "brightness(2.2)" }, { opacity: 1, filter: "brightness(1)", duration: enterDur, ease: "power2.out" }, c.start);
        } else {
          tl.fromTo(el, { opacity: 0 }, { opacity: 1, duration: enterDur, ease: "power1.inOut" }, c.start);
        }
        tl.to(el, { opacity: 0, duration: 0.02, ease: "none" }, exitStart);
      }

      for (const cap of cfg.captions) {
        const el = document.getElementById(cap.id);
        if (!el) continue;
        const fadeIn = Math.min(0.25, cap.duration * 0.25);
        const fadeOut = Math.min(0.2, cap.duration * 0.2);
        tl.fromTo(el, { opacity: 0, y: 14 }, { opacity: 1, y: 0, duration: fadeIn, ease: "power2.out" }, cap.start);
        tl.to(el, { opacity: 0, y: -6, duration: fadeOut, ease: "power1.in" }, Math.max(cap.start + fadeIn, cap.start + cap.duration - fadeOut));
      }

      for (const t of cfg.texts) {
        const el = document.getElementById(t.id);
        if (!el) continue;
        const fadeIn = Math.min(0.4, t.duration * 0.3);
        const fadeOut = Math.min(0.3, t.duration * 0.25);
        if (t.animation === "blur-in") {
          tl.fromTo(el, { opacity: 0, filter: "blur(10px)", y: 16 }, { opacity: 1, filter: "blur(0px)", y: 0, duration: fadeIn, ease: "power2.out" }, t.start);
        } else if (t.animation === "slide-up") {
          tl.fromTo(el, { opacity: 0, y: 36 }, { opacity: 1, y: 0, duration: fadeIn, ease: "power3.out" }, t.start);
        } else if (t.animation === "pop") {
          tl.fromTo(el, { opacity: 0, scale: 0.78 }, { opacity: 1, scale: 1, duration: fadeIn, ease: "back.out(1.6)" }, t.start);
        } else {
          tl.fromTo(el, { opacity: 0 }, { opacity: 1, duration: fadeIn, ease: "power1.out" }, t.start);
        }
        tl.to(el, { opacity: 0, duration: fadeOut, ease: "power1.in" }, Math.max(t.start + fadeIn, t.start + t.duration - fadeOut));
      }

      window.__timelines = window.__timelines || {};
      window.__timelines["main"] = tl;
      tl.seek(0);
    })();
  </script>
</body>
</html>
`;
}

// ---- Preview Server Pool ----

const previewProcesses = new Map<string, { port: number; url: string; child: ChildProcess }>();

function findFreePort(): Promise<number> {
    return new Promise((resolve, reject) => {
        const srv = net.createServer();
        srv.unref();
        srv.on("error", reject);
        srv.listen(0, "127.0.0.1", () => {
            const addr = srv.address();
            const port = typeof addr === "object" && addr ? addr.port : 3002;
            srv.close(() => resolve(port));
        });
    });
}

async function waitForHttpReady(url: string, timeoutMs = 15_000): Promise<boolean> {
    const deadline = Date.now() + timeoutMs;
    while (Date.now() < deadline) {
        try {
            const res = await fetch(url);
            if (res.status < 500) return true;
        } catch {
            // keep polling
        }
        await new Promise((r) => setTimeout(r, 300));
    }
    return false;
}

// ---- Core Service Functions ----

async function importRenderedVideo(
    storage: FsStorage,
    finalPath: string,
    title: string,
    outputPath?: string,
    signal?: AbortSignal,
) {
    const info = await stat(finalPath);
    if (!info.isFile() || info.size === 0) {
        throw new Error("HyperFrames render produced an empty output file.");
    }
    const ffmpegBin = resolveFfmpegPath(storage.directory);
    const probed = await probeMediaWithFfmpeg(ffmpegBin, finalPath, signal);

    const storageKey = `video:${randomUUID()}`;
    await storage.saveAsset("media", storageKey, createReadStream(finalPath), "video/mp4", "hyperframes");

    let resolvedOutputPath: string | null = null;
    if (outputPath) {
        let target = outputPath.trim();
        const trailingSep = target.endsWith("/") || target.endsWith("\\");
        const existingStat = await stat(target).catch(() => null);
        if (trailingSep || existingStat?.isDirectory()) {
            const safeTitle = title.replace(/[^a-zA-Z0-9._-]+/g, "_").replace(/^_+|_+$/g, "") || "movie";
            target = path.join(target, `${safeTitle}.mp4`);
        } else if (!path.extname(target)) {
            target = `${target}.mp4`;
        }
        resolvedOutputPath = path.resolve(target);
        await mkdir(path.dirname(resolvedOutputPath), { recursive: true });
        await copyFile(finalPath, resolvedOutputPath);
    }

    const encodedKey = encodeURIComponent(storageKey);
    return {
        storageKey,
        url: `/api/storage/media/${encodedKey}`,
        assetUrl: `/api/assets/media/${encodedKey}`,
        durationSec: Number(probed.duration.toFixed(2)),
        bytes: info.size,
        outputPath: resolvedOutputPath,
    };
}

export async function hfCompose(storage: FsStorage, rawInput: unknown, signal?: AbortSignal) {
    const input = hfComposeInputSchema.parse(rawInput ?? {});
    const hfBin = resolveHyperframesBin(storage.directory);
    if (!existsSync(hfBin)) {
        throw new Error(`HyperFrames CLI not found at ${hfBin}.`);
    }
    const ffmpegBin = resolveFfmpegPath(storage.directory);
    const env = buildHyperframesEnv(storage.directory);

    const hfProjectId = input.hfProjectId
        ? assertValidProjectId(input.hfProjectId)
        : `hf_${Date.now().toString(36)}_${randomUUID().slice(0, 6)}`;
    const projDir = projectDirFor(storage, hfProjectId);
    const assetsDir = path.join(projDir, "assets");
    await mkdir(assetsDir, { recursive: true });

    const { width, height } = TARGET_DIMENSIONS[input.aspectRatio];
    const { regularFile, boldFile } = await copyVietnameseFonts(projDir, storage.directory);

    // Copy & probe clips
    const preparedClips: PreparedClip[] = [];
    let cursor = 0;
    for (let i = 0; i < input.clips.length; i++) {
        const clip = input.clips[i];
        const srcPath = await resolveClipFile(storage, clip, input.projectId);
        const probed = await probeMediaWithFfmpeg(ffmpegBin, srcPath, signal);
        const trimStart = Math.max(0, clip.trimStart ?? 0);
        const defaultDur = Math.max(0.5, probed.duration - trimStart);
        const duration = clip.duration ? Math.min(clip.duration, Math.max(0.3, probed.duration - trimStart)) : defaultDur;
        const ext = path.extname(srcPath).toLowerCase() || ".mp4";
        const destName = `clip_${i}${ext}`;
        await copyFile(srcPath, path.join(assetsDir, destName));

        const overlap = i > 0 && clip.transition !== "cut" ? Math.min(0.35, duration * 0.25, preparedClips[i - 1].duration * 0.25) : 0;
        const start = Math.max(0, cursor - overlap);
        preparedClips.push({
            index: i,
            relSrc: `assets/${destName}`,
            start,
            duration,
            trimStart,
            hasAudio: probed.hasAudio,
            volume: clip.volume ?? 1.0,
            transition: clip.transition ?? "fade",
            caption: clip.caption,
        });
        cursor = start + duration;
    }

    const totalDuration = Math.max(0.5, cursor);

    // Copy BGM if provided
    let preparedBgm: PreparedBgm | null = null;
    if (input.bgm) {
        const bgmFile = typeof input.bgm === "string" ? input.bgm : input.bgm.file;
        const bgmSrc = resolveAudioAssetPath(bgmFile, "bgm", storage.directory);
        const ext = path.extname(bgmSrc).toLowerCase() || ".mp3";
        const destName = `bgm${ext}`;
        await copyFile(bgmSrc, path.join(assetsDir, destName));
        preparedBgm = {
            relSrc: `assets/${destName}`,
            volume: typeof input.bgm === "string" ? 0.25 : (input.bgm.volume ?? 0.25),
            fadeIn: typeof input.bgm === "string" ? 0.5 : (input.bgm.fadeIn ?? 0.5),
            fadeOut: typeof input.bgm === "string" ? 2.0 : (input.bgm.fadeOut ?? 2.0),
        };
    }

    // Copy & probe SFX if provided
    const preparedSfx: PreparedSfx[] = [];
    for (let j = 0; j < (input.sfx ?? []).length; j++) {
        const sfxItem = input.sfx[j];
        const sfxSrc = resolveAudioAssetPath(sfxItem.file, "sfx", storage.directory);
        const probedSfx = await probeMediaWithFfmpeg(ffmpegBin, sfxSrc, signal);
        const ext = path.extname(sfxSrc).toLowerCase() || ".mp3";
        const destName = `sfx_${j}${ext}`;
        await copyFile(sfxSrc, path.join(assetsDir, destName));
        preparedSfx.push({
            index: j,
            relSrc: `assets/${destName}`,
            at: Math.max(0, sfxItem.at),
            duration: probedSfx.duration,
            volume: sfxItem.volume ?? 0.85,
        });
    }

    const preparedTexts: PreparedText[] = (input.texts ?? []).map((t, idx) => ({
        id: (t.id || `text-${idx}`).replace(/[^a-zA-Z0-9_-]/g, "_"),
        varKey: `text_${idx}`,
        text: t.text,
        start: t.start,
        duration: t.duration,
        position: t.position ?? "center",
        animation: t.animation ?? "blur-in",
        color: t.color ?? "#FFFFFF",
        bgBox: t.bgBox ?? false,
    }));

    const html = generateHyperframesHtml({
        title: input.title,
        width,
        height,
        totalDuration,
        regularFontFile: regularFile,
        boldFontFile: boldFile,
        clips: preparedClips,
        texts: preparedTexts,
        bgm: preparedBgm,
        sfx: preparedSfx,
    });

    await writeFile(path.join(projDir, "index.html"), html, "utf8");
    await writeFile(
        path.join(projDir, "project.meta.json"),
        JSON.stringify({ hfProjectId, title: input.title, aspectRatio: input.aspectRatio, width, height, totalDuration, updatedAt: new Date().toISOString() }, null, 2),
        "utf8",
    );

    // Run hyperframes check --json (parse stdout cleanly; stderr holds progress logs)
    const checkRun = await runExecFile(process.execPath, [hfBin, "check", "--json"], {
        cwd: projDir,
        env,
        signal,
        allowNonZero: true,
        timeoutMs: 120_000,
    });
    const checkJson = parseJsonStdout(checkRun.stdout) as Record<string, unknown> | null;
    const checkOk = checkRun.code === 0 && (checkJson === null || checkJson.ok !== false);
    if (!checkOk) {
        return {
            ok: false,
            hfProjectId,
            projectDir: projDir,
            check: checkJson ?? { raw: checkRun.stdout, stderr: checkRun.stderr },
            error: "HyperFrames check reported errors. Inspect 'check' diagnostics and fix index.html.",
        };
    }

    if (input.autoRender === false) {
        return {
            ok: true,
            hfProjectId,
            projectDir: projDir,
            check: checkJson,
            storageKey: null,
            url: null,
            durationSec: Number(totalDuration.toFixed(2)),
            width,
            height,
            bytes: 0,
            title: input.title,
            outputPath: null,
        };
    }

    // Render final.mp4
    await runExecFile(process.execPath, [hfBin, "render", "--quality", input.quality, "-o", "final.mp4"], {
        cwd: projDir,
        env,
        signal,
        timeoutMs: 15 * 60 * 1000,
    });

    const finalPath = path.join(projDir, "final.mp4");
    const imported = await importRenderedVideo(storage, finalPath, input.title, input.outputPath, signal);

    return {
        ok: true,
        hfProjectId,
        projectDir: projDir,
        check: checkJson,
        storageKey: imported.storageKey,
        url: imported.url,
        assetUrl: imported.assetUrl,
        durationSec: imported.durationSec,
        width,
        height,
        bytes: imported.bytes,
        title: input.title,
        outputPath: imported.outputPath,
    };
}

export async function hfListProjects(storage: FsStorage) {
    const projectsDir = hyperframesRootDir(storage);
    const entries = await readdir(projectsDir, { withFileTypes: true }).catch(() => []);
    const projects: Array<{ hfProjectId: string; title: string; updatedAt: string; hasFinalVideo: boolean }> = [];

    for (const entry of entries) {
        if (!entry.isDirectory()) continue;
        const dir = path.join(projectsDir, entry.name);
        const indexPath = path.join(dir, "index.html");
        const indexStat = await stat(indexPath).catch(() => null);
        if (!indexStat) continue;
        const metaRaw = await readFile(path.join(dir, "project.meta.json"), "utf8").catch(() => null);
        let title = entry.name;
        let updatedAt = indexStat.mtime.toISOString();
        if (metaRaw) {
            try {
                const parsed = JSON.parse(metaRaw) as { title?: string; updatedAt?: string };
                if (parsed.title) title = parsed.title;
                if (parsed.updatedAt) updatedAt = parsed.updatedAt;
            } catch {
                // ignore
            }
        }
        const hasFinalVideo = existsSync(path.join(dir, "final.mp4"));
        projects.push({ hfProjectId: entry.name, title, updatedAt, hasFinalVideo });
    }

    projects.sort((a, b) => b.updatedAt.localeCompare(a.updatedAt));
    return { projectsDir, projects };
}

export async function hfReadFile(storage: FsStorage, hfProjectId: string, relPath = "index.html") {
    const projDir = projectDirFor(storage, hfProjectId);
    const target = resolveSafeProjectFile(projDir, relPath);
    if (!existsSync(target)) {
        throw new Error(`File '${relPath}' not found in HyperFrames project '${hfProjectId}'.`);
    }
    const content = await readFile(target, "utf8");
    return { ok: true, hfProjectId, path: relPath, content };
}

export async function hfWriteFile(storage: FsStorage, hfProjectId: string, relPath: string, content: string) {
    const projDir = projectDirFor(storage, hfProjectId);
    if (!existsSync(projDir)) {
        throw new Error(`HyperFrames project '${hfProjectId}' not found.`);
    }
    const target = resolveSafeProjectFile(projDir, relPath);
    const ext = path.extname(target).toLowerCase();
    if (!HF_WRITABLE_EXTS.has(ext)) {
        throw new Error(`Writing '${ext || "(no extension)"}' files is not allowed. Permitted: .html, .css, .js, .json.`);
    }
    await mkdir(path.dirname(target), { recursive: true });
    await writeFile(target, content, "utf8");
    return { ok: true, hfProjectId, path: relPath, bytes: Buffer.byteLength(content, "utf8") };
}

export async function hfRunCli(storage: FsStorage, hfProjectId: string, args: string[], signal?: AbortSignal) {
    const projDir = projectDirFor(storage, hfProjectId);
    if (!existsSync(projDir)) {
        throw new Error(`HyperFrames project '${hfProjectId}' not found.`);
    }
    if (!Array.isArray(args) || args.length === 0) {
        throw new Error("CLI args array must be non-empty.");
    }
    const subcommand = args[0].trim();
    if (!HF_ALLOWED_CLI_SUBCOMMANDS.has(subcommand)) {
        throw new Error(`Subcommand '${subcommand}' is not allowed. Allowed: ${[...HF_ALLOWED_CLI_SUBCOMMANDS].join(", ")}.`);
    }
    const hfBin = resolveHyperframesBin(storage.directory);
    const env = buildHyperframesEnv(storage.directory);
    const res = await runExecFile(process.execPath, [hfBin, ...args], {
        cwd: projDir,
        env,
        signal,
        allowNonZero: true,
        timeoutMs: 120_000,
    });
    const parsedJson = args.includes("--json") ? parseJsonStdout(res.stdout) : undefined;
    return {
        ok: res.code === 0,
        exitCode: res.code,
        hfProjectId,
        args,
        stdout: res.stdout,
        stderr: res.stderr,
        ...(parsedJson !== undefined ? { json: parsedJson } : {}),
    };
}

export async function hfStartPreview(storage: FsStorage, hfProjectId: string) {
    const projDir = projectDirFor(storage, hfProjectId);
    if (!existsSync(path.join(projDir, "index.html"))) {
        throw new Error(`HyperFrames project '${hfProjectId}' not found.`);
    }

    const existing = previewProcesses.get(hfProjectId);
    if (existing && !existing.child.killed && existing.child.exitCode === null) {
        const alive = await waitForHttpReady(existing.url, 1500);
        if (alive) {
            return { ok: true, hfProjectId, previewUrl: existing.url, port: existing.port, reused: true };
        }
        try { existing.child.kill(); } catch { /* ignore */ }
        previewProcesses.delete(hfProjectId);
    }

    const hfBin = resolveHyperframesBin(storage.directory);
    const port = await findFreePort();
    const previewUrl = `http://127.0.0.1:${port}`;
    const env = buildHyperframesEnv(storage.directory);

    const child = spawn(
        process.execPath,
        [hfBin, "preview", `--port=${port}`, "--foreground", "--no-open"],
        {
            cwd: projDir,
            env,
            detached: true,
            stdio: "ignore",
            windowsHide: true,
        },
    );
    child.unref();
    child.on("exit", () => {
        const cur = previewProcesses.get(hfProjectId);
        if (cur?.child === child) previewProcesses.delete(hfProjectId);
    });
    previewProcesses.set(hfProjectId, { port, url: previewUrl, child });

    const ready = await waitForHttpReady(previewUrl, 15_000);
    if (!ready) {
        throw new Error(`HyperFrames preview server did not become ready at ${previewUrl} within 15s.`);
    }

    return { ok: true, hfProjectId, previewUrl, port, reused: false };
}

export async function hfRenderProject(
    storage: FsStorage,
    hfProjectId: string,
    rawOptions: { quality?: "draft" | "looks" | "delivery"; outputPath?: string },
    signal?: AbortSignal,
) {
    const projDir = projectDirFor(storage, hfProjectId);
    if (!existsSync(path.join(projDir, "index.html"))) {
        throw new Error(`HyperFrames project '${hfProjectId}' not found.`);
    }
    const quality = rawOptions.quality ?? "looks";
    const hfBin = resolveHyperframesBin(storage.directory);
    const env = buildHyperframesEnv(storage.directory);

    await runExecFile(process.execPath, [hfBin, "render", "--quality", quality, "-o", "final.mp4"], {
        cwd: projDir,
        env,
        signal,
        timeoutMs: 15 * 60 * 1000,
    });

    let title = hfProjectId;
    let width = 1280;
    let height = 720;
    const metaRaw = await readFile(path.join(projDir, "project.meta.json"), "utf8").catch(() => null);
    if (metaRaw) {
        try {
            const parsed = JSON.parse(metaRaw) as { title?: string; width?: number; height?: number };
            if (parsed.title) title = parsed.title;
            if (parsed.width) width = parsed.width;
            if (parsed.height) height = parsed.height;
        } catch {
            // ignore
        }
    }

    const finalPath = path.join(projDir, "final.mp4");
    const imported = await importRenderedVideo(storage, finalPath, title, rawOptions.outputPath, signal);

    return {
        ok: true,
        hfProjectId,
        storageKey: imported.storageKey,
        url: imported.url,
        assetUrl: imported.assetUrl,
        durationSec: imported.durationSec,
        width,
        height,
        bytes: imported.bytes,
        title,
        outputPath: imported.outputPath,
    };
}

// ---- Express Router Mounting ----

export function mountHyperframes(app: Express, storage?: FsStorage): void {
    const requireStorage = (res: { status: (code: number) => { json: (body: unknown) => void } }) => {
        if (!storage) {
            res.status(503).json({ ok: false, error: { code: "STORAGE_UNAVAILABLE", message: "Storage not initialized." } });
            return null;
        }
        return storage;
    };

    app.post("/api/hyperframes/compose", async (req, res) => {
        const st = requireStorage(res);
        if (!st) return;
        const controller = new AbortController();
        res.once("close", () => { if (!res.writableEnded) controller.abort(); });
        try {
            const result = await hfCompose(st, req.body, controller.signal);
            res.status(result.ok ? 200 : 422).json(result);
        } catch (error) {
            const message = error instanceof Error ? error.message : String(error);
            const status = /not found|required|invalid|must provide/i.test(message) ? 400 : 500;
            res.status(status).json({ ok: false, error: { code: "HF_COMPOSE_FAILED", message } });
        }
    });

    app.get("/api/hyperframes/projects", async (_req, res) => {
        const st = requireStorage(res);
        if (!st) return;
        res.json(await hfListProjects(st));
    });

    app.get("/api/hyperframes/projects/:hfProjectId/file", async (req, res) => {
        const st = requireStorage(res);
        if (!st) return;
        try {
            const relPath = typeof req.query.path === "string" && req.query.path.trim() ? req.query.path : "index.html";
            res.json(await hfReadFile(st, req.params.hfProjectId, relPath));
        } catch (error) {
            const message = error instanceof Error ? error.message : String(error);
            const status = /not found/i.test(message) ? 404 : /invalid|escapes/i.test(message) ? 400 : 500;
            res.status(status).json({ ok: false, error: { code: "HF_READ_FILE_FAILED", message } });
        }
    });

    app.post("/api/hyperframes/projects/:hfProjectId/file", async (req, res) => {
        const st = requireStorage(res);
        if (!st) return;
        try {
            const body = z.object({ path: z.string().min(1), content: z.string() }).parse(req.body ?? {});
            res.json(await hfWriteFile(st, req.params.hfProjectId, body.path, body.content));
        } catch (error) {
            const message = error instanceof Error ? error.message : String(error);
            const status = /not found/i.test(message) ? 404 : /invalid|escapes|not allowed|required/i.test(message) ? 400 : 500;
            res.status(status).json({ ok: false, error: { code: "HF_WRITE_FILE_FAILED", message } });
        }
    });

    app.post("/api/hyperframes/projects/:hfProjectId/cli", async (req, res) => {
        const st = requireStorage(res);
        if (!st) return;
        const controller = new AbortController();
        res.once("close", () => { if (!res.writableEnded) controller.abort(); });
        try {
            const body = z.object({ args: z.array(z.string().min(1)).min(1) }).parse(req.body ?? {});
            res.json(await hfRunCli(st, req.params.hfProjectId, body.args, controller.signal));
        } catch (error) {
            const message = error instanceof Error ? error.message : String(error);
            const status = /not found/i.test(message) ? 404 : /not allowed|invalid|non-empty/i.test(message) ? 400 : 500;
            res.status(status).json({ ok: false, error: { code: "HF_CLI_FAILED", message } });
        }
    });

    app.post("/api/hyperframes/projects/:hfProjectId/preview", async (req, res) => {
        const st = requireStorage(res);
        if (!st) return;
        try {
            res.json(await hfStartPreview(st, req.params.hfProjectId));
        } catch (error) {
            const message = error instanceof Error ? error.message : String(error);
            const status = /not found/i.test(message) ? 404 : /invalid/i.test(message) ? 400 : 500;
            res.status(status).json({ ok: false, error: { code: "HF_PREVIEW_FAILED", message } });
        }
    });

    app.post("/api/hyperframes/projects/:hfProjectId/render", async (req, res) => {
        const st = requireStorage(res);
        if (!st) return;
        const controller = new AbortController();
        res.once("close", () => { if (!res.writableEnded) controller.abort(); });
        try {
            const body = z.object({
                quality: z.enum(HF_QUALITIES).optional().default("looks"),
                outputPath: z.string().min(1).optional(),
            }).parse(req.body ?? {});
            res.json(await hfRenderProject(st, req.params.hfProjectId, body, controller.signal));
        } catch (error) {
            const message = error instanceof Error ? error.message : String(error);
            const status = /not found/i.test(message) ? 404 : /invalid/i.test(message) ? 400 : 500;
            res.status(status).json({ ok: false, error: { code: "HF_RENDER_FAILED", message } });
        }
    });
}
