import type { ModelTaskRecovery } from "@infinite-canvas/shared/model-http";
export interface SwarmPricing {
    type: "free" | "paid";
    priceVnd?: number;
    buyUrl?: string;
}

export interface SwarmAgentDef {
    profile?: {
        displayName?:string;
        personality?:string[];
        specialties?:string[];
        workingStyle?:string;
        reportsTo?:string;
        memory?:{scope:string;sharedWith?:string[]};
        avatar?:{model?:string;outfit?:string;accessory?:string;workstation?:string;animation?:string};
    };
    id: string;
    name: string;
    role?: string;
    folder?: string;
    defaultModel?: string;
    temperature?: number;
}

export interface SwarmStepDef {
    id: string;
    name?: string;
    type: "agent" | "media" | "script" | "gate";
    agentId?: string;
    description?: string;
    outputFile?: string;
    mediaKind?: string;
    aspectRatio?: string;
    maxRetries?: number;
    pauseInGatedMode?: boolean;
}

export interface SwarmWorkflow {
    schemaVersion?: number;
    id: string;
    name: string;
    version?: string;
    category?: string;
    description?: string;
    pricing?: SwarmPricing;
    tags?: string[];
    agents: SwarmAgentDef[];
    steps: SwarmStepDef[];
}

export interface SwarmPackValidation {
    valid: boolean;
    errors: string[];
    warnings: string[];
    agentCount: number;
    stepCount: number;
}

export interface SwarmCatalogEntry {
    id: string;
    name: string;
    version?: string;
    category?: string;
    description?: string;
    icon?: string;
    tags?: string[];
    pricing?: SwarmPricing;
    comingSoon?: boolean;
    agentCount?: number;
    stepCount?: number;
    installed: boolean;
    installedVersion?: string;
    updateAvailable?: boolean;
    licensed: boolean;
    validation?: SwarmPackValidation;
    agents?: SwarmAgentDef[];
    steps?: SwarmStepDef[];
}

export interface SwarmPackDetail {
    id: string;
    packDir?: string;
    workflow: SwarmWorkflow;
    validation: SwarmPackValidation;
    licensed?: boolean;
    agents?: Array<{
        id: string;
        name: string;
        folder?: string;
        preview?: string;
        content?: string;
    }>;
    agentPreviews?: Array<{
        id: string;
        name: string;
        folder?: string;
        preview?: string;
        content?: string;
    }>;
}

export interface SwarmMuseOverride {
    shotProfile?: "balanced" | "economy" | "quality";
    baseUrl?: string;
    apiKey?: string;
    model?: string;
    temperature?: number;
}

export interface SwarmRunSummary {
    runId: string;
    title: string;
    status: string;
    createdAt: string;
    updatedAt?: string;
}

export interface SwarmCharacterProfile {
    locks?:string[];
    views?:{angle?:string;body?:string};
    id: string;
    name: string;
    role?: string;
    age?: string | number;
    appearance?: string;
    outfit?: string;
    voice?: string;
    notes?: string;
    imagePath?: string;
    imageUrl?: string;
    createdAt?: string;
}

export interface SwarmSampleVideoAnalysis {
    summary?: string;
    hookStyle?: string;
    pacing?: string;
    cameraStyle?: string;
    scenesBreakdown?: string[];
    suggestedBrief?: string;
    rawText?: string;
}

export interface SwarmSampleVideoItem {
    id: string;
    filename: string;
    path: string;
    url?: string;
    durationSec?: number;
    width?: number;
    height?: number;
    contactSheetPath?: string;
    contactSheetUrl?: string;
    transcript?: string;
    analysis?: SwarmSampleVideoAnalysis;
    analyzedAt?: string;
    createdAt?: string;
}

export interface SwarmProjectData {
    characters: SwarmCharacterProfile[];
    sampleVideos: SwarmSampleVideoItem[];
}

export interface SwarmProject {
    id: string;
    name: string;
    packId: string;
    packName?: string;
    projectDir?: string;
    mode: "auto" | "gated";
    createdAt?: string;
    updatedAt?: string;
    inputs?: Array<{ filename: string; bytes?: number } | string>;
    projectData?: SwarmProjectData;
    runs?: SwarmRunSummary[];
    workflow?: SwarmWorkflow;
    teamNames?: Record<string,string>;
    museOverrides?: Record<string, SwarmMuseOverride>;
}

export interface SwarmArtifact {
    name?: string;
    path: string;
    kind?: "image" | "video" | "json" | "text" | "audio" | string;
    label?: string;
}

