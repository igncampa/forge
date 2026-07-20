from __future__ import annotations

import re
import uuid
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from forge.db.models import FeedbackItem, Theme, ThemeEvidence
from forge.services.audit import record_audit


class FeedbackError(Exception):
    def __init__(self, code: str, message: str):
        self.code = code
        self.message = message
        super().__init__(message)


@dataclass
class FeedbackView:
    id: str
    number: int
    external_key: str
    email: str
    content: str
    status: str
    title: str
    created_at: str | None


def _title_from_content(content: str) -> str:
    line = content.strip().splitlines()[0] if content.strip() else "Feedback"
    line = re.sub(r"^#+\s*", "", line).strip()
    return (line[:80] + "…") if len(line) > 80 else line


async def _next_feedback_number(session: AsyncSession, project_id: str) -> int:
    result = await session.execute(
        select(func.max(FeedbackItem.number)).where(FeedbackItem.project_id == project_id)
    )
    current = result.scalar()
    return int(current or 0) + 1


async def _next_theme_number(session: AsyncSession, project_id: str) -> int:
    result = await session.execute(
        select(func.max(Theme.number)).where(Theme.project_id == project_id)
    )
    current = result.scalar()
    return int(current or 0) + 1


async def create_feedback(
    session: AsyncSession,
    project_id: str,
    *,
    end_user_email: str,
    content: str,
    actor: str = "reporting-api",
) -> FeedbackItem:
    if not content or not content.strip():
        raise FeedbackError("invalid", "content is required")
    if not end_user_email or not end_user_email.strip():
        raise FeedbackError("invalid", "end_user_email is required")

    number = await _next_feedback_number(session, project_id)
    item = FeedbackItem(
        id=uuid.uuid4(),
        project_id=project_id,
        number=number,
        end_user_email=end_user_email.strip(),
        content=content.strip(),
        status="new",
        title=_title_from_content(content),
    )
    session.add(item)
    await session.flush()
    await record_audit(
        session,
        project_id=project_id,
        action="feedback.create",
        actor=actor,
        entity_key=f"FB-{number}",
        data={"number": number, "email": end_user_email},
    )
    await session.commit()
    return item


async def list_feedback(
    session: AsyncSession,
    project_id: str,
    *,
    status: str | None = None,
    limit: int = 100,
) -> list[FeedbackItem]:
    stmt = select(FeedbackItem).where(FeedbackItem.project_id == project_id)
    if status:
        stmt = stmt.where(FeedbackItem.status == status)
    stmt = stmt.order_by(FeedbackItem.number.desc()).limit(limit)
    return list((await session.execute(stmt)).scalars().all())


async def get_feedback(
    session: AsyncSession, project_id: str, number: int
) -> FeedbackItem | None:
    return (
        await session.execute(
            select(FeedbackItem).where(
                FeedbackItem.project_id == project_id, FeedbackItem.number == number
            )
        )
    ).scalar_one_or_none()


async def mark_processed(
    session: AsyncSession,
    project_id: str,
    number: int,
    *,
    actor: str = "system",
) -> FeedbackItem:
    item = await get_feedback(session, project_id, number)
    if item is None:
        raise FeedbackError("not_found", f"FB-{number} not found")
    item.status = "processed"
    await record_audit(
        session,
        project_id=project_id,
        action="feedback.processed",
        actor=actor,
        entity_key=f"FB-{number}",
    )
    await session.commit()
    return item


async def create_theme(
    session: AsyncSession,
    project_id: str,
    *,
    title: str,
    theme_type: str = "request",
    priority: str = "medium",
    brief: str = "",
    feature_area: str | None = None,
    actor: str = "system",
) -> Theme:
    number = await _next_theme_number(session, project_id)
    theme = Theme(
        id=uuid.uuid4(),
        project_id=project_id,
        number=number,
        title=title.strip(),
        theme_type=theme_type,
        priority=priority,
        status="open",
        brief=brief,
        feature_area=feature_area,
        linked_work_orders=[],
    )
    session.add(theme)
    await session.flush()
    await record_audit(
        session,
        project_id=project_id,
        action="theme.create",
        actor=actor,
        entity_key=f"TH-{number}",
        data={"title": title},
    )
    await session.commit()
    return theme


async def list_themes(
    session: AsyncSession, project_id: str, *, status: str | None = None
) -> list[Theme]:
    stmt = select(Theme).where(Theme.project_id == project_id)
    if status:
        stmt = stmt.where(Theme.status == status)
    stmt = stmt.order_by(Theme.number.desc())
    return list((await session.execute(stmt)).scalars().all())


async def get_theme(session: AsyncSession, project_id: str, theme_id: uuid.UUID) -> Theme | None:
    return (
        await session.execute(
            select(Theme).where(Theme.project_id == project_id, Theme.id == theme_id)
        )
    ).scalar_one_or_none()


async def link_feedback_to_theme(
    session: AsyncSession,
    project_id: str,
    *,
    theme_id: uuid.UUID,
    feedback_number: int,
    quote: str = "",
    mark_feedback_processed: bool = True,
    actor: str = "system",
) -> ThemeEvidence:
    theme = await get_theme(session, project_id, theme_id)
    if theme is None:
        raise FeedbackError("not_found", "Theme not found")
    item = await get_feedback(session, project_id, feedback_number)
    if item is None:
        raise FeedbackError("not_found", f"FB-{feedback_number} not found")

    quote_text = quote.strip() or item.content[:280]
    evidence = ThemeEvidence(
        id=uuid.uuid4(),
        theme_id=theme.id,
        feedback_id=item.id,
        quote=quote_text,
    )
    session.add(evidence)
    if mark_feedback_processed:
        item.status = "processed"
    await record_audit(
        session,
        project_id=project_id,
        action="theme.link_feedback",
        actor=actor,
        entity_key=f"TH-{theme.number}",
        data={"feedback": f"FB-{feedback_number}"},
    )
    await session.commit()
    return evidence


async def link_theme_work_order(
    session: AsyncSession,
    project_id: str,
    theme_id: uuid.UUID,
    wo_id: str,
    *,
    actor: str = "system",
) -> Theme:
    theme = await get_theme(session, project_id, theme_id)
    if theme is None:
        raise FeedbackError("not_found", "Theme not found")
    linked = list(theme.linked_work_orders or [])
    if wo_id not in linked:
        linked.append(wo_id)
        theme.linked_work_orders = linked
    await record_audit(
        session,
        project_id=project_id,
        action="theme.link_wo",
        actor=actor,
        entity_key=f"TH-{theme.number}",
        data={"wo_id": wo_id},
    )
    await session.commit()
    return theme


async def list_theme_evidence(
    session: AsyncSession, theme_id: uuid.UUID
) -> list[ThemeEvidence]:
    return list(
        (
            await session.execute(
                select(ThemeEvidence).where(ThemeEvidence.theme_id == theme_id)
            )
        )
        .scalars()
        .all()
    )


def feedback_to_view(item: FeedbackItem) -> FeedbackView:
    return FeedbackView(
        id=str(item.id),
        number=item.number,
        external_key=f"FB-{item.number}",
        email=item.end_user_email,
        content=item.content,
        status=item.status,
        title=item.title,
        created_at=item.created_at.isoformat() if item.created_at else None,
    )
