---
id: draft_blueprint
name: Draft Blueprint
version: 1
---

# Draft Blueprint

## Goal

Draft foundation or feature blueprints with component blocks and contracts.

## Inputs

- `feature` or `blueprint` key
- `kind`: `foundation` | `feature`

## Procedure

1. Include Feature/Foundation Summary.
2. Define components with ```component fences when useful.
3. Document System Contracts and ADRs for non-obvious decisions.
4. Link to FRDs via traces_to / @mentions.

## Output contract (JSON)

```json
{
  "files": [
    {
      "path": "blueprints/features/example.md",
      "content": "---\nid: BP-F-example\n---\n"
    }
  ]
}
```
