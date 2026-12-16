import {createHmac} from "node:crypto";

export type RouterWaitKind = "chat" | "image" | "video";
export interface RouterWait {
    version: 1;
    ticket: string;
    stepId: string;
    onlySingleStep: boolean;
    kind: RouterWaitKind;
    scope: string;
    pollAt: number;
    feedback: [string,string][];
    restored?: {decision:"approve"|"reject"; feedback?:string};
    shotPrompts?: Record<string,string>;
    repairShots?: string[];
    repairGuidance?: [string,string][];
    editOnlyRetry: boolean;
}

export function routerWaitScope(ticket:string, endpoint:string, apiKey:string):string {
    return createHmac("sha256",apiKey).update(JSON.stringify([ticket,endpoint])).digest("hex");
}

export function routerAvailability(status:number, body:unknown) {
    if(status===404||status===405) return {state:"legacy" as const,delayMs:30000};
    if(status===401||status===403) return {state:"unauthorized" as const,delayMs:30000};
    if (status !== 200 || typeof body !== "object" || !body) return {state:"transport_unready" as const,delayMs:30000};
    const value = body as {state?:unknown; reason?:unknown; retry_after_seconds?:unknown};
    const secs = typeof value.retry_after_seconds === "number" && Number.isFinite(value.retry_after_seconds)
        ? Math.max(10, Math.min(300, value.retry_after_seconds)) : 30;
    const delayMs=secs*1000;
    if(value.state==="ready")return {state:"ready" as const,delayMs};
    if(value.state==="unavailable" && value.reason==="account")return {state:"no_accounts" as const,delayMs};
    if(value.state==="unknown")return {state:"not_ready" as const,delayMs};
    return {state:"transport_unready" as const,delayMs};
}

export function canResumeRouterWait(wait:RouterWait,current:RouterWait|undefined,scope:string,state:string,now:number):boolean {
    return wait.version===1 && current?.ticket===wait.ticket && current.stepId===wait.stepId
        && wait.scope===scope && state==="ready" && wait.pollAt<=now;
}

/** A cancel during asynchronous disk persistence must run terminal cleanup. */
export async function persistRouterWait(persist:()=>Promise<void>,signal:AbortSignal):Promise<void>{
    await persist();
    signal.throwIfAborted();
}
