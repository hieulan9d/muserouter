import { tool, zodSchema, type ToolSet } from "ai";
import { toast } from "sonner";
import { z } from "zod";
import { useAgentStore } from "@workbench/stores/use-agent-store";
import { useSkillStore } from "@workbench/stores/use-skill-store";

function resolveCanvasNodeIdIfPresent(nodeId: string | undefined): string | undefined {
    if (!nodeId) return nodeId;
    const nodes = useAgentStore.getState().canvasContext?.snapshot.nodes;
    if (!nodes?.length) return nodeId;
    if (nodes.some((n) => n.id === nodeId)) return nodeId;
    const compact = nodeId.replace(/_/g, "");
    const match = nodes.find((n) => n.id.replace(/_/g, "") === compact);
    return match ? match.id : nodeId;
}

const movieClipSchema = z.object({
    nodeId: z.string().optional().describe("ID node video trên Bảng vẽ"),
    key: z.string().optional().describe("storageKey của video"),
    trimStart: z.number().min(0).optional().describe("Giây bắt đầu"),
    trimEnd: z.number().min(0).optional().describe("Giây kết thúc"),
    transition: z.enum(["cut", "fade", "dissolve", "wipeleft", "wiperight", "slideleft", "slideright", "zoomin"]).optional().describe("Chuyển cảnh"),
    transitionDuration: z.number().min(0.1).max(2.5).optional().describe("Thời lượng chuyển cảnh (s)"),
    caption: z.string().optional().describe("Phụ đề clip"),
    volume: z.number().min(0).max(2).optional().describe("Âm lượng (0..2)"),
});

const movieTextOverlaySchema = z.object({
    text: z.string().min(1).describe("Nội dung chữ"),
    start: z.number().min(0).describe("Giây bắt đầu"),
    end: z.number().min(0).describe("Giây kết thúc"),
    position: z.enum(["top", "center", "bottom"]).optional().describe("Vị trí"),
    style: z.enum(["title", "subtitle", "credit"]).optional().describe("Kiểu chữ"),
    fontSize: z.number().min(14).max(120).optional().describe("Cỡ chữ"),
    color: z.string().optional().describe("Màu chữ"),
});

const movieBgmSchema = z.object({
    file: z.string().min(1).describe("Tên file BGM từ sfx_list"),
    volume: z.number().min(0).max(2).optional().describe("Âm lượng BGM"),
    fadeIn: z.number().min(0).max(10).optional().describe("Fade-in (s)"),
    fadeOut: z.number().min(0).max(10).optional().describe("Fade-out (s)"),
    loop: z.boolean().optional().describe("Lặp BGM"),
});

const movieSfxSchema = z.object({
    file: z.string().min(1).describe("Tên file SFX từ sfx_list"),
    at: z.number().min(0).describe("Mốc giây phát SFX"),
    volume: z.number().min(0).max(2).optional().describe("Âm lượng SFX"),
});

export const movieRenderInputSchema = z.object({
    title: z.string().optional().describe("Tên phim"),
    aspectRatio: z.enum(["16:9", "9:16", "1:1"]).optional().describe("Tỷ lệ khung hình"),
    clips: z.array(movieClipSchema).min(1).describe("Danh sách clip nối ghép"),
    texts: z.array(movieTextOverlaySchema).optional().describe("Chữ/tiêu đề theo thời gian"),
    bgm: z.union([z.string().min(1), movieBgmSchema]).optional().describe("Nhạc nền BGM"),
    sfx: z.array(movieSfxSchema).optional().describe("Hiệu ứng âm thanh SFX"),
    outputPath: z.string().optional().describe("Đường dẫn xuất thêm .mp4"),
});

const hfClipSchema = z.object({
    nodeId: z.string().optional().describe("ID node video"),
    key: z.string().optional().describe("storageKey video"),
    trimStart: z.number().min(0).optional().describe("Giây bắt đầu"),
    duration: z.number().min(0.2).optional().describe("Thời lượng (s)"),
    transition: z.enum(["cut", "fade", "zoom", "slide", "wipe", "flash"]).optional().describe("Chuyển cảnh"),
    caption: z.string().optional().describe("Phụ đề clip"),
    volume: z.number().min(0).max(2).optional().describe("Âm lượng (0..2)"),
});

