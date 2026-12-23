import { z } from "zod";
import type { VideoTaskIdentity } from "./model-execution.js";
import type { ModelCallUpstream } from "./model-calls.js";

export const modelErrorMessages = {
    MODEL_LIST_AUTH: "Không thể lấy danh sách model. Vui lòng kiểm tra API Key và quyền truy cập.",
    MODEL_LIST_LIMITED: "Yêu cầu lấy danh sách model quá thường xuyên hoặc hết hạn mức. Vui lòng thử lại sau.",
    MODEL_LIST_CONNECTION: "Không thể kết nối dịch vụ model. Vui lòng kiểm tra địa chỉ kênh và mạng rồi thử lại.",
    MODEL_PROXY: "Yêu cầu sử dụng proxy cục bộ nhưng không kết nối được. Hãy bật proxy hoặc tắt chế độ proxy trong Cài đặt rồi thử lại.",
    MODEL_LIST_FAILED: "Tạm thời không thể lấy danh sách model. Vui lòng kiểm tra địa chỉ kênh rồi thử lại.",
    MODEL_CONFIG_MISSING: "Cấu hình model đã chọn không khả dụng. Vui lòng kiểm tra kênh, API Key và giao thức gọi.",
    MODEL_REFERENCE_MISSING: "Không thể đọc ảnh/tài nguyên tham chiếu. Vui lòng chọn lại rồi thử lại.",
    MODEL_FAILED: "Tạo nội dung chưa hoàn tất. Vui lòng kiểm tra cấu hình model hoặc thử lại sau.",
    MODEL_AUTH: "Xác thực thất bại. Vui lòng kiểm tra API Key hoặc quyền sử dụng model.",
    MODEL_INVALID_KEY: "API Key không hợp lệ. Vui lòng kiểm tra lại.",
    MODEL_LIMITED: "Yêu cầu bị giới hạn tốc độ hoặc hết hạn mức. Vui lòng thử lại sau.",
    MODEL_NOT_FOUND: "Không tìm thấy đường dẫn API (404). Vui lòng kiểm tra Base URL và tên model.",
    MODEL_BAD_GATEWAY: "Lỗi cổng kết nối (502). Dịch vụ tạm thời không khả dụng, vui lòng thử lại sau.",
    MODEL_BUSY: "Dịch vụ đang bận (503). Vui lòng thử lại sau.",
    MODEL_TIMEOUT: "Hết thời gian chờ phản hồi. Vui lòng thử lại sau.",
    MODEL_NETWORK: "Lỗi kết nối mạng",
    MODEL_TASK_INTERRUPTED: "Ứng dụng cục bộ đã dừng, chưa xác nhận được kết quả tạo. Vui lòng kiểm tra trước khi tạo lại.",
    MODEL_TASK_CANCELLED: "Đã dừng chờ kết quả tạo.",
    MODEL_IMAGE_TASK_PAUSED: "Chưa xác minh hoặc tải được tác vụ ảnh cũ. Kiểm tra lại, không tạo ảnh mới.",
    MODEL_IMAGE_CONNECTION_CHANGED: "Kết nối gốc của tác vụ ảnh đã đổi. Khôi phục cấu hình kênh cũ để kiểm tra.",
    MODEL_IMAGE_TASK_FAILED: "Router báo tác vụ ảnh đã dừng. Không tự gửi lại.",
    MODEL_TASK_PAUSED: "Tạm thời chưa lấy được kết quả video, bạn có thể kiểm tra lại sau.",
    MODEL_TASK_CONFLICT: "Tác vụ tạo không khớp với nội dung hiện tại. Vui lòng quay lại bảng vẽ gốc để xem.",
    MODEL_VIDEO_CONNECTION_CHANGED: "Kết nối của tác vụ video đã thay đổi. Vui lòng khôi phục cấu hình kênh cũ rồi kiểm tra lại.",
    MODEL_VIDEO_CONNECTION_UNVERIFIED: "Không thể xác minh kết nối gốc của tác vụ video. Vui lòng kiểm tra ID tác vụ trong Thông tin node.",
    MODEL_LOCAL_VIDEO_CONNECTION_UNVERIFIED: "Không thể xác minh kết nối gốc của tác vụ video.",
    MODEL_VIDEO_RECEIPT_UNSAVED: "Tác vụ video đã gửi nhưng tạm chưa lưu được trạng thái. Vui lòng thử kiểm tra lại.",
    MODEL_TASK_FAILED: "Tạo video chưa hoàn tất. Vui lòng điều chỉnh mô tả hoặc ảnh tham chiếu rồi thử lại.",
    MODEL_TASK_MISSING: "Không tìm thấy tác vụ tạo này. Vui lòng kiểm tra lại không gian làm việc hiện tại.",
    MODEL_UNAVAILABLE: "Không thể kết nối ứng dụng cục bộ. Vui lòng mở lại địa chỉ hiển thị khi khởi động rồi thử lại.",
    MODEL_RESULT_MISSING: "Không thể đọc kết quả tạo. Vui lòng thử lại hoặc kiểm tra cài đặt model.",
    SCRIPT_STORAGE_REQUIRED: "Tài nguyên tham chiếu này cần đường dẫn công khai. Vui lòng cấu hình Lưu trữ đám mây trong Cài đặt.",
    SCRIPT_STORAGE_PUBLIC_URL_REQUIRED: "Vui lòng nhập địa chỉ truy cập công khai trong phần Lưu trữ đám mây.",
    SCRIPT_STORAGE_UPLOAD_FAILED: "Tải tài nguyên tham chiếu lên thất bại. Vui lòng kiểm tra cấu hình lưu trữ rồi thử lại.",
    SCRIPT_VIDEO_REFERENCES_UNSUPPORTED: "Giao thức gọi này không hỗ trợ tổ hợp tài nguyên tham chiếu hiện tại.",
    SCRIPT_IMAGE_REQUIRED: "Vui lòng nối ít nhất một ảnh tham chiếu rồi thử lại.",
    SCRIPT_IMAGE_AUDIO_REQUIRED: "Giao thức gọi này cần một ảnh và một đoạn âm thanh.",
    SCRIPT_AUDIO_RESULT_MISSING: "Không có dữ liệu âm thanh trả về từ model.",
    SCRIPT_REFERENCE_URL_REQUIRED: "Video tham chiếu cần đường dẫn công khai.",
    SCRIPT_REFERENCE_READ_FAILED: "Không thể đọc tài nguyên tham chiếu. Vui lòng tải lên lại rồi thử lại.",
    SCRIPT_IMAGE_SIZE_REQUIRED: "Giao thức gọi này yêu cầu chỉ định kích thước ảnh.",
    SCRIPT_ENTRY_REQUIRED: "Script cần định nghĩa hàm main(params).",
    SCRIPT_NOT_IMPLEMENTED: "Script chưa có nội dung thực thi.",
    SCRIPT_TEXT_INCOMPLETE: "Văn bản chưa được tạo đầy đủ. Vui lòng rút gọn yêu cầu rồi thử lại.",
} as const;
export type ModelErrorCode = keyof typeof modelErrorMessages;

