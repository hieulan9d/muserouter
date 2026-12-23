import { execFile, spawn } from "node:child_process";
import { createHash, randomUUID } from "node:crypto";
import { existsSync } from "node:fs";
import { cp, mkdir, readdir, readFile, rename, rm, stat, writeFile } from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import type { Express } from "express";
import { z } from "zod";
import type { FsStorage } from "../storage/fs-storage.js";
import { resolveFfmpegPath } from "./movie-render.js";

const HERE = path.dirname(fileURLToPath(import.meta.url));

// ---- Workflow & Catalog Schemas ----

export const workflowPricingSchema = z.object({
    type: z.enum(["free", "paid"]).default("free"),
    priceVnd: z.number().nonnegative().optional(),
    buyUrl: z.string().optional(),
});

const packPath = z.string().min(1).refine(value =>
    !/^[\\/]|[:\x00]/.test(value) && !value.split(/[\\/]/).some(part => !part || part === "." || part === ".."),
    "Đường dẫn phải nằm trong Skill");
const profileSchema = z.object({
    displayName:z.string().trim().min(1).max(80).optional(),
    personality:z.array(z.string().max(160)).max(20).optional(),
    specialties:z.array(z.string().max(160)).max(30).optional(),
    workingStyle:z.string().max(1200).optional(),
    reportsTo:z.string().optional(),
    memory:z.object({scope:z.enum(["project","series","episode","private"]),sharedWith:z.array(z.string()).optional()}).optional(),
    avatar:z.object({model:z.string(),outfit:z.string(),accessory:z.string(),workstation:z.string(),animation:z.string()}).partial().optional(),
});
export const workflowAgentSchema = z.object({
    id: z.string().regex(/^[\p{L}\p{N}_-]+$/u),
    name: z.string().min(1),
    role: z.string().optional().default(""),
    folder: packPath,
    profile: profileSchema.optional(),
    defaultModel: z.string().optional().default("muse-chat"),
    temperature: z.number().min(0).max(2).optional().default(0.7),
});

export const workflowStepSchema = z.object({
    id: z.string().regex(/^[\p{L}\p{N}_-]+$/u),
    name: z.string().optional(),
    type: z.enum(["agent", "media", "script", "gate"]),
    agentId: z.string().min(1),
    outputFile: z.string().optional(),
    outputFormat: z.enum(["json", "markdown", "text"]).optional(),
    mediaKind: z.enum(["image", "video"]).optional(),
    aspectRatio: z.enum(["9:16", "16:9", "1:1"]).optional(),
    size: z.string().optional(),
    sourceStepId: z.string().optional(),
    targetStepId: z.string().optional(),
    retryStepId: z.string().optional(),
    maxRetries: z.number().int().min(0).max(5).optional().default(2),
    pauseInGatedMode: z.boolean().optional().default(true),
    maxDuration: z.number().int().min(1).max(10).optional().default(8),
    concurrency: z.number().int().min(1).max(10).optional().default(5),
    postEngine: z.enum(["ffmpeg", "hyperframes"]).optional().default("ffmpeg"),
    allowHyperframes: z.boolean().optional().default(true),
    syncToCanvas: z.boolean().optional().default(false),
    promptTemplate: z.string().optional(),
    scriptPath: z.string().optional(),
    scriptArgs: z.array(z.string()).optional(),
    scriptStages: z.array(z.array(z.string())).optional(),
    refineWithAgent: z.boolean().optional(),
    description: z.string().optional(),
}).passthrough();

export const workflowSchema = z.object({
    schemaVersion: z.number().int().default(1),
    id: z.string().min(1),
    name: z.string().min(1),
    version: z.string().default("1.0.0"),
    category: z.string().default("general"),
    description: z.string().optional().default(""),
    icon: z.string().optional().default("🎬"),
    pricing: workflowPricingSchema.optional().default({ type: "free" }),
    tags: z.array(z.string()).optional().default([]),
    agents: z.array(workflowAgentSchema).min(1),
    steps: z.array(workflowStepSchema).min(1),
}).passthrough().superRefine((wf, ctx) => {
    const fail = (message:string) => ctx.addIssue({code:"custom",message});
    const team = new Map(wf.agents.map(a => [a.id,a]));
    if (team.size !== wf.agents.length) fail("Trùng ID nhân viên");
    const ids = new Set(wf.steps.map(s=>s.id));
    if (ids.size !== wf.steps.length) fail("Trùng ID bước");
    for (const step of wf.steps) {
        if (!team.has(step.agentId)) fail("Thiếu nhân viên " + step.agentId);
        for (const ref of [step.targetStepId,step.retryStepId,step.sourceStepId]) if (ref && !ids.has(ref)) fail("Thiếu bước " + ref);
        for (const file of [step.scriptPath,step.outputFile]) if (file && !packPath.safeParse(file).success) fail("Đường dẫn không hợp lệ " + file);
    }
    for (const agent of wf.agents) {
        const seen = new Set<string>();
        let next: string | undefined = agent.id;
        while(next) {
            if (!team.has(next) || seen.has(next)) { fail("Sai cấp trên hoặc vòng lặp tại " + next); break; }
            seen.add(next);
            next = team.get(next)?.profile?.reportsTo;
        }
        for (const id of agent.profile?.memory?.sharedWith ?? []) if (!team.has(id)) fail("Không thể chia sẻ với " + id);
    }
});

export type SwarmWorkflow = z.infer<typeof workflowSchema>;
export type SwarmWorkflowAgent = z.infer<typeof workflowAgentSchema>;
export type SwarmWorkflowStep = z.infer<typeof workflowStepSchema>;

export type PackValidationResult = {
    valid: boolean;
    errors: string[];
    warnings: string[];
    agentCount: number;
    stepCount: number;
};

export type CatalogSource =
    | { type: "local"; path: string }
    | { type: "github"; url: string }
    | { type: "zip"; url: string };

export type CatalogEntry = {
    id: string;
    name: string;
    version: string;
    category: string;
    description: string;
    icon?: string;
    pricing: { type: "free" | "paid"; priceVnd?: number; buyUrl?: string };
    tags: string[];
    agentCount?: number;
    comingSoon?: boolean;
    source?: CatalogSource;
};

type LicenseRecord = {
    packId: string;
    receipt: string;
    expiresAt: string | null;
    activatedAt: string;
    machineFingerprint: string;
};

export type SwarmStoreConfig = {
    catalogUrl: string;
};

