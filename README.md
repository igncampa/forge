# Forge

Internal **Software Factory** harness — a self-hosted alignment control plane for building software with coding agents.

Inspired by [8090 Software Factory](https://www.8090.ai/), implemented as a lite, single-tenant system:

- **Markdown vault** = source of truth for requirements, blueprints, work orders  
- **PostgreSQL** = knowledge graph index + alerts  
- **Redis** = job queue (Milestone 1+)  
- **FastAPI** = HTTP API  
- **CLI** = primary operator interface  
- **MCP** = coding-agent interface (Milestone 1)

## Docs

- **How to use Forge (start here): [USAGE.md](./USAGE.md)**
- **Knowledge graph (concepts & links): [docs/KNOWLEDGE_GRAPH.md](./docs/KNOWLEDGE_GRAPH.md)**
  - Machine-readable: [docs/forge-knowledge-graph.json](./docs/forge-knowledge-graph.json)
  - Graphviz DOT: [docs/forge-knowledge-graph.dot](./docs/forge-knowledge-graph.dot)
- Product / architecture: `../INTERNAL_SOFTWARE_FACTORY_SPEC.md` (also `docs/SPEC.md`)
- Step-by-step build plan: `../FORGE_IMPLEMENTATION_GUIDE.md` (also `docs/IMPLEMENTATION.md`)

## Stack

- Python 3.12+
- FastAPI
- PostgreSQL 16
- Redis 7

## Quick start (Milestone 0)

```bash
cd forge
cp .env.example .env
# Option A: SQLite (zero infra) — already set if you keep:
#   FORGE_DATABASE_URL=sqlite+aiosqlite:///./data/forge.db
# Option B: Postgres + Redis
#   docker compose up -d
#   set FORGE_DATABASE_URL=postgresql+asyncpg://forge:forge@localhost:5432/forge
#   alembic upgrade head

python3 -m venv .venv && source .venv/bin/activate   # or use any Python 3.12+ env
pip install -e ".[dev]"
forge db init          # creates tables (use alembic for Postgres prod)

forge init demo --with-sample
forge lint demo
forge reindex demo
forge graph show demo --seed WO-0001

uvicorn forge.api.main:app --reload
# GET http://localhost:8000/health
# GET http://localhost:8000/projects  (header X-API-Key: dev-admin-key)
```

## CLI

| Command | Purpose |
|---|---|
| `forge init <id> [--with-sample] [--force]` | Create vault |
| `forge lint <id> [--ci]` | Structural lint |
| `forge reindex <id>` | Vault → graph |
| `forge graph show <id> [--seed KEY]` | Inspect graph |
| `forge graph orphans <id>` | WOs without TRACES_TO |
| `forge demo reset` | Reset sample project |

## API (M0)

| Method | Path | Auth |
|---|---|---|
| GET | `/health` | no |
| GET/POST | `/projects` | `X-API-Key` |
| GET | `/projects/{id}` | yes |
| POST | `/projects/{id}/reindex` | yes |
| GET | `/projects/{id}/entities` | yes |
| GET | `/projects/{id}/entities/{key}` | yes |
| GET | `/projects/{id}/graph?seed=` | yes |
| GET | `/projects/{id}/alerts` | yes |

Default key: `dev-admin-key` (from `.env`).

## Layout

```
forge/                 Python package
templates/             Vault + skill templates
data/projects/         Project vaults (gitignored content)
tests/                 Pytest suite
```

## Milestone status

- [x] **M0** Foundations — vault, parser, lint, graph sync, CLI, thin API  
- [x] **M1** Agents + MCP + work order status machine  
- [x] **M2** Code index + drift + CI  
- [x] **M3** Lite web UI  
- [x] **M4** Feedback + multi-project templates  

**v1 complete** for the lite internal software factory harness.

### Autonomous agent loop (shell access)

Agents that can run terminal commands can drain the **ready** queue without you
running `forge wo status` by hand. See **[USAGE.md — Autonomous agent loop](./USAGE.md#autonomous-agent-loop-agent-runs-the-cli)**.

```bash
# Print a filled prompt to paste into your agent
forge agent-prompt my-project --app-repo /path/to/app/repo

# Or use the template
# templates/agent-autonomous-loop.md
```

Core loop: `forge_get_next_work_order` → `in_progress` → implement in app repo → `done` → repeat until empty.

### General Coach (modes + editable system prompts)

UI: **Overview → Open Coach** (or sidebar **Coach**)

Modes: `requirements` · `blueprints` · `work_orders` · `feedback` · `agent`  
Each mode shows an editable system prompt (save per project or reset to default).

**Context pack** (dropdown under *What Grok sees*):

- Not chat history — Forge **reads vault files** and injects them as session `# Context`.
- Options: **mode default**, **named packs** (all requirements / blueprints / work orders / overview / …), or **one file**.
- **Paste** (if non-empty) **replaces** the pack.
- System prompt: edit on the start form; **Save prompt for project** / **Reset** on the same field (no second panel).
- Long help lives behind **ⓘ** in the UI. Caps: ~40 files, ~12k chars. Code: `forge/coach/context.py`.

Full table: [USAGE.md — Context pack](./USAGE.md#what-auto-context--context-pack-means).

```bash
forge coach modes
forge coach review demo --mode requirements --skip-questions --fixture tests/fixtures/coach_draft.json
forge coach review demo --mode feedback --fixture tests/fixtures/coach_feedback.json  # if present
```

### Requirements coach helpers (still available)

```bash
# Offline (no LLM key)
forge coach review demo --skip-questions --fixture tests/fixtures/coach_draft.json
forge coach apply demo <session-id>
forge coach generate-plan demo --apply --fixture tests/fixtures/coach_plan.json

# Live xAI — set in .env:
# FORGE_LLM_BASE_URL=https://api.x.ai/v1
# FORGE_LLM_API_KEY=...
# FORGE_LLM_MODEL=grok-4
```

API: `/projects/{id}/coach/review`, `.../reply`, `.../apply`, `.../generate-plan`

### Milestone 4 usage

```bash
# Report feedback (from app or curl)
curl -X POST http://localhost:8000/v1/reporting/projects/demo/feedback \
  -H "X-API-Key: dev-admin-key" \
  -H "Content-Type: application/json" \
  -d '{"end_user_email":"user@acme.com","content":"Checkout is confusing on mobile"}'

forge feedback list demo
forge themes create demo --title "Mobile checkout UX"
forge themes list demo

# Promote reusable foundations across projects
forge templates promote demo internal-default --foundations
forge templates list
forge init app-two --from-template internal-default
forge org-search "ADR"
```

UI: `/ui/projects/{id}/feedback` and `/ui/org`

### Milestone 3 usage

```bash
uvicorn forge.api.main:app --reload --host 0.0.0.0 --port 8000
# open http://localhost:8000/ui/
# login with API key: dev-admin-key
```

UI pages:

| Path | Purpose |
|---|---|
| `/ui/` | Project list + create |
| `/ui/projects/{id}` | Overview cards, pending WOs, repos |
| `/ui/projects/{id}/requirements` | REQ/FRD list |
| `/ui/projects/{id}/blueprints` | Blueprint list |
| `/ui/projects/{id}/work-orders` | WO table + status actions |
| `/ui/projects/{id}/entities/{key}` | Markdown editor + graph neighbors |
| `/ui/projects/{id}/alerts` | Alert inbox |
| `/ui/projects/{id}/repos` | Add/index repos |
| `/ui/projects/{id}/agents` | Run skills |
| `/ui/projects/{id}/search` | Vault + code search |

### Milestone 2 usage

```bash
# Index a local application repo (or git URL)
forge repo add demo /path/to/app --name app
forge repo list demo
forge search demo CheckoutPage

# Drift scan (also writes alerts)
forge drift demo
forge drift demo --ci          # exit 1 on error-severity findings
forge alerts list demo

# CI snippet
forge reindex "$PROJECT"
forge lint "$PROJECT" --ci
forge drift "$PROJECT" --ci
```

### Milestone 1 usage

```bash
forge db init
forge demo reset

# Offline skill apply (no LLM key required)
forge agents run demo extract_work_orders \
  --fixture tests/fixtures/extract_wos.json --apply

forge wo list demo
forge wo status demo WO-0001 in_progress
forge wo next demo

# MCP tools (in-process test)
forge mcp call demo forge_get_next_work_order
forge mcp call demo forge_update_work_order_status \
  --args '{"wo_id":"WO-0001","status":"in_review"}'

# MCP stdio server for Cursor / Claude Code
forge mcp serve --project demo
```

Cursor MCP config example:

```json
{
  "mcpServers": {
    "forge": {
      "command": "forge",
      "args": ["mcp", "serve", "--project", "demo"],
      "env": {
        "FORGE_DATA_DIR": "/absolute/path/to/forge/data",
        "FORGE_DATABASE_URL": "sqlite+aiosqlite:////absolute/path/to/forge/data/forge.db"
      }
    }
  }
}
```

## Development

```bash
make up          # postgres + redis
make install
make migrate
make test
make api
```

## License

Internal use.
