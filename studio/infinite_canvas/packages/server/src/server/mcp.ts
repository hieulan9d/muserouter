import { Server } from "@modelcontextprotocol/sdk/server/index.js";
import { CallToolRequestSchema, ListToolsRequestSchema, type Tool } from "@modelcontextprotocol/sdk/types.js";
import { toJsonSchemaCompat } from "@modelcontextprotocol/sdk/server/zod-json-schema-compat.js";
import { agentToolCallSchema, agentToolDescriptorSchema, agentToolNameSchema, type AgentToolDescriptor } from "@infinite-canvas/shared/canvas/tools/plugin-tools";
import { isToolName, parseToolInput } from "@infinite-canvas/shared/canvas/tools/tools";
import { StdioServerTransport } from "@modelcontextprotocol/sdk/server/stdio.js";
import { z } from "zod";

import { toolDescriptions, toolInputSchemas, toolNames } from "@infinite-canvas/shared/canvas/tools/schemas";
import { canvasToolError } from "@infinite-canvas/shared/canvas/tools/errors";
import { logger } from "../utils/logger.js";
import { AGENT_PROMPT, loadConfig, VERSION } from "../config.js";
import { exportMediaInputSchema } from "./export-media.js";
import { movieRenderInputSchema } from "./movie-render.js";
import {
    hfCliInputSchema,
    hfComposeInputSchema,
    hfPreviewInputSchema,
    hfReadFileInputSchema,
    hfRenderInputSchema,
    hfWriteFileInputSchema,
} from "./hyperframes.js";

type CallTool = (name: string, input: unknown, clientId?: string, projectId?: string, signal?: AbortSignal) => Promise<unknown>;
type ServerToolHandler = (input: unknown, signal?: AbortSignal) => Promise<unknown>;

export type ExtraMcpHandlers = {
    exportMedia?: ServerToolHandler;
    skillsList?: ServerToolHandler;
    skillRead?: ServerToolHandler;
    sfxList?: ServerToolHandler;
    movieRender?: ServerToolHandler;
    hfCompose?: ServerToolHandler;
    hfListProjects?: ServerToolHandler;
    hfReadFile?: ServerToolHandler;
    hfWriteFile?: ServerToolHandler;
    hfCli?: ServerToolHandler;
    hfPreview?: ServerToolHandler;
    hfRender?: ServerToolHandler;
};

const routing = { projectId: z.string().optional().describe("首次读取返回的项目 ID；后续传入可阻止误操作切换后的画布。") };
const builtins: Tool[] = toolNames.map(name => {
    const readOnlyHint = ["canvas_get_state", "canvas_get_nodes", "canvas_list_models", "canvas_list_references", "canvas_view_image", "generation_get_status", "prompts_search", "assets_list"].includes(name);
    return {
        name,
        description: toolDescriptions[name],
        inputSchema: toJsonSchemaCompat(toolInputSchemas[name].extend(routing)) as Tool["inputSchema"],
        annotations: { readOnlyHint, ...(readOnlyHint && { destructiveHint: false, idempotentHint: true }) },
    };
});

const emptyInputSchema = z.object({});
const skillReadInputSchema = z.object({
    id: z.string().min(1).describe("Skill ID (folder name or frontmatter id, e.g. 'phim-dien-anh', 'phim-hoat-hinh', 'tvc-san-pham', 'phim-ngan-tiktok')."),
});

