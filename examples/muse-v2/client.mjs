#!/usr/bin/env node
// Standalone Node.js (22+) client; run from any directory. Never auto-resubmit.
import { createHash, createHmac, randomUUID } from "node:crypto";
import { open, link, unlink } from "node:fs/promises";
import { resolve, dirname } from "node:path";
import { pathToFileURL } from "node:url";
import { request as httpRequest } from "node:http";
import { request as httpsRequest } from "node:https";
import { parseArgs } from "node:util";

const MODELS = new Map([["muse-image-2.0", "/images/generations"], ["muse-video-2.0", "/videos"]]);
const MIB = 1024 * 1024;
const JOB = /^task_[A-Za-z0-9_-]{1,80}$/;
const SHA = /^[0-9a-f]{64}$/;
class Failure extends Error {}

export class Client {
  constructor() {
    const raw = process.env.MUSE_ROUTER_BASE_URL ?? "http://127.0.0.1:18610/v1";
    const u = new URL(raw);
    if ((u.protocol !== "https:" && !(u.protocol === "http:" && ["localhost","127.0.0.1","[::1]"].includes(u.hostname))) ||
        /[\s\\?#]/.test(raw) || u.username || u.password || !/^(?:\/[A-Za-z0-9_~-]+)*\/v1$/.test(u.pathname))
      throw new Failure("Use HTTPS ending /v1, or HTTP on loopback only.");
    this.base = u.origin + u.pathname;
    this.key = process.env.MUSE_ROUTER_API_KEY ?? "";
    if (!/^[\x21-\x7e]{1,256}$/.test(this.key)) throw new Failure("Set MUSE_ROUTER_API_KEY (no spaces).");
    this.scope = createHmac("sha256", this.key).update(this.base).digest("hex");
  }

  async call(route, data, idem, binary = false) {
    const headers = {"Authorization": "Bearer " + this.key, "Cache-Control": "no-store"};
    if (idem) headers["Idempotency-Key"] = idem;
    if (data != null) headers["Content-Type"] = "application/json";
    const url = new URL(this.base + route);
    const transport = url.protocol === "https:" ? httpsRequest : httpRequest;
    if (data != null) headers["Content-Length"] = Buffer.byteLength(data);
    let message;
    try {
      message = await new Promise((ok, reject) => {
        // Raw node:http does not follow redirects, consult a cookie jar or retry POST.
        const q = transport(url, {headers, method:data != null ? "POST" : "GET",
          agent:false, signal:AbortSignal.timeout(35000)}, ok);
        q.on("error", reject);
        q.end(data ?? undefined);
      });
    } catch {
      throw new Failure("No confirmed reply from Router.");
    }
    const res = {status:message.statusCode, ok:message.statusCode >= 200 && message.statusCode < 300,
      body:message, headers:{get:key=>message.headers[key.toLowerCase()]}};
    if (binary && res.ok) return res;
    const chunks = [];
    let bytes = 0;
    for await (const part of res.body ?? []) {
      bytes += part.length;
      if (bytes > 2 * MIB) {
        if (!res.ok) throw new Failure("HTTP " + res.status + ": request_failed");
        throw new Failure("Metadata response too large.");
      }
      chunks.push(part);
    }
    let json;
    try { json = JSON.parse(Buffer.concat(chunks).toString("utf8")); } catch {}
    if (!res.ok) {
      const code = json?.error?.code;
      throw new Failure("HTTP " + res.status + ": " + (/^[a-z0-9_]{1,80}$/.test(code ?? "") ? code : "request_failed"));
    }
    if (!json || typeof json !== "object") throw new Failure("Invalid Router metadata.");
    return json;
  }
}

async function readBounded(path, limit) {
  const file = await open(path, "r");
  try {
    if ((await file.stat()).size > limit) throw new Failure("Local file exceeds size limit.");
    const chunks = [];
    let size = 0;
    for await (const part of file.createReadStream({autoClose:false})) {
      size += part.length;
      if (size > limit) throw new Failure("Local file exceeded size limit during read.");
      chunks.push(part);
    }
    return Buffer.concat(chunks);
  } finally { await file.close(); }
}

async function remember(path, record) {
  const lock = await open(path, "wx", 0o600);
  try { await lock.writeFile(JSON.stringify(record) + "\n"); await lock.sync(); }
  finally { await lock.close(); }
}

function videoDurationRecord(input, pre) {
  // Pin Router's decision. The client neither parses prompt nor injects a default.
  const explicit = [input.duration, input.seconds].filter(value => value !== null && value !== undefined);
  if (explicit.some(n => !Number.isInteger(n) || n < 4 || n > 30) || new Set(explicit).size > 1)
    throw new Failure("Pass one integral V2 duration, or omit both fields.");
  const source = pre.duration_source, requested = pre.requested_duration;
  if (source === undefined) {
    if (!explicit.length || !Number.isInteger(pre.duration) || pre.duration !== explicit[0])
      throw new Failure("This Router cannot confirm prompt/automatic duration. No generation sent.");
    return {duration: explicit[0]};
  }
  if (!Object.hasOwn(pre, "requested_duration") || pre.duration !== requested ||
      !["prompt","api","both","auto"].includes(source) ||
      (source === "auto" ? requested !== null : !Number.isInteger(requested) || requested < 4 || requested > 30) ||
      (explicit.length ? requested !== explicit[0] || !["api","both"].includes(source) : !["auto","prompt"].includes(source)))
    throw new Failure("Router duration proof does not match this request. No generation sent.");
  return {duration: requested, duration_source: source};
}

function verifyTask(task, record) {
  if (!JOB.test(task?.id ?? "") || task.model !== record.model) throw new Failure("Router did not return the original task.");
  if (task.status === "succeeded") {
    if (task.verification !== record.verification || task.requested_model !== record.model || task.actual_model !== record.model)
      throw new Failure("Output model or evidence status does not match request.");
    if (record.model === "muse-video-2.0") {
      const result = task.result ?? {}, duration = result.duration, requested = record.duration, source = record.duration_source;
      if (!Number.isFinite(duration) || duration <= 0 ||
          (requested === null ? source !== "auto" : !Number.isInteger(requested) || requested < 4 ||
              requested > 30 || Math.abs(duration - requested) > 0.25))
        throw new Failure("Measured duration does not match request.");
      if (source !== undefined &&
          (!["prompt","api","both","auto"].includes(source) || (source === "auto") !== (requested === null) ||
            [task, result].some(row => row.duration_source !== source || row.requested_duration !== requested || row.actual_duration !== duration)))
        throw new Failure("Router result duration evidence differs from the preflight receipt.");
    }
  }
  return task;
}

async function download(client, task, file) {
  const {sha256, size} = task.output_check ?? {};
  if (!SHA.test(sha256 ?? "") || !Number.isSafeInteger(size) || size <= 0 || size > 256*MIB)
    throw new Failure("Missing or oversized output receipt.");
  const res = await client.call("/jobs/" + task.id + "/result", null, null, true);
  const mime = res.headers.get("Content-Type")?.split(";")[0];
  if (res.headers.get("X-Muse-SHA256") !== sha256 || res.headers.get("Content-Length") !== String(size) ||
      res.headers.get("X-Muse-Artifact-State") !== "verified") {
    res.body.destroy();
    throw new Failure("Download headers do not match output receipt.");
  }
  if (!["image/png","image/jpeg","image/webp","video/mp4","video/webm","video/quicktime"].includes(mime)) {
    res.body.destroy();
    throw new Failure("Unexpected output Content-Type.");
  }
  const temp = resolve(dirname(file), ".muse-" + randomUUID() + ".part"), digest = createHash("sha256");
  const tmp = await open(temp, "wx", 0o600);
  let bytes = 0;
  try {
    try {
      for await (const part of res.body) {
        bytes += part.length;
        if (bytes > size) throw new Failure("Output byte count mismatch.");
        digest.update(part);
        const chunk = Buffer.from(part.buffer,part.byteOffset,part.byteLength);
        let offset = 0;
        while (offset < chunk.length) {
          const {bytesWritten} = await tmp.write(chunk, offset, chunk.length-offset);
          if (!bytesWritten) throw new Failure("Could not write output.");
          offset += bytesWritten;
        }
      }
      if (bytes !== size || digest.digest("hex") !== sha256) throw new Failure("Output SHA-256 or size differs. Nothing exported.");
      await tmp.sync();
    } finally { await tmp.close(); }
    await link(temp, file); // exclusive, same-directory publication
  } finally { await unlink(temp); }
  return sha256;
}

async function poll(client, record, task, wait) {
  const route = MODELS.get(record.model);
  task ??= await client.call(route + "/by-key/current", null, record.key);
  verifyTask(task, record);
  const id = task.id, deadline = Date.now() + wait * 1000;
  while (["queued","running"].includes(task.status) && Date.now() < deadline) {
    const seconds = Number.isFinite(task.poll_after_seconds) ? Math.min(10, Math.max(1, task.poll_after_seconds)) : 1;
    await new Promise(r => setTimeout(r, seconds * 1000));
    task = verifyTask(await client.call(route + "/" + id), record);
    if (task.id !== id) throw new Failure("Polling returned another task.");
  }
  return task;
}

async function main() {
  const {values:opts} = parseArgs({options:{
    preflight:{type:"string"}, submit:{type:"string"}, resume:{type:"boolean"}, journal:{type:"string", default:".muse-operation.json"},
    out:{type:"string"}, wait:{type:"string", default:"150"}, "allow-mock":{type:"boolean"}, help:{type:"boolean"},
  }});
  if (opts.help) {
    console.log("Default: GET models only. --preflight request.json | --submit request.json | --resume\n" +
      "  --journal .muse-operation.json --out result.mp4 --wait 150 --allow-mock (MockDriver only)");
    return 0;
  }
  if ([opts.preflight,opts.submit,opts.resume].filter(Boolean).length > 1) throw new Failure("Choose one mode.");
  const client = new Client();
  if (!(opts.preflight || opts.submit || opts.resume)) {
    console.log(JSON.stringify(await client.call("/models")));
    return 0;
  }
  let record, task;
  if (opts.preflight || opts.submit) {
    const json = JSON.parse(await readBounded(opts.preflight ?? opts.submit, 140*MIB));
    if (!MODELS.has(json?.model)) throw new Failure("Use one explicit V2 model.");
    delete json.describe_only;
    if (json.model === "muse-image-2.0") Object.assign(json, {async:true, response_format:"url"});
    const body = JSON.stringify(json);
    const pre = await client.call("/media/preflight", body);
    console.log(JSON.stringify(Object.fromEntries(["model","available","verification","reason", "checked_at","limits","warnings","duration","requested_duration","duration_source"].map(k => [k,pre[k]]))));
    if (opts.preflight) return 0;
    const allowed = opts["allow-mock"] ? ["mock","verified"] : ["verified"];
    if (pre.model !== json.model || pre.available !== true || !allowed.includes(pre.verification))
      throw new Failure("Preflight did not authorize this exact request.");
    record = {scope:client.scope, model:json.model, key:"muse-"+randomUUID().replaceAll("-",""), verification:pre.verification};
    if (record.model === "muse-video-2.0") Object.assign(record, videoDurationRecord(json, pre));
    await remember(opts.journal, record);
    try { task = verifyTask(await client.call(MODELS.get(record.model), body, record.key), record); }
    catch { throw new Failure("Original operation recorded. Use --resume with the same journal/key; never resubmit after loss."); }
  } else {
    record = JSON.parse(await readBounded(opts.journal, 8192));
    if (!record || record.scope !== client.scope || !MODELS.has(record.model) || !["mock","verified"].includes(record.verification) ||
        !/^muse-[0-9a-f]{32}$/.test(record.key ?? ""))
      throw new Failure("Journal invalid, or Base URL/API key changed. Do not submit again.");
  }
  const wait = /^\d{1,4}$/.test(opts.wait) ? Math.min(600, Number(opts.wait)) : 150;
  task = await poll(client, record, task, wait);
  console.log(JSON.stringify(Object.fromEntries(["id","status","verification", "requested_model","actual_model","requested_duration","duration_source","actual_duration"].map(k => [k,task[k]]))));
  if (task.status !== "succeeded") {
    if (/^[a-z0-9_]{1,80}$/.test(task.error?.code ?? "")) console.error(task.error.code);
    console.error("Journal kept. Never create again solely because the outcome is unknown.");
    return 3;
  }
  if (opts.out) console.log("sha256=" + await download(client, task, opts.out));
  return 0;
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  main().then(code => { process.exitCode = code; }).catch(err => {
    console.error(err instanceof Failure ? err.message : "Local operation or network failed; keep any original journal.");
    process.exitCode = 2;
  });
}
