# Muse Studio Swarm · Bàn giao thử nghiệm 12/12/2026

Đã sửa mã, build CLI và UI riêng tại studio/infinite_canvas/apps/cli/plan-preview, chạy thử cục bộ rồi dừng bản thử. Chưa phát hành, chưa thay bản dist đang phục vụ. Tổng số lượt gọi AI trả phí trong kiểm thử bằng 0.

## Cách xem

Mở studio/projects/qc/swarm-plan-1212/Mo-Muse-Swarm.cmd trên máy phát triển đã có Node và phụ thuộc. Vào Đa Agent, chọn dự án mẫu, xem đội ngũ, chuyển Văn phòng 3D hoặc Chế độ nhẹ. Chọn nhân viên để đổi tên. Trong Trung tâm sản xuất, lưu nháp trước rồi xem số cảnh dự kiến. Thư viện nhân vật quản lý ảnh và đặc điểm cần giữ. Bản thử dùng sandbox và đặt địa chỉ Router mặc định về cổng 1. Không nhập khóa thật hoặc chạy sản xuất thật tại đây. Dùng Ctrl+C trong cửa sổ bản thử để dừng.

## Kết quả theo giai đoạn

Các đường dẫn bằng chứng bên dưới tính từ studio/projects/qc/swarm-plan-1212. Các kịch bản kiểm thử và bản sao chỉ có trên máy này.

| Giai đoạn | Phạm vi đã làm và bằng chứng | Giới hạn |
|---|---|---|
| 0 | Khảo sát kho, sao lưu ở backup, thử bản sao dự án cũ và duyệt lặp cùng gate, chỉ nhận một quyết định | Không thử mất điện thật |
| 1 | Hồ sơ theo Skill, đổi tên riêng, kiểm tra ID, thư mục và tham chiếu. phase1.mjs và check-ui.mjs.log xác nhận đội 3/6/15 và mở lại tên | Chưa thử mọi gói thương mại |
| 2 | Lưu bản sao gói theo lượt chạy, mốc cảnh và mã tác vụ. repair.py giữ 7/12 cảnh, nối lại cảnh 8 theo ID và tạo 9–12 | Lượt cũ thiếu bản sao không thể phục dựng chính xác script lịch sử |
| 3 | Tải lại tệp hỏng, giới hạn thử lại và dừng khi chưa biết yêu cầu đã được nhận chưa. versions.mjs chọn V2 và giữ V1–V3 | Dùng clip có sẵn. Chưa kiểm tra đủ hết đĩa, mất quyền và QC từ chối rồi tạo lại |
| 4 | Hàng đợi và điều khiển theo bước. stress.mjs chạy 10 dự án với 50 yêu cầu Router giả, tối đa 5 đồng thời. media.mjs thử chặn phát hành lô khi còn chờ duyệt | Tạm dừng tại ranh giới bước. Chưa thử tải kéo dài hoặc nhiều tiến trình |
| 5 | media.mjs kiểm tra chia sẻ có duyệt, thay đổi theo tập, 3 ảnh nhân vật và 1 bối cảnh trong bản chụp. production.png cho thấy kế hoạch 20 tập | Chưa đánh giá độ giống nhân vật qua video AI thật |
| 6 | Director và MCP. mcp-check.mjs thấy 16 công cụ, 6 nhân viên, phát lại lệnh lập kế hoạch không tạo trùng, chặn STALE_REVISION | Cần hoàn tất phân quyền theo vai trò và kiểm thử đồng thời hai tab với MCP trước khi mở ngoài |
| 7 | Edge hiển thị một canvas cho từng đội. Xem office-3.png, office-6.png, office-15.png và compact.png | Chưa đủ tùy biến trang phục, văn phòng và hoạt cảnh chuyển giao |
| 8 | Vite build đạt, TypeScript server đạt. smoke.mjs trả 200 và tìm thấy dự án mẫu. Cổng chính 18620 trả 200 | ts-ui.log còn 33 lỗi ngoài các trang Swarm, gồm canvas-prompt-chip-input.tsx. Chưa đủ điều kiện phát hành |

## Kiểm tra dựng V52