const extraServerTools: Tool[] = [
    {
        name: "export_media",
        description: "Export a generated video (.mp4) or image (.png/.jpg/.webp) from Muse Studio / Infinite Canvas storage directly to a local file path on the computer by nodeId or storage key.",
        inputSchema: toJsonSchemaCompat(exportMediaInputSchema) as Tool["inputSchema"],
        annotations: { readOnlyHint: false, destructiveHint: false, idempotentHint: true },
    },
    {
        name: "skills_list",
        description: "List all installed filmmaking & creative skills in Muse Studio (studio/skills/*/SKILL.md).",
        inputSchema: toJsonSchemaCompat(emptyInputSchema) as Tool["inputSchema"],
        annotations: { readOnlyHint: true, destructiveHint: false, idempotentHint: true },
    },
    {
        name: "skill_read",
        description: "Read the full markdown instructions (SKILL.md) of a specific Muse Studio filmmaking skill by id.",
        inputSchema: toJsonSchemaCompat(skillReadInputSchema) as Tool["inputSchema"],
        annotations: { readOnlyHint: true, destructiveHint: false, idempotentHint: true },
    },
    {
        name: "sfx_list",
        description: "List all available royalty-free SFX and BGM audio files in studio/assets/sfx and studio/assets/bgm with Vietnamese descriptions.",
        inputSchema: toJsonSchemaCompat(emptyInputSchema) as Tool["inputSchema"],
        annotations: { readOnlyHint: true, destructiveHint: false, idempotentHint: true },
    },
    {
        name: "movie_render",
        description: "Render a complete multi-clip .mp4 movie with FFmpeg transitions, Vietnamese subtitles/title overlays, BGM, and timed SFX. Saves the result into FsStorage and optionally exports a copy to outputPath.",
        inputSchema: toJsonSchemaCompat(movieRenderInputSchema) as Tool["inputSchema"],
        annotations: { readOnlyHint: false, destructiveHint: false, idempotentHint: false },
    },
    {
        name: "hf_compose",
        description: "Create a HyperFrames HTML/GSAP video composition from clips, animated Vietnamese titles/captions, transitions, BGM, and SFX; validates with `hyperframes check --json` and optionally renders `final.mp4` into FsStorage.",
        inputSchema: toJsonSchemaCompat(hfComposeInputSchema) as Tool["inputSchema"],
        annotations: { readOnlyHint: false, destructiveHint: false, idempotentHint: false },
    },
    {
        name: "hf_list_projects",
        description: "List all saved HyperFrames video projects under the workspace.",
        inputSchema: toJsonSchemaCompat(emptyInputSchema) as Tool["inputSchema"],
        annotations: { readOnlyHint: true, destructiveHint: false, idempotentHint: true },
    },
    {
        name: "hf_read_file",
        description: "Read a file (default `index.html`) inside a HyperFrames project for inspection or follow-up editing.",
        inputSchema: toJsonSchemaCompat(hfReadFileInputSchema) as Tool["inputSchema"],
        annotations: { readOnlyHint: true, destructiveHint: false, idempotentHint: true },
    },
    {
        name: "hf_write_file",
        description: "Write or update an `.html`, `.css`, `.js`, or `.json` file inside a HyperFrames project.",
        inputSchema: toJsonSchemaCompat(hfWriteFileInputSchema) as Tool["inputSchema"],
        annotations: { readOnlyHint: false, destructiveHint: false, idempotentHint: true },
    },
    {
        name: "hf_cli",
        description: "Run an allowlisted HyperFrames CLI subcommand (`lint`, `check`, `timeline`, `info`, `compositions`, `snapshot`, `catalog`, `add`, `beats`, `normalize-audio`, `audio`, `docs`) inside a HyperFrames project.",
        inputSchema: toJsonSchemaCompat(hfCliInputSchema) as Tool["inputSchema"],
        annotations: { readOnlyHint: false, destructiveHint: false, idempotentHint: false },
    },
    {
        name: "hf_preview",
        description: "Start or reuse the local HyperFrames Studio preview server for a project and return its `previewUrl`.",
        inputSchema: toJsonSchemaCompat(hfPreviewInputSchema) as Tool["inputSchema"],
        annotations: { readOnlyHint: false, destructiveHint: false, idempotentHint: true },
    },
    {
        name: "hf_render",
        description: "Render an existing HyperFrames project to `final.mp4`, import it into FsStorage, and return `{ storageKey, url, durationSec, width, height, bytes, outputPath }`.",
        inputSchema: toJsonSchemaCompat(hfRenderInputSchema) as Tool["inputSchema"],
        annotations: { readOnlyHint: false, destructiveHint: false, idempotentHint: false },
    },
];

