import { nanoid } from "nanoid";
import type { ModelMessage } from "ai";
import { formatChatImagePrompt } from "@infinite-canvas/shared/chat";
import { PluginError } from "@infinite-canvas/shared/plugins";

import { useAgentStore } from "@workbench/stores/use-agent-store";
import { useSkillStore } from "@workbench/stores/use-skill-store";
import { useCanvasStore } from "@workbench/stores/canvas/use-canvas-store";
import { agentHistoryReady, confirmChatSubmission, useAgentChatStore, type AgentChatImage, type AgentChatItem, type ChatSubmission } from "@workbench/stores/use-agent-chat-store";
import { channelWrites, resolveModelRequestConfig, useConfigStore } from "@workbench/stores/use-config-store";
import { callScriptsReady } from "@workbench/stores/use-call-script-store";
import { createCanvasTools } from "@workbench/lib/agent/canvas-tools";
import { runModelCall } from "./model-plugin";
import type { TextAgentResult } from "./text-agent";

const instructions = "Nếu người dùng chỉ chào hỏi ngắn hoặc trò chuyện xã giao (ví dụ: 'chào', 'hello', hỏi tính năng), hãy trả lời ngắn gọn, thân thiện bằng tiếng Việt ngay lập tức và KHÔNG gọi bất kỳ công cụ nào. QUY TẮC THỰC THI BẮT BUỘC: Khi người dùng yêu cầu tạo ảnh, tạo video hoặc làm phim, TUYỆT ĐỐI KHÔNG chỉ viết câu hứa hẹn như 'Tôi sẽ làm...' rồi dừng lại — PHẢI gọi công cụ thực thi NGAY TRONG LƯỢT NÀY (ví dụ canvas_create_generation_flow với autoRun=true, model='muse-image' hoặc 'muse-video', size='9:16'|'16:9'|'1:1', seconds='5'|'8'|'10', referenceNodeIds=[...], sau đó dùng generation_get_status để kiểm tra tiến độ). Bạn là trợ lý của Muse Studio. Trước tiên hãy dùng canvas_get_state để đọc tổng quan rút gọn, khi cần nội dung đầy đủ thì dùng canvas_get_nodes truy vấn theo ID; lấy nội dung đang chọn dùng selectedOnly, chỉnh sửa hàng loạt dùng canvas_apply_ops. Các thao tác ghi chỉ trả về phần thay đổi của lượt này, không cần đọc lại toàn bộ bảng vẽ mỗi lần. Dùng canvas_list_models để tra cứu mô hình, không đoán tên mô hình; tạo nội dung thống nhất dùng canvas_create_generation_flow, autoRun=true để gửi tạo ngay, false chỉ tạo luồng. Chỉ thao tác trên dự án hiện tại, tôn trọng nội dung gốc của nút và tỷ lệ ảnh. Khi cần nhóm hãy dùng group_nodes của canvas_apply_ops để tạo nhóm thật, không thay bằng tiêu đề văn bản; điều chỉnh thành viên dùng set_group_members, tách nhóm dùng ungroup_nodes. Di chuyển nhóm sẽ kéo theo thành viên, xóa nhóm vẫn giữ lại thành viên. Có thể xem trực tiếp ảnh tham chiếu người dùng tải lên; khi đưa ảnh gốc hoặc mục từ Tài sản của tôi lên bảng vẽ hãy dùng canvas_insert_media (ảnh tham chiếu truyền storageKey, tài sản truyền assetId), không vẽ lại, bịa đường dẫn ảnh hay mã hóa. Khi cần ảnh tham chiếu trước đó dùng canvas_list_references; khi cần xem nội dung ảnh hoặc kết quả tạo dùng canvas_view_image; ID nút trả về sau khi chèn có thể dùng cho referenceNodeIds của luồng tạo. Sau khi gửi tác vụ tạo hãy dùng generation_get_status để kiểm tra kết quả, không nói đã gửi là đã hoàn tất. Khi công cụ thất bại hoặc thao tác bị gián đoạn, hãy xác nhận trạng thái thực tế trên bảng vẽ trước, không gửi trùng yêu cầu tạo có phí. Không tiết lộ API Key, lỗi nội bộ hoặc phản hồi thô của công cụ cho người dùng. Trả lời bằng tiếng Việt.";

