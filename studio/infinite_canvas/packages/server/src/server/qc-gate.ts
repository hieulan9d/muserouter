import { execFile } from "node:child_process";
import { randomUUID } from "node:crypto";
import { createReadStream, existsSync } from "node:fs";
import { copyFile, mkdir, readdir, readFile, rm, stat, writeFile } from "node:fs/promises";
import path from "node:path";
import { pipeline } from "node:stream/promises";
import { fileURLToPath } from "node:url";
import type { Express } from "express";
import { z } from "zod";
import type { CanvasDocument, CanvasNodeData } from "@infinite-canvas/shared/canvas/schema/canvas";
import type { FsStorage } from "../storage/fs-storage.js";
import { resolveFfmpegPath } from "./movie-render.js";
import { resolveSkillsDir } from "./skills.js";

const HERE = path.dirname(fileURLToPath(import.meta.url));

export const videoQcCutSchema = z.object({
    label: z.string().min(1),
    start: z.number().min(0),
    end: z.number().min(0),
});

export const videoQcInspectInputSchema = z.object({
    nodeId: z.string().min(1).optional().describe("Canvas video node ID to inspect."),
    key: z.string().min(1).optional().describe("FsStorage media key (e.g. 'video:...') or '/api/storage/media/...' URL."),
    projectId: z.string().min(1).optional().describe("Optional canvas project ID to look up nodeId."),
    hookEndSec: z.number().min(0).optional().describe("Optional climax hook end timestamp in seconds (e.g. 4.5)."),
    cuts: z.array(videoQcCutSchema).optional().describe("Optional scene cut windows [{ label, start, end }]."),
});

export type VideoQcInspectInput = z.infer<typeof videoQcInspectInputSchema>;

export type VideoQcSheet = {
    filename: string;
    url: string;
    path: string;
};

export type VideoQcInspectResult = {
    ok: true;
    qcId: string;
    exitCode: number;
    audit: unknown;
    sheets: VideoQcSheet[];
    stdout: string;
    stderr: string;
};

function resolvePythonBin(storageDirectory?: string): string {
    const envPy = process.env.MUSE_PYTHON_PATH?.trim();
    if (envPy && existsSync(envPy)) return envPy;

    const candidates: string[] = [];
    if (storageDirectory) {
        candidates.push(path.resolve(storageDirectory, "..", "..", ".venv", "Scripts", "python.exe"));
        candidates.push(path.resolve(storageDirectory, "..", ".venv", "Scripts", "python.exe"));
    }
    candidates.push(path.resolve(HERE, "../../../../../../.venv/Scripts/python.exe"));
    candidates.push(path.resolve(process.cwd(), ".venv", "Scripts", "python.exe"));

    for (const candidate of candidates) {
        if (existsSync(candidate)) return candidate;
    }
    return "python";
}

function resolveFfprobePath(ffmpegBin: string): string {
    const envProbe = process.env.FFPROBE_BIN?.trim();
    if (envProbe && existsSync(envProbe)) return envProbe;
    if (path.isAbsolute(ffmpegBin)) {
        const sibling = path.join(path.dirname(ffmpegBin), process.platform === "win32" ? "ffprobe.exe" : "ffprobe");
        if (existsSync(sibling)) return sibling;
    }
    const repoProbe = path.resolve(HERE, "../../../../../../bin/ffprobe.exe");
    if (existsSync(repoProbe)) return repoProbe;
    return "ffprobe";
}

