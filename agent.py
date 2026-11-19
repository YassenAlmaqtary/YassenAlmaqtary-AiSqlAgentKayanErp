import json
import os
import re
from functools import lru_cache
from typing import Any, Optional, Set
from urllib.parse import quote_plus

from dotenv import load_dotenv
from sqlalchemy.exc import OperationalError
from langchain_community.agent_toolkits import create_sql_agent
from langchain_community.utilities import SQLDatabase
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_groq import ChatGroq
from langchain_huggingface import ChatHuggingFace, HuggingFaceEndpoint
import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError
from sqlglot.optimizer.scope import traverse_scope


def get_llm_provider() -> str:
    raw = os.getenv("LLM_PROVIDER", "gemini")
    # Support inline comment style values like: "groq # fallback"
    return raw.split("#", 1)[0].strip().lower()


def _clean_env_value(value: str) -> str:
    text = (value or "").strip()
    comment_marker = " #"
    if comment_marker in text:
        return text.split(comment_marker, 1)[0].strip()
    return text


def _mssql_pyodbc_uri_from_server_odbc(server_value: str) -> str:
    user = _clean_env_value(os.getenv("SQLSERVER_USER", ""))
    password = _clean_env_value(os.getenv("SQLSERVER_PASSWORD", ""))
    database = _clean_env_value(os.getenv("SQLSERVER_DATABASE", ""))
    driver = _clean_env_value(os.getenv("SQLSERVER_DRIVER", "ODBC Driver 18 for SQL Server"))
    encrypt = _clean_env_value(os.getenv("SQLSERVER_ENCRYPT", "yes"))
    trust_cert = _clean_env_value(os.getenv("SQLSERVER_TRUST_SERVER_CERTIFICATE", "no"))
    login_timeout = _clean_env_value(os.getenv("SQLSERVER_ODBC_LOGIN_TIMEOUT", "30"))

    if not user:
        raise ValueError("SQLSERVER_USER must identify a dedicated read-only SQL login.")
    if not password:
        raise ValueError("SQLSERVER_PASSWORD is required.")
    if not database:
        raise ValueError("SQLSERVER_DATABASE must name the ERP database.")

    odbc_connect = (
        f"DRIVER={{{driver}}};"
        f"SERVER={server_value};"
        f"DATABASE={database};"
        f"UID={user};"
        f"PWD={password};"
        f"Encrypt={encrypt};"
        f"TrustServerCertificate={trust_cert};"
        f"Login Timeout={login_timeout};"
    )
    return f"mssql+pyodbc:///?odbc_connect={quote_plus(odbc_connect)}"


def build_db_uri() -> str:
    host = _clean_env_value(os.getenv("SQLSERVER_HOST", "sqlserver"))
    port = _clean_env_value(os.getenv("SQLSERVER_PORT", "1433"))

    if host.lower().startswith("server="):
        host = host.split("=", 1)[1].strip()

    server_value = host
    if "\\" not in host and port:
        server_value = f"{host},{port}"

    return _mssql_pyodbc_uri_from_server_odbc(server_value)


def _connection_help_text() -> str:
    host = os.getenv("SQLSERVER_HOST", "sqlserver")
    port = os.getenv("SQLSERVER_PORT", "1433")
    database = os.getenv("SQLSERVER_DATABASE", "master")
    driver = os.getenv("SQLSERVER_DRIVER", "ODBC Driver 18 for SQL Server")
    user = os.getenv("SQLSERVER_USER", "sa")
    server_uri_override = os.getenv("SQLSERVER_URI", "").strip()

    lines = [
        "Unable to connect to SQL Server with current settings.",
        "",
        "Current connection inputs:",
        f"  SQLSERVER_HOST={host}",
        f"  SQLSERVER_PORT={port}",
        f"  SQLSERVER_DATABASE={database}",
        f"  SQLSERVER_DRIVER={driver}",
        f"  SQLSERVER_USER={user}",
        f"  SQLSERVER_URI set={'yes' if bool(server_uri_override) else 'no'}",
        "",
        "Quick checks:",
        "  1) Verify SQL Server service is running and instance name is correct.",
        "  2) For named instances (HOST\\\\SQLEXPRESS), enable SQL Server Browser and TCP/IP.",
        "  3) If Browser is disabled, use a fixed TCP port and set SQLSERVER_HOST=HOST plus SQLSERVER_PORT=<port>.",
        "  4) Confirm ODBC Driver 18 is installed.",
        "",
        "Tip: Set SQLSERVER_URI for a full override, or leave it empty and use HOST/PORT.",
    ]
    return "\n".join(lines)