const hfTextSchema = z.object({
    id: z.string().optional().describe("ID phần tử"),
    text: z.string().min(1).describe("Nội dung chữ"),
    start: z.number().min(0).describe("Giây bắt đầu"),
    duration: z.number().min(0.2).describe("Thời lượng (s)"),
    position: z.enum(["top", "center", "bottom"]).optional().describe("Vị trí"),
    animation: z.enum(["blur-in", "slide-up", "pop", "fade"]).optional().describe("Hiệu ứng chữ"),
    color: z.string().optional().describe("Màu chữ"),
    bgBox: z.boolean().optional().describe("Nền mờ sau chữ"),
});

export const hfComposeInputSchema = z.object({
    hfProjectId: z.string().optional().describe("Mã dự án HyperFrames"),
    title: z.string().optional().describe("Tên phim"),
    aspectRatio: z.enum(["16:9", "9:16", "1:1"]).optional().describe("Tỷ lệ khung hình"),
    clips: z.array(hfClipSchema).min(1).describe("Danh sách clip"),
    texts: z.array(hfTextSchema).optional().describe("Chữ động GSAP"),
    bgm: z.union([z.string().min(1), movieBgmSchema]).optional().describe("Nhạc nền BGM"),
    sfx: z.array(movieSfxSchema).optional().describe("Hiệu ứng SFX"),
    autoRender: z.boolean().optional().describe("Render .mp4 ngay (mặc định true)"),
    quality: z.enum(["draft", "looks", "delivery"]).optional().describe("Chất lượng render"),
    outputPath: z.string().optional().describe("Đường dẫn xuất thêm .mp4"),
});

export type MovieRenderInput = z.infer<typeof movieRenderInputSchema>;
export type HfComposeInput = z.infer<typeof hfComposeInputSchema>;

export interface MovieRenderResult {
    ok: boolean;
    storageKey: string;
    url: string;
    assetUrl?: string;
    durationSec: number;
    width: number;
    height: number;
    bytes?: number;
    title: string;
    outputPath?: string;
    hfProjectId?: string;
}

export interface RenderedMovieMeta {
    source: "ffmpeg" | "hyperframes";
    title: string;
    aspectRatio?: "16:9" | "9:16" | "1:1";
    clipCount?: number;
    bgmLabel?: string;
    hfProjectId?: string;
}

export interface FilmmakingToolsOptions {
    projectId?: string;
    skillId?: string | null;
    onMovieRendered?: (result: MovieRenderResult, meta: RenderedMovieMeta) => Promise<Record<string, unknown> | void>;
}

async function fetchJson<T>(url: string, init?: RequestInit): Promise<T> {
    const response = await fetch(url, init);
    const text = await response.text();
    let payload: unknown = null;
    try {
        payload = text ? JSON.parse(text) : null;
    } catch {
        payload = { error: text };
    }
    if (!response.ok) {
        const message = (payload && typeof payload === "object" && "error" in payload && typeof (payload as { error?: unknown }).error === "string")
            ? (payload as { error: string }).error
            : `HTTP ${response.status}`;
        const err = new Error(message) as Error & { details?: unknown };
        err.details = payload;
        throw err;
    }
    return payload as T;
}

function bgmLabelOf(bgm: MovieRenderInput["bgm"]): string | undefined {
    if (!bgm) return undefined;
    return typeof bgm === "string" ? bgm : bgm.file;
}