export interface SwarmStepRun {
    stepId: string;
    name?: string;
    type: "agent" | "media" | "script" | "gate" | string;
    agentId?: string;
    agentName?: string;
    status: "pending" | "running" | "waiting_gate" | "completed" | "failed" | "cancelled" | "skipped" | string;
    startedAt?: string;
    finishedAt?: string;
    durationMs?: number;
    retryCount?: number;
    logs?: string[];
    artifacts?: SwarmArtifact[];
    error?: string;
    gateDecision?: { decision: "approve" | "reject"; feedback?: string; at?: string };
}

export interface SwarmRun {
    revision?:number;
    currentStepId?:string|null;
    runId: string;
    projectId: string;
    title: string;
    brief: string;
    sceneCount?: number;
    mode: "auto" | "gated";
    postEngine?: "ffmpeg" | "hyperframes";
    status: "pending" | "running" | "waiting_gate" | "completed" | "failed" | "cancelled" | string;
    createdAt?: string;
    updatedAt?: string;
    error?: string;
    steps: SwarmStepRun[];
    artifacts?: SwarmArtifact[];
    finalVideo?: string;
}

async function apiJson<T>(url: string, init?: RequestInit): Promise<T> {
    const res = await fetch(url, {
        cache: "no-store",
        ...init,
        headers: {
            ...(init?.body ? { "Content-Type": "application/json" } : {}),
            ...(init?.headers ?? {}),
        },
    });
    const text = await res.text();
    let data: unknown = null;
    try {
        data = text ? JSON.parse(text) : null;
    } catch {
        data = { error: text };
    }
    if (!res.ok) {
        const msg = data && typeof data === "object" && "error" in data && typeof (data as { error?: unknown }).error === "string"
            ? (data as { error: string }).error
            : `HTTP ${res.status}`;
        throw new Error(msg);
    }
    return data as T;
}

export interface SwarmStoreRemoteStatus {
    configured: boolean;
    url: string;
    ok: boolean;
    error?: string;
    fetchedAt?: string;
    remoteCount?: number;
}

// ── Skill Store APIs ──────────────────────────────────────────────────────────
export function fetchSwarmCatalog(refresh = false) {
    return apiJson<{
        templatesDir?: string;
        items?: SwarmCatalogEntry[];
        catalog?: SwarmCatalogEntry[];
        packs?: SwarmCatalogEntry[];
        remoteStatus?: SwarmStoreRemoteStatus;
    }>(`/api/swarm-store/catalog${refresh ? "?refresh=1" : ""}`);
}

export function fetchSwarmStoreConfig() {
    return apiJson<{ catalogUrl: string }>("/api/swarm-store/config");
}

export function updateSwarmStoreConfig(payload: { catalogUrl: string }) {
    return apiJson<{ ok: boolean; catalogUrl: string }>("/api/swarm-store/config", {
        method: "PUT",
        body: JSON.stringify(payload),
    });
}

export function fetchSwarmPackDetail(packId: string) {
    return apiJson<SwarmPackDetail>(`/api/swarm-store/packs/${encodeURIComponent(packId)}`);
}

export function installSwarmPack(packId: string) {
    return apiJson<{ ok: boolean; packId?: string }>("/api/swarm-store/install", {
        method: "POST",
        body: JSON.stringify({ packId }),
    });
}

export function importSwarmPack(payload:
    | { sourceType: "github"; url: string }
    | { sourceType: "folder"; path: string }
    | { sourceType: "zip"; zipBase64: string; filename: string }) {
    return apiJson<{ ok: boolean; packId?: string; autoGeneratedWorkflow?: boolean }>("/api/swarm-store/import", {
        method: "POST",
        body: JSON.stringify(payload),
    });
}

export function exportSwarmPack(packId: string) {
    return apiJson<{ ok: boolean; zipPath: string; filename: string }>(`/api/swarm-store/export/${encodeURIComponent(packId)}`, {
        method: "POST",
    });
}

export function activateSwarmKey(packId: string, licenseKey: string) {
    return apiJson<{ ok: boolean; licensed: boolean }>("/api/swarm-store/activate-key", {
        method: "POST",
        body: JSON.stringify({ packId, licenseKey }),
    });
}

export function openSwarmStoreFolder() {
    return apiJson<{ ok: boolean; path?: string }>("/api/swarm-store/open-folder", { method: "POST" });
}

export function deleteSwarmPack(packId: string) {
    return apiJson<{ ok: boolean }>(`/api/swarm-store/packs/${encodeURIComponent(packId)}`, { method: "DELETE" });
}