export function createCanvasMcpServer(
    callTool: CallTool,
    listPlugins: (signal: AbortSignal) => Promise<AgentToolDescriptor[]> = async () => [],
    extraHandlers: ExtraMcpHandlers = {},
) {
    const server = new Server({ name: "infinite-canvas", version: VERSION }, { capabilities: { tools: {} }, instructions: AGENT_PROMPT });
    server.setRequestHandler(ListToolsRequestSchema, async (_, { signal }) => {
        const plugins = (await listPlugins(signal)).map(({ name, description, binding, inputSchema, outputSchema, readOnly }) => ({
            name, description, outputSchema, annotations: { readOnlyHint: readOnly },
            inputSchema: {
                type: "object" as const,
                properties: {
                    binding: { type: "string", enum: [binding] },
                    input: inputSchema,
                    projectId: { type: "string" },
                },
                required: ["binding", "input"],
                additionalProperties: false,
            },
        }));
        return { tools: [...builtins, ...extraServerTools, ...plugins] };
    });
    server.setRequestHandler(CallToolRequestSchema, async ({ params }, { signal }) => {
        try {
            if (params.name === "export_media") {
                if (!extraHandlers.exportMedia) throw new Error("EXPORT_MEDIA_UNAVAILABLE");
                const result = await extraHandlers.exportMedia(params.arguments ?? {}, signal);
                return { content: [{ type: "text", text: JSON.stringify(result) }] };
            }
            if (params.name === "skills_list") {
                if (!extraHandlers.skillsList) throw new Error("SKILLS_UNAVAILABLE");
                const result = await extraHandlers.skillsList(params.arguments ?? {}, signal);
                return { content: [{ type: "text", text: JSON.stringify(result) }] };
            }
            if (params.name === "skill_read") {
                if (!extraHandlers.skillRead) throw new Error("SKILLS_UNAVAILABLE");
                const parsed = skillReadInputSchema.parse(params.arguments ?? {});
                const result = await extraHandlers.skillRead(parsed, signal);
                return { content: [{ type: "text", text: JSON.stringify(result) }] };
            }
            if (params.name === "sfx_list") {
                if (!extraHandlers.sfxList) throw new Error("AUDIO_LIBRARY_UNAVAILABLE");
                const result = await extraHandlers.sfxList(params.arguments ?? {}, signal);
                return { content: [{ type: "text", text: JSON.stringify(result) }] };
            }
            if (params.name === "movie_render") {
                if (!extraHandlers.movieRender) throw new Error("MOVIE_RENDER_UNAVAILABLE");
                const result = await extraHandlers.movieRender(params.arguments ?? {}, signal);
                return { content: [{ type: "text", text: JSON.stringify(result) }] };
            }
            if (params.name === "hf_compose") {
                if (!extraHandlers.hfCompose) throw new Error("HYPERFRAMES_UNAVAILABLE");
                const result = await extraHandlers.hfCompose(params.arguments ?? {}, signal);
                return { content: [{ type: "text", text: JSON.stringify(result) }] };
            }
            if (params.name === "hf_list_projects") {
                if (!extraHandlers.hfListProjects) throw new Error("HYPERFRAMES_UNAVAILABLE");
                const result = await extraHandlers.hfListProjects(params.arguments ?? {}, signal);
                return { content: [{ type: "text", text: JSON.stringify(result) }] };
            }
            if (params.name === "hf_read_file") {
                if (!extraHandlers.hfReadFile) throw new Error("HYPERFRAMES_UNAVAILABLE");
                const parsed = hfReadFileInputSchema.parse(params.arguments ?? {});
                const result = await extraHandlers.hfReadFile(parsed, signal);
                return { content: [{ type: "text", text: JSON.stringify(result) }] };
            }
            if (params.name === "hf_write_file") {
                if (!extraHandlers.hfWriteFile) throw new Error("HYPERFRAMES_UNAVAILABLE");
                const parsed = hfWriteFileInputSchema.parse(params.arguments ?? {});
                const result = await extraHandlers.hfWriteFile(parsed, signal);
                return { content: [{ type: "text", text: JSON.stringify(result) }] };
            }
            if (params.name === "hf_cli") {
                if (!extraHandlers.hfCli) throw new Error("HYPERFRAMES_UNAVAILABLE");
                const parsed = hfCliInputSchema.parse(params.arguments ?? {});
                const result = await extraHandlers.hfCli(parsed, signal);
                return { content: [{ type: "text", text: JSON.stringify(result) }] };
            }
            if (params.name === "hf_preview") {
                if (!extraHandlers.hfPreview) throw new Error("HYPERFRAMES_UNAVAILABLE");
                const parsed = hfPreviewInputSchema.parse(params.arguments ?? {});
                const result = await extraHandlers.hfPreview(parsed, signal);
                return { content: [{ type: "text", text: JSON.stringify(result) }] };
            }
            if (params.name === "hf_render") {
                if (!extraHandlers.hfRender) throw new Error("HYPERFRAMES_UNAVAILABLE");
                const parsed = hfRenderInputSchema.parse(params.arguments ?? {});
                const result = await extraHandlers.hfRender(parsed, signal);
                return { content: [{ type: "text", text: JSON.stringify(result) }] };
            }

            const { projectId, ...args } = z.object(routing).passthrough().parse(params.arguments ?? {});
            const plugin = !isToolName(params.name);
            if (plugin && !agentToolNameSchema.safeParse(params.name).success) throw new Error("UNKNOWN_TOOL");
            const input = isToolName(params.name) ? parseToolInput(params.name, args) : agentToolCallSchema.parse(args);
            const result = await callTool(params.name, input, undefined, projectId, signal);
            const { image, ...rest } = (result ?? {}) as { image?: { data: string; mimeType: string } };
            return {
                content: [...(image ? [{ type: "image" as const, data: image.data, mimeType: image.mimeType }] : []), { type: "text", text: JSON.stringify(image ? rest : result) }],
                ...(plugin && { structuredContent: result as Record<string, unknown> }),
            };
        } catch (error) {
            logger.error("Canvas MCP tool failed", { name: params.name, error });
            return { isError: true, content: [{ type: "text", text: JSON.stringify(canvasToolError(error)) }] };
        }
    });
    return server;
}