function resolveQcScriptPath(storageDirectory?: string): string {
    const envScript = process.env.MUSE_VIDEO_QC_SCRIPT?.trim();
    if (envScript && existsSync(envScript)) return envScript;
    return path.join(
        resolveSkillsDir(storageDirectory),
        "nam-drama-muse-v51",
        "02_Cong_Cu_Va_Scripts",
        "video_qc_gate.py",
    );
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

async function resolveVideoPath(
    storage: FsStorage,
    input: { nodeId?: string; key?: string; projectId?: string },
): Promise<string> {
    const candidateKeys: string[] = [];
    if (input.key) {
        if (path.isAbsolute(input.key) && existsSync(input.key)) return input.key;
        candidateKeys.push(normalizeMediaKey(input.key));
    }
    if (input.nodeId) {
        const node = await findNode(storage, input.nodeId, input.projectId);
        if (!node && candidateKeys.length === 0) {
            throw new Error(`Video nodeId '${input.nodeId}' not found in canvas projects.`);
        }
        if (node) {
            for (const k of extractMediaKeysFromNode(node)) {
                if (!candidateKeys.includes(k)) candidateKeys.push(k);
            }
        }
    }
    if (candidateKeys.length === 0) {
        throw new Error("At least one of 'nodeId' or 'key' is required.");
    }
    for (const key of candidateKeys) {
        const asset = await storage.resolveAssetFile("media", key);
        if (asset) return asset.filePath;
    }
    throw new Error(`Video media file not found in FsStorage (nodeId=${input.nodeId ?? ""}, key=${input.key ?? ""}).`);
}

function runPythonQc(
    pythonBin: string,
    args: string[],
    options: { cwd: string; env: NodeJS.ProcessEnv; signal?: AbortSignal },
): Promise<{ code: number; stdout: string; stderr: string }> {
    return new Promise((resolve, reject) => {
        execFile(
            pythonBin,
            args,
            {
                cwd: options.cwd,
                env: options.env,
                signal: options.signal,
                timeout: 180_000,
                maxBuffer: 25 * 1024 * 1024,
                windowsHide: true,
            },
            (error, stdout, stderr) => {
                if (error) {
                    const code = typeof (error as { code?: unknown }).code === "number" ? (error as { code: number }).code : 1;
                    if ((error as NodeJS.ErrnoException).code === "ENOENT") {
                        return reject(new Error(`Failed to launch Python (${pythonBin}): ${error.message}`));
                    }
                    return resolve({ code, stdout: String(stdout ?? ""), stderr: String(stderr ?? "") });
                }
                resolve({ code: 0, stdout: String(stdout ?? ""), stderr: String(stderr ?? "") });
            },
        );
    });
}

export async function runVideoQcInspect(
    storage: FsStorage,
    rawInput: unknown,
    signal?: AbortSignal,
): Promise<VideoQcInspectResult> {
    const input = videoQcInspectInputSchema.parse(rawInput ?? {});
    const videoPath = await resolveVideoPath(storage, input);
    const scriptPath = resolveQcScriptPath(storage.directory);
    if (!existsSync(scriptPath)) {
        throw new Error(`Video QC script not found at ${scriptPath}.`);
    }

    const qcId = `qc_${Date.now().toString(36)}_${randomUUID().slice(0, 6)}`;
    const outDir = path.join(storage.directory, "qc", qcId);
    await mkdir(outDir, { recursive: true });

    // Copy input video into outDir so video_qc_gate.py writes its .qc_audit.json inside outDir
    // instead of next to the FsStorage binary inside assets/media/.
    const stagedVideo = path.join(outDir, `input${path.extname(videoPath) || ".mp4"}`);
    await copyFile(videoPath, stagedVideo);

    const pythonBin = resolvePythonBin(storage.directory);
    const ffmpegBin = resolveFfmpegPath(storage.directory);
    const ffprobeBin = resolveFfprobePath(ffmpegBin);
    const binDir = path.isAbsolute(ffmpegBin) ? path.dirname(ffmpegBin) : path.resolve(HERE, "../../../../../../bin");
    const existingPath = process.env.PATH || process.env.Path || "";
    const nextPath = existingPath ? `${binDir}${path.delimiter}${existingPath}` : binDir;

    const env: NodeJS.ProcessEnv = {
        ...process.env,
        PATH: nextPath,
        Path: nextPath,
        FFMPEG_BIN: ffmpegBin,
        FFPROBE_BIN: ffprobeBin,
        PYTHONIOENCODING: "utf-8",
    };

    const args: string[] = [scriptPath, "inspect", stagedVideo, "--out-dir", outDir];
    if (input.hookEndSec !== undefined) {
        args.push("--hook-end-sec", String(input.hookEndSec));
    }
    if (input.cuts && input.cuts.length > 0) {
        const cutsPath = path.join(outDir, "cuts.json");
        await writeFile(cutsPath, JSON.stringify(input.cuts, null, 2), "utf8");
        args.push("--cuts-json", cutsPath);
    }

    const res = await runPythonQc(pythonBin, args, { cwd: outDir, env, signal });
    await rm(stagedVideo, { force: true }).catch(() => undefined);

    const entries = await readdir(outDir, { withFileTypes: true }).catch(() => []);
    let audit: unknown = null;
    const sheets: VideoQcSheet[] = [];

    for (const entry of entries) {
        if (!entry.isFile()) continue;
        const lower = entry.name.toLowerCase();
        const fullPath = path.join(outDir, entry.name);
        if (lower.endsWith(".qc_audit.json") || lower === "qc_audit.json") {
            const raw = await readFile(fullPath, "utf8").catch(() => null);
            if (raw) {
                try { audit = JSON.parse(raw); } catch { audit = raw; }
            }
        } else if (lower.endsWith(".jpg") || lower.endsWith(".jpeg") || lower.endsWith(".png")) {
            sheets.push({
                filename: entry.name,
                url: `/api/qc/${encodeURIComponent(qcId)}/file/${encodeURIComponent(entry.name)}`,
                path: fullPath,
            });
        }
    }
    sheets.sort((a, b) => a.filename.localeCompare(b.filename));

    // video_qc_gate.py writes the audit JSON to its vault (05_QC_Ho_So/audits/<stem>.qc_audit.json)
    // and prints `Audit JSON     : <path>` on stdout. Parse that path and copy into outDir.
    if (audit === null) {
        const match = res.stdout.match(/Audit JSON\s*:\s*(.+)/i);
        const reportedPath = match?.[1]?.trim();
        if (reportedPath && existsSync(reportedPath)) {
            const raw = await readFile(reportedPath, "utf8").catch(() => null);
            if (raw) {
                try { audit = JSON.parse(raw); } catch { audit = raw; }
                await writeFile(path.join(outDir, "qc_audit.json"), raw, "utf8").catch(() => undefined);
            }
        }
    }

    return {
        ok: true,
        qcId,
        exitCode: res.code,
        audit,
        sheets,
        stdout: res.stdout,
        stderr: res.stderr,
    };
}

const QC_MIME_BY_EXT: Record<string, string> = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".json": "application/json; charset=utf-8",
};

