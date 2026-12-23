import { Queue } from "./queue";
import { Scenes } from "./scenes";
import { Production } from "./production";
import { Team } from "./team";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { Dialog } from "radix-ui";
import { toast } from "sonner";
import {
    CheckCircle2,
    ChevronDown,
    ChevronRight,
    Clock,
    Download,
    Film,
    FolderOpen,
    ImagePlus,
    LoaderCircle,
    Pencil,
    Play,
    Plus,
    RefreshCw,
    RotateCcw,
    Settings2,
    ShieldAlert,
    Square,
    Store,
    Trash2,
    Workflow,
    X,
    XCircle,
} from "lucide-react";
import { Button } from "@infinite-canvas/plugin-sdk/ui/button";
import { Input } from "@infinite-canvas/plugin-sdk/ui/input";
import { Textarea } from "@infinite-canvas/plugin-sdk/ui/textarea";
import { cn } from "@infinite-canvas/plugin-sdk/ui/utils";
import { workbenchMessageOptions } from "@workbench/components/ui/sonner";
import {
    createSwarmProject,
    decideSwarmGate,
    deleteSwarmInput,
    deleteSwarmProject,
    fetchSwarmCatalog,
    fetchSwarmProject,
    fetchSwarmProjects,
    fetchSwarmRun,
    normalizeCatalogList,
    openSwarmProjectFolder,
    openSwarmRunFolder,
    pickSwarmFolder,
    rerunSwarmStep,
    runCommand,
    startSwarmRun,
    swarmFileUrl,
    updateSwarmProject,
    uploadSwarmInput,
    type SwarmArtifact,
    type SwarmCatalogEntry,
    type SwarmMuseOverride,
    type SwarmProject,
    type SwarmRun,
    type SwarmStepRun,
} from "@workbench/services/api/swarm";

import { ProjectDataPanel } from "./project-data-panel";

const STATUS_META: Record<string, { label: string; badge: string }> = {
    queued:{label:"Xếp hàng",badge:"bg-muted text-muted-foreground"},
    paused:{label:"Tạm dừng",badge:"bg-muted text-muted-foreground"},
    interrupted:{label:"Gián đoạn",badge:"bg-muted text-muted-foreground"},
    pending: { label: "Chờ", badge: "bg-muted text-muted-foreground" },
    running: { label: "Đang chạy", badge: "bg-blue-500/15 text-blue-400" },
    waiting_gate: { label: "Chờ duyệt Gate", badge: "bg-amber-500/20 text-amber-400" },
    completed: { label: "Hoàn tất", badge: "bg-emerald-500/15 text-emerald-400" },
    failed: { label: "Lỗi", badge: "bg-destructive/15 text-destructive" },
    cancelled: { label: "Đã hủy", badge: "bg-muted text-muted-foreground" },
    skipped: { label: "Bỏ qua", badge: "bg-muted text-muted-foreground" },
};

function formatDuration(ms?: number) {
    if (!ms || ms < 0) return "";
    const sec = Math.round(ms / 1000);
    if (sec < 60) return `${sec}s`;
    return `${Math.floor(sec / 60)}m ${sec % 60}s`;
}

function isImagePath(p: string) {
    return /\.(png|jpe?g|webp|gif)$/i.test(p);
}

function isVideoPath(p: string) {
    return /\.(mp4|webm|mov)$/i.test(p);
}

