from typing import Annotated
from fastapi import Depends, Request

from backend.api.identity import User, WorkspaceId
from backend.repositories.account_repository import workspace_directory
from backend.repositories.draft_repository import DraftRepository
from backend.repositories.library_repository import Library
from backend.repositories.workspace_repository import WorkspaceRepository
from backend.services.document_service import DocumentService
from backend.services.email_service import EmailService


def get_library(workspace: WorkspaceId):
    return Library(workspace_directory(workspace))


ScopedLibrary = Annotated[Library, Depends(get_library)]


def get_documents_service(request: Request, library: ScopedLibrary):
    if request.method == "GET":
        yield DocumentService(library.snapshot())
    else:
        with library.edit() as service:
            yield service


def get_repository(library: ScopedLibrary):
    return library.snapshot()


ScopedRepository = Annotated[WorkspaceRepository, Depends(get_repository)]


def get_email_service(user: User, workspace: WorkspaceId, library: ScopedLibrary, repository: ScopedRepository):
    return EmailService(DraftRepository(workspace_directory(workspace) / "drafts.sqlite"),
                        repository, read_original=library.read_original, workspace_id=workspace,
                        user_id=user["id"])


ScopedEmail = Annotated[EmailService, Depends(get_email_service)]
ScopedDocuments = Annotated[DocumentService, Depends(get_documents_service, scope="function")]
