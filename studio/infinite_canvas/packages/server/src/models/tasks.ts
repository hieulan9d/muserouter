import { museV2WaitMs } from "@infinite-canvas/shared/muse-v2";
import { createHash, randomUUID } from "node:crypto";
import { setTimeout as delay } from "node:timers/promises";
import { ModelExecutionError, type LocalModelRequest, type ModelTaskTarget, type ModelTask,type ModelTaskRecovery,type ModelErrorCode } from "@infinite-canvas/shared/model-http";
import type { ModelCallUpstream } from "@infinite-canvas/shared/model-calls";
import type { FsStorage } from "../storage/fs-storage.js";
import { logger } from "../utils/logger.js";
import { toModelError } from "@infinite-canvas/model-runtime/execute";
import { executeModel, refreshBuiltinCall, type RemoteVideo } from "./execute.js";

import {NativeRecoveryError,type NativeMediaIntent} from "./native-muse-image.js";

type TaskRecord = { snapshot: ModelTask; fingerprint: string; remote?: RemoteVideo; image?:NativeMediaIntent;nativeVideo?:NativeMediaIntent;recoveryChecks?:number;stopRecovery?:boolean };
type Worker = { controller: AbortController; started: Promise<void>; done: Promise<void> };

/** 页面展示用的错误码与模型服务说明。 */
export function modelErrorInfo(error: unknown): { code: ModelErrorCode; message?: string } {
    const mapped = toModelError(error);
    const { code, detail } = mapped instanceof ModelExecutionError ? mapped : new ModelExecutionError("MODEL_FAILED");
    logger.warn("Model execution failed", { name: error instanceof Error ? error.name : "Error", code });
    return { code, message: detail };
}

export class ModelTasks {
    private workers = new Map<string, Worker>();
    private opening = new Map<string, Promise<ModelTask>>();
    private closing = false;
    // All native entry points share this worker. Rebuild only unfinished V2 claims on restart.
    private readonly v2InFlight = new Map<string, string>();
    private writeFailures = new Set<string>();
    private observers = new Map<string, Set<() => void>>();
    private recoveryTimers = new Map<string,ReturnType<typeof setTimeout>>();
    readonly ready: Promise<void>;

    constructor(private storage: FsStorage, private recoveryDelayMs=15_000) {
        this.ready = this.restore();
    }

    private async restore() {
        for (const row of await this.storage.list("task")) {
            const record = row.value as TaskRecord;
            if (record.remote?.call) {
                const fresh = refreshBuiltinCall(record.remote.call);
                if (fresh !== record.remote.call) {
                    record.remote = { ...record.remote, call: fresh };
                    await this.storage.save("task", row.key, record, "models");
                }
            }
            const { status, code } = record.snapshot;
            const digest = (record.nativeVideo ?? record.image)?.v2?.inputDigest;
            if (digest && (status === "running" || status === "paused")) this.v2InFlight.set(digest, row.key);
            if (record.remote && !record.remote.channelFingerprint && (status === "running" || status === "paused")) {
                if (status !== "paused" || code !== "MODEL_LOCAL_VIDEO_CONNECTION_UNVERIFIED") await this.storage.save("task", row.key, { ...record, snapshot: { ...record.snapshot, status: "paused", code: "MODEL_LOCAL_VIDEO_CONNECTION_UNVERIFIED", updatedAt: Date.now(), revision: randomUUID() } }, "models");
                continue;
            }
            if (record.snapshot.status === "paused") this.scheduleRecovery(record);
            if (record.snapshot.status !== "running") continue;
            if (record.remote || record.image || record.nativeVideo) this.launch(record);
            else await this.storage.save("task", row.key, { ...record, snapshot: { ...record.snapshot, status: "interrupted", code: "MODEL_TASK_INTERRUPTED", updatedAt: Date.now(), revision: randomUUID() } }, "models");
        }
    }