export type RemoteCatalogStatus = {
    configured: boolean;
    url: string;
    ok: boolean;
    error?: string;
    fetchedAt?: string;
    remoteCount?: number;
};

type RemoteCatalogCache = {
    url: string;
    fetchedAtMs: number;
    fetchedAtIso: string;
    ok: boolean;
    error?: string;
    entries: CatalogEntry[];
};

const REMOTE_CATALOG_TTL_MS = 60_000;
let remoteCatalogCache: RemoteCatalogCache | null = null;

// ---- Path & Tool Helpers ----

export function resolveSwarmTemplatesDir(storageDirectory?: string): string {
    const envDir = process.env.MUSE_SWARM_TEMPLATES_DIR?.trim();
    if (envDir) return path.resolve(envDir);
    if (storageDirectory) {
        return path.resolve(storageDirectory, "..", "swarm_templates");
    }
    return path.resolve(HERE, "../../../../../swarm_templates");
}

export function resolveSwarmProjectsDir(storageDirectory: string): string {
    return path.resolve(storageDirectory, "swarms");
}

export function resolvePythonBin(storageDirectory?: string): string {
    const envPy = process.env.MUSE_PYTHON_PATH?.trim();
    if (envPy && existsSync(envPy)) return envPy;
    const candidates: string[] = [];
    if (storageDirectory) {
        candidates.push(path.resolve(storageDirectory, "..", "..", ".venv", "Scripts", "python.exe"));
        candidates.push(path.resolve(storageDirectory, "..", ".venv", "Scripts", "python.exe"));
    }
    candidates.push(path.resolve(HERE, "../../../../../../.venv/Scripts/python.exe"));
    candidates.push(path.resolve(process.cwd(), ".venv", "Scripts", "python.exe"));
    for (const c of candidates) {
        if (existsSync(c)) return c;
    }
    return "python";
}

function isSafePackId(id: string): boolean {
    return /^[a-zA-Z0-9_-]{1,100}$/.test(id);
}

function slugifyPackId(raw: string): string {
    const clean = raw
        .normalize("NFD")
        .replace(/[\u0300-\u036f]/g, "")
        .toLowerCase()
        .replace(/[^a-z0-9_-]+/g, "-")
        .replace(/^-+|-+$/g, "");
    return clean.slice(0, 64) || `skill-${randomUUID().slice(0, 6)}`;
}

function machineFingerprint(): string {
    return createHash("sha256")
        .update(`${os.hostname()}|${process.platform}|${os.arch()}`)
        .digest("hex")
        .slice(0, 24);
}

function runPythonScript(pythonBin: string, code: string, args: string[]): Promise<{ stdout: string; stderr: string }> {
    return new Promise((resolve, reject) => {
        execFile(
            pythonBin,
            ["-c", code, ...args],
            { timeout: 120_000, maxBuffer: 20 * 1024 * 1024, windowsHide: true },
            (err, stdout, stderr) => {
                if (err) {
                    return reject(new Error(String(stderr || stdout || err.message).trim()));
                }
                resolve({ stdout: String(stdout ?? ""), stderr: String(stderr ?? "") });
            },
        );
    });
}

async function zipDirectory(srcDir: string, outZipPath: string, storageDir?: string): Promise<void> {
    await mkdir(path.dirname(outZipPath), { recursive: true });
    const py = resolvePythonBin(storageDir);
    const script = [
        "import os, sys, zipfile",
        "src, dst = sys.argv[1], sys.argv[2]",
        "with zipfile.ZipFile(dst, 'w', zipfile.ZIP_DEFLATED) as zf:",
        "    for root, dirs, files in os.walk(src):",
        "        dirs[:] = [d for d in dirs if d not in ('.git', '__pycache__', 'node_modules', '_exports')]",
        "        for f in files:",
        "            full = os.path.join(root, f)",
        "            rel = os.path.relpath(full, src)",
        "            zf.write(full, rel)",
    ].join("\n");
    await runPythonScript(py, script, [srcDir, outZipPath]);
}

async function unzipFile(zipPath: string, destDir: string, storageDir?: string, subpath?: string): Promise<void> {
    await mkdir(destDir, { recursive: true });
    const py = resolvePythonBin(storageDir);
    const script = [
        "import os, sys, zipfile",
        "zpath, dest = sys.argv[1], sys.argv[2]",
        "sub = sys.argv[3].strip('/') if len(sys.argv) > 3 else ''",
        "with zipfile.ZipFile(zpath, 'r') as zf:",
        "    names = [n for n in zf.namelist() if not n.endswith('/')]",
        "    top_dirs = {n.split('/')[0] for n in names if '/' in n}",
        "    strip_top = next(iter(top_dirs)) + '/' if len(top_dirs) == 1 and all('/' in n for n in names) else ''",
        "    for info in zf.infolist():",
        "        if info.is_dir(): continue",
        "        rel = info.filename",
        "        if strip_top and rel.startswith(strip_top): rel = rel[len(strip_top):]",
        "        if sub:",
        "            prefix = sub + '/'",
        "            if not rel.startswith(prefix): continue",
        "            rel = rel[len(prefix):]",
        "        if not rel or '..' in rel.split('/') or rel.startswith('/'): continue",
        "        out = os.path.abspath(os.path.join(dest, rel))",
        "        if not out.startswith(os.path.abspath(dest) + os.sep): continue",
        "        os.makedirs(os.path.dirname(out), exist_ok=True)",
        "        with zf.open(info) as src, open(out, 'wb') as dst_f:",
        "            dst_f.write(src.read())",
    ].join("\n");
    await runPythonScript(py, script, [zipPath, destDir, subpath ?? ""]);
}

function openFolderInOs(dirPath: string): void {
    const command = process.platform === "darwin" ? "open" : process.platform === "win32" ? "explorer.exe" : "xdg-open";
    spawn(command, [dirPath], { detached: true, stdio: "ignore" }).unref();
}

// ---- License Store ----

async function loadLicenses(templatesDir: string): Promise<Record<string, LicenseRecord>> {
    const file = path.join(templatesDir, ".skill-receipts.json");
    const raw = await readFile(file, "utf8").catch(() => null);
    if (!raw) return {};
    try {
        const parsed = JSON.parse(raw) as Record<string, LicenseRecord>;
        return parsed && typeof parsed === "object" ? parsed : {};
    } catch {
        return {};
    }
}

