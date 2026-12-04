import os
from typing import Any, Dict
from backend.core.config import settings
from backend.providers.llm_provider import llm_provider
from backend.providers.study_queue import get_default_study_queue


class RuntimeService:
    def get_status(self, user: dict | None = None) -> Dict[str, Any]:
        status = self._server_status()
        if user is None:
            return status
        # Overlay the signed-in user's own choice and allowance on the server-wide default.
        from backend.api.ai_context import effective_provider
        from backend.services import quota_service

        choice = effective_provider(user)
        if choice and not status["offline_only"]:
            status["engine_mode"] = choice
            status["model"] = settings.gemini_model if choice == "gemini" else settings.ollama_model
        status["preferred_provider"] = user.get("preferred_provider") or ""
        status["quota"] = quota_service.status(user["id"]) if settings.quota_enabled else None
        return status

    def set_preference(self, user: dict, provider: str) -> Dict[str, Any]:
        from backend.repositories import account_repository as accounts

        if provider not in ("ollama", "gemini", "default"):
            raise ValueError("Unknown provider.")
        if provider == "gemini" and not llm_provider.is_gemini_configured():
            raise PermissionError("Gemini is not configured on this server.")
        stored = "" if provider == "default" else provider
        accounts.set_preferred_provider(user["id"], stored)
        return self.get_status({**user, "preferred_provider": stored})

    def _server_status(self) -> Dict[str, Any]:
        offline_only = os.getenv("WORKSPACE_OFFLINE_ONLY", "false").lower() == "true"
        provider = settings.llm_provider.lower()
        if offline_only:
            engine_mode = "offline"
            model = None
        elif provider == "ollama":
            engine_mode = "ollama"
            model = settings.ollama_model
        elif provider == "gemini":
            engine_mode = "gemini"
            model = settings.gemini_model
        else:
            engine_mode = "offline"
            model = None

        return {
            "status": "ready",
            "engine_mode": engine_mode,
            "gemini_configured": llm_provider.is_gemini_configured(),
            "model": model,
            "saved_locally": True,
            "offline_only": offline_only,
            "gemini_scope": "feature1",
            "study_queue": get_default_study_queue().health(),
            "model_options": ["qwen3.5:9b", "gemini-flash-lite-latest"],
            "provider_options": [
                {
                    "id": "ollama",
                    "model": settings.ollama_model,
                    "configured": llm_provider.is_ollama_online(),
                },
                {
                    "id": "gemini",
                    "model": settings.gemini_model,
                    "configured": llm_provider.is_gemini_configured(),
                },
            ],
        }

    def select_provider(self, provider: str) -> Dict[str, Any]:
        offline_only = os.getenv("WORKSPACE_OFFLINE_ONLY", "false").lower() == "true"
        if not offline_only and provider in ("ollama", "gemini", "mock", "offline"):
            settings.llm_provider = provider
        return self.get_status()

    def configure_gemini(self, api_key: str) -> Dict[str, Any]:
        offline_only = os.getenv("WORKSPACE_OFFLINE_ONLY", "false").lower() == "true"
        if offline_only:
            raise PermissionError("Offline mode only - cloud configuration is disabled.")
        settings.gemini_api_key = api_key
        settings.llm_provider = "gemini"
        return self.get_status()


runtime_service = RuntimeService()
