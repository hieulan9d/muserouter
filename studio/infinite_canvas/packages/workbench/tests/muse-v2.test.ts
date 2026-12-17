import { strict as assert } from "node:assert";
import test from "node:test";
import { ModelExecutionError } from "@infinite-canvas/shared/model-http";
import { applyImageOutcome, imageFailure } from "../src/pages/create/image-task-state";
import { videoBindings } from "../src/pages/create/muse-video-bindings";
import { museV2Plan } from "@infinite-canvas/shared/muse-v2";
import { stageCreateDraft, takeCreateDraft } from "../src/services/create/draft";

test("Create: unknown native outcomes stay pending and only a confirmed result clears the hold", () => {
    const log = { slots: [{ id: "slot" }], tasks: [{ taskId: "slot" }], images: [], durationMs: 0 };
    for (const code of ["MODEL_TASK_PAUSED", "MODEL_IMAGE_CONNECTION_CHANGED", "MODEL_UNAVAILABLE", "MODEL_TASK_MISSING", "MODEL_IMAGE_TASK_PAUSED"] as const) {
        const held = applyImageOutcome(log, "slot", imageFailure(new ModelExecutionError(code), true), 80);
        assert.equal(held.status, "pending");
        assert.equal(held.failCount, 0);
        assert.ok(held.slots[0].held);
        assert.equal(held.slots[0].error, undefined);
        assert.equal(held.tasks?.[0].taskId, "slot");
        const success = applyImageOutcome(held, "slot", { image: { id: "slot", storageKey: "image" } }, 100);
        assert.equal(success.status, "success");
        assert.equal(success.slots[0].held, undefined);
        assert.equal(applyImageOutcome(success, "slot", { error: "stale" }, 140), success);
    }
    assert.equal(applyImageOutcome(log, "slot", imageFailure(new ModelExecutionError("MODEL_IMAGE_TASK_FAILED"), true), 10).status, "failed");
});
test("Home carries existing storage keys to Create once; interleaved order survives split by type", () => {
    const images = [{ storageKey: "image0" }, { storageKey: "image1", museRole: "wardrobe" }];
    const media = [
        { kind: "video", storageKey: "v0", museRole: "previous_video" },
        { kind: "audio", storageKey: "a0", museRole: "voice" },
        { kind: "video", storageKey: "v1", museRole: "performance" },
    ];
    const model = "muse-video-2.0";
    stageCreateDraft({ files: [], type: "video", muse: { images, media, prompt: "synthetic", model } });
    const draft = takeCreateDraft()!.muse!;
    assert.equal(takeCreateDraft(), undefined);
    const bindings = videoBindings(draft.images, draft.media, "frames");
    const plan = museV2Plan(model, { images: ["image0", "image1"], videos: ["v0", "v1"], audios: ["a0"] }, { museReferences: bindings });
    assert.deepEqual(plan.references.map(item => item.source), ["image0", "image1", "v0", "a0", "v1"]);
    assert.deepEqual(plan.references.map(item => item.role), ["first_frame", "wardrobe", "previous_video", "voice", "performance"]);
});

test("device journal pins exact slot across two identical completed image requests and never infers missing slots", async () => {
    const { tsImport } = await import("tsx/esm/api");
    const { fileURLToPath } = await import("node:url");
    const { browserMuseJournal: journal } = await tsImport("../src/services/storage/browser-muse-journal.ts", {
        parentURL: import.meta.url, tsconfig: fileURLToPath(new URL("../tsconfig.json", import.meta.url)),
    });
    // Run the actual browser journal & transaction wrapper offline with only the IDB primitives stubbed.
    const values = new Map<string, unknown>();
    const success = (result: unknown) => {
        const request = { result, onsuccess: () => undefined };
        queueMicrotask(() => request.onsuccess());
        return request;
    };
    const fakeDatabase = {
        close() {},
        transaction() {
            const store = {
                get: key => success(structuredClone(values.get(JSON.stringify(key)))),
                add: (value, key) => {
                    assert.equal(values.has(JSON.stringify(key)), false);
                    values.set(JSON.stringify(key), structuredClone(value));
                },
                put: (value, key) => values.set(JSON.stringify(key), structuredClone(value)),
            };
            let aborted = false;
            const tx = { objectStore: () => store, oncomplete() {}, onabort() {}, abort() { aborted = true; } };
            setImmediate(() => aborted ? tx.onabort() : tx.oncomplete());
            return tx;
        },
    };
    const previous = Object.getOwnPropertyDescriptor(globalThis, "indexedDB");
    Object.defineProperty(globalThis, "indexedDB", { configurable: true, value: { open: () => success(fakeDatabase) } });
    const seed = { scope: "channel", digest: "same-input", model: "muse-image-2.0", size: "1:1", references: [] };
    try {
        const old = await journal.claim({ ...seed, id: "first", slot: "slot-a" }, true);
        const joined = await journal.claim({ ...seed, id: "other", slot: "slot-alias" }, true);
        assert.equal(joined.id, old.id);
        await journal.save({ ...old, upstreamId: "router-a", finished: true });
        const next = await journal.claim({ ...seed, id: "second", slot: "slot-b" }, true);
        assert.equal(next.id, "second");
        await journal.save({ ...next, upstreamId: "router-b", finished: true });
        const get = (slot: string) => journal.claim({ ...seed, id: "query", slot }, false);
        assert.equal((await get("slot-a")).upstreamId, "router-a");
        assert.equal((await get("slot-alias")).upstreamId, "router-a");
        assert.equal((await get("slot-b")).upstreamId, "router-b");
        assert.equal(await get("missing"), undefined);
        await assert.rejects(() => journal.claim({ ...seed, id: "query", slot: "slot-a", scope: "changed" }, false));
        await assert.rejects(() => journal.claim({ ...seed, id: "query", slot: "slot-a", digest: "changed" }, false));
    } finally {
        if (previous) Object.defineProperty(globalThis, "indexedDB", previous);
        else Reflect.deleteProperty(globalThis, "indexedDB");
    }
});