// ── Swarm Workflow APIs ───────────────────────────────────────────────────────
export function fetchSwarmProjects() {
    return apiJson<{ projects?: SwarmProject[] } | SwarmProject[]>("/api/swarm/projects");
}

export function pickSwarmFolder() {
    return apiJson<{ ok: boolean; path: string | null; cancelled: boolean }>("/api/swarm/pick-folder", {
        method: "POST",
    });
}

export function createSwarmProject(payload: { name: string; packId: string; mode: "auto" | "gated"; saveDir?: string }) {
    return apiJson<{ ok?: boolean; project?: SwarmProject } & Partial<SwarmProject>>("/api/swarm/projects", {
        method: "POST",
        body: JSON.stringify(payload),
    });
}

export function fetchSwarmProject(projectId: string) {
    return apiJson<{ project?: SwarmProject } & Partial<SwarmProject>>(`/api/swarm/projects/${encodeURIComponent(projectId)}`);
}

export function updateSwarmProject(projectId: string, patch: { teamNames?:Record<string,string>; name?: string; mode?: "auto" | "gated"; museOverrides?: Record<string, SwarmMuseOverride> }) {
    return apiJson<{ ok?: boolean; project?: SwarmProject }>(`/api/swarm/projects/${encodeURIComponent(projectId)}`, {
        method: "PATCH",
        body: JSON.stringify(patch),
    });
}

export function deleteSwarmProject(projectId: string) {
    return apiJson<{ ok: boolean }>(`/api/swarm/projects/${encodeURIComponent(projectId)}`, { method: "DELETE" });
}

export interface V52Audio {
    revision:string;
    profile:{
        schemaVersion:1;
        mode:"hybrid"|"recorded"|"muse";
        show_cta:boolean;
        tracks:Array<{kind:"music"|"sfx"|"dialogue";sha256:string;scene?:string;line?:string;
            character?:string;offset_sec:number;db:number}>;
        library:Array<{kind:"voice"|"performance";character:string;sha256:string;authorized:true;scenes?:string[]}>;
        shot_modes?:Array<{scene:string;mode:"storyboard"|"direct"|"continuation"|"hybrid";
            previous?:{runId:string;scene:string}}>;
    };
}
export function swarmAudio(projectId:string,data?:V52Audio){
    return apiJson<V52Audio>('/api/swarm/projects/'+encodeURIComponent(projectId)+'/v52-audio',
        data?{method:"POST",body:JSON.stringify(data)}:undefined);
}

export function uploadSwarmInput(projectId: string, filename: string, dataUrl: string) {
    return apiJson<{ ok: boolean; filename: string }>(`/api/swarm/projects/${encodeURIComponent(projectId)}/inputs`, {
        method: "POST",
        body: JSON.stringify({ filename, dataUrl }),
    });
}

export function deleteSwarmInput(projectId: string, filename: string) {
    return apiJson<{ ok: boolean }>(`/api/swarm/projects/${encodeURIComponent(projectId)}/inputs/${encodeURIComponent(filename)}`, {
        method: "DELETE",
    });
}

export function openSwarmProjectFolder(projectId: string) {
    return apiJson<{ ok: boolean; path?: string }>(`/api/swarm/projects/${encodeURIComponent(projectId)}/open-folder`, { method: "POST" });
}

export function saveSwarmCharacter(
    projectId: string,
    payload: {
        id?: string;
        name: string;
        role?: string;
        age?: string;
        appearance?: string;
        outfit?: string;
        voice?: string;
        notes?: string;
        views?:{angle?:string;body?:string};
        locks?:string[];
        imageBase64?: string;
        imageFilename?: string;
    },
) {
    return apiJson<{ ok: boolean; character?: SwarmCharacterProfile; characters?: SwarmCharacterProfile[] }>(
        `/api/swarm/projects/${encodeURIComponent(projectId)}/characters`,
        { method: "POST", body: JSON.stringify(payload) },
    );
}

export function deleteSwarmCharacter(projectId: string, charId: string) {
    return apiJson<{ ok: boolean }>(
        `/api/swarm/projects/${encodeURIComponent(projectId)}/characters/${encodeURIComponent(charId)}`,
        { method: "DELETE" },
    );
}

export function generateSwarmCharacters(projectId: string, payload: { prompt: string; count?: number; background?:string }) {
    return apiJson<{ ok: boolean; characters: SwarmCharacterProfile[]; generated:SwarmCharacterProfile[]; backgroundSaved:boolean; warning:string }>(
        `/api/swarm/projects/${encodeURIComponent(projectId)}/characters/generate`,
        { method: "POST", body: JSON.stringify(payload) },
    );
}

