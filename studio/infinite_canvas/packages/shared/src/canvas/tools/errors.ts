const messages: Record<string, string> = {
    CANVAS_DISCONNECTED: "Trang bảng vẽ đã mất kết nối. Vui lòng kết nối lại để tiếp tục.",
    CANVAS_NOT_OPEN: "Vui lòng mở một bảng vẽ trước khi thực hiện thao tác này.",
    CANVAS_CHANGED: "Bảng vẽ hiện tại đã chuyển đổi. Vui lòng đọc lại trạng thái bảng vẽ trước khi tiếp tục.",
    CANVAS_TIMEOUT: "Bảng vẽ chưa kịp phản hồi. Hãy kiểm tra trạng thái thực tế và không gửi trùng yêu cầu.",
    UNKNOWN_TOOL: "Công cụ không tồn tại. Vui lòng tải lại danh sách công cụ.",
    TOOL_CANCELLED: "Lệnh gọi công cụ đã bị dừng.",
    INVALID_ARGUMENTS: "Tham số không hợp lệ. Vui lòng kiểm tra lại định dạng đầu vào.",
    INVALID_PATH: "Vui lòng cung cấp đường dẫn hợp lệ trong ứng dụng.",
    NODE_NOT_FOUND: "Một số node không còn tồn tại. Vui lòng đọc lại bảng vẽ và dùng node ID hiện có.",
    STORAGE_UNAVAILABLE: "Chưa lưu được bảng vẽ. Vui lòng kiểm tra thư mục lưu trữ rồi thử lại.",
    CONNECTION_ID_EXISTS: "ID đường nối đã tồn tại. Vui lòng dùng ID khác.",
    NODE_ID_EXISTS: "ID node đã tồn tại. Vui lòng dùng ID khác.",
    GROUP_NOT_FOUND: "Nhóm chỉ định không tồn tại hoặc các node chưa được gom nhóm.",
    GROUP_REQUIRES_MEMBERS: "Cần ít nhất 2 node để tạo nhóm.",
    GROUP_MEMBER_INVALID: "Thành viên nhóm phải là node thường đang có trên bảng vẽ.",
    GROUP_CONNECTION_TARGET: "Nhóm chỉ có thể làm đầu nối nguồn, hãy nối tới node cần tạo.",
    ASSET_NOT_FOUND: "Không tìm thấy tài nguyên chỉ định. Vui lòng tải lại danh sách tài nguyên.",
    REFERENCE_IMAGE_MISSING: "Không tìm thấy ảnh tham chiếu này trong dự án. Vui lòng chọn hoặc tải lên lại.",
    CANVAS_TOOL_FAILED: "Thao tác chưa hoàn tất. Vui lòng kiểm tra bảng vẽ và tham số rồi thử lại.",
};

export function canvasToolError(error: unknown) {
    const value = error instanceof Error ? error.name === "ZodError" ? "INVALID_ARGUMENTS" : "code" in error && typeof error.code === "string" ? error.code : error.message : "CANVAS_TOOL_FAILED";
    const code = Object.hasOwn(messages, value) ? value : "CANVAS_TOOL_FAILED";
    return { code, message: messages[code] };
}
