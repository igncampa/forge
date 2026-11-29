# Changelog

All notable consumer-visible changes to Forge are documented in this file.

## [Unreleased]

### Added

- Optional Cloudflare Access JWT authentication for the HTTP API and `/ui/`: set `FORGE_CF_ACCESS_TEAM_DOMAIN` and `FORGE_CF_ACCESS_AUD` (and optionally `FORGE_CF_ACCESS_ALLOWED_EMAILS`). Forge verifies `Cf-Access-Jwt-Assertion` or the `CF_Authorization` cookie against the team JWKS (RS256, aud, exp, iss, email allowlist) and does not trust `Cf-Access-Authenticated-User-Email` alone. Invalid or missing JWTs fall back to `FORGE_API_KEYS` so local, CLI, and MCP clients keep working.
- Multi-project MCP stdio server support: `forge mcp serve` now runs without a mandatory `--project` flag so one server can create and manage multiple projects.
- Nine new MCP tools covering the full software-factory lifecycle: `forge_list_projects`, `forge_create_project`, `forge_get_project_status`, `forge_ingest_spec`, `forge_list_entities`, `forge_get_entity`, `forge_write_doc`, `forge_create_work_order`, and `forge_lint_and_reindex`.
- `claim` option on `forge_get_next_work_order` to atomically transition the next `ready` work order to `in_progress`.
- Execution log inclusion in `forge_get_work_order` and `forge_get_next_work_order` responses.
- Spec ingestion service (`forge/services/spec_ingest.py`) and CLI command `forge ingest <project_id> <source_path> [--target artifacts/spec]`.
- CLI commands `forge status <project_id> [--json]` and `forge wo create <project_id> --title ...`.
- REST endpoint `POST /projects/{project_id}/work-orders`.
- End-to-end subprocess MCP stdio handshake test suite (`tests/test_mcp_stdio.py`) and hardening regression tests (`tests/test_hardening.py`).

### Changed

- Default database configuration now derives SQLite at `<FORGE_DATA_DIR>/forge.db` when `FORGE_DATABASE_URL` is unset or empty, and auto-creates tables on first use for SQLite databases.
- `FORGE_REDIS_URL` now defaults to empty (`"redis": "disabled"` in `/health`) instead of attempting a connection to `localhost:6379`.
- Work order status machine (`WO_TRANSITIONS`) now permits direct `in_progress -> done` transitions for autonomous coding loops in addition to `in_progress -> in_review -> done`, and includes allowed next states in transition error messages.
- Artifact parser now generates collision-free keys for nested paths (for example `ART-spec-docs-01-event-storming`) and indexes Markdown/text artifact content into `body_md` so ingested specs are searchable and packable as context.
- MCP stdio server now negotiates protocol versions (`2025-06-18`, `2025-03-26`, `2024-11-05`), silently ignores all JSON-RPC notifications, mirrors `Content-Length` or newline-delimited JSON framing, writes logs to `stderr`, and returns `-32700` on malformed JSON instead of crashing.
- `forge agent-prompt` now resolves actual local paths for Forge home, data dir, and CLI binary instead of hardcoded paths.
- Rewrote `README.md` to follow the `create-readme` six-section LLM playbook format and updated `USAGE.md`.

### Fixed

- Fixed path-traversal prefix bypass in `safe_resolve()` (`forge/vault/paths.py`) by switching from `str.startswith` to `Path.is_relative_to()`, and reused it across `orchestrator.py` and `templates_org.py`.
- Fixed `IntegrityError` crash in `reindex_project()` when documents repeat `@mentions` or `traces_to` entries by deduplicating edges before insert.
- Fixed non-deterministic alert fingerprints in `forge_report_assumption` by replacing randomized `hash()` with SHA-256.
- Fixed path validation and atomic writes in `forge_append_execution_log`.
- Fixed SQLAlchemy async engine leak in CLI commands by disposing the engine at the end of every CLI run.
- Fixed hardcoded demo fallback seeds (`FRD-checkout`) in `forge/agents/orchestrator.py` to load actual project FRDs and blueprints.
- Eliminated N+1 database queries in `neighbors()` and orphan work-order checks.
- Isolated `tests/conftest.py` from `./data/` so test runs never mutate tracked `data/forge.db`.

### Removed

- Removed unused `forge/worker/` Redis queue stub and removed `redis` from required runtime dependencies in `pyproject.toml` and `docker-compose.yml`.
- Removed unused `forge/ui/templates/requirements_coach.html`, unused `_list_req_files()` helper in `forge/ui/routes.py`, and broken unused `login_redirect_if_needed()` in `forge/ui/auth.py`.
- Removed duplicated work-order batch creation and JSON extraction code across `orchestrator.py`, `coach/apply.py`, and `requirements_coach.py`.