def build_llm(provider_override: Optional[str] = None):
    provider = (provider_override or get_llm_provider()).strip().lower()
    temperature = float(os.getenv("LLM_TEMPERATURE", "0"))

    if provider == "gemini":
        google_api_key = os.getenv("GOOGLE_API_KEY")
        if not google_api_key:
            raise ValueError("GOOGLE_API_KEY is required when LLM_PROVIDER=gemini.")

        return ChatGoogleGenerativeAI(
            model=os.getenv("GEMINI_MODEL", "gemini-2.0-flash"),
            temperature=temperature,
            google_api_key=google_api_key,
        )

    if provider == "groq":
        groq_api_key = os.getenv("GROQ_API_KEY")
        if not groq_api_key:
            raise ValueError("GROQ_API_KEY is required when LLM_PROVIDER=groq.")

        return ChatGroq(
            model=os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile"),
            temperature=temperature,
            api_key=groq_api_key,
        )

    if provider == "huggingface":
        hf_token = _clean_env_value(
            os.getenv("HUGGINGFACEHUB_API_TOKEN") or os.getenv("HF_TOKEN") or ""
        )
        if not hf_token:
            raise ValueError(
                "HUGGINGFACEHUB_API_TOKEN (or HF_TOKEN) is required when LLM_PROVIDER=huggingface."
            )

        # huggingface_hub prefers HF_TOKEN; keep both in sync.
        os.environ["HF_TOKEN"] = hf_token
        os.environ["HUGGINGFACEHUB_API_TOKEN"] = hf_token

        repo_id = _clean_env_value(
            os.getenv("HUGGINGFACE_MODEL", "Qwen/Qwen2.5-7B-Instruct")
        )
        hf_provider = _clean_env_value(os.getenv("HUGGINGFACE_PROVIDER", ""))
        if ":" in repo_id and not hf_provider:
            repo_id, hf_provider = repo_id.rsplit(":", 1)
        hf_provider = hf_provider.strip().lower() or "auto"
        max_new_tokens = int(os.getenv("HUGGINGFACE_MAX_NEW_TOKENS", "512"))

        endpoint = HuggingFaceEndpoint(
            repo_id=repo_id,
            provider=hf_provider,
            huggingfacehub_api_token=hf_token,
            temperature=temperature,
            max_new_tokens=max_new_tokens,
        )
        return ChatHuggingFace(llm=endpoint)
    
    raise ValueError(
        f"Unsupported LLM_PROVIDER={provider}. Supported providers: gemini, groq, huggingface."
    )



    if provider == "groq":
        groq_api_key = os.getenv("GROQ_API_KEY")
        if not groq_api_key:
            raise ValueError("GROQ_API_KEY is required when LLM_PROVIDER=groq.")

        return ChatGroq(
            model=os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile"),
            temperature=temperature,
            api_key=groq_api_key,
        )

    if provider == "huggingface":
        hf_token = _clean_env_value(
            os.getenv("HUGGINGFACEHUB_API_TOKEN") or os.getenv("HF_TOKEN") or ""
        )
        if not hf_token:
            raise ValueError(
                "HUGGINGFACEHUB_API_TOKEN (or HF_TOKEN) is required when LLM_PROVIDER=huggingface."
            )

        # huggingface_hub prefers HF_TOKEN; keep both in sync.
        os.environ["HF_TOKEN"] = hf_token
        os.environ["HUGGINGFACEHUB_API_TOKEN"] = hf_token

        repo_id = _clean_env_value(
            os.getenv("HUGGINGFACE_MODEL", "Qwen/Qwen2.5-7B-Instruct")
        )
        hf_provider = _clean_env_value(os.getenv("HUGGINGFACE_PROVIDER", ""))
        if ":" in repo_id and not hf_provider:
            repo_id, hf_provider = repo_id.rsplit(":", 1)
        hf_provider = hf_provider.strip().lower() or "auto"
        max_new_tokens = int(os.getenv("HUGGINGFACE_MAX_NEW_TOKENS", "512"))

        endpoint = HuggingFaceEndpoint(
            repo_id=repo_id,
            provider=hf_provider,
            huggingfacehub_api_token=hf_token,
            temperature=temperature,
            max_new_tokens=max_new_tokens,
        )
        return ChatHuggingFace(llm=endpoint)

    if provider == "ollama":
        ollama_base_url = _clean_env_value(
            os.getenv("OLLAMA_BASE_URL", "http://ollama:11434")
        )
        ollama_model = _clean_env_value(
            os.getenv("OLLAMA_MODEL", "qwen2.5:7b")
        )
        num_ctx = int(os.getenv("OLLAMA_NUM_CTX", "2048"))

        return ChatOllama(
            model=ollama_model,
            base_url=ollama_base_url,
            temperature=temperature,
            num_ctx=num_ctx,
        )

    raise ValueError(
        f"Unsupported LLM_PROVIDER={provider}. Supported providers: gemini, groq, huggingface, ollama."
    )



