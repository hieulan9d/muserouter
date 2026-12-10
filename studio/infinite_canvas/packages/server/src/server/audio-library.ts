import { spawn } from "node:child_process";
import { createReadStream, existsSync } from "node:fs";
import { mkdir, readdir, readFile, stat } from "node:fs/promises";
import path from "node:path";
import { pipeline } from "node:stream/promises";
import { fileURLToPath } from "node:url";
import type { Express } from "express";

export type AudioKind = "sfx" | "bgm";

export type AudioLibraryItem = {
    filename: string;
    description: string;
    suggestedUse: string;
    bytes: number;
    url: string;
};

export type AudioLibraryResult = {
    sfxDir: string;
    bgmDir: string;
    sfx: AudioLibraryItem[];
    bgm: AudioLibraryItem[];
};

type ManifestEntry = {
    description?: string;
    suggestedUse?: string;
    category?: string;
};

const HERE = path.dirname(fileURLToPath(import.meta.url));
const AUDIO_EXTS = new Set([".mp3", ".wav", ".ogg", ".m4a"]);
const MIME_BY_EXT: Record<string, string> = {
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".ogg": "audio/ogg",
    ".m4a": "audio/mp4",
};

export function resolveAssetsDir(storageDirectory?: string): string {
    const envDir = process.env.MUSE_ASSETS_DIR?.trim();
    if (envDir) return path.resolve(envDir);

    const candidates: string[] = [];
    if (storageDirectory) {
        candidates.push(path.resolve(storageDirectory, "..", "assets"));
    }
    candidates.push(path.resolve(HERE, "../../../../../assets"));
    candidates.push(path.resolve(HERE, "../../../../assets"));
    candidates.push(path.resolve(process.cwd(), "studio", "assets"));
    candidates.push(path.resolve(process.cwd(), "assets"));

    for (const candidate of candidates) {
        if (existsSync(candidate)) return candidate;
    }
    return storageDirectory
        ? path.resolve(storageDirectory, "..", "assets")
        : path.resolve(HERE, "../../../../../assets");
}

async function loadManifest(assetsDir: string): Promise<{ sfx: Record<string, ManifestEntry>; bgm: Record<string, ManifestEntry> }> {
    const manifestPath = path.join(assetsDir, "audio_manifest.json");
    const raw = await readFile(manifestPath, "utf8").catch(() => null);
    if (!raw) return { sfx: {}, bgm: {} };
    try {
        const parsed = JSON.parse(raw) as Record<string, unknown>;
        const sfxMap = (parsed.sfx && typeof parsed.sfx === "object" ? parsed.sfx : parsed) as Record<string, ManifestEntry>;
        const bgmMap = (parsed.bgm && typeof parsed.bgm === "object" ? parsed.bgm : parsed) as Record<string, ManifestEntry>;
        return { sfx: sfxMap, bgm: bgmMap };
    } catch {
        return { sfx: {}, bgm: {} };
    }
}

async function scanAudioDir(
    dirPath: string,
    kind: AudioKind,
    manifest: Record<string, ManifestEntry>,
): Promise<AudioLibraryItem[]> {
    const entries = await readdir(dirPath, { withFileTypes: true }).catch(() => []);
    const items: AudioLibraryItem[] = [];

    for (const entry of entries) {
        if (!entry.isFile()) continue;
        const ext = path.extname(entry.name).toLowerCase();
        if (!AUDIO_EXTS.has(ext)) continue;
        const fullPath = path.join(dirPath, entry.name);
        const info = await stat(fullPath).catch(() => null);
        if (!info) continue;
        const meta = manifest[entry.name] ?? {};
        const fallbackLabel = entry.name.replace(ext, "").replace(/[_-]+/g, " ");
        items.push({
            filename: entry.name,
            description: meta.description || fallbackLabel,
            suggestedUse: meta.suggestedUse || (kind === "bgm" ? "Nhạc nền" : "Hiệu ứng âm thanh"),
            bytes: info.size,
            url: `/api/audio-library/file/${kind}/${encodeURIComponent(entry.name)}`,
        });
    }

    items.sort((a, b) => a.filename.localeCompare(b.filename));
    return items;
}

export async function listAudioLibrary(storageDirectory?: string): Promise<AudioLibraryResult> {
    const assetsDir = resolveAssetsDir(storageDirectory);
    const sfxDir = path.join(assetsDir, "sfx");
    const bgmDir = path.join(assetsDir, "bgm");
    const manifest = await loadManifest(assetsDir);

    const [sfx, bgm] = await Promise.all([
        scanAudioDir(sfxDir, "sfx", manifest.sfx),
        scanAudioDir(bgmDir, "bgm", manifest.bgm),
    ]);

    return { sfxDir, bgmDir, sfx, bgm };
}

export function resolveSafeAudioFile(
    kind: AudioKind,
    filename: string,
    storageDirectory?: string,
): { filePath: string; mimeType: string } | null {
    if (!filename || filename.includes("/") || filename.includes("\\") || filename.includes("..") || filename.includes("\0")) {
        return null;
    }
    const ext = path.extname(filename).toLowerCase();
    if (!AUDIO_EXTS.has(ext)) return null;
    const assetsDir = resolveAssetsDir(storageDirectory);
    const baseDir = path.resolve(assetsDir, kind);
    const target = path.resolve(baseDir, filename);
    if (!target.startsWith(baseDir + path.sep)) return null;
    if (!existsSync(target)) return null;
    return { filePath: target, mimeType: MIME_BY_EXT[ext] ?? "application/octet-stream" };
}

function openFolderInOs(dirPath: string): void {
    const command = process.platform === "darwin" ? "open" : process.platform === "win32" ? "explorer.exe" : "xdg-open";
    spawn(command, [dirPath], { detached: true, stdio: "ignore" }).unref();
}

export function mountAudioLibrary(app: Express, storageDirectory?: string): void {
    app.get("/api/audio-library", async (_req, res) => {
        res.json(await listAudioLibrary(storageDirectory));
    });

    app.get("/api/audio-library/file/:kind/:filename", async (req, res) => {
        const kind = req.params.kind;
        if (kind !== "sfx" && kind !== "bgm") {
            return void res.status(400).json({ ok: false, error: { code: "INVALID_AUDIO_KIND", message: "Kind must be 'sfx' or 'bgm'." } });
        }
        const filename = req.params.filename;
        if (!filename || filename.includes("/") || filename.includes("\\") || filename.includes("..") || filename.includes("\0")) {
            return void res.status(400).json({ ok: false, error: { code: "INVALID_FILENAME", message: "Invalid audio filename." } });
        }
        const resolved = resolveSafeAudioFile(kind, filename, storageDirectory);
        if (!resolved) {
            return void res.status(404).json({ ok: false, error: { code: "AUDIO_NOT_FOUND", message: `Audio file '${filename}' not found in ${kind}.` } });
        }
        const info = await stat(resolved.filePath);
        res.setHeader("Content-Type", resolved.mimeType);
        res.setHeader("Content-Length", String(info.size));
        res.setHeader("Cache-Control", "public, max-age=60");
        await pipeline(createReadStream(resolved.filePath), res);
    });

    app.post("/api/audio-library/open-folder", async (_req, res) => {
        const assetsDir = resolveAssetsDir(storageDirectory);
        await mkdir(path.join(assetsDir, "sfx"), { recursive: true });
        await mkdir(path.join(assetsDir, "bgm"), { recursive: true });
        openFolderInOs(assetsDir);
        res.json({ ok: true, path: assetsDir });
    });
}
