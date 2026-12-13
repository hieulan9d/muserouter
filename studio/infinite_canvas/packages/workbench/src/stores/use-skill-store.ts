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
        "- Dừng lại trình bày ngắn gọn kết quả và hỏi người dùng xác nhận ở các mốc quan trọng (kịch bản & phân cảnh, tạo hình nhân vật/bối cảnh, xem trước phân cảnh và trước khi dựng ghép phim cuối bằng hf_compose / movie_render).",
        "- Chỉ chuyển sang chặng kế tiếp sau khi người dùng đồng ý hoặc điều chỉnh.",
        "- Khi người dùng đã yêu cầu tạo ảnh/video/phim cho chặng hiện tại, PHẢI gọi công cụ tạo thực tế ngay (trên Bảng vẽ: canvas_create_generation_flow với autoRun=true; trên Sáng tạo: generate_image / generate_video), không chỉ hứa suông bằng chữ.",
    ].join("\n"),
    auto: [
        "[CHẾ ĐỘ THỰC THI: TỰ ĐỘNG 100%]",
        "- QUY TẮC THỰC THI BẮT BUỘC: Khi người dùng yêu cầu tạo ảnh, tạo video hoặc làm phim, TUYỆT ĐỐI KHÔNG chỉ viết câu hứa hẹn như 'Tôi sẽ làm...' rồi dừng lại và KHÔNG tự tạo ảnh/video trực tiếp trong khung chat! Bạn PHẢI xuất khối JSON gọi công cụ (```json {\"tool_calls\": [...]} ```) NGAY TRONG LƯỢT NÀY.",
        "- Trên Bảng vẽ: gọi NGAY canvas_create_generation_flow({ mode: \"image\"|\"video\", autoRun: true, title, prompt, model: \"muse-image\"|\"muse-video\", size: \"9:16\"|\"16:9\"|\"1:1\", seconds: \"5\"|\"8\"|\"10\", referenceNodeIds: [...] }) để tạo các node ảnh nhân vật/phân cảnh thực tế -> gọi generation_get_status({ scope: \"canvas\", nodeIds: [...] }) (công cụ này sẽ TỰ ĐỘNG CHỜ tới khi tất cả các node hoàn tất xong mới trả về!) -> ngay khi ảnh hoàn tất, GỌI NGAY các node video (mode: \"video\", autoRun: true, seconds <= 10, referenceNodeIds: [id ảnh]) -> gọi generation_get_status chờ video hoàn tất -> gọi sfx_list -> gọi hf_compose (hoặc movie_render) -> gọi video_qc_inspect để kiểm duyệt bản phim hoàn chỉnh.",
        "- Trên Sáng tạo: gọi NGAY update_plan rồi gọi generate_image / generate_video để tạo thẻ thực thi, không dừng hỏi lại giữa chặng.",
        "- KHÔNG dừng hỏi xác nhận giữa các chặng; chủ động chạy liên hoàn cho tới khi bàn giao bản phim hoàn chỉnh.",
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
