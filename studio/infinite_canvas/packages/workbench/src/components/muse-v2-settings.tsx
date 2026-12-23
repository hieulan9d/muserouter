import { museV2Ratio, museV2Ratios } from "@infinite-canvas/shared/muse-v2";
import type { AiConfig } from "@workbench/stores/use-config-store";

export function MuseV2Settings({ config, video, fixedRatio, onChange, className }: {
    config: AiConfig; video: boolean; fixedRatio?: string; className: string;
    onChange: (key: "size" | "background" | "count" | "videoSize" | "videoMode" | "videoSeconds", value: string) => void;
}) {
    const selected = fixedRatio || (video ? config.videoSize : config.size);
    let ratio = "";
    try { ratio = museV2Ratio(selected); } catch { /* an unsupported saved size must be explicitly corrected */ }
    return <div className={className} onMouseDown={event => event.stopPropagation()}>
        <div className="text-sm font-semibold">{video ? "Muse Video 2" : "Muse Image 2"}</div>
        <p className="text-xs text-muted-foreground">Thông số yêu cầu. Router chỉ gửi khi đã xác minh model và tổ hợp đầu vào. Không tự đổi model.</p>
        <fieldset disabled={Boolean(fixedRatio)} className="space-y-2">
            <legend className="text-xs">Tỉ lệ{ratio ? "" : " · vui lòng chọn lại"}</legend>
            <div className="grid grid-cols-3 gap-2">
                {museV2Ratios.map(value => <button type="button" key={value} aria-pressed={value === ratio}
                    className="rounded-md border px-2 py-1 text-sm hover:bg-accent aria-pressed:border-primary aria-pressed:bg-accent"
                    onClick={() => onChange(video ? "videoSize" : "size", value)}>{value}</button>)}
            </div>
        </fieldset>
        <p className="text-xs text-muted-foreground">{video
            ? "Không gửi tùy chọn âm thanh, watermark hoặc độ phân giải cũ: chưa xác minh trên V2."
            : "Mỗi lệnh một ảnh. Không áp dụng nền trong suốt, chất lượng hay độ phân giải cũ."}</p>
        {video ? <>
            <label className="flex items-center justify-between gap-3 text-sm">Đề nghị 4–30 giây (giới hạn Router, tùy tài khoản)
                <input type="number" min="4" max="30" step="1" required className="w-20 rounded-md border bg-transparent px-2 py-1"
                    value={config.videoSeconds} onChange={event => onChange("videoSeconds", event.target.value)} />
            </label>
            <label className="flex flex-wrap items-center gap-2 text-sm">Ảnh không gán vai trò
                <select className="min-w-0 rounded-md border bg-popover p-1 text-popover-foreground"
                    value={config.videoMode} onChange={event => onChange("videoMode", event.target.value)}>
                    <option value="frames">Ảnh 1: khung đầu, ảnh 2: khung cuối</option>
                    <option value="reference">Tất cả là ảnh tham chiếu</option>
                </select>
            </label>
        </> : <div className="flex flex-wrap gap-2">
            {config.count !== "1" ? <button type="button" className="rounded-md border p-2 text-sm" onClick={() => onChange("count", "1")}>Chuyển về 1 ảnh</button> : null}
            {config.background === "transparent" ? <button type="button" className="rounded-md border p-2 text-sm" onClick={() => onChange("background", "")}>Tắt nền trong suốt</button> : null}
        </div>}
    </div>;
}
