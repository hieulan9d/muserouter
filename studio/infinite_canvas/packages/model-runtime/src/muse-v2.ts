import { ModelExecutionError } from "@infinite-canvas/shared/model-http";
import { museV2Available, museV2Plan, museV2ReceiptMatches, museV2Ratio, type MuseArtifact, type MuseWebIntent, type MuseReceipt } from "@infinite-canvas/shared/muse-v2";
import { sha256 } from "@infinite-canvas/shared/utils/sha256";
import { assertMuseV2Preflight, museApiStatus, MuseRouterHttpError, museV2Contract, museFileReuse, museRouterBase, museRouterUrl } from "./muse-v2-api.js";
import type { PluginHttp, ScriptArgs, ScriptHost } from "./script.js";

type Host = Pick<ScriptHost, "toBlob" | "toDataUrl">;
type WireReference = ({ source: string } | { file_id: string }) & { role: string; order: number; name?: string };
type Fields = {
    model: string; prompt: string; size: string; duration?: number;
    n?: number; async?: boolean; response_format?: "url";
    reference_images?: WireReference[]; reference_videos?: WireReference[]; reference_audios?: WireReference[];
    previous_video?: WireReference;
};

export function assertV2Available(catalog: unknown, model: string) {
    if (!museV2Available(catalog, model)) {
        throw new ModelExecutionError("MODEL_FAILED", "Router chưa xác nhận model V2 trên kênh này. Chưa gửi lệnh, không tự chuyển sang model cũ.");
    }
}

/** Resolve and hash local assets in the requested order. No arbitrary URL fetch on Studio. */
export async function loadMuseV2Inputs(plan: ReturnType<typeof museV2Plan>, host: Host, native: boolean) {
    const inputs: { blob: Blob; receipt: MuseReceipt }[] = [];
    let bytes = 0;
    for (const { kind, source, role, order, name } of plan.references) {
        if (native ? !source.startsWith("asset://") : !/^(blob:|data:)/i.test(source)) {
            throw new ModelExecutionError("MODEL_REFERENCE_MISSING", "Vui lòng lưu tham chiếu V2 vào thư viện trước khi gửi.");
        }
        const blob = await host.toBlob(source);
        if (!blob.size || !blob.type.toLowerCase().startsWith(kind + "/")) throw new ModelExecutionError("MODEL_REFERENCE_MISSING");
        bytes += blob.size;
        if (blob.size > (kind === "video" ? 50 : 20) * 1024 ** 2 || bytes > 100 * 1024 ** 2) {
            throw new ModelExecutionError("MODEL_REFERENCE_MISSING", "Vượt giới hạn Router: 20 MiB/ảnh hoặc âm thanh, 50 MiB/video, tổng 100 MiB.");
        }
        const hash = await sha256(await blob.arrayBuffer());
        if (inputs.some(({ receipt }) => receipt.sha256 === hash)) throw new ModelExecutionError("MODEL_FAILED", "Nội dung tệp tham chiếu V2 bị trùng.");
        inputs.push({ blob, receipt: { kind, role, order, sha256: hash, ...(name ? { name } : {}) } });
    }
    return inputs;
}

type Upload = (blob: Blob, ref: MuseReceipt) => Promise<string>;
export async function museV2Wire(plan: ReturnType<typeof museV2Plan>, prompt: string, host: Host,
    inputs: Awaited<ReturnType<typeof loadMuseV2Inputs>>, upload?: Upload) {
    const fields: Fields = { model: plan.model, prompt, size: plan.size };
    if (plan.seconds !== undefined) fields.duration = plan.seconds;
    else Object.assign(fields, { n: 1, async: true, response_format: "url" });
    for (const { blob, receipt } of inputs) {
        const { kind, role, order, name } = receipt;
        const item = { ...(upload ? { file_id: await upload(blob, receipt) } : { source: await host.toDataUrl(blob) }), role, order, ...(name ? { name } : {}) };
        if (role === "previous_video") fields.previous_video = item;
        else if (kind === "image") (fields.reference_images ??= []).push(item);
        else if (kind === "video") (fields.reference_videos ??= []).push(item);
        else (fields.reference_audios ??= []).push(item);
    }
    return { fields, receipts: inputs.map(({ receipt }) => receipt) };
}

