# Hợp đồng workspace cho F1, F2 và F3

## Danh tính và quyền

Ứng dụng web có `VITE_API_ENABLED=true` đăng nhập qua API cùng origin. Chế độ frontend độc lập vẫn mở dữ liệu demo trên trình duyệt. Backend khởi động với thư viện trống cho từng workspace.

| Request | Phản hồi và cách dùng |
|---|---|
| `POST /api/auth/register` | Gửi `name`, `email`, `password` dài ít nhất 12 ký tự. Phản hồi chứa `token`. |
| `POST /api/auth/login` | Gửi `email`, `password`, tùy chọn `remember`. Phiên có hạn 12 giờ hoặc 30 ngày khi chọn ghi nhớ. |
| `GET /api/auth/me`, `POST /api/auth/logout` | Gửi `Authorization: Bearer <token>`. Đăng xuất thu hồi phiên tại server. |
| `GET /api/workspaces`, `POST /api/workspaces` | Liệt kê sổ thuộc tài khoản hoặc tạo sổ với UUID mới, tên và nội dung sổ. Server ghi chủ sở hữu từ phiên. |
| `PUT /api/workspace?revision=N`, `DELETE /api/workspace?revision=N` | Gửi bearer và `X-Workspace-ID`. Bản cũ nhận HTTP 409. Xóa sổ thu hồi quyền truy cập và giữ lại ID đã cấp. |

Các API tài liệu, chat, nháp và nhật ký gửi đọc danh tính từ bearer và kiểm tra quyền với UUID trong `X-Workspace-ID`. Thiếu phiên hoặc phiên hết hạn trả 401. Workspace của tài khoản khác trả 404. Quyền ghi cấu hình provider thuộc tài khoản có `accounts.is_admin=1` do người quản trị cấp trong catalog. Tài khoản mới có giá trị 0.

## Giao diện cho Antigravity

- Router chỉ cần danh tính dùng dependency `User`. Router Study cần ID workspace dùng `WorkspaceId`. Cả hai nằm trong `backend/api/identity.py`.
- F1 và Study lấy tài liệu qua `ScopedRepository` trong `backend/api/workspace.py`. Snapshot `WorkspaceRepository` là dữ liệu đọc, dùng cùng chỉ mục và cache embedding cho các request thuộc cùng workspace và revision trong mỗi process. Truyền snapshot vào service, giữ nguyên ID nguồn được chọn. Dùng `doc_id` do server trả về cho trang, dẫn chứng và tệp đính kèm.
- Để lưu bộ học hoặc lần làm, lấy đường dẫn từ `workspace_directory(workspace_id)` với `WorkspaceId` đã xác thực. Dữ liệu Study hiện có trên trình duyệt được lưu trong JSON của notebook. Đáp án riêng và điểm chính thức cần hợp đồng repository của router Study.
- Client dùng `frontend/src/api.ts` cho bearer và header workspace. Nội dung sổ gồm chat, dẫn chứng, tiến độ học và bản nháp UI được cập nhật có kiểm tra revision. Trạng thái duyệt và gửi email thuộc SQLite của backend.

## Lưu trữ và nghiệm thu

Catalog dùng `SQLITE_DB_PATH`. Migration đầu tiên ở `backend/database/migrations/001_owned_workspaces.sql`. Thư mục `workspace-data/<uuid>/` nằm cạnh catalog. `library.sqlite` lưu metadata, chunk và byte gốc trong cùng transaction. `drafts.sqlite` lưu bản duyệt và quyền gửi. Compose mount toàn bộ thư mục tại `/var/lib/workspaceai`. Bản ghi cũ thiếu chủ sở hữu ở ngoài thư mục này cần được đối chiếu trước khi nhập.

`GET /api/health` kiểm tra catalog SQLite. `GET /api/runtime` báo cấu hình model. Dùng `LLM_PROVIDER=ollama` cùng `EMAIL_DISPATCH_MODE=local_mock` để thử soạn thư bằng Ollama và mô phỏng gửi. Khi Ollama không tạo được bản nháp, giao diện hiển thị lỗi và vẫn cho soạn tay.

Để sao lưu nhất quán, dừng các backend đang ghi trước khi sao chép cả volume. Khôi phục vào volume trống, chạy backend và đăng nhập lại. Kiểm tra lịch sử chat, trang nguồn, hash tệp và trạng thái nháp đã gửi. Upload hỗ trợ PDF có text, TXT, MD và CSV, tối đa 10 MiB mỗi tệp.

Bộ test `tests/test_owned_workspaces.py` dùng API thật và SQLite tạm để kiểm tra phiên hết hạn, thu hồi phiên, hai tài khoản với tệp trùng tên, quyền trên trang và nháp, ghi đồng thời, version CSV và giới hạn upload. Dùng `EMAIL_DISPATCH_MODE=local_mock`, `LLM_PROVIDER=mock`, `EMBEDDING_BACKEND=hash` cho kiểm tra nội bộ.

Phạm vi nghiệm thu hiện tại là một instance staging. Trước khi mở public còn cần HTTPS tại ingress, hạn mức theo tài khoản cho đăng nhập và tác vụ tốn tài nguyên, chính sách lưu/xóa vật lý, khôi phục tài khoản và kiểm thử với router Study cùng provider được chọn cho phát hành.