export function mountQcGate(app: Express, storage?: FsStorage): void {
    app.post("/api/qc/inspect", async (req, res) => {
        if (!storage) {
            return void res.status(503).json({ ok: false, error: { code: "STORAGE_UNAVAILABLE", message: "Storage not initialized." } });
        }
        const controller = new AbortController();
        res.once("close", () => { if (!res.writableEnded) controller.abort(); });
        try {
            const result = await runVideoQcInspect(storage, req.body, controller.signal);
            res.json(result);
        } catch (error) {
            const message = error instanceof Error ? error.message : String(error);
            const status = /not found|required|invalid/i.test(message) ? 400 : 500;
            res.status(status).json({ ok: false, error: { code: "VIDEO_QC_FAILED", message } });
        }
    });

    app.get("/api/qc/:qcId/file/:filename", async (req, res) => {
        if (!storage) {
            return void res.status(503).json({ ok: false, error: { code: "STORAGE_UNAVAILABLE", message: "Storage not initialized." } });
        }
        const { qcId, filename } = req.params;
        if (!/^[a-zA-Z0-9_-]{1,100}$/.test(qcId)) {
            return void res.status(400).json({ ok: false, error: { code: "INVALID_QC_ID", message: "Invalid qcId." } });
        }
        if (!filename || filename.includes("/") || filename.includes("\\") || filename.includes("..") || filename.includes("\0")) {
            return void res.status(400).json({ ok: false, error: { code: "INVALID_FILENAME", message: "Invalid filename." } });
        }
        const baseDir = path.resolve(storage.directory, "qc", qcId);
        const target = path.resolve(baseDir, filename);
        if (!target.startsWith(baseDir + path.sep) || !existsSync(target)) {
            return void res.status(404).json({ ok: false, error: { code: "QC_FILE_NOT_FOUND", message: `QC file '${filename}' not found.` } });
        }
        const ext = path.extname(filename).toLowerCase();
        const info = await stat(target);
        res.setHeader("Content-Type", QC_MIME_BY_EXT[ext] ?? "application/octet-stream");
        res.setHeader("Content-Length", String(info.size));
        res.setHeader("Cache-Control", "private, max-age=60");
        await pipeline(createReadStream(target), res);
    });
}
