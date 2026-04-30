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
