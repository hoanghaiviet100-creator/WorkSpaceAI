import json
import re
import unicodedata
from typing import Any, Dict, List, Optional, Sequence, Tuple
from backend.algorithms.citation_verifier import (
    CitationClaim,
    CitationVerificationResult as AlgoVerificationResult,
    _extract_dates,
    _extract_nums_and_units,
    verify_citations,
    verify_claim_support,
)
from backend.core.config import settings
from backend.core.schemas import CitationVerificationResult, DocumentChunk, GeneratedClaim, RouteType
from backend.providers.embedding_provider import embedding_provider
from backend.providers.llm_provider import LLMProvider, LLMProviderError, llm_provider
from backend.services.summary_context import representative_passages, summary_anchor, summary_evidence
from backend.repositories.workspace_repository import WorkspaceRepository, workspace_repository


def claim_schema_to_algorithm(claim: GeneratedClaim) -> CitationClaim:
    """Adapts a Pydantic GeneratedClaim into a pure stdlib CitationClaim."""
    return CitationClaim(
        claim_text=claim.claim_text,
        cited_doc_id=claim.cited_doc_id,
        cited_page=claim.cited_page,
        evidence_quote=claim.evidence_quote,
        verification_status=claim.verification_status,
        cited_start_line=claim.cited_start_line,
        cited_end_line=claim.cited_end_line,
        doc_version=claim.doc_version,
        doc_hash=claim.doc_hash,
        match_score=claim.match_score,
        matched_span=claim.matched_span,
    )


def claim_algorithm_to_schema(
    claim: CitationClaim,
    *,
    section: Optional[str] = None,
) -> GeneratedClaim:
    """Adapts a pure stdlib CitationClaim into a Pydantic GeneratedClaim."""
    evidence_span = None
    if claim.verification_status in ("VERIFIED_EXACT", "VERIFIED_FUZZY"):
        evidence_span = {
            "doc_id": claim.cited_doc_id,
            "page": claim.cited_page,
            "start_line": claim.cited_start_line,
            "end_line": claim.cited_end_line,
            "quote": claim.evidence_quote,
            "matched_span": claim.matched_span,
            "match_score": claim.match_score,
            "doc_version": claim.doc_version,
            "doc_hash": claim.doc_hash,
        }
    return GeneratedClaim(
        claim_text=claim.claim_text,
        section=section,
        cited_doc_id=claim.cited_doc_id,
        cited_page=claim.cited_page,
        evidence_quote=claim.evidence_quote,
        verification_status=claim.verification_status,
        cited_start_line=claim.cited_start_line,
        cited_end_line=claim.cited_end_line,
        doc_version=claim.doc_version,
        doc_hash=claim.doc_hash,
        match_score=claim.match_score,
        matched_span=claim.matched_span,
        evidence_span=evidence_span,
    )


def verification_result_to_schema(
    result: AlgoVerificationResult,
    sections: Optional[Sequence[Optional[str]]] = None,
) -> CitationVerificationResult:
    """Adapts pure stdlib CitationVerificationResult into Pydantic CitationVerificationResult."""
    sec_list = list(sections or [])
    # Map by claim_text + cited_doc_id + cited_page when lengths differ across validated/flagged
    sec_by_key: Dict[Tuple[str, str, int], Optional[str]] = {}
    return CitationVerificationResult(
        validated_claims=[
            claim_algorithm_to_schema(
                c,
                section=sec_by_key.get((c.claim_text, c.cited_doc_id, c.cited_page)),
            )
            for c in result.validated_claims
        ],
        hallucination_flags=[
            claim_algorithm_to_schema(
                c,
                section=sec_by_key.get((c.claim_text, c.cited_doc_id, c.cited_page)),
            )
            for c in result.hallucination_flags
        ],
        grounding_score=result.grounding_score,
    )


REFERENCE_PRONOUNS = {
    "nó", "đó", "này", "trên", "ở trên", "cái này", "điều này",
    "thứ này", "vậy còn", "thế còn", "còn", "chi tiết hơn", "rõ hơn", "nói thêm",
    "it", "this", "that", "these", "those", "they", "them",
    "above", "mentioned", "tell me more",
}

_AMBIGUOUS_REF_RE = re.compile(
    r"\b(?:chương\s+(?:đó|này|kia)|phần\s+(?:đó|này|kia)|mục\s+(?:đó|này|kia)|"
    r"tài\s+liệu\s+(?:đó|kia)|file\s+(?:đó|kia)|that\s+(?:chapter|section|document|file))\b",
    re.IGNORECASE,
)


def expand_contextual_query(query: str, history: Optional[List[Dict[str, str]]]) -> str:
    """
    R1/R5 Deterministic Contextual Query Expansion.
    Expands with previous context ONLY IF:
    1. Query contains genuine anaphoric reference pronouns/phrases.
    2. OR query is an incomplete fragment (< 4 words) lacking standalone subject and question word.
    """
    if not history:
        return query

    tokens = re.findall(r"\w+", query.lower())
    q_clean = query.strip().lower()

    has_pronoun = bool(set(tokens) & REFERENCE_PRONOUNS) or any(
        phrase in q_clean
        for phrase in [
            "ở trên", "cái này", "điều này", "vậy còn", "thế còn",
            "chi tiết hơn", "nói thêm", "rõ hơn", "mục đó", "chương đó", "phần đó",
        ]
    )
    is_follow_up = q_clean.startswith(("còn ", "thế còn ", "vậy còn ", "thế ", "vậy "))
    is_short_fragment = len(tokens) <= 3 and not any(
        w in q_clean for w in ["ai", "gì", "nào", "sao", "đâu", "khi"]
    )

    if not (has_pronoun or is_follow_up or is_short_fragment):
        return query

    for turn in reversed(history):
        if turn.get("role") == "user" and turn.get("content"):
            last_user_query = turn["content"].strip()
            if last_user_query.lower() != query.lower().strip():
                return f"{last_user_query} {query.strip()}".strip()

    return query