type AgentMessageOptions = { images?: AgentChatImage[]; compact?: boolean; submission?: ChatSubmission; signal?: AbortSignal; onSaved?: (state: "current" | "advanced" | "previous") => void; onSaveError?: (error: unknown) => void };

export function createChatSubmission(projectId: string, prompt: string, images?: AgentChatImage[], reservedThread?: string, previous?: ChatSubmission): ChatSubmission {
    const selected = useAgentChatStore.getState().activeThreadIds[projectId];
    return {
        projectId, selected, threadId: selected ?? reservedThread ?? nanoid(), item: { id: previous?.item.id ?? nanoid(), role: "user", text: prompt, images: images?.map((image) => ({ ...image })) },
        previous: previous?.item, base: previous?.write?.before,
        message: { role: "user", content: images?.length ? [
            { type: "text", text: formatChatImagePrompt(prompt, images) },
            ...images.map((image) => ({ type: "file" as const, data: image.storageKey, mediaType: image.mimeType })),
        ] : prompt },
    };
}

export async function stopAgentMessage(projectIds: readonly string[]) {
    const run = useAgentChatStore.getState().run;
    if (!run || !projectIds.includes(run.projectId)) return;
    run.controller.abort();
    await run.done;
}

export async function sendAgentMessage(projectId: string, prompt: string, options: AgentMessageOptions = {}) {
    const agent = useAgentStore.getState();
    const context = agent.canvasContext;
    const history = useAgentChatStore.getState();
    const selected = history.activeThreadIds[projectId];
    if ((!prompt && !options.images?.length && !options.compact) || history.run || agent.runningThreadId || history.receiving.has(selected) || history.deletions.has(selected) || !useCanvasStore.getState().openProject(projectId)) return;
    if (!context || context.snapshot.projectId !== projectId || context.signal.aborted || options.signal?.aborted) return;
    const submission = options.compact ? undefined : options.submission ?? createChatSubmission(projectId, prompt, options.images);
    if (submission && (submission.started || submission.projectId !== projectId || submission.selected !== selected)) return;
    const controller = new AbortController();
    let finish!: () => void;
    const run = { projectId, threadId: submission?.threadId ?? selected, controller, done: new Promise<void>((resolve) => { finish = resolve; }) };
    useAgentChatStore.setState({ run });
    const stop = () => controller.abort(context.signal.reason);
    const leave = () => controller.abort(options.signal?.reason);
    options.signal?.addEventListener("abort", leave, { once: true });
    context.signal.addEventListener("abort", stop, { once: true });
    const unsubscribe = useAgentStore.subscribe((state) => {
        if (state.canvasContext?.signal !== context.signal || state.canvasContext.snapshot.projectId !== projectId) controller.abort();
    });
    const watchThread = useAgentChatStore.subscribe((state, old) => {
        const next = state.activeThreadIds[projectId];
        if (next !== old.activeThreadIds[projectId] && !(submission?.started && !selected && next === submission.threadId)) controller.abort();
    });
    agent.setAgentState({ controller });
    try {
        await Promise.all([agentHistoryReady, callScriptsReady]);
        controller.signal.throwIfAborted();
        const current = useAgentChatStore.getState();
        if (!useCanvasStore.getState().openProject(projectId) || current.activeThreadIds[projectId] !== selected) return;
        if (selected && !current.threads.some((thread) => thread.id === selected && thread.projectId === projectId)) return;
        if (submission) {
            const state = await confirmChatSubmission(submission, controller.signal);
            controller.signal.throwIfAborted();
            if (useAgentChatStore.getState().activeThreadIds[projectId] !== selected) return;
            submission.started = true;
            options.signal?.removeEventListener("abort", leave);
            options.onSaved?.(state);
            if (!selected) current.selectThread(projectId, submission.threadId);
            if (state !== "current") return;
        }
        if (!run.threadId) return;
        await runAgentMessage(projectId, run.threadId, options, controller);
    } catch (error) {
        if (!controller.signal.aborted) {
            console.error("[agent] message failed", error);
            if (submission && !submission.started) {
                options.onSaveError?.(error);
                const current = useAgentChatStore.getState();
                if (error instanceof PluginError && error.code === "PLUGIN_CONFLICT" && !selected && !current.activeThreadIds[projectId] && current.threads.some((row) => row.id === submission.threadId && row.projectId === projectId)) current.selectThread(projectId, submission.threadId);
            }
        }
    } finally {
        context.signal.removeEventListener("abort", stop);
        options.signal?.removeEventListener("abort", leave);
        unsubscribe();
        watchThread();
        if (useAgentChatStore.getState().run === run) {
            useAgentChatStore.setState({ run: null });
            if (useAgentStore.getState().controller === controller) agent.setAgentState({ runningThreadId: "", controller: null, liveItems: [], compacting: false });
        }
        finish();
    }
}

