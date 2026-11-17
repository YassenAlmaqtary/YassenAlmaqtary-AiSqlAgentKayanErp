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
from langchain_ollama import ChatOllama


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
    user = _clean_env_value(os.getenv("SQLSERVER_USER", "sa"))
    password = _clean_env_value(os.getenv("SQLSERVER_PASSWORD", ""))
    database = _clean_env_value(os.getenv("SQLSERVER_DATABASE", "master"))
    driver = _clean_env_value(os.getenv("SQLSERVER_DRIVER", "ODBC Driver 18 for SQL Server"))
    encrypt = _clean_env_value(os.getenv("SQLSERVER_ENCRYPT", "yes"))
    trust_cert = _clean_env_value(os.getenv("SQLSERVER_TRUST_SERVER_CERTIFICATE", "yes"))
    login_timeout = _clean_env_value(os.getenv("SQLSERVER_ODBC_LOGIN_TIMEOUT", "30"))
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


# def build_llm(provider_override: Optional[str] = None):
#     provider = (provider_override or get_llm_provider()).strip().lower()
#     temperature = float(os.getenv("LLM_TEMPERATURE", "0"))

#     if provider == "gemini":
#         google_api_key = os.getenv("GOOGLE_API_KEY")
#         if not google_api_key:
#             raise ValueError("GOOGLE_API_KEY is required when LLM_PROVIDER=gemini.")

#         return ChatGoogleGenerativeAI(
#             model=os.getenv("GEMINI_MODEL", "gemini-2.0-flash"),
#             temperature=temperature,
#             google_api_key=google_api_key,
#         )

#     if provider == "groq":
#         groq_api_key = os.getenv("GROQ_API_KEY")
#         if not groq_api_key:
#             raise ValueError("GROQ_API_KEY is required when LLM_PROVIDER=groq.")

#         return ChatGroq(
#             model=os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile"),
#             temperature=temperature,
#             api_key=groq_api_key,
#         )

#     if provider == "huggingface":
#         hf_token = _clean_env_value(
#             os.getenv("HUGGINGFACEHUB_API_TOKEN") or os.getenv("HF_TOKEN") or ""
#         )
#         if not hf_token:
#             raise ValueError(
#                 "HUGGINGFACEHUB_API_TOKEN (or HF_TOKEN) is required when LLM_PROVIDER=huggingface."
#             )

#         # huggingface_hub prefers HF_TOKEN; keep both in sync.
#         os.environ["HF_TOKEN"] = hf_token
#         os.environ["HUGGINGFACEHUB_API_TOKEN"] = hf_token

#         repo_id = _clean_env_value(
#             os.getenv("HUGGINGFACE_MODEL", "Qwen/Qwen2.5-7B-Instruct")
#         )
#         hf_provider = _clean_env_value(os.getenv("HUGGINGFACE_PROVIDER", ""))
#         if ":" in repo_id and not hf_provider:
#             repo_id, hf_provider = repo_id.rsplit(":", 1)
#         hf_provider = hf_provider.strip().lower() or "auto"
#         max_new_tokens = int(os.getenv("HUGGINGFACE_MAX_NEW_TOKENS", "512"))

#         endpoint = HuggingFaceEndpoint(
#             repo_id=repo_id,
#             provider=hf_provider,
#             huggingfacehub_api_token=hf_token,
#             temperature=temperature,
#             max_new_tokens=max_new_tokens,
#         )
#         return ChatHuggingFace(llm=endpoint)