export default function SwarmPage({panel="swarm"}:{panel?:"production"|"cast"|"swarm"}={}) {
    const navigate = useNavigate();
    const [searchParams, setSearchParams] = useSearchParams();
    const createPackParam = searchParams.get("createPack");

    const [projects, setProjects] = useState<SwarmProject[]>([]);
    const [installedPacks, setInstalledPacks] = useState<SwarmCatalogEntry[]>([]);
    const [stale,setStale]=useState(false);
    const [projectQuery,setProjectQuery]=useState("");
    const [loadingList, setLoadingList] = useState(true);
    const [selectedId, setSelectedId] = useState<string | null>(null);
    const [loadedProject, setProject] = useState<SwarmProject | null>(null);
    const project = loadedProject?.id === selectedId ? loadedProject : null;
    const [projectError, setProjectError] = useState<string>();
    const projectRequest = useRef(0);
    const currentProject = useRef(selectedId);
    currentProject.current = selectedId;

    // Create project modal
    const [createOpen, setCreateOpen] = useState(false);
    const [newName, setNewName] = useState("");
    const [newPackId, setNewPackId] = useState("");
    const [newMode, setNewMode] = useState<"auto" | "gated">("gated");
    const [newSaveDir, setNewSaveDir] = useState("");
    const [pickingFolder, setPickingFolder] = useState(false);
    const [creating, setCreating] = useState(false);

    // Muse API override modal
    const [configOpen, setConfigOpen] = useState(false);
    const [overridesDraft, setOverridesDraft] = useState<Record<string, SwarmMuseOverride>>({});
    const [savingConfig, setSavingConfig] = useState(false);

    // New run form
    const [runTitle, setRunTitle] = useState("");
    const [referenceRequest,setReferenceRequest]=useState<{id:string;brief:string}>();
    const [runBrief, setRunBrief] = useState("");
    const [manual,setManual]=useState(false);
    const [priority,setPriority]=useState(1);
    const [sceneCount, setSceneCount] = useState(3);
    const [postEngine, setPostEngine] = useState<"ffmpeg" | "hyperframes">("ffmpeg");
    const [linkedSample, setLinkedSample] = useState<{ id: string; name: string } | null>(null);
    const [startingRun, setStartingRun] = useState(false);

    // Active run & SSE
    const [activeRunId, setActiveRunId] = useState<string | null>(null);
    const [loadedRun, setRun] = useState<SwarmRun | null>(null);
    const run = loadedRun?.projectId === selectedId && loadedRun.runId === activeRunId ? loadedRun : null;
    const [expandedLogs, setExpandedLogs] = useState<Record<string, boolean>>({});
    const [gateFeedback, setGateFeedback] = useState<Record<string, string>>({});
    const [gateBusy, setGateBusy] = useState<string | null>(null);
    const [editStepId, setEditStepId] = useState<string | null>(null);
    const [stepFeedback, setStepFeedback] = useState<Record<string, string>>({});
    const [stepEditedJson, setStepEditedJson] = useState<Record<string, string>>({});
    const [rerunningStepId, setRerunningStepId] = useState<string | null>(null);
    const [videoError, setVideoError] = useState(false);
    const [lightboxUrl, setLightboxUrl] = useState<string | null>(null);

    const fileInputRef = useRef<HTMLInputElement>(null);

    const loadProjectsAndCatalog = useCallback(async () => {
        setLoadingList(true);
        try {
            const [projRes, catRes] = await Promise.all([fetchSwarmProjects(), fetchSwarmCatalog()]);
            const list = Array.isArray(projRes) ? projRes : (projRes.projects ?? []);
            setProjects(list);
            const packs = normalizeCatalogList(catRes).filter((p) => p.installed && (p.pricing?.type !== "paid" || p.licensed));
            setInstalledPacks(packs);
            if (!newPackId && packs[0]) setNewPackId(packs[0].id);
            setSelectedId((prev) => (prev && list.some((p) => p.id === prev) ? prev : list[0]?.id ?? null));
        } catch (err) {
            toast.error(`Không tải được danh sách dự án Đa Agent: ${err instanceof Error ? err.message : String(err)}`, workbenchMessageOptions.error);
        } finally {
            setLoadingList(false);
        }
    }, [newPackId]);

    useEffect(() => {
        void loadProjectsAndCatalog();
    }, [loadProjectsAndCatalog]);

    useEffect(() => {
        if (!createPackParam) return;
        setNewPackId(createPackParam);
        setCreateOpen(true);
        const next = new URLSearchParams(searchParams);
        next.delete("createPack");
        setSearchParams(next, { replace: true });
    }, [createPackParam, searchParams, setSearchParams]);

    const loadSelectedProject = useCallback(async (id: string) => {
        if (id !== currentProject.current) return;
        const ticket = ++projectRequest.current;
        setProjectError(undefined);
        try {
            const res = await fetchSwarmProject(id);
            const proj = (res.project ?? res) as SwarmProject;
            if (ticket !== projectRequest.current || id !== currentProject.current) return;
            if (proj.id !== id) throw new Error("Sai mã dự án");
            setProject(proj);
            const latestRun = proj.runs?.[0]?.runId ?? null;
            setActiveRunId((prev) => (prev && proj.runs?.some((r) => r.runId === prev) ? prev : latestRun));
        } catch (err) {
            if (ticket !== projectRequest.current || id !== currentProject.current) return;
            setProjectError(id);
            toast.error(`Không tải được dự án: ${err instanceof Error ? err.message : String(err)}`, workbenchMessageOptions.error);
        }
    }, []);

    useEffect(() => {
        if (!selectedId) {
            ++projectRequest.current;
            setProject(null);
            setActiveRunId(null);
            setRun(null);
            return;
        }
        void loadSelectedProject(selectedId);
    }, [selectedId, loadSelectedProject]);

    const runRequest=useRef(0);
    const currentRun = useRef(activeRunId);
    currentRun.current = activeRunId;
    const loadRun = useCallback(async (projId: string, runId: string) => {
        if (projId !== currentProject.current || runId !== currentRun.current) return;
        try {
            const ticket=++runRequest.current;
            const res = await fetchSwarmRun(projId, runId);
            if(ticket!==runRequest.current || projId!==currentProject.current || runId!==currentRun.current)return;
            const r = (res.run ?? res) as SwarmRun;
            if (r.projectId !== projId || r.runId !== runId) throw new Error("Sai lượt chạy");
            setStale(false);
            setRun(current=>current?.projectId===projId && current.runId===runId && (current.revision??0)>(r.revision??0)?current:r);
        } catch {
            setStale(true);
        }
    }, []);

    const mediaUpdates = run?.steps.find(s=>s.stepId==="step_keyframes")?.logs
        ?.filter(line=>/Đã lưu chân dung|Dùng lại chân dung|references\.json/.test(line)).length;
    useEffect(()=>{
        if(!selectedId||!run||run.runId!==activeRunId)return;
        const ticket=projectRequest.current;
        let current=true;
        void fetchSwarmProject(selectedId).then(res=>{
            if(!current)return;
            const updated=(res.project??res) as SwarmProject;
            if(updated.id!==selectedId || ticket!==projectRequest.current)return;
            setProject(prev=>prev?.id===selectedId?{...prev,projectData:updated.projectData,inputs:updated.inputs}:prev);
        }).catch(()=>setStale(true));
        return ()=>{current=false};
    },[selectedId,activeRunId,run?.currentStepId,run?.status,mediaUpdates]);

    const hasActiveRun = !!project?.runs?.some(item=>item.runId===activeRunId);
    // SSE subscription + polling fallback for active run
    useEffect(() => {
        if (!selectedId || !activeRunId || !hasActiveRun) {
            ++runRequest.current;
            setRun(null);
            return;
        }
        void loadRun(selectedId, activeRunId);

        const sseUrl = `/api/swarm/projects/${encodeURIComponent(selectedId)}/runs/${encodeURIComponent(activeRunId)}/events`;
        let es: EventSource | null = null;
        try {
            es = new EventSource(sseUrl);
            const refresh = () => { void loadRun(selectedId, activeRunId); };
            ["step_start", "step_log", "step_artifact", "gate_waiting", "step_done", "run_done", "run_error"].forEach((evt) => {
                es?.addEventListener(evt, refresh);
            });
            let seq=0;
            es.onmessage = event=>{
                const payload=JSON.parse(event.data);
                if(payload.type==="snapshot") seq=0;
                if(payload.sequence && payload.sequence<=seq)return;
                seq=payload.sequence??seq;
                refresh();
            };
            es.onerror=()=>{void loadRun(selectedId,activeRunId)};
        } catch {
            // fallback to polling below
        }

        const timer = window.setInterval(() => {
            setRun((current) => {
                if (!current || current.status === "running" || current.status==="queued" || current.status === "pending" || current.status === "waiting_gate") {
                    void loadRun(selectedId, activeRunId);
                }
                return current;
            });
        }, 4000);

        return () => {
            ++runRequest.current;
            es?.close();
            window.clearInterval(timer);
        };
    }, [selectedId, activeRunId, hasActiveRun, loadRun]);

    const handlePickSaveFolder = async () => {
        setPickingFolder(true);
        try {
            const res = await pickSwarmFolder();
            if (!res.cancelled && res.path) {
                setNewSaveDir(res.path);
            }
        } catch (err) {
            toast.error(`Không thể mở hộp thoại chọn thư mục: ${err instanceof Error ? err.message : String(err)}`, workbenchMessageOptions.error);
        } finally {
            setPickingFolder(false);
        }
    };

    const handleCreateProject = async () => {
        if (!newName.trim() || !newPackId) return;
        setCreating(true);
        try {
            const res = await createSwarmProject({
                name: newName.trim(),
                packId: newPackId,
                mode: newMode,
                ...(newSaveDir.trim() ? { saveDir: newSaveDir.trim() } : {}),
            });
            const created = (res.project ?? res) as SwarmProject;
            toast.success(`Đã tạo dự án "${created.name}"`, workbenchMessageOptions.success);
            setCreateOpen(false);
            setNewName("");
            setNewSaveDir("");
            await loadProjectsAndCatalog();
            if (created.id) setSelectedId(created.id);
        } catch (err) {
            toast.error(`Tạo dự án thất bại: ${err instanceof Error ? err.message : String(err)}`, workbenchMessageOptions.error);
        } finally {
            setCreating(false);
        }
    };

    const handleDeleteProject = async (id: string) => {
        try {
            await deleteSwarmProject(id);
            toast.success("Đã xóa dự án", workbenchMessageOptions.success);
            if (selectedId === id) setSelectedId(null);
            await loadProjectsAndCatalog();
        } catch (err) {
            toast.error(`Không thể xóa dự án: ${err instanceof Error ? err.message : String(err)}`, workbenchMessageOptions.error);
        }
    };

    const handleModeToggle = async (mode: "auto" | "gated") => {
        if (!project || project.mode === mode) return;
        try {
            await updateSwarmProject(project.id, { mode });
            setProject(prev => prev?.id === project.id ? {...prev, mode} : prev);
            toast.success(`Đã chuyển chế độ sang ${mode === "auto" ? "Tự động 100%" : "Duyệt tại Gate"}`, workbenchMessageOptions.success);
        } catch (err) {
            toast.error(`Cập nhật thất bại: ${err instanceof Error ? err.message : String(err)}`, workbenchMessageOptions.error);
        }
    };

    const openMuseConfig = () => {
        if (!project) return;
        setOverridesDraft({ ...(project.museOverrides ?? {}) });
        setConfigOpen(true);
    };

    const handleSaveMuseConfig = async () => {
        if (!project) return;
        setSavingConfig(true);
        try {
            await updateSwarmProject(project.id, { museOverrides: overridesDraft });
            setProject(prev => prev?.id === project.id ? {...prev, museOverrides: overridesDraft} : prev);
            toast.success("Đã lưu cấu hình API Muse theo từng Agent", workbenchMessageOptions.success);
            setConfigOpen(false);
        } catch (err) {
            toast.error(`Lưu cấu hình thất bại: ${err instanceof Error ? err.message : String(err)}`, workbenchMessageOptions.error);
        } finally {
            setSavingConfig(false);
        }
    };

    const handleUploadFiles = async (files: FileList | File[]) => {
        if (!project) return;
        const arr = Array.from(files).filter((f) => f.type.startsWith("image/"));
        if (!arr.length) return;
        for (const file of arr) {
            const dataUrl = await new Promise<string>((resolve, reject) => {
                const reader = new FileReader();
                reader.onload = () => resolve(String(reader.result || ""));
                reader.onerror = () => reject(new Error("Đọc file thất bại"));
                reader.readAsDataURL(file);
            });
            try {
                await uploadSwarmInput(project.id, file.name, dataUrl);
            } catch (err) {
                toast.error(`Tải lên ${file.name} thất bại: ${err instanceof Error ? err.message : String(err)}`, workbenchMessageOptions.error);
            }
        }
        toast.success(`Đã tải lên ${arr.length} ảnh tham chiếu`, workbenchMessageOptions.success);
        await loadSelectedProject(project.id);
    };

    const handleDeleteInput = async (filename: string) => {
        if (!project) return;
        try {
            await deleteSwarmInput(project.id, filename);
            await loadSelectedProject(project.id);
        } catch (err) {
            toast.error(`Không thể xóa ảnh: ${err instanceof Error ? err.message : String(err)}`, workbenchMessageOptions.error);
        }
    };

    const control = async (action:"pause"|"resume"|"recover")=>{
        if(!run)return;
        try{
            await runCommand(run,action);
            toast.success(action==="pause"?"Sẽ dừng trước bước kế tiếp":"Đã tiếp tục");
        }catch(err){toast.error(String(err))}
        await loadRun(run.projectId,run.runId);
    };
    const handleStartRun = async () => {
        if (!project || !runBrief.trim()) return;
        setStartingRun(true);
        try {
            const res = await startSwarmRun(project.id, {
                title: runTitle.trim() || `Tập mới (${new Date().toLocaleTimeString("vi-VN", { hour: "2-digit", minute: "2-digit" })})`,
                commandId:crypto.randomUUID(),manual,priority,
                brief: runBrief.trim(),
                sceneCount,
                mode: project.mode,
                postEngine,
                ...(linkedSample ? { sampleVideoId: linkedSample.id } : {}),
            });
            const createdRunId = res.runId ?? res.run?.runId ?? null;
            toast.success("Đã khởi chạy quy trình Đa Agent", workbenchMessageOptions.success);
            await loadSelectedProject(project.id);
            if (createdRunId && currentProject.current===project.id) setActiveRunId(createdRunId);
        } catch (err) {
            toast.error(`Khởi chạy thất bại: ${err instanceof Error ? err.message : String(err)}`, workbenchMessageOptions.error);
        } finally {
            setStartingRun(false);
        }
    };

    const handleGateDecision = async (stepId: string, decision: "approve" | "reject") => {
        if (!project || !activeRunId) return;
        setGateBusy(stepId);
        try {
            await decideSwarmGate(project.id, activeRunId, {
                stepId,
                decision,
                feedback: gateFeedback[stepId]?.trim() || undefined,
            });
            toast.success(decision === "approve" ? "Đã duyệt Gate — tiếp tục quy trình" : "Đã gửi yêu cầu làm lại", workbenchMessageOptions.success);
            await loadRun(project.id, activeRunId);
        } catch (err) {
            toast.error(`Thao tác Gate thất bại: ${err instanceof Error ? err.message : String(err)}`, workbenchMessageOptions.error);
        } finally {
            setGateBusy(null);
        }
    };

    const handleRerunStep = async (
        stepId: string,
        opts: { downstream: boolean; feedback?: string; editedContent?: string; skipCurrent?: boolean },
    ) => {
        if (!project || !activeRunId) return;
        setRerunningStepId(stepId);
        try {
            await rerunSwarmStep(project.id, activeRunId, stepId, opts);
            toast.success(
                opts.skipCurrent
                    ? "Đã lưu nội dung chỉnh sửa và chạy tiếp các bước sau"
                    : opts.downstream
                        ? "Đang chạy lại từ bước này và tiếp tục các bước sau"
                        : "Đang chạy lại riêng bước này",
                workbenchMessageOptions.success,
            );
            setEditStepId(null);
            setVideoError(false);
            await loadRun(project.id, activeRunId);
        } catch (err) {
            toast.error(`Chạy lại bước thất bại: ${err instanceof Error ? err.message : String(err)}`, workbenchMessageOptions.error);
        } finally {
            setRerunningStepId(null);
        }
    };

    const handleLoadStepJson = async (step: SwarmStepRun) => {
        if (!project) return;
        const jsonArt = step.artifacts?.find((a) => a.path.toLowerCase().endsWith(".json"));
        if (!jsonArt) {
            toast.info("Bước này chưa có tệp JSON để chỉnh sửa trực tiếp.", workbenchMessageOptions.info);
            return;
        }
        try {
            const res = await fetch(swarmFileUrl(project.id, jsonArt.path, { v: Date.now() }));
            if (!res.ok) throw new Error(`HTTP ${res.status}`);
            const text = await res.text();
            setStepEditedJson((prev) => ({ ...prev, [step.stepId]: text }));
        } catch (err) {
            toast.error(`Không đọc được JSON: ${err instanceof Error ? err.message : String(err)}`, workbenchMessageOptions.error);
        }
    };

    const handleCancelRun = async () => {
        if (!project || !activeRunId) return;
        try {
            if(!run)return;
            await runCommand(run,"cancel");
            toast.success("Đã dừng lượt chạy Đa Agent", workbenchMessageOptions.success);
            await loadRun(project.id, activeRunId);
        } catch (err) {
            toast.error(`Không thể dừng: ${err instanceof Error ? err.message : String(err)}`, workbenchMessageOptions.error);
        }
    };

    // Collect & deduplicate all artifacts across run & steps (keeping latest entry per normalized path)
    const allArtifacts = useMemo(() => {
        if (!run) return [] as SwarmArtifact[];
        const map = new Map<string, SwarmArtifact>();
        const put = (a: SwarmArtifact) => {
            const norm = a.path.replace(/\\/g, "/").replace(/^\/+/, "");
            map.set(norm, { ...a, path: norm });
        };
        for (const a of run.artifacts ?? []) put(a);
        for (const step of run.steps ?? []) {
            for (const a of step.artifacts ?? []) put(a);
        }
        return [...map.values()];
    }, [run]);

    const finalVideoPath = useMemo(() => {
        if (run?.finalVideo) return run.finalVideo.replace(/\\/g, "/").replace(/^\/+/, "");
        const match = allArtifacts.find((a) => a.path.toLowerCase().endsWith("/final.mp4") || a.path.toLowerCase() === "final.mp4");
        return match?.path ?? null;
    }, [run, allArtifacts]);

    useEffect(() => {
        setVideoError(false);
    }, [finalVideoPath, run?.updatedAt]);

    const videoArtifacts = useMemo(() => allArtifacts.filter((a) => a.kind === "video" || isVideoPath(a.path)), [allArtifacts]);
    const imageArtifacts = useMemo(() => allArtifacts.filter((a) => a.kind === "image" || isImagePath(a.path)), [allArtifacts]);

    const workflowSteps: SwarmStepRun[] = useMemo(() => {
        if (run?.steps?.length) return run.steps;
        return (project?.workflow?.steps ?? []).map((s) => ({
            stepId: s.id,
            name: s.name || s.id,
            type: s.type,
            agentId: s.agentId,
            agentName: project?.workflow?.agents?.find((a) => a.id === s.agentId)?.name,
            status: "pending",
        }));
    }, [run, project]);

    const isRunActive = run?.status==="queued" || run?.status === "running" || run?.status === "pending" || run?.status === "waiting_gate";

    return (
        <div className="flex h-full min-h-0 flex-col bg-background text-foreground lg:flex-row">
            {/* Left Sidebar: Projects */}
            <div className="flex flex-wrap gap-2 border-b border-border p-2 lg:hidden">
                <select className="min-w-0 flex-1 rounded-md border border-border bg-background p-2 text-sm" aria-label="Dự án" value={selectedId||""} onChange={e=>setSelectedId(e.target.value)}>
                    {projects.map(p=><option key={p.id} value={p.id}>{p.name}</option>)}
                </select>
                <Button size="sm" variant="outline" onClick={()=>setCreateOpen(true)}>Tạo mới</Button>
                <Button size="sm" variant="outline" onClick={()=>navigate("/cast")}>Nhân vật</Button>
            </div>
            <aside className="hidden w-[270px] shrink-0 flex-col border-r border-border bg-card/40 lg:flex">
                <div className="flex items-center justify-between border-b border-border px-4 py-3.5">
                    <div className="flex items-center gap-2">
                        <Workflow className="size-4 text-primary" />
                        <span className="text-sm font-semibold">Dự án Đa Agent</span>
                    </div>
                    <Button type="button" size="xs" onClick={() => setCreateOpen(true)}>
                        <Plus className="size-3.5" />
                        <span>Tạo mới</span>
                    </Button>
                </div>

                <input aria-label="Tìm dự án" placeholder="Tìm dự án" className="mx-3 mt-3 rounded-lg border border-border bg-background px-3 py-2 text-sm" value={projectQuery} onChange={e=>setProjectQuery(e.target.value)}/>
                <div className="thin-scrollbar min-h-0 flex-1 space-y-1.5 overflow-y-auto p-3">
                    {loadingList ? (
                        <div className="flex items-center justify-center gap-2 py-8 text-xs text-muted-foreground">
                            <LoaderCircle className="size-3.5 animate-spin" /> Đang tải…
                        </div>
                    ) : !projects.length ? (
                        <div className="rounded-xl border border-dashed border-border p-4 text-center text-xs text-muted-foreground">
                            <p>Chưa có dự án Đa Agent nào.</p>
                            <Button type="button" variant="outline" size="xs" className="mt-3" onClick={() => setCreateOpen(true)}>
                                <Plus className="size-3.5" /> Tạo dự án đầu tiên
                            </Button>
                        </div>
                    ) : (
                        projects.filter(p=>p.name.toLowerCase().includes(projectQuery.toLowerCase())).map((p) => {
                            const active = p.id === selectedId;
                            return (
                                <div
                                    key={p.id}
                                    onClick={() => setSelectedId(p.id)}
                                    className={cn(
                                        "group flex cursor-pointer items-start justify-between gap-2 rounded-xl border px-3 py-2.5 transition",
                                        active ? "border-primary/50 bg-primary/10" : "border-transparent hover:bg-foreground/[0.04]",
                                    )}
                                >
                                    <div className="min-w-0 flex-1">
                                        <p className="truncate text-sm font-medium">{p.name}</p>
                                        <div className="mt-1 flex flex-wrap items-center gap-1.5 text-[11px] text-muted-foreground">
                                            <span className="truncate rounded bg-muted px-1.5 py-0.5">{p.packName || p.packId}</span>
                                            <span>{p.mode === "auto" ? "Tự động" : "Gate"}</span>
                                        </div>
                                    </div>
                                    <button
                                        type="button"
                                        title="Xóa dự án"
                                        onClick={(e) => { e.stopPropagation(); void handleDeleteProject(p.id); }}
                                        className="rounded p-1 text-muted-foreground opacity-0 transition hover:bg-destructive/15 hover:text-destructive group-hover:opacity-100"
                                    >
                                        <Trash2 className="size-3.5" />
                                    </button>
                                </div>
                            );
                        })
                    )}
                </div>

                <div className="border-t border-border p-3">
                    <Button type="button" variant="outline" size="sm" className="w-full" onClick={() => navigate("/skill-store")}>
                        <Store className="size-4" />
                        <span>Mở Chợ Skill</span>
                    </Button>
                </div>
            </aside>

            {/* Main Workspace */}
            <main className="thin-scrollbar min-h-0 flex-1 overflow-y-auto">
                {!project && selectedId ? (
                    <div className="flex items-center gap-3 p-6 text-sm" role="status">
                        {projectError===selectedId ? <>Không đọc được dự án. <Button variant="outline" onClick={()=>void loadSelectedProject(selectedId)}>Thử lại</Button></> : "Đang tải hồ sơ dự án…"}
                    </div>
                ) : !project ? (
                    <div className="flex h-full flex-col items-center justify-center gap-3 p-8 text-center">
                        <Workflow className="size-10 text-muted-foreground" />
                        <h2 className="text-base font-semibold">Chọn hoặc tạo dự án Đa Agent</h2>
                        <p className="max-w-md text-xs text-muted-foreground">
                            Mỗi dự án sử dụng một Skill Pack từ Chợ Skill (như Phim Ngắn Nam Drama V52) để tự động điều phối đội ngũ Agent theo Pipeline chuẩn.
                        </p>
                        <div className="mt-2 flex gap-2">
                            <Button type="button" onClick={() => setCreateOpen(true)}>
                                <Plus className="size-4" /> Tạo dự án mới
                            </Button>
                            <Button type="button" variant="outline" onClick={() => navigate("/skill-store")}>
                                <Store className="size-4" /> Xem Chợ Skill
                            </Button>
                        </div>
                    </div>
                ) : (
                    <div className="mx-auto max-w-6xl space-y-5 p-3 sm:p-6">
                        {panel==="production"&&<Queue open={(id,rid)=>{setSelectedId(id);setActiveRunId(rid);}}/>}
                        {/* Project Header */}
                        <header className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-border bg-card p-4">
                            <div className="min-w-0">
                                <div className="flex flex-wrap items-center gap-2">
                                    <h1 className="truncate text-lg font-semibold">{project.name}</h1>
                                    <span className="rounded-full bg-primary/15 px-2.5 py-0.5 text-xs font-medium text-primary">
                                        {project.workflow?.name || project.packName || project.packId}
                                    </span>
                                </div>
                                <p className="mt-0.5 text-xs text-muted-foreground">
                                    {project.workflow?.agents?.length ?? 0} Agent · {project.workflow?.steps?.length ?? 0} bước Pipeline
                                </p>
                                {project.projectDir ? (
                                    <p className="mt-0.5 truncate font-mono text-[11px] text-muted-foreground/80" title={project.projectDir}>
                                        {project.projectDir}
                                    </p>
                                ) : null}
                            </div>

                            <div className="flex flex-wrap items-center gap-2">
                                <div className="flex rounded-lg border border-border bg-muted/50 p-0.5 text-xs">
                                    <button
                                        type="button"
                                        onClick={() => void handleModeToggle("gated")}
                                        className={cn(
                                            "rounded-md px-2.5 py-1 font-medium transition",
                                            project.mode === "gated" ? "bg-background text-foreground shadow-sm" : "text-muted-foreground",
                                        )}
                                    >
                                        Duyệt tại Gate
                                    </button>
                                    <button
                                        type="button"
                                        onClick={() => void handleModeToggle("auto")}
                                        className={cn(
                                            "rounded-md px-2.5 py-1 font-medium transition",
                                            project.mode === "auto" ? "bg-background text-foreground shadow-sm" : "text-muted-foreground",
                                        )}
                                    >
                                        Tự động 100%
                                    </button>
                                </div>

                                <Button type="button" variant="outline" size="sm" onClick={openMuseConfig}>
                                    <Settings2 className="size-4" />
                                    <span>Cấu hình API Muse</span>
                                </Button>
                                <Button type="button" variant="outline" size="sm" onClick={() => void openSwarmProjectFolder(project.id)}>
                                    <FolderOpen className="size-4" />
                                    <span>Mở thư mục</span>
                                </Button>
                            </div>
                        </header>

                        {panel!=="cast"&&<Production onReferences={brief=>setReferenceRequest({id:project.id,brief})} expanded={panel==="production"} key={"production-"+project.id+panel} project={project} run={run} openRun={async id=>{
                            await loadSelectedProject(project.id);
                            setActiveRunId(id);
                        }}/> }
                        {stale&&<p role="status" className="text-sm text-muted-foreground">Mất kết nối. Đang hiển thị dữ liệu đã lưu.</p>}
                        {panel==="swarm"&&<Team key={project.id} project={project} run={stale?null:run} save={async teamNames=>{
                            await updateSwarmProject(project.id,{teamNames});
                            await loadSelectedProject(project.id);
                        }}/> }
                        {/* Top Row: Project Data (Characters & Sample Videos) + New Run Form */}
                        <div className={panel==="cast"?"block":"grid grid-cols-1 gap-5 lg:grid-cols-12"}>
                            <ProjectDataPanel key={project.id} request={referenceRequest?.id===project.id?referenceRequest:undefined} clearRequest={()=>setReferenceRequest(undefined)}
                                run={run?.projectId===project.id && run.runId===activeRunId ? run : undefined}
                                project={project}
                                onRefresh={() => loadSelectedProject(project.id)}
                                onPreviewImage={(url) => setLightboxUrl(url)}
                                onApplySampleBrief={(brief, sampleVideoId, sampleName) => {
                                    setRunBrief(brief);
                                    setLinkedSample({ id: sampleVideoId, name: sampleName });
                                    toast.success(`Đã điền Brief từ video mẫu "${sampleName}"`, workbenchMessageOptions.success);
                                }}
                            />

                            {/* Start New Run Form */}
                            <section className={panel==="cast"?"hidden":"rounded-2xl border border-border bg-card p-4 lg:col-span-6"}>
                                <div className="flex items-center justify-between gap-2">
                                    <h2 className="text-sm font-semibold">Khởi chạy tập mới</h2>
                                    {project.packId==="nam-drama-muse-v52"&&<p className="text-xs text-muted-foreground">Tự lưu và dùng lại nhân vật, bối cảnh. Ảnh mẫu còn thiếu sẽ được tạo bằng API và có thể tính phí.</p>}
                                    {project.runs?.length ? (
                                        <select
                                            value={activeRunId ?? ""}
                                            onChange={(e) => setActiveRunId(e.target.value || null)}
                                            className="rounded-lg border border-border bg-background px-2.5 py-1 text-xs"
                                            aria-label="Chọn lượt chạy trước"
                                        >
                                            {project.runs.map((r) => (
                                                <option key={r.runId} value={r.runId}>
                                                    {r.title || r.runId} ({STATUS_META[r.status]?.label ?? r.status})
                                                </option>
                                            ))}
                                        </select>
                                    ) : null}
                                </div>

                                <div className="mt-3 space-y-3">
                                    {linkedSample ? (
                                        <div className="flex items-center justify-between gap-2 rounded-lg border border-primary/35 bg-primary/10 px-2.5 py-1.5 text-xs">
                                            <span className="truncate font-medium text-primary">
                                                🎬 Đang bám theo cấu trúc Video mẫu: {linkedSample.name}
                                            </span>
                                            <button
                                                type="button"
                                                title="Gỡ liên kết video mẫu"
                                                onClick={() => setLinkedSample(null)}
                                                className="rounded p-0.5 text-muted-foreground hover:text-foreground"
                                            >
                                                <X className="size-3.5" />
                                            </button>
                                        </div>
                                    ) : null}
                                    <Input
                                        value={runTitle}
                                        onChange={(e) => setRunTitle(e.target.value)}
                                        placeholder="Tiêu đề tập (VD: Tập 1 - Đối đầu phòng họp)"
                                    />
                                    <Textarea
                                        rows={3}
                                        value={runBrief}
                                        onChange={(e) => setRunBrief(e.target.value)}
                                        placeholder="Mô tả ý tưởng / Brief kịch bản, nhân vật, bối cảnh, cao trào..."
                                    />
                                    <div className="flex flex-wrap items-center justify-between gap-3">
                                        <div className="flex flex-wrap items-center gap-3 text-xs">
                                            <label className="flex items-center gap-1.5">
                                                <span className="text-muted-foreground">Số cảnh:</span>
                                                <input
                                                    type="number"
                                                    min={1}
                                                    max={12}
                                                    value={sceneCount}
                                                    onChange={(e) => setSceneCount(Math.max(1, Math.min(12, Number(e.target.value) || 3)))}
                                                    className="w-16 rounded-md border border-border bg-background px-2 py-1 text-center"
                                                />
                                            </label>
                                            <label className="flex items-center gap-1.5">
                                                <span className="text-muted-foreground">Hậu kỳ:</span>
                                                <select
                                                    value={postEngine}
                                                    onChange={(e) => setPostEngine(e.target.value as "ffmpeg" | "hyperframes")}
                                                    className="rounded-md border border-border bg-background px-2 py-1"
                                                >
                                                    <option value="ffmpeg">FFmpeg chuẩn V52</option>
                                                    <option value="hyperframes">HyperFrames</option>
                                                </select>
                                            </label>
                                        </div>

                                        <div className="flex flex-wrap items-center gap-2">
                                            <select aria-label="Ưu tiên" className="rounded-md border border-border bg-background p-1 text-xs" value={priority} onChange={e=>setPriority(Number(e.target.value))}>
                                                <option value={0}>Thấp</option><option value={1}>Bình thường</option><option value={2}>Ưu tiên</option>
                                            </select>
                                            <label className="text-xs"><input type="checkbox" checked={manual} onChange={e=>setManual(e.target.checked)}/> Từng bước</label>
                                            {isRunActive ? (
                                                <Button type="button" variant="destructive" size="sm" onClick={() => void handleCancelRun()}>
                                                    <Square className="size-3.5" /> Dừng chạy
                                                </Button>
                                            ) : null}
                                            <Button type="button" size="sm" disabled={startingRun || !runBrief.trim()} onClick={() => void handleStartRun()}>
                                                {startingRun ? <LoaderCircle className="size-4 animate-spin" /> : <Play className="size-4" />}
                                                <span>Bắt đầu chạy Đa Agent</span>
                                            </Button>
                                        </div>
                                    </div>
                                </div>
                            </section>
                        </div>

                        {(run?.status==="running"||run?.status==="queued") && <div className="flex items-center gap-3 text-sm">
                            {run.status==="queued"?"Đang chờ tài nguyên":"Bước đang chạy sẽ hoàn tất trước khi tạm dừng."}
                            <Button variant="outline" onClick={()=>void control("pause")}>Tạm dừng sau bước này</Button></div>}
                        {(run?.status==="interrupted"||run?.status==="paused") && run.currentStepId && <section className="rounded-xl border border-border bg-card p-4 text-sm">
                            Lượt chạy đang dừng. Kiểm tra tệp và tác vụ đã gửi trước khi khôi phục. Các cảnh chưa gửi có thể dùng hạn mức AI.
                            <Button className="ml-3" disabled={!!rerunningStepId} onClick={()=>void control(run.status==="paused"?"resume":"recover")}>Khôi phục và tiếp tục</Button>
                        </section>}
                        {run?.projectId===project.id && run.postEngine==="ffmpeg" && project.packId==="nam-drama-muse-v52" &&
                            <Scenes key={project.id+":"+run.runId} run={run} refresh={()=>loadRun(project.id,run.runId)}/>}
                        {/* Pinned Final Video Hero Card */}
                        {run && finalVideoPath ? (
                            <section className="overflow-hidden rounded-2xl border border-emerald-500/40 bg-card shadow-sm">
                                <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border bg-emerald-500/10 px-5 py-3">
                                    <div className="flex items-center gap-2 min-w-0">
                                        <span className="text-base" aria-hidden="true">🎬</span>
                                        <div className="min-w-0">
                                            <h2 className="truncate text-sm font-semibold text-foreground">
                                                Video thành phẩm (final.mp4) — {run.title}
                                            </h2>
                                            <p className="truncate text-[11px] text-muted-foreground">{finalVideoPath}</p>
                                        </div>
                                    </div>
                                    <div className="flex flex-wrap items-center gap-2">
                                        <Button
                                            type="button"
                                            variant="outline"
                                            size="xs"
                                            onClick={() => void openSwarmRunFolder(project.id, run.runId)}
                                        >
                                            <FolderOpen className="size-3.5" />
                                            <span>Mở thư mục tập này</span>
                                        </Button>
                                        <a
                                            href={swarmFileUrl(project.id, finalVideoPath, { download: true, v: run.updatedAt || run.runId })}
                                            download="final.mp4"
                                            className="inline-flex h-7 items-center gap-1.5 rounded-md bg-primary px-2.5 text-xs font-medium text-primary-foreground transition hover:opacity-90"
                                        >
                                            <Download className="size-3.5" />
                                            <span>Tải video về</span>
                                        </a>
                                    </div>
                                </div>
                                <div className="bg-black p-3">
                                    {videoError ? (
                                        <div className="flex flex-col items-center justify-center gap-2 py-10 text-center text-xs text-muted-foreground">
                                            <p>Trình duyệt tạm thời không giải mã được video này. Bạn có thể tải về hoặc mở trực tiếp bằng trình phát trên máy tính.</p>
                                            <div className="flex flex-wrap gap-2">
                                                <Button type="button" size="xs" variant="outline" onClick={() => void openSwarmRunFolder(project.id, run.runId)}>
                                                    <FolderOpen className="size-3.5" /> Mở bằng trình phát máy tính
                                                </Button>
                                                <Button type="button" size="xs" variant="ghost" onClick={() => setVideoError(false)}>
                                                    <RefreshCw className="size-3.5" /> Thử phát lại
                                                </Button>
                                            </div>
                                        </div>
                                    ) : (
                                        <video
                                            key={`${finalVideoPath}:${run.updatedAt || run.runId}`}
                                            controls
                                            playsInline
                                            preload="metadata"
                                            onError={() => setVideoError(true)}
                                            src={swarmFileUrl(project.id, finalVideoPath, { v: run.updatedAt || run.runId })}
                                            className="mx-auto max-h-[520px] w-full rounded-lg object-contain"
                                        />
                                    )}
                                </div>
                            </section>
                        ) : null}

                        {/* Realtime Dynamic Pipeline */}
                        <section className="rounded-2xl border border-border bg-card p-5">
                            <div className="flex flex-wrap items-center justify-between gap-2">
                                <div>
                                    <h2 className="text-sm font-semibold">
                                        Pipeline theo thời gian thực {run ? `— ${run.title}` : ""}
                                    </h2>
                                    <p className="text-xs text-muted-foreground">
                                        {run
                                            ? `Trạng thái: ${STATUS_META[run.status]?.label ?? run.status} · Chế độ: ${run.mode === "auto" ? "Tự động 100%" : "Duyệt tại Gate"}`
                                            : "Hiển thị tự động theo các bước định nghĩa trong workflow.json của Skill Pack."}
                                    </p>
                                </div>
                                {run ? (
                                    <Button type="button" variant="ghost" size="xs" onClick={() => void loadRun(project.id, run.runId)}>
                                        <RefreshCw className="size-3.5" /> Cập nhật
                                    </Button>
                                ) : null}
                            </div>

                            {run?.error ? (
                                <div className="mt-3 rounded-xl border border-destructive/40 bg-destructive/10 px-3.5 py-2.5 text-xs text-destructive">
                                    {run.error}
                                </div>
                            ) : null}

                            <div className="mt-4 space-y-3">
                                {workflowSteps.map((step, idx) => {
                                    const meta = STATUS_META[step.status] ?? STATUS_META.pending;
                                    const logsOpen = Boolean(expandedLogs[step.stepId] || step.status === "running" || step.status === "failed");
                                    return (
                                        <div
                                            key={step.stepId}
                                            className={cn(
                                                "rounded-xl border p-4 transition",
                                                step.status === "waiting_gate"
                                                    ? "border-amber-500/60 bg-amber-500/5"
                                                    : step.status === "running"
                                                        ? "border-blue-500/50 bg-blue-500/5"
                                                        : "border-border bg-background/60",
                                            )}
                                        >
                                            <div className="flex flex-wrap items-center justify-between gap-2">
                                                <div className="flex items-center gap-3 min-w-0">
                                                    <span className="grid size-7 shrink-0 place-items-center rounded-full bg-foreground/[0.07] font-mono text-xs font-semibold">
                                                        {idx + 1}
                                                    </span>
                                                    <div className="min-w-0">
                                                        <div className="flex flex-wrap items-center gap-2">
                                                            <span className="font-medium text-sm">{step.name || step.stepId}</span>
                                                            <span className={cn("inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-medium", meta.badge)}>
                                                                {step.status === "running" ? <LoaderCircle className="size-3 animate-spin" /> : null}
                                                                {step.status === "completed" ? <CheckCircle2 className="size-3" /> : null}
                                                                {step.status === "failed" ? <XCircle className="size-3" /> : null}
                                                                {step.status === "waiting_gate" ? <ShieldAlert className="size-3" /> : null}
                                                                {meta.label}
                                                            </span>
                                                        </div>
                                                        <div className="mt-0.5 flex flex-wrap items-center gap-2 text-[11px] text-muted-foreground">
                                                            <span>Loại: {step.type}</span>
                                                            {step.agentName || step.agentId ? <span>· Agent: {step.agentName || step.agentId}</span> : null}
                                                            {step.durationMs ? <span className="inline-flex items-center gap-0.5"><Clock className="size-3" /> {formatDuration(step.durationMs)}</span> : null}
                                                            {step.retryCount ? <span>· Thử lại: {step.retryCount}</span> : null}
                                                        </div>
                                                    </div>
                                                </div>

                                                <div className="flex flex-wrap items-center gap-1.5">
                                                    {run && (step.status === "completed" || step.status === "failed" || step.status === "cancelled") ? (
                                                        <>
                                                            <Button
                                                                type="button"
                                                                variant="outline"
                                                                size="xs"
                                                                disabled={rerunningStepId === step.stepId}
                                                                onClick={() => void handleRerunStep(step.stepId, {
                                                                    downstream: true,
                                                                    feedback: stepFeedback[step.stepId]?.trim() || undefined,
                                                                })}
                                                            >
                                                                <RotateCcw className="size-3" />
                                                                <span>Chạy lại từ bước này</span>
                                                            </Button>
                                                            <Button
                                                                type="button"
                                                                variant="ghost"
                                                                size="xs"
                                                                disabled={rerunningStepId === step.stepId}
                                                                onClick={() => void handleRerunStep(step.stepId, {
                                                                    downstream: false,
                                                                    feedback: stepFeedback[step.stepId]?.trim() || undefined,
                                                                })}
                                                            >
                                                                <span>Chỉ chạy bước này</span>
                                                            </Button>
                                                            <Button
                                                                type="button"
                                                                variant={editStepId === step.stepId ? "secondary" : "ghost"}
                                                                size="xs"
                                                                onClick={() => setEditStepId((prev) => (prev === step.stepId ? null : step.stepId))}
                                                            >
                                                                <Pencil className="size-3" />
                                                                <span>Sửa & Chạy tiếp</span>
                                                            </Button>
                                                        </>
                                                    ) : null}
                                                    {step.logs?.length ? (
                                                        <Button
                                                            type="button"
                                                            variant="ghost"
                                                            size="xs"
                                                            onClick={() => setExpandedLogs((prev) => ({ ...prev, [step.stepId]: !logsOpen }))}
                                                        >
                                                            {logsOpen ? <ChevronDown className="size-3.5" /> : <ChevronRight className="size-3.5" />}
                                                            <span>Log ({step.logs.length})</span>
                                                        </Button>
                                                    ) : null}
                                                </div>
                                            </div>

                                            {step.status === "failed" ? (
                                                <div className="mt-2.5 flex flex-wrap items-center justify-between gap-2 rounded-xl border border-destructive/40 bg-destructive/10 px-3.5 py-2.5 text-xs text-destructive">
                                                    <div className="min-w-0 flex-1 space-y-0.5">
                                                        <p className="font-medium">{step.stepId==="gate_keyframes" && step.error?.startsWith("QC chưa đạt:")
                                                            ? "Gate 1 chưa duyệt ảnh đầu vào. Xem lỗi từng cảnh trước khi chạy lại. Các lượt tạo mới có thể tốn phí."
                                                            : "Bước này bị lỗi — bạn có thể sửa ghi chú rồi bấm “Chạy lại từ bước này” để tiếp tục mà không cần chạy lại từ bước 1."}</p>
                                                        {step.error ? <p className="opacity-90">{step.error}</p> : null}
                                                    </div>
                                                    <div className="flex shrink-0 items-center gap-1.5">
                                                        <Button
                                                            type="button"
                                                            size="xs"
                                                            variant="outline"
                                                            onClick={() => setEditStepId(step.stepId)}
                                                        >
                                                            <Pencil className="size-3" /> Sửa ghi chú
                                                        </Button>
                                                        <Button
                                                            type="button"
                                                            size="xs"
                                                            disabled={rerunningStepId === step.stepId}
                                                            onClick={() => void handleRerunStep(step.stepId, {
                                                                downstream: true,
                                                                feedback: stepFeedback[step.stepId]?.trim() || undefined,
                                                            })}
                                                        >
                                                            <RotateCcw className="size-3" /> Chạy lại từ bước này
                                                        </Button>
                                                    </div>
                                                </div>
                                            ) : step.error ? (
                                                <p className="mt-2 rounded-lg bg-destructive/10 px-3 py-2 text-xs text-destructive">{step.error}</p>
                                            ) : null}

                                            {/* Inline Edit & Continue Downstream Panel */}
                                            {editStepId === step.stepId ? (
                                                <div className="mt-3 space-y-2.5 rounded-xl border border-primary/35 bg-primary/5 p-3.5">
                                                    <div className="flex items-center justify-between gap-2">
                                                        <p className="text-xs font-medium">Ghi chú sửa cho Agent (chỉ chạy lại từ bước này, giữ nguyên các bước trước)</p>
                                                        {step.artifacts?.some((a) => a.path.toLowerCase().endsWith(".json")) ? (
                                                            <Button type="button" variant="ghost" size="xs" onClick={() => void handleLoadStepJson(step)}>
                                                                Tải & sửa JSON trực tiếp
                                                            </Button>
                                                        ) : null}
                                                    </div>
                                                    <Textarea
                                                        rows={2}
                                                        value={stepFeedback[step.stepId] ?? ""}
                                                        onChange={(e) => setStepFeedback((prev) => ({ ...prev, [step.stepId]: e.target.value }))}
                                                        placeholder="VD: Đổi cảnh 2 sang phòng bếp, lời thoại ngắn hơn, ánh sáng ấm hơn..."
                                                        className="bg-background text-xs"
                                                    />
                                                    {stepEditedJson[step.stepId] !== undefined ? (
                                                        <div className="space-y-1">
                                                            <label className="text-[11px] font-medium text-muted-foreground">Nội dung JSON đã chỉnh sửa</label>
                                                            <Textarea
                                                                rows={6}
                                                                value={stepEditedJson[step.stepId]}
                                                                onChange={(e) => setStepEditedJson((prev) => ({ ...prev, [step.stepId]: e.target.value }))}
                                                                className="bg-background font-mono text-[11px]"
                                                            />
                                                        </div>
                                                    ) : null}
                                                    <div className="flex flex-wrap gap-2">
                                                        <Button
                                                            type="button"
                                                            size="xs"
                                                            disabled={rerunningStepId === step.stepId}
                                                            onClick={() => void handleRerunStep(step.stepId, {
                                                                downstream: true,
                                                                feedback: stepFeedback[step.stepId]?.trim() || undefined,
                                                                editedContent: stepEditedJson[step.stepId] || undefined,
                                                            })}
                                                        >
                                                            <RotateCcw className="size-3" />
                                                            <span>Chạy lại từ bước này</span>
                                                        </Button>
                                                        <Button
                                                            type="button"
                                                            variant="outline"
                                                            size="xs"
                                                            disabled={rerunningStepId === step.stepId}
                                                            onClick={() => void handleRerunStep(step.stepId, {
                                                                downstream: false,
                                                                feedback: stepFeedback[step.stepId]?.trim() || undefined,
                                                                editedContent: stepEditedJson[step.stepId] || undefined,
                                                            })}
                                                        >
                                                            <span>Chỉ chạy bước này</span>
                                                        </Button>
                                                        {stepEditedJson[step.stepId] ? (
                                                            <Button
                                                                type="button"
                                                                variant="secondary"
                                                                size="xs"
                                                                disabled={rerunningStepId === step.stepId}
                                                                onClick={() => void handleRerunStep(step.stepId, {
                                                                    downstream: true,
                                                                    editedContent: stepEditedJson[step.stepId],
                                                                    skipCurrent: true,
                                                                })}
                                                            >
                                                                <span>Lưu JSON & Chạy các bước sau</span>
                                                            </Button>
                                                        ) : null}
                                                    </div>
                                                </div>
                                            ) : null}

                                            {/* Gate Approval Controls */}
                                            {step.status === "waiting_gate" ? (
                                                <div className="mt-3 space-y-2.5 rounded-xl border border-amber-500/40 bg-amber-500/10 p-3.5">
                                                    <p className="text-xs font-medium text-amber-400">
                                                        Cổng kiểm duyệt đang chờ bạn xác nhận kết quả trước khi đi tiếp.
                                                    </p>
                                                    <Input
                                                        value={gateFeedback[step.stepId] ?? ""}
                                                        onChange={(e) => setGateFeedback((prev) => ({ ...prev, [step.stepId]: e.target.value }))}
                                                        placeholder="Ghi chú sửa lỗi (tùy chọn nếu yêu cầu làm lại)..."
                                                        className="bg-background text-xs"
                                                    />
                                                    <div className="flex flex-wrap gap-2">
                                                        <Button
                                                            type="button"
                                                            size="sm"
                                                            disabled={gateBusy === step.stepId}
                                                            onClick={() => void handleGateDecision(step.stepId, "approve")}
                                                        >
                                                            <CheckCircle2 className="size-4" />
                                                            <span>Duyệt & Tiếp tục</span>
                                                        </Button>
                                                        <Button
                                                            type="button"
                                                            variant="outline"
                                                            size="sm"
                                                            disabled={gateBusy === step.stepId}
                                                            onClick={() => void handleGateDecision(step.stepId, "reject")}
                                                        >
                                                            <RotateCcw className="size-4" />
                                                            <span>Yêu cầu làm lại</span>
                                                        </Button>
                                                    </div>
                                                </div>
                                            ) : null}

                                            {/* Collapsible Live Logs */}
                                            {logsOpen && step.logs?.length ? (
                                                <pre className="thin-scrollbar mt-3 max-h-48 overflow-auto whitespace-pre-wrap rounded-lg bg-muted/60 p-3 font-mono text-[11px] leading-relaxed text-muted-foreground">
                                                    {step.logs.join("\n")}
                                                </pre>
                                            ) : null}
                                        </div>
                                    );
                                })}
                            </div>
                        </section>

                        {/* Artifact Viewer */}
                        {allArtifacts.length > 0 ? (
                            <section className="rounded-2xl border border-border bg-card p-5 space-y-4">
                                <div className="flex items-center gap-2">
                                    <Film className="size-4 text-primary" />
                                    <h2 className="text-sm font-semibold">Sản phẩm & Tài liệu đầu ra ({allArtifacts.length})</h2>
                                </div>

                                {videoArtifacts.length > 0 ? (
                                    <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
                                        {videoArtifacts.map((v) => (
                                            <div key={v.path} className="overflow-hidden rounded-xl border border-border bg-black">
                                                <video
                                                    controls
                                                    playsInline
                                                    preload="metadata"
                                                    src={swarmFileUrl(project.id, v.path, { v: run?.updatedAt || run?.runId })}
                                                    className="max-h-[460px] w-full object-contain"
                                                />
                                                <div className="flex items-center justify-between bg-card px-3 py-2 text-xs">
                                                    <span className="truncate font-medium">{v.label || v.name || v.path}</span>
                                                    <a
                                                        href={swarmFileUrl(project.id, v.path, { download: true, v: run?.updatedAt || run?.runId })}
                                                        download
                                                        className="shrink-0 text-primary hover:underline"
                                                    >
                                                        Tải về
                                                    </a>
                                                </div>
                                            </div>
                                        ))}
                                    </div>
                                ) : null}

                                {imageArtifacts.length > 0 ? (
                                    <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 md:grid-cols-4">
                                        {imageArtifacts.map((img) => {
                                            const url = swarmFileUrl(project.id, img.path);
                                            return (
                                                <div key={img.path} className="overflow-hidden rounded-xl border border-border bg-muted/30">
                                                    <img
                                                        src={url}
                                                        alt={img.label || img.name || img.path}
                                                        className="aspect-[9/14] w-full cursor-zoom-in object-cover"
                                                        onClick={() => setLightboxUrl(url)}
                                                    />
                                                    <p className="truncate px-2.5 py-1.5 text-[11px] text-muted-foreground">
                                                        {img.label || img.name || img.path.split("/").pop()}
                                                    </p>
                                                </div>
                                            );
                                        })}
                                    </div>
                                ) : null}
                            </section>
                        ) : null}
                    </div>
                )}
            </main>

            {/* Create Project Modal */}
            <Dialog.Root open={createOpen} onOpenChange={(open) => { if (!creating) setCreateOpen(open); }}>
                <Dialog.Portal>
                    <Dialog.Overlay className="fixed inset-0 z-[1100] bg-black/55 backdrop-blur-[1px]" />
                    <Dialog.Content className="fixed left-1/2 top-1/2 z-[1100] w-[min(460px,calc(100vw-32px))] -translate-x-1/2 -translate-y-1/2 rounded-2xl border border-border bg-popover p-6 text-popover-foreground shadow-2xl outline-none">
                        <Dialog.Title className="text-base font-semibold">Tạo dự án Đa Agent mới</Dialog.Title>
                        <Dialog.Description className="mt-1 text-xs text-muted-foreground">
                            Chọn một Skill Pack đã cài từ Chợ Skill để khởi tạo không gian làm việc riêng.
                        </Dialog.Description>

                        <div className="mt-4 space-y-3.5">
                            <div className="space-y-1">
                                <label className="text-xs font-medium">Tên dự án</label>
                                <Input
                                    value={newName}
                                    onChange={(e) => setNewName(e.target.value)}
                                    placeholder="VD: Series Drama Minh & Lan"
                                    autoFocus
                                />
                            </div>

                            <div className="space-y-1">
                                <label className="text-xs font-medium">Skill Pack đã cài</label>
                                <select
                                    value={newPackId}
                                    onChange={(e) => setNewPackId(e.target.value)}
                                    className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm"
                                >
                                    {!installedPacks.length ? <option value="">(Chưa có Skill Pack nào được cài)</option> : null}
                                    {installedPacks.map((p) => (
                                        <option key={p.id} value={p.id}>
                                            {p.name} ({p.agentCount ?? p.agents?.length ?? 0} Agent)
                                        </option>
                                    ))}
                                </select>
                            </div>

                            <div className="space-y-1">
                                <label className="text-xs font-medium">Thư mục lưu dự án</label>
                                <div className="flex items-center gap-1.5">
                                    <Input
                                        value={newSaveDir}
                                        onChange={(e) => setNewSaveDir(e.target.value)}
                                        placeholder="Mặc định (studio/projects/swarms/)"
                                        className="flex-1 font-mono text-xs"
                                    />
                                    {newSaveDir ? (
                                        <Button
                                            type="button"
                                            variant="ghost"
                                            size="icon-sm"
                                            title="Đặt lại về thư mục mặc định"
                                            onClick={() => setNewSaveDir("")}
                                        >
                                            <X className="size-3.5" />
                                        </Button>
                                    ) : null}
                                    <Button
                                        type="button"
                                        variant="outline"
                                        size="sm"
                                        disabled={pickingFolder}
                                        onClick={() => void handlePickSaveFolder()}
                                    >
                                        {pickingFolder ? <LoaderCircle className="size-3.5 animate-spin" /> : <FolderOpen className="size-3.5" />}
                                        <span>Chọn thư mục...</span>
                                    </Button>
                                </div>
                            </div>

                            <div className="space-y-1">
                                <label className="text-xs font-medium">Chế độ chạy mặc định</label>
                                <div className="grid grid-cols-2 gap-2">
                                    {([
                                        ["gated", "Duyệt tại Gate"],
                                        ["auto", "Tự động 100%"],
                                    ] as const).map(([mode, label]) => (
                                        <button
                                            key={mode}
                                            type="button"
                                            onClick={() => setNewMode(mode)}
                                            className={cn(
                                                "rounded-lg border px-3 py-2 text-xs font-medium transition",
                                                newMode === mode ? "border-primary bg-primary/15 text-foreground" : "border-border text-muted-foreground",
                                            )}
                                        >
                                            {label}
                                        </button>
                                    ))}
                                </div>
                            </div>
                        </div>

                        <footer className="mt-6 flex justify-end gap-2">
                            <Button type="button" variant="outline" disabled={creating} onClick={() => setCreateOpen(false)}>Hủy</Button>
                            <Button type="button" disabled={creating || !newName.trim() || !newPackId} onClick={() => void handleCreateProject()}>
                                {creating ? "Đang tạo…" : "Tạo dự án"}
                            </Button>
                        </footer>
                    </Dialog.Content>
                </Dialog.Portal>
            </Dialog.Root>

            {/* Muse API Per-Agent Config Modal */}
            <Dialog.Root open={configOpen} onOpenChange={(open) => { if (!savingConfig) setConfigOpen(open); }}>
                <Dialog.Portal>
                    <Dialog.Overlay className="fixed inset-0 z-[1100] bg-black/55 backdrop-blur-[1px]" />
                    <Dialog.Content className="fixed left-1/2 top-1/2 z-[1100] flex max-h-[82vh] w-[min(640px,calc(100vw-32px))] -translate-x-1/2 -translate-y-1/2 flex-col rounded-2xl border border-border bg-popover text-popover-foreground shadow-2xl outline-none">
                        <div className="border-b border-border px-6 py-4">
                            <Dialog.Title className="text-base font-semibold">Cấu hình API Muse theo từng Agent</Dialog.Title>
                            <Dialog.Description className="mt-1 text-xs text-muted-foreground">
                                Để trống để dùng mặc định kênh Muse của Studio (http://127.0.0.1:18610/v1).
                            </Dialog.Description>
                        </div>

                        <div className="thin-scrollbar min-h-0 flex-1 space-y-3 overflow-y-auto px-6 py-4">
                            {(project?.workflow?.agents ?? []).map((ag) => {
                                const cur = overridesDraft[ag.id] ?? {};
                                const setField = (field: keyof SwarmMuseOverride, val: string) => {
                                    setOverridesDraft((prev) => ({
                                        ...prev,
                                        [ag.id]: {
                                            ...prev[ag.id],
                                            [field]: field === "temperature" ? (val === "" ? undefined : Number(val)) : (val || undefined),
                                        },
                                    }));
                                };
                                return (
                                    <div key={ag.id} className="rounded-xl border border-border bg-card p-3.5 space-y-2">
                                        <p className="text-xs font-semibold">
                                            {ag.name} <span className="font-mono text-[11px] font-normal text-muted-foreground">({ag.id})</span>
                                        </p>
                                        <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                                            <Input
                                                value={cur.baseUrl ?? ""}
                                                onChange={(e) => setField("baseUrl", e.target.value)}
                                                placeholder="Base URL (mặc định MuseRouter)"
                                                className="h-8 text-xs"
                                            />
                                            <Input
                                                type="password"
                                                value={cur.apiKey ?? ""}
                                                onChange={(e) => setField("apiKey", e.target.value)}
                                                placeholder="API Key (tùy chọn)"
                                                className="h-8 text-xs"
                                            />
                                            {project?.packId==="nam-drama-muse-v52" && ["director","producer"].includes(ag.id) ? (
                                                <label className="space-y-1 text-xs">
                                                    <span>{ag.id==="director" ? "Ảnh nguồn" : "Video"}</span>
                                                    <select className="h-8 w-full rounded border border-border bg-background px-2"
                                                        value={cur.model ?? ""} onChange={e=>setField("model",e.target.value)}>
                                                        <option value="">Mặc định (V52 cũ)</option>
                                                        <option value={ag.id==="director"?"muse-image-2.0":"muse-video-2.0"}>
                                                            {ag.id==="director"?"Muse Image 2":"Muse Video 2"} · cần Router xác minh
                                                        </option>
                                                        {cur.model && cur.model!==(ag.id==="director"?"muse-image-2.0":"muse-video-2.0") &&
                                                            <option value={cur.model}>{cur.model}</option>}
                                                    </select>
                                                    <span className="block text-muted-foreground">V2 chỉ dành cho lượt Auto/FFmpeg từ gói mới. Nếu chưa xác minh, dừng trước khi tạo; không dùng V1 thay thế.</span>
                                                </label>
                                            ) : <Input
                                                value={cur.model ?? ""}
                                                onChange={(e) => setField("model", e.target.value)}
                                                placeholder={`Model (mặc định ${ag.defaultModel || "muse-chat"})`}
                                                className="h-8 text-xs"
                                            />}
                                            {ag.id==="producer" && cur.model==="muse-video-2.0" &&
                                                <label className="space-y-1 text-xs">
                                                    <span>Ưu tiên theo cảnh, không đảm bảo chi phí</span>
                                                    <select className="h-8 w-full rounded border border-border bg-background px-2"
                                                        value={cur.shotProfile??"balanced"} onChange={e=>setField("shotProfile",e.target.value)}>
                                                        <option value="balanced">Cân bằng · 8–15 giây</option>
                                                        <option value="economy">Tiết kiệm · 15–30 giây</option>
                                                        <option value="quality">Chất lượng cao · 4–10 giây</option>
                                                    </select>
                                                </label>}
                                            <Input
                                                type="number"
                                                step="0.1"
                                                min="0"
                                                max="2"
                                                value={cur.temperature ?? ""}
                                                onChange={(e) => setField("temperature", e.target.value)}
                                                placeholder={`Temperature (mặc định ${ag.temperature ?? 0.7})`}
                                                className="h-8 text-xs"
                                            />
                                        </div>
                                    </div>
                                );
                            })}
                        </div>

                        <footer className="flex justify-end gap-2 border-t border-border px-6 py-3.5">
                            <Button type="button" variant="outline" disabled={savingConfig} onClick={() => setConfigOpen(false)}>Hủy</Button>
                            <Button type="button" disabled={savingConfig} onClick={() => void handleSaveMuseConfig()}>
                                {savingConfig ? "Đang lưu…" : "Lưu cấu hình"}
                            </Button>
                        </footer>
                    </Dialog.Content>
                </Dialog.Portal>
            </Dialog.Root>

            {/* Lightbox */}
            {lightboxUrl ? (
                <div
                    className="fixed inset-0 z-[1200] flex items-center justify-center bg-black/85 p-6"
                    onClick={() => setLightboxUrl(null)}
                >
                    <img src={lightboxUrl} alt="Xem trước" className="max-h-full max-w-full rounded-xl object-contain shadow-2xl" />
                </div>
            ) : null}
        </div>
    );
}
