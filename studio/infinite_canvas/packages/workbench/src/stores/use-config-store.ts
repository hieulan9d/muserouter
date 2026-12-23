import { StorageError } from "@infinite-canvas/shared/storage-data";
import { useMemo } from "react";
import { create } from "zustand";
import { createJSONStorage, persist } from "zustand/middleware";
import { nanoid } from "nanoid";
import { toast } from "sonner";

import { createSettingsWriter } from "@workbench/utils/settings-writer";
import { channels } from "@workbench/services/channels/runtime";
import { defaultCallScriptId } from "@workbench/lib/model-utils";
import { defaultGenerationOptions, normalizeGenerationOptions, type GenerationOptions } from "@workbench/lib/generation-options";
import { workbenchMessageOptions } from "@workbench/components/ui/sonner";
import { listCallScripts } from "./use-call-script-store";
import type { ModelChannel, ModelGroup, ChannelModel } from "@infinite-canvas/shared/channels";
import type { CallScript, ModelCapability } from "@infinite-canvas/shared/models";
import type { AgentModelSettings, ModelCall, ReasoningEffort } from "@infinite-canvas/shared/model-execution";

export type AiConfig = {
    agentSettings?: AgentModelSettings;
    channelMode: "remote" | "local";
    baseUrl: string;
    apiKey: string;
    channels: ModelChannel[];
    model: string;
    imageModel: string;
    videoModel: string;
    textModel: string;
    audioModel: string;
    audioVoice: string;
    audioFormat: string;
    audioSpeed: string;
    audioInstructions: string;
    videoSize: string;
    videoSeconds: string;
    vquality: string;
    videoGenerateAudio: string;
    videoWatermark: string;
    videoMode: string;
    systemPrompt: string;
    reasoningEffort: ReasoningEffort;
    models: string[];
    quality: string;
    size: string;
    background: string;
    count: string;
    canvasImageCount: string;
    proxyEnabled: boolean;
    proxyUrl: string;
    autoFocusOnSelect: boolean;
    generationOptions: GenerationOptions;
};

export const CONFIG_STORE_KEY = "infinite-canvas-v1:ai_config_store";
const GROUP_MODEL_SEPARATOR = "::";
const MUSE_DEFAULT_BASE_URL = "http://127.0.0.1:18610/v1";
const MUSE_DEFAULT_API_KEY = "sk-muse2api-local-secret";
export const LOCAL_PROXY_PACKAGE = "@basketikun/canvas-proxy";
export const DEFAULT_LOCAL_PROXY_URL = "http://127.0.0.1:23210";

export const defaultMuseChannels: ModelChannel[] = [
    {
        id: "muse-local",
        name: "Muse AI (muserouter)",
        baseUrl: MUSE_DEFAULT_BASE_URL,
        groups: [
            {
                id: "muse-default",
                name: "Muse AI Only",
                apiKey: MUSE_DEFAULT_API_KEY,
                hasApiKey: true,
                models: [
                    { name: "muse-image", capability: "image", scriptId: "muse-image" },
                    { name: "muse-video", capability: "video", scriptId: "muse-video" },
                    { name: "muse-image-2.0", capability: "image", scriptId: "muse-image" },
                    { name: "muse-video-2.0", capability: "video", scriptId: "muse-video" },
                    { name: "muse-chat", capability: "text", scriptId: "openai-chat-text" },
                ],
            },
        ],
    },
];

