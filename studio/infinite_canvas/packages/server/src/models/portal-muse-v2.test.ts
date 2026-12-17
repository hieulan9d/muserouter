import test from "node:test";
import { strict as assert } from "node:assert";
import { createHash } from "node:crypto";
import { createServer } from "node:http";
import { once } from "node:events";
import { lookupNativeMuseMedia, mediaIntentKey, submitNativeMuseV2 } from "./native-muse-image.js";
import { assertMuseV2Preflight, createMuseBrowserHttp, museFileReuse } from "@infinite-canvas/model-runtime/muse-v2-api";
import { checkMuseV2Result, museV2Download, readMuseV2Artifact, runBrowserMuseV2 } from "@infinite-canvas/model-runtime/muse-v2";
import { museV2Plan, type MuseWebIntent } from "@infinite-canvas/shared/muse-v2";

const model = "muse-image-2.0";
const contract = { preflight: true, uploaded_files: true, authenticated_result: true };
const catalog = { data: [{ id: model, verification: "verified", available: true, contract }] };
const preflight = { object: "media.preflight", model, verification: "verified", checked_at: 1890800000, available: true,
    state: "ready", size: "16:9", duration: null };
const sha = (s: string) => createHash("sha256").update(s).digest("hex");
const input = "fictional input bytes";
const binary = "mock output bytes";
const artifact = { artifact_id: "synth.png", sha256: sha(binary), size: binary.length, mime: "image/png", width: 160, height: 90 };
const fileId = "file_" + "a".repeat(32);
const file = { object: "file", id: fileId, kind: "image", mime: "image/png", size: input.length, sha256: sha(input), expires_at: Math.floor(Date.now() / 1000) + 3600 };
const receipt = { id: "reference-1", kind: "image", role: "character", order: 0, name: "Linh", sha256: sha(input) };
const remoteTask = {
    id: "task_held", object: "image.task", status: "succeeded", requested_model: model, model, actual_model: model, verification: "verified",
    reference_receipts: [receipt], output_check: artifact, result: { data: [{ url: "/v1/jobs/task_held/result" }] },
};
const fixtureHost = {
    toBlob: async () => new Blob([input], { type: "image/png" }),
    toDataUrl: async () => { throw new Error("not inline on new Router"); },
};

test("modern native: request exact non-generating preflight after upload and before persisting/sending; all V2 refs use file_id", async () => {
    const calls: string[] = [], traces: unknown[] = [];
    const connection = { baseUrl: "http://example.invalid/v1", apiKey: "synthetic-key" };
    let preflightAllowed = false;
    let alias = "Linh";
    const intent = { kind: "image" as const, call: { model, groupId: "test" }, channelFingerprint: "scope", routerKey: mediaIntentKey("first") };
    const submit = () => submitNativeMuseV2({
        connection, intent, prompt: "Prompt synthetic @" + alias, images: ["asset://images/synthetic"], host: fixtureHost,
        options: { size: "16:9", museReferences: [{ kind: "image", role: "character", name: alias, index: 0 }] },
        signal: AbortSignal.timeout(5000), persist: async candidate => {
            assert.equal(candidate.v2?.authenticatedResult, true);
            calls.push("persist");
        },
        trace: t => traces.push(t),
        transport: async ({ url, method, data, maxRedirects, headers }) => {
            assert.equal(maxRedirects, 0);
            const path = new URL(url!).pathname;
            calls.push(method + " " + path);
            assert.equal(headers?.Authorization, "Bearer synthetic-key");
            if (path !== "/v1/images/generations") assert.equal(headers?.["Idempotency-Key"], undefined);
            if (path === "/v1/models") return { status: 200, data: catalog };
            if (path === "/v1/files") {
                assert.equal(data.get("kind"), "image");
                assert.equal((await data.get("file").text()), input);
                return { status: 201, data: file };
            }
            if (path.startsWith("/v1/files/")) return { status: 200, data: file };
            assert.deepEqual(data.reference_images, [{ file_id: fileId, order: 0, role: "character", name: alias }]);
            if (path === "/v1/media/preflight") return { status: 200,
                data: { ...preflight, references: [{ ...receipt, verification: "verified", size: file.size, mime: file.mime }],
                    ...(preflightAllowed ? {} : { available: false, reason: "media_combination_unverified" }) } };
            assert.equal(path, "/v1/images/generations");
            assert.equal(headers?.["Idempotency-Key"], intent.routerKey);
            return { status: 200, data: { ...remoteTask, status: "queued" } };
        },
    });
    await assert.rejects(submit, /Chưa gửi lệnh tạo/);
    assert.deepEqual(calls.splice(0), ["get /v1/models", "post /v1/files", "post /v1/media/preflight"]);
    preflightAllowed = true;
    const saved = await submit();
    assert.equal(saved.upstreamId, remoteTask.id);
    assert.deepEqual(calls, ["get /v1/models", "get /v1/files/" + fileId, "post /v1/media/preflight",
        "persist", "post /v1/images/generations", "persist"]);
    assert.doesNotMatch(JSON.stringify(traces), /Linh|synthetic-key|Prompt synthetic|file_aaa|base64,/);
    alias = "Qua\u0301n";
    await assert.rejects(async () => {
        const body = museV2Plan(model, { images: ["a","b"] }, { museReferences: [
            { kind: "image", index: 0, role: "character", name: alias },
            { kind: "image", index: 1, role: "wardrobe", name: "QUÁN" },
        ] });
        return body;
    }, /phải khác nhau/);
});

