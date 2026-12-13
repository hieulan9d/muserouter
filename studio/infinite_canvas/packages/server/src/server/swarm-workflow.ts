import { setTimeout as waitForImage } from "node:timers/promises";
import { MEDIA_WORKERS, runWithConcurrency } from "./swarm-concurrency.js";
import {chooseScene,listScenes,sceneChange} from "./swarm-scenes.js";
import { hasReferencePlan, prepareReferences, referenceRoot } from "./swarm-auto-references.js";
import { bindReferences } from "./swarm-references.js";
import { production, readBook } from "./swarm-production.js";
import { lanes } from "./swarm-lanes.js";
import { freezePack, freezeRun, saveJson } from "./swarm-snapshot.js";
import { execFile, spawn } from "node:child_process";
import { createHash, randomUUID } from "node:crypto";
import { createReadStream, createWriteStream, existsSync, readFileSync } from "node:fs";
import { copyFile, cp, rename, mkdir, readdir, readFile, rm, stat, writeFile } from "node:fs/promises";
import http, { type IncomingMessage } from "node:http";
import https from "node:https";
import path from "node:path";
import { pipeline } from "node:stream/promises";
import type { Express, Request, Response } from "express";
import { z } from "zod";
import type { ModelChannel } from "@infinite-canvas/shared/channels";
import type { FsStorage } from "../storage/fs-storage.js";
import { resolveAssetsDir } from "./audio-library.js";
import { hfCompose } from "./hyperframes.js";
import { resolveFfmpegPath } from "./movie-render.js";
import { runVideoQcInspect } from "./qc-gate.js";
import {
    getSwarmPackDetail,
    requireWorkflowRight,
    resolvePythonBin,
    resolveSwarmProjectsDir,
    resolveSwarmTemplatesDir,
    workflowSchema,
    type SwarmWorkflow,
    type SwarmWorkflowAgent,
    type SwarmWorkflowStep,
} from "./swarm-store.js";

// ---- Types ----

export type MuseAgentOverride = {
    baseUrl?: string;
    apiKey?: string;
    model?: string;
    temperature?: number;
};

export type SwarmProjectMeta = {
    teamNames?: Record<string,string>;
    id: string;
    name: string;
    packId: string;
    packName: string;
    packVersion: string;
    mode: "auto" | "gated";
    museOverrides: Record<string, MuseAgentOverride>;
    createdAt: string;
    updatedAt: string;
};

export type SwarmArtifact = {
    kind: "json" | "image" | "video" | "contact_sheet" | "qc_sheet" | "text";
    label: string;
    path: string; // relative to projectDir (e.g. runs/<runId>/S01.png)
    url: string;
    mimeType?: string;
};

export type SwarmStepState = {
    stepId: string;
    name: string;
    type: SwarmWorkflowStep["type"];
    agentId: string;
    agentName: string;
    status: "pending" | "running" | "waiting_gate" | "completed" | "failed" | "cancelled";
    startedAt?: string;
    finishedAt?: string;
    elapsedMs?: number;
    retryCount: number;
    logs: string[];
    artifacts: SwarmArtifact[];
    outputSummary?: string;
    error?: string;
    gateDecision?: { decision: "approve" | "reject"; feedback?: string; decidedAt: string };
};

export type CharacterProfile = {
    views?:{angle?:string;body?:string};
    locks?:string[];
    id: string;
    name: string;
    role: string;
    age?: string;
    appearance: string;
    outfit: string;
    voice?: string;
    notes?: string;
    imagePath?: string;
    imageUrl?: string;
    createdAt: string;
};

export type SampleVideoAnalysis = {
    summary: string;
    hookStyle: string;
    pacing: string;
    cameraStyle: string;
    scenesBreakdown: string[];
    suggestedBrief: string;
    rawText: string;
};

export type SampleVideoItem = {
    id: string;
    filename: string;
    path: string;
    url: string;
    durationSec?: number;
    width?: number;
    height?: number;
    contactSheetPath?: string;
    contactSheetUrl?: string;
    transcript?: string;
    analysis?: SampleVideoAnalysis;
    analyzedAt?: string;
    createdAt: string;
};

export type SwarmProjectData = {
    characters: CharacterProfile[];
    sampleVideos: SampleVideoItem[];
};

export type SwarmRunState = {
    referenceEpisode?:number;
    runId: string;
    projectId: string;
    title: string;
    brief: string;
    sceneCount: number;
    mode: "auto" | "gated";
    postEngine: "ffmpeg" | "hyperframes";
    sampleVideoId?: string;
    sceneCommands?:string[];
    manual?:boolean;
    priority?:number;
    commandId?:string;
    revision?: number;
    status: "interrupted" | "paused" | "queued" | "running" | "waiting_gate" | "completed" | "failed" | "cancelled";
    currentStepId: string | null;
    finalVideo?: string;
    createdAt: string;
    updatedAt: string;
    finishedAt?: string;
    error?: string;
    steps: SwarmStepState[];
};

type RunEventPayload = {
    sequence?:number;
    type: "snapshot" | "step_start" | "step_log" | "step_artifact" | "gate_waiting" | "step_done" | "run_done" | "run_error";
    timestamp: string;
    runId: string;
    projectId: string;
    stepId?: string;
    message?: string;
    artifact?: SwarmArtifact;
    run?: SwarmRunState;
};

type ActiveRunControl = {
    sequence?:number;
    pause?:boolean;
    controller: AbortController;
    listeners: Set<(ev: RunEventPayload) => void>;
    gateResolvers: Map<string, (decision: { decision: "approve" | "reject"; feedback?: string }) => void>;
};

const activeRuns = new Map<string, ActiveRunControl>();

// ---- Helpers ----

function isSafeId(id: string): boolean {
    return /^[a-zA-Z0-9_-]{1,100}$/.test(id);
}

function slugify(raw: string): string {
    const clean = raw
        .normalize("NFD")
        .replace(/[\u0300-\u036f]/g, "")
        .toLowerCase()
        .replace(/[^a-z0-9_-]+/g, "-")
        .replace(/^-+|-+$/g, "");
    return clean.slice(0, 48) || "swarm";
}

type ProjectsRegistry = Record<string, { dir: string }>;

function registryPath(storage: FsStorage): string {
    return path.join(resolveSwarmProjectsDir(storage.directory), "projects_registry.json");
}

function loadProjectsRegistrySync(storage: FsStorage): ProjectsRegistry {
    const rPath = registryPath(storage);
    if (!existsSync(rPath)) return {};
    try {
        const parsed = JSON.parse(readFileSync(rPath, "utf8")) as ProjectsRegistry;
        return parsed && typeof parsed === "object" ? parsed : {};
    } catch {
        return {};
    }
}

async function saveProjectsRegistry(storage: FsStorage, registry: ProjectsRegistry): Promise<void> {
    const rPath = registryPath(storage);
    await mkdir(path.dirname(rPath), { recursive: true });
    await writeFile(rPath, JSON.stringify(registry, null, 2), "utf8");
}

function projectDir(storage: FsStorage, projectId: string): string {
    if (!isSafeId(projectId)) throw new Error(`Invalid projectId '${projectId}'.`);
    const registry = loadProjectsRegistrySync(storage);
    const registered = registry[projectId]?.dir;
    if (registered && registered.trim()) {
        return path.resolve(registered.trim());
    }
    const root = resolveSwarmProjectsDir(storage.directory);
    const dir = path.resolve(root, projectId);
    if (!dir.startsWith(path.resolve(root) + path.sep)) throw new Error("Invalid project path.");
    return dir;
}

function pickFolderWindows(): Promise<{ ok: true; path: string | null; cancelled: boolean }> {
    if (process.platform !== "win32") {
        return Promise.resolve({ ok: true, path: null, cancelled: true });
    }
    const psScript = [
        "Add-Type -AssemblyName System.Windows.Forms",
        "$owner = New-Object System.Windows.Forms.Form",
        "$owner.TopMost = $true",
        "$owner.StartPosition = 'CenterScreen'",
        "$owner.ShowInTaskbar = $false",
        "$owner.Opacity = 0",
        "$owner.Show()",
        "$dlg = New-Object System.Windows.Forms.FolderBrowserDialog",
        "$dlg.Description = 'Chon thu muc luu du an Da Agent (Muse Studio)'",
        "$dlg.ShowNewFolderButton = $true",
        "$res = $dlg.ShowDialog($owner)",
        "$owner.Close()",
        "$owner.Dispose()",
        "if ($res -eq [System.Windows.Forms.DialogResult]::OK -and $dlg.SelectedPath) { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8; Write-Output $dlg.SelectedPath }",
    ].join("; ");

    return new Promise((resolve, reject) => {
        execFile(
            "powershell.exe",
            ["-NoProfile", "-STA", "-Command", psScript],
            { timeout: 120_000, windowsHide: true },
            (err, stdout) => {
                if (err) return reject(new Error(`Không mở được hộp thoại chọn thư mục: ${err.message}`));
                const picked = String(stdout ?? "").trim();
                if (!picked) return resolve({ ok: true, path: null, cancelled: true });
                resolve({ ok: true, path: picked, cancelled: false });
            },
        );
    });
}

function fileUrl(projectId: string, relPath: string): string {
    return `/api/swarm/projects/${encodeURIComponent(projectId)}/file?path=${encodeURIComponent(relPath.replace(/\\/g, "/"))}`;
}

function openFolderInOs(dirPath: string): void {
    const command = process.platform === "darwin" ? "open" : process.platform === "win32" ? "explorer.exe" : "xdg-open";
    spawn(command, [dirPath], { detached: true, stdio: "ignore" }).unref();
}

const MIME_MAP: Record<string, string> = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".mp4": "video/mp4",
    ".webm": "video/webm",
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".json": "application/json; charset=utf-8",
    ".md": "text/markdown; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
    ".ass": "text/plain; charset=utf-8",
};

function httpRequestRaw(
    method: "GET" | "POST",
    targetUrl: string,
    headers: Record<string, string>,
    body: Buffer | string | undefined,
    signal: AbortSignal,
    timeoutMs = 240_000,
): Promise<{ status: number; headers: Record<string, string | string[] | undefined>; data: Buffer }> {
    return new Promise((resolve, reject) => {
        const parsed = new URL(targetUrl);
        const transport = parsed.protocol === "https:" ? https : http;
        const payload = typeof body === "string" ? Buffer.from(body, "utf8") : body;
        const reqHeaders: Record<string, string> = { ...headers };
        if (payload) reqHeaders["content-length"] = String(payload.length);

        const req = transport.request(
            parsed,
            { method, headers: reqHeaders, timeout: timeoutMs },
            (res: IncomingMessage) => {
                const chunks: Buffer[] = [];
                res.setTimeout(timeoutMs, () => res.destroy(new Error(`Upstream response timed out (${timeoutMs}ms)`)));
                res.on("data", (c: Buffer | string) => chunks.push(typeof c === "string" ? Buffer.from(c) : c));
                res.on("end", () => resolve({ status: res.statusCode ?? 500, headers: res.headers, data: Buffer.concat(chunks) }));
                res.on("error", reject);
            },
        );
        req.setTimeout(timeoutMs, () => req.destroy(new Error(`Upstream request timed out (${timeoutMs}ms)`)));
        const onAbort = () => req.destroy(new Error("Cancelled"));
        if (signal.aborted) { onAbort(); return; }
        signal.addEventListener("abort", onAbort, { once: true });
        req.once("close", () => signal.removeEventListener("abort", onAbort));
        req.once("error", reject);
        if (payload) req.write(payload);
        req.end();
    });
}

async function resolveMuseConnection(
    storage: FsStorage,
    project: SwarmProjectMeta,
    agentId: string,
    kind: "chat" | "image" | "video",
): Promise<{ baseUrl: string; apiKey: string; model: string; temperature: number }> {
    const defaultModel = kind === "chat" ? "muse-chat" : kind === "image" ? "muse-image" : "muse-video";
    let baseUrl = (process.env.MUSE2API_URL || "http://127.0.0.1:18610").replace(/\/+$/, "");
    let apiKey = (process.env.MUSE2API_API_KEY || "sk-muse2api-local-secret").trim();

    const saved = await storage.read<ModelChannel[]>("privateChannels", "channels");
    if (saved?.value) {
        for (const ch of saved.value) {
            for (const grp of ch.groups ?? []) {
                const hasMuse = grp.id === "muse-default" || grp.models?.some((m) => m.name.startsWith("muse-"));
                if (hasMuse && ch.baseUrl && grp.apiKey) {
                    baseUrl = ch.baseUrl.replace(/\/+$/, "");
                    apiKey = grp.apiKey;
                    break;
                }
            }
        }
    }

    const override = project.museOverrides?.[agentId];
    if (override?.baseUrl?.trim()) baseUrl = override.baseUrl.trim().replace(/\/+$/, "");
    if (override?.apiKey?.trim()) apiKey = override.apiKey.trim();

    let model = override?.model?.trim() || defaultModel;
    // Enforce strict Muse-only models
    if (kind === "image" && model !== "muse-image") model = "muse-image";
    if (kind === "video" && model !== "muse-video") model = "muse-video";
    if (kind === "chat" && !model.startsWith("muse-")) model = "muse-chat";

    const temperature = typeof override?.temperature === "number" ? override.temperature : 0.7;
    return { baseUrl, apiKey, model, temperature };
}

function buildV1Url(baseUrl: string, suffix: string): string {
    const clean = baseUrl.replace(/\/+$/, "");
    return clean.endsWith("/v1") ? `${clean}${suffix}` : `${clean}/v1${suffix}`;
}

function repairJsonQuotes(raw: string): string {
    // Fix unescaped double quotes inside JSON string values and trailing commas
    let s = raw.replace(/,\s*([}\]])/g, "$1");
    let out = "";
    let inString = false;
    let escaped = false;
    for (let i = 0; i < s.length; i++) {
        const ch = s[i];
        if (!inString) {
            if (ch === "\"") inString = true;
            out += ch;
            continue;
        }
        if (escaped) {
            out += ch;
            escaped = false;
            continue;
        }
        if (ch === "\\") {
            out += ch;
            escaped = true;
            continue;
        }
        if (ch === "\n") { out += "\\n"; continue; }
        if (ch === "\r") { continue; }
        if (ch === "\"") {
            // Check if this quote legitimately terminates the JSON string
            let j = i + 1;
            while (j < s.length && (s[j] === " " || s[j] === "\t" || s[j] === "\r" || s[j] === "\n")) j++;
            const next = s[j];
            if (next === undefined || next === ":" || next === "," || next === "}" || next === "]") {
                inString = false;
                out += ch;
            } else {
                // Unescaped quote inside a string value (e.g. Vietnamese dialogue inside vprompt) -> convert to single quote
                out += "'";
            }
            continue;
        }
        out += ch;
    }
    return out;
}

function parseJsonTolerantly(rawText: string): unknown {
    const trimmed = rawText.trim();
    if (!trimmed) return null;
    const candidates: string[] = [trimmed];

    const fenceMatch = trimmed.match(/```(?:json)?\s*([\s\S]*?)```/i);
    if (fenceMatch) candidates.unshift(fenceMatch[1].trim());

    const noPrefix = trimmed.replace(/^json\s+/i, "");
    candidates.push(noPrefix);

    const firstBrace = noPrefix.indexOf("{");
    const lastBrace = noPrefix.lastIndexOf("}");
    if (firstBrace >= 0 && lastBrace > firstBrace) {
        candidates.push(noPrefix.slice(firstBrace, lastBrace + 1));
    }

    for (const cand of candidates) {
        try { return JSON.parse(cand); } catch { /* continue */ }
        try { return JSON.parse(repairJsonQuotes(cand)); } catch { /* continue */ }
    }
    return null;
}

const qcReportSchema = z.object({
    score: z.number().min(0).max(100),
    hard_fails: z.array(z.unknown()),
    notes: z.string().trim().min(1),
    verdict: z.enum(["PASS", "FAIL"]),
    redo_shots: z.array(z.string()).optional(),
});

export async function requestQcReport(
    request: (correction: string) => Promise<string>,
    log: (message: string) => Promise<void>,
    signal: AbortSignal,
) {
    let reason = "";
    for (let attempt = 0; attempt < 2; attempt++) {
        signal.throwIfAborted();
        const correction = attempt ? "Lần trước " + reason + ". Hãy chấm lại từ ảnh và chỉ trả một đối tượng JSON hoàn chỉnh." : "";
        let response: string;
        try {
            response = await request(correction);
        } catch (error) {
            signal.throwIfAborted();
            if (attempt || !(error instanceof Error) || !/socket hang up|ECONNRESET|timed out|QC API HTTP (502|503|504)/i.test(error.message)) throw error;
            await log("QC bị ngắt kết nối. Thử lại một lần từ bảng ảnh đã lưu.");
            await new Promise(resolve => setTimeout(resolve, 2000));
            signal.throwIfAborted();
            response = await request(correction);
        }
        signal.throwIfAborted();
        let content: unknown;
        try {
            content = JSON.parse(response)?.choices?.[0]?.message?.content;
        } catch (error) {
            if (!(error instanceof SyntaxError)) throw error;
        }
        if (Array.isArray(content)) {
            content = content.map(part => typeof part === "string" ? part : part?.text ?? "").join("");
        }
        const parsed = typeof content === "string" ? parseJsonTolerantly(content) : content;
        const result = qcReportSchema.safeParse(parsed);
        if (result.success) return result.data;
        const fields = result.error.issues.map(issue => issue.path.join(".")).filter(Boolean);
        reason = fields.length ? "báo cáo thiếu hoặc sai trường " + fields.join(", ")
            : "không đọc được báo cáo JSON từ phản hồi của AI";
        if (!attempt) await log("QC: " + reason + ". Đang thử lại một lần với cùng bảng ảnh.");
    }
    throw new Error("Chưa thể duyệt vì " + reason + ". Ảnh đã lưu. Hãy chạy lại riêng bước kiểm duyệt.");
}

async function loadAgentPrompt(projDir: string, agent: SwarmWorkflowAgent, gate?: "gate1" | "gate2"): Promise<string> {
    const folder = path.resolve(projDir, agent.folder);
    const parts: string[] = [];
    if (agent.profile) {
        const {personality, specialties, workingStyle}=agent.profile;
        const displayName=agent.name;
        parts.push("Phong cách tham khảo, không thay đổi hợp đồng JSON hay quyền: " + JSON.stringify({displayName,personality,specialties,workingStyle}));
    }
    for (const fname of ["AGENT.md", "SKILL.md"]) {
        const p = path.join(folder, fname);
        if (existsSync(p)) {
            parts.push(await readFile(p, "utf8"));
            break;
        }
    }
    const skillsDir = path.join(folder, "skills");
    if (existsSync(skillsDir)) {
        const entries = await readdir(skillsDir, { withFileTypes: true }).catch(() => []);
        entries.sort((a, b) => a.name.localeCompare(b.name));
        const modules: string[] = [];
        for (const e of entries) {
            if (e.isDirectory() && gate && /^gate[12]/.test(e.name) && !e.name.startsWith(gate)) continue;
            const file = e.isDirectory() ? path.join(skillsDir, e.name, "SKILL.md") : path.join(skillsDir, e.name);
            if ((e.isDirectory() || (e.isFile() && e.name.endsWith(".md"))) && existsSync(file)) {
                modules.push(e.name + "\n" + await readFile(file, "utf8"));
            }
        }
        const budget = Math.floor(16000 / Math.max(1, modules.length));
        for (const doc of modules) parts.push(doc.slice(0, budget));
    }
    return parts.join("\n\n---\n\n").trim();
}

function normalizeImageSizeForMuse(aspectRatio?: string, size?: string): { ratio: "9:16" | "16:9" | "1:1"; pixels: string } {
    const raw = (aspectRatio || size || "9:16").trim().toLowerCase();
    if (raw === "16:9" || raw === "1536x864") return { ratio: "16:9", pixels: "1536x864" };
    if (raw === "1:1" || raw === "1024x1024") return { ratio: "1:1", pixels: "1024x1024" };
    return { ratio: "9:16", pixels: "1152x2016" };
}

function resolveFfprobeBin(ffmpegBin: string): string {
    const envBin = process.env.FFPROBE_BIN?.trim();
    if (envBin && existsSync(envBin)) return envBin;
    if (path.isAbsolute(ffmpegBin)) {
        const sibling = path.join(path.dirname(ffmpegBin), process.platform === "win32" ? "ffprobe.exe" : "ffprobe");
        if (existsSync(sibling)) return sibling;
    }
    return "ffprobe";
}

function resolvePackScriptPath(pDir: string, packDir: string, relScript: string): string {
    const clean = relScript.trim().replace(/\\/g, "/");
    if (!clean || clean.startsWith("/") || clean.includes("..") || clean.includes("\0") || /^[a-zA-Z]:/.test(clean)) {
        throw new Error(`Invalid scriptPath '${relScript}'.`);
    }
    const inProj = path.resolve(pDir, clean);
    if (inProj.startsWith(path.resolve(pDir) + path.sep) && existsSync(inProj)) return inProj;
    const inPack = path.resolve(packDir, clean);
    if (inPack.startsWith(path.resolve(packDir) + path.sep) && existsSync(inPack)) return inPack;
    throw new Error(`Script '${relScript}' not found in project or pack directory.`);
}

function expandTemplate(raw: string, vars: Record<string, string>): string {
    return raw.replace(/\{\{(\w+)\}\}/g, (_m, k: string) => (k in vars ? vars[k] : `{{${k}}}`));
}

