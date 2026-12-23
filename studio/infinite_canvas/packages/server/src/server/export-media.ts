import { copyFile, mkdir, stat } from "node:fs/promises";
import path from "node:path";
import { z } from "zod";
import type { CanvasDocument, CanvasNodeData } from "@infinite-canvas/shared/canvas/schema/canvas";
import type { FsStorage } from "../storage/fs-storage.js";

export const exportMediaInputSchema = z.object({
    outputPath: z.string().min(1).describe("Absolute local file path or directory path on the computer (e.g. D:\\exports\\scene1.mp4 or D:\\exports\\)."),
    nodeId: z.string().min(1).optional().describe("Canvas node ID (video or image node) to export."),
    key: z.string().min(1).optional().describe("Direct storage asset key (storageKey) to export."),
    collection: z.enum(["auto", "media", "images"]).optional().default("auto").describe("Storage collection to search: auto (media then images), media (videos/audio), or images."),
    projectId: z.string().min(1).optional().describe("Optional canvas project ID to look up nodeId in (scans all saved projects if omitted)."),
    overwrite: z.boolean().optional().default(true).describe("Whether to overwrite an existing file at outputPath (default true)."),
});

export type ExportMediaInput = z.infer<typeof exportMediaInputSchema>;

export type ExportMediaResult = {
    ok: true;
    outputPath: string;
    bytes: number;
    mimeType: string;
    collection: "media" | "images";
    key: string;
    nodeId: string | null;
};

type Candidate = { collection: "media" | "images"; key: string };

function pushUnique(list: Candidate[], collection: "media" | "images", key: string | undefined) {
    if (!key || !key.trim()) return;
    const clean = key.trim();
    if (!list.some((item) => item.collection === collection && item.key === clean)) {
        list.push({ collection, key: clean });
    }
}

