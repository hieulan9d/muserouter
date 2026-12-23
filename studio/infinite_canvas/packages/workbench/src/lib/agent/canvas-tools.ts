import { nanoid } from "nanoid";
import { tool, zodSchema, type ToolSet } from "ai";
import { useAgentStore } from "@workbench/stores/use-agent-store";
import { buildCanvasToolRequest } from "@infinite-canvas/shared/canvas/tools/operations";
import { compactCanvasState, nextCanvasX, readCanvasNodes, summarizeCanvasChanges, parseToolInput } from "@infinite-canvas/shared/canvas/tools/tools";
import { toolDescriptions, toolInputSchemas, toolNames, type ToolName } from "@infinite-canvas/shared/canvas/tools/schemas";
import { canvasToolError } from "@infinite-canvas/shared/canvas/tools/errors";
import type { CanvasAgentOp } from "@infinite-canvas/shared/canvas/tools/types";
import { fitNodeSize } from "@workbench/lib/canvas/canvas-node-size";
import { videoMetadata } from "@workbench/lib/canvas/canvas-node-factory";
import { isSiteTool, readViewImage, runSiteTool } from "./agent-site-tools";
import { createFilmmakingTools } from "./filmmaking-tools";
import { discoverAgentTools } from "./plugin-tools";
import { pluginProjectBinding } from "@workbench/lib/plugins/runtime";

function resolveCanvasNodeId(id: string, nodes: readonly { id: string }[]): string {
    if (!id || !nodes.length) return id;
    if (nodes.some((n) => n.id === id)) return id;
    const compact = id.replace(/_/g, "");
    const match = nodes.find((n) => n.id.replace(/_/g, "") === compact);
    return match ? match.id : id;
}

function resolveIdList(ids: unknown, nodes: readonly { id: string }[]): unknown {
    return Array.isArray(ids) ? ids.map((id) => typeof id === "string" ? resolveCanvasNodeId(id, nodes) : id) : ids;
}

function normalizeCanvasOp(op: Record<string, unknown>, nodes: readonly { id: string }[]): Record<string, unknown> {
    const next: Record<string, unknown> = { ...op };
    if (typeof next.id === "string" && next.type !== "add_node" && next.type !== "group_nodes") next.id = resolveCanvasNodeId(next.id, nodes);
    if (Array.isArray(next.ids)) next.ids = resolveIdList(next.ids, nodes);
    if (typeof next.nodeId === "string") next.nodeId = resolveCanvasNodeId(next.nodeId, nodes);
    if (Array.isArray(next.nodeIds)) next.nodeIds = resolveIdList(next.nodeIds, nodes);
    if (typeof next.groupId === "string") next.groupId = resolveCanvasNodeId(next.groupId, nodes);
    if (typeof next.fromNodeId === "string") next.fromNodeId = resolveCanvasNodeId(next.fromNodeId, nodes);
    if (typeof next.toNodeId === "string") next.toNodeId = resolveCanvasNodeId(next.toNodeId, nodes);
    if (Array.isArray(next.items)) {
        next.items = next.items.map((item) => item && typeof item === "object" && typeof (item as { id?: unknown }).id === "string"
            ? { ...(item as Record<string, unknown>), id: resolveCanvasNodeId((item as { id: string }).id, nodes) }
            : item);
    }
    return next;
}

function normalizeCanvasToolArgs(name: ToolName, args: Record<string, unknown>, nodes: readonly { id: string }[]): Record<string, unknown> {
    if (!nodes.length) return args;
    const next = { ...args };
    if (Array.isArray(next.ids)) next.ids = resolveIdList(next.ids, nodes);
    if (Array.isArray(next.nodeIds)) next.nodeIds = resolveIdList(next.nodeIds, nodes);
    if (Array.isArray(next.referenceNodeIds)) next.referenceNodeIds = resolveIdList(next.referenceNodeIds, nodes);
    if (typeof next.nodeId === "string") next.nodeId = resolveCanvasNodeId(next.nodeId, nodes);
    if (typeof next.groupId === "string") next.groupId = resolveCanvasNodeId(next.groupId, nodes);
    if (name === "canvas_apply_ops" && Array.isArray(next.ops)) {
        next.ops = next.ops.map((op) => op && typeof op === "object" ? normalizeCanvasOp(op as Record<string, unknown>, nodes) : op);
    }
    return next;
}

function abortableSleep(ms: number, signal?: AbortSignal): Promise<void> {
    if (signal?.aborted) return Promise.reject(signal.reason ?? new DOMException("Aborted", "AbortError"));
    return new Promise((resolve, reject) => {
        const timer = setTimeout(() => {
            signal?.removeEventListener("abort", onAbort);
            resolve();
        }, ms);
        const onAbort = () => {
            clearTimeout(timer);
            reject(signal?.reason ?? new DOMException("Aborted", "AbortError"));
        };
        signal?.addEventListener("abort", onAbort, { once: true });
    });
}

type StatusResultShape = {
    total?: number;
    summary?: { running?: number; queued?: number; succeeded?: number; failed?: number };
    tasks?: Array<{ id?: string; status?: string; kind?: string }>;
};

