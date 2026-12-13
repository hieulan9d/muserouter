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
import { videoQcInspectInputSchema } from "./qc-gate.js";

type CallTool = (name: string, input: unknown, clientId?: string, projectId?: string, signal?: AbortSignal) => Promise<unknown>;
type ServerToolHandler = (input: unknown, signal?: AbortSignal) => Promise<unknown>;

export type ExtraMcpHandlers = {
    exportMedia?: ServerToolHandler;
    skillsList?: ServerToolHandler;
    skillRead?: ServerToolHandler;
    skillReadFile?: ServerToolHandler;
    sfxList?: ServerToolHandler;
    movieRender?: ServerToolHandler;
    videoQcInspect?: ServerToolHandler;
    hfCompose?: ServerToolHandler;
    hfListProjects?: ServerToolHandler;
    hfReadFile?: ServerToolHandler;
    hfWriteFile?: ServerToolHandler;
    hfCli?: ServerToolHandler;
    hfPreview?: ServerToolHandler;
    hfRender?: ServerToolHandler;
    swarmStoreList?: ServerToolHandler;
    batchLaunch?:ServerToolHandler;
    sceneSelect?:ServerToolHandler;
    controlProduction?:ServerToolHandler;
    sceneList?:ServerToolHandler;
    queueList?:ServerToolHandler;
    seriesPlan?:ServerToolHandler;
    swarmTeam?:ServerToolHandler;
    swarmProjectList?: ServerToolHandler;
    swarmProjectCreate?: ServerToolHandler;
    swarmRunStart?: ServerToolHandler;
    swarmRunStatus?: ServerToolHandler;
    swarmGateDecide?: ServerToolHandler;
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
    id: z.string().min(1).describe("Skill ID (folder name or frontmatter id, e.g. 'phim-dien-anh', 'nam-drama-muse-v51')."),
});
const skillReadFileInputSchema = z.object({
    id: z.string().min(1).describe("Skill ID (e.g. 'nam-drama-muse-v51')."),
    path: z.string().min(1).describe("Relative file path inside the skill folder (e.g. from subModules)."),
});
const controlInput=z.object({projectId:z.string(),runId:z.string(),revision:z.number().int().nonnegative(),commandId:z.string().uuid()});
const chooseInput=controlInput.extend({scene:z.string().min(1),version:z.number().int().positive()});
const launchInput=controlInput.omit({runId:true}).extend({planId:z.string().uuid(),action:z.enum(["sample","release"]),approved:z.literal(true)});
const controls=["production_pause","production_resume","production_cancel","production_recover"];
const batchSchema=z.object({projectId:z.string().min(1),brief:z.string().min(1).max(3000),count:z.number().int().min(1).max(100),seconds:z.number().int().min(1).max(120),revision:z.number().int().nonnegative(),commandId:z.string().uuid()});
const swarmProjectCreateInputSchema = z.object({
    name: z.string().min(1).describe("Swarm project display name."),
    packId: z.string().min(1).describe("Installed Skill Pack ID (e.g. 'nam-drama-muse-v52')."),
    mode: z.enum(["auto", "gated"]).optional().default("gated").describe("Execution mode: 'auto' (100% automatic) or 'gated' (pause at gates)."),
});
const swarmRunStartInputSchema = z.object({
    commandId:z.string().uuid().optional(),
    priority:z.number().int().min(0).max(2).optional(),
    projectId: z.string().min(1).describe("Swarm project ID."),
    title: z.string().min(1).describe("Episode / run title."),
    brief: z.string().min(1).describe("Story idea / script brief."),
    sceneCount: z.number().int().min(1).max(12).optional().default(3).describe("Number of scenes (1..12, default 3)."),
    mode: z.enum(["auto", "gated"]).optional().describe("Optional mode override: 'auto' or 'gated'."),
    postEngine: z.enum(["ffmpeg", "hyperframes"]).optional().default("ffmpeg").describe("Post-production engine: 'ffmpeg' or 'hyperframes'."),
});
const swarmRunStatusInputSchema = z.object({
    projectId: z.string().min(1).describe("Swarm project ID."),
    runId: z.string().min(1).describe("Swarm run ID."),
});
const swarmGateDecideInputSchema = z.object({
    projectId: z.string().min(1).describe("Swarm project ID."),
    runId: z.string().min(1).describe("Swarm run ID."),
    stepId: z.string().min(1).describe("Gate step ID waiting for approval."),
    decision: z.enum(["approve", "reject"]).describe("Gate decision: 'approve' or 'reject'."),
    feedback: z.string().optional().describe("Optional feedback or revision instructions."),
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
        description: "Read the full markdown instructions (SKILL.md) and subModules list of a specific Muse Studio filmmaking skill by id.",
        inputSchema: toJsonSchemaCompat(skillReadInputSchema) as Tool["inputSchema"],
        annotations: { readOnlyHint: true, destructiveHint: false, idempotentHint: true },
    },
    {
        name: "skill_read_file",
        description: "Read a specific sub-module or reference file (.md, .json, .txt, .py) inside a Muse Studio skill folder on demand.",
        inputSchema: toJsonSchemaCompat(skillReadFileInputSchema) as Tool["inputSchema"],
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
        name: "video_qc_inspect",
        description: "Run the independent V51 Video QC Gate (video_qc_gate.py) on a rendered .mp4 video by nodeId or storage key, returning QC audit JSON and contact sheet URLs.",
        inputSchema: toJsonSchemaCompat(videoQcInspectInputSchema) as Tool["inputSchema"],
        annotations: { readOnlyHint: true, destructiveHint: false, idempotentHint: false },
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
    {
        name: "swarm_store_list",
        description: "List all Multi-Agent Skill Packs available in Muse Studio's Skill Store (installed, free, paid, licensed status).",
        inputSchema: toJsonSchemaCompat(emptyInputSchema) as Tool["inputSchema"],
        annotations: { readOnlyHint: true, destructiveHint: false, idempotentHint: true },
    },
    {
        name:"episode_generate_batch",
        description:"After explicit approval, start only the sample, or release remaining episodes after sample approval. Uses AI quota.",
        inputSchema:toJsonSchemaCompat(launchInput) as Tool["inputSchema"],
        annotations:{readOnlyHint:false,destructiveHint:true,idempotentHint:true},
    },
    {
        name:"scene_select_version",
        description:"Restore a previous scene version. Leaves the run paused for explicit review before rendering.",
        inputSchema:toJsonSchemaCompat(chooseInput) as Tool["inputSchema"],
        annotations:{readOnlyHint:false,destructiveHint:true,idempotentHint:true},
    },
    ...controls.map(name=>({
        name,description:name+" using current run revision. Resume/recover may consume AI quota. Require explicit user approval.",
        inputSchema:toJsonSchemaCompat(controlInput) as Tool["inputSchema"],
        annotations:{readOnlyHint:false,destructiveHint:true,idempotentHint:true},
    })),
    {
        name:"scene_list",
        description:"Inspect scene versions and file sizes in a run.",
        inputSchema:toJsonSchemaCompat(swarmRunStatusInputSchema) as Tool["inputSchema"],
        annotations:{readOnlyHint:true,destructiveHint:false,idempotentHint:true},
    },
    {
        name:"queue_list",
        description:"List a project's planned episodes, run IDs and plan revision.",
        inputSchema:toJsonSchemaCompat(z.object({projectId:z.string().min(1)})) as Tool["inputSchema"],
        annotations:{readOnlyHint:true,destructiveHint:false,idempotentHint:true},
    },
    {
        name:"series_plan",
        description:"Save an episode plan without starting generation. Provide project revision and a unique commandId.",
        inputSchema:toJsonSchemaCompat(batchSchema) as Tool["inputSchema"],
        annotations:{readOnlyHint:false,destructiveHint:false,idempotentHint:true},
    },
    {
        name:"agent_list",
        description:"List a project’s skill team, assigned steps and active work.",
        inputSchema:toJsonSchemaCompat(z.object({projectId:z.string().min(1)})) as Tool["inputSchema"],
        annotations:{readOnlyHint:true,destructiveHint:false,idempotentHint:true},
    },
    {
        name: "swarm_project_list",
        description: "List all Multi-Agent Swarm projects created in Muse Studio.",
        inputSchema: toJsonSchemaCompat(emptyInputSchema) as Tool["inputSchema"],
        annotations: { readOnlyHint: true, destructiveHint: false, idempotentHint: true },
    },
    {
        name: "swarm_project_create",
        description: "Create a new Multi-Agent Swarm project cloned from an installed Skill Pack.",
        inputSchema: toJsonSchemaCompat(swarmProjectCreateInputSchema) as Tool["inputSchema"],
        annotations: { readOnlyHint: false, destructiveHint: false, idempotentHint: false },
    },
    {
        name: "swarm_run_start",
        description: "Start a new Multi-Agent workflow run for a Swarm project with title, brief, sceneCount, mode, and postEngine.",
        inputSchema: toJsonSchemaCompat(swarmRunStartInputSchema) as Tool["inputSchema"],
        annotations: { readOnlyHint: false, destructiveHint: false, idempotentHint: false },
    },
    {
        name: "swarm_run_status",
        description: "Get the current step-by-step status, logs, and artifacts of a Multi-Agent Swarm run.",
        inputSchema: toJsonSchemaCompat(swarmRunStatusInputSchema) as Tool["inputSchema"],
        annotations: { readOnlyHint: true, destructiveHint: false, idempotentHint: true },
    },
    {
        name: "swarm_gate_decide",
        description: "Approve or reject a waiting Gate step in a Multi-Agent Swarm run (with optional revision feedback).",
        inputSchema: toJsonSchemaCompat(swarmGateDecideInputSchema) as Tool["inputSchema"],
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
            if (params.name === "skill_read_file") {
                if (!extraHandlers.skillReadFile) throw new Error("SKILLS_UNAVAILABLE");
                const parsed = skillReadFileInputSchema.parse(params.arguments ?? {});
                const result = await extraHandlers.skillReadFile(parsed, signal);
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
            if (params.name === "video_qc_inspect") {
                if (!extraHandlers.videoQcInspect) throw new Error("VIDEO_QC_UNAVAILABLE");
                const result = await extraHandlers.videoQcInspect(params.arguments ?? {}, signal);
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
            if (params.name === "swarm_store_list") {
                if (!extraHandlers.swarmStoreList) throw new Error("SWARM_UNAVAILABLE");
                const result = await extraHandlers.swarmStoreList(params.arguments ?? {}, signal);
                return { content: [{ type: "text", text: JSON.stringify(result) }] };
            }
            if(params.name==="episode_generate_batch"){
                if(!extraHandlers.batchLaunch)throw new Error("SWARM_UNAVAILABLE");
                const args=launchInput.parse(params.arguments);
                const data=await extraHandlers.batchLaunch(args,signal) as {revision:number;plans:Array<{id:string;episodes:unknown[]}>};
                return {content:[{type:"text",text:JSON.stringify({revision:data.revision,planId:args.planId,episodes:data.plans.find(p=>p.id===args.planId)?.episodes})}]};
            }
            if(params.name==="scene_select_version"){
                if(!extraHandlers.sceneSelect)throw new Error("SWARM_UNAVAILABLE");
                const result=await extraHandlers.sceneSelect({...chooseInput.parse(params.arguments),action:"select"},signal);
                return {content:[{type:"text",text:JSON.stringify(result)}]};
            }
            if(controls.includes(params.name)){
                if(!extraHandlers.controlProduction)throw new Error("SWARM_UNAVAILABLE");
                const data={...controlInput.parse(params.arguments),action:params.name.slice("production_".length)};
                const result=await extraHandlers.controlProduction(data,signal);
                return {content:[{type:"text",text:JSON.stringify(result)}]};
            }
            if(params.name==="scene_list"||params.name==="queue_list"){
                const scene=params.name==="scene_list";
                const handle=scene?extraHandlers.sceneList:extraHandlers.queueList;
                if(!handle)throw new Error("SWARM_UNAVAILABLE");
                const input=scene?swarmRunStatusInputSchema.parse(params.arguments):z.object({projectId:z.string().min(1)}).parse(params.arguments);
                const raw=await handle(input,signal) as {revision:number;plans:Array<{id:string;count:number;seconds:number;episodes:unknown[]}>};
                const result=scene?raw:{revision:raw.revision,plans:raw.plans.map(({id,count,seconds,episodes})=>({id,count,seconds,episodes}))};
                return {content:[{type:"text",text:JSON.stringify(result)}]};
            }
            if(params.name==="series_plan"){
                if(!extraHandlers.seriesPlan)throw new Error("SWARM_UNAVAILABLE");
                const result=await extraHandlers.seriesPlan(batchSchema.parse(params.arguments),signal);
                return {content:[{type:"text",text:JSON.stringify(result)}]};
            }
            if(params.name==="agent_list"){
                if(!extraHandlers.swarmTeam) throw new Error("SWARM_UNAVAILABLE");
                const args=z.object({projectId:z.string().min(1)}).parse(params.arguments);
                return {content:[{type:"text",text:JSON.stringify(await extraHandlers.swarmTeam(args,signal))}]};
            }
            if (params.name === "swarm_project_list") {
                if (!extraHandlers.swarmProjectList) throw new Error("SWARM_UNAVAILABLE");
                const data = await extraHandlers.swarmProjectList(params.arguments ?? {}, signal) as {projects:Record<string,unknown>[]};
                const result={projects:data.projects.map(({id,name,packId,packVersion,mode,runCount})=>({id,name,packId,packVersion,mode,runCount}))};
                return { content: [{ type: "text", text: JSON.stringify(result) }] };
            }
            if (params.name === "swarm_project_create") {
                if (!extraHandlers.swarmProjectCreate) throw new Error("SWARM_UNAVAILABLE");
                const parsed = swarmProjectCreateInputSchema.parse(params.arguments ?? {});
                const result = await extraHandlers.swarmProjectCreate(parsed, signal);
                return { content: [{ type: "text", text: JSON.stringify(result) }] };
            }
            if (params.name === "swarm_run_start") {
                if (!extraHandlers.swarmRunStart) throw new Error("SWARM_UNAVAILABLE");
                const parsed = swarmRunStartInputSchema.parse(params.arguments ?? {});
                const result = await extraHandlers.swarmRunStart(parsed, signal);
                return { content: [{ type: "text", text: JSON.stringify(result) }] };
            }
            if (params.name === "swarm_run_status") {
                if (!extraHandlers.swarmRunStatus) throw new Error("SWARM_UNAVAILABLE");
                const parsed = swarmRunStatusInputSchema.parse(params.arguments ?? {});
                const result = await extraHandlers.swarmRunStatus(parsed, signal);
                return { content: [{ type: "text", text: JSON.stringify(result) }] };
            }
            if (params.name === "swarm_gate_decide") {
                if (!extraHandlers.swarmGateDecide) throw new Error("SWARM_UNAVAILABLE");
                const parsed = swarmGateDecideInputSchema.parse(params.arguments ?? {});
                const result = await extraHandlers.swarmGateDecide(parsed, signal);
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
            if(/^(agent_list|queue_list|scene_|series_|episode_|production_|swarm_)/.test(params.name)){
                const code=error instanceof z.ZodError?"INVALID_INPUT":
                    error instanceof Error && /^[A-Z_]{3,64}$/.test(error.message)?error.message:"SWARM_COMMAND_FAILED";
                return {isError:true,content:[{type:"text",text:JSON.stringify({code})}]};
            }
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
            if(typeof body.error==="string" && /^[A-Z_]{3,64}$/.test(body.error))throw new Error(body.error);
            const err = body.error as { code?: string; message?: string } | undefined;
            throw new Error(err?.message ?? err?.code ?? "CANVAS_TOOL_FAILED");
        }
        return "result" in body ? body.result : body;
    }
    async function getJson(endpoint: string, signal?: AbortSignal) {
        const response = await fetch(new URL(endpoint, config.url), { method: "GET", signal });
        const body = await response.json() as Record<string, unknown>;
        if (!response.ok) {
            if(typeof body.error==="string" && /^[A-Z_]{3,64}$/.test(body.error))throw new Error(body.error);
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
            skillReadFile: (input, signal) => {
                const { id, path: relPath } = skillReadFileInputSchema.parse(input ?? {});
                return getJson(`/api/skills/${encodeURIComponent(id)}/file?path=${encodeURIComponent(relPath)}`, signal);
            },
            sfxList: (_input, signal) => getJson("/api/audio-library", signal),
            movieRender: (input, signal) => postJson("/api/movie/render", input, signal),
            videoQcInspect: (input, signal) => postJson("/api/qc/inspect", input, signal),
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
            swarmStoreList: (_input, signal) => getJson("/api/swarm-store/catalog", signal),
            batchLaunch:(input,signal)=>postJson("/api/swarm/projects/"+encodeURIComponent(launchInput.parse(input).projectId)+"/production",input,signal),
            sceneSelect:(input,signal)=>{
                const {projectId,runId}=chooseInput.parse(input);
                return postJson("/api/swarm/projects/"+encodeURIComponent(projectId)+"/runs/"+encodeURIComponent(runId)+"/scenes",input,signal);
            },
            controlProduction:(input,signal)=>postJson("/api/swarm/control",input,signal),
            sceneList:(input,signal)=>{
                const {projectId,runId}=swarmRunStatusInputSchema.parse(input);
                return getJson("/api/swarm/projects/"+encodeURIComponent(projectId)+"/runs/"+encodeURIComponent(runId)+"/scenes",signal);
            },
            queueList:(input,signal)=>getJson("/api/swarm/projects/"+encodeURIComponent((input as {projectId:string}).projectId)+"/production",signal),
            seriesPlan:async(input,signal)=>{
                const data=batchSchema.parse(input);
                const result=await postJson("/api/swarm/projects/"+encodeURIComponent(data.projectId)+"/production",{...data,action:"plan"},signal) as {revision:number};
                return {revision:result.revision,planId:data.commandId};
            },
            swarmTeam:(input,signal)=>getJson("/api/swarm/projects/"+encodeURIComponent((input as {projectId:string}).projectId)+"/team",signal),
            swarmProjectList: (_input, signal) => getJson("/api/swarm/projects", signal),
            swarmProjectCreate: (input, signal) => postJson("/api/swarm/projects", input, signal),
            swarmRunStart: (input, signal) => {
                const { projectId, ...rest } = swarmRunStartInputSchema.parse(input ?? {});
                return postJson(`/api/swarm/projects/${encodeURIComponent(projectId)}/runs`, rest, signal);
            },
            swarmRunStatus: (input, signal) => {
                const { projectId, runId } = swarmRunStatusInputSchema.parse(input ?? {});
                return getJson(`/api/swarm/projects/${encodeURIComponent(projectId)}/runs/${encodeURIComponent(runId)}`, signal);
            },
            swarmGateDecide: (input, signal) => {
                const { projectId, runId, ...rest } = swarmGateDecideInputSchema.parse(input ?? {});
                return postJson(`/api/swarm/projects/${encodeURIComponent(projectId)}/runs/${encodeURIComponent(runId)}/gate`, rest, signal);
            },
        },
    );
    await server.connect(new StdioServerTransport());
}