e2e.mjs dùng Router mô phỏng cho 6 lượt chat gồm hai cổng duyệt, 3 yêu cầu ảnh và 3 video. FFmpeg, Whisper cục bộ và kiểm tra kỹ thuật chạy thật. Xem sandbox/projects/swarms/full-qa-f319d3/runs/run_mxk6w86p_e6970e/03_production và báo cáo qc_inspect/qc_audit.json trong bản chạy mẫu. Video dài 17,666 giây, 1080 × 1920, 30 fps, −14 LUFS. Cần người xem duyệt. Điểm hai gate là dữ liệu giả lập. Chưa chứng minh AI chọn hook, màu, SFX và nhịp cắt phù hợp với nội dung thật.

## Mã nguồn và hướng dẫn tác giả Skill

- Trong studio/infinite_canvas, CLI src/cli.ts kiểm soát ghi cấu hình bản thử. packages/server/src/server có swarm-store.ts, swarm-workflow.ts, swarm-snapshot.ts, swarm-lanes.ts, swarm-production.ts và swarm-scenes.ts.
- packages/workbench/src có pages/swarm gồm index, team, office, production, scenes, queue và project-data-panel, pages/skill-store, services/api/swarm.ts và phần điều hướng. Phụ thuộc Three.js ở package.json và pnpm-lock.yaml.
- Trong studio/swarm_templates/nam-drama-muse-v52, dùng workflow.json làm mẫu. Giữ ID vai trò ổn định và duy nhất, trỏ đúng thư mục Skill, dùng profile để đổi tên hiển thị. Đối chiếu mọi bước và gate với ID trước khi nhập. Thử gói mới trên dự án sao chép, kiểm tra chế độ nhẹ và bản chụp trước khi nâng cấp. API riêng từng vai trò chỉ cần khi muốn ghi đè kênh mặc định.
- Các script liên quan gồm swarm_episode_runner_template.py, muse_driver.py, producer_edit.py và video_qc_gate.py. Thư mục mẫu nguồn dùng chung trên đĩa nên lượt mới có thể đọc thay đổi dù ứng dụng chính chưa được cập nhật.

## An toàn và quay lui

Lần thử ban đầu trùng tên và mã băm video của một hồ sơ QC cũ. Đã khôi phục tệp từ bản lưu của lượt trước, đối chiếu mã băm và tách đường dẫn QC cho lần sau. CLI thử từng ghi địa chỉ MCP 18762. Đã trả về 18620, thêm điều kiện MUSE_STUDIO_PREVIEW và xác minh lại sau khi chạy thử.

Dừng bản thử để quay về ứng dụng chính. Trước khi nâng cấp thật, sao lưu dự án, mẫu, cấu hình và bản build hiện tại. Nếu cần hoàn tác nguồn, so sánh từng tệp với backup, giữ chỉnh sửa phát sinh của người dùng, khôi phục riêng từng thay đổi và đối chiếu manifest cùng lockfile. Không chép đè toàn kho. Trước phát hành cần kiểm tra các trường hợp còn thiếu trong mục 13 của kế hoạch, đặc biệt quyền MCP, sự cố khi đang dựng và chất lượng hình tiếng trên một tập thật được cho phép.

## Cập nhật 13/12/2026 · Ảnh tham chiếu tự động V52

Bản chạy cục bộ qua musestudio.exe ở cổng 18762 dùng MuseRouter và có thể tiêu tốn hạn mức khi người dùng chạy tập. Có thể mở bản chính bằng tham số --classic. Các tập V52 mới dùng swarm-auto-references.ts sau khi đạo diễn tinh chỉnh kịch bản và trước khi tạo keyframe. Ứng dụng lập danh sách người có mặt và một bối cảnh cho mỗi cảnh. Giới hạn ba người cộng một ảnh nền. Tên và phạm vi tập quyết định việc dùng lại hồ sơ. Tên khác nhau cho cùng một người có thể sinh hồ sơ mới.

Ảnh và hồ sơ nằm trong project_data/characters, project_data/locations và production.json. Mỗi lượt có thư mục .references và bảng 01_blueprint/references.json. Tập cũ giữ dữ liệu cũ. Không tự gọi lại AI cho lượt cũ. Nếu mất kết nối sau khi gửi ảnh nhưng trước khi lưu được kết quả, cần kiểm tra chi phí trước khi thử lại.

Bằng chứng cục bộ trong studio/projects/qc/swarm-plan-1212 gồm auto.log, interruption.log, server-auto.log, ui-auto.log và build-auto.log. Router mô phỏng, FFmpeg thật. Bài thử ngắt giữa hai chân dung đã xác nhận chân dung đầu được dùng lại. Đã kiểm tra giao diện có thông báo phí trước khi chạy.