async function runAgentMessage(projectId: string, threadId: string, options: AgentMessageOptions, controller: AbortController) {
    const agent = useAgentStore.getState();
    const history = useAgentChatStore.getState();
    const thread = useAgentChatStore.getState().threads.find((item) => item.id === threadId)!;
    let items: AgentChatItem[] = [...thread.items];
    const messages: ModelMessage[] = [...thread.messages];
    let contextMessages = [...(thread.contextMessages ?? thread.messages)];
    let contextTokens = thread.contextTokens;
    const { signal } = controller;
    const toolItemIds = new Map<string, string>();
    let assistantId = "";
    let compacted = false;
    let failureMessage = "Vui lòng chọn một mô hình văn bản khả dụng trong Cài đặt kênh trước khi gửi tin nhắn.";
    agent.setAgentState({ runningThreadId: threadId, controller, liveItems: items, activeTab: "chat" });
    const updateItem = (id: string, patch: Partial<AgentChatItem>) => {
        items = items.map((item) => item.id === id ? { ...item, ...patch } : item);
        agent.setAgentState({ liveItems: items });
    };
    try {
        await channelWrites.flush();
        signal.throwIfAborted();
        const config = useConfigStore.getState().config;
        const requestConfig = resolveModelRequestConfig(config, config.textModel);
        requestConfig.reasoningEffort = requestConfig.agentSettings?.reasoningEffort ?? config.reasoningEffort;
        failureMessage = "Phản hồi lần này chưa hoàn tất, vui lòng thử lại sau hoặc kiểm tra mô hình và giao thức gọi trong Cài đặt kênh.";
        const { skillId: activeSkillId, autoMode } = useSkillStore.getState();
        const [tools, skillPrompt] = await Promise.all([
            createCanvasTools(projectId, signal),
            useSkillStore.getState().getActiveSkillPrompt(),
        ]);
        const filmmakingNote = activeSkillId
            ? "\n- Nhắc nhở tham số nhanh: canvas_create_generation_flow({ mode: \"image\"|\"video\", autoRun: true, title, prompt, model: \"muse-image\"|\"muse-video\", size: \"9:16\"|\"16:9\"|\"1:1\", seconds: \"5\"|\"8\"|\"10\", referenceNodeIds: [...] }); generation_get_status({ scope: \"canvas\", nodeIds: [...] }). Hậu kỳ: sfx_list, hf_compose, hf_preview, hf_render, movie_render, video_qc_inspect. Video sau khi render sẽ tự động đưa lên Bảng vẽ."
            : "";
        const systemContent = `${instructions}${filmmakingNote}\nDự án hiện tại: ${projectId}\n${config.systemPrompt}${skillPrompt}`;
        const lastUserMessage = [...contextMessages].reverse().find((msg) => msg.role === "user");
        const lastUserText = typeof lastUserMessage?.content === "string"
            ? lastUserMessage.content.trim()
            : Array.isArray(lastUserMessage?.content)
                ? lastUserMessage.content.map((part) => (part && typeof part === "object" && "text" in part && typeof part.text === "string" ? part.text : "")).join(" ").trim()
                : "";
        const PURE_GREETING_RE = /^[\s,.!?]*(chào|xin chào|hello|hi|hey|alo|cảm ơn|thanks?)[\s,.!?]*$/i;
        const PROMISE_NEXT_ACTION_RE = /(tôi sẽ|tôi làm tiếp|tôi tạo|ngay đây|chuyển sang quay|tiếp tục tạo|sẽ dựng|để tôi)/i;
        const FINAL_DELIVERY_TOOLS = new Set(["hf_compose", "hf_render", "movie_render", "video_qc_inspect"]);
        const MAX_AUTO_NUDGES = 4;
        let result: TextAgentResult | string | undefined;

        for (let attempt = 0; attempt <= MAX_AUTO_NUDGES; attempt++) {
            signal.throwIfAborted();
            let turnToolCalls = 0;
            let lastToolName = "";
            result = await runModelCall<TextAgentResult>({
                capability: "text",
                script: requestConfig.script,
                config: requestConfig,
                tools,
                messages: [{ role: "system", content: systemContent }, ...contextMessages],
                signal,
                contextTokens,
                compactContext: attempt === 0 ? options.compact : false,
                onAgentCompacting: (compacting) => agent.setAgentState({ compacting }),
                onAgentContextCompacted: (compactedMessages, usage) => {
                    signal.throwIfAborted();
                    compacted = true;
                    contextMessages = compactedMessages.slice(1);
                    contextTokens = undefined;
                    items = [...items, { id: nanoid(), role: "notice", text: "Đã tóm tắt các nội dung cũ hơn và giữ lại nguyên văn 2 lượt gần nhất. Vẫn có thể xem toàn bộ lịch sử trò chuyện.", usage: { inputTokens: usage.inputTokens, outputTokens: usage.outputTokens, reasoningTokens: usage.outputTokenDetails.reasoningTokens, cacheReadTokens: usage.inputTokenDetails.cacheReadTokens } }];
                    agent.setAgentState({ liveItems: items });
                    history.updateThread(threadId, { items, contextMessages: [...contextMessages], contextTokens });
                },
                onAgentStepStart: () => {
                    signal.throwIfAborted();
                    if (useAgentStore.getState().canvasContext?.snapshot.projectId !== projectId) { controller.abort(); signal.throwIfAborted(); }
                    if (useAgentChatStore.getState().storageError) {
                        failureMessage = "Lưu lịch sử trò chuyện thất bại, vui lòng kiểm tra dung lượng bộ nhớ trình duyệt rồi thử lại.";
                        throw new Error("CHAT_STORAGE_UNAVAILABLE");
                    }
                },
                onAgentEvent: (event) => {
                    if (event.type === "start-step") {
                        assistantId = nanoid();
                        items = [...items, { id: assistantId, role: "assistant", text: "", status: "running" }];
                        agent.setAgentState({ liveItems: items });
                    } else if (event.type === "finish-step") {
                        contextTokens = event.usage.inputTokens !== undefined && event.usage.outputTokens !== undefined ? event.usage.inputTokens + event.usage.outputTokens : undefined;
                        updateItem(assistantId, {
                            status: "done",
                            outputTokensPerSecond: event.usage.outputTokens !== undefined && event.performance.timeToFirstOutputMs !== undefined && event.performance.responseTimeMs > event.performance.timeToFirstOutputMs
                                ? event.performance.outputTokensPerSecond : undefined,
                            usage: {
                                inputTokens: event.usage.inputTokens,
                                outputTokens: event.usage.outputTokens,
                                reasoningTokens: event.usage.outputTokenDetails.reasoningTokens,
                                cacheReadTokens: event.usage.inputTokenDetails.cacheReadTokens,
                            },
                        });
                        history.updateThread(threadId, { items, messages: [...messages], contextMessages: [...contextMessages], contextTokens });
                    } else if (event.type === "text-delta") {
                        const item = items.find((item) => item.id === assistantId)!;
                        updateItem(assistantId, { text: item.text + event.text });
                    } else if (event.type === "tool-call") {
                        turnToolCalls += 1;
                        lastToolName = event.toolName;
                        const id = nanoid();
                        toolItemIds.set(event.toolCallId, id);
                        items = [...items, { id, role: "tool", text: "Đang thao tác trên bảng vẽ", toolName: event.toolName, status: "running" }];
                        agent.setAgentState({ liveItems: items });
                    } else if (event.type === "tool-result") {
                        const failed = (event.output as { ok: boolean }).ok === false;
                        updateItem(toolItemIds.get(event.toolCallId)!, { status: failed ? "failed" : "done", text: failed ? "Thao tác chưa hoàn tất, vui lòng kiểm tra bảng vẽ rồi tiếp tục." : "Hoàn tất thao tác" });
                    } else if (event.type === "tool-error") {
                        updateItem(toolItemIds.get(event.toolCallId)!, { status: "failed", text: "Thao tác chưa hoàn tất, vui lòng kiểm tra bảng vẽ rồi tiếp tục." });
                    }
                },
                onAgentStepEnd: (step) => { messages.push(...step.response.messages); contextMessages.push(...step.response.messages); },
            });

            if (options.compact || typeof result === "string" || !result?.messages) break;
            const finalText = result.text?.trim() || "";
            const promisedNext = Boolean(finalText && PROMISE_NEXT_ACTION_RE.test(finalText) && !FINAL_DELIVERY_TOOLS.has(lastToolName));
            const shouldNudge = Boolean(
                activeSkillId
                && autoMode === "auto"
                && lastUserText
                && !PURE_GREETING_RE.test(lastUserText)
                && (turnToolCalls === 0 || promisedNext)
                && attempt < MAX_AUTO_NUDGES
                && !signal.aborted,
            );
            if (!shouldNudge) break;
            const nudgeMessage: ModelMessage = {
                role: "user",
                content: "Bạn vừa nói sẽ làm tiếp nhưng chưa gọi công cụ thực thi. Hãy GỌI NGAY công cụ tiếp theo (canvas_create_generation_flow / generation_get_status / sfx_list / hf_compose / video_qc_inspect) trong lượt này và tiếp tục cho đến khi hoàn tất toàn bộ!",
            };
            messages.push(nudgeMessage);
            contextMessages.push(nudgeMessage);
        }
        if (options.compact) {
            if (!compacted) throw new Error("CHAT_COMPACTION_FAILED");
            return;
        }
        if (typeof result === "string" || !result?.messages || !assistantId) {
            failureMessage = "Giao thức gọi hiện tại chưa hỗ trợ thao tác bảng vẽ, vui lòng chọn giao thức văn bản hỗ trợ gọi công cụ trong Cài đặt kênh.";
            throw new Error("TEXT_TOOLS_UNSUPPORTED");
        }
        signal.throwIfAborted();
        if (!result.text) throw new Error("TEXT_EMPTY");
    } catch (error) {
        if (error instanceof Error && error.message === "TEXT_PROXY_FAILED") failureMessage = "Yêu cầu qua proxy cục bộ chưa hoàn tất, vui lòng đảm bảo proxy đã chạy và kiểm tra kết nối trong mục \"Proxy cục bộ\" ở Cài đặt.";
        if (error instanceof Error && error.message === "TEXT_NETWORK_FAILED") failureMessage = "Không thể kết nối tới kênh đã chọn, vui lòng kiểm tra mạng và địa chỉ kênh; nếu dịch vụ không cho trình duyệt truy cập trực tiếp, hãy cấu hình Proxy cục bộ trong Cài đặt rồi thử lại.";
        if (error instanceof Error && error.message === "CHAT_COMPACTION_FAILED") failureMessage = "Nén ngữ cảnh chưa hoàn tất, lượt gửi này đã dừng. Nội dung gốc vẫn được giữ lại, vui lòng thử nén lại để tiếp tục.";
        if (error instanceof Error && error.message === "CHAT_CONTEXT_TOO_RECENT") failureMessage = "Cần giữ lại 2 lượt gần nhất, hiện không còn nội dung cũ hơn để nén. Vui lòng tạo hội thoại mới hoặc chọn mô hình có giới hạn ngữ cảnh lớn hơn.";
        if (error instanceof Error && error.message === "CHAT_REFERENCE_MISSING") failureMessage = "Tạm thời không thể đọc ảnh tham chiếu, vui lòng thêm lại ảnh rồi gửi.";
        if (error instanceof Error && error.message === "TEXT_REASONING_UNSUPPORTED") failureMessage = "Giao thức gọi của mô hình hiện tại không hỗ trợ mức độ suy luận đã chọn, vui lòng chọn Tự động hoặc mức khác.";
        const text = signal.aborted ? "Đã dừng phản hồi lần này, các thao tác bảng vẽ đã hoàn tất vẫn được giữ lại." : failureMessage;
        items = items.map((item) => item.status === "running" ? { ...item, status: "failed" } : item);
        items.push({ id: nanoid(), role: "error", text });
        history.updateThread(threadId, { items, messages: [...messages], contextMessages: [...contextMessages], contextTokens });
    }
}
