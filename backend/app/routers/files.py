import re
from datetime import datetime, timedelta, timezone
from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse
from supabase import Client

from app.db import get_supabase_admin
from app.schemas.common import err, ok
from app.schemas.files import (
    FinalizeRequest,
    NoteUpdateRequest,
    ReserveSlugRequest,
    UnlockRequest,
    UploadUrlRequest,
)
from app.security.passwords import hash_password, verify_password
from app.security.rate_limit import enforce_rate_limit
from app.security.session import get_session_workspace, set_session_grant_cookie
from app.services.slug import generate_slug, is_slug_valid
from app.services.validation import (
    MAX_NOTE_CHARS,
    MAX_PASSWORD_LENGTH,
    MAX_UPLOAD_BYTES,
    VALID_FILE_TYPES,
    VALID_VISIBILITIES,
)

router = APIRouter(prefix="/api", tags=["files"])
NUMERIC_ID_RE = re.compile(r"^\d+$")


@router.post("/slug")
def reserve_slug(
    body: ReserveSlugRequest,
    request: Request,
    supabase: Client = Depends(get_supabase_admin),
):
    limited = enforce_rate_limit(supabase, request, "slug-reserve", 60, 60 * 60)
    if limited:
        return limited

    file_type = body.type
    if not file_type or file_type not in VALID_FILE_TYPES:
        return JSONResponse(status_code=400, content=err("Invalid file type."))

    if body.slug:
        target_slug = body.slug.strip().lower()
        if not is_slug_valid(target_slug):
            return JSONResponse(
                status_code=400,
                content=err(
                    "Invalid custom slug. Must be 3-30 lowercase alphanumeric characters or hyphens, and not reserved."
                ),
            )
    else:
        target_slug = generate_slug()

    existing = (
        supabase.table("files")
        .select("id")
        .eq("type", file_type)
        .eq("slug", target_slug)
        .maybe_single()
        .execute()
    )

    if existing and existing.data:
        alt1 = f"{target_slug}-2"
        alt2 = f"{target_slug}-3"
        alt3 = f"{target_slug}-{generate_slug(4)}"
        return JSONResponse(
            status_code=409,
            content=err(f'Slug "{target_slug}" is already taken. Alternatives: {alt1}, {alt2}, {alt3}'),
        )

    default_expiry = datetime.now(timezone.utc) + timedelta(days=180)
    insert_res = (
        supabase.table("files")
        .insert(
            {
                "type": file_type,
                "slug": target_slug,
                "status": "pending",
                "workspace_id": None,
                "expires_at": default_expiry.isoformat(),
            }
        )
        .execute()
    )

    if not insert_res.data:
        return JSONResponse(status_code=500, content=err("Could not reserve this link."))

    return ok({"slug": target_slug, "type": file_type})


@router.post("/upload-url")
def create_upload_url(
    body: UploadUrlRequest,
    supabase: Client = Depends(get_supabase_admin),
):
    if not body.type or not body.slug or not body.filename or not body.mimeType:
        return JSONResponse(
            status_code=400,
            content=err("Missing required parameters: type, slug, filename, mimeType"),
        )

    file_res = (
        supabase.table("files")
        .select("file_token, status")
        .eq("type", body.type)
        .eq("slug", body.slug)
        .maybe_single()
        .execute()
    )

    if not file_res or not file_res.data:
        return JSONResponse(status_code=404, content=err("Reserved file record not found"))

    file_token = file_res.data["file_token"]
    storage_key = f"{body.type}/{file_token}/{body.filename}"

    upload_data = supabase.storage.from_("labdump-files").create_signed_upload_url(storage_key)
    signed_url = None
    if isinstance(upload_data, dict):
        signed_url = upload_data.get("signedUrl") or upload_data.get("signed_url")

    if not signed_url:
        return JSONResponse(status_code=500, content=err("Failed to create signed upload URL"))

    return ok({"signedUrl": signed_url, "storage_key": storage_key})


