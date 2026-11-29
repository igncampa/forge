# Forge usage guide

A plain-language guide for people who want to **use** Forge, not study its architecture.

---

## What Forge is (one line)

**Forge is a project notebook that turns into tickets your coding agent can actually execute.**

You write (or generate) three kinds of notes → Forge packages them as work → you or an agent builds the app.

---

## What you are *not* doing

- You are **not** building the app *inside* Forge
- You are **not** replacing Cursor / Grok / git
- You are **not** required to use every module on day one

Forge sits **beside** your normal coding. It holds the plan so the agent doesn’t freestyle.

---

## Mental model

```
1. Describe what you want     → Requirements
2. Sketch how to build it     → Blueprints
3. Break into tickets         → Work Orders
4. Build tickets in your app  → Agent / you + git
5. Mark tickets done          → status updates
```

Repeat.

You can be sloppy at first. A bad short work order is better than no work order.

---

## 10-minute first run (do this exactly)

### Step 1 — Open a terminal and start Forge

```bash
cd /home/webmaster/forge
source /home/webmaster/polybot/venv/bin/activate

forge db init
forge demo reset

uvicorn forge.api.main:app --reload --host 0.0.0.0 --port 8000
```

Leave that terminal running.

> If `forge` is not on your PATH, use the full path:  
> `/home/webmaster/polybot/venv/bin/forge`  
> and the same for `uvicorn` from that venv.

### Step 2 — Open the UI

Browser: **http://localhost:8000/ui/**

Login key: **`dev-admin-key`**

You should see a project called **`demo`**. Click it.

### Step 3 — Click around once (don’t edit yet)

| Click | What it is |
|---|---|
| **Requirements** | What we’re building and why |
| **Blueprints** | How it should be built (tech notes) |
| **Work Orders** | The actual “do this next” tickets |
| **WO-0001** | One concrete ticket with steps |

That’s the core product. Everything else is optional.

### Step 4 — Pull a work order (CLI)

New terminal:

```bash
cd /home/webmaster/forge
source /home/webmaster/polybot/venv/bin/activate

forge wo list demo
forge mcp call demo forge_get_work_order --args '{"wo_id":"WO-0001"}'
```

You’ll see: title, summary, acceptance criteria, and linked requirements/blueprints.

**That blob is what a coding agent should load before writing code.**

### Step 5 — Mark progress (like a ticket board)

```bash
forge wo status demo WO-0001 in_progress
forge wo status demo WO-0001 in_review
# or, when fully done:
forge wo status demo WO-0001 done
```

Manual loop: **get ticket → build → mark status.**

**You do not have to run these by hand forever.** If your agent can run terminal commands, give it the **autonomous loop** in the next section so it pulls the next ready WO, works it, updates status, and continues until the queue is empty.

---

## Autonomous agent loop (agent runs the CLI)

Use this when the coding agent **can execute shell commands**. The agent (not you) pulls work, implements it in the **app repo**, updates Forge statuses, and moves on until there are no more **ready** work orders.

### Concepts

| Term | Meaning in this loop |
|---|---|
| **Pending / next up** | Work orders with status **`ready`** (ordered by phase, then order) |
| **Start work** | Set status → `in_progress` |
| **Finished implementation** | Set status → `done` (fully unsupervised) **or** `in_review` (human gate before done) |
| **App repo** | Where code is written (not inside the Forge vault) |
| **Forge dir** | `/home/webmaster/forge` — only for `forge` CLI commands |

Default policy below uses **`done`** so the agent can clear the queue without you. To keep a human gate, tell the agent to use `in_review` instead of `done`.

### One-time setup

1. Project exists with work orders in **`ready`** (coach generate-plan, or set status manually).
2. Agent’s working directory for code = **your app repo** (e.g. `~/projects/site-log`).
3. Agent can run shell commands and knows the Forge path + project id.
4. Optional: put Forge on PATH, or use the full path to the `forge` binary.