/** Compatibility helper for callers that need inline references from previously configured Router. */
export async function encodeMuseV2(plan: ReturnType<typeof museV2Plan>, prompt: string, host: Host, native: boolean) {
    return museV2Wire(plan, prompt, host, await loadMuseV2Inputs(plan, host, native));
}

export type V2Response = {
    id?: string; object?: string; status?: string; model?: string; requested_model?: string; actual_model?: string; verification?: string;
    reference_receipts?: unknown; output_check?: MuseArtifact;
    result?: Partial<MuseArtifact> & { url?: string; data?: { url?: string }[] };
};

function invalidResult(): never {
    throw new ModelExecutionError("MODEL_RESULT_MISSING", "Biên nhận đầu ra V2 sai hoặc thiếu. Giữ tác vụ gốc, không gửi lại.");
}

/** Router probes the retained binary. Match that exact proof, then independently hash the downloaded bytes. */
export function checkMuseV2Result(task: V2Response, model: string, expected: { references: MuseReceipt[]; seconds?: number; size: string }): MuseArtifact {
    const video = model === "muse-video-2.0";
    if (task.status !== "succeeded" || task.model !== model || task.requested_model !== model ||
        task.actual_model !== model || task.verification !== "verified") {
        throw new ModelExecutionError("MODEL_RESULT_MISSING", "Chưa xác minh đúng model Muse V2 của kết quả. Không tự gửi lại.");
    }
    if (!museV2ReceiptMatches(task.reference_receipts, expected.references)) {
        throw new ModelExecutionError("MODEL_RESULT_MISSING", "Biên nhận tệp V2 không khớp thứ tự, vai trò hoặc nội dung đầu vào.");
    }
    const proof = task.output_check;
    const mimes = video ? ["video/mp4", "video/webm", "video/quicktime"] : ["image/png", "image/jpeg", "image/webp"];
    if (!proof || !mimes.includes(proof.mime) || typeof proof.artifact_id !== "string" || !/^[A-Za-z0-9_-][A-Za-z0-9_.-]{0,160}$/.test(proof.artifact_id) ||
        typeof proof.sha256 !== "string" || !/^[a-f0-9]{64}$/.test(proof.sha256) || !Number.isSafeInteger(proof.size) ||
        proof.size < 1 || proof.size > (video ? 50 : 20) * 1024 ** 2 || !Number.isSafeInteger(proof.width) ||
        !Number.isSafeInteger(proof.height) || proof.width < 1 || proof.height < 1) invalidResult();
    if (!expected.size) invalidResult();
    const [w, h] = museV2Ratio(expected.size).split(":").map(Number);
    if (Math.abs(proof.width / proof.height / (w / h) - 1) > 0.025) invalidResult();
    const { artifact_id, sha256, size, mime, width, height, duration, requested_duration, fps, audio } = proof;
    if (video) {
        if (typeof requested_duration !== "number" || !Number.isInteger(requested_duration) || requested_duration < 4 || requested_duration > 30 ||
            requested_duration !== expected.seconds || typeof duration !== "number" || !Number.isFinite(duration) ||
            Math.abs(duration - requested_duration) > 0.25 || !task.result || task.result.duration !== duration ||
            task.result.requested_duration !== requested_duration) {
            throw new ModelExecutionError("MODEL_RESULT_MISSING", "Thời lượng video thực tế chưa khớp yêu cầu V2. Giữ tác vụ gốc, không tự tạo lại.");
        }
        if (typeof fps !== "number" || !Number.isFinite(fps) || fps <= 0 || typeof audio !== "boolean" ||
            task.result.sha256 !== sha256 || task.result.size !== size || task.result.artifact_id !== artifact_id ||
            task.result.mime !== mime || task.result.width !== width || task.result.height !== height ||
            task.result.fps !== fps || task.result.audio !== audio) invalidResult();
        return { artifact_id, sha256, size, mime, width, height, duration, requested_duration, fps, audio };
    }
    return { artifact_id, sha256, size, mime, width, height };
}

