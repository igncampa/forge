# Forge knowledge graph

Companion to [README.md](../README.md) and [USAGE.md](../USAGE.md).

This document is a **knowledge graph of Forge itself**: concepts, modules, artifacts, flows, and how they connect.

---

## File types for knowledge graphs

There is no single “`.kg`” standard. Common interchange formats:

| Format | Extension | Best for |
|---|---|---|
| **Mermaid** | `.md` (fenced `mermaid`) | Docs, GitHub/GitLab rendering |
| **Graphviz DOT** | `.dot` | Layout engines, export to SVG/PNG |
| **JSON Graph / node-link** | `.json` | Apps, APIs, simple tooling |
| **GraphML** | `.graphml` | Gephi, yEd, research tools |
| **GEXF** | `.gexf` | Gephi-centric workflows |
| **RDF / Turtle** | `.ttl`, `.rdf` | Semantic web, ontologies |
| **Cypher / PG** | `.cypher` | Neo4j property graphs |

**This repo ships:**

| File | Format |
|---|---|
| [KNOWLEDGE_GRAPH.md](./KNOWLEDGE_GRAPH.md) (this file) | Human + **Mermaid** diagrams |
| [forge-knowledge-graph.json](./forge-knowledge-graph.json) | **JSON node-link** graph (machine-readable) |
| [forge-knowledge-graph.dot](./forge-knowledge-graph.dot) | **Graphviz DOT** (optional export) |

Render DOT to SVG (if Graphviz installed):

```bash
dot -Tsvg docs/forge-knowledge-graph.dot -o docs/forge-knowledge-graph.svg
```

---

## Legend

| Shape (concept) | Meaning |
|---|---|
| **Person / role** | Who acts |
| **System** | Running software |
| **Artifact** | Document or durable record |
| **Process** | Step or loop |
| **Edge labels** | Relationship type |

Edge verbs used below: `owns`, `writes`, `produces`, `traces_to`, `implements`, `indexes`, `detects`, `feeds`, `serves`.

---

## 1. Core idea

```mermaid
flowchart TB
  subgraph Intent["Alignment"]
    CR[Customer / user reality]
    INT[Team interpretation]
    EXE[Software execution]
  end

  CR -->|captured as| REQ[Requirements]
  INT -->|expressed as| BP[Blueprints]
  EXE -->|delivered as| CODE[Application code]

  REQ -->|traces_to / refined by| BP
  BP -->|decomposed into| WO[Work Orders]
  WO -->|implements| CODE
  CODE -->|validates| REQ

  FG[Forge harness] -->|manufactures| Intent
```

**Thesis:** Coding agents solve *generation*. Forge solves *alignment* — linking intent → interpretation → execution so agents build the right thing.

---

## 2. System context

```mermaid
flowchart LR
  HUMAN[Human operator]
  AGENT[Coding agent<br/>Cursor / Grok / Claude]
  UI[Forge UI :8000/ui]
  CLI[Forge CLI]
  MCP[Forge MCP server]
  API[Forge API]
  VAULT[(Project vault<br/>markdown files)]
  DB[(Graph DB<br/>SQLite / Postgres)]
  APP[(App git repo<br/>real product code)]
  XAI[xAI / LLM API<br/>optional skills]

  HUMAN --> UI
  HUMAN --> CLI
  AGENT --> MCP
  AGENT --> APP

  UI --> API
  CLI --> API
  CLI --> VAULT
  MCP --> DB
  MCP --> VAULT
  API --> VAULT
  API --> DB
  API --> XAI

  VAULT -->|reindex| DB
  APP -->|repo index| DB
  AGENT -->|implements WO| APP
```

---

## 3. Project vault structure (artifacts)

