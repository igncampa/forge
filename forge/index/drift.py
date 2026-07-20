from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from forge.db.models import Alert, CodeSymbol, Entity, Edge
from forge.services.audit import record_audit


@dataclass
class DriftFinding:
    check: str
    severity: str  # error | warn | info
    message: str
    entity_key: str | None = None
    data: dict = field(default_factory=dict)

    @property
    def fingerprint(self) -> str:
        return f"drift:{self.check}:{self.entity_key or ''}:{self.data.get('detail', '')}"


@dataclass
class DriftReport:
    project_id: str
    findings: list[DriftFinding] = field(default_factory=list)
    alerts_opened: int = 0
    alerts_resolved: int = 0

    @property
    def error_count(self) -> int:
        return sum(1 for f in self.findings if f.severity == "error")

    @property
    def warn_count(self) -> int:
        return sum(1 for f in self.findings if f.severity == "warn")


async def scan_drift(session: AsyncSession, project_id: str, *, actor: str = "system") -> DriftReport:
    report = DriftReport(project_id=project_id)
    report.findings.extend(await _component_missing(session, project_id))
    report.findings.extend(await _orphan_work_orders(session, project_id))
    report.findings.extend(await _stale_traces(session, project_id))
    report.findings.extend(await _req_without_wo(session, project_id))

    opened, resolved = await _sync_drift_alerts(session, project_id, report.findings)
    report.alerts_opened = opened
    report.alerts_resolved = resolved
    await record_audit(
        session,
        project_id=project_id,
        action="drift.scan",
        actor=actor,
        data={
            "findings": len(report.findings),
            "errors": report.error_count,
            "warns": report.warn_count,
            "opened": opened,
            "resolved": resolved,
        },
    )
    await session.commit()
    return report


async def _component_missing(session: AsyncSession, project_id: str) -> list[DriftFinding]:
    bps = (
        await session.execute(
            select(Entity).where(
                Entity.project_id == project_id,
                Entity.type.in_(["feature_blueprint", "foundation_blueprint"]),
            )
        )
    ).scalars().all()
    symbols = (
        await session.execute(
            select(CodeSymbol.name).where(CodeSymbol.project_id == project_id)
        )
    ).scalars().all()
    symbol_set = {s for s in symbols}
    symbol_set_ci = {s.lower() for s in symbols}

    findings: list[DriftFinding] = []
    # If no code indexed, skip component_missing (avoid noise)
    if not symbol_set:
        return findings

    for bp in bps:
        components = (bp.data or {}).get("components") or []
        for comp in components:
            name = (comp or {}).get("name")
            if not name:
                continue
            if name in symbol_set or name.lower() in symbol_set_ci:
                continue
            findings.append(
                DriftFinding(
                    check="component_missing",
                    severity="warn",
                    message=f"Blueprint component `{name}` not found in code index",
                    entity_key=bp.external_key,
                    data={"detail": name, "component": name, "blueprint": bp.external_key},
                )
            )
    return findings


async def _orphan_work_orders(session: AsyncSession, project_id: str) -> list[DriftFinding]:
    wos = (
        await session.execute(
            select(Entity).where(Entity.project_id == project_id, Entity.type == "work_order")
        )
    ).scalars().all()
    findings: list[DriftFinding] = []
    for wo in wos:
        edge = (
            await session.execute(
                select(Edge).where(
                    Edge.project_id == project_id,
                    Edge.src_id == wo.id,
                    Edge.type == "TRACES_TO",
                )
            )
        ).scalars().first()
        if edge is None:
            findings.append(
                DriftFinding(
                    check="orphan_wo",
                    severity="warn",
                    message=f"Work order {wo.external_key} has no TRACES_TO edges",
                    entity_key=wo.external_key,
                    data={"detail": "no_traces"},
                )
            )
    return findings


async def _stale_traces(session: AsyncSession, project_id: str) -> list[DriftFinding]:
    wos = (
        await session.execute(
            select(Entity).where(Entity.project_id == project_id, Entity.type == "work_order")
        )
    ).scalars().all()
    keys = {
        e.external_key
        for e in (
            await session.execute(select(Entity).where(Entity.project_id == project_id))
        ).scalars().all()
    }
    findings: list[DriftFinding] = []
    for wo in wos:
        for ref in (wo.data or {}).get("traces_to") or []:
            if ref not in keys:
                findings.append(
                    DriftFinding(
                        check="wo_stale_trace",
                        severity="error",
                        message=f"{wo.external_key} traces_to missing entity `{ref}`",
                        entity_key=wo.external_key,
                        data={"detail": ref, "ref": ref},
                    )
                )
    return findings


async def _req_without_wo(session: AsyncSession, project_id: str) -> list[DriftFinding]:
    reqs = (
        await session.execute(
            select(Entity).where(Entity.project_id == project_id, Entity.type == "requirement")
        )
    ).scalars().all()
    wos = (
        await session.execute(
            select(Entity).where(Entity.project_id == project_id, Entity.type == "work_order")
        )
    ).scalars().all()
    covered: set[str] = set()
    for wo in wos:
        for ref in (wo.data or {}).get("traces_to") or []:
            covered.add(ref)

    findings: list[DriftFinding] = []
    for req in reqs:
        if req.external_key not in covered:
            findings.append(
                DriftFinding(
                    check="req_without_wo",
                    severity="info",
                    message=f"Requirement {req.external_key} has no work order tracing to it",
                    entity_key=req.external_key,
                    data={"detail": "uncovered"},
                )
            )
    return findings


async def _sync_drift_alerts(
    session: AsyncSession, project_id: str, findings: list[DriftFinding]
) -> tuple[int, int]:
    existing = (
        await session.execute(
            select(Alert).where(
                Alert.project_id == project_id,
                Alert.kind == "drift",
                Alert.status == "open",
            )
        )
    ).scalars().all()
    by_fp = {a.fingerprint: a for a in existing}
    new_fps = {f.fingerprint for f in findings}
    opened = 0
    for f in findings:
        if f.fingerprint in by_fp:
            alert = by_fp[f.fingerprint]
            alert.message = f.message
            alert.severity = f.severity
            alert.data = {"check": f.check, **f.data}
            continue
        session.add(
            Alert(
                id=uuid.uuid4(),
                project_id=project_id,
                severity=f.severity,
                kind="drift",
                message=f.message,
                fingerprint=f.fingerprint,
                data={"check": f.check, **f.data},
                status="open",
            )
        )
        opened += 1

    resolved = 0
    for alert in existing:
        if alert.fingerprint not in new_fps:
            alert.status = "resolved"
            alert.resolved_at = datetime.now(timezone.utc)
            resolved += 1
    await session.flush()
    return opened, resolved
