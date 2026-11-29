from __future__ import annotations

import shutil
from pathlib import Path
from string import Template

import yaml

from forge.config import Settings, get_settings
from forge.vault.io import write_text_atomic
from forge.vault.paths import project_path, validate_project_id

OVERVIEW_FILES = [
    "business-problem.md",
    "current-state.md",
    "personas.md",
    "product-description.md",
    "success-metrics.md",
    "technical-requirements.md",
]


def _render(template: str, **kwargs: str) -> str:
    return Template(template).safe_substitute(**kwargs)


def _write(path: Path, content: str) -> None:
    write_text_atomic(path, content)


def init_project(
    project_id: str,
    *,
    name: str | None = None,
    with_sample: bool = False,
    force: bool = False,
    settings: Settings | None = None,
) -> Path:
    settings = settings or get_settings()
    project_id = validate_project_id(project_id)
    root = project_path(project_id, settings)
    display_name = name or project_id.replace("-", " ").title()

    if root.exists() and any(root.iterdir()):
        if not force:
            raise FileExistsError(
                f"Project '{project_id}' already exists at {root}. Use --force to overwrite."
            )
        shutil.rmtree(root)

    root.mkdir(parents=True, exist_ok=True)

    forge_yaml = _render(
        FORGE_YAML,
        project_id=project_id,
        project_name=display_name,
    )
    _write(root / "forge.yaml", forge_yaml)

    (root / "overview").mkdir(exist_ok=True)
    for fname in OVERVIEW_FILES:
        stem = fname.removesuffix(".md")
        title = stem.replace("-", " ").title()
        _write(
            root / "overview" / fname,
            f"---\nid: {stem}\ntitle: {title}\n---\n\n# {title}\n\n_TODO: fill in {title.lower()}._\n",
        )

    (root / "requirements").mkdir(exist_ok=True)
    (root / "blueprints" / "foundation").mkdir(parents=True, exist_ok=True)
    (root / "blueprints" / "features").mkdir(parents=True, exist_ok=True)
    (root / "work-orders" / "phase-01").mkdir(parents=True, exist_ok=True)
    (root / "artifacts").mkdir(exist_ok=True)
    (root / "tests").mkdir(exist_ok=True)
    (root / ".forge-meta").mkdir(exist_ok=True)

    _write(
        root / "blueprints" / "foundation" / "foundation.md",
        _render(FOUNDATION_BP, project_id=project_id, project_name=display_name),
    )
    _write(root / "tests" / "coverage.md", COVERAGE_MD)
    _write(root / "requirements" / ".gitkeep", "")
    _write(root / "artifacts" / ".gitkeep", "")
    _write(root / "work-orders" / "phase-01" / ".gitkeep", "")
    _write(root / "blueprints" / "features" / ".gitkeep", "")

    if with_sample:
        _write_sample(root)

    return root


def _write_sample(root: Path) -> None:
    checkout_dir = root / "requirements" / "checkout"
    checkout_dir.mkdir(parents=True, exist_ok=True)
    _write(checkout_dir / "FRD.md", SAMPLE_FRD)
    _write(root / "blueprints" / "features" / "checkout.md", SAMPLE_FEATURE_BP)
    _write(root / "work-orders" / "phase-01" / "WO-0001.md", SAMPLE_WO)
    # refresh technical requirements a bit
    _write(
        root / "overview" / "technical-requirements.md",
        "---\nid: technical-requirements\ntitle: Technical Requirements\n---\n\n"
        "# Technical Requirements\n\n"
        "- Stack: web app + API server\n"
        "- Auth required for checkout session creation\n"
        "- Prefer clear error messages over silent failures\n",
    )
    _write(
        root / "overview" / "business-problem.md",
        "---\nid: business-problem\ntitle: Business Problem\n---\n\n"
        "# Business Problem\n\n"
        "Customers abandon carts because checkout is unclear and error-prone.\n",
    )


def load_project_config(root: Path) -> dict:
    path = root / "forge.yaml"
    if not path.exists():
        return {}
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def create_frd(
    project_id: str,
    *,
    title: str,
    slug: str | None = None,
    prefix: str | None = None,
    settings: Settings | None = None,
) -> Path:
    """Create a new Feature Requirements Document (FRD) markdown file in the vault.

    After creation, run reindex so FRD / REQ / AC entities appear in the graph.
    REQs and ACs are not separate files — they are headings/bullets inside this FRD.
    """
    import re

    settings = settings or get_settings()
    project_id = validate_project_id(project_id)
    root = project_path(project_id, settings)
    if not root.exists():
        raise FileNotFoundError(f"Project not found: {project_id}")

    title = (title or "").strip() or "New feature"
    raw_slug = (slug or title).strip().lower()
    raw_slug = re.sub(r"[^a-z0-9]+", "-", raw_slug).strip("-") or "feature"
    pref = (prefix or raw_slug[:4] or "FEAT").upper()
    pref = re.sub(r"[^A-Z0-9]", "", pref)[:8] or "FEAT"
    frd_id = f"FRD-{raw_slug}"

    rel_dir = root / "requirements" / raw_slug
    rel_dir.mkdir(parents=True, exist_ok=True)
    path = rel_dir / "FRD.md"
    if path.exists():
        raise FileExistsError(f"FRD already exists: requirements/{raw_slug}/FRD.md")

    body = f"""---
id: {frd_id}
title: {title}
prefix: {pref}
---

# {title}

## Overview

_Describe what this feature does and why users need it (1–2 paragraphs)._

## Terminology

- **Term**: Definition specific to this feature.

## Requirements

### REQ-{pref}-001: First capability

**User Story:** As a [role], I want to [action], so that I can [outcome].

**Acceptance Criteria:**

- AC-{pref}-001.1: When [condition], the system shall [behavior].
- AC-{pref}-001.2: When [condition], the system shall [behavior].
"""
    _write(path, body)
    return path


