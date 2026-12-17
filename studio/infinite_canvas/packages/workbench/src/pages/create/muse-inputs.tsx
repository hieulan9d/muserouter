import { useEffect, useRef, useState } from "react";
import { ChevronDown, ChevronUp, FilePlus2, RefreshCw, X } from "lucide-react";
import { toast } from "sonner";
import { isMuseV2, museV2Plan, museV2Roles, type MuseBinding, type MuseRole } from "@infinite-canvas/shared/muse-v2";
import { ModelExecutionError } from "@infinite-canvas/shared/model-http";
import { channelWrites, findGroupModel, modelOptionName, type AiConfig } from "@workbench/stores/use-config-store";
import { channels } from "@workbench/services/channels/runtime";
import { uploadMediaFile } from "@workbench/services/file-storage";
import type { CreateMode } from "@workbench/services/create/logs";
import type { ReferenceImage } from "@workbench/types/image";
import type { MuseLocalReference } from "@workbench/types/media";
import { videoBindings } from "./muse-video-bindings";

const roleName: Record<MuseRole, string> = {
    reference: "Tham chiếu", first_frame: "Khung đầu", last_frame: "Khung cuối", character: "Nhân vật",
    wardrobe: "Trang phục", environment: "Bối cảnh", prop: "Đạo cụ", style: "Phong cách", motion: "Chuyển động",
    performance: "Diễn xuất", previous_video: "Nối clip trước", voice: "Giọng mẫu", dialogue: "Lời thoại", music: "Nhạc", sfx: "Hiệu ứng",
};

function move<T>(items: T[], index: number, delta: number) {
    const next = [...items];
    next.splice(index + delta, 0, ...next.splice(index, 1));
    return next;
}