export const defaultConfig: AiConfig = {
    channelMode: "local",
    baseUrl: MUSE_DEFAULT_BASE_URL,
    apiKey: MUSE_DEFAULT_API_KEY,
    channels: defaultMuseChannels,
    model: "muse-default::muse-image",
    imageModel: "muse-default::muse-image",
    videoModel: "muse-default::muse-video",
    textModel: "muse-default::muse-chat",
    audioModel: "",
    audioVoice: "alloy",
    audioFormat: "mp3",
    audioSpeed: "1",
    audioInstructions: "",
    videoSize: "16:9",
    videoSeconds: "5",
    vquality: "720",
    videoGenerateAudio: "true",
    videoWatermark: "false",
    videoMode: "frames",
    systemPrompt: "",
    reasoningEffort: "auto",
    models: [],
    quality: "auto",
    size: "1536x864",
    background: "",
    count: "1",
    canvasImageCount: "1",
    proxyEnabled: false,
    proxyUrl: DEFAULT_LOCAL_PROXY_URL,
    autoFocusOnSelect: false,
    generationOptions: defaultGenerationOptions,
};

type ConfigStore = {
    config: AiConfig;
    isConfigOpen: boolean;
    configSelection: { tab: string; channelId?: string; groupId?: string };
    configModel: string | null;
    autoFetchGroupId: string | null;
    shouldPromptContinue: boolean;
    updateConfig: <K extends Exclude<keyof AiConfig, "channels">>(key: K, value: AiConfig[K]) => void;
    isAiConfigReady: (config: AiConfig, model: string) => boolean;
    openConfigDialog: (shouldPromptContinue?: boolean, tab?: string, model?: string) => void;
    setConfigDialogOpen: (isOpen: boolean) => void;
    clearPromptContinue: () => void;
};

export function boolConfig(value: string, fallback: boolean) {
    return value ? value === "true" : fallback;
}

export function findModelGroup(channels: ModelChannel[], groupId: string) {
    for (const channel of channels) {
        const group = channel.groups.find((item) => item.id === groupId);
        if (group) return { channel, group };
    }
}

export function findGroupModel(config: AiConfig, value: string) {
    const decoded = decodeGroupModel(value);
    if (decoded) {
        const target = findModelGroup(config.channels, decoded.groupId);
        return target && { ...target, model: target.group.models.find((item) => item.name === decoded.model) };
    }
    const matches = config.channels.flatMap((channel) => channel.groups.flatMap((group) => group.models.filter((model) => model.name === value).map((model) => ({ channel, group, model }))));
    return matches.length === 1 ? matches[0] : undefined;
}

export function modelCapabilityOf(config: AiConfig, value: string): ModelCapability | undefined {
    return findGroupModel(config, value)?.model?.capability;
}

export function resolveModelForCapability(config: AiConfig, currentModel: string | undefined, capability: ModelCapability) {
    const defaultModel = capability === "image" ? config.imageModel : capability === "video" ? config.videoModel : capability === "audio" ? config.audioModel : config.textModel;
    for (const model of [currentModel, defaultModel]) {
        if (!model) continue;
        const configuredCapability = modelCapabilityOf(config, model);
        // Keep unavailable selections visible so the readiness check blocks the
        // request. Only a known capability switch may choose another model.
        if (!configuredCapability || configuredCapability === capability) return model;
    }
    return "";
}

export function selectableModelsByCapability(config: AiConfig, capability?: ModelCapability) {
    if (!capability) return config.models;
    return config.channels.flatMap((channel) => channel.groups.flatMap((group) => group.models.filter((model) => model.capability === capability).map((model) => encodeGroupModel(group.id, model.name))));
}

