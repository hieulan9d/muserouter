import type { CallScript } from "@infinite-canvas/shared/models";
import { createCallScriptSource } from "./template.js";

export const museScripts: CallScript[] = [
    {
        id: "muse-image",
        name: "Muse AI Image (18610)",
        description: "POST /v1/images/generations & /v1/images/edits\nmuse-image-2.0 cần Router xác minh; muse-image cũ: 9:16 (1152x2016), 16:9 (1536x864), 1:1 (1024x1024).",
        capability: "image",
        source: createCallScriptSource("image", String.raw`const { model, prompt, images, apiKey, options, utils } = params;
if (model === "muse-image-2.0") return utils.runMuseV2();
if (String(model || "").trim().toLowerCase() !== "muse-image") {
    throw new Error("Muse Studio chỉ cho phép tạo ảnh bằng model muse-image.");
}
const ALLOWED_SIZE_MAP = {
    "9:16": "9:16",
    "1152x2016": "9:16",
    "16:9": "16:9",
    "1536x864": "16:9",
    "1:1": "1:1",
    "1024x1024": "1:1",
};
const rawSize = String(options.size || "16:9").trim().toLowerCase();
const normalizedRatio = rawSize === "" || rawSize === "auto" ? "16:9" : ALLOWED_SIZE_MAP[rawSize];
if (!normalizedRatio) {
    throw new Error("Muse AI chỉ hỗ trợ 3 độ phân giải ảnh: 9:16 (1152x2016), 16:9 (1536x864), 1:1 (1024x1024).");
}
const count = Math.max(1, Math.min(4, Number(options.count) || 1));
const fields = {
    model: "muse-image",
    prompt,
    n: count,
    size: normalizedRatio,
    response_format: "b64_json",
};
let data;
if (images.length) {
    const form = new FormData();
    for (const [key, value] of Object.entries(fields)) {
        form.set(key, String(value));
    }
    const field = images.length > 1 ? "image[]" : "image";
    if (images.length > 4) throw new Error("Muse Image chỉ cho phép tối đa 4 ảnh tham chiếu.");
    for (const image of images) {
        form.append(field, await utils.toBlob(image), "ref.png");
    }
    data = await utils.request({
        method: "post",
        url: utils.http.url("/images/edits"),
        headers: { Authorization: "Bearer " + apiKey },
        data: form,
        timeout: 600000,
    });
} else {
    data = await utils.request({
        method: "post",
        url: utils.http.url("/images/generations"),
        headers: { Authorization: "Bearer " + apiKey },
        data: fields,
        timeout: 600000,
    });
}
if (data.error || (data.code !== undefined && data.code !== 0)) {
    const detail = typeof data.error === "string" ? data.error : data.error?.message || data.message;
    throw new Error(detail ? "Muse image failed: " + detail : "Muse image failed");
}
return data.data || data.images || data.results;`),
    },
    {
        id: "muse-video",
        name: "Muse AI Video (18610)",
        description: "POST /v1/videos • muse-video: 1–10s. muse-video-2.0: 4–30s, chỉ khi Router xác minh.",
        capability: "video",
        source: createCallScriptSource("video", String.raw`const { model, prompt, images, taskId, options, utils } = params;
if (model === "muse-video-2.0") return utils.runMuseV2();
if (String(model || "").trim().toLowerCase() !== "muse-video") {
    throw new Error("Muse Studio chỉ cho phép tạo video bằng model muse-video.");
}
function unwrap(payload) {
    if (taskId && (payload.status === "failed" || payload.status === "cancelled" || payload.status === "interrupted")) {
        return payload;
    }
    if (payload.error || (payload.code !== undefined && payload.code !== 0 && payload.code !== "0")) {
        const detail = typeof payload.error === "string" ? payload.error : payload.error?.message || payload.message;
        throw new Error(detail || "Muse video failed");
    }
    return payload.code !== undefined ? payload.data : payload;
}
if (taskId) {
    const state = unwrap(await utils.http.get("/videos/" + encodeURIComponent(taskId)));
    if (state.status === "failed" || state.status === "cancelled" || state.status === "interrupted") {
        return { status: "failed", message: state.error?.message || state.error || "Video generation failed" };
    }
    const rawUrl =
        state.result?.url ||
        state.result?.video_url ||
        state.video_url ||
        state.result_url ||
        state.url ||
        state.content?.video_url ||
        state.content?.url;
    const url = rawUrl && typeof rawUrl === "string"
        ? (rawUrl.startsWith("/") ? new URL(rawUrl, params.baseUrl).toString() : rawUrl)
        : "";
    if (url && (state.status === "succeeded" || state.status === "completed" || !state.status)) {
        return { status: "completed", result: { url } };
    }
    if (state.status === "succeeded" || state.status === "completed") {
        return {
            status: "completed",
            result: await utils.http.get("/videos/" + encodeURIComponent(taskId) + "/content", { responseType: "blob" }),
        };
    }
    return { status: "pending" };
}
if (images.length > 1 || params.videos?.length || params.audios?.length) throw new Error("SCRIPT_VIDEO_REFERENCES_UNSUPPORTED");
const seconds = Math.floor(Number(options.seconds) || 5);
if (seconds < 1 || seconds > 10) {
    throw new Error("Muse AI chỉ hỗ trợ video tối đa 10 giây (1..10s).");
}
function normalizeVideoSize(raw) {
    const val = String(raw || "16:9").trim().toLowerCase();
    if (!val || val === "auto" || val === "16:9") return "16:9";
    if (val === "9:16") return "9:16";
    if (val === "1:1") return "1:1";
    const m = val.match(/^(\d+)x(\d+)$/);
    if (m) {
        const w = Number(m[1]);
        const h = Number(m[2]);
        if (Math.abs(w - h) <= 32) return "1:1";
        return w > h ? "16:9" : "9:16";
    }
    throw new Error("Muse AI chỉ hỗ trợ tỉ lệ video 16:9, 9:16 hoặc 1:1.");
}
const payload = {
    model: "muse-video",
    prompt,
    size: normalizeVideoSize(options.size),
    duration: seconds,
};
if (images.length > 0) {
    payload.image = await utils.toDataUrl(images[0]);
}
const created = unwrap(await utils.http.post("/videos", payload));
return { id: created.id };`),
    },
];
