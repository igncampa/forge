from __future__ import annotations

import hashlib
import re
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from forge.agents.context import pack_context
from forge.config import get_settings
from forge.db.models import Alert
from forge.graph import query as gq
from forge.graph.sync import ensure_project_row, reindex_project
from forge.index.git_repo import list_repos
from forge.index.search import hybrid_search
from forge.lint.rules import lint_vault
from forge.services.audit import record_audit
from forge.services.spec_ingest import IngestError, ingest_spec
from forge.services.templates_org import TemplateError, init_from_template
from forge.services.work_orders import (
    WorkOrderError,
    create_work_order,
    get_next_ready,
    get_work_order,
    list_work_orders,
    update_status,
)
from forge.vault.io import read_text, write_text_atomic
from forge.vault.paths import project_path, safe_resolve, validate_project_id
from forge.vault.templates import init_project, load_project_config

SAFE_WO_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")

TOOL_DEFS = [
    {
        "name": "forge_list_projects",
        "description": "List all Forge projects with IDs, names, and vault paths.",
        "inputSchema": {
            "type": "object",
            "properties": {},
        },
    },
    {
        "name": "forge_create_project",
        "description": "Create a new Forge project vault, register it in the database, and index its entities.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string", "description": "Lowercase slug (letters, digits, hyphens)."},
                "name": {"type": "string", "description": "Human-readable project name."},
                "with_sample": {"type": "boolean", "description": "Include sample FRD, blueprint, and work order."},
                "from_template": {"type": "string", "description": "Optional org template id to overlay."},
                "force": {"type": "boolean", "description": "Overwrite an existing vault if true."},
            },
            "required": ["project_id"],
        },
    },
    {
        "name": "forge_get_project_status",
        "description": "Return project progress: entity counts, work order counts by status, next ready work order, open alerts, lint summary, and repos.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string"},
            },
        },
    },
    {
        "name": "forge_ingest_spec",
        "description": "Import markdown or text specification files from a local file or directory into the project vault and reindex.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string"},
                "source_path": {"type": "string", "description": "Local file or directory path containing spec docs."},
                "target_dir": {
                    "type": "string",
                    "description": "Target subdirectory inside the vault (default: artifacts/spec).",
                },
            },
            "required": ["source_path"],
        },
    },
    {
        "name": "forge_list_entities",
        "description": "List indexed vault entities in a project, optionally filtered by entity type or keyword.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string"},
                "type": {
                    "type": "string",
                    "description": "Optional entity type (overview_doc, feature_requirement, requirement, acceptance_criterion, foundation_blueprint, feature_blueprint, work_order, artifact, phase).",
                },
                "query": {"type": "string", "description": "Optional substring filter on title or key."},
                "limit": {"type": "integer", "description": "Maximum entities to return (default: 100)."},
            },
        },
    },
    {
        "name": "forge_get_entity",
        "description": "Read a vault entity by external key or relative vault path, including markdown content and 1-hop graph neighbors.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string"},
                "key": {"type": "string", "description": "Entity external_key (e.g. REQ-CHK-001, BP-G-foundation, ART-spec-README)."},
                "path": {"type": "string", "description": "Relative path inside the vault (used when key is omitted)."},
                "include_neighbors": {"type": "boolean", "description": "Include 1-hop graph neighbors (default: true)."},
            },
        },
    },
    {
        "name": "forge_write_doc",
        "description": "Create or overwrite a markdown document inside the project vault, reindex the graph, and return lint issues for that file.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string"},
                "path": {"type": "string", "description": "Relative path inside vault (e.g. requirements/core/FRD.md or blueprints/features/core.md)."},
                "content": {"type": "string", "description": "Full markdown file content including frontmatter."},
            },
            "required": ["path", "content"],
        },
    },
    {
        "name": "forge_create_work_order",
        "description": "Create a lint-compliant work order in the project vault, reindex the project, and return the created work order.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string"},
                "title": {"type": "string"},
                "wo_id": {"type": "string", "description": "Optional explicit id such as WO-0001."},
                "status": {"type": "string", "description": "Initial status (default: ready)."},
                "phase": {"type": "integer", "description": "Phase number (default: 1)."},
                "order": {"type": "integer", "description": "Sort order inside the phase."},
                "assignees": {"type": "array", "items": {"type": "string"}},
                "traces_to": {"type": "array", "items": {"type": "string"}, "description": "Entity keys this work order traces to."},
                "summary": {"type": "string"},
                "in_scope": {"type": "array", "items": {"type": "string"}},
                "out_of_scope": {"type": "array", "items": {"type": "string"}},
                "requirements_md": {"type": "string"},
                "blueprints": {"type": "array", "items": {"type": "string"}},
                "implementation_plan": {"type": "array", "items": {"type": "string"}},
                "e2e_tests_md": {"type": "string"},
            },
            "required": ["title"],
        },
    },
    {
        "name": "forge_list_work_orders",
        "description": "List work orders for a project, optionally filtered by status, phase, or assignee.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string"},
                "status": {"type": "string"},
                "phase": {"type": "integer"},
                "assignee": {"type": "string"},
            },
        },
    },
    {
        "name": "forge_get_work_order",
        "description": "Get a work order with linked requirements, blueprint context, and execution log.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string"},
                "wo_id": {"type": "string"},
            },
            "required": ["wo_id"],
        },
    },
    {
        "name": "forge_get_next_work_order",
        "description": "Get the next ready work order by phase and order with packed context. Set claim=true to move it to in_progress.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string"},
                "assignee": {"type": "string"},
                "claim": {"type": "boolean", "description": "If true, transition the returned work order from ready to in_progress."},
            },
        },
    },
    {
        "name": "forge_update_work_order_status",
        "description": "Transition a work order status via the status machine (backlog, ready, in_progress, in_review, done, blocked).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string"},
                "wo_id": {"type": "string"},
                "status": {"type": "string"},
                "reason": {"type": "string"},
            },
            "required": ["wo_id", "status"],
        },
    },
    {
        "name": "forge_append_execution_log",
        "description": "Append a timestamped entry to the work order execution log in the vault.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string"},
                "wo_id": {"type": "string"},
                "message": {"type": "string"},
            },
            "required": ["wo_id", "message"],
        },
    },
    {
        "name": "forge_search_context",
        "description": "Search vault entities, ingested specs, and indexed code symbols by keyword.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string"},
                "query": {"type": "string"},
                "limit": {"type": "integer"},
            },
            "required": ["query"],
        },
    },
    {
        "name": "forge_lint_and_reindex",
        "description": "Reindex the project vault into the knowledge graph and return lint issues, orphan work orders, and graph counts.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string"},
            },
        },
    },
    {
        "name": "forge_report_assumption",
        "description": "Create a deterministic assumption or open-question alert on the project.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string"},
                "wo_id": {"type": "string"},
                "message": {"type": "string"},
                "severity": {"type": "string"},
            },
            "required": ["message"],
        },
    },
]


