from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from forge.db.models import AuditEvent


async def record_audit(
    session: AsyncSession,
    *,
    project_id: str,
    action: str,
    actor: str = "system",
    entity_key: str | None = None,
    data: dict[str, Any] | None = None,
) -> AuditEvent:
    event = AuditEvent(
        id=uuid.uuid4(),
        project_id=project_id,
        actor=actor,
        action=action,
        entity_key=entity_key,
        data=data or {},
    )
    session.add(event)
    await session.flush()
    return event
