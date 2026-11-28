from typing import Literal
from pydantic import BaseModel

FileType = Literal["pdf", "image", "docx", "audio", "note", "file"]
FileVisibility = Literal["public", "private"]


class ReserveSlugRequest(BaseModel):
    type: str | None = None
    slug: str | None = None


class UploadUrlRequest(BaseModel):
    type: str | None = None
    slug: str | None = None
    filename: str | None = None
    mimeType: str | None = None


class FinalizeRequest(BaseModel):
    type: str | None = None
    slug: str | None = None
    storage_key: str | None = None
    content: str | None = None
    visibility: str = "public"
    password: str | None = None
    bundle_workspace_id: str | None = None


class UnlockRequest(BaseModel):
    slug: str | None = None
    type: str | None = None
    password: str | None = None


class NoteUpdateRequest(BaseModel):
    slug: str | None = None
    content: str | None = None
