import http from "node:http";
import https from "node:https";
import type {IncomingHttpHeaders} from "node:http";

const MAX_BODY = 8 * 1024 * 1024;

type Reply = {status:number; headers:IncomingHttpHeaders; data:Buffer};

class CompletionSse {
    private pending = "";
    private data: string[] = [];
    private done = false;
    private stopped = false;
    private output: string[] = [];
    private decoder = new TextDecoder("utf-8", {fatal:true});

    add(chunk: Buffer) {
        this.pending += this.decoder.decode(chunk,{stream:true});
        while (true) {
            const i = this.pending.indexOf("\n");
            if (i < 0) return;
            const line = this.pending.slice(0,i).replace(/\r$/u,"");
            this.pending = this.pending.slice(i+1);
            if (!line) this.dispatch();
            else if (line.startsWith("data:")) this.data.push(line.slice(5).replace(/^ /u,""));
        }
    }

    private dispatch() {
        if (!this.data.length) return;
        const event = this.data.join("\n");
        this.data = [];
        if (this.done) throw Error("Muse Router sent data after [DONE].");
        if (event === "[DONE]") { this.done = true; return; }
        const payload = JSON.parse(event);
        if (payload?.error) {
            const code = payload.error.code;
            throw Error("Muse Router báo lỗi trong luồng chat" +
                (typeof code === "string" && /^[a-zA-Z0-9_.-]{1,80}$/u.test(code) ? " ("+code+")." : "."));
        }
        if (!Array.isArray(payload?.choices)) throw Error("Invalid Muse chat SSE event.");
        for (const choice of payload.choices) {
            if (choice?.index !== 0) continue;
            if (choice.finish_reason != null && choice.finish_reason !== "stop") {
                throw Error("Muse chat did not complete a text answer.");
            }
            if (this.stopped && (choice.delta?.content || choice.finish_reason != null)) {
                throw Error("Muse chat continued after its terminal response.");
            }
            if (typeof choice.delta?.content === "string") this.output.push(choice.delta.content);
            if (choice.finish_reason === "stop") this.stopped = true;
        }
    }

    finish() {
        this.decoder.decode();
        if (!this.done || !this.stopped || this.pending.trim() || this.data.length) {
            throw Error("Muse chat stream ended before the full answer; no automatic resend.");
        }
        const content = this.output.join("");
        if (!content.trim()) throw Error("Muse chat returned an empty answer.");
        return Buffer.from(JSON.stringify({choices:[{message:{role:"assistant",content},finish_reason:"stop"}]}));
    }
}

/** Send one text request. Network failure, partial output or invalid SSE never triggers another POST. */
export async function requestSwarmChat(method:"POST",url:string,headers:Record<string,string>,
    body:string,signal:AbortSignal,timeoutMs=660_000,useMuseSse=false):Promise<Reply> {
    signal.throwIfAborted();
    const endpoint = new URL(url);
    const transport = endpoint.protocol === "https:" ? https : http;
    const requestHeaders = {...headers};
    if (useMuseSse) {
        requestHeaders["X-Muse-SSE-Keepalive"] = "1";
        requestHeaders.Accept = "text/event-stream";
        body = JSON.stringify({...JSON.parse(body),stream:true});
    }
    requestHeaders["content-length"] = String(Buffer.byteLength(body));
    return await new Promise((resolve,reject) => {
        const req = transport.request(endpoint,{method,headers:requestHeaders,signal},res => {
            const status = res.statusCode ?? 500;
            const stream = status < 400 && /^text\/event-stream(?:;|$)/iu.test(res.headers["content-type"] ?? "")
                ? new CompletionSse() : undefined;
            const chunks:Buffer[] = [];
            let bytes=0;
            res.on("error",reject);
            res.on("aborted",()=>reject(Error("Muse chat connection ended early; no automatic resend.")));
            res.on("data",(chunk:Buffer)=>{
                try {
                    bytes+=chunk.length;
                    if (bytes > MAX_BODY) throw Error("Muse chat response exceeds the size limit.");
                    if (stream) stream.add(chunk); else chunks.push(chunk);
                } catch (error) { reject(error); req.destroy(); }
            });
            res.once("end",()=>{
                try {
                    const data=stream ? stream.finish() : Buffer.concat(chunks);
                    if (useMuseSse && status < 400 && !stream) {
                        // The Router-compatible fallback is a full OpenAI JSON envelope,
                        // not an HTML page, malformed JSON or partial answer.
                        const reply=JSON.parse(new TextDecoder("utf-8",{fatal:true}).decode(data));
                        const answer=reply?.choices?.[0]?.message?.content;
                        const finish=reply?.choices?.[0]?.finish_reason;
                        if (reply?.error || (typeof answer!=="string" && !Array.isArray(answer)) ||
                            (finish != null && finish!=="stop")) {
                            throw Error("Muse chat returned an incomplete JSON answer; no automatic resend.");
                        }
                    }
                    resolve({status,headers:res.headers,data});
                } catch(error) { reject(error); }
            });
        });
        const deadline = setTimeout(()=>req.destroy(Error("Muse chat deadline exceeded; no automatic resend.")),timeoutMs);
        req.once("error",reject);
        req.once("close",()=>clearTimeout(deadline));
        req.end(body);
    });
}

/** A stock Auto run must not spend on an incomplete or duplicate-ID blueprint. */
export function plannedSceneIssue(value:unknown,count:number):string | undefined {
    if (!value || typeof value!=="object" || Array.isArray(value))
        return "Phản hồi kịch bản không đọc được thành một đối tượng JSON.";
    const {shots,scenes}=value as {shots?:unknown;scenes?:unknown};
    const rows=Array.isArray(shots)?shots:scenes;
    if (!Array.isArray(rows)) return "Kịch bản thiếu mảng shots.";
    if (rows.length!==count) return `Kịch bản có ${rows.length} cảnh, cần ${count} cảnh.`;
    const ids=new Map<string,number>();
    for (const [i,row] of rows.entries()) {
        const id=row?.id;
        if (typeof id!=="string" || !/^[a-zA-Z0-9_-]+$/u.test(id))
            return `Cảnh thứ ${i+1} thiếu mã id hợp lệ.`;
        const previous=ids.get(id.toUpperCase());
        if(previous) return `Cảnh thứ ${i+1} trùng mã ${id} với cảnh thứ ${previous}.`;
        ids.set(id.toUpperCase(),i+1);
    }
}

export function validPlannedSceneCount(value:unknown,count:number):boolean {
    return plannedSceneIssue(value,count)===undefined;
}

/** Accept explicit upstream aliases only. Never invent an ID or re-number a shot. */
export function parsePlannedShots(value:unknown):unknown {
    if(!value || typeof value!=="object" || Array.isArray(value)) return value;
    const bp=value as Record<string,unknown>;
    const rows=Array.isArray(bp.shots)?bp.shots:bp.scenes;
    if(!Array.isArray(rows)) return value;
    const shots=rows.map(row=>{
        if(!row || typeof row!=="object" || Array.isArray(row)) return row;
        const aliases=[row.shot_id,row.scene_id].filter(x=>typeof x==="string");
        const id=row.id ?? (new Set(aliases).size===1 ? aliases[0] : undefined);
        return typeof id==="string" ? {...row,id:id.trim()} : row;
    });
    return {...bp,shots,...(!Array.isArray(bp.shots)?{scenes:shots}:{})};
}
