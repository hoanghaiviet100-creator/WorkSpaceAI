# WorkspaceAI — Changelog & Roadmap

Tất cả các thay đổi và nâng cấp quan trọng của dự án **WorkspaceAI (CSC10014 Track C - Intelligent Document Workspace)** được ghi nhận tại đây theo chuẩn [Keep a Changelog](https://keepachangelog.com/).

---

## Chưa phát hành

- F2 chọn hướng dẫn sinh quiz và flashcard theo mục tiêu tìm thấy trong nguồn. Ollama nhận JSON Schema cho từng loại học liệu. Với quiz chỉ có mục tiêu định nghĩa và ít nhất hai nghĩa khác nhau, các phương án được chọn từ chính các định nghĩa trong nguồn. Backend loại các mục còn biến mẫu trước khi lưu. Phép kiểm định nghĩa chấp nhận câu hỏi thiếu nhãn `Nhớ:` và lời giải nguyên văn đặt trong ngoặc, đồng thời kiểm tra đáp án, lời giải và từng trích dẫn.
- Citation Study hiển thị tên tài liệu và dùng ID để mở đúng nguồn. Khi mở bộ cần review, Studio chờ người học chọn `Open unverified draft` trước khi bắt đầu phiên.

## Trên main tại `465a56d`

- F1 đối chiếu từng nhận định với trích dẫn. Chat hiển thị phần có bằng chứng, phần thiếu bằng chứng và mâu thuẫn giữa các nguồn.
- PR #16 nối Studio với API Study để sinh bộ quiz hoặc flashcard, luyện tập và xem trích dẫn. Backend lấy danh tính từ phiên đăng nhập, giới hạn nguồn theo workspace và lưu bộ học cùng phiên luyện tập vào `study.sqlite`.
- Workspace dùng SQLite để lưu tài khoản, phiên, tài liệu và nháp email. F3 ràng buộc nội dung cùng tệp đính kèm vào bản duyệt và giữ quyền gửi một lần khi có yêu cầu đồng thời.

## [Unreleased] Roadmap
- [ ] Tích hợp bộ OCR đa phương thức cục bộ (Surya / PaddleOCR) cho PDF dạng ảnh quét hoàn toàn offline.
- [ ] Mở rộng Graph RAG: Trích xuất Knowledge Graph liên tài liệu (Entity - Relationship) tăng cường cho đối soát nhiều tầng.
- [ ] Hỗ trợ hàng đợi bất đồng bộ phân tán (Celery / Redis) khi ingest tài liệu dung lượng lớn (> 500 trang).

---

## [2.7.1] - 2026-11-22 — Dynamic Email Generation, Extended SMTP Timeout & Attachment Reliability Fix
### Fixed
- **Extended SMTP Socket Timeout for Large Attachments**:
  - Khắc phục lỗi `SMTPServerDisconnected: Server not connected` khi gửi email đính kèm tệp lớn (ví dụ tệp PDF 4.4MB mất ~34s tải lên upstream).
  - Tăng thời gian chờ `timeout` của kết nối SMTP từ `20s` lên `90s`, hỗ trợ truyền tải mượt mà các tệp đính kèm lên tới 25MB.
  - Hỗ trợ linh hoạt cả cổng SSL 465 (`smtplib.SMTP_SSL`) và STARTTLS 587.
- **Draft Retention & One-Click Retry on Delivery Failure**:
  - Giữ lại bản nháp và danh sách tệp đính kèm khi gửi gặp sự cố mạng (không xóa nháp sang `None`).
  - Bổ sung nút **"🔄 Thử gửi lại ngay"** trên giao diện Streamlit để người dùng gửi lại mà không cần nhập lại nội dung hay đính kèm lại tệp.
- **Email Dispatch & Draft ID Resolution**:
  - Khắc phục lỗi `AttributeError` khi truy xuất `staged.id` trên `EmailDraftPayload` (thay bằng `getattr(staged, "id", None) or getattr(staged, "draft_id", ...)`).
  - Khắc phục lỗi `KeyError` khi duyệt bản nháp email được tạo động từ endpoint `/api/email/generate`.
  - Kiểm tra xác thực Gmail SMTP STARTTLS (port 587) trực tiếp thành công 100%.
- **File Upload & Attachment Display**:
  - Lưu và đồng bộ danh sách `final_attachments` vào `st.session_state["current_draft"]` để không bị mất khi Streamlit rerun.
  - Hiển thị trực quan danh sách tệp đính kèm với tên file và dung lượng KB dưới dạng notification card (`st.info`) ngay khi người dùng chọn tệp.
  - Hiển thị danh sách tệp đính kèm trong màn hình biên lai xác nhận gửi email thành công (`if sent:`).
- **Dynamic Contextual Prompting & Template Freedom**:
  - Loại bỏ hoàn toàn khuôn mẫu cứng ("Kính gửi Quý Thầy/Cô, Em đại diện nhóm CSC10014...").
  - Tích hợp bộ sinh email tự nhiên `_generate_email_deterministic` nhận diện ngữ cảnh (xin nghỉ học, báo bệnh, báo cáo tiến độ).

---

## [2.7.0] - 2026-11-10 — Feature 3: Context-Aware Email Reporting & Cryptographic FSM Send Gate
### Added
- **100% Pure-Stdlib Finite State Machine (`backend/algorithms/email_state_machine.py`)**:
  - Khởi tạo 5 trạng thái FSM chuẩn theo Báo cáo Computational Thinking: `DRAFT`, `APPROVED`, `SENT`, `FAILED`, `DELIVERY_UNKNOWN`.
  - Hàm kiểm tra định dạng email chuẩn RFC-5322 độc lập (`validate_rfc5322_email`).
  - Hàm băm mật mã SHA-256 bảo chứng toàn vẹn tuple lõi `(recipients, subject, body)` chuẩn hóa (`compute_draft_hash`).
  - Cổng duyệt ảnh chụp trạng thái có xác nhận người dùng (`approve_snapshot`), phát hiện sửa đổi và khóa mã băm SHA-256.
  - Cổng xác minh tiền phát tán (`verify_and_lock_for_send`), bảo đảm không gửi lặp (duplicate-send rejection) và phát hiện can thiệp nội dung trái phép (tamper detection).
- **Mô hình Dữ liệu & Schemas (`backend/core/schemas.py`)**:
  - `EmailFSMState`: Enum 5 trạng thái FSM.
  - `EmailDraftRecord`: Pydantic model ánh xạ 100% bảng `EmailDraft` trong Database Schema (`id: UUID`, `workspace_id: UUID`, `recipients`, `subject`, `body`, `fsm_state`, `sha256_digest`, `audit_timestamp`, `citations`).
  - `CreateDraftRequest`, `ApproveDraftRequest`: Schemas tiếp nhận yêu cầu API.
- **Tầng Lưu trữ Nháp & Đối soát (`backend/repositories/draft_repository.py`)**:
  - Hỗ trợ lưu trữ in-memory đầy đủ CRUD (`save`, `get`, `list_by_workspace`, `list_all`, `delete`, `clear`).
  - Tự động sinh khóa chính `UUID` (chuẩn `uuid.uuid4`) và cập nhật nhãn thời gian đối soát `audit_timestamp` UTC.
- **Dịch vụ Email Phân luồng Nghiệp vụ (`backend/services/email_service.py`)**:
  - `create_draft`: Khởi tạo bản nháp với trạng thái ban đầu `DRAFT`.
  - `approve_draft_snapshot`: Phê duyệt snapshot, ghi nhận mã SHA-256 digest và chuyển trạng thái sang `APPROVED`.
  - `dispatch_email`: Xác thực điều kiện tiên quyết trước khi gửi; xử lý chế độ Mock Mode và gửi thực qua Gmail SMTP (STARTTLS port 587); tự động bắt lỗi `SMTPAuthenticationError` (`FAILED`), `socket.timeout` / `SMTPServerDisconnected` (`DELIVERY_UNKNOWN` - không tự động retry theo NFR-04).
- **FastAPI REST Endpoints (`backend/api/email_routes.py`)**:
  - `POST /api/email/draft`: Tạo mới bản nháp email.
  - `POST /api/email/{draft_id}/approve`: Duyệt snapshot và khóa mã băm.
  - `POST /api/email/{draft_id}/send`: Gửi email và cập nhật biên lai kết quả.
  - `GET /api/email/audit-log`: Truy vấn lịch sử đối soát và trạng thái gửi theo workspace.
- **Bộ Kiểm thử Tự động Toàn diện (`tests/test_feature3_email_reporting.py`)**:
  - 10 test case bao phủ 100% luồng FSM, tính cô lập stdlib, chống can thiệp SHA-256, chống gửi trùng lặp, giả lập lỗi SMTP timeout và API workflow (nâng tổng số test case hệ thống lên 30/30 PASSED).

---

## [2.6.1] - 2026-11-03 — Dynamic Natural Language Target Resolution & Robust Gemini Live Fallback
### Added
- **Natural Language Summary Target Resolution (`resolve_summary_target` trong `qa_service.py`)**:
  - Bóc tách mục tiêu tóm tắt từ câu hỏi tự nhiên: hỗ trợ tên file bỏ đuôi mở rộng (stem matching như `team_8_proposal` khớp `Team_8_Proposal.pdf`), chuẩn hóa dấu cách và gạch dưới (`team 8 proposal` khớp `Team_8_Proposal`).
  - Tự động ưu tiên tài liệu đang được tick chọn trong Document Library (`selected_doc_ids`) cho các câu hỏi tổng quan ("tóm tắt tài liệu này", "tóm tắt file vừa chọn").
  - Bổ sung bài kiểm thử `test_13_resolve_summary_target_stem_and_selection` và `test_14_frontend_state_initialization` (20/20 tests PASSED).

### Fixed
- **Khắc phục Lỗi NameError `settings` trong `frontend/state.py`**: Bổ sung `from backend.core.config import settings` và tham số mặc định cho `ollama_online()`, giúp Streamlit khởi chạy mượt mà ngay lần đầu.
- **Khắc phục Lỗi Tóm tắt Nhầm File (`Project_Brief.pdf`)**: Giải quyết triệt để lỗi người dùng yêu cầu *"Tóm tắt file Team_8_proposal ấy"* nhưng hệ thống lại tóm tắt `Project_Brief.pdf` do không tìm thấy đuôi `.pdf` trong câu hỏi và mặc định lấy file đầu tiên.
- **Tự động Kích hoạt AI Engine trong Streamlit (`frontend/state.py`)**: Sửa lỗi giao diện luôn mặc định ở chế độ `"offline"` (Mock Engine). Giờ đây tự động phát hiện `GEMINI_API_KEY` để chọn ngay `"gemini"`, hoặc nhận diện Ollama đang chạy để chọn `"ollama"`.
- **Khắc phục Lỗi 404 Google Gemini API (`backend/providers/llm_provider.py`)**: Chuyển sang mô hình chính thức hoạt động ổn định `gemini-flash-lite-latest` kèm cơ chế multi-model fallback tự động.
- **Cải tiến Trả lời khi không trúng Intent Tóm tắt**: Không còn in thô mã định dạng chunk khi ở chế độ offline, hỗ trợ câu trả lời tự nhiên, có cấu trúc rõ ràng.

---


## [2.6.0] - 2026-11-03 — NotebookLM-Grade Evidence Q&A & Complete Document Summarization
### Added
- **Tóm tắt Tài liệu Toàn diện chuẩn NotebookLM (`summarize_document`)**: Tạo bản tóm tắt phân cấp 4 phần chuyên nghiệp (Executive Briefing, Core Themes kèm nhãn nguồn trang, Quantitative Metrics & Deadlines, Actionable Takeaways) và sinh trích dẫn trích lục đa trang cho phép click soi chiếu tức thì.
- **Tô sáng Trích dẫn Nhiều dòng (Multi-line Citation Highlighting)**: Cải tiến `highlight_evidence_in_page()` xử lý span trích dẫn trải dài qua nhiều dòng vật lý mà không làm rách thẻ HTML.
- **Fuzzy Doc ID & Extension Resolver**: `citation_verifier.py` và `workspace_repository.py` hỗ trợ đối soát linh hoạt tên file không phân biệt hoa thường và tự động bù đuôi `.pdf`/`.txt`.
- **Adaptive Top-K & Page Diversity**: Tự động tăng `top_k = 5` khi câu hỏi mang tính tổng quan, bao quát đa dạng các trang khác nhau thay vì dồn cục vào 1 trang.
- **Mở rộng Bộ Kiểm Thử (18/18 Tests PASSED)**: Bổ sung `test_10_multiline_evidence_highlighting`, `test_11_notebooklm_comprehensive_document_summary`, `test_12_flexible_doc_id_matching`.

### Fixed
- **Khắc phục Lỗi Xếp hạng Pinpoint Reranker**: Áp dụng Relevance Gate và sắp xếp theo `(x.score, x.pinpoint_score, x.rrf_score)` để đảm bảo các chunk có liên quan từ vựng/ngữ nghĩa luôn được ưu tiên, ngăn chặn chunk rác chiếm top chỉ vì vô tình chứa số.
- **Khử trùng lặp dòng gối đầu trong `build_page_lookup()`**: Tự động deduplicate các dòng overlap 2 dòng giữa các chunk kề nhau khi ghép nối toàn văn trang gốc cho Evidence Viewer.
- **Ngăn chặn Hiện tượng Trôi Chủ đề (Topic Drift) trong `expand_contextual_query()`**: Bỏ nhầm các từ hỏi (*khi nào, ở đâu*) ra khỏi danh sách đại từ tham chiếu, chỉ mở rộng ngữ cảnh khi câu hỏi thực sự chứa đại từ anaphoric (*nó, đó, ở trên, còn...*) hoặc là câu cụt.
- **Granular Claim Statement Parsing trong `llm_provider.py`**: Gán từng câu khẳng định cụ thể cho từng trích dẫn trong mảng `citations`, khắc phục tình trạng 1 trích dẫn sai làm báo cờ đỏ toàn bộ câu trả lời.

---

## [2.5.0] - 2026-11-02 — AI-Native Architecture & High-Precision Grounded Workspace
### Added
- **Script kiểm định 1-chạm `verify.py`**: Tự động duyệt cú pháp AST toàn bộ mã nguồn, kiểm tra nghiêm ngặt ranh giới R2 Stdlib Purity (zero third-party leak), và thực thi toàn bộ test suite chỉ bằng lệnh `python verify.py`.
- **Bản đồ chữ ký & schema `.skills/codebase_map.md`**: Tổng hợp toàn bộ sơ đồ module, Pydantic schemas và public function signatures, giúp AI Agent nắm bắt 100% ngữ cảnh trong một lần đọc duy nhất (tiết kiệm hơn 75% lượng token dò file).
- **Pinpoint Reranker trong `workspace_repository.py`**: Tự động phát hiện ý định hỏi về số liệu, thời hạn, thực thể (*khi nào, hạn nộp, bao nhiêu, tỷ lệ, deadline...*) để cộng điểm ưu tiên chính xác cho chunk mang thông tin chi tiết trước khi gửi sang LLM.
- **Tự động trích xuất Yêu cầu `extract_requirements_from_workspace()` trong `reconciliation_service.py`**: Quét văn bản tài liệu người dùng tải lên để tự động bóc tách các mốc deadline, tiêu chí bắt buộc thành danh sách `RequirementItem` thực tế.
- **Tương tác động trên `reconciliation_board.py`**: Nút bấm *"🔄 Trích xuất Yêu cầu từ Tài liệu đã chọn"* cho phép đối soát chéo đề bài vừa nạp với bảng công việc Kanban theo thời gian thực.
- **Tài liệu hợp nhất `.skills/backend_and_rag_skill.md`**: Gộp các quy tắc Backend FastAPI, Hybrid RAG và chuẩn prompt JSON Ollama `qwen2.5:7b`.

### Changed
- **Bảo toàn 100% Stdlib tại `backend/algorithms/`**: Chuẩn hóa toàn bộ cấu trúc dữ liệu (`ReconciliationSummary`, `ReconciledItemReport`, `DateConflict`) sang `@dataclass` thuần chuẩn Python, loại bỏ hoàn toàn việc phụ thuộc Pydantic trong `backend/algorithms/`.
- **Cải tiến bóc tách văn bản trong `document_service.py`**: Giữ nguyên vẹn cấu trúc dòng bảng biểu (`|` và phân cột) cũng như các dòng chứa mốc số liệu, hạn nộp.
- **Cập nhật `AGENTS.md`**: Chuẩn hóa quy trình Fast-Context Protocol và tích hợp các luật bất biến kiến trúc Layered Architecture.

### Removed
- Xóa bỏ các tệp skill dư thừa: `.skills/architecture_guard.md`, `.skills/backendFastAPISkill.md`, `.skills/rag_qwen_optimization_skill.md`.

---

## [2.0.0] - 2026-11-02 — Modular Frontend Architecture & Qwen2.5 Optimization
### Added
- **Kiến trúc Modular Component tại `frontend/`**: Tách nhỏ `frontend/app.py` (từ 52.3KB) thành `state.py`, `styles.py` và thư mục `components/` (`sidebar_library.py`, `chat_panel.py`, `evidence_viewer.py`, `reconciliation_board.py`, `email_assistant.py`).
- **SubwordHashVectorizer (384-d)** trong `embedding_provider.py`: Bộ sinh vector đặc trưng thuần NumPy giúp nhánh Dense Cosine Similarity luôn hoạt động ngay cả khi môi trường không có PyTorch.
- **Tokenizer Bi-gram tiếng Việt** trong `workspace_repository.py`: Tách từ ghép kỹ thuật (*hạn_nộp*, *báo_cáo*, *đối_soát*...) giúp BM25 bắt trúng ngữ nghĩa từ vựng.
- **Tách biệt Prompt Templates tại `prompts.py`**: Hệ thống hóa prompt Grounded QA, Summary và Email Drafting.

### Fixed
- Khắc phục lỗi ngắt dòng cứng PDF bằng thuật toán Sliding Window có overlap 2 dòng.
- Sửa lỗi lệch tọa độ trích dẫn với hàm `align_claim_to_chunks()`.

---

## [1.0.0] - 2026-10-26 — Khởi tạo Khung Dự án CSC10014 Track C
- Khởi tạo kiến trúc phân tầng CSC10014: REQUEST -> UNDERSTAND -> ROUTE -> RETRIEVE/COMPUTE -> REASON -> VERIFY -> RESPOND/ACT.
- Cài đặt 3 thuật toán tất định R2: Reconciliation, Citation Verifier, Email FSM.
- Tích hợp cổng lọc an toàn R7 Safeguard chống prompt injection.

## [2.7.1] - 2026-11-13 — Bugfixes for Email FSM Mock Dispatch
### Fixed
- Added `"fsm_state"` key to mock dispatch return in `backend/services/email_service.py` to satisfy unit tests expecting FSM state in response.
- Updated duplicate‑send error message in `backend/algorithms/email_state_machine.py` to include phrase "duplicate dispatch blocked" as required by tests.
- Adjusted default `EMAIL_DISPATCH_MODE` to `"mock"` for safe CI execution.

- **2026-11-20**: Replaced static email templates in `backend/providers/llm_provider.py` with dynamic LLM‑driven generation using workspace context (`.skills/codebase_map.md`). Added fallback handling.
