# CloudOps Change Review

A local network change simulator for a fictional print shop. Read a request in English or Chinese, inspect both sides of a connection, approve the difference and verify the result in SQLite.

**Try a partial change.** The monitoring client `stats` can already send traffic. The server `proof` still needs an inbound grant. Roll back the change and the original outbound grant stays in place.

![The reviewer sees the existing outbound grant, one proposed inbound grant and the matching section of the runbook.](docs/change-desk.png)

## Run locally

Use Python 3.11 or newer. The default installation includes the inventory, runbooks, example tickets and recorded model replies. It runs offline after installation.

~~~sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install .
cloudops demo
cloudops serve
~~~

Open [the change desk](http://127.0.0.1:8765). One browser plays the requester, reviewer and operator. The server binds to loopback. Use fictional inputs only. The simulator writes grants to a local database and has no cloud credentials or network-device adapter.

| Try this | What to look for |
| --- | --- |
| `stats → proof metrics` | Approve, apply and roll back. Only the inbound grant changes. |
| `proof → vault https` | After approval, select **Simulate a missing write**. The read-back check fails and restores the snapshot. |
| `render → press ipps` | A temporary hold takes precedence over the permitted route. |
| `desk → proof https` | Both grants already exist. The ticket needs no change. |
| `We need stats to collect metrics from press.` | Request confirmation. Choose `press → stats` to see the policy reject the reverse direction. |

`cloudops demo` uses a disposable database. The browser keeps its history in `outputs/folio.sqlite`. Run `cloudops verify` from the same directory to check the event chain and compare it with the installed grants.

## Where does a model help?

**Service names alone do not justify a model.** Adding a service lookup table solved four of eight shorthand requests. Supporting reversed arrows and server-first wording solved all eight. The model helped with sentences like “The HTTPS client is proof. Its server is vault.”

| Parser | Exact connections | Matching outcomes | Wrong proposals | Model calls |
| --- | ---: | ---: | ---: | ---: |
| Explicit ports | 8/24 | 16/32 | 0 | 0 |
| Rules with service names and reverse direction | 16/24 | 24/32 | 0 | 0 |
| Qwen3-8B with input checks | 23/24 | 30/32 | 1 | 28 |
| Rules first, then Qwen3-8B | 24/24 | 31/32 | 1 | 12 |

These are **parser results before requester confirmation** on a hand-written synthetic regression set. Eight tickets deliberately leave details unresolved. The table counts a wrong proposal whenever a parser would send an incorrect change to the approval queue.

**One mistake changed the design.** A ticket said the initiator was undecided. The model picked a direction anyway. The workshop now holds all model-only suggestions for requester confirmation. On the same set, that leaves 16 requests needing clarification, including eight clear prose tickets. No wrong proposal reaches the reviewer in this set before confirmation.

~~~sh
cloudops evaluate --by-group
cloudops evaluate --errors
~~~

[Inspect the examples](src/cloudops_agent/data/cases.json) · [Read the experiment and failure analysis](RESULTS.md) · [Inspect recorded replies](src/cloudops_agent/data/replay.json)

## How the workflow works

~~~mermaid
flowchart LR
    A[Ticket] --> B{Rules recognize it?}
    B -- Yes --> P[Policy + inventory]
    B -- No --> C[Suggest fields or ask for details]
    C -- Requester confirms --> P
    P -- Missing grants --> R[Reviewer]
    P -- Denied or already set --> X[Record outcome]
    R -- Approve --> W[Apply and read back]
    R -- Decline --> X
    W -- Mismatch --> F[Restore snapshot]
    W -- Match --> V[Verified]
    V -- Optional rollback --> U[Remove owned additions]
~~~

- **Interpretation.** Both parsers share a [service catalog](src/cloudops_agent/data/printshop.yaml). The model sees the request, node names and service aliases. The [policy](src/cloudops_agent/policy.py) checks the confirmed direction, holds and installed grants.
- **Execution.** The [ledger](src/cloudops_agent/workflow.py) serializes writers and recomputes the plan before applying it. A competing change makes a stale plan fail. Repeating the last action returns the existing receipt.
- **Evidence.** Each event includes the preceding event’s digest in its checksum. Verification reconstructs grant ownership and compares it to SQLite. This detects inconsistent edits. A trusted external checkpoint would be needed to detect a full rewrite or a clean truncation.
- **Runbooks.** Search returns sections visible to the current demo role. The UI cites the source section alongside each step. These excerpts guide the reader. They have no authority to change a grant.

## Explore further

~~~sh
cloudops guide "rollback" --role operator
cloudops guide "审批" --role reviewer
~~~

The default search uses BM25 keyword ranking. For the optional CPU search, install `python -m pip install '.[neural]'` and run `cloudops guide "rollback" --role operator --neural`. The first run may download two BGE models. The [neural retriever](src/cloudops_agent/neural.py) filters both Qdrant queries by role, combines dense and sparse ranks, and reranks the candidates in memory.

The browser replays model replies only for exact example tickets. Other inputs use the rules unless you [opt into a local model](RESULTS.md#use-a-local-model).

## Development

~~~sh
python -m pip install -e '.[dev]'
ruff check src scripts tests
ruff format --check src scripts tests
python -m pytest -q
~~~

The tests cover parser disagreements, visibility of runbooks, role checks, competing approvals, missing writes, retries, rollback and ledger integrity. The [API](src/cloudops_agent/api.py) issues all three demo tokens to one browser so you can walk through the whole workflow. Keep the workshop on your machine.
