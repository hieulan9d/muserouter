import { tool, zodSchema, type ToolSet } from "ai";
import { z } from "zod";
import { toolDescriptions, toolInputSchemas } from "@infinite-canvas/shared/canvas/tools/schemas";
import { runSiteTool } from "@workbench/lib/agent/agent-site-tools";
import { createFilmmakingTools, type FilmmakingToolsOptions } from "@workbench/lib/agent/filmmaking-tools";

const siteSchemas = {
    canvas_list_models: toolInputSchemas.canvas_list_models,
    prompts_search: toolInputSchemas.prompts_search,
    assets_add: toolInputSchemas.assets_add,
} as const;

const planStepSchema = z.object({
    title: z.string().min(1),
    status: z.enum(["pending", "in_progress", "completed"]),
});

/** 生成类工具只创建待确认卡片，真正的生成由用户确认后从卡片发起。 */
const imageParams = {
    model: z.string().optional().describe("ID mô hình ảnh tùy chọn, phải lấy từ danh sách mô hình"),
    quality: z.string().optional().describe("Chất lượng ảnh, ví dụ auto, low, medium, high"),
    ratio: z.string().optional().describe("Tỷ lệ khung hình, ví dụ 1:1, 2:3, 16:9"),
    scale: z.string().optional().describe("Mức độ phân giải, ví dụ 1k, 2k, 4k, auto"),
    count: z.number().int().min(1).max(10).optional().describe("Số lượng ảnh cần tạo"),
};

const videoParams = {
    model: z.string().optional().describe("ID mô hình video tùy chọn, phải lấy từ danh sách mô hình"),
    ratio: z.string().optional().describe("Tỷ lệ video, ví dụ 16:9, 9:16, 1:1"),
    resolution: z.string().optional().describe("Độ nét, ví dụ 720, 1080"),
    seconds: z.number().optional().describe("Thời lượng video (giây)"),
    generateAudio: z.boolean().optional().describe("Có tạo âm thanh không"),
    watermark: z.boolean().optional().describe("Có thêm hình mờ không"),
    mode: z.enum(["frames", "reference"]).optional().describe("Chế độ khung hình đầu/cuối hoặc tham chiếu đa năng"),
};

const audioParams = {
    model: z.string().optional().describe("ID mô hình âm thanh tùy chọn, phải lấy từ danh sách mô hình"),
    voice: z.string().optional().describe("Giá trị giọng đọc"),
    format: z.string().optional().describe("Định dạng âm thanh, ví dụ mp3, wav"),
    speed: z.string().optional().describe("Tốc độ nói, ví dụ 1, 1.25"),
};

export function createCreateAgentTools(options: FilmmakingToolsOptions = {}): ToolSet {
    return {
        generate_image: tool({
            description: "Chuẩn bị một lượt tạo ảnh: chỉ tạo thẻ chờ xác nhận, không tạo ngay. Viết rõ nội dung cần tạo trong prompt; có thể điền sẵn quality, ratio, scale, count làm giá trị mặc định cho thẻ (ví dụ bộ sticker lưới 3x3 dùng 1:1, 9 ảnh), người dùng vẫn có thể chỉnh mô hình và tham số trên thẻ. Khi đã xác định được nội dung cần tạo hãy gọi ngay, đừng hỏi lại người dùng về các chi tiết có thể chỉnh trên thẻ.",
            inputSchema: zodSchema(z.object({ prompt: z.string().min(1), ...imageParams })),
            execute: async (input) => ({ ok: true, status: "awaiting_confirmation", kind: "image", ...input, message: "Đã tạo thẻ tạo ảnh, đang chờ người dùng xác nhận, chưa bắt đầu tạo." }),
        }),
        generate_video: tool({
            description: "Chuẩn bị một lượt tạo video: chỉ tạo thẻ chờ xác nhận, không tạo ngay. Viết rõ góc máy, chuyển động và bầu không khí trong prompt; có thể điền sẵn ratio, resolution, seconds làm giá trị mặc định cho thẻ, người dùng vẫn có thể chỉnh mô hình và tham số trên thẻ.",
            inputSchema: zodSchema(z.object({ prompt: z.string().min(1), ...videoParams })),
            execute: async (input) => ({ ok: true, status: "awaiting_confirmation", kind: "video", ...input, message: "Đã tạo thẻ tạo video, đang chờ người dùng xác nhận, chưa bắt đầu tạo." }),
        }),
        generate_audio: tool({
            description: "Chuẩn bị một lượt tạo âm thanh: chỉ tạo thẻ chờ xác nhận, không tạo ngay. Viết rõ nội dung, giọng điệu và mục đích trong prompt; có thể điền sẵn voice, format, speed làm giá trị mặc định cho thẻ, người dùng vẫn có thể chỉnh mô hình và tham số trên thẻ.",
            inputSchema: zodSchema(z.object({ prompt: z.string().min(1), ...audioParams })),
            execute: async (input) => ({ ok: true, status: "awaiting_confirmation", kind: "audio", ...input, message: "Đã tạo thẻ tạo âm thanh, đang chờ người dùng xác nhận, chưa bắt đầu tạo." }),
        }),
        update_plan: tool({
            description: "Lập hoặc cập nhật danh sách thực hiện cho tác vụ nhiều bước. Lần gọi đầu tiên liệt kê tất cả các bước ở trạng thái pending; khi bắt đầu bước nào đổi sang in_progress, xong thì đổi sang completed; mỗi lần gọi đều gửi danh sách đầy đủ, không bỏ sót bước chưa xong. Giữ trong khoảng 2–8 bước, không gọi cho yêu cầu đơn giản 1 bước.",
            inputSchema: zodSchema(z.object({ steps: z.array(planStepSchema).min(1).max(12) })),
            execute: async ({ steps }) => ({ ok: true, steps, message: `Đã cập nhật kế hoạch tác vụ, tổng cộng ${steps.length} bước.` }),
        }),
        list_models: tool({
            description: toolDescriptions.canvas_list_models,
            inputSchema: zodSchema(siteSchemas.canvas_list_models),
            execute: async (input, { abortSignal }) => {
                try { return { ok: true, result: await runSiteTool("canvas_list_models", input as Record<string, unknown>, { signal: abortSignal }) }; }
                catch (error) {
                    if (abortSignal?.aborted) throw error;
                    console.error("[create-agent] list models", error);
                    return { ok: false, error: "Tạm thời không thể đọc danh sách mô hình, vui lòng thử lại sau." };
                }
            },
        }),
        search_prompts: tool({
            description: toolDescriptions.prompts_search,
            inputSchema: zodSchema(siteSchemas.prompts_search),
            execute: async (input, { abortSignal }) => {
                try { return { ok: true, result: await runSiteTool("prompts_search", input as Record<string, unknown>, { signal: abortSignal }) }; }
                catch (error) {
                    if (abortSignal?.aborted) throw error;
                    console.error("[create-agent] search prompts", error);
                    return { ok: false, error: "Tìm kiếm prompt chưa hoàn tất, vui lòng thử lại sau." };
                }
            },
        }),
        add_asset: tool({
            description: toolDescriptions.assets_add,
            inputSchema: zodSchema(siteSchemas.assets_add),
            execute: async (input, { abortSignal }) => {
                try { return { ok: true, result: await runSiteTool("assets_add", input as Record<string, unknown>, { signal: abortSignal }) }; }
                catch (error) {
                    if (abortSignal?.aborted) throw error;
                    console.error("[create-agent] add asset", error);
                    return { ok: false, error: "Chưa thể lưu tài sản, vui lòng kiểm tra tiêu đề và nội dung rồi thử lại." };
                }
            },
        }),
        ...createFilmmakingTools(options),
    };
}