test("file reuse is scope, byte hash, size and lifetime bound; fresh scope never GETs another file", async () => {
    let uploads = 0, lookups = 0, missing = false;
    const cache = (scope: string) => museFileReuse(scope, {
        upload: async () => { uploads++; return file; },
        get: async () => { lookups++; return missing ? undefined : file; },
    });
    const make = () => cache("stored-key");
    const blob = new Blob([input], { type: "image/png" });
    assert.equal(await make()(blob, receipt), fileId);
    assert.equal(await make()(blob, receipt), fileId);
    await cache("rotated-key")(blob, receipt);
    assert.deepEqual([uploads, lookups], [2, 1]);
    missing = true;
    await make()(blob, receipt);
    assert.deepEqual([uploads, lookups], [3, 2]);
    for (const bad of [{ sha256: sha("diff") }, { expires_at: 1 }, { size: blob.size + 1 }, { id: "../file.json" }]) {
        await assert.rejects(() => museFileReuse("bad", { upload: async () => ({ ...file, ...bad }), get: async () => undefined })(blob, receipt), /Biên nhận upload/);
    }
    assert.throws(() => assertMuseV2Preflight({ ...preflight, verification: "mock" }, model), /Chưa gửi/);
});

test("protected output needs the exact task, configured path and bearer; does not accept original/replaced bytes or public fallback", async t => {
    const paths: string[] = [];
    let status = 200;
    let issue: unknown;
    const server = createServer((req, res) => {
        paths.push(req.url ?? "");
        try {
            const [, auth] = (req.headers.authorization ?? "").split(" ");
            const expected = "/router/v1/jobs/task_held/result";
            if (req.url !== expected) throw new Error("request escaped scoped path");
            assert.equal(auth, "dummypass");
            if (status !== 200) {
                res.statusCode = status;
                if (status === 302) res.setHeader("Location", "/v1/media/synth.png");
                res.end();
                return;
            }
            res.setHeader("Content-Type", "image/png");
            res.setHeader("X-Muse-SHA256", sha(binary));
            res.setHeader("X-Muse-Artifact-State", "verified");
            res.end(binary);
        } catch (error) { issue = error; res.statusCode = 500; res.end(); }
    });
    t.after(() => { server.closeAllConnections(); return new Promise<void>(resolve => server.close(() => resolve())); });
    server.listen(0, "127.0.0.1");
    await once(server, "listening");
    const baseUrl = "http://127.0.0.1:" + (server.address() as { port: number }).port + "/router/v1";
    const connection = { baseUrl, apiKey: "dummypass" };
    const intent = {
        kind: "image" as const, call: { model }, channelFingerprint: "scope", routerKey: mediaIntentKey("legacy"),
        upstreamId: remoteTask.id, v2: { seconds: undefined, references: [receipt], size: "16:9", inputDigest: "test", authenticatedResult: true },
    };
    const lookup = (result: unknown) => lookupNativeMuseMedia(connection, intent, AbortSignal.timeout(5000), async req => {
        assert.equal(req.method, "get");
        assert.equal(req.headers?.["Idempotency-Key"], intent.routerKey);
        assert.equal(req.headers?.Authorization, "Bearer dummypass");
        return { status: 200, data: result };
    });
    const observed = await lookup(remoteTask);
    assert.equal(observed.authenticateResult, true);
    assert.equal(observed.urls[0], baseUrl + "/jobs/task_held/result");
    const read = () => readMuseV2Artifact(observed.urls[0], artifact, undefined, fetch, observed.authenticateResult ? connection.apiKey : undefined);
    assert.equal(await (await read()).text(), binary);
    for (const code of [401, 404, 302]) {
        status = code;
        await assert.rejects(read);
    }
    assert.equal(paths.length, 4);
    assert.ifError(issue);
    for (const url of ["/v1/media/synth.png", "/v1/jobs/other/result", "/v1/jobs/task_held/result?original=true",
        "//foreign.invalid/v1/jobs/task_held/result", "/v1/jobs/task_held/result#fragment"]) {
        await assert.rejects(() => lookup({ ...remoteTask, result: { data: [{ url }] } }));
    }
    assert.throws(() => checkMuseV2Result({ ...remoteTask, reference_receipts: [{ ...receipt, name: "Other" }] }, model, intent.v2));
    const legacy = museV2Download("/v1/media/synth.png", baseUrl, artifact, remoteTask.id);
    assert.equal(legacy.authenticated, false);
    await assert.rejects(() => readMuseV2Artifact(observed.urls[0], artifact, undefined,
        async () => new Response(binary, { headers: { "Content-Type": "image/png", "X-Muse-Artifact-State": "retained_original" } })));
});

