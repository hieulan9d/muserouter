import { spawn } from "node:child_process";
import { existsSync } from "node:fs";
import { mkdir, readdir, readFile } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";
import type { Express } from "express";

export type SkillSummary = {
    id: string;
    name: string;
    icon: string;
    description: string;
    folderPath: string;
};

export type SkillDetail = SkillSummary & {
    content: string;
};

export type SkillsListResult = {
    skillsDir: string;
    skills: SkillSummary[];
};

const HERE = path.dirname(fileURLToPath(import.meta.url));

export function resolveSkillsDir(storageDirectory?: string): string {
    const envDir = process.env.MUSE_SKILLS_DIR?.trim();
    if (envDir) return path.resolve(envDir);

    const candidates: string[] = [];
    if (storageDirectory) {
        candidates.push(path.resolve(storageDirectory, "..", "skills"));
        candidates.push(path.resolve(storageDirectory, "skills"));
    }
    // packages/server/{src|dist}/server -> studio/skills (5 levels up)
    candidates.push(path.resolve(HERE, "../../../../../skills"));
    candidates.push(path.resolve(HERE, "../../../../skills"));
    candidates.push(path.resolve(process.cwd(), "studio", "skills"));
    candidates.push(path.resolve(process.cwd(), "skills"));

    for (const candidate of candidates) {
        if (existsSync(candidate)) return candidate;
    }
    return storageDirectory
        ? path.resolve(storageDirectory, "..", "skills")
        : path.resolve(HERE, "../../../../../skills");
}

function parseFrontmatter(raw: string): { meta: Record<string, string>; body: string } {
    const match = raw.match(/^\uFEFF?---\r?\n([\s\S]*?)\r?\n---\r?\n?([\s\S]*)$/);
    if (!match) return { meta: {}, body: raw };
    const meta: Record<string, string> = {};
    for (const line of match[1].split(/\r?\n/)) {
        const trimmed = line.trim();
        if (!trimmed || trimmed.startsWith("#")) continue;
        const idx = trimmed.indexOf(":");
        if (idx <= 0) continue;
        const key = trimmed.slice(0, idx).trim();
        let val = trimmed.slice(idx + 1).trim();
        if ((val.startsWith("\"") && val.endsWith("\"")) || (val.startsWith("'") && val.endsWith("'"))) {
            val = val.slice(1, -1);
        }
        meta[key] = val;
    }
    return { meta, body: match[2].trim() };
}

function isSafeSkillId(id: string): boolean {
    return /^[a-zA-Z0-9_-]{1,100}$/.test(id);
}

export async function listSkills(storageDirectory?: string): Promise<SkillsListResult> {
    const skillsDir = resolveSkillsDir(storageDirectory);
    const entries = await readdir(skillsDir, { withFileTypes: true }).catch(() => []);
    const skills: SkillSummary[] = [];

    for (const entry of entries) {
        if (!entry.isDirectory()) continue;
        const folderPath = path.join(skillsDir, entry.name);
        const skillFile = path.join(folderPath, "SKILL.md");
        const raw = await readFile(skillFile, "utf8").catch(() => null);
        if (raw === null) continue;
        const { meta } = parseFrontmatter(raw);
        skills.push({
            id: meta.id || entry.name,
            name: meta.name || entry.name,
            icon: meta.icon || "🎬",
            description: meta.description || "",
            folderPath,
        });
    }

    skills.sort((a, b) => a.id.localeCompare(b.id));
    return { skillsDir, skills };
}

export async function readSkill(id: string, storageDirectory?: string): Promise<SkillDetail | null> {
    if (!isSafeSkillId(id)) {
        throw new Error(`Invalid skill id '${id}'.`);
    }
    const skillsDir = resolveSkillsDir(storageDirectory);
    const entries = await readdir(skillsDir, { withFileTypes: true }).catch(() => []);

    for (const entry of entries) {
        if (!entry.isDirectory()) continue;
        const folderPath = path.join(skillsDir, entry.name);
        const skillFile = path.join(folderPath, "SKILL.md");
        const raw = await readFile(skillFile, "utf8").catch(() => null);
        if (raw === null) continue;
        const { meta, body } = parseFrontmatter(raw);
        const skillId = meta.id || entry.name;
        if (skillId === id || entry.name === id) {
            return {
                id: skillId,
                name: meta.name || entry.name,
                icon: meta.icon || "🎬",
                description: meta.description || "",
                content: body,
                folderPath,
            };
        }
    }
    return null;
}

function openFolderInOs(dirPath: string): void {
    const command = process.platform === "darwin" ? "open" : process.platform === "win32" ? "explorer.exe" : "xdg-open";
    spawn(command, [dirPath], { detached: true, stdio: "ignore" }).unref();
}

export function mountSkills(app: Express, storageDirectory?: string): void {
    app.get("/api/skills", async (_req, res) => {
        res.json(await listSkills(storageDirectory));
    });

    app.get("/api/skills/:id", async (req, res) => {
        const id = req.params.id;
        if (!isSafeSkillId(id)) {
            return void res.status(400).json({ ok: false, error: { code: "INVALID_SKILL_ID", message: "Invalid skill id." } });
        }
        const detail = await readSkill(id, storageDirectory);
        if (!detail) {
            return void res.status(404).json({ ok: false, error: { code: "SKILL_NOT_FOUND", message: `Skill '${id}' not found.` } });
        }
        res.json(detail);
    });

    app.post("/api/skills/open-folder", async (_req, res) => {
        const skillsDir = resolveSkillsDir(storageDirectory);
        await mkdir(skillsDir, { recursive: true });
        openFolderInOs(skillsDir);
        res.json({ ok: true, path: skillsDir });
    });
}
