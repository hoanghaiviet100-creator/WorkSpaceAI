from typing import Annotated
import sqlite3
from uuid import UUID
from fastapi import APIRouter, Depends, Header, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field, field_validator
import re

from backend.repositories import account_repository as accounts

router = APIRouter(prefix="/api")
bearer = HTTPBearer(auto_error=False)


def current_user(credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]):
    user = accounts.session_user(credentials.credentials) if credentials else None
    if user is None:
        raise HTTPException(401, "Sign in to continue.")
    return dict(user)


User = Annotated[dict, Depends(current_user)]


def require_admin(user: User):
    if not user["is_admin"]:
        raise HTTPException(403, "Administrator access required.")


class Credentials(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=256)
    remember: bool = False

    @field_validator("email")
    @classmethod
    def validate_email(cls, value):
        value = value.strip().lower()
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", value):
            raise ValueError("Invalid email address.")
        return value


class Registration(Credentials):
    name: str = Field(min_length=1, max_length=100, pattern=r"\S")
    password: str = Field(min_length=12, max_length=256)


@router.post("/auth/register", status_code=201)
def register(req: Registration):
    try:
        user = accounts.register(req.email, req.name.strip(), req.password)
    except sqlite3.IntegrityError:
        raise HTTPException(409, "Unable to register this address.")
    return {"token": accounts.issue_session(user, req.remember)}


@router.post("/auth/login")
def login(req: Credentials):
    user = accounts.authenticate(req.email, req.password)
    if user is None:
        raise HTTPException(401, "Invalid email address or password.")
    return {"token": accounts.issue_session(user, req.remember)}


@router.get("/auth/me")
def me(user: User):
    return {"id": user["id"], "name": user["name"]}


@router.post("/auth/logout")
def logout(user: User, credentials: Annotated[HTTPAuthorizationCredentials, Depends(bearer)]):
    accounts.revoke_session(credentials.credentials)
    return {"status": "SIGNED_OUT"}


class Notebook(BaseModel):
    id: UUID
    name: str = Field(max_length=200)
    model_config = {"extra": "allow"}

    def serialize(self):
        value = self.model_dump_json()
        if len(value.encode()) > 8 * 1024 * 1024:
            raise HTTPException(413, "Notebook state exceeds 8 MiB.")
        return value


@router.get("/workspaces")
def list_workspaces(user: User):
    return accounts.notebooks(user["id"])


@router.post("/workspaces", status_code=201)
def create_workspace(note: Notebook, user: User):
    try:
        accounts.create_notebook(user["id"], str(note.id), note.serialize())
    except sqlite3.IntegrityError:
        raise HTTPException(409, "Workspace ID already exists.")
    return {"revision": 1}


def authorized_workspace(user: User, x_workspace_id: Annotated[UUID, Header()]):
    key = str(x_workspace_id)
    if not accounts.owns_notebook(user["id"], key):
        raise HTTPException(404, "Workspace not found.")
    return key


WorkspaceId = Annotated[str, Depends(authorized_workspace)]


@router.put("/workspace")
def save_workspace(note: Notebook, revision: int, workspace: WorkspaceId):
    if str(note.id) != workspace:
        raise HTTPException(400, "Workspace ID mismatch.")
    if not accounts.update_notebook(workspace, revision, note.serialize()):
        raise HTTPException(409, "This notebook changed in another tab. Reload before editing.")
    return {"revision": revision + 1}


@router.delete("/workspace")
def delete_workspace(workspace: WorkspaceId, revision: int):
    if not accounts.update_notebook(workspace, revision, None):
        raise HTTPException(409, "This notebook changed. Reload before deleting.")
    return {"status": "DELETED"}
