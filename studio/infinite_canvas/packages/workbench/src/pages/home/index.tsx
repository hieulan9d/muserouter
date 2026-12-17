import { useEffect, useRef, useState, type UIEvent } from "react";
import { useNavigate } from "react-router-dom";
import { motion } from "motion/react";
import { Plus } from "lucide-react";
import type { CanvasAssetInput } from "@infinite-canvas/plugin-sdk";
import { Button } from "@infinite-canvas/plugin-sdk/ui/button";
import { cn } from "@infinite-canvas/plugin-sdk/ui/utils";
import { toast } from "sonner";
import { nanoid } from "nanoid";
import { workbenchMessageOptions } from "@workbench/components/ui/sonner";
import { PromptMasonry } from "@workbench/components/prompts/prompt-masonry";
import { usePromptList } from "@workbench/components/prompts/use-prompt-list";
import { PromptDetailDialog } from "@workbench/components/prompts/prompt-detail-dialog";
import { useMuseInputs } from "@workbench/pages/create/muse-inputs";
import { isMuseV2 } from "@infinite-canvas/shared/muse-v2";
import { CreateComposer } from "@workbench/pages/create/components/create-composer";
import { CanvasProjectCard } from "@workbench/components/canvas/canvas-project-card";
import { CanvasDeleteProjectsDialog } from "@workbench/components/canvas/canvas-delete-projects-dialog";
import { PromptSelectDialog } from "@workbench/components/prompts/prompt-select-dialog";
import { AssetPickerModal } from "@workbench/components/canvas/asset-picker-modal";
import { ImagePreviewGroup } from "@workbench/components/ui/image-preview-group";
import { useCopyText } from "@workbench/hooks/use-copy-text";
import { useGroupedImagePreview } from "@workbench/hooks/use-grouped-image-preview";
import { useReferenceImages } from "@workbench/hooks/use-reference-images";
import { useReferencePaste } from "@workbench/hooks/use-reference-paste";
import { ALL_PROMPTS_OPTION, type Prompt } from "@workbench/services/api/prompts";
import { savePromptAssets } from "@workbench/services/prompt-assets";
import { stageCreateDraft } from "@workbench/services/create/draft";
import { greeting } from "@workbench/lib/greeting";
import { useCanvasStore } from "@workbench/stores/canvas/use-canvas-store";
import { useConfigStore, useEffectiveConfig } from "@workbench/stores/use-config-store";
import type { CreateMode } from "@workbench/services/create/logs";

type HomeMode = "create" | "canvas";

const HOME_SECTION_EASE = [0.22, 1, 0.36, 1] as const;
const MATERIALS_LOAD_AHEAD = 480;