```mermaid
flowchart TB
  P[Project]

  P --> OV[overview/*]
  P --> RQ[requirements/*]
  P --> BP[blueprints/*]
  P --> WO[work-orders/*]
  P --> AR[artifacts/*]
  P --> TS[tests/*]
  P --> CFG[forge.yaml]

  OV --> POD[Product overview docs]
  RQ --> FRD[Feature Requirements FRD]
  FRD --> REQ[REQ-*]
  REQ --> AC[AC-*.*]

  BP --> FND[Foundation blueprint]
  BP --> FBP[Feature blueprint]
  FBP --> CMP[component blocks]

  WO --> WON[WO-####]
  WON -->|traces_to| REQ
  WON -->|traces_to| FBP
```

---

## 4. Entity–relationship graph (domain model)

```mermaid
erDiagram
  PROJECT ||--o{ OVERVIEW_DOC : contains
  PROJECT ||--o{ FRD : contains
  PROJECT ||--o{ REQUIREMENT : contains
  PROJECT ||--o{ ACCEPTANCE_CRITERION : contains
  PROJECT ||--o{ BLUEPRINT : contains
  PROJECT ||--o{ WORK_ORDER : contains
  PROJECT ||--o{ PHASE : contains
  PROJECT ||--o{ REPO : indexes
  PROJECT ||--o{ FEEDBACK : receives
  PROJECT ||--o{ THEME : groups
  PROJECT ||--o{ ALERT : raises

  FRD ||--o{ REQUIREMENT : PART_OF
  REQUIREMENT ||--o{ ACCEPTANCE_CRITERION : PART_OF
  WORK_ORDER }o--o{ REQUIREMENT : TRACES_TO
  WORK_ORDER }o--o{ BLUEPRINT : TRACES_TO
  WORK_ORDER }o--|| PHASE : PART_OF
  FEATURE_BLUEPRINT }o--|| FRD : TRACES_TO
  BLUEPRINT ||--o{ COMPONENT : defines
  REPO ||--o{ CODE_FILE : has
  CODE_FILE ||--o{ CODE_SYMBOL : has
  THEME }o--o{ FEEDBACK : EVIDENCED_BY
  THEME }o--o{ WORK_ORDER : ADDRESSED_BY
  ALERT }o--o| ENTITY : about
```

### Edge types Forge stores

| Edge | Meaning |
|---|---|
| `TRACES_TO` | Downstream work justified by upstream intent |
| `PART_OF` | Hierarchical containment (AC→REQ→FRD, WO→phase) |
| `MENTIONS` | Cross-doc reference (`@Entity`, `#Component`) |
| `IMPLEMENTS` | Code / WO realizes a blueprint or requirement |
| `DRIFTS_FROM` | Detected inconsistency |
| `VALIDATED_BY` | Test coverage of REQ/AC |
| `COMPOSED_OF` | Feature blueprint uses shared capabilities |

---

## 5. Forward + backward delivery loop

```mermaid
flowchart LR
  subgraph Forward
    A[Artifacts / discovery] --> B[Requirements]
    B --> C[Blueprints]
    C --> D[Work Orders]
    D --> E[Code]
    E --> F[Tests / deploy]
  end

  subgraph Backward
    G[User feedback] --> B
    E --> H[Code index]
    H --> I[Drift scan]
    I --> C
    I --> D
  end

  F --> G
```

---

## 6. Modules (product surface)

```mermaid
mindmap
  root((Forge))
    Vault
      Requirements
      Blueprints
      Work Orders
      Artifacts
    Control
      Graph reindex
      Lint
      Drift
      Alerts
    Execution
      MCP tools
      WO status machine
      Agent skills
    Code loop
      Repo sync
      Symbol index
      Hybrid search
    Outer loop
      Feedback
      Themes
      Org templates
    Interfaces
      CLI
      HTTP API
      Web UI
```

---

## 7. Work order lifecycle

```mermaid
stateDiagram-v2
  [*] --> backlog
  backlog --> ready
  backlog --> blocked
  ready --> in_progress
  ready --> backlog
  ready --> blocked
  in_progress --> in_review
  in_progress --> ready
  in_progress --> blocked
  in_review --> done
  in_review --> in_progress
  in_review --> blocked
  blocked --> ready
  blocked --> backlog
  blocked --> in_progress
  done --> in_progress : reopen + reason
  done --> [*]
```

