import { z } from "zod";
import { ModelExecutionError } from "./model-http.js";

export const museV2Models = ["muse-image-2.0", "muse-video-2.0"] as const;
export const museV2Ratios = ["16:9", "9:16", "1:1", "4:3", "3:4", "21:9"] as const;
export const museV2Roles = {
    image: ["reference", "first_frame", "last_frame", "character", "wardrobe", "environment", "prop", "style"],
    video: ["reference", "motion", "performance", "style", "previous_video"],
    audio: ["reference", "voice", "dialogue", "music", "sfx"],
} as const;
export type MuseKind = keyof typeof museV2Roles;
export type MuseRole = (typeof museV2Roles)[MuseKind][number];
export type MuseBinding = { kind: MuseKind; index: number; role: MuseRole; name?: string };
export type MuseReceipt = Omit<MuseBinding, "index"> & { order: number; sha256: string };
export type MuseArtifact = {
    artifact_id: string; sha256: string; size: number; mime: string; width: number; height: number;
    duration?: number; requested_duration?: number; fps?: number; audio?: boolean;
};
export type MuseWebIntent = {
    id: string; digest: string; model: string; scope: string; size: string; slot?: string;
    references: MuseReceipt[]; seconds?: number; authenticatedResult?: boolean; upstreamId?: string; finished?: boolean;
};
export type MuseWebJournal = {
    claim: (intent: MuseWebIntent, allowCreate: boolean) => Promise<MuseWebIntent | undefined>;
    read: (id: string) => Promise<MuseWebIntent | undefined>;
    save: (intent: MuseWebIntent) => Promise<void>;
};
export type MuseFiles = { images?: string[]; videos?: string[]; audios?: string[] };

export function isMuseV2(model: string) {
    return museV2Models.some(name => model === name || model.endsWith("::" + name));
}

function invalid(detail: string): never {
    throw new ModelExecutionError("MODEL_FAILED", detail);
}

export function museV2Seconds(options: Record<string, unknown>) {
    const parse = (raw: unknown) => {
        const n = typeof raw === "string" && /^\d+$/.test(raw) ? Number(raw) : raw;
        if (typeof n !== "number" || !Number.isInteger(n) || n < 4 || n > 30) {
            invalid("Muse Video 2 yêu cầu số giây nguyên từ 4 đến 30.");
        }
        return n;
    };
    const duration = options.duration === undefined ? undefined : parse(options.duration);
    const seconds = options.seconds === undefined ? undefined : parse(options.seconds);
    if (seconds !== undefined && duration !== undefined && seconds !== duration) invalid("seconds và duration không khớp.");
    return seconds ?? duration ?? 10;
}

/** Mirror the default Router wait plus upload/verification grace. Only GETs may use this budget. */
export function museV2WaitMs(seconds: number) {
    return 240_000 + 600_000 * Math.max(1, museV2Seconds({ seconds }) / 10);
}

export function museV2Ratio(size: unknown) {
    if (size === undefined || size === null || size === "auto") return "16:9";
    const raw = String(size).trim().toLowerCase();
    const preset = new Map([["1152x2016", "9:16"], ["1536x864", "16:9"], ["1024x1024", "1:1"]]);
    if (preset.has(raw)) return preset.get(raw)!;
    const dimensions = raw.match(/^(\d+)[x:](\d+)$/);
    if (dimensions) {
        const [w, h] = dimensions.slice(1).map(Number);
        if (w > 0 && h > 0 && Number.isSafeInteger(w) && Number.isSafeInteger(h)) {
            for (const ratio of museV2Ratios) {
                const [a, b] = ratio.split(":").map(Number);
                if (w * b === h * a) return ratio;
            }
        }
    }
    return invalid("Tỉ lệ V2 không hợp lệ. Chọn 16:9, 9:16, 1:1, 4:3, 3:4 hoặc 21:9.");
}

/** An advertised model or a mock session alone must never unlock a paid web request. */
export function museV2Available(catalog: unknown, model: string) {
    if (!isMuseV2(model)) return false;
    const rows = (catalog as { data?: unknown })?.data;
    if (!Array.isArray(rows)) return false;
    const matches = rows.filter(row => row?.id === model);
    return matches.length === 1 && matches[0].available === true && matches[0].verification === "verified";
}

const bindingSchema = z.array(z.object({
    kind: z.enum(["image", "video", "audio"]),
    index: z.number().int().nonnegative(),
    role: z.string(),
    name: z.string().optional(),
}).strict());