export function useMuseInputs(type: CreateMode, config: AiConfig, images: ReferenceImage[], setImages: (next: ReferenceImage[]) => void,
    sessionId: string, page: { current: AbortController }) {
    const [media, setMedia] = useState<MuseLocalReference[]>([]);
    const [busy, setBusy] = useState(false);
    const [refresh, setRefresh] = useState(0);
    const [checked, setChecked] = useState<{ group: unknown; model: string; refresh: number; error: string }>();
    const picker = useRef<HTMLInputElement>(null);
    const importController = useRef<AbortController | undefined>(undefined);
    const video = type === "video";
    const model = video ? config.videoModel : type === "image" ? config.imageModel : "";
    const v2 = isMuseV2(model);
    const target = v2 ? findGroupModel(config, model) : undefined;
    const group = target?.group, channel = target?.channel;
    const clear = () => { importController.current?.abort(); setMedia([]); setBusy(false); };

    const previousSession = useRef(sessionId);
    useEffect(() => {
        if (previousSession.current !== sessionId) clear();
        previousSession.current = sessionId;
        return () => importController.current?.abort();
    }, [sessionId]);
    useEffect(() => {
        if (!v2 || !group || !channel) return;
        const controller = new AbortController();
        const signal = controller.signal;
        void (async () => {
            let error = "";
            try {
                await channelWrites.flush();
                signal.throwIfAborted();
                const names = await channels.verifiedMuseModels?.(channel, group, signal);
                if (!names?.includes(modelOptionName(model))) error = "Kênh chưa xác minh model V2. Chưa gửi lệnh.";
            } catch {
                error = "Không thể xác minh kênh V2. Kiểm tra kết nối hoặc cài đặt kênh.";
            }
            if (!signal.aborted) setChecked({ group, model, refresh, error });
        })();
        return () => controller.abort();
    }, [group, channel, model, refresh, v2]);

    const addMedia = async (files: File[]) => {
        if (busy || !files.length || !v2 || !video) return;
        const controller = new AbortController();
        importController.current = controller;
        const signal = AbortSignal.any([controller.signal, page.current.signal]);
        setBusy(true);
        try {
            const added: MuseLocalReference[] = [];
            for (const file of files) {
                const kind = file.type.startsWith("audio/") ? "audio" : file.type.startsWith("video/") ? "video" : undefined;
                if (!kind) throw new Error("type");
                const { storageKey } = await uploadMediaFile(file, "muse-ref", signal);
                added.push({ id: crypto.randomUUID(), storageKey, type: file.type, kind, name: file.name, museRole: "reference" });
            }
            if (!signal.aborted) setMedia(current => [...current, ...added]);
        } catch {
            if (!signal.aborted) toast.error("Chưa thêm được nhóm video/âm thanh. Kiểm tra định dạng và bộ nhớ.");
        } finally {
            if (!signal.aborted) setBusy(false);
        }
    };
    const videos = media.filter(item => item.kind === "video"), audios = media.filter(item => item.kind === "audio");
    const bindings: MuseBinding[] = video ? videoBindings(images, media, config.videoMode) :
        images.map((item, index) => ({ kind: "image", index, role: item.museRole ?? "reference", name: item.museName }));
    let error = "";
    if (busy) error = "Đang lưu tệp tham chiếu…";
    else if (media.length && !(v2 && video)) error = "Còn video hoặc âm thanh đã chọn. Chọn Muse Video 2 hoặc gỡ tệp.";
    else if (v2) {
        try {
            museV2Plan(modelOptionName(model), {
                images: images.map(item => item.storageKey || (item.dataUrl?.startsWith("data:") ? item.id : "")),
                videos: videos.map(item => item.storageKey), audios: audios.map(item => item.storageKey),
            }, { museReferences: bindings, size: video ? config.videoSize : config.size,
                ...(video ? { seconds: config.videoSeconds } : { count: config.count, background: config.background }) });
        } catch (cause) {
            error = cause instanceof ModelExecutionError ? cause.message : "Thiếu tệp hoặc vai trò tham chiếu không hợp lệ.";
        }
        if (!error) error = !group || !channel ? "Chưa cấu hình kênh V2." :
            checked?.group === group && checked.model === model && checked.refresh === refresh ? checked.error : "Đang xác minh model V2…";
    }
    const rows = [...images, ...media];
    const controls = !v2 && !media.length && !busy ? null : <div className="space-y-1 px-1 text-xs">
        <div className="flex flex-wrap items-center gap-2 text-muted-foreground">
            <span>{images.length} ảnh · {videos.length} video · {audios.length} âm thanh</span>
            {v2 && video ? <>
                <button type="button" className="inline-flex items-center gap-1 text-foreground" disabled={busy} onClick={() => picker.current?.click()}>
                    <FilePlus2 className="size-3.5" /> Thêm video / âm thanh
                </button>
                <input ref={picker} hidden multiple type="file" accept="video/*,audio/*" onChange={event => {
                    void addMedia(Array.from(event.target.files ?? [])); event.target.value = "";
                }} />
            </> : null}
            {v2 ? <button type="button" className="inline-flex items-center gap-1" onClick={() => setRefresh(n => n + 1)}>
                <RefreshCw className="size-3.5" /> Kiểm tra lại
            </button> : null}
            {media.length ? <button type="button" onClick={clear}>Gỡ video và âm thanh</button> : null}
        </div>
        {v2 && rows.length ? <details>
            <summary className="cursor-pointer">Nguồn, vai trò và thứ tự gửi · ảnh trước, sau đó video/âm thanh</summary>
            <div className="max-h-36 space-y-1 overflow-y-auto py-1">
                {rows.map((item, order) => {
                    const isMedia = "kind" in item;
                    const kind = isMedia ? item.kind : "image";
                    const index = isMedia ? order - images.length : order;
                    const shift = (delta: number) => isMedia ? setMedia(move(media, index, delta)) : setImages(move(images, index, delta));
                    const roles = museV2Roles[kind].filter(role => video || (role !== "first_frame" && role !== "last_frame"));
                    const role = bindings[order].role;
                    return <div key={item.id} className="flex items-center gap-1">
                        <span className="min-w-0 flex-1 truncate" title={item.name}>{order + 1}. {item.storageKey ? "Thư viện" : "Tệp"} · {item.name}</span>
                        <select className="max-w-[40%] rounded border bg-popover p-1 text-popover-foreground" aria-label={"Vai trò " + item.name}
                            value={role} onChange={event => {
                                const museRole = event.target.value as MuseRole;
                                if (isMedia) setMedia(media.map(ref => ref === item ? { ...ref, museRole } : ref));
                                else setImages(images.map(ref => ref === item ? { ...ref, museRole } : ref));
                            }}>
                            {!roles.includes(role) ? <option value={role}>Chọn lại vai trò</option> : null}
                            {roles.map(r => <option key={r} value={r}>{roleName[r]}</option>)}
                        </select>
                        <input aria-label={"Tên @ cho " + item.name} className="w-[20%] min-w-12 rounded border bg-popover p-1 text-popover-foreground"
                            value={item.museName ?? ""} placeholder="@tên" maxLength={64} onChange={event => {
                                const museName = event.target.value.replace(/^@/, "");
                                if (isMedia) setMedia(media.map(ref => ref === item ? { ...ref, museName } : ref));
                                else setImages(images.map(ref => ref === item ? { ...ref, museName } : ref));
                            }} />
                        <button type="button" disabled={!index} aria-label="Đưa lên" className="disabled:opacity-30" onClick={() => shift(-1)}><ChevronUp className="size-4" /></button>
                        <button type="button" disabled={index + 1 === (isMedia ? media : images).length} aria-label="Đưa xuống" className="disabled:opacity-30" onClick={() => shift(1)}><ChevronDown className="size-4" /></button>
                        <button type="button" aria-label={"Gỡ " + item.name} onClick={() => isMedia ? setMedia(media.filter(ref => ref !== item)) : setImages(images.filter(ref => ref !== item))}><X className="size-4" /></button>
                    </div>;
                })}
            </div>
            <p>Khi dùng @tên trong prompt, gán đúng tên ở đây. Tên chỉ liên kết tệp đầu vào, không chứng minh khóa nhân vật.</p>
            {audios.length ? <p>Chỉ làm tham chiếu, không đảm bảo giữ nguyên âm thanh hoặc khớp khẩu hình. Chỉ dùng giọng đã được phép.</p> : null}
        </details> : null}
        <p role="status" className="text-muted-foreground">{error || "Router xác nhận model. Từng tổ hợp còn được kiểm tra trước khi gửi."}</p>
    </div>;
    return { controls, error, media, clear, setMedia };
}