def align_claim_to_chunks(claim: GeneratedClaim, chunks: List[DocumentChunk]) -> GeneratedClaim:
    """
    Step 2.5: Snaps exact or punctuation-normalized substring matches to physical coordinates
    without fabricating fuzzy evidence quotes or bypassing R2 verification.
    """
    if not chunks:
        return claim

    quote_clean = claim.evidence_quote.strip().lower()
    if not quote_clean:
        return claim

    # 1. Exact substring match in retrieved candidate chunks
    preferred = sorted(
        chunks,
        key=lambda ch: (
            ch.doc_id.lower() == claim.cited_doc_id.lower(),
            ch.page_number == claim.cited_page,
        ),
        reverse=True,
    )
    for chunk in preferred:
        chunk_text_lower = chunk.text.lower()
        if quote_clean in chunk_text_lower:
            preceding_text = chunk_text_lower.split(quote_clean, 1)[0]
            start_offset = preceding_text.count("\n")
            quote_lines = quote_clean.count("\n")

            base_line = chunk.start_line if chunk.start_line is not None else 1
            actual_start_line = base_line + start_offset
            actual_end_line = actual_start_line + quote_lines

            return GeneratedClaim(
                claim_text=claim.claim_text,
                section=claim.section,
                cited_doc_id=chunk.doc_id,
                cited_page=chunk.page_number,
                cited_start_line=actual_start_line,
                cited_end_line=actual_end_line,
                doc_version=chunk.doc_version,
                doc_hash=chunk.doc_hash,
                evidence_quote=claim.evidence_quote,
                verification_status=claim.verification_status,
            )

    # 2. Punctuation-stripped substring match (keeps original evidence_quote verbatim check via R2)
    q_norm = re.sub(r"[^\w\s]", "", quote_clean).strip()
    if len(q_norm) >= 12:
        for chunk in preferred:
            c_norm = re.sub(r"[^\w\s]", "", chunk.text.lower())
            if q_norm in c_norm:
                lines = chunk.text.splitlines()
                best_l = 0
                max_w = 0
                q_words = set(q_norm.split())
                for l_idx, l in enumerate(lines):
                    common_w = len(q_words.intersection(set(re.sub(r"[^\w\s]", "", l.lower()).split())))
                    if common_w > max_w:
                        max_w = common_w
                        best_l = l_idx

                base_line = chunk.start_line if chunk.start_line is not None else 1
                return GeneratedClaim(
                    claim_text=claim.claim_text,
                    section=claim.section,
                    cited_doc_id=chunk.doc_id,
                    cited_page=chunk.page_number,
                    cited_start_line=base_line + best_l,
                    cited_end_line=base_line + best_l + quote_clean.count("\n"),
                    doc_version=chunk.doc_version,
                    doc_hash=chunk.doc_hash,
                    evidence_quote=claim.evidence_quote,
                    verification_status=claim.verification_status,
                )

    return claim


def resolve_summary_target(
    query: str,
    repository: WorkspaceRepository,
    selected_doc_ids: Optional[List[str]] = None,
) -> Optional[str]:
    """
    Identifies which document the user wants to summarize.
    Handles filenames with/without extensions, spaces vs underscores, and selected_doc_ids.
    """
    q_lower = query.lower().strip()
    q_norm = re.sub(r"[\W_]+", " ", q_lower).strip()

    all_docs = repository.list_documents()
    if not all_docs:
        if repository.chunks:
            seen_ids = set()
            docs_from_chunks = []
            for c in repository.chunks:
                if c.doc_id not in seen_ids:
                    seen_ids.add(c.doc_id)
                    docs_from_chunks.append({"doc_id": c.doc_id, "doc_name": c.doc_name})
            all_docs = docs_from_chunks
        else:
            return None

    for d in all_docs:
        d_name = d.get("doc_name") or d.get("doc_id") or ""
        d_id = d.get("doc_id") or ""
        d_stem = d_name.rsplit(".", 1)[0].lower() if "." in d_name else d_name.lower()
        d_id_stem = d_id.rsplit(".", 1)[0].lower() if "." in d_id else d_id.lower()
        d_norm = re.sub(r"[\W_]+", " ", d_stem).strip()

        if d_name.lower() in q_lower or d_id.lower() in q_lower:
            return d_name
        if len(d_stem) >= 3 and d_stem in q_lower:
            return d_name
        if len(d_id_stem) >= 3 and d_id_stem in q_lower:
            return d_name
        if len(d_norm) >= 3 and (d_norm in q_norm or d_norm.replace(" ", "") in q_norm.replace(" ", "")):
            return d_name

    if selected_doc_ids:
        for sel_id in selected_doc_ids:
            for d in all_docs:
                if d.get("doc_id") == sel_id or d.get("doc_name") == sel_id:
                    return d.get("doc_name", sel_id)
        return selected_doc_ids[0]

    if all_docs:
        return all_docs[-1].get("doc_name") or all_docs[-1].get("doc_id")

    return None


def _fold_vi_ascii(text: str) -> str:
    """Fold Vietnamese diacritics to lowercase ASCII for accent-insensitive routing."""
    decomposed = unicodedata.normalize("NFD", text.replace("đ", "d").replace("Đ", "D"))
    stripped = "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")
    return re.sub(r"\s+", " ", stripped.lower()).strip()


