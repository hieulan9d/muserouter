import { spawn } from "node:child_process";
import { randomUUID } from "node:crypto";
import { createReadStream, existsSync } from "node:fs";
import { copyFile, mkdir, mkdtemp, rm, stat, writeFile } from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import type { Express } from "express";
import { z } from "zod";
import type { CanvasDocument, CanvasNodeData } from "@infinite-canvas/shared/canvas/schema/canvas";
import type { FsStorage } from "../storage/fs-storage.js";
import { resolveAssetsDir } from "./audio-library.js";

const HERE = path.dirname(fileURLToPath(import.meta.url));

const TRANSITIONS = [
    "none",
    "fade",
    "fadeblack",
    "fadewhite",
    "dissolve",
    "slideleft",
    "slideright",
    "wipeleft",
] as const;

export const movieClipSchema = z.object({
    nodeId: z.string().min(1).optional().describe("Canvas video node ID to include as a clip."),
    key: z.string().min(1).optional().describe("Direct FsStorage media key (e.g. 'video:...') or '/api/storage/media/...' URL."),
    trimStart: z.number().min(0).optional().default(0).describe("Seconds to trim from start of clip (default 0)."),
    trimEnd: z.number().min(0).optional().default(0).describe("Seconds to trim from end of clip (default 0)."),
    transition: z.enum(TRANSITIONS).optional().default("fade").describe("Transition into the next clip: none, fade, fadeblack, fadewhite, dissolve, slideleft, slideright, wipeleft."),
    transitionDuration: z.number().min(0).max(1.5).optional().default(0.5).describe("Transition duration in seconds (0..1.5, default 0.5)."),
    caption: z.string().optional().describe("Vietnamese subtitle shown during this clip."),
    volume: z.number().min(0).max(2).optional().default(1.0).describe("Clip audio volume multiplier (0..2, default 1.0)."),
});

export const movieTextOverlaySchema = z.object({
    text: z.string().min(1).describe("Text content (Vietnamese UTF-8 supported)."),
    start: z.number().min(0).describe("Start time in seconds in the merged movie."),
    end: z.number().min(0).describe("End time in seconds in the merged movie."),
    position: z.enum(["bottom", "center", "top"]).optional().default("bottom").describe("Vertical position: bottom, center, or top."),
    style: z.enum(["subtitle", "title", "gold", "box"]).optional().default("title").describe("Visual style: subtitle, title, gold, or box."),
});

export const movieBgmSchema = z.union([
    z.string().min(1),
    z.object({
        file: z.string().min(1).describe("BGM filename from studio/assets/bgm/ (or absolute file path)."),
        volume: z.number().min(0).max(2).optional().default(0.25).describe("BGM volume (default 0.25)."),
        fadeOut: z.number().min(0).max(10).optional().default(2.0).describe("Fade-out duration in seconds at end of movie (default 2.0)."),
    }),
]);

export const movieSfxSchema = z.object({
    file: z.string().min(1).describe("SFX filename from studio/assets/sfx/ (or absolute file path)."),
    at: z.number().min(0).describe("Timestamp in seconds in the merged movie to trigger this SFX."),
    volume: z.number().min(0).max(2).optional().default(0.85).describe("SFX volume (default 0.85)."),
});

export const movieRenderInputSchema = z.object({
    title: z.string().optional().default("Bộ phim Muse AI").describe("Movie title."),
    aspectRatio: z.enum(["16:9", "9:16", "1:1"]).optional().default("16:9").describe("Target output aspect ratio: 16:9 (1280x720), 9:16 (720x1280), or 1:1 (1024x1024)."),
    projectId: z.string().min(1).optional().describe("Optional canvas project ID used to look up clip nodeIds."),
    clips: z.array(movieClipSchema).min(1).describe("Ordered list of video clips to merge."),
    texts: z.array(movieTextOverlaySchema).optional().default([]).describe("Optional title cards / timed text overlays."),
    bgm: movieBgmSchema.optional().describe("Optional background music track."),
    sfx: z.array(movieSfxSchema).optional().default([]).describe("Optional sound effects triggered at specific timestamps."),
    outputPath: z.string().min(1).optional().describe("Optional absolute local file path on PC to also export the rendered .mp4."),
});

