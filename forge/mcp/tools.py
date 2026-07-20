from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from forge.agents.context import pack_context
from forge.db.models import Alert
from forge.services.audit import record_audit
from forge.services.work_orders import (
    WorkOrderError,
    get_next_ready,
    get_work_order,
    list_work_orders,
    update_status,
)
from forge.index.search import hybrid_search
from forge.vault.io import write_text_atomic
from forge.vault.paths import project_path


TOOL_DEFS = [
    {
        "name": "forge_list_work_orders",
        "description": "List work orders for a project, optionally filtered by status/phase/assignee.",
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
        "description": "Get a work order with linked requirements/blueprint context.",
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
        "description": "Get the next Ready work order by phase/order.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string"},
                "assignee": {"type": "string"},
            },
        },
    },
    {
        "name": "forge_update_work_order_status",
        "description": "Update work order status via the status machine.",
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
        "name": "forge_search_context",
        "description": "Search vault entities by keyword (title/body/key).",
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
        "name": "forge_append_execution_log",
        "description": "Append a message to the work order execution log in the vault.",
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
        "name": "forge_report_assumption",
        "description": "Create an assumption/open-question alert on the project.",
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


async def dispatch_tool(
    session: AsyncSession,
    name: str,
    arguments: dict[str, Any],
    *,
    default_project: str,
    actor: str = "mcp",
) -> Any:
    project_id = arguments.get("project_id") or default_project
    if not project_id:
        raise ValueError("project_id is required (arg or default)")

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
        return {**_wo_dict(wo), "body_md": wo.body_md, "context": context}

    if name == "forge_get_next_work_order":
        wo = await get_next_ready(session, project_id, assignee=arguments.get("assignee"))
        if wo is None:
            return None
        seeds = [wo.id, *wo.traces_to]
        context = await pack_context(session, project_id, seeds, depth=2)
        return {**_wo_dict(wo), "body_md": wo.body_md, "context": context}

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

    if name == "forge_append_execution_log":
        wo_id = arguments["wo_id"]
        message = arguments["message"]
        root = project_path(project_id)
        log_dir = root / ".forge-meta" / "execution"
        log_dir.mkdir(parents=True, exist_ok=True)
        log_path = log_dir / f"{wo_id}.log.md"
        stamp = datetime.now(timezone.utc).isoformat()
        line = f"\n## {stamp}\n\n{message.strip()}\n"
        if log_path.exists():
            log_path.write_text(log_path.read_text(encoding="utf-8") + line, encoding="utf-8")
        else:
            write_text_atomic(log_path, f"# Execution log — {wo_id}\n{line}")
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
        message = arguments["message"]
        severity = arguments.get("severity") or "warn"
        wo_id = arguments.get("wo_id")
        fp = f"assumption:{wo_id or 'project'}:{hash(message) & 0xFFFFFFFF:x}"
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