def _is_full_document_summary_request(query: str) -> bool:
    """
    Distinguishes full-document summary requests from chapter/section summaries
    or specific questions mentioning words like 'summary' or 'overview'.
    Handles both accented and unaccented Vietnamese plus English phrasing.
    """
    q_folded = _fold_vi_ascii(query)
    summary_keywords = (
        "tom tat", "summarize", "tong quan", "tom luoc", "summary", "review file", "overview",
        "noi ve gi", "ve cai gi", "ve dieu gi", "noi dung gi", "noi dung chinh", "noi dung cua file",
        "noi dung cua tai lieu", "tai lieu nay noi gi", "file nay co gi", "file nay viet gi",
        "chu de la gi", "chu de cua file", "gioi thieu ve file", "khai quat",
        "what is this file about", "what is this document about", "what does this file say",
    )
    if not any(w in q_folded for w in summary_keywords):
        return False

    # Section / chapter / page scoped summaries stay in targeted retrieval QA
    scoped_section_patterns = (
        r"\b(?:chuong|phan|muc|chapter|section|part|trang|page)\s+\w+",
        r"\btrong\s+(?:summary|tong\s+quan)\b",
        r"\b(?:so\s+sanh|compare)\b",
    )
    if any(re.search(pat, q_folded) for pat in scoped_section_patterns):
        return False

    return True


def _best_matching_chunk(text: str, chunks: List[DocumentChunk]) -> DocumentChunk:
    """Finds the chunk whose text has the highest token/page match for a summary section."""
    candidates = chunks
    # Check explicit [Trang X] marker in text first, then disambiguate among chunks on that page
    page_match = re.search(r"(?:Trang|Page)\s+(\d+)", text, re.IGNORECASE)
    if page_match:
        target_p = int(page_match.group(1))
        page_candidates = [c for c in chunks if c.page_number == target_p]
        if page_candidates:
            candidates = page_candidates

    t_tokens = set(re.findall(r"\w+", text.lower()))
    best_chunk = candidates[0]
    best_score = -1
    for c in candidates:
        c_tokens = set(re.findall(r"\w+", c.text.lower()))
        overlap = len(t_tokens & c_tokens)
        if overlap > best_score:
            best_score = overlap
            best_chunk = c
    return best_chunk


