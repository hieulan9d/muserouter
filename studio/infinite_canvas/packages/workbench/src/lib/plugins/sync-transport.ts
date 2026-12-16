import { SyncTransportError, type PluginSyncProgress, type PluginSyncTransport, type SyncTransportProbe, type SyncTransportSession } from "@infinite-canvas/plugin-sdk";
import type { RegisteredContribution } from "@infinite-canvas/plugin-sdk/runtime";
import { PluginScope } from "@infinite-canvas/plugin-sdk/scope";
import { PluginError, pluginErrorMessages } from "@infinite-canvas/shared/plugins";
import { StorageError } from "@infinite-canvas/shared/storage-data";
import type { SyncConnectionConfig } from "@infinite-canvas/shared/workspace-config";
import { network } from "@workbench/services/network/runtime";
import { confirmSyncConnection, readSyncConnection, saveSyncConnection } from "@workbench/stores/use-workspace-config-store";
import { pluginRegistry } from "./registry";
import { getPluginPackageName } from "./runtime";

type Entry = RegisteredContribution<PluginSyncTransport>;
type Counts = { id: string; title: string; count: number }[];
const probeMethods = new Set(["GET", "HEAD", "OPTIONS", "MKCOL", "PROPFIND"]);

function packageName(entry: Entry) {
    return getPluginPackageName(entry.pluginId);
}

const blockedPath = (part: string) => !part || part === "." || part === ".." || /[/\\]/.test(part);

/** 每个驱动只能通过这次操作访问所选连接的目录，测试只取得目录状态。 */
function connectionOperation(config: SyncConnectionConfig, scope: PluginScope) {
    const url = URL.canParse(config.url) ? new URL(config.url) : null;
    const directory = Object.freeze(config.directory.split("/").filter(Boolean));
    if (!url || !["http:", "https:"].includes(url.protocol) || url.username || url.password || url.search || url.hash || directory.some(blockedPath)) throw new PluginError("PLUGIN_INVALID");
    const origin = url.origin;
    const base = url.href.replace(/\/+$/, "");
    const common = { url: config.url, directory, values: Object.freeze({ ...config.values }), signal: scope.signal };
    async function send(path: readonly string[], init: RequestInit, probe: boolean) {
        scope.assertActive();
        const method = (init.method ?? "GET").toUpperCase();
        const inside = directory.every((part, index) => part === path[index]);
        const ancestor = path.length <= directory.length && path.every((part, index) => part === directory[index]);
        if (path.some(blockedPath) || (probe ? !ancestor || !probeMethods.has(method) : !inside && !(ancestor && ["MKCOL", "PROPFIND"].includes(method)))) throw new PluginError("PLUGIN_INVALID");
        const target = base + "/" + path.map(encodeURIComponent).join("/");
        const mapped = network.url(target, "sync");
        if (network.kind === "server" && mapped === target && typeof location !== "undefined" && origin === location.origin) throw new PluginError("PLUGIN_INVALID");
        const signal = init.signal ? AbortSignal.any([scope.signal, init.signal]) : scope.signal;
        signal.throwIfAborted();
        const headers = new Headers(init.headers);
        const response = await fetch(mapped, { method, headers, body: init.body, cache: init.cache, signal, redirect: "manual", credentials: network.kind === "server" && mapped !== target ? "same-origin" : "omit" });
        signal.throwIfAborted();
        // 跳转一律停止，避免认证信息被带到其他地址；单独提示用户改填跳转后的地址。
        if (response.type === "opaqueredirect" || (response.status >= 300 && response.status < 400 && response.status !== 304)) {
            await response.body?.cancel();
            throw new SyncTransportError("REDIRECT", response.status ? `HTTP ${response.status}` : undefined);
        }
        if (mapped !== target && response.headers.get("x-canvas-sync-proxy") !== "1") {
            await response.body?.cancel();
            throw new PluginError("PLUGIN_OPERATION_FAILED");
        }
        if (!inside) {
            await response.body?.cancel();
            return new Response(null, { status: response.status });
        }
        return response;
    }
    const probe: SyncTransportProbe = { ...common, probe: (path, method, headers, signal) => scope.track(async () => {
        const response = await send(path, { method, headers, signal }, true);
        await response.body?.cancel();
        return response.status;
    }) };
    const session: SyncTransportSession = { ...common, request: (path, init) => scope.track(() => send(path, init, false)) };
    return { probe, session };
}

