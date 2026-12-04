import json
from unittest.mock import Mock, patch

import httpx
import pytest

from backend.algorithms.citation_verifier import verify_claim_support
from backend.core.config import settings
from backend.core.schemas import DocumentChunk, DocumentMetadata, GeneratedClaim
from backend.providers.llm_provider import GroundedQABundle, LLMProvider, LLMProviderError
from backend.repositories.workspace_repository import WorkspaceRepository
from backend.services.document_service import DocumentService
from backend.services.qa_service import QAService, _is_full_document_summary_request
from backend.services.summary_context import representative_passages, summary_evidence


def _make_repo_with_chunks(docs_spec):
    repo = WorkspaceRepository()
    repo.documents.clear()
    repo.chunks.clear()
    for doc_id, doc_version, doc_hash, pages in docs_spec:
        meta = DocumentMetadata(
            doc_id=doc_id,
            doc_name=doc_id,
            doc_version=doc_version,
            doc_hash=doc_hash,
            total_pages=len(pages),
        )
        repo.documents[doc_id] = meta
        for page_num, text in pages:
            lines = text.splitlines()
            repo.chunks.append(
                DocumentChunk(
                    chunk_id=f"{doc_id}-p{page_num}",
                    doc_id=doc_id,
                    doc_name=doc_id,
                    page_number=page_num,
                    start_line=1,
                    end_line=max(1, len(lines)),
                    doc_version=doc_version,
                    doc_hash=doc_hash,
                    text=text,
                )
            )
    return repo


def test_verify_claim_support_catches_numbers_units_polarity_and_conditions():
    # Wrong number
    r_num = verify_claim_support(
        "Báo cáo cần dài tối đa 25 trang.",
        "Báo cáo cần dài 12-18 pages recommended.",
    )
    assert not r_num.supported
    assert r_num.reason_code == "CLAIM_NUMERIC_MISMATCH"

    # Wrong unit (GB vs MB, C vs F, giờ vs ngày)
    assert verify_claim_support("Dung lượng tối đa 2 GB.", "Dung lượng tối đa 2 MB.").reason_code == "CLAIM_UNIT_MISMATCH"
    assert verify_claim_support("Nhiệt độ bảo quản là 8 °F.", "Nhiệt độ bảo quản là 8 °C.").reason_code == "CLAIM_UNIT_MISMATCH"
    assert verify_claim_support("Thời hạn phản hồi là 5 giờ.", "Thời hạn phản hồi là 5 ngày.").reason_code == "CLAIM_UNIT_MISMATCH"

    # Polarity inversion
    r_pol_vi = verify_claim_support(
        "Bài nộp trễ sẽ không bị trừ điểm.",
        "Bài nộp trễ bị trừ điểm.",
    )
    assert not r_pol_vi.supported
    assert r_pol_vi.reason_code == "CLAIM_POLARITY_MISMATCH"

    r_pol_en = verify_claim_support(
        "Late submissions incur no deduction.",
        "Late submissions incur a deduction.",
    )
    assert not r_pol_en.supported
    assert r_pol_en.reason_code == "CLAIM_POLARITY_MISMATCH"

    # Condition reversals
    assert verify_claim_support("Số trang tối thiểu là 12 trang.", "Số trang tối đa là 12 trang.").reason_code == "CLAIM_CONDITION_MISMATCH"
    assert verify_claim_support("Nộp bài sau hạn chót.", "Nộp bài trước hạn chót.").reason_code == "CLAIM_CONDITION_MISMATCH"
    assert verify_claim_support("Báo cáo là mục tùy chọn.", "Báo cáo là yêu cầu bắt buộc.").reason_code == "CLAIM_CONDITION_MISMATCH"
    assert verify_claim_support("Late penalty applies unconditionally.", "Late penalty applies unless prior approval is granted.").reason_code == "CLAIM_CONDITION_MISMATCH"

    # Valid faithful claim passes
    ok = verify_claim_support(
        "Submission needs 12-18 pages recommended; late penalty applies unless prior approval is obtained.",
        "Engineering Report (12-18 pages recommended). Late penalty applies unless prior approval is obtained.",
    )
    assert ok.supported


