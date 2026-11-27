"""One-time, idempotent migration of the former memory tables."""

import logging

from sqlalchemy import text

from app.core.config import Settings, get_settings
from app.memory.service import (
    MemoryService,
    _is_safe_memory,
    _MIGRATION_KEY,
    _MIGRATION_NAMESPACE,
    _redact_sensitive,
    _thread_id,
    _user_key,
    _value_key,
)

logger = logging.getLogger(__name__)


def migrate_legacy_memory(settings: Settings) -> int:
    """Copy legacy memory into LangGraph without deleting the original rows."""
    service = MemoryService(settings, allow_legacy_migration=True)
    try:
        if not service.available or service._engine is None or service._store is None:
            raise RuntimeError("Configure and enable the PostgreSQL memory database before migration")
        if service._conversation is None or service._checkpointer is None:
            raise RuntimeError("Memory checkpointer is not available")
        tables = service._legacy_tables()
        if not tables:
            return 0
        query = " UNION ".join(f"SELECT user_id FROM {table}" for table in tables)
        with service._engine.connect() as connection:
            users = connection.execute(text(query)).scalars().all()
        excluded = 0
        for user_id in users:
            with service._user_lock(user_id):
                prefix = ("users", _user_key(user_id))
                with service._engine.connect() as connection:
                    for table, column, kind in (
                        ("agent_memory_facts", "fact", "facts"),
                        ("agent_memory_preferences", "preference_value", "preferences"),
                    ):
                        if table not in tables:
                            continue
                        rows = connection.execute(
                            text(f"SELECT {column} FROM {table} WHERE user_id = :user_id"),
                            {"user_id": user_id},
                        ).scalars().all()
                        for value in rows:
                            value = _redact_sensitive(value)
                            if not _is_safe_memory(value):
                                excluded += 1
                                continue
                            namespace = (*prefix, kind)
                            key = _value_key(value)
                            if service._store.get(namespace, key) is None:
                                service._store.put(namespace, key, {"data": value})
                    if "agent_memory_turns" not in tables:
                        continue
                    sessions = connection.execute(
                        text("SELECT DISTINCT session_id FROM agent_memory_turns WHERE user_id = :user_id"),
                        {"user_id": user_id},
                    ).scalars().all()
                    for session_id in sessions:
                        thread_id = _thread_id(user_id, session_id)
                        config = {"configurable": {"thread_id": thread_id}}
                        with service._engine.begin() as index_connection:
                            index_connection.execute(
                                text(
                                    "INSERT INTO agent_memory_threads (user_id, session_id, thread_id) "
                                    "VALUES (:user_id, :session_id, :thread_id) "
                                    "ON CONFLICT (user_id, session_id) DO NOTHING"
                                ),
                                {"user_id": user_id, "session_id": session_id, "thread_id": thread_id},
                            )
                        if service._conversation.get_state(config).values:
                            continue
                        rows = connection.execute(
                            text(
                                "SELECT question, answer FROM agent_memory_turns "
                                "WHERE user_id = :user_id AND session_id = :session_id "
                                "ORDER BY id DESC LIMIT :limit"
                            ),
                            {"user_id": user_id, "session_id": session_id, "limit": service._limit},
                        ).mappings().all()
                        turns = [
                            {
                                "question": _redact_sensitive(row["question"][:4000]),
                                "answer": _redact_sensitive(row["answer"][:8000]),
                            }
                            for row in reversed(rows)
                        ]
                        service._conversation.invoke({"turns": turns}, config)
                        service._checkpointer.prune([thread_id], strategy="keep_latest")
        service._store.put(_MIGRATION_NAMESPACE, _MIGRATION_KEY, {"version": 1})
        if excluded:
            logger.warning("Skipped %d legacy facts or preferences containing sensitive patterns", excluded)
        return len(users)
    finally:
        service.close()


if __name__ == "__main__":
    count = migrate_legacy_memory(get_settings())
    print(f"Migrated legacy memory for {count} user(s). Original rows were retained.")