```bash
# Example env for the agent (adjust paths)
export FORGE_DIR=/home/webmaster/forge
export FORGE_BIN=/home/webmaster/polybot/venv/bin/forge
export FORGE_PROJECT=demo   # or your project id
export APP_REPO=/path/to/your/app/repo
```

Always run `forge` with:

```bash
cd "$FORGE_DIR" && source /home/webmaster/polybot/venv/bin/activate
# or invoke $FORGE_BIN with cwd $FORGE_DIR so .env and data/ resolve
```

### Commands the agent should use

```bash
# List ready queue (highest priority first when using "next")
forge wo list "$FORGE_PROJECT" --status ready

# Pull top pending item (phase + order). Prints null/empty when queue is empty.
forge mcp call "$FORGE_PROJECT" forge_get_next_work_order

# Or list then fetch one by id
forge mcp call "$FORGE_PROJECT" forge_get_work_order --args '{"wo_id":"WO-0001"}'

# Search vault/code context if needed
forge mcp call "$FORGE_PROJECT" forge_search_context --args '{"query":"auth"}'

# Status transitions (allowed machine only)
forge wo status "$FORGE_PROJECT" WO-0001 in_progress
forge wo status "$FORGE_PROJECT" WO-0001 done

# Equivalent via MCP:
forge mcp call "$FORGE_PROJECT" forge_update_work_order_status \
  --args '{"wo_id":"WO-0001","status":"in_progress"}'
forge mcp call "$FORGE_PROJECT" forge_update_work_order_status \
  --args '{"wo_id":"WO-0001","status":"done"}'

# Optional: log what you did (shows up under vault .forge-meta/execution/)
forge mcp call "$FORGE_PROJECT" forge_append_execution_log \
  --args '{"wo_id":"WO-0001","message":"Implemented endpoint and tests"}'

# Optional: flag uncertainty instead of guessing
forge mcp call "$FORGE_PROJECT" forge_report_assumption \
  --args '{"wo_id":"WO-0001","message":"Assumed SQLite is fine for v1","severity":"warn"}'
```

### The loop (agent follows this until empty)

```text
LOOP:
  1. cd FORGE_DIR; activate venv (or use FORGE_BIN with correct env)
  2. next = forge mcp call PROJECT forge_get_next_work_order
  3. If next is null / "No ready" / empty → STOP (queue drained)
  4. wo_id = next.id
  5. forge wo status PROJECT wo_id in_progress
  6. Read next.body_md + next.context (from the get_next / get_work_order output)
  7. cd APP_REPO
  8. Implement ONLY what is In Scope; respect Out of Scope and ACs
  9. Run tests / sanity checks available in the app repo
  10. If blocked (missing decision): report assumption or set blocked; STOP that WO and continue or halt per policy
  11. forge wo status PROJECT wo_id done
      (or in_review if human gate is required)
  12. Optional: append_execution_log with a short summary
  13. GOTO LOOP
```

### Copy-paste prompt for your agent

Paste this as the agent’s task/system instruction (fill in the three placeholders):

```markdown
You are an autonomous implementer for Forge project **PROJECT_ID**.

Forge home: `/home/webmaster/forge`
Forge CLI: run from that directory with the venv activated
  (`source /home/webmaster/polybot/venv/bin/activate`), or use
  `/home/webmaster/polybot/venv/bin/forge` with cwd `/home/webmaster/forge`.
App repo (write all product code here): **APP_REPO_PATH**

## Goal
Drain the ready work-order queue: repeatedly pull the top ready item, implement it,
mark it done, until `forge_get_next_work_order` returns nothing.

## Loop
1. `forge mcp call PROJECT_ID forge_get_next_work_order`
2. If no work order → stop and summarize what you shipped.
3. Note `id` (e.g. WO-0001). Run:
   `forge wo status PROJECT_ID <id> in_progress`
4. Read the full JSON (body_md + context). That is your only scope.
5. In APP_REPO_PATH, implement the work order. Do not expand scope.
6. Run project tests if present.
7. `forge wo status PROJECT_ID <id> done`
8. Optionally:
   `forge mcp call PROJECT_ID forge_append_execution_log --args '{"wo_id":"<id>","message":"..."}'`
9. Go to step 1.

## Rules
- One WO at a time. Never start a second WO before finishing (done) the current one.
- Prefer small commits in the app repo per WO.
- If acceptance criteria cannot be met without a product decision, call
  forge_report_assumption and set status `blocked`, then continue to the next ready WO
  OR stop if the queue depends on it — state which you chose.
- Do not edit Forge vault markdown unless a WO explicitly says to.
- Do not mark `done` if tests you can run are failing.

## Status reference
backlog → ready → in_progress → in_review → done
(also blocked from several states)

For this run: use **done** as the terminal status after successful implementation
(not in_review), so the queue can fully drain without a human.
```

