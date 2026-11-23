"""Integration tests for database layer (require SQL Server)."""

import pytest
from dotenv import load_dotenv

load_dotenv()

from app.core.config import get_settings
from app.database.connection import get_engine
from app.database.schema import list_tables
from app.database.sql_executor import execute_readonly_query
from app.database.sql_validator import validate_read_only_sql


def _can_connect() -> bool:
    try:
        get_settings.cache_clear()
        engine = get_engine()
        list_tables(engine)
        return True
    except Exception:
        return False


pytestmark = pytest.mark.skipif(not _can_connect(), reason="SQL Server not available")


def test_list_tables() -> None:
    get_settings.cache_clear()
    tables = list_tables(get_engine())
    assert isinstance(tables, list)


def test_execute_readonly_query() -> None:
    get_settings.cache_clear()
    engine = get_engine()
    result = execute_readonly_query(engine, "SELECT 1 AS value")
    assert result["row_count"] == 1
    assert result["rows"][0]["value"] == 1


def test_validator_rejects_write() -> None:
    with pytest.raises(Exception):
        validate_read_only_sql("DELETE FROM t")