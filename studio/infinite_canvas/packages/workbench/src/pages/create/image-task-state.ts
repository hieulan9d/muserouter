import { ModelExecutionError } from "@infinite-canvas/shared/model-http";
import type { ImageLog } from "@workbench/services/create/logs";

export type ImageOutcome = { image: ImageLog["images"][number] } | { error: string } | { held: string };

const unsettled = new Set(["MODEL_TASK_PAUSED", "MODEL_IMAGE_TASK_PAUSED", "MODEL_IMAGE_CONNECTION_CHANGED",
    "MODEL_UNAVAILABLE", "MODEL_TASK_MISSING", "MODEL_RESULT_MISSING"]);

export function imageFailure(error: unknown, local: boolean, received = false): ImageOutcome {
    if ((local && (received || (error instanceof ModelExecutionError && unsettled.has(error.code)))) ||
        (error instanceof ModelExecutionError && error.code === "MODEL_IMAGE_TASK_PAUSED")) {
        return { held: "Chưa xác minh hoặc chưa lưu được ảnh. Giữ mã tác vụ gốc, không tạo lại." };
    }
    return { error: error instanceof ModelExecutionError ? error.message : "Tạo ảnh chưa hoàn tất, vui lòng kiểm tra cài đặt." };
}

export function applyImageOutcome(log: ImageLog, slotId: string, outcome: ImageOutcome, durationMs: number): ImageLog {
    if (log.images.some(image => image.id === slotId)) return log;
    const slots = log.slots.map(slot => slot.id === slotId ? { id: slot.id, ...("image" in outcome ? {} : outcome) } : slot);
    const images = slots.flatMap(slot => "image" in outcome && outcome.image.id === slot.id ? [outcome.image] : log.images.filter(image => image.id === slot.id));
    const successCount = images.length, failCount = slots.filter(slot => "error" in slot && slot.error).length;
    return {
        ...log, slots, images, successCount, failCount, durationMs: Math.max(log.durationMs, durationMs),
        status: successCount + failCount < slots.length ? "pending" : successCount ? "success" : "failed",
    };
}