@router.post("/finalize")
def finalize_upload(
    body: FinalizeRequest,
    request: Request,
    supabase: Client = Depends(get_supabase_admin),
):
    limited = enforce_rate_limit(supabase, request, "finalize", 60, 60 * 60)
    if limited:
        return limited

    if not body.type or not body.slug:
        return JSONResponse(status_code=400, content=err("Missing type or slug"))

    if body.visibility not in VALID_VISIBILITIES:
        return JSONResponse(status_code=400, content=err("Invalid visibility"))

    if body.password and len(body.password) > MAX_PASSWORD_LENGTH:
        return JSONResponse(status_code=400, content=err("Password too long"))

    verified_size: int | None = None
    verified_mime: str | None = None

    if body.type != "note":
        if not body.storage_key:
            return JSONResponse(status_code=400, content=err("Missing storage_key for file upload"))

        own_row = (
            supabase.table("files")
            .select("file_token")
            .eq("type", body.type)
            .eq("slug", body.slug)
            .eq("status", "pending")
            .maybe_single()
            .execute()
        )

        if not own_row or not own_row.data or not body.storage_key.startswith(f"{body.type}/{own_row.data['file_token']}/"):
            return JSONResponse(status_code=403, content=err("Storage key does not belong to this record."))

        folder = f"{body.type}/{own_row.data['file_token']}"
        object_name = body.storage_key[len(folder) + 1 :]

        listed = supabase.storage.from_("labdump-files").list(folder, {"search": object_name})
        match = next((o for o in (listed or []) if o.get("name") == object_name), None)

        if not match:
            return JSONResponse(
                status_code=400,
                content=err("Uploaded file verification failed in Supabase Storage."),
            )

        metadata = match.get("metadata") or {}
        verified_size = metadata.get("size")
        verified_mime = metadata.get("mimetype")

        if verified_size is not None and verified_size > MAX_UPLOAD_BYTES:
            supabase.storage.from_("labdump-files").remove([body.storage_key])
            return JSONResponse(status_code=413, content=err("File exceeds the 50MB limit."))
    elif body.content and len(body.content) > MAX_NOTE_CHARS:
        return JSONResponse(status_code=413, content=err("Note is too long."))

    target_workspace_id: str | None = None
    session_workspace = get_session_workspace(supabase, request)

    if body.bundle_workspace_id:
        bundle_res = (
            supabase.table("workspaces")
            .select("id, mode")
            .eq("id", body.bundle_workspace_id)
            .maybe_single()
            .execute()
        )
        if not bundle_res or not bundle_res.data:
            return JSONResponse(status_code=404, content=err("Bundle not found"))

        bundle = bundle_res.data
        is_owner = session_workspace is not None and session_workspace.get("id") == bundle["id"]
        if bundle.get("mode") != "public" and not is_owner:
            return JSONResponse(status_code=403, content=err("UNAUTHORIZED"))

        target_workspace_id = bundle["id"]
    elif session_workspace:
        target_workspace_id = session_workspace["id"]

    file_password_hash: str | None = None
    if body.visibility == "private":
        if not body.password or not body.password.strip():
            return JSONResponse(status_code=400, content=err("Password required for a private file."))
        file_password_hash = hash_password(body.password.strip())

    expires_at = (datetime.now(timezone.utc) + timedelta(days=180)).isoformat()
    update_payload: dict = {
        "status": "active",
        "visibility": body.visibility,
        "workspace_id": target_workspace_id,
        "expires_at": expires_at,
        "password_hash": file_password_hash,
    }

    if body.type == "note":
        update_payload["content"] = body.content or ""
    else:
        update_payload["storage_key"] = body.storage_key
        update_payload["size_bytes"] = verified_size
        update_payload["mime_type"] = verified_mime

    updated = (
        supabase.table("files")
        .update(update_payload)
        .eq("type", body.type)
        .eq("slug", body.slug)
        .eq("status", "pending")
        .execute()
    )

    if not updated.data:
        return JSONResponse(
            status_code=409,
            content=err("This link has already been published and cannot be finalized again."),
        )

    return ok({"url": f"/{body.type}/{body.slug}"})