    async submit(taskId: string, request: LocalModelRequest, target?: ModelTaskTarget): Promise<ModelTask> {
        await this.ready;
        if (this.closing) throw new ModelExecutionError("MODEL_UNAVAILABLE");
        if (request.action === "video-query") throw new ModelExecutionError("MODEL_CONFIG_MISSING");
        const fingerprint = createHash("sha256").update(JSON.stringify([request, target])).digest("hex");
        const opening = this.opening.get(taskId);
        if (opening) await opening;
        const action = request.action;
        const create = async () => {
            const existing = await this.storage.read<TaskRecord>("task", taskId);
            if (existing?.value) {
                if (existing.value.fingerprint !== fingerprint) throw new ModelExecutionError("MODEL_TASK_CONFLICT");
                return existing.value.snapshot;
            }
            const createdAt = Date.now();
            const snapshot: ModelTask = { taskId, action, status: "running", model: request.call.model, target, createdAt, updatedAt: createdAt, revision: randomUUID() };
            const record: TaskRecord = { snapshot, fingerprint };
            await this.storage.save("task", taskId, record, "models");
            this.launch(record, request);
            return snapshot;
        };
        const pending = create();
        this.opening.set(taskId, pending);
        try { return await pending; } finally { if (this.opening.get(taskId) === pending) this.opening.delete(taskId); }
    }

    private unscheduleRecovery(taskId:string) {
        const timer=this.recoveryTimers.get(taskId);
        if(timer) clearTimeout(timer);
        this.recoveryTimers.delete(taskId);
    }

    private scheduleRecovery(record:TaskRecord) {
        const {taskId,status,recovery}=record.snapshot;
        const checks=record.recoveryChecks??0;
        if(this.closing || this.recoveryTimers.has(taskId) || status!=="paused" ||
            (!record.image && !record.nativeVideo) || record.stopRecovery || checks>=8 ||
            !["paused_unknown","reconciling",...((record.nativeVideo ?? record.image)?.v2 ? ["queued","running"] : [])].includes(recovery?.phase??"") ||
            recovery?.category==="account" || recovery?.category==="content") return;
        const wait=Math.max(recovery?.delayMs??0,Math.min(60_000,this.recoveryDelayMs*2**Math.min(checks,3)));
        const timer=setTimeout(()=>{
            this.recoveryTimers.delete(taskId);
            void (async()=>{
                if(this.closing || this.workers.has(taskId)) return;
                const current=await this.storage.read<TaskRecord>("task",taskId);
                if(this.closing || this.workers.has(taskId) || !current?.value ||
                    current.value.snapshot.revision!==record.snapshot.revision || current.value.stopRecovery) return;
                this.launch(current.value,undefined,true); // exactly one scoped GET pass; never a retry POST
            })().catch(()=>logger.warn("Studio read-only recovery could not be scheduled",{taskId}));
        },wait);
        timer.unref();
        this.recoveryTimers.set(taskId,timer);
    }

