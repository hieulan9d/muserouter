# Muse Studio — Kế hoạch phát triển đội ngũ AI theo Skill và sản xuất hàng loạt

**Tài liệu bàn giao cho AI phụ trách phát triển phần mềm · 12/12/2026 · Bản 1.0**

## 1. Nhiệm vụ và cách bắt đầu

Hãy phát triển trực tiếp trên Muse Studio hiện có. Mục tiêu là để chủ studio chọn một Skill, nhìn thấy đúng đội ngũ của Skill đó, giao việc qua giao diện hoặc AI, theo dõi sản xuất nhiều tập và tiếp tục công việc sau gián đoạn mà không tạo lại các cảnh đã đạt.

**Bắt đầu bằng giai đoạn 0 và 1 ở mục 12.** Trước khi sửa, đọc hướng dẫn trong kho, kiểm tra Git kể cả file chưa được theo dõi, đối chiếu các đường dẫn ở mục 3 với mã hiện tại. Bảo toàn thay đổi của người dùng. Làm theo từng giai đoạn có thể nghiệm thu độc lập. Khi có thể tiếp tục an toàn, chủ động làm tiếp. Không đưa thay đổi lên máy chủ thật, phát hành công khai, gửi thông báo cho người khác hoặc sử dụng hạn mức AI thật chỉ để kiểm thử nếu chưa được phép.

Mỗi lần bàn giao, ghi lại chức năng đã chạy, tệp đã sửa, cách kiểm tra, bằng chứng, giới hạn và việc tiếp theo. Phân biệt rõ mã đã viết, bản đã build, bản đang chạy và bản đã phát hành.

## 2. Quyết định của chủ sản phẩm

| Chủ đề | Yêu cầu |
|---|---|
| Đội ngũ AI — phương án B | Từng Skill quyết định số lượng nhân viên, tên riêng, ngoại hình, tính cách, chuyên môn, bộ nhớ, phong cách làm việc và quan hệ phối hợp. Không cố định nhân sự trong ứng dụng. |
| Văn phòng — phương án B | Isometric 3D, nhân vật chibi chuyển động theo công việc thật. Có phương án nhẹ cho máy yếu. |
| Tổ chức dự án — phương án C | Hỗ trợ dự án độc lập, một dự án nhiều tập và Series gồm nhiều dự án. |
| Khi cảnh lỗi — phương án C | Tiếp tục cảnh độc lập. Hết lượt thử bình thường thì giao Agent sửa lỗi phân tích và thử khắc phục thêm một lần nếu phù hợp. Sau đó chuyển người dùng xử lý. |
| Điều khiển | Có Muse Director trò chuyện trực tiếp. AI bên ngoài có thể kết nối, giao việc, đọc trạng thái và điều khiển qua MCP. |
| Độ bền | Lưu tiến trình từng cảnh, khôi phục sau khi tắt phần mềm, mất điện hoặc crash. Duy trì nhân vật, bối cảnh và cốt truyện qua nhiều tập. |
| Thương mại | Studio và Nam Drama V52 miễn phí. Router có bản quyền riêng, chưa chốt giá. HTMediaKey quản lý giá Skill. Quyền Skill trả phí vĩnh viễn, một máy/key, quản trị viên gỡ máy, cập nhật miễn phí cùng ID. GitHub công khai. |

**Các lựa chọn kỹ thuật bên dưới là đề xuất triển khai.** Dùng chung bộ điều phối cho UI, Muse Director và MCP. Chủ sản phẩm đã yêu cầu cả chat và MCP, chưa chọn AI nào được ưu tiên khi có lệnh xung đột. Mặc định tôn trọng lệnh dừng của người dùng, kiểm tra phiên bản trạng thái trước khi nhận lệnh khác. Mặc định hỏi trước khi khôi phục tác vụ có thể phát sinh chi phí.

## 3. Bản đồ mã nguồn đã đối chiếu

Thư mục gốc trên Windows là `D:\muserouter`. Phần Studio chính nằm trong `studio/infinite_canvas/`. Các đường dẫn dưới đây tương đối với thư mục này, trừ khi ghi rõ.

