# Giao Dot triển khai QC từng cảnh và tự sửa trong Muse Studio

## Mục tiêu

Hãy đọc mã nguồn, triển khai, kiểm thử và báo cáo kết quả. Người dùng muốn phim nhất quán qua nhiều cảnh, thấy rõ phần mềm lấy dữ liệu ở đâu và chỉ trả chi phí tạo lại phần bị lỗi. Giữ nguyên tiêu chuẩn duyệt hiện hành. Báo cáo 81/100 bên dưới là lỗi ảnh đầu vào tại Gate 1. Chưa có bằng chứng video đã được tạo hoặc bị lỗi.

## Điểm bắt đầu trong repo D:\muserouter

- Đọc hướng dẫn dự án và .agents/skills/muse-studio/SKILL.md. Kiểm tra git status trước khi sửa, bảo toàn thay đổi đang có.
- Trong studio/infinite_canvas/packages/server/src/server/swarm-workflow.ts, lần theo quy trình từ lập blueprint, chọn ảnh tham chiếu, gọi driver, chấm QC, lưu phiên bản đến chạy tiếp. Đã có redo_shots, hard_fails, repairShots, versions/gate1-* và kiểm tra đa dạng. Xác minh cảnh nào thực sự được gửi đi vẽ lại, prompt sửa và ảnh nào thực sự được đính kèm. Mở rộng cơ chế hiện có.
- Kiểm tra studio/swarm_templates/nam-drama-muse-v52/02_Cong_Cu_Va_Scripts/muse_driver.py và cách dự án cũ nạp snapshot. Không ghi đè snapshot hoặc dữ liệu người dùng.
- Giao diện dự án nằm trong studio/infinite_canvas/packages/workbench/src/pages/swarm/, gồm project-data-panel.tsx. Dùng trạng thái thật từ server.
- Chỉ dùng Muse qua MuseRouter. Giữ cơ chế chuyển tài khoản hiện có. Không tự chạy lại dự án thật, phát sinh phí, khởi động lại dịch vụ đang bận hay đẩy Git khi chưa được yêu cầu.

## Ca hồi quy bắt buộc — tập 44 giây, 7 cảnh

Tạo dữ liệu kiểm thử mô phỏng báo cáo Gate 1 đạt 81/100, variety PASS, hook SILENT_CONTRAST, bối cảnh và đạo cụ tiết lộ không trùng run_canh_02 và run_canh_03. Tổng thời lượng hợp lệ trong khoảng 35–120 giây. Giữ nguyên kịch bản và kết quả hợp lệ nếu đầu vào không đổi.

| Cảnh | Quyết định vòng sửa đầu |
|---|---|
| S01–S02 | Giữ nguyên tệp và mã băm. Ghi nhận cảnh chỉ thấy hai bát và góc máy hơi rộng là cảnh báo của ca này. Không gọi tạo ảnh lại. |
| S03 | Khôi phục áo ren trắng dài tay của Linh theo ảnh chuẩn. |
| S04 | Bỏ đế lót mây dưới bát, giữ nguyên áo đúng và mặt bàn. |
| S05 | Sửa áo Linh, bỏ đế lót, hộp thiếc xuất hiện lần đầu ở trạng thái đóng. |
| S06 | Hộp mở, thấy rõ nhiều tờ tiền xếp thành xấp, tránh chữ đọc được. Tuấn đứng sau Thảo, nhìn về Bà Hạnh. Kiểm tra tay Thảo theo hành động trong kịch bản. |
| S07 | Bà Hạnh ngồi back_left ôm hộp mở. Linh front_left cúi đầu, áo ren trắng dài tay. Thảo right, Tuấn đứng sau Thảo đặt tay lên vai vợ. Bỏ đế lót mây. |

Kết quả mong đợi ở vòng 1 là @director chỉ nhận S03–S07, mỗi cảnh có chỉ dẫn riêng. Chấm lại cả chuỗi tại Gate 1. Chưa chuyển @producer khi còn lỗi bắt buộc. Các tên, số cảnh, trang phục và đạo cụ trên chỉ thuộc dữ liệu kiểm thử, không viết cứng vào logic chung.

