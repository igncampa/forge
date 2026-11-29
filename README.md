# Forge

## Purpose

Forge is a local alignment control plane for building software with coding agents.
It stores requirements, blueprints, work orders, and specifications as versioned Markdown in a project vault, and indexes them into a relational knowledge graph.

Sub-goals:

- Keep Markdown files in `data/projects/<project_id>/` as the single source of truth.
- Index vault entities, edges, alerts, and local code symbols into SQLite (default) or PostgreSQL.
- Expose one consistent workflow across the CLI (`forge`), the HTTP API and lite UI (`uvicorn forge.api.main:app`), and the MCP stdio server (`forge mcp serve`).
- Let coding agents create projects, import external specifications, create and claim work orders, log execution notes, and check traceability through MCP.

Non-goals:

- Forge does not host application source code inside project vaults. Application code stays in its own repository.
- Forge does not run an LLM loop on its own unless you explicitly invoke `forge coach` or `forge agents run`.

## Architecture

Forge separates tracked source code and templates from gitignored local vaults and databases.

```text
forge/
  config.py              Pydantic settings (FORGE_* env vars; defaults to SQLite under data_dir)
  cli/main.py            Typer CLI entry point (`forge` and `python -m forge`)
  vault/                 Vault path safety, atomic file I/O, Markdown parser, project scaffolds
  lint/rules.py          Structural lint checks for FRDs, blueprints, and work orders
  graph/                 Entity/edge schema, vault-to-DB sync, graph queries, alert resolution
  services/              Work order lifecycle, spec ingestion, audit log, feedback, org templates
  index/                 Local/remote Git repo sync, regex symbol extraction, hybrid search, drift scan
  mcp/                   JSON-RPC 2.0 MCP stdio server (`server.py`) and 16 tools (`tools.py`)
  agents/                Context packer, skill loader, fixture/LLM skill runner
  coach/                 Multi-mode interactive coach (requirements, blueprints, work_orders, feedback, agent)
  llm/                   OpenAI-compatible HTTP client and offline NullLLM
  auth/                  Optional Cloudflare Access JWT verification (`cf_access.py`)
  api/                   FastAPI app (`main.py`), API-key and optional Access auth (`deps.py`), REST routers (`routes/`)
  ui/                    Server-rendered Jinja2 UI mounted at `/ui/` with cookie or Access JWT auth
templates/               Skill prompts, coach system prompts, autonomous agent loop prompt
tests/                   Pytest suite (unit, API, UI, CLI, and subprocess MCP stdio tests)
docs/                    Product spec, implementation guide, knowledge graph diagrams
USAGE.md                 Human walkthrough and command cheat sheet
CHANGELOG.md             Consumer-visible changes
IMPROVEMENTS.md          Summary of recent architecture, MCP, and workflow improvements
```

Storage boundaries:

- Tracked source and config: `forge/`, `templates/`, `tests/`, `docs/`, `pyproject.toml`, `.env.example`, `alembic.ini`.
- Local runtime state (gitignored under `data/`): project vaults in `data/projects/<project_id>/`, cloned repos in `data/repos/<project_id>/`, SQLite database at `<FORGE_DATA_DIR>/forge.db` (unless `FORGE_DATABASE_URL` overrides it).
- Optional PostgreSQL container config: `docker-compose.yml` and Alembic migrations in `forge/db/migrations/`.

## Task Map

| Intent | Start here | Verification target |
|---|---|---|
| Change MCP protocol handling or framing | `forge/mcp/server.py` | `tests/test_mcp_stdio.py` |
| Add or change MCP tools | `forge/mcp/tools.py` | `tests/test_mcp_stdio.py`, `tests/test_mcp_tools.py` |
| Change work order creation or status machine | `forge/services/work_orders.py`, `forge/graph/schema.py` | `tests/test_status_machine.py`, `tests/test_hardening.py` |
| Change spec import behavior | `forge/services/spec_ingest.py` | `tests/test_mcp_stdio.py`, `tests/test_hardening.py` |
| Change Markdown parsing or vault lint rules | `forge/vault/parser.py`, `forge/lint/rules.py` | `tests/test_parser.py`, `tests/test_lint.py` |
| Change graph sync, queries, or alerts | `forge/graph/sync.py`, `forge/graph/query.py` | `tests/test_graph_sync.py`, `tests/test_hardening.py` |
| Change code indexing, search, or drift checks | `forge/index/git_repo.py`, `forge/index/symbols.py`, `forge/index/drift.py` | `tests/test_repo_index.py`, `tests/test_symbols.py`, `tests/test_drift_ci.py` |
| Change CLI commands | `forge/cli/main.py` | `tests/test_hardening.py` |
| Change REST API routes or auth | `forge/api/main.py`, `forge/api/deps.py`, `forge/api/routes/`, `forge/auth/cf_access.py` | `tests/test_api_health.py`, `tests/test_hardening.py`, `tests/test_feedback.py`, `tests/test_cf_access.py` |
| Change web UI routes or templates | `forge/ui/routes.py`, `forge/ui/auth.py`, `forge/ui/templates/` | `tests/test_ui.py`, `tests/test_cf_access.py` |
| Change coach modes or skill runner | `forge/coach/`, `forge/agents/orchestrator.py` | `tests/test_general_coach.py`, `tests/test_requirements_coach.py`, `tests/test_skills.py` |
| Change org templates or cross-project search | `forge/services/templates_org.py`, `forge/services/cross_search.py` | `tests/test_org_templates.py` |

