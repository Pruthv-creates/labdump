from functools import lru_cache
from supabase import Client, create_client
from app.config import get_settings


@lru_cache
def get_supabase_admin() -> Client:
    """Return a singleton Supabase admin client using the service_role key."""
    settings = get_settings()
    return create_client(settings.supabase_url, settings.supabase_service_role_key)