/** 由宿主的插件配置视图持有。目录、插件上下文和能力列表都不公开这份操作许可。 */
export function openSyncSettings(entry: Entry, view: PluginScope) {
    const check = () => { entry.assertActive(); view.assertActive(); };
    let running = false;
    const defaults = () => ({ url: "", directory: entry.value.defaultDirectory ?? "", values: Object.fromEntries(entry.value.fields.map(({ key }) => [key, ""])), lastSyncedAt: "" });
    return {
        async load() {
            return view.track(async () => {
                check();
                const saved = await readSyncConnection(entry.id, packageName(entry));
                check();
                if (!saved) return defaults();
                return { ...saved, values: Object.fromEntries(entry.value.fields.map(({ key }) => [key, saved.values[key] ?? ""])) };
            });
        },
        async run(action: "save" | "test" | "sync", input: SyncConnectionConfig, progress?: (event: PluginSyncProgress) => void): Promise<{ connection: SyncConnectionConfig; domains?: Counts }> {
            check();
            if (running) throw new PluginError("PLUGIN_CONFLICT");
            const config = structuredClone(input);
            if (Object.keys(config.values).some((key) => !entry.value.fields.some((field) => field.key === key))) throw new PluginError("PLUGIN_INVALID");
            const operation = new PluginScope();
            const source = AbortSignal.any([view.signal, entry.signal]);
            const cancel = () => operation.cancel();
            source.addEventListener("abort", cancel, { once: true });
            running = true;
            const execute = async () => {
                check();
                await saveSyncConnection(entry.id, packageName(entry), config);
                check();
                const saved = await readSyncConnection(entry.id, packageName(entry));
                check();
                if (!saved || saved.url !== config.url || saved.directory !== config.directory ||
                    Object.keys(saved.values).length !== Object.keys(config.values).length || Object.entries(config.values).some(([key, value]) => saved.values[key] !== value)) throw new PluginError("PLUGIN_CONFLICT");
                if (action === "save") return { connection: saved };
                const { probe, session } = connectionOperation(saved, operation);
                if (action === "test") {
                    await entry.value.test(probe);
                    check();
                    return { connection: saved };
                }
                const { syncWorkspaceData } = await import("@workbench/services/app-sync");
                const driver = await entry.value.open(session);
                check();
                const result = await syncWorkspaceData(driver, operation.signal, progress);
                check();
                await confirmSyncConnection(entry.id, packageName(entry), saved, result.syncedAt);
                check();
                return { connection: { ...saved, lastSyncedAt: result.syncedAt }, domains: result.domains };
            };
            const tracked = async () => {
                try { return await execute(); } finally { await operation.close(); }
            };
            try { return await view.track(() => pluginRegistry.track(entry, tracked)); }
            finally {
                source.removeEventListener("abort", cancel);
                await operation.close();
                running = false;
            }
        },
    };
}

export function syncStatusMessage(error: unknown) {
    const message = syncFailureMessage(error);
    // 插件可能自带 SDK 副本，按字段读取远端原因，不依赖 instanceof。
    const detail = error && typeof error === "object" && "detail" in error && typeof error.detail === "string" ? error.detail : "";
    return detail ? `${message} Nguyên nhân: ${detail}` : message;
}

function syncFailureMessage(error: unknown) {
    const code = error && typeof error === "object" && "code" in error ? error.code : null;
    switch (code) {
        case "REDIRECT": return "Địa chỉ API (Base URL) đã bị chuyển hướng, vui lòng nhập đầy đủ Địa chỉ API (Base URL) sau khi chuyển hướng.";
        case "AUTH": return "Xác thực thất bại, vui lòng kiểm tra tài khoản, mật khẩu và quyền truy cập thư mục.";
        case "DIRECTORY": return "Không thể tạo thư mục từ xa, vui lòng kiểm tra đường dẫn thư mục và quyền ghi.";
        case "TEST": return "Kiểm tra kết nối thất bại, vui lòng kiểm tra địa chỉ và quyền truy cập thư mục.";
        case "READ": return "Đọc tệp từ xa thất bại, vui lòng kiểm tra kết nối rồi thử lại.";
        case "WRITE": return "Tải lên thất bại, vui lòng kiểm tra dung lượng trống và quyền ghi.";
        case "REMOTE_CONFLICT": return "Thiết bị khác đã cập nhật danh sách từ xa. Vui lòng đồng bộ lại để hợp nhất nội dung mới nhất.";
        case "REVISION_UNAVAILABLE": return "Không thể xác nhận phiên bản của danh sách từ xa. Vui lòng kiểm tra dịch vụ đồng bộ có hỗ trợ ghi theo phiên bản và trình duyệt có quyền đọc thông tin phiên bản hay không.";
        case "PLUGIN_INVALID": return "Vui lòng kiểm tra Địa chỉ API (Base URL), thư mục từ xa và cài đặt kết nối.";
        case "STORAGE_CHAT_PROJECT_MISSING": case "STORAGE_WORK_TIME_MISSING": return new StorageError(code).message;
        case "STORAGE_INVALID": return "Đồng bộ chưa hoàn tất. Vui lòng bổ sung tệp gốc bị thiếu hoặc hỏng rồi thử lại. Nếu thư mục từ xa thuộc phiên bản cũ, hãy giữ lại thư mục cũ và dùng một thư mục trống mới.";
        case "PLUGIN_CONTRACT_MISMATCH": return "Plugin không hỗ trợ phiên bản dữ liệu này. Vui lòng giữ nguyên thư mục gốc và dùng plugin hỗ trợ phiên bản đó để đồng bộ lại.";
        case "PLUGIN_INACTIVE": case "PLUGIN_SCOPE_CLOSED": return "Plugin đang bật đã thay đổi trong lúc đồng bộ, vui lòng đồng bộ lại.";
        case "PLUGIN_CHAT_BUSY": return pluginErrorMessages.PLUGIN_CHAT_BUSY;
        case "PLUGIN_CONFLICT": return "Đồng bộ gặp xung đột. Vui lòng đợi cả hai bên lưu chỉnh sửa xong rồi thử lại; nếu đang chỉnh sửa tác phẩm độc lập hãy đóng trước. Nếu nội dung tệp ở hai bên khác nhau, hãy giữ cả hai bản gốc, nhập lại ở một bên và cập nhật tham chiếu.";
        case "STORAGE_UNAVAILABLE": return "Không thể đọc hoặc lưu dữ liệu cục bộ. Vui lòng đảm bảo không gian làm việc khả dụng, lưu thay đổi rồi thử lại.";
        default: return "Thao tác chưa hoàn tất, vui lòng kiểm tra kết nối, thư mục và dung lượng trống rồi thử lại.";
    }
}
