import { useLayoutEffect, useMemo, useRef, useState } from "react";
import { useMatch } from "react-router-dom";
import { Button } from "@infinite-canvas/plugin-sdk/ui/button";
import { PluginError } from "@infinite-canvas/shared/plugins";
import { nanoid } from "nanoid";
import { Textarea } from "@infinite-canvas/plugin-sdk/ui/textarea";
import { ArrowDownLeft, ArrowUp, ArrowUpRight, ChartPie, Gauge, ImagePlus, Square } from "lucide-react";
import { Conversation, ConversationContent, ConversationScrollButton } from "@workbench/components/ai-elements/conversation";
import { Message, MessageContent, MessageResponse } from "@workbench/components/ai-elements/message";
import { Shimmer } from "@workbench/components/ai-elements/shimmer";
import { Tool, ToolHeader } from "@workbench/components/ai-elements/tool";

import { ModelPicker } from "@workbench/components/model-picker";
import { canvasThemes } from "@workbench/lib/canvas-theme";
import { getAgentUsage } from "@workbench/lib/agent/agent-chat-usage";
import { useThemeStore } from "@workbench/stores/use-theme-store";
import { findGroupModel, useConfigStore } from "@workbench/stores/use-config-store";
import { useAgentStore } from "@workbench/stores/use-agent-store";
import { holdChatDraft, useAgentChatStore, type ChatSubmission } from "@workbench/stores/use-agent-chat-store";
import { createChatSubmission, sendAgentMessage } from "@workbench/services/api/agent-chat";
import { AgentChatSettings } from "./agent-chat-settings";
import { AgentChatImages } from "./agent-chat-images";
import { SkillSelector } from "./skill-selector";
import { useAgentImages } from "./use-agent-images";
import "./agent-chat.css";

const tokenCountFormat = new Intl.NumberFormat("en-US", { notation: "compact", maximumFractionDigits: 1 });

const starterPrompts = ["Giúp tôi sắp xếp các node trên Bảng vẽ hiện tại", "Viết kịch bản phân cảnh dựa trên nội dung Bảng vẽ", "Tạo một bộ ảnh mới cùng phong cách từ ảnh hiện có"];

const toolLabels: Record<string, string> = {
    canvas_get_state: "Đọc Bảng vẽ", canvas_get_nodes: "Đọc chi tiết node", canvas_list_models: "Xem model", canvas_apply_ops: "Sắp xếp Bảng vẽ",
    canvas_create_text_nodes: "Tạo văn bản", canvas_create_generation_flow: "Tạo luồng sinh nội dung",
    generation_get_status: "Xem tiến độ tạo", prompts_search: "Tìm kiếm prompt", assets_list: "Xem tài sản", assets_add: "Thêm tài sản",
    canvas_list_references: "Xem ảnh tham chiếu", canvas_insert_media: "Chèn tài nguyên", canvas_view_image: "Xem ảnh",
    skills_list: "Xem danh sách Skill", skill_read: "Đọc hướng dẫn Skill", skill_read_file: "Đọc mô-đun Skill", sfx_list: "Xem kho SFX / Nhạc nền", movie_render: "Dựng & xuất phim hoàn chỉnh", video_qc_inspect: "Kiểm duyệt QC Video",
    hf_compose: "Dựng phim HyperFrames", hf_list_projects: "Danh sách dự án HyperFrames", hf_read_file: "Đọc file HyperFrames",
    hf_write_file: "Sửa file HyperFrames", hf_cli: "Chạy lệnh HyperFrames", hf_preview: "Mở HyperFrames Studio", hf_render: "Render phim HyperFrames",
};