| Vị trí | Điều cần đọc hoặc mở rộng |
|---|---|
| `AGENTS.md`, `package.json` | Quy ước của dự án, pnpm, kiểm thử và cấu trúc monorepo. |
| `packages/server/src/server/swarm-store.ts` | Schema Zod, import, kiểm tra gói, cài đặt, danh mục và quyền. `workflowAgentSchema` hiện chỉ giữ các trường đã khai báo. Bổ sung schema trước khi lưu hồ sơ mới. |
| `packages/server/src/server/swarm-workflow.ts` | Tạo dự án, sao chép workflow và thư mục Agent, `executeRunLoop`, `saveRunState`, `activeRuns`, duyệt, hủy, chạy lại, SSE. |
| `packages/server/src/server/http.ts`, `mcp.ts` | Đăng ký API và công cụ MCP. Dùng lại service chung. |
| `packages/workbench/src/pages/swarm/`, `services/api/swarm.ts` dưới `packages/workbench/src/` | Trang Đa Agent, dữ liệu dự án, nhân vật, video mẫu, hiển thị tiến độ. |
| `packages/workbench/src/pages/skill-store/` | Xem trước đội ngũ, trạng thái cài đặt và cập nhật. |
| `apps/cli/ui/src/`, `apps/web/src/` | Đồng bộ navigation và router cho những giao diện có hỗ trợ. Kiểm tra khả năng backend trước khi bật thao tác. |
| `packages/model-runtime/src/call-scripts/muse.ts`, `execute.ts` | Giao thức gọi AI, nhận ID tác vụ video, truy vấn và tải kết quả. |
| `packages/server/src/server/{movie-render,hyperframes,qc-gate}.ts` | Dựng phim, kiểm tra chất lượng và lưu bằng chứng. |

Gói mẫu từ gốc kho: `studio/swarm_templates/nam-drama-muse-v52/`. Đọc `workflow.json`, các thư mục vai trò, `02_Cong_Cu_Va_Scripts/swarm_episode_runner_template.py` và `04_Swarm_Office_3D_UI/`. Văn phòng mẫu có HTML, máy chủ Python và BAT. Đánh giá tài nguyên có thể tái sử dụng, không tự chạy máy chủ phụ khi cài gói.

Studio chạy tại `http://127.0.0.1:18620`, MCP tại `/mcp`, Router mặc định `http://127.0.0.1:18610/v1`. Đọc thêm `.agents/skills/muse-studio/SKILL.md` từ gốc kho. Giữ các model Muse hiện có, tỷ lệ 9:16, 16:9, 1:1 và giới hạn video 1–10 giây mỗi lần tạo. Phim dài phải chia cảnh rồi dựng.

## 4. Hợp đồng dữ liệu nhân viên theo Skill

### 4.1. Nguyên tắc

1. `workflow.json.agents[]` là nguồn xác định danh sách nhân viên. Dùng `agent.id` làm khóa ổn định trong gói. `steps[].agentId` xác định người phụ trách bước. Không suy ra số nhân viên từ số bước, tên thư mục hoặc số file SKILL.md.
2. Một nhân viên có thể phụ trách nhiều bước hoặc chỉ điều phối. Các kỹ năng con là năng lực của nhân viên đó. Không tự tạo thêm một nhân viên cho mỗi kỹ năng con.
3. Muse Director, bộ lập lịch, quản lý dữ liệu và xử lý lỗi là chức năng nền tảng. Chỉ hiện thành nhân vật khi có cấu hình rõ ràng. Không tự thêm người vào đội hình chuyên môn. Nếu Skill có Coordinator hoặc chuyên gia sửa lỗi thì ưu tiên ủy quyền đúng vai trò.
4. Phân biệt **nhân viên AI** làm việc tại văn phòng với **nhân vật trong phim** xuất hiện trong nội dung. Đổi avatar biên kịch không được thay mặt diễn viên.
5. Mỗi dự án lưu phiên bản gói và bản chụp cấu hình. Mỗi lần chạy lưu chính xác phiên bản prompt, script, tài nguyên và đầu vào cần để tái lập. Hiện có đường chạy lấy script từ thư mục gói đang cài. Cần xử lý cả đường này để bản cập nhật không âm thầm đổi logic dự án cũ.

### 4.2. Ví dụ phần tử agents[] đề xuất

Giữ trường cũ. Đặt hồ sơ mở rộng trong `profile` tùy chọn. Ví dụ dưới đây minh họa một nhân viên, không thay thế toàn bộ workflow V52.

```json
{
  "id": "director",
  "name": "Đạo diễn",
  "role": "Đạo diễn hình ảnh",
  "folder": "01_Skills_Theo_Vai_Tro/02_role_director",
  "defaultModel": "muse-chat",
  "temperature": 0.7,
  "profile": {
    "displayName": "Quốc Huy",
    "personality": ["cầu toàn", "điềm tĩnh"],
    "specialties": ["bố cục", "góc máy", "ánh sáng"],
    "workingStyle": "Đối chiếu ảnh nhân vật trước khi chốt từng cảnh.",
    "reportsTo": "coordinator",
    "memory": { "scope": "project", "sharedWith": ["qc_auditor"] },
    "avatar": {
      "model": "builtin:chibi-03",
      "outfit": "director",
      "accessory": "camera",
      "workstation": "director_desk",
      "animation": "directing"
    }
  }
}
```

