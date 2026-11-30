"""
backend/algorithms/citation_verifier.py
R2 Deterministic Citation & Evidence Span Verifier (Standard Library Only).

Strict Architecture Rules:
- 100% Python standard library only.
- NO FastAPI imports.
- NO Pydantic imports.
- NO SQLAlchemy imports.
- NO network, file, or database I/O.
- Deterministic outputs based solely on inputs.

Validation Pipeline:
1. Document existence check
2. Page existence check
3. Line range validity & boundary check
4. Document version & hash provenance check
5. Evidence text match:
   - Step A: Exact normalized substring match -> VERIFIED_EXACT
   - Step B: Token-LCS (Longest Common Subsequence) sliding window -> VERIFIED_FUZZY
   - Step C: Fallback token overlap ratio -> VERIFIED_FUZZY or UNGROUNDED_QUOTE
"""
from dataclasses import dataclass, field
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union


@dataclass
class CitationClaim:
    """Pure stdlib representation of a generated claim to be verified."""
    claim_text: str
    cited_doc_id: str
    cited_page: int
    evidence_quote: str
    verification_status: str = "UNVERIFIED"
    cited_start_line: Optional[int] = None
    cited_end_line: Optional[int] = None
    doc_version: Optional[str] = None
    doc_hash: Optional[str] = None
    match_score: float = 0.0
    matched_span: Optional[str] = None


@dataclass
class CitationVerificationResult:
    """Pure stdlib result container for citation verification."""
    validated_claims: List[CitationClaim] = field(default_factory=list)
    hallucination_flags: List[CitationClaim] = field(default_factory=list)
    grounding_score: float = 0.0


def _normalize_text(s: str) -> str:
    """Normalizes whitespace and converts text to lowercase."""
    return re.sub(r"\s+", " ", s.strip().lower())


def _tokenize(s: str) -> List[str]:
    """Extracts alphanumeric word tokens in lowercase."""
    return re.findall(r"\w+", s.lower())


def _token_lcs_ratio(q_tokens: List[str], s_tokens: List[str]) -> float:
    """
    Computes Longest Common Subsequence (LCS) ratio: len(LCS) / len(q_tokens).
    Optimized 2-row dynamic programming in O(len(s_tokens)) space.
    """
    if not q_tokens or not s_tokens:
        return 0.0

    m, n = len(q_tokens), len(s_tokens)
    dp = [0] * (n + 1)

    for i in range(1, m + 1):
        prev = 0
        q_tok = q_tokens[i - 1]
        for j in range(1, n + 1):
            temp = dp[j]
            if q_tok == s_tokens[j - 1]:
                dp[j] = prev + 1
            else:
                dp[j] = max(dp[j], dp[j - 1])
            prev = temp

    return dp[n] / m


def _token_overlap_ratio(q_tokens: List[str], s_tokens: List[str]) -> float:
    """Computes set-based token overlap ratio: len(Q ∩ S) / len(Q)."""
    if not q_tokens:
        return 0.0
    s_set = set(s_tokens)
    matched = sum(1 for tok in q_tokens if tok in s_set)
    return matched / len(q_tokens)


def _to_claim_dataclass(item: Any) -> CitationClaim:
    """
    Internal adapter to safely convert external objects or dicts into CitationClaim
    without mutating external objects or relying on Pydantic methods.
    """
    if isinstance(item, CitationClaim):
        # Return a shallow copy so we do not mutate the caller's instance
        return CitationClaim(
            claim_text=item.claim_text,
            cited_doc_id=item.cited_doc_id,
            cited_page=item.cited_page,
            evidence_quote=item.evidence_quote,
            verification_status=item.verification_status,
            cited_start_line=item.cited_start_line,
            cited_end_line=item.cited_end_line,
            doc_version=item.doc_version,
            doc_hash=item.doc_hash,
            match_score=item.match_score,
            matched_span=item.matched_span,
        )

    if isinstance(item, dict):
        return CitationClaim(
            claim_text=str(item.get("claim_text", "")),
            cited_doc_id=str(item.get("cited_doc_id", "")),
            cited_page=int(item.get("cited_page", 1)),
            evidence_quote=str(item.get("evidence_quote", "")),
            verification_status=str(item.get("verification_status", "UNVERIFIED")),
            cited_start_line=item.get("cited_start_line"),
            cited_end_line=item.get("cited_end_line"),
            doc_version=item.get("doc_version"),
            doc_hash=item.get("doc_hash"),
            match_score=float(item.get("match_score", 0.0)),
            matched_span=item.get("matched_span"),
        )

    # Generic object attribute extraction (non-mutating)
    return CitationClaim(
        claim_text=str(getattr(item, "claim_text", "")),
        cited_doc_id=str(getattr(item, "cited_doc_id", "")),
        cited_page=int(getattr(item, "cited_page", 1)),
        evidence_quote=str(getattr(item, "evidence_quote", "")),
        verification_status=str(getattr(item, "verification_status", "UNVERIFIED")),
        cited_start_line=getattr(item, "cited_start_line", None),
        cited_end_line=getattr(item, "cited_end_line", None),
        doc_version=getattr(item, "doc_version", None),
        doc_hash=getattr(item, "doc_hash", None),
        match_score=float(getattr(item, "match_score", 0.0)),
        matched_span=getattr(item, "matched_span", None),
    )


