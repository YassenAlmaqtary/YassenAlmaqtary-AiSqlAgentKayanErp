"""Memory tests; set TEST_MEMORY_DATABASE_URL to an empty disposable PostgreSQL database."""

import os
import time
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import jwt
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from app.api.endpoints import chat
from app.core.config import Settings
from app.core.config import get_settings
from app.main import app
from app.memory.migrate_legacy import migrate_legacy_memory
from app.memory.service import LegacyMigrationRequired, MemoryService, _thread_id, _user_key


@pytest.mark.skipif(
    not os.getenv("TEST_MEMORY_DATABASE_URL"),
    reason="TEST_MEMORY_DATABASE_URL is not configured",
)
def test_memory_isolation_and_deletion() -> None:
    settings = Settings(
        memory_database_url=os.environ["TEST_MEMORY_DATABASE_URL"],
        memory_context_turns=1,
    )
    engine = create_engine(settings.memory_database_url)
    legacy_tables = ("agent_memory_turns", "agent_memory_facts", "agent_memory_preferences")
    with engine.connect() as conn:
        before = [conn.execute(text("SELECT to_regclass(:name)"), {"name": name}).scalar_one() for name in legacy_tables]
    service = MemoryService(settings)
    user_a = str(uuid4())
    user_b = str(uuid4())
    try:
        with engine.connect() as conn:
            after = [conn.execute(text("SELECT to_regclass(:name)"), {"name": name}).scalar_one() for name in legacy_tables]
        assert after == before
        service.save_turn(user_a, "first", "تذكر أنني أستخدم الريال وأفضل الإجابات المختصرة", "حسناً")
        service.save_turn(user_a, "first", "أفضل اللغة العربية", "حسناً")
        service.save_turn(user_a, "first", "كم المبيعات؟", "100")
        service.save_turn(user_a, "second", "كم المشتريات؟", "50")
        service.save_turn(user_b, "first", "كم العملاء؟", "20")
        service.save_turn(user_a, "private", "البريد user@example.com وكلمة المرور هي abc123", "حسناً")

        sessions = service.list_sessions(user_a)
        first_session = next(session for session in sessions if session["session_id"] == "first")
        assert first_session["title"] == "تذكر أنني أستخدم الريال وأفضل الإجابات المختصرة"
        assert first_session["message_count"] == 6
        history = service.get_session(user_a, "first")
        assert history is not None
        assert [message["role"] for message in history["messages"]] == [
            "user", "assistant", "user", "assistant", "user", "assistant"
        ]
        assert "user@example.com" not in service.get_session(user_a, "private")["messages"][0]["content"]
        assert all(session["session_id"] != "first" for session in service.list_sessions(user_b))
        assert service.get_session(user_b, "first") is None

        context = service.load(user_a, "first").context
        assert "كم المبيعات؟" in context
        assert "تذكر أنني" not in context
        assert "أنني أستخدم الريال" in context
        assert "الإجابات المختصرة" in context
        assert "اللغة العربية" in context
        assert "كم المشتريات؟" not in context
        assert "كم العملاء؟" not in context
        assert "كم المبيعات؟" not in service.load(user_b, "first").context
        private_context = service.load(user_a, "private").context
        assert "user@example.com" not in private_context
        assert "abc123" not in private_context
        assert "[REDACTED]" in private_context

        service.delete_user(user_a)
        assert service.load(user_a, "first").context == ""
        assert service.list_sessions(user_a) == []
        assert "كم العملاء؟" in service.load(user_b, "first").context
    finally:
        service.delete_user(user_a)
        service.delete_user(user_b)
        service.close()
        engine.dispose()