export function createFilmmakingTools(options: FilmmakingToolsOptions = {}): ToolSet {
    const activeSkillId = options.skillId !== undefined ? options.skillId : useSkillStore.getState().skillId;

    // Mặc định (không chọn Skill): chỉ nạp 2 công cụ tra cứu Skill gọn nhẹ để tránh phình prompt.
    if (!activeSkillId) {
        return {
            skills_list: tool({
                description: "Liệt kê Skill làm phim có sẵn.",
                inputSchema: zodSchema(z.object({})),
                execute: async (_input, { abortSignal }) => {
                    try {
                        const data = await fetchJson<Record<string, unknown>>("/api/skills", { signal: abortSignal, cache: "no-store" });
                        return { ok: true, ...data };
                    } catch (error) {
                        return { ok: false, error: error instanceof Error ? error.message : String(error) };
                    }
                },
            }),
            skill_read: tool({
                description: "Đọc hướng dẫn Skill theo id.",
                inputSchema: zodSchema(z.object({ id: z.string().min(1).describe("ID Skill") })),
                execute: async ({ id }, { abortSignal }) => {
                    try {
                        const data = await fetchJson<Record<string, unknown>>(`/api/skills/${encodeURIComponent(id)}`, { signal: abortSignal, cache: "no-store" });
                        return { ok: true, ...data };
                    } catch (error) {
                        return { ok: false, error: error instanceof Error ? error.message : String(error) };
                    }
                },
            }),
        };
    }

    const skillReadFileTool = tool({
        description: "Đọc file mô-đun chi tiết trong thư mục Skill (VD: 01_Skills_Va_Dac_Vu/...).",
        inputSchema: zodSchema(z.object({
            id: z.string().min(1).describe("ID Skill"),
            path: z.string().min(1).describe("Đường dẫn tương đối trong Skill"),
        })),
        execute: async ({ id, path }, { abortSignal }) => {
            try {
                const query = new URLSearchParams({ path }).toString();
                const data = await fetchJson<Record<string, unknown>>(
                    `/api/skills/${encodeURIComponent(id)}/file?${query}`,
                    { signal: abortSignal, cache: "no-store" },
                );
                return { ok: true, ...data };
            } catch (error) {
                return { ok: false, error: error instanceof Error ? error.message : String(error) };
            }
        },
    });

    const videoQcInspectTool = tool({
        description: "Kiểm duyệt QC video độc lập (kiểm tra lỗi hình ảnh, nhịp cắt, hook, xuất contact sheet).",
        inputSchema: zodSchema(z.object({
            nodeId: z.string().optional().describe("ID node video trên Bảng vẽ"),
            key: z.string().optional().describe("storageKey của video"),
            hookEndSec: z.number().min(0.5).max(30).optional().describe("Giây kết thúc Hook"),
        })),
        execute: async (input, { abortSignal }) => {
            try {
                const body = {
                    ...input,
                    nodeId: resolveCanvasNodeIdIfPresent(input.nodeId),
                    ...(options.projectId ? { projectId: options.projectId } : {}),
                };
                const data = await fetchJson<Record<string, unknown>>("/api/qc/inspect", {
                    method: "POST",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify(body),
                    signal: abortSignal,
                });
                return { ok: true, ...data };
            } catch (error) {
                return { ok: false, error: error instanceof Error ? error.message : String(error) };
            }
        },
    });

    const sfxListTool = tool({
        description: "Xem kho SFX và nhạc nền BGM.",
        inputSchema: zodSchema(z.object({})),
        execute: async (_input, { abortSignal }) => {
            try {
                const data = await fetchJson<Record<string, unknown>>("/api/audio-library", { signal: abortSignal, cache: "no-store" });
                return { ok: true, ...data };
            } catch (error) {
                return { ok: false, error: error instanceof Error ? error.message : String(error) };
            }
        },
    });

    const hfComposeTool = tool({
        description: "Dựng & render phim HyperFrames (.mp4) từ clip, chữ động, chuyển cảnh, BGM, SFX.",
        inputSchema: zodSchema(hfComposeInputSchema),
        execute: async (input, { abortSignal }) => {
            try {
                const body = {
                    ...input,
                    clips: input.clips.map((clip) => ({ ...clip, nodeId: resolveCanvasNodeIdIfPresent(clip.nodeId) })),
                    ...(options.projectId ? { projectId: options.projectId } : {}),
                };
                const result = await fetchJson<MovieRenderResult & { hfProjectId: string; projectDir?: string; check?: unknown }>("/api/hyperframes/compose", {
                    method: "POST",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify(body),
                    signal: abortSignal,
                });
                let extra: Record<string, unknown> | void = undefined;
                if (result.storageKey) {
                    extra = await options.onMovieRendered?.(result, {
                        source: "hyperframes",
                        title: result.title || input.title || "Phim HyperFrames",
                        aspectRatio: input.aspectRatio,
                        clipCount: input.clips.length,
                        bgmLabel: bgmLabelOf(input.bgm),
                        hfProjectId: result.hfProjectId,
                    });
                }
                return {
                    ok: true,
                    hfProjectId: result.hfProjectId,
                    projectDir: result.projectDir,
                    check: result.check,
                    ...(result.storageKey ? {
                        storageKey: result.storageKey,
                        url: result.url,
                        durationSec: result.durationSec,
                        width: result.width,
                        height: result.height,
                        bytes: result.bytes,
                    } : {}),
                    title: result.title || input.title || "Phim HyperFrames",
                    ...(result.outputPath ? { outputPath: result.outputPath } : {}),
                    ...(extra ?? {}),
                };
            } catch (error) {
                const details = (error as { details?: unknown })?.details;
                return {
                    ok: false,
                    error: error instanceof Error ? error.message : String(error),
                    ...(details && typeof details === "object" ? { details } : {}),
                };
            }
        },
    });

    const hfPreviewTool = tool({
        description: "Mở HyperFrames Studio live preview cho dự án.",
        inputSchema: zodSchema(z.object({
            hfProjectId: z.string().min(1).describe("Mã dự án HyperFrames"),
        })),
        execute: async ({ hfProjectId }, { abortSignal }) => {
            try {
                const data = await fetchJson<{ ok: boolean; hfProjectId: string; previewUrl: string; port?: number; reused?: boolean }>(
                    `/api/hyperframes/projects/${encodeURIComponent(hfProjectId)}/preview`,
                    { method: "POST", signal: abortSignal },
                );
                if (data.previewUrl && typeof window !== "undefined") {
                    toast.success("HyperFrames Studio đã sẵn sàng", {
                        description: `Nhấn "Mở Studio" để xem trước & chỉnh sửa trực quan (${data.previewUrl})`,
                        duration: 15000,
                        action: {
                            label: "Mở Studio",
                            onClick: () => window.open(data.previewUrl, "_blank", "noopener,noreferrer"),
                        },
                    });
                }
                return data;
            } catch (error) {
                return { ok: false, error: error instanceof Error ? error.message : String(error) };
            }
        },
    });

    const hfRenderTool = tool({
        description: "Render lại dự án HyperFrames ra .mp4.",
        inputSchema: zodSchema(z.object({
            hfProjectId: z.string().min(1).describe("Mã dự án HyperFrames"),
            quality: z.enum(["draft", "looks", "delivery"]).optional().describe("Chất lượng render"),
            outputPath: z.string().optional().describe("Đường dẫn xuất thêm .mp4"),
        })),
        execute: async ({ hfProjectId, quality, outputPath }, { abortSignal }) => {
            try {
                const result = await fetchJson<MovieRenderResult>(
                    `/api/hyperframes/projects/${encodeURIComponent(hfProjectId)}/render`,
                    {
                        method: "POST",
                        headers: { "Content-Type": "application/json" },
                        body: JSON.stringify({
                            ...(quality ? { quality } : {}),
                            ...(outputPath ? { outputPath } : {}),
                        }),
                        signal: abortSignal,
                    },
                );
                let extra: Record<string, unknown> | void = undefined;
                if (result.storageKey) {
                    extra = await options.onMovieRendered?.(result, {
                        source: "hyperframes",
                        title: result.title || `Phim ${hfProjectId}`,
                        hfProjectId,
                    });
                }
                return {
                    ok: true,
                    hfProjectId,
                    storageKey: result.storageKey,
                    url: result.url,
                    durationSec: result.durationSec,
                    width: result.width,
                    height: result.height,
                    bytes: result.bytes,
                    title: result.title || `Phim ${hfProjectId}`,
                    ...(result.outputPath ? { outputPath: result.outputPath } : {}),
                    ...(extra ?? {}),
                };
            } catch (error) {
                return { ok: false, error: error instanceof Error ? error.message : String(error) };
            }
        },
    });

    // Skill chuyên sâu HyperFrames Editor: toàn bộ 7 công cụ hf_* + sfx_list + skill_read_file + video_qc_inspect.
    if (activeSkillId === "hyperframes-editor") {
        return {
            skill_read_file: skillReadFileTool,
            video_qc_inspect: videoQcInspectTool,
            sfx_list: sfxListTool,
            hf_compose: hfComposeTool,
            hf_list_projects: tool({
                description: "Liệt kê dự án HyperFrames.",
                inputSchema: zodSchema(z.object({})),
                execute: async (_input, { abortSignal }) => {
                    try {
                        const data = await fetchJson<Record<string, unknown>>("/api/hyperframes/projects", { signal: abortSignal, cache: "no-store" });
                        return { ok: true, ...data };
                    } catch (error) {
                        return { ok: false, error: error instanceof Error ? error.message : String(error) };
                    }
                },
            }),
            hf_read_file: tool({
                description: "Đọc file trong dự án HyperFrames (mặc định index.html).",
                inputSchema: zodSchema(z.object({
                    hfProjectId: z.string().min(1).describe("Mã dự án"),
                    path: z.string().optional().describe("Tên file (mặc định index.html)"),
                })),
                execute: async ({ hfProjectId, path = "index.html" }, { abortSignal }) => {
                    try {
                        const query = new URLSearchParams({ path }).toString();
                        const data = await fetchJson<Record<string, unknown>>(
                            `/api/hyperframes/projects/${encodeURIComponent(hfProjectId)}/file?${query}`,
                            { signal: abortSignal, cache: "no-store" },
                        );
                        return { ok: true, ...data };
                    } catch (error) {
                        return { ok: false, error: error instanceof Error ? error.message : String(error) };
                    }
                },
            }),
            hf_write_file: tool({
                description: "Ghi file (.html/.css/.js/.json) vào dự án HyperFrames.",
                inputSchema: zodSchema(z.object({
                    hfProjectId: z.string().min(1).describe("Mã dự án"),
                    path: z.string().min(1).describe("Tên file"),
                    content: z.string().describe("Nội dung file mới"),
                })),
                execute: async ({ hfProjectId, path, content }, { abortSignal }) => {
                    try {
                        const data = await fetchJson<Record<string, unknown>>(
                            `/api/hyperframes/projects/${encodeURIComponent(hfProjectId)}/file`,
                            {
                                method: "POST",
                                headers: { "Content-Type": "application/json" },
                                body: JSON.stringify({ path, content }),
                                signal: abortSignal,
                            },
                        );
                        return { ok: true, ...data };
                    } catch (error) {
                        return { ok: false, error: error instanceof Error ? error.message : String(error) };
                    }
                },
            }),
            hf_cli: tool({
                description: "Chạy lệnh HyperFrames CLI (check, timeline, lint, info...).",
                inputSchema: zodSchema(z.object({
                    hfProjectId: z.string().min(1).describe("Mã dự án"),
                    args: z.array(z.string().min(1)).min(1).describe("Tham số CLI"),
                })),
                execute: async ({ hfProjectId, args }, { abortSignal }) => {
                    try {
                        const data = await fetchJson<Record<string, unknown>>(
                            `/api/hyperframes/projects/${encodeURIComponent(hfProjectId)}/cli`,
                            {
                                method: "POST",
                                headers: { "Content-Type": "application/json" },
                                body: JSON.stringify({ args }),
                                signal: abortSignal,
                            },
                        );
                        return { ok: true, ...data };
                    } catch (error) {
                        return { ok: false, error: error instanceof Error ? error.message : String(error) };
                    }
                },
            }),
            hf_preview: hfPreviewTool,
            hf_render: hfRenderTool,
        };
    }

    // Các Skill đạo diễn phim (nam-drama-muse-v51, phim-dien-anh, phim-hoat-hinh, tvc-san-pham, phim-ngan-tiktok...):
    return {
        skill_read_file: skillReadFileTool,
        video_qc_inspect: videoQcInspectTool,
        sfx_list: sfxListTool,
        hf_compose: hfComposeTool,
        hf_preview: hfPreviewTool,
        hf_render: hfRenderTool,
        movie_render: tool({
            description: "Ghép phim nhanh bằng FFmpeg (.mp4) từ clip, phụ đề, BGM, SFX.",
            inputSchema: zodSchema(movieRenderInputSchema),
            execute: async (input, { abortSignal }) => {
                try {
                    const body = {
                        ...input,
                        clips: input.clips.map((clip) => ({ ...clip, nodeId: resolveCanvasNodeIdIfPresent(clip.nodeId) })),
                        ...(options.projectId ? { projectId: options.projectId } : {}),
                    };
                    const result = await fetchJson<MovieRenderResult>("/api/movie/render", {
                        method: "POST",
                        headers: { "Content-Type": "application/json" },
                        body: JSON.stringify(body),
                        signal: abortSignal,
                    });
                    const extra = await options.onMovieRendered?.(result, {
                        source: "ffmpeg",
                        title: result.title || input.title || "Phim hoàn chỉnh",
                        aspectRatio: input.aspectRatio,
                        clipCount: input.clips.length,
                        bgmLabel: bgmLabelOf(input.bgm),
                    });
                    return {
                        ok: true,
                        storageKey: result.storageKey,
                        url: result.url,
                        durationSec: result.durationSec,
                        width: result.width,
                        height: result.height,
                        title: result.title || input.title || "Phim hoàn chỉnh",
                        ...(result.outputPath ? { outputPath: result.outputPath } : {}),
                        ...(extra ?? {}),
                    };
                } catch (error) {
                    return { ok: false, error: error instanceof Error ? error.message : String(error) };
                }
            },
        }),
    };
}
