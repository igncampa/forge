# Forge Improvements Summary

Summary of improvements made on branch `improve/simplify-and-mcp` (baseline `main` / `master` at `8a434b5`).

## 1. What Changed and Why

### Real, Multi-Project MCP Stdio Server (`forge/mcp/server.py`, `forge/mcp/tools.py`)

- **Protocol compliance and framing reliability**: Upgraded `McpStdioServer` to negotiate `protocolVersion` (`2025-06-18`, `2025-03-26`, `2024-11-05`), silently ignore all JSON-RPC notifications (any message without `"id"`, including `notifications/initialized` and `notifications/cancelled`), return JSON-RPC `-32700` on malformed JSON instead of crashing the server loop, and mirror the client's framing style (newline-delimited JSON by default, or `Content-Length` if the client sends `Content-Length`).
- **Safe stdio I/O**: Replaced `loop.connect_read_pipe` / `connect_write_pipe` with `os.read` in a worker thread + flushed `sys.stdout.buffer` writes so stdio works over subprocess pipes, PTYs, and redirected files alike, and redirected Python logging to `sys.stderr` so stdout stays clean JSON-RPC.
- **Optional `--project`**: `forge mcp serve` no longer requires `--project`, allowing one MCP server to create and operate on multiple projects (such as bootstrapping `ffcrm` from scratch). Passing `--project <id>` still pins a default project.
- **Expanded practical tool set (7 -> 16 tools)**:
  - Added project management and progress tools: `forge_list_projects`, `forge_create_project`, `forge_get_project_status`.
  - Added spec and vault document tools: `forge_ingest_spec`, `forge_list_entities`, `forge_get_entity`, `forge_write_doc`.
  - Added work-order creation and validation tools: `forge_create_work_order`, `forge_lint_and_reindex`.
  - Enhanced `forge_get_next_work_order` with `claim: true` to atomically transition `ready -> in_progress`, and included execution logs in `forge_get_work_order` / `forge_get_next_work_order`.
  - Fixed `forge_report_assumption` to use deterministic SHA-256 fingerprints instead of process-randomized `hash()`.
  - Fixed `forge_append_execution_log` to validate `wo_id` against path traversal and write atomically.

### Zero-Infra Default Config and Automatic SQLite Bootstrap (`forge/config.py`, `forge/db/bootstrap.py`, `forge/db/session.py`)

- **Automatic SQLite derivation**: When `FORGE_DATABASE_URL` is unset or empty, `Settings` resolves to `sqlite+aiosqlite:///<FORGE_DATA_DIR>/forge.db` instead of failing to connect to Postgres on `localhost:5432`.
- **Automatic SQLite schema creation**: Added idempotent `ensure_db_ready()` (called on CLI, API lifespan, and MCP server startup) so fresh SQLite databases work immediately without a separate `forge db init` step.
- **Optional Redis**: `FORGE_REDIS_URL` now defaults to empty (`"redis": "disabled"` in `/health`), avoiding unnecessary failed connection attempts on every health check.

### Spec Ingestion and Searchable Artifacts (`forge/services/spec_ingest.py`, `forge/vault/parser.py`, `forge/agents/context.py`)

- Added `ingest_spec()` and CLI `forge ingest <project_id> <source_path> [--target artifacts/spec]` to import local Markdown/text spec trees (such as `/home/desktop/Documents/ffcrm`), automatically skipping `.git`, `.agents`, `.venv`, and root agent meta-files (`AGENTS.md`, `GEMINI.md`, `CLAUDE.md`).
- Fixed artifact keys in `forge/vault/parser.py` so nested files get collision-free keys (for example `ART-spec-docs-01-event-storming` instead of colliding on `ART-README`) and indexed text/Markdown artifact bodies into `body_md` so ingested specs are searchable via `forge_search_context` and packable into work-order context.

### Core Hardening, Bug Fixes, and Operator Ergonomics