@pytest.mark.skipif(
    not os.getenv("TEST_MEMORY_DATABASE_URL"),
    reason="TEST_MEMORY_DATABASE_URL is not configured",
)
def test_legacy_migration_restart_and_complete_deletion() -> None:
    settings = Settings(memory_database_url=os.environ["TEST_MEMORY_DATABASE_URL"])
    engine = create_engine(settings.memory_database_url)
    user_id = str(uuid4())
    session = "legacy-session"
    thread_id = _thread_id(user_id, session)
    late_user = str(uuid4())
    service = None
    try:
        existing = MemoryService(settings)
        try:
            existing.save_turn(user_id, "official-session", "existing official question", "answer")
        finally:
            existing.close()
        with engine.begin() as conn:
            conn.execute(text("CREATE TABLE IF NOT EXISTS agent_memory_turns (id BIGSERIAL PRIMARY KEY, user_id VARCHAR(255) NOT NULL, session_id VARCHAR(255) NOT NULL, question TEXT NOT NULL, answer TEXT NOT NULL)"))
            conn.execute(text("CREATE TABLE IF NOT EXISTS agent_memory_facts (id BIGSERIAL PRIMARY KEY, user_id VARCHAR(255) NOT NULL, fact TEXT NOT NULL)"))
            conn.execute(text("CREATE TABLE IF NOT EXISTS agent_memory_preferences (user_id VARCHAR(255) NOT NULL, preference_key VARCHAR(100) NOT NULL, preference_value TEXT NOT NULL, PRIMARY KEY (user_id, preference_key))"))
            conn.execute(
                text("INSERT INTO agent_memory_turns (user_id, session_id, question, answer) VALUES (:user_id, :session, 'legacy question', 'legacy answer')"),
                {"user_id": user_id, "session": session},
            )
            conn.execute(
                text("INSERT INTO agent_memory_turns (user_id, session_id, question, answer) VALUES (:user_id, 'official-session', 'older question', 'older answer')"),
                {"user_id": user_id},
            )
            conn.execute(
                text("INSERT INTO agent_memory_facts (user_id, fact) VALUES (:user_id, 'legacy fact')"),
                {"user_id": user_id},
            )
            conn.execute(
                text("INSERT INTO agent_memory_preferences (user_id, preference_key, preference_value) VALUES (:user_id, 'legacy-key', 'legacy preference')"),
                {"user_id": user_id},
            )
        with pytest.raises(LegacyMigrationRequired):
            MemoryService(settings)
        assert migrate_legacy_memory(settings) == 1
        assert migrate_legacy_memory(settings) == 1
        service = MemoryService(settings)
        first = service.load(user_id, session).context
        assert all(value in first for value in ("legacy question", "legacy answer", "legacy fact", "legacy preference"))
        official_context = service.load(user_id, "official-session").context
        assert "existing official question" in official_context
        assert "older question" not in official_context
        with engine.begin() as conn:
            assert conn.execute(text("SELECT count(*) FROM agent_memory_turns WHERE user_id = :user_id"), {"user_id": user_id}).scalar_one() == 2
            conn.execute(
                text("INSERT INTO agent_memory_turns (user_id, session_id, question, answer) VALUES (:user_id, 'late-session', 'late legacy', 'answer')"),
                {"user_id": late_user},
            )
        assert service.load(late_user, "late-session").context == ""
        service.save_turn(user_id, session, "new question", "new answer")
        service.save_turn(user_id, "another-session", "remember that legacy fact", "answer")
        service.save_turn(user_id, session, "email user@example.com", "password=abc123")
        service.close()
        service = MemoryService(settings)
        current = service.load(user_id, session).context
        assert all(value in current for value in ("legacy question", "new question", "legacy fact", "legacy preference"))
        assert "user@example.com" not in current
        assert "abc123" not in current
        assert service.load(user_id, "another-session").context.count("- legacy fact") == 1
        with engine.connect() as conn:
            assert conn.execute(text("SELECT count(*) FROM checkpoints WHERE thread_id=:thread_id"), {"thread_id": thread_id}).scalar_one() == 1
            for table in ("checkpoint_blobs", "checkpoint_writes"):
                count = conn.execute(
                    text(f"SELECT count(*) FROM {table} WHERE thread_id=:thread_id AND position(convert_to('user@example.com', 'UTF8') in blob) > 0"),
                    {"thread_id": thread_id},
                ).scalar_one()
                assert count == 0
        service.delete_user(user_id)
        with engine.connect() as conn:
            assert conn.execute(text("SELECT count(*) FROM checkpoints WHERE thread_id=:thread_id"), {"thread_id": thread_id}).scalar_one() == 0
            for table in ("agent_memory_turns", "agent_memory_facts", "agent_memory_preferences", "agent_memory_threads", "agent_memory_messages"):
                assert conn.execute(text(f"SELECT count(*) FROM {table} WHERE user_id=:user_id"), {"user_id": user_id}).scalar_one() == 0
        assert service._store is not None
        assert service._store.search(("users", _user_key(user_id)), limit=100) == []
        assert service.load(user_id, session).context == ""
    finally:
        if service is not None:
            service.delete_user(user_id)
            service.delete_user(late_user)
            service.close()
        engine.dispose()