export async function uploadSwarmSampleVideo(projectId: string, file: File) {
    const url = `/api/swarm/projects/${encodeURIComponent(projectId)}/sample-videos?filename=${encodeURIComponent(file.name)}`;
    const res = await fetch(url, {
        method: "POST",
        headers: {
            "Content-Type": file.type || "application/octet-stream",
            "X-Filename": encodeURIComponent(file.name),
        },
        body: file,
    });
    const text = await res.text();
    let data: unknown = null;
    try { data = text ? JSON.parse(text) : null; } catch { data = { error: text }; }
    if (!res.ok) {
        const msg = data && typeof data === "object" && "error" in data && typeof (data as { error?: unknown }).error === "string"
            ? (data as { error: string }).error
            : `HTTP ${res.status}`;
        throw new Error(msg);
    }
    return data as { ok?: boolean; sampleVideo?: SwarmSampleVideoItem } & Partial<SwarmSampleVideoItem>;
}

export function deleteSwarmSampleVideo(projectId: string, videoId: string) {
    return apiJson<{ ok: boolean }>(
        `/api/swarm/projects/${encodeURIComponent(projectId)}/sample-videos/${encodeURIComponent(videoId)}`,
        { method: "DELETE" },
    );
}

export function analyzeSwarmSampleVideo(projectId: string, videoId: string, payload: { userGoal?: string } = {}) {
    return apiJson<{ ok: boolean; sampleVideo: SwarmSampleVideoItem }>(
        `/api/swarm/projects/${encodeURIComponent(projectId)}/sample-videos/${encodeURIComponent(videoId)}/analyze`,
        { method: "POST", body: JSON.stringify(payload) },
    );
}

export function startSwarmRun(projectId: string, payload: { manual?:boolean;commandId?:string;priority?:number;title: string; brief: string; sceneCount?: number; mode?: "auto" | "gated"; postEngine?: "ffmpeg" | "hyperframes"; sampleVideoId?: string }) {
    return apiJson<{ ok?: boolean; runId?: string; run?: SwarmRun }>(`/api/swarm/projects/${encodeURIComponent(projectId)}/runs`, {
        method: "POST",
        body: JSON.stringify(payload),
    });
}

export function fetchSwarmRun(projectId: string, runId: string) {
    return apiJson<{ run?: SwarmRun } & Partial<SwarmRun>>(`/api/swarm/projects/${encodeURIComponent(projectId)}/runs/${encodeURIComponent(runId)}`);
}

export function decideSwarmGate(projectId: string, runId: string, payload: { stepId: string; decision: "approve" | "reject"; feedback?: string }) {
    return apiJson<{ ok: boolean }>(`/api/swarm/projects/${encodeURIComponent(projectId)}/runs/${encodeURIComponent(runId)}/gate`, {
        method: "POST",
        body: JSON.stringify(payload),
    });
}

export function openSwarmRunFolder(projectId: string, runId: string) {
    return apiJson<{ ok: boolean; path?: string }>(
        `/api/swarm/projects/${encodeURIComponent(projectId)}/runs/${encodeURIComponent(runId)}/open-folder`,
        { method: "POST" },
    );
}

export function rerunSwarmStep(
    projectId: string,
    runId: string,
    stepId: string,
    options: { downstream?: boolean; feedback?: string; editedContent?: string; skipCurrent?: boolean } = {},
) {
    return apiJson<{ ok: boolean }>(`/api/swarm/projects/${encodeURIComponent(projectId)}/runs/${encodeURIComponent(runId)}/steps/${encodeURIComponent(stepId)}/rerun`, {
        method: "POST",
        body: JSON.stringify(options),
    });
}

export function cancelSwarmRun(projectId: string, runId: string) {
    return apiJson<{ ok: boolean }>(`/api/swarm/projects/${encodeURIComponent(projectId)}/runs/${encodeURIComponent(runId)}/cancel`, {
        method: "POST",
    });
}

export function swarmFileUrl(projectId: string, relPath: string, opts?: { download?: boolean; v?: string | number }): string {
    const cleanPath = relPath.replace(/\\/g, "/").replace(/^\/+/, "");
    const params = new URLSearchParams({ path: cleanPath });
    if (opts?.download) params.set("download", "1");
    if (opts?.v !== undefined && opts?.v !== "") params.set("v", String(opts.v));
    return `/api/swarm/projects/${encodeURIComponent(projectId)}/file?${params.toString()}`;
}