def test_no_soft_recovery_abstains_when_all_claims_fail(monkeypatch):
    monkeypatch.setattr(settings, "llm_provider", "mock")
    doc_text = "Quy định bảo quản mẫu y tế ở nhiệt độ 2-8 °C trong 24 giờ.\nNhân viên không được tự ý mở thùng lạnh."
    repo = _make_repo_with_chunks([("ColdChain.pdf", "v1.0", "a" * 64, [(1, doc_text)])])

    class BadCitationProvider(LLMProvider):
        def generate_grounded_qa_bundle(self, query, chunks, conversation_history=None):
            return GroundedQABundle(
                answer="Nhiệt độ bảo quản là 2-8 °F và nhân viên được tự ý mở thùng lạnh.",
                claims=[
                    GeneratedClaim(
                        claim_text="Nhiệt độ bảo quản là 2-8 °F.",
                        cited_doc_id="ColdChain.pdf",
                        cited_page=1,
                        evidence_quote="Quy định bảo quản mẫu y tế ở nhiệt độ 2-8 °C trong 24 giờ.",
                    ),
                    GeneratedClaim(
                        claim_text="Nhân viên được tự ý mở thùng lạnh.",
                        cited_doc_id="ColdChain.pdf",
                        cited_page=1,
                        evidence_quote="Nhân viên không được tự ý mở thùng lạnh.",
                    ),
                ],
                abstain=False,
                provider_used="ollama",
            )

    service = QAService(repository=repo, provider=BadCitationProvider())
    res = service.answer_question("Nhiệt độ bảo quản và quy định mở thùng lạnh là gì?")
    assert res["status"] == "ABSTAINED_INSUFFICIENT_EVIDENCE"
    assert res["answer"] is None
    assert res["grounding_score"] == 0.0
    assert res["validated_claims"] == []
    assert len(res["hallucination_flags"]) == 2
    for fl in res["hallucination_flags"]:
        assert fl.verification_status != "VERIFIED_FUZZY"


def test_partial_evidence_prunes_rejected_claims_from_answer(monkeypatch):
    monkeypatch.setattr(settings, "llm_provider", "mock")
    doc_text = (
        "Hạn chót nộp báo cáo là 2026-12-10.\n"
        "Dung lượng tệp tối đa là 25 MB.\n"
        "Mỗi nhóm gồm 3 thành viên."
    )
    repo = _make_repo_with_chunks([("Policy.pdf", "v1.0", "b" * 64, [(1, doc_text)])])

    class MixedProvider(LLMProvider):
        def generate_grounded_qa_bundle(self, query, chunks, conversation_history=None):
            return GroundedQABundle(
                answer="Hạn chót là 2026-12-10, dung lượng tối đa 25 GB và nhóm có 3 thành viên.",
                claims=[
                    GeneratedClaim(
                        claim_text="Hạn chót nộp báo cáo là 2026-12-10.",
                        cited_doc_id="Policy.pdf",
                        cited_page=1,
                        evidence_quote="Hạn chót nộp báo cáo là 2026-12-10.",
                    ),
                    GeneratedClaim(
                        claim_text="Dung lượng tệp tối đa là 25 GB.",
                        cited_doc_id="Policy.pdf",
                        cited_page=1,
                        evidence_quote="Dung lượng tệp tối đa là 25 MB.",
                    ),
                    GeneratedClaim(
                        claim_text="Mỗi nhóm gồm 3 thành viên.",
                        cited_doc_id="Policy.pdf",
                        cited_page=1,
                        evidence_quote="Mỗi nhóm gồm 3 thành viên.",
                    ),
                ],
                abstain=False,
                provider_used="ollama",
            )

    service = QAService(repository=repo, provider=MixedProvider())
    res = service.answer_question("Hạn chót, dung lượng tệp và số thành viên là bao nhiêu?")
    assert res["status"] == "ANSWER_VERIFIED"
    assert res["partial_evidence"] is True
    assert len(res["validated_claims"]) == 2
    assert len(res["hallucination_flags"]) == 1
    assert res["hallucination_flags"][0].verification_status == "CLAIM_UNIT_MISMATCH"
    assert "25 GB" not in (res["answer"] or "")
    assert "2026-12-10" in (res["answer"] or "")
    assert len(res["missing_aspects"]) == 1