def verify_citations(
    claims: Sequence[Union[CitationClaim, Any]],
    chunk_lookup: Dict[Any, Any],
    theta_match: float = 0.75,
) -> CitationVerificationResult:
    """
    R2 Deterministic Capability #2:
    Pure standard-library citation verifier.

    Parameters:
    - claims: Sequence of CitationClaim or objects with citation attributes.
    - chunk_lookup: Mapping from (doc_id, page_number) to:
        * str: Page text content (standard format).
        * dict: Rich provenance dict with keys 'text', 'total_lines', 'doc_version', 'doc_hash'.
    - theta_match: Minimum threshold for Token-LCS / fuzzy overlap (default 0.75).

    Returns:
    - CitationVerificationResult containing validated_claims, hallucination_flags, and grounding_score.
    """
    validated: List[CitationClaim] = []
    flagged: List[CitationClaim] = []
    verified_count = 0

    # Index known docs for doc_id existence checks (supports case-insensitive & extension-tolerant matching)
    known_doc_ids = set()
    known_doc_ids_lower = {}
    for k in chunk_lookup.keys():
        if isinstance(k, tuple) and len(k) >= 1:
            doc_str = str(k[0])
            known_doc_ids.add(doc_str)
            known_doc_ids_lower[doc_str.lower()] = doc_str
        elif isinstance(k, str):
            known_doc_ids.add(k)
            known_doc_ids_lower[k.lower()] = k

    for raw_c in claims:
        c = _to_claim_dataclass(raw_c)

        # 1. Document Existence Check with flexible case & extension resolution
        resolved_doc_id = None
        if c.cited_doc_id in known_doc_ids:
            resolved_doc_id = c.cited_doc_id
        elif c.cited_doc_id.lower() in known_doc_ids_lower:
            resolved_doc_id = known_doc_ids_lower[c.cited_doc_id.lower()]
        elif (c.cited_doc_id.lower() + ".pdf") in known_doc_ids_lower:
            resolved_doc_id = known_doc_ids_lower[c.cited_doc_id.lower() + ".pdf"]
        elif "." in c.cited_doc_id and c.cited_doc_id.rsplit(".", 1)[0].lower() in known_doc_ids_lower:
            resolved_doc_id = known_doc_ids_lower[c.cited_doc_id.rsplit(".", 1)[0].lower()]

        if not resolved_doc_id:
            c.verification_status = "INVALID_DOC_ID"
            c.match_score = 0.0
            flagged.append(c)
            continue

        key = (c.cited_doc_id, c.cited_page)
        if key not in chunk_lookup:
            key = (resolved_doc_id, c.cited_page)
        if key not in chunk_lookup:
            key = (c.cited_doc_id.lower(), c.cited_page)

        # 2. Page Existence Check
        if key not in chunk_lookup:
            c.verification_status = "INVALID_SOURCE_PAGE"
            c.match_score = 0.0
            flagged.append(c)
            continue

        entry = chunk_lookup[key]
        if isinstance(entry, dict):
            source_text = entry.get("text") or entry.get("full_page_text", "")
            total_lines = entry.get("total_lines")
            entry_version = entry.get("doc_version") or entry.get("version_id")
            entry_hash = entry.get("doc_hash")
        else:
            source_text = str(entry)
            total_lines = None
            entry_version = None
            entry_hash = None

        # 3. Line Range Validity Check
        if c.cited_start_line is not None and c.cited_end_line is not None:
            if c.cited_start_line <= 0 or c.cited_end_line < c.cited_start_line:
                c.verification_status = "INVALID_LINE_RANGE"
                c.match_score = 0.0
                flagged.append(c)
                continue
            if total_lines is not None and c.cited_end_line > total_lines:
                c.verification_status = "LINE_OUT_OF_RANGE"
                c.match_score = 0.0
                flagged.append(c)
                continue

        # 4. Version & Hash Provenance Check
        if c.doc_version and entry_version and c.doc_version != entry_version:
            c.verification_status = "VERSION_MISMATCH"
            c.match_score = 0.0
            flagged.append(c)
            continue

        if c.doc_hash and entry_hash and c.doc_hash != entry_hash:
            c.verification_status = "HASH_MISMATCH"
            c.match_score = 0.0
            flagged.append(c)
            continue

        # 5. Evidence Quotation Match
        norm_source = _normalize_text(source_text)
        norm_quote = _normalize_text(c.evidence_quote)

        if not norm_quote:
            c.verification_status = "UNGROUNDED_QUOTE"
            c.match_score = 0.0
            flagged.append(c)
            continue

        # Step 5A: Exact normalized substring match
        if norm_quote in norm_source:
            c.verification_status = "VERIFIED_EXACT"
            c.match_score = 1.0
            c.matched_span = c.evidence_quote
            verified_count += 1
            validated.append(c)
            continue

        # Step 5B: Token-LCS match
        q_tokens = _tokenize(norm_quote)
        s_tokens = _tokenize(norm_source)
        lcs_ratio = _token_lcs_ratio(q_tokens, s_tokens)

        if lcs_ratio >= theta_match:
            c.verification_status = "VERIFIED_FUZZY"
            c.match_score = round(lcs_ratio, 4)
            c.matched_span = c.evidence_quote
            verified_count += 1
            validated.append(c)
            continue

        # Step 5C: Fallback Token Overlap
        overlap = _token_overlap_ratio(q_tokens, s_tokens)
        if overlap >= theta_match:
            c.verification_status = "VERIFIED_FUZZY"
            c.match_score = round(overlap, 4)
            c.matched_span = c.evidence_quote
            verified_count += 1
            validated.append(c)
        else:
            c.verification_status = "UNGROUNDED_QUOTE"
            c.match_score = round(max(lcs_ratio, overlap), 4)
            flagged.append(c)

    score = round(verified_count / max(1, len(claims)), 4)
    return CitationVerificationResult(
        validated_claims=validated,
        hallucination_flags=flagged,
        grounding_score=score,
    )


