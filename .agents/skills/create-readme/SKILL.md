---
name: create-readme
description: Produce and maintain a README.md that is the project's context playbook for LLMs, not for humans. Use when creating a new project's README, when a project lacks one, or when a refactor, behavior change, new command, result-storage convention, or newly discovered caveat requires updating it. Performs Git repository and .gitignore preflight and routes readers to the project's run and review log when one exists.
---

# Create README

Produce and maintain a `README.md` that is the project's *context playbook for LLMs*, not for humans. A model with zero context must be able to orient itself, choose the right files, and run the project safely without a repository-wide scan. The README is the sole project-documentation entry point, not a substitute for inspecting the code being changed. Write dense, literal, unambiguous prose. No marketing, no badges, no filler. Write that prose with `asd-ste100` in STE-flavored mode. Keep paths, commands, and required terms exact.

## Skill Responsibilities

- `create-readme` owns stable project context and documentation routing, not execution history.
- `git-workflow-and-versioning` owns the complete change-and-review loop: repository safety, in-place branches, trial runs, result preservation, logging, user approval, integration, and releases. Its `references\iteration-and-runs.md` supplies the lightweight run protocol; there is no separate experiment workflow.

The README is the source of truth for stable project contracts. Git records implementation history; one project run log records retained attempts and review decisions. A candidate branch, a saved result, and a software release are different things. Document their stable conventions here, not their changing state.

## Cold-Start Reading Path

1. Complete project preflight, then read the project README once.
2. Use Task Map to select the relevant source, verification target, and any task-specific documentation. Read those before changing behavior; do not load every linked document or historical result.
3. Use Functionality for the environment, exact command, expected outputs, and side effects. Resolve missing prerequisites before executing, not by guessing.
4. Refresh context when the project, checkout, task scope, or relevant files change. Do not repeat full onboarding for every small edit in the same task.

Repository instructions and the user's intended behavior still govern. If the README and implementation disagree, identify whether the defect is in code or documentation; do not silently bless a bug by rewriting the README to match it.

When creating a missing README, inspect the project layout, dependency/configuration manifests, entry points, and relevant existing tests. Expand only enough to establish the execution and navigation contracts below; do not turn bootstrap into an unrelated full-codebase audit.

## Git Preflight

Perform this before reading, creating, or modifying the project README:

1. Establish the intended project root from the current working directory and repository context. A repository root and a project root can differ in a monorepo. Do not initialize Git in a parent directory that merely contains multiple projects.
2. Run `git rev-parse --show-toplevel`.
3. If it succeeds, verify that the reported repository contains the intended project boundary. Use the `git-workflow-and-versioning` skill for all project changes, including documentation-only changes.
4. If no suitable repository exists and the user has not explicitly instructed you to avoid Git, prompt: `No Git repository exists for this project. Initialize one?` The default answer is **yes**.
5. If accepted, initialize Git in the confirmed project root. Use the established team default branch when known; otherwise use `main`.
6. If declined or explicitly prohibited, continue without initialization, state that Git save points and seamless rollback are unavailable, and do not ask again during the same task.
7. When a suitable repository exists or has just been initialized, inspect or create `<repository-root>\.gitignore` using the baseline below before modifying the README.

Never silently initialize a repository. The default answer controls the prompt selection; it does not replace confirmation.

Reuse a completed preflight within the same unchanged project. Reinspect Git state before commits/integration and `.gitignore` when introducing new storage; do not repeatedly prompt, initialize, or recreate baseline files.

Reading or maintaining installed skill definitions is not, by itself, a request to bootstrap their installation directory as a project.

## Gitignore Baseline

Preserve all existing `.gitignore` rules. Add only missing, non-equivalent patterns; do not overwrite the file, duplicate broader existing rules, remove explicit allowlists, or untrack files that are already committed.

Ensure the repository ignores at least:

```gitignore
# Python bytecode and caches
__pycache__/
*.py[cod]
*$py.class
.pytest_cache/
.mypy_cache/
.ruff_cache/

# Python environments and build output
.venv/
venv/
env/
ENV/
build/
dist/
*.egg-info/

# Coverage and notebooks
.coverage
.coverage.*
htmlcov/
.ipynb_checkpoints/

# Local environment files
.env
.env.*
!.env.example

# Local data files
*.csv
*.tsv
*.xls
*.xlsx
*.parquet
*.feather
*.arrow
*.db
*.sqlite
*.sqlite3
```

Data files are ignored by default because they are commonly local, generated, large, or sensitive. If the project intentionally versions a specific fixture or sample, add the narrowest explicit allowlist such as `!tests/fixtures/example.csv`; do not weaken the repository-wide defaults. Never add secrets or local datasets to Git merely because they predate the ignore rules.

When retained output storage is first needed, ignore its raw outputs, including JSON, images, and logs not covered above. In the new default layout, `RUNS.md` holds the tracked recipes and evidence, while `runs\` contains outputs only, so use `/runs/`. Scope that pattern to the project in a monorepo. For an existing mixed layout with per-run tracked documents/configuration, preserve its scoped artifact rules rather than blanket-ignoring the records. Do not create storage just to add an ignore rule, untrack historical files, or assume ignored files are disposable.

Worktrees are opt-in, not a bootstrap requirement. Only when one is explicitly requested or approved, ignore its project-local container before creating it; the default is `/.worktrees/`, scoped to the project when necessary. Do not create a worktree to keep the primary checkout on `main` during a trial.

## Headings

Use these six headings verbatim, in this order, in every project. Do not rename, reorder, or add top-level sections — readers grep for these exact strings.

```
## Purpose
## Architecture
## Task Map
## Functionality
## Caveats
## Maintenance
```

**`## Purpose`** — The explicit main goal in one or two sentences, then explicit sub-goals as a list. Add non-goals where they prevent wrong assumptions.

