ENTITY_TYPES = {
    "project",
    "overview_doc",
    "feature_requirement",
    "requirement",
    "acceptance_criterion",
    "foundation_blueprint",
    "feature_blueprint",
    "work_order",
    "phase",
    "artifact",
    "test_spec",
    "code_symbol",
    "feedback_item",
    "theme",
}

EDGE_TYPES = {
    "TRACES_TO",
    "IMPLEMENTS",
    "COMPOSED_OF",
    "MENTIONS",
    "DERIVED_FROM",
    "CONFLICTS_WITH",
    "DRIFTS_FROM",
    "VALIDATED_BY",
    "SUPERSEDES",
    "PART_OF",
}

# File-backed entity types removed when path missing on reindex
FILE_BACKED_TYPES = {
    "overview_doc",
    "feature_requirement",
    "requirement",
    "acceptance_criterion",
    "foundation_blueprint",
    "feature_blueprint",
    "work_order",
    "test_spec",
    "artifact",
}

WO_STATUSES = {"backlog", "ready", "in_progress", "in_review", "done", "blocked"}

WO_TRANSITIONS: dict[str, set[str]] = {
    "backlog": {"ready", "blocked"},
    "ready": {"in_progress", "backlog", "blocked"},
    "in_progress": {"in_review", "done", "blocked", "ready"},
    "in_review": {"done", "in_progress", "blocked"},
    "blocked": {"ready", "backlog", "in_progress"},
    "done": {"in_progress"},  # reopen only (requires reason)
}
