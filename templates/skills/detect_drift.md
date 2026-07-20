---
id: detect_drift
name: Detect Drift
version: 1
---

# Detect Drift

## Goal

Detect inconsistencies between requirements, blueprints, work orders, and the indexed codebase.

## Preferred path

Use the deterministic scanner (no LLM required):

```bash
forge drift <project>
forge drift <project> --ci
```

## Checks

- `component_missing` — blueprint component names not found in code symbols
- `orphan_wo` — work orders without TRACES_TO
- `wo_stale_trace` — traces_to keys that do not resolve
- `req_without_wo` — requirements with no covering work order

## Output

Findings become `kind=drift` alerts with stable fingerprints so repeated scans do not spam duplicates.