- Thêm kiểu và kiểm tra dữ liệu ở server, DTO, giao diện, quy trình import/export được phép, sao chép dự án và MCP. Kiểm tra đủ một vòng đọc → lưu → mở lại. Không bỏ mất trường mới sau Zod parse.
- Tên hiển thị ưu tiên tên người dùng tùy chỉnh trong dự án → tên trong profile → tên gốc. Hồ sơ cũ thiếu dữ liệu được cấp ngoại hình ổn định theo ID và vai trò, không đổi ngẫu nhiên sau mỗi lần mở.
- Tính cách, chuyên môn và phong cách phải ảnh hưởng tới chỉ dẫn Agent khi thực thi. Giữ nguyên yêu cầu đầu ra JSON, giới hạn model, phê duyệt và quyền truy cập. Không để văn bản trong gói tự cấp quyền.
- Từ chối trùng ID, bước tham chiếu Agent thiếu, vòng lặp cấp trên, đường dẫn thoát khỏi gói. Thiếu trang phục hay mô hình thì dùng mặc định, có cảnh báo. Không chạy JavaScript tùy ý từ cấu hình 3D.
- Chợ trước khi mua chỉ hiển thị thông tin cho phép công khai. GitHub public không chứa ZIP trả phí, prompt riêng, key hoặc bộ nhớ khách hàng.

### 4.3. Mẫu kiểm chứng bắt buộc

Nam Drama V52 có 6 nhân viên: `coordinator`, `showrunner`, `director`, `producer`, `qc_auditor`, `ops_delivery`. Có 6 bước gồm lập blueprint, tạo keyframe, duyệt keyframe, sản xuất, duyệt video và bàn giao. QC phụ trách hai cổng duyệt. Coordinator không trực tiếp đứng tên bước trong workflow hiện tại. Vẫn phải thấy đủ 6 nhân viên, chỉ báo đang làm việc khi có sự kiện thật.

Tạo thêm hai gói mẫu tạm có 3 và 15 nhân viên để chứng minh giao diện, bàn làm việc và phân công không phụ thuộc V52. Không đăng gói thử lên chợ.

## 5. Mô hình vận hành và lưu dữ liệu

```mermaid
flowchart TD
    UI[Giao diện Studio] --> CMD[Dịch vụ lệnh và kiểm tra quyền]
    CHAT[Muse Director] --> CMD
    MCP[MCP cho AI bên ngoài] --> CMD
    CMD --> Q[Hàng đợi bền vững]
    Q --> RUN[Bộ thực thi workflow của Skill]
    RUN --> WORK[Agent, MuseRouter, script, dựng phim, QC]
    WORK --> SAVE[Trạng thái, tệp kết quả và sự kiện]
    SAVE --> Q
    SAVE --> VIEW[Trung tâm sản xuất và văn phòng 3D]
```

Đề xuất SQLite cục bộ cho lịch chạy, trạng thái, khóa công việc và sự kiện. Kiểm tra runtime Node của bản phát hành trước khi chọn thư viện. Ảnh, video, kịch bản, phụ đề và dự án giữ trên đĩa theo cấu trúc hiện có, kể cả thư mục lưu tùy chỉnh. Không dùng database HTMediaKey cho dữ liệu sản xuất.

| Đối tượng | Trường hoặc quan hệ cần có |
|---|---|
| Series, Project, Episode | Project có thể không có Series. Tập thuộc một Project. Dự án một tập mở trực tiếp, không ép tạo Series. |
| PackSnapshot, AgentProfile | ID gói, phiên bản, mã băm nội dung, danh sách Agent, chỉ dẫn, script và tùy chỉnh. |
| Run, Step, Scene | ID riêng, quan hệ phụ thuộc, trạng thái, phiên bản đầu vào, thứ tự, thời điểm và nguyên nhân dừng. |
| Job, Attempt | ID lệnh chống trùng, loại tài nguyên, số lần thử, thời điểm thử lại, mã tác vụ Router, chủ xử lý và hạn giữ việc. |
| Artifact, SceneVersion | Đường dẫn tương đối, kích thước, mã băm, thông số media, phiên bản được chọn, kết quả QC. |
| Gate, Decision | Đầu ra đang duyệt, người hoặc Agent duyệt, quyết định, góp ý, thời điểm và phiên bản. |
| Memory, Continuity | Phạm vi, nguồn, nhân viên được đọc, tập có hiệu lực, phiên bản và trạng thái phê duyệt. |
| Event | Số thứ tự tăng dần, runId, stepId, sceneId, agentId, loại, thời điểm và dữ liệu hiển thị tối thiểu. |