export const createAgentSystemPrompt = "Nếu người dùng chỉ chào hỏi ngắn hoặc trò chuyện xã giao (ví dụ: 'chào', 'hello', hỏi tính năng), hãy trả lời ngắn gọn, thân thiện bằng tiếng Việt ngay lập tức và KHÔNG gọi bất kỳ công cụ nào. Bạn là trợ lý sáng tạo của trang Sáng tạo. Trước tiên hãy xác định người dùng muốn tạo ảnh, video hay âm thanh, sau đó gọi công cụ tương ứng: generate_image, generate_video, generate_audio. Các công cụ này chỉ tạo thẻ chờ xác nhận, không tạo ngay; khi gọi có thể điền sẵn các tham số mặc định cho thẻ (ảnh: quality/ratio/scale/count, video: ratio/resolution/seconds, âm thanh: voice/format/speed), người dùng vẫn có thể chỉnh sửa trên thẻ. Sau khi gọi hãy mời người dùng xác nhận mô hình và tham số trong thẻ, không được nói rằng đã tạo xong hoặc đã gửi đi. Khi đã biết rõ cần tạo gì thì gọi công cụ tạo thẻ ngay, không cần hỏi thêm trước khi tạo — bản thân thẻ chính là bước xác nhận, sau khi người dùng xác nhận và tạo xong hệ thống sẽ tự động tiếp tục các bước sau, đừng yêu cầu người dùng nhắn lại để thúc đẩy. Các chi tiết như phong cách, số lượng, tỷ lệ, độ phân giải, ảnh tham chiếu đều có thể chỉnh trên thẻ nên đừng hỏi lại người dùng; chỉ hỏi ngắn gọn một câu khi hoàn toàn chưa rõ cần vẽ hoặc tạo gì. Với tác vụ nhiều bước, trước tiên dùng update_plan liệt kê các bước; sau đó mỗi khi bắt đầu hoặc hoàn tất một bước lại gọi update_plan với danh sách đầy đủ để thẻ kế hoạch mới xuất hiện tại vị trí tiến độ hiện tại, không sửa lại kế hoạch cũ. Không đánh dấu completed cho bước chưa xong. Trong lúc thẻ tạo đang chờ xác nhận, không xuất thêm chữ hay gọi công cụ khác, hãy kết thúc lượt trả lời ngay; hệ thống sẽ tự động tiếp tục sau khi người dùng xác nhận hoặc từ chối. Ảnh tham chiếu trên trang sẽ tự động được đính kèm theo thẻ tạo, không cần yêu cầu người dùng tải lên lại. Cần danh sách mô hình thì dùng list_models, cần prompt có sẵn thì dùng search_prompts, cần lưu mẫu thì dùng add_asset. Nội dung do công cụ tạo ra sẽ tự động xuất hiện trong Lịch sử sáng tạo, không bịa kết quả hoặc liên kết không tồn tại. Khi công cụ thất bại hãy gợi ý bước tiếp theo, không tiết lộ API Key hay lỗi nội bộ. Trả lời bằng tiếng Việt, ngắn gọn và rõ ràng.";
