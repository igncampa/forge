---
id: extract_work_orders
name: Extract Work Orders
version: 1
---

# Extract Work Orders

## Goal

Propose implementation work orders from feature requirements and blueprints.

## Inputs

- `feature` (optional): FRD external key, e.g. `FRD-checkout`
- `seeds` (optional): list of entity keys for extra context

## Procedure

1. Read the FRD requirements and feature blueprint.
2. Split into vertical slices sized for one coding session each.
3. Every work order must include `traces_to` linking REQ and/or blueprint ids.
4. Keep Summary, In Scope, Out of Scope, and Implementation Plan concrete.
5. Prefer phase 1 for foundational work, phase 2 for feature polish.

## Output contract (JSON)

```json
{
  "work_orders": [
    {
      "id": "WO-0002",
      "title": "Short title",
      "status": "backlog",
      "phase": 1,
      "order": 1,
      "traces_to": ["REQ-CHK-001", "BP-F-checkout"],
      "summary": "What this delivers",
      "in_scope": ["item"],
      "out_of_scope": ["item"],
      "implementation_plan": ["step 1", "step 2"],
      "blueprints": ["Checkout Feature Blueprint — composition"],
      "requirements_md": "Optional verbatim REQ blocks"
    }
  ]
}
```
