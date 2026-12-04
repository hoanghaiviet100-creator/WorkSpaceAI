# WorkspaceAI

WorkspaceAI is a document workspace for asking evidence-grounded questions, creating study materials from uploaded sources, and preparing reviewed email drafts. It is developed for the CSC10014 Computational Thinking course at the Ho Chi Minh City University of Science (HCMUS).

The application follows this request pipeline:

```text
REQUEST -> UNDERSTAND -> ROUTE -> RETRIEVE / COMPUTE -> REASON -> VERIFY -> RESPOND / ACT
```

## Features

- **Document Q&A (F1):** Upload supported documents, select sources, ask questions, and review claims with page and line citations. Retrieval can use lexical and dense search; citations pass through verification before they are returned.
- **Study Studio (F2):** Generate quizzes and flashcards from selected sources, then practice and review progress. Study generation can run synchronously for local development or through Redis and an RQ worker when the queue is enabled.
- **Email assistant (F3):** Prepare an email draft from workspace context, review it, and explicitly approve before dispatch. The default `local_mock` mode simulates delivery. Configure real SMTP delivery only when you intend to send real email.
- **Accounts and workspaces:** Authentication and workspace-scoped APIs keep documents and study data associated with the active workspace.

## Quick start with Docker

### Prerequisites

- Docker Desktop or Docker Engine with Docker Compose v2.
- Internet access on first startup to download the selected Ollama model and container images.

### Start the application

From the repository root, in PowerShell:

```powershell
docker compose up -d --build
```

No `.env` file is required for the default Compose configuration. It uses Ollama and selects `qwen3.5:9b`; the `ollama-pull` service downloads that model on first startup. The model is stored in a named Docker volume and remains available when containers are recreated.

Open:

| Service | Address |
| --- | --- |
| Web application | <http://localhost:5173> |
| FastAPI / OpenAPI | <http://localhost:8000/docs> |
| Runtime status | <http://localhost:8000/api/runtime> |
| Ollama API | <http://localhost:11434> |

Check services and logs:

```powershell
docker compose ps
docker compose logs -f app worker ollama
```

Stop the stack while keeping its data:

```powershell
docker compose down
```

Do not add `-v` unless you intend to remove the Compose volumes containing workspace data, Redis data, cached embeddings, and Ollama models.

### Rebuild after changing project code

```powershell
docker compose up -d --build app worker frontend
```

The Ollama service uses the upstream `ollama/ollama` image, so rebuilding the application images does not rebuild Ollama. Recreate its container after changing its Compose settings:

```powershell
docker compose up -d --force-recreate ollama
```

### Override the default provider or model

Create `.env` only when you want to override Compose defaults:

```powershell
Copy-Item .env.example .env
```

Set `LLM_PROVIDER` and the relevant model or API-key setting in `.env`. For example, set `OLLAMA_MODEL=qwen2.5:7b` to select that Ollama model. Then run the one-shot pull service and recreate the API and worker containers:

```powershell
docker compose run --rm ollama-pull
docker compose up -d --force-recreate app worker
```

For Gemini, set `LLM_PROVIDER=gemini` and a valid `GEMINI_API_KEY`, then recreate `app` and `worker`. Configuration-only changes do not require rebuilding the images. A signed-in user preference, when set in the application, can override the server's default provider.

## Local development without Docker

### Requirements

- Python 3.12 (the Docker backend image uses Python 3.12).
- Node.js 22 or later and pnpm.
- Ollama running locally if using the Ollama provider. Redis is optional for synchronous study generation.

### Backend

From the repository root:

```powershell
Copy-Item .env.example .env
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

Set `LLM_PROVIDER` and the corresponding provider settings in `.env`. For a local Ollama instance, use `OLLAMA_BASE_URL=http://localhost:11434` and set `OLLAMA_MODEL` to an installed model. To use Gemini, set `LLM_PROVIDER=gemini` and provide a valid `GEMINI_API_KEY`.

Start the API:

```powershell
uvicorn backend.main:app --reload --port 8000
```