async function saveLicenses(templatesDir: string, records: Record<string, LicenseRecord>): Promise<void> {
    await mkdir(templatesDir, { recursive: true });
    await writeFile(path.join(templatesDir, ".skill-receipts.json"), JSON.stringify(records, null, 2), { mode: 0o600 });
}

// ---- Online Store Config & Remote Catalog ----

const MARKET_API = "https://htmediakey.click/api/skills";
export const DEFAULT_CATALOG_URL = MARKET_API + "/catalog";

export async function getSwarmStoreConfig(storageDir?: string): Promise<SwarmStoreConfig> {
    const templatesDir = resolveSwarmTemplatesDir(storageDir);
    const file = path.join(templatesDir, "store_config.json");
    const raw = await readFile(file, "utf8").catch(() => null);
    if (!raw) return { catalogUrl: DEFAULT_CATALOG_URL };
    try {
        const parsed = JSON.parse(raw) as { catalogUrl?: string };
        if (typeof parsed.catalogUrl === "string") {
            const catalogUrl = parsed.catalogUrl.trim();
            return { catalogUrl: catalogUrl === "https://raw.githubusercontent.com/huusei1234-droid/kho-skill-video/main/catalog.json" ? DEFAULT_CATALOG_URL : catalogUrl };
        }
        return { catalogUrl: DEFAULT_CATALOG_URL };
    } catch {
        return { catalogUrl: DEFAULT_CATALOG_URL };
    }
}

export async function updateSwarmStoreConfig(catalogUrl: string, storageDir?: string): Promise<SwarmStoreConfig> {
    const clean = catalogUrl.trim();
    if (clean && !/^https?:\/\/.+/i.test(clean)) {
        throw new Error("URL Chợ online phải bắt đầu bằng http:// hoặc https:// (hoặc để trống để dùng Chợ cục bộ).");
    }
    const templatesDir = resolveSwarmTemplatesDir(storageDir);
    await mkdir(templatesDir, { recursive: true });
    const cfg: SwarmStoreConfig = { catalogUrl: clean };
    await writeFile(path.join(templatesDir, "store_config.json"), JSON.stringify(cfg, null, 2), "utf8");
    remoteCatalogCache = null;
    return cfg;
}

async function fetchRemoteCatalogEntries(url: string, refresh: boolean): Promise<{ entries: CatalogEntry[]; status: RemoteCatalogStatus }> {
    if (!url) {
        return { entries: [], status: { configured: false, url: "", ok: true } };
    }
    const now = Date.now();
    if (!refresh && remoteCatalogCache && remoteCatalogCache.url === url && now - remoteCatalogCache.fetchedAtMs < REMOTE_CATALOG_TTL_MS) {
        return {
            entries: remoteCatalogCache.entries,
            status: {
                configured: true,
                url,
                ok: remoteCatalogCache.ok,
                error: remoteCatalogCache.error,
                fetchedAt: remoteCatalogCache.fetchedAtIso,
                remoteCount: remoteCatalogCache.entries.length,
            },
        };
    }

    const fetchedAtIso = new Date().toISOString();
    try {
        const resp = await fetch(url, {
            headers: { "User-Agent": "MuseStudio/1.0", Accept: "application/json" },
            signal: AbortSignal.timeout(10_000),
        });
        if (!resp.ok) {
            throw new Error(`HTTP ${resp.status} ${resp.statusText}`);
        }
        const raw = (await resp.json()) as { packs?: CatalogEntry[]; skills?: CatalogEntry[] } | CatalogEntry[];
        const entries = Array.isArray(raw)
            ? raw
            : Array.isArray(raw?.packs)
                ? raw.packs
                : Array.isArray(raw?.skills)
                    ? raw.skills
                    : [];
        remoteCatalogCache = { url, fetchedAtMs: now, fetchedAtIso, ok: true, entries };
        return {
            entries,
            status: { configured: true, url, ok: true, fetchedAt: fetchedAtIso, remoteCount: entries.length },
        };
    } catch (err) {
        const msg = err instanceof Error ? err.message : String(err);
        remoteCatalogCache = { url, fetchedAtMs: now, fetchedAtIso, ok: false, error: msg, entries: [] };
        return {
            entries: [],
            status: { configured: true, url, ok: false, error: msg, fetchedAt: fetchedAtIso, remoteCount: 0 },
        };
    }
}

// ---- Auto-Detect & Validation ----

export async function validateSkillPack(packDir: string, storageDir?: string): Promise<PackValidationResult> {
    const errors: string[] = [];
    const warnings: string[] = [];
    const wfPath = path.join(packDir, "workflow.json");
    if (!existsSync(wfPath)) {
        return { valid: false, errors: ["Thiếu tệp workflow.json"], warnings, agentCount: 0, stepCount: 0 };
    }
    let wf: SwarmWorkflow;
    try {
        const raw = JSON.parse(await readFile(wfPath, "utf8"));
        wf = workflowSchema.parse(raw);
    } catch (err) {
        return {
            valid: false,
            errors: [`workflow.json không hợp lệ: ${err instanceof Error ? err.message : String(err)}`],
            warnings,
            agentCount: 0,
            stepCount: 0,
        };
    }

    for (const entry of await readdir(packDir,{recursive:true,withFileTypes:true})) {
        if (entry.isSymbolicLink()) errors.push("Liên kết không hợp lệ trong Skill: "+entry.name);
    }
    for (const agent of wf.agents) {
        const agentDir = path.resolve(packDir, agent.folder);
        if (!agent.profile?.avatar?.model?.match(/^builtin:chibi-\d+$/) || !agent.profile.avatar.outfit)
            warnings.push(agent.id + ": dùng ngoại hình mặc định khi thiếu mẫu hoặc trang phục.");
        if (!existsSync(agentDir) || !(await stat(agentDir)).isDirectory()) {
            errors.push(`Thiếu thư mục agent '${agent.id}': ${agent.folder}`);
            continue;
        }
        const hasDoc = existsSync(path.join(agentDir, "AGENT.md")) || existsSync(path.join(agentDir, "SKILL.md"));
        if (!hasDoc) {
            warnings.push(`Agent '${agent.id}' chưa có AGENT.md hoặc SKILL.md trong ${agent.folder}`);
        }
    }

    const agentIds = new Set(wf.agents.map((a) => a.id));
    for (const step of wf.steps) {
        if (step.scriptPath && !existsSync(path.join(packDir,step.scriptPath))) errors.push("Thiếu script " + step.scriptPath);
        if (!agentIds.has(step.agentId)) {
            errors.push(`Bước '${step.id}' tham chiếu agentId '${step.agentId}' không tồn tại.`);
        }
    }

    const ffmpeg = resolveFfmpegPath(storageDir);
    if (ffmpeg === "ffmpeg") {
        warnings.push("Chưa thấy bin/ffmpeg.exe cục bộ; sẽ dùng ffmpeg trên PATH.");
    }
    const py = resolvePythonBin(storageDir);
    if (py === "python") {
        warnings.push("Chưa thấy .venv/Scripts/python.exe cục bộ; sẽ dùng python trên PATH.");
    }

    return {
        valid: errors.length === 0,
        errors,
        warnings,
        agentCount: wf.agents.length,
        stepCount: wf.steps.length,
    };
}