- **Fixed path-traversal prefix bypass** in `safe_resolve()` (`forge/vault/paths.py`): switched from `str(target).startswith(str(root))` (which could be bypassed by sibling prefixes like `../demo-secret/...`) to `target.is_relative_to(root)`, and reused `safe_resolve()` in `orchestrator.py` and `templates_org.py`.
- **Fixed edge uniqueness crash** in `reindex_project()` (`forge/graph/sync.py`): deduplicated `(src_id, dst_id, edge.type)` before inserting edges so repeated `@mentions` or `traces_to` entries do not raise `IntegrityError`.
- **Fixed autonomous work-order status transition mismatch** (`forge/graph/schema.py`, `forge/services/work_orders.py`): allowed direct `in_progress -> done` transitions (matching `templates/agent-autonomous-loop.md`) while keeping `in_progress -> in_review -> done`, and included allowed target states in `invalid_transition` error messages.
- **Eliminated N+1 queries** in `forge/graph/query.py` (`neighbors`, `orphan_work_orders`), `forge/graph/sync.py` (`_orphan_work_orders`), and `forge/index/drift.py` (`_orphan_work_orders`).
- **Removed hardcoded demo seeds** (`FRD-checkout`) from `forge/agents/orchestrator.py`; fallback seeds now query the project's real FRDs and blueprints.
- **Fixed CLI async engine cleanup** in `forge/cli/main.py` (`_run()` now calls `ensure_db_ready()` and `dispose_engine()` in `finally`).
- **Added operator CLI and API shortcuts**: `forge status <project_id> [--json]`, `forge ingest`, `forge wo create`, and `POST /projects/{project_id}/work-orders`.
- **Fixed `forge agent-prompt` and `templates/agent-autonomous-loop.md`**: removed hardcoded `/home/webmaster/forge` and `/home/webmaster/polybot/venv` paths and substituted actual resolved runtime paths.
- **Isolated tests from repo `./data/`**: `tests/conftest.py` now uses a temporary directory so running pytest never mutates tracked `data/forge.db`.
- **Updated documentation and `.gitignore`**: added missing `.gitignore` baseline rules, rewrote `README.md` to the `create-readme` six-section LLM playbook format (0 STE lint violations), updated `USAGE.md`, and added `CHANGELOG.md`.

## 2. What Was Deleted or Simplified

- Deleted unused `forge/worker/` package (`__init__.py`, `queue.py`, `tasks.py`) — had zero callers, zero tests, and no CLI/API wiring.
- Removed `redis` from required dependencies in `pyproject.toml` and removed the unused Redis container from `docker-compose.yml`.
- Deleted unused `forge/ui/templates/requirements_coach.html` (superseded by `coach.html`).
- Deleted broken unused `login_redirect_if_needed()` in `forge/ui/auth.py` (referenced unimported `RedirectResponse`).
- Deleted unused `_list_req_files()` in `forge/ui/routes.py` and unused empty directories `forge/agents/skills/` and `templates/project/`.
- Consolidated three duplicated work-order batch creation loops (`forge/agents/orchestrator.py`, `forge/coach/apply.py`, `forge/services/requirements_coach.py`) into one `write_work_orders_batch()` / `create_work_order()` implementation in `forge/services/work_orders.py`.
- Consolidated duplicated `_parse_json_content()` in `orchestrator.py` to reuse `forge/coach/llm.py:parse_json_content`.
- Consolidated duplicated alert resolution logic in CLI and UI into `forge/graph/query.py:resolve_alert()`.
- Simplified redundant exit-code branching in `forge lint` and removed unused imports in API route modules.

## 3. Test Commands and Recorded Results

All commands were executed from `/home/desktop/Documents/forge`.

### Real Subprocess MCP Stdio Handshake and Lifecycle Test

Command:

```bash
.venv/bin/pytest -v tests/test_mcp_stdio.py
```

Output:

```text
============================= test session starts ==============================
platform linux -- Python 3.14.4, pytest-9.2.0, pluggy-1.7.0 -- /home/desktop/Documents/forge/.venv/bin/python
cachedir: .pytest_cache
rootdir: /home/desktop/Documents/forge
configfile: pyproject.toml
plugins: asyncio-1.5.0, anyio-4.16.0
asyncio: mode=Mode.AUTO, debug=False, asyncio_default_fixture_loop_scope=function, asyncio_default_test_loop_scope=function
collecting ... collected 2 items

tests/test_mcp_stdio.py::test_mcp_stdio_handshake_and_ffcrm_lifecycle PASSED [ 50%]
tests/test_mcp_stdio.py::test_mcp_stdio_content_length_and_error_handling PASSED [100%]

============================== 2 passed in 1.00s ===============================
```

This test spawns `python -m forge mcp serve` as a real subprocess over `stdin`/`stdout` pipes and verifies `initialize`, `notifications/initialized`, `notifications/cancelled`, `ping`, `tools/list`, full `tools/call` project/spec/work-order lifecycle, `Content-Length` framing, malformed JSON `-32700` recovery, unknown method `-32601`, and missing-argument error handling.

### Full Test Suite

Command:

```bash
.venv/bin/pytest -v
```

Output:

