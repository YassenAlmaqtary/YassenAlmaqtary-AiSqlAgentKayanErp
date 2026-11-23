"""Read-only SQL execution."""

from typing import Any, Optional

from sqlalchemy import Engine, text

from app.core.config import get_settings
from app.database.sql_validator import validate_read_only_sql


def execute_readonly_query(
    engine: Engine,
    sql: str,
    max_rows: Optional[int] = None,
    timeout_seconds: Optional[int] = None,
) -> dict[str, Any]:
    """Execute a validated read-only SQL query.

    Returns a dict with keys: ``rows`` (list of dict), ``row_count``, ``truncated``.
    """
    validate_read_only_sql(sql)

    settings = get_settings()
    if max_rows is None:
        max_rows = settings.sql_max_rows
    if timeout_seconds is None:
        timeout_seconds = settings.sql_query_timeout_seconds

    max_rows = max(1, int(max_rows))

    with engine.connect() as connection:
        try:
            execution = connection.execution_options(timeout=timeout_seconds)
        except Exception:
            execution = connection
        result = execution.execute(text(sql))
        columns = list(result.keys())
        # Fetch one extra row to detect truncation.
        fetched = result.fetchmany(max_rows + 1)
        truncated = len(fetched) > max_rows
        rows = [dict(zip(columns, row)) for row in fetched[:max_rows]]

    return {
        "rows": rows,
        "row_count": len(rows),
        "truncated": truncated,
    }