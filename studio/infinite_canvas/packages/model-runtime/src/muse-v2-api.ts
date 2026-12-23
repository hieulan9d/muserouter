import { ModelExecutionError } from "@infinite-canvas/shared/model-http";
import { museV2Available, type MuseReceipt } from "@infinite-canvas/shared/muse-v2";

const fileId = /^file_[a-f0-9]{32}$/;
const safeReasons: Readonly<Record<string, string>> = {
    model_unverified: "Model V2 chưa được xác minh.",
    media_model_unverified: "Model V2 chưa được xác minh.",
    combination_unsupported: "Không có tài khoản xác minh đúng tổ hợp V2 này.",
    media_combination_unsupported: "Không có tài khoản xác minh đúng tổ hợp V2 này.",
    reference_metadata_unverified: "Router chưa xác minh đủ biên nhận tệp tham chiếu.",
    account: "Tạm thời không có tài khoản Muse đủ điều kiện.",
    network: "Router chưa kết nối được kênh Muse phù hợp.",
    provider: "Muse tạm thời chưa sẵn sàng.",
    media_combination_unverified: "Chưa có bằng chứng tài khoản hỗ trợ đúng tổ hợp V2 này.",
    combination_unverified: "Chưa có bằng chứng tài khoản hỗ trợ đúng tổ hợp V2 này.",
    media_account_unavailable: "Chưa có tài khoản khả dụng cho tổ hợp V2 này.",
    account_unavailable: "Chưa có tài khoản khả dụng cho tổ hợp V2 này.",
    pool_unavailable: "Chưa có tài khoản khả dụng cho tổ hợp V2 này.",
    invalid_reference: "Router không xác nhận được tham chiếu V2.",
    remote_reference_unverified: "Không kiểm tra được nguồn tham chiếu từ xa trước khi gửi.",
};

export function museV2Contract(catalog: unknown, model: string) {
    if (!museV2Available(catalog, model)) {
        throw new ModelExecutionError("MODEL_FAILED", "Router chưa xác nhận model V2 trên kênh này. Chưa gửi lệnh, không tự chuyển sang model cũ.");
    }
    const contract = (catalog as { data: { id: string; contract?: Record<string, unknown> }[] })
        .data.find(row => row.id === model)?.contract;
    const preflight = contract?.preflight === true;
    const authenticatedResult = contract?.authenticated_result === true;
    const uploadedFiles = contract?.uploaded_files === true;
    if ((authenticatedResult || uploadedFiles) && !preflight) {
        throw new ModelExecutionError("MODEL_LIST_FAILED", "Router công bố hợp đồng V2 không nhất quán. Chưa gửi lệnh.");
    }
    return { preflight, authenticatedResult, uploadedFiles };
}

export function assertMuseV2Preflight(data: unknown, model: string, expected?: {
    size: string; seconds?: number; inputs: { blob: Blob; receipt: MuseReceipt }[];
}) {
    type Reference = Partial<MuseReceipt> & { verification?: string; size?: number; mime?: string };
    const result = data as {
        object?: string; model?: string; available?: boolean; verification?: string; reason?: string; checked_at?: number;
        size?: string; duration?: number | null; state?: string; references?: Reference[];
    } | null;
    if (result?.object !== "media.preflight" || result.model !== model || !Number.isFinite(result.checked_at) ||
        result.available !== true || result.verification !== "verified") {
        const reason = typeof result?.reason === "string" && Object.hasOwn(safeReasons, result.reason)
            ? safeReasons[result.reason] : "Router không xác nhận tổ hợp V2 này.";
        throw new ModelExecutionError("MODEL_FAILED", reason + " Chưa gửi lệnh tạo.");
    }
    const refs = result.references;
    if (expected && (result.state !== "ready" || result.size !== expected.size || (result.duration ?? undefined) !== expected.seconds ||
        !Array.isArray(refs) || refs.length !== expected.inputs.length || !expected.inputs.every(({ blob, receipt }, index) => {
            const actual = refs[index];
            return actual?.verification === "verified" && actual.kind === receipt.kind && actual.role === receipt.role &&
                actual.order === receipt.order && actual.sha256 === receipt.sha256 && actual.size === blob.size &&
                (actual.name ?? undefined) === receipt.name && actual.mime?.startsWith(receipt.kind + "/");
        }))) {
        throw new ModelExecutionError("MODEL_REFERENCE_MISSING", "Phản hồi kiểm tra trước không khớp tệp và tham số gửi. Chưa gửi lệnh tạo.");
    }
}

export function museRouterBase(base: string) {
    const url = new URL(base);
    if (!["https:", "http:"].includes(url.protocol) || url.username || url.password || url.search || url.hash) {
        throw new ModelExecutionError("MODEL_CONFIG_MISSING", "Địa chỉ Router không hợp lệ.");
    }
    return url;
}

