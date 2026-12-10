import { FileText, Images, Maximize2, MessageSquare } from "lucide-react";

export const navigationTools = [
    {
        slug: "canvas",
        label: "Bảng vẽ",
        icon: Maximize2,
    },
    {
        slug: "create",
        label: "Sáng tạo",
        icon: MessageSquare,
    },
    {
        slug: "assets",
        label: "Tài sản",
        icon: Images,
    },
    {
        slug: "prompts",
        label: "Thư viện mẫu",
        icon: FileText,
    },
] as const;
