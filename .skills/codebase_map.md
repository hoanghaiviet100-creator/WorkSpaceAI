# WorkspaceAI Codebase Map

Use this map to find the active entry points and follow a request through the code.

## Entry points

- [FastAPI app](../backend/main.py) registers the chat, documents, email, and runtime routers under [`backend/api/`](../backend/api/).
- [React entry point](../frontend/src/main.tsx) mounts [`App.tsx`](../frontend/src/App.tsx), which owns routing and browser workspace state. [`NotebookWorkspace.tsx`](../frontend/src/NotebookWorkspace.tsx) composes the Sources, Chat, and Studio panels. [`api.ts`](../frontend/src/api.ts) holds the frontend API client. [`vite.config.ts`](../frontend/vite.config.ts) configures the development proxy.

## Backend by feature

| Feature | Where to look |
| --- | --- |
| Document library and ingestion | [Document routes](../backend/api/document_routes.py), [document service](../backend/services/document_service.py), [workspace repository](../backend/repositories/workspace_repository.py) |
| F1 grounded Q&A and summaries | [Chat routes](../backend/api/chat_routes.py), [intent router](../backend/services/router_service.py), [QA service](../backend/services/qa_service.py), [citation verifier](../backend/algorithms/citation_verifier.py) |
| F2 progress reconciliation | [Reconciliation service](../backend/services/reconciliation_service.py), [reconciliation algorithm](../backend/algorithms/reconciliation.py) |
| F3 email drafting, approval, and dispatch | [Email routes](../backend/api/email_routes.py), [email service](../backend/services/email_service.py), [draft repository](../backend/repositories/draft_repository.py), [email state machine](../backend/algorithms/email_state_machine.py) |
| Runtime settings and providers | [Runtime routes](../backend/api/runtime_routes.py), [runtime service](../backend/services/runtime_service.py), [settings](../backend/core/config.py), [LLM provider](../backend/providers/llm_provider.py), [embedding provider](../backend/providers/embedding_provider.py), [prompt builders](../backend/providers/prompts.py) |

- [`backend/core/`](../backend/core/) holds Pydantic contracts, settings, and guardrails. [`backend/algorithms/`](../backend/algorithms/) holds deterministic R2 logic and uses only the Python standard library. See the [architecture rules](architecture_guard.md).
- Active workspace and email draft repositories store state in memory. [`backend/database/`](../backend/database/) contains the SQLAlchemy models and connection setup for SQLite and MySQL. [`database/`](../database/) holds their SQL schemas. Database persistence is not wired into the running API.

## F2 Quiz and Flashcards

- **Backend study engine.** [Study contracts](../backend/core/f2_study_schemas.py) define resources and source references. [Source preparation](../backend/services/f2_source_service.py) supplies evidence to the [quiz](../backend/services/f2_quiz_service.py) and [flashcard](../backend/services/f2_flashcard_service.py) generators. [Validation](../backend/services/f2_study_validation_service.py), [draft review](../backend/services/f2_study_draft_service.py), and [practice](../backend/services/f2_practice_service.py) have separate services. The FastAPI app registers no routes for this engine.
- **Web Studio.** [`Studio.tsx`](../frontend/src/Studio.tsx) uses [`study-generator.ts`](../frontend/src/study-generator.ts) to generate items in the browser. The generator can read source pages through the document API. Study sets and progress are stored with the workspace in `localStorage`. This flow does not call the backend study engine.
- Implementation history and design decisions are in the [F2 reports](../docs/f2/).

## Verification and references

- From the repo root, run `python verify.py` for the Python syntax check, R2 purity gate, and pytest suite. [Verification script](../verify.py)
- From `frontend/`, run `pnpm test` for frontend contract tests and `pnpm build` for the TypeScript and Vite build. [Frontend scripts](../frontend/package.json)
- See the [README](../README.md) for setup and the [workflow guide](../workflow.md) for the CSC10014 pipeline.