Chọn một nguồn trạng thái có thẩm quyền cho từng loại dữ liệu. Nếu dùng SQLite làm nguồn cho tiến trình mới, `run.json` là bản xuất có thể tái tạo. Tránh hai nguồn cùng ghi đè nhau. Bảo toàn khả năng mở dự án cũ, không tự sửa hàng loạt dữ liệu của người dùng. Thử với bản sao trước khi nâng cấp định dạng.

## 6. Khôi phục, thử lại và quản lý phiên bản cảnh

### 6.1. Vòng đời

- Trạng thái công việc đề xuất: `queued`, `running`, `waiting_remote`, `waiting_gate`, `retry_wait`, `paused`, `interrupted`, `needs_review`, `completed`, `failed`, `cancelled`. Lập bảng chuyển trạng thái trước khi triển khai. Giữ tương thích cách UI đọc trạng thái hiện tại.
- Ghi ý định gửi trước khi gọi Router. Lưu ID trả về ngay khi nhận. Sau khi tải, ghi tệp tạm, kiểm tra bằng công cụ phù hợp, đổi tên rồi mới xác nhận hoàn thành. Lưu thay đổi trạng thái và sự kiện trong cùng giao dịch khi có thể.
- Khi khởi động lại, tìm nhiệm vụ mất chủ xử lý, đọc checkpoint và đối chiếu tệp thật. Có ID từ xa thì hỏi trạng thái cũ và tải tiếp. Nếu mất kết nối đúng lúc gửi mà chưa biết hệ thống đã nhận hay chưa, đối soát trước. Nếu không xác minh được, yêu cầu người dùng quyết định trước khi phát sinh lượt tạo mới.
- Không dựa riêng vào `activeRuns` hoặc callback đang ở RAM. Khôi phục cổng duyệt đang chờ. Không tự duyệt, không chạy lại tác vụ đã hủy, không coi file 0 byte là thành công. Đóng tab, đóng ứng dụng và mất điện là ba tình huống khác nhau.
- Nút Tạm dừng chặn cấp việc mới. Tác vụ từ xa đã gửi có thể tiếp tục, phải hiển thị rõ và lưu kết quả. Hủy cần dừng tiến trình con do phiên đó sở hữu khi có thể, bỏ lịch thử lại và giữ kết quả hợp lệ đã có.

### 6.2. Đặc thù script V52

Script Python hiện xử lý nhiều cảnh qua `ThreadPoolExecutor` trong một bước. Chỉ khôi phục ở cấp bước sẽ có nguy cơ làm lại cả lô. Thiết kế giao thức giữa Node và Python cho từng cảnh. Ví dụ dùng JSON Lines cho các sự kiện `scene_started`, `remote_submitted`, `artifact_ready`, `scene_failed`. Log thông thường đi luồng riêng. Cho script nhận danh sách cảnh còn thiếu, giới hạn số worker và thư mục phiên bản. Tách trạng thái tạo video, Whisper, ghép phim và QC để lỗi hậu kỳ không kích hoạt lại tạo video.

### 6.3. Quy tắc xử lý lỗi

| Tình huống | Hành động |
|---|---|
| Mất mạng, quá tải, lỗi tạm thời | Chờ có mạng hoặc thử lại theo lịch, tôn trọng thời gian chờ dịch vụ trả về. |
| Video đã tạo nhưng file tải hỏng | Tải lại và xác minh trước khi cân nhắc tạo lại. |
| Thiếu quyền, hết hạn mức, thiếu dung lượng | Dừng phần bị ảnh hưởng, báo nguyên nhân và cách tiếp tục. Không lặp yêu cầu. |
| Nội dung bị dịch vụ từ chối | Đưa về người dùng xem xét, không tự tìm cách vượt giới hạn. |
| Lỗi có thể sửa sau khi hết lượt | Agent sửa lỗi xem bằng chứng, ghi chẩn đoán, đề xuất thay đổi và thử tối đa một lần trong ngân sách. |
| Vẫn thất bại hoặc sai nhân vật nghiêm trọng | Đánh dấu cần xử lý, tiếp tục cảnh độc lập, chặn bàn giao bản hoàn chỉnh nếu thiếu cảnh bắt buộc. |