# ---------------------------------------------------------------------------
# Deterministic Claim-to-Evidence Support Verification (Pure Python Stdlib)
# ---------------------------------------------------------------------------

_UNIT_ALIASES: Dict[str, str] = {
    "trang": "pages",
    "page": "pages",
    "pages": "pages",
    "tr": "pages",
    "ngay": "days",
    "ngày": "days",
    "day": "days",
    "days": "days",
    "tuan": "weeks",
    "tuần": "weeks",
    "week": "weeks",
    "weeks": "weeks",
    "thang": "months",
    "tháng": "months",
    "month": "months",
    "months": "months",
    "nam": "years",
    "năm": "years",
    "year": "years",
    "years": "years",
    "gio": "hours",
    "giờ": "hours",
    "hour": "hours",
    "hours": "hours",
    "hr": "hours",
    "hrs": "hours",
    "h": "hours",
    "phut": "minutes",
    "phút": "minutes",
    "minute": "minutes",
    "minutes": "minutes",
    "min": "minutes",
    "giay": "seconds",
    "giây": "seconds",
    "second": "seconds",
    "seconds": "seconds",
    "sec": "seconds",
    "s": "seconds",
    "ms": "ms",
    "diem": "points",
    "điểm": "points",
    "point": "points",
    "points": "points",
    "pts": "points",
    "%": "%",
    "percent": "%",
    "phan tram": "%",
    "phần trăm": "%",
    "kb": "kb",
    "mb": "mb",
    "gb": "gb",
    "tb": "tb",
    "mib": "mib",
    "gib": "gib",
    "c": "c",
    "°c": "c",
    "celsius": "c",
    "f": "f",
    "°f": "f",
    "fahrenheit": "f",
    "k": "k",
    "kelvin": "k",
    "kg": "kg",
    "g": "g",
    "mg": "mg",
    "km": "km",
    "m": "m",
    "cm": "cm",
    "mm": "mm",
    "vnd": "vnd",
    "vnđ": "vnd",
    "đ": "vnd",
    "usd": "usd",
    "$": "usd",
}