def test_provider_isolation_ollama_down_makes_zero_gemini_calls(monkeypatch):
    monkeypatch.setattr(settings, "llm_provider", "ollama")
    monkeypatch.setattr(settings, "gemini_api_key", "AIza-fake-gemini-key")

    called_urls = []

    def fake_get(url, *args, **kwargs):
        called_urls.append(("GET", str(url)))
        raise httpx.ConnectError("Connection refused")

    def fake_post(url, *args, **kwargs):
        called_urls.append(("POST", str(url)))
        raise httpx.ConnectError("Connection refused")

    provider = LLMProvider()
    provider.invalidate_ollama_cache()
    repo = _make_repo_with_chunks([("Guide.pdf", "v1.0", "c" * 64, [(1, "Thời gian thực hành là 90 phút.")])])
    service = QAService(repository=repo, provider=provider)

    with patch("httpx.get", side_effect=fake_get), patch("httpx.post", side_effect=fake_post):
        qa_res = service.answer_question("Thời gian thực hành bao lâu?")
        assert qa_res["status"] == "PROVIDER_ERROR"
        assert qa_res["error_code"] == "PROVIDER_UNAVAILABLE"

        sum_res = service.summarize_document("Guide.pdf")
        assert sum_res["status"] == "PROVIDER_ERROR"
        assert sum_res["error_code"] == "PROVIDER_UNAVAILABLE"

        with pytest.raises(LLMProviderError) as exc_info:
            provider.generate_email_draft("soạn email gửi giảng viên xin xác nhận giờ học", repo.chunks)
        assert exc_info.value.code == "PROVIDER_UNAVAILABLE"

    assert all("generativelanguage.googleapis.com" not in u for _, u in called_urls)
    assert all("AIza" not in u for _, u in called_urls)


def test_gemini_uses_header_not_query_param_and_honors_selected_provider(monkeypatch):
    monkeypatch.setattr(settings, "llm_provider", "gemini")
    monkeypatch.setattr(settings, "gemini_api_key", "secret-key-header-only")

    captured = []

    def fake_post(url, *args, **kwargs):
        captured.append((str(url), dict(kwargs.get("headers") or {}), kwargs.get("json")))
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {
                                    "text": json.dumps(
                                        {
                                            "answer": "Thời gian thực hành là 90 phút.",
                                            "abstain": False,
                                            "citations": [
                                                {
                                                    "doc_id": "Guide.pdf",
                                                    "page": 1,
                                                    "line_start": 1,
                                                    "line_end": 1,
                                                    "claim": "Thời gian thực hành là 90 phút.",
                                                    "excerpt": "Thời gian thực hành là 90 phút.",
                                                }
                                            ],
                                        }
                                    )
                                }
                            ]
                        }
                    }
                ]
            },
        )

    provider = LLMProvider()
    repo = _make_repo_with_chunks([("Guide.pdf", "v1.0", "c" * 64, [(1, "Thời gian thực hành là 90 phút.")])])
    service = QAService(repository=repo, provider=provider)

    with patch("httpx.post", side_effect=fake_post):
        res = service.answer_question("Thời gian thực hành?")

    assert res["status"] == "ANSWER_VERIFIED"
    assert res["provider_used"] == "gemini"
    assert len(captured) == 1
    url, headers, _ = captured[0]
    assert "key=" not in url
    assert headers.get("x-goog-api-key") == "secret-key-header-only"