## Luồng cần triển khai

### 1. Hồ sơ và ảnh chuẩn

- Khi mở dự án, nạp hồ sơ và ảnh đã lưu theo đúng dự án. Hiện tên, ảnh thu nhỏ, nguồn tệp, trạng thái đủ, thiếu, lỗi đọc hoặc chưa liên kết. Phân biệt ảnh thô trong inputs với hồ sơ có danh tính. Không gán nhầm người theo thứ tự tệp. Không báo 0 nếu đang tải hoặc đọc lỗi.
- Từ hồ sơ và episode_blueprint.json, lập dữ liệu chuẩn theo tập và theo cảnh. Gồm ID nhân vật, ngoại hình, trang phục, vị trí tương đối, trục máy, ánh sáng, đạo cụ, trạng thái trước và sau hành động, người cầm và nhân vật ngoài khung. Chỉ thay đổi khi có căn cứ trong kịch bản. Phân biệt vật ngoài khung với vật biến mất.
- Tái sử dụng ảnh toàn cảnh đã được QC xác nhận nếu đủ rõ. Nếu thiếu, tạo và duyệt một ảnh chuẩn cho mỗi bối cảnh cần thiết trước khi nhân rộng. Không tính ảnh chuẩn vào thời lượng phim. Không đưa vật xuất hiện muộn vào cảnh trước.
- Khi dựng ảnh, đính kèm ảnh chuẩn và ảnh đúng nhân vật xuất hiện. Nếu có phụ thuộc trạng thái, dùng thêm cảnh trước đã đạt. Kiểm tra giới hạn API và ghi lại ID, mã băm, thứ tự ảnh thực gửi. Không chỉ nêu tên ảnh trong prompt. Nếu thiếu tham chiếu bắt buộc, báo rõ và giữ cảnh chờ.

### 2. QC tại từng cảnh và toàn tập

- Kiểm tra ngay khi có ảnh, đối chiếu ảnh thật với chuẩn và hành động. Trả dữ liệu có cấu trúc gồm mã cảnh, phiên bản, điểm, loại lỗi, mức độ, bằng chứng quan sát, yêu cầu sửa và chi tiết phải giữ. Kiểm tra schema. Kết quả null, JSON hỏng hoặc thiếu bằng chứng phải yêu cầu chấm lại có giới hạn, không tự coi là đạt hay tự vẽ lại cả tập.
- Lỗi bắt buộc gồm sai danh tính, trang phục, vị trí làm sai nội dung, đạo cụ chính, hành động hoặc trạng thái trái kịch bản. Điểm cao vẫn phải chặn nếu còn lỗi bắt buộc. Sai khác nhỏ về ánh sáng, góc máy hoặc trang trí không ảnh hưởng câu chuyện có thể cảnh báo. Giữ ngưỡng điểm và quy tắc riêng của dự án.
- Duy trì kiểm tra toàn tập để phát hiện sai khác giữa các cảnh. Gửi blueprint và kết quả chạy variety_ledger_tool.py check thật. Xác thực target_duration_sec là số hợp lệ, đối chiếu tổng thời lượng cảnh trước khi tốn phí dựng ảnh. Nếu thiếu, chỉ suy ra khi có đủ thời lượng hợp lệ và quy tắc dự án cho phép, nếu không thì yêu cầu sửa blueprint.
- Xác thực redo_shots theo danh sách cảnh thực tế, loại trùng, đối chiếu với lỗi bắt buộc. Không suy ra cảnh cần sửa chỉ vì được nhắc làm mẫu so sánh. Nếu danh sách mơ hồ hoặc mâu thuẫn, yêu cầu QC làm rõ trước khi tạo lại.

### 3. Sửa có giới hạn và tiếp tục sau gián đoạn