## Functionality

### Prerequisites and Setup

Forge requires Python 3.12 or newer.
Run commands in `bash` from the repository root (`/home/desktop/Documents/forge` on this host, or your checkout path `<FORGE_ROOT>`).

```bash
uv venv .venv
uv pip install --python .venv/bin/python -e ".[dev]"
source .venv/bin/activate
```

Alternative with standard `venv` and `pip`:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

### Configuration

Copy `.env.example` to `.env` if you need custom local settings.
Forge works with zero infrastructure out of the box.

- `FORGE_DATA_DIR`: Data root directory (default: `./data`).
- `FORGE_DATABASE_URL`: SQLAlchemy async URL. When empty, Forge uses `sqlite+aiosqlite:///<FORGE_DATA_DIR>/forge.db` and creates tables automatically on first use.
- `FORGE_API_KEYS`: Comma-separated keys for HTTP API (`X-API-Key` header) and UI login (default: `dev-admin-key`).
- `FORGE_CF_ACCESS_TEAM_DOMAIN`, `FORGE_CF_ACCESS_AUD`: Optional Cloudflare Access JWT auth for the UI and HTTP API. Both must be set to enable it. `FORGE_CF_ACCESS_TEAM_DOMAIN` is the Access team hostname (for example `example.cloudflareaccess.com`). `FORGE_CF_ACCESS_AUD` is the application's Audience tag from Zero Trust.
- `FORGE_CF_ACCESS_ALLOWED_EMAILS`: Optional comma-separated email allowlist for Access JWTs. Empty means any email in a valid JWT is accepted.
- `FORGE_REDIS_URL`: Optional Redis URL for `/health` reporting (default: empty, disabled).
- `FORGE_LLM_BASE_URL`, `FORGE_LLM_API_KEY`, `FORGE_LLM_MODEL`: Optional OpenAI-compatible LLM settings for `forge coach` and `forge agents run`. Leave empty for offline operation.

For PostgreSQL instead of SQLite:

```bash
docker compose up -d
export FORGE_DATABASE_URL=postgresql+asyncpg://forge:forge@localhost:5432/forge
alembic upgrade head
```

### Primary CLI Workflow

Replace `<PROJECT_ID>` with a lowercase slug (letters, digits, hyphens) and `<SPEC_PATH>` with a local file or directory path.

```bash
forge init <PROJECT_ID> --name "My Project"
forge ingest <PROJECT_ID> <SPEC_PATH>
forge wo create <PROJECT_ID> --title "First slice" --status ready --phase 1 --trace ART-spec-README
forge status <PROJECT_ID>
forge lint <PROJECT_ID> --ci
forge reindex <PROJECT_ID>
```

Side effects: writes Markdown files under `<FORGE_DATA_DIR>/projects/<PROJECT_ID>/` and updates tables in the configured database.
Expected signal: exit code `0` and status lines reporting created files, entity counts, and `No lint issues` (or zero errors).

Other common CLI commands:

- `forge demo reset`: Reset and index the `demo` sample project.
- `forge wo list <PROJECT_ID>` / `forge wo next <PROJECT_ID>` / `forge wo status <PROJECT_ID> <WO_ID> <STATUS>`: Manage work orders.
- `forge repo add <PROJECT_ID> <LOCAL_PATH_OR_GIT_URL>` / `forge drift <PROJECT_ID> --ci`: Index code repos and scan drift.
- `forge search <PROJECT_ID> <QUERY>`: Search vault entities, ingested specs, and indexed code symbols.
- `forge agent-prompt <PROJECT_ID> --app-repo <APP_REPO_PATH>`: Print a filled autonomous-loop prompt with resolved local paths.

### HTTP API and Lite Web UI

Start the API and UI server from `<FORGE_ROOT>`:

```bash
uvicorn forge.api.main:app --reload --host 0.0.0.0 --port 8000
```

- Health check: `GET http://localhost:8000/health` (no auth). Returns `{"status":"ok","db":"ok","redis":"disabled"}` in default SQLite mode.
- OpenAPI docs: `http://localhost:8000/docs`.
- Web UI: `http://localhost:8000/ui/` (login with a key from `FORGE_API_KEYS`, default `dev-admin-key`). When Cloudflare Access JWT auth is enabled, a request with a valid `Cf-Access-Jwt-Assertion` header or `CF_Authorization` cookie is already authenticated and skips the API-key login form. Invalid or missing JWTs still fall back to API-key login.

### MCP Stdio Server

Forge ships a JSON-RPC 2.0 MCP stdio server (`forge/mcp/server.py`) that supports both newline-delimited JSON and `Content-Length` framing.

Start the server globally (agent passes `project_id` on each call, including creating new projects):

