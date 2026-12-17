export type ReferenceImage = {
    id: string;
    museName?: string;
    museRole?: import("@infinite-canvas/shared/muse-v2").MuseRole;
    name: string;
    type: string;
    dataUrl?: string;
    url?: string;
    storageKey?: string;
};
