import { Input } from "@infinite-canvas/plugin-sdk/ui/input";
import type { ObjectStorageConfig } from "@infinite-canvas/shared/object-storage";
import { useWorkspaceConfigStore } from "@workbench/stores/use-workspace-config-store";
import { SettingsNetworkSwitch, SettingsPasswordInput } from "./settings-network-controls";
import "./config-network.css";

const fields: { key: Exclude<keyof ObjectStorageConfig, "forcePathStyle">; label: string; placeholder?: string; passwordAutoComplete?: string }[] = [
    { key: "endpoint", label: "Tải lênĐịa chỉ API (Base URL)", placeholder: "https://s3.example.com" },
    { key: "region", label: "Khu vực lưu trữ (Region)", placeholder: "cn-beijing" },
    { key: "bucket", label: "Tên Bucket" },
    { key: "publicBaseUrl", label: "URL truy cập công khai", placeholder: "https://media.example.com" },
    { key: "accessKeyId", label: "Access Key ID", passwordAutoComplete: "off" },
    { key: "secretAccessKey", label: "Secret Access Key", passwordAutoComplete: "new-password" },
];

export function ConfigObjectStorage() {
    const storage = useWorkspaceConfigStore((state) => state.objectStorage);
    const update = useWorkspaceConfigStore((state) => state.updateObjectStorage);
    return (
        <div className="settings-network generation-workspace-controls">
            <p className="mb-4 text-sm opacity-65">Các giao thức cần đường dẫn công khai sẽ tải tệp tham chiếu lên đây. Hỗ trợ lưu trữ tương thích S3 (TOS, R2, MinIO).</p>
            <div className="grid gap-x-4 md:grid-cols-2">
                {fields.map(({ key, label, placeholder, passwordAutoComplete }) => {
                    const id = `object-storage-${key}`;
                    return <div key={key} className="mb-6 min-w-0">
                        <label htmlFor={id} className="mb-2 block w-fit">{label}</label>
                        {passwordAutoComplete ? <SettingsPasswordInput id={id} label={label} value={storage[key]} autoComplete={passwordAutoComplete} onChange={(event) => void update(key, event.target.value)} />
                            : <Input id={id} className="settings-network-field" value={storage[key]} placeholder={placeholder} onChange={(event) => void update(key, event.target.value)} />}
                    </div>;
                })}
            </div>
            <label htmlFor="object-storage-path-style" className="mb-2 block w-fit">Đặt tên Bucket trong đường dẫn URL (Path-style)</label>
            <div className="flex min-h-8 items-center">
                <SettingsNetworkSwitch id="object-storage-path-style" aria-describedby="object-storage-path-hint" checked={storage.forcePathStyle} onCheckedChange={(checked) => void update("forcePathStyle", checked)} />
            </div>
            <p id="object-storage-path-hint" className="mb-6 min-h-6 text-muted-foreground">Bật: endpoint/bucket/file; Tắt: bucket.endpoint/file.</p>
            <p className="text-sm opacity-65">URL công khai phải cho phép dịch vụ model truy cập đọc tệp.</p>
        </div>
    );
}
