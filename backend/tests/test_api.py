from types import SimpleNamespace
from fastapi.testclient import TestClient

from app.db import get_supabase_admin
from app.main import app
from app.security.passwords import hash_password


class FakeQuery:
    def __init__(self, result_data=None):
        self._data = result_data
        self._maybe_single = False

    def select(self, *_args, **_kwargs):
        return self

    def insert(self, payload):
        row = dict(payload)
        row.setdefault("id", "ws-123")
        self._data = [row]
        return self

    def update(self, _payload):
        self._data = [{"id": 1}]
        return self

    def delete(self):
        return self

    def eq(self, *_args, **_kwargs):
        return self

    def gt(self, *_args, **_kwargs):
        return self

    def maybe_single(self):
        self._maybe_single = True
        return self

    def execute(self):
        if self._maybe_single and self._data is None:
            return None
        return SimpleNamespace(data=self._data)


class FakeStorageBucket:
    def __init__(self, listed=None):
        self._listed = listed or []

    def create_signed_upload_url(self, key: str):
        return {"signedUrl": f"https://storage.example.com/upload/{key}"}

    def list(self, _folder: str, _opts=None):
        return self._listed

    def remove(self, _keys):
        return []


class FakeStorage:
    def __init__(self, listed=None):
        self._bucket = FakeStorageBucket(listed)

    def from_(self, _name: str):
        return self._bucket


class FakeSupabase:
    def __init__(self, table_responses=None, rate_allowed=True, storage_listed=None):
        self.table_responses = table_responses or {}
        self.rate_allowed = rate_allowed
        self.storage = FakeStorage(storage_listed)

    def table(self, name: str):
        return FakeQuery(self.table_responses.get(name))

    def rpc(self, _name: str, _params: dict):
        return FakeQuery([{"allowed": self.rate_allowed, "retry_after": 60}])


def override_supabase(fake: FakeSupabase):
    app.dependency_overrides[get_supabase_admin] = lambda: fake


def clear_overrides():
    app.dependency_overrides.clear()


def test_health_endpoint():
    client = TestClient(app)
    res = client.get("/health")
    assert res.status_code == 200
    assert res.json() == {"data": {"status": "ok", "service": "labdump-api"}, "error": None}


def test_reserve_slug_succeeds_when_maybe_single_returns_none():
    override_supabase(FakeSupabase(table_responses={"files": None}))
    try:
        client = TestClient(app)
        res = client.post("/api/slug", json={"type": "note", "slug": "my-lab-note"})
        assert res.status_code == 200
        assert res.json() == {"data": {"slug": "my-lab-note", "type": "note"}, "error": None}
    finally:
        clear_overrides()


def test_reserve_slug_rejects_invalid_type():
    override_supabase(FakeSupabase())
    try:
        client = TestClient(app)
        res = client.post("/api/slug", json={"type": "exe"})
        assert res.status_code == 400
        assert res.json()["error"] == "Invalid file type."
    finally:
        clear_overrides()


def test_reserve_slug_returns_409_with_alternatives_on_collision():
    override_supabase(FakeSupabase(table_responses={"files": {"id": 42}}))
    try:
        client = TestClient(app)
        res = client.post("/api/slug", json={"type": "pdf", "slug": "lab-notes"})
        assert res.status_code == 409
        assert "Alternatives: lab-notes-2, lab-notes-3" in res.json()["error"]
    finally:
        clear_overrides()


def test_rate_limit_returns_429_with_retry_after():
    override_supabase(FakeSupabase(rate_allowed=False))
    try:
        client = TestClient(app)
        res = client.post("/api/slug", json={"type": "note"})
        assert res.status_code == 429
        assert res.headers.get("Retry-After") == "60"
        assert res.json()["error"] == "RATE_LIMIT_EXCEEDED"
    finally:
        clear_overrides()


def test_unlock_sets_session_cookie_on_valid_password():
    pw_hash = hash_password("secret123")
    override_supabase(FakeSupabase(table_responses={"files": {"password_hash": pw_hash}}))
    try:
        client = TestClient(app)
        res = client.post("/api/unlock", json={"type": "pdf", "slug": "abc1234", "password": "secret123"})
        assert res.status_code == 200
        assert res.json() == {"data": {"granted": True}, "error": None}
        assert res.cookies.get("file_unlock_pdf_abc1234") == "granted"
    finally:
        clear_overrides()


def test_unlock_uniform_401_on_wrong_password():
    pw_hash = hash_password("secret123")
    override_supabase(FakeSupabase(table_responses={"files": {"password_hash": pw_hash}}))
    try:
        client = TestClient(app)
        res = client.post("/api/unlock", json={"type": "pdf", "slug": "abc1234", "password": "wrong"})
        assert res.status_code == 401
        assert res.json()["error"] == "WRONG_PASSWORD"
    finally:
        clear_overrides()


def test_workspace_create_issues_recovery_key_and_owner_cookie():
    override_supabase(FakeSupabase(table_responses={"workspaces": None}))
    try:
        client = TestClient(app)
        res = client.post(
            "/api/workspace/create",
            json={"name": "CS Lab 3", "slug": "cs-lab-3", "mode": "private"},
        )
        assert res.status_code == 200
        body = res.json()
        assert body["error"] is None
        assert body["data"]["slug"] == "cs-lab-3"
        assert len(body["data"]["recoveryKey"]) >= 30
        assert res.cookies.get("owner_session")
    finally:
        clear_overrides()


def test_delete_file_requires_owner_session():
    override_supabase(FakeSupabase())
    try:
        client = TestClient(app)
        res = client.delete("/api/file/delete?id=12")
        assert res.status_code == 401
        assert res.json()["error"] == "UNAUTHORIZED"
    finally:
        clear_overrides()