_STRIP_CITATION_BRACKETS = re.compile(r"\[[^\[\]]*?(?:trang|page|dòng|line|p\.)[^\[\]]*?\]", re.IGNORECASE)
_LIST_PREFIX = re.compile(r"(?m)^(?:\s*#{1,6}\s+\d+\.|\s*(?:[-*•]\s*)?\d+[.)]\s+)")
_UNIT_ALT = "|".join(sorted((re.escape(u) for u in _UNIT_ALIASES), key=len, reverse=True))
_NUM_WITH_UNIT = re.compile(
    rf"(?:(?<=^)|(?<=[\s(\[:,;]))(-?\d+(?:[.,]\d+)?(?:\s*[–-]\s*-?\d+(?:[.,]\d+)?)?)\s*({_UNIT_ALT})(?!\w)",
    re.IGNORECASE,
)
_STANDALONE_RANGE = re.compile(r"(?:(?<=^)|(?<=[\s(\[:,;]))(-?\d+(?:[.,]\d+)?)\s*[–-]\s*(-?\d+(?:[.,]\d+)?)(?![A-Za-z_])")
_STANDALONE_NUM = re.compile(r"(?:(?<=^)|(?<=[\s(\[:,;]))(-?\d+(?:[.,]\d+)?)(?![A-Za-z_])")
_DATE_RE = re.compile(
    r"\b(\d{1,2})[/-](\d{1,2})[/-](\d{2,4})\b"
    r"|\b(\d{4})[/-](\d{1,2})[/-](\d{1,2})\b"
    r"|\b(?:ngày\s+)?(\d{1,2})\s+tháng\s+(\d{1,2})(?:\s*,?\s*năm\s+|\s+)(\d{2,4})\b",
    re.IGNORECASE,
)

_NEGATION_RE = re.compile(
    r"\b(?:"
    r"not|never|cannot|can't|won't|wouldn't|shouldn't|must\s+not|do\s+not|don't|"
    r"does\s+not|doesn't|did\s+not|didn't|is\s+not|isn't|are\s+not|aren't|"
    r"prohibited|forbidden|exempt|no\s+longer|"
    r"no\s+(?:deduction|penalty|limit|requirement|fee|charge|evidence|change|retry|retries)|"
    r"không\s+(?:được|bị|phải|cần|có|thể|còn|áp\s+dụng|hỗ\s+trợ|cho\s+phép|thu|tính|trừ|đạt|hợp\s+lệ)|"
    r"chưa|chẳng|nghiêm\s+cấm|cấm|miễn|vô\s+hiệu"
    r")\b",
    re.IGNORECASE,
)
_ADDITIVE_NOT_NEG = re.compile(r"\b(?:không\s+chỉ|not\s+only)\b", re.IGNORECASE)

_UPPER_BOUND_RE = re.compile(
    r"\b(?:tối\s+đa|không\s+quá|nhiều\s+nhất|ít\s+hơn|nhỏ\s+hơn|dưới|at\s+most|no\s+more\s+than|under|below|less\s+than|maximum|max)\b|<=|<",
    re.IGNORECASE,
)
_LOWER_BOUND_RE = re.compile(
    r"\b(?:tối\s+thiểu|ít\s+nhất|lớn\s+hơn|nhiều\s+hơn|trên|vượt\s+quá|at\s+least|no\s+less\s+than|more\s+than|above|over|greater\s+than|minimum|min)\b|>=|>",
    re.IGNORECASE,
)
_BEFORE_RE = re.compile(r"\b(?:trước|before|prior\s+to)\b", re.IGNORECASE)
_AFTER_RE = re.compile(r"\b(?:sau|after)\b", re.IGNORECASE)
_MANDATORY_RE = re.compile(r"\b(?:bắt\s+buộc|mandatory|required|must)\b", re.IGNORECASE)
_OPTIONAL_RE = re.compile(r"\b(?:tùy\s+chọn|không\s+bắt\s+buộc|optional)\b", re.IGNORECASE)

