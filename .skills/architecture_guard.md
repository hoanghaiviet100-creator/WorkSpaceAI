# WorkspaceAI Architecture Guard

## Layer responsibilities

| Layer | Responsibility |
| --- | --- |
| [`frontend/src/`](../frontend/src/) | React and TypeScript UI, browser state, and the API client in [`api.ts`](../frontend/src/api.ts). |
| [`backend/api/`](../backend/api/) | FastAPI request validation, service calls, and HTTP responses. Register routers in [`backend/main.py`](../backend/main.py). |
| [`backend/services/`](../backend/services/) | Business workflows and orchestration across algorithms, repositories, and providers. |
| [`backend/core/`](../backend/core/) | Pydantic contracts, settings, and shared input and prompt guardrails. |
| [`backend/algorithms/`](../backend/algorithms/) | Deterministic R2 computation such as citation verification, reconciliation, email state transitions, and quiz grading. |
| [`backend/repositories/`](../backend/repositories/) | State storage and retrieval, including document and draft repositories and search indexes. |
| [`backend/providers/`](../backend/providers/) | Prompt construction, LLM and embedding clients, and provider-specific parsing. |
| [`backend/database/`](../backend/database/) and [`database/`](../database/) | SQLAlchemy models, connection setup, and SQLite/MySQL schemas. Active API repositories currently store state in memory. |

## Dependency and change rules

- Keep FastAPI handlers thin. Put business decisions in services, deterministic computation in algorithms, and external calls behind providers or data access layers.
- Keep R2 algorithms pure and deterministic. Use only the Python standard library and explicit inputs. Keep FastAPI, Pydantic, SQLAlchemy, filesystem and network I/O, and LLM calls outside R2.
- Use the Pydantic contracts in `backend/core/` and the frontend API client at the HTTP boundary. For a change that spans layers, update the affected contracts and callers together while preserving behavior outside the requested scope.
- Trace the change from request through routing, retrieval or computation, reasoning, verification, and response or action. Use the [CSC10014 workflow](../workflow.md) and [codebase map](codebase_map.md) to locate the normal entry points.
- Run the affected workflow checks. For backend changes, [`python verify.py`](../verify.py) runs the syntax, R2 purity, and pytest checks. For frontend changes, see [the frontend test and build scripts](../frontend/package.json).