export async function executeCanvasTool(name: ToolName, input: unknown, projectId: string, signal?: AbortSignal) {
    signal?.throwIfAborted();
    const context = useAgentStore.getState().canvasContext;
    if (context?.snapshot.projectId !== projectId) throw new Error("CANVAS_CHANGED");
    const parsedArgs = parseToolInput(name, input) as Record<string, unknown>;
    const { snapshot } = context;
    const args = normalizeCanvasToolArgs(name, parsedArgs, snapshot.nodes);
    if (name === "canvas_get_state") return compactCanvasState(snapshot, args);
    if (name === "canvas_get_nodes") return readCanvasNodes(snapshot, (args as { ids: string[] }).ids);
    if (name === "generation_get_status") {
        const startedAt = Date.now();
        let latest = await runSiteTool(name, args, { canvasSnapshot: snapshot, signal }) as StatusResultShape;
        const hasPending = (res: StatusResultShape) => ((res?.summary?.running ?? 0) + (res?.summary?.queued ?? 0)) > 0;
        const hasPendingVideo = (res: StatusResultShape) => Boolean(res?.tasks?.some((t) => (t.status === "running" || t.status === "queued") && t.kind === "video"));
        const maxWaitMs = hasPendingVideo(latest) ? 180_000 : 90_000;
        while (hasPending(latest) && Date.now() - startedAt < maxWaitMs) {
            await abortableSleep(2500, signal);
            signal?.throwIfAborted();
            const liveContext = useAgentStore.getState().canvasContext;
            if (liveContext?.snapshot.projectId !== projectId) throw new Error("CANVAS_CHANGED");
            const liveArgs = normalizeCanvasToolArgs(name, parsedArgs, liveContext.snapshot.nodes);
            latest = await runSiteTool(name, liveArgs, { canvasSnapshot: liveContext.snapshot, signal }) as StatusResultShape;
        }
        return { ...latest, waitedMs: Date.now() - startedAt, allDone: !hasPending(latest) };
    }
    if (isSiteTool(name)) return runSiteTool(name, args, { canvasSnapshot: snapshot, signal });
    const request = buildCanvasToolRequest(name, args, snapshot, nanoid);
    const ops = request.input.ops as CanvasAgentOp[];
    const next = await context.applyOps(ops);
    signal?.throwIfAborted();
    if (useAgentStore.getState().canvasContext?.applyOps !== context.applyOps) throw new Error("CANVAS_CHANGED");
    useAgentStore.getState().setCanvasContext({ ...context, snapshot: next });
    return summarizeCanvasChanges(snapshot, next, ops);
}

export async function createCanvasTools(projectId: string, signal?: AbortSignal): Promise<ToolSet> {
    const builtins = Object.fromEntries(toolNames.map((name) => [name, tool({
        description: toolDescriptions[name],
        inputSchema: zodSchema(toolInputSchemas[name]),
        ...(name === "canvas_view_image" && {
            toModelOutput: async ({ output }: { output: unknown }) => {
                const { ok, result } = output as { ok: boolean; result?: { storageKey: string } };
                if (!ok || !result) return { type: "json" as const, value: output as never };
                const image = await readViewImage(result.storageKey);
                return { type: "content" as const, value: [{ type: "file" as const, mediaType: image.mimeType, data: { type: "data" as const, data: image.data } }] };
            },
        }),
        execute: async (input, { abortSignal }) => {
            try {
                return { ok: true, result: await executeCanvasTool(name, input, projectId, abortSignal) };
            } catch (error) {
                return { ok: false, error: canvasToolError(error) };
            }
        },
    })]));
    const filmmaking = createFilmmakingTools({
        projectId,
        onMovieRendered: async (result, meta) => {
            const current = useAgentStore.getState().canvasContext;
            if (!current || current.snapshot.projectId !== projectId) return;
            const id = `video-${nanoid()}`;
            const rawTitle = (result.title || meta.title || "Phim hoàn chỉnh").trim();
            const prefix = meta.source === "hyperframes" ? "🎞️" : "🎬";
            const title = (rawTitle.startsWith("🎬") || rawTitle.startsWith("🎞️")) ? rawTitle : `${prefix} ${rawTitle}`;
            const size = fitNodeSize(result.width || 1280, result.height || 720, 460, 460);
            const metadata = videoMetadata({
                url: result.url,
                storageKey: result.storageKey,
                width: result.width,
                height: result.height,
                bytes: result.bytes ?? 0,
                mimeType: "video/mp4",
                durationMs: result.durationSec ? Math.round(result.durationSec * 1000) : undefined,
            });
            const next = await current.applyOps([
                {
                    type: "add_node",
                    id,
                    nodeType: "video",
                    title,
                    width: size.width,
                    height: size.height,
                    position: { x: nextCanvasX(current.snapshot), y: 0 },
                    metadata,
                },
                { type: "select_nodes", ids: [id] },
            ]);
            if (useAgentStore.getState().canvasContext?.applyOps === current.applyOps) {
                useAgentStore.getState().setCanvasContext({ ...current, snapshot: next });
            }
            return { movieNodeId: id };
        },
    });
    const plugins = await discoverAgentTools(pluginProjectBinding?.projectId === projectId ? projectId : undefined, signal);
    return { ...builtins, ...filmmaking, ...Object.fromEntries(plugins.map(({ descriptor, inputSchema, execute }) => [descriptor.name, tool({
        description: descriptor.description, inputSchema: zodSchema(inputSchema),
        execute: async (input, { abortSignal }) => {
            try { return { ok: true, result: await execute(input, abortSignal) }; }
            catch (error) { return { ok: false, error: canvasToolError(error) }; }
        },
    })])) };
}