A durable copy of this prompt also lives at:

`templates/agent-autonomous-loop.md`

### Human checklist before you walk away

- [ ] Enough WOs in **`ready`** (not only backlog)
- [ ] App repo path is correct and agent can write files there
- [ ] Agent has shell access and the prompt above
- [ ] You accept **unsupervised `done`** (or change the prompt to `in_review`)
- [ ] Optional: `forge repo add PROJECT /path/to/app` so later drift/search can see code

### After the agent finishes

```bash
forge wo list my-project                 # expect few/no ready left
forge wo list my-project --status done
forge drift my-project                   # optional
```

Review git history in the **app repo**, not only Forge statuses.

### Safety notes

- Unsupervised **done** will close tickets even if the implementation is weak—WOs must be clear.
- Illegal transitions error out (e.g. `done` → `ready`); agent should not force them.
- Multiple agent sessions on the same project can race; run **one** drain loop at a time.
- Forge does not start the coding model for you; **your agent** must run this loop.

---

## Start a real project (not the demo)

### 1. Create the project

```bash
forge init my-tool
forge reindex my-tool
```

Or in the UI: **Projects → Create** (optionally check “sample”).

### 2. Write the tiniest useful docs

Open the UI → your project, or edit files under:

```text
/home/webmaster/forge/data/projects/my-tool/
```

#### Minimum viable content

**A. One requirement file** — e.g. `requirements/something/FRD.md`:

```markdown
---
id: FRD-core
title: Core
prefix: CORE
---

# Core

## Overview

I want a small tool that does X for Y users.

## Terminology

- **Thing**: ...

## Requirements

### REQ-CORE-001: First capability

**User Story:** As a user, I want Z, so that W.

**Acceptance Criteria:**

- AC-CORE-001.1: When I do A, the system shall do B.
```

**B. One short blueprint** — e.g. `blueprints/foundation/foundation.md`:

Stack and rules in plain English (language/framework, where data lives, auth or not).

**C. One work order** — e.g. `work-orders/phase-01/WO-0001.md`:

```markdown
---
id: WO-0001
status: ready
phase: 1
traces_to:
  - REQ-CORE-001
order: 1
---

# WO-0001: First slice

## Summary

Build the smallest thing that proves REQ-CORE-001.

## In Scope

- ...

## Out of Scope

- ...

## Requirements

(paste the REQ block)

## Blueprints

- Foundation — stack choices

## Implementation Plan

1. Create repo files ...
2. ...

## E2E Acceptance Tests

### COV_CORE_001

**@COV_CORE_001.1 — should ...**

1. ...
```

Then:

```bash
forge reindex my-tool
forge lint my-tool
forge wo list my-tool
```

### 3. Build in a normal code folder

```bash
mkdir -p ~/projects/my-tool-app
cd ~/projects/my-tool-app
# init git, write code here — NOT inside Forge
```

Optional: tell Forge about that code:

```bash
forge repo add my-tool ~/projects/my-tool-app --name app
```

### 4. Give the ticket to your agent

#### Option A — copy/paste (simplest, no MCP setup)

```bash
forge mcp call my-tool forge_get_work_order --args '{"wo_id":"WO-0001"}'
```

Paste the output into Grok/Cursor:

> Implement this work order in the current repo. Don’t expand scope.

When done:

```bash
forge wo status my-tool WO-0001 in_review
```

#### Option B — MCP (wire once, less paste)