export function museRouterUrl(base: string, path: string) {
    const url = museRouterBase(base);
    const root = url.pathname.replace(/\/+$/, "");
    url.pathname = (root.endsWith("/v1") ? root : root + "/v1") + path;
    return url.href;
}

export type MuseFileTransport = {
    get(id: string): Promise<unknown | undefined>;
    upload(form: FormData): Promise<unknown>;
};
type StoredFile = {
    id: string; object: string; kind: string; size: number; sha256: string; mime: string; expires_at: number;
};
const cachedFiles = new Map<string, Promise<StoredFile>>();
const maxEntries = 128;
const minLifetimeSeconds = 120;

function checkedFile(data: unknown, ref: MuseReceipt, blob: Blob, expectedId?: string): StoredFile {
    const row = data as StoredFile | undefined;
    if (!row || row.object !== "file" || typeof row.id !== "string" || !fileId.test(row.id) ||
        (expectedId && row.id !== expectedId) || row.kind !== ref.kind ||
        row.size !== blob.size || row.sha256 !== ref.sha256 || typeof row.mime !== "string" || !row.mime.startsWith(ref.kind + "/") ||
        !Number.isSafeInteger(row.expires_at) || row.expires_at <= Date.now() / 1000 + minLifetimeSeconds) {
        throw new ModelExecutionError("MODEL_REFERENCE_MISSING", "Biên nhận upload của Router chưa khớp tệp gốc hoặc tệp gần hết hạn. Chưa gửi lệnh tạo.");
    }
    const { id, object, kind, size, sha256, mime, expires_at } = row;
    return { id, object, kind, size, sha256, mime, expires_at };
}

/** Device/process-local optimization. IDs do not become workspace assets, links, or durable history. */
export function museFileReuse(scope: string, transport: MuseFileTransport) {
    return async (blob: Blob, ref: MuseReceipt) => {
        const key = [scope, ref.kind, ref.sha256].join(":");
        const previous = cachedFiles.get(key);
        const upload = async () => {
            if (previous) {
                const row = await previous;
                if (row.expires_at > Date.now() / 1000 + minLifetimeSeconds) {
                    const check = await transport.get(row.id);
                    if (check !== undefined) return checkedFile(check, ref, blob, row.id);
                }
            }
            const form = new FormData();
            form.append("kind", ref.kind);
            // Never include original filenames or user paths in Router upload metadata by default.
            form.append("file", blob, "muse-reference");
            return checkedFile(await transport.upload(form), ref, blob);
        };
        const pending = upload();
        if (!previous && cachedFiles.size >= maxEntries) {
            const oldest = cachedFiles.keys().next().value;
            if (oldest !== undefined) cachedFiles.delete(oldest);
        }
        cachedFiles.set(key, pending);
        try { return (await pending).id; }
        catch (error) {
            if (cachedFiles.get(key) === pending) cachedFiles.delete(key);
            throw error;
        }
    };
}

export class MuseRouterHttpError extends Error {
    constructor(readonly status: number) { super("Router request rejected."); }
}

export function museApiStatus(status: number) {
    if (status === 401 || status === 403) return new ModelExecutionError("MODEL_AUTH");
    if (status === 429) return new ModelExecutionError("MODEL_LIMITED");
    return new ModelExecutionError("MODEL_FAILED", "Router chưa xác nhận được dữ liệu hoặc trạng thái yêu cầu V2.");
}

/** Explicit V2 I/O; no automatic redirect can carry the bearer or the body. */
export function createMuseBrowserHttp(base: string, apiKey: string, mapUrl: (url: string) => string, signal?: AbortSignal) {
    async function send(path: string, body?: unknown, headers?: Record<string, string>) {
        const timeout = AbortSignal.timeout(body instanceof FormData ? 120_000 : 45_000);
        const response = await fetch(mapUrl(museRouterUrl(base, path)), {
            method: body === undefined ? "GET" : "POST",
            cache: "no-store", credentials: "omit", redirect: "error",
            signal: signal ? AbortSignal.any([signal, timeout]) : timeout,
            headers: { Authorization: "Bearer " + apiKey, ...(body === undefined || body instanceof FormData ? {} : { "Content-Type": "application/json" }), ...headers },
            body: typeof body === "undefined" ? undefined : body instanceof FormData ? body : JSON.stringify(body),
        });
        if (!response.ok) throw new MuseRouterHttpError(response.status);
        return response.json() as Promise<unknown>;
    }
    return {
        url: (path: string) => mapUrl(museRouterUrl(base, path)),
        get: (path: string, options?: { headers?: Record<string, string> }) => send(path, undefined, options?.headers),
        post: (path: string, body?: unknown, options?: { headers?: Record<string, string> }) => send(path, body, options?.headers),
    };
}
