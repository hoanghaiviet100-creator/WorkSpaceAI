# Phân công WorkspaceAI trong 24–48 giờ

**Mục tiêu** là có một bản staging để nhóm dùng thử ba luồng với tài liệu thật do nhóm chọn. Quyết định mở cho nhiều người dùng dựa trên các điều kiện trong [kế hoạch nghiệm thu](KE_HOACH_HOAN_THIEN_TRUOC_DEPLOY.md). Thời lượng dưới đây là ước tính kể từ khi hai bên bắt đầu.

| Người phụ trách | Ngày 1 | Ngày 2 và đầu ra bàn giao |
|---|---|---|
| **Antigravity · F1 và F2** | F1 từ provider qua QA service tới Chat. Loại xác minh giả, giữ đúng provider, trả câu tổng hợp theo nguồn, xử lý thiếu dữ kiện. Sau commit F1, mở router Study, nối Studio qua API riêng tới Q02–Q06. | Hoàn thiện tóm tắt theo phạm vi, gợi ý hỏi tiếp, quiz/thẻ, giải thích/nguồn và luyện tập. Bàn giao hai commit độc lập, lệnh test, mẫu response và danh sách ca trượt. |
| **Codex · F3 và tích hợp** | Sửa đính kèm và vòng đời nháp, khóa snapshot, bỏ tự duyệt, kiểm tra gửi trùng, gửi thử bằng SMTP mô phỏng. Cung cấp giao diện backend dùng chung cho danh tính, workspace và persistence để Antigravity tích hợp. | Phụ trách auth, quyền trên từng nguồn, SQLite/volume, giới hạn upload, cấu hình và build/test/Compose. Ghép hai nhánh và chạy E2E. Ghi rõ mục còn chặn public deploy nếu vượt thời lượng. |
| **Chủ dự án · Nghiệm thu** | Mở Antigravity trong checkout ổ D và giao khối bên dưới. Chọn một bộ tài liệu được phép dùng, vài câu nhóm đã biết đáp án và mục tiêu học tập. Hai agent có thể bắt đầu bằng fixture có sẵn. | Đọc và chấm câu trả lời, quiz/thẻ trên tài liệu mới. Duyệt một email tới hộp thư thử nếu cần nghiệm thu SMTP thật. Xác định việc đối chiếu tiến độ có bắt buộc cho bản nộp Track C hay không. |

## Nội dung giao cho Antigravity

> Trong checkout ổ D của WorkspaceAI, tạo nhánh `antigravity/f1-f2` từ commit local `cb0ca7f`. Phụ trách F1 và F2 từ UI đến backend. Đọc `PROJECT_HANDOFF.md` tại thư mục gốc và kế hoạch nghiệm thu do chủ dự án gửi. Làm F1 trước, bàn giao commit và test ngay khi luồng đầu chạy được để Codex ghép sớm. Với F1, giữ lựa chọn provider cho toàn bộ lời gọi tới model; phần soạn nội dung email dùng chung provider này. Với F2, tái dùng backend Study, tạo router Study, module API frontend và hợp đồng lưu bộ học/lần làm riêng. Bàn giao thay đổi cần đăng ký router và migration cho Codex. Dùng dữ liệu thử, provider mock khi chạy CI và ghi riêng kết quả dùng model thật. Chạy test theo từng mốc, gửi mã commit, các file dùng chung cần chạm và lỗi còn lại cho chủ dự án để chuyển lại cho Codex.

## Ranh giới sửa file và cách ghép

- **Antigravity** sở hữu `qa_service.py`, `llm_provider.py`, prompts, citation verifier, nhóm `f2_*`, Chat, Studio và các component học tập. Dùng module API F1/F2 riêng khi có thể. Đặt test hồi quy F1/F2 cạnh các test tính năng hiện có.
- **Codex** sở hữu email service/FSM/routes/UI, `backend/main.py`, auth/workspace dependency, repository/DDL dùng chung, `frontend/src/api.ts`, Docker, CI và test F3. Với persistence, Antigravity xác định dữ liệu Study cần đọc/ghi; Codex sở hữu thứ tự migration, quyền và transaction. Cả hai bên giữ hợp đồng citation có `doc_id`, phiên bản/hash, trang và dòng.
- **Trong 4 giờ đầu:** thống nhất một response F1, ví dụ quiz/flashcard, trạng thái cần review và cách truyền workspace đã xác thực vào service. Phần giao diện có thể dùng response mẫu trong test để phát triển song song. Tại staging phải dùng backend thật.
- **Cuối ngày 1:** cùng chạy ba đường ngắn với một tài liệu thử: hỏi và mở dẫn chứng, tạo quiz và một bộ thẻ, lập nháp email rồi duyệt gửi mô phỏng. Bàn giao commit nhỏ bằng mã SHA. Tránh sửa đồng thời một checkout hoặc ghi đè nhánh của nhau.
- **Ngày 2:** chạy trên cùng một commit tích hợp. Kiểm thêm trường hợp thiếu bằng chứng, ngắt Ollama, tài liệu đổi phiên bản, hai tài khoản khác nhau, hai lần gửi, lỗi SMTP không rõ kết quả, tải lại trang và khởi động lại container. Giao kèm kết quả build/test, lỗi còn mở và trạng thái từng luồng.

**Khi thiếu thời gian:** ưu tiên F1 đúng nguồn, F2 tạo được cả quiz lẫn thẻ và F3 gửi đúng bản đã duyệt. Có thể hoãn nhập URL, định dạng Office, tối ưu vector và CC nếu UI phản ánh đúng phạm vi. Khi quyền workspace, persistence, cổng gửi hoặc bộ test/build còn lỗi, giữ bản dùng thử ở môi trường nội bộ. Mỗi chức năng chỉ được ghi “đạt” khi có kết quả trên commit tích hợp.