Point your coding agent at:

```bash
forge mcp serve --project my-tool
```

Use absolute paths for `FORGE_DATA_DIR` and `FORGE_DATABASE_URL` in the agent’s MCP config.  
See also: connecting agents and xAI keys (README / prior notes).

Example agent prompt:

> Use the Forge MCP tools. Get the next ready work order, read linked requirements and blueprints, implement it in this repo, then set the work order status to `in_review`.

---

## What each screen is for

| Screen | When you use it |
|---|---|
| **Overview** | “How’s this project doing?” |
| **Requirements** | Defining *what* and *why* |
| **Blueprints** | Defining *how* (tech) |
| **Work Orders** | Your todo list for building |
| **Entity editor** | Edit the markdown for one REQ/BP/WO |
| **Repos** | Point at real code so Forge can search it |
| **Drift** | “Did code wander away from the blueprint?” |
| **Feedback** | Users complain → themes → new tickets |
| **Agents** | Ask Forge (with LLM) to draft WOs/docs |
| **Org** | Reuse foundations on the next project |

Ignore Feedback / Org / Drift until the basic loop feels natural.

---

## Day-to-day (realistic)

**Monday**  
Open UI, write or tweak one FRD, make 3 work orders for the week.

**While coding**  
You (or an agent) take WO-0001, implement in the app repo, mark `in_review`.

**After a PR**  
Maybe run `forge drift my-tool` if you care that blueprints still match.

**When someone uses the app**  
Feedback comes in → new theme → new work order → back to building.

You still live in: **editor + terminal + git**.  
Forge is the **shared brain** so tickets aren’t vague.

---

## One sentence each

| Term | Meaning |
|---|---|
| **Forge** | Structured project wiki + ticket system for AI-era work |
| **Work order** | The only thing you “run” against an agent |
| **Requirement** | Definition of done in user language |
| **Blueprint** | Definition of done in engineer language |
| **Reindex** | “Save my markdown into the searchable graph” |
| **MCP** | “Let the agent fetch tickets without copy-paste” |

---

## Requirements: why the demo has so many rows

The **Requirements** page is a **graph view**, not a fixed form with one field per type.

| What you see (type) | What it actually is |
|---|---|
| `overview_doc` | Product-level stubs always created with a project (`overview/*.md`) |
| `feature_requirement` | One **FRD markdown file** (e.g. `requirements/checkout/FRD.md`) |
| `requirement` | A `### REQ-…` **heading inside** that FRD |
| `acceptance_criterion` | An `AC-…` **bullet under** a REQ |

So the demo looks “full” because **demo reset / `--with-sample`** writes a complete sample FRD. On reindex, one file becomes many graph entities.

A **new blank project** only has the six overview stubs (+ empty `requirements/`). That is expected — not a locked “fixed set” of product features. Those overview docs are the *product* canvas; **features** are FRDs you add.

### How to add requirements on a new project

1. **UI:** Requirements → **Create FRD** (title / optional slug / prefix)  
2. **CLI:** `forge frd my-project --title "Daily site log" --prefix LOG`  
3. **Coach:** paste rough notes → Review with Grok → Apply (writes an FRD)  
4. **Hand-edit:** create `requirements/<slug>/FRD.md` yourself, then `forge reindex`

Then open the FRD (or the `feature_requirement` row), edit markdown, **Save & reindex**.  
New `### REQ-…` / `AC-…` lines appear as separate list rows after reindex — you never “create an acceptance criterion” as its own object.

---

## Coach (general — main workflow)

The coach is **mode-based**, not requirements-only. Open from **Overview → Open Coach** or sidebar **Coach**.

Every coach session sends Grok two main inputs:

1. **System prompt** — instructions for *how* to behave (editable; per mode)
2. **Context pack** — *what project material* Grok may read (auto-loaded vault files, one file, or your paste)

### Modes

| Mode | Produces |
|---|---|
| **requirements** | Clarified FRD (REQ/AC) |
| **blueprints** | Foundation / feature blueprint files |
| **work_orders** | Implementable work orders |
| **feedback** | Structured FB item (+ optional theme) |
| **agent** | Project-specific autonomous agent brief |

