from typing import Literal
from pydantic import BaseModel

WorkspaceMode = Literal["private", "public", "protected"]


class BundleCreateRequest(BaseModel):
    slug: str | None = None


class WorkspaceCreateRequest(BaseModel):
    name: str | None = None
    slug: str | None = None
    mode: str | None = None
    password: str | None = None


class WorkspaceRestoreRequest(BaseModel):
    token: str | None = None


class WorkspaceVerifyPasswordRequest(BaseModel):
    slug: str | None = None
    password: str | None = None
