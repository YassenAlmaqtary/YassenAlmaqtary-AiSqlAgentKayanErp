"""Database schema discovery."""

from typing import Any, Optional

from sqlalchemy import Engine, inspect


def list_tables(engine: Engine) -> list[str]:
    """Return base table names available in the database."""
    inspector = inspect(engine)
    return sorted(inspector.get_table_names())


def get_table_columns(engine: Engine, table_name: str) -> list[dict[str, Any]]:
    """Return column metadata for a table."""
    inspector = inspect(engine)
    columns = inspector.get_columns(table_name)
    result: list[dict[str, Any]] = []
    for col in columns:
        result.append(
            {
                "name": col.get("name"),
                "type": str(col.get("type")),
                "nullable": col.get("nullable", True),
            }
        )
    return result


def get_schema_summary(
    engine: Engine,
    table_names: Optional[list[str]] = None,
    max_tables: int = 50,
) -> str:
    """Build a compact textual schema summary for the LLM.

    Business-critical tables (including branches, sales, invoices, items,
    customers, and purchases)
    are prioritised so they are always included for the LLM to see.
    """
    all_tables = table_names if table_names is not None else list_tables(engine)

    # Keywords that indicate business-relevant tables for a SQL agent.
    preferred_keywords = (
        "sales", "invoice", "item", "product", "customer",
        "purchase", "order", "pos", "accounting", "branch",
    )

    def _is_preferred(name: str) -> bool:
        lower = name.lower()
        return any(kw in lower for kw in preferred_keywords)

    preferred = sorted([t for t in all_tables if _is_preferred(t)])
    rest = sorted([t for t in all_tables if not _is_preferred(t)])

    # Preferred tables first, then the rest, capped by max_tables.
    tables = (preferred + rest)[:max_tables]

    lines: list[str] = []
    for table in tables:
        try:
            columns = get_table_columns(engine, table)
        except Exception:
            continue
        col_desc = ", ".join(
            f"{c['name']} ({c['type']})" for c in columns
        )
        lines.append(f"Table {table}: {col_desc}")
    return "\n".join(lines)