Each mode shows an **editable system prompt**. You can:

- Edit for this session only (included when you Start session)
- **Save prompt for project** (override under `.forge-meta/coach/prompts/`)
- **Reset** to the built-in default in `templates/coach/modes/`

### What Auto context / context pack means

In the UI, **Context pack (what Grok sees)** chooses vault material for the session.

It does **not** mean “the model invents context” or “chat history.” It means:

> Forge **reads vault files**, concatenates them (with file path headers), and injects that blob as the session’s `# Context` before Grok asks questions or drafts.

Click the **ⓘ** next to the field in the UI for a short reminder; details live here.

#### How context is chosen (priority order)

| Priority | You do this | What Grok gets |
|---|---|---|
| 1 (highest) | **Paste** notes in the textarea | **Only** your paste (vault load is skipped) |
| 2 | Pick a **named pack** (e.g. All requirements) | All matching files in that group |
| 3 | Pick a **single file** | **Only** that vault file |
| 4 (default) | **Mode default pack** | The mode’s default mix (table below) |

Empty vault: if the pack finds no matching files, Grok still starts with a short placeholder — create an FRD or paste notes first.

#### Named vault packs (any mode)

| Pack id | Loads |
|---|---|
| `auto` | Mode default mix (below) |
| `requirements` | `requirements/**/*.md` |
| `blueprints` | `blueprints/**/*.md` |
| `work_orders` | `work-orders/**/*.md` |
| `overview` | `overview/**/*.md` |
| `foundation` | `blueprints/foundation/**/*.md` |
| `product` | business-problem, product-description, personas, success-metrics |
| `tech` | technical-requirements + `forge.yaml` |

UI values use `pack:<id>` (e.g. `pack:work_orders`). API: `context_pack` or `source_path: "pack:requirements"`.

#### Mode default pack (`auto`)

| Mode | Files loaded |
|---|---|
| **requirements** | FRDs + product canvas overview docs |
| **blueprints** | FRDs + tech overview + existing blueprints |
| **work_orders** | FRDs + blueprints + work orders |
| **feedback** | product-description + FRDs |
| **agent** | forge.yaml + tech overview + foundation BPs + work orders |

Limits: up to **~40 files**, each ~**12k** chars. Only `.md` / `.yaml` / `.yml` / `.txt`.

#### When to use which

- **Mode default** — normal flow (e.g. blueprints mode already pulls FRDs + tech).
- **Named pack** — e.g. work_orders mode but only FRDs; or only existing WOs for a rewrite.
- **Single file** — one FRD / blueprint / WO.
- **Paste** — notes not in the vault yet.

#### System prompt editing

Edit the **System prompt** on the start form. Rarely needed. Use **Save prompt for project** on that same field (no second editor). **Reset to default** restores the built-in template. Source badge: `default` vs `project` (or `session` after a one-off edit for Start).

Implementation: `forge/coach/context.py` (`collect_mode_context`, `list_context_packs`).

### In the UI

1. Project → **Coach**
2. Pick a mode
3. Choose a **context pack** (mode default, all requirements/WOs/…, or one file); optional paste
4. Optionally tweak the system prompt; **Save prompt for project** if you want it permanent
5. **Start session**
6. Answer questions or type `skip`
7. Review draft → **Apply to vault**
8. Switch modes as needed (e.g. requirements → blueprints → work_orders → agent)

### CLI

```bash
forge coach modes
forge coach prompt demo requirements
forge coach review demo --mode requirements --skip-questions --fixture tests/fixtures/coach_draft.json
forge coach review demo --mode blueprints --fixture tests/fixtures/coach_blueprints_only.json
forge coach apply demo <session-id>

# One-shot helpers still work:
forge coach generate-plan demo --apply --fixture tests/fixtures/coach_plan.json
forge coach generate-blueprints demo --apply --fixture tests/fixtures/coach_blueprints_only.json
```

### Live Grok (xAI)

