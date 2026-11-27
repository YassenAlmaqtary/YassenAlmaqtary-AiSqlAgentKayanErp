import json
from datetime import datetime, timedelta, timezone

import jwt
import pytest
from fastapi.testclient import TestClient
from psycopg import OperationalError
from psycopg_pool import PoolTimeout
from sqlalchemy.exc import SQLAlchemyError

from app.api.endpoints import chat
from app.core.config import get_settings
from app.main import app
from app.memory.service import LegacyMigrationRequired, MemorySnapshot

USER_ID_CLAIM = "http://schemas.xmlsoap.org/ws/2005/05/identity/claims/nameidentifier"


class FakeMemory:
    available = True

    def __init__(self) -> None:
        self.loads = []
        self.saves = []
        self.deletes = []
        self.deleted_sessions = []
        self.listed_users = []
        self.restored_sessions = []

    def load(self, user_id, session_id):
        self.loads.append((user_id, session_id))
        return MemorySnapshot("سياق سابق")

    def save_turn(self, user_id, session_id, question, answer):
        self.saves.append((user_id, session_id, question, answer))

    def delete_user(self, user_id):
        self.deletes.append(user_id)

    def delete_session(self, user_id, session_id):
        self.deleted_sessions.append((user_id, session_id))
        return user_id == "user-a" and session_id == "session-a"

    def list_sessions(self, user_id, limit):
        self.listed_users.append((user_id, limit))
        if user_id != "user-a":
            return []
        return [
            {
                "session_id": "session-a",
                "title": "السؤال السابق",
                "created_at": datetime.now(timezone.utc),
                "updated_at": datetime.now(timezone.utc),
                "message_count": 2,
            }
        ]

    def get_session(self, user_id, session_id):
        self.restored_sessions.append((user_id, session_id))
        if user_id != "user-a" or session_id != "session-a":
            return None
        now = datetime.now(timezone.utc)
        return {
            "session_id": session_id,
            "title": "السؤال السابق",
            "messages": [
                {"role": "user", "content": "السؤال السابق", "created_at": now},
                {"role": "assistant", "content": "الإجابة السابقة", "created_at": now},
            ],
        }


@pytest.fixture(autouse=True)
def memory_auth_settings(monkeypatch):
    monkeypatch.setenv("JWT_SECRET", "test-secret-with-at-least-32-bytes")
    monkeypatch.setenv("JWT_ALGORITHM", "HS256")
    monkeypatch.setenv("JWT_ISSUER", "test-issuer")
    monkeypatch.setenv("JWT_AUDIENCE", "test-audience")
    monkeypatch.setenv("JWT_USER_ID_CLAIM", USER_ID_CLAIM)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def auth_header(user_id="user-a", expires=None, audience="test-audience"):
    token = jwt.encode(
        {
            USER_ID_CLAIM: user_id,
            "iss": "test-issuer",
            "aud": audience,
            "exp": expires or datetime.now(timezone.utc) + timedelta(minutes=5),
        },
        "test-secret-with-at-least-32-bytes",
        algorithm="HS256",
    )
    return {"Authorization": f"Bearer {token}"}


class FakeAgent:
    def invoke(self, state):
        assert state["memory_context"] in ("سياق سابق", "")
        return {"answer": "الإجابة", "sql": "SELECT 1"}

    async def astream_events(self, state, version):
        yield {"event": "on_chain_end", "name": "agent", "data": {"answer": "الإجابة"}}


def test_chat_memory_session_and_opt_out(monkeypatch):
    memory = FakeMemory()
    monkeypatch.setattr(chat, "get_memory_service", lambda: memory)
    monkeypatch.setattr(chat, "get_llm_provider", lambda settings: type("Provider", (), {"get_chat_model": lambda self: None})())
    monkeypatch.setattr(chat, "build_sql_agent", lambda llm: FakeAgent())
    client = TestClient(app)

    first = client.post("/api/v1/chat", json={"query": "السؤال", "user_id": "user-a"}, headers=auth_header())
    assert first.status_code == 200
    session_id = first.json()["session_id"]
    assert memory.loads == [("user-a", session_id)]
    assert memory.saves == [("user-a", session_id, "السؤال", "الإجابة")]

    disabled = client.post("/api/v1/chat", json={"query": "سؤال آخر", "user_id": "user-a", "memory_enabled": False})
    assert disabled.status_code == 200
    assert len(memory.loads) == 1
    assert len(memory.saves) == 1

    legacy = client.post("/api/v1/chat", json={"query": "سؤال"})
    assert legacy.status_code == 200
    assert len(memory.loads) == 1


