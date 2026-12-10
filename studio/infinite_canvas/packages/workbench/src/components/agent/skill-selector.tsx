import { useEffect, useState } from "react";
import { Check, Clapperboard, FolderOpen, Music, RefreshCw, Sparkles } from "lucide-react";
import { toast } from "sonner";
import { Button } from "@infinite-canvas/plugin-sdk/ui/button";
import { Popover, PopoverContent, PopoverTrigger } from "@infinite-canvas/plugin-sdk/ui/popover";
import { cn } from "@infinite-canvas/plugin-sdk/ui/utils";
import { workbenchMessageOptions } from "@workbench/components/ui/sonner";
import { useSkillStore, type SkillAutoMode } from "@workbench/stores/use-skill-store";

export function SkillSelector({ compact = false }: { compact?: boolean }) {
    const [open, setOpen] = useState(false);
    const skillId = useSkillStore((state) => state.skillId);
    const autoMode = useSkillStore((state) => state.autoMode);
    const skills = useSkillStore((state) => state.skills);
    const loading = useSkillStore((state) => state.loading);
    const loaded = useSkillStore((state) => state.loaded);
    const loadSkills = useSkillStore((state) => state.loadSkills);
    const selectSkill = useSkillStore((state) => state.selectSkill);
    const setAutoMode = useSkillStore((state) => state.setAutoMode);
    const openSkillsFolder = useSkillStore((state) => state.openSkillsFolder);
    const openAudioFolder = useSkillStore((state) => state.openAudioFolder);

    useEffect(() => {
        if (!loaded && !loading) {
            void loadSkills();
        }
    }, [loaded, loading, loadSkills]);

    const activeSkill = skills.find((item) => item.id === skillId) ?? null;

    const handleReload = async () => {
        const list = await loadSkills(true);
        toast.success(`Đã tải lại ${list.length} Skill`, workbenchMessageOptions.success);
    };

    const handleOpenSkillsFolder = async () => {
        const res = await openSkillsFolder();
        if (!res.ok) {
            toast.error("Không thể mở thư mục Skill.", workbenchMessageOptions.error);
        }
    };

    const handleOpenAudioFolder = async () => {
        const res = await openAudioFolder();
        if (!res.ok) {
            toast.error("Không thể mở kho SFX / Nhạc nền.", workbenchMessageOptions.error);
        }
    };

    return (
        <Popover open={open} onOpenChange={(next) => {
            setOpen(next);
            if (next && !loading && !skills.length) {
                void loadSkills();
            }
        }}>
            <PopoverTrigger asChild>
                <Button
                    type="button"
                    variant={activeSkill ? "secondary" : compact ? "ghost" : "outline"}
                    size={compact ? "xs" : "default"}
                    aria-label="Chọn Skill đạo diễn"
                    title={activeSkill ? `Skill đang bật: ${activeSkill.name} (${autoMode === "auto" ? "Tự động 100%" : "Duyệt từng chặng"})` : "Chọn Skill quy trình làm phim / sáng tạo"}
                    className={cn(
                        "shrink-0 rounded-full font-normal",
                        compact ? "h-7 max-w-[140px] gap-1 px-2 text-xs" : "h-8 max-w-[210px] gap-1.5 px-2.5 text-sm sm:px-3",
                        activeSkill && "border border-primary/30 bg-primary/10 text-foreground hover:bg-primary/15",
                    )}
                >
                    {activeSkill?.icon ? (
                        <span className="shrink-0 leading-none" aria-hidden="true">{activeSkill.icon}</span>
                    ) : (
                        <Clapperboard className={cn("shrink-0", compact ? "size-3.5" : "size-4")} aria-hidden="true" />
                    )}
                    <span className="truncate">
                        {activeSkill ? activeSkill.name : "Skill"}
                    </span>
                    {activeSkill && autoMode === "auto" ? (
                        <span className="hidden shrink-0 rounded-full bg-primary/20 px-1.5 py-0.5 text-[10px] font-medium leading-none sm:inline">
                            Tự động
                        </span>
                    ) : null}
                </Button>
            </PopoverTrigger>
            <PopoverContent
                align="start"
                side="top"
                collisionPadding={12}
                onOpenAutoFocus={(event) => event.preventDefault()}
                className="w-[min(360px,calc(100vw-24px))] p-3"
            >
                <div className="space-y-3">
                    <div className="flex items-center justify-between gap-2">
                        <div className="flex items-center gap-1.5 text-sm font-medium">
                            <Sparkles className="size-4 text-primary" aria-hidden="true" />
                            <span>Kỹ năng đạo diễn (Skill)</span>
                        </div>
                        <Button
                            type="button"
                            variant="ghost"
                            size="xs"
                            className="h-7 gap-1 px-2 text-xs text-muted-foreground hover:text-foreground"
                            disabled={loading}
                            onClick={() => void handleReload()}
                        >
                            <RefreshCw className={cn("size-3.5", loading && "animate-spin")} aria-hidden="true" />
                            <span>Tải lại Skill</span>
                        </Button>
                    </div>

                    <div className="space-y-1.5">
                        <p className="text-[11px] font-medium text-muted-foreground">Chế độ thực thi</p>
                        <div className="grid grid-cols-2 gap-1 rounded-lg border bg-muted/50 p-1" role="radiogroup" aria-label="Chế độ thực thi Skill">
                            {([
                                ["step", "Duyệt từng chặng"],
                                ["auto", "Tự động 100%"],
                            ] as Array<[SkillAutoMode, string]>).map(([mode, label]) => (
                                <button
                                    key={mode}
                                    type="button"
                                    role="radio"
                                    aria-checked={autoMode === mode}
                                    onClick={() => setAutoMode(mode)}
                                    className={cn(
                                        "rounded-md px-2 py-1.5 text-xs font-medium transition-colors",
                                        autoMode === mode
                                            ? "bg-background text-foreground shadow-sm"
                                            : "text-muted-foreground hover:text-foreground",
                                    )}
                                >
                                    {label}
                                </button>
                            ))}
                        </div>
                    </div>

                    <div className="max-h-[260px] space-y-1 overflow-y-auto pr-0.5 thin-scrollbar">
                        <button
                            type="button"
                            onClick={() => { selectSkill(null); setOpen(false); }}
                            className={cn(
                                "flex w-full items-start gap-2.5 rounded-lg border px-2.5 py-2 text-left transition-colors",
                                !skillId
                                    ? "border-primary/40 bg-primary/8 text-foreground"
                                    : "border-transparent hover:bg-muted/60",
                            )}
                        >
                            <span className="mt-0.5 text-base leading-none" aria-hidden="true">✨</span>
                            <div className="min-w-0 flex-1">
                                <div className="flex items-center justify-between gap-2">
                                    <span className="truncate text-xs font-medium">Mặc định (Không dùng Skill)</span>
                                    {!skillId ? <Check className="size-3.5 shrink-0 text-primary" /> : null}
                                </div>
                                <p className="mt-0.5 line-clamp-2 text-[11px] text-muted-foreground">
                                    Trợ lý sáng tạo tự do không áp đặt quy trình cố định.
                                </p>
                            </div>
                        </button>

                        {skills.map((skill) => {
                            const selected = skill.id === skillId;
                            return (
                                <button
                                    key={skill.id}
                                    type="button"
                                    onClick={() => { selectSkill(skill.id); setOpen(false); }}
                                    className={cn(
                                        "flex w-full items-start gap-2.5 rounded-lg border px-2.5 py-2 text-left transition-colors",
                                        selected
                                            ? "border-primary/40 bg-primary/8 text-foreground"
                                            : "border-transparent hover:bg-muted/60",
                                    )}
                                >
                                    <span className="mt-0.5 text-base leading-none" aria-hidden="true">
                                        {skill.icon || "🎬"}
                                    </span>
                                    <div className="min-w-0 flex-1">
                                        <div className="flex items-center justify-between gap-2">
                                            <span className="truncate text-xs font-medium">{skill.name}</span>
                                            {selected ? <Check className="size-3.5 shrink-0 text-primary" /> : null}
                                        </div>
                                        {skill.description ? (
                                            <p className="mt-0.5 line-clamp-2 text-[11px] text-muted-foreground">
                                                {skill.description}
                                            </p>
                                        ) : null}
                                    </div>
                                </button>
                            );
                        })}

                        {loaded && !loading && !skills.length ? (
                            <p className="px-2 py-3 text-center text-xs text-muted-foreground">
                                Chưa tìm thấy Skill nào trong thư mục Skill.
                            </p>
                        ) : null}
                    </div>

                    {activeSkill ? (
                        <div className="flex items-center justify-between gap-2 rounded-lg border border-primary/20 bg-primary/5 px-2.5 py-1.5 text-[11px] text-muted-foreground">
                            <span className="truncate font-medium text-foreground">🎞️ HyperFrames Editor đã sẵn sàng</span>
                            <span className="shrink-0 rounded-full bg-primary/15 px-1.5 py-0.5 text-[10px] font-medium text-primary">
                                {autoMode === "auto" ? "Tự động" : "Từng chặng"}
                            </span>
                        </div>
                    ) : null}

                    <div className="grid grid-cols-2 gap-1.5 border-t pt-2.5">
                        <Button
                            type="button"
                            variant="outline"
                            size="xs"
                            className="h-7 justify-start gap-1.5 px-2 text-xs font-normal"
                            onClick={() => void handleOpenSkillsFolder()}
                        >
                            <FolderOpen className="size-3.5 shrink-0" aria-hidden="true" />
                            <span className="truncate">Mở thư mục Skill</span>
                        </Button>
                        <Button
                            type="button"
                            variant="outline"
                            size="xs"
                            className="h-7 justify-start gap-1.5 px-2 text-xs font-normal"
                            onClick={() => void handleOpenAudioFolder()}
                        >
                            <Music className="size-3.5 shrink-0" aria-hidden="true" />
                            <span className="truncate">Kho SFX / Nhạc nền</span>
                        </Button>
                    </div>
                </div>
            </PopoverContent>
        </Popover>
    );
}
