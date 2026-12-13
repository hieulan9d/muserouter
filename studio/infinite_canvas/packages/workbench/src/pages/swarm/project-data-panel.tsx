import { useEffect, useRef, useState } from "react";
import { Dialog } from "radix-ui";
import { toast } from "sonner";
import {
    ChevronDown,
    ChevronRight,
    Film,
    ImagePlus,
    LoaderCircle,
    Pencil,
    Plus,
    Search,
    Sparkles,
    Trash2,
    Upload,
    UserRound,
    X,
} from "lucide-react";
import { Button } from "@infinite-canvas/plugin-sdk/ui/button";
import { Input } from "@infinite-canvas/plugin-sdk/ui/input";
import { Textarea } from "@infinite-canvas/plugin-sdk/ui/textarea";
import { cn } from "@infinite-canvas/plugin-sdk/ui/utils";
import { workbenchMessageOptions } from "@workbench/components/ui/sonner";
import {
    analyzeSwarmSampleVideo,
    deleteSwarmCharacter,
    deleteSwarmInput,
    deleteSwarmSampleVideo,
    generateSwarmCharacters,
    saveSwarmCharacter,
    swarmFileUrl,
    uploadSwarmInput,
    uploadSwarmSampleVideo,
    type SwarmCharacterProfile,
    type SwarmProject,
    type SwarmSampleVideoItem,
} from "@workbench/services/api/swarm";

