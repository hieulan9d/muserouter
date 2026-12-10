import { type UIEvent, useEffect, useState } from "react";
import { toast } from "sonner";

import { PromptMasonry } from "@workbench/components/prompts/prompt-masonry";
import { FilterGroup, PromptLoading, PromptSearch } from "@workbench/components/prompts/prompt-list-controls";
import { ListEmpty } from "@workbench/components/ui/list-empty";
import { usePromptList } from "@workbench/components/prompts/use-prompt-list";
import { PromptDetailDialog } from "@workbench/components/prompts/prompt-detail-dialog";
import { useCopyText } from "@workbench/hooks/use-copy-text";
import { workbenchMessageOptions } from "@workbench/components/ui/sonner";
import { ALL_PROMPTS_OPTION, type Prompt } from "@workbench/services/api/prompts";
import { savePromptAssets } from "@workbench/services/prompt-assets";

export default function PromptsPage() {
    const [titleKeyword, setTitleKeyword] = useState("");
    const [selectedCategory, setSelectedCategory] = useState(ALL_PROMPTS_OPTION);
    const [selectedPrompt, setSelectedPrompt] = useState<Prompt | null>(null);
    const copyText = useCopyText();
    const { query, items: promptItems, categories: promptCategoryOptions, total: totalPrompts } = usePromptList({ keyword: titleKeyword, tags: [], category: selectedCategory });

    useEffect(() => {
        if (query.isError) {
            console.error("[prompts] failed to read list", query.error);
            toast.error("Tải danh sách prompt thất bại", workbenchMessageOptions.error);
        }
    }, [query.error, query.isError]);

    const savePromptAsset = async (item: Prompt) => {
        try {
            const result = await savePromptAssets(item);
            if (result.imageFailed) toast.warning("Đã thêm văn bản, tạm thời không thể lưu ảnh bìa.", workbenchMessageOptions.warning);
            else toast.success("Đã lưu vào Tài sản", workbenchMessageOptions.success);
        } catch (error) {
            console.error("[prompts] failed to save asset", error);
            toast.error("Tạm thời không thể lưu mẫu, vui lòng thử lại.", workbenchMessageOptions.error);
        }
    };

    const handleListScroll = (event: UIEvent<HTMLDivElement>) => {
        const target = event.currentTarget;
        if (query.hasNextPage && !query.isFetchingNextPage && target.scrollTop + target.clientHeight >= target.scrollHeight - 160) void query.fetchNextPage();
    };

    return (
        <div className="flex h-full flex-col overflow-hidden bg-background text-stone-800 dark:text-stone-100">
            <main className="min-h-0 flex-1 overflow-y-auto bg-background bg-[radial-gradient(#e5e7eb_1px,transparent_1px)] px-4 py-6 [background-size:16px_16px] sm:px-6 lg:py-8 dark:bg-[radial-gradient(rgba(245,245,244,.16)_1px,transparent_1px)]" onScroll={handleListScroll}>
                <div className="mx-auto max-w-7xl">
                    <div className="text-center">
                        <h1 className="text-2xl font-semibold text-stone-950 dark:text-stone-100">Kho Prompt</h1>
                        <p className="mt-1 text-sm text-stone-500 dark:text-stone-400">{`Hiện có ${totalPrompts} prompt`}</p>
                    </div>
                    <div className="mt-6 min-w-0">
                        <PromptSearch value={titleKeyword} onChange={setTitleKeyword} placeholder="Tìm theo tiêu đề, nội dung hoặc thẻ" />
                        <div className="mt-4"><FilterGroup label="Danh mục" options={promptCategoryOptions} selected={[selectedCategory]} onChange={setSelectedCategory} /></div>
                        <section className="min-w-0">
                            {query.isLoading ? <PromptLoading className="h-60" /> : <div className="mt-5">
                                <PromptMasonry items={promptItems} onOpen={setSelectedPrompt} onCopy={(item) => copyText(item.prompt, "Đã sao chép prompt")} onSave={(item) => void savePromptAsset(item)} />
                                {!promptItems.length && <ListEmpty className="py-16" text="Không tìm thấy prompt phù hợp" />}
                            </div>}
                            <div className="mt-6 text-center text-xs text-stone-500 dark:text-stone-400">{query.isFetchingNextPage ? "Đang tải..." : query.hasNextPage ? "Cuộn xuống để tải thêm" : promptItems.length > 0 ? "Đã đến cuối danh sách" : null}</div>
                        </section>
                    </div>
                </div>
            </main>

            <PromptDetailDialog prompt={selectedPrompt} onClose={() => setSelectedPrompt(null)} onCopy={(prompt) => copyText(prompt, "Đã sao chép prompt")} onSaveAsset={savePromptAsset} />
        </div>
    );
}