def _best_quote_line(claim_text: str, chunk: DocumentChunk) -> str:
    """Picks the contiguous chunk line(s) matching `claim_text` for exact R2 quote verification."""
    non_empty = [ln.strip() for ln in chunk.text.splitlines() if ln.strip()]
    if not non_empty:
        return chunk.text[:160]
    cleaned_claim = re.sub(r"\[[^\]]*\]", " ", claim_text)
    c_tokens = set(re.findall(r"\w+", cleaned_claim.lower()))
    if len(non_empty) > 1 and len(c_tokens) > 8:
        # Check if multiple lines from this chunk appear in the claim (e.g., multi-line theme summary)
        matched_lines = [
            ln for ln in non_empty
            if len(c_tokens & set(re.findall(r"\w+", ln.lower()))) >= max(2, len(re.findall(r"\w+", ln.lower())) // 2)
        ]
        if len(matched_lines) >= 2 and chunk.text.strip() in chunk.text:
            joined = "\n".join(matched_lines)
            if joined in chunk.text:
                return joined
    return max(
        non_empty,
        key=lambda ln: len(c_tokens & set(re.findall(r"\w+", ln.lower()))),
    )


def parse_summary_points(summary: str, passages: list[DocumentChunk]) -> list[GeneratedClaim]:
    """Bind each proposed sentence to an exact span in its named passage."""
    try:
        data = json.loads(summary)
    except ValueError:
        data = None
    if not isinstance(data, dict) or not isinstance(data.get("points"), list):
        raise LLMProviderError("PROVIDER_INVALID_RESPONSE", "Mô hình trả về bản tóm tắt sai định dạng.")

    claims = []
    seen = set()
    sources = {f"S{i}": chunk for i, chunk in enumerate(passages, 1)}
    # A model can skip the purpose and conclusions even when the author labels
    # them explicitly. Keep up to four of those short, verbatim statements.
    anchors = [key for key, c in sources.items() if summary_anchor(c, passages[0].page_number)][:4]
    candidates = [{"text": " ".join(sources[k].text.split()).lstrip("●• "), "source": k} for k in anchors]
    for item in data["points"]:
        if not isinstance(item, dict) or not all(isinstance(item.get(k), str) for k in ("text", "source")):
            continue
        if item["source"].strip() not in anchors:
            candidates.append(item)
    for item in candidates:
        text = " ".join(item["text"].split())
        key = text.casefold().strip(" .")
        chunk = sources.get(item["source"].strip())
        source_key = (key, item["source"].strip())
        if not chunk or source_key in seen or not re.search(r"[^\W\d_]", text):
            continue
        if re.fullmatch(r"[\s\W]*(?:Trang|Page)\s+\d+[\s\W]*(?:(?:Dòng|Lines?)\s+[\d\W]+)?", text, re.I):
            continue
        terms = set(re.findall(r"\w+", key))
        source_terms = set(re.findall(r"\w+", chunk.text.casefold()))
        if len(terms & source_terms) < min(3, len(terms)):
            continue
        seen.add(source_key)
        claims.append(GeneratedClaim(
            claim_text=text, evidence_quote=chunk.text, cited_doc_id=chunk.doc_id,
            cited_page=chunk.page_number, cited_start_line=chunk.start_line,
            cited_end_line=chunk.end_line,
            doc_version=chunk.doc_version, doc_hash=chunk.doc_hash,
        ))
    return sorted(claims, key=lambda c: (c.cited_page, c.cited_start_line or 1))


def parse_summary_into_section_claims(
    summary_text: str, chunks: List[DocumentChunk]
) -> List[GeneratedClaim]:
    """
    Parses a summary into section/bullet claims mapped to best-matching source chunks.
    Leaves verification_status="UNVERIFIED" so the R2 verifier owns every verdict.
    """
    if not chunks:
        return []

    claims: List[GeneratedClaim] = []
    norm_summary = re.sub(r"\s*(#{2,4}\s+)", r"\n\n\1", summary_text.strip())
    raw_sections = re.split(r"\n(?=#{2,4}\s+)", norm_summary.strip())

    parsed_sections: List[Tuple[str, str]] = []
    for s in raw_sections:
        lines = s.strip().split("\n", 1)
        header = re.sub(r"^#{2,4}\s+", "", lines[0]).strip()
        body = lines[1].strip() if len(lines) > 1 else ""
        if not body or any(header.startswith(p) for p in ["📄", "📚", "📊", "Tóm tắt", "Cẩm nang"]):
            continue
        parsed_sections.append((header, body))

    if parsed_sections:
        for clean_header, clean_body in parsed_sections:
            # Extract per-line citations when bullets carry [Trang X] markers
            bullets = [ln.strip() for ln in clean_body.splitlines() if ln.strip()]
            multi_page_bullets = [
                b for b in bullets if re.search(r"\[(?:Trang|Page)\s+\d+", b, re.IGNORECASE)
            ]
            if multi_page_bullets:
                for b in multi_page_bullets:
                    chunk = _best_matching_chunk(b, chunks)
                    claims.append(
                        GeneratedClaim(
                            section=clean_header,
                            claim_text=b,
                            cited_doc_id=chunk.doc_id,
                            cited_page=chunk.page_number,
                            cited_start_line=chunk.start_line,
                            cited_end_line=chunk.end_line,
                            doc_version=chunk.doc_version,
                            doc_hash=chunk.doc_hash,
                            evidence_quote=_best_quote_line(b, chunk),
                        )
                    )
            else:
                chunk = _best_matching_chunk(f"{clean_header}\n{clean_body}", chunks)
                claims.append(
                    GeneratedClaim(
                        section=clean_header,
                        claim_text=clean_body,
                        cited_doc_id=chunk.doc_id,
                        cited_page=chunk.page_number,
                        cited_start_line=chunk.start_line,
                        cited_end_line=chunk.end_line,
                        doc_version=chunk.doc_version,
                        doc_hash=chunk.doc_hash,
                        evidence_quote=_best_quote_line(clean_body, chunk),
                    )
                )

    if not claims:
        for c in chunks[:4]:
            if c.text.strip():
                claims.append(
                    GeneratedClaim(
                        section=f"Trang {c.page_number}",
                        claim_text=c.text.strip(),
                        cited_doc_id=c.doc_id,
                        cited_page=c.page_number,
                        cited_start_line=c.start_line,
                        cited_end_line=c.end_line,
                        doc_version=c.doc_version,
                        doc_hash=c.doc_hash,
                        evidence_quote=_best_quote_line(c.text, c),
                    )
                )

    return claims


def generate_suggested_prompts(
    doc_name: str,
    claims: Optional[List[GeneratedClaim]] = None,
    query: Optional[str] = None,
    context_chunks: Optional[List[DocumentChunk]] = None,
) -> List[str]:
    """
    Generates 2–3 contextual follow-up questions strictly grounded in the actual
    documents/chunks in scope (never using hardcoded unrelated academic/demo topics).
    """
    source_texts: List[str] = []
    if context_chunks:
        source_texts.extend(c.text for c in context_chunks if c.text.strip())
    elif claims:
        source_texts.extend(c.evidence_quote for c in claims if c.evidence_quote.strip())
        source_texts.extend(c.claim_text for c in claims if c.claim_text.strip())

    corpus = "\n".join(source_texts)
    q_lower = (query or "").lower()
    suggestions: List[str] = []

    def _add(q_text: str) -> None:
        cleaned = " ".join(q_text.split()).strip()
        if not cleaned or cleaned.lower() == q_lower:
            return
        if cleaned.lower() not in {s.lower() for s in suggestions}:
            suggestions.append(cleaned)

    # Extract concrete headings / labeled topics from source text
    for line in corpus.splitlines():
        line_s = line.strip()
        if not line_s or len(line_s) > 110:
            continue
        heading_match = re.match(r"^(?:#{1,4}\s+|([A-ZÀ-Ỹ][A-Za-zÀ-ỹ0-9\s\-/&]{3,50})\s*:)", line_s)
        if heading_match:
            topic = (heading_match.group(1) or re.sub(r"^#{1,4}\s+", "", line_s)).strip(" :-")
            if topic and topic.lower() not in q_lower and len(topic) >= 4:
                _add(f"Chi tiết về {topic} trong {doc_name} là gì?")
                if len(suggestions) >= 2:
                    break

    # Extract quantitative/deadline topics if present in source
    if _extract_dates(corpus) and not any(w in q_lower for w in ["ngày", "hạn", "deadline", "date"]):
        _add(f"Các mốc thời gian và hạn chót được nêu trong {doc_name} là gì?")

    nums, units = _extract_nums_and_units(corpus)
    if (nums or units) and not any(w in q_lower for w in ["bao nhiêu", "điểm", "trang", "tỷ lệ", "how many"]):
        _add(f"Các yêu cầu định lượng hoặc ngưỡng thông số trong {doc_name} gồm những gì?")

    # Extract rule / condition follow-up if conditional language exists in source
    if re.search(r"\b(?:nếu|chỉ khi|trừ khi|điều kiện|bắt buộc|if|unless|must|required)\b", corpus, re.IGNORECASE):
        if not any(w in q_lower for w in ["điều kiện", "ngoại lệ", "condition", "exception"]):
            _add(f"Những điều kiện áp dụng hoặc ngoại lệ nào cần lưu ý trong {doc_name}?")

    if len(suggestions) < 3:
        _add(f"Tóm tắt các ý trọng tâm của {doc_name}.")
    if len(suggestions) < 3:
        _add(f"Liệt kê các yêu cầu hoặc hạng mục chính được nhắc tới trong {doc_name}.")

    return suggestions[:3]


def _detect_source_conflicts(chunks: List[DocumentChunk]) -> List[Dict[str, Any]]:
    """
    Detects potential factual conflicts (e.g. differing dates or numeric quantities for the
    same unit/topic) across distinct documents or document versions in retrieved chunks.
    """
    if len(chunks) < 2:
        return []

    stopwords = {
        "the", "and", "for", "with", "that", "this", "from", "của", "và", "các",
        "những", "trong", "cho", "là", "có", "với", "tại", "được", "này", "đó",
    }
    conflicts: List[Dict[str, Any]] = []
    seen_pairs = set()

    for i in range(len(chunks)):
        ci = chunks[i]
        di = _extract_dates(ci.text)
        _, ui = _extract_nums_and_units(ci.text)
        ti = {w for w in re.findall(r"\w{3,}", ci.text.lower()) if w not in stopwords}
        for j in range(i + 1, len(chunks)):
            cj = chunks[j]
            if ci.doc_id == cj.doc_id and ci.doc_version == cj.doc_version and ci.page_number == cj.page_number:
                continue
            dj = _extract_dates(cj.text)
            _, uj = _extract_nums_and_units(cj.text)
            tj = {w for w in re.findall(r"\w{3,}", cj.text.lower()) if w not in stopwords}
            shared_terms = ti & tj
            if len(shared_terms) < 2:
                continue

            date_diff = bool(di and dj and di != dj)
            unit_diff = False
            for num_i, u_set_i in ui.items():
                for num_j, u_set_j in uj.items():
                    if (u_set_i & u_set_j) and num_i != num_j:
                        unit_diff = True
                        break
                if unit_diff:
                    break

            if date_diff or unit_diff:
                pair_key = tuple(sorted([(ci.doc_id, ci.page_number), (cj.doc_id, cj.page_number)]))
                if pair_key in seen_pairs:
                    continue
                seen_pairs.add(pair_key)
                conflicts.append({
                    "topic": ", ".join(sorted(shared_terms)[:4]),
                    "positions": [
                        {
                            "doc_id": ci.doc_id,
                            "doc_version": ci.doc_version,
                            "page": ci.page_number,
                            "line_start": ci.start_line,
                            "line_end": ci.end_line,
                            "quote": ci.text.strip(),
                        },
                        {
                            "doc_id": cj.doc_id,
                            "doc_version": cj.doc_version,
                            "page": cj.page_number,
                            "line_start": cj.start_line,
                            "line_end": cj.end_line,
                            "quote": cj.text.strip(),
                        },
                    ],
                })
    return conflicts


class QAService:
    """Nghiệp vụ Q&A có đối soát trích dẫn (Grounded Q&A with 2-stage R2 Verification)."""

    def __init__(
        self,
        repository: Optional[WorkspaceRepository] = None,
        provider: Optional[LLMProvider] = None,
        embed_provider: Optional[Any] = None,
    ) -> None:
        self.repository = repository or workspace_repository
        self.provider = provider or llm_provider
        self.embed_provider = embed_provider or embedding_provider
        if getattr(self.repository, "_embed_fn", None) is None:
            embed_fn = self.embed_provider.get_embed_fn()
            if embed_fn is not None:
                self.repository.set_embed_fn(embed_fn)

    def _verify_claims_two_stage(
        self,
        candidates: List[GeneratedClaim],
        page_lookup: Dict[Tuple[str, int], Dict[str, Any]],
        match_threshold: float,
    ) -> Tuple[List[GeneratedClaim], List[GeneratedClaim], float]:
        """
        Stage 1: Verify quote existence, page/line bounds, version and hash via `verify_citations()`.
        Stage 2: Verify numeric, unit, polarity, and condition support via `verify_claim_support()`.
        """
        if not candidates:
            return [], [], 0.0

        section_map: Dict[Tuple[str, str, int, str], Optional[str]] = {
            (c.claim_text, c.cited_doc_id, c.cited_page, c.evidence_quote): c.section
            for c in candidates
        }
        algo_claims = [claim_schema_to_algorithm(c) for c in candidates]
        cit_res = verify_citations(algo_claims, page_lookup, theta_match=match_threshold)

        verified_claims: List[GeneratedClaim] = []
        flagged_claims: List[GeneratedClaim] = [
            claim_algorithm_to_schema(
                fc,
                section=section_map.get((fc.claim_text, fc.cited_doc_id, fc.cited_page, fc.evidence_quote)),
            )
            for fc in cit_res.hallucination_flags
        ]

        for vc in cit_res.validated_claims:
            sec = section_map.get((vc.claim_text, vc.cited_doc_id, vc.cited_page, vc.evidence_quote))
            # Check claim support directly against the verified cited quote
            support = verify_claim_support(vc.claim_text, vc.evidence_quote)
            schema_claim = claim_algorithm_to_schema(vc, section=sec)
            if support.supported:
                verified_claims.append(schema_claim)
            else:
                rejected = schema_claim.model_copy(
                    update={
                        "verification_status": support.reason_code or "CLAIM_UNSUPPORTED_BY_QUOTE",
                        "evidence_span": None,
                    }
                )
                flagged_claims.append(rejected)

        grounding_score = round(len(verified_claims) / max(1, len(candidates)), 4)
        return verified_claims, flagged_claims, grounding_score

    def summarize_document(
        self,
        doc_id: str,
        selected_doc_ids: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """Summarizes a specific document in scope, covering long documents hierarchically and verifying claims."""
        chunks = self.repository.get_document_chunks(doc_id)
        if not chunks:
            clean_id = doc_id.lower().replace(".pdf", "").replace(".txt", "").replace(".csv", "").strip()
            chunks = [
                c for c in self.repository.chunks
                if doc_id.lower() in c.doc_id.lower()
                or doc_id.lower() in c.doc_name.lower()
                or clean_id in c.doc_id.lower()
                or clean_id in c.doc_name.lower()
            ]
        if selected_doc_ids is not None:
            allowed = {d.strip().lower() for d in selected_doc_ids}
            chunks = [
                c for c in chunks
                if c.doc_id.lower() in allowed or c.doc_name.lower() in allowed
            ]
        if not chunks:
            return {
                "route": RouteType.QA_FLOW,
                "status": "DOCUMENT_NOT_FOUND",
                "message": f"Không tìm thấy tài liệu `{doc_id}` trong phạm vi đã chọn để tóm tắt.",
                "answer": None,
                "summary": "",
                "grounding_score": 0.0,
                "validated_claims": [],
                "hallucination_flags": [],
            }

        doc_name = chunks[0].doc_name
        mode = self.provider.active_provider_mode()
        model_summary = mode in ("ollama", "gemini")
        unread_note = ""
        try:
            if model_summary:
                passages = summary_evidence(representative_passages(chunks))
                summary_text = self.provider.generate_summary(doc_name, passages)
                raw_section_claims = parse_summary_points(summary_text, passages)
                sampled_pages = {c.page_number for c in passages}
                page_count = len({c.page_number for c in chunks})
                if len(sampled_pages) < page_count:
                    unread_note = f"\n\nTóm tắt dựa trên các đoạn đại diện ở {len(sampled_pages)}/{page_count} trang có văn bản."
            else:
                summary_text = self.provider.generate_summary(doc_name, chunks)
                raw_section_claims = parse_summary_into_section_claims(summary_text, chunks)
        except LLMProviderError as exc:
            return {
                "route": RouteType.QA_FLOW,
                "status": "PROVIDER_ERROR",
                "error_code": exc.code,
                "message": exc.message,
                "answer": None,
                "summary": "",
                "citations": [],
                "dense_available": getattr(self.repository, "dense_available", False),
                "validated_claims": [],
                "hallucination_flags": [],
                "grounding_score": 0.0,
            }

        verified_claims, flagged_claims, grounding_score = self._verify_claims_two_stage(
            raw_section_claims,
            self.repository.build_page_lookup(),
            settings.theta_match,
        )

        if not verified_claims:
            return {
                "route": RouteType.QA_FLOW,
                "status": "ABSTAINED_INSUFFICIENT_EVIDENCE",
                "doc_name": doc_name,
                "message": f"Không thể xác minh nội dung tóm tắt cho `{doc_name}` đối với nguồn gốc.",
                "answer": None,
                "summary": "",
                "citations": [],
                "grounding_score": 0.0,
                "validated_claims": [],
                "hallucination_flags": flagged_claims,
            }

        # Rebuild verified summary grouped by section if any claims were rejected
        final_summary = summary_text
        partial_evidence = bool(flagged_claims)
        missing_aspects: List[str] = []
        if model_summary:
            # An unsupported reference must not hide a later, valid citation
            # for the same sentence. Deduplicate the prose after verification.
            unique_claims = {}
            for claim in verified_claims:
                unique_claims.setdefault(claim.claim_text.casefold().strip(" ."), claim)
            verified_claims = list(unique_claims.values())
            final_summary = "\n\n".join(c.claim_text for c in verified_claims) + unread_note
        elif partial_evidence:
            grouped_sections: Dict[str, List[str]] = {}
            for c in verified_claims:
                sec_key = c.section or ""
                grouped_sections.setdefault(sec_key, []).append(c.claim_text)
            rebuilt_parts = []
            for sec_key, body_lines in grouped_sections.items():
                joined_body = "\n".join(body_lines)
                rebuilt_parts.append(f"#### {sec_key}\n{joined_body}" if sec_key else joined_body)
            final_summary = "\n\n".join(rebuilt_parts) + unread_note
        if partial_evidence:
            missing_aspects = [
                f"Đã loại {len(flagged_claims)} mục tóm tắt không vượt qua kiểm chứng nguồn."
            ]

        citations = [
            f"{c.cited_doc_id} (Trang {c.cited_page}"
            + (f", Dòng {c.cited_start_line}-{c.cited_end_line}" if c.cited_start_line and c.cited_end_line else "")
            + ")"
            for c in verified_claims
        ]
        suggested = generate_suggested_prompts(doc_name, verified_claims, context_chunks=chunks)

        return {
            "route": RouteType.QA_FLOW,
            "status": "SUMMARY_GENERATED",
            "doc_name": doc_name,
            "answer": final_summary,
            "summary": final_summary,
            "partial_evidence": partial_evidence,
            "missing_aspects": missing_aspects,
            "offline_extractive": mode == "offline",
            "provider_used": mode,
            "grounding_score": grounding_score,
            "citations": citations,
            "validated_claims": verified_claims,
            "hallucination_flags": flagged_claims,
            "suggested_questions": suggested,
        }

    def answer_question(
        self,
        query: str,
        top_k: int = 3,
        selected_doc_ids: Optional[List[str]] = None,
        conversation_history: Optional[List[Dict[str, str]]] = None,
        tau_rel: Optional[float] = None,
        theta_match: Optional[float] = None,
    ) -> Dict[str, Any]:
        # 1. Explicit empty document selection must abstain immediately
        if selected_doc_ids is not None and len(selected_doc_ids) == 0:
            return {
                "route": RouteType.QA_FLOW,
                "status": "ABSTAINED_NO_SOURCE_SELECTED",
                "message": "Chưa chọn tài liệu nguồn nào. Vui lòng chọn ít nhất một tài liệu trong Document Library để tra cứu.",
                "answer": None,
                "citations": [],
                "dense_available": getattr(self.repository, "dense_available", False),
                "validated_claims": [],
                "hallucination_flags": [],
                "grounding_score": 0.0,
            }

        q_lower = query.lower()

        # 2. Clarify unresolved ambiguous demonstratives when multiple docs exist without prior context
        if _AMBIGUOUS_REF_RE.search(query) and not conversation_history:
            active_docs = (
                selected_doc_ids
                if selected_doc_ids is not None
                else [d["doc_id"] for d in self.repository.list_documents()]
            )
            if len(active_docs) > 1:
                doc_list = ", ".join(active_docs[:5])
                return {
                    "route": RouteType.QA_FLOW,
                    "status": "CLARIFICATION_NEEDED",
                    "message": f"Câu hỏi có cụm tham chiếu chưa rõ phạm vi. Bạn muốn hỏi về tài liệu hoặc chương nào trong số: {doc_list}?",
                    "answer": None,
                    "citations": [],
                    "dense_available": getattr(self.repository, "dense_available", False),
                    "validated_claims": [],
                    "hallucination_flags": [],
                    "grounding_score": 0.0,
                }

        # 3. Full-document summary routing (excluding scoped chapter/section summaries)
        if _is_full_document_summary_request(query):
            target_doc = resolve_summary_target(query, self.repository, selected_doc_ids)
            if target_doc:
                return self.summarize_document(target_doc, selected_doc_ids=selected_doc_ids)

        dense_active = getattr(self.repository, "dense_available", False)
        default_min_score = settings.dense_tau_rel if dense_active else settings.bm25_tau_rel
        min_score = tau_rel if tau_rel is not None else default_min_score
        match_threshold = theta_match if theta_match is not None else settings.theta_match

        # 4. Contextual expansion
        retrieval_query = expand_contextual_query(query, conversation_history)
        weighted_query = f"{query} {query} {query} {retrieval_query}" if retrieval_query != query else query

        # 5. Scope-aware Top-K & multi-part / multi-doc retrieval
        is_broad_query = any(
            w in q_lower
            for w in [
                "tất cả", "toàn bộ", "danh sách", "gồm những gì", "các yêu cầu", "các tiêu chuẩn",
                "tổng hợp", "overview", "all", "list", "chi tiết", "so sánh", "khác nhau",
                "mâu thuẫn", "chương", "phần", "section", "chapter",
            ]
        )
        effective_top_k = max(top_k, 8) if is_broad_query else top_k

        retrieved = self.repository.search(weighted_query, top_k=effective_top_k, selected_doc_ids=selected_doc_ids)

        # Ensure multi-document coverage if multiple docs selected and broad/comparison query
        if selected_doc_ids and len(selected_doc_ids) > 1 and (
            is_broad_query or any(w in q_lower for w in ["so sánh", "compare", "khác", "và", "and"])
        ):
            seen_chunk_ids = {c.chunk_id for c in retrieved}
            for doc_id in selected_doc_ids:
                if not any(c.doc_id.lower() == doc_id.lower() or c.doc_name.lower() == doc_id.lower() for c in retrieved):
                    per_doc_hits = self.repository.search(weighted_query, top_k=2, selected_doc_ids=[doc_id])
                    for hit in per_doc_hits:
                        if hit.score >= min_score * 0.6 and hit.chunk_id not in seen_chunk_ids:
                            retrieved.append(hit)
                            seen_chunk_ids.add(hit.chunk_id)

        # Support multi-clause compound queries ("A và B" / "A and B")
        sub_clauses = [
            part.strip()
            for part in re.split(r"\s+(?:và|and)\s+|\?\s+", query)
            if len(part.strip().split()) >= 3
        ]
        if len(sub_clauses) >= 2:
            seen_chunk_ids = {c.chunk_id for c in retrieved}
            for clause in sub_clauses[:3]:
                clause_hits = self.repository.search(clause, top_k=2, selected_doc_ids=selected_doc_ids)
                for hit in clause_hits:
                    if hit.score >= min_score * 0.7 and hit.chunk_id not in seen_chunk_ids:
                        retrieved.append(hit)
                        seen_chunk_ids.add(hit.chunk_id)

        # 6. Relevance threshold gate
        score_floor = float(getattr(getattr(self.repository, "_embed_fn", None), "score_floor", 0.0) or 0.0)
        if tau_rel is not None:
            effective_min_score = tau_rel
        elif score_floor > 0.0:
            effective_min_score = min_score
        else:
            effective_min_score = (
                min(min_score, 0.20 if dense_active else 0.25)
                if (retrieved and len(query.strip()) >= 4)
                else min_score
            )

        scoped_section_match = re.search(
            r"\b(?:chương|phần|mục|chapter|section|part)\s+\d+(?:\.\d+)*\b",
            q_lower,
        )
        exact_section_hit = (
            tau_rel is None
            and score_floor == 0.0
            and scoped_section_match is not None
            and bool(retrieved)
            and scoped_section_match.group(0) in retrieved[0].text.lower()
            and retrieved[0].score >= 0.10
        )

        if not retrieved or (retrieved[0].score < effective_min_score and not exact_section_hit):
            return {
                "route": RouteType.QA_FLOW,
                "status": "ABSTAINED_INSUFFICIENT_EVIDENCE",
                "message": (
                    "Không tìm thấy đủ bằng chứng trong các tài liệu đang chọn để trả lời câu hỏi này. "
                    "Hãy kiểm tra lại các tài liệu đã tích chọn hoặc tải lên tài liệu chứa nội dung liên quan."
                ),
                "answer": None,
                "citations": [],
                "dense_available": dense_active,
                "validated_claims": [],
                "hallucination_flags": [],
                "grounding_score": 0.0,
                "missing_aspects": ["Không có đoạn tài liệu đạt ngưỡng liên quan tối thiểu."],
            }

        # 7. Grounded Reasoning strictly via selected provider (fails explicitly on provider errors)
        try:
            bundle = self.provider.generate_grounded_qa_bundle(
                query,
                retrieved,
                conversation_history=conversation_history,
            )
        except LLMProviderError as exc:
            return {
                "route": RouteType.QA_FLOW,
                "status": "PROVIDER_ERROR",
                "error_code": exc.code,
                "message": exc.message,
                "answer": None,
                "citations": [],
                "dense_available": dense_active,
                "validated_claims": [],
                "hallucination_flags": [],
                "grounding_score": 0.0,
            }

        if bundle.abstain and not bundle.claims:
            return {
                "route": RouteType.QA_FLOW,
                "status": "ABSTAINED_INSUFFICIENT_EVIDENCE",
                "message": (
                    bundle.answer
                    or "Tài liệu hiện chọn không chứa đủ thông tin xác thực để trả lời câu hỏi này. Hãy bổ sung nguồn phù hợp."
                ),
                "answer": None,
                "citations": [],
                "dense_available": dense_active,
                "validated_claims": [],
                "hallucination_flags": [],
                "grounding_score": 0.0,
                "provider_used": bundle.provider_used,
            }

        # 8. Exact coordinate snapping + 2-Stage Deterministic R2 Verification (NO soft-recovery!)
        aligned_claims = [align_claim_to_chunks(c, retrieved) for c in bundle.claims]
        verified_claims, flagged_claims, grounding_score = self._verify_claims_two_stage(
            aligned_claims,
            self.repository.build_page_lookup(),
            match_threshold,
        )

        if not verified_claims:
            missing_reasons = [
                f"{c.verification_status}: {c.claim_text[:100]}" if c.claim_text else str(c.verification_status)
                for c in flagged_claims
            ]
            return {
                "route": RouteType.QA_FLOW,
                "status": "ABSTAINED_INSUFFICIENT_EVIDENCE",
                "message": (
                    "Không có kết luận nào vượt qua kiểm chứng bằng chứng (trích dẫn không khớp hoặc sai số liệu/điều kiện). "
                    "Vui lòng bổ sung hoặc chọn lại tài liệu nguồn phù hợp."
                ),
                "answer": None,
                "citations": [],
                "dense_available": dense_active,
                "validated_claims": [],
                "hallucination_flags": flagged_claims,
                "grounding_score": 0.0,
                "missing_aspects": missing_reasons or ["Không có trích dẫn hợp lệ."],
                "provider_used": bundle.provider_used,
            }

        # 9. Build synthesized `answer` strictly from verified claims (pruning any rejected claims)
        partial_evidence = bool(flagged_claims)
        missing_aspects: List[str] = []

        if partial_evidence:
            missing_aspects = [
                f"Đã loại bỏ nhận định chưa đủ chứng cứ ({c.verification_status})."
                for c in flagged_claims
            ]

        verified_evidence_corpus = "\n".join(c.evidence_quote for c in verified_claims)
        answer_is_consistent = (
            bool(bundle.answer.strip())
            and not partial_evidence
            and verify_claim_support(bundle.answer, verified_evidence_corpus).supported
        )

        if answer_is_consistent:
            final_answer = bundle.answer.strip()
        else:
            # Rebuild answer strictly from verified claims so rejected sentences cannot remain
            parts: List[str] = []
            for c in verified_claims:
                loc = f"{c.cited_doc_id}, Trang {c.cited_page}"
                if c.cited_start_line and c.cited_end_line:
                    loc += f", Dòng {c.cited_start_line}-{c.cited_end_line}"
                parts.append(f"- {c.claim_text.strip()} [{loc}]")
            rebuilt = "\n".join(parts)
            if bundle.offline_extractive and not rebuilt.startswith("[Trích đoạn"):
                rebuilt = f"[Trích đoạn tìm thấy trong nguồn (ngoại tuyến)]\n{rebuilt}"
            if partial_evidence:
                rebuilt = (
                    f"{rebuilt}\n\n"
                    f"*Lưu ý: Đã giữ {len(verified_claims)} ý có bằng chứng xác thực và loại {len(flagged_claims)} ý thiếu căn cứ hoặc không khớp nguồn.*"
                )
            final_answer = rebuilt

        # 10. Detect and disclose conflicts across retrieved documents/versions
        conflicts = _detect_source_conflicts(retrieved)
        if conflicts:
            conflict_lines = ["\n\n**Lưu ý mâu thuẫn giữa các nguồn/phiên bản:**"]
            for cf in conflicts[:3]:
                pos_strs = [
                    f"`{p['doc_id']}` ({p['doc_version']}, Trang {p['page']})"
                    for p in cf["positions"]
                ]
                conflict_lines.append(f"- Chủ đề `{cf['topic']}` có thông tin khác nhau giữa {' và '.join(pos_strs)}.")
            final_answer += "\n".join(conflict_lines)

        citations = [
            f"{c.cited_doc_id} (Trang {c.cited_page}"
            + (f", Dòng {c.cited_start_line}-{c.cited_end_line}" if c.cited_start_line and c.cited_end_line else "")
            + ")"
            for c in verified_claims
        ]
        primary_doc = verified_claims[0].cited_doc_id
        suggested = generate_suggested_prompts(
            primary_doc,
            verified_claims,
            query,
            context_chunks=retrieved,
        )

        return {
            "route": RouteType.QA_FLOW,
            "status": "ANSWER_VERIFIED",
            "answer": final_answer,
            "summary": None,
            "partial_evidence": partial_evidence,
            "missing_aspects": missing_aspects,
            "conflicts": conflicts,
            "offline_extractive": bundle.offline_extractive,
            "provider_used": bundle.provider_used,
            "grounding_score": grounding_score,
            "dense_available": dense_active,
            "citations": citations,
            "validated_claims": verified_claims,
            "hallucination_flags": flagged_claims,
            "suggested_questions": suggested,
        }


# Singleton instance
qa_service = QAService()


def handle_qa_request(query: str, top_k: int = 3) -> Dict[str, Any]:
    return qa_service.answer_question(query, top_k=top_k)