_CONDITION_GATE_RE = re.compile(
    r"\b(?:chỉ\s+khi|trừ\s+khi|với\s+điều\s+kiện|nếu\s+không|không\s+báo\s+trước|"
    r"only\s+if|unless|except|provided\s+that|without\s+prior)\b",
    re.IGNORECASE,
)
_ANY_CONDITION_RE = re.compile(
    r"\b(?:chỉ\s+khi|trừ\s+khi|nếu|khi|với\s+điều\s+kiện|không\s+báo\s+trước|"
    r"only|if|unless|except|without|when|provided|subject\s+to)\b",
    re.IGNORECASE,
)


@dataclass
class ClaimSupportResult:
    """Deterministic result of checking whether evidence_text supports claim_text."""
    supported: bool
    reason_code: Optional[str] = None
    reason_detail: Optional[str] = None


def _strip_for_claim_support(text: str) -> str:
    cleaned = _STRIP_CITATION_BRACKETS.sub(" ", text or "")
    cleaned = _LIST_PREFIX.sub(" ", cleaned)
    cleaned = re.sub(r"[`*_]", " ", cleaned)
    # Remove code identifiers like R1..R9, DELIV-01, T-01, v1, v2 before number checks
    cleaned = re.sub(r"\b(?:R|REQ-?|DELIV-?|T-|v)\d+\b", " ", cleaned, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", cleaned).strip()


def _canonical_num(raw: str) -> str:
    val = raw.strip().replace(",", ".")
    try:
        f = float(val)
        if f.is_integer():
            return str(int(f))
        return f"{f:g}"
    except ValueError:
        return val


def _extract_dates(text: str) -> set[Tuple[str, str, str]]:
    out: set[Tuple[str, str, str]] = set()
    for m in _DATE_RE.finditer(text):
        if m.group(1):
            d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
            if y < 100:
                y += 2000
            out.add((str(y), str(mo), str(d)))
        elif m.group(4):
            y, mo, d = int(m.group(4)), int(m.group(5)), int(m.group(6))
            out.add((str(y), str(mo), str(d)))
        elif m.group(7):
            d, mo, y = int(m.group(7)), int(m.group(8)), int(m.group(9))
            if y < 100:
                y += 2000
            out.add((str(y), str(mo), str(d)))
    return out


def _extract_nums_and_units(text: str) -> Tuple[set[str], Dict[str, set[str]]]:
    nums: set[str] = set()
    num_units: Dict[str, set[str]] = {}
    for m in _NUM_WITH_UNIT.finditer(text):
        raw_num = m.group(1)
        unit = _UNIT_ALIASES.get(m.group(2).lower(), m.group(2).lower())
        parts = re.split(r"\s*[–-]\s*", raw_num)
        for p in parts:
            cn = _canonical_num(p)
            nums.add(cn)
            num_units.setdefault(cn, set()).add(unit)
        if len(parts) == 2:
            rng = f"{_canonical_num(parts[0])}-{_canonical_num(parts[1])}"
            nums.add(rng)
            num_units.setdefault(rng, set()).add(unit)

    for m in _STANDALONE_RANGE.finditer(text):
        p0, p1 = _canonical_num(m.group(1)), _canonical_num(m.group(2))
        nums.add(p0)
        nums.add(p1)
        nums.add(f"{p0}-{p1}")

    for m in _STANDALONE_NUM.finditer(text):
        cn = _canonical_num(m.group(1))
        nums.add(cn)

    return nums, num_units


def _count_predicate_negations(text: str) -> int:
    scrubbed = _ADDITIVE_NOT_NEG.sub(" ", text)
    scrubbed = re.sub(r"\b(?:không\s+báo\s+trước|without\s+prior\s+approval)\b", " ", scrubbed, flags=re.IGNORECASE)
    return len(_NEGATION_RE.findall(scrubbed))


def verify_claim_support(claim_text: str, evidence_text: str) -> ClaimSupportResult:
    """
    R2 Deterministic Capability (Pure Python Stdlib):
    Verifies whether `evidence_text` logically and factually supports `claim_text`,
    catching numeric distortions, unit mismatches, polarity inversions, and dropped/flipped conditions
    even when `evidence_quote` itself exists verbatim in the source document.
    """
    claim_clean = _strip_for_claim_support(claim_text)
    ev_clean = _strip_for_claim_support(evidence_text)

    if not claim_clean or not ev_clean:
        return ClaimSupportResult(False, "CLAIM_UNSUPPORTED_BY_QUOTE", "Empty claim or evidence text.")

    # 1. Date consistency check
    claim_dates = _extract_dates(claim_clean)
    ev_dates = _extract_dates(ev_clean)
    if claim_dates and not claim_dates.issubset(ev_dates):
        return ClaimSupportResult(False, "CLAIM_NUMERIC_MISMATCH", "Claim cites a date absent from the cited evidence.")

    # 2. Numeric & Unit consistency check
    # Ignore individual components of dates when checking standalone numbers
    claim_no_dates = _DATE_RE.sub(" ", claim_clean)
    ev_no_dates = _DATE_RE.sub(" ", ev_clean)
    c_nums, c_units = _extract_nums_and_units(claim_no_dates)
    e_nums, e_units = _extract_nums_and_units(ev_no_dates)

    # Allow counting enumerated codes in evidence (e.g., "5 tiêu chuẩn" when evidence has R1..R5)
    enum_codes = set(re.findall(r"\b(?:R|REQ-?|DELIV-?)0?(\d+)\b", evidence_text, re.IGNORECASE))
    enum_count = str(len(enum_codes)) if len(enum_codes) >= 2 else None

    for num, units in c_units.items():
        if num not in e_nums:
            return ClaimSupportResult(
                False,
                "CLAIM_NUMERIC_MISMATCH",
                f"Numeric value '{num}' with unit {sorted(units)} not found in cited evidence.",
            )
        ev_u = e_units.get(num, set())
        if ev_u and not (units & ev_u):
            return ClaimSupportResult(
                False,
                "CLAIM_UNIT_MISMATCH",
                f"Unit mismatch for '{num}': claim uses {sorted(units)}, evidence uses {sorted(ev_u)}.",
            )

    for num in c_nums:
        if num in c_units:
            continue
        if num in e_nums:
            continue
        if enum_count and num == enum_count:
            continue
        return ClaimSupportResult(
            False,
            "CLAIM_NUMERIC_MISMATCH",
            f"Numeric value '{num}' in claim is not present in cited evidence.",
        )

    # 3. Polarity / Negation inversion check
    c_neg = _count_predicate_negations(claim_clean)
    e_neg = _count_predicate_negations(ev_clean)
    if (c_neg > 0) != (e_neg > 0):
        return ClaimSupportResult(
            False,
            "CLAIM_POLARITY_MISMATCH",
            "Claim inverts affirmative/negative polarity relative to the cited evidence.",
        )

    # 4. Condition & comparative direction check
    c_upper = bool(_UPPER_BOUND_RE.search(claim_clean))
    c_lower = bool(_LOWER_BOUND_RE.search(claim_clean))
    e_upper = bool(_UPPER_BOUND_RE.search(ev_clean))
    e_lower = bool(_LOWER_BOUND_RE.search(ev_clean))
    if (e_upper and not e_lower and c_lower and not c_upper) or (e_lower and not e_upper and c_upper and not c_lower):
        return ClaimSupportResult(
            False,
            "CLAIM_CONDITION_MISMATCH",
            "Claim reverses comparison bound (upper vs lower) from the cited evidence.",
        )

    c_before, c_after = bool(_BEFORE_RE.search(claim_clean)), bool(_AFTER_RE.search(claim_clean))
    e_before, e_after = bool(_BEFORE_RE.search(ev_clean)), bool(_AFTER_RE.search(ev_clean))
    if (e_before and not e_after and c_after and not c_before) or (e_after and not e_before and c_before and not c_after):
        return ClaimSupportResult(
            False,
            "CLAIM_CONDITION_MISMATCH",
            "Claim reverses temporal order (before vs after) from the cited evidence.",
        )

    c_mand, c_opt = bool(_MANDATORY_RE.search(claim_clean)), bool(_OPTIONAL_RE.search(claim_clean))
    e_mand, e_opt = bool(_MANDATORY_RE.search(ev_clean)), bool(_OPTIONAL_RE.search(ev_clean))
    if (e_mand and not e_opt and c_opt) or (e_opt and not e_mand and c_mand and not c_opt):
        return ClaimSupportResult(
            False,
            "CLAIM_CONDITION_MISMATCH",
            "Claim alters mandatory/optional requirement status.",
        )

    if _CONDITION_GATE_RE.search(ev_clean) and not _ANY_CONDITION_RE.search(claim_clean):
        return ClaimSupportResult(
            False,
            "CLAIM_CONDITION_MISMATCH",
            "Claim drops an explicit gating condition or exception from the cited evidence.",
        )

    return ClaimSupportResult(True, None, None)
