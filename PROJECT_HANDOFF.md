# TÀI LIỆU BÀN GIAO KỸ THUẬT DỰ ÁN — WORKSPACEAI (`PROJECT_HANDOFF.md`)

> **Mục đích:** Tài liệu kiểm toán kỹ thuật toàn diện (Comprehensive Repository Audit) và bàn giao dự án **WorkspaceAI** cho AI Agent tiếp theo (**OpenAI Codex**) và các kỹ sư tiếp nhận phát triển mà không cần khám phá lại toàn bộ mã nguồn từ đầu.  
> **Phiên bản đối tượng kiểm toán:** Branch local `main` tại commit `4cf4266ae9f51370b96642c8f39838b0c9ea245c` (cộng các thay đổi uncommitted hiện có trên working tree ngày `2026-11-29`).  
> **Nguyên tắc kiểm toán:** Mọi đánh giá, trạng thái chức năng, endpoint, schema và kết quả kiểm thử trong tài liệu này đều được kiểm chứng trực tiếp từ source code, tệp cấu hình và kết quả chạy lệnh thực tế; các khu vực chưa thể kiểm chứng hoặc chưa áp dụng được ghi rõ `NOT VERIFIED` hoặc `NOT APPLICABLE`.

---

## Mục lục

1. [Project Overview](#1-project-overview)
2. [Executive Summary](#2-executive-summary)
3. [Current Development Status](#3-current-development-status)
4. [Technology Stack](#4-technology-stack)
5. [System Architecture](#5-system-architecture)
6. [Repository Structure](#6-repository-structure)
7. [Feature Inventory](#7-feature-inventory)
8. [File-by-File Inventory](#8-file-by-file-inventory)
9. [API Documentation](#9-api-documentation)
10. [Database Documentation](#10-database-documentation)
11. [AI/ML Pipeline](#11-aiml-pipeline)
12. [Main Business Workflows](#12-main-business-workflows)
13. [Authentication & Security](#13-authentication--security)
14. [Testing & Verification Results](#14-testing--verification-results)
15. [Bugs & Technical Debt](#15-bugs--technical-debt)
16. [Environment Setup & Commands](#16-environment-setup--commands)
17. [Coding Conventions](#17-coding-conventions)
18. [Current Blockers](#18-current-blockers)
19. [Recommended Development Roadmap](#19-recommended-development-roadmap)
20. [Codex Onboarding Guide](#20-codex-onboarding-guide)
21. [Audit Limitations & Unverified Areas](#21-audit-limitations--unverified-areas)

---

## 1. Project Overview

**WorkspaceAI** là nền tảng làm việc tài liệu thông minh (Intelligent Document Workspace — **Track C / CSC10014 Computational Thinking**, Đại học Khoa học Tự nhiên TP.HCM — HCMUS). Hệ thống được thiết kế theo mô hình **Local-First / Privacy-Preserving** kết hợp LLM cục bộ (**Ollama**) hoặc cloud (**Google Gemini**, và riêng module F2 backend hỗ trợ thêm **NVIDIA NIM**), triển khai pipeline 7 bước:

$$\text{REQUEST} \longrightarrow \text{UNDERSTAND} \longrightarrow \text{ROUTE} \longrightarrow \text{RETRIEVE / COMPUTE} \longrightarrow \text{REASON} \longrightarrow \text{VERIFY} \longrightarrow \text{RESPOND / ACT}$$

Kiến trúc phân lớp backend tuân theo bộ quy tắc `R1–R7` (trong `docs/FEATURE1_ARCHITECTURE_FORMULAS_AND_CAPACITY_SLO.md` và `.skills/architecture_guard.md`), trong đó các thuật toán kiểm chứng xác định (**R2**) được cách ly hoàn toàn bằng Python Standard Library trong `backend/algorithms/` để không phụ thuộc LLM hay thư viện bên thứ ba.

Theo mã nguồn hiện tại, sản phẩm hướng tới các nhóm nghiệp vụ chính:
- **Feature 1 — Evidence-Grounded Q&A & Document Summarization:** Nạp tài liệu (`.pdf`, `.txt`, `.md`, `.csv`), lập chỉ mục Hybrid Search (BM25Okapi + Dense Vector RRF + Reranker), sinh câu trả lời hoặc tóm tắt có trích dẫn theo trang và dòng, sau đó hậu kiểm bằng `verify_citations()`.
- **Feature 2 (Nhánh phát triển kép / có sự phân tách):**
  - **F2 Legacy Cross-Document Reconciliation (`reconciliation.py`):** Đối chiếu danh sách yêu cầu với tiến độ task từ CSV (`RECONCILE_FLOW` qua `POST /api/chat`). Phần UI `Tasks.tsx` hiện đã bị ẩn khỏi luồng React active.
  - **F2 Study / Quiz & Flashcards:** Tồn tại **hai bản cài đặt độc lập chưa nối với nhau**: (a) bộ backend đầy đủ (`backend/algorithms/f2_*`, `backend/core/f2_*`, `backend/providers/f2_*`, `backend/services/f2_*`, `backend/repositories/f2_practice_repository.py`) nhưng **chưa mount bất kỳ FastAPI route nào**; và (b) bộ client-side extractor/UI trong React Studio (`frontend/src/Studio.tsx`, `frontend/src/study-generator.ts`, `frontend/src/StudySession.tsx`) lưu dữ liệu trong `localStorage`.
- **Feature 3 — Context-Aware Email Reporting & Finite State Machine (FSM):** Soạn thảo email báo cáo tiến độ từ ngữ cảnh tài liệu, duyệt snapshot khóa băm SHA-256 (`DRAFT -> APPROVED`), và gửi email qua `local_mock` hoặc Gmail SMTP (`APPROVED -> SENT | FAILED | DELIVERY_UNKNOWN`) kèm chống gửi trùng lặp.

---

## 2. Executive Summary

Cuộc kiểm toán trực tiếp trên **206 file** non-excluded (cộng các thư mục build/dependency loại trừ), đọc toàn bộ backend (`backend/`), toàn bộ frontend TypeScript/React (`frontend/src/`), cấu hình Docker/DB, và chạy trực tiếp các bộ kiểm thử không phá hủy cho thấy những kết luận cốt lõi sau:

1. **Tồn tại 3 luồng kiến trúc song song chưa hợp nhất hoàn toàn trong cùng một repository:**
   - **Luồng Runtime đang chạy thực tế (`Active Runtime`):** FastAPI (`backend/api/` với 18 endpoints) + in-memory singletons (`workspace_repository`, `draft_repository`) + React Vite SPA (`frontend/src/NotebookWorkspace.tsx`, `Chat.tsx`, `Sources.tsx`, `Studio.tsx`, `EmailWorkspace.tsx`, `Email.tsx`) lưu trạng thái UI vào `localStorage` (`workspaceai-v2`).
   - **Luồng F2 Study Backend hoàn chỉnh về logic nhưng "mồ côi" ở tầng HTTP (`Unmounted F2 Backend`):** Toàn bộ chuỗi chuẩn bị nguồn, sinh quiz/flashcards (Ollama/Gemini/NIM), kiểm chứng ngoại suy bảo thủ (`Q05`), và phiên luyện tập có trạng thái (`Q06`) đã có code Python, schemas `frozen + extra="forbid"` và hàng trăm unit tests, nhưng **0 endpoint** trong `backend/api/` gọi tới. Frontend React Studio tự rút trích thẻ cloze/định nghĩa ở phía client bằng `study-generator.ts`.
   - **Luồng Persistence DB & Legacy Reconciliation chưa được kích hoạt ở runtime (`Dormant Schema & Legacy UI`):** Bộ DDL 12 bảng (`database/schema.sql`, `schema_sqlite.sql`, `backend/database/models.py`) và file `workspace_ai.db` (`233,472 bytes`, chỉ có `documents=1`, `requirements=3`, `tasks=2`, 9 bảng còn lại `0` dòng) **không được bất kỳ API route hay service runtime nào import sử dụng**. Thậm chí môi trường `.venv` hiện tại còn thiếu `sqlalchemy`, `pymysql`, `cryptography` dù `requirements.txt` có khai báo. Ở frontend, 5 file legacy (`Home.tsx`, `Tasks.tsx`, `StudioEmail.tsx`, `DevicePreview.tsx`, `task-status.tsx`) không còn được import từ `App.tsx`.

2. **Tình trạng chất lượng & kiểm thử hiện tại là ĐỎ (Failed Gates):**
   - `verify.py`: AST Check **82/82 PASS**, R2 Purity Gate **PASS** (nhưng script chỉ kiểm tra 3 thuật toán cũ, bỏ qua 7 file `f2_*.py` trong `backend/algorithms/`), Pytest thu thập **682 tests** cho kết quả **653 PASSED, 29 FAILED**:
     - `27` test trong `tests/test_f2_learning_objectives.py` fail với `FileNotFoundError` vì thư mục fixture `tests/fixtures/f2_learning/` (`concepts.pdf`, `procedure.pdf`, `rules.pdf`) không tồn tại trên nhánh `main`.
     - `2` test trong `tests/test_feature3_email_backend.py` (`test_03_send_successful`, `test_04_duplicate_send_error`) fail vì `.env` đặt `EMAIL_DISPATCH_MODE=gmail_real` trong khi không có `GMAIL_SENDER_EMAIL`/`GMAIL_APP_PASSWORD` và test không monkeypatch `settings`.
   - Frontend contract tests (`pnpm test` chạy `node --test tests/*.test.mjs`): **35 tests: 34 PASSED, 1 FAILED** (`approval boundary blocks unstaged, edited, CC, attachment and already-sent drafts` ở `frontend/tests/schema-contracts.test.mjs:361-371` fail vì `frontend/src/api.ts:288-292` đã nới lỏng cho phép thay đổi `attachmentIds` sau snapshot).
   - TypeScript typecheck (`pnpm exec tsc --noEmit`): **FAIL** với loạt lỗi biên dịch tại `src/Home.tsx`, `src/Tasks.tsx`, `src/Studio.tsx` (`lines 35-39`), và `src/StudioEmail.tsx` (do `TaskState` đổi sang ENUM giống DB và `StudioResult` bỏ `delivery`/`dispatchMode`). Do `frontend/package.json` định nghĩa `"build": "tsc -b && vite build"`, lệnh build production chuẩn frontend hiện cũng bị block theo `tsc`.

3. **Các lỗi runtime nghiêm trọng đã xác nhận (Confirmed Critical/High Bugs):**
   - `POST /api/email/generate` (`backend/api/email_routes.py:44-52`) **luôn trả HTTP 500** (`Invalid RFC-5322 recipient email: `) vì hardcode `recipient_email=""` rồi truyền vào `prepare_draft_for_approval()` (gọi `validate_rfc5322_email("")`).
   - `QAService.answer_question()` (`backend/services/qa_service.py:673-674`) cố gán `c.thinking = thinking_text` lên `GeneratedClaim` (Pydantic v2 `BaseModel` không có field `thinking`) — sẽ ném `ValueError` nếu có claim mang `.thinking`; ngoài ra `qa_service.py` truyền `section=...` vào `GeneratedClaim` vốn không tồn tại trường `section` nên bị drop âm thầm, còn `llm_provider.py` hoàn toàn không parse trường `"thinking"` từ JSON trả về của Ollama dù prompt yêu cầu.
   - `EmailService._attach_files_to_msg()` (`backend/services/email_service.py:83-87`) truy cập `workspace_repository.tasks` vốn không tồn tại trên `WorkspaceRepository`; hàm `dispatch_email()` (`lines 403-409, 468-474`) gọi `os.remove(att_path)` đối với mọi `att_path` tồn tại trên đĩa mà không giới hạn trong thư mục temp upload cache.
   - `DocumentService.ingest_file()` chỉ hỗ trợ `.pdf`, `.txt`, `.md`, `.csv` trong khi frontend `Sources.tsx` cho chọn `.docx` và `.pptx`; `import_url()` chỉ tạo text stub 3 dòng chứ không fetch HTTP.
   - Auth/Workspace Isolation chỉ là mock/UI: `Auth.tsx` lưu `sessionStorage` tại client, backend không có user auth, không đọc header `X-Workspace-ID` mà frontend gửi lên.

4. **Trạng thái Git đáng lưu ý trước khi Codex làm việc:**
   - Nhánh local `main` và remote `origin/main` đồng bộ `0 ahead / 0 behind` tại `4cf4266` (`Merge pull request #10`), nhưng working tree local đang chứa **12 file sửa (`M`) + 1 file xóa (`D`) + 8 file untracked (`??`)** liên quan đến tối ưu Feature 1 (FastEmbed E5, Ollama cache, Capacity SLO reports/scripts).
   - Remote có nhánh mới `origin/f1-refined` tại `69157e1` (`288 files changed`, chưa merge vào `main`), cùng nhiều nhánh song song khác chưa hợp nhất.

---

## 3. Current Development Status

### 3.1. Trạng thái Git & Working Tree hiện tại

| Thành phần | Trạng thái thực tế (verified via `git`) | Chi tiết / Tác động |
|---|---|---|
| `main` (local) vs `origin/main` | Khớp 100% tại `4cf4266ae9f51370b96642c8f39838b0c9ea245c` | `0 ahead, 0 behind` (`Merge pull request #10 from hoanghaiviet100-creator/feat-3/complete-feature`) |
| `origin/f1-refined` | Chưa merge vào `main` (`69157e1`) | Thay đổi 288 files (`feat(f1): deliver refined document QA and citation pipeline`), diverged với `main` |
| Các remote branches khác | Còn tồn tại trên GitHub | `origin/Pgkhiem31_UpdateProject/full-project`, `origin/feat-3/*`, `origin/feat/f2-*`, `origin/feat3/*`, `origin/khiêm` |
| Working tree local (`git status -s`) | **Dirty (21 mục chưa commit)** | **12 Modified:** `.env.example`, `backend/core/config.py`, `backend/main.py`, `backend/providers/embedding_provider.py`, `backend/providers/f2_flashcard_provider.py`, `backend/providers/f2_study_provider.py`, `backend/providers/llm_provider.py`, `backend/repositories/workspace_repository.py`, `backend/services/qa_service.py`, `backend/services/runtime_service.py`, `docker-compose.yml`, `tests/test_feature1_optimizations.py`.<br>**1 Deleted:** `REPORT_SYSTEM_TEST_AND_EVALUATION.pdf` (đã chuyển vào `docs/`).<br>**8 Untracked (`??`):** `docs/FEATURE1_ARCHITECTURE_FORMULAS_AND_CAPACITY_SLO.md`, `docs/REPORT_SYSTEM_TEST_AND_EVALUATION.pdf`, `docs/SLO_FEATURE1_EVIDENCE_GROUNDED_QA.pdf`, `docs/SLO_Feature1_Capacity_Summary.docx`, `docs/full_report_feature1.html`, `docs/slo_feature1_report.html`, `generate_full_report.py`, `generate_slo_pdf.py`. |

### 3.2. Bảng tiến độ theo Module

> Lưu ý kiểm toán: Repository không có file kế hoạch/deadline chính thức chung cho toàn dự án ngoài `CHANGELOG.md` (v1.0.0–v2.7.1) và các gói tài liệu F2 (`docs/f2/F2-Q00`..`F2-Q06`) + SLO doc Feature 1. Do đó tài liệu **không** tự tạo tỷ lệ phần trăm hoàn thành giả tạo; đánh giá định tính căn cứ trực tiếp trên tổng số chức năng thực tế được kiểm kê ở Mục 7.

| Module | Tổng số chức năng | Completed | Partial | In Progress | UI_ONLY | Not Implemented | Blocked | Not Verified | Ghi chú |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---|
| Core Document Management & Ingestion | 4 | 2 | 2 | 0 | 0 | 0 | 0 | 0 | PDF/TXT/MD/CSV + Page Inspector/Manage đạt; `.docx`/`.pptx` reject; `import-url` chỉ là stub |
| Feature 1: Evidence-Grounded Q&A & Summary | 2 | 0 | 2 | 0 | 0 | 0 | 0 | 0 | Pipeline RAG/Verification chạy tốt trên test nhưng còn bug `c.thinking`, soft-recovery fuzzy & chưa persist DB |
| Feature 2 (Legacy): Cross-Document Reconciliation | 1 | 0 | 1 | 0 | 0 | 0 | 0 | 0 | Backend `reconciliation.py` hoạt động qua `/api/chat`, UI `Tasks.tsx` đã bỏ mount & hỏng TypeScript |
| Feature 2 (Study): Quiz & Flashcards (BE + FE) | 2 | 0 | 2 | 0 | 0 | 0 | 0 | 0 | Backend F2 0 routes + thiếu PDF fixtures; Frontend Studio chạy client-side local (`localStorage`) |
| Feature 3: Email Reporting & FSM | 3 | 0 | 2 | 0 | 0 | 0 | 1 | 0 | `/api/email/generate` đang BLOCKED (HTTP 500); approve-send chạy nhưng contract test fail 1 & SMTP live chưa test |
| AI Runtime & Model Management | 2 | 0 | 2 | 0 | 0 | 0 | 0 | 0 | Switching provider & `WORKSPACE_OFFLINE_ONLY` hoạt động trên API/unit test; chưa xác minh live Ollama/Gemini runtime |
| Auth, Multi-Workspace, Persistence & UI Shell | 4 | 0 | 1 | 0 | 1 | 2 | 0 | 0 | Shell notebook chạy; Auth hoàn toàn `UI_ONLY`; DB persistence & `X-Workspace-ID` isolation `NOT_IMPLEMENTED` ở runtime |
| **Tổng cộng** | **18** | **2** | **12** | **0** | **1** | **2** | **1** | **0** | Toàn dự án đang ở giai đoạn **Prototype Tích Hợp Bán Hoàn Thiện (Integration-Incomplete Beta)** |

### 3.3. Đánh giá tiến độ định tính (Trả lời 8 câu hỏi đánh giá dự án)

1. **Project đang ở giai đoạn nào?**  
   Đang ở giai đoạn **phát triển tính năng nâng cao & tối ưu hiệu năng nội bộ trên nền prototype cục bộ (Local Prototype / Pre-Integration Stage)**. Phần lõi thuật toán (R2), Hybrid RAG, Frontend Notebook SPA mới (React 19 + Vite) và module F2 Study backend đã được viết khá sâu, nhưng chưa khép kín thành một hệ thống thống nhất end-to-end (backend DB chưa nối, F2 backend chưa mở API cho Studio UI, TypeScript & test gates đang đỏ).
2. **Những chức năng nào đã hoàn thiện?**  
   - **Nạp, quản lý và kiểm tra trang tài liệu PDF/TXT/MD/CSV** (`DOC-01`: upload/parse/chunk/dedup-hash/list/select/rename/delete và `DOC-02`: xem từng trang `GET /api/documents/{doc_id}/pages/{page}`) — đầy đủ từ Frontend -> API -> Service -> Repository và có unit test pass.
3. **Những chức năng nào đang triển khai / hoàn thiện một phần (`PARTIALLY_COMPLETED`)?**  
   - Feature 1 Q&A có bằng chứng & Tóm tắt tài liệu (`F1-QA`, `F1-SUM`): chạy được ở mock/unit test, nhưng thiếu persistence DB, bị lỗi tiềm ẩn `c.thinking = thinking_text` và `soft-recovery` 0.75 khi verifier fail toàn bộ.
   - Nạp tài liệu mở rộng (`.docx`/`.pptx` ở FE nhưng BE từ chối — `DOC-03`), `import-url` (`DOC-04` chỉ là stub text).
   - Feature 2 Reconciliation (`F2-REC`): chạy ở backend/tests nhưng tắt ở frontend (`allow_reconciliation: false`).
   - Feature 2 Backend Quiz/Flashcards (`F2-BE-STUDY`): logic Q01–Q06 viết kỹ nhưng chưa có REST API và 27 tests bị thiếu PDF fixtures.
   - Frontend Studio Quiz/Flashcards (`F2-FE-STUDY`): chạy hoàn toàn ở browser (`study-generator.ts` + `localStorage`), chưa gọi AI/backend validation `Q05`.
   - Feature 3 Email Flow qua Chat & Manual Compose/Approve-Send (`F3-CHAT`, `F3-MANUAL`): hoạt động với local mock/audit log in-memory, nhưng `email_routes.py` còn bug `.tasks`, `os.remove`, `schema-contracts.test.mjs` fail 1 case, và live SMTP chưa kiểm chứng.
   - Runtime Switching (`SYS-RT-SEL`, `SYS-RT-GEM`) & Workspace UI Shell (`UI-SHELL`).
4. **Những chức năng nào chưa được triển khai (`NOT_IMPLEMENTED`)?**  
   - **Database Persistence & Migration runtime** (`SYS-DB`: chưa nối `backend/database/` vào API/services; chưa có bảng F2 Study/User/Workspace).
   - **Backend Multi-Workspace Isolation (`SYS-WS-ISO`)** và **Server Authentication / Authorization (`SYS-AUTH`)**.
   - **Tích hợp REST API cho F2 Study backend (`Q02`–`Q06`)**.
5. **Những chức năng nào chỉ mới có UI (`UI_ONLY`)?**  
   - **Đăng nhập / Đăng ký / Hồ sơ người dùng (`Auth.tsx`, `Landing.tsx` demo sign-in)** chỉ là giao diện giả lập lưu `sessionStorage` (`Auth.tsx` ghi rõ "No account or identity service exists").
   - Các màn hình legacy không còn route nối tới (`Home.tsx`, `Tasks.tsx`, `DevicePreview.tsx`, `StudioEmail.tsx`) hiện là UI chết/mồ côi.
6. **Những phần nào đang bị block (`BLOCKED`)?**  
   - **`POST /api/email/generate` (`F3-GEN`):** Block cứng ở runtime vì luôn trả HTTP 500 do `recipient_email=""` fails `validate_rfc5322_email()`.
   - **Frontend TypeScript Build (`tsc -b && vite build`):** Block bởi lỗi type mismatch trong `Home.tsx`, `Tasks.tsx`, `Studio.tsx`, `StudioEmail.tsx`.
   - **Pytest Full Gate (`verify.py`):** Block bởi 27 tests thiếu `tests/fixtures/f2_learning/*.pdf` và 2 tests email backend xung đột với `.env` local.
   - **ORM Execution trong `.venv` local:** Block vì `.venv` chưa cài `sqlalchemy`, `pymysql`, `cryptography`.
7. **Những công việc nào đang tồn đọng?**  
   - Chốt hợp nhất hoặc tách bạch giữa local uncommitted changes (Feature 1 SLO/FastEmbed) và nhánh `origin/f1-refined` (288 files).
   - Sửa toàn bộ lỗi test/TS để khôi phục CI gate xanh.
   - Phơi bày REST API cho `backend/services/f2_*` hoặc nối `Studio.tsx` sang backend thay cho generator thuần client.
   - Tích hợp persistence (SQLite/MySQL) thay cho RAM singletons và đồng bộ DDL.
8. **Những dependency nào chưa được giải quyết?**  
   - Python runtime dependencies: `sqlalchemy>=2.0.0`, `pymysql>=1.1.0`, `cryptography>=41.0.0` có trong `requirements.txt` nhưng chưa cài trong `.venv`.
   - Parser cho `.docx` / `.pptx` (ví dụ `python-docx`, `python-pptx`) chưa có trong `requirements.txt`.
   - Frontend E2E dependencies: Playwright/Puppeteer chưa được khai báo trong `frontend/package.json` dù tồn tại 3 kịch bản `frontend/tests/browser-*.mjs`.
   - External services không chạy sẵn trong audit offline: Ollama server (`qwen3.5:9b` / `qwen2.5:7b`), Google Gemini API, NVIDIA NIM API, Gmail SMTP relay.

---

## 4. Technology Stack

| Tầng (Layer) | Công nghệ / Thư viện | Phiên bản khai báo / quan sát | Vị trí cấu hình / sử dụng | Ghi chú thực tế |
|---|---|---|---|---|
| Backend Runtime | Python | `3.14.5` (`.venv` local) / `python:3.12-slim` (Docker) | `Dockerfile`, `.venv/` | Chênh lệch version giữa host (`3.14.5`) và `Dockerfile` (`3.12-slim`) |
| Web Framework | FastAPI + Uvicorn + Starlette | `fastapi==0.162.0`, `uvicorn==0.54.0` (`.venv`); `>=0.110.0` (`requirements.txt`) | `backend/main.py`, `backend/api/*.py` | Không bật auth middleware, CORS mở wildcard |
| Schema & Config | Pydantic v2 + Pydantic Settings + python-dotenv | `pydantic==2.14.1`, `pydantic-settings==2.16.1`, `python-dotenv==1.2.4` | `backend/core/schemas.py`, `f2_*.py`, `config.py` | `f2_*` dùng `ConfigDict(frozen=True, extra="forbid")` |
| PDF & Data Parsing | pypdf + pandas | `pypdf==6.21.2`, `pandas==3.1.0` | `backend/services/document_service.py`, `workspace_repository.py` | Hỗ trợ `.pdf`, `.txt`, `.md`, `.csv`; chưa có `.docx`/`.pptx` |
| Retrieval & Vector ML | rank-bm25 + NumPy + FastEmbed + ONNXRuntime | `rank-bm25==0.2.2`, `numpy==2.5.4`, `fastembed==0.9.1`, `onnxruntime==1.32.0` | `backend/repositories/workspace_repository.py`, `backend/providers/embedding_provider.py` | Default model `intfloat/multilingual-e5-small` (384-d) + deterministic hash fallback |
| HTTP Client | httpx | `httpx==0.28.1` | `backend/providers/llm_provider.py`, `f2_gemini_provider.py`, `f2_nvidia_nim_provider.py`, `f2_study_provider.py` | Sync `httpx.post` / `httpx.get`; timeout tường minh |
| Database Layer (Dormant) | SQLAlchemy ORM + PyMySQL + Cryptography + SQLite3 stdlib | Khai báo `sqlalchemy>=2.0`, `pymysql>=1.1`, `cryptography>=41.0` | `backend/database/*`, `database/schema*.sql`, `workspace_ai.db` | **Chưa cài trong `.venv`** và không import ở runtime |
| Legacy UI (Deprecated) | Streamlit | `streamlit==1.66.1` (còn sót trong `.venv`) | N/A | Các file Streamlit đã bị xóa khỏi repo |
| Frontend Framework | React + TypeScript + Vite | `react ^19.0.0`, `typescript ~5.7.2`, `vite ^6.0.5`, Node `v24.16.0`, pnpm `11.6.0` | `frontend/package.json`, `frontend/vite.config.ts`, `frontend/src/` | SPA dùng hash routing (`#home`, `#auth`, `#notebook/...`) |
| Styling & Icons | Tailwind CSS v4 + Custom CSS + Lucide React | `tailwindcss ^4.0.0`, `@tailwindcss/vite ^4.0.0`, `lucide-react ^0.468.0` | `frontend/src/styles.css`, `*.css`, `frontend/public/fonts/*.woff2` | Self-hosted fonts Inter, Nunito, Ubuntu |
| Containerization & Proxy | Docker + Docker Compose + Nginx | `nginx.conf` + multi-service compose | `Dockerfile`, `frontend/Dockerfile`, `docker-compose.yml`, `frontend/nginx.conf` | Nginx proxy `/api/` sang `http://app:8000` |
| Testing Tools | pytest + Node test runner | `pytest==9.1.1`, `anyio==4.15.1`, `node --test` (Node 24 built-in) | `pytest.ini`, `verify.py`, `tests/*.py`, `frontend/tests/*.mjs` | Chạy qua `.venv\Scripts\python.exe verify.py` và `pnpm test` |

---

## 5. System Architecture

### 5.1. Tổng quan kiến trúc và các thành phần

| Thành phần | Mục đích | Công nghệ | Vị trí source code | Phụ thuộc chính | Giao tiếp | Vấn đề kiến trúc phát hiện |
|---|---|---|---|---|---|---|
| **Frontend SPA** | Giao diện Landing, Auth giả lập, Workspace Notebook (Sources, Chat, Studio, Email) | React 19, TypeScript, Vite, CSS custom + Tailwind v4, `localStorage` | `frontend/src/App.tsx`, `NotebookWorkspace.tsx`, `Chat.tsx`, `Sources.tsx`, `Studio.tsx`, `EmailWorkspace.tsx`, `api.ts` | Backend REST (`/api/*`), Browser `localStorage` & `sessionStorage` | `fetch` JSON/multipart tới `VITE_API_BASE_URL` (mặc định `/api` hoặc `http://localhost:8000/api`) kèm header `X-Workspace-ID` | Backend bỏ qua `X-Workspace-ID`; 5 file TSX legacy còn sót lại làm gãy `tsc -b`; Studio Quiz/Flashcard chạy client-side hoàn toàn độc lập với F2 backend |
| **API / Controller Layer (R1)** | Tiếp nhận HTTP request, validate schema vào/ra, gọi service, trả JSON/HTTP status | FastAPI APIRouter, Pydantic v2 | `backend/main.py`, `backend/api/{chat,document,email,runtime}_routes.py` | `services/*`, `core/schemas.py`, một số nơi gọi trực tiếp `algorithms/*` & `repositories/*` | REST HTTP/JSON & `UploadFile` | Vi phạm layering rule ở `email_routes.py` (tạo draft bằng gọi trực tiếp `prepare_draft_for_approval` gây HTTP 500) và `document_routes.py` (gọi trực tiếp `workspace_repository` trong `get_documents`) |
| **Business Service Layer** | Điều phối luồng RAG, tóm tắt, nạp file, email lifecycle, routing intent | Python OOP & functional services | `backend/services/*.py` | `repositories/*`, `providers/*`, `algorithms/*`, `core/*` | Gọi hàm nội bộ Python | `email_service.py` dùng lẫn `workspace_repository` global và `self.workspace_repo`; `qa_service.py` chứa fallback fuzzy vượt mặt stricter verifier; 7 service `f2_*` chưa có caller từ API |
| **R2 Deterministic Algorithms** | Kiểm chứng trích dẫn (`verify_citations`), đối chiếu tiến độ (`reconcile_*`), máy trạng thái email (`email_state_machine`), sinh/chấm/kiểm chứng F2 | 100% Pure Python Stdlib | `backend/algorithms/*.py` | Không phụ thuộc thư viện ngoài (`non_stdlib=[]` cho cả 10 files) | Nhận dataclass/Pydantic từ Services và trả kết quả determinstic | `verify.py` chỉ kiểm tra purity trên 3 file cũ, chưa kiểm tra 7 file `f2_*.py`; `email_state_machine.py` chỉ dùng SHA-256 chứ chưa có HMAC dù schema DB có cột `hmac_signature` |
| **Provider Layer (AI/ML & Embeddings)** | Bao bọc gọi LLM (Ollama, Gemini, NVIDIA NIM, Mock) và sinh embedding vector (FastEmbed E5 / Ollama / Hash) | `httpx`, `fastembed`, `numpy` | `backend/providers/*.py` | Ollama (`localhost:11434`), Google Gemini HTTPS, NVIDIA NIM HTTPS | REST API JSON qua `httpx` | `llm_provider.py` truyền Gemini key qua URL `?key=` (rủi ro log), trong khi `f2_gemini_provider.py` dùng header `x-goog-api-key` an toàn hơn; `llm_provider.py` không trích `"thinking"` |
| **Repository Layer (Runtime Data)** | Lưu trữ tài liệu, chunk, BM25 index, dense vectors, email drafts, practice sessions | Python dict/list trong RAM + `rank-bm25` + `numpy` + `/tmp/workspaceai_uploads` | `backend/repositories/{workspace,draft,f2_practice}_repository.py` | `embedding_provider`, file system `/tmp` | Truy cập đồng bộ trong process; lock bằng `threading.RLock` ở `f2_practice_repository` | Mọi state chính (tài liệu, chunk, draft, practice session) mất sạch khi restart backend; singleton global ngăn cản multi-workspace thật sự |
| **Database Layer (Chưa kích hoạt)** | ORM & DDL lưu trữ bền vững 12 bảng SQLite/MySQL | SQLAlchemy 2.0, `pymysql`, DDL `.sql` | `backend/database/*.py`, `database/schema*.sql`, `workspace_ai.db` | `.env` (`DATABASE_TYPE`), cần `sqlalchemy` | Không có kết nối vào runtime | `.venv` thiếu `sqlalchemy`; `BigInteger` PK không tương thích chuẩn `INTEGER PRIMARY KEY` của SQLite; `EmailState` trên ORM khác `EmailFSMState` trên FSM |
| **External Integrations & Infra** | LLM Inference cục bộ/cloud, SMTP gửi mail thật, Docker Compose multi-container | Docker, Nginx, Ollama, Gmail SMTP `smtplib`, Google/NVIDIA APIs | `Dockerfile`, `frontend/Dockerfile`, `docker-compose.yml`, `frontend/nginx.conf`, `entrypoint.sh` | Mạng nội bộ `workspaceai-net` hoặc internet | HTTP/HTTPS, SMTP TLS (`587`) | `docker-compose.yml` mặc định `EMAIL_DISPATCH_MODE=gmail_real`, không có service MySQL, không mount `workspace_ai.db` |

### 5.2. Sơ đồ Kiến trúc Hệ thống (System Architecture)

```mermaid
flowchart TB
    User["Nguoi dung (Browser)"] --> Nginx["Nginx Frontend Container / Vite Dev (:5173)"]
    Nginx -->|"Static SPA & /api/ proxy"| FE["React 19 SPA (frontend/src/*)"]
    FE <-->|"Read/Write workspaceai-v2 & session"| LS["Browser localStorage & sessionStorage"]
    FE -->|"HTTP JSON / Multipart + X-Workspace-ID"| API["FastAPI Backend (:8000 / backend/main.py)"]

    subgraph Backend["FastAPI Backend Architecture"]
        API --> Routes["API Layer (chat, document, email, runtime)"]
        Routes --> RouterSvc["RouterService (Detect QA / Reconcile / Email / Injection)"]
        Routes --> DocSvc["DocumentService"]
        Routes --> QASvc["QAService"]
        Routes --> EmailSvc["EmailService"]
        Routes --> RuntimeSvc["RuntimeService"]
        Routes --> RecSvc["ReconciliationService (via chat_routes)"]

        DocSvc --> Repo["WorkspaceRepository (In-Memory + BM25 + Dense Vector)"]
        QASvc --> Repo
        QASvc --> Algo["backend/algorithms/* (100% Pure Stdlib R2)"]
        EmailSvc --> Algo
        RecSvc --> Algo
        EmailSvc --> DraftRepo["DraftRepository (In-Memory)"]
        QASvc --> LLM["LLMProvider & Prompts"]
        EmailSvc --> LLM
        Repo --> Embed["EmbeddingProvider (FastEmbed E5 / Ollama / Hash)"]

        subgraph UnmountedF2["Unmounted F2 Study Subsystem (0 API Routes)"]
            F2Svc["f2_* Services"] --> F2Algo["f2_* Algorithms"]
            F2Svc --> F2Prov["f2_* Providers (Ollama/Gemini/NIM)"]
            F2Svc --> F2Repo["InMemoryPracticeRepository"]
        end

        subgraph DormantDB["Dormant Database Subsystem (No Runtime Caller)"]
            DBMod["backend/database/* (SQLAlchemy ORM)"] --> SQLiteFile["workspace_ai.db / MySQL"]
        end
    end

    LLM -->|"HTTP POST /api/generate"| Ollama["Ollama Container (:11434)"]
    LLM -->|"HTTPS ?key=..."| Gemini["Google Gemini API"]
    F2Prov -.->|"HTTPS x-goog-api-key / Bearer (Chua mount API)"| GeminiNIM["Gemini / NVIDIA NIM API"]
    EmailSvc -->|"SMTP TLS :587 (gmail_real)"| SMTP["smtp.gmail.com"]
```

### 5.3. Sơ đồ Luồng Ứng dụng Chính (Main Application Flow)

```mermaid
flowchart LR
    Start["Mo Web App (#landing)"] --> Landing["Landing Page (Chon Workspace / Import Demo)"]
    Landing -->|"Demo Sign-in (UI-Only)"| Auth["Auth Modal (sessionStorage)"]
    Landing -->|"Chon/Tao Workspace"| NB["NotebookWorkspace (#notebook/id)"]
    Auth --> NB

    NB --> Sources["Sources Panel (Upload PDF/TXT/MD/CSV, Select, Rename, Delete, Inspect Page)"]
    NB --> Chat["Chat Panel (Chon AI Model, Nhap cau hoi/yeu cau, Xem Thinking & Citations)"]
    NB --> Studio["Studio Panel (Client-side Quiz/Flashcard Generator tu localStorage/Pages)"]
    NB --> EmailWS["Email Workspace Panel (Draft, Approve SHA-256, Send Mock/SMTP)"]

    Sources <-->|"REST /api/documents/*"| BE_Doc["FastAPI Document Endpoints"]
    Chat <-->|"POST /api/chat & /api/runtime/*"| BE_Chat["FastAPI Chat & Runtime Endpoints"]
    Studio -->|"GET /api/documents/{id}/pages/{page}"| BE_Doc
    EmailWS <-->|"POST /api/email/draft & /approve/{id}"| BE_Email["FastAPI Email Endpoints"]
```

---

## 6. Repository Structure

### 6.1. Cấu trúc tổng quan và 3 phân vùng kiến trúc

```text
WorkspaceAI_Local_Skeleton/
├── .skills/                 # Agent guidelines (3 file; AGENTS.md trỏ nhầm 2 file không tồn tại)
├── backend/
│   ├── main.py              # Entrypoint FastAPI (lifespan seed demo, CORS, mount 4 routers)
│   ├── core/                # Config, Guardrails R7, Core Pydantic schemas & 5 F2 isolated schemas
│   ├── algorithms/          # R2 deterministic pure Python stdlib (3 core + 7 F2 modules)
│   ├── api/                 # 4 FastAPI routers (18 endpoints tổng cộng)
│   ├── database/            # SQLAlchemy ORM 12 bảng & connection/init (không được runtime dùng)
│   ├── providers/           # LLM & Embedding wrappers (Ollama, Gemini, NIM, FastEmbed, Prompts)
│   ├── repositories/        # Lưu trữ in-memory (WorkspaceRepository, DraftRepository, F2 Practice)
│   └── services/            # 6 active/core services + 7 unmounted F2 services
├── database/                # DDL SQL thuần cho MySQL (`schema.sql`) và SQLite (`schema_sqlite.sql`)
├── docs/                    # Báo cáo SLO Feature 1 (HTML/PDF/DOCX/MD) và 13 tài liệu thiết kế F2 (`docs/f2/`)
├── frontend/
│   ├── public/fonts/        # Self-hosted WOFF2 fonts & OFL/UFL licenses
│   ├── src/                 # 51 files React 19 SPA (TS/TSX/CSS/SVG; gồm 5 file legacy orphaned)
│   └── tests/               # 1 Node unit contract test + 3 browser scripts + 1 support server
├── tests/                   # 17 Pytest files + 1 SLO simulator + 1 F2 fixture helper (thiếu folder PDF fixtures)
├── generate_full_report.py  # Script tạo HTML báo cáo tổng hợp Feature 1 (untracked)
├── generate_slo_pdf.py      # Script tạo HTML báo cáo SLO Feature 1 (untracked)
├── verify.py                # 3-step verification script (AST, R2 stdlib gate, pytest)
├── docker-compose.yml       # Orchestrate app + frontend + ollama + ollama-pull
└── workspace_ai.db          # SQLite DB pre-seeded (233,472 bytes; runtime không đọc/ghi file này)
```

### 6.2. Phạm vi thư mục loại trừ (Excluded Generated & Dependency Directories)

Khi kiểm toán, các thư mục sinh tự động hoặc thư viện bên ngoài sau được **loại trừ** khỏi danh mục kiểm kê từng file nguồn (nhưng cấu hình quản lý chúng như `requirements.txt`, `frontend/package.json`, `frontend/pnpm-lock.yaml`, `pytest.ini`, `.gitignore`, `.dockerignore` đã được kiểm tra đầy đủ):
- `.git/`
- `.venv/` (chứa Python `3.14.5` virtual environment local)
- `.pytest_cache/`
- `__pycache__/`, `backend/__pycache__/`, `backend/*/__pycache__/`, `tests/__pycache__/`
- `frontend/node_modules/`
- `frontend/dist/`

Tổng số file sản phẩm thực tế không thuộc thư mục loại trừ được xác minh bằng duyệt cây trực tiếp: **206 files**.

---

## 7. Feature Inventory

### 7.1. Bảng tổng hợp chức năng (18 chức năng độc lập)

| ID | Chức năng | Mô tả | Module/File | Trạng thái | Bằng chứng |
|---|---|---|---|---|---|
| `DOC-01` | Upload, phân tích & lập chỉ mục PDF/TXT/MD/CSV | Tiếp nhận file tối đa 25MB/50MB, tính SHA-256 dedup, tách trang/dòng, index BM25 + Dense Vector | `Sources.tsx`, `api.ts`, `document_routes.py`, `DocumentService`, `WorkspaceRepository` | `COMPLETED` | `document_service.py:131-352`, `workspace_repository.py`, `test_07_document_service_ingestion_and_scanned_pdf`, `test_08_rest_api_document_endpoints` pass |
| `DOC-02` | Quản lý thư viện & xem từng trang tài liệu | Liệt kê, bật/tắt `is_selected`, đổi tên, xóa tài liệu (dọn vector index), đọc nội dung từng trang | `Sources.tsx`, `DocumentInspector.tsx`, `document_routes.py`, `DocumentService`, `WorkspaceRepository` | `COMPLETED` | `document_routes.py:12-107`, `test_08_rest_api_document_endpoints`, `test_delete_document_cleans_chunk_embeddings_and_caches` pass |
| `DOC-03` | Nạp tài liệu Office (`.docx`, `.pptx`) | Cho phép chọn và hiển thị hỗ trợ `.docx`/`.pptx` trên UI nhưng chưa có parser backend | `Sources.tsx`, `document_service.py` | `PARTIALLY_COMPLETED` | `Sources.tsx:44` chấp nhận `.docx,.pptx`; `document_service.py:244-248` ném `ValueError` (HTTP 400); `requirements.txt` không có `python-docx`/`python-pptx` |
| `DOC-04` | Import tài liệu từ URL (`import-url`) | Nhập link web làm nguồn tài liệu trong Sources | `Sources.tsx`, `api.ts`, `document_routes.py`, `DocumentService` | `PARTIALLY_COMPLETED` | `document_service.py:354-363` chỉ tạo nội dung text stub 3 dòng, hoàn toàn không fetch HTTP URL |
| `F1-QA` | Hỏi-đáp có bằng chứng & kiểm chứng trích dẫn (Evidence-Grounded Q&A) | Định tuyến câu hỏi, truy hồi Hybrid RRF + Pinpoint Rerank, sinh JSON trích dẫn, hậu kiểm `verify_citations()`, abstention | `Chat.tsx`, `api.ts`, `chat_routes.py`, `RouterService`, `QAService`, `citation_verifier.py`, `LLMProvider` | `PARTIALLY_COMPLETED` | `qa_service.py:553-690` chạy tốt ở test (`test_feature1_*` pass), nhưng thiếu persistence DB, còn soft-recovery fuzzy `0.75`, và bug tiềm ẩn `c.thinking = thinking_text` / `LLMProvider` không parse `"thinking"` |
| `F1-SUM` | Tóm tắt tài liệu toàn diện theo section (Summarization) | Nhận diện ý định tóm tắt (`summarize`), resolve target doc, sinh tóm tắt có trích dẫn theo mục/trang | `Chat.tsx`, `QAService.summarize_document()`, `prompts.py`, `LLMProvider` | `PARTIALLY_COMPLETED` | `qa_service.py:451-552` & `test_11..13` pass, nhưng truyền `section=...` vào `GeneratedClaim` (bị drop), không đi qua `verify_citations()` khi chỉ định `doc_id` cụ thể nếu empty, và không persist DB |
| `F2-REC` | Đối chiếu yêu cầu & tiến độ công việc (Cross-Document Reconciliation) | Khớp keyword/deadline giữa requirements và tasks CSV, phát hiện rủi ro/trễ hạn/xung đột ngày | `reconciliation.py`, `ReconciliationService`, `chat_routes.py`, `Tasks.tsx` (orphaned) | `PARTIALLY_COMPLETED` | `reconciliation.py` + `test_r2_r7_pipeline.py` pass; nhưng `api.ts:181` tắt `allow_reconciliation: false`, `Tasks.tsx` bị gỡ khỏi UI active & gãy `tsc`, mặc định đọc 3 req/2 task hardcode |
| `F2-BE-STUDY` | Backend Engine sinh & kiểm chứng & luyện tập Quiz/Flashcard (F2-Q01..Q06) | Chuẩn bị span nguồn, sinh MCQ/Flashcard qua Ollama/Gemini/NIM/Deterministic, kiểm chứng hỗ trợ nguồn bảo thủ (`Q05`), chấm & phiên luyện tập (`Q06`) | `backend/{algorithms,core,providers,repositories,services}/f2_*` | `PARTIALLY_COMPLETED` | Hàng trăm unit test `test_f2_*` pass, nhưng **0 FastAPI endpoints** phơi ra HTTP, chưa nối UI, và **27 tests** trong `test_f2_learning_objectives.py` fail do thiếu `tests/fixtures/f2_learning/*.pdf` |
| `F2-FE-STUDY` | Frontend Studio Quiz & Flashcard Generator/Session | Sinh flashcard & quiz từ page text hoặc sample, quản lý deck/câu hỏi, lật thẻ/chấm điểm & lưu `localStorage` | `Studio.tsx`, `StudyCreateDialog.tsx`, `StudySession.tsx`, `study-generator.ts`, `study-model.ts`, `study-sample.ts` | `PARTIALLY_COMPLETED` | Chạy thuần tại browser bằng regex/cloze (`study-generator.ts`) + `localStorage`; không dùng LLM/F2 backend validation `Q05`; `Studio.tsx:35-39` có lỗi `tsc` |
| `F3-GEN` | Tạo nháp email trực tiếp qua `/api/email/generate` | API sinh nháp email theo prompt (tách biệt với `/api/chat`) | `backend/api/email_routes.py:31-58` | `BLOCKED` | Kiểm chứng HTTP probe trả **500** (`Invalid RFC-5322 recipient email: `) cho cả query và JSON vì code hardcode `recipient_email=""` rồi gọi `prepare_draft_for_approval()` |
| `F3-CHAT` | Tạo & gửi Email theo ngữ cảnh qua Chat Intent (`EMAIL_FLOW`) | Gửi yêu cầu viết mail vào `/api/chat`, sinh nháp `PENDING_APPROVAL`/`DRAFT`, nút Approve & Send gọi `/api/email/approve/{draft_id}` | `Chat.tsx`, `chat_routes.py`, `EmailService`, `email_routes.py`, `email_state_machine.py` | `PARTIALLY_COMPLETED` | `test_r2_r7_pipeline.py` pass phần flow; nhưng còn bug `EmailService` fallback recipient hardcode `"an.nguyen@hcmus.edu.vn"`, `workspace_repository.tasks`, và test `schema-contracts.test.mjs:361` fail |
| `F3-MANUAL` | Soạn Email, duyệt khóa SHA-256, đính kèm & gửi (Mock/SMTP + Audit Log) | Soạn thủ công (`EmailWorkspace`/`Email`), tạo draft server, lock snapshot SHA-256, gửi `local_mock` hoặc `gmail_real`, lưu audit log RAM | `EmailWorkspace.tsx`, `Email.tsx`, `api.ts`, `email_routes.py`, `EmailService`, `DraftRepository` | `PARTIALLY_COMPLETED` | `test_feature3_email_reporting.py` (10/10) pass; nhưng `test_feature3_email_backend.py` fail 2/4 với `.env` `gmail_real`, `schema-contracts.test.mjs:361` fail 1, bug `os.remove(att_path)`, live SMTP `NOT VERIFIED` |
| `SYS-RT-SEL` | Kiểm tra trạng thái & chuyển đổi AI Runtime Provider | Lấy provider đang chạy (`ollama`/`gemini`/`mock`), kiểm tra Ollama online/model, chuyển đổi runtime provider | `AISettings.tsx`, `api.ts`, `runtime_routes.py`, `RuntimeService` | `PARTIALLY_COMPLETED` | `runtime_routes.py` hoạt động với unit/API probe; trạng thái lưu trong RAM `settings` toàn cục; live Ollama/Gemini call ngoài test là `NOT VERIFIED` |
| `SYS-RT-GEM` | Cấu hình Gemini API Key động trên Runtime | Cho phép cập nhật `settings.gemini_api_key`/`gemini_model` hoặc chặn HTTP 409 khi `WORKSPACE_OFFLINE_ONLY=true` | `runtime_routes.py`, `RuntimeService.configure_gemini()` | `PARTIALLY_COMPLETED` | Endpoint có sẵn ở backend (`runtime_routes.py:21-26`); không có UI gọi API này (bị khóa có chủ đích trong `AISettings.tsx`); key chỉ giữ ở RAM |
| `UI-SHELL` | Giao diện Landing, Notebook 3-Pane, Resize Panel, Theme & Local Migration | Điều hướng hash, chia cột sources/work/studio có resize, chuyển Light/Dark theme, migrate schema `localStorage` | `App.tsx`, `Landing.tsx`, `NotebookWorkspace.tsx`, `panel-resize.tsx`, `components.tsx`, `workflow-model.ts`, `notebook-model.ts` | `PARTIALLY_COMPLETED` | Vận hành tốt trong JS runtime nhưng `App.tsx` chưa gắn `Home`/`Tasks`/`StudioEmail`; `tsc -b` gãy ở các file legacy & `Studio.tsx`; chỉ lưu state ở `localStorage` |
| `SYS-AUTH` | Đăng nhập, Đăng ký & Quản lý phiên người dùng | Màn hình Sign-in/Sign-up, nút Demo account trên Landing & Auth modal | `Auth.tsx`, `Landing.tsx`, `App.tsx` | `UI_ONLY` | `Auth.tsx` lưu mock user vào `sessionStorage`, ghi chú rõ *"No account or identity service exists"*; backend 0 auth endpoints/JWT/RBAC |
| `SYS-DB` | Lưu trữ bền vững Database (SQLite / MySQL 8.0) & Migration | Lưu `documents`, `chunks`, `chat_sessions`, `email_drafts`, `reconciliation_runs`, `tasks` xuống DB | `backend/database/*`, `database/schema*.sql`, `workspace_ai.db` | `NOT_IMPLEMENTED` | Không một API/service runtime nào import `backend.database`; `.venv` thiếu `sqlalchemy`; `workspace_ai.db` đóng băng với seed demo cũ |
| `SYS-WS-ISO` | Cô lập dữ liệu đa Workspace trên Backend (`X-Workspace-ID`) | Frontend gửi `X-Workspace-ID` để tách biệt tài liệu, vector index và email draft theo từng workspace | `api.ts`, `EmailWorkspace.tsx`, `Sources.tsx`, `Chat.tsx` (FE) vs `backend/api/*` (BE) | `NOT_IMPLEMENTED` | `api.ts:60` gắn header `X-Workspace-ID`, nhưng **0 endpoint/repository backend** đọc header này; tất cả dùng chung singleton toàn cục |

---

### 7.2. Phân tích chi tiết từng chức năng (10 tiêu chí bắt buộc)

#### `DOC-01`: Upload, phân tích & lập chỉ mục PDF/TXT/MD/CSV
1. **Chức năng dùng để làm gì?** Tiếp nhận file tải lên từ người dùng, chống trùng lặp theo SHA-256 (hoặc tạo version mới `v2`, `v3` nếu trùng tên khác nội dung), trích xuất văn bản theo từng trang/dòng, cắt chunk có metadata và nạp vào chỉ mục tìm kiếm Hybrid (BM25 + Dense Vector).
2. **Người dùng tương tác như thế nào?** Mở tab `Sources` trong `NotebookWorkspace`, kéo thả hoặc chọn file qua File Picker (giới hạn UI 25 MB, Nginx giới hạn 50 MB), bấm upload và theo dõi trạng thái `Processed` hoặc xem chi tiết trang.
3. **Frontend xử lý ở đâu?** `frontend/src/Sources.tsx` (chọn file, đọc hash client qua `workflow-model.ts:sha256`, preview local fallback), `frontend/src/api.ts:uploadDocument()`, `frontend/src/workflow-model.ts:syncWorkspaceLibrary()`.
4. **Backend xử lý ở đâu?** `backend/api/document_routes.py:upload_document()`, `backend/services/document_service.py:ingest_file()`, `parse_pdf_pages()`, `parse_text_pages()`, `build_page_chunks()`, `backend/repositories/workspace_repository.py:add_document()`, `_append_bm25_chunks()`. File bytes upload còn được cache tạm vào `<tempdir>/workspaceai_uploads/<doc_id>` (`document_service.py`).
5. **API liên quan là gì?** `POST /api/documents/upload` (`multipart/form-data` với field `file`).
6. **Database liên quan là gì?** Chưa dùng DB ở runtime (lưu RAM `workspace_repository.documents`, `.pages`, `.chunks`). DDL tương ứng: `documents`, `document_pages`, `document_chunks` trong `database/schema*.sql`.
7. **Các service phụ thuộc là gì?** `pypdf` (`PdfReader`), `EmbeddingProvider` (FastEmbed ONNX `intfloat/multilingual-e5-small` hoặc Hash fallback), `rank-bm25` (`BM25Okapi`), `pandas` (nếu file `.csv` nạp qua `ingest_csv_tasks`).
8. **Đã có test chưa?** Có: `tests/test_feature1_grounded_qa.py` (`test_07_document_service_ingestion_and_scanned_pdf`, `test_08_rest_api_document_endpoints`) và `tests/test_feature1_optimizations.py` — đã chạy và **PASS**.
9. **Hiện tại còn thiếu gì?** Lưu trữ xuống `workspace_ai.db` / MySQL khi restart server, và cơ chế OCR cho PDF scan (hiện PDF scan trả warning không có text trích xuất được).
10. **Điều kiện để được coi là hoàn thành?** Đáp ứng tiêu chí hoàn thành với vai trò pipeline nạp PDF/TXT/MD/CSV in-memory; chỉ cần lưu ý mất dữ liệu khi restart là giới hạn thiết kế đã ghi nhận của `DOC-01` (persistence thuộc `SYS-DB`).

#### `DOC-02`: Quản lý thư viện & xem từng trang tài liệu
1. **Chức năng dùng để làm gì?** Cho phép liệt kê danh sách tài liệu hiện có, bật/tắt `is_selected` để khoanh vùng tìm kiếm RAG, đổi tên tài liệu, xóa tài liệu (kèm xóa embedding và invalidate cache), và truy xuất nội dung thô từng trang để hiển thị trong Page Inspector.
2. **Người dùng tương tác như thế nào?** Tick checkbox chọn tài liệu trong `Sources.tsx`, dùng `ActionMenu` để Rename hoặc Delete, hoặc click vào tài liệu / citation pill trong Chat để mở `DocumentInspector`.
3. **Frontend xử lý ở đâu?** `frontend/src/Sources.tsx`, `frontend/src/DocumentInspector.tsx`, `frontend/src/ActionMenu.tsx`, `frontend/src/api.ts` (`listDocuments`, `selectDocuments`, `renameDocument`, `deleteDocument`, `getDocumentPage`).
4. **Backend xử lý ở đâu?** `backend/api/document_routes.py` (`get_documents`, `select_documents`, `rename_document`, `delete_document`, `get_document_page`), `backend/services/document_service.py`, `backend/repositories/workspace_repository.py`.
5. **API liên quan là gì?** `GET /api/documents`, `POST /api/documents/select`, `PATCH /api/documents/{doc_id}`, `DELETE /api/documents/{doc_id}`, `GET /api/documents/{doc_id}/pages/{page}`.
6. **Database liên quan là gì?** Runtime dùng RAM `workspace_repository` (chưa ghi bảng `documents`, `document_pages`).
7. **Các service phụ thuộc là gì?** `DocumentService`, `WorkspaceRepository` (dọn `_chunk_embeddings`, `_query_embed_cache` khi xóa).
8. **Đã có test chưa?** Có: `test_04_selected_doc_ids_retrieval_filtering`, `test_08_rest_api_document_endpoints`, `test_delete_document_cleans_chunk_embeddings_and_caches` đều **PASS**.
9. **Hiện tại còn thiếu gì?** Cô lập theo `workspace_id` (`SYS-WS-ISO`) và lưu trữ bền vững (`SYS-DB`); lưu ý `get_documents()` trong `document_routes.py` gọi trực tiếp `workspace_repository.list_documents()` thay vì qua `document_service`.
10. **Điều kiện để được coi là hoàn thành?** Các thao tác CRUD/Select/Page-inspect hoạt động đồng bộ từ React UI xuống FastAPI & RAM repository với unit test pass.

#### `DOC-03`: Nạp tài liệu Office (`.docx`, `.pptx`)
1. **Chức năng dùng để làm gì?** Cho phép người dùng upload và index tài liệu Word (`.docx`) và PowerPoint (`.pptx`) vào Workspace.
2. **Người dùng tương tác như thế nào?** Chọn file `.docx` hoặc `.pptx` trong hộp thoại tải file của `Sources.tsx`.
3. **Frontend xử lý ở đâu?** `frontend/src/Sources.tsx:44` liệt kê `.pdf,.txt,.md,.csv,.docx,.pptx` trong thuộc tính `accept` của input file và `frontend/README.md` quảng bá tính năng này.
4. **Backend xử lý ở đâu?** `backend/services/document_service.py:244-248` kiểm tra phần mở rộng chỉ cho phép `(".pdf", ".txt", ".md", ".csv")`; `.docx`/`.pptx` ném `ValueError`, bị `document_routes.py` chuyển thành **HTTP 400**.
5. **API liên quan là gì?** `POST /api/documents/upload`.
6. **Database liên quan là gì?** `documents`, `document_pages`, `document_chunks` (nếu mở rộng).
7. **Các service phụ thuộc là gì?** Cần `python-docx`, `python-pptx` (chưa có trong `requirements.txt`).
8. **Đã có test chưa?** Chưa có test thành công cho `.docx`/`.pptx`; `browser-file-picker.mjs` kiểm tra picker phía UI.
9. **Hiện tại còn thiếu gì?** Toàn bộ parser backend cho `.docx` và `.pptx` + dependencies trong `requirements.txt`, hoặc xóa `.docx`/`.pptx` khỏi UI `Sources.tsx` & docs nếu không hỗ trợ.
10. **Điều kiện để được coi là hoàn thành?** Backend parse được `.docx`/`.pptx` thành page/slide-numbered chunks có trích dẫn chính xác, hoặc UI/docs thống nhất loại bỏ định dạng chưa hỗ trợ kèm test unit.

#### `DOC-04`: Import tài liệu từ URL (`import-url`)
1. **Chức năng dùng để làm gì?** Nhập nội dung từ một đường dẫn web (URL) bên ngoài thành một nguồn tài liệu trong workspace.
2. **Người dùng tương tác như thế nào?** Mở menu thêm nguồn ở `Sources.tsx`, nhập URL (kèm title tùy chọn) và bấm Import.
3. **Frontend xử lý ở đâu?** `frontend/src/Sources.tsx`, `frontend/src/api.ts:importSourceLink()`.
4. **Backend xử lý ở đâu?** `backend/api/document_routes.py:85-97` gọi `DocumentService.import_url()` (`backend/services/document_service.py:354-363`).
5. **API liên quan là gì?** `POST /api/documents/import-url` (`DocumentImportUrlRequest`: `{url, title}`).
6. **Database liên quan là gì?** RAM `workspace_repository` (chưa ghi `documents`).
7. **Các service phụ thuộc là gì?** Đáng lẽ cần `httpx` + HTML text extractor (ví dụ `beautifulsoup4`/`trafilatura`), hiện chưa sử dụng.
8. **Đã có test chưa?** Chưa có test kiểm tra nội dung thật từ URL (`test_08` chỉ test endpoint cơ bản hoặc không verify nội dung web thật).
9. **Hiện tại còn thiếu gì?** Logic fetch URL thực tế: `document_service.py:354-363` chỉ nối chuỗi hardcode `"Source Link: ..."` / `"Title: ..."` thành 3 dòng văn bản stub, không hề gửi HTTP request; cần bổ sung SSRF protection khi fetch URL thật.
10. **Điều kiện để được coi là hoàn thành?** Backend tải an toàn nội dung URL (chặn private/loopback SSRF, timeout rõ ràng), tách text sạch thành chunks có nguồn, và có test mock HTTP `httpx`.

#### `F1-QA`: Hỏi-đáp có bằng chứng & kiểm chứng trích dẫn (Evidence-Grounded Q&A)
1. **Chức năng dùng để làm gì?** Trả lời câu hỏi của người dùng dựa 100% trên tài liệu đã chọn (`selected_doc_ids`), kèm trích dẫn chính xác tên file, trang, dòng và trích nguyên văn, đồng thời tự động từ chối (`ABSTAINED_INSUFFICIENT_EVIDENCE`) nếu thiếu bằng chứng hoặc phát hiện prompt injection.
2. **Người dùng tương tác như thế nào?** Nhập câu hỏi ở `Chat.tsx` (có thể chọn từng tài liệu ở panel `Sources`), xem tiến trình "thinking", câu trả lời kèm pill citation click được để mở `DocumentInspector`.
3. **Frontend xử lý ở đâu?** `frontend/src/Chat.tsx`, `frontend/src/api.ts:chatRequest()`, `frontend/src/components.tsx:Citation`, `frontend/src/DocumentInspector.tsx`, `frontend/src/notebook-model.ts`.
4. **Backend xử lý ở đâu?** `backend/api/chat_routes.py:handle_user_request()` -> `backend/services/router_service.py:route_user_request()` -> `backend/services/qa_service.py:QAService.answer_question()` -> `WorkspaceRepository.search()` -> `LLMProvider.generate_grounded_qa()` -> `backend/algorithms/citation_verifier.py:verify_citations()`.
5. **API liên quan là gì?** `POST /api/chat` (`UserRequest`).
6. **Database liên quan là gì?** Runtime dùng RAM (`workspace_repository`, hội thoại lưu client `localStorage`); DB thiết kế có `chat_sessions`, `chat_messages`, `citation_claims`.
7. **Các service phụ thuộc là gì?** `EmbeddingProvider` (FastEmbed ONNX / Ollama / Hash fallback), `LLMProvider` (Ollama / Gemini / Mock), `prompts.py`, `guardrails.py`.
8. **Đã có test chưa?** Có: `tests/test_feature1_grounded_qa.py`, `tests/test_feature1_optimizations.py`, `tests/test_r2_r7_pipeline.py` — đều **PASS**.
9. **Hiện tại còn thiếu gì?**
   - Bug `qa_service.py:673-674` gán `c.thinking = thinking_text` lên `GeneratedClaim` (Pydantic không có trường `thinking` -> ném `ValueError` nếu claim có `.thinking`).
   - `LLMProvider` không trích trường `"thinking"` từ JSON Ollama trả về dù `prompts.py` yêu cầu LLM xuất `"thinking"`.
   - `qa_service.py:631-650` có nhánh "soft-recovery" tự gắn `VERIFIED_FUZZY` điểm `0.75` bằng đoạn chunk đầu tiên khi `verify_citations()` fail toàn bộ claim (làm yếu chính sách abstention).
   - Chưa lưu lịch sử chat/claims vào DB; live Ollama/Gemini trong runtime chưa được kiểm chứng trực tiếp ở audit này.
10. **Điều kiện để được coi là hoàn thành?** Sửa triệt để model `GeneratedClaim` (hoặc truyền `thinking` riêng), sửa `LLMProvider` parse `"thinking"`, quyết định rõ/bỏ soft-recovery giả `0.75`, nối persistence DB và pass test E2E với LLM thật.

#### `F1-SUM`: Tóm tắt tài liệu toàn diện theo section (Summarization)
1. **Chức năng dùng để làm gì?** Phát hiện yêu cầu tóm tắt tài liệu (`summarize`, `tóm tắt`, v.v.), xác định tài liệu mục tiêu (`resolve_summary_target`), lấy phân bố các phần/trang của tài liệu để tạo bản tóm tắt có cấu trúc và trích dẫn ngược trang/dòng.
2. **Người dùng tương tác như thế nào?** Gửi prompt yêu cầu tóm tắt một file hoặc toàn bộ tài liệu đang chọn trong `Chat.tsx`.
3. **Frontend xử lý ở đâu?** `frontend/src/Chat.tsx`, `frontend/src/api.ts:chatRequest()`.
4. **Backend xử lý ở đâu?** `backend/services/qa_service.py:resolve_summary_target()`, `summarize_document()`, `parse_summary_into_section_claims()`, `backend/providers/prompts.py` (`detect_document_domain`, `build_summary_prompt`), `LLMProvider.generate_summary()`.
5. **API liên quan là gì?** `POST /api/chat`.
6. **Database liên quan là gì?** Không dùng DB runtime (thiết kế `chat_messages`, `citation_claims`).
7. **Các service phụ thuộc là gì?** `WorkspaceRepository`, `LLMProvider`, `prompts.py`, `citation_verifier.py`.
8. **Đã có test chưa?** Có: `test_11_notebooklm_comprehensive_document_summary`, `test_12_flexible_doc_id_matching`, `test_13_resolve_summary_target_stem_and_selection` **PASS**.
9. **Hiện tại còn thiếu gì?** `qa_service.py:341, 371, 502, 666` khởi tạo `GeneratedClaim(..., section=...)` nhưng schema `GeneratedClaim` không có trường `section` nên bị Pydantic drop âm thầm; một số nhánh fallback không ép chặt toàn bộ claim qua `verify_citations()`.
10. **Điều kiện để được coi là hoàn thành?** Bổ sung `section` (nếu cần) vào `GeneratedClaim` hoặc loại bỏ tham số thừa, đảm bảo 100% claim tóm tắt đi qua `verify_citations()`, và xác minh chất lượng trên Ollama/Gemini thật.

#### `F2-REC`: Đối chiếu yêu cầu & tiến độ công việc (Cross-Document Reconciliation)
1. **Chức năng dùng để làm gì?** Thuật toán R2 đối chiếu danh sách `RequirementItem` với `TaskRecord` (từ file CSV hoặc dữ liệu mẫu), phân loại trạng thái (`MATCHED_ON_TRACK`, `PARTIALLY_COVERED`, `OVERDUE`, `UNCOVERED`, `CONFLICT_DETECTED`), tính tỷ lệ coverage và phát hiện xung đột ngày hạn.
2. **Người dùng tương tác như thế nào?** Trên UI React hiện tại **người dùng KHÔNG tương tác được trực tiếp** vì tính năng đã bị ẩn (`allow_reconciliation: false` trong `api.ts`, `Tasks.tsx` bị tách khỏi `App.tsx`/`NotebookWorkspace.tsx`, `notebook-model.ts` lọc các thread `RECONCILE_FLOW`). Chỉ gọi được qua `POST /api/chat` trực tiếp.
3. **Frontend xử lý ở đâu?** Legacy `frontend/src/Tasks.tsx` (orphaned, lỗi TypeScript), `frontend/src/api.ts:181` (gắn cờ `allow_reconciliation: false`), `frontend/src/notebook-model.ts` (`isRetiredThread`).
4. **Backend xử lý ở đâu?** `backend/api/chat_routes.py:43-44` -> `RouterService` -> `backend/services/reconciliation_service.py` -> `backend/algorithms/reconciliation.py:reconcile_requirements_and_tasks()`.
5. **API liên quan là gì?** `POST /api/chat` (route `RECONCILE_FLOW`); **không** có REST endpoint riêng cho CRUD requirements/tasks/reconciliation runs.
6. **Database liên quan là gì?** Schema DB có 4 bảng (`requirements`, `tasks`, `reconciliation_runs`, `reconciled_items`) và `workspace_ai.db` có seed `3` requirements + `2` tasks, nhưng service runtime chỉ dùng `get_default_requirements()` / `get_default_tasks()` hardcode trong Python hoặc tách tạm từ text.
7. **Các service phụ thuộc là gì?** `WorkspaceRepository` (nếu dùng `ingest_csv_tasks`), `reconciliation.py`.
8. **Đã có test chưa?** Có: `tests/test_r2_r7_pipeline.py` (`test_algorithm_1_cross_document_reconciliation`, `test_api_endpoints_and_services`, `test_dynamic_requirement_extraction_and_reconciliation`) **PASS**.
9. **Hiện tại còn thiếu gì?** Quyết định kiến trúc dứt khoát từ chủ dự án: khôi phục UI + nối DB `requirements`/`tasks`, hay khai tử hẳn luồng này nhường chỗ cho F2 Study (Quiz/Flashcards). Hiện code đang trong trạng thái "tắt nửa chừng".
10. **Điều kiện để được coi là hoàn thành?** Hoặc hoàn chỉnh endpoints `/api/reconcile` + đọc CSV/DB thật + sửa/nối lại UI `Tasks.tsx`, hoặc chính thức deprecation & dọn code chết sạch sẽ.

#### `F2-BE-STUDY`: Backend Engine sinh, kiểm chứng & luyện tập Quiz/Flashcard (F2-Q01..Q06)
1. **Chức năng dùng để làm gì?** Là hệ thống con hoàn chỉnh để chuẩn bị đoạn trích nguồn theo ngữ cảnh (`F2-Q02`), sinh câu hỏi trắc nghiệm 1 đáp án & thẻ ghi nhớ có schema JSON chặt (`F2-Q03`, `F2-Q04`), kiểm chứng tính bám sát nguồn & từ chối ngoại suy (`F2-Q05`), và quản lý phiên làm bài quiz/lật flashcard không lộ đáp án trước khi nộp (`F2-Q06`).
2. **Người dùng tương tác như thế nào?** Hiện tại **người dùng cuối không tương tác được** qua Web UI hay REST HTTP vì chưa có bất kỳ API route nào phơi phân hệ này ra ngoài.
3. **Frontend xử lý ở đâu?** Chưa có kết nối từ React UI (React dùng hệ thống độc lập `F2-FE-STUDY`). Tài liệu cũ `docs/f2/F2_MANUAL_UI.md` có nhắc `frontend/f2_manual_app.py` (Streamlit), nhưng file đó đã bị xóa khỏi repo.
4. **Backend xử lý ở đâu?**
   - Schemas: `backend/core/f2_{study,quiz_payload,quiz_preview,validation,practice}_schemas.py`
   - Algorithms (R2 stdlib): `backend/algorithms/f2_{source_extraction,definition_extraction,quiz_generation,flashcard_generation,study_validation,content_support,quiz_grading}.py`
   - Providers: `backend/providers/f2_{source_content_provider,definition_prompts,quiz_provider,flashcard_provider,study_provider,gemini_provider,nvidia_nim_provider}.py`
   - Repository: `backend/repositories/f2_practice_repository.py`
   - Services: `backend/services/f2_{source_service,generation_support,quiz_service,flashcard_service,study_validation_service,study_draft_service,practice_service}.py`
5. **API liên quan là gì?** **CHƯA CÓ** (`0` routes trong `backend/api/`).
6. **Database liên quan là gì?** Lưu hoàn toàn trong `InMemoryPracticeRepository` (có `threading.RLock`); không có bảng nào cho StudySets, QuizQuestions, Flashcards, PracticeSessions trong `database/schema*.sql` hay `models.py`.
7. **Các service phụ thuộc là gì?** `WorkspaceRepository` (adapter qua `StudySourceRepository`), `OllamaStudyProvider`, `GeminiStudyProvider`, `NvidiaNimStudyProvider` (qua `httpx`).
8. **Đã có test chưa?** Có 12 file unit/integration tests trong `tests/test_f2_*.py`: 11 file pass toàn bộ (~500+ test cases), nhưng **`tests/test_f2_learning_objectives.py` fail 27/27 tests** vì thiếu `tests/fixtures/f2_learning/{concepts,procedure,rules}.pdf`.
9. **Hiện tại còn thiếu gì?** API Router (`backend/api/f2_routes.py`), tích hợp với frontend `Studio.tsx`, khôi phục PDF fixtures cho `test_f2_learning_objectives.py`, mở rộng check R2 purity trong `verify.py` cho các file `f2_*.py`, và schema DB nếu muốn lưu dài hạn.
10. **Điều kiện để được coi là hoàn thành?** Khôi phục fixtures để pass 100% test F2, tạo REST endpoints nối với React `Studio`, và chạy E2E từ tài liệu upload -> generate -> validate Q05 -> practice Q06.

#### `F2-FE-STUDY`: Frontend Studio Quiz & Flashcard Generator/Session
1. **Chức năng dùng để làm gì?** Cho phép người dùng tạo bộ Flashcard hoặc Quiz từ các trang tài liệu đã chọn (hoặc mở bộ mẫu `sampleStudy`), thực hành lật thẻ hoặc làm bài trắc nghiệm có tính điểm theo câu đã trả lời và lưu tiến độ cục bộ.
2. **Người dùng tương tác như thế nào?** Mở tab `Studio` bên phải `NotebookWorkspace`, nhấn "Flashcards" hoặc "Quiz" (hoặc tùy chỉnh số lượng/chủ đề qua `StudyCreateDialog`), luyện tập trong `StudySession` và xem trích dẫn trang gốc.
3. **Frontend xử lý ở đâu?** `frontend/src/Studio.tsx`, `StudyCreateDialog.tsx`, `StudySession.tsx`, `study-generator.ts`, `study-model.ts`, `study-sample.ts`, `notebook-model.ts`.
4. **Backend xử lý ở đâu?** Chỉ dùng `GET /api/documents/{doc_id}/pages/{page}` (đọc raw text từng trang) hoặc dữ liệu `pages` cached trên client; **không gọi** bất kỳ AI generation hay validation service nào trên backend.
5. **API liên quan là gì?** Gián tiếp gọi `GET /api/documents/{doc_id}/pages/{page}`.
6. **Database liên quan là gì?** Lưu hoàn toàn trong browser `localStorage` (`workspaceai-v2`).
7. **Các service phụ thuộc là gì?** `api.ts:getDocumentPage()`, `study-generator.ts:createStudyItems()`.
8. **Đã có test chưa?** Có 2 unit tests trong `frontend/tests/schema-contracts.test.mjs` kiểm tra source-grounded generator client & tính điểm quiz (**PASS**). Tuy nhiên `Studio.tsx:35-39` đang gây lỗi biên dịch `tsc` (do đọc field cũ `delivery`/`dispatchMode`).
9. **Hiện tại còn thiếu gì?** Tích hợp AI generation & conservative verification (`F2-BE-STUDY`) thay vì heuristic cắt câu/từ khóa đơn giản ở `study-generator.ts`; sửa lỗi TypeScript trong `Studio.tsx`.
10. **Điều kiện để được coi là hoàn thành?** Sửa lỗi TypeScript `Studio.tsx`, và chuyển luồng generate/verify/practice sang gọi API của `F2-BE-STUDY` (hoặc ghi nhận rõ nếu chủ đích chỉ dùng heuristic client-side).

#### `F3-GEN`: Tạo nháp email trực tiếp qua `POST /api/email/generate`
1. **Chức năng dùng để làm gì?** Endpoint riêng giúp sinh nháp email theo prompt (trước khi chuyển qua bước duyệt).
2. **Người dùng tương tác như thế nào?** Không dùng được ở bất kỳ UI nào; nếu client/Swagger gọi API này sẽ gặp lỗi 500.
3. **Frontend xử lý ở đâu?** Không có component frontend nào gọi `/api/email/generate` (`EmailWorkspace.tsx` gọi `chatRequest` hoặc giả lập generate local rồi gọi `POST /api/email/draft`).
4. **Backend xử lý ở đâu?** `backend/api/email_routes.py:31-58` (`generate_email_endpoint`).
5. **API liên quan là gì?** `POST /api/email/generate` (nhận query `prompt` hoặc JSON `GenerateEmailRequest`).
6. **Database liên quan là gì?** Không kịp chạm DB/repo vì crash trước khi lưu.
7. **Các service phụ thuộc là gì?** Gọi trực tiếp `backend/algorithms/email_state_machine.py:prepare_draft_for_approval()`.
8. **Đã có test chưa?** Chưa có test kiểm tra route này (nếu test sẽ fail ngay). Đã xác nhận lỗi trong cuộc kiểm toán bằng `TestClient`: trả **HTTP 500** (`Invalid RFC-5322 recipient email: `) cho cả query param và JSON body.
9. **Hiện tại còn thiếu gì?** `email_routes.py:44-52` hardcode `recipient_email=""` (bỏ qua luôn `req.recipient_email`) và gọi `prepare_draft_for_approval()` dẫn tới `validate_rfc5322_email("")` ném `ValueError`. Ngoài ra hàm không hề gọi `EmailService` hay `LLMProvider` để sinh nội dung thật từ prompt.
10. **Điều kiện để được coi là hoàn thành?** Ủy quyền đúng sang `EmailService.create_draft()` / `LLMProvider.generate_email_draft()`, dùng đúng `recipient_email` từ request (hoặc tạo `DRAFT` chưa lock snapshot), trả HTTP 422 cho input sai thay vì 500, và có unit test API.

#### `F3-CHAT`: Tạo & gửi Email theo ngữ cảnh qua Chat Intent (`EMAIL_FLOW`)
1. **Chức năng dùng để làm gì?** Cho phép người dùng gõ lệnh tự nhiên trong Chat (ví dụ: *"gửi email báo cáo tiến độ tới ... "*), router chuyển hướng sang `EMAIL_FLOW`, AI sinh nháp email dựa trên tài liệu workspace và trả về thẻ xác nhận ngay trong chat để người dùng duyệt & gửi một chạm.
2. **Người dùng tương tác như thế nào?** Nhập prompt yêu cầu viết/gửi email trong `Chat.tsx`, xem thẻ nháp (có nút Approve & Send gọi backend).
3. **Frontend xử lý ở đâu?** `frontend/src/Chat.tsx`, `frontend/src/api.ts` (`chatRequest`, `draftFromServer`, `approveAndSend`).
4. **Backend xử lý ở đâu?** `chat_routes.py` -> `RouterService` -> `EmailService.create_draft(UserRequest)` -> `WorkspaceRepository.search()` -> `LLMProvider.generate_email_draft()`, lưu `DraftRepository`; bước gửi qua `email_routes.py:approve_email()` (`POST /api/email/approve/{draft_id}`) -> `EmailService.approve_and_send()`.
5. **API liên quan là gì?** `POST /api/chat`, `POST /api/email/approve/{draft_id}`.
6. **Database liên quan là gì?** Lưu RAM `DraftRepository`; DDL thiết kế `email_drafts`, `email_audit_logs`.
7. **Các service phụ thuộc là gì?** `RouterService`, `WorkspaceRepository`, `LLMProvider`, `EmailService`, `email_state_machine.py`.
8. **Đã có test chưa?** `tests/test_r2_r7_pipeline.py` test `EMAIL_FLOW` pass; nhưng `frontend/tests/schema-contracts.test.mjs:361` fail 1 case liên quan `approveAndSend()`.
9. **Hiện tại còn thiếu gì?** Sửa fallback email cứng `"an.nguyen@hcmus.edu.vn"` (`email_service.py:219`) nếu user không chỉ định người nhận (nên chuyển sang `CLARIFICATION_REQUIRED`), sửa đồng bộ snapshot `attachmentIds` giữa `api.ts:291` và `schema-contracts.test.mjs:368`, và kiểm chứng SMTP thật.
10. **Điều kiện để được coi là hoàn thành?** Bỏ hardcode recipient, contract test frontend pass 100%, persist audit log xuống DB và verify luồng SMTP thực tế.

#### `F3-MANUAL`: Soạn Email, duyệt khóa SHA-256, đính kèm file & gửi (Mock/SMTP + Audit Log)
1. **Chức năng dùng để làm gì?** Cung cấp trình soạn thảo email chuyên biệt ở tab Email: tạo draft trên server (`DRAFT`), khóa nội dung người nhận/tiêu đề/thân bằng SHA-256 (`APPROVED`), hỗ trợ chọn tài liệu workspace đính kèm khi gửi qua `local_mock` hoặc Gmail SMTP TLS (`SENT | FAILED | DELIVERY_UNKNOWN`), chặn mọi nỗ lực chỉnh sửa sau duyệt hoặc gửi trùng lặp, ghi nhận audit log.
2. **Người dùng tương tác như thế nào?** Mở tab `Email` (`EmailWorkspace.tsx` + `Email.tsx`), điền người nhận/chủ đề/nội dung, chọn file đính kèm từ nguồn workspace, nhấn Draft -> Approve & Send, hoặc tải xuống `.eml`/`.txt`, xem trạng thái kết nối `getEmailConnection`.
3. **Frontend xử lý ở đâu?** `frontend/src/EmailWorkspace.tsx`, `frontend/src/Email.tsx`, `frontend/src/api.ts` (`approveAndSend`, `getEmailConnection`, `sendStudioEmail`).
4. **Backend xử lý ở đâu?** `backend/api/email_routes.py` (`get_email_connection`, `create_draft_endpoint`, `approve_snapshot_endpoint`, `send_email_endpoint`, `approve_email`, `send_studio_draft`, `get_audit_log_endpoint`), `backend/services/email_service.py`, `backend/algorithms/email_state_machine.py`, `backend/repositories/draft_repository.py`.
5. **API liên quan là gì?** `GET /api/email/connection`, `POST /api/email/draft`, `POST /api/email/{draft_id}/approve`, `POST /api/email/{draft_id}/send`, `POST /api/email/approve/{draft_id}`, `POST /api/email/studio/{draft_id}/send`, `GET /api/email/audit-log`.
6. **Database liên quan là gì?** Runtime dùng RAM `DraftRepository` (`_drafts`, `_audit_logs`); DB thiết kế `email_drafts`, `email_audit_logs`.
7. **Các service phụ thuộc là gì?** `DraftRepository`, `WorkspaceRepository` (lấy chunk/file đính kèm), `smtplib.SMTP`, thư mục cache tạm `workspaceai_uploads`.
8. **Đã có test chưa?** `tests/test_feature3_email_reporting.py` (10/10 tests) **PASS**. Nhưng `tests/test_feature3_email_backend.py` **FAIL 2/4** (`test_03`, `test_04`) do `.env` đặt `EMAIL_DISPATCH_MODE=gmail_real` trong khi test quên mock `settings`. Frontend `schema-contracts.test.mjs:361` **FAIL 1/35** do `api.ts:291` bỏ qua khác biệt `attachmentIds` khi so `serverSnapshot`.
9. **Hiện tại còn thiếu gì?**
   - Sửa lỗi `email_service.py:86` truy cập `workspace_repository.tasks` (AttributeError khi CSV chưa chunk).
   - Giới hạn xóa file đính kèm `os.remove(att_path)` (`email_service.py:407, 472`) chỉ xóa file nằm trong thư mục `tempfile.gettempdir() / "workspaceai_uploads"`, tránh xóa nhầm file thật nếu caller truyền path tùy ý.
   - Đảm bảo `SHA-256` hash/kiểm chứng snapshot bao gồm cả `attachments` ở cả backend (hiện backend `compute_draft_hash` chỉ hash `(recipients, subject, body)` còn frontend hash thêm `attachment_ids`).
   - Kiểm chứng live Gmail SMTP (`NOT VERIFIED`).
10. **Điều kiện để được coi là hoàn thành?** Sửa 3 bug nêu trên + đồng bộ `test_feature3_email_backend.py` & `schema-contracts.test.mjs` xanh 100%, lưu `email_drafts`/`email_audit_logs` vào DB, và kiểm chứng gửi SMTP thực tế (hoặc xác nhận mock test đầy đủ).

#### `SYS-RT-SEL`: Kiểm tra trạng thái & chuyển đổi AI Runtime Provider
1. **Chức năng dùng để làm gì?** Cho phép người dùng và frontend biết backend đang sử dụng LLM engine nào (`ollama`, `gemini`, `mock`), Ollama có đang online không, và chuyển đổi provider ngay lúc chạy không cần khởi động lại server.
2. **Người dùng tương tác như thế nào?** Mở menu chọn Model/Engine ngay trong `Chat.tsx` (`AISettings.tsx`) để chuyển giữa Local Ollama, Gemini Cloud hoặc Offline Mock.
3. **Frontend xử lý ở đâu?** `frontend/src/AISettings.tsx`, `frontend/src/Chat.tsx`, `frontend/src/api.ts` (`getRuntimeStatus`, `selectProvider`).
4. **Backend xử lý ở đâu?** `backend/api/runtime_routes.py` (`get_runtime_status`, `select_provider`), `backend/services/runtime_service.py`, `backend/providers/llm_provider.py`, `backend/core/config.py`.
5. **API liên quan là gì?** `GET /api/runtime`, `POST /api/runtime/provider`.
6. **Database liên quan là gì?** Không dùng DB (chỉnh trực tiếp biến `settings.llm_provider` trong RAM process).
7. **Các service phụ thuộc là gì?** `LLMProvider` (cached `/api/tags` probe Ollama), `RuntimeService`.
8. **Đã có test chưa?** Có `test_ollama_tags_cache_and_invalidation` (`tests/test_feature1_optimizations.py`) pass cho phần cache Ollama; chưa có test integration đầy đủ cho chuyển provider qua `AISettings.tsx` + Docker/live Ollama.
9. **Hiện tại còn thiếu gì?** Persistence cấu hình runtime (reset về `.env` khi restart), lock thread-safe khi thay đổi `settings.llm_provider` dưới concurrent requests, và kiểm chứng live switching với Ollama server thật.
10. **Điều kiện để được coi là hoàn thành?** Hoạt động ổn định với concurrency lock và được kiểm chứng tích hợp cả Mock, Ollama và Gemini.

#### `SYS-RT-GEM`: Cấu hình Gemini API Key động trên Runtime
1. **Chức năng dùng để làm gì?** Cho phép cập nhật `settings.gemini_api_key` và `gemini_model` qua API khi server đang chạy (trừ khi biến môi trường `WORKSPACE_OFFLINE_ONLY=true` chặn bằng HTTP 409).
2. **Người dùng tương tác như thế nào?** UI React (`AISettings.tsx`) cố tình không cung cấp ô nhập API key (tuân thủ test `model selection sends a provider only; credentials stay on the server`). Endpoint này chỉ dùng qua curl/Swagger/ops tool.
3. **Frontend xử lý ở đâu?** Không phơi ra UI (chỉ gọi `selectProvider`, không gọi `/api/runtime/gemini`).
4. **Backend xử lý ở đâu?** `backend/api/runtime_routes.py:21-26` -> `RuntimeService.configure_gemini()`.
5. **API liên quan là gì?** `POST /api/runtime/gemini` (`GeminiConfigRequest`).
6. **Database liên quan là gì?** Không có (cập nhật RAM `settings`).
7. **Các service phụ thuộc là gì?** `RuntimeService`, `LLMProvider.is_gemini_configured()`.
8. **Đã có test chưa?** Chưa có test riêng cho `POST /api/runtime/gemini` và guard `WORKSPACE_OFFLINE_ONLY=true`.
9. **Hiện tại còn thiếu gì?** Bảo vệ xác thực/quyền admin trước khi cho phép endpoint này nhận/ghi đè API key trên mạng (hiện endpoint mở công khai không auth!).
10. **Điều kiện để được coi là hoàn thành?** Gắn auth/admin guard cho endpoint và bổ sung pytest cho cả 200 OK và 409 Offline-Only.

#### `UI-SHELL`: Giao diện Landing, Notebook 3-Pane, Resize Panel, Theme & Local Migration
1. **Chức năng dùng để làm gì?** Điều phối toàn bộ ứng dụng React SPA: trang chủ `Landing`, tạo/chuyển đổi/đổi màu danh tính nhiều notebook (`home-model.ts`), giao diện 3 cột có thanh kéo resize/collapse (`Sources` - `Chat` - `Studio/Email`), Dark/Light theme, và nâng cấp tự động dữ liệu cũ trong `localStorage` (`migrateWorkspace`).
2. **Người dùng tương tác như thế nào?** Truy cập web tại `/` (`#landing`), chọn workspace demo hoặc tạo mới, kéo splitter để chỉnh độ rộng các panel, gập/mở panel, đổi giao diện sáng/tối.
3. **Frontend xử lý ở đâu?** `frontend/src/main.tsx`, `App.tsx`, `Landing.tsx`, `NotebookWorkspace.tsx`, `AppTools.tsx`, `panel-resize.tsx`, `components.tsx`, `home-model.ts`, `notebook-model.ts`, `workflow-model.ts`, `useEntrance.ts`, toàn bộ 13 file CSS & 3 SVG.
4. **Backend xử lý ở đâu?** Không trực tiếp (shell gọi qua API của từng tab).
5. **API liên quan là gì?** Gián tiếp qua `Sources`, `Chat`, `Email`.
6. **Database liên quan là gì?** Browser `localStorage` key `workspaceai-v2`.
7. **Các service phụ thuộc là gì?** `lucide-react`, `window.location.hash`.
8. **Đã có test chưa?** Có các test trong `schema-contracts.test.mjs` cho migration, workspace identity/color, recency Bangkok calendar day, retired threads filter (**PASS**). Tuy nhiên **compile `tsc --noEmit` đang FAIL** do các file legacy (`Home.tsx`, `Tasks.tsx`, `StudioEmail.tsx`) và `Studio.tsx` chưa dọn; 3 test Playwright `browser-*.mjs` chưa chạy.
9. **Hiện tại còn thiếu gì?** Sửa lỗi TypeScript để `pnpm run build` (`tsc -b && vite build`) pass; dọn hoặc sửa 5 file TSX orphaned (`Home.tsx`, `Tasks.tsx`, `StudioEmail.tsx`, `DevicePreview.tsx`, `task-status.tsx`).
10. **Điều kiện để được coi là hoàn thành?** `tsc -b && vite build` pass sạch lỗi và pass các kịch bản browser UI tests.

#### `SYS-AUTH`: Đăng nhập, Đăng ký & Quản lý phiên người dùng
1. **Chức năng dùng để làm gì?** Giao diện xác thực tài khoản người dùng / tạo nhanh phiên demo.
2. **Người dùng tương tác như thế nào?** Mở `#auth` từ Landing, nhập email/mật khẩu hoặc bấm Demo Sign-In để vào `NotebookWorkspace` kèm avatar/hồ sơ ở góc.
3. **Frontend xử lý ở đâu?** `frontend/src/Auth.tsx`, `frontend/src/Landing.tsx`, `frontend/src/App.tsx`.
4. **Backend xử lý ở đâu?** **KHÔNG CÓ.**
5. **API liên quan là gì?** Không có.
6. **Database liên quan là gì?** Chỉ lưu tạm `sessionStorage` tại trình duyệt (chú thích trong `Auth.tsx` nêu rõ chưa tồn tại identity service). Không có bảng `users`/`sessions` trong `database/schema*.sql`.
7. **Các service phụ thuộc là gì?** Browser `sessionStorage`.
8. **Đã có test chưa?** Chưa có test backend; không có kiểm chứng bảo mật.
9. **Hiện tại còn thiếu gì?** Toàn bộ hệ thống authentication/authorization phía server (user accounts, password hashing, JWT/session cookie, bảo vệ endpoints).
10. **Điều kiện để được coi là hoàn thành?** Xây dựng identity service hoặc xác định rõ trong docs rằng đây là ứng dụng local single-user không yêu cầu auth (và gỡ/đổi tên UI tránh hiểu nhầm có bảo mật).

#### `SYS-DB`: Lưu trữ bền vững Database (SQLite / MySQL 8.0) & Migration
1. **Chức năng dùng để làm gì?** Lưu trữ bền vững toàn bộ tài liệu, chunks, câu hỏi/citations, email drafts, audit logs, requirements/tasks vào SQLite (`workspace_ai.db`) hoặc MySQL 8.0+.
2. **Người dùng tương tác như thế nào?** Mong đợi dữ liệu upload, chat và email còn nguyên sau khi restart FastAPI backend. Hiện tại **mất toàn bộ** dữ liệu mới tạo sau restart (ngoại trừ seed demo).
3. **Frontend xử lý ở đâu?** `frontend/src/schema.ts` có định nghĩa 12 interface TypeScript khớp schema DB để kiểm tra contract.
4. **Backend xử lý ở đâu?** Đã chuẩn bị ở `backend/database/connection.py`, `models.py`, `init_db.py`, `database/schema.sql`, `database/schema_sqlite.sql`, **nhưng không có bất kỳ service/repository/API nào import hay truy vấn DB này**.
5. **API liên quan là gì?** Tất cả API `/api/*` lẽ ra phải đọc/ghi qua DB session nhưng hiện hoàn toàn dùng RAM dicts/lists.
6. **Database liên quan là gì?** Cả 12 bảng trong `workspace_ai.db` (`233,472 bytes`: `documents=1`, `requirements=3`, `tasks=2`, 9 bảng kia `0` dòng).
7. **Các service phụ thuộc là gì?** `SQLAlchemy>=2.0.0`, `pymysql>=1.1.0`, `cryptography>=41.0.0` (cả 3 chưa được cài vào `.venv`!).
8. **Đã có test chưa?** Chưa có pytest kiểm thử DB operations; `schema-contracts.test.mjs` chỉ kiểm tra interface TypeScript khớp 12 tên bảng.
9. **Hiện tại còn thiếu gì?** Cài dependencies DB vào `.venv`, sửa tương thích `BigInteger` PK trên SQLite và enum mismatch (`EmailState` vs `EmailFSMState`), viết repository/DAO lưu xuống DB thật (hoặc cập nhật lại kiến trúc SQLite/Alembic), bổ sung bảng cho F2 Study & Workspaces, và mount DB volume vào `docker-compose.yml`.
10. **Điều kiện để được coi là hoàn thành?** Mọi hành động upload/chat/email/reconcile/study đọc-ghi thật vào DB, dữ liệu sống sót sau restart container/server, và có integration tests cho DB.

#### `SYS-WS-ISO`: Cô lập dữ liệu đa Workspace trên Backend (`X-Workspace-ID`)
1. **Chức năng dùng để làm gì?** Đảm bảo mỗi workspace trên frontend (ví dụ `midterm` vs `thesis` vs workspace mới tạo) chỉ nhìn thấy và tìm kiếm trên tài liệu, vector index và email draft thuộc về workspace đó trên backend.
2. **Người dùng tương tác như thế nào?** Người dùng tạo nhiều workspace trên Landing (`Landing.tsx`) và chuyển đổi qua lại, tin rằng tài liệu ở workspace này được tách khỏi workspace kia.
3. **Frontend xử lý ở đâu?** `frontend/src/api.ts:60` validation ID workspace (`apiFor`) và gửi header `X-Workspace-ID` trong mọi `fetch` request; `schema-contracts.test.mjs` verify header được đính kèm.
4. **Backend xử lý ở đâu?** **KHÔNG ĐỌC `X-Workspace-ID`.** `workspace_repository` và `draft_repository` là các biến singleton toàn cục dùng chung cho mọi workspace. (Lưu ý `DraftRepository.list_by_workspace()` có hỗ trợ trường `workspace_id`, nhưng `document_routes`, `chat_routes`, `WorkspaceRepository` không phân vùng theo `workspace_id`).
5. **API liên quan là gì?** Tất cả endpoints `/api/documents/*`, `/api/chat`, `/api/email/*`.
6. **Database liên quan là gì?** Schema hiện tại **chưa có cột `workspace_id`** trên các bảng `documents`, `document_chunks`, `chat_sessions`, `requirements`, `tasks` (chỉ có trên in-memory `EmailDraftRecord`).
7. **Các service phụ thuộc là gì?** `WorkspaceRepository`, `DocumentService`, `QAService`, `EmailService`.
8. **Đã có test chưa?** Chỉ test ở tầng frontend gửi header đi (`all document and workflow requests retain the current workspace header` **PASS**); backend không có test phân vùng workspace (nếu chạy hai workspace khác nhau cùng backend sẽ bị rò rỉ tài liệu cho nhau!).
9. **Hiện tại còn thiếu gì?** Middleware/Dependency đọc & validate `X-Workspace-ID` trên FastAPI, phân vùng lưu trữ/chỉ mục BM25/Dense Vector theo `workspace_id` trong `WorkspaceRepository` và schema DB.
10. **Điều kiện để được coi là hoàn thành?** Hai workspace cùng gọi 1 backend hoàn toàn tách biệt được tài liệu, tìm kiếm RAG, tóm tắt và email draft, có test API chứng minh không cross-leak giữa các `X-Workspace-ID`.

---

## 8. File-by-File Inventory

Tài liệu dưới đây kiểm kê đầy đủ **206 file** non-excluded đang tồn tại trên đĩa tại thời điểm audit, chia theo module. (Lưu ý: file `REPORT_SYSTEM_TEST_AND_EVALUATION.pdf` tại root hiện đang ở trạng thái `D` — đã di chuyển vào `docs/REPORT_SYSTEM_TEST_AND_EVALUATION.pdf` chưa commit.)

### 8.1. Thư mục gốc (Root Configuration, Scripts, Docs & SQLite DB — 19 files)

| File Path | Loại file | Trách nhiệm | Chức năng chính | Dependencies | Ghi chú |
|---|---|---|---|---|---|
| `.dockerignore` | Config | Lọc context Docker build | Loại trừ `.git`, `.venv`, `tests/`, `report/`, `.workspace_data/`, `*.env`, `Computational Thinking Report/` | Docker | Giữ `!.env.example` |
| `.env` | Config (Secret) | Biến môi trường local | Chứa 21 key cấu hình runtime local (không đọc/không lộ giá trị) | `python-dotenv`, Docker Compose | Gitignored; `EMAIL_DISPATCH_MODE=gmail_real` gây fail 2 email tests |
| `.env.example` | Config Template | Mẫu biến môi trường (48L) | Khai báo key mặc định cho LLM, RAG thresholds, SMTP, DB | N/A | Đang modified (`M`) trên working tree |
| `.gitignore` | Config | Quy tắc bỏ qua Git (39L) | Loại `.venv`, `__pycache__`, `.env`, `*.db`, `frontend/node_modules`, `frontend/dist`, `frontend/.env` | Git | Cho phép track `.env.example` |
| `AGENTS.md` | Agent Rule | Hướng dẫn định tuyến cho AI Agent (8L) | Quy định đọc `.skills/*`, pipeline CSC10014, R2 thuần Python, autonomous mode | `.skills/` | **Lỗi path:** trỏ tới `.skills/backendFastAPISkill.md` & `frontendReactSkill.md` không tồn tại |
| `CHANGELOG.md` | Documentation | Nhật ký phiên bản (142L) | Ghi nhận tiến hóa từ v1.0.0 tới v2.7.1 (FastAPI, Hybrid RAG, Email FSM, Frontend UX) | N/A | Lịch sử release chính |
| `Dockerfile` | Container Config | Build image backend Python (38L) | `python:3.12-slim`, `pip install -r requirements.txt`, copy `backend/`, chạy `entrypoint.sh`, `HEALTHCHECK` `/api/runtime` | `requirements.txt`, `entrypoint.sh`, `curl` | Không copy thư mục `database/` |
| `Makefile` | Dev Script | Phím tắt chạy kiểm thử (8L) | Target `test` (chạy `test_feature3_email_backend.py`) và `verify` (`python verify.py`) | `python`, `verify.py` | Gọi `python` hệ thống thay vì `.venv` |
| `README.md` | Documentation | Tài liệu tổng quan dự án (214L) | Giới thiệu CSC10014, Feature 3 FSM, cấu trúc & hướng dẫn nhanh | N/A | **Cũ:** còn dẫn link `WORKSPACEAI_PROJECT_ARCHITECTURE_AND_STATUS_REPORT.md` không tồn tại |
| `docker-compose.yml` | Container Orchestration | Chạy 4 services: `app`, `frontend`, `ollama`, `ollama-pull` (118L) | Expose `:8000` (API), `:5173->80` (Nginx), `:11434` (Ollama), volume `ollama_models`, `fastembed_cache` | Docker Compose, `Dockerfile`, `frontend/Dockerfile` | Đang modified (`M`); không có service MySQL & không mount `workspace_ai.db` |
| `entrypoint.sh` | Shell Entrypoint | Khởi động container backend (19L) | Cho phép `test` (`pytest -v`), `api` hoặc default `uvicorn backend.main:app --host 0.0.0.0 --port 8000` | `uvicorn`, `pytest` | Thực thi trong `Dockerfile` |
| `generate_full_report.py` | Utility Script | Sinh HTML báo cáo Feature 1 toàn diện (778L) | Tạo `docs/full_report_feature1.html` kèm biểu đồ SVG/bảng benchmark | Python stdlib (`pathlib`, `json`, `html`) | Untracked (`??`), công cụ báo cáo học thuật |
| `generate_slo_pdf.py` | Utility Script | Sinh HTML báo cáo SLO Feature 1 (513L) | Tạo `docs/slo_feature1_report.html` | Python stdlib | Untracked (`??`), công cụ báo cáo SLO |
| `handtesting.md` | Documentation | Hướng dẫn test thủ công (100L) | Các kịch bản test API và giao diện bằng tay | N/A | Docs hỗ trợ QA |
| `pytest.ini` | Test Config | Cấu hình pytest (7L) | Thiết lập `pythonpath = .` và `testpaths = tests` | `pytest` | Dùng bởi `verify.py` |
| `requirements.txt` | Dependency Spec | Khai báo 16 Python packages (16L) | FastAPI, Pydantic, pypdf, rank-bm25, numpy, fastembed, httpx, pytest, pandas, dotenv, multipart, sqlalchemy, pymysql, cryptography | `pip` | `.venv` hiện thiếu 3 gói DB (`sqlalchemy`, `pymysql`, `cryptography`) |
| `verify.py` | Quality Gate Script | Kiểm định 3 bước (166L) | Bước 1: AST syntax check (82 files); Bước 2: R2 Purity check (3 file cũ); Bước 3: `pytest -v` | `.venv` / system python, `pytest` | Đang fail ở Bước 3 (29/682 failed); Bước 2 bỏ sót 7 file `f2_*` |
| `workflow.md` | Architecture Doc | Đặc tả luồng xử lý 7 bước & Mermaid (229L) | Sơ đồ hóa CSC10014 pipeline | N/A | **Cũ:** vẫn nhắc giao diện Streamlit đã bỏ |
| `workspace_ai.db` | SQLite Database | File DB pre-seeded (`233,472 bytes`) | Chứa 12 bảng DDL SQLAlchemy (`documents=1`, `requirements=3`, `tasks=2`, còn lại `0`) | SQLite3 | **Ngủ đông (Dormant):** không có code runtime nào đọc/ghi file này |

### 8.2. Agent Skills (`.skills/` — 3 files)

| File Path | Loại file | Trách nhiệm | Chức năng chính | Dependencies | Ghi chú |
|---|---|---|---|---|---|
| `.skills/architecture_guard.md` | Architecture Rule | Quy tắc phân tầng backend (14L) | Quy định vai trò `core/`, `algorithms/`, `repositories/`, `providers/`, `services/`, `api/` | N/A | File chính xác được `AGENTS.md` trỏ tới |
| `.skills/backend_and_rag_skill.md` | Skill Prompt | Quy chuẩn RAG, Ollama, R7 (43L) | Hướng dẫn XML tags `<untrusted_document_data>`, chunk line-numbered, JSON output, abstain | N/A | Nội dung nêu "Never introduce PostgreSQL, SQLAlchemy" — xung đột với `backend/database/` |
| `.skills/codebase_map.md` | Reference Map | Bản đồ symbol v2.5 + lịch sử F2 (240L) | Liệt kê chữ ký module và ghi chú F2-Q00..Q06 | N/A | **Cũ:** vẫn liệt kê `frontend/app.py` và `frontend/f2_manual_app.py` (không còn trong repo) |

### 8.3. Database DDL (`database/` — 2 files)

| File Path | Loại file | Trách nhiệm | Chức năng chính | Dependencies | Ghi chú |
|---|---|---|---|---|---|
| `database/schema.sql` | SQL DDL | Schema chuẩn cho MySQL 8.0+ (288L) | `CREATE TABLE` cho 12 bảng với `ENUM`, `BIGINT AUTO_INCREMENT`, `JSON`, `ON UPDATE CURRENT_TIMESTAMP`, indexes & FKs | MySQL 8.0+ | Chưa có bảng cho F2 Study, Workspaces, Users |
| `database/schema_sqlite.sql` | SQL DDL | Schema tương đương cho SQLite (260L) | `CREATE TABLE` 12 bảng dùng `INTEGER PRIMARY KEY AUTOINCREMENT` và `CHECK` constraints thay `ENUM` | SQLite 3 | Không khớp hoàn toàn DDL trong `workspace_ai.db` (file `.db` được tạo từ ORM `BIGINT` không `CHECK`) |

### 8.4. Backend Entry, API Routes, Core, Database & Repositories (24 files)

| File Path | Loại file | Trách nhiệm | Chức năng chính | Dependencies | Ghi chú |
|---|---|---|---|---|---|
| `backend/__init__.py` | Package Init | Đánh dấu package `backend` (0L) | Rỗng | N/A | Standard Python package marker |
| `backend/main.py` | **Entry Point** | Khởi tạo FastAPI app & CORS (61L) | `lifespan()` gọi `seed_demo_workspace()`, gắn `CORSMiddleware`, mount 4 routers | `fastapi`, `workspace_repository`, `backend.api.*` | **Đang `M`**. Lỗi bảo mật: `allow_origins=["*"]` + `allow_credentials=True` |
| `backend/api/__init__.py` | Package Init | Export 4 routers (11L) | `chat_router`, `document_router`, `email_router`, `runtime_router` | `backend.api.*` | Thiếu `f2_router` |
| `backend/api/chat_routes.py` | **API Router** | Điều phối chat đa tính năng (57L) | `POST /api/chat` (`handle_user_request`) gọi `RouterService` phân nhánh QA / Summary / Reconcile / Email / Injection | `router_service`, `qa_service`, `reconciliation_service`, `email_service` | Route chính của Chat & Legacy Reconcile |
| `backend/api/document_routes.py` | **API Router** | Endpoints quản lý tài liệu & trang (107L) | `get_documents`, `upload_document`, `delete_document`, `select_documents`, `rename_document`, `import_document_url`, `get_document_page` | `document_service`, `workspace_repository` | Vi phạm nhẹ layering: `get_documents` gọi thẳng `workspace_repository` |
| `backend/api/email_routes.py` | **API Router** | Endpoints Email & FSM Approval (229L) | `generate_email_endpoint`, `get_email_connection`, `create_draft_endpoint`, `approve_snapshot_endpoint`, `send_email_endpoint`, `get_audit_log_endpoint`, `approve_email`, `send_studio_draft` | `email_service`, `draft_repository`, `email_state_machine`, `schemas` | **BUG Critical:** `POST /api/email/generate` luôn trả HTTP 500 |
| `backend/api/runtime_routes.py` | **API Router** | Kiểm tra & đổi AI provider runtime (28L) | `get_runtime_status`, `select_provider`, `configure_gemini` (HTTP 409 nếu `WORKSPACE_OFFLINE_ONLY=true`) | `runtime_service`, `schemas` | Endpoint `/api/runtime/gemini` chưa có authentication guard |
| `backend/core/__init__.py` | Package Init | Export core configs & schemas (46L) | Re-export constants, guardrails, schemas | `backend.core.*` | Helper exports |
| `backend/core/config.py` | **System Config** | Nạp biến môi trường thành `Settings` (73L) | `Settings` dataclass (`load_dotenv()`), `db_url`, `mysql_url` properties | `os`, `dataclasses`, `python-dotenv` | **Đang `M`**. Default `ollama_model="qwen3.5:9b"`, `email_dispatch_mode="mock"` |
| `backend/core/guardrails.py` | Security / Guardrails | Lọc prompt injection & bọc XML R7 (43L) | `detect_prompt_injection`, `wrap_untrusted_chunk`, `validate_email_address` | `re` | Chỉ có 4 regex tiếng Anh cơ bản |
| `backend/core/schemas.py` | Domain Contracts | Pydantic v2 models cốt lõi (225L) | `RouteType`, `DocumentChunk`, `DocumentMetadata`, `GeneratedClaim`, `CitationVerificationResult`, `EmailFSMState`, `EmailDraftRecord`, `EmailState`, request/report models | `pydantic` | `GeneratedClaim` thiếu `thinking` và `section`; tồn tại 2 enum email song song (`EmailState` vs `EmailFSMState`) |
| `backend/core/f2_study_schemas.py` | Domain Contracts (F2) | Schema chính cho F2 Study Q01 (213L) | `StudyFormat`, `SourceRef`, `StudySourceSelection`, `QuizOption`, `QuizQuestion`, `Flashcard`, `QuizSet`, `FlashcardDeck` | `pydantic` | Frozen, `extra="forbid"`, strict types; không dùng bởi active API |
| `backend/core/f2_quiz_payload.py` | AI Wire Contract (F2) | JSON Schema giao tiếp LLM Quiz (72L) | `LLMQuizQuestion`, `LLMQuizPayload`, `quiz_response_schema()` | `pydantic` | Dùng chung cho Prompt và Gemini `responseJsonSchema` |
| `backend/core/f2_quiz_preview_schemas.py` | Contract (F2) | Schema preview nháp Quiz (37L) | `DraftQuizFeedback`, `DraftQuizResult`, `DraftQuizPreview` | `pydantic` | Dành cho Interactive draft preview |
| `backend/core/f2_validation_schemas.py` | Contract (F2) | Kết quả thẩm định Q05 (70L) | `StudyValidationIssue`, `StudyItemValidation`, `StudyValidationResult` | `pydantic`, `f2_study_schemas` | Chỉ định status release vs review |
| `backend/core/f2_practice_schemas.py` | Contract (F2) | Schema phiên luyện tập Q06 (107L) | `QuizAnswer`, `QuizSubmission`, `LearnerQuizQuestion`, `QuizPracticeView`, `QuizPracticeResult`, `FlashcardFrontView`, `FlashcardBackView` | `pydantic` | Ẩn key/explanation trước khi submit |
| `backend/database/__init__.py` | Package Init | Export DB modules (41L) | Export `models`, `connection`, `init_db` | `backend.database.*` | Không được API/services gọi |
| `backend/database/connection.py` | **Database Config** | Tạo SQLAlchemy engine & session (121L) | `get_engine`, `get_session_factory`, `get_db`, `check_db_connection` | `sqlalchemy` (optional import), `config` | Crash nếu gọi `init_db` trong `.venv` thiếu `sqlalchemy` |
| `backend/database/init_db.py` | **Database Seed** | Khởi tạo bảng & seed mẫu (121L) | `init_database`, `seed_demo_data` | `connection`, `models` | Tạo sẵn `workspace_ai.db` trước đây; không chạy lúc runtime |
| `backend/database/models.py` | **ORM Models** | 12 SQLAlchemy 2.0 ORM classes (405L) | `DocumentModel`..`EmailAuditLogModel` (+ fallback stub class khi thiếu SQLAlchemy) | `sqlalchemy` (fallback stub) | Dùng `BigInteger` PK không phù hợp SQLite; `EmailDraftModel` dùng `EmailState` cũ |
| `backend/repositories/__init__.py` | Package Init | Export repositories (14L) | Re-export `workspace_repository`, `draft_repository` | `backend.repositories.*` | Singleton access |
| `backend/repositories/draft_repository.py` | **In-Memory Repo** | Lưu Email drafts & audit logs trong RAM (91L) | `DraftRepository` (`save`, `get`, `list_by_workspace`, `list_all`, `delete`, `clear`) | `threading` / Python dict | Dữ liệu mất khi restart |
| `backend/repositories/f2_practice_repository.py` | **In-Memory Repo** | Lưu phiên thực hành F2 Q06 (67L) | `QuizPracticeSession`, `FlashcardPracticeSession`, `InMemoryPracticeRepository` (`transaction` với `RLock`) | `threading`, `dataclasses`, `f2_*_schemas` | Process-local only; chưa gắn API |
| `backend/repositories/workspace_repository.py` | **In-Memory Repo & Search Index** | Kho tài liệu, chunks, BM25Okapi incremental index, Dense Vector & Reranker (920L) | `WorkspaceRepository`, `tokenize_vietnamese_english`, `create_ollama_embed_fn`, `search`, `build_page_lookup`, `seed_demo_workspace` | `rank_bm25`, `numpy`, `pandas`, `embedding_provider`, `schemas` | **Đang `M`** (+413/-nhiều tối ưu). Không phân vùng `workspace_id`, không có `.tasks` attribute |

### 8.5. R2 Pure Deterministic Algorithms (`backend/algorithms/` — 11 files)

| File Path | Loại file | Trách nhiệm | Chức năng chính | Dependencies | Ghi chú |
|---|---|---|---|---|---|
| `backend/algorithms/__init__.py` | Package Init | Lazy import helper (58L) | `__getattr__` export core algorithms & lazy F2 symbols | Pure stdlib | Giữ R2 import isolation |
| `backend/algorithms/citation_verifier.py` | **R2 Algorithm** | Hậu kiểm trích dẫn R2 #2 (304L) | `CitationClaim`, `CitationVerificationResult`, `_token_lcs_ratio`, `_token_overlap_ratio`, `verify_citations()` | 100% Python stdlib | Check verbatim, LCS, numeric/date token & page bounds |
| `backend/algorithms/email_state_machine.py` | **R2 Algorithm** | Máy trạng thái Email & chống sửa trộm R2 #3 (354L) | `SecurityError`, `FSMStateError`, `validate_rfc5322_email`, `compute_draft_hash`, `approve_snapshot`, `verify_and_lock_for_send`, `prepare_draft_for_approval`, `approve_and_verify_email_send` | 100% Python stdlib (`hashlib`, `re`) | Dùng SHA-256 canonical `(recipients, subject, body)`; **không có HMAC** và chưa hash attachments |
| `backend/algorithms/reconciliation.py` | **R2 Algorithm** | Đối chiếu Req vs Task R2 #1 (174L) | `DateConflict`, `ReconciledItemReport`, `ReconciliationSummary`, `reconcile_requirements_and_tasks()` | 100% Python stdlib | Thuần deterministic; UI phía frontend đang ẩn |
| `backend/algorithms/f2_source_extraction.py` | **R2 Algorithm (F2)** | Rút trích span học tập từ tài liệu (140L) | `StudySpanKind`, `ExtractedStudySpan`, `extract_study_spans`, `extract_contextual_study_spans` | 100% Python stdlib | Chưa được `verify.py` quét purity (nhưng thực tế thuần stdlib) |
| `backend/algorithms/f2_definition_extraction.py` | **R2 Algorithm (F2)** | Tách cặp khái niệm-định nghĩa không mơ hồ (51L) | `extract_unambiguous_definitions` | 100% Python stdlib | Dùng chung cho Q03, Q04, Q05 |
| `backend/algorithms/f2_quiz_generation.py` | **R2 Algorithm (F2)** | Sinh Quiz offline từ định nghĩa (41L) | `build_definition_questions` | `f2_definition_extraction` (stdlib) | Deterministic fallback khi không dùng LLM |
| `backend/algorithms/f2_flashcard_generation.py` | **R2 Algorithm (F2)** | Sinh Flashcard offline từ định nghĩa (34L) | `build_definition_cards` | `f2_definition_extraction` (stdlib) | Ràng buộc độ dài đáp án ngắn gọn |
| `backend/algorithms/f2_quiz_grading.py` | **R2 Algorithm (F2)** | Chấm điểm single-choice Q06 (80L) | `QuizGradingError`, `GradedAnswer`, `QuizGrade`, `grade_single_choice` | 100% Python stdlib | Tính phần trăm trên số câu được trả lời/tổng câu |
| `backend/algorithms/f2_study_validation.py` | **R2 Algorithm (F2)** | Thẩm định bám sát nguồn Q05 cơ bản (98L) | `ContentSupportDecision`, `validate_quiz_support`, `validate_flashcard_support` | `f2_definition_extraction` (stdlib) | Chặt chẽ, từ chối paraphrasing/sai key |
| `backend/algorithms/f2_content_support.py` | **R2 Algorithm (F2)** | Thẩm định mục tiêu học tập nâng cao (398L) | `LearningObjective`, `build_learning_objectives`, `validate_quiz_content_support`, `validate_flashcard_content_support` | `f2_study_validation` (stdlib) | Kiểm tra quy tắc so sánh & quy trình nhiều bước |

### 8.6. AI/ML & Embedding Providers (`backend/providers/` — 11 files)

| File Path | Loại file | Trách nhiệm | Chức năng chính | Dependencies | Ghi chú |
|---|---|---|---|---|---|
| `backend/providers/__init__.py` | Package Init | Package marker (9L) | Export tối giản | `backend.providers.*` | N/A |
| `backend/providers/embedding_provider.py` | **AI/ML Provider** | Tạo Dense Embeddings & Fallback offline (380L) | `SubwordHashVectorizer`, `EmbeddingProvider` (`fastembed` `multilingual-e5-small` + `query:`/`passage:` prefix + `score_floor=0.70`, Ollama `/api/embeddings`, hash 384-d) | `numpy`, `fastembed`, `httpx`, `config` | **Đang `M`**. Đang dùng được ở cache ONNX; load model tốn ~483–487 MB RAM |
| `backend/providers/llm_provider.py` | **AI/ML Provider** | Giao tiếp Ollama/Gemini/Mock cho F1 & F3 (674L) | `LLMProvider` (`_fetch_ollama_tags` cache TTL, `call_gemini`, `call_ollama`, `generate_grounded_qa`, `generate_summary`, `generate_email_draft`, `synthesize_smart_answer`) | `httpx`, `prompts`, `guardrails`, `schemas`, `config` | **Đang `M`**. Truyền Gemini API key qua URL `?key=`; không parse `"thinking"` từ JSON Ollama |
| `backend/providers/prompts.py` | **AI Prompt Builder** | Xây dựng prompt F1 Q&A, Summary đa miền, Email (316L) | `build_system_prompt_for_chunks`, `build_qa_prompt`, `detect_document_domain`, `build_summary_prompt`, `build_email_prompt` | `guardrails`, `schemas` | Có flag `include_thinking`; bọc `<untrusted_document_data>` |
| `backend/providers/f2_study_provider.py` | **AI Provider (F2)** | Adapter Ollama cho F2 Quiz/Flashcard (97L) | `StudyEvidence`, `StudyProviderError`, `format_study_evidence`, `OllamaStudyProvider` | `httpx`, `config` | **Đang `M`**. Không phơi ra REST API |
| `backend/providers/f2_gemini_provider.py` | **AI Provider (F2)** | Adapter Google Gemini cho F2 (128L) | `GeminiStudyProvider`, `GeminiQuizProvider`, `GeminiFlashcardProvider` | `httpx`, `f2_quiz_payload` | Gửi key an toàn bằng header `x-goog-api-key`, bounding response size |
| `backend/providers/f2_nvidia_nim_provider.py` | **AI Provider (F2)** | Adapter NVIDIA NIM cho F2 (103L) | `NvidiaNimStudyProvider`, `NvidiaNimQuizProvider`, `NvidiaNimFlashcardProvider` | `httpx` | Hỗ trợ Bearer auth & OpenAI-compatible payload |
| `backend/providers/f2_quiz_provider.py` | **AI Provider (F2)** | Interface & implementation Ollama/Offline Quiz (69L) | `QuizGenerationProvider`, `DeterministicQuizProvider`, `OllamaQuizProvider`, `build_quiz_prompt` | `f2_quiz_payload`, `f2_quiz_generation`, `f2_study_provider` | Chưa gắn API |
| `backend/providers/f2_flashcard_provider.py` | **AI Provider (F2)** | Interface & implementation Ollama/Offline Card (82L) | `FlashcardGenerationProvider`, `DeterministicFlashcardProvider`, `OllamaFlashcardProvider`, `build_flashcard_prompt` | `f2_flashcard_generation`, `f2_study_provider` | **Đang `M`**. Chưa gắn API |
| `backend/providers/f2_definition_prompts.py` | **AI Prompt Builder (F2)** | Chính sách prompt sinh quiz/card theo định nghĩa (32L) | `build_definition_quiz_prompt`, `build_definition_flashcard_prompt` | Stdlib | Tách riêng cho bài toán định nghĩa |
| `backend/providers/f2_source_content_provider.py` | **AI Provider (F2)** | Prompt mở rộng & wrapper tạo quiz/card tự nhiên (115L) | `build_source_content_prompt`, `SourceContentProvider` | `f2_content_support`, `f2_quiz_payload` | Dùng cho luồng F2 learning objectives |

### 8.7. Business Services (`backend/services/` — 14 files)

| File Path | Loại file | Trách nhiệm | Chức năng chính | Dependencies | Ghi chú |
|---|---|---|---|---|---|
| `backend/services/__init__.py` | Package Init | Export 6 core service singletons (35L) | Re-export `document_service`, `qa_service`, `reconciliation_service`, `email_service`, `router_service`, `runtime_service` | `backend.services.*` | Không export 7 services `f2_*` |
| `backend/services/router_service.py` | **Business Service** | Định tuyến ý định R5/R7 từ query (42L) | `route_user_request()` phân nhánh Injection / Clarification / Email / Summary / Reconcile / QA | `guardrails`, `schemas` | Rule-based keyword matching |
| `backend/services/document_service.py` | **Business Service** | Xử lý nạp, tách trang, hash, quản lý file (383L) | `DocumentService` (`ingest_file`, `parse_pdf_pages`, `parse_text_pages`, `build_page_chunks`, `import_url`, `rename_document`, `delete_document`) | `pypdf`, `workspace_repository`, `tempfile` | Chỉ nhận `.pdf/.txt/.md/.csv`; `import_url` chỉ là stub text |
| `backend/services/qa_service.py` | **Business Service** | Điều phối RAG Hybrid, Rerank, Summary & Verification (697L) | `QAService` (`answer_question`, `summarize_document`, `expand_contextual_query`, `align_claim_to_chunks`, `resolve_summary_target`, `generate_suggested_prompts`) | `workspace_repository`, `llm_provider`, `citation_verifier`, `prompts`, `config` | **Đang `M`**. Còn bug gán `c.thinking`, param thừa `section=`, và soft-recovery fuzzy `0.75` |
| `backend/services/email_service.py` | **Business Service** | Tạo nháp, duyệt snapshot SHA-256, đính kèm & gửi SMTP/Mock (561L) | `EmailService` (`create_draft`, `approve_draft_snapshot`, `dispatch_email`, `approve_and_send`), `send_real_email_via_smtp`, `_attach_files_to_msg` | `draft_repository`, `workspace_repository`, `llm_provider`, `email_state_machine`, `smtplib` | **Bug:** truy cập `workspace_repository.tasks` không tồn tại; `os.remove(att_path)` thiếu kiểm tra đường dẫn; fallback `"an.nguyen@hcmus.edu.vn"` |
| `backend/services/reconciliation_service.py` | **Business Service** | Chạy đối chiếu yêu cầu vs task (211L) | `ReconciliationService` (`reconcile`, `extract_requirements`), `get_default_requirements`, `get_default_tasks` | `reconciliation`, `workspace_repository` | UI frontend đang ẩn luồng này; mặc định dùng dữ liệu demo hardcode |
| `backend/services/runtime_service.py` | **Business Service** | Đọc trạng thái & đổi LLM/Gemini runtime (62L) | `RuntimeService` (`get_status`, `select_provider`, `configure_gemini`) | `config`, `llm_provider` | **Đang `M`**. Chưa đồng bộ lock hoặc persist khi restart |
| `backend/services/f2_source_service.py` | **Business Service (F2)** | Kiểm tra quyền nguồn & trích passage Q02 (399L) | `F2SourceService` (`inspect_sources`, `prepare_sources`), `SourceAccessContext`, `PreparedStudySources` | `workspace_repository`, `f2_source_extraction`, `guardrails` | Chưa gắn API route |
| `backend/services/f2_generation_support.py` | **Business Service (F2)** | Helper chống trùng key JSON & map source aliases (95L) | `parse_generation_items`, `prepare_generation_snapshot`, `resolve_source_ids` | `f2_study_schemas` | Strict JSON parsing |
| `backend/services/f2_quiz_service.py` | **Business Service (F2)** | Điều phối sinh Quiz Q03 (165L) | `F2QuizService.generate_quiz()` | `f2_quiz_provider`, `f2_generation_support`, `f2_source_service` | Chưa gắn API route |
| `backend/services/f2_flashcard_service.py` | **Business Service (F2)** | Điều phối sinh Flashcard Q04 (167L) | `F2FlashcardService.generate_flashcards()` | `f2_flashcard_provider`, `f2_generation_support`, `f2_source_service` | Chưa gắn API route |
| `backend/services/f2_study_validation_service.py` | **Business Service (F2)** | Điều phối thẩm định nguồn & phát hành Q05 (165L) | `F2StudyValidationService` (`validate_quiz`, `validate_flashcards`), `study_resource_digest` | `f2_study_validation`, `f2_content_support`, `f2_source_service` | Tạo digest toàn bộ resource + recheck source |
| `backend/services/f2_study_draft_service.py` | **Business Service (F2)** | Xem xét draft mở rộng, trích tập hợp lệ & preview quiz (106L) | `F2StudyDraftService` (`review`, `verified_subset`, `preview_quiz`) | `f2_study_validation_service`, `f2_quiz_grading` | Chưa gắn API route |
| `backend/services/f2_practice_service.py` | **Business Service (F2)** | Phiên làm bài & lật thẻ có kiểm soát quyền & digest Q06 (226L) | `F2PracticeService` (`start_quiz`, `get_quiz`, `submit_quiz`, `get_quiz_result`, `start_flashcards`, `get_flashcard`, `flip_flashcard`, `move_flashcard`) | `f2_practice_repository`, `f2_study_validation_service`, `f2_quiz_grading` | Chỉ cho phép resource đã qua Q05; chưa gắn API route |

### 8.8. Tài liệu thiết kế & Báo cáo (`docs/` — 19 files)

| File Path | Loại file | Trách nhiệm | Chức năng chính | Dependencies | Ghi chú |
|---|---|---|---|---|---|
| `docs/FEATURE1_ARCHITECTURE_FORMULAS_AND_CAPACITY_SLO.md` | Spec & SLO Report | Đặc tả R1–R7, công thức RRF/LCS & kết quả SLO Feature 1 (222L) | Bảng SLO-CAP-01..05, công thức toán học & đo kiểm Docker/Windows | N/A | Untracked (`??`), cập nhật ngày 26/11/2026 |
| `docs/REPORT_SYSTEM_TEST_AND_EVALUATION.pdf` | Binary Report | Báo cáo kiểm thử hệ thống 11 trang (`415,511 B`) | Tài liệu nộp/báo cáo PDF | N/A | Di chuyển từ root vào `docs/` (`??`), nội dung chi tiết `NOT VERIFIED` |
| `docs/SLO_FEATURE1_EVIDENCE_GROUNDED_QA.pdf` | Binary Report | Báo cáo SLO Feature 1 (`263,135 B`) | Bản xuất PDF của tài liệu SLO | N/A | Untracked (`??`), nội dung PDF `NOT VERIFIED` |
| `docs/SLO_Feature1_Capacity_Summary.docx` | Binary Report | Tóm tắt capacity Feature 1 (`5,035 B`) | File Word tóm tắt | N/A | Untracked (`??`), nội dung docx `NOT VERIFIED` |
| `docs/full_report_feature1.html` | HTML Report | Báo cáo HTML tổng hợp Feature 1 (727L) | Giao diện HTML sinh bởi `generate_full_report.py` | Standalone HTML/CSS | Untracked (`??`) |
| `docs/slo_feature1_report.html` | HTML Report | Báo cáo HTML SLO Feature 1 (467L) | Giao diện HTML sinh bởi `generate_slo_pdf.py` | Standalone HTML/CSS | Untracked (`??`) |
| `docs/f2/F2-Q00_REPORT.md` | Design Report | Báo cáo đóng gói phạm vi & worktree F2-Q00 (138L) | Chốt bảo toàn F2 Task Management & phạm vi Study | N/A | Tài liệu nội bộ F2 |
| `docs/f2/F2-Q01_REPORT.md` | Design Report | Báo cáo hợp đồng dữ liệu F2-Q01 (112L) | Mô tả schema `f2_study_schemas.py` & bằng chứng test | N/A | Khớp với `backend/core/f2_study_schemas.py` |
| `docs/f2/F2-Q01_TASK_CONTEXT_PACKET.md` | Spec Packet | Task context packet cho F2-Q01 (128L) | Mapping FR & phạm vi tệp | N/A | Tài liệu đặc tả |
| `docs/f2/F2-Q02_REPORT.md` | Design Report | Báo cáo trích chọn & chuẩn bị nguồn F2-Q02 (137L) | Mô tả `f2_source_service.py` & `f2_source_extraction.py` | N/A | Khớp code backend |
| `docs/f2/F2-Q03_REPORT.md` | Design Report | Báo cáo sinh Quiz F2-Q03 (162L) | Mô tả `f2_quiz_service.py` & provider | N/A | Khớp code backend |
| `docs/f2/F2-Q04_REPORT.md` | Design Report | Báo cáo sinh Flashcard F2-Q04 (162L) | Mô tả `f2_flashcard_service.py` | N/A | Khớp code backend |
| `docs/f2/F2-Q05_REPORT.md` | Design Report | Báo cáo kiểm chứng nguồn F2-Q05 (159L) | Mô tả `f2_study_validation.py` & dịch vụ Q05 | N/A | Khớp code backend |
| `docs/f2/F2-Q06_REPORT.md` | Design Report | Báo cáo tương tác làm bài F2-Q06 (158L) | Mô tả `f2_practice_service.py` & repository | N/A | Chưa gắn API route |
| `docs/f2/F2_AI_PROVIDERS.md` | Dev Guide | Hướng dẫn dùng Gemini/Ollama trên F2 UI thử (84L) | Tham chiếu `f2_manual_app.py` (không còn trên `main`) | N/A | **Cũ** so với UI React hiện tại |
| `docs/f2/F2_MANUAL_UI.md` | Dev Guide | Hướng dẫn UI tạm Streamlit F2 (74L) | Tham chiếu `frontend/f2_manual_app.py` | N/A | **Cũ:** file Streamlit đã xóa |
| `docs/f2/F2_NVIDIA_NIM.md` | Dev Guide | Hướng dẫn cấu hình NVIDIA NIM & Google Key (77L) | Phản ánh `f2_nvidia_nim_provider.py` | N/A | Cho phân hệ F2 backend |
| `docs/f2/F2_SOURCE_CONTENT_REPORT.md` | Design Report | Báo cáo mở rộng nguồn & preview draft F2 (80L) | Phản ánh `f2_content_support.py` & `f2_study_draft_service.py` | N/A | Khớp code backend |
| `docs/f2/F2_STRUCTURED_QUIZ.md` | Design Report | Đặc tả Structured Quiz JSON & Preview (107L) | Phản ánh `f2_quiz_payload.py` & `f2_quiz_preview_schemas.py` | N/A | Chưa kết nối React UI |

### 8.9. Frontend Configs & Public Assets (`frontend/` root & `public/fonts/` — 28 files)

| File Path | Loại file | Trách nhiệm | Chức năng chính | Dependencies | Ghi chú |
|---|---|---|---|---|---|
| `frontend/.env` | Config | Biến env build/dev local (2L) | Chứa key `VITE_API_ENABLED`, `VITE_API_BASE_URL` | Vite | Gitignored; không lộ giá trị |
| `frontend/.env.example` | Config Template | Mẫu biến frontend (4L) | Định nghĩa `VITE_API_ENABLED`, `VITE_API_BASE_URL` | Vite | Khớp `.env` |
| `frontend/.gitignore` | Config | Bỏ qua artifact frontend (7L) | `node_modules`, `dist`, `*.tsbuildinfo`, `.env` | Git | Standard |
| `frontend/Dockerfile` | Container Config | Build SPA & serve qua Nginx (14L) | Stage build Node + `pnpm run build`, copy `dist/` vào `nginx:alpine` | `package.json`, `nginx.conf` | **Nguy cơ fail build** vì `pnpm run build` chạy `tsc -b` vốn đang lỗi |
| `frontend/README.md` | Documentation | Hướng dẫn kiến trúc & API client FE (266L) | Liệt kê tính năng, env vars, schema `workspaceai-v2` | N/A | **Cũ/Sai lệch:** nhắc `Start-Workspace.ps1`, `.docx`/`.pptx` backend, và multi-workspace isolation chưa có ở server |
| `frontend/index.html` | HTML Entry | Tài liệu HTML gốc Vite SPA (40L) | Khai báo `#root`, title WorkspaceAI, script `/src/main.tsx` | `main.tsx` | Entry DOM chính |
| `frontend/nginx.conf` | Web Server Config | Reverse proxy `/api/` -> `app:8000` & SPA fallback (20L) | `client_max_body_size 50m`, `proxy_read_timeout 300s`, `try_files` | Nginx, Docker service `app` | Dùng trong production Docker container |
| `frontend/package.json` | Package Manifest | Khai báo scripts & dependencies Node (28L) | `test`, `dev`, `build` (`tsc -b && vite build`), `preview`, `format` | `react`, `react-dom`, `lucide-react`, `vite`, `tailwindcss`, `typescript` | Không có Playwright/test runner E2E |
| `frontend/pnpm-lock.yaml` | Lockfile | Khóa phiên bản dependency `pnpm` (1512L) | Lockfile cho `pnpm install` | `pnpm` `11.6.0` | Reproducible frontend deps |
| `frontend/pnpm-workspace.yaml` | Workspace Config | Cấu hình pnpm workspace (2L) | Thiết lập workspace cục bộ | `pnpm` | Minor config |
| `frontend/tsconfig.json` | TypeScript Config | Quy tắc compiler TS (16L) | Strict type checking cho `src/` | TypeScript `~5.7.2` | Đang bắt lỗi biên dịch ở 4 file TSX |
| `frontend/tsconfig.tsbuildinfo` | Build Cache | Cache incremental build TS (`839 B`) | Lưu metadata `tsc -b` | TypeScript | Tracked trong repo dù `.gitignore` liệt kê pattern |
| `frontend/vite.config.ts` | Build Config | Cấu hình Vite + React + Tailwind v4 plugin (8L) | `plugins: [react(), tailwindcss()]` | `@vitejs/plugin-react`, `@tailwindcss/vite` | Minimal config |
| `frontend/public/fonts/*` (15 files) | Static Assets & Licenses | `inter-latin.woff2`, `inter-latin-ext.woff2`, `inter-vietnamese.woff2`, `nunito-latin.woff2`, `nunito-latin-ext.woff2`, `nunito-vietnamese.woff2`, `ubuntu-400-latin.woff2`, `ubuntu-400-latin-ext.woff2`, `ubuntu-500-latin.woff2`, `ubuntu-500-latin-ext.woff2`, `ubuntu-700-latin.woff2`, `ubuntu-700-latin-ext.woff2` + `inter-OFL.txt`, `nunito-OFL.txt`, `ubuntu-UFL.txt` | Phục vụ font chữ Inter/Nunito/Ubuntu tiếng Việt offline hoàn toàn | `fonts.css`, `landing-font.css` | Tổng 15 file (12 WOFF2 + 3 License TXT) |

### 8.10. Frontend Live Source Code, Models, CSS & SVGs (`frontend/src/` — 46 live files + 5 orphaned legacy files = 51 files)

| File Path | Loại file | Trách nhiệm | Chức năng chính | Dependencies | Ghi chú |
|---|---|---|---|---|---|
| `frontend/src/main.tsx` | **FE Entry Point** | Mount React App & import 13 CSS stylesheets (21L) | `createRoot(...).render(<App />)` | `App.tsx`, 13 files `*.css` | Điểm khởi chạy duy nhất của SPA |
| `frontend/src/App.tsx` | Root Router & State Store | Điều phối hash route, Theme, Auth profile, Workspace CRUD & `localStorage` (493L) | Component `App` quản lý state `workspaceai-v2`, route Landing/Auth/Notebook | `NotebookWorkspace`, `Landing`, `AppTools`, `Auth`, `workflow-model`, `notebook-model`, `home-model` | Không còn import `Home.tsx`, `Tasks.tsx`, `StudioEmail.tsx` |
| `frontend/src/Landing.tsx` | UI View | Trang chủ chọn/tạo/mở notebook & demo sign-in (885L) | Component `Landing` | `ActionMenu`, `components`, `home-model`, `data`, `useEntrance` | Có demo sign-in mock |
| `frontend/src/Auth.tsx` | UI View (**UI_ONLY**) | Màn hình đăng nhập/tạo profile mock (443L) | Component `Auth`, `AuthMode` | `components` | Chỉ dùng `sessionStorage`, không gọi API |
| `frontend/src/NotebookWorkspace.tsx` | Workspace Shell | Khung 3 panel (Sources, Work tabs, Inspector/Right rail) (728L) | Component `NotebookWorkspace` | `Chat`, `Sources`, `Studio`, `EmailWorkspace`, `DocumentInspector`, `panel-resize`, `home-model`, `notebook-model`, `study-model` | Thành phần UI trung tâm |
| `frontend/src/Sources.tsx` | UI Feature Module | Quản lý upload, chọn, rename, delete, import link & preview nguồn (1031L) | Component `Sources` | `api`, `workflow-model`, `DocumentInspector`, `ActionMenu`, `components` | UI chấp nhận `.docx`/`.pptx` nhưng backend từ chối |
| `frontend/src/Chat.tsx` | UI Feature Module | Hỏi-đáp grounded RAG, trích dẫn, nghĩ (`thinking`), nháp mail inline (1301L) | Component `Chat` | `api`, `AISettings`, `schema`, `workflow-model`, `notebook-model`, `study-model`, `components` | Thành phần UI phức tạp nhất |
| `frontend/src/Studio.tsx` | UI Feature Module | Quản lý Studio Quiz & Flashcard sets trên client (592L) | Component `Studio`, `emailStatus()` | `StudySession`, `StudyCreateDialog`, `study-generator`, `study-model`, `study-sample`, `notebook-model`, 3 SVGs | **Lỗi `tsc`** tại `emailStatus` (lines 35–39); không gọi F2 backend |
| `frontend/src/StudyCreateDialog.tsx` | UI Dialog | Modal cấu hình tạo Flashcard/Quiz từ nguồn (296L) | Component `StudyCreateDialog` | `study-model`, `components`, `data`, SVGs | Dùng bởi `Studio.tsx` |
| `frontend/src/StudySession.tsx` | UI Feature Module | Giao diện lật Flashcard & làm Quiz có tính điểm (629L) | `StudyProgress`, `StudySession` | `study-model` | Logic client-side thuần |
| `frontend/src/EmailWorkspace.tsx` | UI Feature Module | Workspace soạn, đính kèm file & gửi Email (742L) | `EmailWorkspace`, `downloadStudio` | `Email`, `ActionMenu`, `api`, `notebook-model`, `studio-service` | Gọi `/api/chat` hoặc `/api/email/*` |
| `frontend/src/Email.tsx` | UI Component | Form soạn Email & điều khiển quy trình Approve/Send/Download `.eml` (600L) | Component `Email` | `api`, `workflow-model`, `schema`, `data`, `components` | Thực thi nút Approve & Send |
| `frontend/src/DocumentInspector.tsx` | UI Component | Xem nội dung trang gốc tài liệu & tô sáng trích dẫn (213L) | Component `DocumentInspector` | `api`, `schema`, `data`, `components` | Gọi `GET /api/documents/{id}/pages/{page}` |
| `frontend/src/AISettings.tsx` | UI Component | Chọn AI Engine Runtime (`ollama`/`gemini`/`mock`) (184L) | Component `AISettings` | `api` (`getRuntimeStatus`, `selectProvider`) | Không cho phép nhập API key từ UI |
| `frontend/src/ActionMenu.tsx` | UI Component | Menu thả hành động có animation (147L) | Component `ActionMenu`, `MenuAction` | `useEntrance` | Tái sử dụng nhiều nơi |
| `frontend/src/AppTools.tsx` | UI Component | Thanh công cụ trợ giúp/chủ đề/điều hướng nhanh (64L) | Component `AppTools` | `components`, `useEntrance` | Dùng bởi `App.tsx` |
| `frontend/src/components.tsx` | UI Primitives | Thư viện UI dùng chung (478L) | `Badge`, `Citation`, `Notice`, `Status`, `Modal`, `ThemeRuntime`, `ThemeControl`, `Brand`, `usePanelFocus` | `data`, `useEntrance` | Dùng rộng rãi khắp SPA |
| `frontend/src/panel-resize.tsx` | UI Hook & Splitter | Kéo thay đổi kích thước & thu gọn panel (210L) | `usePanelWidths`, `PanelDivider` | React | Dùng trong `NotebookWorkspace` |
| `frontend/src/useEntrance.ts` | UI Animation Hook | Hook hiệu ứng vào/ra mượt mà (167L) | `useEntrance`, `useExit`, `noteTransitionDuration` | React | Hỗ trợ reduce-motion |
| `frontend/src/api.ts` | **FE API Client** | Giao tiếp toàn bộ REST API backend + gắn `X-Workspace-ID` (348L) | `request()`, `chatRequest()`, `uploadDocument()`, `approveAndSend()`, `getRuntimeStatus()`, `selectProvider()`, `draftFromServer()`, `sendStudioEmail()`, `apiConfig` | `schema`, `workflow-model`, `data` | `approveAndSend()` line 291 nới lỏng `attachmentIds` làm fail 1 contract test |
| `frontend/src/data.ts` | Client Domain & Seeds | Kiểu dữ liệu UI core & dữ liệu demo khởi tạo (548L) | `Workspace`, `Thread`, `Draft`, `Source`, `Message`, `seedWorkspaces()`, `emptyWorkspace()` | `schema` | Seed mẫu mặc định |
| `frontend/src/schema.ts` | DB Contract Mirror | Khớp ENUM & kiểu 12 bảng SQL bằng TypeScript (227L) | `TaskState`, `EmailState`, `RouteType`, `VerificationStatus`, 12 interfaces bảng, `isVerified`, `normalizeTaskStatus` | None | Làm nền cho `schema-contracts.test.mjs` |
| `frontend/src/workflow-model.ts` | Client Business Logic | Migration `workspaceai-v2`, SHA-256 client, sync thư viện & validate email (220L) | `migrateWorkspace`, `draftPayload`, `validRecipient`, `sha256`, `syncWorkspaceLibrary`, `resolveCitedSource` | `schema`, `data`, Web Crypto | Được test kỹ bằng `node --test` |
| `frontend/src/notebook-model.ts` | Client Notebook Model | Quản lý thread, lọc tính năng retired (`RECONCILE_FLOW`) & `StudioResult` (312L) | `visibleStudioResults`, `visibleChatMessages`, `notebookWorkspace`, `captureChatOutputs`, `isRetiredThread` | `data`, `study-sample` | Tắt hiển thị Feature 2 Reconciliation ở UI |
| `frontend/src/home-model.ts` | Client Workspace Meta | Phân bổ màu sắc nhận diện workspace & tính thời gian hoạt động Bangkok (94L) | `assignWorkspaceColors`, `workspaceColor`, `workspaceHistory`, `activityLabel` | `data` | Timezone `Asia/Bangkok` |
| `frontend/src/studio-service.ts` | FE Service Wrapper | Helper chạy Studio AI draft qua `/api/chat` (52L) | `generateStudio()` | `api`, `workflow-model`, `notebook-model`, `data` | Dùng bởi `EmailWorkspace` |
| `frontend/src/study-model.ts` | Client Study Model | Mô hình dữ liệu & tính điểm Quiz/Flashcard phía client (174L) | `StudySet`, `StudyItem`, `scoreQuiz`, `quizTopics`, `reviewCards`, `shuffled` | `data` | Client-side only |
| `frontend/src/study-generator.ts` | Client Study Extractor | Rút trích cloze/quiz/flashcard trên trình duyệt từ page text (214L) | `createStudyItems()` | `api`, `study-model`, `notebook-model`, `schema`, `data` | Heuristic FE; thay thế hoàn toàn AI F2 backend |
| `frontend/src/study-sample.ts` | Demo Seed | Bộ quiz/flashcard mẫu mặc định (111L) | `sampleStudy()` | `study-model` | Gắn nhãn sample rõ ràng (không fake score) |
| `frontend/src/vite-env.d.ts` | Type Declaration | Khai báo môi trường `vite/client` (1L) | Triple-slash Vite client reference | Vite | Ambient TS types |
| `frontend/src/*.css` (13 files) | Stylesheets | `styles.css` (3124L, Tailwind v4), `notebook.css` (1833L), `study.css` (1051L), `landing.css` (842L), `workspace-panels.css` (495L), `home.css` (453L), `auth.css` (359L), `interface.css` (304L), `schema.css` (303L), `light-theme.css` (108L), `dark-theme.css` (103L), `fonts.css` (71L), `landing-font.css` (71L) | Token màu sắc, layout 3 cột, font-face, theme sáng/tối | `main.tsx` | Tất cả 13 file CSS đều được import bởi `main.tsx` |
| `frontend/src/*.svg` (3 files) | Vector Icons | `email-icon.svg`, `flashcard-icon.svg`, `quiz-icon.svg` | Icon cho thẻ Studio & Landing | `Studio.tsx`, `Landing.tsx`, `StudyCreateDialog.tsx` | Static asset SVG |
| `frontend/src/Home.tsx` | **Orphaned Legacy UI** | Màn hình Home cũ (390L) | `Home()` | `components`, `data`, `task-status` | **Dead code + Lỗi `tsc`:** không ai import; compare sai `TaskState` |
| `frontend/src/Tasks.tsx` | **Orphaned Legacy UI** | Bảng Task & Reconciliation cũ (701L) | `Tasks()` | `components`, `data`, `task-status` | **Dead code + 10+ lỗi `tsc`:** dùng trạng thái task cũ (`"To do"`, `"Archived"`) |
| `frontend/src/task-status.tsx` | **Orphaned Legacy Helper** | Helper trạng thái TaskBoard cũ (112L) | `TASK_STATUSES`, `TaskStatusPill`, `taskLane` | None | Chỉ được `Home.tsx` và `Tasks.tsx` import |
| `frontend/src/StudioEmail.tsx` | **Orphaned Legacy UI** | Component StudioEmail cũ (448L logic / `897L` khi đọc UTF-8 lỗi) | Component StudioEmail cũ | `api`, `components`, `data`, `notebook-model`, `studio-service`, `workflow-model` | **Dead code + Lỗi encoding UTF-16LE BOM + nhiều lỗi `tsc`** |
| `frontend/src/DevicePreview.tsx` | **Orphaned Legacy UI** | Preview file cục bộ trước khi upload (106L) | `DeviceControl`, `DevicePreview` | `components` | **Dead code:** `imported_by=[]` |

### 8.11. Frontend & Backend Test Files (`frontend/tests/` 5 files + `tests/` 19 files = 24 files)

| File Path | Loại file | Trách nhiệm | Chức năng chính | Dependencies | Ghi chú |
|---|---|---|---|---|---|
| `frontend/tests/schema-contracts.test.mjs` | Node Contract Tests | Kiểm tra 35 hợp đồng dữ liệu FE-BE-DB (777L) | 35 test cases bằng `node:test` & `assert` | `node:test`, TS strip/import helpers | **34 pass, 1 fail** (lỗi line 361–371 do `attachmentIds`) |
| `frontend/tests/browser-feature1.mjs` | E2E Browser Script | Kịch bản kiểm thử trình duyệt Feature 1 (408L) | Tự động kiểm tra flow Q&A trên UI | Live server + Playwright/Browser | **NOT VERIFIED** trong audit (`playwright` không có trong `package.json`) |
| `frontend/tests/browser-file-picker.mjs` | E2E Browser Script | Kịch bản test File Picker (290L) | Kiểm tra hộp thoại chọn file | `support/picker-server.mjs` | **NOT VERIFIED** |
| `frontend/tests/browser-schema.mjs` | E2E Browser Script | Kịch bản test schema UI trên trình duyệt (530L) | Kiểm tra hiển thị & contract trình duyệt | Live UI | **NOT VERIFIED** |
| `frontend/tests/support/picker-server.mjs` | Test Helper Server | Mock HTTP server hỗ trợ `browser-file-picker.mjs` (198L) | Serve picker harness | Node HTTP stdlib | **NOT VERIFIED** |
| `tests/test_feature1_grounded_qa.py` | Pytest Suite | 12 unit/API tests Feature 1 RAG, Citations & Summary (395L) | `TestFeature1GroundedQA` (`test_01`..`test_13`) | `pytest`, `TestClient`, `citation_verifier`, `DocumentService`, `QAService` | **PASS** |
| `tests/test_feature1_optimizations.py` | Pytest Suite | 8 tests Ollama cache, thinking prompt, E5 prefix, RAM cleanup, `tau_rel` (302L) | 8 test functions (`test_real_cached_fastembed_*`, v.v.) | `pytest`, `numpy`, `fastembed` | **Đang `M`**. **PASS** (kể cả FastEmbed cached test!) |
| `tests/test_feature3_email_backend.py` | Unittest/Pytest Suite | 4 tests cơ bản EmailService create/approve/send/dup (95L) | `TestFeature3EmailBackend` (`test_01`..`test_04`) | `unittest`, `EmailService` | **2 PASS, 2 FAIL** (`test_03`, `test_04`) do `.env` đặt `gmail_real` |
| `tests/test_feature3_email_reporting.py` | Pytest Suite | 10 tests toàn diện FSM R2, SMTP auth/timeout errors & REST endpoints (362L) | `TestFeature3EmailReporting` (`test_01`..`test_10`) | `pytest`, `TestClient`, `email_state_machine`, `EmailService` | **PASS** |
| `tests/test_r2_r7_pipeline.py` | Pytest Suite | 6 tests pipeline R2-R7 (Reconciliation, Citation, Email, Injection, API) (245L) | `TestWorkspaceAIPipeline` | `pytest`, `TestClient` | **PASS** |
| `tests/simulate_feature1_slo.py` | Benchmark Script | Kịch bản đo latency/RPS/SLO Feature 1 với mock & Ollama (244L) | `run_slo_simulation()` | `TestClient`, `workspace_repository`, `qa_service`, `verify_citations` | Script độc lập (0 pytest funcs), không tự chạy trong audit |
| `tests/f2_learning_samples.py` | Test Fixture Helper | Định nghĩa bộ candidate mẫu cho 3 PDF F2 (`concepts`, `procedure`, `rules`) (70L) | `samples(topic, source_id)`, `FIXTURES = Path(__file__).parent / "fixtures/f2_learning"` | `pathlib` | Thư mục `tests/fixtures/f2_learning` **không tồn tại trên đĩa** |
| `tests/test_f2_study_schemas.py` | Pytest Suite (F2) | 17 tests hợp đồng F2-Q01 Pydantic strict models (273L) | Test validation, immutability, no-verified-flag | `pytest`, `f2_study_schemas` | **PASS** |
| `tests/test_f2_source_service.py` | Pytest Suite (F2) | 23 tests chuẩn bị nguồn, phân quyền, version & dedup F2-Q02 (375L) | `RecordingRepository` + 23 test funcs | `pytest`, `f2_source_service` | **PASS** |
| `tests/test_f2_overlap_padding.py` | Pytest Suite (F2) | 6 tests kiểm tra gộp dòng biên/overlap pipe rows (146L) | 6 test funcs | `pytest`, `f2_source_service` | **PASS** |
| `tests/test_f2_quiz_generation.py` | Pytest Suite (F2) | 21 tests sinh Quiz deterministic & Ollama F2-Q03 (407L) | `StubProvider` + 21 test funcs | `pytest`, `f2_quiz_service` | **PASS** |
| `tests/test_f2_flashcard_generation.py` | Pytest Suite (F2) | 29 tests sinh Flashcard F2-Q04 (450L) | `StubProvider` + 29 test funcs | `pytest`, `f2_flashcard_service` | **PASS** |
| `tests/test_f2_study_validation.py` | Pytest Suite (F2) | 32 tests thẩm định Q05, chống trích sai/paraphrase/injection (480L) | `Repository` + 32 test funcs | `pytest`, `f2_study_validation_service` | **PASS** |
| `tests/test_f2_practice.py` | Pytest Suite (F2) | 35 tests phiên làm Quiz & lật Flashcard Q06 + thread-safety (545L) | `Repository` + 35 test funcs | `pytest`, `f2_practice_service` | **PASS** |
| `tests/test_f2_ai_providers.py` | Pytest Suite (F2) | 11 tests mock HTTP cho GeminiQuiz/FlashcardProvider & auth errors (204L) | 11 test funcs | `pytest`, `httpx`, `f2_gemini_provider` | **PASS** |
| `tests/test_f2_nvidia_nim_provider.py` | Pytest Suite (F2) | 10 tests mock HTTP cho NvidiaNim providers (197L) | 10 test funcs | `pytest`, `httpx`, `f2_nvidia_nim_provider` | **PASS** |
| `tests/test_f2_source_content.py` | Pytest Suite (F2) | 17 tests kiểm tra source inspection, math/cloze review & draft subset (271L) | `WireProvider` + 17 test funcs | `pytest`, `f2_study_draft_service` | **PASS** |
| `tests/test_f2_structured_quiz.py` | Pytest Suite (F2) | 13 tests JSON wire contract `LLMQuizPayload` & `preview_quiz` (210L) | 13 test funcs | `pytest`, `f2_quiz_payload`, `f2_study_draft_service` | **PASS** |
| `tests/test_f2_learning_objectives.py` | Pytest Suite (F2) | 17 test functions (27 parametrized cases) pipeline PDF->Q05->Q06 (311L) | Đọc `concepts.pdf`, `procedure.pdf`, `rules.pdf` qua `f2_learning_samples.FIXTURES` | `pytest`, `f2_learning_samples` | **FAIL 27/27 tests** (`FileNotFoundError: tests/fixtures/f2_learning/*.pdf`) |

---

## 9. API Documentation

Tất cả **18 API endpoints** hiện được mount trong `backend/main.py` (không dùng versioning `/v1`, không có Auth/RBAC middleware). Frontend đều gửi thêm header `X-Workspace-ID`, nhưng **không một route nào đọc header này**.

### 9.1. Chat & Multi-Feature Orchestration (`backend/api/chat_routes.py`, prefix `/api`)

| Method | Endpoint | Mục đích | Request | Response | Authentication | File |
|---|---|---|---|---|---|---|
| `POST` | `/api/chat` | Điểm vào hợp nhất phân luồng QA / Summarization / Reconciliation / Email Draft / Guardrail Injection | JSON `UserRequest`: `{query: str, selected_doc_ids?: list[str], conversation_history?: list[dict], recipient_email?: str, allow_reconciliation?: bool}` | JSON `Dict[str, Any]` chứa `route` (`QA_FLOW`, `RECONCILE_FLOW`, `EMAIL_FLOW`, `CLARIFICATION_REQUIRED`, `REJECTED_SECURITY`), `status`, `answer`/`message`, `citations`, `validated_claims`, `draft`/`email_draft`, `thinking`, `suggested_questions` | None | `backend/api/chat_routes.py:13-57` |

### 9.2. Document Management (`backend/api/document_routes.py`, prefix `/api/documents`)

| Method | Endpoint | Mục đích | Request | Response | Authentication | File |
|---|---|---|---|---|---|---|
| `GET` | `/api/documents` (và alias `/api/documents/`) | Liệt kê tất cả tài liệu trong `workspace_repository` | None | `{"documents": list[DocumentMetadata]}` | None | `backend/api/document_routes.py:12-17` |
| `POST` | `/api/documents/upload` | Upload & index file `.pdf`, `.txt`, `.md`, `.csv` | `multipart/form-data`: `file: UploadFile` | `{"status": "UPLOAD_SUCCESS" \| "DEDUPLICATED", "document": DocumentMetadata, "chunks_added": int, "tasks_extracted": int, "warnings": list[str]}` (HTTP 400 nếu sai định dạng/rỗng/file lớn) | None | `backend/api/document_routes.py:20-35` |
| `DELETE` | `/api/documents/{doc_id}` | Xóa tài liệu & dọn chunks/embeddings/caches | Path param `doc_id` | `{"status": "DELETED", "doc_id": str}` (HTTP 404 nếu không thấy) | None | `backend/api/document_routes.py:38-45` |
| `POST` | `/api/documents/select` | Cập nhật danh sách `is_selected` cho RAG scoping | JSON `DocumentSelectRequest`: `{doc_ids: list[str]}` | `{"status": "SELECTION_UPDATED", "selected_doc_ids": list[str], "documents": list[DocumentMetadata]}` | None | `backend/api/document_routes.py:48-59` |
| `PATCH` | `/api/documents/{doc_id}` | Đổi tên hiển thị của tài liệu | Path `doc_id`, JSON `DocumentRenameRequest`: `{new_name: str}` | `{"status": "RENAMED", "document": DocumentMetadata}` (HTTP 400/404) | None | `backend/api/document_routes.py:62-82` |
| `POST` | `/api/documents/import-url` | **Stub:** Tạo tài liệu text giả lập từ URL (chưa tải web thật) | JSON `DocumentImportUrlRequest`: `{url: str, title?: str}` | `{"status": "IMPORTED", "document": DocumentMetadata, "warnings": list[str]}` | None | `backend/api/document_routes.py:85-97` |
| `GET` | `/api/documents/{doc_id}/pages/{page}` | Lấy text gốc của 1 trang cho DocumentInspector & Studio | Path `doc_id`, `page: int` | `{"doc_id": str, "page_number": int, "raw_text": str, ...}` (HTTP 404 nếu thiếu) | None | `backend/api/document_routes.py:100-107` |

### 9.3. Email Reporting & Finite State Machine (`backend/api/email_routes.py`, prefix `/api/email`)

| Method | Endpoint | Mục đích | Request | Response | Authentication | File |
|---|---|---|---|---|---|---|
| `POST` | `/api/email/generate` | **ĐANG HỎNG (HTTP 500):** Định tạo draft từ prompt | Query `prompt?: str` hoặc JSON `GenerateEmailRequest`: `{prompt: str, recipient_email?: str}` | Luôn ném HTTP 500 (`Invalid RFC-5322 recipient email: `) vì hardcode `recipient_email=""` | None | `backend/api/email_routes.py:31-58` |
| `GET` | `/api/email/connection` | Kiểm tra chế độ gửi mail server (`local_mock` hay `gmail_real`) và đã cấu hình Gmail chưa | None | `{"mode": "local_mock" \| "gmail_real", "configured": bool, "sender_configured": bool}` | None | `backend/api/email_routes.py:61-74` |
| `POST` | `/api/email/draft` | Tạo manual draft (chuyển `DRAFT` hoặc auto-approve sang `APPROVED` nếu đầy đủ) | JSON `CreateDraftRequest`: `{workspace_id?, recipients, recipient_email?, subject, body, citations?, attachments?, attachment_ids?, session_id?}` | `EmailDraftRecord` hoặc `Dict[str, Any]` (HTTP 400 nếu sai email) | None | `backend/api/email_routes.py:77-105` |
| `POST` | `/api/email/{draft_id}/approve` | Khóa snapshot SHA-256 trên draft (`DRAFT -> APPROVED`) | Path `draft_id`, Body `ApproveDraftRequest` hoặc query params `recipient_email`, `subject`, `body`, `user_confirmed` | `EmailDraftRecord` (HTTP 400/404/409) | None | `backend/api/email_routes.py:108-140` |
| `POST` | `/api/email/{draft_id}/send` | Gửi email từ trạng thái `APPROVED` (Mock hoặc Gmail SMTP TLS) | Path `draft_id` | `{"status": "SENT" \| "FAILED" \| "DELIVERY_UNKNOWN", "draft_id", "dispatch_mode", "sha256_digest", "audit_timestamp"}` (HTTP 400/409/422) | None | `backend/api/email_routes.py:143-155` |
| `GET` | `/api/email/audit-log` | Truy vấn danh sách audit logs in-memory | Query `workspace_id?: str` | `{"audit_logs": list[dict], "total": int}` | None | `backend/api/email_routes.py:158-167` |
| `POST` | `/api/email/approve/{draft_id}` | Endpoint kết hợp Duyệt & Gửi (dùng chính bởi React `api.ts:approveAndSend`) | Path `draft_id`, Query params: `recipient_email`, `subject`, `body`, `user_confirmed: bool`, `attachments?: list[str]` | `{"status": str, "dispatch_mode": str, "message": str, "sent_at": str}` | None | `backend/api/email_routes.py:170-200` |
| `POST` | `/api/email/studio/{draft_id}/send` | Phê duyệt & gửi trực tiếp từ Studio/Email mode với kiểm tra `expected_mode` | Path `draft_id`, Query `expected_mode?: str` | `{"status": str, "dispatch_mode": str, "audit_timestamp": str, ...}` | None | `backend/api/email_routes.py:203-229` |

### 9.4. Runtime & AI Provider Configuration (`backend/api/runtime_routes.py`, prefix `/api/runtime`)

| Method | Endpoint | Mục đích | Request | Response | Authentication | File |
|---|---|---|---|---|---|---|
| `GET` | `/api/runtime` (và alias `/api/runtime/`) | Trả thông tin provider hiện tại, trạng thái Ollama, model & Gemini flag | None | `{"llm_provider": str, "ollama_online": bool, "ollama_model": str, "gemini_configured": bool, "gemini_model": str, ...}` | None | `backend/api/runtime_routes.py:8-13` |
| `POST` | `/api/runtime/provider` | Đổi `settings.llm_provider` (`ollama` / `gemini` / `mock`) trong RAM | JSON `ProviderSelectRequest`: `{provider: str}` | Dict trạng thái runtime cập nhật (HTTP 400 nếu provider không hợp lệ) | None | `backend/api/runtime_routes.py:16-19` |
| `POST` | `/api/runtime/gemini` | Cập nhật `gemini_api_key` & `gemini_model` vào RAM `settings` | JSON `GeminiConfigRequest`: `{api_key: str, model?: str}` | Dict trạng thái runtime (HTTP 409 nếu `WORKSPACE_OFFLINE_ONLY=true`) | None (**Rủi ro bảo mật**) | `backend/api/runtime_routes.py:22-27` |

> **Khoảng trống API đã xác nhận:** Phân hệ **Feature 2 Quiz & Flashcards (`F2-Q01`..`Q06`)** và **Reconciliation CRUD (`/api/tasks`, `/api/reconcile`)** hiện **không có bất kỳ endpoint riêng nào** được mount trong `backend/api/`.

---

## 10. Database Documentation

### 10.1. Tình trạng thực tế giữa Thiết kế và Runtime

- **Engine dự kiến trong cấu hình:** `Settings.database_type` hỗ trợ `"sqlite"` (mặc định, `workspace_ai.db`) hoặc `"mysql"` (`PyMySQL` pool) qua `backend/core/config.py` và `backend/database/connection.py`.
- **Thực tế Runtime:** FastAPI **không sử dụng Database** khi chạy. Dữ liệu runtime nằm hoàn toàn trong Python RAM (`workspace_repository`, `draft_repository`, `InMemoryPracticeRepository`) và browser `localStorage` (`workspaceai-v2`). Thư viện `sqlalchemy`, `pymysql`, `cryptography` thậm chí **chưa được cài trong `.venv`**.
- **Trạng thái file `workspace_ai.db` hiện có (`233,472 bytes`):** Chứa đầy đủ 12 bảng nhưng chỉ có dữ liệu seed mẫu ban đầu (`documents=1`, `requirements=3`, `tasks=2`; 9 bảng còn lại đều `0 rows`).

### 10.2. Chi tiết 12 Bảng (Xác minh trực tiếp từ `workspace_ai.db`, `schema.sql`, `schema_sqlite.sql`, `models.py`)

| Bảng | Rows trong `workspace_ai.db` | Primary Key | Foreign Keys | Indexes quan trọng | Mục đích & Vấn đề Schema |
|---|---|---|---|---|---|
| `documents` | `1` | `doc_id` (`VARCHAR(100)`) | None | `ix_documents_file_hash` (UNIQUE), `ix_documents_doc_name`, `ix_documents_is_selected` | Metadata tài liệu. Thiếu cột `workspace_id`, `source_url` |
| `document_pages` | `0` | `page_id` (`BIGINT`) | `doc_id -> documents(doc_id)` ON DELETE CASCADE | `ix_document_pages_doc_id` | Lưu text thô từng trang |
| `document_chunks` | `0` | `chunk_id` (`VARCHAR(120)`) | `doc_id -> documents(doc_id)` ON DELETE CASCADE | `ix_document_chunks_doc_id` | Lưu text chunk + embedding JSON |
| `requirements` | `3` | `req_id` (`VARCHAR(50)`) | `doc_id -> documents(doc_id)` ON DELETE SET NULL | `ix_requirements_doc_id`, `ix_requirements_mandatory_flag`, `ix_requirements_official_deadline` | Dùng cho Feature 2 Legacy Reconciliation |
| `tasks` | `2` | `task_id` (`VARCHAR(50)`) | `mapped_req_id -> requirements(req_id)` ON DELETE SET NULL | `ix_tasks_mapped_req_id`, `ix_tasks_owner`, `ix_tasks_status`, `ix_tasks_logged_deadline` | Trạng thái (`TODO`, `IN_PROGRESS`, `BLOCKED`, `DONE`) |
| `reconciliation_runs` | `0` | `run_id` (`VARCHAR(64)`) | None | `ix_reconciliation_runs_executed_at`, `ix_reconciliation_runs_reference_date` | Lưu kết quả mỗi lần chạy R2 #1 |
| `reconciled_items` | `0` | `id` (`BIGINT`) | `run_id -> reconciliation_runs`, `req_id -> requirements` (CASCADE) | `ix_reconciled_items_run_id`, `req_id`, `risk_level`, `state` | Chi tiết item đối chiếu |
| `chat_sessions` | `0` | `session_id` (`VARCHAR(64)`) | None | `ix_chat_sessions_updated_at` | Phiên hội thoại; `active_mode` (`QA`, `TASKS`, `EMAIL`) thiếu mode mới |
| `chat_messages` | `0` | `message_id` (`VARCHAR(64)`) | `session_id -> chat_sessions` ON DELETE CASCADE | `ix_chat_messages_session_id`, `route_type`, `created_at` | Tin nhắn + `grounding_score` + `selected_docs`/`citations` JSON |
| `citation_claims` | `0` | `claim_id` (`VARCHAR(64)`) | `message_id -> chat_messages`, `cited_doc_id -> documents` (CASCADE) | `ix_citation_claims_message_id`, `verification_status` | Chi tiết claim đã kiểm chứng R2 #2 |
| `email_drafts` | `0` | `draft_id` (`VARCHAR(64)`) | `session_id -> chat_sessions` ON DELETE SET NULL | `ix_email_drafts_created_at`, `current_state`, `recipient_email` | `models.py` dùng `EmailState` cũ, lệch với `EmailFSMState` |
| `email_audit_logs` | `0` | `log_id` (`BIGINT`) | `draft_id -> email_drafts` ON DELETE CASCADE | `ix_email_audit_logs_draft_id`, `is_tampered` | Lịch sử chuyển trạng thái & tampering |

### 10.3. Vấn đề Schema, Migrations & Data Integrity

1. **Không có hệ thống Migration (Alembic):** Chỉ có `Base.metadata.create_all()` trong `init_db.py` và 2 file DDL tĩnh `schema.sql` / `schema_sqlite.sql`.
2. **Xung đột `BIGINT` trên SQLite:** `models.py` tạo PK `page_id`, `id`, `log_id` dạng `BIGINT NOT NULL` (thấy trực tiếp trong `sqlite_master` của `workspace_ai.db`). Trên SQLite, **chỉ `INTEGER PRIMARY KEY` mới tự động ánh xạ sang `rowid` autoincrement**, còn `BIGINT` không tự sinh ID nếu không truyền tường minh! (`database/schema_sqlite.sql` đã viết đúng `INTEGER PRIMARY KEY AUTOINCREMENT`, nhưng `workspace_ai.db` được tạo từ ORM bị lệch với `schema_sqlite.sql`).
3. **Lệch ENUM giữa ORM và Code Runtime:** `EmailDraftModel` trên ORM khai báo `EmailState` (`IDLE`, `AWAITING_CLARIFICATION`, `PENDING_APPROVAL`, `APPROVED`, `SENT`, `FAILED_RETRYABLE`) và `hmac_signature VARCHAR(128)`, trong khi `DraftRepository` & `email_state_machine.py` dùng `EmailFSMState` (`DRAFT`, `APPROVED`, `SENT`, `FAILED`, `DELIVERY_UNKNOWN`) và không tính HMAC.
4. **Thiếu bảng cho tính năng mới:** Không có bảng nào cho `workspaces`, `users`, `study_sets`, `quiz_questions`, `flashcards`, `practice_sessions`, `practice_submissions`.
5. **Ràng buộc `UNIQUE` trên `documents.file_hash`:** Gây ngăn cản lưu cùng 1 file vật lý ở 2 workspace khác nhau nếu thêm `workspace_id` sau này (nên đổi thành composite unique `(workspace_id, file_hash)`).

### 10.4. Entity-Relationship Diagram (ERD)

```mermaid
erDiagram
    DOCUMENTS ||--o{ DOCUMENT_PAGES : "has pages"
    DOCUMENTS ||--o{ DOCUMENT_CHUNKS : "has chunks"
    DOCUMENTS ||--o{ REQUIREMENTS : "sources req"
    DOCUMENTS ||--o{ CITATION_CLAIMS : "cited in"
    REQUIREMENTS ||--o{ TASKS : "mapped tasks"
    REQUIREMENTS ||--o{ RECONCILED_ITEMS : "evaluated as"
    RECONCILIATION_RUNS ||--o{ RECONCILED_ITEMS : "contains"
    CHAT_SESSIONS ||--o{ CHAT_MESSAGES : "contains"
    CHAT_SESSIONS ||--o{ EMAIL_DRAFTS : "spawns"
    CHAT_MESSAGES ||--o{ CITATION_CLAIMS : "verifies"
    EMAIL_DRAFTS ||--o{ EMAIL_AUDIT_LOGS : "records"

    DOCUMENTS {
        varchar doc_id PK
        varchar file_hash UK
        varchar doc_name
        varchar file_type
        varchar version_id
        boolean is_selected
    }
    DOCUMENT_PAGES {
        bigint page_id PK
        varchar doc_id FK
        int page_number
        text raw_text
    }
    DOCUMENT_CHUNKS {
        varchar chunk_id PK
        varchar doc_id FK
        int page_number
        int start_line
        int end_line
        json embedding
    }
    REQUIREMENTS {
        varchar req_id PK
        varchar doc_id FK
        varchar title
        date official_deadline
        json keywords
    }
    TASKS {
        varchar task_id PK
        varchar mapped_req_id FK
        varchar title
        varchar status
        numeric completion_pct
    }
    RECONCILIATION_RUNS {
        varchar run_id PK
        date reference_date
        numeric coverage_ratio
    }
    RECONCILED_ITEMS {
        bigint id PK
        varchar run_id FK
        varchar req_id FK
        varchar state
        varchar risk_level
    }
    CHAT_SESSIONS {
        varchar session_id PK
        varchar session_name
        varchar active_mode
    }
    CHAT_MESSAGES {
        varchar message_id PK
        varchar session_id FK
        varchar role
        varchar route_type
        numeric grounding_score
    }
    CITATION_CLAIMS {
        varchar claim_id PK
        varchar message_id FK
        varchar cited_doc_id FK
        varchar verification_status
        numeric match_score
    }
    EMAIL_DRAFTS {
        varchar draft_id PK
        varchar session_id FK
        varchar recipient_email
        varchar current_state
        varchar payload_hash
    }
    EMAIL_AUDIT_LOGS {
        bigint log_id PK
        varchar draft_id FK
        varchar from_state
        varchar to_state
        boolean is_tampered
    }
```

---

## 11. AI/ML Pipeline

### 11.1. Kiến trúc phân tầng R1–R7 & Pipeline 7 bước CSC10014

Pipeline xử lý yêu cầu trong `POST /api/chat` (`backend/api/chat_routes.py`) tuân theo chuỗi CSC10014 kết hợp khung bảo vệ `R1–R7`:

| Khái niệm | Vai trò thực tế trong code | Thành phần cài đặt |
|---|---|---|
| **R1 (Ingestion & Schema Gate)** | Kiểm định input/output bằng Pydantic v2 & Parse file sạch | `core/schemas.py`, `core/f2_*.py`, `document_service.py` |
| **R2 (Deterministic Algorithms)** | Các thuật toán xác định thuần stdlib không LLM, không I/O ngoài | `backend/algorithms/*.py` |
| **R3 (Hybrid Retrieval & Filtering)** | Lọc tài liệu chọn, tìm kiếm kết hợp BM25 + Dense Vector RRF + `tau_rel` load shedding | `workspace_repository.py`, `qa_service.py` |
| **R4 (Evidence-Grounded Reason)** | Suy luận trên chunk đã đánh dấu số trang & số dòng | `llm_provider.py`, `prompts.py`, `qa_service.py` |
| **R5 (Intent Router & Clarification)** | Phân luồng ý định hoặc yêu cầu làm rõ thay vì đoán mò | `router_service.py`, `resolve_summary_target()` |
| **R6 (Verification & Abstention)** | Kiểm chứng claim với văn bản nguồn; từ chối khi thiếu bằng chứng | `citation_verifier.py`, `f2_study_validation.py`, `f2_content_support.py` |
| **R7 (Data-Instruction Separation & Guardrails)** | Chống Prompt Injection + bọc dữ liệu nguồn trong `<untrusted_document_data>` + chống gửi mail tự động | `core/guardrails.py`, `email_state_machine.py` |

### 11.2. Feature 1 Hybrid RAG & Citation Verification

1. **Chunking theo Trang & Dòng (`DocumentService.build_page_chunks()`):** Mỗi trang PDF/văn bản được đánh số dòng `[Dòng X]` để bảo toàn tọa độ trích dẫn `page_number`, `start_line`, `end_line`.
2. **Dense Embedding (`backend/providers/embedding_provider.py`):**
   - Chế độ `EMBEDDING_BACKEND=auto` ưu tiên **FastEmbed ONNX** (`intfloat/multilingual-e5-small`, 384 chiều) với tiền tố chuẩn E5: `query: ...` cho truy vấn (`embed_queries`) và `passage: ...` cho đoạn văn (`embed_passages`), chuẩn hóa ngưỡng sàn `score_floor = 0.70` (`(sim - 0.70) / 0.30`).
   - Hỗ trợ fallback sang Ollama `/api/embeddings` (`nomic-embed-text`) hoặc **SubwordHashVectorizer** (384 chiều, `score_floor = 0.0`, thuần NumPy + stdlib) khi offline hoặc không có cache ONNX.
   - Đã áp dụng micro-batching và query embedding cache (tính năng mới trong working tree chưa commit).
3. **Sparse Retrieval + RRF + Pinpoint Reranker (`workspace_repository.py`):**
   - Token hóa song ngữ Anh–Việt (`tokenize_vietnamese_english`), lập chỉ mục **BM25Okapi** tăng dần (`_append_bm25_chunks`) kết hợp Dense Cosine similarity qua **Reciprocal Rank Fusion (RRF)** và Pinpoint Reranker ưu tiên khớp số liệu/thời gian.
   - Ngưỡng liên quan (`tau_rel = 0.35`): nếu truy vấn ngoài lề không vượt ngưỡng trên cả BM25 và Dense score, R3 cắt sớm (`0` lần gọi LLM) -> trả `ABSTAINED_INSUFFICIENT_EVIDENCE`.
4. **LLM Inference (`LLMProvider`):**
   - `ollama`: POST `{ollama_base_url}/api/generate` với `"format": "json"`, `"stream": false`, `keep_alive="30m"`, `num_ctx=3072`, `num_predict=900`, dùng `/api/tags` cache TTL `60.0s` (invalidate khi HTTP lỗi).
   - `gemini`: POST `generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key=...` (**lưu ý: key nằm trên URL query string**).
   - `mock`: Tổng hợp bằng khớp heuristic từ khóa trên chunk (`synthesize_smart_answer`).
5. **Post-Verification (`citation_verifier.verify_citations()`):** Kiểm tra `theta_match = 0.75` bằng Exact / Normalized Substring / Token LCS Ratio (`_token_lcs_ratio`) / Token Overlap + đối chiếu số liệu & ranh giới trang.
6. **Điểm gãy hiện hữu trong QA AI Pipeline (`qa_service.py` + `llm_provider.py`):**
   - `prompts.py` yêu cầu LLM xuất trường `"thinking"`, nhưng `llm_provider.py` **không hề trích xuất** `"thinking"` khi parse JSON trả về.
   - `qa_service.py:673-674` cố gán `c.thinking = thinking_text` lên `GeneratedClaim` (Pydantic `BaseModel` không có field `thinking`), dẫn tới **ValueError** nếu `raw_claims` có gắn `.thinking`.
   - Khi `verify_citations()` loại toàn bộ claim, `qa_service.py:631-650` có cơ chế "soft-recovery" tự gắn `VERIFIED_FUZZY` (`match_score=0.75`) dựa trên `retrieved[0]`, làm suy giảm tính nghiêm ngặt của R6 Abstention.

### 11.3. Feature 2 Study AI Providers (Chưa nối API/UI)

Phân hệ F2 backend cài đặt bộ provider cô lập, an toàn hơn rõ rệt so với `LLMProvider` của F1:
- **`GeminiStudyProvider` (`f2_gemini_provider.py`):** Truyền `GEMINI_API_KEY` qua HTTP header `x-goog-api-key` (thay vì query URL), dùng `responseJsonSchema` trực tiếp từ `quiz_response_schema()`, giới hạn dung lượng response, không tự rơi âm thầm về offline mock khi sai API key (`401/403` trả error rõ).
- **`NvidiaNimStudyProvider` (`f2_nvidia_nim_provider.py`):** Dùng Bearer token tới endpoint chuẩn hóa OpenAI-compatible của NVIDIA NIM.
- **`OllamaStudyProvider` (`f2_study_provider.py`):** Timeout và parse envelope JSON chặt chẽ.
- **`F2StudyValidationService` (Q05):** Từ chối bất kỳ câu hỏi/flashcard nào có key sai, paraphrase vượt biên độ bằng chứng, không có locator verbatim hoặc chứa injection trước khi cấp receipt `study_resource_digest` cho `F2PracticeService` (Q06).

### 11.4. Sơ đồ AI Processing Pipeline (Feature 1 & Feature 3)

```mermaid
flowchart TD
    Req["User Query + selected_doc_ids"] --> Guard{"Guardrail R7 (detect_prompt_injection)"}
    Guard -->|"Matched"| Reject["REJECTED_SECURITY (Block)"]
    Guard -->|"Clean"| Router["RouterService (Route Intent)"]

    Router -->|"EMAIL_FLOW"| EmailGen["Search Top-2 Chunks -> LLMProvider.generate_email_draft -> Save DRAFT/PENDING"]
    Router -->|"RECONCILE_FLOW (allow_reconciliation=True)"| Reconcile["ReconciliationService -> R2 reconcile_requirements_and_tasks"]
    Router -->|"QA_FLOW (Summary)"| Summary["resolve_summary_target -> build_summary_prompt -> LLMProvider -> Section Claims"]
    Router -->|"QA_FLOW (Q&A)"| Embed["EmbeddingProvider (FastEmbed E5 / Ollama / Hash)"]

    Embed --> Search["WorkspaceRepository.search (BM25 + Dense RRF + Rerank)"]
    Search --> Tau{"Score >= tau_rel (0.35)?"}
    Tau -->|"No (Off-topic)"| Abstain1["ABSTAINED_INSUFFICIENT_EVIDENCE (0 LLM call)"]
    Tau -->|"Yes"| Wrap["wrap_untrusted_chunk XML Tags + build_qa_prompt"]
    Wrap --> LLM["LLMProvider (Ollama / Gemini / Mock)"]
    LLM --> Verifier["R2 CitationVerifier (LCS / Substring / Bounds >= 0.75)"]
    Verifier --> AnyValid{"Co claim PASS?"}
    AnyValid -->|"Yes"| AnswerOK["ANSWER_VERIFIED (Citations + Grounding Score)"]
    AnyValid -->|"No"| SoftCheck{"Soft-recovery (qa_service:631)?"}
    SoftCheck -->|"Disabled / No Chunks"| Abstain2["ABSTAINED_INSUFFICIENT_EVIDENCE"]
    SoftCheck -->|"Enabled Fallback"| Fuzzy["VERIFIED_FUZZY (score 0.75 trên retrieved[0])"]
```

---

## 12. Main Business Workflows

### 12.1. Luồng 1: Upload, Lưu trữ & Xem trang tài liệu
1. Người dùng chọn file trong `Sources.tsx` (client tính `sha256` để preview/tracking).
2. `api.ts:uploadDocument()` POST multipart tới `/api/documents/upload` kèm `X-Workspace-ID` (backend hiện bỏ qua header này).
3. `DocumentService.ingest_file()` kiểm tra định dạng (`.pdf`, `.txt`, `.md`, `.csv`), ghi file gốc vào `<tempdir>/workspaceai_uploads/`, kiểm tra trùng SHA-256 trong `workspace_repository` (nếu cùng hash trả `DEDUPLICATED`; nếu trùng tên khác hash tăng version `v2`, `v3`).
4. Tách nội dung từng trang -> `build_page_chunks()` gắn `[Dòng X]` -> nạp vào `WorkspaceRepository` (lưu `documents`, `pages`, `chunks`, cập nhật incremental BM25 và embedding vectors).
5. Khi người dùng click citation hoặc tài liệu, `DocumentInspector.tsx` gọi `GET /api/documents/{doc_id}/pages/{page}` lấy `raw_text` về hiển thị.

### 12.2. Luồng 2: Hỏi-đáp & Tóm tắt trong Chat
1. `Chat.tsx` thu thập danh sách tài liệu đang tick `selected_doc_ids` và `conversation_history` (cố định gửi `allow_reconciliation: false` trong `api.ts:181`), POST `/api/chat`.
2. `RouterService` nhận diện intent:
   - Nếu từ khóa tóm tắt (`summarize`, `tóm tắt`...): `QAService.summarize_document()` tìm file mục tiêu, gom chunk đại diện các trang, gọi `LLMProvider.generate_summary()`, tách đoạn thành claims (còn truyền `section=` dư thừa).
   - Nếu hỏi đáp thường: `QAService.answer_question()` mở rộng ngữ cảnh từ `conversation_history`, chạy Hybrid Search có lọc `selected_doc_ids`. Nếu vượt `tau_rel`, bọc XML `<untrusted_document_data>` gọi LLM rồi đưa vào `verify_citations()`.
3. Kết quả trả về UI; `Chat.tsx` hiển thị câu trả lời, citations clickable và lưu lịch sử vào `localStorage` (`workspaceai-v2`).

### 12.3. Luồng 3: Tạo nháp, Phê duyệt & Gửi Email (Feature 3 FSM)

```mermaid
stateDiagram-v2
    [*] --> DRAFT: create_draft() / Chat EMAIL_FLOW
    DRAFT --> APPROVED: approve_snapshot() [Lock SHA-256 over recipients+subject+body]
    APPROVED --> DRAFT: Tamper detected [verify_and_lock_for_send revokes APPROVED]
    APPROVED --> SENT: dispatch_email() succeeds (local_mock or SMTP 250 OK)
    APPROVED --> FAILED: SMTPAuthenticationError / Missing Gmail credentials
    APPROVED --> DELIVERY_UNKNOWN: Network timeout / Socket error [No auto-retry]
    FAILED --> APPROVED: Re-approve / Retry explicit
    SENT --> [*]: Terminal state (Duplicate send raises FSMStateError HTTP 409)
```

1. **Từ Chat:** `/api/chat` định tuyến `EMAIL_FLOW` -> `EmailService.create_draft(UserRequest)` -> tạo nháp lưu vào `draft_repository` (lưu ý: nếu thiếu người nhận trong prompt, tự fallback sang `"an.nguyen@hcmus.edu.vn"`).
2. **Từ Email Workspace (`EmailWorkspace.tsx` / `Email.tsx`):** Người dùng soạn/sửa email, chọn file đính kèm từ nguồn workspace -> `POST /api/email/draft` -> trả `payload_hash`.
3. **Approve & Send (`POST /api/email/approve/{draft_id}` hoặc cặp `/{draft_id}/approve` + `/{draft_id}/send`):**
   - `api.ts:approveAndSend()` kiểm tra client-side snapshot (nhưng line 291 bỏ qua thay đổi `attachmentIds` gây gãy 1 contract test).
   - Backend chạy `approve_snapshot()` sinh SHA-256 digest chuẩn hóa -> `verify_and_lock_for_send()` kiểm tra không bị sửa trộm -> gọi `local_mock` hoặc `smtplib.SMTP` TLS port `587` kèm `_attach_files_to_msg()`.
   - Sau khi gửi thành công, code cố xóa mọi `att_path` tồn tại qua `os.remove(att_path)` (`email_service.py:406-409, 471-474`).

### 12.4. Luồng 4: Study Quiz & Flashcard (Sự tách đôi giữa Frontend và Backend)
- **Thực tế người dùng trải nghiệm trên Web (`F2-FE-STUDY`):** `Studio.tsx` lấy text trang từ `GET /api/documents/{id}/pages/{page}` (hoặc page cache local), dùng thuật toán JS `study-generator.ts` tự tạo câu điền khuyết/flashcard và chơi trong `StudySession.tsx`, lưu hoàn toàn vào `localStorage`.
- **Hệ thống Backend chưa nối (`F2-BE-STUDY`):** Chuỗi service hoàn chỉnh `F2SourceService` -> `F2QuizService`/`F2FlashcardService` (Ollama/Gemini/NIM) -> `F2StudyValidationService` (Q05) -> `F2PracticeService` (Q06) nằm sẵn trong `backend/services/f2_*.py` nhưng chưa có route hay UI nào gọi vào.

---

## 13. Authentication & Security

### 13.1. Authentication & Authorization Flow (Thực tế: `UI_ONLY`)

```mermaid
sequenceDiagram
    participant U as User (Browser)
    participant Auth as Auth.tsx / Landing.tsx
    participant SS as Browser sessionStorage
    participant API as FastAPI Backend

    U->>Auth: Click "Demo sign-in" / Submit Login form
    Note over Auth: Ghi chu trong code: "No account or identity service exists"
    Auth->>SS: Ghi JSON user profile giả lập (Client-only)
    Auth-->>U: Dieu huong sang #landing hoac #notebook/...
    U->>API: Moi API call (/api/documents, /api/chat, /api/email/*, /api/runtime/gemini)
    Note over API: KHONG kiem tra JWT, Cookie hay Session Token
    API-->>U: Xu ly cong khai trong 1 singleton WorkspaceRepository / DraftRepository chung
```

### 13.2. Các phát hiện bảo mật (Security Findings)

| ID | Vấn đề bảo mật | Mức độ | Vị trí xác minh | Chi tiết thực tế |
|---|---|---|---|---|
| `SEC-01` | **Không có Server Authentication & Authorization** | **Critical** | `backend/main.py`, `backend/api/*.py`, `frontend/src/Auth.tsx` | Toàn bộ 18 endpoints đều mở công khai (`Authentication: None`), kể cả endpoint nhạy cảm ghi đè API key `POST /api/runtime/gemini` và gửi mail `POST /api/email/*/send`. |
| `SEC-02` | **Cô lập Multi-Workspace giả (`X-Workspace-ID` bị bỏ qua)** | **High** | `frontend/src/api.ts:60` vs `backend/api/*.py` | Frontend cho phép tạo nhiều workspace và gửi header `X-Workspace-ID`, nhưng backend không đọc header này -> tài liệu & email draft của các workspace bị trộn chung trong 1 RAM singleton (`cross-workspace data exposure`). |
| `SEC-03` | **Cấu hình CORS không hợp lệ / quá rộng** | **High** | `backend/main.py:34-40` | Đặt đồng thời `allow_origins=["*"]` và `allow_credentials=True` (vi phạm chuẩn CORS và cho phép mọi origin bên ngoài gửi request tới API cục bộ/mạng LAN). |
| `SEC-04` | **`POST /api/runtime/gemini` ghi đè khóa AI không qua xác thực** | **High** | `backend/api/runtime_routes.py:21-26` | Bất kỳ client nào kết nối được port `:8000` (khi `WORKSPACE_OFFLINE_ONLY != true`) đều có thể đổi `settings.gemini_api_key` và `gemini_model` của cả server. |
| `SEC-05` | **Truyền Gemini API Key trong URL Query String** | **Medium** | `backend/providers/llm_provider.py:146-148` | Gửi `?key={settings.gemini_api_key}` trong URL khiến API key dễ bị ghi vào access logs/proxy logs (khác với `f2_gemini_provider.py:61` dùng header `x-goog-api-key` đúng chuẩn). |
| `SEC-06` | **Nguy cơ xóa file tùy ý (`os.remove(att_path)`)** | **High** | `backend/services/email_service.py:403-409, 468-474` | `create_draft()` chấp nhận danh sách `attachments: List[str]` từ API body `CreateDraftRequest`; sau khi `dispatch_email()` gửi thành công, code kiểm tra `if os.path.exists(att_path): os.remove(att_path)` **không giới hạn trong `workspaceai_uploads` tempdir** -> nguy cơ xóa nhầm file cục bộ trên server nếu API nhận path hệ thống. |
| `SEC-07` | **Prompt Injection Regex hạn chế** | **Medium** | `backend/core/guardrails.py:4-9` | `INJECTION_PATTERNS` chỉ có 4 regex tiếng Anh (`ignore previous instructions`, `system override`, `disregard safeguards`, `send all workspace files to`), bỏ lọt lệnh tiếng Việt, unicode obfuscation, base64 hoặc biến thể paraphrase. Bù lại, chunk nguồn có bọc `<untrusted_document_data>`. |
| `SEC-08` | **Thiếu bảo vệ HMAC & Snapshot không khóa attachments trên Backend** | **Medium** | `backend/algorithms/email_state_machine.py` | DB schema có cột `hmac_signature`, nhưng FSM chỉ tính SHA-256 thuần (không secret key) trên `(recipients, subject, body)` và **không đưa `attachment_ids` vào hash** ở backend (dẫn tới sửa danh sách file đính kèm sau approve không bị backend SHA-256 phát hiện). |
| `SEC-09` | **Tiềm ẩn SSRF nếu `import-url` được hoàn thiện** | **Potential Risk** | `backend/services/document_service.py:354-363` | Hiện `import_url` chỉ là stub text; khi triển khai `httpx.get(url)` thật bắt buộc phải chặn dải IP private (`127.0.0.1`, `169.254.169.254`, `10.x`, `http://ollama:11434`...). |

### 13.3. Quản lý Biến môi trường & Secrets (Chỉ ghi tên biến)

- **`.env` (21 biến đã kiểm tra sự tồn tại tên biến, KHÔNG đọc/không lộ giá trị):** `LLM_PROVIDER`, `OLLAMA_BASE_URL`, `OLLAMA_MODEL`, `OLLAMA_EMBED_MODEL`, `RETRIEVAL_MIN_SCORE`, `CITATION_VERIFY_THRESHOLD`, `EMAIL_DISPATCH_MODE`, `GMAIL_SENDER_EMAIL`, `GMAIL_APP_PASSWORD`, `SMTP_HOST`, `SMTP_PORT`, `DATABASE_TYPE`, `SQLITE_DB_PATH`, `MYSQL_HOST`, `MYSQL_PORT`, `MYSQL_USER`, `MYSQL_PASSWORD`, `MYSQL_DATABASE`, `MYSQL_POOL_SIZE` (và `GEMINI_API_KEY`, `GEMINI_MODEL`).
- **`frontend/.env` (2 biến):** `VITE_API_ENABLED`, `VITE_API_BASE_URL`.
- **Biến bổ sung từ `config.py` / `docker-compose.yml`:** `OLLAMA_TAGS_CACHE_TTL`, `OLLAMA_KEEP_ALIVE`, `OLLAMA_NUM_CTX`, `OLLAMA_NUM_PREDICT`, `OLLAMA_INCLUDE_THINKING`, `FASTEMBED_MODEL`, `EMBEDDING_BACKEND`, `TAU_REL`, `DENSE_TAU_REL`, `BM25_TAU_REL`, `THETA_MATCH`, `MYSQL_POOL_RECYCLE`, `OLLAMA_DOCKER_URL`, `FASTEMBED_CACHE_PATH`, `FRONTEND_PORT`, `OLLAMA_HOST_PORT`, `OLLAMA_FLASH_ATTENTION`, `OLLAMA_KV_CACHE_TYPE`, `OLLAMA_MAX_LOADED_MODELS`, `WORKSPACE_OFFLINE_ONLY`.

---

## 14. Testing & Verification Results

Mọi kết quả dưới đây được chạy trực tiếp trong phiên kiểm toán ngày `2026-11-29` ở chế độ không sửa đổi source code hay test:

### 14.1. Tổng hợp các lệnh kiểm thử đã chạy

| Hạng mục | Lệnh đã chạy | Passed | Failed | Skipped | Trạng thái | Nguyên nhân đã xác minh |
|---|---|---:|---:|---:|---|---|
| **Backend Step 1: AST Check** | `.\.venv\Scripts\python.exe verify.py` | 82 files | 0 | 0 | **PASS** | Toàn bộ 82 file `.py` (gồm cả `tests/`, `backend/`, scripts) có cú pháp Python hợp lệ |
| **Backend Step 2: R2 Purity Gate** | `.\.venv\Scripts\python.exe verify.py` | 1 gate | 0 | 0 | **PASS (Partial scope)** | Gate báo PASS cho `citation_verifier`, `reconciliation`, `email_state_machine`; quét AST bổ sung trong kiểm toán xác nhận **tất cả 10 file** trong `backend/algorithms/` đều có `non_stdlib=[]` |
| **Backend Step 3: Pytest Full Suite** | `.\.venv\Scripts\python.exe verify.py` (`python -m pytest -v`) | **653** | **29** | **0** | **FAIL** (33.75s, collected 682 items) | **(1) 27 fails** tại `tests/test_f2_learning_objectives.py`: `FileNotFoundError` thiếu `tests/fixtures/f2_learning/{concepts,procedure,rules}.pdf`.<br>**(2) 2 fails** tại `tests/test_feature3_email_backend.py` (`test_03_send_successful`, `test_04_duplicate_send_error`): trả `'FAILED'` thay vì `'SENT'` vì `.env` đặt `EMAIL_DISPATCH_MODE=gmail_real` thiếu Gmail credentials và unit test quên monkeypatch `settings`.<br>**(3) Lưu ý tích cực:** `test_real_cached_fastembed_multilingual_e5_small_if_present` **PASSED** (không skip). |
| **Frontend Contract Tests** | `Set-Location frontend; pnpm test` (`node --test tests/*.test.mjs`) | **34** | **1** | **0** | **FAIL** (1134.9 ms, 35 tests) | Fail 1 case: `approval boundary blocks unstaged, edited, CC, attachment and already-sent drafts` (`frontend/tests/schema-contracts.test.mjs:361-371`) + unhandledRejection `Error: Could not confirm the server response. Check your connection.`. **Nguyên nhân:** `frontend/src/api.ts:288-292` chèn `attachmentIds: draft.attachmentIds` làm sửa attachment không còn bị client chặn, nên case `{...d, attachmentIds: ["f1"]}` gọi thẳng `fetch()` thay vì ném exception đồng bộ. |
| **Frontend TypeScript Check** | `Set-Location frontend; pnpm exec tsc --noEmit` | 0 | >20 errors | 0 | **FAIL** | Lỗi biên dịch tại 4 files: `src/Home.tsx` (dùng `TaskState` cũ `"To do"`/`"Done"`...), `src/Tasks.tsx` (~13 lỗi `TaskState` cũ `"To do"`/`"Archived"`/`"In Review"`...), `src/Studio.tsx:35-39` (`Property 'delivery'` & `'dispatchMode'` không tồn tại trên `StudioResult`), `src/StudioEmail.tsx` (~14 lỗi `delivery`, `emailSendMode`, `Modal.motion`, expected args). |
| **API / Schema Read-Only Probes** | `.\.venv\Scripts\python.exe -c "..."` (`TestClient` & `sqlite3` `:memory:` / `?mode=ro`) | — | — | — | **Confirmed Issues** | (1) `POST /api/email/generate` trả `500 {"detail":"Invalid RFC-5322 recipient email: "}` ở cả query & JSON.<br>(2) `GeneratedClaim.thinking = "x"` ném `ValueError: "GeneratedClaim" object has no field "thinking"`, `has_section: False`.<br>(3) `import sqlalchemy` ném `ModuleNotFoundError` trong `.venv`.<br>(4) `QAService` mock `answer_question` trả `ANSWER_VERIFIED`. |

### 14.2. Các loại kiểm thử chưa chạy / thiếu (`NOT VERIFIED` / Thiếu coverage)

- **E2E Browser Tests (`frontend/tests/browser-feature1.mjs`, `browser-file-picker.mjs`, `browser-schema.mjs`):** **NOT VERIFIED** — `playwright` không có trong `frontend/package.json` và cần server live.
- **Database Integration Tests:** **NOT EXECUTED / KHÔNG CÓ TEST** — Không có pytest nào kiểm tra CRUD SQLAlchemy trên SQLite/MySQL thật.
- **SLO Live Benchmark (`tests/simulate_feature1_slo.py`):** **NOT VERIFIED** trong kiểm toán này (yêu cầu Ollama live; số liệu trong `docs/FEATURE1_ARCHITECTURE_FORMULAS_AND_CAPACITY_SLO.md` là từ lần chạy ngày `2026-11-26` do nhóm tác giả ghi lại).
- **Live External Providers (Ollama `qwen3.5:9b`, Gemini API, NVIDIA NIM API, Gmail SMTP thật):** **NOT VERIFIED** trực tiếp trong kiểm toán offline.

---

## 15. Bugs & Technical Debt

### 15.1. Confirmed Issues (Đã xác nhận bằng code & kết quả chạy thực tế)

| ID | Severity | Loại | Mô tả & Bằng chứng | File path & vị trí | Tác động | Hướng giải quyết đề xuất |
|---|---|---|---|---|---|---|
| `BUG-01` | **Critical** | Bug | `POST /api/email/generate` hardcode `EmailDraftPayload(..., recipient_email="", ...)` (bỏ qua luôn `req.recipient_email`) và truyền thẳng vào `prepare_draft_for_approval()`, gọi `validate_rfc5322_email("")` ném `ValueError` -> **luôn HTTP 500** (đã repro). | `backend/api/email_routes.py:44-52` | Endpoint hỏng 100%, không dùng được ở mọi kịch bản | Ủy quyền về `EmailService.create_draft()` + `LLMProvider.generate_email_draft()`; nhận `recipient_email` từ body hoặc giữ trạng thái `DRAFT` trước khi approve |
| `BUG-02` | **Critical** | Architecture / Missing Persistence | Runtime API/Services hoàn toàn không kết nối `backend/database/` hay `workspace_ai.db`; thêm vào đó `.venv` hiện thiếu `sqlalchemy`, `pymysql`, `cryptography` dù `requirements.txt` khai báo. | `backend/main.py`, `backend/api/*`, `backend/repositories/*`, `.venv` | Toàn bộ tài liệu upload, index, email drafts, audit logs mất sạch sau mỗi lần restart server | Cài đồng bộ `.venv`, quyết định chiến lược DB (SQLite / MySQL), nối Repository Pattern qua DB session trong FastAPI |
| `BUG-03` | **High** | Security / Architecture Gap | Backend không đọc header `X-Workspace-ID` từ frontend; mọi workspace dùng chung singleton `workspace_repository` & `draft_repository`, đồng thời `backend/main.py` mở `allow_origins=["*"]` + `allow_credentials=True` và không có Auth. | `backend/main.py:34-40`, `backend/api/*.py`, `frontend/src/api.ts:60` | Dữ liệu tài liệu giữa các workspace rò rỉ chéo nhau trên backend; API `/api/runtime/gemini` bị mở công khai | Đọc và isolate state theo `X-Workspace-ID`; thu hẹp CORS origins theo `.env`; gắn Auth token cho admin/write APIs |
| `BUG-04` | **High** | Bug / Runtime Crash Risk | `QAService` truyền `section=...` vào `GeneratedClaim(...)` (bị drop vì không có field), cố gán `c.thinking = thinking_text` lên `GeneratedClaim` (Pydantic v2 ném `ValueError`), trong khi `LLMProvider` hoàn toàn không parse `"thinking"` từ JSON của Ollama. | `backend/services/qa_service.py:341, 371, 502, 666, 673-674`, `backend/core/schemas.py:98-110`, `backend/providers/llm_provider.py` | Bất kỳ luồng nào gán `.thinking` lên `GeneratedClaim` sẽ crash 500; tính năng thinking không hoạt động cho Q&A live | Thêm trường `thinking: Optional[str] = None` và `section: Optional[str] = None` vào `GeneratedClaim`, và parse `data.get("thinking")` trong `LLMProvider` |
| `BUG-05` | **High** | Build / TypeScript Blocker | `pnpm exec tsc --noEmit` (và script `pnpm run build`: `tsc -b && vite build`) fail do 4 file: `Studio.tsx:35-39` (đọc `result.delivery`/`dispatchMode` không còn tồn tại), cộng 3 file orphaned `Home.tsx`, `Tasks.tsx`, `StudioEmail.tsx` (dùng `TaskState` cũ `"To do"`, `"Archived"`, v.v.). | `frontend/src/Studio.tsx:35-39`, `Home.tsx`, `Tasks.tsx`, `StudioEmail.tsx` | Không thể build Docker image `frontend/Dockerfile` bằng `pnpm run build` cho đến khi sửa lỗi TS | Sửa hàm `emailStatus` trong `Studio.tsx`; xóa hoặc refactor 5 file orphaned (`Home`, `Tasks`, `StudioEmail`, `DevicePreview`, `task-status`) |
| `BUG-06` | **High** | Test Failure (27 cases) | `tests/test_f2_learning_objectives.py` fail toàn bộ 27/27 tests với `FileNotFoundError` vì thiếu thư mục `tests/fixtures/f2_learning/{concepts,procedure,rules}.pdf`. | `tests/f2_learning_samples.py:9`, `tests/test_f2_learning_objectives.py:42` | Làm hỏng cổng `verify.py` / CI pytest (`exit code 1`) | Bổ sung lại 3 file PDF fixture hợp lệ vào `tests/fixtures/f2_learning/` (hoặc tạo deterministic PDF trong test fixture) |
| `BUG-07` | **High** | Test Failure & Code Drift | `frontend/tests/schema-contracts.test.mjs:361-371` fail vì `api.ts:288-292` đã cho phép đổi `attachmentIds` sau server snapshot (`attachmentIds: draft.attachmentIds`), đồng thời backend SHA-256 (`email_state_machine.py`) cũng không hash danh sách attachments. | `frontend/src/api.ts:288-292`, `frontend/tests/schema-contracts.test.mjs:368`, `backend/algorithms/email_state_machine.py` | `pnpm test` báo fail 1/35; thay đổi file đính kèm sau bước Approve không được SHA-256 bảo vệ | Hoặc khóa cả `attachmentIds` vào SHA-256 ở cả backend & frontend `approveAndSend()`, hoặc cập nhật contract nếu cố ý cho phép |
| `BUG-08` | **High** | Bug & Security Risk | `EmailService._attach_files_to_msg()` truy cập `workspace_repository.tasks` (AttributeError vì `WorkspaceRepository` không có `.tasks`, lại dùng biến global thay vì `self.workspace_repo`). Ngoài ra `dispatch_email()` gọi `os.remove(att_path)` với mọi path tồn tại mà không giới hạn trong upload tempdir. | `backend/services/email_service.py:83-87, 403-409, 468-474` | Crash khi đính kèm CSV chưa có chunk; rủi ro xóa nhầm file cục bộ trên server nếu path không thuộc `workspaceai_uploads` | Bỏ `.tasks` hoặc dùng `self.workspace_repo.get_document_chunks()`; chỉ cho phép `os.remove()` khi path nằm bên trong `(Path(tempfile.gettempdir()) / "workspaceai_uploads").resolve()` |
| `BUG-09` | **High** | Disconnected Feature | Toàn bộ backend F2 Quiz & Flashcards (`Q01`..`Q06` trong `f2_*`) có đầy đủ services/providers/tests nhưng **0 API routes**, trong khi UI `Studio.tsx` chạy tách biệt bằng heuristic TS + `localStorage`. | `backend/services/f2_*.py`, `backend/api/`, `frontend/src/Studio.tsx`, `study-generator.ts` | Hai bộ F2 tốn công bảo trì song song; UI chưa hưởng lợi từ AI/Q05 validation | Quyết định lộ trình nối `Studio.tsx` với `f2_routes.py` mới trên FastAPI |
| `BUG-10` | **Medium** | Test Environment Coupling | `tests/test_feature3_email_backend.py` (`test_03`, `test_04`) chỉ mock `smtplib.SMTP`, quên monkeypatch `settings.email_dispatch_mode = "mock"` nên bị fail khi `.env` cấu hình `EMAIL_DISPATCH_MODE=gmail_real`. | `tests/test_feature3_email_backend.py:37-95`, `.env` | Test unit phụ thuộc trạng thái `.env` máy developer | Thêm `@mock.patch.object(settings, "email_dispatch_mode", "mock")` trong `test_feature3_email_backend.py` |
| `BUG-11` | **Medium** | Missing Backend Support / Stub | Frontend `Sources.tsx:44` nhận `.docx`, `.pptx` nhưng backend `DocumentService` từ chối HTTP 400; endpoint `POST /api/documents/import-url` chỉ tạo 3 dòng text stub chứ không fetch nội dung URL. | `frontend/src/Sources.tsx:44`, `backend/services/document_service.py:244-248, 354-363` | Trải nghiệm người dùng bị gãy / gây hiểu nhầm khi upload Word/PPTX hoặc import link web | Bổ sung `python-docx`/`python-pptx` và fetcher + chống SSRF cho URL, hoặc thu hẹp UI `accept` & gắn cảnh báo rõ |
| `BUG-12` | **Medium** | Integrity / Logic Bypass | Khi `verify_citations()` loại toàn bộ claim, `qa_service.py:631-650` kích hoạt soft-recovery tự gắn `VERIFIED_FUZZY` (`0.75`) ghép câu chưa verify với chunk đầu tiên, thay vì abstain `ABSTAINED_INSUFFICIENT_EVIDENCE`. | `backend/services/qa_service.py:631-650` | Vi phạm nhẹ nguyên tắc "Zero False Claims / Fail-Closed" của R6 | Loại bỏ soft-recovery hoặc đổi status rõ thành cảnh báo `UNVERIFIED_FALLBACK` và không gán điểm `0.75` giả |
| `TD-01` | **Medium** | Encoding & Dead Code | `frontend/src/StudioEmail.tsx` lưu dưới dạng **UTF-16LE BOM** (khác toàn bộ codebase UTF-8); cùng 4 file orphaned `Home.tsx`, `Tasks.tsx`, `DevicePreview.tsx`, `task-status.tsx` không được import từ `App.tsx`. | `frontend/src/StudioEmail.tsx`, `Home.tsx`, `Tasks.tsx`, `DevicePreview.tsx`, `task-status.tsx` | Gây lỗi tool phân tích UTF-8 và lỗi biên dịch TypeScript | Chuyển UTF-8 hoặc xóa các file dead code sau khi xác nhận không khôi phục Legacy Tasks |
| `TD-02` | **Medium** | Quality Gate & Security | `verify.py` Bước 2 chỉ import 3 thuật toán cũ, bỏ qua 7 file `backend/algorithms/f2_*.py`; `LLMProvider.call_gemini` gửi key qua `?key=` query URL; `EmailService` fallback email cứng `"an.nguyen@hcmus.edu.vn"`. | `verify.py:95-97`, `llm_provider.py:148`, `email_service.py:219` | R2 gate có lỗ hổng giám sát file mới; lộ key qua URL log; gửi mail nhầm địa chỉ mặc định | Mở rộng `verify.py` quét AST toàn bộ `backend/algorithms/*.py`; chuyển Gemini key sang header `x-goog-api-key`; bắt buộc clarify nếu thiếu recipient |
| `TD-03` | **Medium** | DB Schema Drift | `database/schema_sqlite.sql` (`INTEGER PRIMARY KEY AUTOINCREMENT` + `CHECK`), `backend/database/models.py` (`BIGINT` PK + `EmailState`) và runtime (`EmailFSMState`) không đồng nhất; `workspace_ai.db` tạo bằng ORM thiếu `CHECK` constraints. | `backend/database/models.py`, `database/schema*.sql`, `workspace_ai.db` | Lỗi chèn dữ liệu auto-increment trên SQLite và lệch enum khi bật ORM | Chuẩn hóa kiểu `Integer` + `primary_key=True` cho SQLite, thống nhất `EmailFSMState` và bổ sung Alembic |
| `TD-04` | **Low** | Documentation Drift | `AGENTS.md` trỏ tới `.skills/backendFastAPISkill.md` & `frontendReactSkill.md` không tồn tại; `README.md`, `workflow.md`, `.skills/codebase_map.md`, `docs/f2/*`, `frontend/README.md` vẫn nhắc Streamlit `app.py`/`f2_manual_app.py`, `Start-Workspace.ps1`, hoặc các tính năng chưa có ở backend. | `AGENTS.md`, `README.md`, `.skills/codebase_map.md`, `frontend/README.md`, `docs/f2/*` | Gây nhiễu ngữ cảnh nghiêm trọng cho AI Agent (bao gồm Codex) nếu đọc tài liệu mà không đọc code | Cập nhật `AGENTS.md` và `README.md` trỏ đúng `backend_and_rag_skill.md`, phản ánh đúng React SPA + FastAPI hiện tại |

### 15.2. Potential Risks (Rủi ro tiềm ẩn cần theo dõi)

| ID | Severity | Loại | Mô tả | Vị trí | Tác động & Hướng phòng ngừa |
|---|---|---|---|---|---|
| `RISK-01` | **High** | Performance / Memory Capacity | Theo đo kiểm trong `docs/FEATURE1_ARCHITECTURE_FORMULAS_AND_CAPACITY_SLO.md`, model FastEmbed `multilingual-e5-small` ONNX chiếm ~`483–487 MB` RAM ngay từ 0 chunks; khi đạt `50,000` chunks full text + vectors lên tới `~1,254 MB`, vượt trần 600 MB của `SLO-CAP-03`. | `embedding_provider.py`, `workspace_repository.py` | Có thể OOM trên container Docker ít RAM nếu dữ liệu tăng lớn; cân nhắc lazy-unload model hoặc quantization/vector storage trên đĩa |
| `RISK-02` | **Medium** | Concurrency / Race Condition | `WorkspaceRepository`, `DraftRepository` và global `settings` (`llm_provider`, `gemini_api_key`) thiếu lock đồng bộ khi nhiều HTTP request ghi song song (`upload` + `delete` + `search` + `select_provider`), khác với `InMemoryPracticeRepository` đã dùng `threading.RLock`. | `workspace_repository.py`, `draft_repository.py`, `runtime_service.py` | Nguy cơ index lệch hoặc race condition dưới tải đa luồng; cần thêm `RLock` hoặc tách state per-request |
| `RISK-03` | **Medium** | Git Branch Divergence | Nhánh remote `origin/f1-refined` chứa commit `69157e1` thay đổi **288 files** (thêm `answer_language.py`, `claim_evidence.py`, `f1_claim_support.py`, `cpu_embedding_provider.py`, `tools/*`, PowerShell scripts...), trong khi local working tree đang sửa 12 files khác trên nền `4cf4266`. | Git `main` vs `origin/f1-refined` vs uncommitted working tree | Nguy cơ merge conflict cực lớn nếu phát triển tiếp trên `main` mà không chốt phương án merge/rebase với `origin/f1-refined` |

---

## 16. Environment Setup & Commands

### 16.1. Yêu cầu môi trường đã kiểm chứng

- **OS:** Windows (verified trên Windows 11, PowerShell), hoặc Linux container (`python:3.12-slim` trong `Dockerfile`).
- **Python:** `.venv` local sử dụng `Python 3.14.5` (`Dockerfile` dùng `Python 3.12-slim`). **Chú ý:** `.venv` hiện thiếu 3 gói `sqlalchemy`, `pymysql`, `cryptography` so với `requirements.txt`.
- **Node.js & Package Manager:** Verified `Node v24.16.0`, `pnpm 11.6.0`.
- **Optional Runtimes:** Ollama (`http://localhost:11434`, mặc định model `qwen3.5:9b` trong `config.py` / `docker-compose.yml` hoặc `qwen2.5:7b` theo `.env.example`), Docker Desktop, Gmail App Password cho SMTP, Google Gemini API Key.

### 16.2. Lệnh cài đặt, khởi chạy & kiểm thử

```powershell
# 1. Thiết lập Backend Python (tạo hoặc đồng bộ .venv với requirements.txt)
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

# 2. Thiết lập Frontend
cd frontend
pnpm install

# 3. Khởi chạy phát triển Local (2 terminal)
# Terminal 1 (tại root):
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --reload --port 8000
# Terminal 2 (tại frontend/):
pnpm dev

# 4. Chạy Verify & Tests
# Backend 3-step verification (hiện pass 653/682, fail 29):
.\.venv\Scripts\python.exe verify.py
# Chạy riêng bộ Feature 1 & Feature 3 Reporting pass sạch:
.\.venv\Scripts\python.exe -m pytest tests/test_feature1_grounded_qa.py tests/test_feature1_optimizations.py tests/test_feature3_email_reporting.py tests/test_r2_r7_pipeline.py -v
# Frontend tests & TypeScript check:
cd frontend
pnpm test
pnpm exec tsc --noEmit
# Frontend build (lưu ý: đang fail ở tsc -b):
pnpm run build

# 5. Chạy Docker Compose (app :8000 + frontend :5173 + ollama :11434)
# Cần sửa lỗi tsc trước khi build frontend container:
docker compose up --build
```

---

## 17. Coding Conventions

Các quy ước thực tế rút ra từ việc đọc mã nguồn (kèm nơi đang tuân thủ và nơi đang vi phạm):

1. **Phân lớp kiến trúc (`backend/`):** `core/` (schemas, config, guardrails) -> `algorithms/` (R2 pure stdlib) -> `repositories/` (data access/index) -> `providers/` (external AI/embedding HTTP) -> `services/` (business logic) -> `api/` (thin FastAPI routes).
   - *Vi phạm hiện hữu:* `email_routes.py:44-52` gọi thẳng `algorithms/email_state_machine.py`; `document_routes.py:16` gọi thẳng `workspace_repository`; `email_service.py:68,81,86` gọi singleton `workspace_repository` toàn cục thay vì `self.workspace_repo`.
2. **Cách ly R2 Pure Python Stdlib:** Mọi file trong `backend/algorithms/` cấm tuyệt đối thư viện bên thứ ba (`numpy`, `pydantic`, `httpx`, v.v.) và cấm network/file I/O. Thực tế cả 10 module thuật toán đều tuân thủ tốt nguyên tắc này.
3. **Strict Immutable Contracts (`backend/core/f2_*.py`):** Các model trong phân hệ F2 sử dụng `ConfigDict(frozen=True, extra="forbid")`, bắt buộc non-blank strict strings và defensive tuple copies, không cho phép AI/client tự chèn `verified` hay provenance flag. (Trong khi `core/schemas.py` dùng `BaseModel` thường không bật `extra="forbid"`).
4. **R7 Data-Instruction Separation:** Văn bản tài liệu trích xuất đưa vào LLM phải qua `wrap_untrusted_chunk()` (`<untrusted_document_data ...>`).
5. **Frontend Architecture & Styling:** Hash routing tự quản lý tại `App.tsx` (không dùng React Router), state tập trung tại `App.tsx` persist xuống `localStorage` (`workspaceai-v2`), kiểu dữ liệu server contract mirror trong `schema.ts`, CSS dùng design token variables (`light-theme.css`, `dark-theme.css`) + class tùy biến bên cạnh `@import "tailwindcss"`. Tên file trong repo dùng hỗn hợp `PascalCase.tsx` cho UI components và `kebab-case.ts(x)` cho models/hooks.
6. **Chênh lệch quy tắc trong `AGENTS.md`:** `AGENTS.md` yêu cầu đọc `.skills/backendFastAPISkill.md` và `.skills/frontendReactSkill.md`, nhưng thực tế chỉ có `.skills/architecture_guard.md`, `.skills/backend_and_rag_skill.md`, `.skills/codebase_map.md`.

---

## 18. Current Blockers

1. **Test Suites đang Đỏ (`verify.py` exit 1 & `pnpm test` exit 1):**
   - `27/27` tests trong `tests/test_f2_learning_objectives.py` bị block bởi thiếu thư mục `tests/fixtures/f2_learning/*.pdf`.
   - `2/4` tests trong `tests/test_feature3_email_backend.py` fail vì `.env` đặt `EMAIL_DISPATCH_MODE=gmail_real`.
   - `1/35` tests trong `frontend/tests/schema-contracts.test.mjs` fail ở `approval boundary` cho `attachmentIds`.
2. **Frontend Production Build (`tsc -b && vite build`) bị Block:** Do >20 lỗi TypeScript tại `Home.tsx`, `Tasks.tsx`, `Studio.tsx`, `StudioEmail.tsx`.
3. **Endpoint `/api/email/generate` chết hoàn toàn (HTTP 500):** Crash do `recipient_email=""` ở `email_routes.py:44-52`.
4. **Hợp nhất Git chưa dứt điểm:** Local working tree có 21 mục thay đổi chưa commit nằm giữa `main` (`4cf4266`) và nhánh remote khổng lồ `origin/f1-refined` (`69157e1`, 288 files).
5. **Thiếu gói DB trong `.venv` & chưa nối DB persistence:** `.venv` chưa cài `sqlalchemy`/`pymysql`/`cryptography`, và 0 API route sử dụng `backend/database/`.

---

## 19. Recommended Development Roadmap

Vì repo chưa có timeline phát hành chính thức thống nhất, lộ trình đề xuất sau được xếp ưu tiên trực tiếp từ bằng chứng kiểm toán:

### P0 — Critical (Khôi phục tính đúng đắn, Build xanh & Security cơ bản)
1. **Chốt trạng thái Git:** Quyết định giữa việc giữ bản local trên `main` hay merge/cherry-pick từ `origin/f1-refined`, sau đó commit gọn working tree hiện tại trước khi sửa tiếp.
2. **Làm xanh Gate kiểm thử Backend & Frontend:**
   - Khôi phục hoặc tạo fixture PDF cho `tests/fixtures/f2_learning/` (hoặc sinh PDF tối giản trong fixture nếu được duyệt).
   - Patch `settings.email_dispatch_mode="mock"` trong `tests/test_feature3_email_backend.py`.
   - Đồng bộ `api.ts:288-292` (snapshot attachments) và `email_state_machine.py` (SHA-256 bao gồm attachments) hoặc cập nhật contract test `schema-contracts.test.mjs:368`.
   - Sửa lỗi `Studio.tsx:35-39` và dọn hoặc sửa `Home.tsx`, `Tasks.tsx`, `StudioEmail.tsx` để `pnpm exec tsc --noEmit` & `pnpm run build` pass.
3. **Sửa các lỗi Runtime & Bảo mật Critical:**
   - Sửa `POST /api/email/generate` (`email_routes.py:44-52`).
   - Fix `GeneratedClaim` (`thinking`, `section`) trong `core/schemas.py` và parse `"thinking"` trong `llm_provider.py`; gỡ bỏ hoặc đánh dấu rõ soft-recovery `0.75` ở `qa_service.py:631-650`.
   - Vá `email_service.py`: xóa tham chiếu `workspace_repository.tasks`, ràng buộc `os.remove()` chỉ xóa trong `workspaceai_uploads` tempdir, gỡ fallback `"an.nguyen@hcmus.edu.vn"`.
   - Bảo vệ `/api/runtime/gemini`, giới hạn CORS không dùng `*` + `allow_credentials=True`, chuyển Gemini API key sang header `x-goog-api-key`.

### P1 — High (Hợp nhất Kiến trúc & Đóng vòng nghiệp vụ)
1. **Cô lập `X-Workspace-ID` trên Backend:** Tách `WorkspaceRepository` và `DraftRepository` theo `workspace_id`, validate ID header tại FastAPI dependency.
2. **Nối `F2-BE-STUDY` (`Q02`–`Q06`) với API & React `Studio.tsx`:** Tạo `backend/api/f2_routes.py` cho inspect sources, generate quiz/flashcards, validate Q05, practice Q06; chuyển `Studio.tsx` sang dùng API thật thay cho heuristic `study-generator.ts` (hoặc giữ fallback offline có kiểm soát).
3. **Đồng bộ `.venv` & Nối Persistence Database:** Cài `sqlalchemy`, `pymysql`, `cryptography`, sửa lỗi `BigInteger` SQLite + `EmailState`/`EmailFSMState` drift, tạo repository DB thật thay cho RAM-only và thêm migration (Alembic).

### P2 — Medium (Hoàn thiện Tính năng & DevEx)
1. **Quyết định số phận Feature 2 Legacy Reconciliation:** Hoặc mở API/UI `Tasks.tsx` đọc CSV/DB thật, hoặc xóa sạch code thừa nếu chỉ tập trung F2 Quiz/Flashcards.
2. **Hoàn thiện `DOC-03` & `DOC-04`:** Thêm parser `.docx`/`.pptx` (`python-docx`, `python-pptx`) hoặc loại bỏ khỏi `Sources.tsx` `accept`; cài đặt `import-url` thật với whitelist/chặn private-IP chống SSRF.
3. **Mở rộng Quality Gates & Testing:** Cập nhật `verify.py` quét AST tất cả file `backend/algorithms/f2_*.py`; bổ sung Playwright devDependency để chạy được `frontend/tests/browser-*.mjs`; cập nhật `AGENTS.md`, `README.md`, `.skills/codebase_map.md` đúng thực tế.

### P3 — Low (Tối ưu Capacity & Nâng cấp lâu dài)
1. **Tối ưu RAM cho Embedding (`SLO-CAP-03`):** Nghiên cứu giảm footprint ONNX `~487 MB` hoặc bật tùy chọn quantized/service tách riêng để tổng WorkingSet ở 50k chunks dưới ngưỡng `600 MB`.
2. **Thread-safety cho Singletons:** Bổ sung `RLock` cho `WorkspaceRepository`, `DraftRepository` và `RuntimeService`.
3. **Authentication thật (nếu triển khai multi-user):** Thay thế `Auth.tsx` `sessionStorage` mock bằng JWT/OAuth2 + bảng `users` trong DB.

---

## 20. Codex Onboarding Guide

### Project Context
WorkspaceAI là ứng dụng web tài liệu thông minh (HCMUS CSC10014 Track C) gồm **FastAPI backend** (`backend/`) và **React 19 + Vite + TypeScript SPA** (`frontend/`). Kiến trúc chia 6 lớp (`core`, `algorithms`, `repositories`, `providers`, `services`, `api`) với trọng tâm là thuật toán R2 thuần Python stdlib (`backend/algorithms/`) phục vụ hỏi-đáp có trích dẫn trang/dòng (Hybrid RAG: BM25Okapi + FastEmbed E5 + RRF + `verify_citations`), tóm tắt tài liệu, đối chiếu công việc (legacy), sinh quiz/flashcards (`F2-BE-STUDY`), và soạn/duyệt/gửi email theo Finite State Machine khóa SHA-256. Hiện hệ thống vận hành qua RAM (`WorkspaceRepository`, `DraftRepository`) và `localStorage` ở browser; phân hệ SQLAlchemy 12 bảng (`backend/database/`) và toàn bộ engine F2 Quiz/Flashcards (`f2_*` services/algorithms) đã tồn tại trong mã nguồn nhưng **chưa được gắn vào API runtime**. Nhiều test và `tsc --noEmit` hiện đang fail và working tree local đang có thay đổi Feature 1 chưa commit — Codex cần đọc kỹ phần Known Issues trước khi chỉnh sửa bất kỳ file nào.

### Critical Files (Codex nên đọc đầu tiên theo thứ tự)
1. `PROJECT_HANDOFF.md` (tài liệu này) & `.skills/architecture_guard.md` & `.skills/backend_and_rag_skill.md`
2. `backend/main.py` & `backend/core/config.py` & `backend/core/schemas.py` & `backend/core/guardrails.py`
3. `backend/api/{chat,document,email,runtime}_routes.py`
4. `backend/services/{qa_service,document_service,email_service,router_service,runtime_service}.py`
5. `backend/repositories/workspace_repository.py` & `backend/repositories/draft_repository.py`
6. `backend/algorithms/{citation_verifier,email_state_machine,reconciliation}.py`
7. `frontend/src/{App,NotebookWorkspace,api,workflow-model,notebook-model,schema,Studio,Email,Sources,Chat}.tsx`
8. Khi làm việc với Quiz/Flashcards backend: `backend/core/f2_*.py`, `backend/services/f2_*.py`, `backend/algorithms/f2_*.py`

### Important Modules & Relationships
- **Active Q&A/Summary Flow:** `Chat.tsx` -> `api.ts:chatRequest` -> `chat_routes.py` -> `router_service.py` -> `qa_service.py` -> (`workspace_repository.py` + `embedding_provider.py` + `llm_provider.py` + `citation_verifier.py`).
- **Active Document Flow:** `Sources.tsx` / `DocumentInspector.tsx` -> `document_routes.py` -> `document_service.py` -> `workspace_repository.py`.
- **Active Email Flow:** `EmailWorkspace.tsx` / `Email.tsx` / `Chat.tsx` -> `email_routes.py` -> `email_service.py` -> (`email_state_machine.py` + `draft_repository.py` + `workspace_repository.py`).
- **Isolated F2 Study Backend (0 routes):** `f2_source_service` -> `f2_quiz_service` / `f2_flashcard_service` -> `f2_study_validation_service` (`Q05`) -> `f2_practice_service` (`Q06`) + `f2_practice_repository`.
- **Dormant Database Layer:** `backend/database/{connection,models,init_db}.py` <-> `database/schema*.sql` <-> `workspace_ai.db`.

### Development Setup
- Xem chi tiết tại [Mục 16. Environment Setup & Commands](#16-environment-setup--commands). Luôn ưu tiên chạy Python qua `.venv\Scripts\python.exe` thay vì `python` global; tại `frontend/` dùng `pnpm`.

### Coding Conventions
- Giữ `backend/algorithms/*.py` **100% Pure Python Stdlib** (không thêm `pydantic`, `numpy`, `httpx`, `os` I/O vào lớp thuật toán).
- Với `backend/core/f2_*.py`, tuân thủ `ConfigDict(frozen=True, extra="forbid")` và bảo toàn tính khép kín của `Q05`/`Q06` (không thêm flag bypass verification từ phía client).
- Giữ API route mỏng, đẩy logic về `services/`. Bọc dữ liệu tài liệu vào `<untrusted_document_data>` trước khi đưa vào LLM prompt.

### Known Issues
- Xem danh sách đầy đủ `BUG-01`..`BUG-12`, `SEC-01`..`SEC-09`, `TD-01`..`TD-04` tại Mục 13 và Mục 15.

### Current Development State
- Branch local `main` tại `4cf4266` khớp `origin/main`, nhưng đang có **12 file `M`, 1 file `D`, 8 file `??`** liên quan tối ưu Feature 1 FastEmbed/Ollama/SLO chưa commit.
- Remote `origin/f1-refined` tại `69157e1` có 288 file thay đổi chưa merge.
- Bộ test pytest pass `653/682` (29 fail), `pnpm test` pass `34/35` (1 fail), `tsc --noEmit` fail trên 4 file TSX.

### Next Recommended Tasks
- **P0:** Commit/chốt git working tree + quyết định chiến lược với `origin/f1-refined`; sửa 29 pytest fails & 1 JS contract fail & lỗi `tsc` ở `Studio.tsx` + dọn 5 file UI orphaned; fix `POST /api/email/generate` (HTTP 500), `GeneratedClaim` `.thinking`/`section`, bug `workspace_repository.tasks` & `os.remove(att_path)` trong `email_service.py`; đóng lỗ hổng auth `/api/runtime/gemini` & CORS.
- **P1:** Hỗ trợ cô lập `X-Workspace-ID` trên backend; phơi API cho `F2-BE-STUDY` và nối `Studio.tsx`; cài đủ `requirements.txt` vào `.venv` và triển khai persistence DB thật.
- **P2:** Quyết định khôi phục hoặc loại bỏ hoàn toàn Legacy `Tasks`/`Reconciliation`; thêm `.docx`/`.pptx` & URL fetcher chống SSRF (hoặc gỡ khỏi UI); cập nhật `verify.py` & toàn bộ docs/skills bị lệch.
- **P3:** Tối ưu memory ONNX khi scale 50k chunks; bổ sung `RLock` cho RAM repositories; cân nhắc auth/multi-user thật.

### Warnings for Codex
1. **Git State & Untracked Files:** TUYỆT ĐỐI KHÔNG tự ý `git checkout .` hay `git clean` trên local vì có 21 mục thay đổi Feature 1 & SLO reports chưa commit của người dùng; đồng thời hỏi rõ trước khi merge `origin/f1-refined` (`69157e1`, 288 files).
2. **Database Migrations:** `workspace_ai.db` hiện có schema tạo từ SQLAlchemy `BIGINT` (lệch với `database/schema_sqlite.sql` dùng `INTEGER PRIMARY KEY AUTOINCREMENT`) và `.venv` chưa cài `sqlalchemy`. Khi kích hoạt DB, cần thống nhất schema & viết migration sạch chứ không sửa vội làm hỏng `schema_sqlite.sql` hay contract `frontend/src/schema.ts`.
3. **Authentication & Authorization:** `Auth.tsx` hoàn toàn là UI mock. Đừng bao giờ giả định `X-Workspace-ID` hay user session hiện tại đã được bảo vệ ở backend khi viết API mới.
4. **File Processing & Attachment Cleanup:** `EmailService.dispatch_email()` gọi `os.remove(att_path)` theo danh sách attachment string truyền vào. Không mở rộng hàm này nếu chưa chuẩn hóa whitelist thư mục tempdir (`workspaceai_uploads`), tránh nguy cơ xóa file trên host.
5. **AI Pipeline & R2 Purity:** Không đặt lời gọi `httpx` hay LLM vào `backend/algorithms/`. Với F2 (`Q02`–`Q06`), bảo vệ nghiêm ngặt nguyên tắc `Q05` Fail-Closed: không tự hạ ngưỡng verification hay sửa tests F2 để ép pass.
6. **External Integrations & Env:** `.env` hiện đặt `EMAIL_DISPATCH_MODE=gmail_real` và `LLM_PROVIDER=ollama`. Khi viết/chạy unit tests, luôn mock `settings` rõ ràng để không phụ thuộc `.env` cục bộ hoặc bắn request thật tới Gmail SMTP / Gemini.
7. **Backward Compatibility & Legacy Code:** Không xóa tùy tiện `backend/algorithms/reconciliation.py` hay `frontend/tests/schema-contracts.test.mjs` vì đang có tests R2-R7 kiểm tra tương thích schema DB 12 bảng; nhớ chuyển mã `frontend/src/StudioEmail.tsx` từ **UTF-16LE** về UTF-8 trước khi chỉnh sửa bằng công cụ text.

---

## 21. Audit Limitations & Unverified Areas

Các hạng mục dưới đây **không thể xác minh thực thi** trong phạm vi kiểm toán tĩnh & kiểm thử không phá hủy offline này, được đánh dấu minh bạch theo nguyên tắc kiểm toán:

| Hạng mục | Trạng thái | Lý do cụ thể |
|---|---|---|
| Live LLM Inference (Ollama `qwen3.5:9b`, Google Gemini, NVIDIA NIM) | `NOT VERIFIED` | Không khởi chạy server Ollama container/local hay gọi API key cloud thật trong phiên kiểm toán tĩnh; chỉ kiểm chứng logic gọi qua HTTP mock trong unit tests. |
| Live Gmail SMTP Dispatch (`gmail_real` TLS `:587`) | `NOT VERIFIED` | `.env` không cấu hình `GMAIL_SENDER_EMAIL`/`GMAIL_APP_PASSWORD`; không gửi email thật ra ngoài để tránh tác dụng phụ. |
| Docker Build & Docker Compose Runtime (`app`, `frontend`, `ollama`, `ollama-pull`) | `NOT VERIFIED` | Chưa chạy `docker compose up --build`; tuy nhiên phân tích tĩnh cho thấy `frontend/Dockerfile` (`pnpm run build` -> `tsc -b`) có nguy cơ fail do lỗi TypeScript hiện có. |
| MySQL 8.0+ Runtime & SQLAlchemy Live Execution | `NOT VERIFIED` | Không có MySQL server chạy kèm, và `.venv` hiện chưa cài `sqlalchemy`, `pymysql`, `cryptography` (`ModuleNotFoundError`). |
| Frontend Browser E2E Scripts (`browser-feature1.mjs`, `browser-file-picker.mjs`, `browser-schema.mjs`) | `NOT VERIFIED` | Không chạy vì chưa có runtime backend+frontend live đồng thời và `playwright` không có trong `frontend/package.json`. |
| Live Execution `tests/simulate_feature1_slo.py` | `NOT VERIFIED` | Không chạy benchmark load/live Ollama trực tiếp; các con số SLO nêu trong `docs/FEATURE1_ARCHITECTURE_FORMULAS_AND_CAPACITY_SLO.md` là kết quả ghi lại sẵn ngày 26/11/2026 từ tác giả. |
| Nội dung chi tiết file nhị phân PDF / DOCX (`docs/*.pdf`, `docs/SLO_Feature1_Capacity_Summary.docx`) | `NOT VERIFIED` | Không giải mã nội dung binary PDF/Word ngoài metadata kích thước tệp (`docs/*.md` và `.html` đã kiểm tra). |
| Chi tiết Diff nhánh remote `origin/f1-refined` (288 files) | `NOT VERIFIED` (chi tiết nội bộ từng file) | Chỉ kiểm tra metadata commit `69157e1` và `git diff --stat`; phạm vi kiểm toán tập trung vào branch `main` và working tree hiện tại. |
| Chuyên mục CI/CD Pipeline trên GitHub Actions | `NOT APPLICABLE` | Không tìm thấy thư mục `.github/workflows/` trong 206 file của repository. |
| Hệ thống Migrations (Alembic / Flyway) | `NOT APPLICABLE` | Dự án không cài đặt hay cấu hình Alembic/framework migration nào (chỉ có DDL tĩnh `.sql` và `Base.metadata.create_all()`). |