export async function autoGenerateWorkflow(packDir: string, packId?: string): Promise<SwarmWorkflow> {
    const id = slugifyPackId(packId || path.basename(packDir));
    const agents: SwarmWorkflowAgent[] = [];

    const scanRoots = [
        path.join(packDir, "01_Skills_Theo_Vai_Tro"),
        path.join(packDir, "agents"),
        path.join(packDir, "01_Skills_Va_Dac_Vu"),
        packDir,
    ];

    for (const root of scanRoots) {
        if (!existsSync(root)) continue;
        const entries = await readdir(root, { withFileTypes: true }).catch(() => []);
        entries.sort((a, b) => a.name.localeCompare(b.name));
        for (const entry of entries) {
            if (!entry.isDirectory() || entry.name.startsWith(".")) continue;
            const full = path.join(root, entry.name);
            const hasAgentMd = existsSync(path.join(full, "AGENT.md"));
            const hasSkillMd = existsSync(path.join(full, "SKILL.md"));
            if (!hasAgentMd && !hasSkillMd) continue;
            const relFolder = path.relative(packDir, full).replace(/\\/g, "/");
            const cleanId = slugifyPackId(entry.name.replace(/^\d+[_-]?/, "")).replace(/-/g, "_");
            if (agents.some((a) => a.id === cleanId)) continue;
            const title = entry.name.replace(/^\d+[_-]?/, "").replace(/[_-]+/g, " ").trim() || cleanId;
            agents.push({
                id: cleanId,
                name: title.charAt(0).toUpperCase() + title.slice(1),
                role: title,
                folder: relFolder,
                defaultModel: "muse-chat",
                temperature: 0.7,
            });
        }
        if (agents.length > 0) break;
    }

    if (agents.length === 0) {
        const fallbackDir = path.join(packDir, "agents", "01_creator");
        await mkdir(fallbackDir, { recursive: true });
        if (!existsSync(path.join(fallbackDir, "AGENT.md"))) {
            await writeFile(
                path.join(fallbackDir, "AGENT.md"),
                `# Creator Agent\n\nLập kịch bản chi tiết JSON cho các cảnh quay từ yêu cầu người dùng.\n`,
                "utf8",
            );
        }
        agents.push({
            id: "creator",
            name: "Creator Agent",
            role: "Kịch bản & Điều phối",
            folder: "agents/01_creator",
            defaultModel: "muse-chat",
            temperature: 0.7,
        });
    }

    const firstAgent = agents[0].id;
    const secondAgent = agents[1]?.id ?? firstAgent;
    const lastAgent = agents[agents.length - 1].id;

    const steps: SwarmWorkflowStep[] = [
        {
            id: "step_blueprint",
            name: "Lập kịch bản & phân cảnh",
            type: "agent",
            agentId: firstAgent,
            outputFile: "blueprint.json",
            outputFormat: "json",
            maxRetries: 2,
            pauseInGatedMode: true,
            maxDuration: 8,
            concurrency: 3,
            postEngine: "ffmpeg",
            allowHyperframes: true,
            syncToCanvas: false,
        },
        {
            id: "step_keyframes",
            name: "Tạo ảnh Keyframe",
            type: "media",
            agentId: secondAgent,
            mediaKind: "image",
            aspectRatio: "9:16",
            size: "1152x2016",
            sourceStepId: "step_blueprint",
            maxRetries: 2,
            pauseInGatedMode: true,
            maxDuration: 8,
            concurrency: 3,
            postEngine: "ffmpeg",
            allowHyperframes: true,
            syncToCanvas: false,
        },
        {
            id: "step_produce",
            name: "Tạo Video & Hậu kỳ",
            type: "script",
            agentId: lastAgent,
            mediaKind: "video",
            aspectRatio: "9:16",
            maxDuration: 8,
            concurrency: 5,
            postEngine: "ffmpeg",
            allowHyperframes: true,
            maxRetries: 2,
            pauseInGatedMode: true,
            syncToCanvas: false,
        },
    ];

    const wf: SwarmWorkflow = {
        schemaVersion: 1,
        id,
        name: id.replace(/[-_]+/g, " "),
        version: "1.0.0",
        category: "custom",
        description: `Skill Pack tự động nhận diện (${agents.length} Agent).`,
        icon: "🎬",
        pricing: { type: "free" },
        tags: ["auto-imported", `${agents.length}-agent`],
        agents,
        steps,
    };
    await writeFile(path.join(packDir, "workflow.json"), JSON.stringify(wf, null, 2), "utf8");
    return wf;
}

async function readWorkflowIfExists(packDir: string): Promise<SwarmWorkflow | null> {
    const wfPath = path.join(packDir, "workflow.json");
    if (!existsSync(wfPath)) return null;
    try {
        return workflowSchema.parse(JSON.parse(await readFile(wfPath, "utf8")));
    } catch {
        return null;
    }
}

// ---- Store Operations ----

