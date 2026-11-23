"""SQL validation (read-only enforcement)."""

from typing import Any

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError

# Expression types that are never allowed anywhere in the statement.
_FORBIDDEN_NODE_TYPES: tuple[type, ...] = (
    exp.Insert,
    exp.Update,
    exp.Delete,
    exp.Drop,
    exp.Alter,
    exp.TruncateTable,
    exp.Create,
    exp.Merge,
    exp.Command,
    exp.Execute,
    exp.Grant,
    exp.Revoke,
)


class SQLValidationError(ValueError):
    """Raised when SQL fails safety validation."""


def validate_read_only_sql(sql: str) -> None:
    """Validate that *sql* is a single, read-only SELECT/WITH statement.

    Raises SQLValidationError on any violation.
    """
    if not sql or not sql.strip():
        raise SQLValidationError("SQL must not be empty.")

    text = sql.strip()

    # Remove a single trailing semicolon for parsing convenience.
    if text.endswith(";"):
        text = text[:-1].rstrip()
        if ";" in text:
            raise SQLValidationError("Multiple SQL statements are not allowed.")

    try:
        statements = sqlglot.parse(text, read="tsql")
    except ParseError as exc:
        raise SQLValidationError(f"Invalid SQL syntax: {exc}") from exc
    except Exception as exc:  # pragma: no cover - defensive
        raise SQLValidationError(f"Unable to parse SQL: {exc}") from exc

    statements = [s for s in (statements or []) if s is not None]
    if len(statements) != 1:
        raise SQLValidationError("Only a single SQL statement is allowed.")

    stmt: Any = statements[0]

    # Top-level must be a SELECT (WITH ... SELECT parses as Select).
    if not isinstance(stmt, exp.Select):
        raise SQLValidationError("Only read-only SELECT/WITH queries are allowed.")

    # Reject SELECT ... INTO (creates a table).
    if stmt.args.get("into") is not None:
        raise SQLValidationError("SELECT ... INTO is not allowed (write operation).")

    # Reject any forbidden node anywhere in the tree.
    for node in stmt.walk():
        if isinstance(node, _FORBIDDEN_NODE_TYPES):
            raise SQLValidationError(
                f"Blocked: write or administrative SQL operation detected ({type(node).__name__})."
            )

    # Defensive keyword check (in case parser misses something).
    lowered = text.lower()
    for keyword in (
        "insert ",
        "update ",
        "delete ",
        "drop ",
        "alter ",
        "truncate ",
        "create ",
        "merge ",
        "exec ",
        "execute ",
    ):
        if keyword in lowered:
            raise SQLValidationError(
                f"Blocked: forbidden SQL keyword detected ({keyword.strip()})."
            )