    private launch(record: TaskRecord, request?: LocalModelRequest, reconcileOnly=false) {
        const { taskId } = record.snapshot;
        const active = this.workers.get(taskId);
        if (active || this.closing) return active?.started;
        this.unscheduleRecovery(taskId);
        const controller = new AbortController();
        const { signal } = controller;
        const save = async (patch: Partial<ModelTask>) => {
            const snapshot = { ...record.snapshot, ...patch, updatedAt: Date.now(), revision: randomUUID() };
            await this.storage.save("task", taskId, { ...record, snapshot }, "models");
            record.snapshot = snapshot;
            const digest = (record.nativeVideo ?? record.image)?.v2?.inputDigest;
            if (digest && this.v2InFlight.get(digest) === taskId && (snapshot.status === "completed" ||
                (snapshot.status === "failed" && snapshot.recovery?.acceptance !== "unknown"))) this.v2InFlight.delete(digest);
            for (const wake of this.observers.get(taskId) ?? []) wake();
        };
        const started = request || reconcileOnly ? Promise.resolve() : save({ status: "running", code: undefined, message: undefined });
        const run = async () => {
            let pendingWrite = Promise.resolve();
            let latestText = record.snapshot.text;
            // 只保存提交阶段的请求；后续查询按固定间隔重复，不写入任务记录。
            const upstream: ModelCallUpstream[] = [];
            const onText = (text: string) => {
                latestText = text;
                pendingWrite = pendingWrite.then(async () => {
                    if (latestText !== record.snapshot.text) await save({ text: latestText });
                });
                void pendingWrite.catch(() => {});
            };
            const activeNative=()=>record.nativeVideo??record.image;
            const pausedNative=()=>record.nativeVideo?"MODEL_TASK_PAUSED" as const:"MODEL_IMAGE_TASK_PAUSED" as const;
            const observeRecovery=async (recovery:ModelTaskRecovery)=>{
                if(JSON.stringify(record.snapshot.recovery)!==JSON.stringify(recovery)) await save({recovery});
            };
            const persistNativeIntent = async (intent:NativeMediaIntent) => {
                const digest = intent.v2?.inputDigest;
                if (digest) {
                    const owner = this.v2InFlight.get(digest);
                    if (owner && owner !== taskId) {
                        throw new ModelExecutionError("MODEL_TASK_CONFLICT", "Đầu vào V2 này còn một tác vụ đang chạy hoặc chưa đối soát. Mở lại tác vụ gốc, chưa gửi lệnh mới.");
                    }
                    this.v2InFlight.set(digest, taskId);
                }
                if(intent.kind==="video") record.nativeVideo=intent;
                else record.image=intent;
                await save({recovery: intent.upstreamId
                    ? {phase:"reconciling",acceptance:"confirmed",hasRouterReceipt:true}
                    : {phase:"submitting",acceptance:"unknown"}});
            };
            try {
                await started;
                if(reconcileOnly) {
                    record.recoveryChecks=(record.recoveryChecks??0)+1;
                    await save({});
                }
                if (request) {
                    const result = await executeModel(this.storage, request, signal, onText, { taskId, persistNativeIntent, observeRecovery, onUpstream: (entry) => upstream.push(entry) });
                    await pendingWrite;
                    if (typeof result === "object" && "submittedNativeMedia" in result) {
                        await save({upstream});
                    } else if (typeof result === "object" && "upstreamId" in result) {
                        record.remote = result;
                        await save({ upstream });
                    } else {
                        if (typeof result === "object" && "pending" in result) throw new ModelExecutionError("MODEL_RESULT_MISSING");
                        await save({ status: "completed", result, upstream });
                        return;
                    }
                }
                if (activeNative()) {
                    const seconds = record.nativeVideo?.v2?.seconds;
                    const waitMs = seconds ? museV2WaitMs(seconds) : record.nativeVideo ? 600_000 : 300_000;
                    const deadline = Date.now() + waitMs;
                    const limit = reconcileOnly ? 1 : Math.ceil(waitMs / 2500);
                    for (let attempt=0;attempt<limit && Date.now()<deadline;attempt++) {
                        signal.throwIfAborted();
                        const nativeIntent=activeNative()!;
                        try {
                            const result=await executeModel(this.storage,{action:nativeIntent.kind??"image",call:nativeIntent.call},signal,onText,
                                {taskId,nativeIntent,persistNativeIntent,observeRecovery});
                            if (Array.isArray(result) || typeof result==="object" && "collection" in result) {
                                await save({status:"completed",result});return;
                            }
                        } catch(error) {
                            if(!(error instanceof NativeRecoveryError) || error.code!==pausedNative() ||
                                error.recovery.phase!=="paused_unknown" || !activeNative()?.upstreamId) throw error;
                            // A proven receipt remains readable by key; a temporary 404 is not authority to send.
                            await observeRecovery(error.recovery);
                        }
                        if (!reconcileOnly && Date.now()<deadline) await delay(Math.max(2500,record.snapshot.recovery?.delayMs??0),undefined,{signal});
                    }
                    await save({status:"paused",code:pausedNative()});
                    return;
                }
                const remote = { ...record.remote!, call: refreshBuiltinCall(record.remote!.call) };
                record.remote = remote;
                for (let attempt = 0; attempt < 120; attempt++) {
                    signal.throwIfAborted();
                    const result = await executeModel(this.storage, { action: "video-query", call: remote.call }, signal, onText, { taskId, remote });
                    if (typeof result === "object" && "collection" in result) {
                        await save({ status: "completed", result });
                        return;
                    }
                    if (attempt < 119) await delay(2500, undefined, { signal });
                }
                await save({ status: "paused", code: "MODEL_TASK_PAUSED" });
            } catch (error) {
                await pendingWrite.catch(() => {});
                if (signal.aborted) {
                    if (this.closing && (record.remote || activeNative())) return;
                    if (activeNative()) {
                        record.stopRecovery=true;
                        await save({status:"paused",code:pausedNative(),
                            message:"Studio dừng chờ. Router có thể vẫn đang xử lý tác vụ cũ; hãy kiểm tra lại tác vụ này."});
                        return;
                    }
                    await save(this.closing ? { status: "interrupted", code: "MODEL_TASK_INTERRUPTED" } : { status: "cancelled", code: "MODEL_TASK_CANCELLED" });
                } else {
                    const { code, message } = modelErrorInfo(error);
                    if (activeNative()) {
                        const recovery=error instanceof NativeRecoveryError?error.recovery:
                            code==="MODEL_IMAGE_CONNECTION_CHANGED"||code==="MODEL_VIDEO_CONNECTION_CHANGED"
                                ? {phase:"paused_unknown" as const,category:"account" as const,acceptance:"unknown" as const,hasRouterReceipt:!!activeNative()?.upstreamId}
                                : record.snapshot.recovery;
                        const terminal=code==="MODEL_IMAGE_TASK_FAILED" || code==="MODEL_TASK_FAILED";
                        const scopedCode=terminal || code==="MODEL_IMAGE_CONNECTION_CHANGED" || code==="MODEL_VIDEO_CONNECTION_CHANGED"
                            ? code:pausedNative();
                        await save({status:terminal?"failed":"paused",code:scopedCode,message,recovery,...(upstream.length?{upstream}:{})});
                        return;
                    }
                    const pauseCode = code === "MODEL_VIDEO_CONNECTION_CHANGED" || code === "MODEL_LOCAL_VIDEO_CONNECTION_UNVERIFIED" ? code : "MODEL_TASK_PAUSED";
                    await save(record.remote && code !== "MODEL_TASK_FAILED" ? { status: "paused", code: pauseCode, message: undefined } : { status: "failed", code, message, ...(request && { upstream }) });
                }
            }
        };
        const done = run().catch((error) => {
            this.writeFailures.add(taskId);
            for (const wake of this.observers.get(taskId) ?? []) wake();
            logger.error("Task could not be saved", { taskId, error });
        }).finally(() => {
            this.workers.delete(taskId);
            this.scheduleRecovery(record);
        });
        this.workers.set(taskId, { controller, started, done });
        return started;
    }

