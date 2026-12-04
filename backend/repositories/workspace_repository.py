from collections import OrderedDict
import csv
from datetime import datetime
import hashlib
import io
import re
import threading
from typing import Any, Callable, Dict, List, Optional, Set, Tuple
from rank_bm25 import BM25Okapi
from backend.core.schemas import DocumentChunk, DocumentMetadata


def _is_toc_text(text: str) -> bool:
    """Detects whether a chunk represents a Table of Contents / List of Figures."""
    c_text_lower = text.lower()
    return bool(
        re.search(r"(\.\s*){4,}\s*\d+", text)
        or "list of figures" in c_text_lower
        or "table of contents" in c_text_lower
        or ("mục lục" in c_text_lower and re.search(r"\d+$", text.strip()))
    )


def tokenize_vietnamese_english(text: str) -> List[str]:
    """
    Enhanced tokenizer for Vietnamese and English technical text.
    Extracts unigrams and adjacent bigrams (e.g. 'hạn nộp' -> 'hạn_nộp', 'báo cáo' -> 'báo_cáo')
    to greatly improve BM25 lexical retrieval accuracy for multi-word technical terminology.
    """
    words = re.findall(r"\w+", text.lower())
    if not words:
        return []
    tokens = list(words)
    # Extract adjacent bi-grams
    for i in range(len(words) - 1):
        tokens.append(f"{words[i]}_{words[i+1]}")
    return tokens


