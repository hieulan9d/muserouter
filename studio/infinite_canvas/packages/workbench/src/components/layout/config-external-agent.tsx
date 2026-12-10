import { useEffect, useState } from "react";
import { Button } from "@infinite-canvas/plugin-sdk/ui/button";
import { Copy } from "lucide-react";

import { AgentBeam } from "@workbench/components/agent/agent-beam";
import { storage } from "@workbench/services/storage/runtime";
import { useCopyText } from "@workbench/hooks/use-copy-text";
import { useCanvasMcpStore } from "@workbench/stores/use-canvas-mcp-store";
import "./config-network.css";

const agentCommand = "npx -y @basketikun/infinite-canvas@latest serve";
const npxMcp = { command: "npx", args: ["-y", "@basketikun/infinite-canvas@latest", "mcp"] };

export function ConfigExternalAgent() {
    const copyText = useCopyText();
    const connected = useCanvasMcpStore((state) => state.connected);
    const enabled = useCanvasMcpStore((state) => state.enabled);
    const error = useCanvasMcpStore((state) => state.error);
    const [mcp, setMcp] = useState(npxMcp);
    useEffect(() => { if (storage.kind === "server") void fetch("/config").then((response) => response.json()).then((config) => { if (config.mcp) setMcp(config.mcp); }); }, []);
    const mcpConfig = JSON.stringify({ mcpServers: { "infinite-canvas": mcp } }, null, 2);
    const status = connected ? "Kết nối Agent đã sẵn sàng" : enabled && !error ? "Đang kết nối…" : "Chưa kết nối";

    if (storage.kind !== "server") return (
        <div className="agent-connection settings-network generation-workspace-controls flex flex-col gap-4">
            <AgentBeam />
            <p className="text-muted-foreground">Các trợ lý AI (Antigravity, Claude, Cursor...) chỉ điều khiển được phiên bản bảng vẽ cục bộ. Hãy chạy lệnh bên dưới trên máy, mở địa chỉ hiển thị rồi vào "Cài đặt → Agent & MCP".</p>
            <div className="flex min-w-0 items-start gap-1">
                <span className="min-w-0"><code className="break-all">{agentCommand}</code></span>
                <Button type="button" variant="ghost" size="xs" className="settings-command-copy" title="Sao chép lệnh khởi chạy" aria-label="Sao chép lệnh khởi chạy" onClick={() => void copyText(agentCommand, "Đã sao chép lệnh khởi chạy")}><Copy aria-hidden className="size-3.5" /></Button>
            </div>
            <p className="text-muted-foreground">Yêu cầu Node.js 22+ trên máy. Dữ liệu dự án cục bộ được lưu trực tiếp trong thư mục trên ổ đĩa.</p>
        </div>
    );
    return (
        <div className="agent-connection settings-network generation-workspace-controls flex flex-col gap-4">
            <AgentBeam />
            <div className="flex flex-wrap items-center justify-between gap-2">
                <p role="status" className={`flex items-center gap-2 font-medium ${connected ? "text-emerald-600 dark:text-emerald-400" : enabled && !error ? "text-amber-600 dark:text-amber-400" : "text-muted-foreground"}`}>
                    <span className={`size-2 rounded-full ${connected ? "bg-emerald-500" : enabled && !error ? "animate-pulse bg-amber-500" : "bg-muted-foreground/50"}`} />
                    {status}
                </p>
                <div className="flex gap-1">
                    <Button type="button" variant="ghost" size="sm" onClick={() => copyText(`Hãy kết nối MCP tới Muse Studio Infinite Canvas tại ${window.location.origin}. Dịch vụ cục bộ đã chạy sẵn, dùng cấu hình mcpServers sau:\n${mcpConfig}\nSau đó gọi canvas_get_state để xác nhận bảng vẽ.`, "Đã sao chép hướng dẫn, hãy dán cho AI của bạn")}><Copy aria-hidden className="size-4" />Sao chép hướng dẫn cấu hình</Button>
                    <Button type="button" variant="ghost" size="sm" aria-label={connected ? "Ngắt kết nối" : "Kết nối"} onClick={() => connected ? useCanvasMcpStore.getState().disconnect() : useCanvasMcpStore.getState().connect()}>{connected ? "Ngắt kết nối" : "Kết nối"}</Button>
                </div>
            </div>
            {error && <div role="alert" className="text-sm text-red-600 dark:text-red-400">{error}</div>}
            <p className="text-muted-foreground">Thêm cấu hình MCP bên dưới vào trợ lý AI (Antigravity / Claude / Cursor), tải lại trợ lý AI và giữ cửa sổ bảng vẽ này đang mở.</p>
            <section className="flex min-w-0 flex-col gap-2" aria-labelledby="local-agent-manual-setup">
                <div className="flex items-center justify-between gap-2">
                    <h3 id="local-agent-manual-setup" className="text-sm font-semibold">Cấu hình thủ công</h3>
                    <Button type="button" variant="ghost" size="xs" onClick={() => void copyText(mcpConfig, "Đã sao chép cấu hình MCP")}><Copy aria-hidden className="size-3.5" />Sao chép JSON</Button>
                </div>
                <pre className="whitespace-pre-wrap break-all text-xs leading-5">{mcpConfig}</pre>
                <p className="text-muted-foreground">Yêu cầu Node.js 22+ trên máy. Khi chạy trực tiếp, bạn cũng có thể dùng cấu hình MCP hiển thị ở terminal.</p>
            </section>
        </div>
    );
}
