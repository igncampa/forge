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

### Step 4 — Pretend you’re the agent (CLI)

New terminal:

```bash
cd /home/webmaster/forge
source /home/webmaster/polybot/venv/bin/activate

forge wo list demo
forge mcp call demo forge_get_work_order --args '{"wo_id":"WO-0001"}'
```

You’ll see: title, summary, acceptance criteria, and linked requirements/blueprints.

**That blob of text is what a coding agent would get.**  
Your job later is: put that in front of Grok/Cursor and say “implement this.”

### Step 5 — Mark progress (like a ticket board)

In the UI under Work Orders, or CLI:

```bash
forge wo status demo WO-0001 in_progress
forge wo status demo WO-0001 in_review
```

That’s the daily loop: **get ticket → build → mark status.**

If you only learn that, you can use Forge.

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

# Agent context (no MCP client required)
forge mcp call <project> forge_get_next_work_order
forge mcp call <project> forge_get_work_order --args '{"wo_id":"WO-0001"}'
forge mcp serve --project <project>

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
