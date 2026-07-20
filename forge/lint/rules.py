from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import frontmatter
import yaml

from forge.graph.schema import WO_STATUSES
from forge.vault.parser import AC_RE, REQ_HEADING_RE

WO_REQUIRED_SECTIONS = [
    "Summary",
    "In Scope",
    "Out of Scope",
    "Requirements",
    "Blueprints",
    "Implementation Plan",
    "E2E Acceptance Tests",
]

FRD_SECTIONS = ["Overview", "Terminology", "Requirements"]


@dataclass
class LintIssue:
    code: str
    severity: str  # error | warn | info
    path: str
    message: str
    entity_key: str | None = None


def lint_vault(root: Path) -> list[LintIssue]:
    issues: list[LintIssue] = []
    config: dict = {}
    forge_yaml = root / "forge.yaml"
    if forge_yaml.exists():
        config = yaml.safe_load(forge_yaml.read_text(encoding="utf-8")) or {}
    policies = config.get("policies") or {}
    require_trace = bool(policies.get("require_wo_trace"))
    warn_orphan = policies.get("warn_on_orphan", True)

    # FRDs
    req_dir = root / "requirements"
    if req_dir.is_dir():
        for path in sorted(req_dir.rglob("*.md")):
            if path.name == ".gitkeep":
                continue
            rel = str(path.relative_to(root))
            post = frontmatter.loads(path.read_text(encoding="utf-8"))
            content = post.content
            for sec in FRD_SECTIONS:
                if not re.search(rf"^##\s+{re.escape(sec)}\s*$", content, re.MULTILINE):
                    issues.append(
                        LintIssue(
                            code="FRD_SECTIONS",
                            severity="warn",
                            path=rel,
                            message=f"Missing section '## {sec}'",
                            entity_key=str(post.get("id") or path.stem),
                        )
                    )
            for m in REQ_HEADING_RE.finditer(content):
                pass  # format ok if matched
            # find bad REQ-like headings
            for line in content.splitlines():
                if line.startswith("### ") and "REQ-" in line and not REQ_HEADING_RE.match(line):
                    issues.append(
                        LintIssue(
                            code="REQ_FORMAT",
                            severity="error",
                            path=rel,
                            message=f"Invalid REQ heading format: {line}",
                        )
                    )
            for m in AC_RE.finditer(content):
                text = m.group(2)
                if not re.search(r"\b(shall|should|may)\b", text, re.IGNORECASE):
                    issues.append(
                        LintIssue(
                            code="AC_SHALL",
                            severity="warn",
                            path=rel,
                            message=f"{m.group(1)} should use shall/should/may",
                            entity_key=m.group(1),
                        )
                    )
            # invalid AC lines that look like AC but don't match
            for line in content.splitlines():
                stripped = line.strip()
                if re.match(r"^(?:[-*]\s+)?AC-", stripped) and not AC_RE.match(stripped):
                    issues.append(
                        LintIssue(
                            code="AC_FORMAT",
                            severity="error",
                            path=rel,
                            message=f"Invalid AC format: {stripped}",
                        )
                    )

    # Blueprints
    bp_root = root / "blueprints"
    if bp_root.is_dir():
        for path in sorted(bp_root.rglob("*.md")):
            rel = str(path.relative_to(root))
            post = frontmatter.loads(path.read_text(encoding="utf-8"))
            content = post.content
            if not re.search(
                r"^##\s+(Feature Summary|Foundation Summary|Capability Summary)\s*$",
                content,
                re.MULTILINE,
            ):
                issues.append(
                    LintIssue(
                        code="BP_SUMMARY",
                        severity="warn",
                        path=rel,
                        message="Missing Feature/Foundation/Capability Summary section",
                        entity_key=str(post.get("id") or path.stem),
                    )
                )

    # Work orders
    wo_root = root / "work-orders"
    if wo_root.is_dir():
        for path in sorted(wo_root.rglob("*.md")):
            if path.name == ".gitkeep":
                continue
            rel = str(path.relative_to(root))
            post = frontmatter.loads(path.read_text(encoding="utf-8"))
            wo_key = str(post.get("id") or path.stem)
            status = str(post.get("status") or "backlog")
            if status not in WO_STATUSES:
                issues.append(
                    LintIssue(
                        code="WO_STATUS",
                        severity="error",
                        path=rel,
                        message=f"Invalid status '{status}'",
                        entity_key=wo_key,
                    )
                )
            content = post.content
            for sec in WO_REQUIRED_SECTIONS:
                if not re.search(rf"^##\s+{re.escape(sec)}\s*$", content, re.MULTILINE):
                    issues.append(
                        LintIssue(
                            code="WO_SECTIONS",
                            severity="error",
                            path=rel,
                            message=f"Missing section '## {sec}'",
                            entity_key=wo_key,
                        )
                    )
            traces = post.get("traces_to") or []
            if not traces:
                severity = "error" if require_trace else ("warn" if warn_orphan else "info")
                issues.append(
                    LintIssue(
                        code="WO_TRACE",
                        severity=severity,
                        path=rel,
                        message="Work order has no traces_to links",
                        entity_key=wo_key,
                    )
                )

    return issues