test("browser authenticated transport refuses redirect, and sanitized errors do not carry headers/body", async t => {
    const calls: string[] = [];
    const server = createServer((req, res) => {
        calls.push(req.url!);
        res.statusCode = 302;
        res.setHeader("Location", "/elsewhere");
        res.end();
    });
    t.after(() => { server.closeAllConnections(); return new Promise<void>(resolve => server.close(() => resolve())); });
    server.listen(0, "127.0.0.1");
    await once(server, "listening");
    const proxy = createMuseBrowserHttp("http://127.0.0.1:" + (server.address() as { port: number }).port, "test-secret", url => url);
    await assert.rejects(() => proxy.post("/media/preflight", { prompt: "not-logged" }), err => {
        assert.doesNotMatch(String(err), /test-secret|not-logged/);
        return true;
    });
    assert.deepEqual(calls, ["/v1/media/preflight"]);
});

test("browser runtime joins authenticated files, verified preflight, one POST and exact protected GET result", async t => {
    const seen: string[] = [];
    let key = "", phase = "reject", issue: unknown;
    const browserInput = "data:image/png;base64,fixture";
    const alias = "Linh";
    const router = createServer(async (req, res) => {
        seen.push(req.method + " " + req.url);
        res.setHeader("Content-Type", "application/json");
        try {
            assert.equal(req.headers.authorization, "Bearer browser-fixture");
            const path = req.url ?? "";
            if (path === "/v1/models") { res.end(JSON.stringify(catalog)); return; }
            if (path === "/v1/files") {
                assert.equal(req.method, "POST");
                assert.match(req.headers["content-type"] ?? "", /^multipart\/form-data; boundary=/);
                for await (const _chunk of req) { /* Consume fixture data without logging. */ }
                res.statusCode = 201;
                res.end(JSON.stringify(file));
                return;
            }
            if (path === "/v1/files/" + fileId) { res.end(JSON.stringify(file)); return; }
            if (path === "/v1/media/preflight" || path === "/v1/images/generations") {
                const chunks = [];
                for await (const chunk of req) chunks.push(chunk);
                const fields = JSON.parse(Buffer.concat(chunks).toString("utf8"));
                assert.deepEqual(fields.reference_images, [{ file_id: fileId, order: 0, role: "character", name: alias }]);
                if (path === "/v1/media/preflight") {
                    assert.equal(req.headers["idempotency-key"], undefined);
                    res.end(JSON.stringify({ ...preflight, references: [{ ...receipt, verification: "verified",
                        sha256: phase === "reject" ? "0".repeat(64) : receipt.sha256, mime: file.mime, size: file.size }] }));
                } else {
                    key = String(req.headers["idempotency-key"]);
                    assert.match(key, /^studio-web-[a-f0-9-]{36}$/);
                    req.socket.destroy(); // After durable fixture job admission but before the response.
                }
                return;
            }
            if (path === "/v1/images/generations/by-key/current") {
                assert.equal(req.headers["idempotency-key"], key);
                res.end(JSON.stringify(remoteTask));
                return;
            }
            if (path === "/v1/jobs/task_held/result") {
                assert.equal(req.headers["idempotency-key"], undefined);
                if (phase === "result-lost") { res.statusCode = 404; res.end("{}"); return; }
                res.setHeader("Content-Type", "image/png");
                res.setHeader("X-Muse-SHA256", artifact.sha256);
                res.end(binary);
                return;
            }
            throw new Error("unexpected path");
        } catch (error) { issue = error; res.statusCode = 500; res.end("{}"); }
    });
    t.after(() => { router.closeAllConnections(); return new Promise<void>(resolve => router.close(() => resolve())); });
    router.listen(0, "127.0.0.1");
    await once(router, "listening");
    const config = { model, baseUrl: "http://127.0.0.1:" + (router.address() as { port: number }).port, apiKey: "browser-fixture" };
    const identity = new Map<string, MuseWebIntent>();
    const run = (lookupOnly = false) => {
        const map = (url: string) => url;
        return runBrowserMuseV2({
            config, prompt: "Giữ @Linh", images: [browserInput],
            options: { size: "16:9", museReferences: [{ kind: "image", role: "character", index: 0, name: alias }] },
        }, {
            ...fixtureHost, mapUrl: map, museSlot: "slot", museLookupOnly: lookupOnly,
            toDataUrl: async (blob: Blob) => await blob.text(),
            museJournal: {
                claim: async (intent, allow) => {
                    const prior = identity.get(intent.slot!);
                    if (prior || !allow) return prior;
                    identity.set(intent.slot!, intent);
                    return intent;
                },
                read: async () => undefined,
                save: async intent => { identity.set(intent.slot!, intent); },
            },
        }, createMuseBrowserHttp(config.baseUrl, config.apiKey, map), async request => request());
    };
    await assert.rejects(() => run(), /không khớp tệp/);
    assert.equal(identity.size, 0);
    phase = "result-lost";
    await assert.rejects(() => run(), { code: "MODEL_IMAGE_TASK_PAUSED" });
    assert.equal(identity.get("slot")?.authenticatedResult, true);
    assert.equal(identity.get("slot")?.upstreamId, remoteTask.id);
    phase = "result-ready";
    assert.deepEqual(await run(true), [binary]);
    assert.deepEqual(seen.filter(line => line.includes("POST")), [
        "POST /v1/files", "POST /v1/media/preflight", "POST /v1/media/preflight", "POST /v1/images/generations",
    ]);
    assert.equal(seen.filter(line => line.includes("by-key")).length, 2);
    assert.ifError(issue);
});