@pytest.mark.skipif(
    not os.getenv("TEST_MEMORY_DATABASE_URL"),
    reason="TEST_MEMORY_DATABASE_URL is not configured",
)
def test_session_history_keeps_only_the_latest_fifty_sessions() -> None:
    settings = Settings(memory_database_url=os.environ["TEST_MEMORY_DATABASE_URL"])
    service = MemoryService(settings)
    user_id = str(uuid4())
    try:
        for index in range(51):
            service.save_turn(user_id, f"session-{index:02}", f"question {index}", f"answer {index}")

        sessions = service.list_sessions(user_id)
        session_ids = {session["session_id"] for session in sessions}
        assert len(sessions) == 50
        assert "session-00" not in session_ids
        assert service.get_session(user_id, "session-00") is None
        assert service.get_session(user_id, "session-50") is not None
    finally:
        service.delete_user(user_id)
        service.close()


@pytest.mark.skipif(
    not os.getenv("TEST_MEMORY_DATABASE_URL"),
    reason="TEST_MEMORY_DATABASE_URL is not configured",
)
def test_delete_session_preserves_long_term_memory_and_other_sessions() -> None:
    settings = Settings(memory_database_url=os.environ["TEST_MEMORY_DATABASE_URL"])
    service = MemoryService(settings)
    user_id = str(uuid4())
    other_user_id = str(uuid4())
    fact_namespace = ("users", _user_key(user_id), "facts")
    preference_namespace = ("users", _user_key(user_id), "preferences")
    try:
        service.save_turn(user_id, "session-a", "Question A", "Answer A")
        service.save_turn(user_id, "session-b", "Question B", "Answer B")
        assert service._store is not None
        service._store.put(fact_namespace, "fact", {"data": "persistent fact"})
        service._store.put(preference_namespace, "preference", {"data": "persistent preference"})

        assert service.delete_session(user_id, "session-a")
        assert service.get_session(user_id, "session-a") is None
        assert service.get_session(user_id, "session-b") is not None
        assert service._store.get(fact_namespace, "fact") is not None
        assert service._store.get(preference_namespace, "preference") is not None
        assert not service.delete_session(other_user_id, "session-b")
    finally:
        service.delete_user(user_id)
        service.close()


@pytest.mark.skipif(
    not os.getenv("TEST_MEMORY_DATABASE_URL"),
    reason="TEST_MEMORY_DATABASE_URL is not configured",
)
def test_concurrent_turns_are_not_lost() -> None:
    settings = Settings(memory_database_url=os.environ["TEST_MEMORY_DATABASE_URL"], memory_context_turns=20)
    service = MemoryService(settings)
    other_service = MemoryService(settings)
    user_id = str(uuid4())
    try:
        with ThreadPoolExecutor(max_workers=4) as executor:
            list(executor.map(
                lambda index: (service if index % 2 == 0 else other_service).save_turn(
                    user_id, "same-session", f"question {index}", "answer"
                ),
                range(8),
            ))
        context = service.load(user_id, "same-session").context
        for index in range(8):
            assert f"question {index}" in context
    finally:
        service.delete_user(user_id)
        service.close()
        other_service.close()


