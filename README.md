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
