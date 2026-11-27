"""Application configuration using Pydantic Settings."""

from functools import lru_cache

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Centralized application settings loaded from environment / .env."""

    app_name: str = "SQL Agent V2"
    environment: str = "development"
    log_level: str = "INFO"

    # LLM provider selection
    llm_provider: str = Field(default="gemini", alias="LLM_PROVIDER")

    # LLM (Gemini) settings
    google_api_key: str = Field(default="", alias="GOOGLE_API_KEY")
    gemini_model: str = Field(default="gemini-2.0-flash", alias="GEMINI_MODEL")

    # LLM (Groq) settings
    groq_api_key: str = Field(default="", alias="GROQ_API_KEY")
    groq_model: str = Field(default="openai/gpt-oss-120b", alias="GROQ_MODEL")

    llm_temperature: float = Field(default=0.0, alias="LLM_TEMPERATURE")

    # SQL Server settings
    sqlserver_host: str = Field(default="localhost", alias="SQLSERVER_HOST")
    sqlserver_port: str = Field(default="1433", alias="SQLSERVER_PORT")
    sqlserver_user: str = Field(default="sa", alias="SQLSERVER_USER")
    sqlserver_password: str = Field(default="", alias="SQLSERVER_PASSWORD")
    sqlserver_database: str = Field(default="master", alias="SQLSERVER_DATABASE")
    sqlserver_driver: str = Field(
        default="ODBC Driver 18 for SQL Server", alias="SQLSERVER_DRIVER"
    )
    sqlserver_encrypt: str = Field(default="yes", alias="SQLSERVER_ENCRYPT")
    sqlserver_trust_cert: str = Field(
        default="yes", alias="SQLSERVER_TRUST_SERVER_CERTIFICATE"
    )
    sqlserver_uri: str = Field(default="", alias="SQLSERVER_URI")

    # SQL safety / execution limits
    sql_query_timeout_seconds: int = Field(default=30, alias="SQL_QUERY_TIMEOUT_SECONDS")
    sql_max_rows: int = Field(default=100, alias="SQL_MAX_ROWS")

    # Agent memory (kept separate from the ERP database)
    memory_enabled: bool = Field(default=True, alias="MEMORY_ENABLED")
    memory_database_url: str = Field(default="", alias="MEMORY_DATABASE_URL")
    memory_context_turns: int = Field(default=6, alias="MEMORY_CONTEXT_TURNS")
    memory_auto_extract: bool = Field(default=True, alias="MEMORY_AUTO_EXTRACT")
    jwt_secret: SecretStr = Field(default=SecretStr(""), alias="JWT_SECRET")
    jwt_algorithm: str = Field(default="HS256", alias="JWT_ALGORITHM")
    jwt_issuer: str = Field(default="", alias="JWT_ISSUER")
    jwt_audience: str = Field(default="", alias="JWT_AUDIENCE")
    jwt_user_id_claim: str = Field(
        default="http://schemas.xmlsoap.org/ws/2005/05/identity/claims/nameidentifier",
        alias="JWT_USER_ID_CLAIM",
    )

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
    )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return a cached Settings instance (dependency-injection friendly)."""
    return Settings()