export function getModelConfigIssue(config: AiConfig, value: string, scripts: CallScript[] = listCallScripts(), requestedScriptId?: string) {
    const decoded = decodeGroupModel(value);
    const name = modelOptionName(value);
    const { channel, group, model } = findGroupModel(config, value) || {};
    const scriptId = requestedScriptId ?? (model && (model.scriptId ?? defaultCallScriptId(model.name, model.capability)));
    const script = scripts.find((item) => item.id === scriptId);
    let reason: string;
    if (!value) reason = "modelRequired";
    else if (decoded && !group) reason = "groupUnavailable";
    else if (!channel || !group || !model) reason = "modelUnavailable";
    else if (!channel.baseUrl) reason = "baseUrlRequired";
    else if (!group.apiKey && !group.hasApiKey) reason = "apiKeyRequired";
    else if (!scriptId) reason = "scriptRequired";
    else if (!script) reason = "scriptUnavailable";
    else if (script.capability !== model.capability) reason = "scriptCapabilityMismatch";
    else if (!script.source) reason = "scriptEmpty";
    else return null;
    return { message: ({ "modelRequired": "Chưa chọn mô hình, vui lòng đóng Cài đặt, chọn mô hình trong bảng tạo rồi gửi lại.", "groupUnavailable": `Kênh hoặc nhóm trước đó của mô hình "${name}" không còn tồn tại, vui lòng chọn lại trong bảng tạo.`, "modelUnavailable": `Nhóm hiện tại không xác định được mô hình "${name}", vui lòng thêm mô hình này hoặc chọn lại mô hình thuộc nhóm tương ứng trong bảng tạo.`, "baseUrlRequired": `Kênh "${channel?.name}" chưa điền Địa chỉ API (Base URL), vui lòng chỉnh sửa kênh này và điền Địa chỉ API (Base URL).`, "apiKeyRequired": `Nhóm "${group?.name}" chưa điền API Key, vui lòng chỉnh sửa nhóm này và điền API Key.`, "scriptRequired": `Mô hình "${name}" chưa chọn giao thức gọi, vui lòng chọn trong Cài đặt kênh.`, "scriptUnavailable": `Giao thức gọi đã chọn của mô hình "${name}" đã bị xóa hoặc không khả dụng, vui lòng chọn lại trong Cài đặt kênh.`, "scriptCapabilityMismatch": `Giao thức gọi đã chọn của mô hình "${name}" không khớp với mục đích sử dụng của mô hình, vui lòng chọn lại trong Cài đặt kênh.`, "scriptEmpty": `Giao thức gọi đã chọn của mô hình "${name}" không có nội dung, vui lòng chọn lại hoặc bổ sung tập lệnh gọi.` } as Record<string, string>)[reason], channelId: channel?.id, groupId: group?.id };
}

export const useConfigStore = create<ConfigStore>()(persist(
    (set) => ({
        config: defaultConfig,
        isConfigOpen: false,
        configSelection: { tab: "builtin:channels" },
        configModel: null,
        autoFetchGroupId: null,
        shouldPromptContinue: false,
        updateConfig: (key, value) => set((state) => ({ config: { ...state.config, [key]: value } })),
        isAiConfigReady: (config, model) => !getModelConfigIssue(config, model),
        openConfigDialog: (shouldPromptContinue = false, tab = "builtin:channels", configModel: string | null = null) => set({ isConfigOpen: true, shouldPromptContinue, configSelection: { tab }, configModel }),
        setConfigDialogOpen: (isConfigOpen) => set({ isConfigOpen, configModel: null }),
        clearPromptContinue: () => set({ shouldPromptContinue: false }),
    }),
    {
        name: CONFIG_STORE_KEY,
        storage: createJSONStorage(() => localStorage),
        version: 3,
        partialize: (state) => ({ config: { ...state.config, channels: [], models: [], apiKey: "", baseUrl: "" } }),
        merge: (persisted, current) => ({ ...current, config: { ...defaultConfig, ...(persisted as Pick<ConfigStore, "config"> | undefined)?.config, channels: [], models: [] } }),
    },
));

export function useEffectiveConfig() {
    const config = useConfigStore((state) => state.config);
    return useMemo(() => ({ ...config, channelMode: "local" as const }), [config]);
}

/**
 * Strictly enforce Muse-only models (muse-image, muse-video, muse-chat / muse-*).
 */
