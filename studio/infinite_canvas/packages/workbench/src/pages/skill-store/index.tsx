import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { Dialog } from "radix-ui";
import { toast } from "sonner";
import {
    AlertTriangle,
    Archive,
    CheckCircle2,
    Download,
    ExternalLink,
    FolderOpen,
    Globe,
    Info,
    KeyRound,
    Layers,
    LoaderCircle,
    Plus,
    RefreshCw,
    Search,
    Settings2,
    Sparkles,
    Store,
    Trash2,
    Upload,
    Users,
    Workflow,
} from "lucide-react";
import { Button } from "@infinite-canvas/plugin-sdk/ui/button";
import { Input } from "@infinite-canvas/plugin-sdk/ui/input";
import { cn } from "@infinite-canvas/plugin-sdk/ui/utils";
import { workbenchMessageOptions } from "@workbench/components/ui/sonner";
import {
    activateSwarmKey,
    deleteSwarmPack,
    exportSwarmPack,
    fetchSwarmCatalog,
    fetchSwarmPackDetail,
    fetchSwarmStoreConfig,
    importSwarmPack,
    installSwarmPack,
    normalizeCatalogList,
    openSwarmStoreFolder,
    updateSwarmStoreConfig,
    type SwarmCatalogEntry,
    type SwarmPackDetail,
    type SwarmStoreRemoteStatus,
} from "@workbench/services/api/swarm";
import { SkillLibrary, type SkillAccount } from "./skill-library";

type StoreFilter = "all" | "installed" | "free" | "paid" | "licensed";
type ImportTab = "github" | "zip" | "folder";

function formatVnd(price?: number) {
    if (!price || price <= 0) return "Liên hệ báo giá";
    return `${price.toLocaleString("vi-VN")}đ`;
}