def test_scoped_summary_vs_full_summary_and_ambiguous_clarification(monkeypatch):
    monkeypatch.setattr(settings, "llm_provider", "mock")
    repo = _make_repo_with_chunks(
        [
            ("DocA.pdf", "v1.0", "d" * 64, [(1, "Chương 2: Kiến trúc dữ liệu gồm 4 tầng xử lý.")]),
            ("DocB.pdf", "v1.0", "e" * 64, [(1, "Chương 2: Quy trình kiểm thử tích hợp.")]),
        ]
    )
    service = QAService(repository=repo, provider=LLMProvider())

    # 1. Ambiguous demonstrative across >1 docs without history
    clar = service.answer_question("Chương đó nói gì vậy?")
    assert clar["status"] == "CLARIFICATION_NEEDED"
    assert clar["answer"] is None

    # 2. Scoped chapter summary stays targeted QA (not SUMMARY_GENERATED of full doc)
    scoped = service.answer_question("Tóm tắt chương 2 trong DocA.pdf", selected_doc_ids=["DocA.pdf"])
    assert scoped["status"] == "ANSWER_VERIFIED"

    # 3. Explicit full document summary triggers SUMMARY_GENERATED
    full_sum = service.answer_question("Tóm tắt toàn bộ DocA.pdf", selected_doc_ids=["DocA.pdf"])
    assert full_sum["status"] == "SUMMARY_GENERATED"
    assert full_sum["answer"]


def test_conflict_disclosure_and_dynamic_suggestions_and_long_doc_batches(monkeypatch):
    monkeypatch.setattr(settings, "llm_provider", "mock")
    pages_long = [(p, f"Mục {p}: Tiêu chuẩn kiểm tra vận hành bước {p} yêu cầu 5 phút.") for p in range(1, 13)]
    repo = _make_repo_with_chunks(
        [
            ("SLA_2025.pdf", "v1.0", "f" * 64, [(1, "Thời gian phản hồi tối đa là 15 phút trong ngày làm việc.")]),
            ("SLA_2026.pdf", "v2.0", "0" * 64, [(1, "Thời gian phản hồi tối đa là 30 phút trong ngày làm việc.")]),
            ("Ops_Handbook.pdf", "v1.0", "1" * 64, pages_long),
        ]
    )
    service = QAService(repository=repo, provider=LLMProvider())

    # 1. Conflict disclosure across sources/versions
    res_cf = service.answer_question(
        "Thời gian phản hồi tối đa là bao nhiêu?",
        selected_doc_ids=["SLA_2025.pdf", "SLA_2026.pdf"],
    )
    assert res_cf["status"] == "ANSWER_VERIFIED"
    assert len(res_cf["conflicts"]) >= 1
    assert "mâu thuẫn" in (res_cf["answer"] or "").lower()

    # 2. Dynamic suggestions have ZERO hardcoded math/sorting/lab06 strings
    for s in res_cf["suggested_questions"]:
        low = s.lower()
        assert "sắp xếp" not in low
        assert "lab 06" not in low
        assert "phương trình" not in low

    # One document-level synthesis sees both ends and rejects invented or empty evidence.
    monkeypatch.setattr(settings, "llm_provider", "ollama")

    class CountingProvider(LLMProvider):
        def __init__(self):
            super().__init__()
            self.seen_pages = []

        def generate_summary(self, doc_name, chunks):
            pages = sorted({c.page_number for c in chunks})
            self.seen_pages.append(pages)
            fact = {"text": chunks[0].text, "source": "S1", "quote": chunks[0].text}
            return json.dumps({"points": [
                fact, fact, {"text": "[Trang 1, Dòng 1-2]:", "source": "S1", "quote": chunks[0].text},
                {"text": "Invented finding.", "source": "S999"},
            ]})

    cp = CountingProvider()
    long_service = QAService(repository=repo, provider=cp)
    res_long = long_service.summarize_document("Ops_Handbook.pdf")
    assert res_long["status"] == "SUMMARY_GENERATED"
    assert len(cp.seen_pages) == 1
    assert cp.seen_pages[0][0] == 1 and cp.seen_pages[0][-1] == 12
    assert len(res_long["validated_claims"]) == 1
    assert res_long["answer"].count("Tiêu chuẩn kiểm tra") == 1
    assert "Invented" not in res_long["answer"]