### Frontend

In a second PowerShell window:

```powershell
Set-Location frontend
pnpm install --frozen-lockfile
pnpm dev
```

Vite serves the frontend on port 5173 by default and proxies `/api` requests to the backend on port 8000.

### Optional asynchronous F2 worker

For synchronous local study generation, leave `REDIS_URL` empty. To use the background queue, start Redis, set `REDIS_URL` in `.env` (for example, `redis://localhost:6379/0`), then start the worker from the repository root in another terminal:

```powershell
python -m backend.workers.study_worker
```

## Configuration

The main settings are read from `.env`; never commit secrets.

| Variable | Purpose |
| --- | --- |
| `LLM_PROVIDER` | `ollama`, `gemini`, or `mock` |
| `OLLAMA_BASE_URL` | Ollama URL; use `http://ollama:11434` inside Compose or `http://localhost:11434` for local development |
| `OLLAMA_MODEL` | Chat and study model to use |
| `GEMINI_API_KEY` | Required when using Gemini |
| `GEMINI_MODEL` | Gemini model name |
| `REDIS_URL` | Enables asynchronous F2 jobs when Redis is available; empty means synchronous mode outside Compose |
| `EMAIL_DISPATCH_MODE` | Keep `local_mock` for simulated delivery; configure real dispatch deliberately |
| `DATABASE_TYPE` | `sqlite` by default; `mysql` is optional |

See [.env.example](.env.example) for the full list of settings. The Compose configuration uses the internal service URL `http://ollama:11434` for the backend, and accepts `OLLAMA_DOCKER_URL` if Ollama runs on the host instead.

## Supported documents and limits

The document upload API accepts text-based PDF, TXT, Markdown (`.md`), and CSV files, up to 10 MiB per file. Scanned PDFs need OCR before upload. Public URLs can also be imported when the backend can reach them.

## API overview

FastAPI's interactive API reference is available at <http://localhost:8000/docs>. Main endpoints include:

| Endpoint | Purpose |
| --- | --- |
| `/api/auth/*`, `/api/workspaces` | Account sessions and workspaces |
| `/api/documents/*` | Upload, select, inspect, rename, and remove sources |
| `POST /api/chat` | Evidence-grounded question answering and supported chat actions |
| `/api/study/*` | Quiz/flashcard generation, jobs, and practice |
| `/api/email/*` | Email generation, review, approval, dispatch, and audit |
| `/api/runtime` | Provider, model, and runtime status |
| `/api/health` | Backend storage readiness |

Workspace-scoped operations use the authentication and workspace context described in [Workspace integration](docs/WORKSPACE_INTEGRATION.md).

## Testing and build

Run the backend verification suite from the repository root:

```powershell
python verify.py
```

Run frontend tests and create a production build:

```powershell
Set-Location frontend
pnpm test
pnpm build
```

## Repository layout

```text
backend/
  algorithms/     Deterministic verification, grading, reconciliation, and workflow logic
  api/            FastAPI routers and request boundaries
  core/           Configuration, schemas, and guardrails
  database/       Models, SQLite setup, and migrations
  providers/      LLM, embedding, and queue integrations
  repositories/   Workspace, document, study, and draft persistence
  services/       Application workflows
  workers/        Background study worker
frontend/
  src/            React and TypeScript application
  tests/          Frontend tests
  Dockerfile       Vite build served by Nginx
  README.md        Frontend-specific notes
  package.json     Frontend scripts and dependencies
docs/             Project, integration, and F2 guides
tests/            Backend unit and integration tests
docker-compose.yml Local multi-service stack
Dockerfile        FastAPI backend and study worker image
verify.py         Backend verification entry point
```

## More documentation

- [Workspace integration contract](docs/WORKSPACE_INTEGRATION.md)
- [F2 manual UI guide](docs/f2/F2_MANUAL_UI.md)
- [F2 provider notes](docs/f2/F2_AI_PROVIDERS.md)
- [F2 structured quiz contract](docs/f2/F2_STRUCTURED_QUIZ.md)