def test_stream_returns_session_and_saves_answer(monkeypatch):
    memory = FakeMemory()
    monkeypatch.setattr(chat, "get_memory_service", lambda: memory)
    monkeypatch.setattr(chat, "get_llm_provider", lambda settings: type("Provider", (), {"get_chat_model": lambda self: None})())
    monkeypatch.setattr(chat, "build_sql_agent", lambda llm: FakeAgent())
    client = TestClient(app)

    response = client.post("/api/v1/chat/stream", json={"query": "السؤال", "user_id": "user-a"}, headers=auth_header())
    assert response.status_code == 200
    events = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
    assert events[-1]["event"] == "complete"
    session_id = events[-1]["session_id"]
    assert memory.loads == [("user-a", session_id)]
    assert memory.saves == [("user-a", session_id, "السؤال", "الإجابة")]

@pytest.mark.parametrize("path", ["/api/v1/chat", "/api/v1/chat/stream"])
def test_erp_token_supplies_memory_user_when_omitted(monkeypatch, path):
    memory = FakeMemory()
    monkeypatch.setattr(chat, "get_memory_service", lambda: memory)
    monkeypatch.setattr(chat, "get_llm_provider", lambda settings: type("Provider", (), {"get_chat_model": lambda self: None})())
    monkeypatch.setattr(chat, "build_sql_agent", lambda llm: FakeAgent())

    response = TestClient(app).post(path, json={"query": "السؤال"}, headers=auth_header())
    assert response.status_code == 200
    assert memory.loads[0][0] == "user-a"
    assert memory.saves[0][0] == "user-a"


def test_memory_failure_is_reported_without_blocking_chat(monkeypatch):
    class BrokenMemory:
        available = True

        def load(self, user_id, session_id):
            raise SQLAlchemyError("database unavailable")

    monkeypatch.setattr(chat, "get_memory_service", lambda: BrokenMemory())
    monkeypatch.setattr(chat, "get_llm_provider", lambda settings: type("Provider", (), {"get_chat_model": lambda self: None})())
    monkeypatch.setattr(chat, "build_sql_agent", lambda llm: FakeAgent())
    client = TestClient(app)
    body = {"query": "السؤال", "user_id": "user-a"}
    response = client.post("/api/v1/chat", json=body, headers=auth_header())
    assert response.status_code == 200
    assert "unavailable" in response.json()["memory_warning"]
    response = client.post("/api/v1/chat/stream", json=body, headers=auth_header())
    events = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
    assert events[0]["event"] == "memory_warning"
    assert events[-1]["event"] == "complete"


def test_memory_save_failure_is_reported(monkeypatch):
    class BrokenSaveMemory(FakeMemory):
        def save_turn(self, user_id, session_id, question, answer):
            raise SQLAlchemyError("database unavailable")

    monkeypatch.setattr(chat, "get_memory_service", lambda: BrokenSaveMemory())
    monkeypatch.setattr(chat, "get_llm_provider", lambda settings: type("Provider", (), {"get_chat_model": lambda self: None})())
    monkeypatch.setattr(chat, "build_sql_agent", lambda llm: FakeAgent())
    client = TestClient(app)
    body = {"query": "السؤال", "user_id": "user-a"}
    response = client.post("/api/v1/chat", json=body, headers=auth_header())
    assert response.status_code == 200
    assert "may not be fully saved" in response.json()["memory_warning"]
    response = client.post("/api/v1/chat/stream", json=body, headers=auth_header())
    events = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
    assert events[-2]["event"] == "memory_warning"
    assert events[-1]["event"] == "complete"


@pytest.mark.parametrize("error", [OperationalError("database unavailable"), PoolTimeout("pool unavailable")])
def test_postgres_connection_failures_are_reported(monkeypatch, error):
    def broken_service():
        raise error

    monkeypatch.setattr(chat, "get_memory_service", broken_service)
    monkeypatch.setattr(chat, "get_llm_provider", lambda settings: type("Provider", (), {"get_chat_model": lambda self: None})())
    monkeypatch.setattr(chat, "build_sql_agent", lambda llm: FakeAgent())
    response = TestClient(app).post(
        "/api/v1/chat", json={"query": "السؤال", "user_id": "user-a"}, headers=auth_header()
    )
    assert response.status_code == 200
    assert "unavailable" in response.json()["memory_warning"]


def test_unmigrated_memory_is_reported(monkeypatch):
    def require_migration():
        raise LegacyMigrationRequired("migration required")

    monkeypatch.setattr(chat, "get_memory_service", require_migration)
    monkeypatch.setattr(chat, "get_llm_provider", lambda settings: type("Provider", (), {"get_chat_model": lambda self: None})())
    monkeypatch.setattr(chat, "build_sql_agent", lambda llm: FakeAgent())
    response = TestClient(app).post(
        "/api/v1/chat", json={"query": "السؤال", "user_id": "user-a"}, headers=auth_header()
    )
    assert response.status_code == 200
    assert "migration is required" in response.json()["memory_warning"]


