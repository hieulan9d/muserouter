# Muse Studio · Tạo trực tiếp bằng Muse V2

**Phạm vi:** Home, Sáng tạo (Create), bảng vẽ (Canvas), model-runtime và worker native. Đây là mô tả hợp đồng và kiểm thử ngoại tuyến. Chưa xác nhận tài khoản Muse nào có V2, chưa chạy trả phí, chưa nghiệm thu video hay Auto. Không áp dụng kết quả của các ca giả lập cho một tài khoản thực.

## Sử dụng

1. Trong cài đặt kênh, kiểm tra đúng nhóm và Router. Với nhóm cũ, tải lại danh sách model hoặc thêm đúng tên cho nhóm hiện có. Bản mới giữ model cũ mặc định; không xóa nhóm, đổi khóa hay tự hạ V2 về V1.
2. Chọn `muse-image-2.0` hoặc `muse-video-2.0` ở Sáng tạo. Home chuyển sang bản nháp Sáng tạo, không dùng URL tự gửi V2. Nút **Kiểm tra lại** đọc danh sách model, không tạo nội dung. Tên hiện trong danh sách chưa đủ: Router phải trả đúng một mục có `available=true` và `verification=verified`. Nếu thiếu, là mock hoặc kênh bị lỗi, Studio chặn lệnh mới. Mỗi tổ hợp thực tế còn phải được Router chấp nhận.
3. Chọn tỉ lệ 16:9, 9:16, 1:1, 4:3, 3:4 hoặc 21:9. Giá trị auto được yêu cầu ở 16:9. Ảnh V2: một ảnh mỗi lệnh, không nhận nền trong suốt. Video V2: yêu cầu 4–30 giây nguyên, không tự cắt về 10 giây. Không gửi cài đặt V1 về chất lượng, độ phân giải, watermark hoặc bật/tắt âm thanh khi dùng V2. Đây không phải cam kết mọi tài khoản hỗ trợ các tùy chọn đó.
4. Dùng tệp cục bộ hoặc tài sản đã lưu. Ở Create, mở **Nguồn, vai trò và thứ tự gửi**. Ảnh đi trước; có thể đổi thứ tự trong nhóm ảnh và trong danh sách video/âm thanh. Chọn từng vai trò: nhân vật, trang phục, bối cảnh, đạo cụ, phong cách, khung đầu/cuối; video chuyển động, diễn xuất hoặc nối clip trước; âm thanh giọng mẫu, thoại, nhạc hoặc hiệu ứng. Khung đầu phải đứng đầu. Khung đầu, khung cuối và clip trước mỗi loại chỉ có một. Chỉ dùng giọng được phép và clip trước đã được duyệt. Việc gán vai trò không đồng nghĩa Muse đã khóa đúng nhân vật hoặc đồng bộ khẩu hình.
5. Giới hạn Router, **không phải quyền sử dụng trên Muse**: tối đa 10 ảnh, 5 video, 5 âm thanh, bao gồm khung hình và clip trước; 20 MiB mỗi ảnh/âm thanh, 50 MiB mỗi video, tổng 100 MiB. Router còn kiểm tra bộ giải mã, thời lượng tệp và tổ hợp đã xác minh. Tệp thiếu, lặp nội dung, sai loại, sai thứ tự hoặc vượt trần không được tự bỏ bớt.
6. Lịch sử giữ model, vai trò và khóa tệp. **Dùng lại prompt** ở bản V2 nạp lại đầu vào để xem xét trước khi tạo lệnh mới. Với ảnh chưa rõ kết quả dùng **Đối soát lại ảnh**. Với video dùng **Kiểm tra tiến trình**. Khôi phục đúng nhóm, endpoint và thông tin xác thực ban đầu. Không xóa lịch sử, bộ nhớ trình duyệt hoặc hồ sơ đang chờ để ép chạy lại.

## Hợp đồng phục hồi và kiểm tra đầu ra

- Native lưu mã chống gửi trùng, ràng buộc kết nối, tỉ lệ, thời lượng và danh sách SHA-256/vai trò/thứ tự trước POST, sau đó lưu mã Router khi nhận được. Worker khôi phục khóa đầu vào của các tác vụ V2 đang chạy hoặc tạm giữ khi khởi động. Cùng model, prompt, tỉ lệ, thời lượng và danh sách bằng chứng đầu vào không được tạo lại từ slot khác trong khi còn giữ khóa, kể cả đổi tên tệp hoặc chuyển màn hình.
- Trình duyệt lưu nhật ký riêng trong IndexedDB trên thiết bị trước POST; khóa tra cứu gắn với cấu hình gốc. Slot ảnh Create ghim mã yêu cầu cụ thể, kể cả khi hai lượt có đầu vào giống hệt nhau. Khi khôi phục không đoán theo lượt gần nhất. Không có bằng chứng gốc thì giữ, không tự gửi lại. Nhật ký thiết bị không nằm trong gói dự án di động.
- Chỉ đối soát bằng GET `/v1/images/generations/by-key/current` hoặc `/v1/videos/by-key/current` cùng khóa. Lỗi mạng, 404, sai tài khoản hoặc không khớp mã không phải bằng chứng được phép gửi lại. Khoảng chờ video V2 được mở rộng theo thời lượng; hết thời gian vẫn không phát sinh POST tạo mới. POST nội bộ của Studio để tiếp tục một tác vụ native chỉ kích hoạt việc thu hồi kết quả cũ.
- Trước khi giao tệp, Studio kiểm tra model yêu cầu/thực tế, từng biên nhận đầu vào, tỉ lệ, định danh tệp, loại MIME và kích thước. Dữ liệu video phải nhất quán với phép đo Router, sai lệch thời lượng không quá 0,25 giây. Chỉ tải đường dẫn media đúng nguồn, không theo chuyển hướng. So SHA-256 trên chính byte nhận về trước khi lưu. Router chịu trách nhiệm giải mã và đo media; các phép kiểm tra này **không thay Gate 1/2** hay đánh giá hình ảnh, giọng nói, diễn xuất.