export function museV2Download(url: string | undefined, base: string, proof: MuseArtifact,
    taskId?: string, requireAuth = false): { url: string; authenticated: boolean } {
    if (!url) invalidResult();
    const configured = museRouterBase(base);
    const source = new URL(url, configured);
    if (source.origin !== configured.origin || source.search || source.hash || source.username || source.password ||
        !(url.startsWith("/") && !url.startsWith("//") || /^https?:\/\//i.test(url))) invalidResult();
    if (taskId && /^[A-Za-z0-9_-]{1,128}$/.test(taskId)) {
        const path = "/jobs/" + taskId + "/result";
        const exact = new URL(museRouterUrl(base, path));
        if (source.pathname === exact.pathname || source.pathname === "/v1" + path) {
            return { url: exact.href, authenticated: true };
        }
    }
    // Prior Router responses can explicitly reference a public artifact. Only use it for old
    // intents; never retry a protected endpoint as public on network/auth/expiry failures.
    if (!requireAuth && source.pathname === "/v1/media/" + proof.artifact_id) {
        return { url: source.href, authenticated: false };
    }
    return invalidResult();
}

export function museV2ArtifactUrl(url: string | undefined, base: string, proof: MuseArtifact) {
    return museV2Download(url, base, proof).url;
}

export async function readMuseV2Artifact(url: string, proof: MuseArtifact, signal?: AbortSignal, download = fetch, apiKey?: string) {
    const timeout = AbortSignal.timeout(120_000);
    const response = await download(url, {
        signal: signal ? AbortSignal.any([signal, timeout]) : timeout,
        redirect: "error", credentials: "omit", cache: "no-store",
        ...(apiKey ? { headers: { Authorization: "Bearer " + apiKey } } : {}),
    });
    if (!response.body) invalidResult();
    const reader = response.body.getReader();
    const bytes = new Uint8Array(proof.size);
    let used = 0;
    try {
        const length = response.headers.get("Content-Length");
        if (response.status !== 200 || response.redirected || (length !== null && Number(length) !== proof.size) ||
            response.headers.get("Content-Type")?.split(";")[0].trim().toLowerCase() !== proof.mime) invalidResult();
        const claimedHash = response.headers.get("X-Muse-SHA256");
        const claimedState = response.headers.get("X-Muse-Artifact-State");
        if ((claimedHash !== null && claimedHash !== proof.sha256) || (claimedState !== null && claimedState !== "verified")) invalidResult();
        for (;;) {
            const chunk = await reader.read();
            if (chunk.done) break;
            if (used + chunk.value.length > proof.size) invalidResult();
            bytes.set(chunk.value, used);
            used += chunk.value.length;
        }
    } finally {
        await reader.cancel().catch(() => undefined);
    }
    if (used !== proof.size || await sha256(bytes.buffer) !== proof.sha256) invalidResult();
    return new Blob([bytes], { type: proof.mime });
}

const digest = (fields: unknown[]) => sha256(new TextEncoder().encode(JSON.stringify(fields)).buffer);
type Poll = <T, R>(request: () => Promise<T>, extract: (value: T) => R | null | undefined | false) => Promise<R>;
const webKey = (intent: MuseWebIntent) => ({ headers: { "Idempotency-Key": "studio-web-" + intent.id } });
const validId = (value?: string): value is string => typeof value === "string" && /^[A-Za-z0-9_-]{1,128}$/.test(value);

export async function runBrowserMuseV2(args: ScriptArgs, host: ScriptHost, http: PluginHttp, poll: Poll) {
    const { model, groupId, apiKey, baseUrl } = args.config;
    const journal = host.museJournal;
    const video = model === "muse-video-2.0";
    const endpoint = video ? "/videos" : "/images/generations";
    const hold = () => new ModelExecutionError(video ? "MODEL_TASK_PAUSED" : "MODEL_IMAGE_TASK_PAUSED",
        "Chưa xác minh tác vụ V2. Giữ mã gốc; yêu cầu giống hệt chỉ đối soát, không tự gửi lại.");
    if (!journal) throw new ModelExecutionError("MODEL_FAILED", "Không có kho lưu mã tác vụ V2. Chưa gửi lệnh.");
    const scope = await digest([model, groupId, baseUrl, apiKey]);
    let intent: MuseWebIntent;
    if (args.taskId) {
        const prior = await journal.read(args.taskId);
        if (!video || !prior || prior.id !== args.taskId || prior.scope !== scope || prior.model !== model) throw hold();
        intent = prior;
    } else {
        const plan = museV2Plan(model, args, args.options);
        const inputs = await loadMuseV2Inputs(plan, host, false);
        const receipts = inputs.map(({ receipt }) => receipt);
        const id = crypto.randomUUID();
        const hash = await digest([model, args.prompt ?? "", plan.size, plan.seconds, receipts]);
        args.signal?.throwIfAborted();
        // Claim before POST. A second tab or lost response must reconcile the original scope/ID.
        if (host.museLookupOnly && !host.museSlot) throw hold();
        const candidate: MuseWebIntent = { id, scope, digest: hash, model, references: receipts, size: plan.size,
            seconds: plan.seconds, slot: host.museSlot };
        let saved = await journal.claim(candidate, false);
        let fields: Fields | undefined;
        if (!saved) {
            if (host.museLookupOnly) throw hold();
            try {
                const policy = museV2Contract(await http.get("/models"), model);
                if (!policy.preflight && plan.references.some(ref => ref.name)) {
                    throw new ModelExecutionError("MODEL_FAILED", "Router cũ chưa xác minh tên @ của tham chiếu V2. Chưa gửi lệnh.");
                }
                candidate.authenticatedResult = policy.authenticatedResult;
                const upload = policy.uploadedFiles ? museFileReuse(scope, {
                    get: async file => {
                        try { return await http.get("/files/" + file); }
                        catch (err) { if (err instanceof MuseRouterHttpError && err.status === 404) return undefined; throw err; }
                    },
                    upload: form => http.post("/files", form),
                }) : undefined;
                ({ fields } = await museV2Wire(plan, args.prompt ?? "", host, inputs, upload));
                if (policy.preflight) assertMuseV2Preflight(await http.post("/media/preflight", fields), model,
                    { size: plan.size, seconds: plan.seconds, inputs });
            } catch (error) {
                args.signal?.throwIfAborted();
                throw error instanceof ModelExecutionError ? error : museApiStatus(error instanceof MuseRouterHttpError ? error.status : 0);
            }
            args.signal?.throwIfAborted();
            saved = await journal.claim(candidate, true);
        }
        if (!saved) throw hold();
        if (saved.scope !== scope || saved.model !== model || saved.digest !== hash) throw hold();
        intent = saved;
        if (saved.id === id) {
            if (host.museLookupOnly || !fields) throw hold();
            args.signal?.throwIfAborted();
            const reply = await http.post(endpoint, fields, webKey(saved)).catch(() => undefined) as V2Response | undefined;
            if (validId(reply?.id)) {
                intent = { ...saved, upstreamId: reply.id };
                await journal.save(intent);
            }
        }
        if (video) return { id: intent.id };
    }

    const lookup = async () => {
        const state = await http.get(endpoint + "/by-key/current", webKey(intent)) as V2Response;
        if (!validId(state?.id) || state.object !== (video ? "video" : "image.task") || state.requested_model !== model ||
            (intent.upstreamId && state.id !== intent.upstreamId)) throw hold();
        if (!intent.upstreamId) {
            intent = { ...intent, upstreamId: state.id };
            await journal.save(intent);
        }
        if (state.status === "queued" || state.status === "running") return undefined;
        if (state.status !== "succeeded") throw hold();
        return state;
    };
    try {
        const state = video ? await lookup() : await poll(lookup, item => item);
        if (!state) return { status: "pending" };
        const proof = checkMuseV2Result(state, model, intent);
        if (!video && state.result?.data?.length !== 1) invalidResult();
        const source = video ? state.result?.url : state.result?.data?.[0]?.url;
        const download = museV2Download(source, baseUrl, proof, state.id, intent.authenticatedResult);
        const blob = await readMuseV2Artifact(host.mapUrl(download.url), proof, args.signal, fetch, download.authenticated ? apiKey : undefined);
        const output = video ? { status: "completed", result: { blob } } : [await host.toDataUrl(blob)];
        await journal.save({ ...intent, finished: true });
        return output;
    } catch {
        args.signal?.throwIfAborted();
        throw hold();
    }
}
