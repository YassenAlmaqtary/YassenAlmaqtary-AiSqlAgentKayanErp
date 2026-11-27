# LangChain SQL Agent (Python) + SQL Server + Docker

This project runs a LangChain SQL Agent in Python with SQL Server support and multiple LLM providers:

- Gemini (Google)
- Groq

## خط أساس الأمان

قبل تشغيل الـAPI:

- عيّن `SQLSERVER_USER` لحساب مخصص بصلاحيات قراءة فقط، ولا تستخدم `sa`. لا تستطيع الخدمة التحقق من الصلاحيات الممنوحة للحساب.
- عيّن `SQLSERVER_DATABASE` و`SQLSERVER_USER` و`SQLSERVER_PASSWORD`؛ لم يعد الاتصال يفترض قاعدة `master` أو حساب `sa`.
- اترك `SQLSERVER_TRUST_SERVER_CERTIFICATE=no` خارج بيئة التطوير المحلية.
- استبدل `ROLE_TABLE_ALLOWLIST_JSON` بقائمة Views مؤهلة بالمخطط ومصرح بها لكل دور، مثل `{"1":["dbo.SalesSummaryView"]}`. القائمة الفارغة أو غير المؤهلة أو الدور غير المعروف تمنع تهيئة الوكيل.
- عيّن `TENANT_TABLE_COLUMNS_JSON` لكل View مسموح به، مثل `{"dbo.SalesSummaryView":"CompanyID"}`. يضيف الوكيل شرط شركة مربوطاً كـSQL parameter لكل مصدر بيانات، بما في ذلك الوصلات وCTE وUNION.
- عيّن `JWT_SECRET` كمفتاح داخلي منفصل بطول 32 بايت على الأقل، مع `JWT_ISSUER=KianERPApi` و`JWT_AUDIENCE=SqlAgent`. يصدر وسيط ERP رمز خدمة قصير الصلاحية يتضمن `sub` و`role` و`company_id` و`branch_id`، ويتحقق Python من التوقيع والجهة والجمهور والانتهاء.
- في إعداد ERP، عيّن `SqlAgent:BaseUrl` و`SqlAgent:InternalJwtSecret` و`SqlAgent:Issuer` و`SqlAgent:Audience` لتطابق الخدمة الداخلية. امنح الدور صلاحية `VIEW` لوحدة `SQL_AGENT` قبل تفعيل الواجهة.
- مسارات التطوير التي لا تتطلب JWT معطلة افتراضياً. لا تعيّن `ENABLE_INSECURE_ENDPOINTS=true` في بيئة مشتركة أو إنتاجية.

محلل SQL وقائمة الجداول ومرشحات الشركة طبقات حماية إضافية وليست بديلاً عن صلاحيات قاعدة البيانات. يجب تدقيق تعريف كل View والتأكد من أن الوصلات داخله لا تخلط بيانات الشركات. لم تُنشأ Views أو سياسة RLS في قاعدة البيانات؛ لا تربط الخدمة ببيانات إنتاج متعددة الشركات قبل اعتماد كائنات القراءة ومراجعتها.

## 1) Setup environment

1. Copy env file:

```bash
copy .env.example .env
```

2. Edit `.env` and set:
- SQL Server connection values
- API key(s) for the provider you choose
- `LLM_PROVIDER=gemini` or `LLM_PROVIDER=groq`
- قائمة جداول غير فارغة ومؤهلة بالمخطط لكل دور مصرح به
- خريطة عمود الشركة لكل View مسموح به
- إعدادات JWT المستخدمة لدى ERP

## 2) Run with Docker

```bash
docker compose up --build
```

When the container starts, you can ask questions in the terminal.

Type `exit` to stop the agent loop.

## API concurrency

The API limits concurrent agent executions per worker to 10 by default. Set
`MAX_CONCURRENT_AGENT_REQUESTS` in `.env` to change this limit. Requests that
arrive while all slots are occupied receive HTTP 503 with a `Retry-After` header;
clients should retry with backoff. This protects the model provider and SQL Server
instead of allowing an unbounded queue to exhaust the service.

Docker Compose starts one Uvicorn worker by default. Set `UVICORN_WORKERS` to
increase the process count only after checking the capacity limits of the model
provider and SQL Server. The effective agent concurrency is approximately
`UVICORN_WORKERS * MAX_CONCURRENT_AGENT_REQUESTS`, since each worker has its own
limit. This is not a guarantee that 1,000 simultaneous requests can all be
processed; serving that volume requires enough provider quota, database capacity,
and appropriately scaled API instances.

For example, add these values to `.env` to use the default limits explicitly:

```env
MAX_CONCURRENT_AGENT_REQUESTS=10
UVICORN_WORKERS=1
```

## 3) Switch model provider

In `.env`:

- For Gemini:
  - `LLM_PROVIDER=gemini`
  - set `GOOGLE_API_KEY`
  - optionally change `GEMINI_MODEL`

- For Groq:
  - `LLM_PROVIDER=groq`
  - set `GROQ_API_KEY`
  - optionally change `GROQ_MODEL`

Then restart:

```bash
docker compose up --build
```

## Agent memory

The chat API accepts an optional `user_id` and `session_id`. Without a user ID,
requests remain stateless. Short-term
conversation context, explicit preferences, and explicitly phrased facts can be
stored in a PostgreSQL database owned by the agent service, separate from the ERP
database:

- LangGraph `PostgresSaver` stores a bounded, redacted conversation state for
  each user/session. Only the latest checkpoint is retained.