---

## 8. Agent interaction graph

```mermaid
sequenceDiagram
  participant H as Human
  participant F as Forge
  participant A as Coding agent
  participant R as App repo

  H->>F: Write REQ / BP / WO
  H->>F: reindex
  H->>A: Implement next WO
  A->>F: forge_get_next_work_order MCP
  F-->>A: WO + packed context REQ/BP
  A->>R: Code changes
  A->>F: status in_review
  H->>F: repo sync + drift
  F-->>H: Alerts if misaligned
```

### MCP tools (nodes agents can call)

| Tool | Purpose |
|---|---|
| `forge_list_work_orders` | Browse tickets |
| `forge_get_work_order` | Full WO + context pack |
| `forge_get_next_work_order` | Pull next `ready` |
| `forge_update_work_order_status` | Lifecycle transitions |
| `forge_search_context` | Vault + code search |
| `forge_append_execution_log` | Notes while building |
| `forge_report_assumption` | Flag uncertainty |

---

## 9. Roles (production system light)

```mermaid
flowchart TB
  LO[Line Operator<br/>owns feature outcomes]
  FO[Factory Operator<br/>skills, standards, harness]
  FLD[Field Operator<br/>customer / ops signal]

  LO -->|writes / executes| WO[Work Orders]
  FO -->|improves| SK[Skills + templates]
  FLD -->|feeds| FB[Feedback]
  FB --> TH[Themes]
  TH --> WO
  SK --> LO
```

---

## 10. Alignment layers (why the graph exists)

```mermaid
flowchart TB
  O[Ontological<br/>same words mean same things]
  T[Teleological<br/>same definition of success]
  B[Behavioral<br/>same system behavior]
  M[Temporal<br/>stays true over time]
  R[Reflexive<br/>detects its own drift]

  O --> REQ
  T --> REQ
  B --> BP
  B --> WO
  M --> REINDEX[Living docs + reindex]
  R --> DRIFT[Drift + alerts + feedback]
```

---

## 11. How to use this graph with the README

| If you want to… | Look at section | Then do |
|---|---|---|
| Understand the product | §1 Core idea | Read [USAGE.md](../USAGE.md) |
| Run the system | §2 System context | `forge demo reset` + UI |
| Author content | §3 Vault structure | Edit `data/projects/...` |
| Extend the data model | §4 ER + JSON file | Code under `forge/db`, `forge/graph` |
| Ship a feature | §5 Loop + §7 lifecycle | Create WO → MCP → code |
| Wire an agent | §8 Agent graph | `forge mcp serve` |
| Scale across projects | Org templates node | `forge templates promote` |

Machine-readable full graph: **[forge-knowledge-graph.json](./forge-knowledge-graph.json)**  
Graphviz: **[forge-knowledge-graph.dot](./forge-knowledge-graph.dot)**

---

## 12. Node index (quick reference)

| ID | Label | Kind |
|---|---|---|
| `forge` | Forge harness | system |
| `vault` | Project vault | store |
| `graph_db` | Knowledge graph DB | store |
| `requirements` | Requirements module | module |
| `blueprints` | Blueprints module | module |
| `work_orders` | Work Orders module | module |
| `mcp` | MCP server | interface |
| `cli` | CLI | interface |
| `api` | HTTP API | interface |
| `ui` | Web UI | interface |
| `repo_index` | Code index | module |
| `drift` | Drift scanner | process |
| `feedback` | Feedback module | module |
| `themes` | Themes | artifact |
| `org_templates` | Org templates | store |
| `coding_agent` | Coding agent | actor |
| `human` | Human operator | actor |
| `app_repo` | Application repository | store |
| `llm` | LLM provider (e.g. xAI) | system |
