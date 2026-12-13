import { useEffect, useState } from "react";
import { Dialog } from "radix-ui";
import { Button } from "@infinite-canvas/plugin-sdk/ui/button";
import { Input } from "@infinite-canvas/plugin-sdk/ui/input";
import type { SwarmCatalogEntry } from "@workbench/services/api/swarm";

export type SkillAccount = {
    email: string;
    items: Array<{ id: string; packId: string; bound: boolean; revoked: boolean }>;
};

type Order = { code: string; priceVnd: number; qrUrl: string; status: "pending" | "paid"; packId: string };

async function accountApi(action: "me" | "request" | "verify" | "activate" | "logout" | "orders" | `orders/${string}`, body?: Record<string, string>, signal?: AbortSignal) {
    const response = await fetch(`/api/swarm-store/account/${action}`, {
        method: body ? "POST" : "GET",
        cache: "no-store",
        signal,
        ...(body && { headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }),
    });
    if ((action === "me" || action === "logout") && response.status === 401) return null;
    const data = await response.json().catch(() => null);
    if (!response.ok || data?.ok === false) {
        const reason = typeof data?.error === "string" ? data.error : data?.error?.message;
        throw new Error(reason || `Không thể xử lý yêu cầu tài khoản (HTTP ${response.status}).`);
    }
    if (action === "me" && (!data?.email || !Array.isArray(data.items))) throw new Error("Không đọc được thư viện đã mua.");
    if (action === "verify" && !data?.email) throw new Error("Chưa xác nhận được email.");
    if (action === "activate" && !data?.licensed) throw new Error("Chưa xác nhận được quyền sử dụng Skill.");
    return data;
}

