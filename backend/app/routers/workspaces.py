import base64
import hashlib
import secrets
from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse
from supabase import Client

from app.db import get_supabase_admin
from app.schemas.common import err, ok
from app.schemas.workspaces import (
    WorkspaceCreateRequest,
    WorkspaceRestoreRequest,
    WorkspaceVerifyPasswordRequest,
)
from app.security.passwords import hash_password, verify_password
from app.security.rate_limit import enforce_rate_limit
from app.security.session import (
    OWNER_COOKIE,
    create_owner_session,
    destroy_owner_session,
    get_session_workspace,
    set_owner_cookie,
    set_session_grant_cookie,
)
from app.services.slug import is_workspace_slug_valid
from app.services.validation import MAX_PASSWORD_LENGTH, VALID_WORKSPACE_MODES

router = APIRouter(prefix="/api/workspace", tags=["workspaces"])


def _hash_recovery_key(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


@router.get("/check-slug")
def check_workspace_slug(
    request: Request,
    slug: str | None = Query(default=None),
    supabase: Client = Depends(get_supabase_admin),
):
    limited = enforce_rate_limit(supabase, request, "check-slug", 30, 60)
    if limited:
        return limited

    clean_slug = slug.strip().lower() if slug else ""
    if not clean_slug or not is_workspace_slug_valid(clean_slug):
        return ok({"available": False})

    existing = (
        supabase.table("workspaces")
        .select("id")
        .eq("slug", clean_slug)
        .maybe_single()
        .execute()
    )
    return ok({"available": existing is None or existing.data is None})


@router.post("/create")
def create_workspace_endpoint(
    body: WorkspaceCreateRequest,
    request: Request,
    supabase: Client = Depends(get_supabase_admin),
):
    limited = enforce_rate_limit(supabase, request, "workspace-create", 10, 60 * 60)
    if limited:
        return limited

    if not body.name or not body.slug or not body.mode:
        return JSONResponse(status_code=400, content=err("MISSING_FIELDS"))

    if body.mode not in VALID_WORKSPACE_MODES:
        return JSONResponse(status_code=400, content=err("INVALID_MODE"))

    if len(body.name.strip()) > 60:
        return JSONResponse(status_code=400, content=err("NAME_TOO_LONG"))

    if body.password and len(body.password) > MAX_PASSWORD_LENGTH:
        return JSONResponse(status_code=400, content=err("PASSWORD_TOO_LONG"))

    clean_slug = body.slug.strip().lower()
    if not is_workspace_slug_valid(clean_slug):
        return JSONResponse(status_code=400, content=err("INVALID_SLUG"))

    existing = (
        supabase.table("workspaces")
        .select("id")
        .eq("slug", clean_slug)
        .maybe_single()
        .execute()
    )
    if existing and existing.data:
        return JSONResponse(status_code=409, content=err("SLUG_TAKEN"))

    password_hash: str | None = None
    if body.mode == "protected":
        if not body.password or not body.password.strip():
            return JSONResponse(status_code=400, content=err("PASSWORD_REQUIRED"))
        password_hash = hash_password(body.password.strip())

    recovery_key = base64.urlsafe_b64encode(secrets.token_bytes(24)).rstrip(b"=").decode("ascii")

    created = (
        supabase.table("workspaces")
        .insert(
            {
                "name": body.name.strip(),
                "slug": clean_slug,
                "mode": body.mode,
                "type": "public" if body.mode == "public" else "private",
                "password_hash": password_hash,
                "recovery_key_hash": _hash_recovery_key(recovery_key),
            }
        )
        .execute()
    )

    if not created.data:
        return JSONResponse(status_code=500, content=err("FAILED_TO_CREATE_WORKSPACE"))

    workspace = created.data[0]
    token = create_owner_session(supabase, workspace["id"])

    response = JSONResponse(
        content=ok(
            {
                "slug": workspace["slug"],
                "mode": workspace["mode"],
                "name": workspace["name"],
                "recoveryKey": recovery_key,
            }
        )
    )
    set_owner_cookie(response, token)
    return response


@router.post("/restore")
def restore_workspace(
    body: WorkspaceRestoreRequest,
    request: Request,
    supabase: Client = Depends(get_supabase_admin),
):
    limited = enforce_rate_limit(supabase, request, "workspace-restore", 5, 60 * 60)
    if limited:
        return limited

    if not body.token or len(body.token) > 200:
        return JSONResponse(status_code=400, content=err("INVALID_TOKEN"))

    res = (
        supabase.table("workspaces")
        .select("*")
        .eq("recovery_key_hash", _hash_recovery_key(body.token.strip()))
        .maybe_single()
        .execute()
    )

    workspace = res.data if res else None
    if not workspace:
        return JSONResponse(status_code=404, content=err("INVALID_TOKEN"))

    session_token = create_owner_session(supabase, workspace["id"])
    response = JSONResponse(
        content=ok(
            {
                "slug": workspace["slug"],
                "name": workspace["name"],
                "mode": workspace["mode"],
            }
        )
    )
    set_owner_cookie(response, session_token)
    return response


@router.post("/verify-password")
def verify_workspace_password(
    body: WorkspaceVerifyPasswordRequest,
    request: Request,
    supabase: Client = Depends(get_supabase_admin),
):
    limited = enforce_rate_limit(supabase, request, "workspace-verify", 10, 15 * 60)
    if limited:
        return limited

    if not body.slug or not body.password:
        return JSONResponse(status_code=400, content=err("MISSING_FIELDS"))

    if len(body.password) > MAX_PASSWORD_LENGTH:
        return JSONResponse(status_code=401, content=err("WRONG_PASSWORD"))

    ws_res = (
        supabase.table("workspaces")
        .select("password_hash")
        .eq("slug", body.slug)
        .maybe_single()
        .execute()
    )

    workspace = ws_res.data if ws_res else None
    if not workspace or not workspace.get("password_hash") or not body.password.strip():
        return JSONResponse(status_code=401, content=err("WRONG_PASSWORD"))

    if not verify_password(body.password.strip(), workspace["password_hash"]):
        return JSONResponse(status_code=401, content=err("WRONG_PASSWORD"))

    response = JSONResponse(content=ok({"granted": True}))
    set_session_grant_cookie(response, f"workspace_access_{body.slug}")
    return response


@router.get("/me")
def get_current_workspace(
    request: Request,
    supabase: Client = Depends(get_supabase_admin),
):
    workspace = get_session_workspace(supabase, request)
    if not workspace:
        return ok(None)

    return ok(
        {
            "slug": workspace["slug"],
            "name": workspace["name"],
            "mode": workspace["mode"],
        }
    )


@router.post("/logout")
def logout_workspace(
    request: Request,
    supabase: Client = Depends(get_supabase_admin),
):
    token = request.cookies.get(OWNER_COOKIE)
    if token:
        destroy_owner_session(supabase, token)

    response = JSONResponse(content=ok({"success": True}))
    response.delete_cookie(OWNER_COOKIE, path="/")
    return response
