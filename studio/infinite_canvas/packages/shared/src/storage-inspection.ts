export type StorageCategory = {
    /**
     * 分类的稳定标识，与实际目录或表名无关。
     */
    id: string;
    /**
     * 面向用户的分类名称。
     */
    label: string;
    /**
     * 内容展示方式；summary 仅展示占用，不提供内容读取。
     */
    kind: "records" | "images" | "media" | "summary";
};

export type StorageCategoryUsage = StorageCategory & {
    /**
     * 可浏览内容的数量；汇总分类为实际文件或记录数量。
     */
    records: number;
    /**
     * 分类占用的字节数。
     */
    bytes: number;
};

export type StorageUsage = {
    /**
     * 统计范围，用于区分浏览器额度和工作区所在磁盘。
     */
    scope: "browser" | "workspace";
    /**
     * 所有分类占用之和；不等同于所在磁盘已用空间。
     */
    contentBytes: number;
    /**
     * 浏览器站点或所在磁盘的已用空间，无法获取时为 null。
     */
    usedBytes: number | null;
    /**
     * 浏览器站点额度或所在磁盘容量，无法获取时为 null。
     */
    totalBytes: number | null;
    /**
     * 当前用户可用的空间，无法获取时为 null。
     */
    availableBytes: number | null;
    /**
     * 分类占用和可浏览内容。
     */
    categories: StorageCategoryUsage[];
};

export type StorageEntry = {
    /**
     * 内容在分类中的标识。
     */
    key: string;
    /**
     * 文件原名或内容标识。
     */
    name: string;
    /**
     * 文件正文或记录的字节数。
     */
    bytes: number;
    /**
     * 文件的媒体类型，普通记录为 null。
     */
    mimeType: string | null;
};

export const storageCategoryInfo = {
    state: { label: "Dữ liệu ứng dụng", kind: "records" },
    projects: { label: "Dự án bảng vẽ", kind: "records" },
    works: { label: "Tác phẩm độc lập", kind: "records" },
    preferences: { label: "Tùy chọn hiển thị", kind: "records" },
    images: { label: "Tệp hình ảnh", kind: "images" },
    previews: { label: "Ảnh thu nhỏ", kind: "images" },
    media: { label: "Tệp video & âm thanh", kind: "media" },
    imageRecords: { label: "Lịch sử tạo ảnh", kind: "records" },
    videoRecords: { label: "Lịch sử tạo video", kind: "records" },
    audioRecords: { label: "Lịch sử tạo âm thanh", kind: "records" },
    agentRecords: { label: "Lịch sử Agent", kind: "records" },
    chats: { label: "Tin nhắn trợ lý", kind: "records" },
    promptCache: { label: "Bộ nhớ đệm Prompt", kind: "records" },
    library: { label: "Thư viện tài nguyên", kind: "records" },
    scripts: { label: "Script gọi API", kind: "records" },
    pluginPackages: { label: "Plugin đã cài", kind: "summary" },
    pluginData: { label: "Dữ liệu plugin", kind: "summary" },
    private: { label: "Cấu hình & tác vụ riêng tư", kind: "summary" },
    other: { label: "Tệp khác", kind: "summary" },
} satisfies Record<string, Pick<StorageCategory, "label" | "kind">>;