#     raise ValueError(
#         f"Unsupported LLM_PROVIDER={provider}. Supported providers: gemini, groq, huggingface."
#     )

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

    if provider == "ollama":
        ollama_base_url = _clean_env_value(
            os.getenv("OLLAMA_BASE_URL", "http://ollama:11434")
        )
        ollama_model = _clean_env_value(
            os.getenv("OLLAMA_MODEL", "qwen2.5-coder:7b")
        )
        num_ctx = int(os.getenv("OLLAMA_NUM_CTX", "8192"))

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
    """SQLDatabase that blocks non-read operations."""

    # هذا الجزء يحتوي على نمطين (regular expressions) يُستخدمان لضمان أن جميع أوامر SQL التي ينفذها هذا الكلاس هي فقط أوامر قراءة (select أو with)، ويمنع تنفيذ أي أوامر تعديل أو إدارية على قاعدة البيانات.
    # النمط الأول _FORBIDDEN_PATTERN يُطابق كلمات SQL التي تمثل أوامر خطيرة مثل insert, update, delete, drop وغيرها، وذلك لمنع تنفيذها.
    _FORBIDDEN_PATTERN = re.compile(
        r"\b("
        r"insert|update|delete|drop|truncate|alter|create|merge|grant|revoke|"
        r"execute|exec|call|upsert|replace|attach|detach|vacuum|reindex|"
        r"backup|restore|dbcc|set\s+identity_insert"
        r")\b",
        re.IGNORECASE,
    )
    # النمط الثاني _ALLOWED_START_PATTERN يُطابق أوامر SQL التي تبدأ بكلمات select أو with، ويسمح فقط بتنفيذ هذه الأوامر.
    _ALLOWED_START_PATTERN = re.compile(r"^\s*(select|with)\b", re.IGNORECASE)

    # Extract table-like tokens from FROM/JOIN clauses (heuristic regex).
    _FROM_JOIN_TABLE_PATTERN = re.compile(r"(?i)\b(?:from|join)\s+([^\s\(\);]+)")

    def __init__(
        self,
        *args: Any,
        allowed_tables: Optional[Set[str]] = None,
        **kwargs: Any,
    ):
        # allowed_tables contains base table names (without schema).
        self._allowed_tables = (
            {self._normalize_table_name(t).lower() for t in allowed_tables if t}
            if allowed_tables is not None
            else None
        )
        super().__init__(*args, **kwargs)

    @staticmethod
    def _normalize_table_name(name: str) -> str:
        # Normalize tokens like: [dbo].[Customers] -> Customers
        token = (name or "").strip()
        token = token.rstrip(",").lstrip("(")
        token = token.replace("[", "").replace("]", "")
        token = token.strip('`"\'')
        if "." in token:
            token = token.split(".")[-1]
        return token.strip()

    def _assert_allowed_tables(self, command: str) -> None:
        # If allowlist is not configured, we skip this check.
        if self._allowed_tables is None:
            return

        sql = (command or "").strip()
        if not sql:
            return

        found: Set[str] = set()
        for raw_token in self._FROM_JOIN_TABLE_PATTERN.findall(sql):
            normalized = self._normalize_table_name(raw_token)
            if not normalized:
                continue
            if normalized.lower() in {"select", "with"}:
                continue
            found.add(normalized.lower())

        # If no table-like token was found, let SQLDatabase handle the query.
        if not found:
            return

        forbidden = sorted([t for t in found if t not in self._allowed_tables])
        if forbidden:
            raise ValueError(
                f"Forbidden table(s) for this role: {', '.join(forbidden)}"
            )

    @classmethod
    # هذه الدالة التي تتحقق من أن الأمر المدخل هو أمر قراءة فقط.
    def _assert_read_only(cls, command: str) -> None:
        sql = (command or "").strip() # هذا الجزء يقوم بإزالة المسافات الفارغة من الأمر المدخل وإعادة الأمر المعالج.
        if not sql:
            raise ValueError("Empty SQL command is not allowed.")

        # هذا الجزء يتحقق من أن الأمر المدخل لا يحتوي على أي أوامر تعديل أو إدارية على قاعدة البيانات.
        if ";" in sql[:-1]:
            raise ValueError("Only a single read-only statement is allowed.")
        # هذا الجزء يتحقق من أن الأمر المدخل لا يحتوي على أي أوامر تعديل أو إدارية على قاعدة البيانات.
        if cls._FORBIDDEN_PATTERN.search(sql):
            raise ValueError("Blocked: write or administrative SQL command detected.")

        # هذا الجزء يتحقق من أن الأمر المدخل لا يحتوي على أي أوامر تعديل أو إدارية على قاعدة البيانات.
        if not cls._ALLOWED_START_PATTERN.match(sql):
            raise ValueError("Only read-only SELECT/WITH queries are allowed.")
   
    # هذه الدالة التي تتحقق من أن الأمر المدخل هو أمر قراءة فقط.
    def run(self, command, fetch="all", include_columns=False, **kwargs):
        self._assert_read_only(command)
        self._assert_allowed_tables(command)
        return super().run(
            command, fetch=fetch, include_columns=include_columns, **kwargs
        )

    # هذه الدالة التي تتحقق من أن الأمر المدخل هو أمر قراءة فقط.
    def run_no_throw(self, command, fetch="all", include_columns=False, **kwargs):
        try:
            self._assert_read_only(command)
            self._assert_allowed_tables(command)
        except Exception as exc:
            return f"Error: {exc}"
        return super().run_no_throw(
            command, fetch=fetch, include_columns=include_columns, **kwargs
        )