```text
============================= test session starts ==============================
platform linux -- Python 3.14.4, pytest-9.2.0, pluggy-1.7.0 -- /home/desktop/Documents/forge/.venv/bin/python
cachedir: .pytest_cache
rootdir: /home/desktop/Documents/forge
configfile: pyproject.toml
testpaths: tests
plugins: asyncio-1.5.0, anyio-4.16.0
asyncio: mode=Mode.AUTO, debug=False, asyncio_default_fixture_loop_scope=function, asyncio_default_test_loop_scope=function
collecting ... collected 29 items

tests/test_api_health.py::test_health_endpoint PASSED                    [  3%]
tests/test_api_health.py::test_projects_require_api_key PASSED           [  6%]
tests/test_drift_ci.py::test_stale_trace_is_error PASSED                 [ 10%]
tests/test_feedback.py::test_feedback_and_themes PASSED                  [ 13%]
tests/test_general_coach.py::test_modes_and_prompt_override PASSED       [ 17%]
tests/test_general_coach.py::test_feedback_mode_apply PASSED             [ 20%]
tests/test_graph_sync.py::test_reindex_sample_project PASSED             [ 24%]
tests/test_hardening.py::test_safe_resolve_blocks_prefix_bypass PASSED   [ 27%]
tests/test_hardening.py::test_reindex_deduplicates_duplicate_edges PASSED [ 31%]
tests/test_hardening.py::test_direct_in_progress_to_done_and_mcp_safety PASSED [ 34%]
tests/test_hardening.py::test_api_create_work_order PASSED               [ 37%]
tests/test_hardening.py::test_cli_init_ingest_wo_create_status_and_agent_prompt PASSED [ 41%]
tests/test_lint.py::test_sample_lints_without_errors PASSED              [ 44%]
tests/test_lint.py::test_missing_wo_section_is_error PASSED              [ 48%]
tests/test_mcp_stdio.py::test_mcp_stdio_handshake_and_ffcrm_lifecycle PASSED [ 51%]
tests/test_mcp_stdio.py::test_mcp_stdio_content_length_and_error_handling PASSED [ 55%]
tests/test_mcp_tools.py::test_mcp_get_next_and_status PASSED             [ 58%]
tests/test_org_templates.py::test_promote_and_init_from_template PASSED  [ 62%]
tests/test_parser.py::test_parse_sample_project PASSED                   [ 65%]
tests/test_repo_index.py::test_index_local_repo_and_drift PASSED         [ 68%]
tests/test_requirements_coach.py::test_coach_ask_then_draft_apply PASSED [ 72%]
tests/test_requirements_coach.py::test_generate_plan_apply PASSED        [ 75%]
tests/test_requirements_coach.py::test_generate_blueprints_only PASSED   [ 79%]
tests/test_skills.py::test_extract_work_orders_fixture_apply PASSED      [ 82%]
tests/test_status_machine.py::test_status_transitions PASSED             [ 86%]
tests/test_symbols.py::test_extract_python_symbols PASSED                [ 89%]
tests/test_ui.py::test_ui_login_and_overview PASSED                      [ 93%]
tests/test_ui.py::test_ui_edit_entity PASSED                             [ 96%]
tests/test_ui.py::test_ui_wo_status PASSED                               [100%]

============================== 29 passed in 2.67s ==============================
```

### README STE Lint

Command:

```bash
python3 .agents/skills/asd-ste100/scripts/ste-lint.py README.md
```

Output:

```text
0 violations (0 hard, baseline 0), 996 words, 0.0 per 100 words
Hedges/modality (may, might, could) are never flagged: confidence is content.
```

## 4. How to Start Forge

From `/home/desktop/Documents/forge`:

```bash
source .venv/bin/activate
# Zero-infra SQLite is the default; tables auto-create on first use.

# CLI check
forge version
forge status demo

# HTTP API + Web UI
uvicorn forge.api.main:app --reload --host 0.0.0.0 --port 8000
# UI: http://localhost:8000/ui/  (API key: dev-admin-key)
# OpenAPI: http://localhost:8000/docs
# Health: http://localhost:8000/health
```

## 5. How to Start and Use the MCP Server

### Direct stdio command

```bash
# Multi-project mode (recommended: agent can create projects and pass project_id per tool call)
/home/desktop/Documents/forge/.venv/bin/forge mcp serve

# Or pinned to a default project
/home/desktop/Documents/forge/.venv/bin/forge mcp serve --project ffcrm
```

### MCP host configuration (Claude Code, Cursor, Codex, or Antigravity)