export type MovieRenderInput = z.infer<typeof movieRenderInputSchema>;

export type MovieRenderResult = {
    ok: true;
    storageKey: string;
    url: string;
    assetUrl: string;
    durationSec: number;
    width: number;
    height: number;
    bytes: number;
    title: string;
    outputPath: string | null;
};

const TARGET_DIMENSIONS: Record<"16:9" | "9:16" | "1:1", { width: number; height: number }> = {
    "16:9": { width: 1280, height: 720 },
    "9:16": { width: 720, height: 1280 },
    "1:1": { width: 1024, height: 1024 },
};

export function resolveFfmpegPath(storageDirectory?: string): string {
    const envPath = process.env.MUSE_FFMPEG_PATH?.trim();
    if (envPath && existsSync(envPath)) return envPath;

    const candidates: string[] = [];
    if (storageDirectory) {
        candidates.push(path.resolve(storageDirectory, "..", "..", "bin", "ffmpeg.exe"));
        candidates.push(path.resolve(storageDirectory, "..", "bin", "ffmpeg.exe"));
    }
    // packages/server/{src|dist}/server -> repo root /bin/ffmpeg.exe (6 levels up)
    candidates.push(path.resolve(HERE, "../../../../../../bin/ffmpeg.exe"));
    candidates.push(path.resolve(HERE, "../../../../../bin/ffmpeg.exe"));
    candidates.push(path.resolve(process.cwd(), "bin", "ffmpeg.exe"));

    for (const candidate of candidates) {
        if (existsSync(candidate)) return candidate;
    }
    return "ffmpeg";
}

function runCommand(
    cmd: string,
    args: string[],
    options?: { cwd?: string; signal?: AbortSignal; allowNonZero?: boolean },
): Promise<{ code: number; stdout: string; stderr: string }> {
    return new Promise((resolve, reject) => {
        const child = spawn(cmd, args, {
            cwd: options?.cwd,
            stdio: ["ignore", "pipe", "pipe"],
            windowsHide: true,
        });
        let stdout = "";
        let stderr = "";
        child.stdout.on("data", (chunk: Buffer) => { stdout += chunk.toString("utf8"); });
        child.stderr.on("data", (chunk: Buffer) => { stderr += chunk.toString("utf8"); });

        const onAbort = () => {
            child.kill("SIGKILL");
            reject(new Error("FFmpeg execution aborted."));
        };
        if (options?.signal) {
            if (options.signal.aborted) {
                child.kill("SIGKILL");
                return reject(new Error("FFmpeg execution aborted."));
            }
            options.signal.addEventListener("abort", onAbort, { once: true });
        }

        child.on("error", (err) => {
            options?.signal?.removeEventListener("abort", onAbort);
            reject(new Error(`Failed to launch FFmpeg (${cmd}): ${err.message}`));
        });
        child.on("close", (code) => {
            options?.signal?.removeEventListener("abort", onAbort);
            const exitCode = code ?? 1;
            if (exitCode !== 0 && !options?.allowNonZero) {
                const tail = stderr.trim().split(/\r?\n/).slice(-12).join("\n");
                return reject(new Error(`FFmpeg failed (exit ${exitCode}): ${tail}`));
            }
            resolve({ code: exitCode, stdout, stderr });
        });
    });
}