@router.post("/unlock")
def unlock_file(
    body: UnlockRequest,
    request: Request,
    supabase: Client = Depends(get_supabase_admin),
):
    limited = enforce_rate_limit(supabase, request, "file-unlock", 10, 15 * 60)
    if limited:
        return limited

    if not body.slug or not body.type or not body.password or not body.password.strip():
        return JSONResponse(status_code=400, content=err("MISSING_FIELDS"))

    if len(body.password) > MAX_PASSWORD_LENGTH:
        return JSONResponse(status_code=401, content=err("WRONG_PASSWORD"))

    file_res = (
        supabase.table("files")
        .select("password_hash")
        .eq("type", body.type)
        .eq("slug", body.slug)
        .eq("status", "active")
        .maybe_single()
        .execute()
    )

    if not file_res or not file_res.data or not file_res.data.get("password_hash"):
        return JSONResponse(status_code=401, content=err("WRONG_PASSWORD"))

    if not verify_password(body.password.strip(), file_res.data["password_hash"]):
        return JSONResponse(status_code=401, content=err("WRONG_PASSWORD"))

    response = JSONResponse(content=ok({"granted": True}))
    set_session_grant_cookie(response, f"file_unlock_{body.type}_{body.slug}")
    return response


@router.delete("/file/delete")
def delete_file(
    request: Request,
    id: str | None = Query(default=None),
    supabase: Client = Depends(get_supabase_admin),
):
    limited = enforce_rate_limit(supabase, request, "file-delete", 30, 60 * 60)
    if limited:
        return limited

    workspace = get_session_workspace(supabase, request)
    if not workspace:
        return JSONResponse(status_code=401, content=err("UNAUTHORIZED"))

    if not id or not NUMERIC_ID_RE.match(id):
        return JSONResponse(status_code=400, content=err("INVALID_ID"))

    file_id = int(id)
    target_res = (
        supabase.table("files")
        .select("id, storage_key, workspace_id")
        .eq("id", file_id)
        .maybe_single()
        .execute()
    )

    target = target_res.data if target_res else None
    if not target or target.get("workspace_id") != workspace["id"]:
        return JSONResponse(status_code=404, content=err("NOT_FOUND"))

    supabase.table("files").delete().eq("id", file_id).eq("workspace_id", workspace["id"]).execute()

    if target.get("storage_key"):
        supabase.storage.from_("labdump-files").remove([target["storage_key"]])

    return ok({"success": True})


@router.patch("/note/update")
def update_note(
    body: NoteUpdateRequest,
    request: Request,
    supabase: Client = Depends(get_supabase_admin),
):
    limited = enforce_rate_limit(supabase, request, "note-update", 60, 60 * 60)
    if limited:
        return limited

    if not body.slug or body.content is None:
        return JSONResponse(status_code=400, content=err("Missing slug or content"))

    if len(body.content) > MAX_NOTE_CHARS:
        return JSONResponse(status_code=413, content=err("Note is too long."))

    now_iso = datetime.now(timezone.utc).isoformat()
    file_res = (
        supabase.table("files")
        .select("id, visibility, workspace_id")
        .eq("type", "note")
        .eq("slug", body.slug)
        .eq("status", "active")
        .gt("expires_at", now_iso)
        .maybe_single()
        .execute()
    )

    file_record = file_res.data if file_res else None
    if not file_record:
        return JSONResponse(status_code=404, content=err("Note not found"))

    if file_record.get("workspace_id"):
        session_workspace = get_session_workspace(supabase, request)
        if not session_workspace or session_workspace.get("id") != file_record["workspace_id"]:
            return JSONResponse(status_code=401, content=err("UNAUTHORIZED"))
    elif file_record.get("visibility") == "private":
        if request.cookies.get(f"file_unlock_note_{body.slug}") != "granted":
            return JSONResponse(status_code=401, content=err("UNAUTHORIZED"))

    supabase.table("files").update({"content": body.content}).eq("id", file_record["id"]).execute()
    return ok({"success": True})