/** Order in this list is the wire order. Every supplied source must be used exactly once. */
export function museV2Plan(model: string, files: MuseFiles, options: Record<string, unknown> = {}) {
    if (model !== "muse-image-2.0" && model !== "muse-video-2.0") invalid("Không đúng model Muse V2.");
    const video = model === "muse-video-2.0";
    if (!video && options.count !== undefined && options.count !== 1 && options.count !== "1") invalid("Mỗi lệnh Muse Image 2 chỉ tạo một ảnh.");
    if (options.transparent === true || options.background === "transparent") invalid("Muse V2 chưa xác minh nền trong suốt.");
    if (options.generateAudio !== undefined || options.watermark !== undefined || options.resolution !== undefined ||
        options.quality !== undefined) invalid("Chưa xác minh tùy chọn âm thanh, watermark, chất lượng hoặc độ phân giải V2.");
    const seconds = video ? museV2Seconds(options) : undefined;
    const size = museV2Ratio(options.size ?? options.ratio);
    if (typeof options.ratio === "string" && museV2Ratios.some(item => item === options.ratio) &&
        options.size !== undefined && options.size !== null && options.size !== "auto" && size !== options.ratio) {
        invalid("Kích thước và tỉ lệ V2 không khớp.");
    }
    const sources = { image: files.images ?? [], video: files.videos ?? [], audio: files.audios ?? [] };
    if (sources.image.length > 10 || sources.video.length > 5 || sources.audio.length > 5) {
        invalid("Vượt trần đầu vào của Router V2: 10 ảnh, 5 video hoặc 5 âm thanh. Router kiểm tra riêng từng tổ hợp.");
    }
    if (!video && (sources.video.length || sources.audio.length)) invalid("Muse Image 2 chỉ nhận tham chiếu ảnh.");
    const defaults = (Object.keys(sources) as MuseKind[]).flatMap(kind => sources[kind].map((_, index) => ({
        kind, index, role: video && kind === "image" && options.mode === "frames" && index < 2
            ? (index === 0 ? "first_frame" : "last_frame") : "reference",
    })));
    const parsed = bindingSchema.safeParse(options.museReferences === undefined ? defaults : options.museReferences);
    if (!parsed.success || parsed.data.length !== defaults.length) invalid("Danh sách vai trò không khớp số tệp tham chiếu.");
    const seen = new Set<string>();
    const unique = new Set<string>();
    const names = new Set<string>();
    const references = parsed.data.map(({ kind, index, role, name: rawName }, order) => {
        const source = sources[kind][index];
        if (!source || seen.has(kind + ":" + index)) invalid("Thiếu hoặc lặp tệp tham chiếu V2.");
        seen.add(kind + ":" + index);
        if (!museV2Roles[kind].some(item => item === role)) invalid("Vai trò không phù hợp loại tệp.");
        if (["first_frame", "last_frame", "previous_video"].includes(role)) {
            if (!video || unique.has(role) || (role === "first_frame" && order !== 0)) invalid("Sai vai trò hoặc thứ tự khung hình/clip trước.");
            unique.add(role);
        }
        const name = rawName?.trim().normalize("NFC");
        if (name) {
            const folded = name.toLowerCase();
            if (!/^[\p{L}_][\p{L}\p{N}_-]{0,63}$/u.test(name) || names.has(folded)) {
                invalid("Tên @ tham chiếu phải khác nhau, bắt đầu bằng chữ hoặc _, tối đa 64 ký tự, không dùng khoảng trắng.");
            }
            names.add(folded);
        }
        return { kind, role: role as MuseRole, order, source, ...(name ? { name } : {}) };
    });
    return { model, size, seconds, references };
}

export function museV2ReceiptMatches(actual: unknown, expected: MuseReceipt[]) {
    if (!Array.isArray(actual) || actual.length !== expected.length) return false;
    const ids = new Set<string>();
    return expected.every((wanted, order) => {
        const ref = actual[order];
        if (typeof ref?.id !== "string" || !/^[A-Za-z0-9_-]{1,160}$/.test(ref.id) || ids.has(ref.id)) return false;
        ids.add(ref.id);
        return ref.order === order && ref.kind === wanted.kind && ref.role === wanted.role && ref.sha256 === wanted.sha256 && (ref.name || undefined) === wanted.name;
    });
}
