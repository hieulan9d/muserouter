import test from "node:test";
import { strict as assert } from "node:assert";
import { createHash } from "node:crypto";
import { museV2Plan, museV2Seconds, museV2WaitMs, museV2Available, type MuseWebIntent } from "@infinite-canvas/shared/muse-v2";
import { checkMuseV2Result, encodeMuseV2, readMuseV2Artifact, museV2ArtifactUrl, runBrowserMuseV2 } from "@infinite-canvas/model-runtime/muse-v2";
import { mediaIntentKey, submitNativeMuseV2, lookupNativeMuseMedia } from "./native-muse-image.js";

const model = "muse-video-2.0";
const imageModel = "muse-image-2.0";
const hash = (data: string) => createHash("sha256").update(data).digest("hex");
const catalog = { data: [model, imageModel].map(id => ({ id, available: true, verification: "verified" })) };
const connection = { baseUrl: "http://router.invalid/v1", apiKey: "test-sentinel" };
const host = {
    mapUrl: (url: string) => url,
    toBlob: async (url: string) => new Blob([url], { type: url.endsWith("wav") ? "audio/wav" : url.endsWith("mp4") ? "video/mp4" : "image/png" }),
    toDataUrl: async (blob: Blob) => "data:" + blob.type + ";base64," + Buffer.from(await blob.arrayBuffer()).toString("base64"),
};
const refs = {
    images: ["asset://images/host.png", "asset://images/wardrobe.png"],
    videos: ["asset://media/last.mp4", "asset://media/motion.mp4"],
    audios: ["asset://media/voice.wav"],
};
const settings = { size: "16:9", seconds: "30", museReferences: [
    { kind: "image", index: 0, role: "first_frame" },
    { kind: "audio", index: 0, role: "voice" },
    { kind: "image", index: 1, role: "wardrobe" },
    { kind: "video", index: 0, role: "previous_video" },
    { kind: "video", index: 1, role: "motion" },
] };
const output = { artifact_id: "fixture.mp4", sha256: hash("binary"), mime: "video/mp4", size: 6,
    duration: 30.25, requested_duration: 30, width: 1920, height: 1080, fps: 24, audio: false };
const state = { id: "task_a", object: "video", status: "succeeded", model, actual_model: model, requested_model: model, verification: "verified",
    reference_receipts: [], output_check: output, result: { ...output, url: "/v1/media/fixture.mp4" } };

