from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import frontmatter
import yaml

from forge.graph.schema import WO_STATUSES

REQ_HEADING_RE = re.compile(r"^###\s+(REQ-[A-Z0-9]+-\d+):\s*(.+)$", re.MULTILINE)
AC_RE = re.compile(r"^(?:[-*]\s+)?(AC-[A-Z0-9]+-\d+\.\d+):\s*(.+)$", re.MULTILINE)
COMPONENT_FENCE_RE = re.compile(r"```component\s*\n(.*?)```", re.DOTALL | re.IGNORECASE)
MODEL_FENCE_RE = re.compile(r"```model\s*\n(.*?)```", re.DOTALL | re.IGNORECASE)
HASH_MENTION_RE = re.compile(r"#([A-Za-z_][A-Za-z0-9_]*)")
AT_MENTION_RE = re.compile(r"@([A-Za-z0-9_./-]+[A-Za-z0-9_])")
WO_FILE_RE = re.compile(r"WO-(\d+)", re.IGNORECASE)


@dataclass
class ParsedEntity:
    type: str
    external_key: str
    path: str
    title: str
    body_md: str
    data: dict = field(default_factory=dict)


@dataclass
class ParsedEdge:
    """src/dst as (type_hint or '*', external_key). type_hint '*' means resolve by key only."""

    src_key: tuple[str, str]
    dst_key: tuple[str, str]
    type: str
    data: dict = field(default_factory=dict)


@dataclass
class ParseResult:
    entities: list[ParsedEntity] = field(default_factory=list)
    edges: list[ParsedEdge] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def parse_vault(root: Path) -> ParseResult:
    result = ParseResult()
    if not root.exists():
        result.warnings.append(f"Vault root missing: {root}")
        return result

    config = {}
    forge_yaml = root / "forge.yaml"
    if forge_yaml.exists():
        config = yaml.safe_load(forge_yaml.read_text(encoding="utf-8")) or {}

    # Phases from config
    phases = (config.get("work_orders") or {}).get("phases") or []
    for ph in phases:
        pid = ph.get("id")
        if pid is None:
            continue
        key = f"PHASE-{pid}"
        result.entities.append(
            ParsedEntity(
                type="phase",
                external_key=key,
                path="forge.yaml",
                title=str(ph.get("name") or key),
                body_md="",
                data={"phase_id": pid, "name": ph.get("name")},
            )
        )

    # Overview docs
    overview = root / "overview"
    if overview.is_dir():
        for path in sorted(overview.glob("*.md")):
            post = frontmatter.loads(path.read_text(encoding="utf-8"))
            stem = path.stem
            key = str(post.get("id") or stem)
            title = str(post.get("title") or stem.replace("-", " ").title())
            result.entities.append(
                ParsedEntity(
                    type="overview_doc",
                    external_key=key,
                    path=str(path.relative_to(root)),
                    title=title,
                    body_md=post.content,
                    data=dict(post.metadata),
                )
            )

    # Requirements / FRDs
    req_dir = root / "requirements"
    if req_dir.is_dir():
        for path in sorted(req_dir.rglob("*.md")):
            if path.name == ".gitkeep":
                continue
            _parse_frd(root, path, result)

    # Blueprints
    bp_root = root / "blueprints"
    if bp_root.is_dir():
        foundation = bp_root / "foundation"
        if foundation.is_dir():
            for path in sorted(foundation.rglob("*.md")):
                _parse_blueprint(root, path, result, default_type="foundation_blueprint", key_prefix="BP-G")
        features = bp_root / "features"
        if features.is_dir():
            for path in sorted(features.rglob("*.md")):
                _parse_blueprint(root, path, result, default_type="feature_blueprint", key_prefix="BP-F")
        # any other md under blueprints
        for path in sorted(bp_root.rglob("*.md")):
            rel = path.relative_to(bp_root)
            if rel.parts and rel.parts[0] in {"foundation", "features"}:
                continue
            _parse_blueprint(root, path, result, default_type="feature_blueprint", key_prefix="BP-X")

    # Work orders
    wo_root = root / "work-orders"
    if wo_root.is_dir():
        for path in sorted(wo_root.rglob("*.md")):
            if path.name == ".gitkeep":
                continue
            _parse_work_order(root, path, result)

    # Artifacts (index text/markdown content so ingested specs are searchable)
    text_artifact_exts = {".md", ".txt", ".yaml", ".yml", ".json"}
    art = root / "artifacts"
    if art.is_dir():
        for path in sorted(art.rglob("*")):
            if path.is_file() and path.name != ".gitkeep":
                rel = str(path.relative_to(root))
                art_rel = path.relative_to(art).with_suffix("")
                slug_parts = [re.sub(r"[^A-Za-z0-9._-]+", "-", p) for p in art_rel.parts]
                key = "ART-" + "-".join(p for p in slug_parts if p)
                body_md = ""
                title = path.name
                if path.suffix.lower() in text_artifact_exts:
                    try:
                        raw_text = path.read_text(encoding="utf-8", errors="replace")
                        body_md = raw_text[:100_000]
                        for line in raw_text.splitlines():
                            if line.startswith("# "):
                                title = line[2:].strip()
                                break
                    except OSError:
                        body_md = ""
                result.entities.append(
                    ParsedEntity(
                        type="artifact",
                        external_key=key,
                        path=rel,
                        title=title,
                        body_md=body_md,
                        data={"filename": path.name},
                    )
                )

    return result


