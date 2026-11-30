# Antigravity ↔ Codex Interface Contracts (F1 & F2)

**Branch:** `antigravity/f1-f2` (từ `1843e25` / `cb0ca7f`)  
**Cập nhật:** 2026-12-01

Tài liệu này chốt giao diện giữa phần việc **Antigravity (F1 & F2)** và **Codex (F3, Auth/Workspace, Persistence, `backend/main.py`, CI)** để hai nhánh ghép sạch.

---

## 1. Hợp đồng Response Feature 1 (`POST /api/chat` -> `QA_FLOW`)

### 1.1. Các trạng thái hợp lệ (`status`)
| `status` | Khi nào trả về | `answer` | `validated_claims` |
|---|---|---|---|
| `ANSWER_VERIFIED` | Có ít nhất 1 claim vượt qua cả R2 Citation Verifier và Claim Support Gate | Câu tổng hợp mạch lạc chỉ chứa các ý đã được xác minh (kèm trích dẫn) | Danh sách claim hợp lệ (`VERIFIED_EXACT` / `VERIFIED_FUZZY`) |
| `SUMMARY_GENERATED` | Tóm tắt toàn bộ tài liệu (kèm `summary` đã đối chiếu với nguồn) | Bản tóm tắt tổng hợp theo mục, giữ liên kết nguồn | Các section/mục đã kiểm chứng |
| `ABSTAINED_NO_SOURCE_SELECTED` | `selected_doc_ids == []` | `null` | `[]` |
| `ABSTAINED_INSUFFICIENT_EVIDENCE` | Không đủ điểm truy hồi hoặc 100% claim không đủ bằng chứng/sai dữ kiện | `null` | `[]` (`missing_aspects` & gợi ý nguồn cần bổ sung nếu có) |
| `CLARIFICATION_NEEDED` | Truy vấn mơ hồ (ví dụ `"chương đó"`, `"phần này"`) khi nhiều tài liệu/mục trùng khớp | Câu hỏi làm rõ ngắn gọn | `[]` |
| `PROVIDER_ERROR` | Model đang chọn (`ollama` hoặc `gemini`) offline, timeout, thiếu key hoặc trả lỗi | `null` | `[]` (`error_code`, `message` tiếng Việt rõ ràng; **0 fallback sang cloud khi chọn local**) |

### 1.2. Trường dữ liệu chuẩn trong payload trả về
```json
{
  "route": "QA_FLOW",
  "status": "ANSWER_VERIFIED",
  "answer": "Câu trả lời tổng hợp từ các ý có bằng chứng...",
  "summary": null,
  "partial_evidence": false,
  "missing_aspects": [],
  "conflicts": [],
  "grounding_score": 1.0,
  "dense_available": true,
  "offline_extractive": false,
  "provider_used": "ollama",
  "citations": ["Project_Brief.pdf (Trang 6, Dòng 1-2)"],
  "validated_claims": [
    {
      "claim_text": "...",
      "section": null,
      "cited_doc_id": "Project_Brief.pdf",
      "cited_page": 6,
      "cited_start_line": 1,
      "cited_end_line": 2,
      "doc_version": "v1",
      "doc_hash": "<64-hex>",
      "evidence_quote": "...",
      "verification_status": "VERIFIED_EXACT",
      "match_score": 1.0,
      "matched_span": "..."
    }
  ],
  "hallucination_flags": [],
  "suggested_questions": ["..."]
}
```
- `GeneratedClaim` thêm trường optional `section: Optional[str] = None` trong `backend/core/schemas.py`. Bỏ gán `c.thinking` lên `GeneratedClaim`.
- `answer` luôn được trả về khi có kết quả verified; nếu chỉ một phần ý trong câu hỏi được xác minh (`partial_evidence: true`), các ý bị loại sẽ **bị rút khỏi `answer`** và ghi vào `missing_aspects`.
- Khi nguồn có xung đột giữa các tài liệu/phiên bản, trả kèm `conflicts`: danh sách `{topic, positions: [{doc_id, doc_version, page, line_start, line_end, quote}]}` và trình bày cả hai phía trong `answer`.

---

## 2. Hợp đồng Provider dùng chung (`backend/providers/llm_provider.py`)

- **Một quy tắc chọn provider thống nhất cho Q&A, Tóm tắt, Study và Soạn Email:**
  - `WORKSPACE_OFFLINE_ONLY=true` hoặc `settings.llm_provider in ("offline", "mock")`: không gọi mạng ra ngoài.
  - `settings.llm_provider == "ollama"`: chỉ gọi Ollama; nếu Ollama lỗi/ngắt -> ném `LLMProviderError` (ở Q&A/Summary/Study), **không** fallback sang Gemini ngay cả khi có `GEMINI_API_KEY`.
  - `settings.llm_provider == "gemini"`: gọi Gemini với `x-goog-api-key` header (không gắn `?key=` lên URL); nếu lỗi/thiếu key -> ném `LLMProviderError`, **không** fallback sang Ollama.
- **Chữ ký dùng chung cho F3 (`email_service.py`):**
  - Giữ nguyên `llm_provider.generate_email_draft(query: str, chunks: List[DocumentChunk], recipient_email: Optional[str] = None) -> Tuple[str, str]`.
  - Trong `generate_email_draft`, tuân thủ cùng quy tắc provider (chỉ gọi đúng provider đang chọn; nếu `mock`/`offline` dùng deterministic generator; nếu provider chính lỗi trong lúc soạn email thì ném `LLMProviderError` để API trả mã lỗi rõ hoặc cho phép xử lý sạch — không tự đẩy nội dung từ Ollama sang Gemini).

