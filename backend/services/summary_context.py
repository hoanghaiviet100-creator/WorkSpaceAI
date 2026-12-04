"""Build a bounded, page-ordered reading sample while retaining stored line coordinates."""
import re

from backend.core.schemas import DocumentChunk


_OVERVIEW = re.compile(r"\b(mục tiêu|phạm vi|đối tượng đánh giá|tóm tắt|abstract|objective|scope)\s*:", re.I)
_CONCLUSION = re.compile(r"\b(kết luận|kết quả|conclusions?|results?)\b[^:\n]{0,32}:", re.I)


def representative_passages(chunks: list[DocumentChunk]) -> list[DocumentChunk]:
    # Reassemble overlapping chunks using physical line numbers. Older PDF imports
    # sometimes stored one word per line; their existing citation coordinates still apply.
    pages: dict[int, dict[int, str]] = {}
    metadata: dict[int, DocumentChunk] = {}
    for chunk in chunks:
        metadata[chunk.page_number] = chunk
        lines = pages.setdefault(chunk.page_number, {})
        for number, line in enumerate(chunk.text.splitlines(), chunk.start_line or 1):
            if line.strip():
                lines[number] = line.strip()

    passages = []
    for page, lines in sorted(pages.items()):
        text = ""
        start = 0
        last = 0
        for number, line in sorted(lines.items()):
            if not text:
                start = number
            starts_overview = _OVERVIEW.match(line) and not _OVERVIEW.match(text)
            if text and (len(text) + len(line) > 520 or starts_overview or _CONCLUSION.match(line.lstrip("●•- "))):
                passages.append(metadata[page].model_copy(update={
                    "text": text, "start_line": start, "end_line": last,
                }))
                start, text = number, ""
            # Unwrapped TXT and PDF table rows can occupy a whole physical line.
            while len(line) > 520:
                cut = line.rfind(" ", 0, 521)
                cut = cut if cut > 0 else 520
                passages.append(metadata[page].model_copy(update={
                    "text": line[:cut], "start_line": number, "end_line": number,
                }))
                line = line[cut:].lstrip()
            text += ("\n" * (number - last) if text else "") + line
            last = number
        if text:
            passages.append(metadata[page].model_copy(update={
                "text": text, "start_line": start, "end_line": last,
            }))
    limit = 8
    if len(passages) <= limit:
        return passages

    def relevance(passage: DocumentChunk) -> tuple[int, int, int]:
        prose = " ".join(passage.text.lower().split())
        cues = ("mục tiêu", "phạm vi", "kết quả", "kết luận", "hạn chế", "tóm tắt",
                "abstract", "objective", "results", "conclusion", "limitations")
        return (int(bool(_CONCLUSION.match(prose.lstrip("●•- ")))),
                sum(term in prose for term in cues), min(4, len(re.findall(r"[.!?](?:\s|$)", prose))))

    opening_page = passages[0].page_number
    opening = [p for p in passages if p.page_number == opening_page]
    lead = next((p for p in opening if _OVERVIEW.match(p.text)), passages[0])
    closing = [p for p in passages if p.page_number == passages[-1].page_number and p is not lead]
    last_passage = max(closing, key=relevance) if closing else passages[-1]
    rest = [p for p in passages if p is not lead and p is not last_passage]
    selected = [lead]
    for index in range(limit - 2):
        band = rest[index * len(rest) // (limit - 2):(index + 1) * len(rest) // (limit - 2)]
        selected.append(max(band, key=relevance))
    selected.append(last_passage)
    return selected


def summary_evidence(passages: list[DocumentChunk]) -> list[DocumentChunk]:
    """Give the model short addressable spans; the server retains their verbatim text."""
    evidence = []
    # A new labelled field, a bullet or a new sentence starts a separate source.
    boundary = re.compile(r"\n{2,}|(?<=[.!?])\s+(?=[A-ZÀ-Ỹ])|\n+(?=(?:[●•]|[-*] |[^\n:]{2,45}:))")
    sentence_boundary = re.compile(r"(?<=[.!?])\s+(?=[A-ZÀ-Ỹ])|\s+(?=(?:phạm\s+vi|mục\s+tiêu|scope|objective):)", re.I)
    for passage in passages:
        lines = [line for line in passage.text.splitlines() if line.strip()]
        fragmented = len(lines) >= 12 and len(passage.text.split()) < 2 * len(lines)
        separator = sentence_boundary if fragmented else boundary
        start = 0
        for end in [m.start() for m in separator.finditer(passage.text)] + [len(passage.text)]:
            raw = passage.text[start:end]
            quote = raw.strip()
            if len(quote.split()) >= 3:
                offset = start + len(raw) - len(raw.lstrip())
                first = (passage.start_line or 1) + passage.text.count("\n", 0, offset)
                evidence.append(passage.model_copy(update={
                    "text": quote, "start_line": first, "end_line": first + quote.count("\n"),
                }))
            start = end
    return evidence or passages


def summary_anchor(chunk: DocumentChunk, opening_page: int) -> bool:
    """Retain explicit purpose/scope and conclusions when the model skips them."""
    text = " ".join(chunk.text.split()).lstrip("●•- ")
    if len(text) > 350 or "|" in text:
        return False
    if chunk.page_number == opening_page and _OVERVIEW.match(text):
        return True
    return bool(_CONCLUSION.match(text) and text.endswith((".", "!", "?")))