export async function listSwarmCatalog(storageDir?: string, refresh = false) {
    const templatesDir = resolveSwarmTemplatesDir(storageDir);
    const catalogPath = path.join(templatesDir, "catalog.json");
    const licenses = await loadLicenses(templatesDir);
    const storeConfig = await getSwarmStoreConfig(storageDir);
    const { entries: remoteEntries, status: remoteStatus } = await fetchRemoteCatalogEntries(storeConfig.catalogUrl, refresh);

    let localEntries: CatalogEntry[] = [];
    if (existsSync(catalogPath)) {
        try {
            const raw = JSON.parse(await readFile(catalogPath, "utf8")) as { packs?: CatalogEntry[]; skills?: CatalogEntry[] } | CatalogEntry[];
            if (Array.isArray(raw)) localEntries = raw;
            else if (Array.isArray(raw.packs)) localEntries = raw.packs;
            else if (Array.isArray(raw.skills)) localEntries = raw.skills;
        } catch {
            localEntries = [];
        }
    }

    // Merge local catalog entries + remote catalog entries (remote wins on matching id)
    const mergedCatalog = new Map<string, CatalogEntry>();
    for (const entry of localEntries) {
        if (entry?.id && isSafePackId(entry.id)) mergedCatalog.set(entry.id, entry);
    }
    for (const entry of remoteEntries) {
        if (entry?.id && isSafePackId(entry.id) && entry.source?.type !== "local" && !(entry.id === "nam-drama-muse-v52" && entry.pricing?.type === "paid")) mergedCatalog.set(entry.id, entry);
    }
    const catalogEntries = [...mergedCatalog.values()];

    const byId = new Map<string, Record<string, unknown>>();

    for (const entry of catalogEntries) {
        const packDir = path.join(templatesDir, entry.id);
        const installedWf = await readWorkflowIfExists(packDir);
        const installed = Boolean(installedWf);
        const validation = installed ? await validateSkillPack(packDir, storageDir) : null;
        const pricing = installedWf?.pricing.type === "paid" && entry.pricing?.type !== "paid" ? installedWf.pricing : entry.pricing;
        const isFree = pricing?.type !== "paid";
        const licensed = isFree || Boolean(currentReceipt(licenses, entry.id));
        const updateAvailable = installed && installedWf!.version !== entry.version && !entry.comingSoon;
        byId.set(entry.id, {
            ...entry,
            pricing,
            installed,
            installedVersion: installedWf?.version ?? null,
            updateAvailable,
            licensed,
            validation,
            agents: installedWf?.agents ?? [],
            steps: installedWf?.steps ?? [],
            agentCount: installedWf?.agents.length ?? entry.agentCount ?? 0,
        });
    }

    // Merge local installed folders not listed in catalog.json
    const dirEntries = await readdir(templatesDir, { withFileTypes: true }).catch(() => []);
    for (const dirent of dirEntries) {
        if (!dirent.isDirectory() || dirent.name.startsWith("_") || dirent.name.startsWith(".")) continue;
        if (byId.has(dirent.name)) continue;
        const packDir = path.join(templatesDir, dirent.name);
        const wf = await readWorkflowIfExists(packDir);
        if (!wf) continue;
        const validation = await validateSkillPack(packDir, storageDir);
        const isFree = wf.pricing?.type !== "paid";
        byId.set(wf.id, {
            id: wf.id,
            name: wf.name,
            version: wf.version,
            category: wf.category,
            description: wf.description,
            icon: wf.icon,
            pricing: wf.pricing,
            tags: wf.tags,
            comingSoon: false,
            installed: true,
            installedVersion: wf.version,
            updateAvailable: false,
            licensed: isFree || Boolean(currentReceipt(licenses, wf.id)),
            validation,
            agents: wf.agents,
            steps: wf.steps,
            agentCount: wf.agents.length,
        });
    }

    return {
        templatesDir,
        packs: [...byId.values()],
        remoteStatus,
    };
}

export async function getSwarmPackDetail(packId: string, storageDir?: string) {
    if (!isSafePackId(packId)) throw new Error(`Invalid packId '${packId}'.`);
    const templatesDir = resolveSwarmTemplatesDir(storageDir);
    const packDir = path.join(templatesDir, packId);
    if (!existsSync(packDir)) throw new Error(`Skill Pack '${packId}' not found.`);
    const wf = await readWorkflowIfExists(packDir);
    if (!wf) throw new Error(`Skill Pack '${packId}' is missing a valid workflow.json.`);
    const validation = await validateSkillPack(packDir, storageDir);
    const licenses = await loadLicenses(templatesDir);

    const agentPreviews = await Promise.all(
        wf.agents.map(async (agent) => {
            const agentDir = path.resolve(packDir, agent.folder);
            const docPath = existsSync(path.join(agentDir, "AGENT.md"))
                ? path.join(agentDir, "AGENT.md")
                : path.join(agentDir, "SKILL.md");
            const raw = wf.pricing.type === "paid" ? "" : await readFile(docPath, "utf8").catch(() => "");
            return {
                ...agent,
                preview: raw.slice(0, 1200),
            };
        }),
    );

    return {
        id: wf.id,
        packDir,
        workflow: wf,
        agents: agentPreviews,
        steps: wf.steps,
        validation,
        licensed: wf.pricing?.type !== "paid" || Boolean(currentReceipt(licenses, wf.id)),
    };
}

function parseGithubUrl(rawUrl: string): { owner: string; repo: string; branch: string; subpath: string } {
    const u = new URL(rawUrl.trim());
    const parts = u.pathname.replace(/^\/+|\/+$/g, "").split("/");
    if (parts.length < 2) throw new Error("GitHub URL phải có dạng https://github.com/owner/repo");
    const owner = parts[0];
    const repo = parts[1].replace(/\.git$/i, "");
    let branch = "HEAD";
    let subpath = "";
    if (parts[2] === "tree" && parts.length >= 4) {
        branch = parts[3];
        subpath = parts.slice(4).map((p) => decodeURIComponent(p)).join("/");
    }
    return { owner, repo, branch, subpath };
}

async function installChecked(templatesDir:string,id:string,storageDir:string|undefined,prepare:(dir:string)=>Promise<void>){
    if(!isSafePackId(id))throw new Error("ID Skill không hợp lệ");
    const dest=path.join(templatesDir,id);
    const staging=path.join(templatesDir,".staging-"+randomUUID());
    await mkdir(staging,{recursive:true});
    try {
        await prepare(staging);
        if(!existsSync(path.join(staging,"workflow.json")))await autoGenerateWorkflow(staging,id);
        const checked=await validateSkillPack(staging,storageDir);
        if(!checked.valid)throw new Error(checked.errors.join("; "));
        const wf=await readWorkflowIfExists(staging);
        if(!wf)throw new Error("Thiếu workflow");
        if(wf.id!==id){
            if(wf.pricing.type==="paid")throw new Error("Sai ID Skill trả phí");
            wf.id=id;
            await writeFile(path.join(staging,"workflow.json"),JSON.stringify(wf,null,2));
        }
        const backup=path.join(templatesDir,"_backups",id+"-"+randomUUID());
        if(existsSync(dest)){
            await mkdir(path.dirname(backup),{recursive:true});
            await rename(dest,backup);
        }
        try {await rename(staging,dest);}
        catch(error){if(existsSync(backup))await rename(backup,dest);throw error;}
        return {ok:true,packId:id,detail:await getSwarmPackDetail(id,storageDir)};
    }finally{await rm(staging,{recursive:true,force:true});}
}

