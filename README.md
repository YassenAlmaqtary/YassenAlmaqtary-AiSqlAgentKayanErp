# LangChain SQL Agent (Python) + SQL Server + Docker

This project runs a LangChain SQL Agent in Python with SQL Server support and multiple LLM providers:

- Gemini (Google)
- Groq

## 1) Setup environment

1. Copy env file:

```bash
copy .env.example .env
```

2. Edit `.env` and set:
- SQL Server connection values
- API key(s) for the provider you choose
- `LLM_PROVIDER=gemini` or `LLM_PROVIDER=groq`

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
