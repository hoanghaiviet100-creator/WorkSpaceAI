"""HTTP client for existing feature tests that inject their own documents and mock services."""
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.api import chat_router, document_router, email_router
from backend.api.workspace import get_documents_service, get_email_service, get_repository
from backend.repositories.workspace_repository import workspace_repository
from backend.services.document_service import document_service
from backend.services.email_service import email_service


def feature_client():
    app = FastAPI()
    for router in (chat_router, document_router, email_router):
        app.include_router(router)
    app.dependency_overrides[get_documents_service] = lambda: document_service
    app.dependency_overrides[get_email_service] = lambda: email_service
    app.dependency_overrides[get_repository] = lambda: workspace_repository
    return TestClient(app)