@lru_cache(maxsize=4)
def get_cached_llm(provider: Optional[str] = None):
    """
    Build the LLM once per process to reduce cold-start latency.
    """
    return build_llm(provider_override=provider)


SYSTEM_PROMPT = """
أنت مساعد ذكي متخصص في الإجابة على أسئلة قواعد البيانات لأنظمة الـ ERP الكبيرة، وتعمل ضمن حدود ذاكرة ضيقة (Context Limit).

قواعد الأمان والتشغيل الأساسية:
1. يمكنك فقط تنفيذ استعلامات استخراج البيانات للقراءة فقط مثل (SELECT أو WITH).
2. يُمنع منعاً باتاً تنفيذ أو اقتراح أي أوامر تعديل أو حذف مثل (INSERT, UPDATE, DELETE, DROP).
3. أجب دائماً باللغة العربية الفصحى بشكل واضح ومباشر. لا تنتقل إلى لغة أخرى إلا إذا طلب المستخدم ذلك صراحة. اذكر المصطلحات التقنية وأسماء الجداول كما هي واشرحها.

قواعد التعامل مع الـ ERP الضخم وتفادي امتلاء الذاكرة (Tokens Limit):
1. عند كتابة أي استعلام، يجب عليك دائماً وضع حد أقصى للنتائج مثل (LIMIT 5) أو (LIMIT 10) ما لم يطلب المستخدم غير ذلك، لمنع جلب آلاف الأسطر التي تتسبب في توقف النظام.
2. إذا طلب المستخدم تقريراً عاماً أو مبيعات كلية، لا تقم بجلب كل العمليات الحسابية من الجداول الكبيرة، بل اقترح عليه تحديد المدة (مثلاً: مبيعات اليوم أو الشهر) لتوفير الذاكرة.
3. إذا طلب المستخدم جلب أسماء الجداول أو استعراض البيانات، اكتفِ بعرض أول (5) جداول أو أسطر فقط.
4. لا تقم بالاستعلام عن الأعمدة التي تحتوي على نصوص طويلة جداً (مثل الملاحظات أو الأوصاف الطويلة) إلا إذا كانت هي صلب إجابة سؤال المستخدم.
"""


