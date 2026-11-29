---
id: clarify_requirements
name: Clarify Requirements
version: 1
---

# Clarify Requirements

Interactive skill used by the Requirements Coach UI / API.

## Goal

Turn rough notes into a clear FRD via optional clarifying questions, then a full rewrite.

## Entry points

- UI: Requirements → **Review with Grok**
- API: `POST /projects/{id}/coach/review`
- CLI: `forge coach review <project>`

## Behavior

1. Load notes from a path or free text.
2. Model returns `ask` (questions) or `draft` (full FRD markdown).
3. User answers or says skip.
4. User applies draft to the vault (with backup).

## Related

- `extract_work_orders` / coach **Generate plan** for WO (+ optional blueprints) generation from final REQs.