def test_memory_endpoints_require_matching_valid_token(monkeypatch):
    memory = FakeMemory()
    monkeypatch.setattr(chat, "get_memory_service", lambda: memory)
    client = TestClient(app)
    body = {"query": "السؤال", "user_id": "user-a"}

    for path in ("/api/v1/chat", "/api/v1/chat/stream"):
        assert client.post(path, json=body).status_code == 401
        assert client.post(path, json=body, headers=auth_header("user-b")).status_code == 403
        assert client.post(path, json=body, headers=auth_header(audience="other")).status_code == 401
        bad_signature = jwt.encode(
            {USER_ID_CLAIM: "user-a", "iss": "test-issuer", "aud": "test-audience",
             "exp": datetime.now(timezone.utc) + timedelta(minutes=5)},
            "another-secret-with-at-least-32-bytes", algorithm="HS256",
        )
        assert client.post(path, json=body, headers={"Authorization": f"Bearer {bad_signature}"}).status_code == 401
        assert client.post(path, json=body, headers=auth_header("")).status_code == 401
        expired = datetime.now(timezone.utc) - timedelta(minutes=1)
        assert client.post(path, json=body, headers=auth_header(expires=expired)).status_code == 401
    assert client.delete("/api/v1/memory/user-a", headers=auth_header("user-b")).status_code == 403
    assert client.get("/api/v1/memory/sessions").status_code == 401
    other_sessions = client.get("/api/v1/memory/sessions", headers=auth_header("user-b"))
    assert other_sessions.status_code == 200
    assert other_sessions.json() == []
    assert client.get(
        "/api/v1/memory/sessions/session-a", headers=auth_header("user-b")
    ).status_code == 404
    assert client.delete("/api/v1/memory/me").status_code == 401
    assert client.delete(
        "/api/v1/memory/sessions/session-a", headers=auth_header("user-b")
    ).status_code == 404
    assert memory.loads == []
    assert memory.deletes == []
    assert client.delete("/api/v1/memory/user-a", headers=auth_header()).status_code == 200
    assert memory.deletes == ["user-a"]
    assert client.delete("/api/v1/memory/me", headers=auth_header()).status_code == 200
    assert memory.deletes == ["user-a", "user-a"]
    assert client.delete(
        "/api/v1/memory/sessions/session-a", headers=auth_header()
    ).status_code == 200
    assert memory.deleted_sessions == [
        ("user-b", "session-a"),
        ("user-a", "session-a"),
    ]


def test_memory_session_list_and_restore_are_scoped_to_token_user(monkeypatch):
    memory = FakeMemory()
    monkeypatch.setattr(chat, "get_memory_service", lambda: memory)
    client = TestClient(app)
    headers = auth_header("user-a")

    sessions = client.get("/api/v1/memory/sessions", headers=headers)
    assert sessions.status_code == 200
    assert sessions.json()[0]["session_id"] == "session-a"
    assert memory.listed_users == [("user-a", 50)]

    history = client.get("/api/v1/memory/sessions/session-a", headers=headers)
    assert history.status_code == 200
    assert [message["role"] for message in history.json()["messages"]] == ["user", "assistant"]
    assert memory.restored_sessions == [("user-a", "session-a")]

    missing = client.get("/api/v1/memory/sessions/not-owned", headers=headers)
    assert missing.status_code == 404


@pytest.mark.parametrize(
    "changes",
    [
        {"iss": "wrong-issuer"},
        {USER_ID_CLAIM: None},
        {USER_ID_CLAIM: 123},
    ],
)
def test_erp_token_requires_valid_issuer_and_string_user_id(changes):
    claims = {
        USER_ID_CLAIM: "user-a",
        "iss": "test-issuer",
        "aud": "test-audience",
        "exp": datetime.now(timezone.utc) + timedelta(minutes=5),
    }
    claims.update(changes)
    token = jwt.encode(claims, "test-secret-with-at-least-32-bytes", algorithm="HS256")
    response = TestClient(app).post(
        "/api/v1/chat/stream",
        json={"query": "السؤال", "user_id": "user-a"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 401


@pytest.mark.parametrize(
    ("name", "value"),
    [("JWT_SECRET", ""), ("JWT_ISSUER", ""), ("JWT_AUDIENCE", ""), ("JWT_ALGORITHM", "none")],
)
def test_memory_fails_closed_without_valid_auth_configuration(monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    get_settings.cache_clear()
    response = TestClient(app).post("/api/v1/chat", json={"query": "السؤال", "user_id": "user-a"})
    assert response.status_code == 503
