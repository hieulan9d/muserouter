import { useState } from "react";
import { Settings2 } from "lucide-react";
import { toast } from "sonner";
import { Button } from "@infinite-canvas/plugin-sdk/ui/button";
import { Input } from "@infinite-canvas/plugin-sdk/ui/input";
import { Popover, PopoverContent, PopoverTrigger } from "@infinite-canvas/plugin-sdk/ui/popover";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@infinite-canvas/plugin-sdk/ui/select";
import { Switch } from "@infinite-canvas/plugin-sdk/ui/switch";
import type { AgentModelSettings, ReasoningEffort } from "@infinite-canvas/shared/model-execution";
import { reasoningEffortLabel } from "@workbench/components/text-settings-panel";
import { workbenchMessageOptions } from "@workbench/components/ui/sonner";
import { findGroupModel, updateChannels, useConfigStore } from "@workbench/stores/use-config-store";

/** Agent 模式的上下文上限与自动压缩设置，保存在所选文本模型上。 */
export function CreateAgentSettings() {
    const config = useConfigStore((state) => state.config);
    const target = findGroupModel(config, config.textModel);
    const settings = target?.model?.agentSettings;
    const [draft, setDraft] = useState<string | null>(null);
    const update = (patch: Partial<AgentModelSettings>) => {
        const current = useConfigStore.getState().config;
        if (!target?.model || current.textModel !== config.textModel) return;
        const name = target.model.name;
        void updateChannels(current.channels.map((channel) => channel.id !== target.channel.id ? channel : {
            ...channel, groups: channel.groups.map((group) => group.id !== target.group.id ? group : {
                ...group, models: group.models.map((model) => model.name !== name ? model : { ...model, agentSettings: { ...model.agentSettings, ...patch } }),
            }),
        })).catch(() => toast.error("Chưa lưu cài đặt model, vui lòng kiểm tra kết nối và thử lại.", { ...workbenchMessageOptions.error, id: "create-agent-model-save" }));
    };
    const efforts: ReasoningEffort[] = target?.model?.scriptId === "gemini-text" ? ["auto", "low", "medium", "high"] : ["auto", "low", "medium", "high", "xhigh"];
    const commit = (input: HTMLInputElement) => {
        if (Number.isFinite(input.valueAsNumber)) {
            const next = Math.max(1, Math.round(input.valueAsNumber));
            if (next !== settings?.contextWindow) update({ contextWindow: next });
        }
        setDraft(null);
    };
    return (
        <Popover>
            <PopoverTrigger asChild>
                <Button type="button" variant="ghost" size="icon-sm" aria-label="Cài đặt Agent" title="Ngữ cảnh, mức độ suy luận và tự động nén" disabled={!target?.model}><Settings2 className="size-4" /></Button>
            </PopoverTrigger>
            <PopoverContent side="top" align="start" sideOffset={6} className="w-72 space-y-3 p-3">
                <div className="space-y-2">
                    <div className="flex items-center justify-between gap-2">
                        <label htmlFor="create-agent-context-window" className="text-sm">Giới hạn ngữ cảnh</label>
                        <div className="flex gap-1">
                            <Button type="button" variant="ghost" size="xs" onClick={() => update({ contextWindow: 200000 })}>200k</Button>
                            <Button type="button" variant="ghost" size="xs" onClick={() => update({ contextWindow: 1000000 })}>1m</Button>
                        </div>
                    </div>
                    <Input
                        id="create-agent-context-window"
                        type="number"
                        min={1}
                        step={1}
                        value={draft ?? settings?.contextWindow ?? ""}
                        placeholder="Chưa đặt, không tự động nén"
                        onChange={(event) => {
                            const input = event.currentTarget;
                            setDraft(input.value);
                            if (!input.value && !input.validity.badInput) update({ contextWindow: undefined });
                            else if (input.valueAsNumber >= 1) update({ contextWindow: input.valueAsNumber });
                        }}
                        onBlur={(event) => commit(event.currentTarget)}
                        onKeyDown={(event) => { if (event.key === "Enter") commit(event.currentTarget); }}
                    />
                    <p className="text-[11px] leading-5 text-muted-foreground">Khi đạt 80% giới hạn sẽ tự động nén các đoạn hội thoại cũ hơn và giữ nguyên 2 lượt gần nhất; Token của yêu cầu nén cũng được ghi nhận trong phiên.</p>
                </div>
                <div className="flex items-center justify-between gap-3 text-sm">
                    <label htmlFor="create-agent-reasoning-effort">Mức độ suy luận</label>
                    <Select value={settings?.reasoningEffort ?? config.reasoningEffort} onValueChange={(value) => update({ reasoningEffort: value as ReasoningEffort })}>
                        <SelectTrigger id="create-agent-reasoning-effort" className="h-8 w-28"><SelectValue /></SelectTrigger>
                        <SelectContent position="popper" align="end" side="top">
                            {efforts.map((value) => <SelectItem key={value} value={value}>{reasoningEffortLabel(value)}</SelectItem>)}
                        </SelectContent>
                    </Select>
                </div>
                <p className="text-[11px] leading-5 text-muted-foreground">Chọn mức cụ thể sẽ yêu cầu bản tóm tắt suy luận của mô hình; "Tự động" không ép gửi reasoning để tương thích với cổng không hỗ trợ tham số này.</p>
                <label className="flex items-center justify-between gap-3 text-sm">
                    Tự động nén
                    <Switch
                        size="sm"
                        aria-label="Tự động nén"
                        checked={Boolean(settings?.contextWindow) && settings?.autoCompact !== false}
                        disabled={!settings?.contextWindow}
                        onCheckedChange={(autoCompact) => update({ autoCompact })}
                    />
                </label>
            </PopoverContent>
        </Popover>
    );
}