Mặc định đề xuất 1 lần ban đầu + tối đa 3 lần thử lại sau 15, 45, 120 giây + tối đa 1 lần sửa cuối. Không áp dụng máy móc cho mọi lỗi. Dùng chung bộ đếm giữa script, workflow, Router và Agent để không nhân số lần thử. Tách lượt tải lại khỏi lượt tạo AI. Ghi rõ chi phí dự kiến nếu có dữ liệu.

Giữ V1, V2, V3 của từng cảnh và cho chọn bản dùng trong phim. Đổi lựa chọn chỉ làm mất hiệu lực các bước phụ thuộc như phụ đề, ghép phim và QC liên quan. Giữ lịch sử bản đã duyệt. Không tự xóa hoặc ghi đè media gốc.

## 7. Series, nhân vật và trí nhớ

1. **Hồ sơ diễn viên:** ID ổn định, ảnh chính diện, 45 độ, toàn thân, đặc điểm, giọng nói nếu dịch vụ hỗ trợ, trang phục và khóa từng đặc điểm. Tái sử dụng dữ liệu nhân vật đang có.
2. **Thư viện bối cảnh:** ảnh mẫu, ánh sáng, vị trí, hướng nhìn, đạo cụ, sơ đồ chỗ ngồi. Gán theo tập hoặc cảnh, có ngoại lệ được duyệt.
3. **Bộ nhớ cốt truyện:** quan hệ, thông tin đã tiết lộ, sự kiện, thương tích, trang phục đang dùng, tình tiết bỏ ngỏ và tình huống đã khai thác. Mỗi thay đổi có nguồn từ tập và cảnh cụ thể.
4. **Bộ nhớ nhân viên:** tách chỉ dẫn gốc của Skill, kinh nghiệm trong dự án, ghi chú cá nhân và dữ liệu được chia sẻ. Mặc định cô lập giữa dự án. Chỉ chia sẻ trong Series khi có cấu hình rõ ràng. Có thể xem, sửa, xóa hoặc hoàn tác ghi nhớ.
5. **Cập nhật sau duyệt:** ghi đề xuất trước, chỉ đưa vào cốt truyện chính thức khi tập được duyệt. Tập chạy song song đọc bản chụp theo thứ tự câu chuyện. Nếu sửa tập trước, chỉ đánh dấu các cảnh bị ảnh hưởng, không tự tạo lại toàn bộ Series.
6. **Kiểm tra liên tục:** đối chiếu ảnh mẫu và cảnh liền kề, lưu ảnh bằng chứng, lý do và mức tin cậy. Không hứa đồng nhất tuyệt đối. Nếu độ tin cậy thấp, yêu cầu người duyệt. Tôn trọng giới hạn ảnh đầu vào của từng model.

**Ca nghiệm thu:** nhân vật bị thương ở tay trái trong tập 5, mặc áo trắng ở tập 6. Hệ thống phải giữ vết thương và chỉ đổi trang phục. Khi tập 5 chưa được duyệt, tập 6 phải chỉ rõ dữ liệu đang tạm tính. Không làm lộ ký ức sang Series khác.

## 8. Trung tâm sản xuất và hàng đợi

- Thêm mục **Trung tâm sản xuất** và **Thư viện nhân vật**. Tận dụng trang Đa Agent cho chi tiết từng dự án. Có tìm kiếm, lọc Series, tập, trạng thái, số cảnh hoàn thành, lỗi, tiến độ, tác vụ đang chạy và thời gian chờ.
- Nhập yêu cầu hàng loạt, ví dụ 30 tập × 90 giây. Hiển thị kế hoạch, cảnh dự kiến, tài nguyên và giới hạn trước khi chạy. Cho sản xuất tập mẫu trước rồi duyệt phần còn lại. Không mặc định tạo hàng trăm video khi người dùng mới yêu cầu lập kế hoạch.
- Hỗ trợ ưu tiên, tạm dừng, tiếp tục, hủy, chạy lại cảnh lỗi, đổi phiên bản, dừng cấp việc toàn hệ thống. Phân biệt ba chế độ thủ công, bán tự động và tự động. Không tự mở cổng duyệt bắt buộc do người dùng đặt.
- Giới hạn tổng số việc đồng thời trên máy theo loại, bao gồm cả tiến trình con. Mốc thử ban đầu: chat 2, ảnh 5, video 5, phân tích 2, Whisper 1, dựng phim 1. Đây là cấu hình có thể chỉnh, cần đo hiệu năng thực tế.
- Chia tài nguyên công bằng, tránh dự án dài chiếm toàn bộ hàng đợi. Việc chờ duyệt hoặc chờ lịch thử lại không giữ worker. Tác vụ từ xa đang xử lý vẫn phải tính vào hạn mức tương ứng.
- Một lệnh từ hai tab hoặc MCP gửi lại cùng ID chỉ sinh một công việc. Phân biệt lỗi một cảnh với lỗi cả dự án. Khi AI ngoài ngắt kết nối, server Studio vẫn tiếp tục xử lý công việc đã nhận.