export function normalizeChannelModels(models: ChannelModel[]): ChannelModel[] {
    const seen = new Set<string>();
    return models.filter((model) => {
        const lower = model.name.trim().toLowerCase();
        if (model.capability === "image" && lower !== "muse-image" && model.name !== "muse-image-2.0") return false;
        if (model.capability === "video" && lower !== "muse-video" && model.name !== "muse-video-2.0") return false;
        if ((lower === "muse-video-2.0" || lower === "muse-image-2.0") && lower !== "muse-" + model.capability + "-2.0") return false;
        if (model.capability === "text" && !lower.startsWith("muse-")) return false;
        if (seen.has(model.name)) return false;
        seen.add(model.name);
        return true;
    }).map((model) => ({
        ...model,
        scriptId: model.capability === "image" ? "muse-image" : model.capability === "video" ? "muse-video" : (model.scriptId ?? defaultCallScriptId(model.name, model.capability)),
    }));
}

export function createModelGroup({ id = nanoid(), name = "Nhóm mới", apiKey = "", hasApiKey = false, models = [] }: Partial<ModelGroup> = {}): ModelGroup {
    return { id, name, apiKey, hasApiKey, models: normalizeChannelModels(models) };
}

export function createModelChannel({ id = nanoid(), name = "Kênh mới", baseUrl = "", groups = [] }: Partial<ModelChannel> = {}): ModelChannel {
    return { id, name, baseUrl, groups: groups.map(createModelGroup) };
}

export function encodeGroupModel(groupId: string, model: string) {
    return `${groupId}${GROUP_MODEL_SEPARATOR}${model}`;
}

export function decodeGroupModel(value: string) {
    const index = value.indexOf(GROUP_MODEL_SEPARATOR);
    if (index < 0) return null;
    return { groupId: value.slice(0, index), model: value.slice(index + GROUP_MODEL_SEPARATOR.length) };
}

export function modelOptionName(value: string) {
    return decodeGroupModel(value)?.model || value;
}

export function modelOptionLabel(config: AiConfig, value: string) {
    const decoded = decodeGroupModel(value);
    if (!decoded) return value;
    const target = findModelGroup(config.channels, decoded.groupId);
    return target ? `${decoded.model} (${target.channel.name} / ${target.group.name})` : decoded.model;
}

export function modelOptionsFromChannels(channels: ModelChannel[]) {
    return channels.flatMap((channel) => channel.groups.flatMap((group) => group.models.map((model) => encodeGroupModel(group.id, model.name))));
}

export function normalizeModelOptionValue(value: string | undefined, channels: ModelChannel[]) {
    if (!value) return "";
    if (decodeGroupModel(value)) return value;
    const matches = channels.flatMap((channel) => channel.groups.filter((group) => group.models.some((model) => model.name === value)));
    return matches.length === 1 ? encodeGroupModel(matches[0].id, value) : value;
}

export function resolveModelRequestConfig(config: AiConfig, value: string, requestedScriptId?: string): ModelCall {
    const issue = getModelConfigIssue(config, value, undefined, requestedScriptId);
    if (issue) throw new Error(issue.message);
    const { channel, group, model } = findGroupModel(config, value)!;
    const scriptId = requestedScriptId ?? model!.scriptId ?? defaultCallScriptId(model!.name, model!.capability);
    const callScript = listCallScripts().find((item) => item.id === scriptId)!;
    return {
        groupId: group.id,
        model: model!.name,
        baseUrl: channel.baseUrl,
        apiKey: group.apiKey,
        systemPrompt: config.systemPrompt,
        reasoningEffort: config.reasoningEffort,
        scriptId,
        script: callScript.source,
        agentSettings: model!.agentSettings,
    };
}

export function normalizeLocalProxyUrl(value: string) {
    const trimmed = value.trim().replace(/\/+$/, "");
    if (!trimmed) return "";
    return /^https?:\/\//i.test(trimmed) ? trimmed : `http://${trimmed}`;
}

export const channelWrites = createSettingsWriter(async (value: ModelChannel[]) => {
    try {
        const saved = await channels.save(value);
        if (useConfigStore.getState().config.channels === value) {
            useConfigStore.setState((state) => ({ config: withChannels(state.config, saved) }));
        }
    } catch (error) {
        throw error instanceof StorageError ? error : new StorageError("STORAGE_UNAVAILABLE");
    }
});