/** detail 为模型服务返回的错误说明，有则直接展示，否则展示错误码文案。 */
export class ModelExecutionError extends Error {
    constructor(public code: ModelErrorCode, public detail?: string) { super(detail ?? modelErrorMessages[code]); }
}

export type ModelMediaInput = { url?: string; storageKey?: string };
export const modelResourceSchema = z.object({ collection: z.enum(["images", "media"]), key: z.string() });
export type ModelResource = z.infer<typeof modelResourceSchema>;
export type ModelAsset = ModelResource & { mimeType: string };
export type ModelStreamEvent<T> = { type: "text"; text: string } | { type: "result"; result: T } | { type: "upstream"; upstream: ModelCallUpstream[] } | { type: "error"; code: ModelErrorCode; message?: string };

export function modelAssetUrl(asset: ModelAsset) {
    return `/api/assets/${asset.collection}/${encodeURIComponent(asset.key)}`;
}

export const modelCallSchema = z.object({
    groupId: z.string(), model: z.string(), scriptId: z.string(), script: z.string(), systemPrompt: z.string(),
    reasoningEffort: z.enum(["auto", "low", "medium", "high", "xhigh"]),
}).strict();
const sourceSchema = z.union([modelResourceSchema, z.object({ url: z.string().url() })]);
export const localModelRequestSchema = z.object({
    action: z.enum(["image", "audio", "text", "video", "video-query"]),
    call: modelCallSchema,
    prompt: z.string().optional(),
    images: z.array(sourceSchema).optional(),
    videos: z.array(sourceSchema).optional(),
    audios: z.array(sourceSchema).optional(),
    messages: z.array(z.object({ role: z.enum(["system", "user", "assistant"]), content: z.union([z.string(), z.array(z.union([z.object({ type: z.literal("text"), text: z.string() }), z.object({ type: z.literal("image_url"), image_url: sourceSchema })]))]) })).optional(),
    options: z.record(z.unknown()).optional(),
}).strict();
export type LocalModelRequest = z.infer<typeof localModelRequestSchema>;
export type ModelSource = z.infer<typeof sourceSchema>;