export default function HomePage() {
    const navigate = useNavigate();
    const config = useEffectiveConfig();
    const updateConfig = useConfigStore((state) => state.updateConfig);
    const openConfigDialog = useConfigStore((state) => state.openConfigDialog);
    const projects = useCanvasStore((state) => state.projects);
    const hydrated = useCanvasStore((state) => state.hydrated);
    const [mode, setMode] = useState<HomeMode>("create");
    const [type, setType] = useState<CreateMode>("agent");
    const [prompt, setPrompt] = useState("");
    const [preparing, setPreparing] = useState(false);
    const [promptDialogOpen, setPromptDialogOpen] = useState(false);
    const [assetPickerOpen, setAssetPickerOpen] = useState(false);
    const { query: promptsQuery, items: prompts } = usePromptList({ keyword: "", tags: [], category: ALL_PROMPTS_OPTION });
    const [selectedPrompt, setSelectedPrompt] = useState<Prompt | null>(null);
    const copyText = useCopyText();
    const pageSignal = useRef(new AbortController());
    const pageAbort = () => pageSignal.current.signal;
    const { references, setReferences, acceptReferences, addReferenceFiles, pasteReferenceImages, readReference } = useReferenceImages(undefined, { registerAssets: true });
    const muse = useMuseInputs(type, config, references, setReferences, "home", pageSignal);
    const { preview, open: openPreview } = useGroupedImagePreview();
    useReferencePaste((files) => void addReferenceFiles(files, pageAbort()), () => void pasteReferenceImages(pageAbort()));

    useEffect(() => {
        const controller = new AbortController();
        pageSignal.current = controller;
        return () => controller.abort();
    }, []);

    useEffect(() => {
        if (promptsQuery.isError) console.error("[home] read prompts", promptsQuery.error);
    }, [promptsQuery.error, promptsQuery.isError]);

    const loadMorePrompts = (event: UIEvent<HTMLElement>) => {
        const target = event.currentTarget;
        if (promptsQuery.hasNextPage && !promptsQuery.isFetchingNextPage && target.scrollTop + target.clientHeight >= target.scrollHeight - MATERIALS_LOAD_AHEAD) void promptsQuery.fetchNextPage();
    };

    const startCreate = async () => {
        const text = prompt.trim();
        if (!text || preparing) return;
        if (muse.error) return void toast.warning(muse.error);
        const model = type === "image" ? config.imageModel : type === "video" ? config.videoModel : "";
        if (isMuseV2(model)) {
            // Hand off the existing keys/roles, not a second upload or an auto-submit URL.
            stageCreateDraft({ type, files: [], muse: { model, prompt: text, images: references, media: muse.media } });
            navigate("/create");
            return;
        }
        setPreparing(true);
        try {
            const files = [];
            for (const item of references) {
                const blob = await readReference(item, pageAbort());
                files.push(new File([blob], item.name, { type: item.type || "image/png" }));
            }
            stageCreateDraft({ type, files });
            navigate(`/create?prompt=${encodeURIComponent(text)}&type=${type}&run=1`);
        } catch (error) {
            console.error("[home] prepare create", error);
            if (!pageAbort().aborted) toast.error("Tạm thời không thể chuyển ảnh tham chiếu sang trang sáng tạo, vui lòng thử lại.", workbenchMessageOptions.error);
        } finally {
            if (!pageAbort().aborted) setPreparing(false);
        }
    };

    const insertPickedAsset = async (payload: CanvasAssetInput) => {
        if (payload.kind === "text") setPrompt(payload.content);
        else if (payload.kind === "image") await acceptReferences([{ id: nanoid(), name: payload.title, type: payload.mimeType, dataUrl: payload.url, storageKey: payload.storageKey }], pageAbort(), "append");
        else toast.warning("Trang chủ chỉ hỗ trợ tài sản văn bản hoặc hình ảnh.", workbenchMessageOptions.warning);
    };
    const savePromptAsset = async (item: Prompt) => {
        try {
            const result = await savePromptAssets(item);
            if (result.imageFailed) toast.warning("Đã thêm văn bản, nhưng chưa lưu được ảnh bìa.", workbenchMessageOptions.warning);
            else toast.success("Đã lưu vào Tài sản của tôi", workbenchMessageOptions.success);
        } catch (error) {
            console.error("[home] save prompt asset", error);
            toast.error("Tạm thời không thể lưu mẫu, vui lòng thử lại.", workbenchMessageOptions.error);
        }
    };

    return <main className="h-full overflow-y-auto bg-background bg-[radial-gradient(#e5e7eb_1px,transparent_1px)] [background-size:16px_16px] dark:bg-[radial-gradient(rgba(245,245,244,.16)_1px,transparent_1px)] text-foreground" onScroll={loadMorePrompts}>
        <div className="mx-auto w-full max-w-6xl px-6 pb-16 pt-12 sm:pt-16">
            <header className="text-center">
                <h1 className="text-balance text-3xl font-semibold tracking-tight sm:text-[38px]">
                    {greeting()}, hôm nay bạn muốn <span className="text-primary">sáng tạo</span> gì?
                </h1>
                <div className="relative mt-8 inline-flex items-center rounded-full border border-border bg-foreground/[0.03] p-1" aria-label="Chế độ trang chủ">
                    {(["create", "canvas"] as const).map((item) => <button key={item} type="button" aria-pressed={mode === item}
                        className={cn("relative h-9 min-w-32 rounded-full px-6 text-sm transition-colors", mode === item ? "font-medium text-background" : "text-muted-foreground hover:text-foreground")}
                        onClick={() => setMode(item)}>
                        {mode === item ? <motion.span layoutId="home-mode-indicator" className="absolute inset-0 rounded-full bg-foreground shadow-sm" transition={{ type: "spring", stiffness: 420, damping: 34 }} /> : null}
                        <span className="relative">{item === "create" ? "Sáng tạo" : "Bảng vẽ"}</span>
                    </button>)}
                </div>
            </header>

            <motion.section key={mode} initial={{ opacity: 0, y: 6 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.2, ease: HOME_SECTION_EASE }} className="mt-8" aria-label={mode === "create" ? "Bắt đầu sáng tạo" : "Bảng vẽ gần đây"}>
                {mode === "create" ? <CreateComposer
                    inline
                    museControls={muse.controls}
                    museBlocked={Boolean(muse.error)}
                    type={type}
                    onTypeChange={setType}
                    prompt={prompt}
                    onPromptChange={setPrompt}
                    references={references}
                    running={preparing}
                    config={config}
                    updateConfig={updateConfig}
                    onGenerate={() => void startCreate()}
                    onAddFiles={(files) => void addReferenceFiles(files, pageAbort())}
                    onRemoveReference={(id) => setReferences((items) => items.filter((item) => item.id !== id))}
                    onPreviewReference={(item, items = references) => {
                        const list = items.length ? items : [item];
                        const index = Math.max(0, list.findIndex((reference) => reference.id === item.id));
                        void openPreview(list.map((reference, order) => ({
                            id: `reference:${reference.id}`,
                            alt: `Ảnh tham chiếu ${order + 1}`,
                            storageKey: reference.storageKey,
                            url: reference.url || reference.dataUrl,
                            signal: pageAbort(),
                            read: (signal) => readReference(reference, signal),
                        })), index);
                    }}
                    onOpenPrompts={() => setPromptDialogOpen(true)}
                    onOpenAssets={() => setAssetPickerOpen(true)}
                    openConfigDialog={openConfigDialog}
                /> : <div>
                    <div className="flex flex-wrap items-center justify-between gap-3 px-1">
                        <div>
                            <h2 className="text-base font-semibold">Bảng vẽ</h2>
                            <p className="mt-1 text-xs text-muted-foreground">Tiếp tục bảng vẽ gần đây hoặc tạo mới.</p>
                        </div>
                        <div className="flex items-center gap-1.5">
                            <Button type="button" variant="ghost" size="sm" onClick={() => navigate("/canvas")}>Tất cả bảng vẽ</Button>
                            <Button type="button" size="sm" onClick={() => navigate("/canvas?mode=new")}><Plus className="size-4" />Tạo bảng vẽ mới</Button>
                        </div>
                    </div>
                    {!hydrated ? <p className="py-10 text-center text-sm text-muted-foreground">Đang tải bảng vẽ…</p> : projects.length ? <div className="mt-5 grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
                        {projects.slice(0, 3).map((project) => <CanvasProjectCard key={project.id} project={project} />)}
                    </div> : <div className="mt-5 flex flex-col items-center gap-3 rounded-xl border border-dashed border-border py-10 text-center">
                        <p className="text-sm text-muted-foreground">Chưa có bảng vẽ nào</p>
                        <Button type="button" size="sm" onClick={() => navigate("/canvas?mode=new")}><Plus className="size-4" />Tạo bảng vẽ mới</Button>
                    </div>}
                    <CanvasDeleteProjectsDialog />
                </div>}
            </motion.section>

            <section className="mt-16" aria-labelledby="home-materials">
                <div className="flex items-end justify-between gap-4">
                    <div>
                        <h2 id="home-materials" className="text-lg font-semibold">Mẫu</h2>
                        <p className="mt-1 text-xs text-muted-foreground">Từ kho Prompt</p>
                    </div>
                </div>
                {promptsQuery.isLoading ? <div className="mt-4 grid grid-cols-2 gap-4 lg:grid-cols-4">
                    {Array.from({ length: 8 }, (_, item) => <div key={item} className="aspect-square animate-pulse rounded-xl bg-foreground/[0.05]" />)}
                </div> : promptsQuery.isError ? <p className="mt-4 rounded-xl border border-dashed border-border py-12 text-center text-sm text-muted-foreground">Tạm thời không thể tải mẫu.</p> : prompts.length ? <div className="mt-4"><PromptMasonry items={prompts} onOpen={setSelectedPrompt} onCopy={(item) => void copyText(item.prompt, "Đã sao chép prompt")} onSave={(item) => void savePromptAsset(item)} /></div> : <p className="mt-4 rounded-xl border border-dashed border-border py-12 text-center text-sm text-muted-foreground">Chưa có mẫu nào</p>}
                {!promptsQuery.isLoading && !promptsQuery.isError && prompts.length ? <p className="mt-6 text-center text-xs text-muted-foreground">
                    {promptsQuery.isFetchingNextPage ? "Đang tải…" : promptsQuery.hasNextPage ? "Cuộn xuống để tải thêm" : "Đã đến cuối danh sách"}
                </p> : null}
            </section>
        </div>
        <PromptDetailDialog prompt={selectedPrompt} onClose={() => setSelectedPrompt(null)} onCopy={(text) => void copyText(text, "Đã sao chép prompt")} onSaveAsset={(item) => void savePromptAsset(item)} />
        <PromptSelectDialog open={promptDialogOpen} onOpenChange={setPromptDialogOpen} onSelect={setPrompt} />
        <AssetPickerModal open={assetPickerOpen} parentSignal={pageSignal.current.signal} onInsert={insertPickedAsset} onClose={() => setAssetPickerOpen(false)} />
        {preview ? <ImagePreviewGroup items={preview.items} current={preview.index} open onChange={preview.select} onOpenChange={(open) => { if (!open) preview.close(); }} /> : null}
    </main>;
}