    async read(taskId: string, after: string | undefined, signal: AbortSignal): Promise<ModelTask> {
        await this.ready;
        // 先订阅再读，终态即使恰好写在两者之间也不会漏掉。
        let wake!: () => void;
        const changed = new Promise<void>((resolve) => { wake = resolve; });
        const observers = this.observers.get(taskId) ?? new Set();
        this.observers.set(taskId, observers);
        observers.add(wake);
        signal.addEventListener("abort", wake, { once: true });
        try {
            signal.throwIfAborted();
            const row = await this.storage.read<TaskRecord>("task", taskId);
            if (!row?.value) throw new ModelExecutionError("MODEL_TASK_MISSING");
            if (this.writeFailures.has(taskId)) throw new ModelExecutionError("MODEL_UNAVAILABLE");
            const task = row.value.snapshot;
            if (task.status !== "running" || task.revision !== after) return task;
            await changed;
            signal.throwIfAborted();
            if (this.writeFailures.has(taskId)) throw new ModelExecutionError("MODEL_UNAVAILABLE");
            return (await this.storage.read<TaskRecord>("task", taskId))!.value!.snapshot;
        } finally {
            observers.delete(wake);
            if (!observers.size) this.observers.delete(taskId);
            signal.removeEventListener("abort", wake);
        }
    }

    async resume(taskId: string) {
        await this.ready;
        const row = await this.storage.read<TaskRecord>("task", taskId);
        if (!row?.value) throw new ModelExecutionError("MODEL_TASK_MISSING");
        if (row.value.snapshot.status === "paused" && (row.value.remote?.channelFingerprint || row.value.image?.channelFingerprint || row.value.nativeVideo?.channelFingerprint)) {
            await this.workers.get(taskId)?.done;
            const latest = await this.storage.read<TaskRecord>("task", taskId);
            if (latest?.value?.snapshot.status === "paused") {
                latest.value.stopRecovery=false;
                latest.value.recoveryChecks=0;
                await this.launch(latest.value);
            }
        }
    }

    async cancel(taskId: string) {
        await this.ready;
        await this.opening.get(taskId);
        this.unscheduleRecovery(taskId);
        const worker = this.workers.get(taskId);
        worker?.controller.abort();
        await worker?.done;
        if(!worker) {
            const current=await this.storage.read<TaskRecord>("task",taskId);
            if (current?.value && (current.value.image || current.value.nativeVideo) && current.value.snapshot.status==="paused")
                await this.storage.save("task",taskId,{...current.value,stopRecovery:true},"models");
        }
    }

    async close() {
        this.closing = true;
        for(const taskId of this.recoveryTimers.keys()) this.unscheduleRecovery(taskId);
        await this.ready;
        await Promise.allSettled(this.opening.values());
        for (const worker of this.workers.values()) worker.controller.abort();
        await Promise.allSettled([...this.workers.values()].map((worker) => worker.done));
    }
}