export function ProjectDataPanel({
    request,clearRequest,
    project,
    onRefresh,
    onPreviewImage,
    onApplySampleBrief,
}: {
    request?:{brief:string}; clearRequest:()=>void;
    project: SwarmProject;
    onRefresh: () => Promise<void>;
    onPreviewImage: (url: string) => void;
    onApplySampleBrief: (brief: string, sampleVideoId: string, sampleName: string) => void;
}) {
    const [tab, setTab] = useState<"characters" | "sampleVideos">("characters");
    const characters = project.projectData?.characters ?? [];
    const sampleVideos = project.projectData?.sampleVideos ?? [];
    const rawInputs = project.inputs ?? [];

    // Character Add/Edit Modal
    const [charModalOpen, setCharModalOpen] = useState(false);
    const [editingCharId, setEditingCharId] = useState<string | undefined>(undefined);
    const [charName, setCharName] = useState("");
    const [charRole, setCharRole] = useState("");
    const [charAge, setCharAge] = useState("");
    const [charAppearance, setCharAppearance] = useState("");
    const [charOutfit, setCharOutfit] = useState("");
    const [charVoice, setCharVoice] = useState("");
    const [charNotes, setCharNotes] = useState("");
    const [locks,setLocks]=useState<string[]>([]);
    const [views,setViews]=useState<{angle?:string;body?:string}>({});
    const [existingViews,setExistingViews]=useState<{angle?:string;body?:string}>({});
    const [charImage, setCharImage] = useState<{ filename: string; dataUrl: string } | null>(null);
    const [savingChar, setSavingChar] = useState(false);
    const charFileRef = useRef<HTMLInputElement>(null);

    // AI Character Generator Modal
    const [aiCharOpen, setAiCharOpen] = useState(false);
    const [aiPrompt, setAiPrompt] = useState("");
    const [background,setBackground]=useState("");
    useEffect(()=>{
        if(request){
            setAiPrompt(request.brief);
            setAiCharOpen(true);
            clearRequest();
        }
    },[request,clearRequest]);
    const [aiCount, setAiCount] = useState(2);
    const [generatingChars, setGeneratingChars] = useState(false);

    // Raw inputs collapsible
    const [rawInputsOpen, setRawInputsOpen] = useState(false);
    const rawInputRef = useRef<HTMLInputElement>(null);

    // Sample Videos state
    const [uploadingVideo, setUploadingVideo] = useState(false);
    const [analyzingId, setAnalyzingId] = useState<string | null>(null);
    const [userGoals, setUserGoals] = useState<Record<string, string>>({});
    const sampleFileRef = useRef<HTMLInputElement>(null);

    const openNewCharModal = () => {
        setViews({});setExistingViews({});setLocks(["appearance","outfit"]);
        setEditingCharId(undefined);
        setCharName("");
        setCharRole("");
        setCharAge("");
        setCharAppearance("");
        setCharOutfit("");
        setCharVoice("");
        setCharNotes("");
        setCharImage(null);
        setCharModalOpen(true);
    };

    const openEditCharModal = (c: SwarmCharacterProfile) => {
        setViews({});setExistingViews(c.views??{});setLocks(c.locks??["appearance","outfit"]);
        setEditingCharId(c.id);
        setCharName(c.name || "");
        setCharRole(c.role || "");
        setCharAge(c.age !== undefined ? String(c.age) : "");
        setCharAppearance(c.appearance || "");
        setCharOutfit(c.outfit || "");
        setCharVoice(c.voice || "");
        setCharNotes(c.notes || "");
        setCharImage(null);
        setCharModalOpen(true);
    };

    const handlePickCharImage = (file: File | null) => {
        if (!file || !file.type.startsWith("image/")) return;
        const reader = new FileReader();
        reader.onload = () => {
            setCharImage({ filename: file.name, dataUrl: String(reader.result || "") });
        };
        reader.readAsDataURL(file);
    };

    const handleSaveCharacter = async () => {
        if (!charName.trim()) return;
        setSavingChar(true);
        try {
            await saveSwarmCharacter(project.id, {
                id: editingCharId,views,locks,
                name: charName.trim(),
                role: charRole.trim() || undefined,
                age: charAge.trim() || undefined,
                appearance: charAppearance.trim() || undefined,
                outfit: charOutfit.trim() || undefined,
                voice: charVoice.trim() || undefined,
                notes: charNotes.trim() || undefined,
                ...(charImage ? { imageBase64: charImage.dataUrl, imageFilename: charImage.filename } : {}),
            });
            toast.success(editingCharId ? "Đã cập nhật hồ sơ nhân vật" : "Đã thêm nhân vật mới", workbenchMessageOptions.success);
            setCharModalOpen(false);
            await onRefresh();
        } catch (err) {
            toast.error(`Lưu nhân vật thất bại: ${err instanceof Error ? err.message : String(err)}`, workbenchMessageOptions.error);
        } finally {
            setSavingChar(false);
        }
    };

    const handleDeleteChar = async (c: SwarmCharacterProfile) => {
        try {
            await deleteSwarmCharacter(project.id, c.id);
            toast.success(`Đã xóa nhân vật "${c.name}"`, workbenchMessageOptions.success);
            await onRefresh();
        } catch (err) {
            toast.error(`Xóa thất bại: ${err instanceof Error ? err.message : String(err)}`, workbenchMessageOptions.error);
        }
    };

    const handleGenerateAiChars = async () => {
        if (!aiPrompt.trim()) return;
        setGeneratingChars(true);
        try {
            const res = await generateSwarmCharacters(project.id, { prompt: aiPrompt.trim(), count: aiCount,background });
            if(res.warning)toast.error(res.warning,workbenchMessageOptions.error);
            else toast.success("Đã lưu "+res.generated.length+" chân dung"+(res.backgroundSaved?" và 1 ảnh nền":"")+" vào dự án",workbenchMessageOptions.success);
            setBackground("");
            setAiCharOpen(false);
            setAiPrompt("");
            await onRefresh();
        } catch (err) {
            toast.error(`Tạo nhân vật AI thất bại: ${err instanceof Error ? err.message : String(err)}`, workbenchMessageOptions.error);
        } finally {
            setGeneratingChars(false);
        }
    };

    const handleUploadRawInputs = async (files: FileList | File[]) => {
        const arr = Array.from(files).filter((f) => f.type.startsWith("image/"));
        if (!arr.length) return;
        for (const file of arr) {
            const dataUrl = await new Promise<string>((resolve, reject) => {
                const reader = new FileReader();
                reader.onload = () => resolve(String(reader.result || ""));
                reader.onerror = () => reject(new Error("Đọc file thất bại"));
                reader.readAsDataURL(file);
            });
            await uploadSwarmInput(project.id, file.name, dataUrl);
        }
        toast.success(`Đã thêm ${arr.length} ảnh vào inputs/`, workbenchMessageOptions.success);
        await onRefresh();
    };

    const handleUploadSampleVideo = async (files: FileList | File[]) => {
        const arr = Array.from(files).filter((f) => f.type.startsWith("video/") || /\.(mp4|mov|webm|mkv)$/i.test(f.name));
        if (!arr.length) {
            toast.error("Vui lòng chọn file video (.mp4, .mov, .webm).", workbenchMessageOptions.error);
            return;
        }
        setUploadingVideo(true);
        try {
            for (const file of arr) {
                await uploadSwarmSampleVideo(project.id, file);
            }
            toast.success(`Đã tải lên ${arr.length} video mẫu`, workbenchMessageOptions.success);
            await onRefresh();
        } catch (err) {
            toast.error(`Tải video mẫu thất bại: ${err instanceof Error ? err.message : String(err)}`, workbenchMessageOptions.error);
        } finally {
            setUploadingVideo(false);
        }
    };

    const handleAnalyzeSample = async (item: SwarmSampleVideoItem) => {
        setAnalyzingId(item.id);
        try {
            await analyzeSwarmSampleVideo(project.id, item.id, {
                userGoal: userGoals[item.id]?.trim() || undefined,
            });
            toast.success(`Đã phân tích xong video mẫu "${item.filename}"`, workbenchMessageOptions.success);
            await onRefresh();
        } catch (err) {
            toast.error(`Phân tích video thất bại: ${err instanceof Error ? err.message : String(err)}`, workbenchMessageOptions.error);
        } finally {
            setAnalyzingId(null);
        }
    };

    const handleDeleteSample = async (item: SwarmSampleVideoItem) => {
        try {
            await deleteSwarmSampleVideo(project.id, item.id);
            toast.success("Đã xóa video mẫu", workbenchMessageOptions.success);
            await onRefresh();
        } catch (err) {
            toast.error(`Không thể xóa video mẫu: ${err instanceof Error ? err.message : String(err)}`, workbenchMessageOptions.error);
        }
    };

    const resolveCharImageUrl = (c: SwarmCharacterProfile) => {
        if (c.imageUrl) return c.imageUrl;
        if (c.imagePath) return swarmFileUrl(project.id, c.imagePath);
        return null;
    };

    const resolveSampleUrl = (v: SwarmSampleVideoItem) => v.url || swarmFileUrl(project.id, v.path);
    const resolveSheetUrl = (v: SwarmSampleVideoItem) => v.contactSheetUrl || (v.contactSheetPath ? swarmFileUrl(project.id, v.contactSheetPath) : null);

    return (
        <section className="rounded-2xl border border-border bg-card p-4 lg:col-span-6">
            <div className="flex flex-wrap items-center justify-between gap-2">
                <h2 className="text-sm font-semibold">Dữ liệu dự án</h2>
                <div className="flex rounded-lg border border-border bg-muted/50 p-0.5 text-xs">
                    <button
                        type="button"
                        onClick={() => setTab("characters")}
                        className={cn(
                            "inline-flex items-center gap-1.5 rounded-md px-2.5 py-1 font-medium transition",
                            tab === "characters" ? "bg-background text-foreground shadow-sm" : "text-muted-foreground hover:text-foreground",
                        )}
                    >
                        <UserRound className="size-3.5" />
                        <span>Nhân vật & Hồ sơ ({characters.length})</span>
                    </button>
                    <button
                        type="button"
                        onClick={() => setTab("sampleVideos")}
                        className={cn(
                            "inline-flex items-center gap-1.5 rounded-md px-2.5 py-1 font-medium transition",
                            tab === "sampleVideos" ? "bg-background text-foreground shadow-sm" : "text-muted-foreground hover:text-foreground",
                        )}
                    >
                        <Film className="size-3.5" />
                        <span>Video mẫu ({sampleVideos.length})</span>
                    </button>
                </div>
            </div>

            {tab === "characters" ? (
                <div className="mt-3 space-y-3">
                    <div className="flex flex-wrap items-center gap-2">
                        <Button type="button" variant="outline" size="xs" onClick={openNewCharModal}>
                            <Plus className="size-3.5" />
                            <span>Thêm nhân vật</span>
                        </Button>
                        <Button type="button" size="xs" onClick={() => setAiCharOpen(true)}>
                            <Sparkles className="size-3.5" />
                            <span>✨ AI tự tạo nhân vật</span>
                        </Button>
                    </div>

                    {!characters.length ? (
                        <div className="flex min-h-[140px] flex-col items-center justify-center rounded-xl border border-dashed border-border bg-muted/20 p-4 text-center text-xs text-muted-foreground">
                            <UserRound className="mb-1.5 size-6 opacity-60" />
                            <p className="font-medium text-foreground/90">Chưa có hồ sơ nhân vật nào</p>
                            <p className="mt-0.5 max-w-sm">
                                Thêm nhân vật thủ công hoặc để Muse AI tự thiết kế hồ sơ & vẽ chân dung 9:16 để khóa tạo hình xuyên suốt mọi tập phim.
                            </p>
                        </div>
                    ) : (
                        <div className="thin-scrollbar max-h-[360px] space-y-2.5 overflow-y-auto pr-1">
                            {characters.map((c) => {
                                const imgUrl = resolveCharImageUrl(c);
                                return (
                                    <div key={c.id} className="flex gap-3 rounded-xl border border-border bg-background/70 p-2.5">
                                        <div className="h-24 w-16 shrink-0 overflow-hidden rounded-lg border border-border bg-muted">
                                            {imgUrl ? (
                                                <img
                                                    src={imgUrl}
                                                    alt={c.name}
                                                    className="size-full cursor-zoom-in object-cover"
                                                    onClick={() => onPreviewImage(imgUrl)}
                                                />
                                            ) : (
                                                <div className="grid size-full place-items-center text-muted-foreground">
                                                    <UserRound className="size-5 opacity-50" />
                                                </div>
                                            )}
                                        </div>
                                        <div className="min-w-0 flex-1 text-xs">
                                            <div className="flex items-start justify-between gap-2">
                                                <div className="min-w-0">
                                                    <p className="truncate font-semibold text-sm">{c.name}</p>
                                                    <p className="truncate text-[11px] text-muted-foreground">
                                                        {[c.role, c.age ? `${c.age} tuổi` : null].filter(Boolean).join(" · ") || "Nhân vật"}
                                                    </p>
                                                </div>
                                                <div className="flex shrink-0 items-center gap-1">
                                                    <button
                                                        type="button"
                                                        title="Sửa hồ sơ"
                                                        onClick={() => openEditCharModal(c)}
                                                        className="rounded p-1 text-muted-foreground hover:bg-muted hover:text-foreground"
                                                    >
                                                        <Pencil className="size-3.5" />
                                                    </button>
                                                    <button
                                                        type="button"
                                                        title="Xóa nhân vật"
                                                        onClick={() => void handleDeleteChar(c)}
                                                        className="rounded p-1 text-muted-foreground hover:bg-destructive/15 hover:text-destructive"
                                                    >
                                                        <Trash2 className="size-3.5" />
                                                    </button>
                                                </div>
                                            </div>
                                            {c.appearance ? <p className="mt-1 line-clamp-2 text-[11px] text-muted-foreground"><span className="font-medium text-foreground/80">Ngoại hình:</span> {c.appearance}</p> : null}
                                            {c.outfit ? <p className="mt-0.5 line-clamp-1 text-[11px] text-muted-foreground"><span className="font-medium text-foreground/80">Trang phục:</span> {c.outfit}</p> : null}
                                            {c.voice ? <p className="mt-0.5 line-clamp-1 text-[11px] text-muted-foreground"><span className="font-medium text-foreground/80">Giọng:</span> {c.voice}</p> : null}
                                        </div>
                                    </div>
                                );
                            })}
                        </div>
                    )}

                    {/* Collapsible raw inputs/ */}
                    <div className="border-t border-border pt-2">
                        <div className="flex items-center justify-between">
                            <button
                                type="button"
                                onClick={() => setRawInputsOpen((v) => !v)}
                                className="inline-flex items-center gap-1 text-[11px] text-muted-foreground hover:text-foreground"
                            >
                                {rawInputsOpen ? <ChevronDown className="size-3.5" /> : <ChevronRight className="size-3.5" />}
                                <span>Ảnh tham chiếu thô trong inputs/ ({rawInputs.length})</span>
                            </button>
                            <button
                                type="button"
                                onClick={() => rawInputRef.current?.click()}
                                className="text-[11px] text-primary hover:underline"
                            >
                                + Tải ảnh lẻ
                            </button>
                            <input
                                ref={rawInputRef}
                                type="file"
                                accept="image/*"
                                multiple
                                className="hidden"
                                onChange={(e) => { if (e.target.files) void handleUploadRawInputs(e.target.files); e.target.value = ""; }}
                            />
                        </div>
                        {rawInputsOpen && rawInputs.length > 0 ? (
                            <div className="mt-2 grid grid-cols-5 gap-1.5">
                                {rawInputs.map((inp) => {
                                    const fname = typeof inp === "string" ? inp : inp.filename;
                                    const url = swarmFileUrl(project.id, `inputs/${fname}`);
                                    return (
                                        <div key={fname} className="group relative aspect-square overflow-hidden rounded-md border border-border bg-muted">
                                            <img src={url} alt={fname} className="size-full cursor-zoom-in object-cover" onClick={() => onPreviewImage(url)} />
                                            <button
                                                type="button"
                                                onClick={() => void deleteSwarmInput(project.id, fname).then(onRefresh)}
                                                className="absolute right-0.5 top-0.5 rounded-full bg-black/70 p-0.5 text-white opacity-0 transition group-hover:opacity-100"
                                            >
                                                <X className="size-2.5" />
                                            </button>
                                        </div>
                                    );
                                })}
                            </div>
                        ) : null}
                    </div>
                </div>
            ) : (
                <div className="mt-3 space-y-3">
                    <input
                        ref={sampleFileRef}
                        type="file"
                        accept="video/mp4,video/quicktime,video/webm,.mp4,.mov,.webm"
                        className="hidden"
                        onChange={(e) => { if (e.target.files) void handleUploadSampleVideo(e.target.files); e.target.value = ""; }}
                    />
                    <div
                        onDragOver={(e) => e.preventDefault()}
                        onDrop={(e) => { e.preventDefault(); if (e.dataTransfer.files.length) void handleUploadSampleVideo(e.dataTransfer.files); }}
                        onClick={() => { if (!uploadingVideo) sampleFileRef.current?.click(); }}
                        className="flex cursor-pointer items-center justify-center gap-2 rounded-xl border border-dashed border-border bg-muted/20 px-4 py-3 text-xs text-muted-foreground transition hover:bg-muted/40"
                    >
                        {uploadingVideo ? (
                            <>
                                <LoaderCircle className="size-4 animate-spin text-primary" />
                                <span>Đang tải video mẫu lên dự án…</span>
                            </>
                        ) : (
                            <>
                                <Upload className="size-4 text-primary" />
                                <span>Kéo thả hoặc nhấn để tải Video mẫu (.mp4 / .mov / .webm) để Muse AI phân tích kịch bản</span>
                            </>
                        )}
                    </div>

                    {sampleVideos.length > 0 ? (
                        <div className="thin-scrollbar max-h-[420px] space-y-3 overflow-y-auto pr-1">
                            {sampleVideos.map((v) => {
                                const isAnalyzing = analyzingId === v.id;
                                const sheetUrl = resolveSheetUrl(v);
                                return (
                                    <div key={v.id} className="space-y-2.5 rounded-xl border border-border bg-background/70 p-3 text-xs">
                                        <div className="flex items-start justify-between gap-2">
                                            <div className="min-w-0">
                                                <p className="truncate font-semibold">{v.filename}</p>
                                                <p className="text-[11px] text-muted-foreground">
                                                    {[
                                                        v.durationSec ? `${Math.round(v.durationSec)}s` : null,
                                                        v.width && v.height ? `${v.width}×${v.height}` : null,
                                                    ].filter(Boolean).join(" · ") || "Video mẫu"}
                                                </p>
                                            </div>
                                            <button
                                                type="button"
                                                title="Xóa video mẫu"
                                                onClick={() => void handleDeleteSample(v)}
                                                className="rounded p-1 text-muted-foreground hover:bg-destructive/15 hover:text-destructive"
                                            >
                                                <Trash2 className="size-3.5" />
                                            </button>
                                        </div>

                                        <video
                                            controls
                                            playsInline
                                            preload="metadata"
                                            src={resolveSampleUrl(v)}
                                            className="max-h-44 w-full rounded-lg bg-black object-contain"
                                        />

                                        <div className="flex flex-wrap items-center gap-2">
                                            <Input
                                                value={userGoals[v.id] ?? ""}
                                                onChange={(e) => setUserGoals((prev) => ({ ...prev, [v.id]: e.target.value }))}
                                                placeholder="Yêu cầu biến tấu (tùy chọn: đổi nhân vật, bối cảnh...)"
                                                className="h-8 flex-1 text-xs"
                                            />
                                            <Button
                                                type="button"
                                                size="xs"
                                                disabled={isAnalyzing}
                                                onClick={() => void handleAnalyzeSample(v)}
                                            >
                                                {isAnalyzing ? <LoaderCircle className="size-3.5 animate-spin" /> : <Search className="size-3.5" />}
                                                <span>{isAnalyzing ? "Đang trích khung & phân tích…" : "🔍 Phân tích bằng Muse AI"}</span>
                                            </Button>
                                        </div>

                                        {v.analysis ? (
                                            <div className="space-y-2 rounded-xl border border-primary/30 bg-primary/5 p-3">
                                                {sheetUrl ? (
                                                    <div>
                                                        <p className="mb-1 text-[11px] font-semibold text-muted-foreground">Contact Sheet 6 khung hình</p>
                                                        <img
                                                            src={sheetUrl}
                                                            alt="Contact sheet"
                                                            className="max-h-36 w-full cursor-zoom-in rounded-lg border border-border object-cover"
                                                            onClick={() => onPreviewImage(sheetUrl)}
                                                        />
                                                    </div>
                                                ) : null}

                                                {v.analysis.summary ? (
                                                    <p><span className="font-semibold">Tóm tắt:</span> {v.analysis.summary}</p>
                                                ) : null}
                                                {v.analysis.hookStyle ? (
                                                    <p><span className="font-semibold">Hook 3s đầu:</span> {v.analysis.hookStyle}</p>
                                                ) : null}
                                                {v.analysis.pacing ? (
                                                    <p><span className="font-semibold">Nhịp dựng:</span> {v.analysis.pacing}</p>
                                                ) : null}
                                                {v.analysis.cameraStyle ? (
                                                    <p><span className="font-semibold">Góc máy & Ánh sáng:</span> {v.analysis.cameraStyle}</p>
                                                ) : null}
                                                {v.transcript ? (
                                                    <div className="rounded-lg bg-background/80 p-2 text-[11px]">
                                                        <span className="font-semibold">Lời thoại (Whisper):</span> {v.transcript}
                                                    </div>
                                                ) : null}
                                                {v.analysis.scenesBreakdown?.length ? (
                                                    <div>
                                                        <p className="font-semibold">Phân rã phân cảnh:</p>
                                                        <ul className="mt-1 list-inside list-disc space-y-0.5 text-[11px] text-muted-foreground">
                                                            {v.analysis.scenesBreakdown.map((sc, i) => <li key={i}>{sc}</li>)}
                                                        </ul>
                                                    </div>
                                                ) : null}
                                                {v.analysis.suggestedBrief ? (
                                                    <div className="rounded-lg border border-border bg-background p-2.5">
                                                        <p className="text-[11px] font-semibold text-primary">Brief kịch bản đề xuất:</p>
                                                        <p className="mt-1 whitespace-pre-wrap text-[11px] leading-relaxed">{v.analysis.suggestedBrief}</p>
                                                        <Button
                                                            type="button"
                                                            size="xs"
                                                            className="mt-2 w-full"
                                                            onClick={() => onApplySampleBrief(v.analysis!.suggestedBrief!, v.id, v.filename)}
                                                        >
                                                            <Sparkles className="size-3.5" />
                                                            <span>✨ Dùng làm Brief chạy ngay</span>
                                                        </Button>
                                                    </div>
                                                ) : null}
                                            </div>
                                        ) : null}
                                    </div>
                                );
                            })}
                        </div>
                    ) : null}
                </div>
            )}

            {/* Add / Edit Character Modal */}
            <Dialog.Root open={charModalOpen} onOpenChange={(open) => { if (!savingChar) setCharModalOpen(open); }}>
                <Dialog.Portal>
                    <Dialog.Overlay className="fixed inset-0 z-[1100] bg-black/55 backdrop-blur-[1px]" />
                    <Dialog.Content className="fixed left-1/2 top-1/2 z-[1100] max-h-[90vh] overflow-y-auto w-[min(520px,calc(100vw-32px))] -translate-x-1/2 -translate-y-1/2 rounded-2xl border border-border bg-popover p-6 text-popover-foreground shadow-2xl outline-none">
                        <Dialog.Title className="text-base font-semibold">
                            {editingCharId ? "Chỉnh sửa hồ sơ nhân vật" : "Thêm nhân vật vào dự án"}
                        </Dialog.Title>
                        <Dialog.Description className="mt-1 text-xs text-muted-foreground">
                            Chọn đặc điểm cần giữ và thêm ảnh tham chiếu. Kiểm tra nhận diện tại cổng duyệt ảnh.
                        </Dialog.Description>

                        <div className="mt-4 space-y-3 text-xs">
                            <div className="grid grid-cols-3 gap-2">
                                <div className="col-span-2 space-y-1">
                                    <label className="font-medium">Tên nhân vật *</label>
                                    <Input value={charName} onChange={(e) => setCharName(e.target.value)} placeholder="VD: Anh Minh" autoFocus />
                                </div>
                                <div className="space-y-1">
                                    <label className="font-medium">Tuổi</label>
                                    <Input value={charAge} onChange={(e) => setCharAge(e.target.value)} placeholder="VD: 32" />
                                </div>
                            </div>
                            <div className="grid grid-cols-2 gap-2">
                                <div className="space-y-1">
                                    <label className="font-medium">Vai trò</label>
                                    <Input value={charRole} onChange={(e) => setCharRole(e.target.value)} placeholder="VD: Nam chính / Người chồng" />
                                </div>
                                <div className="space-y-1">
                                    <label className="font-medium">Giọng nói</label>
                                    <Input value={charVoice} onChange={(e) => setCharVoice(e.target.value)} placeholder="VD: Trầm ấm, miền Bắc" />
                                </div>
                            </div>
                            <div className="space-y-1">
                                <label className="font-medium">Ngoại hình nhận diện (khuôn mặt, kiểu tóc...)</label>
                                <Input value={charAppearance} onChange={(e) => setCharAppearance(e.target.value)} placeholder="VD: Tóc ngắn gọn gàng, gương mặt điềm đạm, mắt sáng" />
                            </div>
                            <div className="space-y-1">
                                <label className="font-medium">Trang phục mặc định</label>
                                <Input value={charOutfit} onChange={(e) => setCharOutfit(e.target.value)} placeholder="VD: Áo sơ mi xanh nhạt, quần âu tối màu" />
                            </div>
                            <div className="space-y-1">
                                <fieldset className="flex flex-wrap gap-3 py-1">
                                    <legend>Giữ cố định khi viết cảnh</legend>
                                    {Object.entries({appearance:"Ngoại hình",outfit:"Trang phục",voice:"Giọng nói"}).map(([key,label])=>
                                        <label key={key}><input type="checkbox" checked={locks.includes(key)} onChange={e=>setLocks(e.target.checked?[...locks,key]:locks.filter(k=>k!==key))}/> {label}</label>)}
                                </fieldset>
                                <div className="grid grid-cols-2 gap-3 py-2">
                                    {(["angle","body"] as const).map(key=><label key={key} className="min-w-0">{key==="angle"?"Ảnh góc 45°":"Ảnh toàn thân"}
                                        {(views[key]||existingViews[key])&&<img alt="" src={views[key]||swarmFileUrl(project.id,existingViews[key]!)} className="my-1 h-16 rounded-md"/>}
                                        <input className="mt-1 w-full" type="file" accept="image/jpeg,image/png,image/webp" onChange={e=>{
                                            const file=e.target.files?.[0];if(!file)return;
                                            const reader=new FileReader();
                                            reader.onload=()=>setViews(prev=>({...prev,[key]:String(reader.result)}));
                                            reader.readAsDataURL(file);
                                        }}/>
                                    </label>)}
                                </div>
                                <label className="font-medium">Ghi chú diễn xuất (tùy chọn)</label>
                                <Input value={charNotes} onChange={(e) => setCharNotes(e.target.value)} placeholder="VD: Biểu cảm kiềm chế, ánh mắt sâu" />
                            </div>

                            <div>
                                <input
                                    ref={charFileRef}
                                    type="file"
                                    accept="image/*"
                                    className="hidden"
                                    onChange={(e) => handlePickCharImage(e.target.files?.[0] ?? null)}
                                />
                                <div
                                    onDragOver={(e) => e.preventDefault()}
                                    onDrop={(e) => { e.preventDefault(); handlePickCharImage(e.dataTransfer.files?.[0] ?? null); }}
                                    onClick={() => charFileRef.current?.click()}
                                    className="flex cursor-pointer items-center gap-3 rounded-xl border border-dashed border-border bg-muted/30 p-3 transition hover:bg-muted/50"
                                >
                                    {charImage ? (
                                        <img src={charImage.dataUrl} alt="Chân dung" className="h-14 w-10 rounded object-cover" />
                                    ) : (
                                        <ImagePlus className="size-5 text-muted-foreground" />
                                    )}
                                    <span className="text-xs text-muted-foreground">
                                        {charImage ? `Đã chọn ảnh: ${charImage.filename}` : "Kéo thả hoặc nhấn để chọn ảnh chân dung tham chiếu"}
                                    </span>
                                </div>
                            </div>
                        </div>

                        <footer className="mt-5 flex justify-end gap-2">
                            <Button type="button" variant="outline" disabled={savingChar} onClick={() => setCharModalOpen(false)}>Hủy</Button>
                            <Button type="button" disabled={savingChar || !charName.trim()} onClick={() => void handleSaveCharacter()}>
                                {savingChar ? "Đang lưu…" : "Lưu nhân vật"}
                            </Button>
                        </footer>
                    </Dialog.Content>
                </Dialog.Portal>
            </Dialog.Root>

            {/* AI Character Generator Modal */}
            <Dialog.Root open={aiCharOpen} onOpenChange={(open) => { if (!generatingChars) setAiCharOpen(open); }}>
                <Dialog.Portal>
                    <Dialog.Overlay className="fixed inset-0 z-[1100] bg-black/55 backdrop-blur-[1px]" />
                    <Dialog.Content className="fixed left-1/2 top-1/2 z-[1100] w-[min(480px,calc(100vw-32px))] -translate-x-1/2 -translate-y-1/2 rounded-2xl border border-border bg-popover p-6 text-popover-foreground shadow-2xl outline-none">
                        <Dialog.Title className="text-base font-semibold">✨ AI tự tạo hồ sơ & chân dung nhân vật</Dialog.Title>
                        <Dialog.Description className="mt-1 text-xs text-muted-foreground">
                            Mô tả ngắn gọn các nhân vật bạn cần — Muse AI sẽ thiết kế hồ sơ chi tiết và vẽ ảnh chân dung 9:16 chuẩn studio cho từng người.
                        </Dialog.Description>

                        <div className="mt-4 space-y-3">
                            <Textarea
                                rows={3}
                                value={aiPrompt}
                                onChange={(e) => setAiPrompt(e.target.value)}
                                placeholder="VD: Bà Năm 68 tuổi hiền hậu mặc áo bà ba nâu và chàng shipper Huy 26 tuổi mặc áo khoác xanh trơn..."
                                disabled={generatingChars}
                                autoFocus
                            />
                            <div className="flex items-center justify-between text-xs">
                                <span className="font-medium">Số lượng nhân vật cần tạo:</span>
                                <div className="flex gap-1.5">
                                    {[1, 2, 3, 4].map((n) => (
                                        <button
                                            key={n}
                                            type="button"
                                            disabled={generatingChars}
                                            onClick={() => setAiCount(n)}
                                            className={cn(
                                                "size-7 rounded-md border font-semibold transition",
                                                aiCount === n ? "border-primary bg-primary text-primary-foreground" : "border-border text-muted-foreground",
                                            )}
                                        >
                                            {n}
                                        </button>
                                    ))}
                                </div>
                            </div>

                            <label className="block text-xs">Bối cảnh chung cho các tập (tùy chọn, tạo thêm 1 ảnh)
                                <Textarea rows={2} maxLength={600} value={background} onChange={e=>setBackground(e.target.value)} placeholder="Ví dụ quán cà phê tường vàng, bàn gỗ cạnh cửa sổ, nắng sớm" />
                            </label>
                            {generatingChars ? (
                                <div className="flex items-center gap-2 rounded-xl border border-primary/30 bg-primary/10 px-3 py-2.5 text-xs text-primary">
                                    <LoaderCircle className="size-4 shrink-0 animate-spin" />
                                    <span>Muse AI đang thiết kế hồ sơ & vẽ chân dung 9:16… (khoảng 30–60 giây)</span>
                                </div>
                            ) : null}
                        </div>

                        <footer className="mt-5 flex justify-end gap-2">
                            <Button type="button" variant="outline" disabled={generatingChars} onClick={() => setAiCharOpen(false)}>Hủy</Button>
                            <Button type="button" disabled={generatingChars || !aiPrompt.trim()} onClick={() => void handleGenerateAiChars()}>
                                {generatingChars ? <LoaderCircle className="size-4 animate-spin" /> : <Sparkles className="size-4" />}
                                <span>{generatingChars ? "Đang tạo…" : "Tạo nhân vật ngay"}</span>
                            </Button>
                        </footer>
                    </Dialog.Content>
                </Dialog.Portal>
            </Dialog.Root>
        </section>
    );
}
