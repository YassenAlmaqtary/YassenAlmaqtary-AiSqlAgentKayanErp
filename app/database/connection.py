"""SQL Server connection management."""

from functools import lru_cache
from typing import Optional
from urllib.parse import quote_plus

from sqlalchemy import create_engine, Engine
from sqlalchemy.engine import URL

from app.core.config import Settings


def _clean(value: Optional[str]) -> str:
    text = (value or "").strip()
    # Support inline comments like "value # comment"
    if " #" in text:
        text = text.split(" #", 1)[0].strip()
    return text


def build_db_uri(settings: Settings) -> str:
    """Build a SQLAlchemy URI for SQL Server (ODBC)."""
    if settings.sqlserver_uri.strip():
        return settings.sqlserver_uri.strip()

    host = _clean(settings.sqlserver_host)
    port = _clean(settings.sqlserver_port)

    if host.lower().startswith("server="):
        host = host.split("=", 1)[1].strip()

    # Named instance (HOST\\INSTANCE) should not append port.
    server_value = host
    if "\\" not in host and port:
        server_value = f"{host},{port}"

    user = _clean(settings.sqlserver_user)
    password = _clean(settings.sqlserver_password)
    database = _clean(settings.sqlserver_database)
    driver = _clean(settings.sqlserver_driver)
    encrypt = _clean(settings.sqlserver_encrypt)
    trust_cert = _clean(settings.sqlserver_trust_cert)

    odbc_connect = (
        f"DRIVER={{{driver}}};"
        f"SERVER={server_value};"
        f"DATABASE={database};"
        f"UID={user};"
        f"PWD={password};"
        f"Encrypt={encrypt};"
        f"TrustServerCertificate={trust_cert};"
    )
    return f"mssql+pyodbc:///?odbc_connect={quote_plus(odbc_connect)}"


def create_engine_from_settings(settings: Settings) -> Engine:
    """Create a SQLAlchemy engine for SQL Server."""
    uri = build_db_uri(settings)
    return create_engine(
        uri,
        pool_pre_ping=True,
        pool_recycle=1800,
    )


@lru_cache(maxsize=1)
def get_engine() -> Engine:
    """Return a cached engine built from application settings."""
    from app.core.config import get_settings

    return create_engine_from_settings(get_settings())