---

## 3. Hợp đồng API & Persistence Feature 2 Study (`backend/api/f2_study_routes.py`)

### 3.1. Router để Codex gắn vào `backend/main.py`
- Module: `backend/api/f2_study_routes.py`
- Symbol: `router` (`prefix="/api/study"`, tags `["Study (Quiz & Flashcards)"]`)
- Dependency giải quyết ngữ cảnh workspace/learner:
  - Cung cấp hook `resolve_study_context(request: Request, x_workspace_id: Optional[str] = Header(default=None)) -> StudyRuntimeContext` (gồm `workspace_id`, `learner_id`, `allowed_doc_ids`, `repository`).
  - Mặc định hoạt động với `workspace_repository` hiện có để chạy test độc lập; khi Codex ghép Auth/Multi-workspace chỉ cần override dependency hoặc truyền vào resolver dùng chung.

### 3.2. Các Endpoint Study (Q02–Q06)
| Method & Path | Chức năng | Ghi chú |
|---|---|---|
| `POST /api/study/sources/prepare` | Q02: Chuẩn bị nguồn & learning objectives từ `selected_doc_ids` | Trả `status` (`READY`/`PARTIAL`/`INSUFFICIENT_CONTENT`), `objectives`, `issues` |
| `POST /api/study/sets/generate` | Q03/Q04 + Q05: Sinh Quiz hoặc Flashcards theo `kind`, `source_ids`, `count`, `difficulty`, `focus`, `language`, `style` | Trả về `study_set` kèm trạng thái từng mục (`SUPPORTED` vs `REVIEW_REQUIRED`), lý do nếu tạo ít hơn `requested_count`, và bản preview ẩn đáp án/hoặc draft review riêng |
| `GET /api/study/sets` | Danh sách bộ học thuộc `workspace_id` | Chỉ trả metadata + tiến độ, không rò đáp án quiz nếu đang làm |
| `GET /api/study/sets/{set_id}` | Chi tiết bộ học (chỉ các mục preview / thẻ đã lật / kết quả) | Kiểm tra `workspace_id` |
| `PATCH /api/study/sets/{set_id}` | Đổi tên bộ học | Kiểm tra `workspace_id` |
| `DELETE /api/study/sets/{set_id}` | Xóa bộ học | Kiểm tra `workspace_id` |
| `POST /api/study/sets/{set_id}/practice/start` | Q06: Bắt đầu hoặc khôi phục phiên luyện tập (chỉ trên các mục đạt chuẩn hoặc bản review có nhãn rõ) | Check lại hash/phiên bản nguồn; quiz chỉ trả `question_id`, `question`, `options` (**không có `correct_option_id`**) |
| `POST /api/study/practice/{session_id}/submit` | Q06: Nộp bài quiz (idempotent khi gửi lại cùng đáp án, chặn sửa bài đã nộp) | Chấm theo số câu thực, trả `score_percent`, `items` kèm `correct_option_id`, `explanation`, `source_refs` |
| `POST /api/study/practice/{session_id}/flashcard` | Q06: Lật thẻ (`flip`), chuyển thẻ (`next`/`prev`), hoặc đánh dấu đã nhớ (`mastered`) | Trả mặt sau kèm `source_refs` |

### 3.3. Dữ liệu Study cần Codex lưu vào SQLite (Persistence Contract)
1. **`study_sets`**: `set_id` (PK), `workspace_id`, `learner_id`, `title`, `kind` (`quiz` | `flashcards`), `status` (`READY` | `PARTIAL` | `REVIEW_REQUIRED` | `ERROR`), `engine` (`ollama` | `gemini` | `mock` | `extractive`), `config_json`, `source_snapshot_digest` (SHA-256), `resource_digest` (SHA-256), `validation_json`, `created_at`, `updated_at`.
2. **`study_set_items`**: `item_id` (PK), `set_id` (FK), `position`, `kind`, `prompt`, `options_json` (nullable), `correct_option_id` (nullable), `answer_text`, `explanation`, `topic`, `support_status` (`SUPPORTED` | `REVIEW_REQUIRED` | `REJECTED`), `support_code`, `source_refs_json` (gồm `doc_id`, `doc_version`, `doc_hash`, `page_number`, `chunk_id`, `start_line`, `end_line`, `evidence_quote`).
3. **`study_practice_sessions`**: `session_id` (PK), `set_id` (FK), `workspace_id`, `learner_id`, `kind`, `status` (`IN_PROGRESS` | `SUBMITTED`), `resource_digest`, `source_snapshot_digest`, `current_index`, `revealed` (bool), `mastered_json` (map `item_id -> bool`), `answers_json` (nullable), `result_json` (nullable), `created_at`, `updated_at`, `submitted_at`.

---

## 4. Danh sách file dùng chung dự kiến chạm (gửi Codex khi bàn giao)
- `backend/core/schemas.py`: thêm `section: Optional[str] = None` vào `GeneratedClaim`.
- `backend/main.py`: **Antigravity không sửa**; bàn giao `from backend.api.f2_study_routes import router as study_router` + `app.include_router(study_router)` để Codex mount.
- `frontend/src/api.ts`: export `request` (hoặc giữ wrapper `f2-study-api.ts` gọi chung `request` để kế thừa `X-Workspace-ID`, timeout, và auth sau này).
- `frontend/src/Studio.tsx`: xử lý 5 dòng `emailStatus()` (`delivery`/`dispatchMode`) đang lỗi `tsc` để không chặn build.