export async function importSwarmPack(
    rawInput: unknown,
    storageDir?: string,
) {
    const schema = z.discriminatedUnion("sourceType", [
        z.object({ sourceType: z.literal("github"), url: z.string().url(), packId: z.string().optional() }),
        z.object({ sourceType: z.literal("folder"), path: z.string().min(1), packId: z.string().optional() }),
        z.object({ sourceType: z.literal("zip"), zipBase64: z.string().min(1), filename: z.string().optional(), packId: z.string().optional() }),
    ]);
    const input = schema.parse(rawInput ?? {});
    const templatesDir = resolveSwarmTemplatesDir(storageDir);
    await mkdir(templatesDir, { recursive: true });

    let derivedId = input.packId ? slugifyPackId(input.packId) : "";

    if (input.sourceType === "folder") {
        const src = path.resolve(input.path.trim());
        if (!existsSync(src)) throw new Error(`Thư mục không tồn tại: ${src}`);
        derivedId = derivedId || slugifyPackId(path.basename(src));
        return installChecked(templatesDir,derivedId,storageDir,dest=>cp(src,dest,{recursive:true,
            filter:file=>!["node_modules",".git","__pycache__",".env","muse-api.json"].includes(path.basename(file))}));
    }

    const tempDir = path.join(os.tmpdir(), `muse-pack-${randomUUID().slice(0, 8)}`);
    await mkdir(tempDir, { recursive: true });
    try {
        const zipPath = path.join(tempDir, "pack.zip");
        let subpath = "";

        if (input.sourceType === "zip") {
            const b64 = input.zipBase64.replace(/^data:[^;]+;base64,/i, "");
            await writeFile(zipPath, Buffer.from(b64, "base64"));
            derivedId = derivedId || slugifyPackId((input.filename || "imported-skill").replace(/\.zip$/i, ""));
        } else {
            const gh = parseGithubUrl(input.url);
            subpath = gh.subpath;
            derivedId = derivedId || slugifyPackId(gh.subpath ? path.basename(gh.subpath) : gh.repo);
            const zipUrl = `https://api.github.com/repos/${gh.owner}/${gh.repo}/zipball/${encodeURIComponent(gh.branch)}`;
            const resp = await fetch(zipUrl, {
                headers: { "User-Agent": "MuseStudio/1.0", Accept: "application/vnd.github+json" },
            });
            if (!resp.ok) throw new Error(`Không tải được GitHub repo (${resp.status} ${resp.statusText}).`);
            await writeFile(zipPath, Buffer.from(await resp.arrayBuffer()));
        }

        return await installChecked(templatesDir,derivedId,storageDir,dest=>unzipFile(zipPath,dest,storageDir,subpath));
    } finally {
        await rm(tempDir, { recursive: true, force: true }).catch(() => undefined);
    }
}

export async function installCatalogPack(packId: string, storageDir?: string) {
    if (!isSafePackId(packId)) throw new Error(`Invalid packId '${packId}'.`);
    const catalog = await listSwarmCatalog(storageDir);
    const entry = catalog.packs.find((p) => p.id === packId) as (CatalogEntry & { installed?: boolean }) | undefined;
    if (!entry) throw new Error(`Không tìm thấy Skill '${packId}' trong danh mục.`);
    if (entry.comingSoon) throw new Error(`Skill '${packId}' sắp ra mắt.`);

    const templatesDir = resolveSwarmTemplatesDir(storageDir);
    const destDir = path.join(templatesDir, packId);
    if (entry.pricing?.type === "paid") return installPaid(entry, templatesDir, storageDir);
    if (entry.source?.type === "local") {
        const srcDir = path.resolve(templatesDir, entry.source.path);
        if (srcDir !== destDir && existsSync(srcDir)) {
            return installChecked(templatesDir,packId,storageDir,dest=>cp(srcDir,dest,{recursive:true}));
        }
        if (!existsSync(destDir)) throw new Error(`Thư mục nguồn cục bộ không tồn tại: ${srcDir}`);
        return { ok: true, packId, detail: await getSwarmPackDetail(packId, storageDir) };
    }
    if (entry.source?.type === "github") {
        return importSwarmPack({ sourceType: "github", url: entry.source.url, packId }, storageDir);
    }
    if (existsSync(destDir)) {
        return { ok: true, packId, detail: await getSwarmPackDetail(packId, storageDir) };
    }
    throw new Error(`Skill '${packId}' không có nguồn tải hợp lệ.`);
}

export async function exportSwarmPack(packId: string, storageDir?: string) {
    if (!isSafePackId(packId)) throw new Error(`Invalid packId '${packId}'.`);
    const templatesDir = resolveSwarmTemplatesDir(storageDir);
    const packDir = path.join(templatesDir, packId);
    if (!existsSync(packDir)) throw new Error(`Skill Pack '${packId}' chưa được cài đặt.`);
    if ((await readWorkflowIfExists(packDir))?.pricing.type === "paid") throw new Error("Không thể xuất Skill trả phí.");
    const filename = `${packId}.zip`;
    const zipPath = path.join(templatesDir, "_exports", filename);
    await zipDirectory(packDir, zipPath, storageDir);
    const info = await stat(zipPath);
    return { ok: true, packId, filename, zipPath, bytes: info.size };
}

function currentReceipt(records: Record<string, LicenseRecord>, id: string) {
    const record = records[id];
    return record?.packId === id && record.machineFingerprint === machineFingerprint()
        && (record.expiresAt === null || Date.parse(record.expiresAt) > Date.now()) ? record.receipt : undefined;
}

