import { FileText, FolderPlus, Group, Image as ImageIcon, Minus, Music2, Plus, Video } from "lucide-react";

import { NODE_SPECS } from "@infinite-canvas/shared/canvas/schema/node-specs";
import { registerNodeDefinitions } from "@workbench/lib/canvas/node-registry";
import { CanvasNodeType } from "@infinite-canvas/shared/canvas/schema/canvas";
import type { CanvasNodeDefinition, CanvasNodeResource, ReadonlyCanvasNode } from "@infinite-canvas/plugin-sdk";
import { canvasApply, nodeResources, nodeTools } from "@infinite-canvas/plugin-sdk/builtin";
import { hostActions, runNodeCommand } from "@workbench/lib/canvas/host-actions";
import { builtinPlugin } from "@workbench/lib/plugins/registry";
import { TextContent } from "./text";
import { ImageContent } from "./image";
import { MediaContent } from "./media";
import { GroupContent } from "./group";
import { registerBuiltinImageTools } from "./builtin-image-tools";
import { registerBuiltinMediaTools } from "./builtin-media-tools";
import { registerBuiltinNodeTools } from "./builtin-node-tools";
import { hasNodeMedia } from "@workbench/lib/media-source";

const iconClass = "size-4";

const BUILTIN_DEFINITIONS: CanvasNodeDefinition[] = ([
    { type: CanvasNodeType.Text, title: "Văn bản", description: "Kịch bản, câu quảng cáo, nội dung thương hiệu", icon: <FileText className={iconClass} />, Content: TextContent, contentOverflow: "visible", useBuiltinPanel: { mode: "text" }, autoOpenPanel: true },
    { type: CanvasNodeType.Image, title: "Ảnh", description: "Áp phích, minh họa, ảnh sản phẩm", icon: <ImageIcon className={iconClass} />, Content: ImageContent, contentOverflow: "visible", appearance: (node: ReadonlyCanvasNode) => node.metadata?.storageKey || node.metadata?.content ? { background: "transparent", border: "none", bottomGradient: false } : { background: "fill", border: "normal", bottomGradient: true }, minimapColor: "#10b981", keepAspectRatio: (node: ReadonlyCanvasNode) => !node.metadata?.freeResize, useBuiltinPanel: { mode: "image" } },
    { type: CanvasNodeType.Video, title: "Video", description: "Video ngắn, quảng cáo động, hoạt hình", icon: <Video className={iconClass} />, Content: MediaContent, appearance: (node: ReadonlyCanvasNode) => ({ background: hasNodeMedia(node) ? "transparent" : "fill", border: "normal", bottomGradient: !hasNodeMedia(node) }), minimapColor: "#f97316", keepAspectRatio: () => true, useBuiltinPanel: { mode: "video" } },
    { type: CanvasNodeType.Audio, title: "Âm thanh", description: "Lồng tiếng, âm nhạc, hiệu ứng âm thanh", icon: <Music2 className={iconClass} />, Content: MediaContent, appearance: (node: ReadonlyCanvasNode) => ({ background: "fill", border: "normal", bottomGradient: !hasNodeMedia(node) }), minimapColor: "#a855f7", useBuiltinPanel: { mode: "audio" } },
    { type: CanvasNodeType.Group, title: "Nhóm", description: "Gom nhiều node thành một nhóm", icon: <Group className={iconClass} />, Content: GroupContent, minimapColor: "#94a3b8" },
] satisfies Omit<CanvasNodeDefinition, "defaultSize">[]).map((def) => {
    const spec = NODE_SPECS[def.type];
    return { ...def, title: spec.title, defaultSize: { width: spec.width, height: spec.height }, defaultMetadata: spec.metadata };
});

let registered = false;
export function registerBuiltinNodes() {
    if (registered) return;
    registered = true;
    registerNodeDefinitions(BUILTIN_DEFINITIONS);
    registerBuiltinImageTools();
    registerBuiltinMediaTools();
    registerBuiltinNodeTools();
    for (const kind of ["text", "image", "video", "audio"] as const) builtinPlugin.extensions.contribute(nodeResources, {
        id: `builtin:${kind}-resource`,
        value: { resolve: (node, slotId): CanvasNodeResource | null => {
            if (node.type !== kind) return null;
            if (slotId !== undefined) {
                if (kind !== "image") return null;
                const image = node.metadata?.images?.find((item) => item.id === slotId);
                return image?.storageKey || image?.content ? { kind, storageKey: image.storageKey, url: image.content } : null;
            }
            if (kind === "text") return node.metadata?.content || node.metadata?.prompt ? { kind, text: node.metadata.content || node.metadata.prompt } : null;
            return node.metadata?.storageKey || node.metadata?.content ? { kind, storageKey: node.metadata.storageKey, url: node.metadata.content } : null;
        } },
    });
    builtinPlugin.extensions.contribute(nodeTools, { id: "builtin:text-save-asset", value: { resolve: (ctx) => ctx.node.type === CanvasNodeType.Text ? { title: "Lưu vào Tài sản", label: "Lưu tài sản", icon: <FolderPlus className={iconClass} />, run: () => hostActions.nodeSaveAsset({ nodeId: ctx.node.id }) } : null } });
    for (const direction of ["decrease", "increase"] as const) builtinPlugin.extensions.contribute(nodeTools, { id: `builtin:text-${direction}-font`, value: { resolve: (ctx) => {
        if (ctx.node.type !== CanvasNodeType.Text) return null;
        const decrease = direction === "decrease";
        const size = ctx.node.metadata?.fontSize || 14;
        return { title: decrease ? "Giảm cỡ chữ" : "Tăng cỡ chữ", label: decrease ? "Thu nhỏ" : "Phóng to", icon: decrease ? <Minus className={iconClass} /> : <Plus className={iconClass} />, run: runNodeCommand(ctx, canvasApply, { ops: [{ type: "update_node", id: ctx.node.id, metadata: { fontSize: decrease ? Math.max(10, size - 2) : Math.min(32, size + 2) } }] }) };
    } } });
}