function runScriptStreaming(
    cmd: string,
    args: string[],
    options: { cwd: string; env: NodeJS.ProcessEnv; signal: AbortSignal },
    onLine: (line: string) => void,
): Promise<void> {
    return new Promise((resolve, reject) => {
        const child = spawn(cmd, args, {
            cwd: options.cwd,
            env: options.env,
            stdio: ["ignore", "pipe", "pipe"],
            windowsHide: true,
        });
        let stderrTail = "";
        let outBuf = "";
        let errBuf = "";

        const flushBuf = (buf: string, isErr: boolean): string => {
            const parts = buf.split(/\r?\n/);
            const rem = parts.pop() ?? "";
            for (const line of parts) {
                const trimmed = line.trim();
                if (!trimmed) continue;
                if (isErr) stderrTail = `${stderrTail}\n${trimmed}`.slice(-2000);
                onLine(trimmed);
            }
            return rem;
        };

        child.stdout.on("data", (chunk: Buffer) => {
            outBuf = flushBuf(outBuf + chunk.toString("utf8"), false);
        });
        child.stderr.on("data", (chunk: Buffer) => {
            errBuf = flushBuf(errBuf + chunk.toString("utf8"), true);
        });

        const onAbort = () => {
            try { child.kill("SIGKILL"); } catch { /* ignore */ }
            reject(new Error("Script execution cancelled."));
        };
        if (options.signal.aborted) { onAbort(); return; }
        options.signal.addEventListener("abort", onAbort, { once: true });

        child.on("error", (err) => {
            options.signal.removeEventListener("abort", onAbort);
            reject(new Error(`Failed to start script: ${err.message}`));
        });
        child.on("close", (code) => {
            options.signal.removeEventListener("abort", onAbort);
            if (outBuf.trim()) onLine(outBuf.trim());
            if (errBuf.trim()) {
                stderrTail = `${stderrTail}\n${errBuf.trim()}`.slice(-2000);
                onLine(errBuf.trim());
            }
            if (code !== 0) {
                return reject(new Error(`Script exited with code ${code}: ${stderrTail.trim().slice(-600)}`));
            }
            resolve();
        });
    });
}

async function scanDirArtifacts(
    pDir: string,
    scanRoot: string,
    projectId: string,
): Promise<SwarmArtifact[]> {
    if (!existsSync(scanRoot)) return [];
    const results: SwarmArtifact[] = [];
    const skipDirs = new Set(["build", "build_v52", "build_tmp", "__pycache__", "clips_raw"]);

    async function walk(dir: string): Promise<void> {
        const entries = await readdir(dir, { withFileTypes: true }).catch(() => []);
        entries.sort((a, b) => a.name.localeCompare(b.name));
        for (const e of entries) {
            const full = path.join(dir, e.name);
            if (e.isDirectory()) {
                if (!skipDirs.has(e.name.toLowerCase())) await walk(full);
                continue;
            }
            const lower = e.name.toLowerCase();
            if (lower.startsWith("_")) continue;
            const ext = path.extname(lower);
            if (![".png", ".jpg", ".jpeg", ".webp", ".mp4", ".json"].includes(ext)) continue;
            const rel = path.relative(pDir, full).replace(/\\/g, "/");
            let kind: SwarmArtifact["kind"] = "json";
            if (ext === ".mp4") kind = "video";
            else if ([".png", ".jpg", ".jpeg", ".webp"].includes(ext)) {
                if (lower.includes("qc_")) kind = "qc_sheet";
                else if (lower.includes("check_kf")) kind = "contact_sheet";
                else kind = "image";
            }
            results.push({
                kind,
                label: e.name,
                path: rel,
                url: fileUrl(projectId, rel),
                mimeType: MIME_MAP[ext],
            });
        }
    }

    await walk(scanRoot);
    return results;
}

function execProcess(cmd: string, args: string[], cwd: string, signal?: AbortSignal): Promise<{ stdout: string; stderr: string }> {
    return new Promise((resolve, reject) => {
        execFile(cmd, args, { cwd, signal, timeout: 300_000, maxBuffer: 25 * 1024 * 1024, windowsHide: true }, (err, stdout, stderr) => {
            if (err) return reject(new Error(String(stderr || stdout || err.message).trim().slice(-1000)));
            resolve({ stdout: String(stdout ?? ""), stderr: String(stderr ?? "") });
        });
    });
}

function ledgerEntries(value: unknown): Record<string, unknown>[] {
    const rows = Array.isArray(value) ? value : (value as { episodes?: unknown })?.episodes;
    if (!Array.isArray(rows)) throw Error("Sổ đa dạng không đúng định dạng. Hãy kiểm tra SERIES_VARIETY_LEDGER.json.");
    return rows;
}

export async function checkGateVariety(project: string, run: string, python: string, signal: AbortSignal, blueprint = path.join(run, "01_blueprint", "episode_blueprint.json")) {
    const tool = path.join(run, ".snapshot", "pack", "02_Cong_Cu_Va_Scripts", "variety_ledger_tool.py");
    const ledger = path.join(project, "SERIES_VARIETY_LEDGER.json");
    const reports = path.join(run, "04_qc_reports");
    await mkdir(reports, { recursive: true });
    if (!existsSync(tool) || !existsSync(blueprint)) throw Error("Gate 1 thiếu công cụ đa dạng hoặc kịch bản phân cảnh.");
    if (!existsSync(ledger)) await execProcess(python, ["-X", "utf8", tool, "init", ledger], run, signal);
    const rows = ledgerEntries(JSON.parse(await readFile(ledger, "utf8")));
    const input = path.join(reports, "variety_input.json");
    await saveJson(input, { episodes: rows.map(row => ({ ...row, episode_id: row.episode_id || row.runId })) });
    const args = ["-X", "utf8", tool, "check", "--ledger", input, "--blueprint", blueprint];
    const report = await new Promise<Record<string, unknown>>((resolve, reject) => {
        execFile(python, args, { cwd: run, signal, windowsHide: true, timeout: 30000 }, (err, stdout) => {
            if (err && err.code !== 2) return reject(Error("Không chạy được kiểm tra đa dạng cho Gate 1."));
            try { resolve(JSON.parse(stdout)); }
            catch { reject(Error("Công cụ đa dạng không trả báo cáo JSON hợp lệ.")); }
        });
    });
    await saveJson(path.join(reports, "variety_check.json"), report);
    if (report.ok !== true || report.status !== "PASS") {
        throw Error("Kiểm tra đa dạng chưa đạt: " + JSON.stringify(report.violations));
    }
    return report;
}

export async function stageKeyframeRepair(run: string, requested: string[]) {
    const blueprint = "01_blueprint/episode_blueprint.json";
    const bp = JSON.parse(await readFile(path.join(run, blueprint), "utf8"));
    const ids = z.array(z.string().regex(/^[A-Za-z0-9_-]+$/)).parse(bp.shots.map((s: {id:string}) => s.id));
    const targets = new Set(requested);
    if (!targets.size || requested.some(id => !ids.includes(id))) throw Error("QC chưa chỉ rõ mã cảnh cần vẽ lại.");
    const root = path.join(run, "versions", "gate1-" + randomUUID());
    const staged = path.join(root, "revised");
    const files = [...ids.map(id => "02_keyframes/kf_" + id + ".jpg"), "02_keyframes/Check_KFs.jpg", blueprint];
    const changed = new Set([...requested.map(id => "02_keyframes/kf_" + id + ".jpg"), "02_keyframes/Check_KFs.jpg", blueprint]);
    for (const file of files) {
        await mkdir(path.dirname(path.join(staged, file)), {recursive:true});
        await mkdir(path.dirname(path.join(root, "original", file)), {recursive:true});
        await copyFile(path.join(run, file), path.join(root, "original", file));
        if (!changed.has(file) || file === blueprint) await copyFile(path.join(run, file), path.join(staged, file));
    }
    return {
        staged, targets, inputs: referenceRoot(run, bp.shots),
        async publish() {
            for (const file of changed) {
                if (!(await stat(path.join(staged, file))).size) throw Error("Thiếu kết quả sửa ảnh " + file);
            }
            const updated = JSON.parse(await readFile(path.join(staged, blueprint), "utf8"));
            const next = referenceRoot(run, updated.shots);
            const prev = referenceRoot(run, bp.shots);
            if (existsSync(prev) && !existsSync(next)) await cp(prev, next, {recursive:true});
            try {
                for (const file of changed) await copyFile(path.join(staged, file), path.join(run, file));
            } catch (error) {
                for (const file of changed) await copyFile(path.join(root, "original", file), path.join(run, file));
                throw error;
            }
        },
    };
}

async function buildContactSheet(imagePaths: string[], outPath: string, storageDir: string, signal: AbortSignal): Promise<boolean> {
    if (imagePaths.length === 0) return false;
    const py = resolvePythonBin(storageDir);
    const pyCode = [
        "import sys, math",
        "from PIL import Image, ImageDraw",
        "out = sys.argv[1]",
        "paths = sys.argv[2:]",
        "cols = min(3, max(1, len(paths)))",
        "rows = math.ceil(len(paths) / cols)",
        "tw, th = 360, 640",
        "im0 = Image.open(paths[0])",
        "if im0.width > im0.height: tw, th = 640, 360",
        "elif abs(im0.width - im0.height) < 32: tw, th = 480, 480",
        "sheet = Image.new('RGB', (cols * tw, rows * th), (18, 18, 22))",
        "draw = ImageDraw.Draw(sheet)",
        "for i, p in enumerate(paths):",
        "    img = Image.open(p).convert('RGB').resize((tw, th))",
        "    x = (i % cols) * tw; y = (i // cols) * th",
        "    sheet.paste(img, (x, y))",
        "    draw.rectangle([x+8, y+8, x+110, y+40], fill=(0,0,0))",
        "    draw.text((x+16, y+16), f'S{i+1:02d}', fill=(255,220,90))",
        "sheet.save(out, 'JPEG', quality=88)",
    ].join("\n");
    try {
        await execProcess(py, ["-c", pyCode, outPath, ...imagePaths], path.dirname(outPath), signal);
        return existsSync(outPath);
    } catch {
        return false;
    }
}