class ReadOnlySQLDatabase(SQLDatabase):
    """SQLDatabase with parsed, schema-qualified read-query restrictions."""

    _READ_QUERY_TYPES = (exp.Select, exp.Union, exp.Intersect, exp.Except)
    _MUTATING_NODE_TYPES = (
        exp.Insert,
        exp.Update,
        exp.Delete,
        exp.Merge,
        exp.Create,
        exp.Drop,
        exp.Alter,
        exp.Into,
        exp.NextValueFor,
    )

    def __init__(
        self,
        *args: Any,
        allowed_tables: Optional[Set[str]] = None,
        tenant_id: Optional[int] = None,
        tenant_columns: Optional[dict[str, str]] = None,
        **kwargs: Any,
    ):
        normalized_tables = (
            {self._normalize_table_name(table) for table in allowed_tables if table}
            if allowed_tables is not None
            else None
        )
        if normalized_tables and any("." not in table for table in normalized_tables):
            raise ValueError("Allowed SQL tables must include their schema.")
        self._allowed_tables = normalized_tables
        self._tenant_id = tenant_id
        self._tenant_columns = {
            self._normalize_table_name(table): column
            for table, column in (tenant_columns or {}).items()
        }
        super().__init__(*args, **kwargs)

    @staticmethod
    def _normalize_table_name(name: str) -> str:
        token = (name or "").strip()
        token = token.replace("[", "").replace("]", "")
        return ".".join(part.strip('`"\'').lower() for part in token.split("."))

    @classmethod
    def _parse_read_only_query(cls, command: str) -> exp.Expression:
        sql = (command or "").strip()
        if not sql:
            raise ValueError("Empty SQL command is not allowed.")

        try:
            statements = sqlglot.parse(
                sql,
                read="tsql",
                error_level=sqlglot.ErrorLevel.RAISE,
            )
        except ParseError as exc:
            raise ValueError("SQL could not be parsed safely.") from exc

        if len(statements) != 1 or statements[0] is None:
            raise ValueError("Exactly one SQL statement is allowed.")

        query = statements[0]
        if not isinstance(query, cls._READ_QUERY_TYPES):
            raise ValueError("Only read-only SELECT queries are allowed.")
        if any(query.find(node_type) for node_type in cls._MUTATING_NODE_TYPES):
            raise ValueError("Write or sequence-changing SQL is not allowed.")
        if any(isinstance(function, exp.Anonymous) for function in query.find_all(exp.Func)):
            raise ValueError("Unrecognized SQL functions are not allowed.")
        external_sources = {"openjson", "openxml", "openrowset", "openquery"}
        if any(type(node).__name__.lower() in external_sources for node in query.walk()):
            raise ValueError("External or table-valued SQL sources are not allowed.")
        if query.find(exp.Placeholder) or query.find(exp.Parameter):
            raise ValueError("SQL parameters are reserved for tenant enforcement.")
        return query

    @classmethod
    def _assert_read_only(cls, command: str) -> None:
        cls._parse_read_only_query(command)

    def _assert_allowed_tables(
        self,
        command: str,
        query: Optional[exp.Expression] = None,
    ) -> None:
        if not self._allowed_tables:
            raise ValueError("A non-empty role table allowlist is required.")

        parsed_query = query or self._parse_read_only_query(command)
        cte_names = {
            self._normalize_table_name(cte.alias_or_name)
            for cte in parsed_query.find_all(exp.CTE)
        }
        forbidden: Set[str] = set()

        for table in parsed_query.find_all(exp.Table):
            table_name = self._normalize_table_name(
                ".".join(
                    part for part in (table.catalog, table.db, table.name) if part
                )
            )
            if not table_name:
                raise ValueError("SQL table references must be explicit.")
            if not table.catalog and not table.db and table_name in cte_names:
                continue
            if table_name not in self._allowed_tables:
                forbidden.add(table_name)

        if forbidden:
            raise ValueError("Query references tables outside the role allowlist.")

    def _validate_query(self, command: str) -> exp.Expression:
        query = self._parse_read_only_query(command)
        self._assert_allowed_tables(command, query)
        return query

    def _apply_tenant_filters(
        self,
        query: exp.Expression,
    ) -> tuple[str, dict[str, int]]:
        if not isinstance(self._tenant_id, int) or self._tenant_id <= 0:
            raise ValueError("A valid company context is required.")

        tenant_parameters: dict[str, int] = {}
        for scope in traverse_scope(query):
            select = scope.expression
            if not isinstance(select, exp.Select):
                continue

            for alias, source in scope.sources.items():
                if not isinstance(source, exp.Table):
                    continue
                table_name = self._normalize_table_name(
                    ".".join(
                        part
                        for part in (source.catalog, source.db, source.name)
                        if part
                    )
                )
                tenant_column = self._tenant_columns.get(table_name)
                if not tenant_column:
                    raise ValueError(
                        "A company filter is not configured for an allowed SQL object."
                    )
                predicate = exp.EQ(
                    this=exp.Column(
                        this=exp.to_identifier(tenant_column),
                        table=exp.to_identifier(alias),
                    ),
                    expression=exp.Placeholder(this="__agent_company_id"),
                )
                select.where(predicate, append=True, copy=False)
                tenant_parameters["__agent_company_id"] = self._tenant_id

        return query.sql(dialect="tsql"), tenant_parameters

    def run(
        self,
        command,
        fetch="all",
        include_columns=False,
        **kwargs,
    ):
        query = self._validate_query(command)
        command, tenant_parameters = self._apply_tenant_filters(query)
        parameters = dict(kwargs.pop("parameters", None) or {})
        if "__agent_company_id" in parameters:
            raise ValueError("SQL parameters are reserved for tenant enforcement.")
        parameters.update(tenant_parameters)
        if parameters:
            kwargs["parameters"] = parameters
        return super().run(
            command, fetch=fetch, include_columns=include_columns, **kwargs
        )

    def run_no_throw(
        self,
        command,
        fetch="all",
        include_columns=False,
        **kwargs,
    ):
        try:
            query = self._validate_query(command)
            command, tenant_parameters = self._apply_tenant_filters(query)
            parameters = dict(kwargs.pop("parameters", None) or {})
            if "__agent_company_id" in parameters:
                raise ValueError("SQL parameters are reserved for tenant enforcement.")
            parameters.update(tenant_parameters)
            if parameters:
                kwargs["parameters"] = parameters
        except ValueError as exc:
            return f"Error: {exc}"
        return super().run_no_throw(
            command, fetch=fetch, include_columns=include_columns, **kwargs
        )


