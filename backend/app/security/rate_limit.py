import hashlib
from fastapi import Request
from fastapi.responses import JSONResponse
from supabase import Client
from app.schemas.common import err


def get_client_key(request: Request) -> str:
    """Extract client IP from platform-verified headers or last x-forwarded-for hop."""
    platform_ip = (
        request.headers.get("x-real-ip")
        or request.headers.get("cf-connecting-ip")
        or request.headers.get("x-vercel-forwarded-for")
    )
    if platform_ip:
        return platform_ip.strip()

    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        parts = [p.strip() for p in forwarded.split(",") if p.strip()]
        if parts:
            return parts[-1]

    if request.client and request.client.host:
        return request.client.host

    return "unknown"


def check_rate_limit(
    supabase: Client,
    request: Request,
    bucket: str,
    limit: int,
    window_seconds: int,
) -> tuple[bool, int]:
    """Increment (bucket, client) counter via Postgres RPC. Fails open on DB errors."""
    raw_key = f"{bucket}:{get_client_key(request)}"
    key = hashlib.sha256(raw_key.encode("utf-8")).hexdigest()

    try:
        res = supabase.rpc(
            "consume_rate_limit",
            {
                "p_key": key,
                "p_limit": limit,
                "p_window_seconds": window_seconds,
            },
        ).execute()

        data = res.data
        row = data[0] if isinstance(data, list) and data else (data if isinstance(data, dict) else None)
        if not row:
            return True, 0

        return bool(row.get("allowed", True)), int(row.get("retry_after") or window_seconds)
    except Exception:
        return True, 0


def enforce_rate_limit(
    supabase: Client,
    request: Request,
    bucket: str,
    limit: int,
    window_seconds: int,
) -> JSONResponse | None:
    """Return a 429 JSONResponse if the caller exceeded the limit, otherwise None."""
    allowed, retry_after = check_rate_limit(supabase, request, bucket, limit, window_seconds)
    if allowed:
        return None

    return JSONResponse(
        status_code=429,
        content=err("RATE_LIMIT_EXCEEDED"),
        headers={"Retry-After": str(retry_after)},
    )