export function normalizeCatalogList(res: { items?: SwarmCatalogEntry[]; catalog?: SwarmCatalogEntry[]; packs?: SwarmCatalogEntry[] }): SwarmCatalogEntry[] {
    if (Array.isArray(res.items)) return res.items;
    if (Array.isArray(res.catalog)) return res.catalog;
    if (Array.isArray(res.packs)) return res.packs;
    return [];
}

export interface ProductionBook {
    locations:Array<{id:string;name:string;lighting:string;layout:string;props:string;from:number;until:number;scene:string;image?:string}>;
    linked:Array<{id:string;name:string}>;
    revision:number;
    series:string;
    changes:Array<{field:string;value:string;from:number;source:string;agentId?:string;approved:boolean}>;
    plans:Array<{id:string;count:number;brief:string;seconds:number;scenes:number;episodes:Array<{number:number;status:string;runId?:string}>}>;
}
export function productionBook(projectId:string,command?:Record<string,unknown>){
    return apiJson<ProductionBook>("/api/swarm/projects/"+encodeURIComponent(projectId)+"/production",
        command?{method:"POST",body:JSON.stringify(command)}:{});
}

export type SceneMedia = "image" | "video";
export type SceneRecoveryAction = "reconcile" | "regenerate" | "skip";
type SceneCapability = {allowed:boolean;reason?:string};
export interface SceneObservation {
    status:"processing"|"provider_succeeded_pending_artifact"|"confirmed_success"|"confirmed_not_created"|"confirmed_failed"|"unknown";
    checkedAt:string;
    category?:ModelTaskRecovery["category"];
}
type SceneRecoveryCapabilities = Record<SceneRecoveryAction,SceneCapability> & {observation?:SceneObservation};
export interface SceneInventory {
    revision:number;
    scenes:Array<{id:string;versions:number[];selected:number;bytes:number;status:string;
        recovery?:Partial<Record<SceneMedia,ModelTaskRecovery>>;
        recoveryActions?:Partial<Record<SceneMedia,SceneRecoveryCapabilities>>;
        skipped?:Partial<Record<SceneMedia,{reason:string;decidedAt:string}>>;
        actions?:Partial<Record<"repair_image"|"repair_video",{allowed:boolean;reason?:string}>>}>;
}
export type SwarmSceneAction = "select" | "retake" | "repair_image" | "repair_video" | SceneRecoveryAction;
export interface SwarmSceneChange {
    commandId:string; revision:number; scene:string; action:SwarmSceneAction; version?:number; feedback?:string; media?:SceneMedia; confirmed?:true; reason?:string;
}
function scenesUrl(project:string,run:string){
    return "/api/swarm/projects/"+encodeURIComponent(project)+"/runs/"+encodeURIComponent(run)+"/scenes";
}
export function inspectScenes(project:string,run:string){
    return apiJson<SceneInventory>(scenesUrl(project,run));
}
export async function changeSwarmScene(project:string,run:string,change:SwarmSceneChange){
    if ((change.action==="reconcile" || change.action==="regenerate" || change.action==="skip") && !change.media)
        throw Error("Chưa chọn loại kết quả của cảnh.");
    if ((change.action==="regenerate" || change.action==="skip") && (!change.confirmed || !change.reason?.trim()))
        throw Error("Cần xác nhận và nhập lý do.");
    if (change.action==="repair_video" && (change.feedback?.trim().length??0)>4000)
        throw Error("Ghi chú quay lại video tối đa 4.000 ký tự.");
    const result=await apiJson<{ok?:boolean;runId?:string;outcome?:SceneObservation|"skipped"|"admitted"}>(scenesUrl(project,run),{method:"POST",body:JSON.stringify(change)});
    if (!result?.ok || result.runId!==run) throw Error("Không nhận được xác nhận đúng lượt chạy.");
    return result;
}

export function askDirector(projectId:string,message:string,history:string[]){
    return apiJson<{reply:string;brief:string;count:number;seconds:number}>("/api/swarm/projects/"+encodeURIComponent(projectId)+"/director",
        {method:"POST",body:JSON.stringify({message,history})});
}

export function runCommand(run:SwarmRun,action:"pause"|"resume"|"cancel"|"recover"){
    return apiJson<{ok:boolean}>("/api/swarm/control",{method:"POST",body:JSON.stringify({
        projectId:run.projectId,runId:run.runId,action,revision:run.revision??0,commandId:crypto.randomUUID()
    })});
}