def test_fragmented_pdf_uses_visual_lines_and_old_imports_keep_citation_coordinates():
    lines = ["Reviewing the evidence for the proposed system."] * 8
    fragmented = "\n\n".join(" ".join(lines).split())
    service = DocumentService(repository=WorkspaceRepository())
    with patch("backend.services.document_service.pypdf.PdfReader") as reader:
        page = Mock()
        page.extract_text.side_effect = [fragmented, "\n".join(lines)]
        reader.return_value.pages = [page]
        assert service.parse_pdf_pages("report.pdf", b"pdf") == [(1, "\n".join(lines))]
        page.extract_text.assert_called_with(extraction_mode="layout")

    old_chunks = service.build_page_chunks("report", "report.pdf", 1, fragmented, "v1", "h")
    spans = summary_evidence(representative_passages(old_chunks))
    assert spans
    for span in spans:
        assert " ".join(span.text.split()) in " ".join(lines)
        original = fragmented.splitlines()[span.start_line - 1:span.end_line]
        assert span.text == "\n".join(original)


def test_unaccented_summary_routing_and_line_prefix_excerpt_cleanup(monkeypatch):
    assert _is_full_document_summary_request("Tom tat toan bo Guide.pdf") is True
    assert _is_full_document_summary_request("tong quan tai lieu nay") is True
    assert _is_full_document_summary_request("Tom tat chuong 2 Guide.pdf") is False

    # R2 verifier treats Vietnamese prose dates equivalently to ISO dates while still catching wrong dates
    assert verify_claim_support(
        "Hạn nộp là ngày 15 tháng 12 năm 2026 trừ khi được gia hạn trước.",
        "Submission deadline is 2026-12-15 unless prior extension is approved.",
    ).supported is True
    assert verify_claim_support(
        "Hạn nộp là ngày 16 tháng 12 năm 2026 trừ khi được gia hạn trước.",
        "Submission deadline is 2026-12-15 unless prior extension is approved.",
    ).reason_code == "CLAIM_NUMERIC_MISMATCH"

    monkeypatch.setattr(settings, "llm_provider", "ollama")
    monkeypatch.setattr(settings, "ollama_model", "qwen2.5:3b")

    chunks = [
        DocumentChunk(
            chunk_id="c1",
            doc_id="Guide.pdf",
            doc_name="Guide.pdf",
            page_number=1,
            start_line=2,
            end_line=2,
            doc_version="v1.0",
            doc_hash="e" * 64,
            text="Hạn nộp báo cáo là 2026-12-15 trừ khi được gia hạn trước.",
        )
    ]

    def fake_post(url, *args, **kwargs):
        if str(url).endswith("/api/tags"):
            return httpx.Response(200, json={"models": [{"name": "qwen2.5:3b"}]})
        return httpx.Response(
            200,
            json={
                "response": json.dumps(
                    {
                        "abstain": False,
                        "answer": "Hạn nộp là 2026-12-15 trừ khi được gia hạn trước [Guide.pdf, Trang 1, Dòng 2-2].",
                        "citations": [
                            {
                                "claim": "Hạn nộp báo cáo là 2026-12-15 trừ khi được gia hạn trước.",
                                "doc_id": "Guide.pdf",
                                "page": 1,
                                "line_start": 2,
                                "line_end": 2,
                                "excerpt": "[Dòng 2] Hạn nộp báo cáo là 2026-12-15 trừ khi được gia hạn trước.",
                            }
                        ],
                    }
                )
            },
        )

    provider = LLMProvider()
    provider.invalidate_ollama_cache()
    with patch("httpx.get", side_effect=fake_post), patch("httpx.post", side_effect=fake_post):
        bundle = provider.generate_grounded_qa_bundle("Hạn nộp là khi nào?", chunks)

    assert len(bundle.claims) == 1
    assert bundle.claims[0].evidence_quote == "Hạn nộp báo cáo là 2026-12-15 trừ khi được gia hạn trước."