async function requestRight(action: "activate" | "status" | "download", packId: string, data: Record<string, string>) {
    if (process.env.MUSE_SKILL_STORE_ENABLED === "0") {
        throw new Error("Chưa kết nối dịch vụ bản quyền Skill HTMediaKey. Vui lòng liên hệ người bán.");
    }
    const deviceId = machineFingerprint();
    const response = await fetch("https://htmediakey.click/api/skills/" + action, {
        method: "POST", redirect: "error", signal: AbortSignal.timeout(15000),
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify({ product: "muse-skill", packId, deviceId, ...data }),
    }).catch(() => null);
    if (!response?.ok) throw new Error(response?.status === 403 ? "Key không có quyền dùng Skill này." : "Không thể xác minh quyền với HTMediaKey.");
    return validateRight(await response.json().catch(() => null), packId, deviceId);
}

function validateRight(data: unknown, packId: string, deviceId: string) {
    const result = z.object({
        valid: z.literal(true), product: z.literal("muse-skill"), packId: z.literal(packId),
        deviceId: z.literal(deviceId), expiresAt: z.string().datetime({ offset: true }).nullable(),
        receipt: z.string().min(1).optional(), downloadTicket: z.string().min(1).optional(),
        sha256: z.string().regex(/^[a-f0-9]{64}$/).optional(),
    }).safeParse(data);
    if (!result.success || (result.data.expiresAt !== null && Date.parse(result.data.expiresAt) <= Date.now())) {
        throw new Error("Quyền Skill không hợp lệ hoặc đã hết hạn.");
    }
    return result.data;
}

async function verifyRight(packId: string, storageDir?: string, version?: string) {
    const receipt = currentReceipt(await loadLicenses(resolveSwarmTemplatesDir(storageDir)), packId);
    if (!receipt) throw new Error("Vui lòng kích hoạt lại bản quyền Skill.");
    return version ? requestRight("download", packId, { receipt, version }) : requestRight("status", packId, { receipt });
}

export async function requireWorkflowRight(workflow: SwarmWorkflow, storageDir: string) {
    if (workflow.pricing.type === "paid") await verifyRight(workflow.id, storageDir);
}

export async function activatePackLicense(packId: string, licenseKey: string, storageDir?: string) {
    if (!isSafePackId(packId) || !licenseKey.trim()) throw new Error("Thiếu mã Skill hoặc key.");
    const result = await requestRight("activate", packId, { licenseKey: licenseKey.trim() });
    return saveRight(packId, result, storageDir);
}

async function saveRight(packId: string, result: ReturnType<typeof validateRight>, storageDir?: string) {
    if (!result.receipt) throw new Error("HTMediaKey chưa cấp biên nhận.");
    const templatesDir = resolveSwarmTemplatesDir(storageDir);
    const licenses = await loadLicenses(templatesDir);
    const activatedAt = new Date().toISOString();
    await saveLicenses(templatesDir, { ...licenses, [packId]: {
        packId, receipt: result.receipt, activatedAt, expiresAt: result.expiresAt, machineFingerprint: machineFingerprint(),
    } });
    return { ok: true, packId, licensed: true, activatedAt };
}

async function installPaid(entry: CatalogEntry, templatesDir: string, storageDir?: string) {
    const { id, version } = entry;
    const { downloadTicket, sha256 } = await verifyRight(id, storageDir, version);
    if (!downloadTicket || !sha256) throw new Error("Thiếu vé tải hoặc SHA-256.");
    const response = await fetch("https://htmediakey.click/api/skills/file", {
        method: "POST", redirect: "error", signal: AbortSignal.timeout(120000),
        headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ticket: downloadTicket }),
    });
    if (!response.ok) throw new Error("Không tải được gói Skill. Hãy thử lại.");
    const bytes = Buffer.from(await response.arrayBuffer());
    if (createHash("sha256").update(bytes).digest("hex") !== sha256) throw new Error("Gói tải về sai SHA-256.");
    const temp = path.join(templatesDir, ".install-" + randomUUID());
    const next = path.join(temp, "next");
    const dest = path.join(templatesDir, id);
    const previous = path.join(temp, "previous");
    await mkdir(temp);
    let keepBackup = false;
    try {
        const zip = path.join(temp, "pack.zip");
        await writeFile(zip, bytes);
        await unzipFile(zip, next, storageDir);
        const wf = await readWorkflowIfExists(next);
        if (wf?.id !== id || wf.version !== version || !(await validateSkillPack(next, storageDir)).valid) {
            throw new Error("Gói Skill sai mã, phiên bản hoặc thiếu dữ liệu.");
        }
        // The authenticated paid download determines the entitlement, not a price embedded in the ZIP.
        await writeFile(path.join(next, "workflow.json"), JSON.stringify({ ...wf, pricing: entry.pricing }, null, 2), "utf8");
        if (existsSync(dest)) await rename(dest, previous);
        try {
            await rename(next, dest);
        } catch (error) {
            if (existsSync(previous)) {
                keepBackup = true;
                await rename(previous, dest);
                keepBackup = false;
            }
            throw error;
        }
        return { ok: true, packId: id, detail: await getSwarmPackDetail(id, storageDir) };
    } finally {
        if (!keepBackup) await rm(temp, { recursive: true, force: true });
    }
}

export async function deleteSwarmPack(packId: string, storageDir?: string) {
    if (!isSafePackId(packId)) throw new Error(`Invalid packId '${packId}'.`);
    const templatesDir = resolveSwarmTemplatesDir(storageDir);
    const packDir = path.resolve(templatesDir, packId);
    if (!packDir.startsWith(path.resolve(templatesDir) + path.sep)) {
        throw new Error("Invalid pack path.");
    }
    if (!existsSync(packDir)) throw new Error(`Skill Pack '${packId}' not found.`);
    await rm(packDir, { recursive: true, force: true });
    return { ok: true, packId, deleted: true };
}

// ---- Express Mount ----

