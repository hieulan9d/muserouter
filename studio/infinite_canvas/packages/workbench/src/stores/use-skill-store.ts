import { create } from "zustand";
import { persist } from "zustand/middleware";

export interface SkillSummary {
    id: string;
    name: string;
    icon?: string;
    description: string;
    folderPath?: string;
}

export interface SkillDetail extends SkillSummary {
    content: string;
}

export type SkillAutoMode = "step" | "auto";

interface SkillState {
    skillId: string | null;
    autoMode: SkillAutoMode;
    skills: SkillSummary[];
    skillsDir: string;
    loading: boolean;
    loaded: boolean;
    error: string | null;
    contentCache: Record<string, SkillDetail>;
    loadSkills: (force?: boolean) => Promise<SkillSummary[]>;
    selectSkill: (id: string | null) => void;
    setAutoMode: (mode: SkillAutoMode) => void;
    getActiveSkillPrompt: () => Promise<string>;
    openSkillsFolder: () => Promise<{ ok: boolean; path?: string; error?: string }>;
    openAudioFolder: () => Promise<{ ok: boolean; path?: string; error?: string }>;
}

const MODE_INSTRUCTIONS: Record<SkillAutoMode, string> = {
    step: [
        "[CHẾ ĐỘ THỰC THI: DUYỆT TỪNG CHẶNG]",
        "- Thực hiện quy trình theo từng chặng rõ ràng.",
        "- Dừng lại trình bày ngắn gọn kết quả và hỏi người dùng xác nhận ở các mốc quan trọng (kịch bản & phân cảnh, tạo hình nhân vật/bối cảnh, xem trước phân cảnh và trước khi dựng ghép phim cuối bằng movie_render).",
        "- Chỉ chuyển sang chặng kế tiếp sau khi người dùng đồng ý hoặc điều chỉnh.",
    ].join("\n"),
    auto: [
        "[CHẾ ĐỘ THỰC THI: TỰ ĐỘNG 100%]",
        "- Không dừng lại hỏi người dùng giữa các chặng.",
        "- Sau khi nhận ý tưởng, hãy chủ động lập kế hoạch và tự động thực thi liên hoàn toàn bộ quy trình theo Skill (khóa nhân vật/bối cảnh -> tạo ảnh phân cảnh -> tạo video từng cảnh -> tra cứu kho âm thanh qua sfx_list -> dựng ghép bản phim hoàn chỉnh bằng movie_render) cho tới khi bàn giao sản phẩm cuối cùng.",
        "- Nếu công cụ yêu cầu xác nhận trên giao diện (như thẻ tạo ảnh/video), hãy tạo thẻ tiếp theo ngay khi lượt trước hoàn tất và tiếp tục không ngắt quãng.",
    ].join("\n"),
};

export const useSkillStore = create<SkillState>()(
    persist(
        (set, get) => ({
            skillId: null,
            autoMode: "step",
            skills: [],
            skillsDir: "",
            loading: false,
            loaded: false,
            error: null,
            contentCache: {},

            loadSkills: async (force = false) => {
                if (get().loading) return get().skills;
                set({ loading: true, error: null, ...(force ? { contentCache: {} } : {}) });
                try {
                    const response = await fetch("/api/skills", { cache: "no-store" });
                    if (!response.ok) {
                        throw new Error(`HTTP ${response.status}`);
                    }
                    const data = (await response.json()) as { skillsDir?: string; skills?: SkillSummary[] };
                    const skills = Array.isArray(data.skills) ? data.skills : [];
                    set({
                        skills,
                        skillsDir: data.skillsDir ?? "",
                        loading: false,
                        loaded: true,
                        error: null,
                    });
                    return skills;
                } catch (err) {
                    const message = err instanceof Error ? err.message : String(err);
                    set({ loading: false, loaded: true, error: message });
                    return get().skills;
                }
            },

            selectSkill: (id) => set({ skillId: id }),

            setAutoMode: (mode) => set({ autoMode: mode }),

            getActiveSkillPrompt: async () => {
                const { skillId, autoMode, contentCache } = get();
                if (!skillId) return "";
                let detail: SkillDetail | undefined = contentCache[skillId];
                if (!detail) {
                    try {
                        const response = await fetch(`/api/skills/${encodeURIComponent(skillId)}`, { cache: "no-store" });
                        if (!response.ok) return "";
                        const parsed = (await response.json()) as SkillDetail;
                        if (!parsed?.content) return "";
                        detail = parsed;
                        set((state) => ({
                            contentCache: { ...state.contentCache, [skillId]: parsed },
                        }));
                    } catch {
                        return "";
                    }
                }
                const title = [detail.icon, detail.name].filter(Boolean).join(" ").trim() || detail.id;
                return [
                    "",
                    "---",
                    `[SKILL ĐANG KÍCH HOẠT: ${title}]`,
                    detail.content.trim(),
                    "",
                    MODE_INSTRUCTIONS[autoMode],
                    "---",
                ].join("\n");
            },

            openSkillsFolder: async () => {
                try {
                    const response = await fetch("/api/skills/open-folder", { method: "POST" });
                    const data = (await response.json().catch(() => ({}))) as { ok?: boolean; path?: string; error?: string };
                    if (!response.ok || data.ok === false) {
                        return { ok: false, error: data.error || `HTTP ${response.status}` };
                    }
                    return { ok: true, path: data.path };
                } catch (err) {
                    return { ok: false, error: err instanceof Error ? err.message : String(err) };
                }
            },

            openAudioFolder: async () => {
                try {
                    const response = await fetch("/api/audio-library/open-folder", { method: "POST" });
                    const data = (await response.json().catch(() => ({}))) as { ok?: boolean; path?: string; error?: string };
                    if (!response.ok || data.ok === false) {
                        return { ok: false, error: data.error || `HTTP ${response.status}` };
                    }
                    return { ok: true, path: data.path };
                } catch (err) {
                    return { ok: false, error: err instanceof Error ? err.message : String(err) };
                }
            },
        }),
        {
            name: "muse-studio-skill-selection",
            partialize: (state) => ({
                skillId: state.skillId,
                autoMode: state.autoMode,
            }),
        },
    ),
);