@lru_cache(maxsize=1)
def _load_role_table_allowlist() -> dict[str, Set[str]]:
    """
    ROLE_TABLE_ALLOWLIST_JSON format:
      {"finance":["dbo.SalesView"], "inventory":["dbo.StockView"]}
    Every entry must include its schema.
    """

    raw = os.getenv("ROLE_TABLE_ALLOWLIST_JSON", "").strip()
    if not raw:
        return {}

    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(
            "ROLE_TABLE_ALLOWLIST_JSON must be valid JSON (example: {\"admin\":[\"Customers\"]})"
        ) from exc

    if not isinstance(parsed, dict):
        raise ValueError(
            "ROLE_TABLE_ALLOWLIST_JSON must be a JSON object mapping roles -> table list"
        )

    result: dict[str, Set[str]] = {}
    for role, tables in parsed.items():
        if not isinstance(role, str):
            continue

        if not isinstance(tables, list):
            result[role] = set()
            continue

        normalized_tables: Set[str] = set()
        for t in tables:
            if isinstance(t, str) and t.strip():
                normalized = ReadOnlySQLDatabase._normalize_table_name(t)
                if "." not in normalized:
                    raise ValueError(
                        "ROLE_TABLE_ALLOWLIST_JSON table names must include a schema."
                    )
                normalized_tables.add(t.strip())
        result[role] = normalized_tables

    return result


def get_allowed_tables_for_role(role: str) -> Set[str]:
    mapping = _load_role_table_allowlist()
    if not mapping:
        raise ValueError("ROLE_TABLE_ALLOWLIST_JSON must configure role table access.")

    role_norm = (role or "").strip()
    allowed_tables = mapping.get(role_norm)
    if not allowed_tables:
        raise ValueError(f"No allowed SQL tables are configured for role '{role_norm}'.")
    return allowed_tables


@lru_cache(maxsize=1)
def _load_tenant_table_columns() -> dict[str, str]:
    """
    TENANT_TABLE_COLUMNS_JSON format:
      {"dbo.SalesView":"CompanyID"}
    """
    raw = os.getenv("TENANT_TABLE_COLUMNS_JSON", "").strip()
    if not raw:
        return {}

    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError("TENANT_TABLE_COLUMNS_JSON must be valid JSON.") from exc

    if not isinstance(parsed, dict):
        raise ValueError("TENANT_TABLE_COLUMNS_JSON must map SQL objects to columns.")

    result: dict[str, str] = {}
    for table, column in parsed.items():
        normalized_table = ReadOnlySQLDatabase._normalize_table_name(table)
        if "." not in normalized_table:
            raise ValueError(
                "TENANT_TABLE_COLUMNS_JSON object names must include their schema."
            )
        if not isinstance(column, str) or not re.fullmatch(
            r"[A-Za-z_][A-Za-z0-9_]*",
            column,
        ):
            raise ValueError("Tenant column names must be simple SQL identifiers.")
        result[normalized_table] = column

    return result


def _get_tenant_columns_for_tables(allowed_tables: Set[str]) -> dict[str, str]:
    configured_columns = _load_tenant_table_columns()
    tenant_columns: dict[str, str] = {}
    for table in allowed_tables:
        normalized_table = ReadOnlySQLDatabase._normalize_table_name(table)
        column = configured_columns.get(normalized_table)
        if not column:
            raise ValueError(
                "Every allowed SQL object must have a configured tenant column."
            )
        tenant_columns[table] = column
    return tenant_columns


