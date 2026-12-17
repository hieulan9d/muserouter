import type { MuseRole } from "@infinite-canvas/shared/muse-v2";

export type MuseLocalReference = {
    kind: "audio" | "video"; id: string; name: string; type: string; storageKey: string; museRole: MuseRole; museName?: string;
};

export type ReferenceVideo = {
    id: string;
    name: string;
    type: string;
    url?: string;
    storageKey?: string;
    bytes?: number;
    width?: number;
    height?: number;
    durationMs?: number;
};

export type ReferenceAudio = {
    id: string;
    name: string;
    type: string;
    url?: string;
    storageKey?: string;
    durationMs?: number;
};
