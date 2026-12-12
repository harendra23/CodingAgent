# Architecture

## Runtime

The HTTP boundary is FastAPI. Use cases and LangGraph workflows live in the application layer. Domain entities and enums are independent of web frameworks and vendors. Infrastructure implements application-facing ports for model providers, source control, requirements systems, and persistence.

## Dependency direction

`api -> application -> domain`

`infrastructure -> application + domain`

The API composition root selects concrete infrastructure adapters. Domain code must not import FastAPI, LangChain, database drivers, or vendor SDKs.

The starter API has no application-level user authentication. Deploy it only behind an authenticated gateway until authorization and per-user access controls are implemented.

## Requirement validation

The requirements endpoint reads the Jira issue and Confluence page using server-side credentials, normalizes their descriptions, and submits the source text to the configured LLM for a structured alignment assessment. Treat the response as advisory and review it against the source documents. Do not send sensitive source content to a provider unless its data-handling policy is acceptable for the workspace.

## Agent delivery workflow

`POST /api/v1/workflows/start` accepts a stored validation ID and HTTPS GitHub repository URL. It runs the ordered workflow through repository impact analysis and technical specification, then pauses for approval. Later approvals advance through architecture design/task breakdown, code generation, unit tests/traceability, and pull-request draft generation. Each draft is persisted before approval is requested. Approving the pull-request draft is the point at which the service commits and pushes changes and creates a GitHub draft pull request; its branch, commit, URL, and completion artifact are then persisted. Regenerating a draft replaces it and invalidates dependent later stages without performing delivery actions.

The service clones the requested GitHub repository into the ignored `repos/cloned-projects/` workspace and sends a bounded, tracked-text snapshot to the LLM for impact analysis. Environment and obvious credential/key files are excluded. Code Generation applies generated file contents, including executable Python pytest files, to that local clone. The unit-test stage reviews the proposed test cases and best-effort runs only the changed Python pytest files in a local subprocess with a 120-second timeout and a reduced environment. Test failures or unavailable subprocess support are recorded and do not block traceability or approval. This is not a security sandbox, so run the service only with repositories you trust. The stage artifact records the command, outcome, and bounded, redacted output. Repository delivery is gated on approval of the generated pull-request draft. The workflow instructions and stage boundaries live in `skills/agent_workflow/SKILL.md`.

Stage output is returned as structured artifacts with summaries and sections. Architecture artifacts may include Mermaid diagrams, rendered in the browser with a source fallback; traceability rows render as a table, and code diffs are expandable rather than shown as the primary summary.

## Workflow trace logs

The graph writes one JSONL event per step transition to `WORKFLOW_TRACE_LOG_PATH` (default `logs/workflow-trace.jsonl`) using TRACE-level rotating file logging. Each event contains run correlation, timestamp, stable step order, status, and a redacted error description where applicable. Inputs, source text, and repository contents are intentionally excluded.

## LLM providers

`LLM_PROVIDER` selects OpenAI, Anthropic, or Google Gemini. `LLM_MODEL` may override that provider's model name. API keys are read from environment settings and must not be committed. Provider calls occur only when an agent request is handled.

## Integrations

GitHub, Jira, and Confluence clients are adapters. Credentials and base URLs are configured through environment variables. Keep authorization checks and outbound request scoping in their application-facing services; do not let prompts grant additional repository or ticket permissions.

## Persistence and vectors

PostgreSQL is accessed asynchronously through SQLAlchemy. The pgvector extension is available in the local database image. Migrations should own extension, schema, and vector-index creation; the API does not mutate schema during startup. Choose embedding dimensions and distance operators together with the embedding model before adding persisted vectors.

## Local development

Use Python 3.12, install the project with its `dev` extra, and run PostgreSQL using `docker compose up -d db`. Copy `.env.example` to `.env` and add credentials only for integrations in use. Run tests with `python -m pytest`.