```bash
FORGE_LLM_BASE_URL=https://api.x.ai/v1
FORGE_LLM_API_KEY=xai-...
FORGE_LLM_MODEL=grok-4
```

### API

- `GET /projects/{id}/coach/modes`
- `GET|PUT|DELETE /projects/{id}/coach/prompts/{mode_id}`
- `POST /projects/{id}/coach/sessions` (`mode_id`, `source_text`, `system_prompt`, …)
- `POST .../sessions/{sid}/reply` · `.../apply`

All require header `X-API-Key`.

---

## 20-minute practice checklist

1. Start UI (`uvicorn` + login with `dev-admin-key`).
2. Open **demo** → read **WO-0001** end to end.
3. Run:

   ```bash
   forge mcp call demo forge_get_work_order --args '{"wo_id":"WO-0001"}'
   ```

4. Imagine pasting that into Grok as the full task.
5. Create a practice project:

   ```bash
   forge init practice
   ```

6. Write **one** REQ + **one** WO by copying the demo format.
7. `forge reindex practice` and open it in the UI.

That’s using it.

---

## Common commands cheat sheet

```bash
# Setup / demo
forge db init
forge demo reset
forge version

# Projects
forge init <project>
forge init <project> --with-sample
forge reindex <project>
forge lint <project>

# Work orders
forge wo list <project>
forge wo next <project>
forge wo status <project> WO-0001 ready
forge wo status <project> WO-0001 in_progress
forge wo status <project> WO-0001 in_review
forge wo status <project> WO-0001 done

# Agent context / autonomous loop (shell access)
forge mcp call <project> forge_get_next_work_order
forge mcp call <project> forge_get_work_order --args '{"wo_id":"WO-0001"}'
forge wo status <project> WO-0001 in_progress
forge wo status <project> WO-0001 done
forge agent-prompt <project> --app-repo /path/to/app
forge mcp serve --project <project>
# Full loop: see "Autonomous agent loop" above

# Code + drift
forge repo add <project> /path/to/app --name app
forge repo sync <project>
forge search <project> SomeClass
forge drift <project>

# Feedback
forge feedback add <project> --email user@example.com --content "..."
forge feedback list <project>
forge themes create <project> --title "Theme name"
forge themes list <project>

# API + UI
uvicorn forge.api.main:app --reload --host 0.0.0.0 --port 8000
# http://localhost:8000/ui/   key: dev-admin-key
# http://localhost:8000/docs
# http://localhost:8000/health
```

---

## Common gotchas

1. **Wrong directory** — run commands from `/home/webmaster/forge` so `.env` and `./data` resolve.
2. **Wrong Python env** — activate the venv where `forge` is installed.
3. **Forgot reindex** — after editing markdown by hand, run `forge reindex <project>` (UI “Save & reindex” does this).
4. **No ready work orders** — agent “next” is empty until a WO has `status: ready`.
5. **Building inside Forge** — app code belongs in a separate git repo; Forge only holds plans/tickets.

---

## What “good” looks like

You’re using Forge well when:

- Someone else (or future you) can open a work order and implement **without a meeting**
- Non-trivial work has a path: **code ← WO ← blueprint ← requirement ← user need**
- Agents stop inventing scope because **In Scope / Out of Scope / ACs** are on the ticket

Test question:

> Can you trace this line of code to a change in a user’s life (or an internal user’s job)?

---

## Related docs

| Doc | Purpose |
|---|---|
| [README.md](./README.md) | Install, milestones, command reference |
| [docs/KNOWLEDGE_GRAPH.md](./docs/KNOWLEDGE_GRAPH.md) | Visual + machine-readable map of Forge concepts |
| [docs/SPEC.md](./docs/SPEC.md) | Product / knowledge-graph intent (8090-inspired) |
| [docs/IMPLEMENTATION.md](./docs/IMPLEMENTATION.md) | Build playbook for developers extending Forge |

---

## Bottom line

Use Forge to **define and package work**.  
Use your normal stack + coding agents to **ship code**.

**Demo + one work order is the whole product.** Everything else is optional power tools.
