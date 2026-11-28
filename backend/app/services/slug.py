import re
import secrets

ALPHABET = "abcdefghijklmnopqrstuvwxyz0123456789"
SLUG_REGEX = re.compile(r"^[a-z0-9-]+$")

RESERVED_SLUGS = {
    "admin",
    "api",
    "upload",
    "workspace",
    "public",
    "w",
    "note",
    "pdf",
    "image",
    "docx",
    "audio",
    "file",
    "health",
}

RESERVED_WORKSPACE_SLUGS = {
    "admin",
    "api",
    "upload",
    "w",
    "bundle",
    "public",
    "share",
    "restore",
    "create",
    "health",
    "labdump",
}


def generate_slug(length: int = 7) -> str:
    return "".join(secrets.choice(ALPHABET) for _ in range(length))


def is_slug_valid(slug: str) -> bool:
    if not slug or len(slug) < 3 or len(slug) > 30:
        return False
    if not SLUG_REGEX.match(slug):
        return False
    return slug not in RESERVED_SLUGS


def is_workspace_slug_valid(slug: str) -> bool:
    if not slug or len(slug) < 3 or len(slug) > 30:
        return False
    if not SLUG_REGEX.match(slug):
        return False
    return slug not in RESERVED_WORKSPACE_SLUGS
