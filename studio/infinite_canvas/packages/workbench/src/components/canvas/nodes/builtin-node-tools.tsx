import { Hand, Info, MousePointerClick, RefreshCw, Trash2, Ungroup } from "lucide-react";
import type { NodeToolContribution } from "@infinite-canvas/plugin-sdk";
import { canvasApply, canvasDeleteNodes, canvasUngroupNodes, nodeRetry, nodeTools } from "@infinite-canvas/plugin-sdk/builtin";
import { CanvasNodeType } from "@infinite-canvas/shared/canvas/schema/canvas";
import { getNodeDefinition } from "@workbench/lib/canvas/node-registry";
import { hostActions, runNodeCommand } from "@workbench/lib/canvas/host-actions";
import { builtinPlugin } from "@workbench/lib/plugins/registry";

export function registerBuiltinNodeTools() {
    const tools: Array<[string, NodeToolContribution["resolve"]]> = [
        ["info", (ctx) => ({ title: "Xem thông tin node", label: "Thông tin", icon: <Info className="size-4" />, run: () => hostActions.nodeOpenInfo({ nodeId: ctx.node.id }) })],
        ["ungroup", (ctx) => ctx.node.type === CanvasNodeType.Group && getNodeDefinition(ctx.node.type) ? { title: "Hủy nhóm node", label: "Bỏ nhóm", icon: <Ungroup className="size-4" />, run: runNodeCommand(ctx, canvasUngroupNodes, { nodeIds: [ctx.node.id] }) } : null],
        ["delete", (ctx) => ({ title: "Xóa node", label: "Xóa", icon: <Trash2 className="size-4" />, danger: true, run: runNodeCommand(ctx, canvasDeleteNodes, { nodeIds: [ctx.node.id] }) })],
        ["retry", (ctx) => ctx.node.metadata?.status === "error" && getNodeDefinition(ctx.node.type) ? { title: "Tạo lại", label: "Thử lại", icon: <RefreshCw className="size-4" />, run: runNodeCommand(ctx, nodeRetry, { nodeId: ctx.node.id }) } : null],
        ["interaction-toggle", (ctx) => {
            const definition = getNodeDefinition(ctx.node.type);
            if (!definition?.interactionToggle || !ctx.node.metadata?.content || definition.forceInteractive?.(ctx.node)) return null;
            const interactive = Boolean(ctx.node.metadata.interactive);
            return {
                title: interactive ? "Hiện tại: Đang tương tác. Nhấn để chuyển về «Di chuyển» — kéo để di chuyển node" : "Hiện tại: Có thể di chuyển. Nhấn để chuyển sang «Tương tác» — thao tác nội dung bên trong node (như xoay ảnh toàn cảnh)",
                label: interactive ? "Di chuyển" : "Tương tác",
                icon: interactive ? <Hand className="size-4" /> : <MousePointerClick className="size-4" />,
                active: interactive,
                run: runNodeCommand(ctx, canvasApply, { ops: [{ type: "update_node", id: ctx.node.id, metadata: { interactive: !interactive } }] }),
            };
        }],
    ];
    const disposers = tools.map(([id, resolve]) => builtinPlugin.extensions.contribute(nodeTools, {
        id: `builtin:${id}`,
        value: { resolve: (ctx) => ctx.node.type === CanvasNodeType.Image || ctx.node.type === CanvasNodeType.Video || ctx.node.type === CanvasNodeType.Audio ? null : resolve(ctx) },
    }));
    return () => { for (const dispose of disposers) dispose(); };
}
