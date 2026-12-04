from __future__ import annotations

from dataclasses import dataclass, field
import json
import os
import re
import threading
import time
from typing import Any, Dict, List, Optional, Tuple
import httpx

from backend.core.config import settings
from backend.core.quota_context import current_account, current_provider
from backend.core.schemas import DocumentChunk, GeneratedClaim
from backend.providers.prompts import (
    build_email_prompt,
    build_qa_prompt,
    build_summary_prompt,
)


class LLMProviderError(RuntimeError):
    """Structured error raised when the selected model provider fails or is misconfigured."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class EmailDraftUnavailable(LLMProviderError):
    """Raised when the selected model could not produce a usable email draft."""

    def __init__(self, message: str, code: str = "PROVIDER_UNAVAILABLE") -> None:
        super().__init__(code, message)


@dataclass
class GroundedQABundle:
    """Structured QA output preserving both the synthesized answer and per-claim citations."""

    answer: str
    claims: List[GeneratedClaim] = field(default_factory=list)
    abstain: bool = False
    provider_used: str = "mock"
    offline_extractive: bool = False


def _safe_int(value: Any, default: int) -> int:
    try:
        if value is None or isinstance(value, bool):
            return default
        return int(value)
    except (ValueError, TypeError):
        return default


def _safe_parse_json(text: str) -> Optional[dict]:
    """
    Safely extracts and parses JSON object from LLM response,
    stripping markdown fences or trailing conversational text.
    """
    if not text or not text.strip():
        return None

    cleaned = text.strip()

    if "```json" in cleaned:
        match = re.search(r"```json\s*(.*?)\s*```", cleaned, re.DOTALL)
        if match:
            cleaned = match.group(1).strip()
    elif "```" in cleaned:
        match = re.search(r"```\s*(.*?)\s*```", cleaned, re.DOTALL)
        if match:
            cleaned = match.group(1).strip()

    try:
        data = json.loads(cleaned)
        if isinstance(data, dict):
            return data
    except Exception:
        pass

    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end != -1 and end > start:
        candidate = cleaned[start : end + 1]
        try:
            data = json.loads(candidate)
            if isinstance(data, dict):
                return data
        except Exception:
            pass

    return None


def _resolve_chunk_for_citation(
    cit_doc_id: str,
    cit_page: Optional[int],
    chunks: List[DocumentChunk],
) -> DocumentChunk:
    """Finds the best matching chunk in retrieved candidates for provenance metadata."""
    target = (cit_doc_id or "").strip().lower()
    target_stem = target.rsplit(".", 1)[0] if "." in target else target

    candidates: List[DocumentChunk] = []
    for c in chunks:
        c_id = c.doc_id.lower()
        c_name = c.doc_name.lower()
        c_stem = c_name.rsplit(".", 1)[0] if "." in c_name else c_name
        if target and (target == c_id or target == c_name or target_stem == c_stem):
            candidates.append(c)

    if candidates:
        if cit_page is not None:
            for c in candidates:
                if c.page_number == cit_page:
                    return c
        return candidates[0]

    return chunks[0]


class LLMProvider:
    """
    R4 AI Capability with Strict Provider Selection:
    Supports local Ollama, cloud Gemini API, deterministic Mock mode, and Offline extractive mode.
    Never silently routes local Ollama requests to Gemini cloud.
    """

    def __init__(self) -> None:
        self._tags_lock = threading.Lock()
        self._tags_cache: Optional[Tuple[float, str, bool, List[str]]] = None

    def active_provider_mode(self) -> str:
        """Returns canonical active provider mode respecting WORKSPACE_OFFLINE_ONLY."""
        if os.getenv("WORKSPACE_OFFLINE_ONLY", "false").strip().lower() == "true":
            return "offline"
        scoped = current_provider.get()
        if scoped in ("ollama", "gemini"):
            return scoped  # the signed-in user's own choice for this request
        mode = (settings.llm_provider or "mock").strip().lower()
        if mode in ("ollama", "gemini", "mock", "offline"):
            return mode
        return "mock"

    def invalidate_ollama_cache(self) -> None:
        """Clears cached Ollama /api/tags availability and model list."""
        with self._tags_lock:
            self._tags_cache = None

    def _fetch_ollama_tags(self, force_refresh: bool = False) -> Tuple[bool, List[str]]:
        """Fetches and caches Ollama /api/tags status and model names within TTL."""
        base_url = settings.ollama_base_url.rstrip("/")
        ttl = max(0.0, float(settings.ollama_tags_cache_ttl))
        now = time.monotonic()

        if not force_refresh and ttl > 0:
            with self._tags_lock:
                if self._tags_cache is not None:
                    cached_at, cached_url, cached_online, cached_names = self._tags_cache
                    if cached_url == base_url and (now - cached_at) < ttl:
                        return cached_online, list(cached_names)

        online = False
        names: List[str] = []
        try:
            # A CPU-bound Ollama that is busy generating can take a few seconds to answer /api/tags.
            resp = httpx.get(
                f"{base_url}/api/tags",
                timeout=httpx.Timeout(5.0, connect=1.0),
            )
            if resp.status_code == 200:
                tags = resp.json().get("models", [])
                names = [m.get("name", "") for m in tags if m.get("name")]
                online = True
        except httpx.TimeoutException:
            # Slow is not offline: keep the last known good answer instead of failing the request.
            with self._tags_lock:
                previous = self._tags_cache
            if previous is not None and previous[1] == base_url and previous[2]:
                online, names = True, list(previous[3])
        except Exception:
            online = False
            names = []

        with self._tags_lock:
            # Re-check an offline daemon soon instead of pinning "offline" for the whole TTL.
            cached_at = time.monotonic() if online else time.monotonic() - max(0.0, ttl - 3.0)
            self._tags_cache = (cached_at, base_url, online, list(names))
        return online, names

    def is_ollama_online(self) -> bool:
        """Fast cached health check to verify if local Ollama daemon is reachable."""
        online, _ = self._fetch_ollama_tags()
        return online

    def is_gemini_configured(self) -> bool:
        """Checks if a valid Google Gemini API key is configured."""
        key = (settings.gemini_api_key or "").strip()
        return bool(key and key != "your_gemini_api_key_here" and len(key) > 10)

    def call_gemini(
        self,
        prompt: str,
        enforce_json: bool = False,
        temperature: float = 0.1,
        *,
        raise_on_error: bool = False,
    ) -> Optional[str]:
        """
        Calls Google Gemini REST API using x-goog-api-key header (never URL query parameter).
        """
        if not self.is_gemini_configured():
            if raise_on_error:
                raise LLMProviderError(
                    "PROVIDER_NOT_CONFIGURED",
                    "Chưa cấu hình Gemini API key hợp lệ. Vui lòng nhập API key hoặc chuyển sang Ollama.",
                )
            return None

        models_to_try = [settings.gemini_model]
        for fallback_m in ["gemini-flash-lite-latest", "gemini-flash-latest"]:
            if fallback_m not in models_to_try:
                models_to_try.append(fallback_m)

        gen_config: Dict[str, Any] = {
            "temperature": temperature,
            "maxOutputTokens": 2048,
        }
        if enforce_json:
            gen_config["responseMimeType"] = "application/json"

        payload = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": gen_config,
        }
        headers = {"x-goog-api-key": settings.gemini_api_key.strip()}

        last_err: Optional[LLMProviderError] = None
        for model_name in models_to_try:
            url = (
                f"https://generativelanguage.googleapis.com/v1beta/models/"
                f"{model_name}:generateContent"
            )
            reservation = None
            account_id = current_account.get()
            if account_id and settings.quota_enabled:
                from backend.services import quota_service  # lazy: avoids an import cycle

                quota_service.acquire_rate_slot(account_id)
                reservation = quota_service.reserve(account_id, 1, action="gemini_call", model=model_name)
            try:
                resp = httpx.post(
                    url,
                    headers=headers,
                    json=payload,
                    timeout=httpx.Timeout(30.0, connect=3.0),
                )
                if resp.status_code == 200:
                    data = resp.json()
                    candidates = data.get("candidates", [])
                    if candidates:
                        parts = candidates[0].get("content", {}).get("parts", [])
                        if parts:
                            text = str(parts[0].get("text", "")).strip()
                            if text:
                                return text
                    last_err = LLMProviderError(
                        "PROVIDER_INVALID_RESPONSE",
                        "Gemini không trả về nội dung hợp lệ cho yêu cầu này.",
                    )
                elif resp.status_code in (401, 403):
                    last_err = LLMProviderError(
                        "PROVIDER_AUTH_FAILED",
                        "Gemini API key không hợp lệ hoặc không có quyền truy cập.",
                    )
                    break
                elif resp.status_code == 429:
                    last_err = LLMProviderError(
                        "PROVIDER_RATE_LIMITED",
                        "Gemini đang giới hạn tốc độ hoặc hết quota. Vui lòng thử lại sau.",
                    )
                else:
                    last_err = LLMProviderError(
                        "PROVIDER_UNAVAILABLE",
                        f"Dịch vụ Gemini trả lỗi HTTP {resp.status_code}.",
                    )
            except httpx.TimeoutException:
                if reservation:  # the request may not have reached Google: do not bill the user
                    quota_service.refund(reservation)
                last_err = LLMProviderError(
                    "PROVIDER_TIMEOUT",
                    "Hết thời gian chờ phản hồi từ Gemini. Vui lòng thử lại.",
                )
            except httpx.HTTPError:
                if reservation:
                    quota_service.refund(reservation)
                last_err = LLMProviderError(
                    "PROVIDER_UNAVAILABLE",
                    "Không kết nối được tới dịch vụ Gemini. Kiểm tra mạng hoặc chuyển sang Ollama.",
                )
            except Exception:
                last_err = LLMProviderError(
                    "PROVIDER_INVALID_RESPONSE",
                    "Không thể đọc phản hồi từ Gemini.",
                )

        if raise_on_error and last_err is not None:
            raise last_err
        return None

    def get_effective_ollama_model(self) -> str:
        """Resolves the best available local Ollama model using cached /api/tags."""
        online, names = self._fetch_ollama_tags()
        if online and names:
            if settings.ollama_model in names:
                return settings.ollama_model
            for n in names:
                if "qwen3.5" in n.lower():
                    return n
            for n in names:
                if "qwen2.5" in n.lower():
                    return n
            for n in names:
                if "qwen" in n.lower():
                    return n
            return names[0]
        return settings.ollama_model

    def call_ollama(
        self,
        prompt: str,
        enforce_json: bool = False,
        *,
        raise_on_error: bool = False,
        response_schema: Optional[dict] = None,
    ) -> Optional[str]:
        """
        Calls local Ollama instance with configured optimization options.
        When `raise_on_error=True`, never hides connection/timeout/model errors.
        """
        if not self.is_ollama_online():
            if raise_on_error:
                raise LLMProviderError(
                    "PROVIDER_UNAVAILABLE",
                    "Không kết nối được tới Ollama cục bộ. Vui lòng khởi động Ollama hoặc chủ động chuyển provider.",
                )
            return None

        active_model = self.get_effective_ollama_model()
        payload: Dict[str, Any] = {
            "model": active_model,
            "prompt": prompt,
            "stream": False,
            "keep_alive": settings.ollama_keep_alive,
            "options": {
                "num_ctx": settings.ollama_num_ctx,
                "num_predict": settings.ollama_num_predict,
                "temperature": 0.0,
                "top_p": 0.85,
                "repeat_penalty": 1.1,
            },
        }
        if enforce_json:
            payload["format"] = response_schema or "json"

        try:
            resp = httpx.post(
                f"{settings.ollama_base_url.rstrip('/')}/api/generate",
                json=payload,
                timeout=httpx.Timeout(120.0, connect=3.0),
            )
            if resp.status_code == 200:
                text = str(resp.json().get("response", "")).strip()
                if text:
                    return text
                if raise_on_error:
                    raise LLMProviderError(
                        "PROVIDER_INVALID_RESPONSE",
                        "Ollama trả về phản hồi rỗng. Vui lòng thử lại.",
                    )
                return None
            self.invalidate_ollama_cache()
            if raise_on_error:
                raise LLMProviderError(
                    "PROVIDER_UNAVAILABLE",
                    f"Ollama trả lỗi HTTP {resp.status_code} cho model '{active_model}'.",
                )
        except LLMProviderError:
            raise
        except httpx.TimeoutException:
            self.invalidate_ollama_cache()
            if raise_on_error:
                raise LLMProviderError(
                    "PROVIDER_TIMEOUT",
                    "Ollama xử lý quá thời gian chờ. Hãy thử câu hỏi ngắn gọn hơn hoặc giảm số tài liệu.",
                )
        except Exception:
            self.invalidate_ollama_cache()
            if raise_on_error:
                raise LLMProviderError(
                    "PROVIDER_UNAVAILABLE",
                    "Mất kết nối với Ollama cục bộ trong lúc tạo câu trả lời.",
                )
        return None

    def _call_selected_provider(self, prompt: str, enforce_json: bool = False, response_schema: Optional[dict] = None) -> str:
        """Strictly invokes only the selected provider without cross-provider cloud fallback."""
        mode = self.active_provider_mode()
        if mode == "ollama":
            options = {"response_schema": response_schema} if response_schema is not None else {}
            res = self.call_ollama(prompt, enforce_json=enforce_json, raise_on_error=True, **options)
            if not res:
                raise LLMProviderError("PROVIDER_INVALID_RESPONSE", "Ollama không trả về dữ liệu.")
            return res
        if mode == "gemini":
            res = self.call_gemini(prompt, enforce_json=enforce_json, raise_on_error=True)
            if not res:
                raise LLMProviderError("PROVIDER_INVALID_RESPONSE", "Gemini không trả về dữ liệu.")
            return res
        raise LLMProviderError("PROVIDER_INVALID_CONFIG", f"Provider '{mode}' không hỗ trợ gọi LLM trực tiếp.")

    def synthesize_smart_answer(self, query: str, chunks: List[DocumentChunk]) -> str:
        """
        Extracts verbatim evidence segments directly from retrieved chunks for mock/offline mode.
        Never uses hardcoded answers by demo filename and explicitly labels offline extracts.
        """
        if not chunks:
            return "Không tìm thấy nội dung liên quan trong các tài liệu hiện có."

        evidence_sections: List[str] = []
        for c in chunks[:2]:
            c_text = c.text.strip()
            if not c_text:
                continue
            loc = f"{c.doc_name}, Trang {c.page_number}"
            if c.start_line and c.end_line:
                loc += f", Dòng {c.start_line}-{c.end_line}"
            evidence_sections.append(f"**[{loc}]**:\n{c_text}")

        body = "\n\n".join(evidence_sections) if evidence_sections else chunks[0].text.strip()
        return f"[Trích đoạn tìm thấy trong nguồn (chế độ ngoại tuyến)]\n\n{body}"

    def generate_grounded_qa_bundle(
        self,
        query: str,
        chunks: List[DocumentChunk],
        conversation_history: Optional[List[Dict[str, str]]] = None,
    ) -> GroundedQABundle:
        """
        Generates a synthesized answer and grounded citation claims using only the configured provider.
        Raises LLMProviderError if an active online/local model provider fails or returns invalid JSON.
        """
        if not chunks:
            return GroundedQABundle(answer="", claims=[], abstain=True, provider_used=self.active_provider_mode())

        mode = self.active_provider_mode()

        # Offline / Mock deterministic extraction directly from retrieved chunks (1 claim per top chunk)
        if mode in ("mock", "offline"):
            claims: List[GeneratedClaim] = []
            answer_parts: List[str] = []
            for c in chunks[:2]:
                clean_text = c.text.strip()
                if not clean_text:
                    continue
                first_line = next((ln.strip() for ln in clean_text.splitlines() if ln.strip()), clean_text[:160])
                loc = f"{c.doc_id}, Trang {c.page_number}"
                if c.start_line and c.end_line:
                    loc += f", Dòng {c.start_line}-{c.end_line}"
                answer_parts.append(f"{clean_text} [{loc}]")
                claims.append(
                    GeneratedClaim(
                        claim_text=clean_text,
                        cited_doc_id=c.doc_id,
                        cited_page=c.page_number,
                        cited_start_line=c.start_line,
                        cited_end_line=c.end_line,
                        doc_version=c.doc_version,
                        doc_hash=c.doc_hash,
                        evidence_quote=clean_text,
                    )
                )
            prefix = "[Trích đoạn tìm thấy trong nguồn (ngoại tuyến)] " if mode == "offline" else ""
            combined_answer = prefix + "\n\n".join(answer_parts) if answer_parts else ""
            return GroundedQABundle(
                answer=combined_answer,
                claims=claims,
                abstain=not bool(claims),
                provider_used=mode,
                offline_extractive=(mode == "offline"),
            )

        prompt = build_qa_prompt(query, chunks, conversation_history)
        raw_response = self._call_selected_provider(prompt, enforce_json=True)
        parsed = _safe_parse_json(raw_response)

        if not parsed or not isinstance(parsed, dict):
            raise LLMProviderError(
                "PROVIDER_INVALID_RESPONSE",
                "Model không trả về JSON đúng cấu trúc yêu cầu. Vui lòng thử lại.",
            )

        abstain_flag = bool(parsed.get("abstain", False))
        answer_text = str(parsed.get("answer", "")).strip()

        if abstain_flag:
            return GroundedQABundle(
                answer=answer_text,
                claims=[],
                abstain=True,
                provider_used=mode,
            )

        if not answer_text:
            raise LLMProviderError(
                "PROVIDER_INVALID_RESPONSE",
                "Model trả về câu trả lời trống. Vui lòng thử lại.",
            )

        raw_cits = parsed.get("citations", [])
        if not isinstance(raw_cits, list) or not raw_cits:
            # No citations provided by model -> cannot ground facts; return empty claims so verifier abstains
            return GroundedQABundle(
                answer=answer_text,
                claims=[],
                abstain=False,
                provider_used=mode,
            )

        claims_out: List[GeneratedClaim] = []
        for cit in raw_cits:
            if not isinstance(cit, dict):
                continue
            raw_doc_id = str(cit.get("doc_id") or "").strip()
            raw_page = _safe_int(cit.get("page"), -1)
            matched_chunk = _resolve_chunk_for_citation(
                raw_doc_id,
                raw_page if raw_page > 0 else None,
                chunks,
            )
            doc_id = raw_doc_id or matched_chunk.doc_id
            page = raw_page if raw_page > 0 else matched_chunk.page_number
            start_l = _safe_int(cit.get("line_start"), matched_chunk.start_line or 1)
            end_l = _safe_int(cit.get("line_end"), matched_chunk.end_line or start_l)
            if end_l < start_l:
                end_l = start_l
            raw_excerpt = str(
                cit.get("excerpt")
                or cit.get("evidence_quote")
                or cit.get("quote")
                or ""
            ).strip()
            # Strip synthetic [Dòng K] line labels injected by format_chunk_for_llm
            excerpt = re.sub(r"\[Dòng\s+\d+\]\s*", "", raw_excerpt).strip()
            claim_stmt = str(cit.get("claim") or cit.get("statement") or answer_text).strip()
            section_val = str(cit.get("section") or "").strip() or None

            claims_out.append(
                GeneratedClaim(
                    claim_text=claim_stmt,
                    section=section_val,
                    cited_doc_id=doc_id,
                    cited_page=page,
                    cited_start_line=start_l,
                    cited_end_line=end_l,
                    doc_version=matched_chunk.doc_version,
                    doc_hash=matched_chunk.doc_hash,
                    evidence_quote=excerpt,
                )
            )

        return GroundedQABundle(
            answer=answer_text,
            claims=claims_out,
            abstain=False,
            provider_used=mode,
        )

    def generate_grounded_qa(
        self,
        query: str,
        chunks: List[DocumentChunk],
        conversation_history: Optional[List[Dict[str, str]]] = None,
    ) -> List[GeneratedClaim]:
        """Backward-compatible helper returning only the list of GeneratedClaim objects."""
        return self.generate_grounded_qa_bundle(query, chunks, conversation_history).claims

    def generate_summary(self, doc_name: str, chunks: List[DocumentChunk]) -> str:
        """
        Generates a document summary strictly using the selected provider.
        Mock/offline mode produces a deterministic source-only summary without demo templates.
        """
        if not chunks:
            return f"Tài liệu `{doc_name}` hiện chưa có nội dung văn bản nào để tóm tắt."

        mode = self.active_provider_mode()
        if mode in ("ollama", "gemini"):
            prompt = build_summary_prompt(doc_name, chunks)
            schema = {"type": "object", "required": ["points"], "properties": {
                "points": {"type": "array", "maxItems": 5, "items": {
                    "type": "object", "additionalProperties": False,
                    "properties": {
                        "source": {"type": "string", "enum": [f"S{i}" for i in range(1, len(chunks) + 1)]},
                        "text": {"type": "string"},
                    },
                    "required": ["source", "text"],
                }},
            }}
            return self._call_selected_provider(prompt, enforce_json=True, response_schema=schema)

        # Deterministic offline/mock summary constructed strictly from actual chunks (zero demo hardcoding or invented numbers)
        sections: List[str] = []
        seen_pages = set()
        for c in chunks:
            if c.page_number in seen_pages and len(sections) >= 4:
                continue
            seen_pages.add(c.page_number)
            lines = [ln.strip() for ln in c.text.splitlines() if ln.strip()]
            if not lines:
                continue
            loc = f"Trang {c.page_number}"
            if c.start_line and c.end_line:
                loc += f", Dòng {c.start_line}-{c.end_line}"
            snippet = " ".join(lines[:3])
            sections.append(f"- **[{loc}]**: {snippet}")
            if len(sections) >= 8:
                break

        first_chunk = chunks[0]
        intro_lines = [ln.strip() for ln in first_chunk.text.splitlines() if ln.strip()]
        intro = " ".join(intro_lines[:2]) if intro_lines else first_chunk.text.strip()[:180]
        first_loc = f"Trang {first_chunk.page_number}"
        if first_chunk.start_line and first_chunk.end_line:
            first_loc += f", Dòng {first_chunk.start_line}-{first_chunk.end_line}"

        excerpts_str = "\n".join(sections) if sections else "- *Không có đoạn văn bản khả dụng.*"

        metric_bullets: List[str] = []
        date_pat = re.compile(r"\b(\d{1,2}[/-]\d{1,2}[/-]\d{2,4}|\d{4}-\d{2}-\d{2})\b")
        num_pat = re.compile(
            r"\b\d+(?:[–-]\d+)?\s*(?:trang|pages|%|điểm|ngày|tuần|hours|days|MB|GB)\b",
            re.IGNORECASE,
        )
        req_pat = re.compile(r"\b(R[1-9]\d?|REQ-[0-9]+|DELIV-0[1-9])\b", re.IGNORECASE)
        for c in chunks:
            matched_segments: List[str] = []
            for ln in c.text.splitlines():
                ln_s = ln.strip()
                if not ln_s:
                    continue
                if date_pat.search(ln_s) or num_pat.search(ln_s) or req_pat.search(ln_s):
                    matched_segments.append(ln_s)
            if matched_segments:
                loc = f"Trang {c.page_number}"
                if c.start_line and c.end_line:
                    loc += f", Dòng {c.start_line}-{c.end_line}"
                joined = " ".join(matched_segments[:2])
                metric_bullets.append(f"- **[{loc}]**: {joined}")
                if len(metric_bullets) >= 6:
                    break

        metrics_str = (
            "\n".join(metric_bullets)
            if metric_bullets
            else f"- **[Trang {first_chunk.page_number}]**: Tài liệu không ghi nhận mốc thời hạn hay chỉ số định lượng rõ rệt trong các đoạn đã đọc."
        )

        closing_chunk = chunks[-1]
        closing_lines = [ln.strip() for ln in closing_chunk.text.splitlines() if ln.strip()]
        takeaway_line = closing_lines[-1] if closing_lines else closing_chunk.text.strip()[:200]
        closing_loc = f"Trang {closing_chunk.page_number}"
        if closing_chunk.start_line and closing_chunk.end_line:
            closing_loc += f", Dòng {closing_chunk.start_line}-{closing_chunk.end_line}"

        prefix = "[Trích xuất ngoại tuyến từ nguồn] " if mode == "offline" else ""

        return (
            f"### 📄 {prefix}Tóm tắt Tài liệu: **{doc_name}**\n\n"
            f"#### 1. 🎯 Tổng quan (Executive Briefing)\n"
            f"- **[{first_loc}]**: {intro}\n\n"
            f"#### 2. 📌 Các Nội dung Trọng tâm (Core Themes)\n"
            f"{excerpts_str}\n\n"
            f"#### 3. ⏱️ Dữ liệu Định lượng & Mốc Thời hạn (Metrics & Deadlines)\n"
            f"{metrics_str}\n\n"
            f"#### 4. 💡 Lưu ý & Hướng dẫn Tra cứu (Takeaways)\n"
            f"- **[{closing_loc}]**: {takeaway_line}"
        )

    def _generate_email_deterministic(self, query: str, recipient_email: Optional[str] = None) -> Tuple[str, str]:
        """Pure deterministic email generator used only in mock/offline modes."""
        q = query.strip()
        q_lower = q.lower()

        core = re.sub(
            r"^(soạn mail|soạn thư|viết mail|viết thư|gửi mail|tạo mail|tạo email|draft email|hãy soạn|hãy viết)\s*",
            "",
            q,
            flags=re.IGNORECASE,
        ).strip()
        if not core:
            core = q

        is_nghi = any(w in q_lower for w in ["nghỉ học", "nghỉ buổi", "xin nghỉ", "vắng", "không đến", "không thể đến"])
        is_benh = any(w in q_lower for w in ["bệnh", "ốm", "sốt", "không khoẻ", "không khỏe", "mệt", "đau"])
        is_xin_phep = any(w in q_lower for w in ["xin phép", "xin phep", "mong thầy", "mong thay"])
        is_bao_cao = any(w in q_lower for w in ["báo cáo", "tiến độ", "progress", "update", "report"])

        mon_match = re.search(
            r"môn\s+([\w\s]+?)(?:\s+hôm|\s+ngày|\s+buổi|\s+vì|\s+do|$)",
            q_lower,
        )
        mon = mon_match.group(1).strip().title() if mon_match else ""

        greeting = "Dạ thầy/cô ơi"
        if recipient_email:
            name_part = recipient_email.split("@")[0]
            if "." in name_part:
                last = name_part.split(".")[-1].title()
                greeting = f"Dạ thầy/cô {last} ơi"

        if is_nghi or is_xin_phep:
            if is_benh:
                ly_do = "do hôm nay em bị ốm/sốt, không khoẻ"
            elif "việc cá nhân" in q_lower:
                ly_do = "do em có việc cá nhân đột xuất"
            else:
                reason_match = re.search(r"(?:vì|do|bởi vì)\s+(.+?)(?:\.|$)", q_lower)
                ly_do = reason_match.group(1).strip() if reason_match else "do có việc bận"

            mon_str = f" môn {mon}" if mon else ""
            subject = f"Xin nghỉ học{mon_str}"
            body = (
                f"{greeting}, hôm nay em xin phép nghỉ buổi học{mon_str} ạ, {ly_do}. "
                f"Em sẽ tự ôn lại bài và bù đắp đầy đủ. "
                f"Mong thầy/cô thông cảm cho em ạ, em cảm ơn thầy/cô nhiều!"
            )
        elif is_bao_cao:
            subject = core[:70] if len(core) <= 70 else core[:70] + "..."
            body = (
                f"{greeting}, em muốn báo cáo về: {core}. "
                f"Em sẽ gửi chi tiết theo yêu cầu của thầy/cô ạ. "
                f"Mong thầy/cô xem và phản hồi cho em. Em cảm ơn ạ!"
            )
        else:
            subject = core[:70] if len(core) <= 70 else core[:70] + "..."
            body = (
                f"{greeting}, em muốn liên hệ về: {core}. "
                f"Mong thầy/cô hỗ trợ và phản hồi cho em ạ. "
                f"Em cảm ơn thầy/cô rất nhiều!"
            )

        return subject, body

    def generate_email_draft(
        self,
        query: str,
        chunks: List[DocumentChunk],
        recipient_email: Optional[str] = None,
    ) -> Tuple[str, str]:
        """
        Generates email subject and body strictly using the active provider rule
        (shared across F1/F2/F3). Never silently leaks local Ollama requests to Gemini cloud.
        """
        mode = self.active_provider_mode()
        if mode in ("mock", "offline"):
            return self._generate_email_deterministic(query, recipient_email)

        prompt = build_email_prompt(query, chunks, recipient_email)

        _STATIC_MARKERS = [
            "Em đại diện nhóm thực hiện đồ án môn học CSC10014",
            "Nhóm sinh viên thực hiện đồ án CSC10014",
            "Dựa trên các thông tin đã được tổng hợp trong hồ sơ đồ án",
            "Chi tiết nội dung yêu cầu:\n",
        ]

        def _is_static_template(body: str) -> bool:
            return any(m in body for m in _STATIC_MARKERS)

        def _parse_subject_body(text: str) -> Optional[Tuple[str, str]]:
            """Validate the structured draft, with support for JSON and SUBJECT/BODY text."""
            if not text:
                return None
            draft = _safe_parse_json(text)
            if draft is not None:
                subject, body = draft.get("subject"), draft.get("body")
                if isinstance(subject, str) and isinstance(body, str):
                    if subject.strip() and body.strip() and not _is_static_template(body):
                        return subject.strip(), body.strip()
                return None
            if "SUBJECT:" in text and "BODY:" in text:
                parts = text.split("BODY:", 1)
                subj = parts[0].replace("SUBJECT:", "").strip()
                body = parts[1].strip()
                if subj and body and not _is_static_template(body):
                    return subj, body
            if "Subject:" in text and "Body:" in text:
                subj_match = re.search(r"Subject:\s*(.*)", text, re.IGNORECASE)
                body_match = re.search(r"Body:\s*([\s\S]*)", text, re.IGNORECASE)
                if subj_match and body_match:
                    subj = subj_match.group(1).strip()
                    body = body_match.group(1).strip()
                    if subj and body and not _is_static_template(body):
                        return subj, body
            return None

        if mode == "ollama":
            raw = self.call_ollama(prompt, enforce_json=True)
            if not raw:
                raise EmailDraftUnavailable(
                    "Không kết nối được tới Ollama cục bộ. Vui lòng khởi động Ollama hoặc chủ động chuyển provider.",
                    code="PROVIDER_UNAVAILABLE",
                )
        elif mode == "gemini":
            if not self.is_gemini_configured():
                raise EmailDraftUnavailable(
                    "Chưa cấu hình GEMINI_API_KEY trên máy chủ.",
                    code="PROVIDER_NOT_CONFIGURED",
                )
            raw = self.call_gemini(prompt, enforce_json=True)
            if not raw:
                raise EmailDraftUnavailable(
                    "Không kết nối được tới dịch vụ Gemini.",
                    code="PROVIDER_UNAVAILABLE",
                )
        else:
            raw = None

        parsed = _parse_subject_body(raw or "")
        if parsed:
            return parsed
        raise EmailDraftUnavailable(
            "The selected model could not draft this email. Check the model and retry, or compose it manually.",
            code="PROVIDER_INVALID_RESPONSE",
        )


# Singleton instance for application access
llm_provider = LLMProvider()