**Ca nghiệm thu:** 10 dự án mỗi dự án yêu cầu 5 luồng video, trần chung là 5. Đo số tác vụ thực ở Router trong toàn bộ phiên, kể cả khi thử lại và khôi phục, luôn không quá 5.

## 9. Muse Director và AI bên ngoài qua MCP

Muse Director nhận yêu cầu tự nhiên, lập kế hoạch có cấu trúc, giải thích tác động, gửi lệnh và theo dõi kết quả. Coordinator của Skill quản lý chuyên môn theo workflow. Cả hai dùng cùng quyền và quy tắc sản xuất như giao diện.

### Luồng mẫu

> Sản xuất 20 tập, mỗi tập 1 phút, giữ nguyên nhân vật, đổi bối cảnh sang thành phố. Làm tập 1 cho tôi duyệt trước.

Director tạo kế hoạch 20 tập, hiển thị dự kiến, chỉ đưa tập 1 vào hàng đợi sau khi được phép. 19 tập còn lại chờ quyết định. Khi người dùng yêu cầu thay trang phục từ tập 10, chỉ cập nhật phạm vi đó và báo các cảnh sẽ cần tạo lại.

### Công cụ

Mở rộng MCP sẵn có. Kiểm tra danh sách công cụ thật trước khi thêm. Giữ các tên đã có: `swarm_store_list`, `swarm_project_list`, `swarm_project_create`, `swarm_run_start`, `swarm_run_status`, `swarm_gate_decide`.

| Nhóm | Tên đề xuất bổ sung theo từng giai đoạn |
|---|---|
| Nhân viên | `agent_list`, `agent_status`, `agent_assign`, `agent_message`, `agent_result` |
| Tiến trình | `production_pause`, `production_resume`, `production_recover`, `production_cancel`, `production_logs` |
| Phim nhiều tập | `series_create`, `series_plan`, `episode_generate_batch`, `series_memory_read`, `series_memory_update` |
| Diễn viên và bối cảnh | `character_list`, `character_create`, `character_lock`, `character_verify`, `location_create`, `location_lock` |
| Cảnh | `scene_list`, `scene_inspect`, `scene_versions`, `scene_select_version`, `scene_regenerate`, `scene_repair` |
| Điều phối | `queue_list`, `queue_add`, `queue_priority`, `queue_retry_failed`, `queue_concurrency` |

Mỗi công cụ có schema đầu vào, phạm vi dự án, mã lỗi ổn định, ví dụ và kết quả có ID theo dõi. Lệnh thay đổi dữ liệu cần ID chống trùng và kiểm tra quyền. Lệnh dài trả ID sớm rồi cho truy vấn tiến độ. Không ghi token, key hoặc nội dung riêng vào nhật ký.

Mục **Cài đặt → Kết nối AI Agent** hiển thị trạng thái, máy khách đang kết nối, quyền theo dự án và nút ngắt kết nối. Mặc định chỉ đọc trong phạm vi cho phép. Xin cấp quyền riêng cho tạo media, sửa dự án, duyệt và xuất. Không tự cho phép xóa dữ liệu, thanh toán, cài gói ngoài hoặc đổi cấu hình hệ thống. Duy trì MCP cục bộ. Mọi kênh phải kiểm tra bản quyền khi sử dụng Skill và Router.

## 10. Văn phòng Isometric 3D

Đọc sự kiện từ bộ thực thi. Văn phòng không điều khiển lịch chạy bằng thời lượng hoạt ảnh. Tắt tab 3D không được làm gián đoạn sản xuất.

