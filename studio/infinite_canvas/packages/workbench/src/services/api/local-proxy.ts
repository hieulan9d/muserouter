import { parse } from "semver";
import { LOCAL_PROXY_PACKAGE, normalizeLocalProxyUrl } from "@workbench/stores/use-config-store";

/** The proxy answers its root path with its own identity payload, which doubles as a reachability check. */
export async function testLocalProxy(proxyUrl: string, signal: AbortSignal) {
    const base = normalizeLocalProxyUrl(proxyUrl);
    if (!base) throw new Error("Vui lòng nhập địa chỉ proxy cục bộ trước.");
    const response = await fetch(`${base}/`, { cache: "no-store", signal }).catch((cause) => {
        signal.throwIfAborted();
        throw new Error("Không thể kết nối tới proxy cục bộ, vui lòng chạy lệnh phía trên và kiểm tra lại địa chỉ proxy rồi thử lại.", { cause });
    });
    const data = response.ok ? await response.json().catch(() => null) : null;
    signal.throwIfAborted();
    const version = typeof data?.version === "string" ? parse(data.version) : null;
    if (data?.app !== "infinite-canvas" || data.proxy !== LOCAL_PROXY_PACKAGE || !version) throw new Error("Không thể kết nối tới proxy cục bộ, vui lòng đảm bảo lệnh đã chạy và địa chỉ được điền chính xác.");
    return `${LOCAL_PROXY_PACKAGE} v${version.major}.${version.minor}.${version.patch}`;
}
