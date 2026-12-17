import { canResumeRouterWait, persistRouterWait, routerAvailability, routerWaitScope, type RouterWait, type RouterWaitKind } from "./swarm-router-wait.js";
import { setTimeout as waitForImage } from "node:timers/promises";
import { MEDIA_WORKERS, runWithConcurrency } from "./swarm-concurrency.js";
import {chooseScene,listScenes,sceneChange} from "./swarm-scenes.js";
import {operatorProofSchema,quarantineRecoveredMedia,readScopedReceipt,reconcileScopedReceipt,verifyReceiptConnection,type SceneMedia} from "./swarm-recovery-actions.js";
import {stageVideoRepair,videoRepairDir,publishVideoRepair} from "./swarm-video-repair.js";
import {mandatoryLocks,provenLocks,storyInputs,provenanceDigest,bestCompatibleChain,type RankedChain} from "./swarm-version-ranking.js";
import { requestSwarmChat, plannedSceneIssue, parsePlannedShots } from "./swarm-muse-chat.js";
import { hasReferencePlan, prepareReferences, referenceRoot } from "./swarm-auto-references.js";
import { bindReferences } from "./swarm-references.js";
import { bindSceneContinuity, propTimeline } from "./swarm-continuity.js";
import { production, readBook } from "./swarm-production.js";
import { lanes } from "./swarm-lanes.js";
import {saveMixSource,sealV52Links,v52Audio} from "./swarm-audio.js";
import { freezePack, freezeRun, saveJson } from "./swarm-snapshot.js";
import { execFile, spawn } from "node:child_process";
import { createHash, createHmac, randomUUID } from "node:crypto";
import { createReadStream, createWriteStream, existsSync, readFileSync } from "node:fs";
import { copyFile, cp, rename, mkdir, readdir, readFile, rm, stat, writeFile } from "node:fs/promises";
import http, { type IncomingMessage } from "node:http";
import https from "node:https";
import path from "node:path";
import { pipeline } from "node:stream/promises";
import type { Express, Request, Response } from "express";
import { z } from "zod";
import {isMuseV2, museV2Available, museV2ReceiptMatches} from "@infinite-canvas/shared/muse-v2";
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

const shotProfiles={economy:"15–30",balanced:"8–15",quality:"4–10"} as const;
type ShotProfile=keyof typeof shotProfiles;
type V52Choice={image:string;video:string;profile:ShotProfile};

export type MuseAgentOverride = {
    shotProfile?: ShotProfile;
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
    expectedSceneCount?: number;
    v52Choice?:V52Choice;
    mode: "auto" | "gated";
    postEngine: "ffmpeg" | "hyperframes";
    sampleVideoId?: string;
    sceneCommands?:string[];
    sceneRegenerationClaims?:{lineage:string;scene:string;media:SceneMedia;commandId:string}[];
    sceneSkips?:{scene:string;media:SceneMedia;reason:string;decidedAt:string}[];
    manualSceneRepair?:{id:string;kind:"image"|"video"; mediaStep:string;gateStep:string;feedback:string;confirmedMissingImage?:boolean};
    manual?:boolean;
    priority?:number;
    commandId?:string;
    revision?: number;
    status: "interrupted" | "paused" | "queued" | "running" | "waiting_gate" | "completed" | "failed" | "cancelled";
    currentStepId: string | null;
    routerWait?: RouterWait;
    finalVideo?: string;
    pendingKeyframes?: {stage: string; targets: string[]; regenerated?:string[]};
    keyframeWork?: {step:string; stage:string; targets:string[]; recoveredTargets?:string[]};
    keyframeAttempts?: Record<string,number>;
    videoRepair?: {stage:string; step:string; targets:string[]; ready:boolean; feedback?:string; notesByScene?:Record<string,string>};
    videoAttempts?: Record<string,number>;
    sceneRecovery?: {stage:1|2;scene:string;status:"paused_unknown";category:"account"|"network"|"provider"|"content"|"unknown";
        acceptance:"unknown";lineage?:string}[];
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
    maxBytes = Infinity,
): Promise<{ status: number; headers: Record<string, string | string[] | undefined>; data: Buffer }> {
    return new Promise((resolve, reject) => {
        signal.throwIfAborted();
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
                let received=0;
                res.on("data", (c:Buffer|string)=>{
                    const chunk=typeof c==="string"?Buffer.from(c):c;
                    received+=chunk.length;
                    if(received>maxBytes)res.destroy(Error("Router response too large"));
                    else chunks.push(chunk);
                });
                res.on("end", () => resolve({ status: res.statusCode ?? 500, headers: res.headers, data: Buffer.concat(chunks) }));
                res.on("error", reject);
            },
        );
        req.setTimeout(timeoutMs, () => req.destroy(new Error(`Upstream request timed out (${timeoutMs}ms)`)));
        const onAbort = () => req.destroy(new Error("Cancelled"));
        req.once("error", reject);
        signal.addEventListener("abort", onAbort, { once: true });
        req.once("close", () => signal.removeEventListener("abort", onAbort));
        if (payload) req.write(payload);
        req.end();
    });
}

export function selectedV52Media(overrides:Record<string,MuseAgentOverride> = {}):V52Choice {
    const image=overrides.director?.model?.trim();
    const video=overrides.producer?.model?.trim();
    for (const [agent,setting] of Object.entries(overrides)) {
        const id=setting.model?.trim();
        if (!id || !/(?:^|::)muse-(?:image|video)-2/i.test(id)) continue;
        if (!(agent==="director" && id==="muse-image-2.0") && !(agent==="producer" && id==="muse-video-2.0"))
            throw Error("V52: đặt đúng Muse Image 2 cho director hoặc Muse Video 2 cho producer; không tự hạ model.");
    }
    return {image:image==="muse-image-2.0"?image:"muse-image",video:video==="muse-video-2.0"?video:"muse-video",
        profile:overrides.producer?.shotProfile ?? "balanced"};
}

async function verifyCatalog(conn:{model:string;baseUrl:string;apiKey:string},signal:AbortSignal) {
    if (!isMuseV2(conn.model)) return;
    const result=await httpRequestRaw("GET",buildV1Url(conn.baseUrl,"/models"),
        {Authorization:"Bearer "+conn.apiKey,"Cache-Control":"no-cache"},undefined,signal,5000);
    if (result.status!==200 || !museV2Available(JSON.parse(result.data.toString("utf8")),conn.model))
        throw Error(conn.model+": Router chưa xác minh năng lực; không tự hạ model và không gửi lệnh tạo.");
}

async function resolveMuseConnection(
    storage: FsStorage,
    project: SwarmProjectMeta,
    agentId: string,
    kind: "chat" | "image" | "video",
): Promise<{ baseUrl: string; apiKey: string; model: string; temperature: number; useMuseSse:boolean }> {
    const defaultModel = kind === "chat" ? "muse-chat" : kind === "image" ? "muse-image" : "muse-video";
    let baseUrl = (process.env.MUSE2API_URL || "http://127.0.0.1:18610").replace(/\/+$/, "");
    let apiKey = (process.env.MUSE2API_API_KEY || "sk-muse2api-local-secret").trim();

    let useMuseSse = true; // Built-in Muse Router, including its operator-configured URL.
    const saved = await storage.read<ModelChannel[]>("privateChannels", "channels");
    if (saved?.value) {
        for (const ch of saved.value) {
            for (const grp of ch.groups ?? []) {
                const hasMuse = grp.id === "muse-default" || grp.models?.some((m) => m.name.startsWith("muse-"));
                if (hasMuse && ch.baseUrl && grp.apiKey) {
                    baseUrl = ch.baseUrl.replace(/\/+$/, "");
                    apiKey = grp.apiKey;
                    useMuseSse = grp.id === "muse-default";
                    break;
                }
            }
        }
    }

    const override = project.museOverrides?.[agentId];
    if (override?.baseUrl?.trim()) {
        const endpoint = override.baseUrl.trim().replace(/\/+$/, "");
        if (buildV1Url(endpoint,"/chat/completions") !== buildV1Url(baseUrl,"/chat/completions")) useMuseSse = false;
        baseUrl = endpoint;
    }
    if (override?.apiKey?.trim()) apiKey = override.apiKey.trim();

    let model = override?.model?.trim() || defaultModel;
    // Enforce strict Muse-only models
    if (isMuseV2(model)) {
        if (project.packId!=="nam-drama-muse-v52") throw Error("Gói này chưa hỗ trợ Muse V2.");
        const selected=selectedV52Media(project.museOverrides);
        if (kind==="chat") model="muse-chat"; // Director and producer also perform text-only work.
        else if (model!==selected[kind]) throw Error("Model V2 không phù hợp bước hiện tại.");
    } else if (kind !== "chat" || !model.startsWith("muse-")) model=defaultModel;

    const temperature = typeof override?.temperature === "number" ? override.temperature : 0.7;
    return { baseUrl, apiKey, model, temperature, useMuseSse };
}

function buildV1Url(baseUrl: string, suffix: string): string {
    const clean = baseUrl.replace(/\/+$/, "");
    return clean.endsWith("/v1") ? `${clean}${suffix}` : `${clean}/v1${suffix}`;
}

async function probeRouterAvailability(conn:Awaited<ReturnType<typeof resolveMuseConnection>>,kind:RouterWaitKind) {
    try {
        const response=await httpRequestRaw("GET",buildV1Url(conn.baseUrl,"/availability?kind="+kind),
            {Authorization:"Bearer "+conn.apiKey,"Cache-Control":"no-cache"},undefined,AbortSignal.timeout(5000),5000);
        let body:unknown;
        try{body=JSON.parse(response.data.toString("utf8"));}catch{body=null;}
        return routerAvailability(response.status,body);
    }catch{return routerAvailability(0,null);}
}

