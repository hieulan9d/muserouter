import { Brush, Camera, Upload, Copy, Download, FileText, FolderPlus, Grid2x2, Info, Lock, LockOpen, Maximize2, RefreshCw, Scissors, Trash2, ZoomIn } from "lucide-react";
import type { NodeToolContribution } from "@infinite-canvas/plugin-sdk";
import { canvasApply, nodePreviewImage, nodeRetry, nodeTools } from "@infinite-canvas/plugin-sdk/builtin";
import { CanvasNodeType } from "@infinite-canvas/shared/canvas/schema/canvas";
import { builtinPlugin } from "@workbench/lib/plugins/registry";
import { hasNodeMedia } from "@workbench/lib/media-source";
import { readNodeResource } from "@workbench/lib/canvas/node-registry";
import { hostActions, runNodeCommand } from "@workbench/lib/canvas/host-actions";

export function registerBuiltinImageTools() {
    const tools: Array<[string, NodeToolContribution["resolve"]]> = [
        ["info", (ctx) => ({ title: "Xem thông tin node", label: "Thông tin", icon: <Info className="size-4" />, run: () => hostActions.nodeOpenInfo({ nodeId: ctx.node.id }) })],
        ["delete", (ctx) => ({ title: "Xóa node", label: "Xóa", icon: <Trash2 className="size-4" />, danger: true, run: runNodeCommand(ctx, canvasApply, { ops: [{ type: "delete_node", ids: [ctx.node.id] }] }) })],
        ["retry", (ctx) => ctx.node.metadata?.status === "error" ? { title: "Tạo lại", label: "Thử lại", icon: <RefreshCw className="size-4" />, run: runNodeCommand(ctx, nodeRetry, { nodeId: ctx.node.id }) } : null],
        ["save-asset", (ctx) => readNodeResource(ctx.node, "render", ctx.scope)?.kind === "image" ? { title: "Lưu vào Tài sản", label: "Lưu tài sản", icon: <FolderPlus className="size-4" />, run: () => hostActions.nodeSaveAsset({ nodeId: ctx.node.id }) } : null],
        ["download", (ctx) => readNodeResource(ctx.node, "render", ctx.scope)?.kind === "image" ? { title: "Tải về ảnh", label: "Tải về", icon: <Download className="size-4" />, run: () => hostActions.nodeDownloadResource({ nodeId: ctx.node.id }) } : null],
        ["copy-prompt", (ctx) => readNodeResource(ctx.node, "render", ctx.scope)?.kind === "image" ? { title: "Sao chép prompt đã tạo ảnh này", label: "Sao chép prompt", icon: <Copy className="size-4" />, run: () => hostActions.nodeCopyPrompt({ nodeId: ctx.node.id }) } : null],
        ["reverse-prompt", (ctx) => readNodeResource(ctx.node, "render", ctx.scope)?.kind === "image" ? { title: "Tạo node văn bản suy ngược prompt", label: "Suy ngược prompt", icon: <FileText className="size-4" />, run: () => hostActions.nodeCreateImageReversePrompt({ nodeId: ctx.node.id }) } : null],
        ["replace", (ctx) => ({ title: `${hasNodeMedia(ctx.node) ? "Thay thế" : "Tải lên"} ảnh`, label: `${hasNodeMedia(ctx.node) ? "Thay thế" : "Tải lên"} ảnh`, icon: <Upload className="size-4" />, run: () => hostActions.canvasOpenMediaPicker({ nodeId: ctx.node.id }) })],
        ["resize", (ctx) => readNodeResource(ctx.node, "render", ctx.scope)?.kind === "image" ? {
            title: ctx.node.metadata?.freeResize ? "Chuyển sang khóa tỷ lệ" : "Chuyển sang tỷ lệ tự do",
            label: ctx.node.metadata?.freeResize ? "Tỷ lệ tự do" : "Khóa tỷ lệ",
            icon: ctx.node.metadata?.freeResize ? <LockOpen className="size-4" /> : <Lock className="size-4" />,
            active: Boolean(ctx.node.metadata?.freeResize), defaultVisible: false,
            run: () => hostActions.nodeSetImageFreeResize({ nodeId: ctx.node.id, freeResize: !ctx.node.metadata?.freeResize }),
        } : null],
        ["mask", (ctx) => readNodeResource(ctx.node, "render", ctx.scope)?.kind === "image" ? { title: "Thêm mặt nạ để chỉnh sửa cục bộ", label: "Chỉnh cục bộ", icon: <Brush className="size-4" />, run: () => hostActions.nodeOpenImageEditor({ nodeId: ctx.node.id, tool: "mask" }) } : null],
        ["crop", (ctx) => readNodeResource(ctx.node, "render", ctx.scope)?.kind === "image" ? { title: "Cắt ảnh và tạo node mới", label: "Cắt ảnh", icon: <Scissors className="size-4" />, run: () => hostActions.nodeOpenImageEditor({ nodeId: ctx.node.id, tool: "crop" }) } : null],
        ["split", (ctx) => readNodeResource(ctx.node, "render", ctx.scope)?.kind === "image" ? { title: "Tách ảnh theo hàng và cột", label: "Tách ảnh", icon: <Grid2x2 className="size-4" />, run: () => hostActions.nodeOpenImageEditor({ nodeId: ctx.node.id, tool: "split" }) } : null],
        ["upscale", (ctx) => readNodeResource(ctx.node, "render", ctx.scope)?.kind === "image" ? { title: "Phóng to độ phân giải ảnh", label: "Phóng to", icon: <ZoomIn className="size-4" />, run: () => hostActions.nodeOpenImageEditor({ nodeId: ctx.node.id, tool: "upscale" }) } : null],
        ["angle", (ctx) => readNodeResource(ctx.node, "render", ctx.scope)?.kind === "image" ? { title: "Tạo nhiều góc nhìn", label: "Đa góc nhìn", icon: <Camera className="size-4" />, defaultVisible: false, run: () => hostActions.nodeOpenImageEditor({ nodeId: ctx.node.id, tool: "angle" }) } : null],
        ["view", (ctx) => readNodeResource(ctx.node, "render", ctx.scope)?.kind === "image" ? { title: "Xem chi tiết ảnh", label: "Xem ảnh lớn", icon: <Maximize2 className="size-4" />, run: runNodeCommand(ctx, nodePreviewImage, { nodeId: ctx.node.id }) } : null],
    ];
    const disposers = tools.map(([id, resolve]) => builtinPlugin.extensions.contribute(nodeTools, {
        id: `builtin:image-${id}`,
        value: { resolve: (ctx) => ctx.node.type === CanvasNodeType.Image ? resolve(ctx) : null },
    }));
    return () => { for (const dispose of disposers) dispose(); };
}
