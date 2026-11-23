"""Unit tests for SQL validator."""

import pytest

from app.database.sql_validator import SQLValidationError, validate_read_only_sql


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT 1",
        "SELECT * FROM users WHERE id = 1",
        "WITH c AS (SELECT 1 AS x) SELECT * FROM c",
        "select top 5 * from t",
    ],
)
def test_valid_read_only_sql(sql: str) -> None:
    validate_read_only_sql(sql)  # should not raise


@pytest.mark.parametrize(
    "sql",
    [
        "",
        "INSERT INTO t (a) VALUES (1)",
        "UPDATE t SET a = 1",
        "DELETE FROM t",
        "DROP TABLE t",
        "ALTER TABLE t ADD x INT",
        "TRUNCATE TABLE t",
        "CREATE TABLE t (a INT)",
        "SELECT 1; SELECT 2",
        "SELECT 1 INTO t",
        "EXEC sp_executesql N'SELECT 1'",
    ],
)
def test_invalid_sql_raises(sql: str) -> None:
    with pytest.raises(SQLValidationError):
        validate_read_only_sql(sql)