export const pluginTaskTargetSchema = z.object({ page: z.literal("plugin"), pluginId: z.string().min(1), packageName: z.string().min(1), projectId: z.string().min(1).optional(), workId: z.string().min(1).optional() }).strict();
export type PluginTaskTarget = z.infer<typeof pluginTaskTargetSchema>;
export function samePluginTaskTarget(first: PluginTaskTarget, second: PluginTaskTarget) {
    return first.pluginId === second.pluginId && first.packageName === second.packageName && first.projectId === second.projectId && first.workId === second.workId;
}
export const remoteVideoIdentitySchema = z.object({ id: z.string().min(1), model: z.string().min(1), scriptId: z.string().min(1), script: z.string().min(1) }).strict();
export const videoChannelFingerprintSchema = z.string().regex(/^[a-f0-9]{64}$/);
const pluginVideoResult = z.object({
    storageKey: z.string().min(1).optional(), url: z.string().url().regex(/^https?:\/\//i).optional(), mimeType: z.string().min(1),
    width: z.number().optional(), height: z.number().optional(), durationMs: z.number().optional(),
}).strict().refine((value) => (value.storageKey !== undefined) !== (value.url !== undefined));
const pluginVideoReceiptSchema = z.object({
    id: z.string().regex(/^[a-f0-9]{64}$/), target: pluginTaskTargetSchema,
    state: z.discriminatedUnion("status", [
        z.object({ status: z.literal("pending"), task: remoteVideoIdentitySchema, channelFingerprint: videoChannelFingerprintSchema }).strict(),
        z.object({ status: z.literal("failed") }).strict(),
        z.object({ status: z.literal("completed"), result: pluginVideoResult }).strict(),
    ]),
}).strict();
export type WebPluginVideoReceipt = z.infer<typeof pluginVideoReceiptSchema>;

export function storedPluginVideoReceipt(value: unknown, id: string, target: PluginTaskTarget) {
    const saved = pluginVideoReceiptSchema.safeParse(value);
    if (!saved.success || saved.data.id !== id || !samePluginTaskTarget(saved.data.target, target)) throw new ModelExecutionError("MODEL_TASK_CONFLICT");
    return saved.data;
}

/** 另一笔查询已发表终态时直接返回它；只允许原远端身份首次完成。 */
export function finishPluginVideoReceipt(value: unknown, next: WebPluginVideoReceipt, previous: VideoTaskIdentity) {
    const saved = storedPluginVideoReceipt(value, next.id, next.target);
    if (next.state.status === "pending") throw new ModelExecutionError("MODEL_TASK_CONFLICT");
    if (saved.state.status !== "pending") return saved;
    const task = saved.state.task;
    if (task.id !== previous.id || task.model !== previous.model || task.scriptId !== previous.scriptId || task.script !== previous.script) throw new ModelExecutionError("MODEL_TASK_CONFLICT");
    return next;
}
export const modelTaskTargetSchema = z.discriminatedUnion("page", [
    z.object({ page: z.literal("canvas"), projectId: z.string(), nodeId: z.string(), slotId: z.string().optional() }).strict(),
    z.object({ page: z.enum(["image", "video"]), recordId: z.string() }).strict(),
    pluginTaskTargetSchema,
]);
export type ModelTaskTarget = z.infer<typeof modelTaskTargetSchema>;
export const taskSubmissionSchema = z.object({ taskId: z.string().min(1), target: modelTaskTargetSchema.optional(), request: localModelRequestSchema }).strict();

/** 工作区 task 集合的公开快照。第三方标识、调用脚本和渠道配置仅在服务内使用。 */
export type ModelTaskRecovery = {
    phase:"submitting"|"queued"|"running"|"reconciling"|"paused_unknown"|"completed"|"failed";
    category?:"account"|"network"|"provider"|"content"|"unknown";
    acceptance:"confirmed"|"unknown"|"not_created";
    hasRouterReceipt?:boolean;
    progress?:number;
    queuePosition?:number;
    attempt?:number;
    delayMs?:number;
    media?: {
        requestedModel: string;
        actualModel?: string;
        seconds?: number;
        actualSeconds?: number;
        output?: import("./muse-v2.js").MuseArtifact;
        references: { kind: string; role: string; order: number; sha256: string; id: string }[];
    };
};

export type ModelTask = {
    taskId: string;
    action: Exclude<LocalModelRequest["action"], "video-query">;
    status: "running" | "completed" | "failed" | "interrupted" | "cancelled" | "paused";
    revision: string;
    createdAt: number;
    updatedAt: number;
    model: string;
    target?: ModelTaskTarget;
    text?: string;
    result?: ModelAsset[] | ModelAsset | string;
    code?: ModelErrorCode;
    message?: string;
    /** 提交阶段实际发给模型服务的请求，供调用统计排查。 */
    upstream?: ModelCallUpstream[];
    /** Read-only Router recovery status; excludes raw credentials and idempotency keys. */
    recovery?:ModelTaskRecovery;
};

export function assertModelTaskTarget(task: ModelTask, taskId: string, expected?: ModelTaskTarget): void {
    const actual = task.target;
    if (task.taskId !== taskId) throw new ModelExecutionError("MODEL_TASK_CONFLICT");
    if (!expected) return;
    if (expected.page === "plugin") {
        if (actual?.page === "plugin" && samePluginTaskTarget(actual, expected)) return;
    } else if (expected.page === "canvas") {
        if (actual?.page === "canvas" && actual.projectId === expected.projectId && actual.nodeId === expected.nodeId && actual.slotId === expected.slotId) return;
    } else if (actual?.page === expected.page && actual.recordId === expected.recordId) return;
    throw new ModelExecutionError("MODEL_TASK_CONFLICT");
}