function validateOrder(order: Order, packId: string, code?: string) {
    if (!/^MSK[A-F0-9]{14}$/.test(order?.code) || (code && order.code !== code) || order.packId !== packId || !Number.isSafeInteger(order.priceVnd) || order.priceVnd <= 0
        || (order.status !== "paid" && (order.status !== "pending" || !/^https:\/\//i.test(order.qrUrl) || !URL.canParse(order.qrUrl)))) {
        throw new Error("Không đọc được đơn hàng. Hãy kiểm tra lại thư viện trước khi thanh toán.");
    }
    return order;
}

type Props = {
    open: boolean;
    onOpenChange: (open: boolean) => void;
    account: SkillAccount | null;
    onAccountChange: (account: SkillAccount | null) => void;
    packs: SwarmCatalogEntry[];
    checkout: SwarmCatalogEntry | null;
    onActivated: (pack: SwarmCatalogEntry) => void;
};

export function SkillLibrary({ open, onOpenChange, account, onAccountChange, checkout, packs, onActivated }: Props) {
    const [email, setEmail] = useState("");
    const [sent, setSent] = useState(false);
    const [code, setCode] = useState("");
    const [busy, setBusy] = useState(false);
    const [checking, setChecking] = useState(false);
    const [error, setError] = useState("");
    const [refresh, setRefresh] = useState(0);
    const [order, setOrder] = useState<Order | null>(null);
    const purchased = checkout && account?.items.some((item) => item.packId === checkout.id && !item.revoked);

    useEffect(() => {
        if (!open || !order || order.status !== "pending" || purchased || !account) return;
        const controller = new AbortController();
        const { signal } = controller;
        let timer: number;
        async function checkOrder(current: Order) {
            try {
                const result = await accountApi(`orders/${encodeURIComponent(current.code)}`, undefined, signal);
                if (signal.aborted) return;
                const updated = validateOrder(result, current.packId, current.code);
                if (updated.status === "paid") {
                    setError("");
                    setOrder(updated);
                    setRefresh((n) => n + 1);
                    return;
                }
            } catch {
                if (!signal.aborted) setError("Chưa kiểm tra được giao dịch. Hệ thống sẽ thử lại. Nếu đã chuyển khoản, vui lòng không chuyển lần nữa.");
            }
            if (!signal.aborted) timer = window.setTimeout(() => void checkOrder(current), 5000);
        }
        timer = window.setTimeout(() => void checkOrder(order), 5000);
        return () => { controller.abort(); window.clearTimeout(timer); };
    }, [open, order, purchased, account]);

    useEffect(() => {
        const controller = new AbortController();
        const { signal } = controller;
        setChecking(true);
        setError("");
        accountApi("me", undefined, signal)
            .then((result) => {
                if (signal.aborted) return;
                if (!result) setOrder(null);
                onAccountChange(result);
            })
            .catch((err) => {
                if (signal.aborted) return;
                onAccountChange(null);
                setOrder(null);
                setError(err.message);
            })
            .finally(() => { if (!signal.aborted) setChecking(false); });
        return () => controller.abort();
    }, [onAccountChange, refresh, open]);

    function resetLogin() {
        setEmail("");
        setCode("");
        setSent(false);
    }

    async function perform(action: "request" | "verify" | "logout" | "activate" | "orders", pack?: SwarmCatalogEntry) {
        if (busy || checking) return;
        setBusy(true);
        setError("");
        try {
            if (action === "request") {
                await accountApi("request", { email: email.trim() });
                setSent(true);
            } else if (action === "verify") {
                await accountApi("verify", { email: email.trim(), code: code.trim() });
                resetLogin();
                setRefresh((n) => n + 1);
            } else if (action === "logout") {
                await accountApi("logout", {});
                resetLogin();
                setOrder(null);
                onAccountChange(null);
            } else if (action === "orders" && pack) {
                const result = await accountApi("orders", { packId: pack.id });
                const created = validateOrder(result, pack.id);
                setOrder(created);
                if (created.status === "paid") setRefresh((n) => n + 1);
            } else if (pack) {
                await accountApi("activate", { packId: pack.id });
                setRefresh((n) => n + 1);
                setOrder(null);
                onOpenChange(false);
                onActivated(pack);
            }
        } catch (err) {
            setError(err instanceof Error ? err.message : String(err));
        } finally {
            setBusy(false);
        }
    }

    return (
        <Dialog.Root open={open} onOpenChange={(next) => {
            if (busy) return;
            if (!next) { resetLogin(); setOrder(null); setError(""); }
            onOpenChange(next);
        }}>
            <Dialog.Portal>
                <Dialog.Overlay className="fixed inset-0 z-[1100] bg-black/55" />
                <Dialog.Content className="thin-scrollbar fixed left-1/2 top-1/2 z-[1100] max-h-[85vh] w-[min(520px,calc(100vw-32px))] -translate-x-1/2 -translate-y-1/2 overflow-y-auto rounded-2xl border border-border bg-popover p-6 text-popover-foreground shadow-2xl">
                    <Dialog.Title className="text-base font-semibold">{checkout && !purchased ? `Mua Skill “${checkout.name}”` : "Skill đã mua"}</Dialog.Title>
                    <Dialog.Description className="mt-1 text-sm text-muted-foreground">
                        {account ? account.email : "Đăng nhập bằng email mua Skill. Bạn có thể dùng Skill miễn phí mà không cần đăng nhập."}
                    </Dialog.Description>
                    {checking ? (
                        <p role="status" className="mt-4 text-sm">Đang tải thư viện…</p>
                    ) : account && checkout && !purchased ? (
                        <div className="mt-4 space-y-3 text-sm">
                            <p>Trọn đời trên 1 máy · Cập nhật miễn phí</p>
                            {!order ? (
                                <>
                                    {checkout.pricing?.priceVnd ? <p>Giá niêm yết {checkout.pricing.priceVnd.toLocaleString("vi-VN")} ₫</p> : null}
                                    <p>Kiểm tra số tiền và người nhận trên ứng dụng ngân hàng trước khi chuyển khoản.</p>
                                    <Button size="sm" disabled={busy} onClick={() => void perform("orders", checkout)}>Tạo mã QR thanh toán</Button>
                                </>
                            ) : order.status === "paid" ? (
                                <p role="status">Đã thanh toán đơn {order.code}. Nếu Skill chưa xuất hiện, hãy tải lại thư viện.</p>
                            ) : (
                                <>
                                    <p className="font-semibold">Đơn {order.code} · {order.priceVnd.toLocaleString("vi-VN")} ₫</p>
                                    {checkout.pricing?.priceVnd && order.priceVnd !== checkout.pricing.priceVnd ? <p className="text-destructive">Giá đơn hàng khác giá niêm yết. Hãy xác nhận giá trước khi chuyển khoản.</p> : null}
                                    <img className="mx-auto max-h-[35vh] max-w-full rounded-lg bg-white object-contain" src={order.qrUrl} referrerPolicy="no-referrer" alt={`Mã QR thanh toán đơn ${order.code}`} onError={() => setError("Không tải được ảnh QR. Vui lòng kiểm tra kết nối.")} />
                                    <p>Quét mã bằng ứng dụng ngân hàng và giữ nguyên nội dung chuyển khoản.</p>
                                    <p className="text-xs text-muted-foreground" role="status">Đang chờ xác nhận. Nếu đóng cửa sổ này, bạn có thể kiểm tra lại trong Skill đã mua.</p>
                                </>
                            )}
                        </div>
                    ) : account ? (
                        <>
                            <p className="my-4 text-xs text-muted-foreground">Mỗi bản quyền dùng trọn đời trên một máy và được cập nhật miễn phí. Hãy kích hoạt trên máy bạn sẽ sử dụng.</p>
                            {!account.items.length && <p className="text-sm">Chưa có Skill nào cho email này.</p>}
                            {account.items.filter((item) => !checkout || checkout.id === item.packId).map((item) => {
                                const pack = packs.find((p) => p.id === item.packId && p.pricing?.type === "paid");
                                const available = pack && (!pack.comingSoon || pack.installed);
                                const status = item.revoked ? "Đã thu hồi" : !available ? "Chưa có trong danh mục hiện tại" : pack.licensed ? "Đã kích hoạt trên máy này" : item.bound ? "Đã gắn với một máy" : "Chưa gắn với máy";
                                return (
                                    <div key={item.id} className="flex flex-wrap items-center justify-between gap-2 border-t border-border py-3">
                                        <div className="min-w-0 break-words">
                                            <p className="text-sm font-medium">{pack?.name || item.packId}</p>
                                            <p className="text-xs text-muted-foreground">{status}</p>
                                        </div>
                                        {available && !item.revoked && !pack.licensed && (
                                            <Button size="sm" disabled={busy} onClick={() => void perform("activate", pack)}>
                                                {item.bound ? "Xác minh máy này" : "Kích hoạt trên máy này"}
                                            </Button>
                                        )}
                                    </div>
                                );
                            })}
                        </>
                    ) : (
                        <form className="mt-4 space-y-3" onSubmit={(e) => { e.preventDefault(); void perform(sent ? "verify" : "request"); }}>
                            <Input aria-label="Email mua Skill" type="email" autoComplete="email" placeholder="Email mua Skill" required disabled={busy || sent} value={email} onChange={(e) => setEmail(e.target.value)} />
                            {sent && (
                                <>
                                    <p className="text-xs text-muted-foreground">Nhập mã xác nhận gửi đến email trên. Kiểm tra cả thư rác nếu bạn chưa thấy mã.</p>
                                    <Input aria-label="Mã xác nhận" autoComplete="one-time-code" placeholder="Mã xác nhận" autoFocus required disabled={busy} value={code} onChange={(e) => setCode(e.target.value)} />
                                    <Button type="button" size="sm" variant="ghost" disabled={busy} onClick={() => { setSent(false); setCode(""); setError(""); }}>Đổi email hoặc gửi lại mã</Button>
                                </>
                            )}
                            <Button type="submit" size="sm" disabled={busy || !(sent ? code : email).trim()}>{sent ? "Đăng nhập" : "Gửi mã qua email"}</Button>
                        </form>
                    )}
                    {busy && <p className="mt-2 text-xs" role="status">Đang xử lý…</p>}
                    {error && <p className="mt-3 text-sm text-destructive" role="alert">{error}</p>}
                    <footer className="mt-5 flex flex-wrap justify-end gap-2">
                        {account && <Button size="sm" variant="ghost" disabled={busy || checking} onClick={() => void perform("logout")}>Đăng xuất</Button>}
                        {(account || error) && <Button size="sm" variant="outline" disabled={busy || checking} onClick={() => setRefresh((n) => n + 1)}>Tải lại thư viện</Button>}
                        <Dialog.Close asChild><Button size="sm" variant="outline" disabled={busy}>Đóng</Button></Dialog.Close>
                    </footer>
                </Dialog.Content>
            </Dialog.Portal>
        </Dialog.Root>
    );
}
