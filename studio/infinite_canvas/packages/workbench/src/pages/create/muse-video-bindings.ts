import type { MuseBinding } from "@infinite-canvas/shared/muse-v2";
import type { ReferenceImage } from "@workbench/types/image";
import type { MuseLocalReference } from "@workbench/types/media";

export function videoBindings(images: ReferenceImage[], media: MuseLocalReference[], mode: string): MuseBinding[] {
    const bindings = images.map((item, index): MuseBinding => ({
        kind: "image", index, name: item.museName, role: item.museRole ?? (mode === "frames" && index < 2 ? (index === 0 ? "first_frame" : "last_frame") : "reference"),
    }));
    const next = { video: 0, audio: 0 };
    for (const { kind, museRole, museName } of media) bindings.push({ kind, index: next[kind]++, role: museRole, name: museName });
    return bindings;
}