test("V2 duration contract never clamps; each numeric boundary, aliases and long poll", () => {
    for (const duration of [4, 10, 15, 20, 30]) assert.equal(museV2Seconds({ duration, seconds: String(duration) }), duration);
    for (const duration of [3, 31, 4.01, "4.0", true, null, "", "15e0", NaN]) assert.throws(() => museV2Seconds({ duration }));
    assert.throws(() => museV2Seconds({ seconds: 10, duration: 15 }));
    assert.ok(museV2WaitMs(30) > 1_980_000);
    assert.ok(museV2WaitMs(30) > museV2WaitMs(10));
});
test("V2 counts are ceilings not capability; reject unsupported options, missing/duplicate roles", () => {
    const files = (n: number) => Array.from({ length: n }, (_, i) => String(i));
    for (const [key, limit] of [["images", 10], ["videos", 5], ["audios", 5]] as const) {
        for (const n of [0, 1, limit]) assert.equal(museV2Plan(model, { [key]: files(n) }).references.length, n);
        assert.throws(() => museV2Plan(model, { [key]: files(limit + 1) }));
    }
    for (const options of [{ count: 2 }, { background: "transparent" }, { size: "3:2" }, { resolution: "720p" }]) {
        assert.throws(() => museV2Plan(imageModel, {}, options));
    }
    for (const options of [{ generateAudio: true }, { watermark: true }, { quality: "high" }]) assert.throws(() => museV2Plan(model, {}, options));
    assert.throws(() => museV2Plan(imageModel, refs));
    assert.throws(() => museV2Plan(model, refs, { museReferences: settings.museReferences.slice(1) }));
    assert.throws(() => museV2Plan(model, refs, { museReferences: settings.museReferences.toReversed() }));
    assert.throws(() => museV2Plan(model, refs, { museReferences: settings.museReferences.map(ref => ({ ...ref, role: "voice" })) }));
    assert.throws(() => museV2Plan(model, refs, { museReferences: settings.museReferences.map(ref => ({ ...ref, index: 0 })) }));
    assert.equal(museV2Plan(imageModel, {}, { size: "21:9" }).size, "21:9");
});
test("V2 is disabled for unverified/mock, duplicate or wrong model rows; no key or empty digest -> no POST", async () => {
    assert.equal(museV2Available(catalog, model), true);
    for (const row of [{ id: model }, { id: model, available: true, verification: "mock" }, { id: model, available: false, verification: "verified" }]) {
        assert.equal(museV2Available({ data: [row] }, model), false);
    }
    assert.equal(museV2Available({ data: [...catalog.data, catalog.data[0]] }, model), false);
    let posts = 0, saves = 0;
    for (const key of ["", "a b", mediaIntentKey("test", "video")]) {
        await assert.rejects(() => submitNativeMuseV2({ connection, signal: AbortSignal.timeout(5000),
            intent: { kind: "video", call: { model }, channelFingerprint: "test", routerKey: key }, host, images: [],
            persist: async () => { saves++; }, transport: async request => {
                if (request.method === "post") posts++;
                return { status: 200, data: { data: [] } };
            },
        }));
    }
    assert.equal(posts + saves, 0);
});
test("mixed carry-over, motion, voice and image references preserve exact bytes and order", async () => {
    const { fields, receipts } = await encodeMuseV2(museV2Plan(model, refs, settings), "test", host, true);
    assert.equal(fields.model, model);
    assert.equal(fields.duration, 30);
    const wire = [...fields.reference_images!, ...fields.reference_audios!, ...fields.reference_videos!, fields.previous_video!].sort((a, b) => a.order - b.order);
    assert.deepEqual(wire.map(row => row.role), settings.museReferences.map(row => row.role));
    assert.deepEqual(wire.map(row => hash(Buffer.from(row.source.split(",")[1], "base64").toString())), receipts.map(row => row.sha256));
    await assert.rejects(() => encodeMuseV2(museV2Plan(model, { images: [refs.images[0], refs.images[0]] }), "test", host, true));
    await assert.rejects(() => encodeMuseV2(museV2Plan(model, { images: refs.videos }), "test", host, true));
    await assert.rejects(() => encodeMuseV2(museV2Plan(model, { images: ["https://foreign.invalid/a.png"] }), "test", host, true));
});
test("native pre-POST persistence, no secret/prompt leak in trace, mismatched receipts remain held", async () => {
    let posted = 0, checked = 0;
    const saves: unknown[] = [], traces: unknown[] = [];
    const key = mediaIntentKey("slot", "video");
    const signal = AbortSignal.timeout(5000);
    const intent = await submitNativeMuseV2({ connection, signal, ...refs, host, options: settings, prompt: "sensitive-test-content",
        intent: { call: { model }, kind: "video", channelFingerprint: "test", routerKey: key },
        persist: async value => { saves.push(structuredClone(value)); }, trace: value => traces.push(value),
        transport: async req => {
            if (req.method === "get") return { status: 200, data: catalog };
            posted++;
            assert.equal(saves.length, 1);
            assert.equal(req.headers["Idempotency-Key"], key);
            assert.equal(req.data.previous_video.order, 3);
            checked++;
            throw new Error("simulated response lost");
        },
    });
    assert.equal(posted, 1);
    assert.equal(checked, 1);
    assert.doesNotMatch(JSON.stringify([saves, traces]), /test-sentinel|sensitive-test-content|base64,/);
    const proof = intent.v2.references.map(ref => ({ ...ref, id: "ref_" + ref.order }));
    const lookup = (row: unknown) => lookupNativeMuseMedia(connection, intent, signal, async req => {
        assert.equal(req.method, "get");
        assert.equal(req.headers["Idempotency-Key"], key);
        assert.match(req.url!, /\/videos\/by-key\/current$/);
        return { status: 200, data: row };
    });
    const exact = { ...state, reference_receipts: proof };
    const result = await lookup(exact);
    assert.equal(result.recovery.media?.output?.sha256, hash("binary"));
    assert.equal(result.recovery.media?.references.length, 5);
    for (const row of [{ ...exact, reference_receipts: proof.toReversed() }, { ...exact, reference_receipts: [] },
        { ...exact, actual_model: "muse-video" }, { ...exact, verification: "mock" }, { ...exact, result: { ...state.result, duration: 29.73 } },
        { ...exact, result: { ...state.result, url: "https://other.invalid/v1/media/fixture.mp4" } }]) await assert.rejects(() => lookup(row));
});
test("V2 proves exact output ID, duration ±0.25, MIME, byte count, SHA-256 and ratio", async () => {
    const expected = { references: [], size: "16:9", seconds: 30 };
    assert.deepEqual(checkMuseV2Result(state, model, expected), output);
    for (const patch of [{ duration: 30.251 }, { duration: 29.749 }, { width: 1280 }, { fps: 0 }, { size: -1 },
        { mime: "text/html" }, { sha256: "invalid" }, { artifact_id: "../x" }]) {
        assert.throws(() => checkMuseV2Result({ ...state, output_check: { ...output, ...patch }, result: { ...state.result, ...patch } }, model, expected));
    }
    const url = museV2ArtifactUrl(state.result.url, connection.baseUrl, output);
    assert.throws(() => museV2ArtifactUrl("/v1/media/replaced.mp4", connection.baseUrl, output));
    for (const [content, type] of [["binary", "video/mp4"], ["binAry", "video/mp4"], ["longer!", "video/mp4"], ["binary", "text/html"]]) {
        const read = () => readMuseV2Artifact(url, output, undefined, async (_, opts) => {
            assert.equal(opts?.redirect, "error");
            return new Response(content, { headers: { "Content-Type": type } });
        });
        if (content === "binary" && type === "video/mp4") assert.equal(await (await read()).text(), "binary");
        else await assert.rejects(read);
    }
});
test("browser journal: loss, same inputs, refresh, rotated credential and wrong receipt cannot repeat a POST", async () => {
    let intent: MuseWebIntent | undefined, posts = 0, reads = 0, key = "";
    const journal = {
        claim: async (seed, allow) => intent ?? (allow ? (intent = seed) : undefined),
        read: async id => id === intent?.id ? intent : undefined,
        save: async data => { intent = data; },
    };
    const http = {
        get: async (url, opts) => {
            if (url === "/models") return catalog;
            reads++;
            assert.equal(opts.headers["Idempotency-Key"], key);
            assert.equal(url, "/videos/by-key/current");
            return reads === 1 ? { ...state, status: "running" } : { ...state, id: "wrong" };
        },
        post: async (_, __, opts) => {
            posts++;
            key = opts.headers["Idempotency-Key"];
            throw new Error("response lost");
        },
    };
    const invoke = (taskId?: string, apiKey = connection.apiKey) => runBrowserMuseV2({
        config: { ...connection, model, apiKey }, prompt: "test", taskId, options: { seconds: 30 },
    }, { ...host, museJournal: journal }, http);
    const first = await invoke();
    assert.equal(key, "studio-web-" + intent!.id);
    assert.deepEqual(await invoke(), first);
    assert.deepEqual(await invoke(first.id), { status: "pending" });
    assert.equal(intent?.upstreamId, state.id);
    await assert.rejects(() => invoke(first.id, "changed"));
    await assert.rejects(() => invoke(undefined, "changed"));
    await assert.rejects(() => invoke(first.id));
    assert.deepEqual([posts, reads], [1, 2]);
    assert.doesNotMatch(JSON.stringify(intent), /test-sentinel/);
});

test("browser image recovery cannot create a fresh intent, send POST or select a different slot", async () => {
    let lookups = 0, posts = 0, claims = 0;
    const journal = {
        claim: async (seed, allow) => {
            assert.equal(allow, false);
            claims++;
            if (seed.slot === "held") return { ...seed, id: "pinned" };
        },
    };
    const http = {
        get: async (path, options) => {
            assert.equal(path, "/images/generations/by-key/current");
            assert.equal(options.headers["Idempotency-Key"], "studio-web-pinned");
            lookups++;
            throw new Error("no result yet");
        },
        post: async () => { posts++; },
    };
    for (const slot of ["missing", "held", undefined]) {
        await assert.rejects(() => runBrowserMuseV2({ config: { ...connection, model: imageModel }, prompt: "fixture" },
            { ...host, museJournal: journal, museLookupOnly: true, museSlot: slot }, http, async request => request()),
            { code: "MODEL_IMAGE_TASK_PAUSED" });
    }
    assert.deepEqual([claims, lookups, posts], [2, 1, 0]);
});