class WorkspaceRepository:
    """
    R3 Data / Retrieval Capability:
    Supports unstructured (PDF/TXT) and structured (CSV) ingestion with
    metadata provenance (doc_id, page_number, start_line, end_line, doc_version, doc_hash)
    and selected_doc_ids filtering.
    """

    MAX_QUERY_EMBED_CACHE = 256

    def __init__(
        self,
        embed_fn: Optional[Callable[[List[str]], Any]] = None,
    ) -> None:
        self.chunks: List[DocumentChunk] = []
        self.documents: Dict[str, DocumentMetadata] = {}
        self._bm25: Optional[BM25Okapi] = None
        self._bm25_nd: Dict[str, int] = {}
        self._chunk_is_toc: List[bool] = []
        self._chunk_id_to_idx: Dict[str, int] = {}
        self._embed_fn: Optional[Callable[[List[str]], Any]] = embed_fn
        self.dense_available: bool = embed_fn is not None
        self._chunk_embeddings: Dict[str, Any] = {}
        self._query_embeddings: "OrderedDict[str, Any]" = OrderedDict()
        self._emb_matrix: Optional[Any] = None
        self._emb_norms: Optional[Any] = None
        self._emb_matrix_count: int = -1
        self._page_lookup_cache: Optional[Dict[Tuple[str, int], Dict[str, Any]]] = None
        self._page_lookup_chunk_count: int = -1
        self._lock = threading.RLock()

    def _invalidate_caches(self) -> None:
        """Clears derived retrieval and lookup caches on repository mutations."""
        self._page_lookup_cache = None
        self._page_lookup_chunk_count = -1
        self._emb_matrix = None
        self._emb_norms = None
        self._emb_matrix_count = -1

    def set_embed_fn(self, embed_fn: Optional[Callable[[List[str]], Any]]) -> None:
        """Sets or updates the dense embedding function and updates dense availability status."""
        with self._lock:
            self._embed_fn = embed_fn
            self.dense_available = embed_fn is not None
            self._chunk_embeddings = {}
            self._query_embeddings = OrderedDict()
            self._emb_matrix = None
            self._emb_norms = None
            self._emb_matrix_count = -1

    def add_document(self, metadata: DocumentMetadata, chunks: List[DocumentChunk]) -> int:
        """Stores a new document and its chunks in the repository, then updates the index incrementally."""
        self.documents[metadata.doc_id] = metadata
        self.chunks.extend(chunks)
        self._invalidate_caches()
        self._append_bm25_chunks(chunks)
        return len(chunks)

    def delete_document(self, doc_id: str) -> bool:
        """
        Removes a document, its chunks, and its cached chunk embeddings from the repository.
        Returns True if removed, False if doc_id was not found.
        """
        target_id = None
        for d_id, doc in self.documents.items():
            if d_id == doc_id or doc.doc_name == doc_id or d_id.lower() == doc_id.lower():
                target_id = d_id
                break

        if target_id is None:
            # Check if any chunks match doc_id directly
            has_chunks = any(c.doc_id == doc_id or c.doc_name == doc_id for c in self.chunks)
            if not has_chunks:
                return False
            target_id = doc_id

        with self._lock:
            if target_id in self.documents:
                del self.documents[target_id]

            kept_chunks: List[DocumentChunk] = []
            for c in self.chunks:
                if c.doc_id == target_id or c.doc_name == target_id:
                    self._chunk_embeddings.pop(c.chunk_id, None)
                else:
                    kept_chunks.append(c)

            self.chunks = kept_chunks
            self._invalidate_caches()
            self._rebuild_index()
        return True

    def get_document_by_hash(self, file_hash: str) -> Optional[DocumentMetadata]:
        """Finds an existing document with the identical content hash."""
        for doc in self.documents.values():
            if doc.file_hash == file_hash:
                return doc
        return None

    def get_next_version_id(self, doc_name: str) -> str:
        """Computes the next version identifier (e.g. 'v1', 'v2') for a document name."""
        clean_name = doc_name.lower().strip()
        versions = [int(d.version_id[1:]) for d in self.documents.values()
                    if d.doc_name.lower().strip() == clean_name and re.fullmatch(r"v[0-9]+", d.version_id)]
        return f"v{max(versions, default=0) + 1}"

    def set_selected_documents(self, doc_ids: List[str]) -> None:
        """Updates the selection state across all documents in the library."""
        selected_set = {d.strip().lower() for d in doc_ids}
        for d_id, doc in self.documents.items():
            doc.is_selected = (
                d_id.lower() in selected_set or doc.doc_name.lower() in selected_set
            )

    def get_selected_doc_ids(self) -> List[str]:
        """Returns the list of document IDs currently selected."""
        return [d_id for d_id, doc in self.documents.items() if doc.is_selected]

    def list_documents(self) -> List[Dict[str, Any]]:
        """Returns metadata for all documents ingested in the workspace."""
        if self.documents:
            return [doc.model_dump() for doc in self.documents.values()]

        # Fallback if chunks were ingested via legacy methods without explicit DocumentMetadata
        doc_map: Dict[str, Dict[str, Any]] = {}
        for c in self.chunks:
            d_id = c.doc_id
            if d_id not in doc_map:
                doc_map[d_id] = {
                    "doc_id": c.doc_id,
                    "doc_name": c.doc_name,
                    "file_type": "pdf" if c.doc_name.lower().endswith(".pdf") else "txt",
                    "chunk_count": 0,
                    "pages": set(),
                    "total_lines": 0,
                    "file_hash": c.doc_hash,
                    "version_id": c.doc_version,
                    "uploaded_at": "",
                    "is_selected": True,
                }
            doc_map[d_id]["chunk_count"] += 1
            doc_map[d_id]["pages"].add(c.page_number)
            doc_map[d_id]["total_lines"] = max(doc_map[d_id]["total_lines"], c.end_line)

        result: List[Dict[str, Any]] = []
        for d in doc_map.values():
            result.append({
                "doc_id": d["doc_id"],
                "doc_name": d["doc_name"],
                "file_type": d["file_type"],
                "chunk_count": d["chunk_count"],
                "page_count": len(d["pages"]),
                "total_lines": d["total_lines"],
                "file_hash": d["file_hash"],
                "version_id": d["version_id"],
                "uploaded_at": d["uploaded_at"],
                "is_selected": d["is_selected"],
            })
        return result

    def get_document(self, doc_id: str) -> Optional[DocumentMetadata]:
        """Gets document metadata by doc_id or doc_name."""
        target = doc_id.lower().strip()
        for d_id, doc in self.documents.items():
            if d_id.lower().strip() == target or doc.doc_name.lower().strip() == target:
                return doc
        return None

    def rename_document(self, doc_id: str, new_name: str) -> Optional[DocumentMetadata]:
        """Renames a document and updates its chunks."""
        doc = self.get_document(doc_id)
        if not doc:
            return None
        doc.doc_name = new_name.strip()
        for c in self.chunks:
            if c.doc_id == doc.doc_id:
                c.doc_name = new_name.strip()
        self._invalidate_caches()
        self._rebuild_index()
        return doc

    def get_document_page(self, doc_id: str, page_number: int) -> Optional[Dict[str, Any]]:
        """Retrieves page text and metadata for provenance & citation display."""
        lookup = self.build_page_lookup()
        key = (doc_id, page_number)
        if doc_id in self.documents and not any(c.doc_id == doc_id and c.page_number == page_number for c in self.chunks):
            return None
        entry = lookup.get(key)
        if not entry:
            entry = lookup.get((doc_id.lower(), page_number))
        if not entry:
            doc = self.get_document(doc_id)
            if doc:
                entry = lookup.get((doc.doc_name, page_number)) or lookup.get((doc.doc_id, page_number))
        if not entry:
            return None

        raw_text = entry.get("full_page_text", entry.get("text", ""))
        line_count = entry.get("total_lines", len(raw_text.splitlines()))
        doc_hash = entry.get("doc_hash", "")
        doc_version = entry.get("doc_version", "v1")
        page_hash = hashlib.sha256(raw_text.encode("utf-8")).hexdigest()

        return {
            "page_id": page_number,
            "doc_id": doc_id,
            "page_number": page_number,
            "line_count": line_count,
            "raw_text": raw_text,
            "page_hash": page_hash,
            "created_at": datetime.now().isoformat(),
            "doc_hash": doc_hash,
            "doc_version": doc_version,
            "partial": False,
        }

    def get_document_chunks(self, doc_id: str) -> List[DocumentChunk]:
        """Returns all chunks belonging to a document by doc_id or doc_name."""
        target = doc_id.lower().strip()
        return [
            c for c in self.chunks
            if c.doc_id.lower().strip() == target or c.doc_name.lower().strip() == target
        ]

    def ingest_text_document(
        self,
        doc_id: str,
        doc_name: str,
        pages: List[Tuple[int, str]],
        doc_version: str = "v1",
        doc_hash: str = "",
    ) -> int:
        """
        Ingests multi-page text documents (PDF/TXT) broken down into sliding window chunks
        with start_line and end_line tracking and 2-line overlap.
        """
        if not doc_hash:
            raw_text = "\n\n".join(text for _, text in pages)
            doc_hash = hashlib.sha256(raw_text.encode("utf-8")).hexdigest()

        added_chunks: List[DocumentChunk] = []
        total_lines_doc = 0

        for page_num, page_text in pages:
            lines = page_text.splitlines()
            page_total_lines = len(lines) if lines else 1
            total_lines_doc += page_total_lines

            # If page is compact, create a single chunk
            total_chars = sum(len(l) for l in lines)
            if total_chars <= 900 and len(lines) <= 16:
                chunk_text = "\n".join(lines).strip()
                if chunk_text:
                    added_chunks.append(
                        DocumentChunk(
                            chunk_id=f"{doc_id}_p{page_num}_c0",
                            doc_id=doc_id,
                            doc_name=doc_name,
                            page_number=page_num,
                            start_line=1,
                            end_line=page_total_lines,
                            section_header=f"Page {page_num}, Lines 1-{page_total_lines}",
                            text=chunk_text,
                            doc_version=doc_version,
                            doc_hash=doc_hash,
                        )
                    )
            else:
                # Sliding window with overlap
                curr_idx = 0
                chunk_idx = 0
                n_lines = len(lines)
                while curr_idx < n_lines:
                    while curr_idx < n_lines and not lines[curr_idx].strip():
                        curr_idx += 1
                    if curr_idx >= n_lines:
                        break

                    start_l = curr_idx + 1
                    window = []
                    char_count = 0
                    end_idx = curr_idx

                    while end_idx < n_lines:
                        l_str = lines[end_idx]
                        window.append(l_str)
                        char_count += len(l_str) + 1
                        end_idx += 1
                        if char_count >= 400 and ((not l_str.strip()) or (len(window) >= 8 and l_str.strip().endswith("."))):
                            break
                        if char_count >= 950 or len(window) >= 18:
                            break

                    while window and not window[-1].strip():
                        window.pop()
                        end_idx -= 1

                    if window:
                        end_l = start_l + len(window) - 1
                        c_text = "\n".join(window).strip()
                        if c_text:
                            added_chunks.append(
                                DocumentChunk(
                                    chunk_id=f"{doc_id}_p{page_num}_c{chunk_idx}",
                                    doc_id=doc_id,
                                    doc_name=doc_name,
                                    page_number=page_num,
                                    start_line=start_l,
                                    end_line=end_l,
                                    section_header=f"Page {page_num}, Lines {start_l}-{end_l}",
                                    text=c_text,
                                    doc_version=doc_version,
                                    doc_hash=doc_hash,
                                )
                            )
                            chunk_idx += 1

                    next_idx = max(curr_idx + 1, end_idx - 2)
                    if next_idx <= curr_idx:
                        next_idx = curr_idx + 1
                    curr_idx = next_idx

        metadata = DocumentMetadata(
            doc_id=doc_id,
            doc_name=doc_name,
            file_type="pdf" if doc_name.lower().endswith(".pdf") else "txt",
            page_count=len(pages),
            chunk_count=len(added_chunks),
            total_lines=total_lines_doc,
            file_hash=doc_hash,
            version_id=doc_version,
            uploaded_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            is_selected=True,
        )

        self.documents[doc_id] = metadata
        self.chunks.extend(added_chunks)
        self._invalidate_caches()
        self._append_bm25_chunks(added_chunks)
        return len(added_chunks)

    def ingest_csv_tasks(self, doc_id: str, doc_name: str, csv_content: str) -> int:
        """Ingests structured CSV task records with row-level provenance and line locators."""
        doc_hash = hashlib.sha256(csv_content.encode("utf-8")).hexdigest()
        reader = csv.DictReader(io.StringIO(csv_content))
        added_chunks: List[DocumentChunk] = []

        for row_idx, row in enumerate(reader, start=1):
            row_str = " | ".join(f"{k}: {v}" for k, v in row.items() if v is not None)
            chunk = DocumentChunk(
                chunk_id=f"{doc_id}_row{row_idx}",
                doc_id=doc_id,
                doc_name=doc_name,
                page_number=row_idx,
                start_line=row_idx,
                end_line=row_idx,
                section_header=f"CSV Row {row_idx}",
                text=row_str,
                doc_version="v1",
                doc_hash=doc_hash,
            )
            added_chunks.append(chunk)

        metadata = DocumentMetadata(
            doc_id=doc_id,
            doc_name=doc_name,
            file_type="csv",
            page_count=len(added_chunks),
            chunk_count=len(added_chunks),
            total_lines=len(added_chunks),
            file_hash=doc_hash,
            version_id="v1",
            uploaded_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            is_selected=True,
        )

        self.documents[doc_id] = metadata
        self.chunks.extend(added_chunks)
        self._invalidate_caches()
        self._append_bm25_chunks(added_chunks)
        return len(added_chunks)

    def _rebuild_index(self) -> None:
        """Rebuilds the BM25 lexical index over all indexed chunks with Vietnamese-English tokenizer."""
        if not self.chunks:
            self._bm25 = None
            self._bm25_nd = {}
            self._chunk_is_toc = []
            self._chunk_id_to_idx = {}
            return
        tokenized = [tokenize_vietnamese_english(c.text) for c in self.chunks]
        self._bm25 = BM25Okapi(tokenized)
        nd: Dict[str, int] = {}
        for df in self._bm25.doc_freqs:
            for w in df:
                nd[w] = nd.get(w, 0) + 1
        self._bm25_nd = nd
        self._chunk_is_toc = [_is_toc_text(c.text) for c in self.chunks]
        self._chunk_id_to_idx = {c.chunk_id: idx for idx, c in enumerate(self.chunks)}

    def _append_bm25_chunks(self, new_chunks: List[DocumentChunk]) -> None:
        """Incrementally updates the BM25 index when new chunks are appended."""
        if not new_chunks:
            if not self.chunks:
                self._rebuild_index()
            return
        if self._bm25 is None or len(self._bm25.doc_freqs) != len(self.chunks) - len(new_chunks):
            self._rebuild_index()
            return

        bm25 = self._bm25
        base_idx = len(self.chunks) - len(new_chunks)
        total_len = sum(bm25.doc_len)
        for offset, c in enumerate(new_chunks):
            doc_tokens = tokenize_vietnamese_english(c.text)
            bm25.doc_len.append(len(doc_tokens))
            total_len += len(doc_tokens)
            frequencies: Dict[str, int] = {}
            for word in doc_tokens:
                frequencies[word] = frequencies.get(word, 0) + 1
            bm25.doc_freqs.append(frequencies)
            for word in frequencies:
                self._bm25_nd[word] = self._bm25_nd.get(word, 0) + 1
            bm25.corpus_size += 1
            self._chunk_is_toc.append(_is_toc_text(c.text))
            self._chunk_id_to_idx[c.chunk_id] = base_idx + offset

        bm25.avgdl = total_len / bm25.corpus_size if bm25.corpus_size else 0.0
        if self._bm25_nd:
            bm25.idf.clear()
            bm25._calc_idf(self._bm25_nd)

    def search(
        self,
        query: str,
        top_k: int = 5,
        selected_doc_ids: Optional[List[str]] = None,
    ) -> List[DocumentChunk]:
        """
        Performs retrieval constrained by selected_doc_ids.
        - If selected_doc_ids is an empty list ([]): Returns [] (0 documents selected).
        - If selected_doc_ids is provided: Searches strictly within those documents.
        - If selected_doc_ids is None: Searches documents marked as is_selected in repository.
        """
        if not self.chunks or top_k <= 0:
            return []

        # Ensure BM25 index is aligned with current chunks (handles external direct mutations to self.chunks)
        if self._bm25 is None or len(self._bm25.doc_freqs) != len(self.chunks):
            self._rebuild_index()

        # 1. Filter eligible candidate chunks + original indices based on selected_doc_ids
        if selected_doc_ids is not None:
            if len(selected_doc_ids) == 0:
                # Rule: Empty selection must return empty, do NOT search everything
                return []
            target_ids = {d.strip().lower() for d in selected_doc_ids}
            eligible_pairs = [
                (idx, c) for idx, c in enumerate(self.chunks)
                if c.doc_id.lower() in target_ids or c.doc_name.lower() in target_ids
            ]
        else:
            selected_in_repo = {
                d_id.lower() for d_id, doc in self.documents.items() if doc.is_selected
            }
            if selected_in_repo:
                eligible_pairs = [
                    (idx, c) for idx, c in enumerate(self.chunks)
                    if c.doc_id.lower() in selected_in_repo or c.doc_name.lower() in selected_in_repo
                ]
            else:
                eligible_pairs = list(enumerate(self.chunks))

        if not eligible_pairs:
            return []

        eligible_indices = [idx for idx, _ in eligible_pairs]
        eligible = [c for _, c in eligible_pairs]
        n_eligible = len(eligible)

        # 2. Tokenize with enhanced Vietnamese-English tokenizer
        q_tokens = tokenize_vietnamese_english(query)
        if not q_tokens:
            return []

        use_cached_bm25 = (
            self._bm25 is not None
            and len(self._bm25.doc_freqs) == len(self.chunks)
            and len(self._chunk_is_toc) == len(self.chunks)
        )
        if use_cached_bm25:
            if n_eligible == len(self.chunks):
                bm25_scores = [float(x) for x in self._bm25.get_scores(q_tokens)]
            else:
                bm25_scores = [float(x) for x in self._bm25.get_batch_scores(q_tokens, eligible_indices)]
        else:
            tokenized_eligible = [tokenize_vietnamese_english(c.text) for c in eligible]
            bm25_model = BM25Okapi(tokenized_eligible)
            bm25_scores = [float(x) for x in bm25_model.get_scores(q_tokens)]

        max_bm25_raw = max(bm25_scores) if bm25_scores else 0.0
        max_bm25 = max_bm25_raw if max_bm25_raw > 0.0 else 1.0

        q_set = set(q_tokens)

        # Lexical ranking (BM25 with token-overlap tie-breaker)
        STOP_WORDS = {
            "và", "hoặc", "của", "cho", "là", "ở", "tại", "có", "các", "những", "một", "trong",
            "được", "với", "này", "đó", "nào", "mấy", "gồm", "như", "gì", "thế_nào", "sao",
            "thì", "đã", "sẽ", "đang", "bởi", "ra", "vào", "lại",
            "the", "a", "an", "and", "or", "of", "to", "in", "is", "are", "what", "which", "how", "it", "this", "that",
        }
        content_q_set = {t for t in q_set if t not in STOP_WORDS}
        effective_q_set = content_q_set if content_q_set else q_set
        q_eff_len = max(1, len(effective_q_set))

        if use_cached_bm25:
            df_list = self._bm25.doc_freqs
            overlaps = [
                sum(1 for t in effective_q_set if t in df_list[orig_idx]) / q_eff_len
                for orig_idx in eligible_indices
            ]
        else:
            overlaps = [
                len(effective_q_set & set(tokenize_vietnamese_english(c.text))) / q_eff_len
                for c in eligible
            ]

        norm_bm25_list = [bm25_scores[i] / max_bm25 for i in range(n_eligible)]
        lexical_scores = [
            0.6 * norm_bm25_list[i] + 0.4 * overlaps[i]
            for i in range(n_eligible)
        ]

        # Downweight Table of Contents / List of Figures when user seeks substantive content/explanation
        q_lower = query.lower()
        query_asks_content = any(
            w in q_lower
            for w in ["giải thích", "chi tiết", "nội dung", "như thế nào", "là gì", "yêu cầu", "tính năng", "feature", "explain", "describe", "detail", "how", "what"]
        ) and not any(w in q_lower for w in ["mục lục", "table of contents", "danh mục"])

        if query_asks_content:
            for i in range(n_eligible):
                is_toc = (
                    self._chunk_is_toc[eligible_indices[i]]
                    if use_cached_bm25
                    else _is_toc_text(eligible[i].text)
                )
                if is_toc:
                    bm25_scores[i] *= 0.15
                    lexical_scores[i] *= 0.15
                    norm_bm25_list[i] *= 0.15

        bm25_sorted_indices = sorted(
            range(n_eligible),
            key=lambda i: (bm25_scores[i], lexical_scores[i]),
            reverse=True,
        )
        rank_bm25_pos = [0] * n_eligible
        for r, idx in enumerate(bm25_sorted_indices, start=1):
            rank_bm25_pos[idx] = r

        # 3. Dense Vector Search (if embed_fn is available)
        dense_sims: Optional[List[float]] = None
        rank_dense_pos: Optional[List[int]] = None

        if self.dense_available and callable(self._embed_fn):
            try:
                with self._lock:
                    if not hasattr(self, "_query_embeddings") or not isinstance(self._query_embeddings, OrderedDict):
                        self._query_embeddings = OrderedDict(getattr(self, "_query_embeddings", {}))
                    if query in self._query_embeddings:
                        q_vec = self._query_embeddings[query]
                        self._query_embeddings.move_to_end(query)
                    else:
                        q_vec = None

                if q_vec is None:
                    query_embed_fn = getattr(self._embed_fn, "embed_queries", None)
                    q_vec = query_embed_fn([query]) if callable(query_embed_fn) else self._embed_fn([query])
                    if q_vec is not None and len(q_vec) > 0:
                        with self._lock:
                            self._query_embeddings[query] = q_vec
                            self._query_embeddings.move_to_end(query)
                            while len(self._query_embeddings) > self.MAX_QUERY_EMBED_CACHE:
                                self._query_embeddings.popitem(last=False)

                if q_vec is not None and len(q_vec) > 0:
                    with self._lock:
                        if not hasattr(self, "_chunk_embeddings"):
                            self._chunk_embeddings = {}
                        uncached = [c for c in eligible if c.chunk_id not in self._chunk_embeddings]

                    if uncached:
                        passage_embed_fn = getattr(self._embed_fn, "embed_passages", None)
                        passage_texts = [c.text for c in uncached]
                        new_vecs = (
                            passage_embed_fn(passage_texts)
                            if callable(passage_embed_fn)
                            else self._embed_fn(passage_texts)
                        )
                        if new_vecs is not None and len(new_vecs) == len(uncached):
                            with self._lock:
                                for c, v in zip(uncached, new_vecs):
                                    self._chunk_embeddings[c.chunk_id] = v
                                self._emb_matrix = None
                                self._emb_norms = None
                                self._emb_matrix_count = -1

                    import numpy as np

                    q_arr = np.asarray(q_vec[0], dtype=np.float32)
                    q_norm = float(np.linalg.norm(q_arr))

                    sims_arr = None
                    with self._lock:
                        if (
                            self._emb_matrix is None or self._emb_matrix_count != len(self.chunks)
                        ) and len(self._chunk_embeddings) >= len(self.chunks):
                            all_vecs = [self._chunk_embeddings.get(c.chunk_id) for c in self.chunks]
                            if all(v is not None for v in all_vecs):
                                mat = np.asarray(all_vecs, dtype=np.float32)
                                norms = np.linalg.norm(mat, axis=1)
                                self._emb_matrix = mat
                                self._emb_norms = np.maximum(norms, 1e-9)
                                self._emb_matrix_count = len(self.chunks)
                                # Replace dict entries with views into contiguous matrix to avoid duplicate RAM
                                for i_c, c_obj in enumerate(self.chunks):
                                    self._chunk_embeddings[c_obj.chunk_id] = mat[i_c]

                        if self._emb_matrix is not None and self._emb_matrix_count == len(self.chunks):
                            if n_eligible == len(self.chunks):
                                c_mat = self._emb_matrix
                                c_norms = self._emb_norms
                            else:
                                c_mat = self._emb_matrix[eligible_indices]
                                c_norms = self._emb_norms[eligible_indices]
                            denom = np.maximum(c_norms * max(q_norm, 1e-9), 1e-9)
                            sims_arr = np.dot(c_mat, q_arr) / denom
                        else:
                            c_vecs = [self._chunk_embeddings.get(c.chunk_id) for c in eligible]
                            if all(v is not None for v in c_vecs):
                                c_arr = np.asarray(c_vecs, dtype=np.float32)
                                c_norms = np.linalg.norm(c_arr, axis=1)
                                denom = np.maximum(c_norms * max(q_norm, 1e-9), 1e-9)
                                sims_arr = np.dot(c_arr, q_arr) / denom

                    if sims_arr is not None:
                        dense_sims = [float(x) for x in sims_arr]
                        dense_sorted_indices = np.argsort(-sims_arr, kind="mergesort")
                        rank_dense_pos = [0] * n_eligible
                        for r, idx in enumerate(dense_sorted_indices, start=1):
                            rank_dense_pos[int(idx)] = r
            except Exception:
                dense_sims = None
                rank_dense_pos = None

        # 4. Reciprocal Rank Fusion (RRF) & Absolute Relevance Score Calibration
        score_floor = float(getattr(self._embed_fn, "score_floor", 0.0) or 0.0)
        has_floor = 0.0 < score_floor < 1.0
        base_scores: List[float] = [0.0] * n_eligible
        d_sims_cal: List[float] = [0.0] * n_eligible
        rrf_scores: List[float] = [0.0] * n_eligible

        for i in range(n_eligible):
            r_bm25 = rank_bm25_pos[i]
            lex_score = 0.6 * norm_bm25_list[i] + 0.4 * overlaps[i]
            if dense_sims is not None and rank_dense_pos is not None:
                r_d = rank_dense_pos[i]
                raw_sim = dense_sims[i]
                d_sim = max(0.0, (raw_sim - score_floor) / (1.0 - score_floor)) if has_floor else raw_sim
                d_sims_cal[i] = round(d_sim, 4)
                rrf_scores[i] = round(1.0 / (60.0 + r_bm25) + 1.0 / (60.0 + r_d), 6)
                base_scores[i] = round(min(1.0, max(0.0, max(d_sim, lex_score))), 4)
            else:
                rrf_scores[i] = round(1.0 / (60.0 + r_bm25), 6)
                base_scores[i] = round(min(1.0, max(0.0, lex_score)), 4)

        # 5. Exact Branch-and-Bound Pinpoint Reranker (materializes DocumentChunk copies only for viable top-k candidates)
        import heapq

        if n_eligible <= top_k:
            candidate_indices = list(range(n_eligible))
        else:
            kth_base = heapq.nlargest(top_k, base_scores)[-1]
            # Max pinpoint bonus is 0.42 (0.15 + 0.12 + 0.15), or 0.084 when base_score < 0.10
            candidate_indices = [
                i for i in range(n_eligible)
                if base_scores[i] + (0.084 if base_scores[i] < 0.10 else 0.42) >= kth_base
            ]

        is_temporal_q = any(w in q_lower for w in ["khi nào", "hạn chót", "hạn nộp", "thời hạn", "deadline", "ngày", "tuần", "tháng", "when", "due"])
        is_numeric_q = any(w in q_lower for w in ["bao nhiêu", "mấy", "tỷ lệ", "phần trăm", "điểm", "trang", "pages", "how many", "count"])
        clean_q_phrase = re.sub(r"[^\w\s]", "", q_lower).strip()

        scored_chunks: List[DocumentChunk] = []
        for i in candidate_indices:
            chunk = eligible[i]
            c_copy = chunk.model_copy()
            c_copy.bm25_score = round(norm_bm25_list[i], 4)
            c_copy.dense_score = d_sims_cal[i] if dense_sims is not None else 0.0
            c_copy.rrf_score = rrf_scores[i]

            c_text_lower = c_copy.text.lower()
            pinpoint_bonus = 0.0

            if len(clean_q_phrase) >= 6 and clean_q_phrase in c_text_lower:
                pinpoint_bonus += 0.15

            if is_temporal_q:
                has_date = bool(re.search(r"\b(\d{1,2}[/-]\d{1,2}[/-]\d{2,4}|\d{4}-\d{2}-\d{2}|ngày\s*\d{1,2}|tháng\s*\d{1,2})\b", c_copy.text))
                has_deadline_kw = any(w in c_text_lower for w in ["deadline", "hạn nộp", "thời hạn", "hạn chót", "submission", "due"])
                if has_date or has_deadline_kw:
                    pinpoint_bonus += 0.12

            if is_numeric_q:
                has_number_unit = bool(re.search(r"\b\d+([–-]\d+)?\s*(trang|pages|%|điểm|ngày|days|tuần)\b", c_copy.text))
                has_number = bool(re.search(r"\b\d+([–-]\d+)?\b", c_copy.text))
                if has_number_unit:
                    pinpoint_bonus += 0.15
                elif has_number:
                    pinpoint_bonus += 0.08

            if base_scores[i] < 0.10:
                pinpoint_bonus *= 0.2

            c_copy.pinpoint_score = round(pinpoint_bonus, 4)
            c_copy.score = round(min(1.0, base_scores[i] + pinpoint_bonus), 4)
            scored_chunks.append(c_copy)

        scored_chunks.sort(key=lambda x: (x.score, x.pinpoint_score, x.rrf_score), reverse=True)
        return scored_chunks[:top_k]

    def build_page_lookup(self) -> Dict[Tuple[str, int], Dict[str, Any]]:
        """
        Constructs page-level deduplicated text map with line locators,
        hash, and version metadata for deterministic citation verification.
        Eliminates duplicate boundary lines caused by 2-line sliding window overlap.
        Registers case-insensitive and extension-tolerant doc_id aliases.
        """
        if self._page_lookup_cache is not None and self._page_lookup_chunk_count == len(self.chunks):
            return self._page_lookup_cache

        # Step 1: Collect ordered lines per (doc_id, page_number)
        page_lines_map: Dict[Tuple[str, int], Dict[int, str]] = {}
        page_meta_map: Dict[Tuple[str, int], Dict[str, Any]] = {}

        for c in self.chunks:
            p_key = (c.doc_id, c.page_number)
            if p_key not in page_lines_map:
                page_lines_map[p_key] = {}
                page_meta_map[p_key] = {
                    "doc_version": c.doc_version,
                    "version_id": c.doc_version,
                    "doc_hash": c.doc_hash,
                    "doc_name": c.doc_name,
                    "doc_id": c.doc_id,
                }

            lines = c.text.splitlines()
            start_l = c.start_line if c.start_line is not None else 1
            for idx, line in enumerate(lines):
                line_no = start_l + idx
                # Store or update line content (deduplicating overlapping lines seamlessly)
                page_lines_map[p_key][line_no] = line

        # Step 2: Assemble clean, non-duplicated full page texts
        lookup: Dict[Tuple[str, int], Dict[str, Any]] = {}

        for (doc_id, page_num), lines_dict in page_lines_map.items():
            sorted_line_nos = sorted(lines_dict.keys())
            if sorted_line_nos:
                min_line = sorted_line_nos[0]
                max_line = sorted_line_nos[-1]
                # Preserve physical line numbers even when ingestion trimmed blank
                # lines between chunks. The evidence viewer uses these coordinates.
                clean_page_text = "\n".join(lines_dict.get(ln, "") for ln in range(1, max_line + 1))
            else:
                clean_page_text = ""
                min_line, max_line = 1, 1

            meta = page_meta_map.get((doc_id, page_num), {})
            entry = {
                "text": clean_page_text,
                "full_page_text": clean_page_text,
                "total_lines": max_line,
                "doc_version": meta.get("doc_version", "v1"),
                "version_id": meta.get("doc_version", "v1"),
                "doc_hash": meta.get("doc_hash", ""),
                "lines": (min_line, max_line),
            }

            # Register standard key
            lookup[(doc_id, page_num)] = entry

            # Register alias keys: doc_name, case-insensitive, and without extension
            doc_name = meta.get("doc_name", doc_id)
            alias_keys = [
                (doc_name, page_num),
                (doc_id.lower(), page_num),
                (doc_name.lower(), page_num),
            ]
            if "." in doc_id:
                no_ext = doc_id.rsplit(".", 1)[0]
                alias_keys.extend([(no_ext, page_num), (no_ext.lower(), page_num)])
            if "." in doc_name:
                no_ext_name = doc_name.rsplit(".", 1)[0]
                alias_keys.extend([(no_ext_name, page_num), (no_ext_name.lower(), page_num)])

            for ak in alias_keys:
                if ak not in lookup:
                    lookup[ak] = entry

        self._page_lookup_cache = lookup
        self._page_lookup_chunk_count = len(self.chunks)
        return lookup

    def seed_demo_workspace(self) -> None:
        """Seeds default CSC10014 project brief and workspace data with line locators."""
        self.ingest_text_document(
            doc_id="Project_Brief.pdf",
            doc_name="Project_Brief.pdf",
            pages=[
                (
                    3,
                    "Minimum System Requirements: R1 Problem boundary, R2 Deterministic capability, "
                    "R3 Data retrieval capability, R4 AI-enabled capability, R5 Routing orchestration.\n"
                    "All R2 algorithms must be 100% pure Python standard library without external dependencies.",
                ),
                (
                    6,
                    "Submission Package: 01 Engineering Report (12-18 pages recommended), "
                    "02 Source Repository and Demo, 03 Architecture Pack, 04 Evaluation Pack.\n"
                    "Late submissions without prior approval will be subject to deduction.",
                ),
            ],
            doc_version="v1",
        )


