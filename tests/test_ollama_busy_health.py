import httpx

from backend.core.config import settings
from backend.providers.llm_provider import LLMProvider


class _Tags:
    status_code = 200

    @staticmethod
    def json():
        return {"models": [{"name": "qwen3.5:9b"}]}


def test_busy_ollama_timeout_keeps_last_known_online(monkeypatch):
    provider = LLMProvider()
    monkeypatch.setattr(settings, "ollama_tags_cache_ttl", 0.0)  # force a fresh probe every call
    monkeypatch.setattr(httpx, "get", lambda *a, **k: _Tags())
    assert provider.is_ollama_online() is True

    def slow(*a, **k):
        raise httpx.ReadTimeout("busy generating")

    monkeypatch.setattr(httpx, "get", slow)
    assert provider.is_ollama_online() is True  # slow, not offline


def test_unreachable_ollama_is_offline_and_rechecked_quickly(monkeypatch):
    provider = LLMProvider()
    monkeypatch.setattr(settings, "ollama_tags_cache_ttl", 60.0)

    def refused(*a, **k):
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(httpx, "get", refused)
    assert provider.is_ollama_online() is False
    monkeypatch.setattr(httpx, "get", lambda *a, **k: _Tags())
    # The negative answer must not be pinned for the full 60 s TTL.
    provider._tags_cache = (provider._tags_cache[0] - 4.0, *provider._tags_cache[1:])
    assert provider.is_ollama_online() is True


def test_first_probe_timeout_without_history_is_offline(monkeypatch):
    provider = LLMProvider()
    monkeypatch.setattr(httpx, "get", lambda *a, **k: (_ for _ in ()).throw(httpx.ReadTimeout("x")))
    assert provider.is_ollama_online() is False