- A separate redacted transcript stores user and assistant messages so clients
  can list and restore the latest 50 sessions per user. This display history is
  independent from the bounded turns injected into the agent context.
- LangGraph `PostgresStore` stores preferences and facts across sessions. It
  uses hashed user namespaces; retrieval is not semantic/vector search.
- Questions such as "هل تذكر أين أعمل؟" are answered from saved user memory
  through a separate workflow path; they never execute SQL. If no relevant
  memory is available, the agent says it has no saved information.
- The SQL workflow itself remains stateless: schema, generated SQL, and raw ERP
  query results are not checkpointed. Consequently, checkpoints do not resume
  an interrupted SQL workflow.

Before upgrading an existing deployment, stop all old workers and back up the
memory database; running old and new writers together is not supported. If the
old memory tables contain data, run the one-time migration **before** starting
the updated agent:

```bash
docker compose -f docker-compose.yml -f docker-compose.memory.yml build sql-agent
docker compose -f docker-compose.yml -f docker-compose.memory.yml up -d memory-db
docker compose -f docker-compose.yml -f docker-compose.memory.yml run --rm --no-deps sql-agent python -m app.memory.migrate_legacy
```

The migration copies existing facts, preferences, and recent conversation turns
to LangGraph without overwriting existing checkpoints; it can be safely
repeated. It skips legacy facts or preferences matching sensitive-data filters
and reports the count. The original tables are not dropped or erased by
migration; the delete endpoint still removes a user's legacy rows. If migration
has not run, memory is disabled with an explicit warning rather than silently
discarding the old data.

```env
MEMORY_ENABLED=true
MEMORY_DATABASE_URL=postgresql+psycopg://user:password@memory-db:5432/agent_memory
MEMORY_CONTEXT_TURNS=6
MEMORY_AUTO_EXTRACT=true
JWT_SECRET=<ERP-HS256-signing-secret>
JWT_ALGORITHM=HS256
JWT_ISSUER=<ERP-token-issuer>
JWT_AUDIENCE=<ERP-token-audience>
```

If `MEMORY_DATABASE_URL` is empty, the agent continues without persistent memory.
If memory cannot be loaded or saved, chat continues with a `memory_warning` in
the response, or a `memory_warning` SSE event; clients should display it because
follow-up questions may be missing context.
Saving a turn and its extracted facts spans multiple operations; if a warning
appears, the exchange may have been only partially saved.
Clients can disable memory per request with `memory_enabled: false`, and can
delete a user's stored memory with `DELETE /api/v1/memory/{user_id}`. Memory is
untrusted context for understanding only; it is not a source of table names or
SQL permissions. The question and up to 8,000 characters of the answer are
stored; answers may contain ERP data. Common email addresses, long digit
sequences, bearer tokens and labeled secrets are masked before storage. This
best-effort masking is not a reliable sensitive-data detector.

Authenticated clients can list the user's latest 50 sessions with
`GET /api/v1/memory/sessions` and restore one transcript with
`GET /api/v1/memory/sessions/{session_id}`. Both endpoints derive the owner
from the verified ERP bearer token; a session belonging to another user is
returned as not found.

Authenticated users can delete one owned session with
`DELETE /api/v1/memory/sessions/{session_id}`. This removes its transcript and
short-term checkpoint but keeps the user's long-term facts and preferences.
`DELETE /api/v1/memory/me` removes all of the authenticated user's sessions and
long-term memory.

Memory access and deletion use the ERP's HS256 bearer JWT; the agent does not
issue tokens. Configure `JWT_SECRET`, `JWT_ISSUER`, and `JWT_AUDIENCE` to match
the ERP issuer. The signing secret must be at least 32 bytes; keep it private
and out of source control. The agent checks the signature, issuer, audience and
expiration. By default, the user ID comes from the
`http://schemas.xmlsoap.org/ws/2005/05/identity/claims/nameidentifier` claim;
set `JWT_USER_ID_CLAIM` if the ERP uses another stable unique string claim.
When `user_id` is supplied, it must match that verified claim.

The existing stateless ERP chat endpoint is not authenticated by this feature;
protect it separately. Disabling memory in a request does not delete existing
memory. Reuse the `session_id` returned in the response (or the final SSE event)
for follow-up questions. Stored context is sent to the configured LLM provider
when processing follow-ups.

For example, send `{"query": "كم المبيعات؟"}` to
`POST /api/v1/chat` with `Authorization: Bearer <ERP-token>`, then include the returned `session_id` in subsequent
requests. Set `"memory_enabled": false` to omit memory for a particular request.
The current extraction uses simple phrase matching, not comprehensive automatic
fact discovery. Do not send secrets or sensitive personal information: the
service cannot reliably detect or remove them.

### Docker Compose

To run a separate PostgreSQL container with a persistent named volume, add
`MEMORY_POSTGRES_PASSWORD`, `MEMORY_DATABASE_URL`, `JWT_SECRET`, `JWT_ISSUER`,
and `JWT_AUDIENCE` to
`.env`. The URL must use
the same password and the Docker hostname `memory-db`, for example
`postgresql+psycopg://agent_memory:<url-encoded-password>@memory-db:5432/agent_memory`.
Use a unique strong password; URL-encode special characters in the URL. Then run:

```bash
docker compose -f docker-compose.yml -f docker-compose.memory.yml up --build -d
```

PostgreSQL is not exposed on a host port. Ordinary `docker compose down` retains
the named volume; removing volumes deletes the stored memory. Restrict access to
the Docker host, volume, and backups; PostgreSQL storage is not encrypted by
this application.