export async function loadChannelConfig() {
    const saved = await channels.load();
    // Never replace existing channel data simply because a catalog no longer advertises Muse.
    const initial = !saved?.length ? await channels.save(defaultMuseChannels) : saved;
    useConfigStore.setState((state) => ({ config: withChannels(state.config, initial.map(createModelChannel)) }));
    void importChannelFromUrl();
}

/** 地址栏带 baseUrl 与 apiKey 时补齐渠道与分组，读取后立即从地址栏移除；模型由渠道设置面板自动拉取。 */
async function importChannelFromUrl() {
    const params = new URLSearchParams(location.search);
    const baseUrl = (params.get("baseUrl") ?? params.get("baseurl"))?.replace(/\/+$/, "");
    const apiKey = params.get("apiKey") ?? params.get("apikey");
    if (!baseUrl) return;
    ["baseUrl", "baseurl", "apiKey", "apikey"].forEach((key) => params.delete(key));
    history.replaceState(null, "", `${location.pathname}${params.size ? `?${params}` : ""}${location.hash}`);
    if (apiKey) toast.warning("Lưu ý bảo mật: API Key của bạn đã xuất hiện trong đường dẫn trang web, nên xoay vòng (đổi) API Key sau khi dùng để tránh rò rỉ.", { ...workbenchMessageOptions.warning, duration: 15000 });
    const current = useConfigStore.getState().config.channels;
    const existing = current.find((item) => item.baseUrl.replace(/\/+$/, "") === baseUrl);
    const sameKey = existing?.groups.find((item) => item.apiKey === apiKey);
    if (existing && (!apiKey || sameKey)) {
        useConfigStore.setState({ isConfigOpen: true, configSelection: { tab: "builtin:channels", channelId: existing.id, groupId: sameKey?.id ?? existing.groups[0]?.id } });
        return;
    }
    let host: string[];
    try {
        host = new URL(baseUrl).hostname.split(".");
    } catch {
        toast.error("Địa chỉ API (Base URL) trong liên kết không hợp lệ, cần bắt đầu bằng http:// hoặc https://.", workbenchMessageOptions.error);
        return;
    }
    const channel = existing ?? createModelChannel({ name: host.at(-2) ?? host[0], baseUrl });
    const group = createModelGroup({ name: `Nhóm ${channel.groups.length + 1}`, apiKey: apiKey ?? "", hasApiKey: Boolean(apiKey) });
    const next = { ...channel, groups: [...channel.groups, group] };
    void updateChannels(existing ? current.map((item) => item === existing ? next : item) : [...current, next]);
    useConfigStore.setState({ isConfigOpen: true, configSelection: { tab: "builtin:channels", channelId: channel.id, groupId: group.id }, autoFetchGroupId: apiKey ? group.id : null });
}

export function updateChannels(value: ModelChannel[]) {
    value = value.map(createModelChannel);
    useConfigStore.setState((state) => ({ config: withChannels(state.config, value) }));
    return channelWrites.save(value);
}

function withChannels(config: AiConfig, channels: ModelChannel[]): AiConfig {
    const next: AiConfig = {
        ...config,
        channels,
        models: modelOptionsFromChannels(channels),
    };
    return {
        ...next,
        generationOptions: normalizeGenerationOptions(config.generationOptions),
        imageModel: pickDefaultModel(next, "image", config.imageModel),
        videoModel: pickDefaultModel(next, "video", config.videoModel),
        textModel: pickDefaultModel(next, "text", config.textModel),
        audioModel: pickDefaultModel(next, "audio", config.audioModel),
    };
}

function pickDefaultModel(config: AiConfig, capability: ModelCapability, current: string) {
    const options = selectableModelsByCapability(config, capability);
    const normalized = normalizeModelOptionValue(current, config.channels);
    return current ? normalized : options[0] || "";
}

