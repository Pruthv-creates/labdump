import base64
import hashlib
import secrets
from datetime import datetime, timedelta, timezone
from fastapi import Request, Response
from supabase import Client
from app.config import get_settings

OWNER_COOKIE = "owner_session"
SESSION_TTL_HOURS = 8


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def generate_session_token() -> str:
    return base64.urlsafe_b64encode(secrets.token_bytes(32)).rstrip(b"=").decode("ascii")


def create_owner_session(supabase: Client, workspace_id: str) -> str:
    """Issue a new owner session for a workspace; persist only the SHA-256 hash."""
    token = generate_session_token()
    expires_at = datetime.now(timezone.utc) + timedelta(hours=SESSION_TTL_HOURS)

    res = (
        supabase.table("owner_sessions")
        .insert(
            {
                "token_hash": hash_token(token),
                "workspace_id": workspace_id,
                "expires_at": expires_at.isoformat(),
            }
        )
        .execute()
    )
    if not res.data:
        raise RuntimeError("Failed to create owner session")

    return token


def destroy_owner_session(supabase: Client, token: str) -> None:
    supabase.table("owner_sessions").delete().eq("token_hash", hash_token(token)).execute()


def get_session_workspace(supabase: Client, request: Request) -> dict | None:
    """Resolve the current request's owner_session cookie to a workspace row."""
    token = request.cookies.get(OWNER_COOKIE)
    if not token:
        return None

    res = (
        supabase.table("owner_sessions")
        .select("workspace_id, expires_at, workspaces(*)")
        .eq("token_hash", hash_token(token))
        .maybe_single()
        .execute()
    )

    data = res.data if res else None
    if not data:
        return None

    expires_raw = data.get("expires_at")
    if expires_raw:
        expires_dt = datetime.fromisoformat(expires_raw.replace("Z", "+00:00"))
        if expires_dt < datetime.now(timezone.utc):
            destroy_owner_session(supabase, token)
            return None

    return data.get("workspaces")


def set_owner_cookie(response: Response, token: str) -> None:
    """Set session-scoped HTTP-only owner cookie (no max_age for shared lab PCs)."""
    settings = get_settings()
    response.set_cookie(
        key=OWNER_COOKIE,
        value=token,
        httponly=True,
        secure=settings.is_production,
        samesite="strict",
        path="/",
    )


def set_session_grant_cookie(response: Response, key: str) -> None:
    """Set a session-scoped HTTP-only unlock/access cookie."""
    settings = get_settings()
    response.set_cookie(
        key=key,
        value="granted",
        httponly=True,
        secure=settings.is_production,
        samesite="strict",
        path="/",
    )