@pytest.mark.skipif(
    not os.getenv("TEST_MEMORY_DATABASE_URL"),
    reason="TEST_MEMORY_DATABASE_URL is not configured",
)
def test_plain_postgres_uri_uses_psycopg() -> None:
    uri = os.environ["TEST_MEMORY_DATABASE_URL"].replace("postgresql+psycopg://", "postgresql://")
    service = MemoryService(Settings(memory_database_url=uri))
    user_id = str(uuid4())
    try:
        service.save_turn(user_id, "session", "hello", "answer")
        assert "hello" in service.load(user_id, "session").context
    finally:
        service.delete_user(user_id)
        service.close()


@pytest.mark.skipif(
    not os.getenv("TEST_MEMORY_DATABASE_URL"),
    reason="TEST_MEMORY_DATABASE_URL is not configured",
)
def test_chat_endpoints_use_isolated_persistent_memory(monkeypatch) -> None:
    secret = "test-secret-with-at-least-32-bytes"
    monkeypatch.setenv("JWT_SECRET", secret)
    monkeypatch.setenv("JWT_ALGORITHM", "HS256")
    monkeypatch.setenv("JWT_ISSUER", "test-issuer")
    monkeypatch.setenv("JWT_AUDIENCE", "test-audience")
    monkeypatch.setenv("JWT_USER_ID_CLAIM", "http://schemas.xmlsoap.org/ws/2005/05/identity/claims/nameidentifier")
    get_settings.cache_clear()
    service = MemoryService(Settings(memory_database_url=os.environ["TEST_MEMORY_DATABASE_URL"]))
    user_a, user_b = str(uuid4()), str(uuid4())
    captured = []

    class Agent:
        def invoke(self, state):
            captured.append(state["memory_context"])
            return {"answer": "answer", "sql": "SELECT 1"}

        async def astream_events(self, state, version):
            captured.append(state["memory_context"])
            yield {"event": "on_chain_end", "name": "agent", "data": {"answer": "answer"}}

    def headers(user_id):
        token = jwt.encode(
            {"http://schemas.xmlsoap.org/ws/2005/05/identity/claims/nameidentifier": user_id,
             "iss": "test-issuer", "aud": "test-audience", "exp": int(time.time()) + 300},
            secret,
            algorithm="HS256",
        )
        return {"Authorization": f"Bearer {token}"}

    monkeypatch.setattr(chat, "get_memory_service", lambda: service)
    monkeypatch.setattr(chat, "get_llm_provider", lambda settings: type("Provider", (), {"get_chat_model": lambda self: None})())
    monkeypatch.setattr(chat, "build_sql_agent", lambda llm: Agent())
    client = TestClient(app)
    try:
        first = client.post("/api/v1/chat", json={"query": "first user question", "user_id": user_a, "session_id": "shared"}, headers=headers(user_a))
        assert first.status_code == 200
        other = client.post("/api/v1/chat", json={"query": "second user question", "user_id": user_b, "session_id": "shared"}, headers=headers(user_b))
        assert other.status_code == 200
        assert "first user question" not in captured[-1]
        follow_up = client.post("/api/v1/chat/stream", json={"query": "follow-up", "user_id": user_a, "session_id": "shared"}, headers=headers(user_a))
        assert follow_up.status_code == 200
        assert '"event": "complete"' in follow_up.text
        assert "first user question" in captured[-1]
        assert "second user question" not in captured[-1]
        assert client.delete(f"/api/v1/memory/{user_a}", headers=headers(user_a)).status_code == 200
        assert service.load(user_a, "shared").context == ""
        assert "second user question" in service.load(user_b, "shared").context
    finally:
        service.delete_user(user_a)
        service.delete_user(user_b)
        service.close()
        get_settings.cache_clear()