FORGE_YAML = """\
project:
  id: ${project_id}
  name: ${project_name}
  line_operator: ""

repos: []

llm:
  default_model: null
  review_model: null

work_orders:
  extraction_strategy: feature-slice
  statuses: [backlog, ready, in_progress, in_review, done, blocked]
  phases:
    - id: 1
      name: Foundation
    - id: 2
      name: Core features

hooks:
  on_push_reindex: true
  on_push_drift_scan: true
  on_feedback_triage: false

templates:
  frd: default
  blueprint_feature: default
  work_order: default

policies:
  require_wo_trace: false
  warn_on_orphan: true
"""

FOUNDATION_BP = """\
---
id: BP-G-foundation
title: Foundation
type: foundation_blueprint
---

# Foundation Blueprint

## Foundation Summary

Shared technical decisions for **${project_name}**: deployable units, cross-cutting concerns, and conventions that feature blueprints compose.

## Infrastructure

- Web App (client)
- API Server
- Database

## Entry Points and Boundaries

- Browser clients talk only to the API Server
- Background jobs (if any) share domain models with the API Server

## System Contracts

### Key Contracts

- All authenticated endpoints require a valid session/token
- Errors return structured JSON with a human-readable message

## Architecture Decision Records

### ADR-001: Markdown-first specs

**Context:** Team needs living docs that agents and humans share.  
**Decision:** Keep requirements and blueprints as versioned markdown in the Forge vault.  
**Consequences:** Easy review in git; requires reindex after edits.
"""

COVERAGE_MD = """\
# Coverage Map

Map REQ/AC ids to COV test ids as the suite grows.

| REQ / AC | COV id | Status |
|---|---|---|
| | | |
"""

SAMPLE_FRD = """\
---
id: FRD-checkout
title: Checkout
prefix: CHK
---

# Checkout

## Overview

The Checkout feature handles the purchase flow from cart review through payment confirmation.
Customers need a clear path from deciding to buy to completing their purchase, with immediate
feedback if something goes wrong.

## Terminology

- **Cart**: The working collection of items a customer intends to purchase.
- **Order**: A finalized purchase record created when checkout completes.

## Requirements

### REQ-CHK-001: Start checkout

**User Story:** As a customer, I want to start checkout from my cart, so that I can purchase my items.

**Acceptance Criteria:**

- AC-CHK-001.1: When the cart has at least one item and the user clicks Checkout, the system shall open the checkout page with line items and totals.
- AC-CHK-001.2: When the cart is empty and the user clicks Checkout, the system shall block navigation and show an error.

### REQ-CHK-002: Payment confirmation

**User Story:** As a customer, I want confirmation after payment succeeds, so that I know my order was placed.

**Acceptance Criteria:**

- AC-CHK-002.1: When payment processing succeeds, the system shall display a confirmation page with the order number.
- AC-CHK-002.2: When payment processing fails, the system shall return the user to the payment form with an error message.
"""

SAMPLE_FEATURE_BP = """\
---
id: BP-F-checkout
title: Checkout Feature Blueprint
type: feature_blueprint
traces_to:
  - FRD-checkout
---

# Checkout Feature Blueprint

## Feature Summary

Implements the Checkout FRD using foundation API patterns. Wires cart summary, empty-cart guards,
and payment confirmation UI.

## Component Blueprint Composition

Uses foundation auth and API client conventions from @BP-G-foundation.

## Feature-Specific Components

```component
name: CheckoutPage
container: Web App
responsibilities:
  - Render cart line items and totals
  - Block checkout when cart is empty
  - Submit payment intent via CheckoutApiClient
```

```component
name: CheckoutApiClient
container: Web App
responsibilities:
  - Call POST /api/checkout/session
  - Map API errors to UI messages
```

## System Contracts

### Key Contracts

- Empty carts cannot create checkout sessions.

## Architecture Decision Records

### ADR-001: Client-side empty cart guard

**Context:** Users can deep-link to `/checkout`.  
**Decision:** Guard in page and API.  
**Consequences:** Duplicate checks; safer UX.
"""

SAMPLE_WO = """\
---
id: WO-0001
status: ready
phase: 1
assignees: []
traces_to:
  - REQ-CHK-001
  - BP-F-checkout
order: 1
---

# WO-0001: Checkout entry page shell

## Summary

Build the checkout page shell that renders cart line items and blocks empty-cart entry.

## In Scope

- Checkout route and page shell
- Empty cart guard

## Out of Scope

- Payment provider integration

## Requirements

### REQ-CHK-001: Start checkout

**User Story:** As a customer, I want to start checkout from my cart, so that I can purchase my items.

**Acceptance Criteria:**

- AC-CHK-001.1: When the cart has at least one item and the user clicks Checkout, the system shall open the checkout page with line items and totals.
- AC-CHK-001.2: When the cart is empty and the user clicks Checkout, the system shall block navigation and show an error.

## Blueprints

- Checkout Feature Blueprint — page composition and API calls

## Implementation Plan

1. Add route `/checkout`
2. Load cart summary API
3. Empty-state error

## E2E Acceptance Tests

### COV_CHK_001: Start checkout

**@COV_CHK_001.1 — should open checkout with items**

1. Seed cart with 1 item
2. Navigate to checkout
3. Assert line items visible
"""