- Gợi ý Three.js, React Three Fiber và GLB sau khi kiểm tra phiên bản, giấy phép và hiệu năng. Nạp lười, tái sử dụng mô hình, giải phóng tài nguyên khi đổi phòng. Có chế độ danh sách 2D dùng đủ chức năng.
- Mỗi dự án có phòng theo Skill. Tự bố trí nhân viên và bàn theo số lượng, tránh chồng lấn, có phóng to, thu nhỏ, di chuyển và chọn nhân viên. Không đóng cứng vị trí của 6 nhân viên V52.
- Cho phép `04_Swarm_Office_3D_UI/office.json` tùy chọn để mô tả chủ đề, nội thất, chỗ ngồi và ánh xạ avatar. Không có file thì dùng phòng mặc định. Chỉ dùng tài nguyên được phép phân phối.
- Click nhân viên để xem tên, vai trò, tính cách, nhiệm vụ, cảnh, thời lượng, kết quả, nhật ký và thao tác được phép. Có chỉ báo AI bên ngoài nếu có phiên kết nối thật. Phân biệt khách ngoài với nhân viên do gói cung cấp.

| Sự kiện thực tế | Hiển thị |
|---|---|
| Chưa nhận việc | Ngồi nghỉ, trạng thái sẵn sàng |
| Đang viết, tạo ảnh, tạo video, QC | Hoạt ảnh theo nghề, nhãn nhiệm vụ và tiến độ có thật |
| Bàn giao | Di chuyển hoặc trao tài liệu đúng người nhận |
| Chờ duyệt | Biểu tượng yêu cầu phê duyệt và nút mở kết quả |
| Thử lại, mất kết nối, lỗi | Phân biệt rõ đang chờ, dữ liệu cũ và cần con người xử lý |
| Hoàn thành | Hoạt ảnh ngắn rồi quay về sẵn sàng |

Dùng SSE hiện có, thêm số thứ tự sự kiện và cơ chế lấy bản chụp khi kết nối lại. Xử lý sự kiện trùng, đến muộn, nhiều nhiệm vụ cùng Agent. Không giả lập phần trăm khi backend chưa có số liệu.

## 11. Kiểm soát phạm vi

- Phần lõi dùng chung nằm trong Studio. Skill khai báo chuyên môn, nhân viên, tài nguyên và workflow. Không bắt khách sửa code Studio khi thêm đội ngũ mới.
- Không thay đổi giá, quyền, database khách hàng, cổng, Tunnel, chợ online hoặc mã nguồn Gateway chỉ để làm các tính năng trên. Giữ quyền cũ khi cập nhật cùng ID. Không đưa mã máy chủ vào bản phát hành khách.
- Không phụ thuộc nhà cung cấp AI ngoài để Studio hoạt động. Khi Router không sẵn sàng, người dùng vẫn xem, chỉnh sửa dự án và xử lý dữ liệu cục bộ phù hợp.
- Chưa ưu tiên Telegram, tự tắt máy, đồng bộ đám mây, nhiều máy cùng render, kho nội thất thương mại hay thay thế toàn bộ Canvas. Tách thành đề xuất sau khi phần lõi ổn định.

## 12. Thứ tự triển khai và điều kiện qua giai đoạn

| Giai đoạn | Công việc bàn giao | Nghiệm thu trước khi chuyển tiếp |
|---|---|---|
| 0. Khảo sát | Sơ đồ luồng hiện tại, dữ liệu V52, đường gọi Router, phạm vi thay đổi, bộ dữ liệu thử và bản sao | Mở được dự án cũ trên vùng thử. Xác định nơi nhận task ID và nơi phát sinh luồng con. |
| 1. Đội ngũ theo Skill | Schema profile, đọc chỉ dẫn, trình xem đội ngũ 2D, avatar mặc định, bản chụp gói | V52 đủ 6 người. Gói 3 và 15 người hiển thị đúng. Tên, tính cách, chuyên môn và tùy chỉnh giữ nguyên sau mở lại. |
| 2. Lưu và khôi phục | Trạng thái bền vững, ID tác vụ, checkpoint từng cảnh trong Node và Python, phục hồi gate | Dừng khi xong 7/12 video. Mở lại giữ 7 file hợp lệ, đối soát phần còn lại, không gửi trùng. |
| 3. Sửa lỗi | Phân loại lỗi, lịch thử lại, Agent sửa, phiên bản cảnh, kiểm tra media | Một cảnh lỗi không chặn cảnh độc lập. Không vượt ngân sách. Chọn V2 thay V3 và dựng lại đúng phần. |
| 4. Hàng đợi | Giới hạn tài nguyên toàn cục, ưu tiên, pause/resume/cancel, Trung tâm sản xuất | Thử đồng thời 10 dự án. Giới hạn luồng đúng cả trong script. Không mất hàng đợi sau restart. |
| 5. Series và nhất quán | Tập phim, thư viện diễn viên, trang phục, bối cảnh, bộ nhớ nhân viên và cốt truyện | Dự án đơn hoạt động. Thử 3 tập có thay đổi trang phục, duyệt lại tập trước và kiểm tra cô lập dữ liệu. |
| 6. Director và MCP | Chat điều phối, lập kế hoạch hàng loạt, quyền, lệnh dùng chung và lịch sử | Giao kế hoạch 20 tập, chỉ chạy tập mẫu. Thử ngắt MCP, lặp lệnh, xung đột và thiếu quyền. |
| 7. Văn phòng 3D | Chibi, phòng tùy biến, sự kiện trực tiếp, chế độ nhẹ | 3/6/15 nhân viên đúng vai trò, không báo bận giả. Đóng, mở và mất SSE đều khôi phục đúng. |
| 8. Hoàn thiện | Chạy thử liên thông, tài liệu tác giả Skill, tài liệu người dùng, kế hoạch nâng cấp và quay lui | Có bằng chứng từng ca kiểm tra, danh sách hạn chế, xác nhận bản build và phạm vi phát hành. |