## Kiểm thử ngoại tuyến

Chạy từ thư mục chứa tài liệu này:

~~~powershell
pnpm --filter @infinite-canvas/server exec tsc --noEmit
pnpm --filter @infinite-canvas/workbench exec tsc --noEmit
pnpm exec tsx --test packages/server/src/models/native-muse-image.test.ts packages/server/src/models/muse-v2.test.ts packages/workbench/tests/muse-v2.test.ts packages/workbench/tests/call-scripts.test.ts
~~~

Mốc kiểm tra: cả hai typecheck đạt; 212/212 test chọn lọc đạt, gồm tương thích script cũ. Ca worker trên loopback mô phỏng mất phản hồi sau gửi, 404, khởi động lại, yêu cầu trùng từ Canvas, tệp sai hash, tệp đúng: 1 POST tạo giả, 3 GET đối soát, 2 lần tải giả. Ca trình duyệt kiểm tra mã slot, đổi kết nối, mất nhật ký và 0 POST khi đối soát bằng hàm lưu thực với các thao tác IndexedDB giả lập. Không dùng tài khoản, tệp dự án hay endpoint đang chạy.

**Chưa kiểm chứng:** trình duyệt người dùng thực, quyền và giới hạn chính xác của từng tài khoản, UI Muse nhận đủ tệp, chất lượng nội dung và chi phí. Create trực tiếp không tự chứng nhận clip trước đã qua QC, cấp phép mẫu giọng, điều khiển âm lượng theo mốc hay khớp khẩu hình. Trình chọn vai trò đầy đủ nằm ở Create; plugin cũ giữ nguyên giao diện dữ liệu cũ. Auto, hồ sơ dự án, QC và hậu kỳ là các luồng khác, cần kiểm thử riêng.

## Hợp đồng API dùng chung · 17/12/2026

- Studio native dùng Router qua backend. Mở đúng kênh/API key hiện có; khóa không xuất hiện trong URL tải, nhật ký vận chuyển, file dự án hoặc mã ví dụ. Không dùng chế độ web tĩnh để phát hành một trang bên ngoài có nhúng API key. Nếu tự chạy Workbench tĩnh cho máy cá nhân, chỉ dùng kết nối/proxy tin cậy đã cấu hình; ứng dụng web của khách giữ key ở backend.
- Router mới công bố `contract.preflight`, `contract.uploaded_files`, `contract.authenticated_result` trong `/v1/models`. Nút **Kiểm tra lại** chỉ xem danh mục. Trước mỗi lệnh tạo V2 mới, Studio kiểm tra đúng model, tỉ lệ, thời lượng, toàn bộ tệp và thông tin biên nhận qua `POST /v1/media/preflight`. Không xác minh được đúng tổ hợp hoặc thiếu biên nhận: chưa gửi lệnh tạo. Mock không mở gửi thật.
- Nếu Router hỗ trợ `/v1/files`, Studio tải byte gốc qua multipart và gửi `file_id` (không nhét base64 lần nữa vào lệnh tạo). Một phiên làm việc có thể tái dùng ID theo cùng kênh/khóa, loại tệp và SHA-256, chỉ sau khi Router xác nhận metadata và thời hạn còn đủ. Đổi khóa không dùng lại ID cũ. Tệp gần hết hạn/đã xóa chỉ được nạp lại trong giai đoạn chuẩn bị lệnh mới, không tạo lại tác vụ chưa rõ. Bộ nhớ ID tạm, không được đồng bộ sang dự án hoặc chuyển máy.
- Có thể gán tên ở ô **Tên @** cạnh vai trò, ví dụ gán `Linh` vào ảnh nhân vật rồi viết `@Linh`. Tên không thay vai trò và thứ tự; Router kiểm tra trùng/thiếu. Router cũ không có xác minh tên thì Studio báo trước khi gửi.
- Sau restart hoặc ngắt mạng, đối soát bằng mã cũ rồi lấy byte từ đúng `/v1/jobs/{id}/result` kèm quyền gốc. Không theo chuyển hướng, không tải tệp được báo là bản lỗi, không tự hạ xuống đường công khai khi 401/404 hay hết hạn. Đường `/v1/media/{artifact_id}` chỉ dành cho biên nhận V2 cũ ghi rõ đường đó, tải không kèm khóa. Cả hai đường đều đối chiếu SHA-256 của byte tải thật.
- Kiểm thử bổ sung: `pnpm exec tsx --test packages/server/src/models/portal-muse-v2.test.ts` (preflight, file ID có phạm vi, 401/404/302, alias, tương thích kết quả public cũ). Dùng dữ liệu giả và cổng loopback tạm; chưa kiểm chứng tài khoản, nội dung hoặc chi phí Muse thật.