```bash
forge mcp serve
```

Or pin a default project:

```bash
forge mcp serve --project <PROJECT_ID>
```

MCP client configuration example (Claude Code, Cursor, or any stdio MCP host):

```json
{
  "mcpServers": {
    "forge": {
      "command": "/absolute/path/to/forge/.venv/bin/forge",
      "args": ["mcp", "serve"],
      "env": {
        "FORGE_DATA_DIR": "/absolute/path/to/forge/data",
        "FORGE_DATABASE_URL": ""
      }
    }
  }
}
```

Available MCP tools (16):

- Projects: `forge_list_projects`, `forge_create_project`, `forge_get_project_status`
- Specs and vault docs: `forge_ingest_spec`, `forge_list_entities`, `forge_get_entity`, `forge_write_doc`
- Work orders: `forge_create_work_order`, `forge_list_work_orders`, `forge_get_work_order`, `forge_get_next_work_order`, `forge_update_work_order_status`, `forge_append_execution_log`
- Search, lint, and alerts: `forge_search_context`, `forge_lint_and_reindex`, `forge_report_assumption`

Test one tool in-process from the CLI:

```bash
forge mcp call <PROJECT_ID> forge_get_project_status
```

### Verification

Run the full test suite from `<FORGE_ROOT>`:

```bash
.venv/bin/pytest -v
```

Run only the subprocess MCP stdio handshake and lifecycle test:

```bash
.venv/bin/pytest -v tests/test_mcp_stdio.py
```

Expected signal: all tests pass with exit code `0`. Tests isolate vaults and SQLite files in temporary directories and do not change `./data/`.

## Caveats

- **Local `.env` overrides omitted env vars**: Symptom: a subprocess started from `<FORGE_ROOT>` with `FORGE_DATA_DIR=/tmp/x` still writes to `./data/forge.db`. Cause: `pydantic-settings` reads `FORGE_DATABASE_URL` from `.env` in the working directory when that env var is unset. What to do: set `FORGE_DATABASE_URL=""` explicitly when you want SQLite derived from `FORGE_DATA_DIR`, or pass an explicit `sqlite+aiosqlite:///...` URL.
- **Manual vault edits require reindex**: Symptom: newly edited Markdown files do not appear in search, API, UI, or MCP queries. Cause: the database holds a parsed projection of the vault. What to do: run `forge reindex <PROJECT_ID>` or call `forge_lint_and_reindex` (MCP `forge_write_doc`, `forge_create_work_order`, and `forge_ingest_spec` reindex automatically).
- **Forge enforces work order status transitions**: Symptom: `forge wo status` or `forge_update_work_order_status` fails with `invalid_transition`. Cause: `WO_TRANSITIONS` in `forge/graph/schema.py` allows `backlog -> ready|blocked`, `ready -> in_progress|backlog|blocked`, `in_progress -> in_review|done|blocked|ready`, `in_review -> done|in_progress|blocked`, `blocked -> ready|backlog|in_progress`, and `done -> in_progress` (requires `reason`). What to do: follow the allowed transitions listed in the error message.
- **MCP stdout must stay clean**: Symptom: an MCP client fails to parse JSON from `forge mcp serve`. Cause: writing non-JSON text to stdout breaks stdio JSON-RPC framing. What to do: send all diagnostic logging in MCP code paths to `sys.stderr`.
- **Cloudflare Access JWT auth is opt-in**: Symptom: the UI still asks for an API key when the app is behind Cloudflare Access. Cause: `FORGE_CF_ACCESS_TEAM_DOMAIN` or `FORGE_CF_ACCESS_AUD` is unset. What to do: set both (the AUD is the Access application's Audience tag) and optionally `FORGE_CF_ACCESS_ALLOWED_EMAILS`. Forge verifies the `Cf-Access-Jwt-Assertion` header or `CF_Authorization` cookie against `https://<team>/cdn-cgi/access/certs` (RS256, audience, expiry, issuer, and the email allowlist). It does not trust the `Cf-Access-Authenticated-User-Email` header alone. Local CLI, MCP, and API-key login keep working when the JWT is missing or invalid.
- **SQLite auto-bootstrap vs PostgreSQL migrations**: Symptom: missing tables when switching to PostgreSQL. Cause: `ensure_db_ready()` auto-creates tables only for SQLite URLs. What to do: run `alembic upgrade head` (or `forge db init` for local dev) after configuring a PostgreSQL `FORGE_DATABASE_URL`.

## Maintenance

Read this README once at task start, then use the Task Map to inspect only the files relevant to your change.
Update this README in the same unit of work whenever a command, environment variable, MCP tool, architecture boundary, or recurring caveat changes.
Record consumer-visible changes under `[Unreleased]` in `CHANGELOG.md`.
Use `USAGE.md` for human tutorials and `IMPROVEMENTS.md` for detailed change notes.

Git workflow conventions:

- `main` is the approved baseline integration branch. Do not merge to `main` (or `master`) without explicit user approval.
- Perform all implementation work on a task branch in this checkout.
- Make small, focused commits, check with `.venv/bin/pytest -v`, and stop at **awaiting review**.