def create_ollama_embed_fn() -> Optional[Callable[[List[str]], Optional[List[List[float]]]]]:
    """
    Creates a fast, batch-capable dense embedding function using local Ollama nomic-embed-text.
    Gracefully returns None if Ollama or nomic-embed-text is offline.
    """
    import urllib.request
    import json
    from backend.core.config import settings

    def embed_texts(texts: List[str]) -> Optional[List[List[float]]]:
        if not texts:
            return []
        try:
            payload = json.dumps({"model": settings.ollama_embed_model, "input": texts}).encode("utf-8")
            req = urllib.request.Request(
                f"{settings.ollama_base_url}/api/embed",
                data=payload,
                headers={"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(req, timeout=12.0) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                return data.get("embeddings", [])
        except Exception:
            return None

    try:
        probe = embed_texts(["workspace ai test probe"])
        if probe and len(probe) == 1 and len(probe[0]) > 0:
            return embed_texts
    except Exception:
        pass
    return None


# Backward compatibility aliases (embed_fn is injected by QAService so CPU FastEmbed takes priority)
HybridWorkspaceIndex = WorkspaceRepository
workspace_repository = WorkspaceRepository()

__all__ = [
    "HybridWorkspaceIndex",
    "WorkspaceRepository",
    "workspace_repository",
    "tokenize_vietnamese_english",
    "create_ollama_embed_fn",
]
