# CloudOps Change Review

[![CI](https://img.shields.io/github/actions/workflow/status/tianyuantong/cloudops-change-review/ci.yml?branch=main&style=flat-square&label=CI&color=0f5349)](https://github.com/tianyuantong/cloudops-change-review/actions/workflows/ci.yml)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-0f5349?style=flat-square)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/License-MIT-0f5349?style=flat-square)](LICENSE)

A bilingual (English / Chinese) network change-review workbench combining **rules-first ticket parsing**, **Qwen3-8B prose extraction**, **deterministic dual-side firewall policy checks**, **RBAC-filtered runbook retrieval**, and **verified SQLite rollback**.

Modeled on dual-side firewall workflows where every cross-zone connection needs both outbound and inbound grants, the workbench uses a self-contained sample inventory (`Folio Press`) so you can inspect every step offline—including partial grants, read-back verification failures, and hash-chained rollbacks.

![Change desk showing an existing outbound grant, one proposed inbound grant, the change log, and the matching reviewer runbook.](docs/change-desk.png)

> *Example (`stats → proof metrics`): the outbound grant already exists, so the planner proposes only the missing inbound grant. Rolling back removes the inbound addition while preserving the original outbound grant.*

---

## Why Rules-First + Qwen3-8B

**Service aliases alone do not justify an LLM.** Adding a deterministic service lookup table and reverse-arrow grammar solves all shorthand and server-first requests without calling a model. The LLM earns its keep on free-form bilingual prose such as *"The HTTPS client is proof. Its server is vault."*

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/parser-comparison-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="docs/parser-comparison-light.svg">
  <img alt="Benchmark comparing parser strategies across 32 synthetic tickets" src="docs/parser-comparison-light.svg">
</picture>

| Parser strategy | Exact connections (24 full) | Matching outcomes (32 total) | Wrong proposals | Model calls |
| --- | ---: | ---: | ---: | ---: |
| Explicit ports | 8/24 | 16/32 | 0 | 0 |
| Enhanced rules (service aliases + reverse arrows) | 16/24 | 24/32 | 0 | 0 |
| Qwen3-8B with catalog checks | 23/24 | 30/32 | 1 | 28 |
| **Rules first → Qwen3-8B (before confirmation gate)** | **24/24** | **31/32** | **1** | **12** |
| **Rules first → Qwen3-8B + confirmation gate (default)** | **24/24** | **24/32*** | **0** | **12** |

*\*Eight tickets deliberately omit required details. Under the confirmation gate, all model-only interpretations wait for explicit requester confirmation before entering the approval queue, reducing wrong proposals reaching the reviewer from **1 → 0**.*

**How one failure shaped the guardrail:** When a ticket stated that the connection initiator was undecided, the model picked a direction anyway—and because both directions were policy-legal, catalog validation could not catch the hallucinated intent. Holding model-only suggestions for requester confirmation eliminates that failure class while cutting model calls by **57%** (`28 → 12`).

```sh
cloudops evaluate --by-group
cloudops evaluate --errors
```

[Regression cases](src/cloudops_agent/data/cases.json) · [Full experiment & failure analysis](RESULTS.md) · [Offline model replay](src/cloudops_agent/data/replay.json)

---

## Architecture & Safety Guarantees

```mermaid
flowchart LR
    A["Ticket (EN / ZH)"] --> B{"Rules recognize it?"}
    B -- "Yes" --> P["Policy + Inventory Check"]
    B -- "No" --> C["Qwen3-8B Suggest / Ask"]
    C -- "Requester confirms" --> P
    P -- "Missing grants" --> R["Reviewer Queue"]
    P -- "Denied or already set" --> X["Record Outcome"]
    R -- "Approve" --> W["Apply & Read Back"]
    R -- "Decline" --> X
    W -- "Mismatch" --> F["Restore Snapshot"]
    W -- "Match" --> V["Verified"]
    V -- "Optional rollback" --> U["Remove Owned Additions"]
```

- **Deterministic policy boundary:** Both parsers share one [service catalog](src/cloudops_agent/data/printshop.yaml). Once a connection is confirmed, the [policy engine](src/cloudops_agent/policy.py) deterministically evaluates direction, temporary holds, and existing grants—the model never writes firewall state directly.
- **Serialized execution & read-back rollback:** The [ledger](src/cloudops_agent/workflow.py) serializes concurrent writers, recomputes plans against current state (failing stale approvals), and reads back applied grants after every write—automatically restoring the pre-change snapshot on mismatch.
- **Hash-chained audit trail:** Each event embeds the previous event's digest. `cloudops verify` replays grant ownership from the event chain and cross-checks it against the SQLite grant table to detect inconsistent edits.
- **Role-scoped runbook retrieval:** Search returns only excerpts visible to the active role (`requester`, `reviewer`, `operator`) and cites the exact section beside each UI step. Runbook excerpts inform decisions; they carry no authority to alter grants.

---

## Run Locally

Requires Python 3.11+. The default package bundles the inventory, runbooks, sample tickets, and recorded Qwen3-8B replies so everything runs offline out of the box.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install .
cloudops demo
cloudops serve
```

Open `http://127.0.0.1:8765` in your browser (a single session plays all three roles) and try these five scenarios:

| Scenario ticket | What to test |
| --- | --- |
| `stats → proof metrics` | Approve, apply, and roll back—only the new inbound grant is added and later removed. |
| `proof → vault https` | After approval, enable **Simulate a missing write** to watch read-back fail and restore the snapshot. |
| `render → press ipps` | Verify that an active temporary hold overrides an otherwise permitted route. |
| `desk → proof https` | Confirm that tickets with both grants already installed resolve cleanly as `no_change`. |
| `We need stats to collect metrics from press.` | Trigger the confirmation gate; pick `press → stats` to see policy reject the reverse direction. |

`cloudops demo` runs against a disposable database; the web UI persists history to `outputs/folio.sqlite`. Run `cloudops verify` from the same directory to validate the hash chain against installed grants.

---

## Optional Neural RAG & Local LLM

Runbook search defaults to offline BM25 ranking:

```sh
cloudops guide "rollback" --role operator
cloudops guide "审批" --role reviewer
```

To enable hybrid dense + sparse retrieval with Qdrant and BGE reranking (CPU):

```sh
python -m pip install '.[neural]'
cloudops guide "rollback" --role operator --neural
```

The [neural retriever](src/cloudops_agent/neural.py) applies role filtering before both Qdrant queries, fuses dense and sparse ranks, and reranks candidates in memory. To swap recorded replies for a live OpenAI-compatible local model server, see [RESULTS.md](RESULTS.md#use-a-local-model).

---

## Development

```sh
python -m pip install -e '.[dev]'
ruff check src scripts tests
ruff format --check src scripts tests
python -m pytest -q
```

Tests cover parser disagreements, RBAC runbook visibility, competing approvals, simulated write failures, idempotent retries, partial rollback, and ledger hash verification.

> **Scope:** This repository is a local loopback simulator backed by SQLite with a fictional sample inventory and no cloud credentials or network-device adapters.