def _parse_frd(root: Path, path: Path, result: ParseResult) -> None:
    text = path.read_text(encoding="utf-8")
    post = frontmatter.loads(text)
    rel = str(path.relative_to(root))
    stem = path.parent.name if path.name.lower() == "frd.md" else path.stem
    frd_key = str(post.get("id") or f"FRD-{stem}")
    title = str(post.get("title") or stem.replace("-", " ").title())
    result.entities.append(
        ParsedEntity(
            type="feature_requirement",
            external_key=frd_key,
            path=rel,
            title=title,
            body_md=post.content,
            data={**dict(post.metadata), "prefix": post.get("prefix")},
        )
    )

    # Split REQs from content
    content = post.content
    matches = list(REQ_HEADING_RE.finditer(content))
    if not matches:
        return

    for i, m in enumerate(matches):
        req_key = m.group(1)
        req_title = m.group(2).strip()
        start = m.start()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(content)
        section = content[start:end].strip()
        result.entities.append(
            ParsedEntity(
                type="requirement",
                external_key=req_key,
                path=rel,
                title=req_title,
                body_md=section,
                data={"frd": frd_key},
            )
        )
        result.edges.append(
            ParsedEdge(
                src_key=("requirement", req_key),
                dst_key=("feature_requirement", frd_key),
                type="PART_OF",
                data={"auto": True},
            )
        )
        for ac in AC_RE.finditer(section):
            ac_key = ac.group(1)
            ac_text = ac.group(2).strip()
            result.entities.append(
                ParsedEntity(
                    type="acceptance_criterion",
                    external_key=ac_key,
                    path=rel,
                    title=ac_text[:120],
                    body_md=ac_text,
                    data={"requirement": req_key},
                )
            )
            result.edges.append(
                ParsedEdge(
                    src_key=("acceptance_criterion", ac_key),
                    dst_key=("requirement", req_key),
                    type="PART_OF",
                    data={"auto": True},
                )
            )


def _parse_component_block(block: str) -> dict:
    data: dict = {"raw": block.strip()}
    name_m = re.search(r"^name:\s*(.+)$", block, re.MULTILINE)
    container_m = re.search(r"^container:\s*(.+)$", block, re.MULTILINE)
    if name_m:
        data["name"] = name_m.group(1).strip()
    if container_m:
        data["container"] = container_m.group(1).strip()
    responsibilities = re.findall(r"^\s+-\s+(.+)$", block, re.MULTILINE)
    if responsibilities:
        data["responsibilities"] = responsibilities
    return data


def _parse_blueprint(
    root: Path,
    path: Path,
    result: ParseResult,
    *,
    default_type: str,
    key_prefix: str,
) -> None:
    text = path.read_text(encoding="utf-8")
    post = frontmatter.loads(text)
    rel = str(path.relative_to(root))
    stem = path.stem
    meta_type = post.get("type")
    etype = str(meta_type) if meta_type else default_type
    if etype not in {"foundation_blueprint", "feature_blueprint"}:
        etype = default_type
    key = str(post.get("id") or f"{key_prefix}-{stem}")
    title = str(post.get("title") or stem.replace("-", " ").title())
    content = post.content
    components = [_parse_component_block(b) for b in COMPONENT_FENCE_RE.findall(content)]
    models = [_parse_component_block(b) for b in MODEL_FENCE_RE.findall(content)]  # same shape enough
    hash_mentions = HASH_MENTION_RE.findall(content)
    at_mentions = AT_MENTION_RE.findall(content)

    result.entities.append(
        ParsedEntity(
            type=etype,
            external_key=key,
            path=rel,
            title=title,
            body_md=content,
            data={
                **dict(post.metadata),
                "components": components,
                "models": models,
                "hash_mentions": hash_mentions,
                "at_mentions": at_mentions,
            },
        )
    )

    for ref in post.get("traces_to") or []:
        result.edges.append(
            ParsedEdge(
                src_key=(etype, key),
                dst_key=("*", str(ref)),
                type="TRACES_TO",
                data={"auto": True},
            )
        )
    for mention in at_mentions:
        if mention.startswith("BP-") or mention.startswith("FRD-") or mention.startswith("REQ-"):
            result.edges.append(
                ParsedEdge(
                    src_key=(etype, key),
                    dst_key=("*", mention),
                    type="MENTIONS",
                    data={"auto": True},
                )
            )


def _parse_work_order(root: Path, path: Path, result: ParseResult) -> None:
    text = path.read_text(encoding="utf-8")
    post = frontmatter.loads(text)
    rel = str(path.relative_to(root))
    m = WO_FILE_RE.search(path.stem) or WO_FILE_RE.search(str(post.get("id") or ""))
    if post.get("id"):
        wo_key = str(post.get("id"))
    elif m:
        wo_key = f"WO-{int(m.group(1)):04d}"
    else:
        result.warnings.append(f"Skipping work order without id: {rel}")
        return

    status = str(post.get("status") or "backlog")
    if status not in WO_STATUSES:
        result.warnings.append(f"{rel}: unknown status '{status}'")

    title = ""
    for line in post.content.splitlines():
        if line.startswith("# "):
            title = line[2:].strip()
            break
    if not title:
        title = wo_key

    result.entities.append(
        ParsedEntity(
            type="work_order",
            external_key=wo_key,
            path=rel,
            title=title,
            body_md=post.content,
            data={
                "status": status,
                "phase": post.get("phase"),
                "assignees": post.get("assignees") or [],
                "order": post.get("order"),
                "traces_to": post.get("traces_to") or [],
            },
        )
    )

    phase = post.get("phase")
    if phase is not None:
        result.edges.append(
            ParsedEdge(
                src_key=("work_order", wo_key),
                dst_key=("phase", f"PHASE-{phase}"),
                type="PART_OF",
                data={"auto": True},
            )
        )

    for ref in post.get("traces_to") or []:
        result.edges.append(
            ParsedEdge(
                src_key=("work_order", wo_key),
                dst_key=("*", str(ref)),
                type="TRACES_TO",
                data={"auto": True},
            )
        )