export function AgentChat() {
    const projectId = useMatch("/canvas/:id")!.params.id!;
    const theme = canvasThemes[useThemeStore((state) => state.theme)];
    const config = useConfigStore((state) => state.config);
    const updateConfig = useConfigStore((state) => state.updateConfig);
    const threadId = useAgentChatStore((state) => state.activeThreadIds[projectId]);
    const thread = useAgentChatStore((state) => state.threads.find((item) => item.id === threadId));
    const storageError = useAgentChatStore((state) => state.storageError);
    const threadLocked = useAgentChatStore((state) => state.receiving.has(threadId) || state.deletions.has(threadId));
    const run = useAgentChatStore((state) => state.run);
    const runningThreadId = useAgentStore((state) => state.runningThreadId);
    const liveItems = useAgentStore((state) => state.liveItems);
    const compacting = useAgentStore((state) => state.compacting);
    const draftThread = useMemo(() => threadId ?? nanoid(), [projectId, threadId]);
    const { images, adding, error: imageError, addImages, removeImage, capture } = useAgentImages(projectId, threadId, draftThread);
    const fileRef = useRef<HTMLInputElement>(null);
    const activeImagePreview = useRef<(() => void) | null>(null);
    const [prompt, setPrompt] = useState("");
    const pending = useRef<ChatSubmission | undefined>(undefined);
    const [notice, setNotice] = useState<{ threadId?: string; text: string }>();
    const saveError = notice?.threadId === draftThread ? notice?.text : undefined;
    const hasDraft = Boolean(prompt || images.length || adding);
    useLayoutEffect(() => { if (threadId && hasDraft) return holdChatDraft(threadId); }, [threadId, hasDraft]);
    const ready = useAgentChatStore((state) => state.ready);
    const items = runningThreadId === threadId ? liveItems : thread?.items;
    const busy = Boolean(run || runningThreadId);
    const localRun = run && run.projectId === projectId && (run.threadId === threadId || pending.current?.threadId === run.threadId) ? run : null;
    const saving = Boolean(localRun && !runningThreadId);
    // 替换停止按钮，避免按下时的回复结束后，松开鼠标或空格却激活下一轮。
    const actionKey = useMemo(() => localRun ? crypto.randomUUID() : "send", [localRun]);
    const thinking = busy && runningThreadId === threadId && !items?.some((item) => item.status === "running" && (item.role === "tool" || item.text));
    const usage = useMemo(() => getAgentUsage(items?.flatMap((item) => item.usage ? [item.usage] : []) ?? []), [items]);
    const outputTokensPerSecond = items?.findLast((item) => item.usage)?.outputTokensPerSecond;
    const contextWindow = findGroupModel(config, config.textModel)?.model?.agentSettings?.contextWindow;
    const usageFields = [
        { label: "Đầu vào", value: usage.inputTokens, icon: ArrowDownLeft, detail: ["Tổng đầu vào (gồm cache hit)", usage.cacheReadTokens !== undefined ? `Cache hit: ${usage.cacheReadTokens.toLocaleString("vi-VN")} Token` : null, usage.cacheHitRate !== undefined ? `Tỷ lệ cache: ${usage.cacheHitRate.toFixed(1)}%` : null].filter(Boolean).join("\n") },
        { label: "Đầu ra", value: usage.outputTokens, icon: ArrowUpRight, detail: ["Tổng đầu ra (gồm suy luận)", usage.reasoningTokens !== undefined ? `Suy luận: ${usage.reasoningTokens.toLocaleString("vi-VN")} Token` : null].filter(Boolean).join("\n") },
    ];

    useLayoutEffect(() => {
        pending.current = undefined;
        setNotice((current) => current?.threadId === draftThread ? current : undefined);
        setPrompt("");
    }, [projectId, draftThread]);

    const send = () => {
        const history = useAgentChatStore.getState();
        if ((!prompt && !images.length) || busy || adding || !ready || history.run || history.receiving.has(threadId) || history.deletions.has(threadId) || history.activeThreadIds[projectId] !== threadId) return;
        const batch = capture();
        if (!batch) return;
        const previous = pending.current;
        const unchanged = previous?.item.text === prompt && previous.item.images?.length === images.length && images.every((image, index) => image.storageKey === previous.item.images![index].storageKey);
        const submission = unchanged ? previous : createChatSubmission(projectId, prompt, images, draftThread, previous);
        pending.current = submission;
        setNotice(undefined);
        void sendAgentMessage(projectId, prompt, { images, submission, signal: batch.signal, onSaved(state) {
            if (batch.signal.aborted || pending.current !== submission) return;
            pending.current = undefined;
            if (state === "previous") {
                setNotice({ threadId: draftThread, text: "Tin nhắn trước đã được lưu ở cuộc trò chuyện cũ, bản nháp hiện tại vẫn còn. Vui lòng kiểm tra trước khi gửi." });
                return;
            }
            batch.received();
            setPrompt((value) => value === prompt ? "" : value);
            if (state === "advanced") setNotice({ threadId: submission.threadId, text: "Tin nhắn đã được lưu, cuộc trò chuyện đã có nội dung tiếp theo nên lần này không yêu cầu phản hồi mới." });
        }, onSaveError(error) {
            if (batch.signal.aborted || pending.current !== submission) return;
            if (error instanceof PluginError && error.code === "PLUGIN_CONFLICT") {
                pending.current = undefined;
                setNotice({ threadId: draftThread, text: "Cuộc trò chuyện đã thay đổi, vui lòng kiểm tra lịch sử trò chuyện và bản nháp trước khi gửi lại." });
            } else setNotice({ threadId: draftThread, text: "Tin nhắn chưa được xác nhận lưu. Bản nháp đã được giữ lại, vui lòng thử gửi lại." });
        } });
    };

    return (
        <>
            {!items?.length ? (
                <div className="flex min-h-0 flex-1 flex-col items-center justify-center gap-4 px-5 text-center">
                    <h3 className="text-sm font-medium">Mô tả việc bạn muốn thực hiện trên Bảng vẽ</h3>
                    <div className="flex w-full flex-col gap-1.5">
                        {starterPrompts.map((text) => <Button key={text} type="button" variant="ghost" className="h-auto justify-center whitespace-normal rounded-xl px-3 py-2 text-center text-sm font-normal hover:bg-black/5 dark:hover:bg-white/10" style={{ color: theme.node.muted }} disabled={threadLocked} onClick={() => setPrompt(text)}>{text}</Button>)}
                    </div>
                </div>
            ) : <Conversation className="min-h-0 flex-1">
                <ConversationContent className="gap-5 px-5 py-5">
                    {items.map((item) => item.role === "tool" ? (
                        <Tool key={item.id} className="mb-0" title={item.text}>
                            <ToolHeader type={`tool-${item.toolName}`} state={item.status === "running" ? "input-available" : item.status === "failed" ? "output-error" : "output-available"} title={toolLabels[item.toolName!] ?? "Thao tác Bảng vẽ"} />
                        </Tool>
                    ) : item.role === "user" ? (
                        <Message key={item.id} from="user" className="max-w-[85%]">
                            {item.images?.length ? <AgentChatImages key={`${projectId}:${threadId}`} images={item.images} activePreview={activeImagePreview} /> : null}
                            {item.text ? <MessageContent className="whitespace-pre-wrap break-words leading-7">{item.text}</MessageContent> : null}
                        </Message>
                    ) : item.role === "error" || item.role === "notice" ? (
                        <p key={item.id} role="status" className="text-sm leading-6" style={{ color: theme.node.muted }}>{item.text}</p>
                    ) : item.text ? (
                        <Message key={item.id} from="assistant" className="max-w-full">
                            <MessageResponse className="agent-streamdown" isAnimating={item.status === "running"} lineNumbers={false} controls={{ code: { copy: true, download: false }, table: { copy: true, download: false, fullscreen: false } }} translations={{ copyCode: "Sao chép mã", copied: "Đã sao chép", copyLink: "Sao chép liên kết" }}>{item.text}</MessageResponse>
                        </Message>
                    ) : null)}
                    {thinking ? <div role="status" aria-live="polite"><Shimmer className="text-sm">{compacting ? "Đang nén ngữ cảnh…" : "Đang suy nghĩ…"}</Shimmer></div> : null}
                </ConversationContent>
                <ConversationScrollButton aria-label="Cuộn tới tin nhắn mới nhất" />
            </Conversation>}
            <div className="shrink-0 px-3 pb-3">
                {saveError || storageError ? <p role="alert" className="mb-2 text-xs" style={{ color: theme.node.muted }}>{saveError || "Tạm thời không thể đọc hoặc lưu lịch sử trò chuyện, vui lòng kiểm tra bộ nhớ và thử lại."}{storageError && <Button type="button" variant="ghost" size="xs" onClick={() => void useAgentChatStore.getState().flush().catch((error) => console.error("[agent] retry chat storage", error))}>Thử lại lưu trò chuyện</Button>}</p> : null}
                {usageFields.some(({ value }) => value !== undefined) || outputTokensPerSecond !== undefined || thread?.contextTokens !== undefined ? (
                    <div className="mb-2 flex flex-nowrap items-center justify-center gap-3 whitespace-nowrap px-1 text-xs leading-5 tabular-nums" style={{ color: theme.node.muted }} role="group" aria-label="Mức sử dụng cuộc trò chuyện hiện tại">
                        {usageFields.map(({ label, value, icon: Icon, detail }) => value === undefined ? null : (
                            <span key={label} className="inline-flex shrink-0 items-center gap-1" aria-label={label} title={`${label}: ${value.toLocaleString("vi-VN")} Token\n${detail}`}>
                                <Icon className="size-3.5" aria-hidden="true" />
                                <span>{tokenCountFormat.format(value)}</span>
                            </span>
                        ))}
                        {outputTokensPerSecond !== undefined ? (
                            <span className="inline-flex shrink-0 items-center gap-1" aria-label="Tốc độ đầu ra" title="Số Token đầu ra mỗi giây ở lượt gần nhất, gồm cả suy luận; không tính thời gian chờ trước đầu ra đầu tiên và thời gian thao tác Bảng vẽ">
                                <Gauge className="size-3.5" aria-hidden="true" />
                                <span>{outputTokensPerSecond.toFixed(1)} TPS</span>
                            </span>
                        ) : null}
                        {thread?.contextTokens !== undefined ? (
                            <span className="inline-flex shrink-0 items-center gap-1" aria-label="Ngữ cảnh" title={`Ngữ cảnh lượt gần nhất: ${thread.contextTokens.toLocaleString("vi-VN")} Token${contextWindow ? ` / ${contextWindow.toLocaleString("vi-VN")} Token` : " (chưa đặt giới hạn)"}\nBao gồm đầu vào, đầu ra, công cụ và suy luận, chưa tính đầu vào mới.`}>
                                <ChartPie className="size-3.5" aria-hidden="true" />
                                <span>{contextWindow ? `${(thread.contextTokens / contextWindow * 100).toFixed(1)}%` : tokenCountFormat.format(thread.contextTokens)}</span>
                            </span>
                        ) : null}
                    </div>
                ) : null}
                {imageError || adding ? <p role="status" className="mb-2 text-xs" style={{ color: theme.node.muted }}>{adding ? "Đang thêm ảnh…" : imageError}</p> : null}
                <div className="rounded-2xl border px-3 pb-2 pt-2" style={{ borderColor: theme.node.stroke }} onDragOver={(event) => { if (event.dataTransfer.types.includes("Files")) { event.preventDefault(); event.stopPropagation(); } }} onDrop={(event) => { if (event.dataTransfer.files.length) { event.preventDefault(); event.stopPropagation(); void addImages(Array.from(event.dataTransfer.files)); } }} onPaste={(event) => { const files = Array.from(event.clipboardData.files).filter((file) => file.type.startsWith("image/")); if (files.length) { event.preventDefault(); event.stopPropagation(); void addImages(files); } }}>
                    {images.length ? <AgentChatImages key={`${projectId}:${threadId}`} images={images} activePreview={activeImagePreview} onRemove={removeImage} removeDisabled={saving} /> : null}
                    <Textarea className="agent-chat-input" rows={3} readOnly={threadLocked || saving} value={prompt} onChange={(event) => setPrompt(event.target.value)} placeholder="Cho tôi biết bạn muốn làm gì…" aria-label="Nội dung trò chuyện" onKeyDown={(event) => {
                        if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) { event.preventDefault(); send(); }
                    }} />
                    <div className="mt-2 flex items-center gap-2">
                        <input ref={fileRef} type="file" accept="image/*" multiple hidden onChange={(event) => { void addImages(Array.from(event.target.files!)); event.target.value = ""; }} />
                        <Button type="button" variant="ghost" size="icon-sm" className="agent-panel-action" aria-label="Thêm ảnh tham chiếu" title="Thêm ảnh tham chiếu, cũng có thể dán hoặc kéo thả" disabled={busy || threadLocked || adding || !ready || storageError} onClick={() => fileRef.current?.click()}><ImagePlus className="size-4" /></Button>
                        <AgentChatSettings />
                        <SkillSelector compact />
                        <div className="min-w-0 flex-1"><ModelPicker config={config} capability="text" value={config.textModel} onChange={(model) => updateConfig("textModel", model)} className="!min-w-0 !border-0 !px-1 !shadow-none" /></div>
                        <Button key={actionKey} type="button" variant="ghost" size="icon-sm" className="agent-panel-action" aria-label={saving ? "Hủy gửi" : localRun ? "Dừng phản hồi" : saveError && pending.current ? "Thử gửi lại" : "Gửi tin nhắn"} disabled={!localRun && (busy || (!prompt && !images.length) || adding || !ready || threadLocked)} onClick={localRun ? () => {
                            const history = useAgentChatStore.getState();
                            if (history.run === localRun && history.activeThreadIds[projectId] === threadId && useAgentStore.getState().canvasContext?.snapshot.projectId === projectId) localRun.controller.abort();
                        } : send}>{localRun ? <Square className="size-4" /> : <ArrowUp className="size-4" />}</Button>
                    </div>
                </div>
            </div>
        </>
    );
}