@lru_cache(maxsize=1)
def _load_role_table_allowlist() -> dict[str, Set[str]]:
    """
    ROLE_TABLE_ALLOWLIST_JSON format:
      {"admin":["Customers","Invoices"], "user":["Invoices"]}
    Table names should be base names (no schema).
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
                normalized_tables.add(
                    ReadOnlySQLDatabase._normalize_table_name(t).lower()
                )
        result[role] = normalized_tables

    return result


def get_allowed_tables_for_role(role: str) -> Optional[Set[str]]:
    mapping = _load_role_table_allowlist()
    if not mapping:
        return None  # allow everything (no allowlist configured)

    role_norm = (role or "").strip()
    default_role = os.getenv("DEFAULT_ROLE", "default").strip()
    if role_norm not in mapping:
        role_norm = default_role

    return mapping.get(role_norm, set())


def _build_sql_database(db_uri: str, allowed_tables: Optional[Set[str]]) -> ReadOnlySQLDatabase:
    sample_rows = int(os.getenv("SQL_TABLE_INFO_SAMPLE_ROWS", "0"))
    max_string_length = int(os.getenv("SQL_MAX_STRING_LENGTH", "120"))
    lazy_reflection = os.getenv("SQL_LAZY_TABLE_REFLECTION", "true").lower() == "true"

    db_kwargs: dict[str, Any] = {
        "sample_rows_in_table_info": max(0, sample_rows),
        "max_string_length": max(20, max_string_length),
        "lazy_table_reflection": lazy_reflection,
    }

    if allowed_tables is None:
        return ReadOnlySQLDatabase.from_uri(db_uri, **db_kwargs)

    # Use include_tables when possible, but always enforce at runtime too.
    try:
        return ReadOnlySQLDatabase.from_uri(
            db_uri,
            include_tables=sorted(allowed_tables),
            allowed_tables=allowed_tables,
            **db_kwargs,
        )
    except Exception:
        return ReadOnlySQLDatabase.from_uri(
            db_uri,
            allowed_tables=allowed_tables,
            **db_kwargs,
        )


def _create_agent_executor_for_role(
    role: str,
    provider_override: Optional[str] = None,
):
    db_uri = os.getenv("SQLSERVER_URI", "").strip() or build_db_uri()
    allowed_tables = get_allowed_tables_for_role(role)
    db = _build_sql_database(db_uri, allowed_tables)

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
def get_agent_executor_for_role(role: str):
    return _create_agent_executor_for_role(role=role, provider_override=None)


def get_agent_executor_for_role_with_provider(role: str, provider: str):
    return _create_agent_executor_for_role(role=role, provider_override=provider)


def main() -> None:
    load_dotenv()
    role = os.getenv("DEFAULT_ROLE", "default")
    try:
        agent_executor = get_agent_executor_for_role(role)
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
