# CloudOps Change Review

[![CI](https://img.shields.io/github/actions/workflow/status/tianyuantong/cloudops-change-review/ci.yml?branch=main&style=flat-square&label=CI&color=0f5349)](https://github.com/tianyuantong/cloudops-change-review/actions/workflows/ci.yml)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-0f5349?style=flat-square)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/License-MIT-0f5349?style=flat-square)](LICENSE)

English · [简体中文](README.zh-CN.md)

Parse English or Chinese network change tickets, check both sides of a connection against policy, and apply or roll back the diff in SQLite. Rules handle standard tickets; Qwen3-8B only runs on free-form prose.

The workbench uses a sample print-shop inventory (`Folio Press`) modeled on dual-side firewall reviews, where a cross-zone link needs both an outbound and an inbound grant. For `stats → proof metrics`, the outbound grant already exists, so the reviewer approves only the inbound addition. Rolling back removes that addition and leaves the original outbound grant intact.

![The reviewer sees the existing outbound grant, one proposed inbound grant, the change log, and the matching runbook section.](docs/change-desk.png)

## Where does a model help?

**Service names alone do not justify a model.** Adding a service lookup table and reverse-arrow grammar solved all eight shorthand and server-first tickets without calling an LLM. The model helped on free-form bilingual sentences like *"The HTTPS client is proof. Its server is vault."*

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/parser-comparison-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="docs/parser-comparison-light.svg">
  <img alt="Parser comparison across 32 synthetic tickets" src="docs/parser-comparison-light.svg">
</picture>

| Parser | Exact connections (24 full) | Matching outcomes (32 total) | Wrong proposals | Model calls |
| --- | ---: | ---: | ---: | ---: |
| Explicit ports | 8/24 | 16/32 | 0 | 0 |
| Rules with service names and reverse arrows | 16/24 | 24/32 | 0 | 0 |
| Qwen3-8B with input checks | 23/24 | 30/32 | 1 | 28 |
| Rules first, then Qwen3-8B | 24/24 | 31/32 | 1 | 12 |
| **Rules first + confirmation gate (default)** | **24/24** | **24/32\*** | **0** | **12** |

*\*Eight tickets deliberately leave details unresolved. Under the default confirmation gate, all model-only suggestions wait for explicit requester confirmation before entering the reviewer queue, cutting wrong proposals from 1 to 0.*

**One mistake changed the design.** A ticket stated that the initiator was undecided, yet Qwen3-8B still picked a direction. Because both directions were allowed for that service, catalog checks did not catch it. Holding all model-only suggestions for requester confirmation blocks that error while cutting model calls from 28 to 12 (-57%).

```sh
cloudops evaluate --by-group
cloudops evaluate --errors
```

[Regression cases](src/cloudops_agent/data/cases.json) · [Experiment & failure analysis](RESULTS.md) · [Recorded model replies](src/cloudops_agent/data/replay.json)

## How the workflow works

```mermaid
flowchart LR
    A["Ticket (EN / ZH)"] --> B{"Rules recognize it?"}
    B -- "Yes" --> P["Policy + inventory"]
    B -- "No" --> C["Qwen3-8B suggest / ask"]
    C -- "Requester confirms" --> P
    P -- "Missing grants" --> R["Reviewer"]
    P -- "Denied or already set" --> X["Record outcome"]
    R -- "Approve" --> W["Apply and read back"]
    R -- "Decline" --> X
    W -- "Mismatch" --> F["Restore snapshot"]
    W -- "Match" --> V["Verified"]
    V -- "Optional rollback" --> U["Remove owned additions"]
```

- **Interpretation.** Both parsers share one [service catalog](src/cloudops_agent/data/printshop.yaml). Once a connection is confirmed, the [policy](src/cloudops_agent/policy.py) checks direction, holds, and installed grants. The model never writes firewall state directly.
- **Execution.** The [ledger](src/cloudops_agent/workflow.py) serializes writers and recomputes the plan before applying it, so stale approvals fail. After each write, the operator step reads back installed grants and restores the snapshot on any mismatch.
- **Evidence.** Each event includes the previous event's digest in its checksum. `cloudops verify` reconstructs grant ownership from the chain and compares it with SQLite to flag inconsistent edits.
- **Runbooks.** Search returns only sections visible to the active role (`requester`, `reviewer`, `operator`) and cites the source section beside each UI step. Excerpts guide the reader and carry no authority to change grants.

## Run locally

Requires Python 3.11 or newer. The default package bundles the inventory, runbooks, sample tickets, and recorded Qwen3-8B replies so everything runs offline after installation.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install .
cloudops demo
cloudops serve
```

Open `http://127.0.0.1:8765` in a browser. One session plays all three roles so you can walk through these five cases:

| Try this | What to look for |
| --- | --- |
| `stats → proof metrics` | Approve, apply, and roll back. Only the inbound grant changes. |
| `proof → vault https` | After approval, select **Simulate a missing write**. Read-back fails and restores the snapshot. |
| `render → press ipps` | A temporary hold overrides an otherwise permitted route. |
| `desk → proof https` | Both grants already exist, so the ticket resolves as `no_change`. |
| `We need stats to collect metrics from press.` | Trigger requester confirmation. Pick `press → stats` to see policy reject the reverse direction. |

`cloudops demo` uses a disposable database. The browser writes history to `outputs/folio.sqlite`. Run `cloudops verify` from the same directory to verify the event chain against the grant table.

## Optional neural RAG and local model

Runbook search defaults to offline BM25 keyword ranking:

```sh
cloudops guide "rollback" --role operator
cloudops guide "审批" --role reviewer
```

For CPU hybrid search with Qdrant and BGE reranking:

```sh
python -m pip install '.[neural]'
cloudops guide "rollback" --role operator --neural
```

The [neural retriever](src/cloudops_agent/neural.py) filters both Qdrant queries by role, combines dense and sparse ranks, and reranks candidates in memory. To use a live OpenAI-compatible local model server instead of recorded replies, see [RESULTS.md](RESULTS.md#use-a-local-model).

## Development

```sh
python -m pip install -e '.[dev]'
ruff check src scripts tests
ruff format --check src scripts tests
python -m pytest -q
```

Tests cover parser disagreements, role-based runbook visibility, competing approvals, simulated write failures, retries, partial rollback, and ledger integrity.

> **Scope:** Local loopback simulator backed by SQLite with a sample inventory and no cloud credentials or network-device adapters.