```json
{
  "mcpServers": {
    "forge": {
      "command": "/home/desktop/Documents/forge/.venv/bin/forge",
      "args": ["mcp", "serve"],
      "env": {
        "FORGE_DATA_DIR": "/home/desktop/Documents/forge/data",
        "FORGE_DATABASE_URL": ""
      }
    }
  }
}
```

### MCP tool set (16 tools)

| Category | Tools |
|---|---|
| Projects & progress | `forge_list_projects`, `forge_create_project`, `forge_get_project_status` |
| Specs & vault docs | `forge_ingest_spec`, `forge_list_entities`, `forge_get_entity`, `forge_write_doc` |
| Work orders | `forge_create_work_order`, `forge_list_work_orders`, `forge_get_work_order`, `forge_get_next_work_order`, `forge_update_work_order_status`, `forge_append_execution_log` |
| Search, lint & alerts | `forge_search_context`, `forge_lint_and_reindex`, `forge_report_assumption` |

## 6. How a Later Agent Should Start `ffcrm` with Forge

The `ffcrm` architectural specification lives at `/home/desktop/Documents/ffcrm` (`README.md` plus `docs/01-event-storming.md` through `docs/08-validation-and-poc-plan.md`).

### Step 1: Create the `ffcrm` project and ingest the specification

Via MCP (preferred):

1. `forge_create_project` with `{"project_id": "ffcrm", "name": "FFCRM Freight, 3PL & Customs Platform"}`
2. `forge_ingest_spec` with `{"project_id": "ffcrm", "source_path": "/home/desktop/Documents/ffcrm"}`
   - Imports `README.md` and `docs/01-*.md`..`docs/08-*.md` into `artifacts/spec/` (automatically skipping `.git/`, `.agents/`, `AGENTS.md`, and `GEMINI.md`) and indexes them as searchable `ART-spec-*` entities.
3. Optional CLI equivalent:
   ```bash
   forge init ffcrm --name "FFCRM Freight, 3PL & Customs Platform"
   forge ingest ffcrm /home/desktop/Documents/ffcrm
   forge repo add ffcrm /home/desktop/Documents/ffcrm --name ffcrm
   ```

### Step 2: Inspect the ingested specification and author Phase 1 FRD + Blueprint

1. Call `forge_list_entities` (`{"project_id": "ffcrm", "type": "artifact"}`) to see all imported spec keys (for example `ART-spec-docs-08-validation-and-poc-plan`, `ART-spec-docs-02-domain-model-ddd`).
2. Read relevant sections with `forge_get_entity` or `forge_search_context` (for example `{"project_id": "ffcrm", "query": "PoC"}`).
3. Write the Phase 1 FRD and Foundation/Feature Blueprints using `forge_write_doc`:
   - `path: "requirements/poc/FRD.md"` with `### REQ-POC-001: ...` headings and `- AC-POC-001.1: ... shall ...` acceptance criteria.
   - `path: "blueprints/foundation/foundation.md"` capturing the concrete stack, repo layout, and ADRs for the PoC.
   - Verify zero lint errors in the `lint_issues` returned by `forge_write_doc` (or call `forge_lint_and_reindex`).

### Step 3: Create traceable work orders for the first slices

Call `forge_create_work_order` for each scoped implementation slice (start with 3–6 small Phase 1 work orders), setting:

- `project_id: "ffcrm"`
- `status: "ready"`
- `phase: 1`
- `traces_to: ["REQ-POC-001", "BP-G-foundation", "ART-spec-docs-08-validation-and-poc-plan"]`
- Concrete `summary`, `in_scope`, `out_of_scope`, `implementation_plan`, and `e2e_tests_md`.

Check overall readiness with `forge_get_project_status` (`{"project_id": "ffcrm"}`).

### Step 4: Execute the implementation loop in `/home/desktop/Documents/ffcrm`

1. Call `forge_get_next_work_order` with `{"project_id": "ffcrm", "claim": true}` (returns the next `ready` WO with packed graph context and transitions it to `in_progress`).
2. Implement only `In Scope` changes in `/home/desktop/Documents/ffcrm` on a task branch and run tests.
3. Call `forge_append_execution_log` with a concise summary of changes and test output.
4. If blocked on a product/domain question, call `forge_report_assumption` and move the WO to `blocked`.
5. On passing tests, call `forge_update_work_order_status` with `{"project_id": "ffcrm", "wo_id": "<WO-ID>", "status": "done"}` (or `"in_review"` when a human gate is wanted).
6. Repeat from step 1 until `forge_get_next_work_order` returns `null`, then inspect progress with `forge_get_project_status` and `forge_lint_and_reindex`.