## 13. Bộ kiểm tra trước bàn giao

Theo quy ước kiểm thử của kho. Dùng fixture, mô phỏng Router, thực hiện thủ công trên bản sao hoặc kiểm tra tạm thời khi quy định không cho thêm test vào kho. Không gây mất điện thật, không dừng dịch vụ của người dùng để mô phỏng crash.

- [ ] Cài gói cũ, gói thiếu 3D, gói có profile đầy đủ. Thử lỗi trùng ID, thiếu thư mục và tham chiếu sai.
- [ ] Cập nhật gói khi đang chạy. Phiên hiện tại vẫn dùng đúng script, prompt và nhân viên cũ. Phiên mới dùng bản mới theo lựa chọn.
- [ ] Mất kết nối trước và sau khi nhận task ID, trong lúc tải file, lúc ghép phim và lúc chờ duyệt. Đối chiếu số yêu cầu Router thực nhận.
- [ ] File lỗi, hết dung lượng, mất mạng, hết quyền, từ chối nội dung, quá giới hạn thử lại. Không lặp vô hạn.
- [ ] Hai tab và một MCP gửi cùng lệnh. Mất kết nối giữa chừng. Không nhân đôi công việc, không cho phép thao tác ngoài quyền.
- [ ] Chỉnh sửa bộ nhớ và đổi trang phục ở tập sau. Không thay ngược dữ liệu đã duyệt ở tập trước.
- [ ] Chạy V52 từ blueprint tới bàn giao với hai gate. Kiểm tra ảnh, tiếng Việt, âm thanh, chuyển cảnh và video cuối. Ghi rõ phần nào chỉ mô phỏng.
- [ ] Kiểm tra giao diện sáng/tối, bàn phím, focus, màn hình nhỏ, máy yếu, chuyển phòng nhiều lần, khả năng dùng khi tắt 3D.
- [ ] Kiểm tra Studio miễn phí, V52 miễn phí, Skill trả phí hợp lệ và bị thu hồi, Router ngoại tuyến. Không trộn quyền mua Skill với quyền gọi AI.
- [ ] Không đóng gói dữ liệu khách, key, biên nhận, bộ nhớ cá nhân hay mã máy chủ. Đối chiếu bản sao và quy trình quay lui.

## 14. Mẫu báo cáo AI phải trả sau mỗi giai đoạn

1. **Kết quả người dùng có thể thử** — đường dẫn màn hình, thao tác và kết quả kỳ vọng.
2. **Thay đổi kỹ thuật** — tệp đã sửa, schema, API, MCP, phụ thuộc và tác động tới gói cũ.
3. **Bằng chứng** — ca đã chạy, kết quả, số lần gọi AI, ảnh hoặc log đã loại bỏ thông tin riêng. Tách mô phỏng khỏi kết quả thật.
4. **An toàn dữ liệu** — vị trí bản sao, cách quay lui và phần chưa được kiểm chứng.
5. **Tình trạng phát hành** — đã sửa mã, đã build, đã chạy cục bộ hay đã triển khai. Nêu rõ việc còn lại và trở ngại cụ thể.

**Đích nghiệm thu cuối cùng:** chủ studio cài Skill mới mà không sửa ứng dụng, giao việc cho đúng đội ngũ, duyệt tập mẫu, cho chạy tiếp hàng loạt, có thể khôi phục sau gián đoạn, đổi một cảnh và dựng lại. UI, MCP, Muse Director và văn phòng 3D cùng phản ánh một tiến trình thật.
