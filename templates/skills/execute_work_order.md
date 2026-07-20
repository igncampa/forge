---
id: execute_work_order
name: Execute Work Order
version: 1
---

# Execute Work Order

This skill is for **coding agents** connected via MCP (not the API LLM orchestrator).

## Procedure

1. Call `forge_get_next_work_order` or `forge_get_work_order` with a WO id.
2. Create local execution dir in the **application repo**:
   - `.forge/<WO-ID>/plan.md`
   - `.forge/<WO-ID>/checklist.md`
   - `.forge/<WO-ID>/context-notes.md`
   - `.forge/<WO-ID>/review-log.md`
3. Call `forge_search_context` for linked requirements/blueprints as needed.
4. Set status to `in_progress` via `forge_update_work_order_status`.
5. Implement the change; run tests.
6. Append notes with `forge_append_execution_log`.
7. Set status to `in_review`.
8. Open a PR with trailer: `Forge-WO: WO-0001`.

## Rules

- Do not expand scope beyond In Scope / Out of Scope.
- If an assumption is required, call `forge_report_assumption`.
- Prefer smallest correct change that satisfies acceptance criteria.
