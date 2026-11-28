from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from supabase import Client

from app.db import get_supabase_admin
from app.schemas.common import err, ok
from app.schemas.workspaces import BundleCreateRequest
from app.security.rate_limit import enforce_rate_limit
from app.services.slug import generate_slug, is_workspace_slug_valid

router = APIRouter(prefix="/api", tags=["bundles"])


@router.post("/bundle")
def create_bundle(
    body: BundleCreateRequest,
    request: Request,
    supabase: Client = Depends(get_supabase_admin),
):
    limited = enforce_rate_limit(supabase, request, "bundle-create", 20, 60 * 60)
    if limited:
        return limited

    if body.slug:
        target_slug = body.slug.strip().lower()
        if not is_workspace_slug_valid(target_slug):
            return JSONResponse(
                status_code=400,
                content=err(
                    "Invalid custom link. Must be 3-30 lowercase alphanumeric characters or hyphens, and not reserved."
                ),
            )
    else:
        target_slug = generate_slug()

    existing = (
        supabase.table("workspaces")
        .select("id")
        .eq("slug", target_slug)
        .maybe_single()
        .execute()
    )
    if existing and existing.data:
        return JSONResponse(status_code=409, content=err(f'Link "{target_slug}" is already taken.'))

    created = (
        supabase.table("workspaces")
        .insert(
            {
                "name": "Bundle",
                "slug": target_slug,
                "type": "public",
                "mode": "public",
            }
        )
        .execute()
    )

    if not created.data:
        return JSONResponse(status_code=500, content=err("Failed to create bundle"))

    bundle = created.data[0]
    return ok({"id": bundle["id"], "slug": bundle["slug"]})