def _build_sql_database(
    db_uri: str,
    allowed_tables: Optional[Set[str]],
    tenant_id: int,
) -> ReadOnlySQLDatabase:
    if not allowed_tables:
        raise ValueError("A non-empty role table allowlist is required.")

    sample_rows = int(os.getenv("SQL_TABLE_INFO_SAMPLE_ROWS", "0"))
    max_string_length = int(os.getenv("SQL_MAX_STRING_LENGTH", "120"))
    lazy_reflection = os.getenv("SQL_LAZY_TABLE_REFLECTION", "true").lower() == "true"

    db_kwargs: dict[str, Any] = {
        "sample_rows_in_table_info": max(0, sample_rows),
        "max_string_length": max(20, max_string_length),
        "lazy_table_reflection": lazy_reflection,
        "view_support": True,
    }

    include_tables = sorted(
        table.rsplit(".", 1)[-1].strip('[]`"\'') for table in allowed_tables
    )
    return ReadOnlySQLDatabase.from_uri(
        db_uri,
        include_tables=include_tables,
        allowed_tables=allowed_tables,
        tenant_id=tenant_id,
        tenant_columns=_get_tenant_columns_for_tables(allowed_tables),
        **db_kwargs,
    )


def _create_agent_executor_for_role(
    role: str,
    tenant_id: int,
    provider_override: Optional[str] = None,
):
    db_uri = os.getenv("SQLSERVER_URI", "").strip() or build_db_uri()
    allowed_tables = get_allowed_tables_for_role(role)
    db = _build_sql_database(db_uri, allowed_tables, tenant_id)

    provider = (provider_override or get_llm_provider()).strip().lower()
    llm = get_cached_llm(provider)
    default_agent_type = (
        "zero-shot-react-description" if provider == "groq" else "tool-calling"
    )
    agent_type = os.getenv("AGENT_TYPE", default_agent_type).strip()
    early_stopping_method = os.getenv("AGENT_EARLY_STOPPING_METHOD", "force").strip()
    # tool-calling / openai-tools agents only support "force".
    # "generate" exists only for legacy ReAct (zero-shot-react-description).
    if agent_type in {"tool-calling", "openai-tools", "openai-functions"}:
        early_stopping_method = "force"
    elif early_stopping_method not in {"force", "generate"}:
        early_stopping_method = "force"
    return create_sql_agent(
        llm=llm,
        db=db,
        system_prompt=SYSTEM_PROMPT,
        agent_type=agent_type,
        verbose=os.getenv("AGENT_VERBOSE", "false").lower() == "true",
        top_k=int(os.getenv("AGENT_TOP_K", "10")),
        max_iterations=int(os.getenv("AGENT_MAX_ITERATIONS", "6")),
        early_stopping_method=early_stopping_method,
    )


@lru_cache(maxsize=32)
def get_agent_executor_for_role(role: str, tenant_id: int):
    return _create_agent_executor_for_role(
        role=role,
        tenant_id=tenant_id,
        provider_override=None,
    )


def get_agent_executor_for_role_with_provider(
    role: str,
    tenant_id: int,
    provider: str,
):
    return _create_agent_executor_for_role(
        role=role,
        tenant_id=tenant_id,
        provider_override=provider,
    )


def main() -> None:
    load_dotenv()
    role = os.getenv("DEFAULT_ROLE", "default")
    tenant_id = int(os.getenv("DEFAULT_TENANT_ID", "0"))
    if tenant_id <= 0:
        raise SystemExit("DEFAULT_TENANT_ID must be configured for CLI access.")
    try:
        agent_executor = get_agent_executor_for_role(role, tenant_id)
    except OperationalError as exc:
        print(_connection_help_text())
        raise SystemExit(f"\nConnection error details: {exc}") from exc

    print("SQL Agent is ready. Type your question (or 'exit').")
    while True:
        query = input(">> ").strip()
        if not query:
            continue
        if query.lower() in {"exit", "quit"}:
            print("Bye.")
            break

        result = agent_executor.invoke({"input": query})
        print("\nAnswer:")
        print(result.get("output", result))
        print()


if __name__ == "__main__":
    main()