def _wo_dict(v) -> dict[str, Any]:
    return {
        "id": v.id,
        "title": v.title,
        "status": v.status,
        "phase": v.phase,
        "order": v.order,
        "assignees": v.assignees,
        "traces_to": v.traces_to,
        "path": v.path,
    }


def _read_execution_log(project_id: str, wo_id: str) -> str | None:
    if not SAFE_WO_ID_RE.match(wo_id):
        return None
    log_path = project_path(project_id) / ".forge-meta" / "execution" / f"{wo_id}.log.md"
    if log_path.exists():
        return read_text(log_path)
    return None


def _require_project_id(arguments: dict[str, Any], default_project: str | None) -> str:
    project_id = arguments.get("project_id") or default_project
    if not project_id:
        raise ValueError(
            "project_id is required (pass project_id argument or start server with --project)"
        )
    return validate_project_id(str(project_id))


async def dispatch_tool(
    session: AsyncSession,
    name: str,
    arguments: dict[str, Any],
    *,
    default_project: str | None = None,
    actor: str = "mcp",
) -> Any:
    if name == "forge_list_projects":
        db_projects = await gq.list_projects(session)
        known = {p.id for p in db_projects}
        rows = [
            {
                "id": p.id,
                "name": p.name,
                "path": str(project_path(p.id)),
                "updated_at": p.updated_at.isoformat() if p.updated_at else None,
            }
            for p in db_projects
        ]
        projects_dir = get_settings().projects_dir
        if projects_dir.exists():
            for d in sorted(projects_dir.iterdir()):
                if d.is_dir() and d.name not in known and (d / "forge.yaml").exists():
                    rows.append(
                        {"id": d.name, "name": d.name, "path": str(d), "updated_at": None}
                    )
        return rows

    if name == "forge_create_project":
        project_id = _require_project_id(arguments, default_project)
        display_name = arguments.get("name")
        with_sample = bool(arguments.get("with_sample", False))
        force = bool(arguments.get("force", False))
        from_template = arguments.get("from_template")
        try:
            if from_template:
                root = init_from_template(
                    project_id, str(from_template), name=display_name, force=force
                )
            else:
                root = init_project(
                    project_id, name=display_name, with_sample=with_sample, force=force
                )
        except TemplateError as e:
            raise ValueError(f"{e.code}: {e.message}") from e
        config = load_project_config(root)
        proj = await ensure_project_row(
            session,
            project_id,
            name=(config.get("project") or {}).get("name") or project_id,
            config=config,
        )
        summary = await reindex_project(session, project_id)
        await record_audit(
            session,
            project_id=project_id,
            action="project.create",
            actor=actor,
            data={"with_sample": with_sample, "from_template": from_template},
        )
        await session.commit()
        return {
            "id": proj.id,
            "name": proj.name,
            "path": str(root),
            "entities_upserted": summary.entities_upserted,
            "edges_created": summary.edges_created,
        }

    project_id = _require_project_id(arguments, default_project)

    if name == "forge_get_project_status":
        root = project_path(project_id)
        if not root.exists():
            raise ValueError(f"Project vault not found: {project_id}")
        proj = await gq.get_project(session, project_id)
        counts = await gq.entity_counts(session, project_id)
        wos = await list_work_orders(session, project_id)
        by_status: dict[str, int] = {}
        for w in wos:
            by_status[w.status] = by_status.get(w.status, 0) + 1
        nxt = await get_next_ready(session, project_id)
        alerts = await gq.list_alerts(session, project_id, status="open")
        repos = await list_repos(session, project_id)
        issues = lint_vault(root)
        return {
            "project_id": project_id,
            "name": proj.name if proj else project_id,
            "path": str(root),
            "entity_counts": counts,
            "work_orders_total": len(wos),
            "work_orders_by_status": by_status,
            "next_ready": _wo_dict(nxt) if nxt else None,
            "open_alerts_count": len(alerts),
            "open_alerts": [
                {
                    "id": str(a.id),
                    "severity": a.severity,
                    "kind": a.kind,
                    "message": a.message,
                }
                for a in alerts[:20]
            ],
            "lint_errors": sum(1 for i in issues if i.severity == "error"),
            "lint_warnings": sum(1 for i in issues if i.severity == "warn"),
            "repos": [
                {
                    "name": r.name,
                    "url": r.url,
                    "status": r.status,
                    "files": r.file_count,
                    "symbols": r.symbol_count,
                }
                for r in repos
            ],
        }

    if name == "forge_ingest_spec":
        source_path = arguments["source_path"]
        target_dir = arguments.get("target_dir") or "artifacts/spec"
        try:
            summary = await ingest_spec(
                session,
                project_id,
                source_path,
                target_dir=str(target_dir),
                actor=actor,
            )
        except IngestError as e:
            raise ValueError(f"{e.code}: {e.message}") from e
        return {
            "project_id": summary.project_id,
            "source_path": summary.source_path,
            "target_dir": summary.target_dir,
            "files_copied": summary.files_copied,
            "entities_upserted": summary.entities_upserted,
        }

    if name == "forge_list_entities":
        limit = int(arguments.get("limit") or 100)
        ents = await gq.list_entities(
            session,
            project_id,
            type=arguments.get("type"),
            q=arguments.get("query"),
            limit=limit,
        )
        return [
            {
                "type": e.type,
                "external_key": e.external_key,
                "title": e.title,
                "path": e.path,
                "version": e.version,
            }
            for e in ents
        ]

    if name == "forge_get_entity":
        key = arguments.get("key")
        rel_path = arguments.get("path")
        include_neighbors = bool(arguments.get("include_neighbors", True))
        if not key and not rel_path:
            raise ValueError("Either 'key' or 'path' is required")
        root = project_path(project_id)
        ent = await gq.get_entity_by_key(session, project_id, str(key)) if key else None
        if ent is None and rel_path:
            target = safe_resolve(root, str(rel_path))
            if not target.exists() or not target.is_file():
                raise ValueError(f"Vault file not found: {rel_path}")
            return {
                "type": "file",
                "external_key": None,
                "path": str(target.relative_to(root)),
                "content": read_text(target),
                "neighbors": [],
            }
        if ent is None:
            raise ValueError(f"Entity not found: {key}")
        content = ent.body_md
        if ent.path:
            try:
                file_path = safe_resolve(root, ent.path)
                if file_path.exists() and file_path.is_file():
                    content = read_text(file_path)
            except ValueError:
                pass
        neigh_list = []
        if include_neighbors:
            neigh = await gq.neighbors(session, project_id, ent.id, depth=1)
            neigh_list = [
                {
                    "direction": n.direction,
                    "edge_type": n.edge_type,
                    "type": n.entity.type,
                    "external_key": n.entity.external_key,
                    "title": n.entity.title,
                }
                for n in neigh
            ]
        return {
            "type": ent.type,
            "external_key": ent.external_key,
            "title": ent.title,
            "path": ent.path,
            "version": ent.version,
            "data": ent.data,
            "body_md": ent.body_md,
            "content": content,
            "neighbors": neigh_list,
        }

    if name == "forge_write_doc":
        rel_path = str(arguments["path"]).strip()
        content = str(arguments["content"])
        if not rel_path:
            raise ValueError("path is required")
        root = project_path(project_id)
        if not root.exists():
            raise ValueError(f"Project vault not found: {project_id}")
        dest = safe_resolve(root, rel_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        write_text_atomic(dest, content if content.endswith("\n") else content + "\n")
        rel_norm = str(dest.relative_to(root))
        summary = await reindex_project(session, project_id)
        await record_audit(
            session,
            project_id=project_id,
            action="doc.write",
            actor=actor,
            data={"path": rel_norm},
        )
        await session.commit()
        file_issues = [
            {"code": i.code, "severity": i.severity, "message": i.message}
            for i in lint_vault(root)
            if i.path == rel_norm
        ]
        return {
            "ok": True,
            "path": rel_norm,
            "entities_upserted": summary.entities_upserted,
            "edges_created": summary.edges_created,
            "lint_issues": file_issues,
        }

    if name == "forge_create_work_order":
        try:
            wo = await create_work_order(
                session,
                project_id,
                title=str(arguments["title"]),
                wo_id=arguments.get("wo_id"),
                status=str(arguments.get("status") or "ready"),
                phase=int(arguments.get("phase") or 1),
                order=int(arguments["order"]) if arguments.get("order") is not None else None,
                assignees=list(arguments.get("assignees") or []),
                traces_to=list(arguments.get("traces_to") or []),
                summary=str(arguments.get("summary") or ""),
                in_scope=list(arguments.get("in_scope") or []),
                out_of_scope=list(arguments.get("out_of_scope") or []),
                requirements_md=str(arguments.get("requirements_md") or ""),
                blueprints=list(arguments.get("blueprints") or []),
                implementation_plan=list(arguments.get("implementation_plan") or []),
                e2e_tests_md=str(arguments.get("e2e_tests_md") or ""),
                actor=actor,
            )
        except WorkOrderError as e:
            raise ValueError(f"{e.code}: {e.message}") from e
        return {**_wo_dict(wo), "body_md": wo.body_md}

    if name == "forge_list_work_orders":
        items = await list_work_orders(
            session,
            project_id,
            status=arguments.get("status"),
            phase=arguments.get("phase"),
            assignee=arguments.get("assignee"),
        )
        return [_wo_dict(i) for i in items]

    if name == "forge_get_work_order":
        wo_id = arguments["wo_id"]
        wo = await get_work_order(session, project_id, wo_id)
        if wo is None:
            raise ValueError(f"Work order not found: {wo_id}")
        seeds = [wo.id, *wo.traces_to]
        context = await pack_context(session, project_id, seeds, depth=2)
        return {
            **_wo_dict(wo),
            "body_md": wo.body_md,
            "context": context,
            "execution_log": _read_execution_log(project_id, wo.id),
        }

    if name == "forge_get_next_work_order":
        wo = await get_next_ready(session, project_id, assignee=arguments.get("assignee"))
        if wo is None:
            return None
        if arguments.get("claim"):
            try:
                wo = await update_status(
                    session,
                    project_id,
                    wo.id,
                    "in_progress",
                    actor=actor,
                    reason="claimed via forge_get_next_work_order",
                )
            except WorkOrderError as e:
                raise ValueError(f"{e.code}: {e.message}") from e
        seeds = [wo.id, *wo.traces_to]
        context = await pack_context(session, project_id, seeds, depth=2)
        return {
            **_wo_dict(wo),
            "body_md": wo.body_md,
            "context": context,
            "execution_log": _read_execution_log(project_id, wo.id),
        }

    if name == "forge_update_work_order_status":
        try:
            wo = await update_status(
                session,
                project_id,
                arguments["wo_id"],
                arguments["status"],
                actor=actor,
                reason=arguments.get("reason"),
            )
        except WorkOrderError as e:
            raise ValueError(f"{e.code}: {e.message}") from e
        return _wo_dict(wo)

    if name == "forge_search_context":
        q = arguments["query"]
        limit = int(arguments.get("limit") or 8)
        return await hybrid_search(session, project_id, q, limit=limit)

    if name == "forge_lint_and_reindex":
        root = project_path(project_id)
        if not root.exists():
            raise ValueError(f"Project vault not found: {project_id}")
        summary = await reindex_project(session, project_id)
        issues = lint_vault(root)
        orphans = await gq.orphan_work_orders(session, project_id)
        return {
            "project_id": summary.project_id,
            "entities_upserted": summary.entities_upserted,
            "entities_deleted": summary.entities_deleted,
            "edges_created": summary.edges_created,
            "orphans": [o.external_key for o in orphans],
            "warnings": summary.warnings,
            "lint_issues": [
                {
                    "code": i.code,
                    "severity": i.severity,
                    "path": i.path,
                    "message": i.message,
                    "entity_key": i.entity_key,
                }
                for i in issues
            ],
        }

    if name == "forge_append_execution_log":
        wo_id = str(arguments["wo_id"]).strip()
        if not SAFE_WO_ID_RE.match(wo_id):
            raise ValueError(f"Invalid wo_id '{wo_id}'")
        message = str(arguments["message"])
        root = project_path(project_id)
        if not root.exists():
            raise ValueError(f"Project vault not found: {project_id}")
        log_dir = root / ".forge-meta" / "execution"
        log_dir.mkdir(parents=True, exist_ok=True)
        log_path = safe_resolve(log_dir, f"{wo_id}.log.md")
        stamp = datetime.now(timezone.utc).isoformat()
        entry = f"\n## {stamp}\n\n{message.strip()}\n"
        if log_path.exists():
            existing = read_text(log_path)
            write_text_atomic(log_path, existing + entry)
        else:
            write_text_atomic(log_path, f"# Execution log — {wo_id}\n{entry}")
        await record_audit(
            session,
            project_id=project_id,
            action="wo.execution_log",
            actor=actor,
            entity_key=wo_id,
            data={"path": str(log_path.relative_to(root))},
        )
        await session.commit()
        return {"ok": True, "path": str(log_path.relative_to(root))}

    if name == "forge_report_assumption":
        message = str(arguments["message"]).strip()
        if not message:
            raise ValueError("message is required")
        severity = str(arguments.get("severity") or "warn")
        wo_id = arguments.get("wo_id")
        digest = hashlib.sha256(message.encode("utf-8")).hexdigest()[:12]
        fp = f"assumption:{wo_id or 'project'}:{digest}"
        session.add(
            Alert(
                id=uuid.uuid4(),
                project_id=project_id,
                severity=severity,
                kind="assumption",
                message=message,
                fingerprint=fp,
                data={"wo_id": wo_id},
                status="open",
            )
        )
        await record_audit(
            session,
            project_id=project_id,
            action="assumption.reported",
            actor=actor,
            entity_key=wo_id,
            data={"message": message},
        )
        await session.commit()
        return {"ok": True, "fingerprint": fp}

    raise ValueError(f"Unknown tool: {name}")
