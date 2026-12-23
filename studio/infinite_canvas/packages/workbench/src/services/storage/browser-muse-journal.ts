import type { MuseWebIntent, MuseWebJournal } from "@infinite-canvas/shared/muse-v2";
import { StorageError } from "@infinite-canvas/shared/storage-data";
import { browserStorageTransaction, readIDBRequest } from "@workbench/utils/indexed-db";
import { pluginVideoTaskStore } from "./browser-stores";

// A composite key cannot collide with plugin receipts (string) or ["canvas", ...].
// The digest points only to the most recent intent; completed IDs remain readable.
const idKey = (id: string) => ["muse-v2", "intent", id];
const digestKey = (digest: string) => ["muse-v2", "digest", digest];
const transaction = <T>(action: (store: IDBObjectStore) => Promise<T>) =>
    browserStorageTransaction([pluginVideoTaskStore], "readwrite", tx => action(tx.objectStore(pluginVideoTaskStore)));

export const browserMuseJournal: MuseWebJournal = {
    read: id => transaction(store => readIDBRequest(store.get(idKey(id)))),
    claim: (candidate, allowCreate) => transaction(async store => {
        // A log slot is immutable even after a later, explicitly requested identical generation.
        // Never infer a missing slot's identity from the latest digest alone during recovery.
        const slot = candidate.slot ? ["muse-v2", "slot", candidate.slot] : undefined;
        if (slot) {
            const pinned = await readIDBRequest(store.get(slot));
            if (pinned !== undefined) {
                const exact: MuseWebIntent | undefined = await readIDBRequest(store.get(idKey(pinned)));
                if (!exact || exact.id !== pinned || exact.digest !== candidate.digest || exact.scope !== candidate.scope) {
                    throw new StorageError("STORAGE_INVALID");
                }
                return exact;
            }
            if (!allowCreate) return;
        }
        const pointer = digestKey(candidate.digest);
        const id = await readIDBRequest(store.get(pointer));
        if (id !== undefined) {
            const prior: MuseWebIntent | undefined = await readIDBRequest(store.get(idKey(id)));
            if (!prior || prior.id !== id || prior.digest !== candidate.digest) throw new StorageError("STORAGE_INVALID");
            if (!prior.finished) {
                if (slot && prior.scope === candidate.scope) store.add(id, slot);
                return prior; // including uncertain POSTs across tabs/restarts
            }
        }
        if (!allowCreate) return;
        if (slot) store.add(candidate.id, slot);
        store.add(candidate, idKey(candidate.id));
        store.put(candidate.id, pointer);
        return candidate;
    }),
    save: intent => transaction(async store => {
        const key = idKey(intent.id);
        const current: MuseWebIntent | undefined = await readIDBRequest(store.get(key));
        if (!current || current.scope !== intent.scope || current.digest !== intent.digest ||
            (current.upstreamId && current.upstreamId !== intent.upstreamId)) throw new StorageError("STORAGE_INVALID");
        if (!current.finished) store.put({ ...current, upstreamId: intent.upstreamId, finished: intent.finished }, key);
    }),
};