function preflightKind(step:SwarmWorkflowStep):RouterWaitKind {
    return step.type==="media"?"image":step.type==="script"?"video":"chat";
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

async function mediaDigest(file: string) {
    const hash = createHash("sha256");
    for await (const chunk of createReadStream(file)) hash.update(chunk);
    return hash.digest("hex");
}

const lockPrompt=" Mỗi cảnh bắt buộc có checks là mảng đủ 6 mục identity, wardrobe, placement, environment, props và action. " +
    "Mỗi mục ghi lock, status (pass/fail/not_applicable) và evidence mô tả chi tiết quan sát được; không sao chép ví dụ. " +
    "Chỉ dùng not_applicable khi nằm ngoài khung và giải thích bằng bố cục. Khóa fail phải có lỗi blocking. " +
    "Đối chiếu manh mối nhỏ có nhìn rõ không, vị trí đạo cụ so với mốc cố định, số cửa và cửa sổ giữa các cảnh; không phán đoán chi tiết khuất.";
export function sceneReportPrompt(ids:string[], video:boolean) {
    const evidence=["nét mặt và kiểu tóc","màu, kiểu, tay áo","vị trí và hướng mắt",
        "số lượng, vị trí cửa và vật cố định","vị trí và trạng thái vật","hành động và người thực hiện"];
    const sample={score:0,hard_fails:[],notes:"bằng chứng và cách sửa",verdict:"FAIL",redo_shots:[ids[0]],
        scenes:[{id:ids[0],score:0,checks:mandatoryLocks.map((lock,i)=>({
            lock,status:lock==="props"?"fail":"pass",evidence:"Mô tả "+evidence[i],
        })),findings:[{category:"prop_state",severity:"blocking",evidence:"chi tiết sai",repair:"cách sửa",preserve:"chi tiết giữ nguyên"}]}]};
    return "\nChỉ trả một JSON, không Markdown, theo cấu trúc đầy đủ: " + JSON.stringify(sample) +
        ". Ví dụ hình thức, không dùng điểm hoặc bằng chứng mẫu. Chấm từ 0 đến 100; verdict PASS hoặc FAIL. " +
        "Mỗi mã phải có đúng một dòng scenes: " + JSON.stringify(ids) +
        ". findings rỗng nếu đạt. severity là blocking hoặc warning. redo_shots chỉ liệt kê cảnh có lỗi blocking." +
        (video ? " Gate 2: lỗi nguồn clip dùng identity/wardrobe/extra_person/distortion/motion/action/prop_state/camera/source_continuity; " +
            "lỗi hậu kỳ dùng transition/audio/timeline. Không đánh dấu cảnh chỉ vì xuất hiện trong cảnh chuyển." : "") + lockPrompt;
}

// Some complete replies key the six observations by lock name. Convert structure only.
// Never infer status/evidence, drop unknown keys or repair a contradictory lock identity.
function normalizeChecks(raw:unknown):unknown {
    if (!raw || typeof raw!=="object" || Array.isArray(raw)) return raw;
    const map=raw as Record<string,unknown>;
    if(Object.keys(map).length!==mandatoryLocks.length || !mandatoryLocks.every(lock=>Object.hasOwn(map,lock))) return raw;
    const result=[];
    for(const lock of mandatoryLocks) {
        const entry=map[lock];
        if(!entry || typeof entry!=="object" || Array.isArray(entry)) return raw;
        if("lock" in entry && entry.lock!==lock) return raw;
        result.push({...entry,lock});
    }
    return result;
}
const clipFailureCategories = new Set(["identity","wardrobe","extra_person","distortion","motion","action","prop_state","camera","source_continuity"]);
const editFailureCategories = new Set(["transition","audio","timeline"]);
export function targetClipRetakes(scenes: {id:string;findings:{category:string;severity:string}[]}[]) {
    return scenes.filter(scene => scene.findings.some(f => f.severity === "blocking" &&
        clipFailureCategories.has(f.category))).map(scene => scene.id);
}
const sceneQcSchema = z.object({
    id: z.string(), score: z.number().min(0).max(100),
    checks:z.preprocess(normalizeChecks,z.array(z.object({
        lock:z.enum(mandatoryLocks),status:z.enum(["pass","fail","not_applicable"]),evidence:z.string().trim().min(1),
    }))).optional(),
    findings: z.array(z.object({
        category: z.string().trim().min(1), severity: z.enum(["blocking", "warning"]),
        evidence: z.string().trim().min(1), repair: z.string().trim().min(1), preserve: z.string().trim().min(1),
    })),
});

const qcReportSchema = z.object({
    score: z.number().min(0).max(100),
    hard_fails: z.array(z.unknown()),
    notes: z.string().trim().min(1),
    verdict: z.enum(["PASS", "FAIL"]),
    redo_shots: z.array(z.string()).optional(),
    scenes: z.array(sceneQcSchema).optional(),
});

type StoredChain=RankedChain & { assessment?:unknown; folder:string; scoreRecord:unknown };
async function rankChainInputs(runDir:string,reviewDir:string,blueprint:unknown,ids:string[],gate:"gate1"|"gate2") {
    const hex=/^[a-f0-9]{64}$/;
    const refs=[];
    for(const id of ids) {
        const jpg=path.join(gate==="gate1"?reviewDir:runDir,"02_keyframes","kf_"+id+".jpg");
        const digest=await mediaDigest(jpg);
        if(gate==="gate2") {refs.push({id,digest});continue;}
        const receipt=await readFile(jpg+".references.json","utf8").then(raw=>JSON.parse(raw)).catch(()=>null);
        if(receipt?.imageSha256!==digest || !Array.isArray(receipt.references)) return undefined;
        const proof=[];
        for(const ref of receipt.references) {
            if(typeof ref?.id!=="string" || !hex.test(ref.sha256) || !Number.isInteger(ref.order)) return undefined;
            const sources=Array.isArray(ref.sources)?ref.sources.map((source:{id:string;sha256?:string;sourceSha256?:string;order?:number})=>
                ({id:source.id,digest:source.sourceSha256??source.sha256,order:source.order})):[];
            if(sources.length) {
                if(sources.length<2 || sources.length>4 || new Set(sources.map((source:{id:string})=>source.id)).size!==sources.length ||
                    sources.some((source:{id:string;digest:string;order:number},index:number)=>
                        typeof source.id!=="string" || !hex.test(source.digest) || source.order!==index+1)) return undefined;
            } else if(!hex.test(ref.sourceSha256)) return undefined;
            proof.push({id:ref.id,order:ref.order,sha256:ref.sha256,sourceSha256:ref.sourceSha256,sources});
        }
        refs.push({id,proof});
    }
    return provenanceDigest({gate,story:storyInputs(blueprint),refs});
}
async function verifiedIncumbent(runDir:string,gate:"gate1"|"gate2",index:StoredChain|undefined,ids:string[]) {
    if(!index) return undefined;
    try {
        for(const id of ids) {
            const file=gate==="gate1"?path.join(runDir,"02_keyframes","kf_"+id+".jpg"):
                path.join(runDir,"03_production","clips_raw",id+"_muse_raw.mp4");
            if(await mediaDigest(file)!==index.media[id]) return undefined;
        }
        if(gate==="gate2") {
            const dir=path.join(runDir,"03_production");
            const finals=(await readdir(dir)).filter(f=>/_final\.mp4$/i.test(f));
            if(finals.length!==1 || await mediaDigest(path.join(dir,finals[0]))!==index.media.final) return undefined;
        }
        return index;
    } catch {return undefined;}
}

export function isSceneVisuallyLocked(report: Pick<z.infer<typeof qcReportSchema>,"score"|"hard_fails"|"verdict">, scene: z.infer<typeof sceneQcSchema>) {
    return report.verdict === "PASS" && report.score >= 95 && scene.score >= 95 &&
        !report.hard_fails.length && !scene.findings.some(f => f.severity === "blocking");
}

export function planSceneQc(report: z.infer<typeof qcReportSchema>, ids: string[]) {
    const scenes = report.scenes || [];
    const returned = new Set(scenes.map(scene => scene.id));
    if (new Set(ids).size !== ids.length || scenes.length !== ids.length ||
        returned.size !== ids.length || ids.some(id => !returned.has(id))) {
        throw Error("QC phải trả đúng một báo cáo cho mỗi mã cảnh thực tế");
    }
    const blocked = scenes.filter(scene => scene.findings.some(f => f.severity === "blocking"));
    const requested = new Set(report.redo_shots);
    if (requested.size !== blocked.length || blocked.some(scene => !requested.has(scene.id))) {
        throw Error("redo_shots không khớp các lỗi bắt buộc theo cảnh");
    }
    if (report.hard_fails.length && !blocked.length) throw Error("QC cần chỉ rõ cảnh có lỗi bắt buộc");
    return new Map(blocked.map(scene => [scene.id, scene.findings.filter(f => f.severity === "blocking")
        .map(f => f.repair + " Giữ nguyên: " + f.preserve + " Bằng chứng: " + f.evidence).join("\n")]));
}

export async function requestQcReport(
    request: (correction: string) => Promise<string>,
    log: (message: string) => Promise<void>,
    signal: AbortSignal,
    sceneIds?: string[],
    video = false,
    requireLocks = false,
) {
    let reason = "";
    for (let attempt = 0; attempt < 2; attempt++) {
        signal.throwIfAborted();
        const correction = attempt ? "\nLần trước " + reason + ". Hãy chấm lại từ cùng ảnh, sửa đúng trường sai và chỉ trả một đối tượng JSON hoàn chỉnh." +
            (requireLocks && sceneIds ? " Từng cảnh phải có đủ 6 đối tượng checks, không dùng boolean, chuỗi hay object thay mảng." : "") : "";
        // Only request correction for a complete answer that failed content validation.
        // A network/stream/API fault does not prove the previous POST was unaccepted.
        const response=await request(correction);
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
        if (result.success) {
            try {
                if (sceneIds) planSceneQc(result.data, sceneIds);
                if (requireLocks) for (const scene of result.data.scenes ?? []) {
                    const checks=scene.checks ?? [];
                    if(checks.length!==mandatoryLocks.length || new Set(checks.map(c=>c.lock)).size!==mandatoryLocks.length)
                        throw Error("Thiếu hoặc trùng khóa tại "+scene.id+": "+
                            mandatoryLocks.filter(lock=>checks.filter(c=>c.lock===lock).length!==1).join(", "));
                    if(checks.some(c=>c.status==="fail") && !scene.findings.some(f=>f.severity==="blocking"))
                        throw Error("Khóa không đạt phải khớp lỗi bắt buộc ở "+scene.id);
                }
                if (video && result.data.scenes?.some(scene => scene.findings.some(f => f.severity === "blocking" &&
                    !clipFailureCategories.has(f.category) && !editFailureCategories.has(f.category)))) {
                    throw Error("Gate 2 cần phân loại rõ lỗi thuộc clip hay hậu kỳ");
                }
                return result.data;
            } catch (error) {
                reason = error instanceof Error ? error.message : String(error);
            }
        } else {
            // Only schema paths + error classes, never raw provider content, URLs or user media.
            const fields = result.error.issues.map(issue => issue.path.length ? issue.path.join(".")+" ("+issue.code+")" : "").filter(Boolean);
            reason = fields.length ? "báo cáo thiếu hoặc sai trường " + fields.join(", ")
                : "không đọc được báo cáo JSON từ phản hồi của AI";
        }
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

// Older V52 project packs may omit the brief placeholder. Never edit their frozen workflow.
export function expandStoryTemplate(raw:string, vars:Record<string,string>) {
    const expanded=expandTemplate(raw,vars);
    return vars.brief?.trim() && !raw.includes("{{brief}}") ? expanded + "\nBrief: " + vars.brief : expanded;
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

export function fillEpisodeDuration(bp: Record<string, unknown>): number | undefined {
    const seconds = (value: unknown) => typeof value === "number" ||
        (typeof value === "string" && value.trim()) ? Number(value) : NaN;
    const supplied = bp.target_duration_sec !== undefined && bp.target_duration_sec !== null && bp.target_duration_sec !== "";
    const target = seconds(bp.target_duration_sec);
    const part = bp.part_info as { is_split?: boolean; total_parts?: number; part?: number; part_duration_sec?: number } | undefined;
    if (supplied && (!Number.isFinite(target) || target < 35 || (!part?.is_split && target > 120))) {
        throw Error("target_duration_sec không hợp lệ theo quy tắc thời lượng 60/120.");
    }
    if (part?.is_split && (!Number.isInteger(part.total_parts) || part.total_parts! < 2 ||
        !Number.isInteger(part.part ?? 1) || (part.part ?? 1) < 1 || (part.part ?? 1) > part.total_parts!)) {
        throw Error("Thông tin tách tập không hợp lệ.");
    }
    if (part?.is_split && !supplied) throw Error("Tập chia phần cần target_duration_sec của toàn bộ kịch bản.");
    const shots = bp.shots ?? bp.scenes;
    if (!Array.isArray(shots) || !shots.length) throw Error("Thiếu thời lượng tập và danh sách cảnh.");
    let sum = 0;
    for (const [index, shot] of shots.entries()) {
        const duration = seconds(shot?.dur ?? shot?.duration ?? shot?.duration_sec);
        if (!Number.isFinite(duration) || duration <= 0) {
            throw Error("Không tính được thời lượng tập. Kiểm tra dur của cảnh " + (shot?.id ?? index + 1));
        }
        sum += duration;
    }
    const total = Math.round(sum * 100) / 100;
    if (!Number.isFinite(total) || total < 35 || total > 120) throw Error("Tổng thời lượng cảnh không hợp lệ.");
    const expected = part?.is_split ? part.part_duration_sec : target;
    if (supplied && expected !== undefined && (!Number.isFinite(expected) || Math.abs(expected - total) > 0.1)) {
        throw Error("Thời lượng tập không khớp tổng thời lượng cảnh.");
    }
    if (supplied) return;
    bp.target_duration_sec = total;
    return total;
}

// Validate before replacing the last usable script, not after references have been requested.
export function plannedEpisodeIssue(bp:Record<string,unknown>|null, count:number, videoV2=false):string|undefined {
    const issue=plannedSceneIssue(bp,count);
    if (issue || !bp) return issue;
    try {
        fillEpisodeDuration({...bp});
        const shots=(bp.shots ?? bp.scenes) as Record<string,unknown>[];
        if (videoV2 && shots.some(s=>typeof s.dur!=="number" || !Number.isInteger(s.dur) || s.dur<4 || s.dur>30))
            return "Muse Video 2: dur từng cảnh phải là số nguyên từ 4 đến 30 giây.";
        propTimeline(bp,shots);
    } catch (error) {
        // Prop names and other model-provided values must not enter logs or correction prompts.
        const reason=error instanceof Error ? error.message : "";
        if (reason.includes("thời lượng") || reason.includes("target_duration_sec") || reason.includes("tách tập"))
            return "Thời lượng không hợp lệ. Kiểm tra dur, tổng cảnh và target_duration_sec của tập hoặc phần.";
        return "Đạo cụ hoặc cảnh tiết lộ không liên tục. Đối chiếu reveal_shot_id và before với after đã khai báo trước đó.";
    }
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

export function applyRefinedShots(shots: Record<string, unknown>[], updates: Record<string, unknown>[], targets?: Set<string>, castLimit:4|10=4) {
    const replaced = new Set<string>();
    const fields = ["kf_prompt", "vprompt", "shot_size", "camera_angle", "eyeline", "location_image"];
    for (const shot of shots) {
        const id = String(shot.id);
        if (targets && !targets.has(id)) continue;
        const update = updates.find(item => item?.id === id);
        if (!update) continue;
        let cast: string[] | undefined;
        if (update.cast_ids !== undefined) {
            const parsed = z.array(z.string().trim().min(1)).max(castLimit).safeParse(update.cast_ids);
            if (!parsed.success || new Set(parsed.data).size !== parsed.data.length) continue;
            cast = parsed.data;
        }
        for (const field of fields) {
            const value = update[field];
            if (typeof value !== "string" || !value.trim()) continue;
            const cleaned = (field === "kf_prompt" || field === "vprompt")
                ? value.split("\\n[Project references] ")[0].trim() : value.trim();
            if (!cleaned) continue;
            if (field === "kf_prompt" && cleaned !== String(shot[field] ?? "").split("\\n[Project references] ")[0].trim()) replaced.add(id);
            shot[field] = cleaned;
        }
        if (cast) {
            shot.cast_ids = cast;
            delete shot.ref_paths; // The reference binder resolves the updated cast.
        }
    }
    return replaced;
}

export function prepareKeyframeWork(
    run: Pick<SwarmRunState, "keyframeWork" | "keyframeAttempts">, step: string, stage: string, targets: string[],
) {
    if (!/^gate1-[a-f0-9-]+$/i.test(stage) || !targets.length ||
        targets.some(id => !/^[A-Za-z0-9_-]+$/.test(id))) throw Error("Công việc sửa ảnh không hợp lệ.");
    if (run.keyframeWork) {
        if (run.keyframeWork.step !== step || run.keyframeWork.stage !== stage ||
            targets.length !== run.keyframeWork.targets.length ||
            targets.some(id => !run.keyframeWork!.targets.includes(id))) throw Error("Đang có lượt sửa ảnh chưa hoàn tất.");
        return;
    }
    const counts = run.keyframeAttempts ??= {};
    const unique = [...new Set(targets)];
    for (const id of unique) counts[id] = (counts[id] ?? 0) + 1;
    run.keyframeWork = {step, stage, targets: unique};
}

export async function stageKeyframeRepair(run: string, requested: string[], prompts?:Record<string,string>, baseline = run, confirmedMissing?:string) {
    const blueprint = "01_blueprint/episode_blueprint.json";
    const bp = JSON.parse(await readFile(path.join(baseline, blueprint), "utf8"));
    const ids = z.array(z.string().regex(/^[A-Za-z0-9_-]+$/)).parse(bp.shots.map((s: {id:string}) => s.id));
    const targets = new Set(requested);
    if (!targets.size || requested.some(id => !ids.includes(id))) throw Error("QC chưa chỉ rõ mã cảnh cần vẽ lại.");
    const root = path.join(run, "versions", "gate1-" + randomUUID());
    const staged = path.join(root, "revised");
    const files = [...ids.map(id => "02_keyframes/kf_" + id + ".jpg"), "02_keyframes/Check_KFs.jpg", blueprint];
    const changed = new Set([...requested.map(id => "02_keyframes/kf_" + id + ".jpg"), "02_keyframes/Check_KFs.jpg", blueprint]);
    const missingFrame=confirmedMissing && requested.length===1 && requested[0]===confirmedMissing
        ? "02_keyframes/kf_"+confirmedMissing+".jpg":undefined;
    const firstPass=!!missingFrame && !existsSync(path.join(run,missingFrame));
    for (const file of files) {
        await mkdir(path.dirname(path.join(staged, file)), {recursive:true});
        await mkdir(path.dirname(path.join(root, "original", file)), {recursive:true});
        if(firstPass && (file===missingFrame || file==="02_keyframes/Check_KFs.jpg") && !existsSync(path.join(run,file))) {
            // Operator-proven absent target only; no neighbor or blueprint may be absent.
        } else await copyFile(path.join(run, file), path.join(root, "original", file));
        if (!changed.has(file) || file === blueprint) await copyFile(path.join(baseline, file), path.join(staged, file));
        if (/kf_[A-Za-z0-9_-]+\.jpg$/.test(file) && !changed.has(file)) {
            const manifest = file + ".references.json";
            if (existsSync(path.join(baseline, manifest))) await copyFile(path.join(baseline, manifest), path.join(staged, manifest));
        }
    }
    const priorContinuity = path.join(baseline,"01_blueprint","continuity.json");
    if (existsSync(priorContinuity)) await copyFile(priorContinuity,path.join(staged,"01_blueprint","continuity.json"));
    await saveJson(path.join(root, "repair-targets.json"), [...targets]);
    if (prompts) {
        const versions = path.dirname(root);
        const original = await readFile(path.join(root, "original", blueprint), "utf8");
        const dirs = (await readdir(versions, { withFileTypes: true }))
            .filter(e => e.isDirectory() && e.name.startsWith("gate1-") && e.name !== path.basename(root));
        const previous = await Promise.all(dirs.map(async e => {
            const dir = path.join(versions, e.name);
            return { dir, created: (await stat(dir)).birthtimeMs };
        }));
        const pending = new Set(targets);
        for (const { dir } of previous.sort((a, b) => b.created - a.created)) {
            if (!pending.size) break;
            const revised = path.join(dir, "revised");
            const source = await readFile(path.join(dir, "original", blueprint), "utf8").catch(() => "");
            if (source !== original) continue;
            const prior = await readFile(path.join(revised, blueprint), "utf8").then(raw => JSON.parse(raw)).catch(() => null);
            const manifest = path.join(dir, "repair-targets.json");
            const priorTargets = existsSync(manifest) ? z.array(z.string()).parse(JSON.parse(await readFile(manifest, "utf8"))) : null;
            const frames = await readdir(path.join(revised, "02_keyframes")).catch(() => [] as string[]);
            for (const id of pending) {
                if (priorTargets && !priorTargets.includes(id)) continue;
                const prompt = prior?.shots?.find((s: {id: string}) => s.id === id)?.kf_prompt;
                if (prompt?.split("\n[Project references] ")[0] !== prompts[id]) continue;
                // The sheet is generated before publish; a crash between them is resumable.
                if (existsSync(path.join(dir, "published.json"))) {
                    pending.delete(id);
                    continue;
                }
                const name = "kf_" + id + ".jpg";
                const file = path.join("02_keyframes", name);
                const raw = file + ".raw.jpg";
                const intent = raw + ".request.json";
                const receipt = raw + ".receipt.json";
                const checkpoint = frames.includes(path.basename(intent)) ? intent :
                    frames.includes(path.basename(receipt)) ? receipt : undefined;
                if (checkpoint) {
                    // Carry only the request. The driver checks endpoint, prompt and reference
                    // bytes before it can poll the same task or replay a lost POST with its key.
                    await copyFile(path.join(revised, checkpoint), path.join(staged, intent));
                } else if (frames.includes(name) || frames.includes(path.basename(raw))) {
                    // Old batches also contain untouched shots. Never adopt them as a repair.
                    if (!priorTargets && frames.includes(name) &&
                        (await readFile(path.join(revised, file))).equals(await readFile(path.join(dir, "original", file)))) continue;
                    throw Error("Cảnh " + id + " có ảnh cũ nhưng thiếu thông tin đối soát. Kiểm tra trước khi gửi lại.");
                } else if (!frames.some(f => f.startsWith(path.basename(intent) + ".") && !f.endsWith(".tmp"))) {
                    continue; // This attempt did not get as far as submitting this shot.
                }
                pending.delete(id); // A terminal failure also supersedes older pending checkpoints.
            }
        }
    }
    return { staged, targets, inputs: referenceRoot(run, JSON.parse(await readFile(path.join(run, blueprint), "utf8")).shots),
        publish: () => publishKeyframeRepair(run, staged, requested),
    };
}

async function publishKeyframeRepair(run: string, staged: string, requested: string[], reviewed?: Map<string,string>) {
    const blueprint = "01_blueprint/episode_blueprint.json";
    const original = path.join(path.dirname(staged), "original");
    if (reviewed) for (const [id, expected] of reviewed) {
        const file = path.join(staged, "02_keyframes", "kf_" + id + ".jpg");
        if (createHash("sha256").update(await readFile(file)).digest("hex") !== expected) {
            throw Error("Cảnh " + id + " đã đổi sau kiểm duyệt. Chấm lại trước khi xuất bản.");
        }
    }
    const files = [...new Set(requested)].map(id => "02_keyframes/kf_" + id + ".jpg");
    files.push("02_keyframes/Check_KFs.jpg", blueprint);
    const optional = [...new Set(requested)].map(id => "02_keyframes/kf_" + id + ".jpg.references.json");
    optional.push("01_blueprint/references.json", "01_blueprint/continuity.json");
    const provenance = optional.filter(file => existsSync(path.join(staged, file)));
    for (const file of provenance) {
        if (existsSync(path.join(run, file)) && !existsSync(path.join(original, file))) {
            await copyFile(path.join(run, file), path.join(original, file));
        }
    }
    for (const file of files) if (!(await stat(path.join(staged, file))).size) throw Error("Thiếu kết quả sửa ảnh " + file);
    const updated = JSON.parse(await readFile(path.join(staged, blueprint), "utf8"));
    const baseline = JSON.parse(await readFile(path.join(original, blueprint), "utf8"));
    const next = referenceRoot(run, updated.shots);
    const prev = referenceRoot(run, baseline.shots);
    if (existsSync(prev) && !existsSync(next)) await cp(prev, next, {recursive:true});
    try {
        for (const file of files) await copyFile(path.join(staged, file), path.join(run, file));
        for (const file of provenance) await copyFile(path.join(staged, file), path.join(run, file));
        await saveJson(path.join(path.dirname(staged), "published.json"), { publishedAt: Date.now() });
    } catch (error) {
        for (const file of files) {
            if (existsSync(path.join(original,file))) await copyFile(path.join(original, file), path.join(run, file));
            else await rm(path.join(run,file),{force:true});
        }
        for (const file of provenance) {
            if (existsSync(path.join(original, file))) await copyFile(path.join(original, file), path.join(run, file));
            else await rm(path.join(run, file), {force:true});
        }
        throw error;
    }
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

type ImageProgress = { key: string; taskId?: string; status: string;
    evidence?:{model:string;sha256:string;artifactId:string;verification:"verified"} };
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
        if(body.model==="muse-image-2.0"){
            // This shared preflight is only for the zero-reference Master Scene request.
            const checked=await httpRequestRaw("POST",buildV1Url(conn.baseUrl,"/media/preflight"),
                {...headers,"content-type":"application/json"},JSON.stringify({...body,async:true}),signal,60_000,128*1024);
            const evidence=JSON.parse(checked.data.toString("utf8"));
            if(checked.status!==200 || evidence.object!=="media.preflight" || evidence.model!==body.model ||
                evidence.size!==body.size || evidence.available!==true || evidence.verification!=="verified" ||
                !museV2ReceiptMatches(evidence.references,[]))
                throw Error("Ảnh chuẩn V2 chưa đủ bằng chứng tổ hợp. Không gửi yêu cầu tạo ảnh.");
        }
        await save(progress);
        const response = await httpRequestRaw("POST", url, {
            ...headers, "content-type": "application/json", "Idempotency-Key": progress.key,
        }, JSON.stringify({ ...body, async: true }), signal, 60_000);
        if (response.status >= 400) {
            if (response.status < 500) await save({ ...progress, status: "failed" });
            throw Error("Muse Image HTTP " + response.status + ": " + response.data.toString("utf8").slice(0, 240));
        }
        const created = JSON.parse(response.data.toString("utf8"));
        if (created?.data?.[0] && body.model!=="muse-image-2.0") return created;
        if (!created?.id || typeof created.id !== "string") throw Error("Muse không trả mã tác vụ ảnh.");
        progress = { ...progress, taskId: created.id, status: "submitted" };
        await save(progress);
    }
    const deadline = Date.now() + 30 * 60_000;
    do {
        const poll = await readImageResponse(url + "/" + encodeURIComponent(progress.taskId!), headers, signal);
        if (poll.status !== 200) throw Error("Không đọc được trạng thái ảnh, HTTP " + poll.status);
        const task = JSON.parse(poll.data.toString("utf8"));
        if (task.status === "succeeded" && task.result?.data?.[0]) {
            if(body.model==="muse-image-2.0" && (task.id!==progress.taskId || task.requested_model!==body.model ||
                task.actual_model!==body.model || task.verification!=="verified" || !museV2ReceiptMatches(task.reference_receipts,[])))
                throw Error("Thiếu bằng chứng model V2 hoặc biên nhận ảnh chuẩn.");
            if(body.model==="muse-image-2.0"){
                const output=task.output_check;
                if(typeof output?.artifact_id!=="string" || !/^img_[a-zA-Z0-9_-]+\.[a-z0-9]+$/.test(output.artifact_id) ||
                    !Number.isSafeInteger(output.size) || output.size<100 || output.size>20*1024*1024 ||
                    typeof output.sha256!=="string" || !/^[a-f0-9]{64}$/.test(output.sha256))
                    throw Error("Thiếu bằng chứng tệp ảnh chuẩn V2.");
                if(!/^[A-Za-z0-9_-]{1,160}$/.test(task.id))throw Error("Mã tác vụ ảnh không hợp lệ.");
                const pathname="/jobs/"+task.id+"/result";
                const privateUrl=buildV1Url(conn.baseUrl,pathname);
                const old="/media/"+output.artifact_id;
                const legacyUrl=buildV1Url(conn.baseUrl,old);
                const link=task.result.data[0].url;
                const current=link==="/v1"+pathname || link===privateUrl;
                const legacy=link==="/v1"+old || link===legacyUrl;
                if(!current && !legacy)throw Error("Kết quả ảnh chuẩn V2 không phải đường tải của Router.");
                const dl=await httpRequestRaw("GET",current?privateUrl:legacyUrl,current?headers:{},
                    undefined,signal,120_000,output.size);
                if(dl.status!==200 || dl.data.length!==output.size || createHash("sha256").update(dl.data).digest("hex")!==output.sha256)
                    throw Error("Tệp ảnh chuẩn V2 không khớp biên nhận.");
                const encoded=frameDataUrl(dl.data); // magic check, never follow result URLs
                await save({...progress,status:"succeeded",evidence:{model:body.model,sha256:output.sha256,
                    artifactId:output.artifact_id,verification:"verified"}});
                return {data:[{b64_json:encoded.split(",")[1]}]};
            }
            return task.result;
        }
        if (["failed", "cancelled"].includes(task.status)) {
            await save({ ...progress, status: "failed" });
            throw Error(task.error?.message || "Tác vụ ảnh đã dừng.");
        }
        if (!["queued", "running"].includes(task.status)) throw Error("Muse trả trạng thái ảnh không hợp lệ.");
        await waitForImage(2500, undefined, { signal });
    } while (Date.now() < deadline);
    throw Error("Ảnh chưa hoàn tất sau 30 phút. Chạy lại bước để tiếp tục kiểm tra tác vụ cũ.");
}

const referenceDispatch = new Map<string,Promise<{ext:string;buf:Buffer}>>();

async function requestReference(imgConn:Awaited<ReturnType<typeof resolveMuseConnection>>,signal:AbortSignal,prompt:string,checkpointDir?:string) {
    if (!checkpointDir) return fetchReferenceImage(imgConn,signal,prompt);
    await mkdir(checkpointDir,{recursive:true});
    const signature = createHash("sha256").update(JSON.stringify([imgConn.baseUrl,imgConn.model,prompt])).digest("hex");
    const filename = path.join(checkpointDir,signature+".json");
    const active = referenceDispatch.get(filename);
    if (active) return await active;
    const work = fetchReferenceImage(imgConn,signal,prompt,filename);
    referenceDispatch.set(filename,work);
    try { return await work; }
    finally { referenceDispatch.delete(filename); }
}

async function fetchReferenceImage(imgConn:Awaited<ReturnType<typeof resolveMuseConnection>>,signal:AbortSignal,prompt:string,intent?:string) {
    if (intent) {
        const prior = existsSync(intent) ? JSON.parse(await readFile(intent,"utf8")) : undefined;
        const key = prior?.key ?? randomUUID();
        const scope = createHmac("sha256",imgConn.apiKey).update(key).digest("hex");
        if (prior && (prior.scope !== scope || prior.status === "failed")) {
            throw Error("Ảnh chuẩn đang chờ đối soát tác vụ cũ hoặc đã thất bại; không tự gửi lại.");
        }
        if (prior && !prior.taskId) {
            const lookup = await httpRequestRaw("GET",buildV1Url(imgConn.baseUrl,"/images/generations/by-key/current"),
                {Authorization:"Bearer "+imgConn.apiKey,"Idempotency-Key":key},undefined,signal,30_000);
            const id = lookup.status===200 && JSON.parse(lookup.data.toString("utf8")).id;
            if(typeof id!=="string" || !id) throw Error("Chưa đối soát được ảnh chuẩn. Không tự gửi lại.");
            prior.taskId=id;
            prior.status="submitted";
            await saveJson(intent,prior);
        }
        if(!prior) await verifyCatalog(imgConn,signal);
        const response = await generateSwarmImage(imgConn,{model:imgConn.model,prompt,size:"9:16",n:1,response_format:"b64_json"},
            signal,prior ?? {key,status:"submitting"},value=>saveJson(intent,{...value,scope}));
        return await readReferenceImage(imgConn,signal,response.data?.[0]);
    }

        if(isMuseV2(imgConn.model)) throw Error("Ảnh V2 cần biên nhận riêng trước khi gửi.");
        const res=await httpRequestRaw("POST",buildV1Url(imgConn.baseUrl,"/images/generations"),
            {"content-type":"application/json",Authorization:"Bearer "+imgConn.apiKey},
            JSON.stringify({model:imgConn.model,prompt,size:"9:16",n:1,response_format:"b64_json"}),signal,1_800_000)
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
        return await readReferenceImage(imgConn,signal,JSON.parse(res.data.toString("utf8")).data?.[0]);
}

async function readReferenceImage(imgConn:Awaited<ReturnType<typeof resolveMuseConnection>>,signal:AbortSignal,first?:{url?:string;b64_json?:string}) {
        const encoded=first?.b64_json || (first?.url?.startsWith("data:image/") ? first.url.split(",")[1] : null);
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
    if(isMuseV2(imgConn.model)) throw Error("Tạo hồ sơ nhân vật trực tiếp chưa hỗ trợ V2. Không chuyển model tự động.");

    const designPrompt = [
        `Hãy thiết kế ${body.count} hồ sơ nhân vật chi tiết bằng tiếng Việt dựa trên yêu cầu: "${body.prompt.trim()}".`,
        `Chỉ trả về duy nhất 1 JSON hợp lệ (không giải thích thêm, bên trong chuỗi chỉ dùng dấu nháy đơn '...') theo đúng mẫu:`,
        `{ "characters": [ { "name": "Tên nhân vật", "role": "Vai trò", "age": "Tuổi", "appearance": "Mô tả chi tiết khuôn mặt, kiểu tóc, dáng người, làn da", "outfit": "Trang phục cố định xuyên suốt phim (màu sắc, chất liệu)", "voice": "Giọng nói & thần thái", "notes": "Đặc điểm nhận diện riêng", "portraitPrompt": "Detailed English photorealistic vertical 9:16 character reference portrait prompt, upper body and clear face, warm natural studio lighting, neutral background, Kodak 2383 film look, ZERO text, ZERO watermarks" } ] }`,
    ].join("\n");

    const chatResp = await requestSwarmChat(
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
        660_000,chatConn.useMuseSse,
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

    let resp = await requestSwarmChat(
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
        660_000,chatConn.useMuseSse,
    );
    if ([400,415,422].includes(resp.status) && sheetOk) {
        // Fallback to text-only if upstream driver rejected multimodal payload
        resp = await requestSwarmChat(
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
            660_000,chatConn.useMuseSse,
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
        const result=await requestSwarmChat("POST",buildV1Url(conn.baseUrl,"/chat/completions"),
            {"content-type":"application/json", Authorization:"Bearer "+conn.apiKey},
            JSON.stringify({model:"muse-chat",temperature:0.3,stream:false,user:"planning-"+randomUUID(),messages:[
                {role:"system",content:"Bạn là Muse Director. Trả lời tiếng Việt, chỉ tư vấn. Không thực thi hay tuyên bố đã chạy lệnh. Phân tích nhân sự, rủi ro và tập mẫu. Trả JSON {reply:string,brief:string,count:number,seconds:number}. 1..100 tập, 1..120 giây mỗi tập, tối đa 10 giây một clip. Đội ngũ: "+
                    JSON.stringify(project.workflow.agents.map(a=>[a.name,a.role]))+" Hướng dẫn tham khảo: "+guidance.slice(0,3500)},
                {role:"user",content:[...request.history,request.message].join("\n")}
            ]}),signal,660_000,conn.useMuseSse);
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
            shotProfile:z.enum(["balanced","economy","quality"]).optional(),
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
    shotPrompts?: Record<string,string>,
    parked?: RouterWait,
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
    const manualRepair = run.manualSceneRepair;
    let repairShots = parked?.repairShots ?? (shotPrompts ? Object.keys(shotPrompts) : manualRepair?.kind === "image" ? [manualRepair.id] : undefined);
    let repairGuidance: Map<string,string> | undefined = parked?.repairGuidance ? new Map(parked.repairGuidance) : manualRepair?.kind === "image"
        ? new Map([[manualRepair.id, manualRepair.feedback || "Sửa cảnh này theo lỗi Gate 1 mới nhất; không thay đổi các khóa đã đạt."]]) : undefined;
    const pendingKeyframeDir = () => {
        const stage = run.pendingKeyframes?.stage;
        if (!stage) return runDir;
        if (!/^gate1-[a-f0-9-]+$/i.test(stage)) throw Error("Phiên bản sửa ảnh không hợp lệ");
        return path.join(runDir, "versions", stage, "revised");
    };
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

        await freezeRun(pDir,runDir,workflow,path.join(resolveSwarmTemplatesDir(storage.directory),project.packId),
            resolveAssetsDir(storage.directory),projectDataBlock,
            project.packId==="nam-drama-muse-v52"?temp=>sealV52Links(pDir,temp):undefined);
        projectDataBlock=JSON.parse(await readFile(path.join(snapshot,"context.json"),"utf8")).context;
        const mixFile=path.join(snapshot,"inputs","v52-audio.json");
        const audio=project.packId==="nam-drama-muse-v52" && existsSync(mixFile)?(await v52Audio(snapshot)).profile:undefined;
        const customMix=audio && (audio.tracks.length || audio.mode!=="hybrid" || !audio.show_cta);
        if(customMix && (run.mode!=="auto" || run.postEngine!=="ffmpeg"))
            throw Error("Hồ sơ âm thanh yêu cầu V52 Auto/FFmpeg. Không tự bỏ bản thu.");
        const choice=selectedV52Media(project.museOverrides);
        const usesV2=isMuseV2(choice.image)||isMuseV2(choice.video);
        const scopedRefs=audio && (audio.library.some(s=>s.scenes?.length) ||
            audio.shot_modes?.some(s=>s.mode!=="storyboard"));
        if(scopedRefs && (!isMuseV2(choice.video) || run.mode!=="auto" || run.postEngine!=="ffmpeg"))
            throw Error("Các mẫu gán cảnh và chế độ video yêu cầu V52 Auto/FFmpeg với Video 2.");
        if(scopedRefs){
            const runner=path.join(snapshot,"pack","02_Cong_Cu_Va_Scripts","swarm_episode_runner_template.py");
            if(!existsSync(runner) || !(await readFile(runner,"utf8")).includes("def _v52_scene_media("))
                throw Error("Snapshot chưa hỗ trợ mẫu gán cảnh. Tạo dự án mới, không đổi snapshot cũ.");
        }
        if(usesV2 || (run.v52Choice && (isMuseV2(run.v52Choice.image)||isMuseV2(run.v52Choice.video)))) {
            if(project.packId!=="nam-drama-muse-v52" || run.postEngine!=="ffmpeg" || run.mode!=="auto" ||
                !run.v52Choice || run.v52Choice.image!==choice.image || run.v52Choice.video!==choice.video)
                throw Error("V2 chỉ dùng với lượt V52 Auto/FFmpeg mới. Không đổi model giữa lượt.");
            const driver=path.join(snapshot,"pack","02_Cong_Cu_Va_Scripts","muse_driver.py");
            if(!existsSync(driver) || !(await readFile(driver,"utf8")).includes("def _v2_proof("))
                throw Error("Snapshot này chưa hỗ trợ V2. Tạo dự án mới từ V52 đã cập nhật; bản cũ không bị sửa.");
            if(startStepIndex===0) {
                for(const [agent,kind] of [["director","image"],["producer","video"]] as const) {
                    if(!isMuseV2(choice[kind])) continue;
                    if(!workflow.steps.some(s=>s.agentId===agent && preflightKind(s)===kind &&
                        s.scriptPath?.endsWith("swarm_episode_runner_template.py")))
                        throw Error("V2 yêu cầu đúng runner V52 của "+agent+".");
                    await verifyCatalog(await resolveMuseConnection(storage,project,agent,kind),signal);
                }
            }
        }
        const notePath=path.join(runDir,".notes.json");
        const notes=existsSync(notePath)?JSON.parse(await readFile(notePath,"utf8")):{};
        const rolePrompt=async(agent:SwarmWorkflowAgent,gate?:"gate1"|"gate2")=>
            await loadAgentPrompt(roleDir,agent,gate)+"\nGhi nhớ cá nhân: "+JSON.stringify(notes[agent.id]??{});
        let idx = startStepIndex;
        let editOnlyRetry = parked?.editOnlyRetry ?? false;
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
                if(!run.routerWait) {
                    run.status="queued";
                    await saveRunState(pDir,run);
                }
                release=await lanes[step.type].acquire(signal,run.priority);
            }
            signal.throwIfAborted();
            if(ctrl.pause || stopped()) {
                run.status="paused";
                if(ctrl.pause) delete run.routerWait;
                await persistRouterWait(()=>saveRunState(pDir,run),signal);
                emitRunEvent(projectId,run.runId,{type:"snapshot",run});
                return;
            }
            const previousWait=run.routerWait;
            let admittedConnection: Awaited<ReturnType<typeof resolveMuseConnection>> | undefined;
            const stock=project.packId==="nam-drama-muse-v52" && !manualGate;
            if(stock || previousWait) {
                const kind=preflightKind(step);
                const conn=await resolveMuseConnection(storage,project,agent.id,kind);
                if(conn.useMuseSse && stock) {
                    const ticket=previousWait?.ticket ?? randomUUID();
                    const scope=routerWaitScope(ticket,buildV1Url(conn.baseUrl,""),conn.apiKey);
                    const availability=await probeRouterAvailability(conn,kind);
                    signal.throwIfAborted();
                    if(ctrl.pause || stopped()) {
                        run.status="paused";
                        if(ctrl.pause) delete run.routerWait;
                        await persistRouterWait(()=>saveRunState(pDir,run),signal);
                        return;
                    }
                    if(availability.state==="unauthorized") {
                        if(previousWait) {
                            run.routerWait={...previousWait,pollAt:Number.MAX_SAFE_INTEGER};
                            run.status="paused";
                            run.error="Router từ chối quyền truy cập. Hãy kiểm tra cấu hình trước khi bắt đầu lại.";
                            await persistRouterWait(()=>saveRunState(pDir,run),signal);
                            return;
                        }
                        throw Error("Router từ chối quyền truy cập trước khi bắt đầu bước.");
                    }
                    if(availability.state==="no_accounts" || availability.state==="not_ready" ||
                       availability.state==="transport_unready" || (previousWait &&
                        !canResumeRouterWait({...previousWait,pollAt:0},run.routerWait,scope,availability.state,Date.now()))) {
                        run.routerWait=previousWait ? {...previousWait,pollAt:Date.now()+availability.delayMs} : {
                            version:1,ticket,scope,stepId:step.id,kind,pollAt:Date.now()+availability.delayMs,onlySingleStep,
                            feedback:[...feedbackByStep],restored,shotPrompts,repairShots,repairGuidance:repairGuidance?[...repairGuidance]:undefined,editOnlyRetry
                        };
                        run.status="paused";
                        await persistRouterWait(()=>saveRunState(pDir,run),signal);
                        emitRunEvent(projectId,run.runId,{type:"snapshot",run});
                        return;
                    }
                    admittedConnection=conn;
                }else if(previousWait){
                    run.status="paused";
                    run.routerWait={...previousWait,pollAt:Date.now()+60000};
                    await persistRouterWait(()=>saveRunState(pDir,run),signal);
                    return;
                }
            }
            // Commit the consumption before any request; a crash now leaves an
            // interrupted run, never an automatically replayable waiting ticket.
            delete run.routerWait;
            run.status = "running";
            run.error = undefined;
            run.finishedAt = undefined;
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
                const conn = admittedConnection ?? await resolveMuseConnection(storage, project, agent.id, "chat");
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
                        agent.id==="showrunner" || step.outputFile?.endsWith("episode_blueprint.json")
                            ? expandStoryTemplate(step.promptTemplate,tplVars) : expandTemplate(step.promptTemplate,tplVars),
                        recent.length ? "Không lặp hook_mode, setting, reveal_prop của hai tập gần nhất: " + JSON.stringify(recent).slice(-2200) : "",
                        agent.id === "showrunner" ? "Chọn hook_mode theo câu chuyện, đặt is_hook_source. Ghi bgm_moods và sfx_cues gồm shot, hành động, thời điểm, âm thanh. Bắt buộc ghi target_duration_sec ở cấp gốc và dur cho mỗi shot, dạng số giây. Với tập không chia phần, target_duration_sec bằng tổng dur, từ 35 đến 120 giây. Mỗi shot ghi camera_axis, offscreen_cast_ids và prop_continuity [{id,visible,before,after,holder}]; cấp gốc ghi reveal_shot_id khi có đạo cụ tiết lộ; đánh dấu require_master_scene khi cảnh phải có ảnh chuẩn. Khóa vị trí vật theo một mốc cố định; before phải khớp after gần nhất. Khi di chuyển phải nêu rõ thao tác và người thực hiện. Giữ nguyên số cửa, cửa sổ và hướng mở. Chi tiết tiết lộ phải thấy rõ, không lẫn nền." : "",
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
                    const resp = await requestSwarmChat(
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
                        660_000,conn.useMuseSse,
                    );
                    if (resp.status >= 400) {
                        throw new Error(`Muse Chat HTTP ${resp.status}: ${resp.data.toString("utf8").slice(0, 300)}`);
                    }
                    const payload = JSON.parse(resp.data.toString("utf8")) as { choices?: Array<{ message?: { content?: string } }> };
                    return payload.choices?.[0]?.message?.content ?? "";
                };

                const outName = step.outputFile || `${step.id}.json`;
                const expected = outName.endsWith("episode_blueprint.json")
                    ? run.expectedSceneCount ?? (project.packId==="nam-drama-muse-v52" ? run.sceneCount : undefined) : undefined;
                const prompt = expected === undefined ? userPrompt : (isMuseV2(choice.video)
                    ? userPrompt.replace("mỗi `dur` nằm trong khoảng 5..10 giây","mỗi `dur` là số nguyên từ 4 đến 30 giây") +
                        "\nMuse Video 2: ưu tiên " + shotProfiles[run.v52Choice!.profile] +
                        " giây/cảnh, điều chỉnh theo thoại và tổng thời lượng. Ghi dur nguyên từ 4 đến 30; không tự thêm cảnh."
                    : userPrompt) +
                    "\nDanh sách shots phải có đúng các id sau theo thứ tự: " +
                    Array.from({length:expected},(_,i)=>"S"+String(i+1).padStart(2,"0")).join(", ") +
                    '. Mỗi phần tử là đối tượng có trường "id" dạng chuỗi. Không dùng dấu ba chấm thay cảnh.';
                const decode = (text:string) => {
                    const json = parseJsonTolerantly(text);
                    return (expected===undefined ? json : parsePlannedShots(json)) as Record<string,unknown> | null;
                };
                let content = await callAgentChat(prompt, 1);
                let parsed = decode(content);
                const reason = expected!==undefined ? plannedEpisodeIssue(parsed,expected,isMuseV2(choice.video)) :
                    step.outputFormat==="json" && !parsed ? "JSON chưa hợp lệ." : undefined;
                if (reason) {
                    await logStep(st, reason + " Yêu cầu sửa một lần.");
                    content = await callAgentChat(prompt + "\nLần trước không đạt. " + reason +
                        " Chỉ trả toàn bộ một đối tượng JSON hợp lệ.", 2);
                    parsed = decode(content);
                }
                if (expected !== undefined) {
                    const issue=plannedEpisodeIssue(parsed,expected,isMuseV2(choice.video));
                    if(issue) {
                        const saved = await readFile(path.join(runDir,outName),"utf8").catch(()=>"");
                        const previous = saved && !plannedEpisodeIssue(parseJsonTolerantly(saved) as Record<string,unknown>|null,expected)
                            ? " Kịch bản cũ vẫn đủ số cảnh và chưa bị ghi đè." : "";
                        throw Error(issue + previous + " Lượt này chưa yêu cầu tạo ảnh hay video.");
                    }
                }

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
                        throw Error("Kịch bản vượt số cảnh đã chọn, không tự cắt bỏ cảnh.");
                    }
                    if (!Array.isArray(parsed.shots) || parsed.shots.length === 0) {
                        throw new Error(`episode_blueprint.json thiếu danh sách shots hợp lệ.`);
                    }
                    fillEpisodeDuration(parsed);
                }
                if (parsed) await saveJson(outAbs,parsed);
                else await writeFile(outAbs,content,"utf8");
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
                let scriptAbs = resolvePackScriptPath(packDir,packDir,step.scriptPath);
                // Upgrade only recognized V52 runtime copies, never the frozen snapshot itself.
                if (project.packId === "nam-drama-muse-v52" && path.basename(scriptAbs) === "swarm_episode_runner_template.py") {
                    const scripts = path.dirname(scriptAbs);
                    const legacy = path.join(scripts,"muse_driver.py");
                    const currentDir = path.join(resolveSwarmTemplatesDir(storage.directory),project.packId,"02_Cong_Cu_Va_Scripts");
                    const current = path.join(currentDir, "muse_driver.py");
                    const currentRunner = path.join(currentDir, path.basename(scriptAbs));
                    const producer = path.join(scripts,"producer_edit.py");
                    const currentProducer = path.join(currentDir,"producer_edit.py");
                    const checksum = async (file: string) => createHash("sha256").update(await readFile(file)).digest("hex");
                    const knownRunner = ["f9ff596d2f2a0aaab12d3d1fea1c361a19d4b014072313efd9c8cc978ace6b68", "e52a8583e46e7fc8e3b41b0493c65a7b2d5507b885d333a719f5e53497475bdf","12b6ce3329f76fa0bedff4ad22054f3fe6dc4e75168cf85f385be676278f2acd"];
                    const knownDriver = ["8dd1013cab969fe7c5e1ddd2e66349c7046ac2894e9812e62c41c34983279bcc", "47cfb285ad7d159c1ae08a252103a0c22dde190132f0f6bb63e7cd8a60b3373c", "02f905be607a69c05f7a5285a66e8669fc5d0e71a03acb0b34492f2b07b3c89b","e0c819a0db7243f051de44b4af02f03dbe813bb0ce576c39ddfba579557f879c"];
                    const v52BeforeV2 = {
                        driver:"f5decf8fb52fc78c68ebb1f13d3a980b1ba0d897ade5e331ecac5e9309608146",
                        producer:"bea5a699f42d7c80860a37f793d9456f3f2b97cf6e5a71a39a7d6da9e2e93ec5",
                    };
                    const priorStock = {
                        runner:"6b6cf26425b3dc6411d6bafa5bfd12af9d07c373a367eb8dc0fc49bc3861e37f",
                        driver:"039af2da034060a6fa0b3657817d554986d5e85eae8410d41010535afbc7aa0f",
                        producer:"427a3380d184a0db2fdabdadaa599037c67a9819facd294e87c249ab606200c13",
                    };
                    if (existsSync(legacy) && existsSync(current) && existsSync(currentRunner)) {
                        const driverHash=await checksum(legacy);
                        const runnerHash=await checksum(scriptAbs);
                        const upgradeChat=runnerHash===priorStock.runner && existsSync(producer) && existsSync(currentProducer) &&
                            ((driverHash===priorStock.driver && await checksum(producer)===priorStock.producer) ||
                            (driverHash===v52BeforeV2.driver && await checksum(producer)===v52BeforeV2.producer));
                        if (upgradeChat || knownDriver.includes(driverHash)) {
                            const runtime=path.join(runDir,".runtime","v52");
                            const upgradeRunner=upgradeChat || knownRunner.includes(runnerHash);
                            await mkdir(runtime,{recursive:true});
                            for (const entry of await readdir(scripts,{withFileTypes:true})) {
                                if (entry.isFile() && entry.name.endsWith(".py")) {
                                    const source=entry.name==="muse_driver.py" ? current :
                                        upgradeChat && entry.name==="producer_edit.py" ? currentProducer :
                                        upgradeRunner && entry.name===path.basename(scriptAbs) ? currentRunner : path.join(scripts,entry.name);
                                    await copyFile(source,path.join(runtime,entry.name));
                                }
                            }
                            scriptAbs=path.join(runtime,path.basename(scriptAbs));
                            await logStep(st,upgradeChat ? "V52 dùng bản tương thích đã cập nhật kiểm duyệt. Snapshot cũ được giữ nguyên." :
                                "V52 dùng trình tải theo mã tác vụ để chờ Router đổi tài khoản.");
                        }
                    }
                }
                if(customMix && project.packId==="nam-drama-muse-v52" &&
                    path.basename(scriptAbs)==="swarm_episode_runner_template.py" &&
                    !(await readFile(scriptAbs,"utf8")).includes("def _audio_profile("))
                    throw Error("Runner cũ không có bộ trộn cục bộ; giữ snapshot gốc và tạo dự án V52 mới.");
                const conn = admittedConnection ?? await resolveMuseConnection(storage, project, agent.id, step.type === "media" ? "image" : "video");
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

                const savedWork = !shotPrompts && step.type === "media" && run.keyframeWork?.step === step.id ? run.keyframeWork : undefined;
                if (savedWork && !/^gate1-[a-f0-9-]+$/i.test(savedWork.stage)) throw Error("Phiên bản sửa ảnh không hợp lệ");
                let repairBaseline = pendingKeyframeDir();
                let recoveredTargets = savedWork?.recoveredTargets ?? [];
                if (shotPrompts && run.keyframeWork?.step === step.id) {
                    const interrupted = run.keyframeWork;
                    if (!/^gate1-[a-f0-9-]+$/i.test(interrupted.stage)) throw Error("Phiên bản sửa ảnh không hợp lệ.");
                    const base = path.join(runDir, "versions", interrupted.stage, "revised");
                    const files = await readdir(path.join(base, "02_keyframes"));
                    for (const id of interrupted.targets) {
                        const frame = "kf_" + id + ".jpg";
                        const intent = frame + ".raw.jpg.request.json";
                        // Do not discard a known or uncertain remote job. Completed outputs stay
                        // in the recovery baseline; only explicitly chosen terminal shots restart.
                        if (files.includes(frame)) {
                            if (Object.hasOwn(shotPrompts, id)) throw Error("Cảnh " + id + " đã có ảnh chờ duyệt.");
                            recoveredTargets.push(id);
                        } else if (!Object.hasOwn(shotPrompts, id) || files.includes(intent) ||
                            !files.some(name => name.startsWith(intent + ".failed-") ||
                                name.startsWith(intent + ".rejected-") || name.startsWith(intent + ".refused-"))) {
                            throw Error("Cảnh " + id + " chưa xác minh kết quả. Tiếp tục tác vụ cũ trước khi đổi prompt.");
                        }
                    }
                    repairBaseline = base;
                    run.keyframeWork = undefined;
                }
                const repair = savedWork ? {
                    staged: path.join(runDir, "versions", savedWork.stage, "revised"),
                    targets: new Set(savedWork.targets),
                    inputs: referenceRoot(runDir, JSON.parse(await readFile(path.join(runDir, "01_blueprint", "episode_blueprint.json"), "utf8")).shots),
                } : repairShots && step.type === "media" ? await stageKeyframeRepair(runDir, repairShots, shotPrompts, repairBaseline,
                    manualRepair?.confirmedMissingImage?manualRepair.id:undefined) : undefined;
                const videoWork = project.packId === "nam-drama-muse-v52" && run.postEngine === "ffmpeg" &&
                    step.type === "script" && run.videoRepair?.step === step.id ? run.videoRepair : undefined;
                if (videoWork) {
                    const exactRunner = path.join(resolveSwarmTemplatesDir(storage.directory),project.packId,
                        "02_Cong_Cu_Va_Scripts","swarm_episode_runner_template.py");
                    const bytes = await readFile(scriptAbs);
                    if (!bytes.equals(await readFile(exactRunner))) throw Error(
                        "Bản runner đóng băng chưa hỗ trợ quay lại theo danh sách clip. Không gửi tác vụ."
                    );
                }
                const imageRun = repair?.staged ?? (videoWork ? videoRepairDir(runDir,videoWork.stage) : runDir);
                if (step.type === "media" && project.packId === "nam-drama-muse-v52") {
                    const bpPath = path.join(imageRun, "01_blueprint", "episode_blueprint.json");
                    const bp = JSON.parse(await readFile(bpPath, "utf8"));
                    if (run.expectedSceneCount !== undefined) {
                        const issue=plannedEpisodeIssue(bp,run.expectedSceneCount,isMuseV2(choice.video));
                        if(issue) throw Error(issue+" Chưa gửi yêu cầu tạo ảnh.");
                    }
                    if (fillEpisodeDuration(bp) !== undefined) await saveJson(bpPath, bp);
                }
                // Optional agent refinement step (e.g. @director refining episode_blueprint.json before Stage 1)
                let refinedKeyframes = new Set<string>();
                if (!savedWork && !shotPrompts && step.refineWithAgent && (repairGuidance?.size || extraFeedback || (!existsSync(path.join(runDir,"02_keyframes"))
                    && !(run.referenceEpisode && await hasReferencePlan(runDir))))) {
                    const bpPath = path.join(imageRun, "01_blueprint", "episode_blueprint.json");
                    if (existsSync(bpPath)) {
                        await logStep(st, `Agent ${agent.name} đang tinh chỉnh góc máy, bố cục 9:16 & prompt trong episode_blueprint.json...`);
                        try {
                            const chatConn = await resolveMuseConnection(storage, project, agent.id, "chat");
                            const sysPrompt = await rolePrompt(agent);
                            const currentBp = await readFile(bpPath, "utf8");
                            const refinePrompt = [
                                `Hãy kiểm tra và tinh chỉnh các trường kf_prompt, vprompt, shot_size, camera_angle, eyeline, cast_ids, location_image trong episode_blueprint.json dưới đây để đảm bảo khóa nhân vật, bố cục 9:16 không viền đen, và giữ nguyên cấu trúc JSON hợp lệ (bên trong chuỗi dùng dấu nháy đơn '...').`,
                                "cast_ids phải liệt kê đúng tất cả nhân vật xuất hiện trong kf_prompt (kể cả nền/mờ) theo đúng ID hoặc tên từ dữ liệu dự án; không liệt kê người vắng mặt. Chỉ dùng [] cho cảnh không có người. Viết một prompt hoàn chỉnh cho mỗi cảnh được sửa, không chép lại mô tả lỗi QC hay trộn yêu cầu từ cảnh khác.",
                                projectDataBlock,
                                repairGuidance ? "Chỉ sửa theo từng cảnh: " + JSON.stringify(Object.fromEntries(repairGuidance)) :
                                    extraFeedback ? `Yêu cầu chỉnh sửa từ người dùng: ${extraFeedback}` : "",
                                `Chỉ trả về JSON hoàn chỉnh của episode_blueprint.json:`,
                                repair ? "Chỉ trả các shot sau khi sửa: " + [...repair.targets].join(", ") : "",
                                JSON.stringify(JSON.parse(currentBp), (field, value) =>
                                    (field === "kf_prompt" || field === "vprompt") && typeof value === "string"
                                        ? value.split("\n[Project references] ")[0] : value),
                            ].filter(Boolean).join("\n\n");
                            const resp = await requestSwarmChat(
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
                                660_000,chatConn.useMuseSse,
                            );
                            if (resp.status < 400) {
                                const payload = JSON.parse(resp.data.toString("utf8")) as { choices?: Array<{ message?: { content?: string } }> };
                                const refined = parseJsonTolerantly(payload.choices?.[0]?.message?.content ?? "") as Record<string, unknown> | null;
                                if (refined && Array.isArray(refined.shots) && refined.shots.length > 0) {
                                    const shotsArr = refined.shots;
                                    if (shotsArr.length>run.sceneCount || new Set(shotsArr.map(s=>s?.id)).size!==shotsArr.length)
                                        throw Error("Bỏ bản tinh chỉnh thừa/trùng cảnh, giữ kịch bản cũ.");
                                    const original = JSON.parse(currentBp);
                                    refinedKeyframes = applyRefinedShots(original.shots, shotsArr, repair?.targets,isMuseV2(choice.image)?10:4);
                                    await saveJson(bpPath, original);
                                    await logStep(st, `${agent.name} đã cập nhật ${shotsArr.length} shot trong episode_blueprint.json.`);
                                }
                            }
                        } catch (refErr) {
                            await logStep(st, `Bỏ qua tinh chỉnh ${agent.name} (${refErr instanceof Error ? refErr.message : String(refErr)}), tiếp tục chạy script.`);
                        }
                    }
                }

                if (repair && !savedWork) {
                    const file = path.join(imageRun, "01_blueprint", "episode_blueprint.json");
                    const bp = JSON.parse(await readFile(file, "utf8"));
                    for (const shot of bp.shots) {
                        if (repair.targets.has(shot.id)) {
                            if (shotPrompts?.[shot.id]) shot.kf_prompt = shotPrompts[shot.id];
                            else if (!refinedKeyframes.has(shot.id)) throw Error(
                                "Cảnh " + shot.id + " chưa có prompt đã sửa theo QC. Nhập prompt riêng rồi chạy lại cảnh này."
                            );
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
                                const response=await requestSwarmChat("POST",buildV1Url(chat.baseUrl,"/chat/completions"),
                                    {"content-type":"application/json",Authorization:"Bearer "+chat.apiKey},
                                    JSON.stringify({model:chat.model,temperature:0.1,user:"reference-plan-"+run.runId,
                                        messages:[{role:"user",content:prompt}]}),signal,660_000,chat.useMuseSse);
                                if(response.status>=400)throw Error("Lập danh sách ảnh mẫu thất bại HTTP "+response.status);
                                return parseJsonTolerantly(JSON.parse(response.data.toString()).choices?.[0]?.message?.content??"");
                            },prompt=>requestReference(conn,signal,prompt,path.join(runDir,".runtime","reference-intents")));
                    }
                    if (!savedWork) {
                        const locationRoot = run.referenceEpisode ? mediaRoot : runDir;
                        const count = await bindReferences(imageRun,mediaRoot,locationRoot);
                        if (count) await logStep(st,"Đã đối chiếu tham chiếu cho " + count + " cảnh. Xem 01_blueprint/references.json");
                        const auditor = agentById.get("qc_auditor");
                        const stockRunner=path.join(resolveSwarmTemplatesDir(storage.directory),project.packId,
                            "02_Cong_Cu_Va_Scripts","swarm_episode_runner_template.py");
                        const autoLayout = !!auditor && project.packId === "nam-drama-muse-v52" &&
                            run.mode === "auto" && run.postEngine === "ffmpeg" && existsSync(stockRunner) &&
                            (await readFile(scriptAbs)).equals(await readFile(stockRunner));
                        const continuity = await bindSceneContinuity(imageRun,mediaRoot,locationRoot,runDir, {
                            targets:repair?.targets,
                            referenceLimit:isMuseV2(choice.image)?10:4,
                            autoLayoutAnchors:autoLayout,
                            planLayoutDependencies:autoLayout && !repair,
                            create: auditor ? async ({locationId,criteria}) => {
                                signal.throwIfAborted();
                                const dir=path.join(runDir,".runtime","master-scenes");
                                await mkdir(dir,{recursive:true});
                                const identity=createHash("sha256").update(JSON.stringify([locationId,criteria])).digest("hex");
                                for (const extension of ["jpeg","png","webp"]) {
                                    const existing=path.join(dir,identity+"."+extension);
                                    if (existsSync(existing)) return existing;
                                }
                                await logStep(st,"Tạo một ảnh Master Scene cho "+locationId+" trước khi dựng cảnh.");
                                const image=await requestReference(conn,signal,
                                    "Create one wide reference image of the empty setting only. No people or text. Do not depict later plot reveals. "+criteria,
                                    path.join(runDir,".runtime","reference-intents"));
                                const out=path.join(dir,identity+"."+image.ext);
                                const temporary=out+"."+randomUUID()+".tmp";
                                await writeFile(temporary,image.buf,{flush:true});
                                await rename(temporary,out);
                                return out;
                            } : undefined,
                            review: auditor ? async ({path: photo,locationId,criteria}) => {
                                const chat = await resolveMuseConnection(storage,project,auditor.id,"chat");
                                const mime = MIME_MAP[path.extname(photo).toLowerCase()];
                                if (!mime) throw Error("Ảnh chuẩn không có định dạng được hỗ trợ.");
                                const image = (await readFile(photo)).toString("base64");
                                const result = await requestQcReport(async correction => {
                                    const response = await requestSwarmChat("POST",buildV1Url(chat.baseUrl,"/chat/completions"),
                                        {"content-type":"application/json",Authorization:"Bearer "+chat.apiKey},
                                        JSON.stringify({model:chat.model,temperature:0,stream:false,
                                            messages:[{role:"system",content:"Kiểm duyệt độc lập một ảnh Master Scene. Đối chiếu bố cục, ánh sáng, đạo cụ, không thêm đạo cụ chỉ xuất hiện muộn. Chỉ trả JSON {score:0,hard_fails:[],notes:\"bằng chứng quan sát\",verdict:\"FAIL\"}." + correction},
                                                {role:"user",content:[{type:"text",text:JSON.stringify({locationId,criteria})},
                                                    {type:"image_url",image_url:{url:"data:"+mime+";base64,"+image}}]}]}),signal,660_000,chat.useMuseSse);
                                    if (response.status>=400) throw Error("QC API HTTP "+response.status);
                                    return response.data.toString("utf8");
                                },msg=>logStep(st,msg),signal);
                                return {approved:result.verdict==="PASS" && result.score>=95 && !result.hard_fails.length,evidence:result.notes};
                            } : undefined,
                        });
                        const continuityRel = path.relative(pDir,path.join(imageRun,"01_blueprint","continuity.json")).split(path.sep).join("/");
                        await addArtifact(st,{kind:"json",label:"continuity.json",path:continuityRel,url:fileUrl(projectId,continuityRel),mimeType:"application/json"});
                        for (const scene of continuity.scenes) {
                            if (scene.layoutDependency) await logStep(st,"Cảnh "+scene.id+" sẽ chờ ảnh bố cục đã duyệt của "+scene.layoutDependency+".");
                            if (scene.waiting.length && (!repair || repair.targets.has(scene.id))) {
                                await logStep(st,"Cảnh "+scene.id+" chờ tham chiếu: "+scene.waiting.join("; "));
                            }
                        }
                        if (continuity.needsReview.length) await logStep(st,
                            "Cảnh cần chấm lại vì đổi đầu vào: " + continuity.needsReview.join(", "));
                    }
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
                    SWARM_IMAGE_MODEL:choice.image,
                    SWARM_VIDEO_MODEL:choice.video,
                    SWARM_MUSE_CHAT_SSE: conn.useMuseSse ? "1" : "0",
                    MUSE_BASE_URL: apiV1,
                    MUSE_API_KEY: conn.apiKey,
                    FFMPEG_BIN: ffmpegBin,
                    FFPROBE_BIN: ffprobeBin,
                    SWARM_ASSETS_DIR: assetsDir,
                    SWARM_QC_DIR:path.join(runDir,"04_qc_reports","vault"),
                    ...(videoWork?.targets.length ? {SWARM_RETAKE_SHOTS: JSON.stringify(videoWork.targets),
                        SWARM_RETAKE_NOTES: JSON.stringify(videoWork.notesByScene ?? {})} : {}),
                    ...(project.packId === "nam-drama-muse-v52" && run.mode === "auto" && run.postEngine === "ffmpeg"
                        ? {SWARM_QC_RUN_DIR: runDir} : {}),
                    PYTHONDONTWRITEBYTECODE:"1",
                    PYTHONIOENCODING: "utf-8",
                };

                if (run.sceneSkips?.length && project.packId==="nam-drama-muse-v52") {
                    const skipped={image:run.sceneSkips.filter(item=>item.media==="image").map(item=>item.scene),
                        video:run.sceneSkips.filter(item=>item.media==="video").map(item=>item.scene)};
                    scriptEnv.SWARM_SKIPPED_SHOTS=JSON.stringify(skipped);
                }
                if (repair) {
                    scriptEnv.SWARM_REPAIR_RECEIPT = "1";
                    prepareKeyframeWork(run, step.id, path.basename(path.dirname(repair.staged)), [...repair.targets]);
                    if (run.keyframeWork && recoveredTargets.length) run.keyframeWork.recoveredTargets = recoveredTargets;
                    await saveRunState(pDir, run);
                }
                const frameAuditor = project.packId === "nam-drama-muse-v52" && run.mode === "auto" && run.postEngine === "ffmpeg" && step.type === "media"
                    ? agentById.get("qc_auditor") : undefined;
                const frameIds = frameAuditor ? new Map<string,Record<string,unknown>>(JSON.parse(await readFile(
                    path.join(imageRun,"01_blueprint","episode_blueprint.json"),"utf8"
                )).shots.map((shot:Record<string,unknown>)=>[z.string().regex(/^[A-Za-z0-9_-]+$/).parse(shot.id),shot])) : new Map();
                const frameReport = path.join(runDir,"04_qc_reports","scene_qc.json");
                const queuedFrames = new Set<string>();
                const waitingFrames = new Map<string,string[]>();
                let frameReviews = Promise.resolve();
                let pendingAudits = 0;
                const reviewFrame = async (id: string, cached = false) => {
                    if (!frameAuditor) return;
                    signal.throwIfAborted();
                    const frame = path.join(imageRun,"02_keyframes","kf_"+id+".jpg");
                    const bytes = await readFile(frame);
                    const hash = createHash("sha256").update(bytes).digest("hex");
                    const provenance = await readFile(frame+".references.json","utf8").then(raw=>JSON.parse(raw)).catch(()=>null);
                    // A cached legacy file or unverifiable technical event cannot grant approval.
                    if (provenance?.imageSha256 !== hash || provenance.localQc?.status !== "passed") return;
                    if (cached) {
                        const sourceSchema=z.object({path:z.string(),sourceSha256:z.string().regex(/^[a-f0-9]{64}$/)});
                        const attachmentSchema=z.object({sources:z.array(sourceSchema).min(2).max(4)});
                        const attachments=z.array(z.union([attachmentSchema,sourceSchema])).min(1).max(isMuseV2(choice.image)?10:4).safeParse(provenance.references);
                        if(!attachments.success) return;
                        for(const ref of attachments.data.flatMap(ref=>"sources" in ref?ref.sources:[ref])) {
                            if(path.isAbsolute(ref.path)) return;
                            const file=path.resolve(runDir,ref.path);
                            if(!file.startsWith(path.resolve(runDir)+path.sep) ||
                                await mediaDigest(file).catch(()=>"")!==ref.sourceSha256) return;
                        }
                    }
                    const saved = await readFile(frameReport,"utf8").then(raw=>JSON.parse(raw)).catch(()=>null);
                    const rows: Record<string,unknown>[] = Array.isArray(saved?.scenes) ? saved.scenes : [];
                    if (rows.some(row=>row.id===id && row.imageSha256===hash && (row.status==="locked" || row.status==="needs_review"))) return;
                    const chat = await resolveMuseConnection(storage,project,frameAuditor.id,"chat");
                    const shot = frameIds.get(id);
                    const context = JSON.stringify({id, action:shot?.action, framing:shot?.shot_size,
                        locks:shot?.continuity_lock, references:provenance.references});
                    const report = await requestQcReport(async correction => {
                        const response = await requestSwarmChat("POST",buildV1Url(chat.baseUrl,"/chat/completions"),
                            {"content-type":"application/json",Authorization:"Bearer "+chat.apiKey},
                            JSON.stringify({model:chat.model,temperature:0,stream:false,messages:[
                                {role:"system",content:"QC độc lập ảnh thật từng cảnh theo khóa và hành động. Không coi người/vật ngoài khung là mất. " +
                                    sceneReportPrompt([id],false) + correction},
                                {role:"user",content:[{type:"text",text:context + lockPrompt + correction},{type:"image_url",image_url:{url:"data:image/jpeg;base64,"+bytes.toString("base64")}}]}
                            ]}),signal,660_000,chat.useMuseSse);
                        if (response.status>=400) throw Error("QC API HTTP "+response.status);
                        return response.data.toString("utf8");
                    },msg=>logStep(st,msg),signal,[id],false,true);
                    if (createHash("sha256").update(await readFile(frame)).digest("hex") !== hash) throw Error("Ảnh cảnh đã đổi trong lúc chấm.");
                    const scene = report.scenes![0];
                    const locked = isSceneVisuallyLocked(report,scene) && provenLocks(scene.checks);
                    rows.splice(rows.findIndex(row=>row.id===id) < 0 ? rows.length : rows.findIndex(row=>row.id===id),
                        rows.some(row=>row.id===id) ? 1 : 0,{
                            ...scene, imagePath:path.relative(runDir,frame).split(path.sep).join("/"),
                            imageSha256:hash,version:hash,status:locked?"locked":"needs_review",provisional:true,
                            attempts:run.keyframeAttempts?.[id] ?? 0,references:provenance.references,localQc:provenance.localQc,
                        });
                    await mkdir(path.dirname(frameReport),{recursive:true});
                    await saveJson(frameReport,{schemaVersion:1,scenes:rows});
                    await logStep(st,"QC riêng cảnh "+id+": "+scene.score+"/100"+(locked?" (đủ làm tham chiếu)":" (cần xem lại)"));
                    pendingAudits += 1;
                };
                const queueFrameReview = (id: string, cached = false) => {
                    if (!frameIds.has(id) || queuedFrames.has(id)) return;
                    if (cached) {
                        const frame = path.join(imageRun,"02_keyframes","kf_"+id+".jpg");
                        // Do not consume the slot until an interrupted local render
                        // has published both the frame and its technical receipt.
                        if (!existsSync(frame) || !existsSync(frame+".references.json")) return;
                    }
                    queuedFrames.add(id);
                    frameReviews = frameReviews.then(()=>reviewFrame(id,cached)).catch(async () => {
                        if (!signal.aborted) await logStep(st,"Chưa duyệt riêng cảnh "+id+"; cần Gate 1 chấm lại.");
                    });
                };
                let recoveryWrites=Promise.resolve();
                const onMediaLine = (line: string) => {
                    void logStep(st,line);
                    if (!line.startsWith("{")) return;
                    try {
                        const event = JSON.parse(line);
                        if (event.event==="scene_recovery" && project.packId==="nam-drama-muse-v52") {
                            const parsed=z.object({stage:z.union([z.literal(1),z.literal(2)]),
                                scene:z.string().regex(/^[A-Za-z0-9_-]+$/),status:z.literal("paused_unknown"),
                                category:z.enum(["account","network","provider","service","content","unknown","reconciliation_required"]),
                                acceptance:z.literal("unknown")}).safeParse(event);
                            if(parsed.success) {
                                const state=parsed.data;
                                const category=state.category==="service"?"provider":state.category==="reconciliation_required"?"unknown":state.category;
                                recoveryWrites=recoveryWrites.then(async()=>{
                                    const blueprint=await readFile(path.join(imageRun,"01_blueprint","episode_blueprint.json"),"utf8")
                                        .then(raw=>JSON.parse(raw)).catch(()=>undefined);
                                    const receipt=await readScopedReceipt(imageRun,state.stage===1?"image":"video",
                                        blueprint?.episode_id??"",state.scene);
                                    const prior=run.sceneRecovery?.find(row=>row.stage===state.stage && row.scene===state.scene);
                                    run.sceneRecovery=[...(run.sceneRecovery??[]).filter(row=>row.stage!==state.stage || row.scene!==state.scene),
                                        {...state,category,lineage:receipt?.lineage??prior?.lineage}];
                                    await saveRunState(pDir,run);
                                });
                                void recoveryWrites.catch(()=>{});
                            }
                            return;
                        }
                        if (!frameAuditor) return;
                        if (event.event === "frame_waiting_dependency" && frameIds.has(event.scene) &&
                            Array.isArray(event.dependencies) && event.dependencies.length &&
                            event.dependencies.every((id:unknown)=>typeof id === "string" && frameIds.has(id))) {
                            waitingFrames.set(event.scene,event.dependencies);
                            for (const id of event.dependencies) queueFrameReview(id,true);
                            return;
                        }
                        if (event.event==="frame_local_qc" && event.status==="passed") queueFrameReview(event.scene);
                    } catch { /* Non-protocol script output. */ }
                };
                for (let si = 0; si < stageArgLists.length; si++) {
                    const expanded = stageArgLists[si].map((a) => expandTemplate(a, vars));
                    if (project.packId === "nam-drama-muse-v52" && expanded.includes("--stage")) {
                        const stage = expanded[expanded.indexOf("--stage") + 1];
                        if ((stage==="2" || stage==="3") && run.sceneSkips?.some(item=>item.media==="image"))
                            throw Error("Còn ảnh bắt buộc bị bỏ qua; không quay hoặc ghép phim.");
                        if (["3","23","all"].includes(stage) && run.sceneSkips?.length) throw Error("Còn cảnh bị bỏ qua; chưa được ghép phim.");
                        if ((stage==="1" || stage==="2") && run.sceneSkips?.some(item=>item.media===(stage==="1"?"image":"video")) &&
                            !(await readFile(scriptAbs,"utf8")).includes("SWARM_SKIPPED_SHOTS")) {
                            throw Error("Runner này chưa hỗ trợ giữ bỏ qua và tiếp tục riêng các cảnh độc lập.");
                        }
                        if (stage === "2" && (run.keyframeWork || run.pendingKeyframes)) {
                            throw Error("Có ảnh sửa đang làm hoặc chờ Gate 1. Chưa thể tạo video.");
                        }
                        if (stage === "2" && (editOnlyRetry || (videoWork && !videoWork.targets.length))) {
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
                            scriptEnv.SWARM_MUSE_CHAT_SSE = chat.useMuseSse ? "1" : "0";
                            scriptEnv.SWARM_EDIT_MODEL = chat.model;
                            scriptEnv.SWARM_PRODUCER_DIR = path.resolve(roleDir, agent.folder);
                            scriptEnv.SWARM_PRODUCER_PROFILE = JSON.stringify({name:agent.name,profile:agent.profile,memory:notes[agent.id]});
                            scriptEnv.SWARM_EDIT_FEEDBACK = videoWork?.feedback ?? extraFeedback ?? "";
                        }
                    }
                    const cmdArgs = isPython ? ["-u", scriptAbs, ...expanded] : [scriptAbs, ...expanded];
                    await logStep(st, `Chạy script (${si + 1}/${stageArgLists.length}): ${path.basename(scriptAbs)} ${expanded.join(" ")}`);
                    const triedDependencies = new Set<string>();
                    for (;;) {
                        waitingFrames.clear();
                        let error: unknown;
                        try {
                            await runScriptStreaming(runnerBin,cmdArgs,{cwd:runDir,env:scriptEnv,signal},onMediaLine);
                        } catch (caught) { error = caught; }
                        await frameReviews;
                        await recoveryWrites;
                        if (pendingAudits) {
                            const reportPath = path.relative(pDir,frameReport).split(path.sep).join("/");
                            await addArtifact(st,{kind:"json",label:"scene_qc.json",path:reportPath,url:fileUrl(projectId,reportPath),mimeType:"application/json"});
                            pendingAudits = 0;
                        }
                        if (!error) break;
                        signal.throwIfAborted();
                        const locks = waitingFrames.size ? await readFile(frameReport,"utf8").then(raw=>JSON.parse(raw)).catch(()=>null) : null;
                        const ready = [...waitingFrames].filter(([id,deps])=>!triedDependencies.has(id) &&
                            deps.every(dep=>locks?.scenes?.some((row:{id:string;status:string})=>row.id===dep && row.status==="locked")));
                        if (!ready.length) throw error;
                        for (const [id] of ready) triedDependencies.add(id);
                        await logStep(st,"Tiếp tục cảnh đã có ảnh trước được duyệt: " + ready.map(([id])=>id).join(", "));
                    }
                }

                if (repair) {
                    run.pendingKeyframes = {
                        stage: path.basename(path.dirname(repair.staged)),
                        targets: [...new Set([...(run.pendingKeyframes?.targets ?? []), ...recoveredTargets, ...repair.targets])],
                        regenerated: [...repair.targets],
                    };
                    run.keyframeWork = undefined;
                    await saveRunState(pDir, run);
                    shotPrompts = undefined;
                    repairShots = undefined;
                    repairGuidance = undefined;
                }
                if (videoWork) {
                    videoWork.ready = true;
                    await saveRunState(pDir,run);
                }
                // Auto-scan generated artifacts
                const scanRoots = step.type === "media"
                    ? [path.join(runDir, "02_keyframes")]
                    : [path.join(videoWork ? imageRun : runDir, "03_production")];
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
                if (finalVid && step.type === "script" && !videoWork) {
                    run.finalVideo = finalVid.path;
                    await saveRunState(pDir, run);
                }
                st.outputSummary = `Hoàn tất script (${foundArtifacts.length} sản phẩm${finalVid ? `, video: ${finalVid.label}` : ""}).`;
            } else if (step.type === "media") {
                const { ratio, pixels } = normalizeImageSizeForMuse(step.aspectRatio, step.size);
                const conn = admittedConnection ?? await resolveMuseConnection(storage, project, agent.id, "image");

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
                const conn = admittedConnection ?? await resolveMuseConnection(storage, project, agent.id, "video");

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
                        for (let attempt = 0; attempt < 1200; attempt++) {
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
                const mediaStep=workflow.steps.find(item=>item.id===step.targetStepId);
                const skipKind=mediaStep?.type==="media"?"image":mediaStep?.type==="script"?"video":undefined;
                if(skipKind && run.sceneSkips?.some(item=>item.media==="image" || item.media===skipKind)) {
                    throw Error("Cổng duyệt chưa đủ cảnh bắt buộc vì có cảnh đã bỏ qua. Chưa thể xác nhận phim hoặc thời lượng.");
                }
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
                    if (run.pendingKeyframes && (workflow.steps.find(s => s.id === step.targetStepId)?.type === "media" ||
                        step.id.toLowerCase().includes("keyframe"))) {
                        await publishKeyframeRepair(runDir, pendingKeyframeDir(), run.pendingKeyframes.targets);
                        run.pendingKeyframes = undefined;
                    }
                    await logStep(st, `Đã duyệt Gate '${step.id}'.`);
                    st.outputSummary = "Người dùng đã duyệt.";
                } else {
                    await logStep(st, `Chế độ Tự động: ${agent.name} đang kiểm duyệt độc lập...`);
                    const conn = admittedConnection ?? await resolveMuseConnection(storage, project, agent.id, "chat");
                    const targetStep = workflow.steps.find((s) => s.id === step.targetStepId);
                    const isKeyframeGate = targetStep?.type === "media" || step.id.toLowerCase().includes("keyframe");

                    const v52 = project.packId === "nam-drama-muse-v52" && run.postEngine === "ffmpeg" && !!targetStep?.scriptPath;
                    const videoCandidate = v52 && !isKeyframeGate ? run.videoRepair : undefined;
                    if (videoCandidate && !videoCandidate.ready) throw Error("Bản sửa video chưa hoàn tất. Tiếp tục bước dựng trước khi chấm lại.");
                    const reviewDir = v52 && isKeyframeGate ? pendingKeyframeDir() :
                        videoCandidate ? videoRepairDir(runDir,videoCandidate.stage) : runDir;
                    const production = path.join(reviewDir, "03_production");
                    const qcDir = v52 ? path.join(production, "qc_inspect") : runDir;
                    const files = isKeyframeGate
                        ? [path.join(v52 ? path.join(reviewDir, "02_keyframes") : runDir, "Check_KFs.jpg")]
                        : [existsSync(path.join(qcDir,"QC_CLIP_FRAMES.jpg")) ? "QC_CLIP_FRAMES.jpg" : "QC_FINAL_ALL_CUTS_FULL.jpg", "QC_FINAL_ALL_CUTS_ZOOM.jpg", "QC_TRANSITION_PAIRS.jpg", "QC_SPEAKER_LIPSYNC_STRIP.jpg", "QC_ENDCARD_6FRAMES_STRIP.jpg"]
                            .map(name => path.join(qcDir, name)).filter(file => existsSync(file));
                    if (!files.length || (v52 && !isKeyframeGate && files.length !== 5) || !existsSync(files[0])) throw new Error("Thiếu ảnh kiểm định QC.");
                    const images = await Promise.all(files.map(async file => ({
                        type: "image_url", image_url: { url: "data:image/jpeg;base64," + (await readFile(file)).toString("base64") },
                    })));
                    const audit = isKeyframeGate ? null : JSON.parse(await readFile(path.join(qcDir, "qc_audit.json"), "utf8"));
                    const machineFail = !!audit && (audit.machine_failures?.length > 0 ||
                        (v52 && audit.machine_status !== "READY_FOR_VISUAL_SIGN_OFF"));
                    const gate = isKeyframeGate ? "gate1" : "gate2";
                    const bpFile = v52 ? path.join(reviewDir, "01_blueprint", "episode_blueprint.json") : path.join(runDir, "blueprint.json");
                    const blueprint = existsSync(bpFile) ? JSON.parse(await readFile(bpFile, "utf8")) : {};
                    if (isKeyframeGate && v52 && existsSync(bpFile)) {
                        const duration = fillEpisodeDuration(blueprint);
                        if (duration !== undefined) {
                            await saveJson(bpFile, blueprint);
                            await logStep(st, "Đã bổ sung thời lượng từ các cảnh đã lưu: " + duration + " giây.");
                        }
                    }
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
                    const sceneIds: string[] | undefined = v52 ? blueprint.shots.map((shot: {id:string}) =>
                        z.string().regex(/^[A-Za-z0-9_-]+$/).parse(shot.id)) : undefined;
                    const reviewed = new Map(await Promise.all((isKeyframeGate ? sceneIds ?? [] : []).map(async id => {
                        const file = path.join(reviewDir, "02_keyframes", "kf_" + id + ".jpg");
                        return [id, createHash("sha256").update(await readFile(file)).digest("hex")] as const;
                    })));
                    const clipDigests = new Map(await Promise.all((!isKeyframeGate ? sceneIds ?? [] : []).map(async id => {
                        const file = path.join(production,"clips_raw",id+"_muse_raw.mp4");
                        return [id,await mediaDigest(file)] as const;
                    })));
                    // Older snapshots have no review manifest. For the adaptive sheet, prove it
                    // was made for exactly these raw clips before sending anything for visual QC.
                    const manifestPath=path.join(qcDir,"QC_CLIP_FRAMES.json");
                    if(v52 && !isKeyframeGate && existsSync(manifestPath)) {
                        const proof=JSON.parse(await readFile(manifestPath,"utf8"));
                        const rows=proof?.rows;
                        const submitted=Buffer.from(images[0].image_url.url.split(",")[1],"base64");
                        if (proof?.schemaVersion!==1 || !Array.isArray(rows) ||
                            proof.sheetSha256!==createHash("sha256").update(submitted).digest("hex") ||
                            rows.some(row=>!row || !clipDigests.has(row.scene) || clipDigests.get(row.scene)!==row.sha256) ||
                            [...clipDigests.keys()].some(id=>!rows.some(row=>row.scene===id))) {
                            throw Error("Gate 2: bảng kiểm chuyển động không còn khớp các clip. Dựng lại bảng từ bản gốc.");
                        }
                    }
                    const finalReviewFile = videoCandidate ? (await readdir(production)).filter(name=>/_final\.mp4$/i.test(name)) : [];
                    if (videoCandidate && finalReviewFile.length !== 1) throw Error("Gate 2 cần đúng một video đã dựng để chấm.");
                    const finalReviewHash = finalReviewFile.length ? await mediaDigest(path.join(production,finalReviewFile[0])) : undefined;
                    const report = await requestQcReport(async correction => {
                        const resp = await requestSwarmChat(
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
                                        (sceneIds ? sceneReportPrompt(sceneIds,!isKeyframeGate) :
                                            '\nChỉ trả JSON {"score":0,"hard_fails":[],"notes":"nêu bằng chứng hình ảnh và cách sửa","verdict":"FAIL"}. Chấm từ 0 đến 100. verdict chỉ nhận "PASS" hoặc "FAIL". Không thêm lời dẫn hoặc Markdown.') + correction },
                                    { role: "user", content: [{type:"text", text:qcContext + (sceneIds ? lockPrompt + correction : "")}, ...images] },
                                ],
                            }),
                            signal,
                            660_000,conn.useMuseSse,
                        );
                        if (resp.status >= 400) throw new Error("QC API HTTP " + resp.status);
                        return resp.data.toString("utf8");
                    }, message => logStep(st, message), signal, sceneIds, !!sceneIds && !isKeyframeGate, !!sceneIds);
                    const fixes = sceneIds ? planSceneQc(report, sceneIds) : undefined;
                    const verdict = (!sceneIds || report.scenes!.every(scene=>provenLocks(scene.checks))) && !fixes?.size && !machineFail && report.score >= 95 && !report.hard_fails.length && report.verdict === "PASS" ? "PASS" : "FAIL";
                    const notes = [report.score + "/100", report.notes, ...report.hard_fails.map(f => JSON.stringify(f)),
                        ...(machineFail ? [JSON.stringify(audit.machine_failures || audit.machine_status)] : [])].join(" | ");
                    const reports = path.join(runDir, "04_qc_reports");
                    await mkdir(reports,{recursive:true});
                    if (isKeyframeGate && sceneIds && report.scenes) {
                        const sceneFile = path.join(reports, "scene_qc.json");
                        const saved = await readFile(sceneFile, "utf8").then(raw => JSON.parse(raw)).catch(() => null);
                        const scenes = await Promise.all(report.scenes.map(async scene => {
                            const image = path.join(reviewDir, "02_keyframes", "kf_" + scene.id + ".jpg");
                            const hash = createHash("sha256").update(await readFile(image)).digest("hex");
                            if (hash !== reviewed.get(scene.id)) throw Error("Ảnh cảnh " + scene.id + " đã đổi trong lúc QC. Chấm lại.");
                            const prior = saved?.scenes?.find((item:{id:string}) => item.id === scene.id);
                            const imagePath = path.relative(runDir, image).split(path.sep).join("/");
                            const changed = prior?.imagePath !== imagePath &&
                                (run.pendingKeyframes?.regenerated?.includes(scene.id) || prior?.imageSha256 !== hash);
                            const references = await readFile(image + ".references.json", "utf8").then(raw => JSON.parse(raw)).catch(() => null);
                            const status = fixes?.has(scene.id) ? "needs_review" : "locked";
                            const attempts = run.keyframeAttempts?.[scene.id] ?? prior?.attempts ?? 0;
                            const immutablePriorPath = prior?.imagePath?.startsWith("versions/") ? prior.imagePath : undefined;
                            const history = prior && changed ? [...(prior.history ?? []), {
                                version: prior.version, imagePath: immutablePriorPath, score: prior.score, status: prior.status,
                            }].slice(-10) : prior?.history;
                            return {...scene, version: hash, imageSha256: hash, imagePath, status, attempts, history,
                                references: references?.imageSha256 === hash ? references.references : undefined,
                                localQc: references?.imageSha256 === hash ? references.localQc : undefined};
                        }));
                        await saveJson(sceneFile, {schemaVersion:1, scenes});
                        const sceneRel = path.relative(pDir, sceneFile).split(path.sep).join("/");
                        await addArtifact(st,{kind:"json",label:"scene_qc.json",path:sceneRel,url:fileUrl(projectId,sceneRel),mimeType:"application/json"});
                    }
                    if (!isKeyframeGate && sceneIds && report.scenes) {
                        const approved = await readFile(path.join(reports,"scene_qc.json"),"utf8").then(raw=>JSON.parse(raw)).catch(()=>null);
                        const clipTargets = new Set(targetClipRetakes(report.scenes));
                        const videoFile = path.join(reports,"scene_video_qc.json");
                        const priorVideo = await readFile(videoFile,"utf8").then(raw=>JSON.parse(raw)).catch(()=>null);
                        const scenes = await Promise.all(report.scenes.map(async scene => {
                            const source = "02_keyframes/kf_"+scene.id+".jpg";
                            const sourceHash = await readFile(path.join(runDir,source))
                                .then(bytes=>createHash("sha256").update(bytes).digest("hex")).catch(()=>"");
                            const approval = approved?.scenes?.find((row:{id:string})=>row.id===scene.id);
                            const verified = !!sourceHash && approval?.status === "locked" && approval.imageSha256 === sourceHash;
                            const version = clipDigests.get(scene.id)!;
                            const videoPath = path.relative(runDir,path.join(production,"clips_raw",scene.id+"_muse_raw.mp4")).split(path.sep).join("/");
                            const previous = priorVideo?.scenes?.find((row:{id:string})=>row.id===scene.id);
                            const history = previous?.videoPath?.startsWith("versions/") && previous.version !== version
                                ? [...(previous.history ?? []),{version:previous.version,videoPath:previous.videoPath,score:previous.score,status:previous.status}].slice(-10)
                                : previous?.history;
                            return {...scene,version,videoPath,videoSha256:version,history,
                                sourcePath:verified ? source : undefined,sourceSha256:verified ? sourceHash : undefined,
                                status:fixes?.has(scene.id) ? "needs_review" : "locked",
                                attempts:run.videoAttempts?.[scene.id] ?? 0,
                                retryable:verified && clipTargets.has(scene.id)};
                        }));
                        await saveJson(videoFile,{schemaVersion:1,scenes});
                        const videoRel = path.relative(pDir,videoFile).split(path.sep).join("/");
                        await addArtifact(st,{kind:"json",label:"scene_video_qc.json",path:videoRel,url:fileUrl(projectId,videoRel),mimeType:"application/json"});
                    }
                    const file = gate + "_score.json";
                    const rel = path.relative(pDir,path.join(reports,file)).replaceAll("\\","/");
                    await writeFile(path.join(reports,file), JSON.stringify({...report, verdict, machineFail, notes}, null, 2));
                    await addArtifact(st,{kind:"json",label:file,path:rel,url:fileUrl(projectId,rel),mimeType:"application/json"});
                    await logStep(st, verdict + " " + notes);
                    if (!manualRepair && !onlySingleStep && verdict === "FAIL" && step.retryStepId &&
                        st.retryCount < (isKeyframeGate && v52 ? Math.min(3, step.maxRetries ?? 3) : step.maxRetries ?? 2)) {
                        const retryIdx = workflow.steps.findIndex((s) => s.id === step.retryStepId);
                        if (retryIdx >= 0) {
                            st.retryCount += 1;
                            if (v52 && isKeyframeGate) {
                                const saved = JSON.parse(await readFile(path.join(reports, "scene_qc.json"), "utf8"));
                                const limit = Math.min(3, step.maxRetries ?? 3);
                                repairShots = [...(fixes?.keys() ?? [])].filter(id =>
                                    (saved.scenes.find((scene:{id:string}) => scene.id === id)?.attempts ?? limit) < limit);
                                repairGuidance = new Map(repairShots.map(id => [id, fixes!.get(id)!]));
                                if (!repairShots.length) throw Error("QC chưa chỉ rõ cảnh có lỗi bắt buộc. " + notes);
                            }
                            const clipFailures = v52 && !isKeyframeGate ? targetClipRetakes(report.scenes ?? []) : [];
                            const clipLimit = Math.min(3,step.maxRetries ?? 3);
                            const clipTargets = clipFailures.filter(id=>(run.videoAttempts?.[id] ?? 0) < clipLimit);
                            if (clipFailures.length && !clipTargets.length) throw Error("Các clip lỗi đã hết lượt quay tự động; giữ bản hiện tại để xem xét.");
                            if (v52 && !isKeyframeGate) {
                                const approvedGate = await readFile(path.join(reports,"gate1_score.json"),"utf8").then(raw=>JSON.parse(raw)).catch(()=>null);
                                const approved = await readFile(path.join(reports,"scene_qc.json"),"utf8").then(raw=>JSON.parse(raw)).catch(()=>null);
                                if (approvedGate?.verdict !== "PASS" || approvedGate.score < 95 || approvedGate.machineFail ||
                                    !Array.isArray(approvedGate.hard_fails) || approvedGate.hard_fails.length || !Array.isArray(approved?.scenes)) {
                                    throw Error("Không quay lại khi Gate 1 chưa xác nhận đủ ảnh nguồn.");
                                }
                                for (const id of sceneIds!) {
                                    const source = path.join(runDir,"02_keyframes","kf_"+id+".jpg");
                                    const record = approved.scenes.find((item:{id:string})=>item.id===id);
                                    const hash = createHash("sha256").update(await readFile(source)).digest("hex");
                                    if (record?.status !== "locked" || record.imageSha256 !== hash) throw Error("Ảnh nguồn chưa khóa: "+id);
                                }
                                const stage = await stageVideoRepair(runDir,reviewDir,clipTargets,sceneIds!);
                                run.videoRepair = {stage,step:step.retryStepId!,targets:clipTargets,ready:false,feedback:notes,
                                    notesByScene:Object.fromEntries(clipTargets.map(id=>[id,(fixes?.get(id)??"").slice(0,4000)]))};
                                const counts = run.videoAttempts ??= {};
                                for (const id of clipTargets) counts[id] = (counts[id] ?? 0) + 1;
                                await saveRunState(pDir,run);
                                await logStep(st,clipTargets.length ?
                                    "Chỉ quay lại các clip Gate 2 không đạt: " + clipTargets.join(", ") :
                                    "Chỉ sửa dựng trong bản thử Gate 2; giữ nguyên các clip đã quay.");
                            }
                            editOnlyRetry = v52 && !isKeyframeGate && !clipTargets.length;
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
                    let approvedChoice: StoredChain | undefined;
                    let bestIndex: string | undefined;
                    let retainedIncumbent = false;
                    if (sceneIds) {
                        const input=await rankChainInputs(runDir,reviewDir,blueprint,sceneIds,gate);
                        if (input) {
                            const media=Object.fromEntries(isKeyframeGate?reviewed:clipDigests);
                            const final=(!isKeyframeGate ? (await readdir(production)).filter(name=>/_final\.mp4$/i.test(name)) : []);
                            if(final.length===1) media.final=await mediaDigest(path.join(production,final[0]));
                            const folder=path.relative(runDir,reviewDir).split(path.sep).join("/");
                            const archive=path.join(reports,"approved-versions",gate);
                            await mkdir(archive,{recursive:true});
                            bestIndex=path.join(archive,"selected.json");
                            const incumbent=await verifiedIncumbent(runDir,gate,
                                await readFile(bestIndex,"utf8").then(raw=>JSON.parse(raw)).catch(()=>undefined),sceneIds);
                            const assessmentPath=path.join(reports,isKeyframeGate?"scene_qc.json":"scene_video_qc.json");
                            const candidate:StoredChain={input,media,folder,version:provenanceDigest(media),
                                proof:{...report,verdict,machineFail},
                                scoreRecord:{...report,verdict,machineFail,notes},
                                assessment:await readFile(assessmentPath,"utf8").then(raw=>JSON.parse(raw)).catch(()=>undefined)};
                            const decision=bestCompatibleChain(candidate,incumbent,sceneIds);
                            if(decision==="ineligible") throw Error("Bản thử chưa có bằng chứng khóa bắt buộc hợp lệ.");
                            const versionFile=path.join(archive,provenanceDigest([candidate.version,candidate.input,candidate.proof])+".json");
                            await saveJson(versionFile,candidate);
                            if(decision==="incumbent" && incumbent) {
                                retainedIncumbent=true;
                                approvedChoice=incumbent;
                                if(candidate.assessment) {
                                    const result=path.join(reports,isKeyframeGate?"scene_qc_candidate.json":"scene_video_qc_candidate.json");
                                    await saveJson(result,{...(candidate.assessment as object),publication:"retained_incumbent",
                                        candidateScore:report.score,selectedScore:incumbent.proof.score});
                                    const rel=path.relative(pDir,result).split(path.sep).join("/");
                                    await addArtifact(st,{kind:"json",label:path.basename(result),path:rel,url:fileUrl(projectId,rel),mimeType:"application/json"});
                                }
                                await saveJson(path.join(reports,gate+"_score.json"),incumbent.scoreRecord);
                                if(incumbent.assessment) await saveJson(assessmentPath,incumbent.assessment);
                                await logStep(st,"Bản thử đạt "+report.score+"/100 nhưng không thay bản đang khóa "+
                                    incumbent.proof.score+"/100 trên cùng đầu vào.");
                            } else approvedChoice=candidate;
                        } else await logStep(st,"Không xếp hạng chéo phiên bản: chưa đủ mã băm tham chiếu của mọi cảnh.");
                    }
                    if (isKeyframeGate && v52 && run.pendingKeyframes) {
                        if(!retainedIncumbent) await publishKeyframeRepair(runDir, pendingKeyframeDir(), run.pendingKeyframes.targets, reviewed);
                        run.pendingKeyframes = undefined;
                    }
                    if (videoCandidate && !retainedIncumbent) {
                        for (const [id, digest] of clipDigests) {
                            const current = await mediaDigest(path.join(production,"clips_raw",id+"_muse_raw.mp4"));
                            if (current !== digest) {
                                throw Error("Clip " + id + " đã đổi trong lúc QC. Chấm lại trước khi xuất.");
                            }
                        }
                        const final = await publishVideoRepair(runDir, videoCandidate.stage, finalReviewHash);
                        run.finalVideo = path.relative(pDir,path.join(runDir,final)).split(path.sep).join("/");
                        run.videoRepair = undefined;
                    }
                    if (videoCandidate && retainedIncumbent) run.videoRepair = undefined;
                    if (approvedChoice && bestIndex && !retainedIncumbent) await saveJson(bestIndex,approvedChoice);
                    st.gateDecision = { decision: "approve", feedback: retainedIncumbent
                        ? "Giữ bản đang khóa "+approvedChoice?.proof.score+"/100. Bản thử "+report.score+"/100 không được chọn."
                        : notes, decidedAt: new Date().toISOString() };
                    st.outputSummary = `${verdict}: ${notes}`;
                }
            }

            st.status = "completed";
            st.finishedAt = new Date().toISOString();
            st.elapsedMs = Date.now() - t0;
            if (step.type==="gate") run.status="running";
            await saveRunState(pDir, run);
            emitRunEvent(projectId, run.runId, { type: "step_done", stepId: step.id, run });

            if (manualRepair) {
                if (step.id === manualRepair.gateStep) {
                    run.manualSceneRepair = undefined;
                    run.status = "paused";
                    run.currentStepId = run.steps[idx + 1]?.stepId ?? null;
                    run.finishedAt = undefined;
                    await saveRunState(pDir,run);
                    emitRunEvent(projectId,run.runId,{type:"snapshot",run});
                    return;
                }
                if (step.id !== manualRepair.mediaStep || workflow.steps[idx+1]?.id !== manualRepair.gateStep) {
                    throw Error("Bước sửa riêng không khớp với Gate tương ứng.");
                }
                idx += 1;
                continue;
            }
            if (onlySingleStep && idx + 1 < run.steps.length && (run.steps[idx + 1].status === "pending" ||
                step.type === "gate" || step.type === "media" || workflow.steps[idx + 1]?.type === "gate")) {
                run.status = "paused";
                run.finishedAt = undefined;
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
        if(cancelled) delete run.routerWait;
        const waiting = !cancelled && Boolean(run.routerWait);
        run.status = cancelled ? "cancelled" : waiting ? "paused" : "failed";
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
    if(detail.packId==="nam-drama-muse-v52") {
        run.referenceEpisode=episode;
        run.v52Choice=selectedV52Media(detail.museOverrides);
        if (run.mode==="auto" && run.postEngine==="ffmpeg" && (Object.hasOwn(rawInput as object,"sceneCount") ||
                isMuseV2(run.v52Choice.image) || isMuseV2(run.v52Choice.video))) {
            run.expectedSceneCount=run.sceneCount;
        }
    }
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

export async function verifiedImageNeighbors(runDir:string,ids:string[],target:string) {
    if(!ids.includes(target)) return false;
    for(const id of ids) {
        if(id===target) continue;
        const file=path.join(runDir,"02_keyframes","kf_"+id+".jpg");
        const proof=await readFile(file+".references.json","utf8").then(raw=>JSON.parse(raw)).catch(()=>undefined);
        if(proof?.status!=="attached" || proof.scene!==id || proof.localQc?.status!=="passed" ||
            !/^[a-f0-9]{64}$/.test(proof.imageSha256??"") || await mediaDigest(file).catch(()=>"")!==proof.imageSha256) return false;
    }
    return true;
}

function operatorMediaDirectory(runDir:string,run:SwarmRunState,kind:SceneMedia) {
    if(kind==="image") {
        const stage=run.keyframeWork?.stage??run.pendingKeyframes?.stage;
        return stage && /^gate1-[a-f0-9-]+$/i.test(stage)?path.join(runDir,"versions",stage,"revised"):runDir;
    }
    const stage=run.videoRepair?.stage;
    return stage?videoRepairDir(runDir,stage):runDir;
}
function operatorProofPath(runDir:string,id:string,kind:SceneMedia) {
    return path.join(runDir,"04_qc_reports","operator-proof",id+"-"+kind+".json");
}
async function readOperatorProof(runDir:string,id:string,kind:SceneMedia) {
    const checked=operatorProofSchema.safeParse(await readFile(operatorProofPath(runDir,id,kind),"utf8")
        .then(raw=>JSON.parse(raw)).catch(()=>undefined));
    return checked.success?checked.data:undefined;
}
function publicOperatorProof(proof:NonNullable<Awaited<ReturnType<typeof readOperatorProof>>>) {
    return {status:proof.status,category:proof.category,checkedAt:new Date(proof.observedAt).toISOString(),artifactCount:proof.artifacts?.length};
}

export async function readSceneRecoveries(runDir:string,run:Pick<SwarmRunState,"sceneRecovery"|"keyframeWork"|"pendingKeyframes"|"videoRepair">,ids:string[]) {
    const known=new Set(ids);
    const rows=new Map((run.sceneRecovery??[]).filter(row=>known.has(row.scene)).map(row=>[row.stage+":"+row.scene,row]));
    const imageStage=run.keyframeWork?.stage??run.pendingKeyframes?.stage;
    const imageRoot=imageStage && /^gate1-[a-f0-9-]+$/i.test(imageStage)?path.join(runDir,"versions",imageStage,"revised"):runDir;
    const videoStage=run.videoRepair?.stage;
    const videoRoot=videoStage && /^gate2-[a-f0-9-]+$/i.test(videoStage)?videoRepairDir(runDir,videoStage):runDir;
    const sources=[{stage:1 as const,file:path.join(imageRoot,"02_keyframes","stage1_media_state.json")},
        {stage:2 as const,file:path.join(videoRoot,"03_production","stage2_media_state.json")}];
    for(const {stage,file} of sources) {
        const report=await readFile(file,"utf8").then(raw=>JSON.parse(raw)).catch(()=>undefined);
        if(report?.stage!==stage || !report.scenes || typeof report.scenes!=="object" || Array.isArray(report.scenes)) continue;
        for(const scene of ids) {
            const row=report.scenes[scene];
            if(!row || typeof row!=="object") continue;
            if(row.status==="ready"){
                const media=stage===1?path.join(imageRoot,"02_keyframes","kf_"+scene+".jpg"):
                    path.join(videoRoot,"03_production","clips_raw",scene+"_muse_raw.mp4");
                const proof=await readFile(media+(stage===1?".references.json":".scene.json"),"utf8")
                    .then(raw=>JSON.parse(raw)).catch(()=>undefined);
                const expected=stage===1 && proof?.status==="attached" && proof.scene===scene && proof.localQc?.status==="passed"
                    ? proof.imageSha256:stage===2 && proof?.status==="artifact_ready"?proof.sha256:undefined;
                const pending=rows.get(stage+":"+scene);
                if(pending?.lineage && typeof expected==="string" && /^[a-f0-9]{64}$/.test(expected) &&
                    await mediaDigest(media).catch(()=>"")===expected) {
                    const scopeRoot=stage===1?imageRoot:videoRoot;
                    const bp=await readFile(path.join(scopeRoot,"01_blueprint","episode_blueprint.json"),"utf8")
                        .then(raw=>JSON.parse(raw)).catch(()=>undefined);
                    const exact=await readScopedReceipt(scopeRoot,stage===1?"image":"video",bp?.episode_id??"",scene);
                    const proven=stage===1? proof?.lineage===pending.lineage : exact?.lineage===pending.lineage;
                    if(proven && (!exact || exact.value.status==="artifact_ready")) rows.delete(stage+":"+scene);
                }
                continue;
            }
            if(row.status!=="paused_unknown" || row.acceptance!=="unknown") continue;
            const normalized=row.category==="service"?"provider":row.category;
            const category=(["account","network","provider","content"] as const).find(category=>category===normalized)??"unknown";
            rows.set(stage+":"+scene,{stage,scene,status:"paused_unknown",acceptance:"unknown",category});
        }
    }
    for (const {stage} of sources) for(const scene of ids) {
        const media=stage===1?path.join(imageRoot,"02_keyframes","kf_"+scene+".jpg.raw.jpg.request.json"):
            path.join(videoRoot,"03_production","clips_raw",scene+"_muse_raw.mp4.scene.json");
        const intent=await readFile(media,"utf8").then(raw=>JSON.parse(raw)).catch(error=>
            (error as NodeJS.ErrnoException).code==="ENOENT"?null:{status:"corrupt"});
        if(intent && intent.status!=="artifact_ready" && !rows.has(stage+":"+scene)) {
            rows.set(stage+":"+scene,{stage,scene,status:"paused_unknown",acceptance:"unknown",category:"unknown"});
        }
    }
    return [...rows.values()];
}

function finishedFailedSceneCandidate(run:SwarmRunState) {
    return run.status==="failed" && !!run.manualSceneRepair && run.currentStepId===run.manualSceneRepair.gateStep &&
        !run.keyframeWork && (!run.videoRepair || run.videoRepair.ready);
}

export async function inspectScenes(storage:FsStorage,projectId:string,runId:string){
    const run=await getSwarmRun(storage,projectId,runId);
    const dir=path.join(projectDir(storage,projectId),"runs",runId);
    const scenes=await listScenes(dir);
    const key=makeRunKey(projectId,runId);
    const project=await getSwarmProjectDetail(storage,projectId);
    const frozen=path.join(dir,".snapshot","workflow.json");
    const wf=existsSync(frozen)?workflowSchema.parse(JSON.parse(await readFile(frozen,"utf8"))):project.workflow;
    const baseReason=project.packId!=="nam-drama-muse-v52" || run.mode!=="auto" || run.postEngine!=="ffmpeg"
        ? "Chỉ hỗ trợ Muse V52 tự động dùng FFmpeg."
        : activeRuns.has(key) || restarting.has(key) || !["completed","failed","paused"].includes(run.status)
            ? "Lượt chạy chưa rảnh."
            : (run.manualSceneRepair || run.pendingKeyframes || run.keyframeWork || run.videoRepair) && !finishedFailedSceneCandidate(run)
                ? "Đang có bản thử cần tiếp tục hoặc duyệt." : undefined;
    const stepReason=(id:string)=>{
        const i=wf.steps.findIndex(step=>step.id===id);
        if(i<0 || !wf.steps[i].scriptPath || wf.steps[i+1]?.type!=="gate" || wf.steps[i+1].targetStepId!==id ||
            !run.steps.slice(0,i).every(step=>step.status==="completed")) return "Đầu vào hoặc Gate tương ứng chưa sẵn sàng.";
        return undefined;
    };
    let imageReason=baseReason??stepReason("step_keyframes");
    if(!imageReason && (!existsSync(path.join(dir,"02_keyframes","Check_KFs.jpg")) ||
        scenes.some(scene=>!existsSync(path.join(dir,"02_keyframes","kf_"+scene.id+".jpg"))))) {
        imageReason="Cần đủ bộ ảnh để giữ nguyên các cảnh không được chọn.";
    }
    let videoReason=baseReason??stepReason("step_produce");
    if(!videoReason) {
        try {
            const gate=JSON.parse(await readFile(path.join(dir,"04_qc_reports","gate1_score.json"),"utf8"));
            const report=JSON.parse(await readFile(path.join(dir,"04_qc_reports","scene_qc.json"),"utf8"));
            if(gate.verdict!=="PASS" || gate.score<95 || gate.machineFail || !Array.isArray(gate.hard_fails) || gate.hard_fails.length)
                throw Error();
            for(const scene of scenes) {
                const record=report.scenes.find((row:{id:string})=>row.id===scene.id);
                const image=await mediaDigest(path.join(dir,"02_keyframes","kf_"+scene.id+".jpg"));
                if(record?.status!=="locked" || record.imageSha256!==image) throw Error();
            }
        } catch {videoReason="Cần đủ ảnh đầu vào đã khóa theo Gate 1.";}
    }
    const recoveryRows=await readSceneRecoveries(dir,run,scenes.map(scene=>scene.id));
    const option=(reason?:string)=>reason?{allowed:false,reason}:{allowed:true};
    const blueprint=await readFile(path.join(dir,"01_blueprint","episode_blueprint.json"),"utf8")
        .then(raw=>JSON.parse(raw)).catch(()=>undefined);
    const output=await Promise.all(scenes.map(async scene=>{
        const recovery=Object.fromEntries(recoveryRows.filter(row=>row.scene===scene.id)
            .map(row=>[row.stage===1?"image":"video",{phase:"paused_unknown",acceptance:"unknown",category:row.category}]));
        const recoveryActions:Partial<Record<SceneMedia,unknown>>={};
        const skipped:Partial<Record<SceneMedia,unknown>>={};
        if(project.packId==="nam-drama-muse-v52" && blueprint?.episode_id) for(const kind of ["image","video"] as const) {
            const skip=run.sceneSkips?.find(row=>row.scene===scene.id && row.media===kind);
            if(skip) skipped[kind]={reason:skip.reason,decidedAt:skip.decidedAt};
            const reference=await readScopedReceipt(operatorMediaDirectory(dir,run,kind),kind,blueprint.episode_id,scene.id);
            const proof=await readOperatorProof(dir,scene.id,kind);
            const trusted=proof && reference?.lineage===proof.lineage && Date.now()-proof.observedAt<=5*60_000?proof:undefined;
            const busy=activeRuns.has(key)||restarting.has(key)||!["completed","failed","paused","interrupted"].includes(run.status);
            const reason=busy?"Lượt chạy chưa rảnh.":undefined;
            const incompleteVideo=kind==="video" && scenes.some(other=>other.id!==scene.id && !other.bytes);
            const absentImage=kind==="image" && trusted?.status==="confirmed_not_created" &&
                !existsSync(path.join(dir,"02_keyframes","kf_"+scene.id+".jpg")) &&
                await verifiedImageNeighbors(dir,scenes.map(row=>row.id),scene.id);
            recoveryActions[kind]={
                reconcile:option(reason??(reference?undefined:"Không có biên nhận gốc đủ bằng chứng để đối soát.")),
                regenerate:option(reason??(trusted && run.sceneRegenerationClaims?.some(claim=>claim.lineage===trusted.lineage)
                    ?"Bằng chứng gốc đã dùng cho một lần tạo lại.":!trusted?.canRegenerate?"Chưa có bằng chứng xác nhận không tạo hoặc đã thất bại.":undefined)
                    ??(kind==="image"?(absentImage?baseReason??stepReason("step_keyframes"):imageReason):videoReason??
                        (incompleteVideo?"Cần giữ các clip còn lại đã có.":undefined))),
                skip:option(reason??(skip?"Cảnh này đã được đánh dấu bỏ qua.":undefined)),
                ...(trusted?{observation:publicOperatorProof(trusted)}:{}),
            };
        }
        return {...scene,...(Object.keys(recovery).length?{recovery}:{}),
            ...(Object.keys(recoveryActions).length?{recoveryActions}:{}),
            ...(Object.keys(skipped).length?{skipped}:{}),actions:{
            repair_image:option(imageReason??(skipped.image?"Ảnh này đã bỏ qua.":recovery.image?"Chưa xác minh yêu cầu ảnh gốc. Không gửi lại.":undefined)),
            repair_video:option(videoReason??(skipped.video?"Clip này đã bỏ qua.":recovery.video?"Chưa xác minh yêu cầu video gốc. Không gửi lại.":
                scenes.some(other=>!other.bytes)?"Cần đủ clip gốc.":scene.status==="remote_submitted"?"Clip đang chờ Router.":undefined)),
        }};
    }));
    return {revision:run.revision??0,scenes:output};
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
        const operatorAction=["reconcile","regenerate","skip"].includes(change.action);
        const operatorDir=path.join(project.projectDir,"runs",runId,"04_qc_reports","operator-commands");
        const commandFile=path.join(operatorDir,change.commandId+".json");
        if(operatorAction) {
            const receipt=await readFile(commandFile,"utf8").then(raw=>JSON.parse(raw)).catch(()=>undefined);
            if(receipt) {
                if(receipt.action!==change.action || receipt.scene!==change.scene || receipt.media!==change.media)
                    throw Error("CONTROL_CONFLICT");
                return {ok:true,runId,...(receipt.outcome?{outcome:receipt.outcome}:{})};
            }
        }
        if(run.sceneCommands?.includes(change.commandId))return {ok:true,runId};
        if((run.revision??0)!==change.revision)throw new Error("STALE_REVISION");
        if(project.packId!=="nam-drama-muse-v52" || run.postEngine!=="ffmpeg" ||
            !["completed","failed","paused",...(operatorAction?["interrupted"]:[])].includes(run.status)) throw new Error("RUN_NOT_EDITABLE");
        const operatorIdentity=operatorAction?{action:change.action,scene:change.scene,media:change.media}:undefined;
        let authorizedRegeneration=false;
        let regenerationLineage:string|undefined;
        let confirmedAbsent=false;
        if(operatorIdentity) {
            const kind=change.media!;
            const dir=path.join(project.projectDir,"runs",runId);
            const blueprint=JSON.parse(await readFile(path.join(dir,"01_blueprint","episode_blueprint.json"),"utf8"));
            if (!Array.isArray(blueprint.shots) || !blueprint.shots.some((shot:{id:string})=>shot.id===change.scene))
                throw Error("SCENE_NOT_FOUND");
            if(change.action==="skip") {
                const item={scene:change.scene,media:kind,reason:change.reason!,decidedAt:new Date().toISOString()};
                run.sceneSkips=[...(run.sceneSkips??[]).filter(row=>row.scene!==change.scene||row.media!==kind),item];
                run.sceneCommands=[...(run.sceneCommands??[]),change.commandId];
                if(run.status==="completed") {
                    run.status="paused";
                    run.finishedAt=undefined;
                    run.currentStepId=run.steps.find(step=>step.stepId===(kind==="image"?"gate_keyframes":"gate_video_qc"))?.stepId??null;
                }
                await saveRunState(project.projectDir,run);
                await mkdir(operatorDir,{recursive:true});
                await saveJson(commandFile,{...operatorIdentity,outcome:"skipped"});
                return {ok:true,runId,outcome:"skipped"};
            }
            const reference=await readScopedReceipt(operatorMediaDirectory(dir,run,kind),kind,blueprint.episode_id,change.scene);
            if(!reference) throw Error("Không có mã, kênh và đích gửi gốc đã xác minh. Không gửi lại hoặc đoán theo mô tả.");
            const frozen=path.join(dir,".snapshot","workflow.json");
            const wf=existsSync(frozen)?workflowSchema.parse(JSON.parse(await readFile(frozen,"utf8"))):project.workflow;
            const step=wf.steps.find(item=>item.id===(kind==="image"?"step_keyframes":"step_produce"));
            if(!step) throw Error("Không tìm thấy kênh đã gửi tác vụ.");
            const conn=await resolveMuseConnection(storage,project,step.agentId,kind);
            const base=buildV1Url(conn.baseUrl,"");
            const origin=new URL(base);
            if(!["http:","https:"].includes(origin.protocol) || origin.username || origin.password || origin.search || origin.hash ||
                !verifyReceiptConnection(reference,base,conn.apiKey)) throw Error("Kênh gốc đã thay đổi. Không tự kiểm tra ở kênh khác.");
            if(change.action==="reconcile") {
                const endpoint=base+(kind==="image"?"/images/generations/by-key/current":"/videos/by-key/current");
                const proof=await reconcileScopedReceipt(kind,reference,async()=>{
                    const reply=await httpRequestRaw("GET",endpoint,{Authorization:"Bearer "+conn.apiKey,"Idempotency-Key":reference.key},
                        undefined,AbortSignal.timeout(20_000),15_000);
            let body:unknown;try{body=JSON.parse(reply.data.toString("utf8"));}catch{}
                    return {status:reply.status,body};
                },origin.origin,urls=>quarantineRecoveredMedia({runDir:dir,kind,receipt:reference,urls,origin:origin.origin,
                    apiKey:conn.apiKey,validate:async (artifact,media)=>{
                        if(media==="image") {
                            await execProcess(resolvePythonBin(storage.directory),["-X","utf8","-c",
                                "from PIL import Image; import sys; im=Image.open(sys.argv[1]); im.verify()",artifact],
                                path.dirname(artifact),AbortSignal.timeout(15_000));
                        } else {
                            const ffmpeg=resolveFfmpegPath(storage.directory);
                            const probe=await execProcess(resolveFfprobeBin(ffmpeg),["-v","error","-show_entries",
                                "format=duration:stream=codec_type,width,height","-of","json",artifact],
                                path.dirname(artifact),AbortSignal.timeout(15_000));
                            const media=JSON.parse(probe.stdout);
                            if(!media.streams?.some((stream:{codec_type:string;width:number;height:number})=>
                                stream.codec_type==="video"&&stream.width>0&&stream.height>0) ||
                                !Number.isFinite(Number(media.format?.duration)) || Number(media.format.duration)<=0)
                                throw Error("Recovered clip fails decoder preflight");
                            await execProcess(ffmpeg,["-v","error","-i",artifact,"-frames:v","1","-f","null","-"],
                                path.dirname(artifact),AbortSignal.timeout(15_000));
                        }
                    }}));
                const proofFile=operatorProofPath(dir,change.scene,kind);
                await mkdir(path.dirname(proofFile),{recursive:true});
                await saveJson(proofFile,proof);
                await mkdir(operatorDir,{recursive:true});
                const outcome=publicOperatorProof(proof);
                await saveJson(commandFile,{...operatorIdentity,outcome});
                return {ok:true,runId,outcome};
            }
            const proof=await readOperatorProof(dir,change.scene,kind);
            if(run.sceneRegenerationClaims?.some(claim=>claim.lineage===reference.lineage))
                throw Error("Đã dùng bằng chứng của lần gửi gốc cho một yêu cầu tạo lại. Cần đối soát lần mới.");
            if(!proof?.canRegenerate || proof.lineage!==reference.lineage || Date.now()-proof.observedAt>5*60_000) {
                throw Error("Chưa có bằng chứng mới xác nhận tác vụ không tạo hoặc đã thất bại an toàn; không gửi lại.");
            }
            // Recheck the same key immediately before a separately confirmed new attempt.
            const endpoint=base+(kind==="image"?"/images/generations/by-key/current":"/videos/by-key/current");
            const current=await reconcileScopedReceipt(kind,reference,async()=>{
                const reply=await httpRequestRaw("GET",endpoint,{Authorization:"Bearer "+conn.apiKey,"Idempotency-Key":reference.key},
                    undefined,AbortSignal.timeout(20_000),15_000);
        let body:unknown;try{body=JSON.parse(reply.data.toString("utf8"));}catch{}
                    return {status:reply.status,body};
            },origin.origin);
            await saveJson(operatorProofPath(dir,change.scene,kind),current);
            if(!current.canRegenerate) throw Error("Router chưa còn xác nhận đủ bằng chứng để tạo lại. Không gửi tác vụ mới.");
            authorizedRegeneration=true;
            regenerationLineage=reference.lineage;
            confirmedAbsent=current.status==="confirmed_not_created";
            change.action=kind==="image"?"repair_image":"repair_video";
            change.feedback=change.feedback??change.reason;
        }
        if (change.action==="repair_image" || change.action==="repair_video") {
            const dir=path.join(project.projectDir,"runs",runId);
            if (finishedFailedSceneCandidate(run)) {
                // Historical candidate remains on disk; this explicit command starts a clean,
                // separately charged attempt from the still-live approved media.
                run.manualSceneRepair=undefined;
                run.pendingKeyframes=undefined;
                run.videoRepair=undefined;
            }
            if (run.mode!=="auto" || run.manualSceneRepair || run.pendingKeyframes || run.keyframeWork || run.videoRepair) {
                throw Error("Đang có bản thử cần duyệt hoặc chưa hoàn tất. Tiếp tục bản đó trước khi tạo bản mới.");
            }
            const frozen=path.join(dir,".snapshot","workflow.json");
            const wf=existsSync(frozen)?workflowSchema.parse(JSON.parse(await readFile(frozen,"utf8"))):project.workflow;
            const kind=change.action==="repair_image"?"image":"video";
            const mediaIdx=wf.steps.findIndex(st=>st.id===(kind==="image"?"step_keyframes":"step_produce"));
            const media=wf.steps[mediaIdx], gate=wf.steps[mediaIdx+1];
            if (mediaIdx<0 || gate?.type!=="gate" || gate.targetStepId!==media.id || !media.scriptPath ||
                !run.steps.slice(0,mediaIdx).every(st=>st.status==="completed")) throw Error("Bước sửa riêng chưa có đủ đầu vào đã duyệt.");
            const bp=JSON.parse(await readFile(path.join(dir,"01_blueprint","episode_blueprint.json"),"utf8"));
            const ids:string[]=z.array(z.string().regex(/^[A-Za-z0-9_-]+$/)).parse(bp.shots.map((shot:{id:string})=>shot.id));
            if (!ids.includes(change.scene)) throw Error("SCENE_NOT_FOUND");
            if(!authorizedRegeneration && run.sceneSkips?.some(item=>item.scene===change.scene&&item.media===kind))
                throw Error("Cảnh này đã bỏ qua. Không chạy lại bằng lối sửa cũ.");

            if (!authorizedRegeneration && (await readSceneRecoveries(dir,run,ids)).some(row=>row.scene===change.scene && row.stage===(kind==="image"?1:2))) {
                throw Error("Chưa xác minh được kết quả yêu cầu gốc. Kiểm tra lại thay vì gửi mới.");
            }
            const confirmedMissingImage=kind==="image" && authorizedRegeneration && confirmedAbsent &&
                !existsSync(path.join(dir,"02_keyframes","kf_"+change.scene+".jpg")) &&
                await verifiedImageNeighbors(dir,ids,change.scene);
            if (kind==="image" && !confirmedMissingImage && (!existsSync(path.join(dir,"02_keyframes","Check_KFs.jpg")) ||
                ids.some(id=>!existsSync(path.join(dir,"02_keyframes","kf_"+id+".jpg"))))) {
                throw Error("Cần đủ bộ ảnh đã xác minh để giữ nguyên các cảnh không được chọn.");
            }
            if (kind==="video") {
                const reports=path.join(dir,"04_qc_reports");
                const gateOne=JSON.parse(await readFile(path.join(reports,"gate1_score.json"),"utf8"));
                const records=JSON.parse(await readFile(path.join(reports,"scene_qc.json"),"utf8"));
                if (gateOne.verdict!=="PASS" || gateOne.score<95 || gateOne.machineFail ||
                    !Array.isArray(gateOne.hard_fails) || gateOne.hard_fails.length) throw Error("Gate 1 chưa đạt.");
                for(const id of ids) {
                    const record=records.scenes.find((row:{id:string})=>row.id===id);
                    const hash=await mediaDigest(path.join(dir,"02_keyframes","kf_"+id+".jpg"));
                    if(record?.status!=="locked" || record.imageSha256!==hash) throw Error("Ảnh nguồn chưa khóa: "+id);
                }
                const stage=await stageVideoRepair(dir,dir,[change.scene],ids,authorizedRegeneration?new Set([change.scene]):undefined);
                run.videoRepair={stage,step:media.id,targets:[change.scene],ready:false,feedback:change.feedback,
                    notesByScene:change.feedback ? {[change.scene]:change.feedback}:undefined};
                const attempts=run.videoAttempts??={};
                attempts[change.scene]=(attempts[change.scene]??0)+1;
            }
            if(authorizedRegeneration && regenerationLineage) {
                run.sceneRegenerationClaims=[...(run.sceneRegenerationClaims??[]),{
                    lineage:regenerationLineage,scene:change.scene,media:kind,commandId:change.commandId,
                }];
                run.sceneSkips=run.sceneSkips?.filter(row=>row.scene!==change.scene||row.media!==kind);
                run.sceneRecovery=run.sceneRecovery?.filter(row=>row.scene!==change.scene||row.stage!==(kind==="image"?1:2));
            }
            run.manualSceneRepair={kind,id:change.scene,mediaStep:media.id,gateStep:gate.id,feedback:change.feedback??"",confirmedMissingImage};
            run.sceneCommands=[...(run.sceneCommands??[]),change.commandId];
            run.status="paused";
            run.currentStepId=media.id;
            await saveRunState(project.projectDir,run);
            if(operatorIdentity) {
                await mkdir(operatorDir,{recursive:true});
                await saveJson(commandFile,{...operatorIdentity,outcome:"admitted"});
            }
            return await restartStep(storage,projectId,runId,media.id,{downstream:false});
        }
        const idx=run.steps.findIndex(s=>s.stepId==="step_produce");
        if(idx<0 || !run.steps.slice(0,idx).every(s=>s.status==="completed"))throw new Error("UPSTREAM_NOT_APPROVED");
        const dir=path.join(project.projectDir,"runs",runId);
        if (change.action === "retake" && run.mode === "auto") {
            const reports = path.join(dir,"04_qc_reports");
            const gate = await readFile(path.join(reports,"gate1_score.json"),"utf8").then(raw=>JSON.parse(raw)).catch(()=>null);
            const reviewed = await readFile(path.join(reports,"scene_qc.json"),"utf8").then(raw=>JSON.parse(raw)).catch(()=>null);
            const scene = reviewed?.scenes?.find((item:{id:string})=>item.id === change.scene);
            const frame = path.join(dir,"02_keyframes","kf_"+change.scene+".jpg");
            const hash = await readFile(frame).then(bytes=>createHash("sha256").update(bytes).digest("hex")).catch(()=>"");
            if (gate?.verdict !== "PASS" || gate.machineFail || gate.hard_fails?.length ||
                scene?.status !== "locked" || !hash || hash !== scene.imageSha256) {
                throw Error("Ảnh nguồn chưa có duyệt Gate 1 khớp với phiên bản hiện tại. Chấm lại Gate 1 trước khi quay lại cảnh.");
            }
        }
        if(run.sceneSkips?.some(row=>row.scene===change.scene&&row.media==="video")) throw Error("Clip này đã bỏ qua.");
        if((await readSceneRecoveries(dir,run,[change.scene])).some(row=>row.stage===2)) {
            throw Error("Chưa xác minh yêu cầu video gốc; không thay đổi bản video hoặc gửi lại.");
        }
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
    options?: { restoreDecision?: {decision:"approve"|"reject";feedback?:string}; downstream?: boolean; feedback?: string; editedContent?: string; skipCurrent?: boolean; shotPrompts?: Record<string,string> },
) {
    const key = makeRunKey(projectId, runId);
    if (activeRuns.has(key)) throw new Error("Run đang chạy; hãy hủy hoặc chờ hoàn tất trước khi chạy lại bước.");
    const detail = await getSwarmProjectDetail(storage, projectId);
    const run = await getSwarmRun(storage, projectId, runId);
    if(run.routerWait)
        throw Error("Hãy hủy lượt chờ Router trước khi sửa đầu vào hoặc chọn bước khác.");
    const frozen=path.join(projectDir(storage,projectId),"runs",runId,".snapshot","workflow.json");
    if (existsSync(frozen)) detail.workflow=workflowSchema.parse(JSON.parse(await readFile(frozen,"utf8")));
    await requireWorkflowRight(detail.workflow,storage.directory);
    const startIdx = detail.workflow.steps.findIndex((s) => s.id === stepId);
    if (run.manualSceneRepair && stepId!==run.manualSceneRepair.mediaStep && stepId!==run.manualSceneRepair.gateStep) {
        throw Error("Hãy tiếp tục đúng bước sửa một cảnh đang chờ.");
    }
    if (startIdx < 0) throw new Error(`Không tìm thấy bước '${stepId}'.`);

    if (options?.restoreDecision && (run.status!=="waiting_gate" || run.currentStepId!==stepId)) throw new Error("Gate đã đổi");
    const downstream = options?.downstream ?? true;
    const pDir = projectDir(storage, projectId);
    const stepDef = detail.workflow.steps[startIdx];
    if (options?.shotPrompts && (stepDef.type !== "media" || !stepDef.scriptPath || options.editedContent !== undefined ||
        !Object.keys(options.shotPrompts).length || run.steps.some(s=>s.type==="script" && s.status!=="pending"))) {
        throw Error("Chỉ sửa riêng ảnh trước khi bắt đầu quay video.");
    }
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
    void executeRunLoop(storage, projectId, run, detail.workflow, loopStartIdx, !downstream, feedbackMap,options?.restoreDecision,options?.shotPrompts);
    return { ok: true, runId, stepId, downstream };
}

const routerWaitWorkers=new WeakSet<FsStorage>();
export async function resumeRouterWaitingRuns(storage:FsStorage) {
    if(existsSync(path.join(storage.directory,"swarms",".pause")))return;
    const {projects}=await listSwarmProjects(storage);
    const pending:{projectId:string;runId:string;wait:RouterWait}[]=[];
    const now=Date.now();
    for(const project of projects){
        const pDir=projectDir(storage,project.id);
        const entries=await readdir(path.join(pDir,"runs"),{withFileTypes:true}).catch(()=>[]);
        for(const entry of entries){
            if(!entry.isDirectory()||!isSafeId(entry.name))continue;
            const run=await getSwarmRun(storage,project.id,entry.name).catch(()=>undefined);
            const wait=run?.routerWait;
            if(!run||run.status!=="paused"||!wait||wait.version!==1||wait.pollAt>now||wait.stepId!==run.currentStepId)continue;
            pending.push({projectId:project.id,runId:run.runId,wait});
        }
    }
    let launched=0;
    for(const {projectId,runId,wait} of pending.sort((left,right)=>left.wait.pollAt-right.wait.pollAt)){
        if(launched>=3)break;
        const key=makeRunKey(projectId,runId);
        if(activeRuns.has(key)||restarting.has(key)||controlLocks.has(key))continue;
        const frozen=path.join(projectDir(storage,projectId),"runs",runId,".snapshot","workflow.json");
        const workflow=await readFile(frozen,"utf8").then(raw=>workflowSchema.parse(JSON.parse(raw))).catch(()=>undefined);
        if(!workflow)continue;
        const index=workflow.steps.findIndex(step=>step.id===wait.stepId);
        if(index<0)continue;
        try{await requireWorkflowRight(workflow,storage.directory);}catch{continue;}
        const current=await getSwarmRun(storage,projectId,runId).catch(()=>undefined);
        if(!current||current.status!=="paused"||current.routerWait?.ticket!==wait.ticket
          ||activeRuns.has(key)||restarting.has(key)||controlLocks.has(key))continue;
        launched++;
        activeRuns.set(key,{controller:new AbortController(),listeners:new Set(),gateResolvers:new Map()});
        void executeRunLoop(storage,projectId,current,workflow,index,wait.onlySingleStep,new Map(wait.feedback),
            wait.restored,wait.shotPrompts,wait);
    }
}
function startRouterWaitWorker(storage:FsStorage){
    if(routerWaitWorkers.has(storage))return;
    routerWaitWorkers.add(storage);
    let busy=false;
    setInterval(()=>{
        if(busy)return;
        busy=true;
        void resumeRouterWaitingRuns(storage).catch(()=>{}).finally(()=>{busy=false;});
    },10000).unref();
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
                delete run.routerWait;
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
    if(storage)startRouterWaitWorker(storage);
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

    app.route("/api/swarm/projects/:projectId/v52-audio").all(async (req,res) => {
        const st=requireStorage(res);
        if(!st)return;
        if(req.method!=="GET" && req.method!=="POST")return void res.sendStatus(405);
        try{
            const dir=projectDir(st,req.params.projectId);
            if(JSON.parse(await readFile(path.join(dir,"workflow.json"),"utf8")).id!=="nam-drama-muse-v52")
                throw Error("Hồ sơ này chỉ dùng cho V52.");
            res.json(await v52Audio(dir,req.method==="POST"?(req.body??{}):undefined));
        }catch(error){
            res.status(400).json({ok:false,error:{code:"V52_AUDIO",message:error instanceof Error?
                (error instanceof z.ZodError?"Sai dữ liệu âm thanh, chế độ hoặc vị trí bị trùng.":error.message):"Không lưu được."}});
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
            if(/^v52-audio\.json$/i.test(cleanName))throw Error("Dùng trình chỉnh hồ sơ V52.");
            if(/^mix_[a-f0-9]{64}\.(wav|mp4)$/i.test(cleanName))
                await saveMixSource(path.dirname(target),cleanName.toLowerCase(),Buffer.from(b64,"base64"));
            else await writeFile(target, Buffer.from(b64, "base64"));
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
                shotPrompts: z.record(z.string().regex(/^[A-Za-z0-9_-]+$/),z.string().trim().min(1).max(8000)).optional(),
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
    app.post("/api/swarm/projects/:projectId/runs/:runId/cancel", async (req, res) => {
        const result=cancelSwarmRun(req.params.projectId,req.params.runId);
        if(result.cancelled||!storage){res.json(result);return;}
        const run=await getSwarmRun(storage,req.params.projectId,req.params.runId).catch(()=>undefined);
        if(!run?.routerWait||run.status!=="paused"){res.json(result);return;}
        try{
            await controlProduction(storage,{projectId:req.params.projectId,runId:run.runId,
                revision:run.revision??0,commandId:randomUUID(),action:"cancel"});
            res.json({...result,cancelled:true});
        }catch{res.status(409).json({error:"RUN_CHANGED"});}
    });
}