export function mountSwarmStore(app: Express, storage?: FsStorage): void {
    const dir = storage?.directory;

    // The HTMediaKey bearer stays in the local Studio process and expires on restart.
    const sessions = new Map<string, { token: string; expires: number }>();
    const cookie = "muse_skill_sid";
    const cookieOptions = { httpOnly: true, sameSite: "strict" as const, path: "/api/swarm-store/account" };
    app.use("/api/swarm-store/account", async (req, res) => {
        const action = req.path.slice(1);
        const allowed = req.method === "GET" ? /^(me|orders\/MSK[A-F0-9]{14})$/.test(action)
            : req.method === "POST" && ["request","verify","logout","activate","orders"].includes(action);
        if (!allowed) return void res.sendStatus(404);
        const sid = req.headers.cookie?.match(/(?:^|; *)muse_skill_sid=([a-f0-9-]{36})(?:;|$)/)?.[1] ?? "";
        for (const [id, item] of sessions) if (item.expires <= Date.now()) sessions.delete(id);
        const session = sessions.get(sid);
        const anonymous = action === "request" || action === "verify";
        const fail = (status: number, message: string) => res.status(status).json({ ok: false, error: { message } });
        if (action === "logout") {
            sessions.delete(sid);
            res.clearCookie(cookie, cookieOptions);
        }
        if (!anonymous && !session) return void fail(401, "Vui lòng đăng nhập.");
        if (process.env.MUSE_SKILL_STORE_ENABLED === "0") return void fail(503, "Dịch vụ Skill đang tắt.");
        try {
            const deviceId = machineFingerprint();
            const body = action === "activate" ? { packId: req.body?.packId, deviceId } : req.body;
            const upstream = await fetch(MARKET_API + "/account/" + action, {
                method: req.method, redirect: "error", signal: AbortSignal.timeout(20000),
                headers: { "Content-Type": "application/json", ...(!anonymous && session ? { Authorization: "Bearer " + session.token } : {}) },
                body: req.method === "POST" ? JSON.stringify(body ?? {}) : undefined,
            });
            const data = await upstream.json().catch(() => null);
            if (!upstream.ok) {
                if (upstream.status === 401 && !anonymous) sessions.delete(sid);
                return void fail(upstream.status, typeof data?.detail === "string" ? data.detail : "Không thể xử lý yêu cầu tài khoản.");
            }
            if (action === "verify") {
                const verified = z.object({ token: z.string().min(1), email: z.string() }).parse(data);
                const id = randomUUID();
                sessions.delete(sid);
                sessions.set(id, { token: verified.token, expires: Date.now() + 30 * 86400000 });
                res.cookie(cookie, id, cookieOptions);
                return void res.json({ email: verified.email });
            }
            if (action === "activate") {
                const packId = z.string().refine(isSafePackId).parse(body.packId);
                return void res.json(await saveRight(packId, validateRight(data, packId, deviceId), dir));
            }
            res.json(data);
        } catch {
            fail(502, "Không thể kết nối HTMediaKey. Vui lòng thử lại.");
        }
    });

    app.get("/api/swarm-store/config", async (_req, res) => {
        try {
            res.json(await getSwarmStoreConfig(dir));
        } catch (error) {
            res.status(500).json({ ok: false, error: { code: "SWARM_CONFIG_FAILED", message: error instanceof Error ? error.message : String(error) } });
        }
    });

    app.put("/api/swarm-store/config", async (req, res) => {
        try {
            const body = z.object({ catalogUrl: z.string() }).parse(req.body ?? {});
            res.json(await updateSwarmStoreConfig(body.catalogUrl, dir));
        } catch (error) {
            res.status(400).json({ ok: false, error: { code: "SWARM_CONFIG_FAILED", message: error instanceof Error ? error.message : String(error) } });
        }
    });

    app.get("/api/swarm-store/catalog", async (req, res) => {
        try {
            const refresh = req.query.refresh === "1" || req.query.refresh === "true";
            res.json(await listSwarmCatalog(dir, refresh));
        } catch (error) {
            res.status(500).json({ ok: false, error: { code: "SWARM_CATALOG_FAILED", message: error instanceof Error ? error.message : String(error) } });
        }
    });

    app.get("/api/swarm-store/packs/:packId", async (req, res) => {
        try {
            const detail=await getSwarmPackDetail(req.params.packId,dir);
            if (detail.workflow.pricing.type==="paid" && !detail.licensed) {
                const {id,name,category,description,version,pricing}=detail.workflow;
                const agents=detail.agents.map(({id,name,role,profile})=>({id,name,role,profile:{displayName:profile?.displayName}}));
                return void res.json({id,licensed:false,agents,steps:[],workflow:{id,name,category,description,version,pricing,agents,steps:[]},validation:detail.validation});
            }
            res.json(detail);
        } catch (error) {
            const msg = error instanceof Error ? error.message : String(error);
            res.status(/not found/i.test(msg) ? 404 : 400).json({ ok: false, error: { code: "SWARM_PACK_ERROR", message: msg } });
        }
    });

    app.post("/api/swarm-store/install", async (req, res) => {
        try {
            const body = z.object({ packId: z.string().min(1) }).parse(req.body ?? {});
            res.json(await installCatalogPack(body.packId, dir));
        } catch (error) {
            const msg = error instanceof Error ? error.message : String(error);
            res.status(400).json({ ok: false, error: { code: "SWARM_INSTALL_FAILED", message: msg } });
        }
    });

    app.post("/api/swarm-store/import", async (req, res) => {
        try {
            res.json(await importSwarmPack(req.body, dir));
        } catch (error) {
            const msg = error instanceof Error ? error.message : String(error);
            res.status(400).json({ ok: false, error: { code: "SWARM_IMPORT_FAILED", message: msg } });
        }
    });

    app.post("/api/swarm-store/export/:packId", async (req, res) => {
        try {
            res.json(await exportSwarmPack(req.params.packId, dir));
        } catch (error) {
            const msg = error instanceof Error ? error.message : String(error);
            res.status(400).json({ ok: false, error: { code: "SWARM_EXPORT_FAILED", message: msg } });
        }
    });

    app.post("/api/swarm-store/activate-key", async (req, res) => {
        try {
            const body = z.object({ packId: z.string().min(1), licenseKey: z.string().min(1) }).parse(req.body ?? {});
            res.json(await activatePackLicense(body.packId, body.licenseKey, dir));
        } catch (error) {
            const msg = error instanceof Error ? error.message : String(error);
            res.status(400).json({ ok: false, error: { code: "SWARM_LICENSE_FAILED", message: msg } });
        }
    });

    app.post("/api/swarm-store/open-folder", async (_req, res) => {
        const templatesDir = resolveSwarmTemplatesDir(dir);
        await mkdir(templatesDir, { recursive: true });
        openFolderInOs(templatesDir);
        res.json({ ok: true, path: templatesDir });
    });

    app.delete("/api/swarm-store/packs/:packId", async (req, res) => {
        try {
            res.json(await deleteSwarmPack(req.params.packId, dir));
        } catch (error) {
            const msg = error instanceof Error ? error.message : String(error);
            res.status(/not found/i.test(msg) ? 404 : 400).json({ ok: false, error: { code: "SWARM_DELETE_FAILED", message: msg } });
        }
    });
}