export default function SkillStorePage() {
    const navigate = useNavigate();
    const [items, setItems] = useState<SwarmCatalogEntry[]>([]);
    const [remoteStatus, setRemoteStatus] = useState<SwarmStoreRemoteStatus | null>(null);
    const [loading, setLoading] = useState(true);
    const [search, setSearch] = useState("");
    const [filter, setFilter] = useState<StoreFilter>("all");
    const [busyId, setBusyId] = useState<string | null>(null);
    const [account, setAccount] = useState<SkillAccount | null>(null);
    const [libraryOpen, setLibraryOpen] = useState(false);
    const [checkout, setCheckout] = useState<SwarmCatalogEntry | null>(null);

    // Online catalog source modal
    const [sourceOpen, setSourceOpen] = useState(false);
    const [catalogUrlDraft, setCatalogUrlDraft] = useState("");
    const [savingSource, setSavingSource] = useState(false);

    // Import modal
    const [importOpen, setImportOpen] = useState(false);
    const [importTab, setImportTab] = useState<ImportTab>("github");
    const [githubUrl, setGithubUrl] = useState("");
    const [folderPath, setFolderPath] = useState("");
    const [zipFile, setZipFile] = useState<{ name: string; base64: string } | null>(null);
    const [importing, setImporting] = useState(false);
    const zipInputRef = useRef<HTMLInputElement>(null);

    // License key modal
    const [keyTarget, setKeyTarget] = useState<SwarmCatalogEntry | null>(null);
    const [licenseKey, setLicenseKey] = useState("");
    const [activating, setActivating] = useState(false);

    // Detail modal
    const [detailPackId, setDetailPackId] = useState<string | null>(null);
    const [detail, setDetail] = useState<SwarmPackDetail | null>(null);
    const [detailLoading, setDetailLoading] = useState(false);

    const loadCatalog = useCallback(async (refresh = false) => {
        setLoading(true);
        try {
            const res = await fetchSwarmCatalog(refresh);
            setItems(normalizeCatalogList(res));
            setRemoteStatus(res.remoteStatus ?? null);
            if (refresh && res.remoteStatus?.configured && !res.remoteStatus.ok) {
                toast.error("Không thể đồng bộ chợ online. Đang hiển thị danh mục có sẵn.", workbenchMessageOptions.error);
            } else if (refresh) {
                toast.success("Đã làm mới danh mục Chợ Skill", workbenchMessageOptions.success);
            }
        } catch (err) {
            toast.error(`Không thể tải Chợ Skill: ${err instanceof Error ? err.message : String(err)}`, workbenchMessageOptions.error);
        } finally {
            setLoading(false);
        }
    }, []);

    const openSourceModal = async () => {
        setSourceOpen(true);
        try {
            const cfg = await fetchSwarmStoreConfig();
            setCatalogUrlDraft(cfg.catalogUrl || "");
        } catch {
            setCatalogUrlDraft(remoteStatus?.url || "");
        }
    };

    const handleSaveSource = async (clear = false) => {
        setSavingSource(true);
        try {
            const nextUrl = clear ? "" : catalogUrlDraft.trim();
            await updateSwarmStoreConfig({ catalogUrl: nextUrl });
            setCatalogUrlDraft(nextUrl);
            setSourceOpen(false);
            toast.success(nextUrl ? "Đã lưu nguồn Chợ Skill online" : "Đã chuyển về Chợ Skill cục bộ", workbenchMessageOptions.success);
            await loadCatalog(true);
        } catch (err) {
            toast.error(`Lưu nguồn Chợ thất bại: ${err instanceof Error ? err.message : String(err)}`, workbenchMessageOptions.error);
        } finally {
            setSavingSource(false);
        }
    };

    useEffect(() => {
        void loadCatalog();
    }, [loadCatalog]);

    const filtered = useMemo(() => {
        const q = search.trim().toLowerCase();
        return items.filter((item) => {
            if (filter === "installed" && !item.installed) return false;
            if (filter === "free" && item.pricing?.type === "paid") return false;
            if (filter === "paid" && item.pricing?.type !== "paid") return false;
            if (filter === "licensed" && (item.pricing?.type !== "paid" || !item.licensed)) return false;
            if (!q) return true;
            const hay = [item.name, item.id, item.description ?? "", item.category ?? "", ...(item.tags ?? [])].join(" ").toLowerCase();
            return hay.includes(q);
        });
    }, [items, search, filter]);

    const openDetail = async (packId: string) => {
        setDetailPackId(packId);
        setDetail(null);
        setDetailLoading(true);
        try {
            const data = await fetchSwarmPackDetail(packId);
            setDetail(data);
        } catch (err) {
            toast.error(`Không đọc được chi tiết Skill: ${err instanceof Error ? err.message : String(err)}`, workbenchMessageOptions.error);
            setDetailPackId(null);
        } finally {
            setDetailLoading(false);
        }
    };

    const handleInstall = async (pack: SwarmCatalogEntry) => {
        setBusyId(pack.id);
        try {
            await installSwarmPack(pack.id);
            toast.success(`Đã cài đặt Skill "${pack.name}"`, workbenchMessageOptions.success);
            await loadCatalog();
        } catch (err) {
            toast.error(`Cài đặt thất bại: ${err instanceof Error ? err.message : String(err)}`, workbenchMessageOptions.error);
        } finally {
            setBusyId(null);
        }
    };

    const handleExport = async (pack: SwarmCatalogEntry) => {
        setBusyId(pack.id);
        try {
            const res = await exportSwarmPack(pack.id);
            toast.success(`Đã xuất gói ${res.filename} (${res.zipPath})`, workbenchMessageOptions.success);
        } catch (err) {
            toast.error(`Xuất .zip thất bại: ${err instanceof Error ? err.message : String(err)}`, workbenchMessageOptions.error);
        } finally {
            setBusyId(null);
        }
    };

    const handleDelete = async (packId: string) => {
        setBusyId(packId);
        try {
            await deleteSwarmPack(packId);
            toast.success("Đã gỡ Skill khỏi máy", workbenchMessageOptions.success);
            setDetailPackId(null);
            await loadCatalog();
        } catch (err) {
            toast.error(`Không thể gỡ Skill: ${err instanceof Error ? err.message : String(err)}`, workbenchMessageOptions.error);
        } finally {
            setBusyId(null);
        }
    };

    const closeActivation = () => {
        setKeyTarget(null);
        setLicenseKey("");
    };

    const handleActivateKey = async () => {
        if (activating || !keyTarget || !licenseKey.trim()) return;
        setActivating(true);
        try {
            const result = await activateSwarmKey(keyTarget.id, licenseKey.trim());
            if (!result.ok || !result.licensed) throw new Error("Chưa xác nhận được quyền sử dụng Skill.");
            toast.success(`Đã kích hoạt “${keyTarget.name}”. ${keyTarget.installed ? "Bạn có thể tạo dự án." : "Chọn Cài đặt để tải Skill."}`, workbenchMessageOptions.success);
            closeActivation();
            await loadCatalog();
        } catch (err) {
            toast.error(`Kích hoạt thất bại: ${err instanceof Error ? err.message : String(err)}`, workbenchMessageOptions.error);
        } finally {
            setActivating(false);
        }
    };

    const handleZipPick = (file: File | null) => {
        if (!file) return;
        const reader = new FileReader();
        reader.onload = () => {
            const result = typeof reader.result === "string" ? reader.result : "";
            const base64 = result.includes(",") ? result.split(",")[1] : result;
            setZipFile({ name: file.name, base64 });
        };
        reader.readAsDataURL(file);
    };

    const handleImportSubmit = async () => {
        setImporting(true);
        try {
            let res: { ok: boolean; packId?: string; autoGeneratedWorkflow?: boolean };
            if (importTab === "github") {
                if (!githubUrl.trim()) throw new Error("Vui lòng nhập đường dẫn GitHub");
                res = await importSwarmPack({ sourceType: "github", url: githubUrl.trim() });
            } else if (importTab === "folder") {
                if (!folderPath.trim()) throw new Error("Vui lòng nhập đường dẫn thư mục trên máy");
                res = await importSwarmPack({ sourceType: "folder", path: folderPath.trim() });
            } else {
                if (!zipFile) throw new Error("Vui lòng chọn file .zip");
                res = await importSwarmPack({ sourceType: "zip", zipBase64: zipFile.base64, filename: zipFile.name });
            }
            toast.success(
                `Đã nhập Skill${res.packId ? ` "${res.packId}"` : ""}${res.autoGeneratedWorkflow ? " (tự động tạo workflow.json)" : ""}`,
                workbenchMessageOptions.success,
            );
            setImportOpen(false);
            setGithubUrl("");
            setFolderPath("");
            setZipFile(null);
            await loadCatalog();
        } catch (err) {
            toast.error(`Nhập Skill thất bại: ${err instanceof Error ? err.message : String(err)}`, workbenchMessageOptions.error);
        } finally {
            setImporting(false);
        }
    };

    const handleOpenFolder = async () => {
        try {
            await openSwarmStoreFolder();
        } catch (err) {
            toast.error(`Không thể mở thư mục: ${err instanceof Error ? err.message : String(err)}`, workbenchMessageOptions.error);
        }
    };

    return (
        <div className="flex h-full min-h-0 flex-col bg-background text-foreground">
            <header className="shrink-0 border-b border-border px-6 py-4">
                <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-3">
                    <div className="flex items-center gap-3">
                        <div className="grid size-10 place-items-center rounded-xl bg-primary/15 text-primary">
                            <Store className="size-5" />
                        </div>
                        <div>
                            <h1 className="text-lg font-semibold leading-tight">Chợ Skill Đa Agent</h1>
                            <p className="text-xs text-muted-foreground">
                                Muse Studio miễn phí, không bắt buộc đăng nhập. MuseRouter có bản quyền riêng.
                            </p>
                        </div>
                    </div>
                    <div className="flex flex-wrap items-center gap-2">
                        {remoteStatus?.configured ? (
                            remoteStatus.ok ? (
                                <span
                                    className="inline-flex items-center gap-1 rounded-full bg-emerald-500/15 px-2.5 py-1 text-[11px] font-medium text-emerald-500"
                                    title={`Đã đồng bộ từ ${remoteStatus.url}`}
                                >
                                    <CheckCircle2 className="size-3" />
                                    <span>Chợ online: Đã kết nối</span>
                                </span>
                            ) : (
                                <span
                                    className="inline-flex items-center gap-1 rounded-full bg-amber-500/15 px-2.5 py-1 text-[11px] font-medium text-amber-500"
                                    title={remoteStatus.error || "Không thể kết nối tới nguồn Chợ online, đang dùng bản cục bộ"}
                                >
                                    <AlertTriangle className="size-3" />
                                    <span>Chợ online: Không kết nối được</span>
                                </span>
                            )
                        ) : (
                            <span className="inline-flex items-center gap-1 rounded-full bg-muted px-2.5 py-1 text-[11px] font-medium text-muted-foreground">
                                <span>Chợ cục bộ</span>
                            </span>
                        )}
                        <Button type="button" variant="outline" size="sm" onClick={() => setLibraryOpen(true)}>
                            <KeyRound className="size-4" />
                            {account ? "Skill đã mua" : "Đăng nhập để xem Skill đã mua"}
                        </Button>
                        <Button type="button" variant="outline" size="sm" onClick={() => void loadCatalog(true)} disabled={loading}>
                            <RefreshCw className={cn("size-4", loading && "animate-spin")} />
                            <span>Làm mới Chợ</span>
                        </Button>
                        <Button
                            type="button"
                            variant="ghost"
                            size="icon-sm"
                            title="Cấu hình nguồn Chợ (nâng cao)"
                            aria-label="Cấu hình nguồn Chợ (nâng cao)"
                            onClick={() => void openSourceModal()}
                        >
                            <Settings2 className="size-4" />
                        </Button>
                        <Button type="button" variant="outline" size="sm" onClick={() => void handleOpenFolder()}>
                            <FolderOpen className="size-4" />
                            <span>Mở thư mục</span>
                        </Button>
                        <Button type="button" size="sm" onClick={() => setImportOpen(true)}>
                            <Plus className="size-4" />
                            <span>Thêm Skill</span>
                        </Button>
                    </div>
                </div>
                <div className="mx-auto mt-4 flex max-w-7xl flex-wrap items-center gap-3">
                    <div className="relative min-w-[240px] flex-1 max-w-md">
                        <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" />
                        <Input
                            value={search}
                            onChange={(e) => setSearch(e.target.value)}
                            placeholder="Tìm Skill theo tên, mô tả, thẻ..."
                            className="pl-9"
                        />
                    </div>
                    <div className="flex flex-wrap items-center gap-1.5">
                        {([
                            ["all", "Tất cả"],
                            ["installed", "Đã cài"],
                            ["free", "Miễn phí"],
                            ["paid", "Trả phí"],
                            ["licensed", "Đã kích hoạt"],
                        ] as Array<[StoreFilter, string]>).map(([id, label]) => (
                            <button
                                key={id}
                                type="button"
                                onClick={() => setFilter(id)}
                                className={cn(
                                    "rounded-full border px-3 py-1 text-xs font-medium transition",
                                    filter === id
                                        ? "border-primary bg-primary text-primary-foreground"
                                        : "border-border bg-card text-muted-foreground hover:text-foreground",
                                )}
                            >
                                {label}
                            </button>
                        ))}
                    </div>
                </div>
            </header>

            <main className="thin-scrollbar min-h-0 flex-1 overflow-y-auto px-6 py-6">
                <div className="mx-auto max-w-7xl">
                    {loading ? (
                        <div className="flex items-center justify-center gap-2 py-20 text-sm text-muted-foreground">
                            <LoaderCircle className="size-4 animate-spin" />
                            <span>Đang tải danh mục Skill…</span>
                        </div>
                    ) : !filtered.length ? (
                        <div className="rounded-2xl border border-dashed border-border bg-card/50 p-12 text-center">
                            <Sparkles className="mx-auto size-8 text-muted-foreground" />
                            <p className="mt-3 text-sm font-medium">Chưa có Skill nào phù hợp bộ lọc</p>
                            <p className="mt-1 text-xs text-muted-foreground">Bạn có thể nhập Skill mới từ GitHub, file .zip hoặc thư mục máy.</p>
                        </div>
                    ) : (
                        <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
                            {filtered.map((pack) => {
                                const isPaid = pack.pricing?.type === "paid";
                                const buyUrl = pack.pricing?.buyUrl?.trim();
                                const canBuy = buyUrl && /^https:\/\//i.test(buyUrl) && URL.canParse(buyUrl);
                                const isBusy = busyId === pack.id;
                                const needsKey = isPaid && !pack.licensed;
                                const purchased = account?.items.some((item) => item.packId === pack.id && !item.revoked);
                                const agentCount = pack.agentCount ?? pack.agents?.length ?? 0;
                                const stepCount = pack.stepCount ?? pack.steps?.length ?? 0;
                                return (
                                    <article
                                        key={pack.id}
                                        className="flex flex-col justify-between rounded-2xl border border-border bg-card p-5 shadow-sm transition hover:border-primary/40"
                                    >
                                        <div>
                                            <div className="flex items-start justify-between gap-3">
                                                <div className="flex items-center gap-3 min-w-0">
                                                    <div className="grid size-11 shrink-0 place-items-center rounded-xl bg-foreground/[0.06] text-xl">
                                                        {pack.icon || "🎬"}
                                                    </div>
                                                    <div className="min-w-0">
                                                        <h2 className="truncate text-base font-semibold">{pack.name}</h2>
                                                        <div className="mt-0.5 flex flex-wrap items-center gap-1.5 text-[11px] text-muted-foreground">
                                                            {pack.version ? <span className="rounded bg-muted px-1.5 py-0.5 font-mono">v{pack.version}</span> : null}
                                                            <span className="inline-flex items-center gap-1"><Users className="size-3" />{agentCount} Agent</span>
                                                            {stepCount ? <span className="inline-flex items-center gap-1"><Layers className="size-3" />{stepCount} bước</span> : null}
                                                        </div>
                                                    </div>
                                                </div>
                                                <div className="flex shrink-0 flex-col items-end gap-1">
                                                    {isPaid ? (
                                                        <span className="rounded-full bg-amber-500/15 px-2.5 py-0.5 text-xs font-semibold text-amber-500">
                                                            {formatVnd(pack.pricing?.priceVnd)}
                                                        </span>
                                                    ) : (
                                                        <span className="rounded-full bg-emerald-500/15 px-2.5 py-0.5 text-xs font-semibold text-emerald-500">
                                                            Miễn phí
                                                        </span>
                                                    )}
                                                    {pack.licensed && isPaid ? (
                                                        <span className="rounded-full bg-emerald-500/15 px-2 py-0.5 text-[10px] font-medium text-emerald-500">
                                                            Đã kích hoạt
                                                        </span>
                                                    ) : null}
                                                    {pack.comingSoon ? (
                                                        <span className="rounded-full bg-muted px-2 py-0.5 text-[10px] font-medium text-muted-foreground">
                                                            Sắp ra mắt
                                                        </span>
                                                    ) : null}
                                                </div>
                                            </div>

                                            <p className="mt-3 line-clamp-3 text-sm leading-relaxed text-muted-foreground">
                                                {pack.description || "Gói quy trình Đa Agent tự động hóa sản xuất nội dung cho Muse Studio."}
                                            </p>
                                            {isPaid && <p className="mt-2 text-xs text-muted-foreground">Trọn đời trên 1 máy · Cập nhật miễn phí</p>}

                                            {pack.tags?.length ? (
                                                <div className="mt-3 flex flex-wrap gap-1.5">
                                                    {pack.tags.slice(0, 6).map((tag) => (
                                                        <span key={tag} className="rounded-md bg-foreground/[0.05] px-2 py-0.5 text-[11px] text-muted-foreground">
                                                            #{tag}
                                                        </span>
                                                    ))}
                                                </div>
                                            ) : null}

                                            {pack.installed && pack.validation ? (
                                                <div className="mt-3 flex items-center gap-1.5 text-xs">
                                                    {pack.validation.valid ? (
                                                        <span className="inline-flex items-center gap-1 text-emerald-500">
                                                            <CheckCircle2 className="size-3.5" /> Cấu trúc gói hợp lệ
                                                        </span>
                                                    ) : (
                                                        <span className="inline-flex items-center gap-1 text-amber-500">
                                                            <AlertTriangle className="size-3.5" /> {pack.validation.errors[0] || "Cần kiểm tra lại gói"}
                                                        </span>
                                                    )}
                                                </div>
                                            ) : null}
                                        </div>

                                        <div className="mt-5 flex flex-wrap items-center gap-2 border-t border-border pt-3.5">
                                            {isPaid && pack.licensed ? (
                                                <Button type="button" variant="outline" size="sm" onClick={() => setKeyTarget(pack)}>
                                                    <KeyRound className="size-4" /> Đổi mã
                                                </Button>
                                            ) : null}
                                            {pack.installed && !needsKey ? (
                                                <>
                                                    <Button
                                                        type="button"
                                                        size="sm"
                                                        className="flex-1"
                                                        onClick={() => navigate(`/swarm?createPack=${encodeURIComponent(pack.id)}`)}
                                                    >
                                                        <Workflow className="size-4" />
                                                        <span>Tạo dự án</span>
                                                    </Button>
                                                    {!isPaid ? (
                                                        <Button type="button" variant="outline" size="sm" disabled={isBusy} onClick={() => void handleExport(pack)} title="Xuất gói .zip">
                                                            <Archive className="size-4" />
                                                            <span>Xuất .zip</span>
                                                        </Button>
                                                    ) : null}
                                                    {pack.updateAvailable ? (
                                                        <Button type="button" variant="secondary" size="sm" disabled={isBusy} onClick={() => void handleInstall(pack)}>
                                                            <Download className="size-4" />
                                                            <span>Cập nhật</span>
                                                        </Button>
                                                    ) : null}
                                                    <Button type="button" variant="ghost" size="sm" onClick={() => void openDetail(pack.id)}>
                                                        <Info className="size-4" />
                                                        <span>Chi tiết</span>
                                                    </Button>
                                                </>
                                            ) : pack.comingSoon && !pack.installed ? (
                                                <span className="text-xs text-muted-foreground">Chưa mở cài đặt</span>
                                            ) : !needsKey ? (
                                                <Button type="button" size="sm" className="flex-1" disabled={isBusy} onClick={() => void handleInstall(pack)}>
                                                    {isBusy ? <LoaderCircle className="size-4 animate-spin" /> : <Download className="size-4" />}
                                                    <span>Cài đặt</span>
                                                </Button>
                                            ) : (
                                                <>
                                                    {purchased ? (
                                                        <Button type="button" size="sm" className="flex-1" onClick={() => setLibraryOpen(true)}>Đã mua · Kích hoạt</Button>
                                                    ) : canBuy ? (
                                                        <Button
                                                            type="button"
                                                            size="sm"
                                                            className="flex-1"
                                                            title={buyUrl}
                                                            onClick={() => window.open(buyUrl, "_blank", "noopener,noreferrer")}
                                                        >
                                                            <ExternalLink className="size-4" />
                                                            <span>Mua Skill</span>
                                                        </Button>
                                                    ) : !buyUrl ? (
                                                        <Button type="button" size="sm" className="flex-1" onClick={() => { setCheckout(pack); setLibraryOpen(true); }}>
                                                            {account ? "Mua bằng QR" : "Đăng nhập để mua"}
                                                        </Button>
                                                    ) : (
                                                        <span className="flex-1 text-xs text-muted-foreground">Liên hệ tác giả để mua mã.</span>
                                                    )}
                                                    <Button
                                                        type="button"
                                                        variant="outline"
                                                        size="sm"
                                                        onClick={() => setKeyTarget(pack)}
                                                    >
                                                        <KeyRound className="size-4" />
                                                        <span>Nhập mã Skill</span>
                                                    </Button>
                                                </>
                                            )}
                                        </div>
                                    </article>
                                );
                            })}
                        </div>
                    )}
                </div>
            </main>

            {/* Online Catalog Source Modal */}
            <SkillLibrary
                open={libraryOpen}
                onOpenChange={(open) => { setLibraryOpen(open); if (!open) setCheckout(null); }}
                account={account}
                onAccountChange={setAccount}
                checkout={checkout}
                packs={items}
                onActivated={(pack) => {
                    setFilter("licensed");
                    setSearch("");
                    toast.success(`Đã kích hoạt “${pack.name}”. ${pack.installed ? "Bạn có thể tạo dự án." : "Chọn Cài đặt để tải Skill."}`, workbenchMessageOptions.success);
                    void loadCatalog();
                }}
            />

            <Dialog.Root open={sourceOpen} onOpenChange={(open) => { if (!savingSource) setSourceOpen(open); }}>
                <Dialog.Portal>
                    <Dialog.Overlay className="fixed inset-0 z-[1100] bg-black/55 backdrop-blur-[1px]" />
                    <Dialog.Content className="fixed left-1/2 top-1/2 z-[1100] w-[min(520px,calc(100vw-32px))] -translate-x-1/2 -translate-y-1/2 rounded-2xl border border-border bg-popover p-6 text-popover-foreground shadow-2xl outline-none">
                        <Dialog.Title className="text-base font-semibold">Cấu hình Nguồn Chợ Skill online</Dialog.Title>
                        <Dialog.Description className="mt-1 text-xs leading-relaxed text-muted-foreground">
                            Chợ chính thức lấy danh sách và giá từ HTMediaKey. Bạn cũng có thể nhập URL danh mục JSON riêng.
                        </Dialog.Description>

                        <div className="mt-4 space-y-2">
                            <label className="text-xs font-medium">URL danh mục</label>
                            <Input
                                value={catalogUrlDraft}
                                onChange={(e) => setCatalogUrlDraft(e.target.value)}
                                placeholder="https://htmediakey.click/api/skills/catalog"
                                className="font-mono text-xs"
                                autoFocus
                            />
                            <p className="text-[11px] text-muted-foreground">
                                Ví dụ: <span className="font-mono">https://raw.githubusercontent.com/&lt;user&gt;/&lt;repo&gt;/main/catalog.json</span> hoặc URL từ server riêng của bạn. Nếu mất mạng, hệ thống sẽ tự động dùng danh mục cục bộ.
                            </p>
                        </div>

                        <footer className="mt-6 flex flex-wrap items-center justify-between gap-2">
                            <Button
                                type="button"
                                variant="ghost"
                                size="sm"
                                disabled={savingSource}
                                onClick={() => void handleSaveSource(true)}
                            >
                                Xóa về Chợ cục bộ
                            </Button>
                            <div className="flex gap-2">
                                <Button type="button" variant="outline" size="sm" disabled={savingSource} onClick={() => setSourceOpen(false)}>Hủy</Button>
                                <Button type="button" size="sm" disabled={savingSource} onClick={() => void handleSaveSource(false)}>
                                    {savingSource ? "Đang lưu…" : "Lưu & Đồng bộ"}
                                </Button>
                            </div>
                        </footer>
                    </Dialog.Content>
                </Dialog.Portal>
            </Dialog.Root>

            {/* Import Skill Modal */}
            <Dialog.Root open={importOpen} onOpenChange={(open) => { if (!importing) setImportOpen(open); }}>
                <Dialog.Portal>
                    <Dialog.Overlay className="fixed inset-0 z-[1100] bg-black/55 backdrop-blur-[1px]" />
                    <Dialog.Content className="fixed left-1/2 top-1/2 z-[1100] w-[min(520px,calc(100vw-32px))] -translate-x-1/2 -translate-y-1/2 rounded-2xl border border-border bg-popover p-6 text-popover-foreground shadow-2xl outline-none">
                        <Dialog.Title className="text-base font-semibold">Thêm Skill Pack mới</Dialog.Title>
                        <Dialog.Description className="mt-1 text-xs text-muted-foreground">
                            Hỗ trợ nhập từ Link GitHub, file .zip hoặc thư mục có sẵn trên máy. Nếu thiếu workflow.json, hệ thống sẽ tự động sinh khuôn chuẩn.
                        </Dialog.Description>

                        <div className="mt-4 grid grid-cols-3 gap-1.5 rounded-xl bg-muted/60 p-1">
                            {([
                                ["github", "Link GitHub", Globe],
                                ["zip", "File .zip", Upload],
                                ["folder", "Thư mục máy", FolderOpen],
                            ] as const).map(([tab, label, Icon]) => (
                                <button
                                    key={tab}
                                    type="button"
                                    onClick={() => setImportTab(tab)}
                                    className={cn(
                                        "flex items-center justify-center gap-1.5 rounded-lg px-2 py-2 text-xs font-medium transition",
                                        importTab === tab ? "bg-background text-foreground shadow-sm" : "text-muted-foreground hover:text-foreground",
                                    )}
                                >
                                    <Icon className="size-3.5" />
                                    <span>{label}</span>
                                </button>
                            ))}
                        </div>

                        <div className="mt-4 space-y-3">
                            {importTab === "github" ? (
                                <div className="space-y-1.5">
                                    <label className="text-xs font-medium">Đường dẫn kho / thư mục GitHub</label>
                                    <Input
                                        value={githubUrl}
                                        onChange={(e) => setGithubUrl(e.target.value)}
                                        placeholder="https://github.com/user/repo hoặc .../tree/main/ten-skill"
                                    />
                                </div>
                            ) : importTab === "folder" ? (
                                <div className="space-y-1.5">
                                    <label className="text-xs font-medium">Đường dẫn tuyệt đối thư mục trên máy</label>
                                    <Input
                                        value={folderPath}
                                        onChange={(e) => setFolderPath(e.target.value)}
                                        placeholder="D:\skills\my-swarm-skill"
                                    />
                                </div>
                            ) : (
                                <div className="space-y-2">
                                    <input
                                        ref={zipInputRef}
                                        type="file"
                                        accept=".zip"
                                        className="hidden"
                                        onChange={(e) => handleZipPick(e.target.files?.[0] ?? null)}
                                    />
                                    <button
                                        type="button"
                                        onClick={() => zipInputRef.current?.click()}
                                        className="flex w-full flex-col items-center justify-center gap-2 rounded-xl border border-dashed border-border bg-muted/30 p-6 text-center transition hover:bg-muted/60"
                                    >
                                        <Upload className="size-6 text-muted-foreground" />
                                        <span className="text-xs font-medium">
                                            {zipFile ? `Đã chọn: ${zipFile.name}` : "Nhấn để chọn file gói Skill (.zip)"}
                                        </span>
                                    </button>
                                </div>
                            )}
                        </div>

                        <footer className="mt-6 flex justify-end gap-2">
                            <Button type="button" variant="outline" disabled={importing} onClick={() => setImportOpen(false)}>Hủy</Button>
                            <Button type="button" disabled={importing} onClick={() => void handleImportSubmit()}>
                                {importing ? <LoaderCircle className="size-4 animate-spin" /> : <Plus className="size-4" />}
                                <span>{importing ? "Đang nhập…" : "Nhập Skill"}</span>
                            </Button>
                        </footer>
                    </Dialog.Content>
                </Dialog.Portal>
            </Dialog.Root>

            {/* License Key Modal */}
            <Dialog.Root open={Boolean(keyTarget)} onOpenChange={(open) => { if (!open && !activating) closeActivation(); }}>
                <Dialog.Portal>
                    <Dialog.Overlay className="fixed inset-0 z-[1100] bg-black/55 backdrop-blur-[1px]" />
                    <Dialog.Content className="fixed left-1/2 top-1/2 z-[1100] w-[min(440px,calc(100vw-32px))] -translate-x-1/2 -translate-y-1/2 rounded-2xl border border-border bg-popover p-6 text-popover-foreground shadow-2xl outline-none">
                        <Dialog.Title className="text-base font-semibold">Kích hoạt Skill</Dialog.Title>
                        <Dialog.Description className="mt-1 text-xs text-muted-foreground">
                            Nhập mã bạn nhận được khi mua “{keyTarget?.name}”. Mã MuseRouter chỉ dùng để kích hoạt MuseRouter.
                        </Dialog.Description>
                        <Input
                            className="mt-4 font-mono"
                            type="password"
                            autoComplete="off"
                            aria-label="Mã kích hoạt Skill"
                            disabled={activating}
                            value={licenseKey}
                            onChange={(e) => setLicenseKey(e.target.value)}
                            placeholder="Dán mã kích hoạt Skill"
                            autoFocus
                            onKeyDown={(e) => { if (e.key === "Enter") void handleActivateKey(); }}
                        />
                        <footer className="mt-5 flex justify-end gap-2">
                            <Button type="button" variant="outline" disabled={activating} onClick={closeActivation}>Hủy</Button>
                            <Button type="button" disabled={activating || !licenseKey.trim()} onClick={() => void handleActivateKey()}>
                                {activating ? "Đang kích hoạt…" : "Kích hoạt"}
                            </Button>
                        </footer>
                    </Dialog.Content>
                </Dialog.Portal>
            </Dialog.Root>

            {/* Pack Detail Modal */}
            <Dialog.Root open={Boolean(detailPackId)} onOpenChange={(open) => { if (!open) setDetailPackId(null); }}>
                <Dialog.Portal>
                    <Dialog.Overlay className="fixed inset-0 z-[1100] bg-black/55 backdrop-blur-[1px]" />
                    <Dialog.Content className="fixed left-1/2 top-1/2 z-[1100] flex max-h-[85vh] w-[min(720px,calc(100vw-32px))] -translate-x-1/2 -translate-y-1/2 flex-col rounded-2xl border border-border bg-popover text-popover-foreground shadow-2xl outline-none">
                        <div className="flex items-center justify-between border-b border-border px-6 py-4">
                            <div>
                                <Dialog.Title className="text-base font-semibold">
                                    {detail?.workflow?.name || detailPackId}
                                </Dialog.Title>
                                <Dialog.Description className="text-xs text-muted-foreground">
                                    Cấu trúc Pipeline workflow.json và danh sách Agent vai trò trong Skill Pack.
                                </Dialog.Description>
                            </div>
                            {detailPackId ? (
                                <Button
                                    type="button"
                                    variant="ghost"
                                    size="sm"
                                    className="text-destructive hover:text-destructive"
                                    disabled={busyId === detailPackId}
                                    onClick={() => void handleDelete(detailPackId)}
                                >
                                    <Trash2 className="size-4" />
                                    <span>Gỡ Skill</span>
                                </Button>
                            ) : null}
                        </div>

                        <div className="thin-scrollbar min-h-0 flex-1 space-y-5 overflow-y-auto px-6 py-4">
                            {detailLoading ? (
                                <div className="flex items-center justify-center gap-2 py-12 text-sm text-muted-foreground">
                                    <LoaderCircle className="size-4 animate-spin" />
                                    <span>Đang đọc cấu trúc Skill…</span>
                                </div>
                            ) : detail ? (
                                <>
                                    <section className="rounded-xl border border-border bg-card/60 p-3.5 text-xs">
                                        <div className="flex items-center justify-between">
                                            <span className="font-semibold">Kiểm tra gói (Validator)</span>
                                            <span className={cn("font-medium", detail.validation.valid ? "text-emerald-500" : "text-amber-500")}>
                                                {detail.validation.valid ? "Hợp lệ" : "Có cảnh báo / lỗi"}
                                            </span>
                                        </div>
                                        {detail.validation.errors.map((e, i) => (
                                            <p key={i} className="mt-1 text-destructive">• {e}</p>
                                        ))}
                                        {detail.validation.warnings.map((w, i) => (
                                            <p key={i} className="mt-1 text-amber-500">• {w}</p>
                                        ))}
                                    </section>

                                    <section>
                                        <h3 className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                                            Quy trình Pipeline ({detail.workflow.steps.length} bước)
                                        </h3>
                                        <div className="space-y-2">
                                            {detail.workflow.steps.map((step, idx) => (
                                                <div key={step.id} className="flex items-center justify-between gap-3 rounded-xl border border-border bg-card px-3.5 py-2.5 text-xs">
                                                    <div className="flex items-center gap-2.5 min-w-0">
                                                        <span className="grid size-6 shrink-0 place-items-center rounded-full bg-primary/15 font-mono text-[11px] font-semibold text-primary">
                                                            {idx + 1}
                                                        </span>
                                                        <div className="min-w-0">
                                                            <p className="truncate font-medium">{step.name || step.id}</p>
                                                            <p className="truncate text-[11px] text-muted-foreground">
                                                                Loại: {step.type} {step.agentId ? `· Agent: ${step.agentId}` : ""}
                                                            </p>
                                                        </div>
                                                    </div>
                                                    {step.pauseInGatedMode ? (
                                                        <span className="shrink-0 rounded-full bg-amber-500/15 px-2 py-0.5 text-[10px] font-medium text-amber-500">
                                                            Cổng duyệt Gate
                                                        </span>
                                                    ) : null}
                                                </div>
                                            ))}
                                        </div>
                                    </section>

                                    <section>
                                        <h3 className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                                            Đội ngũ Agent ({(detail.agents ?? detail.agentPreviews ?? []).length})
                                        </h3>
                                        <div className="space-y-2">
                                            {(detail.agents ?? detail.agentPreviews ?? []).map((ag) => (
                                                <details key={ag.id} className="rounded-xl border border-border bg-card px-3.5 py-2.5 text-xs">
                                                    <summary className="cursor-pointer font-medium">
                                                        {detail.workflow?.agents?.find(a=>a.id===ag.id)?.profile?.displayName || ag.name} <span className="ml-1 font-mono text-[11px] text-muted-foreground">({ag.id})</span>
                                                    </summary>
                                                    <pre className="mt-2 max-h-48 overflow-auto whitespace-pre-wrap rounded-lg bg-muted/50 p-2.5 font-mono text-[11px] text-muted-foreground">
                                                        {ag.preview || ag.content || "(Chưa có nội dung AGENT.md)"}
                                                    </pre>
                                                </details>
                                            ))}
                                        </div>
                                    </section>
                                </>
                            ) : null}
                        </div>

                        <footer className="flex justify-end gap-2 border-t border-border px-6 py-3.5">
                            <Button type="button" variant="outline" onClick={() => setDetailPackId(null)}>Đóng</Button>
                            {detailPackId ? (
                                <Button type="button" onClick={() => { setDetailPackId(null); navigate(`/swarm?createPack=${encodeURIComponent(detailPackId)}`); }}>
                                    <Workflow className="size-4" />
                                    <span>Tạo dự án từ Skill này</span>
                                </Button>
                            ) : null}
                        </footer>
                    </Dialog.Content>
                </Dialog.Portal>
            </Dialog.Root>
        </div>
    );
}