async function probeMedia(ffmpegBin: string, filePath: string, signal?: AbortSignal): Promise<{ duration: number; hasAudio: boolean }> {
    const { stderr } = await runCommand(ffmpegBin, ["-hide_banner", "-i", filePath], {
        signal,
        allowNonZero: true,
    });
    const durMatch = stderr.match(/Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)/i);
    let duration = 5.0;
    if (durMatch) {
        const h = Number(durMatch[1]);
        const m = Number(durMatch[2]);
        const s = Number(durMatch[3]);
        const parsed = h * 3600 + m * 60 + s;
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

async function resolveClipFile(
    storage: FsStorage,
    clip: { nodeId?: string; key?: string },
    projectId?: string,
): Promise<string> {
    const candidateKeys: string[] = [];
    if (clip.key) {
        // Also allow direct local file path if it exists on disk (handy for server tests)
        if (existsSync(clip.key) && path.isAbsolute(clip.key)) {
            return clip.key;
        }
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

function resolveAudioAssetPath(
    file: string,
    primaryKind: "bgm" | "sfx",
    storageDirectory: string,
): string {
    const trimmed = file.trim();
    if (path.isAbsolute(trimmed) && existsSync(trimmed)) {
        return trimmed;
    }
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

function formatAssTime(seconds: number): string {
    const clamped = Math.max(0, seconds);
    const totalCs = Math.round(clamped * 100);
    const cs = totalCs % 100;
    const totalSec = Math.floor(totalCs / 100);
    const s = totalSec % 60;
    const totalMin = Math.floor(totalSec / 60);
    const m = totalMin % 60;
    const h = Math.floor(totalMin / 60);
    return `${h}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}.${String(cs).padStart(2, "0")}`;
}

function escapeAssText(text: string): string {
    return text
        .replace(/\\/g, "\\\\")
        .replace(/\{/g, "\\{")
        .replace(/\}/g, "\\}")
        .replace(/\r?\n/g, "\\N");
}

function alignmentTag(position: "bottom" | "center" | "top"): string {
    if (position === "top") return "\\an8";
    if (position === "center") return "\\an5";
    return "\\an2";
}

function styleNameFor(style: "subtitle" | "title" | "gold" | "box"): string {
    if (style === "title") return "Title";
    if (style === "gold") return "Gold";
    if (style === "box") return "Box";
    return "Subtitle";
}

function buildAssContent(
    width: number,
    height: number,
    entries: Array<{ text: string; start: number; end: number; position: "bottom" | "center" | "top"; style: "subtitle" | "title" | "gold" | "box" }>,
): string {
    const isPortrait = height > width;
    const subSize = isPortrait ? 40 : 38;
    const titleSize = isPortrait ? 58 : 64;
    const goldSize = isPortrait ? 56 : 62;
    const boxSize = isPortrait ? 42 : 44;
    const marginV = isPortrait ? 90 : 48;

    const header = [
        "[Script Info]",
        "ScriptType: v4.00+",
        `PlayResX: ${width}`,
        `PlayResY: ${height}`,
        "WrapStyle: 0",
        "ScaledBorderAndShadow: yes",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        `Style: Subtitle,Segoe UI,${subSize},&H00FFFFFF,&H000000FF,&H00101010,&H80000000,-1,0,0,0,100,100,0,0,1,2.5,1.5,2,48,48,${marginV},1`,
        `Style: Title,Segoe UI,${titleSize},&H00FFFFFF,&H000000FF,&H00000000,&H64000000,-1,0,0,0,100,100,1,0,1,3.5,2.5,5,56,56,${marginV},1`,
        `Style: Gold,Segoe UI,${goldSize},&H0037D4FF,&H000000FF,&H00141414,&H80000000,-1,0,0,0,100,100,1.5,0,1,3.5,2.5,8,56,56,${marginV},1`,
        `Style: Box,Segoe UI,${boxSize},&H00FFFFFF,&H000000FF,&H96000000,&H96000000,-1,0,0,0,100,100,0,0,3,10,0,2,56,56,${marginV},1`,
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ];

    const lines = entries
        .filter((e) => e.text.trim() && e.end > e.start)
        .map((e) => {
            const start = formatAssTime(e.start);
            const end = formatAssTime(e.end);
            const style = styleNameFor(e.style);
            const tags = `{${alignmentTag(e.position)}\\fad(200,200)}`;
            return `Dialogue: 0,${start},${end},${style},,0,0,0,,${tags}${escapeAssText(e.text.trim())}`;
        });

    return "\uFEFF" + [...header, ...lines, ""].join("\r\n");
}

export async function renderMovie(
    storage: FsStorage,
    rawInput: unknown,
    signal?: AbortSignal,
): Promise<MovieRenderResult> {
    const input = movieRenderInputSchema.parse(rawInput ?? {});
    const ffmpegBin = resolveFfmpegPath(storage.directory);
    const { width, height } = TARGET_DIMENSIONS[input.aspectRatio];

    // 1. Resolve & probe every clip
    type ResolvedClip = {
        filePath: string;
        rawDuration: number;
        hasAudio: boolean;
        trimStart: number;
        effDuration: number;
        transition: (typeof TRANSITIONS)[number];
        transitionDuration: number;
        caption?: string;
        volume: number;
        timelineStart: number;
        timelineEnd: number;
    };

    const resolvedClips: ResolvedClip[] = [];
    for (const clip of input.clips) {
        const filePath = await resolveClipFile(storage, clip, input.projectId);
        const probed = await probeMedia(ffmpegBin, filePath, signal);
        let trimStart = Math.max(0, clip.trimStart ?? 0);
        const trimEnd = Math.max(0, clip.trimEnd ?? 0);
        if (trimStart >= probed.duration - 0.5) {
            trimStart = Math.max(0, probed.duration - 0.5);
        }
        const effDuration = Math.max(0.5, probed.duration - trimStart - trimEnd);
        resolvedClips.push({
            filePath,
            rawDuration: probed.duration,
            hasAudio: probed.hasAudio,
            trimStart,
            effDuration,
            transition: clip.transition ?? "fade",
            transitionDuration: clip.transitionDuration ?? 0.5,
            caption: clip.caption,
            volume: clip.volume ?? 1.0,
            timelineStart: 0,
            timelineEnd: effDuration,
        });
    }

    // 2. Compute exact transition durations and merged timeline windows
    const transitionsBetween: Array<{ type: (typeof TRANSITIONS)[number]; duration: number; offset: number }> = [];
    let runningTotal = resolvedClips[0].effDuration;
    resolvedClips[0].timelineStart = 0;
    resolvedClips[0].timelineEnd = runningTotal;

    for (let i = 1; i < resolvedClips.length; i++) {
        const prev = resolvedClips[i - 1];
        const curr = resolvedClips[i];
        let transType = prev.transition;
        let transDur = transType === "none" ? 0 : Math.min(prev.transitionDuration, 0.45 * Math.min(prev.effDuration, curr.effDuration));
        if (transDur < 0.05) {
            transType = "none";
            transDur = 0;
        }
        const offset = runningTotal - transDur;
        transitionsBetween.push({ type: transType, duration: transDur, offset });
        curr.timelineStart = offset;
        curr.timelineEnd = offset + curr.effDuration;
        runningTotal = curr.timelineEnd;
    }

    const totalDuration = Math.max(0.5, runningTotal);

    // 3. Resolve BGM & SFX paths
    let bgmConfig: { filePath: string; volume: number; fadeOut: number } | null = null;
    if (input.bgm) {
        if (typeof input.bgm === "string") {
            bgmConfig = {
                filePath: resolveAudioAssetPath(input.bgm, "bgm", storage.directory),
                volume: 0.25,
                fadeOut: 2.0,
            };
        } else {
            bgmConfig = {
                filePath: resolveAudioAssetPath(input.bgm.file, "bgm", storage.directory),
                volume: input.bgm.volume ?? 0.25,
                fadeOut: input.bgm.fadeOut ?? 2.0,
            };
        }
    }

    const resolvedSfx = (input.sfx ?? []).map((item) => ({
        filePath: resolveAudioAssetPath(item.file, "sfx", storage.directory),
        at: Math.max(0, item.at),
        volume: item.volume ?? 0.85,
    }));

    // 4. Build ASS subtitles/titles list
    const assEntries: Array<{
        text: string;
        start: number;
        end: number;
        position: "bottom" | "center" | "top";
        style: "subtitle" | "title" | "gold" | "box";
    }> = [];

    for (const clip of resolvedClips) {
        if (clip.caption && clip.caption.trim()) {
            const start = clip.timelineStart + 0.1;
            const end = Math.max(start + 0.25, clip.timelineEnd - 0.1);
            assEntries.push({
                text: clip.caption.trim(),
                start,
                end,
                position: "bottom",
                style: "subtitle",
            });
        }
    }
    for (const t of input.texts ?? []) {
        if (t.text.trim() && t.end > t.start) {
            assEntries.push({
                text: t.text.trim(),
                start: t.start,
                end: Math.min(totalDuration, t.end),
                position: t.position ?? "bottom",
                style: t.style ?? "title",
            });
        }
    }

    // 5. Execute FFmpeg in a clean temporary working directory
    const tempDir = await mkdtemp(path.join(os.tmpdir(), "muse-movie-"));
    try {
        const hasAss = assEntries.length > 0;
        if (hasAss) {
            const assContent = buildAssContent(width, height, assEntries);
            await writeFile(path.join(tempDir, "captions.ass"), assContent, "utf8");
        }

        const args: string[] = ["-hide_banner", "-y"];

        // Clip inputs: 0 .. resolvedClips.length - 1
        for (const clip of resolvedClips) {
            args.push("-i", clip.filePath);
        }

        let nextInputIndex = resolvedClips.length;
        let bgmInputIndex: number | null = null;
        if (bgmConfig) {
            bgmInputIndex = nextInputIndex++;
            args.push("-stream_loop", "-1", "-i", bgmConfig.filePath);
        }

        const sfxInputIndices: number[] = [];
        for (const sfx of resolvedSfx) {
            sfxInputIndices.push(nextInputIndex++);
            args.push("-i", sfx.filePath);
        }

        const filterParts: string[] = [];

        // Normalize each clip's video & audio stream
        for (let i = 0; i < resolvedClips.length; i++) {
            const clip = resolvedClips[i];
            filterParts.push(
                `[${i}:v]trim=start=${clip.trimStart.toFixed(3)}:duration=${clip.effDuration.toFixed(3)},setpts=PTS-STARTPTS,` +
                `scale=${width}:${height}:force_original_aspect_ratio=decrease,` +
                `pad=${width}:${height}:(ow-iw)/2:(oh-ih)/2:black,setsar=1,fps=30,format=yuv420p[v${i}]`,
            );
            if (clip.hasAudio) {
                filterParts.push(
                    `[${i}:a]atrim=start=${clip.trimStart.toFixed(3)}:duration=${clip.effDuration.toFixed(3)},asetpts=PTS-STARTPTS,` +
                    `aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo,volume=${clip.volume.toFixed(3)}[a${i}]`,
                );
            } else {
                filterParts.push(
                    `anullsrc=r=44100:cl=stereo:d=${clip.effDuration.toFixed(3)}[a${i}]`,
                );
            }
        }

        // Chain video & audio across clips
        let curV = "v0";
        let curA = "a0";
        for (let i = 1; i < resolvedClips.length; i++) {
            const tr = transitionsBetween[i - 1];
            const nextV = `vx${i}`;
            const nextA = `ax${i}`;
            if (tr.type !== "none" && tr.duration > 0) {
                filterParts.push(
                    `[${curV}][v${i}]xfade=transition=${tr.type}:duration=${tr.duration.toFixed(3)}:offset=${tr.offset.toFixed(3)}[${nextV}]`,
                );
                filterParts.push(
                    `[${curA}][a${i}]acrossfade=d=${tr.duration.toFixed(3)}:c1=tri:c2=tri[${nextA}]`,
                );
            } else {
                filterParts.push(`[${curV}][v${i}]concat=n=2:v=1:a=0[${nextV}]`);
                filterParts.push(`[${curA}][a${i}]concat=n=2:v=0:a=1[${nextA}]`);
            }
            curV = nextV;
            curA = nextA;
        }

        // Apply Vietnamese ASS subtitles/titles if any
        const finalV = hasAss ? "vout" : curV;
        if (hasAss) {
            filterParts.push(`[${curV}]ass=captions.ass[vout]`);
        }

        // Mix audio tracks: clips + optional BGM + optional SFX
        const mixInputs: string[] = [curA];
        if (bgmConfig && bgmInputIndex !== null) {
            const fadeOut = Math.min(bgmConfig.fadeOut, totalDuration * 0.5);
            const fadeStart = Math.max(0, totalDuration - fadeOut);
            const fadeFilter = fadeOut > 0.05 ? `,afade=t=out:st=${fadeStart.toFixed(3)}:d=${fadeOut.toFixed(3)}` : "";
            filterParts.push(
                `[${bgmInputIndex}:a]atrim=0:${totalDuration.toFixed(3)},asetpts=PTS-STARTPTS,` +
                `aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo,` +
                `volume=${bgmConfig.volume.toFixed(3)}${fadeFilter}[bgm_a]`,
            );
            mixInputs.push("bgm_a");
        }

        for (let j = 0; j < resolvedSfx.length; j++) {
            const sfx = resolvedSfx[j];
            const idx = sfxInputIndices[j];
            const delayMs = Math.max(0, Math.round(sfx.at * 1000));
            filterParts.push(
                `[${idx}:a]aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo,` +
                `volume=${sfx.volume.toFixed(3)},adelay=${delayMs}|${delayMs}[sfx_${j}]`,
            );
            mixInputs.push(`sfx_${j}`);
        }

        if (mixInputs.length === 1) {
            filterParts.push(`[${mixInputs[0]}]alimiter=limit=0.95[aout]`);
        } else {
            const labels = mixInputs.map((l) => `[${l}]`).join("");
            filterParts.push(
                `${labels}amix=inputs=${mixInputs.length}:duration=first:dropout_transition=0:normalize=0,alimiter=limit=0.95[aout]`,
            );
        }

        const finalPath = path.join(tempDir, "final.mp4");
        args.push(
            "-filter_complex", filterParts.join(";"),
            "-map", `[${finalV}]`,
            "-map", "[aout]",
            "-c:v", "libx264",
            "-preset", "veryfast",
            "-crf", "20",
            "-pix_fmt", "yuv420p",
            "-c:a", "aac",
            "-b:a", "192k",
            "-movflags", "+faststart",
            "final.mp4",
        );

        await runCommand(ffmpegBin, args, { cwd: tempDir, signal });

        const info = await stat(finalPath);
        if (!info.isFile() || info.size === 0) {
            throw new Error("FFmpeg produced an empty output file.");
        }

        // Save into FsStorage media collection matching execute.ts format
        const storageKey = `video:${randomUUID()}`;
        await storage.saveAsset("media", storageKey, createReadStream(finalPath), "video/mp4", "movie-render");

        let resolvedOutputPath: string | null = null;
        if (input.outputPath) {
            let target = input.outputPath.trim();
            const trailingSep = target.endsWith("/") || target.endsWith("\\");
            const existingStat = await stat(target).catch(() => null);
            if (trailingSep || existingStat?.isDirectory()) {
                const safeTitle = input.title.replace(/[^a-zA-Z0-9._-]+/g, "_").replace(/^_+|_+$/g, "") || "movie";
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
            ok: true,
            storageKey,
            url: `/api/storage/media/${encodedKey}`,
            assetUrl: `/api/assets/media/${encodedKey}`,
            durationSec: Number(totalDuration.toFixed(2)),
            width,
            height,
            bytes: info.size,
            title: input.title,
            outputPath: resolvedOutputPath,
        };
    } finally {
        await rm(tempDir, { recursive: true, force: true }).catch(() => undefined);
    }
}

export function mountMovieRender(app: Express, storage?: FsStorage): void {
    app.post("/api/movie/render", async (req, res) => {
        if (!storage) {
            return void res.status(503).json({ ok: false, error: { code: "STORAGE_UNAVAILABLE", message: "Storage not initialized." } });
        }
        const controller = new AbortController();
        res.once("close", () => { if (!res.writableEnded) controller.abort(); });
        try {
            const result = await renderMovie(storage, req.body, controller.signal);
            res.json(result);
        } catch (error) {
            const message = error instanceof Error ? error.message : String(error);
            const status = /not found|required|invalid|expected|must provide/i.test(message) ? 400 : 500;
            res.status(status).json({ ok: false, error: { code: "MOVIE_RENDER_FAILED", message } });
        }
    });
}