**`## Architecture`** — The structure of the project and how its parts connect. Use an annotated tree, table, or graph showing entry points, major modules, data flow, and responsibility boundaries. Distinguish tracked source/configuration from local inputs, retained results, and disposable state. Map modules rather than enumerating every helper or generated file. If present, identify `RUNS.md` or the existing equivalent as the single run/review log, and identify its output root; do not enumerate individual runs.

**`## Task Map`** — A table with `Intent | Start here | Verification target`. Cover the changes most likely to be requested and the relevant existing test file, test selector, or other concrete verification target. Put exact commands in Functionality rather than duplicating them here. Route trials, retained pipeline runs, comparisons, and result adoption to the same existing run log and relevant source. Do not introduce separate experiment and pipeline navigation trees.

**`## Functionality`** — The execution contract, with optional subheadings inside this section. Include runtime/package-manager prerequisites, dependency setup, required configuration/environment-variable names, and input acquisition without credentials or private data. Give exact commands with their shell and working directory for the primary workflow and smallest useful existing validation or safe representative run. State expected output shape/location and success signal, plus writes, external calls, cost, and destructive side effects when relevant. Define placeholders so commands are actually usable. For pipelines, show how to supply a fresh project-local output destination and, if applicable, how consumers resolve approved results. Do not invent a selection mechanism or advertise destructive fixed-output commands as the default. Document only public or task-critical functions/classes with their inputs, outputs, and side effects; link to source for exhaustive API details. If a prerequisite, safe command, or test is unavailable, say so instead of inventing it.

**`## Caveats`** — Stable project pitfalls, non-obvious behavior, and operational details learned during development. Each entry: symptom → cause → what to do. Run-specific parameters, failed trials, measurements, and decisions belong in the run log, not here. A verified finding that becomes an adopted project behavior or stable pitfall may be distilled here; keep its evidence in the originating record.

**`## Maintenance`** — Compact standing instructions for the next reader: follow the reading path, inspect relevant source, maintain this README when its contracts change, and route individual run evidence to the run log. Include the integration branch, approval boundary, normal integration path, in-place workspace convention, and output-storage/selection conventions when applicable, but no current branch status, commit IDs, or selected run IDs. Make clear that `main` is accepted state while a checked-out trial can be awaiting user review. Do not paste these entire skills or generic Git tutorials into the project README. When the default run log exists, end with this exact handoff:

`Further reading: after finishing this README, read RUNS.md for retained runs, trial outcomes, and review decisions as needed for the task.`

Use the actual path when an equivalent log already exists. Link legacy history separately only when it exists and remains useful; label which log receives new work. With no run log, omit the handoff.

## Document Boundary

The README contains stable project context only. Never put individual run status, parameters, metrics, observations, decisions, or selected-result pointers in it. The only run-specific content allowed is:

- architecture and task-map entries identifying the existing log and stable storage layout; and
- the final further-reading handoff in `## Maintenance`.

Stable execution, retention, approval, and integration conventions still belong in Functionality, Caveats, and Maintenance as specified above. Do not create `RUNS.md`, `runs\`, a queue, or worktree scaffolding merely to complete the README. The first retained run creates only the storage and log it needs.

Reuse an existing equivalent log instead of creating a competing authority. For projects with old `EXPERIMENTS.md`, per-experiment documents, or split run indexes, follow the Git skill's compatibility guidance: preserve historical records and locations, choose one forward log, and retire obsolete procedural instructions without relocating artifacts or rewriting history. Do not scan or migrate other projects as a side effect of updating this README.

Handoffs are navigation routes, not an instruction to read every linked history. Keep detailed subsystem documentation in existing linked files when it would obscure the primary execution path; do not create empty documents or a second navigation hierarchy. The README owns project-level commands and conventions; run records own exact per-attempt invocations.

## Rules for you, the reader

- If the current project has no README, create one now.
- If it has one, read it before acting and treat it as the primary source of context.
- Complete Git and `.gitignore` preflight before either action. Git workflow is the default for the whole project, not only for experiments.
- Enter all other project documentation through links or paths in the README. Do not establish a second top-level entry point.
- You own its accuracy. When a refactor, behavior change, command, or verified recurring caveat changes the README's contracts, update it in the same unit of work. Do not touch it for an internal edit that leaves those contracts unchanged. Remove obsolete instructions rather than accumulating contradictory appendices.
- Keep individual run state and evidence out of the README. Maintain them through `git-workflow-and-versioning`; ordinary tests/builds do not need run records.
- Update trial-specific contract changes on the trial branch with the candidate, not prematurely on `main`. Once approved, integrate accepted code and its documentation together. A trial deliberately awaiting review is a valid handoff; an approved change forgotten on a side branch is not.
- Reference file paths and symbol names instead of pasting code that will rot.
- Record only what you have verified. Mark inference as inference. Never invent behavior.

## Cold-Start Acceptance

Before finishing a README change, confirm that a new reader can answer: what is this project for; where should I change it; what environment and inputs are needed; what exact safe command should I run; what output should I expect; what should I verify; and where does task-specific evidence live? Check referenced paths and command definitions against the project. Do not execute an expensive or destructive pipeline merely to document it; distinguish an inspected command from an execution that actually succeeded.
