---
id: write_requirements
name: Write Requirements
version: 1
---

# Write Requirements

## Goal

Draft or refine Feature Requirements Documents (FRDs) with REQ/AC structure.

## Inputs

- `feature` (optional): feature name or FRD id
- `notes` (optional): freeform product notes

## Procedure

1. Capture Overview, Terminology, and Requirements sections.
2. Use `REQ-PREFIX-NNN` and `AC-PREFIX-NNN.N` patterns.
3. Acceptance criteria must use shall/should/may and be testable.
4. Stay implementation-agnostic.

## Output contract (JSON)

```json
{
  "files": [
    {
      "path": "requirements/feature-name/FRD.md",
      "content": "---\nid: FRD-...\n---\n\n# ...\n"
    }
  ]
}
```