export async function startMcpServer() {
    const config = loadConfig(true);
    async function postJson(endpoint: string, input: unknown, signal?: AbortSignal) {
        const response = await fetch(new URL(endpoint, config.url), {
            method: "POST", signal, headers: { "content-type": "application/json" },
            body: JSON.stringify(input),
        });
        const body = await response.json() as Record<string, unknown>;
        if (!response.ok) {
            const err = body.error as { code?: string; message?: string } | undefined;
            throw new Error(err?.message ?? err?.code ?? "CANVAS_TOOL_FAILED");
        }
        return "result" in body ? body.result : body;
    }
    async function getJson(endpoint: string, signal?: AbortSignal) {
        const response = await fetch(new URL(endpoint, config.url), { method: "GET", signal });
        const body = await response.json() as Record<string, unknown>;
        if (!response.ok) {
            const err = body.error as { code?: string; message?: string } | undefined;
            throw new Error(err?.message ?? err?.code ?? "CANVAS_TOOL_FAILED");
        }
        return body;
    }
    const server = createCanvasMcpServer(
        (name, input, clientId, projectId, signal) => postJson("/api/tools", { name, input, clientId, projectId }, signal),
        async signal => agentToolDescriptorSchema.array().parse(await postJson("/api/tools/list", {}, signal)),
        {
            exportMedia: (input, signal) => postJson("/api/export-media", input, signal),
            skillsList: (_input, signal) => getJson("/api/skills", signal),
            skillRead: (input, signal) => {
                const { id } = skillReadInputSchema.parse(input ?? {});
                return getJson(`/api/skills/${encodeURIComponent(id)}`, signal);
            },
            sfxList: (_input, signal) => getJson("/api/audio-library", signal),
            movieRender: (input, signal) => postJson("/api/movie/render", input, signal),
            hfCompose: (input, signal) => postJson("/api/hyperframes/compose", input, signal),
            hfListProjects: (_input, signal) => getJson("/api/hyperframes/projects", signal),
            hfReadFile: (input, signal) => {
                const { hfProjectId, path: relPath } = hfReadFileInputSchema.parse(input ?? {});
                return getJson(`/api/hyperframes/projects/${encodeURIComponent(hfProjectId)}/file?path=${encodeURIComponent(relPath)}`, signal);
            },
            hfWriteFile: (input, signal) => {
                const { hfProjectId, path: relPath, content } = hfWriteFileInputSchema.parse(input ?? {});
                return postJson(`/api/hyperframes/projects/${encodeURIComponent(hfProjectId)}/file`, { path: relPath, content }, signal);
            },
            hfCli: (input, signal) => {
                const { hfProjectId, args } = hfCliInputSchema.parse(input ?? {});
                return postJson(`/api/hyperframes/projects/${encodeURIComponent(hfProjectId)}/cli`, { args }, signal);
            },
            hfPreview: (input, signal) => {
                const { hfProjectId } = hfPreviewInputSchema.parse(input ?? {});
                return postJson(`/api/hyperframes/projects/${encodeURIComponent(hfProjectId)}/preview`, {}, signal);
            },
            hfRender: (input, signal) => {
                const { hfProjectId, quality, outputPath } = hfRenderInputSchema.parse(input ?? {});
                return postJson(`/api/hyperframes/projects/${encodeURIComponent(hfProjectId)}/render`, { quality, outputPath }, signal);
            },
        },
    );
    await server.connect(new StdioServerTransport());
}