function extractCandidatesFromUrl(url: string | undefined, list: Candidate[]) {
    if (!url || typeof url !== "string") return;
    const apiMatch = url.match(/\/api\/storage\/(media|images)\/([^/?#]+)/i);
    if (apiMatch) {
        pushUnique(list, apiMatch[1].toLowerCase() as "media" | "images", decodeURIComponent(apiMatch[2]));
    }
    const protoMatch = url.match(/^storage:(media|images):(.+)$/i);
    if (protoMatch) {
        pushUnique(list, protoMatch[1].toLowerCase() as "media" | "images", protoMatch[2]);
    }
}

function extractCandidatesFromNode(node: CanvasNodeData, preferredCollection: "auto" | "media" | "images"): Candidate[] {
    const list: Candidate[] = [];
    const meta = (node.metadata ?? {}) as Record<string, unknown>;
    const isMediaNode = node.type === "video" || node.type === "audio" || meta.mediaKind === "video" || meta.mediaKind === "audio";
    const firstCol: "media" | "images" = preferredCollection === "auto" ? (isMediaNode ? "media" : "images") : preferredCollection;
    const secondCol: "media" | "images" = firstCol === "media" ? "images" : "media";

    const directKey = typeof meta.storageKey === "string" ? meta.storageKey
        : typeof meta.videoId === "string" ? meta.videoId
        : typeof meta.mediaId === "string" ? meta.mediaId
        : typeof meta.imageId === "string" ? meta.imageId
        : typeof meta.assetId === "string" ? meta.assetId
        : undefined;

    if (directKey) {
        pushUnique(list, firstCol, directKey);
        if (preferredCollection === "auto") pushUnique(list, secondCol, directKey);
    }

    if (Array.isArray(meta.images) && meta.images.length > 0) {
        const primaryId = typeof meta.primaryImageId === "string" ? meta.primaryImageId : undefined;
        const sorted = [...meta.images].sort((a, b) => {
            const aPrimary = a && typeof a === "object" && (a as { id?: string }).id === primaryId ? 0 : 1;
            const bPrimary = b && typeof b === "object" && (b as { id?: string }).id === primaryId ? 0 : 1;
            return aPrimary - bPrimary;
        });
        for (const img of sorted) {
            if (img && typeof img === "object") {
                const rec = img as { storageKey?: string; content?: string };
                if (typeof rec.storageKey === "string") pushUnique(list, "images", rec.storageKey);
                if (typeof rec.content === "string") extractCandidatesFromUrl(rec.content, list);
            }
        }
    }

    for (const field of ["content", "url", "src"]) {
        if (typeof meta[field] === "string") {
            extractCandidatesFromUrl(meta[field] as string, list);
        }
    }

    return list;
}

function matchNodeById(nodes: CanvasNodeData[] | undefined, nodeId: string): CanvasNodeData | undefined {
    if (!nodes?.length) return undefined;
    const exact = nodes.find((n) => n.id === nodeId);
    if (exact) return exact;
    const stripped = nodeId.replace(/_/g, "");
    return nodes.find((n) => n.id.replace(/_/g, "") === stripped);
}

async function findNodeInStorage(storage: FsStorage, nodeId: string, projectId?: string): Promise<CanvasNodeData | null> {
    if (projectId) {
        const rec = await storage.read<CanvasDocument>("projects", projectId);
        const found = matchNodeById(rec?.value?.nodes, nodeId);
        if (found) return found;
    }
    const projects = await storage.list("projects");
    for (const rec of projects) {
        const doc = rec?.value as CanvasDocument | null;
        if (!doc?.nodes) continue;
        const found = matchNodeById(doc.nodes, nodeId);
        if (found) return found;
    }
    return null;
}

function sanitizeFilenameBase(value: string): string {
    const cleaned = value.replace(/[^a-zA-Z0-9._-]+/g, "_").replace(/^_+|_+$/g, "");
    return cleaned || "export";
}

export async function exportMediaFile(storage: FsStorage, rawInput: unknown): Promise<ExportMediaResult> {
    const parsed = exportMediaInputSchema.parse(rawInput ?? {});
    if (!parsed.nodeId && !parsed.key) {
        throw new Error("At least one of nodeId or key is required.");
    }

    const candidates: Candidate[] = [];

    if (parsed.key) {
        if (parsed.collection === "media") {
            pushUnique(candidates, "media", parsed.key);
        } else if (parsed.collection === "images") {
            pushUnique(candidates, "images", parsed.key);
        } else {
            pushUnique(candidates, "media", parsed.key);
            pushUnique(candidates, "images", parsed.key);
        }
    }

    if (parsed.nodeId) {
        const node = await findNodeInStorage(storage, parsed.nodeId, parsed.projectId);
        if (node) {
            for (const c of extractCandidatesFromNode(node, parsed.collection)) {
                pushUnique(candidates, c.collection, c.key);
            }
        } else if (!parsed.key) {
            throw new Error(`Node '${parsed.nodeId}' not found in saved canvas projects.`);
        }
    }

    let resolved: { filePath: string; mimeType: string; bytes: number; ext: string; collection: "media" | "images"; key: string } | null = null;
    for (const candidate of candidates) {
        const asset = await storage.resolveAssetFile(candidate.collection, candidate.key);
        if (asset) {
            resolved = { ...asset, collection: candidate.collection, key: candidate.key };
            break;
        }
    }

    if (!resolved) {
        throw new Error(`Media binary file not found in storage (nodeId=${parsed.nodeId ?? ""}, key=${parsed.key ?? ""}).`);
    }

    let targetPath = parsed.outputPath.trim();
    const trailingSep = targetPath.endsWith("/") || targetPath.endsWith("\\");
    const existingStat = await stat(targetPath).catch(() => null);
    if (trailingSep || existingStat?.isDirectory()) {
        const base = sanitizeFilenameBase(parsed.nodeId || parsed.key || resolved.key);
        targetPath = path.join(targetPath, `${base}.${resolved.ext}`);
    } else if (!path.extname(targetPath)) {
        targetPath = `${targetPath}.${resolved.ext}`;
    }

    const resolvedPath = path.resolve(targetPath);
    if (!parsed.overwrite) {
        const exists = await stat(resolvedPath).catch(() => null);
        if (exists) {
            throw new Error(`Destination file already exists and overwrite is false: ${resolvedPath}`);
        }
    }

    await mkdir(path.dirname(resolvedPath), { recursive: true });
    await copyFile(resolved.filePath, resolvedPath);

    return {
        ok: true,
        outputPath: resolvedPath,
        bytes: resolved.bytes,
        mimeType: resolved.mimeType,
        collection: resolved.collection,
        key: resolved.key,
        nodeId: parsed.nodeId ?? null,
    };
}
