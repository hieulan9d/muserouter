import { Clapperboard,Contact,FileText, Images, Maximize2, MessageSquare, Store, Workflow } from "lucide-react";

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
        slug: "swarm",
        label: "Đa Agent",
        icon: Workflow,
    },
    {slug:"production",label:"Trung tâm sản xuất",icon:Clapperboard},
    {slug:"cast",label:"Thư viện nhân vật",icon:Contact},
    {
        slug: "skill-store",
        label: "Chợ Skill",
        icon: Store,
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