- Vòng 1 sửa đúng lỗi với ràng buộc giữ phần đạt. Vòng 2 bổ sung tham chiếu phù hợp. Vòng 3 dựng lại riêng cảnh từ ảnh chuẩn nếu vẫn sai. Dùng chỉnh vùng chỉ khi API thực sự hỗ trợ. Mặc định tối đa 3 lần sửa mỗi cảnh, lưu bộ đếm qua lần mở lại và tôn trọng giới hạn thấp hơn đã cấu hình.
- Hết lượt thì giữ phiên bản tốt nhất để xem xét, báo lý do và cho phép thử lại thủ công. Tiếp tục cảnh độc lập trong giới hạn song song hiện có, tối đa 5 tác vụ tạo ảnh đồng thời. Cảnh phụ thuộc chờ đầu vào đạt. Không nhân thêm luồng khi retry.
- Lưu phiên bản mới riêng, chỉ thay bản đang dùng sau khi đạt. Dùng mã băm đầu vào và phiên bản để loại kết quả cũ về muộn. Khi thay ảnh chuẩn, chỉ đánh dấu kiểm tra lại các cảnh phụ thuộc. Không tự vẽ lại tất cả.
- Phân biệt timeout mạng với lỗi hình ảnh. Lưu mã tác vụ và khóa chống gửi trùng trước khi thử lại. Nếu đã có mã thì tra trạng thái, nếu chưa rõ kết quả thì đối soát trước khi gửi lại. Cùng một lần tạo dùng cùng khóa, lần sửa mới dùng khóa mới. Tôn trọng tạm dừng, hủy và khôi phục sau khởi động lại.

### 4. Gate 2 và giao diện

- Sau Gate 1 đạt, dùng đúng ảnh đã duyệt của từng cảnh làm đầu vào video. Với Muse Video, mỗi clip dài 1–10 giây. Kiểm tra khung đầu, giữa, cuối và đoạn chuyển động lớn khi có thể. Đối chiếu danh tính, trang phục, người thừa, biến dạng, chuyển động và trạng thái nối cảnh. Chỉ tạo lại clip lỗi nếu ảnh nguồn vẫn đạt.
- Hiện từng cảnh với ảnh, điểm QC, trạng thái, lý do lỗi, số lần sửa, tham chiếu đã dùng, video và lịch sử phiên bản. Cho xem nguồn tệp, so sánh trước sau và thử lại riêng cảnh. Phân biệt đang chờ Router, đang tạo, đang QC, đã khóa và cần can thiệp. Không ghi khóa API, cookie hay dữ liệu ảnh base64 vào log.

## Nghiệm thu và bàn giao

1. Viết test tự động bằng mô phỏng cho ca 81/100. Đếm lệnh tạo ảnh vòng đầu đúng 5, không đổi hash S01–S02, không gọi video khi Gate 1 chưa đạt. Nếu sau đó chỉ S06 còn lỗi, vòng kế tiếp chỉ tạo lại S06.
2. Thử điểm 95 nhưng sai mặt, cảnh cận không thấy đủ người, QC null, mã cảnh không tồn tại, thiếu thời lượng, thiếu tệp tham chiếu và dự án cũ mở lại. Kiểm tra không trộn hồ sơ giữa hai dự án.
3. Mô phỏng timeout sau khi nhận mã tác vụ, mở lại giữa vòng sửa, kết quả cũ về muộn, hết lượt sửa và cảnh phụ thuộc. Xác minh không gửi trùng, không vượt giới hạn và không mất bản đạt.
4. Mô phỏng một clip lỗi sau Gate 1 đạt. Chỉ clip đó được tạo lại. Kiểm tra trên giao diện bằng dữ liệu thử và chạy typecheck cùng các bộ test liên quan.
5. Báo cáo nguyên nhân đã xác minh, tệp đã sửa, lệnh và kết quả kiểm thử, số lệnh tạo ảnh/video từng vòng, cách dùng trên dự án cũ, phần chưa kiểm chứng với Muse thật. Tách rõ kết quả mô phỏng và chất lượng thực tế. Nếu cần thử có phí, nêu số lượt dự kiến trước khi chạy.