async function concatVideosWithFfmpeg(
    clipPaths: string[],
    captions: string[],
    outPath: string,
    aspectRatio: "9:16" | "16:9" | "1:1",
    storageDir: string,
    signal: AbortSignal,
) {
    const ffmpeg = resolveFfmpegPath(storageDir);
    const workDir = path.dirname(outPath);
    const bpPath = path.join(workDir, "blueprint.json");
    const bp = existsSync(bpPath) ? JSON.parse(await readFile(bpPath, "utf8")) : {};
    const question = aspectRatio === "9:16" && typeof bp.cta_question === "string"
        ? bp.cta_question.replace(/[{}\\\r\n]/g, " ").trim() : "";
    const dims = aspectRatio === "16:9" ? { w: 1280, h: 720 } : aspectRatio === "1:1" ? { w: 1024, h: 1024 } : question ? { w: 1080, h: 1920 } : { w: 720, h: 1280 };

    // Probe each clip for duration + audio presence
    const probed: Array<{ dur: number; hasAudio: boolean }> = [];
    for (const cpPath of clipPaths) {
        const probe = await execProcess(resolveFfprobeBin(ffmpeg),
            ["-v", "error", "-show_entries", "stream=codec_type:format=duration", "-of", "json", cpPath], workDir, signal);
        const info = JSON.parse(probe.stdout);
        const dur = Number(info.format?.duration);
        if (!Number.isFinite(dur) || dur <= 0) throw Error("Không đọc được thời lượng " + path.basename(cpPath));
        const hasAudio = info.streams.some((s: {codec_type:string}) => s.codec_type === "audio");
        probed.push({ dur, hasAudio });
    }

    // Build simple UTF-8 ASS subtitles if captions exist
    const nonEmptyCaptions = !!question || captions.some((c) => c.trim().length > 0);
    if (nonEmptyCaptions) {
        const formatT = (sec: number) => {
            const cs = Math.round(Math.max(0, sec) * 100);
            const h = Math.floor(cs / 360000);
            const m = Math.floor((cs % 360000) / 6000);
            const s = Math.floor((cs % 6000) / 100);
            const c = cs % 100;
            return `${h}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}.${String(c).padStart(2, "0")}`;
        };
        const lines = [
            "[Script Info]",
            "ScriptType: v4.00+",
            `PlayResX: ${dims.w}`,
            `PlayResY: ${dims.h}`,
            "WrapStyle: 0",
            "",
            "[V4+ Styles]",
            "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
            `Style: Sub,Segoe UI,${question ? 54 : dims.h > dims.w ? 38 : 36},&H00FFFFFF,&H000000FF,&H00101010,&H80000000,-1,0,0,0,100,100,0,0,1,2.5,1.5,2,54,54,${question ? 174 : dims.h > dims.w ? 95 : 44},1`,
            "",
            "[Events]",
            "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
        ];
        let cursor = 0;
        for (let i = 0; i < clipPaths.length; i++) {
            const cap = (captions[i] || "").trim().replace(/\r?\n/g, "\\N");
            const d = probed[i].dur;
            if (cap) {
                lines.push(`Dialogue: 0,${formatT(cursor + 0.1)},${formatT(cursor + d - 0.1)},Sub,,0,0,0,,{\\an2\\fad(150,150)}${cap}`);
            }
            cursor += d;
        }
        if (question) {
            const window = formatT(cursor) + "," + formatT(cursor + 2.5);
            lines.push(`Dialogue: 1,${window},Sub,,0,0,0,,{\\an5\\pos(540,880)\\fs64\\fad(140,0)}${question}`);
            lines.push(`Dialogue: 1,${window},Sub,,0,0,0,,{\\an5\\pos(540,1060)\\fs42\\c&H91D9FF&\\fad(180,0)}Bình luận  ·  Theo dõi kênh`);
        }
        await writeFile(path.join(workDir, "captions.ass"), "\uFEFF" + lines.join("\r\n") + "\r\n", "utf8");
    }

    // Optional BGM from studio/assets/bgm/
    const bgmDir = path.join(resolveAssetsDir(storageDir), "bgm");
    const bgmCandidates = ["dram_quiet_tension.mp3", "cinematic_epic.mp3", "gentle_piano.mp3"];
    const bgmPath = bgmCandidates.map((f) => path.join(bgmDir, f)).find((p) => existsSync(p)) ?? null;
    const totalDur = probed.reduce((acc, p) => acc + p.dur, 0);

    const args: string[] = ["-hide_banner", "-y"];
    for (const p of clipPaths) args.push("-i", p);
    if (bgmPath) args.push("-stream_loop", "-1", "-i", bgmPath);

    const filters: string[] = [];
    for (let i = 0; i < clipPaths.length; i++) {
        const fit = question ? `increase,crop=${dims.w}:${dims.h}` : `decrease,pad=${dims.w}:${dims.h}:(ow-iw)/2:(oh-ih)/2:black`;
        filters.push(`[${i}:v]scale=${dims.w}:${dims.h}:force_original_aspect_ratio=${fit},setsar=1,fps=30,format=yuv420p[v${i}]`);
        if (probed[i].hasAudio) {
            filters.push(`[${i}:a]aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo[a${i}]`);
        } else {
            filters.push(`anullsrc=r=44100:cl=stereo:d=${probed[i].dur.toFixed(3)}[a${i}]`);
        }
    }
    const concatIn = clipPaths.map((_, i) => `[v${i}][a${i}]`).join("");
    filters.push(`${concatIn}concat=n=${clipPaths.length}:v=1:a=1[vcat][acat]`);
    const vOut = nonEmptyCaptions ? "vsub" : "vcat";
    const endCard = question ? `tpad=stop_mode=clone:stop_duration=2.5,drawbox=w=iw:h=ih:color=black@0.62:t=fill:enable='gte(t,${totalDur.toFixed(3)})',` : "";
    if (nonEmptyCaptions) filters.push(`[vcat]${endCard}ass=captions.ass[vsub]`);

    if (bgmPath) {
        const bgmIdx = clipPaths.length;
        const fadeStart = Math.max(0, totalDur - 1.5);
        filters.push(`[${bgmIdx}:a]atrim=0:${totalDur.toFixed(3)},asetpts=PTS-STARTPTS,aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo,volume=0.22,afade=t=out:st=${fadeStart.toFixed(3)}:d=1.5[bgm]`);
        filters.push(`[acat][bgm]amix=inputs=2:duration=first:dropout_transition=0:normalize=0,alimiter=limit=0.95[aout]`);
    } else {
        filters.push(`[acat]alimiter=limit=0.95[aout]`);
    }

    args.push(
        "-filter_complex", filters.join(";"),
        "-map", `[${vOut}]`,
        "-map", "[aout]",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p", "-profile:v", "main",
        "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-movflags", "+faststart",
        question ? "premix.mp4" : path.basename(outPath),
    );
    await execProcess(ffmpeg, args, workDir, signal);
    if (question) {
        const norm = "loudnorm=I=-14:TP=-1:LRA=7";
        const pass = await execProcess(ffmpeg, ["-nostats", "-i", "premix.mp4", "-vn", "-af", norm + ":print_format=json", "-f", "null", "-"], workDir, signal);
        const m = JSON.parse(pass.stderr.slice(pass.stderr.lastIndexOf("{"), pass.stderr.lastIndexOf("}") + 1));
        const filter = norm + `:measured_I=${m.input_i}:measured_TP=${m.input_tp}:measured_LRA=${m.input_lra}:measured_thresh=${m.input_thresh}:offset=${m.target_offset}:linear=true,apad=pad_dur=2.5`;
        await execProcess(ffmpeg, ["-y", "-i", "premix.mp4", "-c:v", "copy", "-af", filter, "-ar", "48000", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", path.basename(outPath)], workDir, signal);
        await execProcess(ffmpeg, ["-y", "-sseof", "-2.4", "-i", path.basename(outPath), "-vf", "fps=5/2,scale=270:480,tile=6x1", "-frames:v", "1", "QC_ENDCARD_6FRAMES_STRIP.jpg"], workDir, signal);
        await rm(path.join(workDir, "premix.mp4"), {force:true});
    }
    let end = 0;
    const cuts = probed.map(({ dur }, i) => {
        const start = end;
        end += dur;
        return { label: "S" + String(i + 1).padStart(2, "0"), start, end };
    });
    if (question) cuts.push({label:"CTA", start:end, end:end+2.5});
    return cuts;
}

// ---- Project CRUD ----

export async function listSwarmProjects(storage: FsStorage) {
    const root = resolveSwarmProjectsDir(storage.directory);
    const registry = loadProjectsRegistrySync(storage);
    const candidateDirs = new Map<string, string>();

    const entries = await readdir(root, { withFileTypes: true }).catch(() => []);
    for (const entry of entries) {
        if (!entry.isDirectory()) continue;
        candidateDirs.set(entry.name, path.join(root, entry.name));
    }
    for (const [regId, regVal] of Object.entries(registry)) {
        if (regVal?.dir && existsSync(regVal.dir)) {
            candidateDirs.set(regId, path.resolve(regVal.dir));
        }
    }

    const projects: Array<SwarmProjectMeta & { projectDir: string; runCount: number; inputCount: number }> = [];
    const seenIds = new Set<string>();

    for (const pDir of candidateDirs.values()) {
        const metaRaw = await readFile(path.join(pDir, "project.json"), "utf8").catch(() => null);
        if (!metaRaw) continue;
        try {
            const meta = JSON.parse(metaRaw) as SwarmProjectMeta;
            if (seenIds.has(meta.id)) continue;
            seenIds.add(meta.id);
            const runs = await readdir(path.join(pDir, "runs")).catch(() => []);
            const inputs = await readdir(path.join(pDir, "inputs")).catch(() => []);
            projects.push({ ...meta, projectDir: pDir, runCount: runs.length, inputCount: inputs.length });
        } catch {
            continue;
        }
    }
    projects.sort((a, b) => (b.updatedAt??"").localeCompare(a.updatedAt??""));
    return { projectsDir: root, projects };
}

export async function createSwarmProject(
    storage: FsStorage,
    rawInput: unknown,
) {
    const body = z.object({
        name: z.string().min(1).max(120),
        packId: z.string().min(1),
        mode: z.enum(["auto", "gated"]).optional().default("gated"),
        saveDir: z.string().optional(),
    }).parse(rawInput ?? {});

    const pack = await getSwarmPackDetail(body.packId, storage.directory);
    if (!pack.licensed) {
        throw new Error(`Skill Pack '${body.packId}' yêu cầu kích hoạt License Key trước khi tạo dự án.`);
    }

    if (!pack.validation.valid) throw new Error(pack.validation.errors.join("; "));
    await requireWorkflowRight(pack.workflow, storage.directory);
    const id = `${slugify(body.name)}-${randomUUID().slice(0, 6)}`;
    let pDir: string;
    const customSaveDir = body.saveDir?.trim();
    if (customSaveDir) {
        if (!path.isAbsolute(customSaveDir)) {
            throw new Error("Thư mục lưu dự án phải là đường dẫn tuyệt đối (ví dụ D:\\DuAnPhim).");
        }
        pDir = path.join(path.resolve(customSaveDir), id);
        const registry = loadProjectsRegistrySync(storage);
        registry[id] = { dir: pDir };
        await saveProjectsRegistry(storage, registry);
    } else {
        pDir = projectDir(storage, id);
    }
    await mkdir(path.join(pDir, "inputs"), { recursive: true });
    await mkdir(path.join(pDir, "runs"), { recursive: true });
    await mkdir(path.join(pDir, "project_data", "characters"), { recursive: true });
    await mkdir(path.join(pDir, "project_data", "sample_videos"), { recursive: true });
    await writeFile(path.join(pDir, "project_data", "characters", "characters.json"), "[]\n", "utf8");
    await writeFile(path.join(pDir, "project_data", "sample_videos", "samples.json"), "[]\n", "utf8");

    await freezePack(pDir,pack.packDir,pack.workflow,resolveAssetsDir(storage.directory));
    // Clone workflow.json and pack agent folders into the project
    await writeFile(path.join(pDir, "workflow.json"), JSON.stringify(pack.workflow, null, 2), "utf8");
    for (const agent of pack.workflow.agents) {
        const srcFolder = path.resolve(pack.packDir, agent.folder);
        const dstFolder = path.resolve(pDir, agent.folder);
        if (existsSync(srcFolder)) {
            await mkdir(path.dirname(dstFolder), { recursive: true });
            await cp(srcFolder, dstFolder, { recursive: true });
        }
    }

    const now = new Date().toISOString();
    const meta: SwarmProjectMeta = {
        id,
        name: body.name.trim(),
        packId: pack.workflow.id,
        packName: pack.workflow.name,
        packVersion: pack.workflow.version,
        mode: body.mode,
        museOverrides: {},
        createdAt: now,
        updatedAt: now,
    };
    await writeFile(path.join(pDir, "project.json"), JSON.stringify(meta, null, 2), "utf8");
    return getSwarmProjectDetail(storage, id);
}

// ---- Project Data Helpers (Characters & Sample Videos) ----

async function ensureProjectDataDirs(pDir: string): Promise<{ charsDir: string; samplesDir: string }> {
    const charsDir = path.join(pDir, "project_data", "characters");
    const samplesDir = path.join(pDir, "project_data", "sample_videos");
    await mkdir(charsDir, { recursive: true });
    await mkdir(samplesDir, { recursive: true });
    return { charsDir, samplesDir };
}

async function loadCharacters(pDir: string, projectId: string): Promise<CharacterProfile[]> {
    const file = path.join(pDir, "project_data", "characters", "characters.json");
    const raw = await readFile(file, "utf8").catch(() => null);
    if (!raw) return [];
    try {
        const list = JSON.parse(raw) as CharacterProfile[];
        if (!Array.isArray(list)) return [];
        return list.map((c) => ({
            ...c,
            imageUrl: c.imagePath ? fileUrl(projectId, c.imagePath) : undefined,
        }));
    } catch {
        return [];
    }
}

async function saveCharacters(pDir: string, chars: CharacterProfile[]): Promise<void> {
    const { charsDir } = await ensureProjectDataDirs(pDir);
    await saveJson(path.join(charsDir, "characters.json"),chars);
}

async function loadSampleVideos(pDir: string, projectId: string): Promise<SampleVideoItem[]> {
    const file = path.join(pDir, "project_data", "sample_videos", "samples.json");
    const raw = await readFile(file, "utf8").catch(() => null);
    if (!raw) return [];
    try {
        const list = JSON.parse(raw) as SampleVideoItem[];
        if (!Array.isArray(list)) return [];
        return list.map((v) => ({
            ...v,
            url: fileUrl(projectId, v.path),
            contactSheetUrl: v.contactSheetPath ? fileUrl(projectId, v.contactSheetPath) : undefined,
        }));
    } catch {
        return [];
    }
}

async function saveSampleVideos(pDir: string, samples: SampleVideoItem[]): Promise<void> {
    const { samplesDir } = await ensureProjectDataDirs(pDir);
    await writeFile(path.join(samplesDir, "samples.json"), JSON.stringify(samples, null, 2), "utf8");
}

function buildProjectDataPromptBlock(characters: CharacterProfile[], sampleVideo: SampleVideoItem | undefined): string {
    const sections: string[] = [];
    if (characters.length > 0) {
        const charLines = characters.map((c, idx) =>
            `${idx + 1}. ${c.name} (${c.role || "Nhân vật"}${c.age ? `, ${c.age}` : ""}) — Ngoại hình: ${c.appearance || "tự nhiên"}; Trang phục mặc định: ${c.outfit || "nhất quán"}; Giọng nói/tính cách: ${c.voice || "tự nhiên"}${c.notes ? `; Ghi chú: ${c.notes}` : ""}`,
        );
        sections.push("Dùng đúng id trong cast_ids của từng cảnh. Chỉ giữ cố định thuộc tính có trong locks. " +
            JSON.stringify(characters.map(c=>({name:c.name,id:c.id,locks:c.locks??["appearance","outfit"]}))));
        sections.push(`[HỒ SƠ NHÂN VẬT DỰ ÁN]\n${charLines.join("\n")}`);
    }
    if (sampleVideo?.analysis) {
        const a = sampleVideo.analysis;
        sections.push([
            `[PHÂN TÍCH VIDEO MẪU THAM CHIẾU (${sampleVideo.filename}) — HỌC THEO CẤU TRÚC NHỊP DỰNG & HOOK]`,
            `- Tóm tắt & cảm xúc: ${a.summary}`,
            `- Cách mở Hook 3s đầu: ${a.hookStyle}`,
            `- Nhịp dựng & âm thanh: ${a.pacing}`,
            `- Góc máy & ánh sáng: ${a.cameraStyle}`,
            a.scenesBreakdown?.length ? `- Phân cảnh mẫu:\n  * ${a.scenesBreakdown.join("\n  * ")}` : "",
        ].filter(Boolean).join("\n"));
    }
    return sections.length > 0 ? `\n\n${sections.join("\n\n")}\n` : "";
}

export async function upsertProjectCharacter(
    storage: FsStorage,
    projectId: string,
    rawInput: unknown,
) {
    const body = z.object({
        id: z.string().optional(),
        name: z.string().min(1).max(120),
        role: z.string().optional().default(""),
        age: z.string().optional(),
        appearance: z.string().optional().default(""),
        outfit: z.string().optional().default(""),
        voice: z.string().optional(),
        notes: z.string().optional(),
        locks:z.array(z.enum(["appearance","outfit","voice"])).optional(),
        views:z.object({angle:z.string().optional(),body:z.string().optional()}).optional(),
        imageBase64: z.string().optional(),
        imageFilename: z.string().optional(),
    }).parse(rawInput ?? {});

    const pDir = projectDir(storage, projectId);
    if (!existsSync(path.join(pDir, "project.json"))) throw new Error(`Swarm project '${projectId}' not found.`);
    const { charsDir } = await ensureProjectDataDirs(pDir);
    const chars = await loadCharacters(pDir, projectId);

    const id = body.id && isSafeId(body.id) ? body.id : `char_${randomUUID().slice(0, 8)}`;
    const existing = chars.find((c) => c.id === id);
    let imagePath = existing?.imagePath;
    const views={...existing?.views};
    for(const view of ["angle","body"] as const){
        const data=body.views?.[view];
        if(!data)continue;
        const match=/^data:image\/(jpeg|png|webp);base64,(.+)$/i.exec(data);
        if(!match)throw new Error("Ảnh phải là JPG, PNG hoặc WebP");
        const name=id+"_"+view+"_"+randomUUID().slice(0,8)+"."+match[1].toLowerCase();
        await writeFile(path.join(charsDir,name),Buffer.from(match[2],"base64"));
        views[view]="project_data/characters/"+name;
    }

    if (body.imageBase64?.trim()) {
        const b64 = body.imageBase64.replace(/^data:[^;]+;base64,/i, "");
        const buf = Buffer.from(b64, "base64");
        const ext = path.extname(body.imageFilename || "").toLowerCase();
        const safeExt = [".png", ".jpg", ".jpeg", ".webp"].includes(ext) ? ext : ".png";
        const charFile = `${id}${safeExt}`;
        await writeFile(path.join(charsDir, charFile), buf);
        imagePath = `project_data/characters/${charFile}`;

        // Mirror portrait into inputs/ so V52 --cast-dir picks it up automatically
        await mkdir(path.join(pDir, "inputs"), { recursive: true });
        const mirrorName = `${slugify(body.name)}_${id}${safeExt}`;
        await writeFile(path.join(pDir, "inputs", mirrorName), buf);
    }

    const profile: CharacterProfile = {
        id,views,locks:body.locks??existing?.locks??["appearance","outfit"],
        name: body.name.trim(),
        role: body.role.trim(),
        age: body.age?.trim() || undefined,
        appearance: body.appearance.trim(),
        outfit: body.outfit.trim(),
        voice: body.voice?.trim() || undefined,
        notes: body.notes?.trim() || undefined,
        imagePath,
        imageUrl: imagePath ? fileUrl(projectId, imagePath) : undefined,
        createdAt: existing?.createdAt || new Date().toISOString(),
    };

    const nextChars = existing ? chars.map((c) => (c.id === id ? profile : c)) : [...chars, profile];
    await saveCharacters(pDir, nextChars);
    return { ok: true, character: profile, characters: await loadCharacters(pDir, projectId) };
}

export async function deleteProjectCharacter(storage: FsStorage, projectId: string, charId: string) {
    if (!isSafeId(charId)) throw new Error("Invalid charId.");
    const pDir = projectDir(storage, projectId);
    const chars = await loadCharacters(pDir, projectId);
    const target = chars.find((c) => c.id === charId);
    const next = chars.filter((c) => c.id !== charId);
    await saveCharacters(pDir, next);

    if (target?.imagePath) {
        await rm(path.join(pDir, target.imagePath), { force: true }).catch(() => undefined);
    }
    const inputsDir = path.join(pDir, "inputs");
    const inputFiles = await readdir(inputsDir).catch(() => []);
    for (const f of inputFiles) {
        if (f.includes(`_${charId}.`)) {
            await rm(path.join(inputsDir, f), { force: true }).catch(() => undefined);
        }
    }
    return { ok: true, deletedId: charId, characters: await loadCharacters(pDir, projectId) };
}

function frameDataUrl(bytes: Buffer): string {
    const mime = bytes.subarray(0, 4).toString() === "RIFF" && bytes.subarray(8,12).toString() === "WEBP"
        ? "image/webp" : bytes[0] === 0xff && bytes[1] === 0xd8 ? "image/jpeg"
        : bytes.subarray(0,8).toString("hex") === "89504e470d0a1a0a" ? "image/png" : "";
    if (!mime) throw Error("Ảnh đầu cảnh không đúng định dạng PNG, JPEG hoặc WebP.");
    return "data:" + mime + ";base64," + bytes.toString("base64");
}

type ImageProgress = { key: string; taskId?: string; status: string };
type ImageReply = { data?: { url?: string; b64_json?: string }[] };

async function readImageResponse(url: string, headers: Record<string,string>, signal: AbortSignal, timeout = 30_000) {
    for (let attempt = 0; ; attempt++) {
        signal.throwIfAborted();
        try {
            const response = await httpRequestRaw("GET", url, headers, undefined, signal, timeout);
            if (response.status < 500 || attempt >= 2) return response;
        } catch (error) {
            signal.throwIfAborted();
            if (attempt >= 2) throw error;
        }
        await waitForImage(1000 * (attempt + 1), undefined, { signal });
    }
}

export async function generateSwarmImage(
    conn: { baseUrl: string; apiKey: string },
    body: Record<string, unknown>,
    signal: AbortSignal,
    progress: ImageProgress,
    save: (progress: ImageProgress) => Promise<void>,
): Promise<ImageReply> {
    const url = buildV1Url(conn.baseUrl, "/images/generations");
    const headers = { Authorization: "Bearer " + conn.apiKey };
    if (!progress.taskId) {
        await save(progress);
        const response = await httpRequestRaw("POST", url, {
            ...headers, "content-type": "application/json", "Idempotency-Key": progress.key,
        }, JSON.stringify({ ...body, async: true }), signal, 60_000);
        if (response.status >= 400) {
            if (response.status < 500) await save({ ...progress, status: "failed" });
            throw Error("Muse Image HTTP " + response.status + ": " + response.data.toString("utf8").slice(0, 240));
        }
        const created = JSON.parse(response.data.toString("utf8"));
        if (created?.data?.[0]) return created;
        if (!created?.id || typeof created.id !== "string") throw Error("Muse không trả mã tác vụ ảnh.");
        progress = { ...progress, taskId: created.id, status: "submitted" };
        await save(progress);
    }
    const deadline = Date.now() + 15 * 60_000;
    do {
        const poll = await readImageResponse(url + "/" + encodeURIComponent(progress.taskId!), headers, signal);
        if (poll.status !== 200) throw Error("Không đọc được trạng thái ảnh, HTTP " + poll.status);
        const task = JSON.parse(poll.data.toString("utf8"));
        if (task.status === "succeeded" && task.result?.data?.[0]) return task.result;
        if (["failed", "cancelled"].includes(task.status)) {
            await save({ ...progress, status: "failed" });
            throw Error(task.error?.message || "Tác vụ ảnh đã dừng.");
        }
        if (!["queued", "running"].includes(task.status)) throw Error("Muse trả trạng thái ảnh không hợp lệ.");
        await waitForImage(2500, undefined, { signal });
    } while (Date.now() < deadline);
    throw Error("Ảnh chưa hoàn tất sau 15 phút. Chạy lại bước để tiếp tục kiểm tra tác vụ cũ.");
}

async function requestReference(imgConn:Awaited<ReturnType<typeof resolveMuseConnection>>,signal:AbortSignal,prompt:string){
        const res=await httpRequestRaw("POST",buildV1Url(imgConn.baseUrl,"/images/generations"),
            {"content-type":"application/json",Authorization:"Bearer "+imgConn.apiKey},
            JSON.stringify({model:imgConn.model,prompt,size:"9:16",n:1,response_format:"b64_json"}),signal,240_000)
            .catch((error:Error)=>{
                if(signal.aborted)throw error;
                throw Error("Mất kết nối với MuseRouter. Kiểm tra lịch sử tạo ảnh trước khi gửi lại.");
            });
        if(res.status>=400){
            let code:string|undefined;
            try{code=JSON.parse(res.data.toString("utf8")).error?.code;}catch{ /* gateway HTML */ }
            if(code && ["content_refused","missing_reference","image_not_generated","incomplete_prompt","invalid_reference",
                "reference_connection_failed","media_preflight_connection","image_partial","image_connection_failed",
                "image_generation_failed","upstream_timeout","upstream_auth_failed","upstream_proxy_failed","upstream_quota_exhausted"].includes(code)){
                const reason=JSON.parse(res.data.toString("utf8")).error.message;
                if(typeof reason==="string" && reason.trim())throw Error(reason.slice(0,320));
            }
            if(code==="upstream_refused")throw Error("Muse trả lời bằng chữ và không gửi ảnh. Kiểm tra mô tả hoặc thêm ảnh thủ công cùng tên rồi chạy lại bước này.");
            throw Error("Muse Image HTTP "+res.status+". Kiểm tra lịch sử tạo ảnh trước khi thử lại.");
        }
        const first=JSON.parse(res.data.toString("utf8")).data?.[0];
        const encoded=first?.b64_json||(/^data:image\//.test(first?.url)?first.url.split(",")[1]:null);
        let buf:Buffer;
        if(encoded)buf=Buffer.from(encoded,"base64");
        else{
            if(!first?.url)throw Error("Muse thiếu URL ảnh");
            const url=new URL(first.url,imgConn.baseUrl);
            const headers:Record<string,string>={};
            if(url.origin===new URL(imgConn.baseUrl).origin)headers.Authorization="Bearer "+imgConn.apiKey;
            const dl=await httpRequestRaw("GET",url.href,headers,undefined,signal,120_000);
            if(dl.status>=400)throw Error("Tải ảnh HTTP "+dl.status);
            buf=dl.data;
        }
        const sig=buf.subarray(0,12).toString("hex");
        const ext=sig.startsWith("ffd8ff")?"jpeg":sig.startsWith("89504e470d0a1a0a")?"png":
            sig.startsWith("52494646")&&sig.endsWith("57454250")?"webp":null;
        if(!ext||buf.length<100)throw Error("Ảnh tham chiếu không hợp lệ");
        return {ext,buf};
    }

export async function generateProjectCharactersAi(
    storage: FsStorage,
    projectId: string,
    rawInput: unknown,
) {
    const body = z.object({
        prompt: z.string().min(1),
        count: z.number().int().min(1).max(4).optional().default(1),
        background:z.string().trim().max(600).optional(),
    }).parse(rawInput ?? {});

    const pDir = projectDir(storage, projectId);
    const metaPath = path.join(pDir, "project.json");
    if (!existsSync(metaPath)) throw new Error(`Swarm project '${projectId}' not found.`);
    const project = JSON.parse(await readFile(metaPath, "utf8")) as SwarmProjectMeta;
    const { charsDir } = await ensureProjectDataDirs(pDir);

    const signal = AbortSignal.timeout(300_000);
    const chatConn = await resolveMuseConnection(storage, project, "showrunner", "chat");
    const imgConn = await resolveMuseConnection(storage, project, "director", "image");

    const designPrompt = [
        `Hãy thiết kế ${body.count} hồ sơ nhân vật chi tiết bằng tiếng Việt dựa trên yêu cầu: "${body.prompt.trim()}".`,
        `Chỉ trả về duy nhất 1 JSON hợp lệ (không giải thích thêm, bên trong chuỗi chỉ dùng dấu nháy đơn '...') theo đúng mẫu:`,
        `{ "characters": [ { "name": "Tên nhân vật", "role": "Vai trò", "age": "Tuổi", "appearance": "Mô tả chi tiết khuôn mặt, kiểu tóc, dáng người, làn da", "outfit": "Trang phục cố định xuyên suốt phim (màu sắc, chất liệu)", "voice": "Giọng nói & thần thái", "notes": "Đặc điểm nhận diện riêng", "portraitPrompt": "Detailed English photorealistic vertical 9:16 character reference portrait prompt, upper body and clear face, warm natural studio lighting, neutral background, Kodak 2383 film look, ZERO text, ZERO watermarks" } ] }`,
    ].join("\n");

    const chatResp = await httpRequestRaw(
        "POST",
        buildV1Url(chatConn.baseUrl, "/chat/completions"),
        { "content-type": "application/json", Authorization: `Bearer ${chatConn.apiKey}` },
        JSON.stringify({
            model: chatConn.model,
            temperature: 0.6,
            stream: false,
            user: `swarm:chargen:${projectId}:${Date.now()}`,
            messages: [
                { role: "system", content: "Bạn là Giám đốc Tuyển chọn & Tạo hình Nhân vật Điện ảnh Việt Nam. Chỉ xuất JSON chuẩn." },
                { role: "user", content: designPrompt },
            ],
        }),
        signal,
        240_000,
    );
    if (chatResp.status >= 400) {
        throw new Error(`Muse Chat HTTP ${chatResp.status}: ${chatResp.data.toString("utf8").slice(0, 240)}`);
    }
    const chatPayload = JSON.parse(chatResp.data.toString("utf8")) as { choices?: Array<{ message?: { content?: string } }> };
    const parsed = parseJsonTolerantly(chatPayload.choices?.[0]?.message?.content ?? "") as {
        characters?: Array<{
            name?: string;
            role?: string;
            age?: string | number;
            appearance?: string;
            outfit?: string;
            voice?: string;
            notes?: string;
            portraitPrompt?: string;
        }>;
    } | null;

    const specs = Array.isArray(parsed?.characters) && parsed!.characters.length > 0
        ? parsed!.characters.slice(0, body.count)
        : [{ name: "Nhân vật mới", role: "Nhân vật chính", appearance: body.prompt, outfit: "Trang phục đời thường chỉnh tề", portraitPrompt: `Photorealistic vertical 9:16 portrait of Vietnamese character: ${body.prompt}, clear face and upper body, neutral background, ZERO text` }];

    const renderReference=(prompt:string)=>requestReference(imgConn,signal,prompt);
    const createdChars: CharacterProfile[] = [];
    const failures:string[]=[];
    await mkdir(path.join(pDir, "inputs"), { recursive: true });

    await runWithConcurrency(specs, MEDIA_WORKERS, async (spec, idx) => {
        const id = `char_${randomUUID().slice(0, 8)}`;
        const name = (spec.name || `Nhân vật ${idx + 1}`).trim();
        const portraitPrompt = `${spec.portraitPrompt || `Photorealistic vertical 9:16 character portrait of Vietnamese person (${name}, ${spec.appearance || ""}, wearing ${spec.outfit || ""})`}. Clear face, upper body studio reference portrait, ZERO text, ZERO watermarks.`;

        const photo=await renderReference(portraitPrompt).catch((e:Error)=>{
            failures.push(name+" · "+e.message);
            return null;
        });
        if(!photo)return;
        const charFile=id+"."+photo.ext;
        await writeFile(path.join(charsDir,charFile),photo.buf);
        const imagePath="project_data/characters/"+charFile;
        await writeFile(path.join(pDir,"inputs",slugify(name)+"_"+charFile),photo.buf);

        createdChars[idx] = {
            id,
            name,
            role: (spec.role || "Nhân vật").trim(),
            age: spec.age !== undefined ? String(spec.age).trim() : undefined,
            appearance: (spec.appearance || "").trim(),
            outfit: (spec.outfit || "").trim(),
            voice: spec.voice ? String(spec.voice).trim() : undefined,
            notes: spec.notes ? String(spec.notes).trim() : undefined,
            imagePath,
            imageUrl: imagePath ? fileUrl(projectId, imagePath) : undefined,
            createdAt: new Date().toISOString(),
        };
    });


    const generated=createdChars.filter(Boolean);
    if(!generated.length)throw Error(failures.join(" ")||"Không lưu được chân dung nào. Kiểm tra kết nối Muse Image và quyền tải ảnh trước khi chạy.");
    const existing=await loadCharacters(pDir,projectId);
    await saveCharacters(pDir,[...existing,...generated]);
    let backgroundSaved=false;
    let warning=generated.length<body.count?"Chỉ lưu được "+generated.length+"/"+body.count+" chân dung.":"";
    if(failures.length)warning+=" "+failures.join(" ");
    if(body.background){
        try{
            const photo=await renderReference("Empty environment reference, no people, no text. "+body.background);
            const id=randomUUID();
            await production(storage,projectId,{action:"location",commandId:id,projectId,revision:(await readBook(pDir)).revision,
                location:{id,name:body.background.slice(0,100),layout:body.background,lighting:"",props:"",scene:"",from:1,until:99999,
                    image:"data:image/"+photo.ext+";base64,"+photo.buf.toString("base64")}});
            backgroundSaved=true;
        }catch(e){warning+=" Chưa lưu được ảnh nền. "+(e instanceof Error?e.message:"Kiểm tra thư viện bối cảnh.");}
    }
    return {ok:true,characters:await loadCharacters(pDir,projectId),generated,backgroundSaved,warning};
}

async function probeVideoFile(storageDir: string, videoAbs: string): Promise<{ durationSec?: number; width?: number; height?: number }> {
    const ffmpegBin = resolveFfmpegPath(storageDir);
    const ffprobeBin = resolveFfprobeBin(ffmpegBin);
    try {
        const { stdout } = await execProcess(
            ffprobeBin,
            ["-v", "error", "-show_entries", "format=duration:stream=codec_type,width,height", "-of", "json", videoAbs],
            path.dirname(videoAbs),
        );
        const info = JSON.parse(stdout) as { format?: { duration?: string | number }; streams?: Array<{ codec_type?: string; width?: number; height?: number }> };
        const vStream = (info.streams ?? []).find((s) => s.codec_type === "video");
        const dur = Number(info.format?.duration ?? 0);
        return {
            durationSec: Number.isFinite(dur) && dur > 0 ? Math.round(dur * 100) / 100 : undefined,
            width: vStream?.width,
            height: vStream?.height,
        };
    } catch {
        return {};
    }
}

export async function handleSampleVideoUpload(storage: FsStorage, projectId: string, req: Request): Promise<{ ok: true; sampleVideo: SampleVideoItem; sampleVideos: SampleVideoItem[] }> {
    const pDir = projectDir(storage, projectId);
    if (!existsSync(path.join(pDir, "project.json"))) throw new Error(`Swarm project '${projectId}' not found.`);
    const { samplesDir } = await ensureProjectDataDirs(pDir);

    const id = `vid_${randomUUID().slice(0, 8)}`;
    const contentType = String(req.headers["content-type"] || "").toLowerCase();
    let origName = "";
    let savedAbs = "";

    if (contentType.includes("application/json")) {
        const body = z.object({
            filename: z.string().min(1),
            dataBase64: z.string().min(1),
        }).parse(req.body ?? {});
        origName = body.filename;
        const safeName = path.basename(origName).replace(/[^a-zA-Z0-9._-]+/g, "_") || "sample.mp4";
        savedAbs = path.join(samplesDir, `${id}_${safeName}`);
        const b64 = body.dataBase64.replace(/^data:[^;]+;base64,/i, "");
        await writeFile(savedAbs, Buffer.from(b64, "base64"));
    } else {
        const qName = typeof req.query.filename === "string" ? req.query.filename : "";
        const hName = typeof req.headers["x-filename"] === "string" ? decodeURIComponent(req.headers["x-filename"]) : "";
        origName = qName || hName || "sample.mp4";
        const ext = path.extname(origName).toLowerCase() || ".mp4";
        const safeBase = path.basename(origName, ext).replace(/[^a-zA-Z0-9._-]+/g, "_").slice(0, 60) || "sample";
        const safeName = `${safeBase}${ext}`;
        savedAbs = path.join(samplesDir, `${id}_${safeName}`);
        await pipeline(req, createWriteStream(savedAbs));
    }

    const fStat = await stat(savedAbs);
    if (fStat.size < 256) {
        await rm(savedAbs, { force: true }).catch(() => undefined);
        throw new Error("Tệp video tải lên quá nhỏ hoặc rỗng.");
    }

    const probed = await probeVideoFile(storage.directory, savedAbs);
    const relPath = `project_data/sample_videos/${path.basename(savedAbs)}`;
    const item: SampleVideoItem = {
        id,
        filename: path.basename(origName),
        path: relPath,
        url: fileUrl(projectId, relPath),
        durationSec: probed.durationSec,
        width: probed.width,
        height: probed.height,
        createdAt: new Date().toISOString(),
    };

    const existing = await loadSampleVideos(pDir, projectId);
    const next = [item, ...existing];
    await saveSampleVideos(pDir, next);
    return { ok: true, sampleVideo: item, sampleVideos: await loadSampleVideos(pDir, projectId) };
}

export async function deleteSampleVideo(storage: FsStorage, projectId: string, videoId: string) {
    if (!isSafeId(videoId)) throw new Error("Invalid videoId.");
    const pDir = projectDir(storage, projectId);
    const list = await loadSampleVideos(pDir, projectId);
    const target = list.find((v) => v.id === videoId);
    const next = list.filter((v) => v.id !== videoId);
    await saveSampleVideos(pDir, next);
    if (target?.path) await rm(path.join(pDir, target.path), { force: true }).catch(() => undefined);
    if (target?.contactSheetPath) await rm(path.join(pDir, target.contactSheetPath), { force: true }).catch(() => undefined);
    return { ok: true, deletedId: videoId, sampleVideos: await loadSampleVideos(pDir, projectId) };
}

export async function analyzeSampleVideo(
    storage: FsStorage,
    projectId: string,
    videoId: string,
    rawInput: unknown,
) {
    if (!isSafeId(videoId)) throw new Error("Invalid videoId.");
    const body = z.object({ userGoal: z.string().optional() }).parse(rawInput ?? {});
    const pDir = projectDir(storage, projectId);
    const metaPath = path.join(pDir, "project.json");
    if (!existsSync(metaPath)) throw new Error(`Swarm project '${projectId}' not found.`);
    const project = JSON.parse(await readFile(metaPath, "utf8")) as SwarmProjectMeta;

    const samples = await loadSampleVideos(pDir, projectId);
    const sample = samples.find((v) => v.id === videoId);
    if (!sample) throw new Error(`Không tìm thấy video mẫu '${videoId}'.`);
    const videoAbs = path.join(pDir, sample.path);
    if (!existsSync(videoAbs)) throw new Error("Tệp video mẫu không tồn tại trên đĩa.");

    const { samplesDir } = await ensureProjectDataDirs(pDir);
    const sheetName = `${videoId}_sheet.jpg`;
    const sheetAbs = path.join(samplesDir, sheetName);
    const sheetRel = `project_data/sample_videos/${sheetName}`;

    const py = resolvePythonBin(storage.directory);
    const ffmpegBin = resolveFfmpegPath(storage.directory);
    const signal = AbortSignal.timeout(300_000);

    // Extract 6 evenly-spaced frames into a 3x2 contact sheet + run faster-whisper transcript
    const extractPy = [
        "import json, os, subprocess, sys, tempfile",
        "from PIL import Image, ImageDraw",
        "ffmpeg, vid, sheet_out, dur_s = sys.argv[1], sys.argv[2], sys.argv[3], float(sys.argv[4] or 6.0)",
        "dur = max(1.0, dur_s)",
        "times = [round(dur * (i + 0.5) / 6.0, 2) for i in range(6)]",
        "frames = []",
        "tmp_dir = tempfile.mkdtemp(prefix='muse_sample_')",
        "try:",
        "    for idx, t in enumerate(times):",
        "        fp = os.path.join(tmp_dir, f'f_{idx}.jpg')",
        "        subprocess.run([ffmpeg, '-y', '-v', 'error', '-ss', str(t), '-i', vid, '-frames:v', '1', fp], check=False)",
        "        if os.path.exists(fp):",
        "            frames.append((t, Image.open(fp).convert('RGB')))",
        "    if frames:",
        "        w0, h0 = frames[0][1].size",
        "        tw, th = (320, 568) if h0 >= w0 else (480, 270)",
        "        cols, rows = 3, 2",
        "        sheet = Image.new('RGB', (cols * tw, rows * th), (16, 16, 20))",
        "        dr = ImageDraw.Draw(sheet)",
        "        for idx, (t, im) in enumerate(frames):",
        "            x, y = (idx % cols) * tw, (idx // cols) * th",
        "            sheet.paste(im.resize((tw, th)), (x, y))",
        "            dr.rectangle([x+6, y+6, x+116, y+34], fill=(0, 0, 0))",
        "            dr.text((x+12, y+12), f'#{idx+1} ({t}s)', fill=(255, 224, 96))",
        "        sheet.save(sheet_out, 'JPEG', quality=86)",
        "    transcript = ''",
        "    wav_p = os.path.join(tmp_dir, 'audio.wav')",
        "    r_w = subprocess.run([ffmpeg, '-y', '-v', 'error', '-i', vid, '-vn', '-ac', '1', '-ar', '16000', wav_p], capture_output=True)",
        "    if r_w.returncode == 0 and os.path.exists(wav_p) and os.path.getsize(wav_p) > 2000:",
        "        try:",
        "            from faster_whisper import WhisperModel",
        "            wm = WhisperModel('base', device='cpu', compute_type='int8')",
        "            segs, _ = wm.transcribe(wav_p, vad_filter=True)",
        "            lines = [f'[{round(s.start,1)}s-{round(s.end,1)}s] {s.text.strip()}' for s in segs if s.text.strip()]",
        "            transcript = '\\n'.join(lines)",
        "        except Exception as e:",
        "            transcript = ''",
        "    print(json.dumps({'sheetOk': os.path.exists(sheet_out), 'transcript': transcript}, ensure_ascii=False))",
        "finally:",
        "    import shutil; shutil.rmtree(tmp_dir, ignore_errors=True)",
    ].join("\n");

    let transcript = "";
    let sheetOk = false;
    try {
        const { stdout } = await execProcess(
            py,
            ["-c", extractPy, ffmpegBin, videoAbs, sheetAbs, String(sample.durationSec || 6)],
            samplesDir,
            signal,
        );
        const lastLine = stdout.trim().split(/\r?\n/).pop() || "{}";
        const parsedOut = JSON.parse(lastLine) as { sheetOk?: boolean; transcript?: string };
        sheetOk = Boolean(parsedOut.sheetOk && existsSync(sheetAbs));
        transcript = (parsedOut.transcript || "").trim();
    } catch {
        sheetOk = existsSync(sheetAbs);
    }

    const chatConn = await resolveMuseConnection(storage, project, "showrunner", "chat");
    const promptText = [
        `Hãy phân tích chuyên sâu video mẫu "${sample.filename}" (Thời lượng: ${sample.durationSec ?? "?"}s, Độ phân giải: ${sample.width ?? "?"}x${sample.height ?? "?"}) để trích xuất công thức làm phim cho đội ngũ Đa Agent.`,
        transcript ? `Lời thoại nhận diện qua Whisper:\n${transcript}` : `Lời thoại Whisper: (Không có lời thoại rõ hoặc video thuần hình ảnh/nhạc nền)`,
        body.userGoal?.trim() ? `Yêu cầu biến tấu kịch bản mới của người dùng: "${body.userGoal.trim()}"` : "",
        `Hãy quan sát bảng 6 khung hình đính kèm (nếu có) và trả về DUY NHẤT 1 đối tượng JSON tiếng Việt hợp lệ (bên trong chuỗi dùng dấu nháy đơn '...', không giải thích ngoài JSON) theo cấu trúc:`,
        `{`,
        `  "summary": "Tóm tắt nội dung, thông điệp & cảm xúc chủ đạo của video mẫu",`,
        `  "hookStyle": "Phân tích kỹ thuật mở Hook 3 giây đầu gây chú ý",`,
        `  "pacing": "Nhịp cắt cảnh, tốc độ chuyển biến, cách dùng âm thanh/nhạc nền",`,
        `  "cameraStyle": "Cỡ cảnh ( cận/trung/toàn ), góc máy, bố cục ánh sáng & màu phim",`,
        `  "scenesBreakdown": ["Cảnh 1 (0-3s): ...", "Cảnh 2 (3-7s): ...", "..."],`,
        `  "suggestedBrief": "Đoạn Brief kịch bản hoàn chỉnh, hấp dẫn, sẵn sàng bấm chạy Đa Agent để sản xuất tập phim mới học theo đúng nhịp dựng & sức hút của video mẫu (kết hợp yêu cầu biến tấu của người dùng nếu có)"`,
        `}`,
    ].filter(Boolean).join("\n\n");

    let userContent: unknown = promptText;
    if (sheetOk) {
        const b64Sheet = (await readFile(sheetAbs)).toString("base64");
        userContent = [
            { type: "text", text: promptText },
            { type: "image_url", image_url: { url: `data:image/jpeg;base64,${b64Sheet}` } },
        ];
    }

    let resp = await httpRequestRaw(
        "POST",
        buildV1Url(chatConn.baseUrl, "/chat/completions"),
        { "content-type": "application/json", Authorization: `Bearer ${chatConn.apiKey}` },
        JSON.stringify({
            model: chatConn.model,
            temperature: 0.4,
            stream: false,
            user: `swarm:vidanalyze:${projectId}:${videoId}:${Date.now()}`,
            messages: [
                { role: "system", content: "Bạn là Đạo diễn Phân tích Kịch bản & Nhịp dựng Điện ảnh Việt Nam. Chỉ xuất JSON chuẩn." },
                { role: "user", content: userContent },
            ],
        }),
        signal,
        240_000,
    );
    if (resp.status >= 400 && sheetOk) {
        // Fallback to text-only if upstream driver rejected multimodal payload
        resp = await httpRequestRaw(
            "POST",
            buildV1Url(chatConn.baseUrl, "/chat/completions"),
            { "content-type": "application/json", Authorization: `Bearer ${chatConn.apiKey}` },
            JSON.stringify({
                model: chatConn.model,
                temperature: 0.4,
                stream: false,
                user: `swarm:vidanalyze_txt:${projectId}:${videoId}:${Date.now()}`,
                messages: [
                    { role: "system", content: "Bạn là Đạo diễn Phân tích Kịch bản & Nhịp dựng Điện ảnh Việt Nam. Chỉ xuất JSON chuẩn." },
                    { role: "user", content: promptText },
                ],
            }),
            signal,
            240_000,
        );
    }
    if (resp.status >= 400) {
        throw new Error(`Muse Chat HTTP ${resp.status}: ${resp.data.toString("utf8").slice(0, 240)}`);
    }

    const payload = JSON.parse(resp.data.toString("utf8")) as { choices?: Array<{ message?: { content?: string } }> };
    const rawReply = payload.choices?.[0]?.message?.content ?? "";
    const parsed = parseJsonTolerantly(rawReply) as Partial<SampleVideoAnalysis> | null;

    const analysis: SampleVideoAnalysis = {
        summary: parsed?.summary || rawReply.slice(0, 400) || "Đã phân tích video mẫu.",
        hookStyle: parsed?.hookStyle || "Mở màn trực diện vào tình huống kịch tính ngay 3 giây đầu.",
        pacing: parsed?.pacing || "Nhịp dựng nhanh, chuyển cảnh dứt khoát theo cảm xúc thoại.",
        cameraStyle: parsed?.cameraStyle || "Khung dọc 9:16 cận & trung cảnh, ánh sáng tương phản điện ảnh.",
        scenesBreakdown: Array.isArray(parsed?.scenesBreakdown) ? parsed!.scenesBreakdown.map(String) : [],
        suggestedBrief: parsed?.suggestedBrief || (body.userGoal?.trim() ? `${body.userGoal.trim()} (Dựng theo nhịp mở Hook 3s trực diện, cắt cảnh nhanh giàu cảm xúc).` : `Phim ngắn kịch tính học theo cấu trúc video mẫu: ${parsed?.summary || sample.filename}`),
        rawText: rawReply,
    };

    const now = new Date().toISOString();
    const updatedList = samples.map((v) =>
        v.id === videoId
            ? {
                ...v,
                contactSheetPath: sheetOk ? sheetRel : v.contactSheetPath,
                contactSheetUrl: sheetOk ? fileUrl(projectId, sheetRel) : v.contactSheetUrl,
                transcript,
                analysis,
                analyzedAt: now,
            }
            : v,
    );
    await saveSampleVideos(pDir, updatedList);
    const refreshed = await loadSampleVideos(pDir, projectId);
    return {
        ok: true,
        sampleVideo: refreshed.find((v) => v.id === videoId)!,
        sampleVideos: refreshed,
    };
}

export async function getSwarmProjectDetail(storage: FsStorage, projectId: string) {
    const pDir = projectDir(storage, projectId);
    const metaPath = path.join(pDir, "project.json");
    if (!existsSync(metaPath)) throw new Error(`Swarm project '${projectId}' not found.`);
    const meta = JSON.parse(await readFile(metaPath, "utf8")) as SwarmProjectMeta;
    const workflow = workflowSchema.parse(JSON.parse(await readFile(path.join(pDir, "workflow.json"), "utf8")));
    for (const agent of workflow.agents) {
        const original=agent.name;
        agent.name=meta.teamNames?.[agent.id] || agent.profile?.displayName || original;
        if (agent.name!==original && (!agent.role||agent.role===agent.id))agent.role=original;
    }

    const inputEntries = await readdir(path.join(pDir, "inputs"), { withFileTypes: true }).catch(() => []);
    const inputs = inputEntries
        .filter((e) => e.isFile())
        .map((e) => ({
            filename: e.name,
            path: `inputs/${e.name}`,
            url: fileUrl(projectId, `inputs/${e.name}`),
        }));

    const [characters, sampleVideos] = await Promise.all([
        loadCharacters(pDir, projectId),
        loadSampleVideos(pDir, projectId),
    ]);
    const projectData: SwarmProjectData = { characters, sampleVideos };

    const runDirs = await readdir(path.join(pDir, "runs"), { withFileTypes: true }).catch(() => []);
    const runs: SwarmRunState[] = [];
    for (const rd of runDirs) {
        if (!rd.isDirectory()) continue;
        const rRaw = await readFile(path.join(pDir, "runs", rd.name, "run.json"), "utf8").catch(() => null);
        if (!rRaw) continue;
        try {
            const record=JSON.parse(rRaw) as SwarmRunState;
            if(["running","queued"].includes(record.status)&&!activeRuns.has(makeRunKey(projectId,record.runId)))record.status="interrupted";
            runs.push(record);
        } catch { /* ignore */ }
    }
    runs.sort((a, b) => b.createdAt.localeCompare(a.createdAt));

    return { ...meta, projectDir: pDir, workflow, inputs, projectData, runs };
}

export async function directorDraft(storage:FsStorage,projectId:string,raw:unknown,signal:AbortSignal){
    const request=z.object({message:z.string().trim().min(1).max(3000),history:z.array(z.string().max(3000)).max(6).default([])}).parse(raw);
    const project=await getSwarmProjectDetail(storage,projectId);
    await requireWorkflowRight(project.workflow,storage.directory);
    const coordinator=project.workflow.agents.find(a=>a.id==="coordinator");
    const conn=await resolveMuseConnection(storage,project,coordinator?.id??"director_planner","chat");
    const release=await lanes.agent.acquire(signal);
    try{
        const guidance=coordinator?await loadAgentPrompt(project.projectDir,coordinator):"";
        const result=await httpRequestRaw("POST",buildV1Url(conn.baseUrl,"/chat/completions"),
            {"content-type":"application/json", Authorization:"Bearer "+conn.apiKey},
            JSON.stringify({model:"muse-chat",temperature:0.3,stream:false,user:"planning-"+randomUUID(),messages:[
                {role:"system",content:"Bạn là Muse Director. Trả lời tiếng Việt, chỉ tư vấn. Không thực thi hay tuyên bố đã chạy lệnh. Phân tích nhân sự, rủi ro và tập mẫu. Trả JSON {reply:string,brief:string,count:number,seconds:number}. 1..100 tập, 1..120 giây mỗi tập, tối đa 10 giây một clip. Đội ngũ: "+
                    JSON.stringify(project.workflow.agents.map(a=>[a.name,a.role]))+" Hướng dẫn tham khảo: "+guidance.slice(0,3500)},
                {role:"user",content:[...request.history,request.message].join("\n")}
            ]}),signal,120000);
        if(result.status>=400) throw new Error("Muse Director HTTP "+result.status);
        const text=JSON.parse(result.data.toString("utf8")).choices?.[0]?.message?.content;
        return z.object({reply:z.string().min(1).max(3000),brief:z.string().min(1).max(3000),count:z.number().int().min(1).max(100),seconds:z.number().int().min(1).max(120)})
            .parse(parseJsonTolerantly(text??""));
    }finally{release();}
}

export async function getSwarmTeam(storage:FsStorage,projectId:string) {
    const project=await getSwarmProjectDetail(storage,projectId);
    return project.workflow.agents.map(({id,name,role,profile})=>({
        id,name,role,profile,steps:project.workflow.steps.filter(s=>s.agentId===id).map(s=>s.id),
        active:project.runs.flatMap(r=>activeRuns.has(makeRunKey(projectId,r.runId)) ?
            r.steps.filter(s=>s.agentId===id && ["running","waiting_gate"].includes(s.status))
                .map(s=>({runId:r.runId,stepId:s.stepId,status:s.status})):[]),
    }));
}

export async function updateSwarmProject(storage: FsStorage, projectId: string, rawInput: unknown) {
    const body = z.object({
        name: z.string().min(1).max(120).optional(),
        mode: z.enum(["auto", "gated"]).optional(),
        teamNames:z.record(z.string().trim().max(80)).optional(),
        museOverrides: z.record(z.object({
            baseUrl: z.string().optional(),
            apiKey: z.string().optional(),
            model: z.string().optional(),
            temperature: z.number().min(0).max(2).optional(),
        })).optional(),
    }).parse(rawInput ?? {});

    const pDir = projectDir(storage, projectId);
    const metaPath = path.join(pDir, "project.json");
    if (!existsSync(metaPath)) throw new Error(`Swarm project '${projectId}' not found.`);
    const meta = JSON.parse(await readFile(metaPath, "utf8")) as SwarmProjectMeta;
    if (body.teamNames) meta.teamNames=body.teamNames;
    if (body.name) meta.name = body.name.trim();
    if (body.mode) meta.mode = body.mode;
    if (body.museOverrides) meta.museOverrides = body.museOverrides;
    meta.updatedAt = new Date().toISOString();
    await saveJson(metaPath,meta);
    return getSwarmProjectDetail(storage, projectId);
}

export async function deleteSwarmProject(storage: FsStorage, projectId: string) {
    if([...activeRuns.keys()].some(key=>key.startsWith(projectId+":")))throw new Error("Đang sản xuất, hãy dừng trước khi xóa dự án.");
    const pDir = projectDir(storage, projectId);
    const registry = loadProjectsRegistrySync(storage);
    const hadReg = Boolean(registry[projectId]);
    if (hadReg) {
        delete registry[projectId];
        await saveProjectsRegistry(storage, registry);
    }
    if (!existsSync(pDir)) {
        if (hadReg) return { ok: true, projectId, deleted: true };
        throw new Error(`Swarm project '${projectId}' not found.`);
    }
    await rm(pDir, { recursive: true, force: true });
    return { ok: true, projectId, deleted: true };
}

// ---- Generic Workflow Runner ----

function makeRunKey(projectId: string, runId: string): string {
    return `${projectId}:${runId}`;
}

const writes = new Map<string,Promise<void>>();
async function saveRunState(pDir: string, run: SwarmRunState): Promise<void> {
    run.updatedAt = new Date().toISOString();
    const rPath = path.join(pDir, "runs", run.runId, "run.json");
    run.revision=(run.revision??0)+1;
    const data = structuredClone(run);
    const pending = (writes.get(rPath) ?? Promise.resolve()).catch(()=>{}).then(async()=>{
        await mkdir(path.dirname(rPath), {recursive:true});
        await saveJson(rPath,data);
    });
    writes.set(rPath,pending);
    try { await pending; } finally { if(writes.get(rPath)===pending) writes.delete(rPath); }
}

function emitRunEvent(projectId: string, runId: string, ev: Omit<RunEventPayload, "timestamp" | "runId" | "projectId">) {
    const ctrl = activeRuns.get(makeRunKey(projectId, runId));
    if (!ctrl) return;
    const payload: RunEventPayload = {
        ...ev,
        sequence:ctrl.sequence=(ctrl.sequence??0)+1,
        timestamp: new Date().toISOString(),
        runId,
        projectId,
    };
    for (const listener of ctrl.listeners) {
        try { listener(payload); } catch { /* ignore */ }
    }
}

async function executeRunLoop(
    storage: FsStorage,
    projectId: string,
    run: SwarmRunState,
    workflow: SwarmWorkflow,
    startStepIndex: number,
    onlySingleStep: boolean,
    feedbackByStep: Map<string, string>,
    restored?: {decision:"approve"|"reject";feedback?:string},
) {
    const pDir = projectDir(storage, projectId);
    const runDir = path.join(pDir, "runs", run.runId);
    const key = makeRunKey(projectId, run.runId);
    const ctrl = activeRuns.get(key)!;
    const signal = ctrl.controller.signal;
    let release:(()=>void)|undefined;
    try {
    const project = JSON.parse(await readFile(path.join(pDir, "project.json"), "utf8")) as SwarmProjectMeta;
    const agentById = new Map(workflow.agents.map((a) => [a.id, a]));
    const [projectCharacters, projectSamples] = await Promise.all([
        loadCharacters(pDir, projectId),
        loadSampleVideos(pDir, projectId),
    ]);
    const linkedSample = run.sampleVideoId
        ? projectSamples.find((v) => v.id === run.sampleVideoId && v.analysis)
        : projectSamples.find((v) => Boolean(v.analysis));
    const snapshot=path.join(runDir,".snapshot");
    let repairShots: string[] | undefined;
    const roleDir=path.join(snapshot,"roles");
    let projectDataBlock = buildProjectDataPromptBlock(projectCharacters, linkedSample);
    const locationFile=path.join(runDir,"locations.json");
    if(existsSync(locationFile))projectDataBlock+="\nGhi location_image là tên file image đúng bối cảnh mỗi shot. Dùng cast_ids=[] nếu không có người. "+await readFile(locationFile,"utf8");

    const logStep = async (st: SwarmStepState, msg: string) => {
        const safe=msg.replace(/(?:Bearer\s+|sk-)[^\s"']+/gi,"[ẩn]").replace(/([?&](?:token|key|signature)=)[^&\s]+/gi,"$1[ẩn]");
        const line = "["+new Date().toISOString().slice(11,19)+"] "+safe;
        st.logs.push(line);
        if (st.logs.length > 200) st.logs = st.logs.slice(-200);
        await saveRunState(pDir, run);
        emitRunEvent(projectId, run.runId, { type: "step_log", stepId: st.stepId, message: line });
    };

    const addArtifact = async (st: SwarmStepState, art: SwarmArtifact) => {
        const existingIdx = st.artifacts.findIndex((a) => a.path === art.path);
        if (existingIdx >= 0) st.artifacts[existingIdx] = art;
        else st.artifacts.push(art);
        await saveRunState(pDir, run);
        emitRunEvent(projectId, run.runId, { type: "step_artifact", stepId: st.stepId, artifact: art });
    };

        await freezeRun(pDir,runDir,workflow,path.join(resolveSwarmTemplatesDir(storage.directory),project.packId),resolveAssetsDir(storage.directory),projectDataBlock);
        projectDataBlock=JSON.parse(await readFile(path.join(snapshot,"context.json"),"utf8")).context;
        const notePath=path.join(runDir,".notes.json");
        const notes=existsSync(notePath)?JSON.parse(await readFile(notePath,"utf8")):{};
        const rolePrompt=async(agent:SwarmWorkflowAgent,gate?:"gate1"|"gate2")=>
            await loadAgentPrompt(roleDir,agent,gate)+"\nGhi nhớ cá nhân: "+JSON.stringify(notes[agent.id]??{});
        let idx = startStepIndex;
        let editOnlyRetry = false;
        while (idx < workflow.steps.length) {
            release?.();
            release=undefined;
            if (signal.aborted) throw new Error("Run cancelled by user.");
            const step = workflow.steps[idx];
            const st = run.steps[idx];
            const agent = agentById.get(step.agentId) ?? workflow.agents[0];

            run.currentStepId = step.id;
            const stopped=()=>existsSync(path.join(storage.directory,"swarms",".pause"));
            const manualGate=step.type==="gate" && run.mode==="gated" && step.pauseInGatedMode!==false;
            if(!stopped() && !ctrl.pause && !manualGate){
                run.status="queued";
                await saveRunState(pDir,run);
                release=await lanes[step.type].acquire(signal,run.priority);
            }
            signal.throwIfAborted();
            if(ctrl.pause || stopped()) {
                run.status="paused";
                await saveRunState(pDir,run);
                emitRunEvent(projectId,run.runId,{type:"snapshot",run});
                return;
            }
            run.status = "running";
            st.status = "running";
            st.startedAt = new Date().toISOString();
            st.error = undefined;
            st.artifacts = [];
            const t0 = Date.now();
            await saveRunState(pDir, run);
            emitRunEvent(projectId, run.runId, { type: "step_start", stepId: step.id, run });

            const extraFeedback = feedbackByStep.get(step.id);

            if (step.type === "agent") {
                await logStep(st, `Agent ${agent.name} đang xử lý bước '${st.name}'...`);
                const conn = await resolveMuseConnection(storage, project, agent.id, "chat");
                const sysPrompt = await rolePrompt(agent);
                const prevArtifactsSummary = run.steps.slice(0, idx).map((s) => ({
                    stepId: s.stepId,
                    status: s.status,
                    outputSummary: s.outputSummary,
                    artifacts: s.artifacts.map((a) => a.path),
                }));
                const episodeId = `EP_${run.runId.slice(-6).toUpperCase()}`;
                const tplVars: Record<string, string> = {
                    title: run.title,
                    brief: run.brief,
                    sceneCount: String(run.sceneCount),
                    episodeId,
                    feedback: extraFeedback || "",
                };

                const jsonGuard = step.outputFormat === "json" && !step.syncToCanvas
                    ? `\nQUAN TRỌNG VỀ JSON: Chỉ trả về duy nhất 1 đối tượng JSON hợp lệ (không thêm lời giải thích). Bên trong các chuỗi giá trị (như vprompt, dialogue), dùng dấu nháy đơn '...' thay vì dấu nháy kép "..." để không làm hỏng JSON. Đúng chủ đề "${run.title}" và số cảnh shots PHẢI bằng ${run.sceneCount}.`
                    : "";

                const ledger = path.join(pDir,"SERIES_VARIETY_LEDGER.json");
                const history = agent.id === "showrunner" && existsSync(ledger)
                    ? JSON.parse(await readFile(ledger,"utf8")) : [];
                const recent = ledgerEntries(history).filter(item => item?.runId !== run.runId).slice(-2);
                const userPrompt = (step.promptTemplate
                    ? [
                        expandTemplate(step.promptTemplate, tplVars),
                        recent.length ? "Không lặp hook_mode, setting, reveal_prop của hai tập gần nhất: " + JSON.stringify(recent).slice(-2200) : "",
                        agent.id === "showrunner" ? "Chọn hook_mode theo câu chuyện, đặt is_hook_source. Ghi bgm_moods và sfx_cues gồm shot, hành động, thời điểm, âm thanh." : "",
                        step.syncToCanvas ? JSON.stringify(prevArtifactsSummary).slice(-4000) : "",
                        projectDataBlock,
                        extraFeedback ? `\nYêu cầu chỉnh sửa từ người dùng: ${extraFeedback}` : "",
                    ].filter(Boolean).join("\n")
                    : step.syncToCanvas
                        ? `Hãy tổng kết bàn giao tập phim "${run.title}" dưới dạng JSON { "delivered": true, "title": "...", "summary": "...", "highlights": ["..."] }.\nTrạng thái các bước trước:\n${JSON.stringify(prevArtifactsSummary, null, 2)}`
                        : [
                            `Tạo kịch bản phân cảnh JSON cho tập phim: "${run.title}"`,
                            `Brief: ${run.brief}`,
                            `Số cảnh yêu cầu: ${run.sceneCount}`,
                            projectDataBlock,
                            extraFeedback ? `Yêu cầu chỉnh sửa từ người dùng: ${extraFeedback}` : "",
                            `Trả về JSON chuẩn có cấu trúc:`,
                            `{ "title": "...", "logline": "...", "scenes": [ { "id": "S01", "duration": 5, "imagePrompt": "English cinematic prompt for keyframe...", "videoPrompt": "English motion prompt...", "caption": "Lời thoại/phụ đề tiếng Việt" } ] }`,
                        ].filter(Boolean).join("\n")) + jsonGuard;

                const callAgentChat = async (promptText: string, attempt: number): Promise<string> => {
                    const resp = await httpRequestRaw(
                        "POST",
                        buildV1Url(conn.baseUrl, "/chat/completions"),
                        { "content-type": "application/json", Authorization: `Bearer ${conn.apiKey}` },
                        JSON.stringify({
                            model: conn.model,
                            temperature: conn.temperature,
                            stream: false,
                            user: `swarm:${run.runId}:${step.id}:a${attempt}:${Date.now()}`,
                            messages: [
                                { role: "system", content: sysPrompt || `Bạn là ${agent.name} (${agent.role}).` },
                                { role: "user", content: promptText },
                            ],
                        }),
                        signal,
                        240_000,
                    );
                    if (resp.status >= 400) {
                        throw new Error(`Muse Chat HTTP ${resp.status}: ${resp.data.toString("utf8").slice(0, 300)}`);
                    }
                    const payload = JSON.parse(resp.data.toString("utf8")) as { choices?: Array<{ message?: { content?: string } }> };
                    return payload.choices?.[0]?.message?.content ?? "";
                };

                let content = await callAgentChat(userPrompt, 1);
                let parsed = parseJsonTolerantly(content) as Record<string, unknown> | null;
                if (step.outputFormat === "json" && !parsed) {
                    await logStep(st, `JSON từ ${agent.name} chưa hợp lệ ở lần 1 -> tự động yêu cầu xuất lại JSON sạch...`);
                    content = await callAgentChat(
                        userPrompt + "\nLƯU Ý: Lần trước JSON bị lỗi cú pháp. Hãy chỉ xuất duy nhất 1 khối JSON chuẩn, KHÔNG dùng dấu nháy kép chưa escape trong chuỗi!",
                        2,
                    );
                    parsed = parseJsonTolerantly(content) as Record<string, unknown> | null;
                }

                const outName = step.outputFile || `${step.id}.json`;
                const outRel = `runs/${run.runId}/${outName}`.replace(/\\/g, "/");
                const outAbs = path.join(pDir, outRel);
                await mkdir(path.dirname(outAbs), { recursive: true });
                if (outName.endsWith("episode_blueprint.json")) {
                    if (!parsed || typeof parsed !== "object") {
                        throw new Error(`Không phân tích được JSON hợp lệ cho ${outName} từ ${agent.name}.`);
                    }
                    if (!parsed.episode_id) parsed.episode_id = episodeId;
                    if (!parsed.title) parsed.title = run.title;
                    const validHooks = ["IN_MEDIA_RES", "COLD_LINE_ECU", "HITCHCOCK_SECRET", "CONFRONTATION_OPEN", "SILENT_CONTRAST", "CLIMAX_FLASH_FORWARD"];
                    const available = validHooks.filter(mode => !recent.some(item => item?.hook_mode === mode));
                    if (!available.includes(String(parsed.hook_mode || ""))) {
                        parsed.hook_mode = available[0];
                        await logStep(st, "Hook trùng hoặc không hợp lệ, chuyển sang " + parsed.hook_mode);
                    }
                    if (!Array.isArray(parsed.shots) && Array.isArray(parsed.scenes)) {
                        parsed.shots = parsed.scenes;
                    }
                    if (Array.isArray(parsed.shots) && parsed.shots.length > run.sceneCount) {
                        parsed.shots = parsed.shots.slice(0, run.sceneCount);
                    }
                    if (!Array.isArray(parsed.shots) || parsed.shots.length === 0) {
                        throw new Error(`episode_blueprint.json thiếu danh sách shots hợp lệ.`);
                    }
                }
                await writeFile(outAbs, parsed ? JSON.stringify(parsed, null, 2) : content, "utf8");
                await addArtifact(st, {
                    kind: parsed ? "json" : "text",
                    label: path.basename(outName),
                    path: outRel,
                    url: fileUrl(projectId, outRel),
                });
                st.outputSummary = parsed ? `Đã xuất ${outName}` : content.slice(0, 240);

                if (step.syncToCanvas) {
                    const ledgerPath = path.join(pDir, "SERIES_VARIETY_LEDGER.json");
                    const prevLedger = existsSync(ledgerPath)
                        ? JSON.parse(await readFile(ledgerPath, "utf8").catch(() => "[]"))
                        : [];
                    const entries = ledgerEntries(prevLedger);
                    const packed = path.join(runDir,"01_blueprint","episode_blueprint.json");
                    const bp = existsSync(packed) ? packed : path.join(runDir, "blueprint.json");
                    const episode = existsSync(bp) ? JSON.parse(await readFile(bp,"utf8")) : {};
                    const oldIndex = entries.findIndex(item => item?.runId === run.runId);
                    if (oldIndex >= 0) entries.splice(oldIndex,1);
                    entries.push({ runId: run.runId, episode_id: episode.episode_id || run.runId, title: run.title, brief: run.brief, deliveredAt: new Date().toISOString(),
                        hook_mode:episode.hook_mode, setting:episode.setting, reveal_prop:episode.reveal_prop });
                    await saveJson(ledgerPath, Array.isArray(prevLedger) ? entries : { ...prevLedger, episodes: entries });
                    await logStep(st, `Đã ghi nhận bàn giao vào SERIES_VARIETY_LEDGER.json.`);
                }
            } else if ((step.type === "media" || step.type === "script") && step.scriptPath && !(step.type === "script" && run.postEngine === "hyperframes" && step.allowHyperframes !== false)) {
                const packDir = path.join(snapshot,"pack");
                const scriptAbs = resolvePackScriptPath(packDir,packDir,step.scriptPath);
                const conn = await resolveMuseConnection(storage, project, agent.id, step.type === "media" ? "image" : "video");
                const apiV1 = buildV1Url(conn.baseUrl, "");
                const ffmpegBin = resolveFfmpegPath(storage.directory);
                const ffprobeBin = resolveFfprobeBin(ffmpegBin);
                const binDir = path.isAbsolute(ffmpegBin) ? path.dirname(ffmpegBin) : path.dirname(resolvePythonBin(storage.directory));
                const existingPath = process.env.PATH || process.env.Path || "";
                const nextPath = existingPath ? `${binDir}${path.delimiter}${existingPath}` : binDir;

                const packAssetsDir = path.join(packDir, "03_Tai_Nguyen_Mau");
                const assetsDir = existsSync(packAssetsDir) ? packAssetsDir : resolveAssetsDir(storage.directory);
                const qcGatePath = path.join(path.dirname(scriptAbs), "video_qc_gate.py");
                const episodeId = `EP_${run.runId.slice(-6).toUpperCase()}`;

                const repair = repairShots && step.type === "media" ? await stageKeyframeRepair(runDir, repairShots) : undefined;
                const imageRun = repair?.staged ?? runDir;
                // Optional agent refinement step (e.g. @director refining episode_blueprint.json before Stage 1)
                if (step.refineWithAgent && (extraFeedback || (!existsSync(path.join(runDir,"02_keyframes"))
                    && !(run.referenceEpisode && await hasReferencePlan(runDir))))) {
                    const bpPath = path.join(imageRun, "01_blueprint", "episode_blueprint.json");
                    if (existsSync(bpPath)) {
                        await logStep(st, `Agent ${agent.name} đang tinh chỉnh góc máy, bố cục 9:16 & prompt trong episode_blueprint.json...`);
                        try {
                            const chatConn = await resolveMuseConnection(storage, project, agent.id, "chat");
                            const sysPrompt = await rolePrompt(agent);
                            const currentBp = await readFile(bpPath, "utf8");
                            const refinePrompt = [
                                `Hãy kiểm tra và tinh chỉnh các trường kf_prompt, vprompt, shot_size, camera_angle, eyeline trong episode_blueprint.json dưới đây để đảm bảo khóa nhân vật, bố cục 9:16 không viền đen, và giữ nguyên cấu trúc JSON hợp lệ (bên trong chuỗi dùng dấu nháy đơn '...').`,
                                projectDataBlock,
                                extraFeedback ? `Yêu cầu chỉnh sửa từ người dùng: ${extraFeedback}` : "",
                                `Chỉ trả về JSON hoàn chỉnh của episode_blueprint.json:`,
                                repair ? "Chỉ trả các shot sau khi sửa: " + [...repair.targets].join(", ") : "",
                                JSON.stringify(JSON.parse(currentBp), (field, value) =>
                                    (field === "kf_prompt" || field === "vprompt") && typeof value === "string"
                                        ? value.split("\n[Project references] ")[0] : value),
                            ].filter(Boolean).join("\n\n");
                            const resp = await httpRequestRaw(
                                "POST",
                                buildV1Url(chatConn.baseUrl, "/chat/completions"),
                                { "content-type": "application/json", Authorization: `Bearer ${chatConn.apiKey}` },
                                JSON.stringify({
                                    model: chatConn.model,
                                    temperature: 0.4,
                                    stream: false,
                                    user: `swarm:${run.runId}:${step.id}:refine:${Date.now()}`,
                                    messages: [
                                        { role: "system", content: sysPrompt || `Bạn là ${agent.name}.` },
                                        { role: "user", content: refinePrompt },
                                    ],
                                }),
                                signal,
                                240_000,
                            );
                            if (resp.status < 400) {
                                const payload = JSON.parse(resp.data.toString("utf8")) as { choices?: Array<{ message?: { content?: string } }> };
                                const refined = parseJsonTolerantly(payload.choices?.[0]?.message?.content ?? "") as Record<string, unknown> | null;
                                if (refined && Array.isArray(refined.shots) && refined.shots.length > 0) {
                                    const shotsArr = refined.shots.length > run.sceneCount ? refined.shots.slice(0, run.sceneCount) : refined.shots;
                                    const original = JSON.parse(currentBp);
                                    const fields = ["kf_prompt","vprompt","shot_size","camera_angle","eyeline"];
                                    for (const shot of original.shots) {
                                        if (repair && !repair.targets.has(shot.id)) continue;
                                        const update = shotsArr.find(item => item?.id === shot.id);
                                        for (const field of fields) {
                                            if (typeof update?.[field] === "string" && update[field].trim()) shot[field] = update[field];
                                        }
                                    }
                                    await writeFile(bpPath, JSON.stringify(original, null, 2), "utf8");
                                    await logStep(st, `${agent.name} đã cập nhật ${shotsArr.length} shot trong episode_blueprint.json.`);
                                }
                            }
                        } catch (refErr) {
                            await logStep(st, `Bỏ qua tinh chỉnh ${agent.name} (${refErr instanceof Error ? refErr.message : String(refErr)}), tiếp tục chạy script.`);
                        }
                    }
                }

                if (repair) {
                    const file = path.join(imageRun, "01_blueprint", "episode_blueprint.json");
                    const bp = JSON.parse(await readFile(file, "utf8"));
                    for (const shot of bp.shots) {
                        if (repair.targets.has(shot.id)) {
                            shot.kf_prompt = shot.kf_prompt.split("\n[Project references] ")[0] +
                                "\nSửa riêng cảnh " + shot.id + " theo nhận xét QC, giữ nguyên nhận diện và chỗ ngồi: " + extraFeedback;
                        }
                    }
                    await saveJson(file, bp);
                    await logStep(st, "Vẽ lại riêng " + [...repair.targets].join(", ") + ". Giữ nguyên các ảnh còn lại.");
                }
                let mediaRoot=snapshot;
                if(step.type==="media" && step.scriptPath.endsWith("swarm_episode_runner_template.py")){
                    if (repair && run.referenceEpisode) {
                        mediaRoot = repair.inputs;
                        if (!existsSync(path.join(mediaRoot, "inputs", "cast.json"))) throw Error("Thiếu bộ tham chiếu gốc khi sửa cảnh.");
                    } else if(run.referenceEpisode){
                        const chat=await resolveMuseConnection(storage,project,agent.id,"chat");
                        mediaRoot=await prepareReferences(pDir,runDir,projectId,run.referenceEpisode,signal,
                            msg=>logStep(st,msg),async prompt=>{
                                const response=await httpRequestRaw("POST",buildV1Url(chat.baseUrl,"/chat/completions"),
                                    {"content-type":"application/json",Authorization:"Bearer "+chat.apiKey},
                                    JSON.stringify({model:chat.model,temperature:0.1,user:"reference-plan-"+run.runId,
                                        messages:[{role:"user",content:prompt}]}),signal,180000);
                                if(response.status>=400)throw Error("Lập danh sách ảnh mẫu thất bại HTTP "+response.status);
                                return parseJsonTolerantly(JSON.parse(response.data.toString()).choices?.[0]?.message?.content??"");
                            },prompt=>requestReference(conn,signal,prompt));
                    }
                    const count=await bindReferences(imageRun,mediaRoot,run.referenceEpisode?mediaRoot:runDir);
                    if(count)await logStep(st,"Đã đối chiếu tham chiếu cho "+count+" cảnh. Xem 01_blueprint/references.json");
                }
                const vars: Record<string, string> = {
                    runDir: imageRun,
                    projectDir: pDir,
                    packDir,
                    inputsDir: path.join(mediaRoot, "inputs"),
                    assetsDir,
                    episodeId,
                    qcGatePath,
                    maxWorkers: String(step.concurrency ?? 5),
                };
                const stageArgLists: string[][] = step.scriptStages && step.scriptStages.length > 0
                    ? step.scriptStages
                    : [step.scriptArgs ?? []];
                const isPython = scriptAbs.toLowerCase().endsWith(".py");
                const runnerBin = isPython ? resolvePythonBin(storage.directory) : process.execPath;
                const scriptEnv: NodeJS.ProcessEnv = {
                    ...process.env,
                    PATH: nextPath,
                    Path: nextPath,
                    MUSE_API_BASE: apiV1,
                    MUSE_BASE_URL: apiV1,
                    MUSE_API_KEY: conn.apiKey,
                    FFMPEG_BIN: ffmpegBin,
                    FFPROBE_BIN: ffprobeBin,
                    SWARM_ASSETS_DIR: assetsDir,
                    SWARM_QC_DIR:path.join(runDir,"04_qc_reports","vault"),
                    PYTHONDONTWRITEBYTECODE:"1",
                    PYTHONIOENCODING: "utf-8",
                };

                for (let si = 0; si < stageArgLists.length; si++) {
                    const expanded = stageArgLists[si].map((a) => expandTemplate(a, vars));
                    if (project.packId === "nam-drama-muse-v52" && expanded.includes("--stage")) {
                        const stage = expanded[expanded.indexOf("--stage") + 1];
                        if (stage === "2" && editOnlyRetry) {
                            await logStep(st, "QC: dùng lại clip và Whisper, chỉ dựng lại hậu kỳ.");
                            continue;
                        }
                        if (stage==="2") {
                            const repair=agentById.get("repair")??agentById.get("coordinator");
                            if(repair)scriptEnv.SWARM_REPAIR_ROLE=(await rolePrompt(repair)).slice(0,3000);
                        }
                        if (stage === "3") {
                            editOnlyRetry = false;
                            const chat = await resolveMuseConnection(storage, project, agent.id, "chat");
                            scriptEnv.MUSE_API_BASE = buildV1Url(chat.baseUrl, "");
                            scriptEnv.MUSE_API_KEY = chat.apiKey;
                            scriptEnv.SWARM_EDIT_MODEL = chat.model;
                            scriptEnv.SWARM_PRODUCER_DIR = path.resolve(roleDir, agent.folder);
                            scriptEnv.SWARM_PRODUCER_PROFILE = JSON.stringify({name:agent.name,profile:agent.profile,memory:notes[agent.id]});
                            scriptEnv.SWARM_EDIT_FEEDBACK = extraFeedback || "";
                        }
                    }
                    const cmdArgs = isPython ? ["-u", scriptAbs, ...expanded] : [scriptAbs, ...expanded];
                    await logStep(st, `Chạy script (${si + 1}/${stageArgLists.length}): ${path.basename(scriptAbs)} ${expanded.join(" ")}`);
                    await runScriptStreaming(
                        runnerBin,
                        cmdArgs,
                        { cwd: runDir, env: scriptEnv, signal },
                        (line) => { void logStep(st, line); },
                    );
                }

                if (repair) {
                    await repair.publish();
                    repairShots = undefined;
                }
                // Auto-scan generated artifacts
                const scanRoots = step.type === "media"
                    ? [path.join(runDir, "02_keyframes")]
                    : [path.join(runDir, "03_production")];
                let foundArtifacts: SwarmArtifact[] = [];
                for (const root of scanRoots) {
                    foundArtifacts = foundArtifacts.concat(await scanDirArtifacts(pDir, root, projectId));
                }
                if (foundArtifacts.length === 0) {
                    foundArtifacts = await scanDirArtifacts(pDir, runDir, projectId);
                }
                for (const art of foundArtifacts) {
                    await addArtifact(st, art);
                }

                const finalVid = foundArtifacts.find((a) => a.kind === "video" && /final\.mp4$/i.test(a.label))
                    || foundArtifacts.find((a) => a.kind === "video");
                if (finalVid && step.type === "script") {
                    run.finalVideo = finalVid.path;
                    await saveRunState(pDir, run);
                }
                st.outputSummary = `Hoàn tất script (${foundArtifacts.length} sản phẩm${finalVid ? `, video: ${finalVid.label}` : ""}).`;
            } else if (step.type === "media") {
                const { ratio, pixels } = normalizeImageSizeForMuse(step.aspectRatio, step.size);
                const conn = await resolveMuseConnection(storage, project, agent.id, "image");

                // Load scenes from sourceStepId blueprint.json
                let scenes: Array<{ id?: string; imagePrompt?: string; prompt?: string; caption?: string }> = [];
                const bpPath = path.join(runDir, "blueprint.json");
                if (existsSync(bpPath)) {
                    try {
                        const bp = JSON.parse(await readFile(bpPath, "utf8")) as { scenes?: typeof scenes };
                        if (Array.isArray(bp.scenes)) scenes = bp.scenes;
                    } catch { /* fallback */ }
                }
                if (scenes.length === 0) {
                    scenes = Array.from({ length: run.sceneCount }, (_, i) => ({
                        id: `S${String(i + 1).padStart(2, "0")}`,
                        imagePrompt: `${run.brief}, cinematic scene ${i + 1}, vertical drama film still, photorealistic`,
                    }));
                }

                // Load reference images from inputs/
                const inputsDir = path.join(snapshot, "inputs");
                const refFiles = (await readdir(inputsDir).catch(() => []))
                    .filter((f) => /\.(png|jpg|jpeg|webp)$/i.test(f))
                    .slice(0, 4);
                const refDataUrls: string[] = [];
                for (const rf of refFiles) {
                    const ext = path.extname(rf).toLowerCase();
                    const mime = MIME_MAP[ext] || "image/png";
                    const b64 = (await readFile(path.join(inputsDir, rf))).toString("base64");
                    refDataUrls.push(`data:${mime};base64,${b64}`);
                }

                await logStep(st, `Tạo ${scenes.length} ảnh Keyframe (${ratio} / ${pixels}, ${refDataUrls.length} ảnh tham chiếu)...`);
                const savedPaths: string[] = [];

                let anchor = "";
                const generateFrame = async (scene: typeof scenes[number], i: number) => {
                    const sid = scene.id || `S${String(i + 1).padStart(2, "0")}`;
                    const promptText = [scene.imagePrompt || scene.prompt || run.brief, extraFeedback ? `Adjustment: ${extraFeedback}` : ""].filter(Boolean).join(". ");
                    const reqBody: Record<string, unknown> = {
                        model: conn.model,
                        prompt: promptText,
                        size: pixels,
                        n: 1,
                        response_format: "url",
                    };
                    if (!isSafeId(sid)) throw Error("ID cảnh không hợp lệ");
                    const sceneRef = path.join(inputsDir, "scenes", sid + ".png");
                    if (existsSync(sceneRef)) {
                        reqBody.image = [frameDataUrl(await readFile(sceneRef))];
                    } else if (refDataUrls.length > 0) reqBody.image = refDataUrls;
                    else if (anchor) {
                        reqBody.image = [anchor];
                        reqBody.prompt = "Use the attached opening frame as continuity reference. Preserve the exact identities, hairstyles, clothing, room geometry, furniture, props and lighting whenever they recur. Follow the requested framing and action. " + promptText;
                    }
                    const rel="runs/"+run.runId+"/"+sid+".png";
                    const abs=path.join(pDir,rel);
                    const file=abs+".request.json";
                    const signature=createHash("sha256").update(JSON.stringify(reqBody)).digest("hex");
                    const checkpoint=existsSync(file)?JSON.parse(await readFile(file,"utf8")):null;
                    const validate=async (img:string)=>execProcess(resolvePythonBin(storage.directory),
                        ["-c","import sys;from PIL import Image;Image.open(sys.argv[1]).verify()",img],runDir,signal);
                    if(checkpoint?.signature===signature && checkpoint.status==="completed" && existsSync(abs)){
                        await validate(abs);
                        savedPaths[i]=abs;
                        await addArtifact(st,{kind:"image",label:sid+".png",path:rel,url:fileUrl(projectId,rel),mimeType:"image/png"});
                        return;
                    }
                    if (["submitting", "submitted"].includes(checkpoint?.status) &&
                        (!checkpoint.key || checkpoint.signature !== signature)) {
                        throw Error("Cần đối soát lượt tạo ảnh " + sid + " trước khi gửi yêu cầu khác.");
                    }
                    signal.throwIfAborted();
                    const progress: ImageProgress = checkpoint?.signature === signature && checkpoint?.key && checkpoint.status !== "failed"
                        ? checkpoint : { status: "submitting", key: randomUUID() };
                    const persist = (state: ImageProgress) => saveJson(file, { ...state, signature });
                    await logStep(st, (progress.taskId ? "Tiếp tục tải ảnh " : "Đang gọi muse-image cho ") + sid + "…");
                    const json = await generateSwarmImage(conn, reqBody, signal, progress, async state => {
                        Object.assign(progress, state);
                        await persist(state);
                    }).catch((error: Error) => {
                        signal.throwIfAborted();
                        throw Error(sid + ": " + error.message);
                    });
                    const first = json.data?.[0];
                    let imgBuf: Buffer;
                    if (first?.b64_json) {
                        imgBuf = Buffer.from(first.b64_json, "base64");
                    } else if (first?.url) {
                        const media = new URL(first.url, conn.baseUrl);
                        const headers: Record<string, string> = {};
                        if (media.origin === new URL(conn.baseUrl).origin) headers.Authorization = "Bearer " + conn.apiKey;
                        const dl = await readImageResponse(media.href, headers, signal);
                        if (dl.status !== 200) throw Error(sid + ": Tải ảnh HTTP " + dl.status);
                        imgBuf = dl.data;
                    } else {
                        throw new Error(`muse-image ${sid} trả về dữ liệu trống.`);
                    }
                    await writeFile(abs+".partial",imgBuf,{flush:true});
                    await validate(abs+".partial");
                    if (existsSync(abs)) await rename(abs, abs + ".previous-" + Date.now());
                    await rename(abs+".partial",abs);
                    await persist({ ...progress, status: "completed" });
                    savedPaths[i] = abs;
                    await addArtifact(st, { kind: "image", label: `${sid}.png`, path: rel, url: fileUrl(projectId, rel), mimeType: "image/png" });
                };
                if (!refDataUrls.length && scenes.length > 1) {
                    await generateFrame(scenes[0], 0);
                    anchor = frameDataUrl(await readFile(savedPaths[0]));
                    await logStep(st, "Dùng ảnh mở đầu làm tham chiếu nhân vật và bối cảnh cho các cảnh sau.");
                }
                const offset = anchor ? 1 : 0;
                await runWithConcurrency(scenes.slice(offset), Math.min(MEDIA_WORKERS, step.concurrency ?? MEDIA_WORKERS),
                    (scene, i) => generateFrame(scene, i + offset));

                const validPaths = savedPaths.filter(Boolean);
                const sheetRel = `runs/${run.runId}/Check_KFs.jpg`;
                const sheetOk = await buildContactSheet(validPaths, path.join(pDir, sheetRel), storage.directory, signal);
                if (sheetOk) {
                    await addArtifact(st, { kind: "contact_sheet", label: "Check_KFs.jpg", path: sheetRel, url: fileUrl(projectId, sheetRel), mimeType: "image/jpeg" });
                }
                st.outputSummary = `Đã tạo ${validPaths.length} ảnh Keyframe${sheetOk ? " + Check_KFs.jpg" : ""}.`;
            } else if (step.type === "script") {
                const ratio = step.aspectRatio || "9:16";
                const maxDur = Math.min(10, Math.max(1, step.maxDuration ?? 8));
                const conn = await resolveMuseConnection(storage, project, agent.id, "video");

                let scenes: Array<{ id?: string; duration?: number; videoPrompt?: string; imagePrompt?: string; caption?: string }> = [];
                const bpPath = path.join(runDir, "blueprint.json");
                if (existsSync(bpPath)) {
                    try {
                        const bp = JSON.parse(await readFile(bpPath, "utf8")) as { scenes?: typeof scenes };
                        if (Array.isArray(bp.scenes)) scenes = bp.scenes;
                    } catch { /* fallback */ }
                }
                if (scenes.length === 0) {
                    scenes = Array.from({ length: run.sceneCount }, (_, i) => ({
                        id: `S${String(i + 1).padStart(2, "0")}`,
                        duration: Math.min(5, maxDur),
                        videoPrompt: `${run.brief}, cinematic motion scene ${i + 1}`,
                    }));
                }

                await logStep(st, `Bắt đầu quay ${scenes.length} clip muse-video (${ratio}, <=${maxDur}s, song song ${step.concurrency ?? 5})...`);
                const clipPaths: string[] = [];
                const captions: string[] = [];

                await runWithConcurrency(scenes, Math.min(MEDIA_WORKERS, step.concurrency ?? MEDIA_WORKERS), async (scene, i) => {
                    const sid = scene.id || `S${String(i + 1).padStart(2, "0")}`;
                    if(!isSafeId(sid))throw new Error("ID cảnh không hợp lệ");
                    const dur = Math.min(10, Math.max(1, Math.round(scene.duration ?? 5)));
                    const kfPath = path.join(runDir, `${sid}.png`);
                    const body: Record<string, unknown> = {
                        model: conn.model,
                        prompt: [scene.videoPrompt || scene.imagePrompt || run.brief, extraFeedback ? `Yêu cầu chỉnh sửa từ người dùng: ${extraFeedback}` : ""].filter(Boolean).join(". "),
                        size: ratio,
                        duration: dur,
                    };
                    if (existsSync(kfPath)) {
                        body.image = frameDataUrl(await readFile(kfPath));
                    } else if (workflow.steps.some(item => item.type === "media")) {
                        throw Error("Thiếu ảnh đầu cảnh " + sid + ". Dừng trước khi gửi video.");
                    }
                    const clipName = "clip_"+String(i+1).padStart(2,"0")+".mp4";
                    const rel = "runs/"+run.runId+"/"+clipName;
                    const abs = path.join(pDir,rel);
                    const stateFile=abs+".scene.json";
                    const fingerprint=createHash("sha256").update(JSON.stringify(body)).digest("hex");
                    let previous=existsSync(stateFile)?JSON.parse(await readFile(stateFile,"utf8")):null;
                    const inspect=async(file:string)=>{
                        const probe=await execProcess(resolveFfprobeBin(resolveFfmpegPath(storage.directory)),
                            ["-v","error","-select_streams","v:0","-show_entries","stream=width,height:format=duration","-of","json",file],runDir,signal);
                        const info=JSON.parse(probe.stdout);
                        if (!info.streams?.[0]?.width || !(Number(info.format?.duration)>0)) throw new Error("Video không hợp lệ "+sid);
                    };
                    if (previous && previous.fingerprint !== fingerprint) {
                        if (!["artifact_ready","failed","invalid_media"].includes(previous.status)) {
                            throw new Error("Đầu vào đã đổi khi lượt trước chưa kết thúc: " + sid);
                        }
                        const archive = path.join(runDir, "versions", sid + "-" + Date.now());
                        await mkdir(archive, {recursive:true});
                        await copyFile(stateFile, path.join(archive, path.basename(stateFile)));
                        if (existsSync(abs)) await rename(abs, path.join(archive, clipName));
                        previous = null;
                        await logStep(st, "Đã lưu phiên bản cũ trước khi quay lại " + sid);
                    }
                    const attach=async()=>{
                        clipPaths[i]=abs;
                        captions[i]=scene.caption||"";
                        await addArtifact(st,{kind:"video",label:clipName,path:rel,url:fileUrl(projectId,rel),mimeType:"video/mp4"});
                    };
                    if (existsSync(abs) && (await stat(abs)).size>0) {
                        try {
                            await inspect(abs);
                            if (!previous?.sha256 || previous.sha256===createHash("sha256").update(await readFile(abs)).digest("hex")) return await attach();
                        } catch { signal.throwIfAborted(); }
                    }
                    const obtainClip = async (previewRetry: boolean): Promise<void> => {
                        const retryable = previous?.status === "failed" || previous?.status === "invalid_media";
                        const task:{id?:string}={id:retryable ? undefined : previous?.taskId};
                        if (!task.id) {
                            if(previous && !retryable) throw new Error("Chưa xác minh lượt gửi "+sid+", cần kiểm tra trước khi tạo lại");
                            signal.throwIfAborted();
                            await saveJson(stateFile,{status:"submitting",sid,fingerprint});
                            await logStep(st, `Gửi lệnh tạo video ${sid} (${dur}s)...`);
                            const created = await httpRequestRaw(
                                "POST",
                                buildV1Url(conn.baseUrl, "/videos"),
                                { "content-type": "application/json", Authorization: `Bearer ${conn.apiKey}` },
                                JSON.stringify(body),
                                signal,
                                60_000,
                            );
                            if (created.status >= 400) {
                                throw new Error(`muse-video ${sid} HTTP ${created.status}: ${created.data.toString("utf8").slice(0, 240)}`);
                            }
                            task.id=JSON.parse(created.data.toString("utf8")).id;
                            if (!task.id) throw new Error(`muse-video ${sid} không trả về task id.`);

                            await saveJson(stateFile,{sid,fingerprint,status:"remote_submitted",taskId:task.id,previewRetry});
                        }
                        // Poll GET /v1/videos/{id} reading result.url
                        let videoUrl = "";
                        for (let attempt = 0; attempt < 150; attempt++) {
                            if (signal.aborted) throw new Error("Cancelled");
                            await new Promise((r) => setTimeout(r, 3000));
                            const poll = await readImageResponse(
                                buildV1Url(conn.baseUrl, `/videos/${encodeURIComponent(task.id)}`),
                                { Authorization: `Bearer ${conn.apiKey}` },
                                signal,
                            );
                            if (poll.status >= 400) continue;
                            const state = JSON.parse(poll.data.toString("utf8")) as {
                                status?: string;
                                result?: { url?: string };
                                error?: { message?: string } | string;
                            };
                            if (state.status === "failed" || state.status === "cancelled") {
                                await saveJson(stateFile,{sid,fingerprint,status:"failed",taskId:task.id});
                                const emsg = typeof state.error === "string" ? state.error : state.error?.message || "Video failed";
                                throw new Error(`muse-video ${sid} thất bại: ${emsg}`);
                            }
                            if (state.status === "succeeded" && state.result?.url) {
                                videoUrl = state.result.url;
                                break;
                            }
                        }
                        if (!videoUrl) throw new Error(`muse-video ${sid} quá thời gian chờ.`);

                        const media = new URL(videoUrl, conn.baseUrl);
                        const headers: Record<string,string> = {};
                        if (media.origin === new URL(conn.baseUrl).origin) headers.Authorization = "Bearer " + conn.apiKey;
                        const dl = await readImageResponse(media.href, headers, signal, 180_000);
                        if(dl.status!==200)throw new Error("Tải clip HTTP "+dl.status);
                        if (dl.data.toString("ascii",4,8)!=="ftyp" && dl.data.toString("hex",0,4)!=="1a45dfa3") {
                            previous = {sid,fingerprint,status:"invalid_media",taskId:task.id,previewRetry};
                            await saveJson(stateFile,previous);
                            const preview = dl.data.toString("ascii",8,12)==="WEBP" ||
                                dl.data.toString("hex",0,4)==="89504e47" || dl.data.toString("hex",0,3)==="ffd8ff";
                            if (preview && !previewRetry && run.mode === "auto") {
                                await logStep(st, sid + ": Router trả ảnh thay cho video. Tự quay lại riêng cảnh này một lần.");
                                return obtainClip(true);
                            }
                            throw new Error(sid + ": Máy chủ trả ảnh hoặc tệp sai định dạng. Chạy lại để tạo riêng clip lỗi.");
                        }
                        await writeFile(abs+".partial",dl.data,{flush:true});
                        await inspect(abs+".partial");
                        if(existsSync(abs)) await rename(abs,abs+".invalid-"+Date.now());
                        await rename(abs+".partial",abs);
                        await saveJson(stateFile,{sid,fingerprint,taskId:task.id,status:"artifact_ready",bytes:dl.data.length,
                            sha256:createHash("sha256").update(dl.data).digest("hex")});
                        await attach();
                    };
                    await obtainClip(previous?.status === "remote_submitted" && previous.previewRetry === true);
                });

                const finalRel = `runs/${run.runId}/final.mp4`;
                const finalAbs = path.join(pDir, finalRel);
                const useHyperframes = run.postEngine === "hyperframes" && step.allowHyperframes !== false;

                let cuts;
                if (useHyperframes) {
                    await logStep(st, "Đang dựng phim hậu kỳ bằng HyperFrames...");
                    const hfRes = await hfCompose(storage, {
                        title: run.title,
                        aspectRatio: ratio,
                        clips: clipPaths.map((p, i) => ({ key: p, caption: captions[i] || undefined, transition: "fade" })),
                        autoRender: true,
                        quality: "looks",
                        outputPath: finalAbs,
                    }, signal);
                    if (!hfRes.ok) throw new Error(`HyperFrames render thất bại: ${JSON.stringify(hfRes.check).slice(0, 300)}`);
                } else {
                    await logStep(st, "Đang ghép phim hậu kỳ bằng FFmpeg (libx264 + phụ đề + BGM)...");
                    cuts = await concatVideosWithFfmpeg(clipPaths, captions, finalAbs, ratio, storage.directory, signal);
                }

                run.finalVideo = finalRel;
                await addArtifact(st, { kind: "video", label: "final.mp4", path: finalRel, url: fileUrl(projectId, finalRel), mimeType: "video/mp4" });

                // Run independent video_qc_gate.py
                try {
                    await logStep(st, "Đang chạy cổng kiểm duyệt độc lập video_qc_gate.py...");
                    const qc = await runVideoQcInspect(storage, { key: finalAbs, cuts }, signal);
                    if (qc.audit) {
                        const auditRel = `runs/${run.runId}/qc_audit.json`;
                        await writeFile(path.join(pDir, auditRel), JSON.stringify(qc.audit, null, 2), "utf8");
                        await addArtifact(st, { kind: "json", label: "qc_audit.json", path: auditRel, url: fileUrl(projectId, auditRel) });
                    }
                    for (const sheet of qc.sheets) {
                        const dstRel = `runs/${run.runId}/${sheet.filename}`;
                        await copyFile(sheet.path, path.join(pDir, dstRel));
                        await addArtifact(st, { kind: "qc_sheet", label: sheet.filename, path: dstRel, url: fileUrl(projectId, dstRel), mimeType: "image/jpeg" });
                    }
                } catch (qcErr) {
                    await logStep(st, `Cảnh báo QC Gate: ${qcErr instanceof Error ? qcErr.message : String(qcErr)}`);
                }

                st.outputSummary = `Đã xuất final.mp4 từ ${clipPaths.length} clip.`;
            } else if (step.type === "gate") {
                st.gateDecision = undefined;
                const shouldPause = run.mode === "gated" && step.pauseInGatedMode !== false;
                if (shouldPause) {
                    run.status = "waiting_gate";
                    st.status = "waiting_gate";
                    await logStep(st, "Đang chờ người dùng duyệt tại Gate (Duyệt & Tiếp tục hoặc Yêu cầu làm lại)...");
                    await saveRunState(pDir, run);
                    emitRunEvent(projectId, run.runId, { type: "gate_waiting", stepId: step.id, run });

                    const decision = restored ?? await new Promise<{ decision: "approve" | "reject"; feedback?: string }>((resolve, reject) => {
                        const onAbort = () => reject(new Error("Run cancelled while waiting at gate."));
                        signal.addEventListener("abort", onAbort, { once: true });
                        ctrl.gateResolvers.set(step.id, (val) => {
                            signal.removeEventListener("abort", onAbort);
                            resolve(val);
                        });
                    });

                    restored=undefined;
                    st.gateDecision = { ...decision, decidedAt: new Date().toISOString() };
                    if (decision.decision === "reject") {
                        const retryIdx = step.retryStepId ? workflow.steps.findIndex((s) => s.id === step.retryStepId) : -1;
                        if (retryIdx >= 0 && st.retryCount < (step.maxRetries ?? 2)) {
                            st.retryCount += 1;
                            editOnlyRetry = project.packId === "nam-drama-muse-v52" && workflow.steps[retryIdx].type === "script";
                            if (decision.feedback) feedbackByStep.set(step.retryStepId!, decision.feedback);
                            await logStep(st, `Người dùng yêu cầu làm lại bước '${step.retryStepId}' (lần ${st.retryCount}): ${decision.feedback || ""}`);
                            st.status = "pending";
                            idx = retryIdx;
                            continue;
                        }
                        throw new Error(`Gate '${step.id}' bị từ chối: ${decision.feedback || "Đã hết lượt thử lại."}`);
                    }
                    await logStep(st, `Đã duyệt Gate '${step.id}'.`);
                    st.outputSummary = "Người dùng đã duyệt.";
                } else {
                    await logStep(st, `Chế độ Tự động: ${agent.name} đang kiểm duyệt độc lập...`);
                    const conn = await resolveMuseConnection(storage, project, agent.id, "chat");
                    const targetStep = workflow.steps.find((s) => s.id === step.targetStepId);
                    const isKeyframeGate = targetStep?.type === "media" || step.id.toLowerCase().includes("keyframe");

                    const production = path.join(runDir, "03_production");
                    const v52 = project.packId === "nam-drama-muse-v52" && run.postEngine === "ffmpeg" && !!targetStep?.scriptPath;
                    const qcDir = v52 ? path.join(production, "qc_inspect") : runDir;
                    const files = isKeyframeGate
                        ? [path.join(v52 ? path.join(runDir, "02_keyframes") : runDir, "Check_KFs.jpg")]
                        : ["QC_FINAL_ALL_CUTS_FULL.jpg", "QC_FINAL_ALL_CUTS_ZOOM.jpg", "QC_TRANSITION_PAIRS.jpg", "QC_SPEAKER_LIPSYNC_STRIP.jpg", "QC_ENDCARD_6FRAMES_STRIP.jpg"]
                            .map(name => path.join(qcDir, name)).filter(file => existsSync(file));
                    if (!files.length || (v52 && !isKeyframeGate && files.length !== 5) || !existsSync(files[0])) throw new Error("Thiếu ảnh kiểm định QC.");
                    const images = await Promise.all(files.map(async file => ({
                        type: "image_url", image_url: { url: "data:image/jpeg;base64," + (await readFile(file)).toString("base64") },
                    })));
                    const audit = isKeyframeGate ? null : JSON.parse(await readFile(path.join(qcDir, "qc_audit.json"), "utf8"));
                    const machineFail = !!audit && (audit.machine_failures?.length > 0 ||
                        (v52 && audit.machine_status !== "READY_FOR_VISUAL_SIGN_OFF"));
                    const gate = isKeyframeGate ? "gate1" : "gate2";
                    const bpFile = v52 ? path.join(runDir, "01_blueprint", "episode_blueprint.json") : path.join(runDir, "blueprint.json");
                    const blueprint = existsSync(bpFile) ? JSON.parse(await readFile(bpFile, "utf8")) : {};
                    const variety = isKeyframeGate && (v52 || (blueprint.hook_mode && existsSync(path.join(runDir, ".snapshot", "pack", "02_Cong_Cu_Va_Scripts", "variety_ledger_tool.py"))))
                        ? await checkGateVariety(pDir, runDir, resolvePythonBin(storage.directory), signal, bpFile)
                        : undefined;
                    if (variety) await logStep(st, "Đã kiểm tra đa dạng và thời lượng. Gửi kết quả cùng kịch bản cho Gate 1.");
                    const qcContext = JSON.stringify({
                        gate, title: run.title, scenes: run.sceneCount,
                        "episode_blueprint.json": isKeyframeGate ? {
                            ...blueprint,
                            scenes: blueprint.scenes?.map(({ imagePrompt, videoPrompt, ...scene }: Record<string, unknown>) => scene),
                            shots: blueprint.shots?.map(({ kf_prompt, vprompt, ...scene }: Record<string, unknown>) => scene),
                        } : undefined,
                        "variety_ledger_tool.py check": variety,
                        hook: blueprint.hook_mode, seat_lock: blueprint.seat_lock,
                        dialogue: (blueprint.shots ?? blueprint.scenes)?.map((shot: Record<string, unknown>) => [shot.id, shot.dialogue ?? shot.caption]),
                        machine_status: audit?.machine_status, failures: audit?.machine_failures,
                        audio_review: audit ? blueprint.audio_review : undefined,
                        cta_question: blueprint.cta_question,
                        audit: audit ? JSON.stringify(audit).slice(0, 6500) : undefined,
                    });
                    await logStep(st, gate + ": gửi " + images.length + " bảng ảnh để kiểm duyệt.");

                    const instructions = await rolePrompt(agent, gate) + (variety
                        ? "\nDữ liệu JSON kèm ảnh chứa episode_blueprint.json (lược bỏ prompt dựng hình) và kết quả thực thi variety_ledger_tool.py check. Đối chiếu từng cảnh với action, seat_lock và prop_continuity. Nếu cần sửa ảnh, thêm trường redo_shots là mảng mã cảnh cần vẽ lại, không liệt kê cảnh đạt."
                        : "");
                    const report = await requestQcReport(async correction => {
                        const resp = await httpRequestRaw(
                            "POST",
                            buildV1Url(conn.baseUrl, "/chat/completions"),
                            { "content-type": "application/json", Authorization: `Bearer ${conn.apiKey}` },
                            JSON.stringify({
                                model: conn.model,
                                temperature: 0,
                                stream: false,
                                user: `swarm:${run.runId}:${step.id}:qc:${Date.now()}`,
                                messages: [
                                    { role: "system", content: instructions +
                                        '\nChỉ trả JSON {"score":0,"hard_fails":[],"notes":"nêu bằng chứng hình ảnh và cách sửa","verdict":"FAIL"}. Chấm từ 0 đến 100. verdict chỉ nhận "PASS" hoặc "FAIL". Không thêm lời dẫn hoặc Markdown.' + correction },
                                    { role: "user", content: [{type:"text", text:qcContext}, ...images] },
                                ],
                            }),
                            signal,
                            120_000,
                        );
                        if (resp.status >= 400) throw new Error("QC API HTTP " + resp.status);
                        return resp.data.toString("utf8");
                    }, message => logStep(st, message), signal);
                    const verdict = !machineFail && report.score >= 95 && !report.hard_fails.length && report.verdict === "PASS" ? "PASS" : "FAIL";
                    const notes = [report.score + "/100", report.notes, ...report.hard_fails.map(f => JSON.stringify(f)),
                        ...(machineFail ? [JSON.stringify(audit.machine_failures || audit.machine_status)] : [])].join(" | ");
                    const reports = path.join(runDir, "04_qc_reports");
                    await mkdir(reports,{recursive:true});
                    const file = gate + "_score.json";
                    const rel = path.relative(pDir,path.join(reports,file)).replaceAll("\\","/");
                    await writeFile(path.join(reports,file), JSON.stringify({...report, verdict, machineFail, notes}, null, 2));
                    await addArtifact(st,{kind:"json",label:file,path:rel,url:fileUrl(projectId,rel),mimeType:"application/json"});
                    await logStep(st, verdict + " " + notes);
                    if (!onlySingleStep && verdict === "FAIL" && step.retryStepId && st.retryCount < (step.maxRetries ?? 2)) {
                        const retryIdx = workflow.steps.findIndex((s) => s.id === step.retryStepId);
                        if (retryIdx >= 0) {
                            st.retryCount += 1;
                            if (v52 && isKeyframeGate) {
                                repairShots = report.redo_shots ?? report.hard_fails.flatMap(item => {
                                    const id = typeof item === "string" && item.match(/^\s*(S\d+)\s*[:–-]/i);
                                    return id ? [id[1].toUpperCase()] : [];
                                });
                                if (!repairShots.length) throw Error("QC chưa chỉ rõ cảnh cần sửa. " + notes);
                            }
                            editOnlyRetry = v52 && !isKeyframeGate;
                            feedbackByStep.set(step.retryStepId, notes);
                            await logStep(st, `Auto-QC FAIL (${notes}) -> tự động chạy lại '${step.retryStepId}' (lần ${st.retryCount}).`);
                            st.status = "pending";
                            idx = retryIdx;
                            continue;
                        }
                    }
                    if (verdict === "FAIL") {
                        st.gateDecision = {decision:"reject",feedback:notes,decidedAt:new Date().toISOString()};
                        throw new Error("QC chưa đạt: " + notes);
                    }
                    st.gateDecision = { decision: "approve", feedback: notes, decidedAt: new Date().toISOString() };
                    st.outputSummary = `${verdict}: ${notes}`;
                }
            }

            st.status = "completed";
            st.finishedAt = new Date().toISOString();
            st.elapsedMs = Date.now() - t0;
            if (step.type==="gate") run.status="running";
            await saveRunState(pDir, run);
            emitRunEvent(projectId, run.runId, { type: "step_done", stepId: step.id, run });

            if (onlySingleStep && idx + 1 < run.steps.length && (step.type === "gate" || step.type === "media" || workflow.steps[idx + 1]?.type === "gate")) {
                run.status = "paused";
                run.currentStepId = run.steps[idx + 1].stepId;
                await saveRunState(pDir, run);
                emitRunEvent(projectId, run.runId, { type: "snapshot", run });
                return;
            }
            if (onlySingleStep) break;
            idx += 1;
            if(run.manual && idx<workflow.steps.length && workflow.steps[idx].type!=="gate")ctrl.pause=true;
        }

        run.status = "completed";
        run.currentStepId = null;
        run.finishedAt = new Date().toISOString();
        await saveRunState(pDir, run);
        emitRunEvent(projectId, run.runId, { type: "run_done", run });
    } catch (error) {
        const msg = error instanceof Error ? error.message : String(error);
        const cancelled = signal.aborted;
        run.status = cancelled ? "cancelled" : "failed";
        run.error = msg;
        run.finishedAt = new Date().toISOString();
        const curStep = run.steps.find((s) => s.stepId === run.currentStepId);
        if (curStep && (curStep.status === "running" || curStep.status === "waiting_gate")) {
            curStep.status = cancelled ? "cancelled" : "failed";
            curStep.error = msg;
            curStep.finishedAt = new Date().toISOString();
        }
        await saveRunState(pDir, run);
        emitRunEvent(projectId, run.runId, { type: "run_error", stepId: run.currentStepId ?? undefined, message: msg, run });
    } finally {
        release?.();
        activeRuns.delete(key);
    }
}

const admitting=new Map<string,Promise<SwarmRunState>>();
export async function startSwarmRun(storage: FsStorage, projectId: string, rawInput: unknown): Promise<SwarmRunState> {
    const command=z.object({commandId:z.string().uuid().optional()}).parse(rawInput);
    if(!command.commandId)return admitRun(storage,projectId,rawInput);
    const key=makeRunKey(projectId,command.commandId);
    const pending=admitting.get(key);
    if(pending)return pending;
    const result=admitRun(storage,projectId,rawInput);
    admitting.set(key,result);
    try{return await result;}finally{admitting.delete(key);}
}
async function admitRun(storage: FsStorage, projectId: string, rawInput: unknown): Promise<SwarmRunState> {
    const body = z.object({
        commandId:z.string().uuid().optional(),
        manual:z.boolean().optional(),
        episodeNumber:z.number().int().positive().optional(),
        locationFiles:z.array(z.string().regex(/^[a-f0-9-]+\.(?:jpeg|png|webp)$/)).optional(),
        episodeNotes:z.record(z.record(z.string())).optional(),
        priority:z.number().int().min(0).max(2).default(1),
        title: z.string().min(1).max(160),
        brief: z.string().min(1),
        sceneCount: z.number().int().min(1).max(12).optional().default(3),
        mode: z.enum(["auto", "gated"]).optional(),
        postEngine: z.enum(["ffmpeg", "hyperframes"]).optional().default("ffmpeg"),
        sampleVideoId: z.string().optional(),
    }).parse(rawInput ?? {});

    const detail = await getSwarmProjectDetail(storage, projectId);
    await requireWorkflowRight(detail.workflow, storage.directory);
    const existing=body.commandId && detail.runs.find(r=>r.commandId===body.commandId);
    if(existing)return existing;
    const workflow = detail.workflow;
    const agentById = new Map(workflow.agents.map((a) => [a.id, a]));
    const runId = `run_${Date.now().toString(36)}_${randomUUID().slice(0, 6)}`;
    const now = new Date().toISOString();

    const run: SwarmRunState = {
        runId,
        projectId,
        commandId:body.commandId,
        manual:body.manual,
        priority:body.priority,
        title: body.title.trim(),
        brief: body.brief.trim(),
        sceneCount: body.sceneCount,
        mode: body.manual?"gated":body.mode ?? detail.mode,
        postEngine: body.postEngine,
        sampleVideoId: body.sampleVideoId?.trim() || undefined,
        status: "running",
        currentStepId: workflow.steps[0]?.id ?? null,
        createdAt: now,
        updatedAt: now,
        steps: workflow.steps.map((s) => ({
            stepId: s.id,
            name: s.name || s.id,
            type: s.type,
            agentId: s.agentId,
            agentName: agentById.get(s.agentId)?.name ?? s.agentId,
            status: "pending",
            retryCount: 0,
            logs: [],
            artifacts: [],
        })),
    };

    const pDir = projectDir(storage, projectId);
    const episode=body.episodeNumber??Number(body.title.match(/(?:tập|ep(?:isode)?)\s*(\d+)/iu)?.[1]||1);
    if(detail.packId==="nam-drama-muse-v52")run.referenceEpisode=episode;
    const locations=(await readBook(pDir)).locations.filter(l=>l.from<=episode && l.until>=episode);
    const runFolder=path.join(pDir,"runs",runId);
    if(locations.length){
        await mkdir(runFolder,{recursive:true});
        await saveJson(path.join(runFolder,"locations.json"),locations);
        body.locationFiles=locations.flatMap(l=>l.image?[l.image]:[]);
    }
    if(body.locationFiles?.length){
        const dir=path.join(pDir,"runs",runId,".locations");
        await mkdir(dir,{recursive:true});
        for(const file of body.locationFiles)await copyFile(path.join(pDir,"project_data","locations",file),path.join(dir,file));
    }
    if(body.episodeNotes){
        const dir=path.join(pDir,"runs",runId);
        await mkdir(dir,{recursive:true});
        await saveJson(path.join(dir,".notes.json"),body.episodeNotes);
    }
    await saveRunState(pDir, run);

    const ctrl: ActiveRunControl = {
        controller: new AbortController(),
        listeners: new Set(),
        gateResolvers: new Map(),
    };
    activeRuns.set(makeRunKey(projectId, runId), ctrl);
    void executeRunLoop(storage, projectId, run, workflow, 0, false, new Map());
    return run;
}

export async function getSwarmRun(storage: FsStorage, projectId: string, runId: string): Promise<SwarmRunState> {
    if (!isSafeId(runId)) throw new Error(`Invalid runId '${runId}'.`);
    const pDir = projectDir(storage, projectId);
    const rPath = path.join(pDir, "runs", runId, "run.json");
    if (!existsSync(rPath)) throw new Error(`Run '${runId}' not found.`);
    const run=JSON.parse(await readFile(rPath,"utf8")) as SwarmRunState;
    if ((run.status==="running" || run.status==="queued") && !activeRuns.has(makeRunKey(projectId,runId))) run.status="interrupted";
    return run;
}

export async function inspectScenes(storage:FsStorage,projectId:string,runId:string){
    const run=await getSwarmRun(storage,projectId,runId);
    const dir=path.join(projectDir(storage,projectId),"runs",runId);
    return {revision:run.revision??0,scenes:await listScenes(dir)};
}

export async function reviseScene(storage:FsStorage,projectId:string,runId:string,input:unknown){
    const change=sceneChange.parse(input);
    const key=makeRunKey(projectId,runId);
    if(activeRuns.has(key)||restarting.has(key))throw new Error("RUN_BUSY");
    restarting.add(key);
    try{
        const project=await getSwarmProjectDetail(storage,projectId);
        await requireWorkflowRight(project.workflow,storage.directory);
        const run=await getSwarmRun(storage,projectId,runId);
        if(run.sceneCommands?.includes(change.commandId))return {ok:true,runId};
        if((run.revision??0)!==change.revision)throw new Error("STALE_REVISION");
        if(project.packId!=="nam-drama-muse-v52" || run.postEngine!=="ffmpeg" || !["completed","failed","paused"].includes(run.status))throw new Error("RUN_NOT_EDITABLE");
        const idx=run.steps.findIndex(s=>s.stepId==="step_produce");
        if(idx<0 || !run.steps.slice(0,idx).every(s=>s.status==="completed"))throw new Error("UPSTREAM_NOT_APPROVED");
        const dir=path.join(project.projectDir,"runs",runId);
        await chooseScene(dir,change);
        run.sceneCommands=[...(run.sceneCommands??[]),change.commandId];
        run.status="paused";
        run.currentStepId="step_produce";
        run.finalVideo=undefined;
        for(const step of run.steps.slice(idx)){
            step.status="pending";step.artifacts=[];step.gateDecision=undefined;step.error=undefined;
            step.finishedAt=undefined;step.retryCount=0;step.outputSummary=undefined;
        }
        await saveRunState(project.projectDir,run);
        return {ok:true,runId};
    }finally{restarting.delete(key);}
}

export async function decideSwarmGate(
    storage: FsStorage,
    projectId: string,
    runId: string,
    rawInput: unknown,
) {
    const body = z.object({
        stepId: z.string().min(1),
        decision: z.enum(["approve", "reject"]),
        feedback: z.string().optional(),
    }).parse(rawInput ?? {});

    const ctrl = activeRuns.get(makeRunKey(projectId, runId));
    const resolver = ctrl?.gateResolvers.get(body.stepId);
    if(!ctrl) {
        const run=await getSwarmRun(storage,projectId,runId);
        if(run.status==="waiting_gate" && run.currentStepId===body.stepId) {
            const step=run.steps.find(s=>s.stepId===body.stepId);
            if(!step || step.status!=="waiting_gate") throw new Error("Cổng không còn chờ duyệt");
            return rerunSwarmStep(storage,projectId,runId,body.stepId,{restoreDecision:body});
        }
    }
    if (!resolver) {
        throw new Error(`Không có Gate '${body.stepId}' nào đang chờ duyệt trong run '${runId}'.`);
    }
    ctrl!.gateResolvers.delete(body.stepId);
    resolver({ decision: body.decision, feedback: body.feedback });
    return { ok: true, runId, stepId: body.stepId, decision: body.decision };
}

const restarting=new Set<string>();
export async function rerunSwarmStep(...args: Parameters<typeof restartStep>) {
    const key=makeRunKey(args[1],args[2]);
    if (restarting.has(key)) throw new Error("Đang khôi phục lượt chạy");
    restarting.add(key);
    try {return await restartStep(...args);} finally {restarting.delete(key);}
}

async function restartStep(
    storage: FsStorage,
    projectId: string,
    runId: string,
    stepId: string,
    options?: { restoreDecision?: {decision:"approve"|"reject";feedback?:string}; downstream?: boolean; feedback?: string; editedContent?: string; skipCurrent?: boolean },
) {
    const key = makeRunKey(projectId, runId);
    if (activeRuns.has(key)) throw new Error("Run đang chạy; hãy hủy hoặc chờ hoàn tất trước khi chạy lại bước.");
    const detail = await getSwarmProjectDetail(storage, projectId);
    const run = await getSwarmRun(storage, projectId, runId);
    const frozen=path.join(projectDir(storage,projectId),"runs",runId,".snapshot","workflow.json");
    if (existsSync(frozen)) detail.workflow=workflowSchema.parse(JSON.parse(await readFile(frozen,"utf8")));
    await requireWorkflowRight(detail.workflow,storage.directory);
    const startIdx = detail.workflow.steps.findIndex((s) => s.id === stepId);
    if (startIdx < 0) throw new Error(`Không tìm thấy bước '${stepId}'.`);

    if (options?.restoreDecision && (run.status!=="waiting_gate" || run.currentStepId!==stepId)) throw new Error("Gate đã đổi");
    const downstream = options?.downstream ?? true;
    const pDir = projectDir(storage, projectId);
    const stepDef = detail.workflow.steps[startIdx];
    const stepState = run.steps[startIdx];
    const feedbackMap = new Map<string, string>();
    if (options?.feedback?.trim()) {
        feedbackMap.set(stepId, options.feedback.trim());
    }

    let loopStartIdx = startIdx;
    if (typeof options?.editedContent === "string") {
        const outName = stepDef.outputFile || `${stepDef.id}.json`;
        const outRel = `runs/${run.runId}/${outName}`;
        const outAbs = path.join(pDir, outRel);
        await mkdir(path.dirname(outAbs), { recursive: true });
        await writeFile(outAbs, options.editedContent, "utf8");
        const art: SwarmArtifact = {
            kind: outName.endsWith(".json") ? "json" : "text",
            label: outName,
            path: outRel,
            url: fileUrl(projectId, outRel),
        };
        const exIdx = stepState.artifacts.findIndex((a) => a.path === outRel);
        if (exIdx >= 0) stepState.artifacts[exIdx] = art;
        else stepState.artifacts.push(art);
        stepState.logs.push(`[${new Date().toISOString().slice(11, 19)}] Đã lưu nội dung chỉnh sửa vào ${outName}.`);
        if (options.skipCurrent) {
            stepState.status = "completed";
            stepState.error = undefined;
            stepState.outputSummary = `Đã lưu chỉnh sửa thủ công (${outName}).`;
            stepState.finishedAt = new Date().toISOString();
            loopStartIdx = startIdx + 1;
        }
    }

    if (downstream) {
        for (let i = loopStartIdx; i < run.steps.length; i++) {
            run.steps[i].status = "pending";
            run.steps[i].error = undefined;
        }
    }
    run.error = undefined;
    await saveRunState(pDir, run);

    if (loopStartIdx >= detail.workflow.steps.length) {
        run.status = "completed";
        run.currentStepId = null;
        await saveRunState(pDir, run);
        return { ok: true, runId, stepId, downstream, completed: true };
    }

    const ctrl: ActiveRunControl = {
        controller: new AbortController(),
        listeners: new Set(),
        gateResolvers: new Map(),
    };
    activeRuns.set(key, ctrl);
    void executeRunLoop(storage, projectId, run, detail.workflow, loopStartIdx, !downstream, feedbackMap,options?.restoreDecision);
    return { ok: true, runId, stepId, downstream };
}

const controlLocks=new Set<string>();
export async function controlProduction(storage:FsStorage,raw:unknown){
    const input=z.object({projectId:z.string(),runId:z.string(),revision:z.number().int().min(0),commandId:z.string().uuid(),
        action:z.enum(["pause","resume","cancel","recover"])}).parse(raw);
    const {projectId,runId,action}=input;
    const key=makeRunKey(projectId,runId);
    if(controlLocks.has(key))throw new Error("COMMAND_BUSY");
    controlLocks.add(key);
    try{
        const run=await getSwarmRun(storage,projectId,runId);
        const dir=path.join(projectDir(storage,projectId),"runs",runId,".commands");
        const receipt=path.join(dir,input.commandId+".json");
        if(existsSync(receipt))return JSON.parse(await readFile(receipt,"utf8"));
        if((run.revision??0)!==input.revision)throw new Error("STALE_REVISION");
        const ctrl=activeRuns.get(key);
        if(action==="pause"){
            if(!ctrl)throw new Error("NOT_ACTIVE");
            ctrl.pause=true;
        }else if(action==="cancel"){
            if(ctrl)ctrl.controller.abort();
            else if(["paused","interrupted","waiting_gate"].includes(run.status)){
                run.status="cancelled";
                await saveRunState(projectDir(storage,projectId),run);
            }else throw new Error("NOT_ACTIVE");
        }else{
            if(ctrl || !run.currentStepId || (action==="recover"?run.status!=="interrupted":run.status!=="paused"))throw new Error("NOT_RESUMABLE");
            await rerunSwarmStep(storage,projectId,runId,run.currentStepId,{downstream:true});
        }
        const result={ok:true,runId,action,commandId:input.commandId};
        await mkdir(dir,{recursive:true});
        await saveJson(receipt,result);
        return result;
    }finally{controlLocks.delete(key);}
}

export function cancelSwarmRun(projectId: string, runId: string) {
    const ctrl = activeRuns.get(makeRunKey(projectId, runId));
    if (ctrl) ctrl.controller.abort();
    return { ok: true, runId, cancelled: Boolean(ctrl) };
}

// ---- Express Mount ----

export function mountSwarmWorkflow(app: Express, storage?: FsStorage): void {
    const requireStorage = (res: Response): FsStorage | null => {
        if (!storage) {
            res.status(503).json({ ok: false, error: { code: "STORAGE_UNAVAILABLE", message: "Storage not initialized." } });
            return null;
        }
        return storage;
    };

    app.post("/api/swarm/pick-folder", async (_req, res) => {
        try {
            res.json(await pickFolderWindows());
        } catch (error) {
            res.status(500).json({ ok: false, path: null, cancelled: true, error: { code: "PICK_FOLDER_FAILED", message: error instanceof Error ? error.message : String(error) } });
        }
    });

    app.get("/api/swarm/projects", async (_req, res) => {
        const st = requireStorage(res);
        if (!st) return;
        res.json(await listSwarmProjects(st));
    });

    app.post("/api/swarm/projects", async (req, res) => {
        const st = requireStorage(res);
        if (!st) return;
        try {
            res.status(201).json(await createSwarmProject(st, req.body));
        } catch (error) {
            res.status(400).json({ ok: false, error: { code: "SWARM_PROJECT_CREATE_FAILED", message: error instanceof Error ? error.message : String(error) } });
        }
    });

    app.post("/api/swarm/projects/:projectId/director",async(req,res)=>{
        const st=requireStorage(res);if(!st)return;
        const ctrl=new AbortController();
        res.once("close",()=>ctrl.abort());
        try{res.json(await directorDraft(st,req.params.projectId,req.body,ctrl.signal));}
        catch(e){res.status(400).json({error:e instanceof Error?e.message:"DIRECTOR_FAILED"});}
    });
    app.route("/api/swarm/projects/:projectId/production")
        .get(async(req,res)=>{
            const st=requireStorage(res);
            if(!st)return;
            try {res.json(await production(st,req.params.projectId));}
            catch {res.status(404).json({error:"PROJECT_NOT_FOUND"});}
        })
        .post(async(req,res)=>{
            const st=requireStorage(res);
            if(!st)return;
            try {res.json(await production(st,req.params.projectId,req.body));}
            catch(e){res.status(409).json({error:e instanceof Error?e.message:"COMMAND_FAILED"});}
        });
    app.get("/api/swarm/projects/:projectId/team", async(req,res)=>{
        const st=requireStorage(res);
        if(!st)return;
        try { res.json(await getSwarmTeam(st,req.params.projectId)); }
        catch { res.status(404).json({ok:false,error:"Không tìm thấy đội ngũ"}); }
    });
    app.get("/api/swarm/projects/:projectId", async (req, res) => {
        const st = requireStorage(res);
        if (!st) return;
        try {
            res.json(await getSwarmProjectDetail(st, req.params.projectId));
        } catch (error) {
            const msg = error instanceof Error ? error.message : String(error);
            res.status(/not found/i.test(msg) ? 404 : 400).json({ ok: false, error: { code: "SWARM_PROJECT_ERROR", message: msg } });
        }
    });

    app.patch("/api/swarm/projects/:projectId", async (req, res) => {
        const st = requireStorage(res);
        if (!st) return;
        try {
            res.json(await updateSwarmProject(st, req.params.projectId, req.body));
        } catch (error) {
            res.status(400).json({ ok: false, error: { code: "SWARM_PROJECT_UPDATE_FAILED", message: error instanceof Error ? error.message : String(error) } });
        }
    });

    app.delete("/api/swarm/projects/:projectId", async (req, res) => {
        const st = requireStorage(res);
        if (!st) return;
        try {
            res.json(await deleteSwarmProject(st, req.params.projectId));
        } catch (error) {
            res.status(400).json({ ok: false, error: { code: "SWARM_PROJECT_DELETE_FAILED", message: error instanceof Error ? error.message : String(error) } });
        }
    });

    app.post("/api/swarm/projects/:projectId/inputs", async (req, res) => {
        const st = requireStorage(res);
        if (!st) return;
        try {
            const body = z.object({ filename: z.string().min(1), dataUrl: z.string().min(1) }).parse(req.body ?? {});
            const pDir = projectDir(st, req.params.projectId);
            const cleanName = path.basename(body.filename).replace(/[^a-zA-Z0-9._-]+/g, "_");
            const b64 = body.dataUrl.replace(/^data:[^;]+;base64,/i, "");
            const target = path.join(pDir, "inputs", cleanName);
            await mkdir(path.dirname(target), { recursive: true });
            await writeFile(target, Buffer.from(b64, "base64"));
            res.status(201).json({ ok: true, filename: cleanName, path: `inputs/${cleanName}`, url: fileUrl(req.params.projectId, `inputs/${cleanName}`) });
        } catch (error) {
            res.status(400).json({ ok: false, error: { code: "SWARM_INPUT_UPLOAD_FAILED", message: error instanceof Error ? error.message : String(error) } });
        }
    });

    app.delete("/api/swarm/projects/:projectId/inputs/:filename", async (req, res) => {
        const st = requireStorage(res);
        if (!st) return;
        try {
            const pDir = projectDir(st, req.params.projectId);
            const fname = path.basename(req.params.filename);
            const target = path.resolve(pDir, "inputs", fname);
            if (!target.startsWith(path.resolve(pDir, "inputs") + path.sep)) throw new Error("Invalid filename.");
            await rm(target, { force: true });
            res.json({ ok: true, filename: fname, deleted: true });
        } catch (error) {
            res.status(400).json({ ok: false, error: { code: "SWARM_INPUT_DELETE_FAILED", message: error instanceof Error ? error.message : String(error) } });
        }
    });

    // ---- Characters Endpoints ----

    app.post("/api/swarm/projects/:projectId/characters", async (req, res) => {
        const st = requireStorage(res);
        if (!st) return;
        try {
            res.status(201).json(await upsertProjectCharacter(st, req.params.projectId, req.body));
        } catch (error) {
            res.status(400).json({ ok: false, error: { code: "SWARM_CHARACTER_SAVE_FAILED", message: error instanceof Error ? error.message : String(error) } });
        }
    });

    app.post("/api/swarm/projects/:projectId/characters/generate", async (req, res) => {
        const st = requireStorage(res);
        if (!st) return;
        try {
            res.status(201).json(await generateProjectCharactersAi(st, req.params.projectId, req.body));
        } catch (error) {
            res.status(400).json({ ok: false, error: { code: "SWARM_CHARACTER_GENERATE_FAILED", message: error instanceof Error ? error.message : String(error) } });
        }
    });

    app.delete("/api/swarm/projects/:projectId/characters/:charId", async (req, res) => {
        const st = requireStorage(res);
        if (!st) return;
        try {
            res.json(await deleteProjectCharacter(st, req.params.projectId, req.params.charId));
        } catch (error) {
            res.status(400).json({ ok: false, error: { code: "SWARM_CHARACTER_DELETE_FAILED", message: error instanceof Error ? error.message : String(error) } });
        }
    });

    // ---- Sample Videos Endpoints ----

    app.post("/api/swarm/projects/:projectId/sample-videos", async (req, res) => {
        const st = requireStorage(res);
        if (!st) return;
        try {
            res.status(201).json(await handleSampleVideoUpload(st, req.params.projectId, req));
        } catch (error) {
            res.status(400).json({ ok: false, error: { code: "SWARM_SAMPLE_UPLOAD_FAILED", message: error instanceof Error ? error.message : String(error) } });
        }
    });

    app.post("/api/swarm/projects/:projectId/sample-videos/:videoId/analyze", async (req, res) => {
        const st = requireStorage(res);
        if (!st) return;
        try {
            res.json(await analyzeSampleVideo(st, req.params.projectId, req.params.videoId, req.body));
        } catch (error) {
            res.status(400).json({ ok: false, error: { code: "SWARM_SAMPLE_ANALYZE_FAILED", message: error instanceof Error ? error.message : String(error) } });
        }
    });

    app.delete("/api/swarm/projects/:projectId/sample-videos/:videoId", async (req, res) => {
        const st = requireStorage(res);
        if (!st) return;
        try {
            res.json(await deleteSampleVideo(st, req.params.projectId, req.params.videoId));
        } catch (error) {
            res.status(400).json({ ok: false, error: { code: "SWARM_SAMPLE_DELETE_FAILED", message: error instanceof Error ? error.message : String(error) } });
        }
    });

    app.get("/api/swarm/projects/:projectId/file", async (req, res) => {
        const st = requireStorage(res);
        if (!st) return;
        try {
            const rel = typeof req.query.path === "string" ? req.query.path.trim().replace(/\\/g, "/") : "";
            if (!rel || rel.split("/").some(x=>x.startsWith(".")) || rel.startsWith("/") || rel.includes("..") || rel.includes("\0") || /^[a-zA-Z]:/.test(rel)) {
                return void res.status(400).json({ ok: false, error: { code: "INVALID_PATH", message: "Invalid file path." } });
            }
            const pDir = path.resolve(projectDir(st, req.params.projectId));
            const target = path.resolve(pDir, rel);
            if (!target.startsWith(pDir + path.sep) || !existsSync(target)) {
                return void res.status(404).json({ ok: false, error: { code: "FILE_NOT_FOUND", message: "File not found." } });
            }
            const info = await stat(target);
            const ext = path.extname(target).toLowerCase();
            const mime = MIME_MAP[ext] || "application/octet-stream";
            const download = req.query.download === "1" || req.query.download === "true";
            const dispositionHeader: Record<string, string> = download
                ? { "Content-Disposition": `attachment; filename="${path.basename(target).replace(/"/g, "")}"` }
                : {};
            const range = req.headers.range;
            if (range) {
                const match = range.match(/bytes=(\d*)-(\d*)/);
                const start = match?.[1] ? Number(match[1]) : 0;
                const end = match?.[2] ? Math.min(info.size - 1, Number(match[2])) : info.size - 1;
                if (start >= info.size || start > end) {
                    res.status(416).setHeader("Content-Range", `bytes */${info.size}`).end();
                    return;
                }
                res.writeHead(206, {
                    "Content-Range": `bytes ${start}-${end}/${info.size}`,
                    "Accept-Ranges": "bytes",
                    "Content-Length": String(end - start + 1),
                    "Content-Type": mime,
                    "Cache-Control": "no-cache",
                    ...dispositionHeader,
                });
                if (req.method === "HEAD") { res.end(); return; }
                const stream = createReadStream(target, { start, end });
                res.once("close", () => stream.destroy());
                stream.on("error", () => { if (!res.writableEnded) res.end(); });
                stream.pipe(res);
                return;
            }
            res.writeHead(200, {
                "Content-Length": String(info.size),
                "Content-Type": mime,
                "Accept-Ranges": "bytes",
                "Cache-Control": "no-cache",
                ...dispositionHeader,
            });
            if (req.method === "HEAD") { res.end(); return; }
            const stream = createReadStream(target);
            res.once("close", () => stream.destroy());
            stream.on("error", () => { if (!res.writableEnded) res.end(); });
            stream.pipe(res);
        } catch (error) {
            res.status(400).json({ ok: false, error: { code: "SWARM_FILE_ERROR", message: error instanceof Error ? error.message : String(error) } });
        }
    });

    app.post("/api/swarm/projects/:projectId/open-folder", async (req, res) => {
        const st = requireStorage(res);
        if (!st) return;
        try {
            const pDir = projectDir(st, req.params.projectId);
            if (!existsSync(pDir)) return void res.status(404).json({ ok: false, error: { code: "NOT_FOUND", message: "Project not found." } });
            openFolderInOs(pDir);
            res.json({ ok: true, path: pDir });
        } catch (error) {
            res.status(400).json({ ok: false, error: { code: "OPEN_FOLDER_FAILED", message: error instanceof Error ? error.message : String(error) } });
        }
    });

    app.post("/api/swarm/projects/:projectId/runs", async (req, res) => {
        const st = requireStorage(res);
        if (!st) return;
        try {
            res.status(202).json(await startSwarmRun(st, req.params.projectId, req.body));
        } catch (error) {
            res.status(400).json({ ok: false, error: { code: "SWARM_RUN_START_FAILED", message: error instanceof Error ? error.message : String(error) } });
        }
    });

    app.route("/api/swarm/projects/:projectId/runs/:runId/scenes")
        .get(async(req,res)=>{
            const st=requireStorage(res);
            if(!st)return;
            try{res.json(await inspectScenes(st,req.params.projectId,req.params.runId));}
            catch{res.status(404).json({error:"SCENES_NOT_FOUND"});}
        }).post(async(req,res)=>{
            const st=requireStorage(res);
            if(!st)return;
            try{res.json(await reviseScene(st,req.params.projectId,req.params.runId,req.body));}
            catch(e){res.status(409).json({error:e instanceof Error?e.message:"SCENE_CHANGE_FAILED"});}
        });
    app.get("/api/swarm/projects/:projectId/runs/:runId", async (req, res) => {
        const st = requireStorage(res);
        if (!st) return;
        try {
            res.json(await getSwarmRun(st, req.params.projectId, req.params.runId));
        } catch (error) {
            res.status(404).json({ ok: false, error: { code: "SWARM_RUN_NOT_FOUND", message: error instanceof Error ? error.message : String(error) } });
        }
    });

    app.get("/api/swarm/projects/:projectId/runs/:runId/events", async (req, res) => {
        const st = requireStorage(res);
        if (!st) return;
        const { projectId, runId } = req.params;
        let currentRun: SwarmRunState;
        try {
            currentRun = await getSwarmRun(st, projectId, runId);
        } catch {
            return void res.status(404).json({ ok: false, error: { code: "SWARM_RUN_NOT_FOUND", message: "Run not found." } });
        }

        res.writeHead(200, {
            "Content-Type": "text/event-stream",
            "Cache-Control": "no-store",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        });
        res.flushHeaders();
        res.write(`data: ${JSON.stringify({ type: "snapshot", timestamp: new Date().toISOString(), projectId, runId, run: currentRun })}\n\n`);

        const ctrl = activeRuns.get(makeRunKey(projectId, runId));
        if (!ctrl) {
            res.end();
            return;
        }
        const listener = (ev: RunEventPayload) => {
            if (!res.writableEnded) res.write(`data: ${JSON.stringify(ev)}\n\n`);
            if (ev.type === "run_done" || ev.type === "run_error" || ev.run?.status==="paused") {
                cleanup();
                if (!res.writableEnded) res.end();
            }
        };
        const keepalive = setInterval(() => {
            if (!res.writableEnded) res.write(": keepalive\n\n");
        }, 15_000);
        const cleanup = () => {
            clearInterval(keepalive);
            ctrl.listeners.delete(listener);
        };
        ctrl.listeners.add(listener);
        req.once("close", cleanup);
    });

    app.post("/api/swarm/projects/:projectId/runs/:runId/gate", async (req, res) => {
        const st = requireStorage(res);
        if (!st) return;
        try {
            res.json(await decideSwarmGate(st, req.params.projectId, req.params.runId, req.body));
        } catch (error) {
            res.status(400).json({ ok: false, error: { code: "SWARM_GATE_FAILED", message: error instanceof Error ? error.message : String(error) } });
        }
    });

    app.post("/api/swarm/projects/:projectId/runs/:runId/open-folder", async (req, res) => {
        const st = requireStorage(res);
        if (!st) return;
        try {
            if (!isSafeId(req.params.runId)) return void res.status(400).json({ ok: false, error: { code: "INVALID_RUN_ID", message: "Invalid runId." } });
            const runDir = path.join(projectDir(st, req.params.projectId), "runs", req.params.runId);
            if (!existsSync(runDir)) return void res.status(404).json({ ok: false, error: { code: "NOT_FOUND", message: "Run folder not found." } });
            openFolderInOs(runDir);
            res.json({ ok: true, path: runDir });
        } catch (error) {
            res.status(400).json({ ok: false, error: { code: "OPEN_FOLDER_FAILED", message: error instanceof Error ? error.message : String(error) } });
        }
    });

    app.post("/api/swarm/projects/:projectId/runs/:runId/steps/:stepId/rerun", async (req, res) => {
        const st = requireStorage(res);
        if (!st) return;
        try {
            const body = z.object({
                downstream: z.boolean().optional(),
                feedback: z.string().optional(),
                editedContent: z.string().optional(),
                skipCurrent: z.boolean().optional(),
            }).parse(req.body ?? {});
            res.json(await rerunSwarmStep(st, req.params.projectId, req.params.runId, req.params.stepId, body));
        } catch (error) {
            res.status(400).json({ ok: false, error: { code: "SWARM_RERUN_FAILED", message: error instanceof Error ? error.message : String(error) } });
        }
    });

    app.get("/api/swarm/queue",async(_req,res)=>{
        const st=requireStorage(res);if(!st)return;
        try{
            const {projects}=await listSwarmProjects(st);
            const rows=[];
            for(const p of projects){
                const entries=await readdir(path.join(p.projectDir,"runs")).catch(()=>[]);
                for(const id of entries){
                    const r=await getSwarmRun(st,p.id,id).catch(()=>null);
                    if(!r)continue;
                    const step=r.steps.find(s=>s.stepId===r.currentStepId);
                    rows.push({projectId:p.id,project:p.name,id:r.runId,title:r.title,status:r.status,createdAt:r.createdAt,
                        step:step?.name,agent:step?.agentName,priority:r.priority,done:r.steps.filter(x=>x.status==="completed").length,total:r.steps.length});
                }
            }
            res.json({paused:existsSync(path.join(st.directory,"swarms",".pause")),rows:rows.sort((a,b)=>b.createdAt.localeCompare(a.createdAt))});
        }catch{res.status(500).json({error:"QUEUE_UNAVAILABLE"});}
    });
    app.post("/api/swarm/queue/pause",async(req,res)=>{
        const st=requireStorage(res);if(!st)return;
        try{
            const {paused}=z.object({paused:z.boolean()}).parse(req.body);
            const file=path.join(st.directory,"swarms",".pause");
            if(paused){
                await mkdir(path.dirname(file),{recursive:true});
                await saveJson(file,{paused:true});
                for(const ctrl of activeRuns.values())ctrl.pause=true;
            }else await rm(file,{force:true});
            res.json({paused});
        }catch{res.status(400).json({error:"PAUSE_FAILED"});}
    });
    app.post("/api/swarm/control",async(req,res)=>{
        const st=requireStorage(res);if(!st)return;
        try{res.json(await controlProduction(st,req.body));}
        catch(e){res.status(409).json({error:e instanceof Error?e.message:"COMMAND_FAILED"});}
    });
    app.post("/api/swarm/projects/:projectId/runs/:runId/pause",(req,res)=>{
        const ctrl=activeRuns.get(makeRunKey(req.params.projectId,req.params.runId));
        if(!ctrl)return void res.status(409).json({error:"Không còn lượt chạy"});
        ctrl.pause=true;
        res.json({ok:true});
    });
    app.post("/api/swarm/projects/:projectId/runs/:runId/cancel", (req, res) => {
        res.json(cancelSwarmRun(req.params.projectId, req.params.runId));
    });
}
