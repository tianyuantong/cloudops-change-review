# CloudOps Change Review

[![CI](https://img.shields.io/github/actions/workflow/status/tianyuantong/cloudops-change-review/ci.yml?branch=main&style=flat-square&label=CI&color=0f5349)](https://github.com/tianyuantong/cloudops-change-review/actions/workflows/ci.yml)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-0f5349?style=flat-square)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/License-MIT-0f5349?style=flat-square)](LICENSE)

English · [简体中文](README.zh-CN.md) · [**Try the interactive demo →**](https://tianyuantong.github.io/demos/cloudops.html)

CloudOps simulates firewall changes on your laptop. Submit a ticket in English or Chinese, review the proposed rules, then apply or roll back the change. The demo uses a fictional print shop, Folio Press, and stores all changes in SQLite.

**Start with `stats → proof metrics`.** The monitoring host `stats` needs to collect metrics from `proof`. The outbound rule already exists on `stats`. Only `proof` needs a new inbound rule. Roll back the change and the original outbound rule stays in place.

![The reviewer keeps the outbound rule and adds one inbound rule. The change log and reviewer guide appear on the right.](docs/change-desk.png)

## Where does the model help?

In `press ← stats metrics`, the server comes first. A service lookup and a reverse arrow are enough to parse it. Now try `We need stats to collect metrics from press.` The rules miss it, but Qwen3-8B reads it correctly.

An initial check sets aside four of the [32 synthetic tickets](src/cloudops_agent/data/cases.json) for clarification. **Handling another 16 with rules cuts model calls from 28 to 12.** The counts show how many replies each approach needs. The offline comparison uses [recorded replies](src/cloudops_agent/data/replay.json).

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/parser-comparison-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="docs/parser-comparison-light.svg">
  <img alt="Parser comparison across 32 synthetic tickets" src="docs/parser-comparison-light.svg">
</picture>

| Parser | Correct connections | Outcomes matching the reference | Wrong proposals | Model calls |
| --- | ---: | ---: | ---: | ---: |
| Forward direction and port number | 8/24 | 16/32 | 0 | 0 |
| Add service names and reverse arrows | 16/24 | 24/32 | 0 | 0 |
| Qwen3-8B with input checks | 23/24 | 30/32 | 1 | 28 |
| Rules first, then Qwen3-8B | 24/24 | 31/32 | 1 | 12 |
| Also ask the requester to confirm model suggestions (default) | 24/24 | 24/32 | 0 | 12 |

For the 24 complete tickets, the client, server and port must all match. The other eight tickets call for clarification.

### Why ask the requester to confirm?

> proof 和 vault 之间走 HTTPS，谁发起还没定。
>
> Use HTTPS between proof and vault. We haven't decided which host initiates the connection.

The model guessed `proof → vault`. The [service catalog](src/cloudops_agent/data/printshop.yaml) allows both directions, so a policy check alone cannot tell which one the requester wants.

Asking the requester to confirm model suggestions kept that guess out of the approval queue. It also held back eight clear requests written in prose. **Tickets awaiting input rose from 7 to 16.** Before anyone replies, the uncertain ticket now matches the reference, but eight clear tickets no longer do. That takes the score from 31 to 24.

```sh
cloudops evaluate --by-group
cloudops evaluate --errors
```

[See the breakdown and the two mistakes](RESULTS.md)

## Try a change and roll it back

Run these commands from the project root with Python 3.11 or later.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install .
cloudops demo
cloudops serve
```

`cloudops demo` applies and rolls back a change in a temporary database. `cloudops serve` starts the web app. Open `http://127.0.0.1:8765` in your browser. Follow the prompts to submit, approve and apply the first ticket. Then select **Roll back**.

**By default, the app uses only rules for tickets you write yourself.** The offline demo can replay recorded Qwen3-8B replies for exact sample tickets. To try the model on your own sentences, [connect a local model](RESULTS.md#use-a-local-model).

| Try another ticket | What to look for |
| --- | --- |
| `proof → vault https` | After approval, select **Simulate a missing write**. The app detects the missing rule and restores the original rules. |
| `render → press ipps` | The print team has temporarily paused an otherwise permitted connection. |
| `desk → proof https` | Both sides already allow the connection. Nothing changes. |
| `We need stats to collect metrics from press.` | Submit the ticket and confirm the reverse direction, `press → stats`. See why the policy rejects it. |

## From request to rollback

```mermaid
flowchart TD
    A["Submit ticket"] --> B{"Parsing result"}
    B -->|Rule match| P["Check policy and existing rules"]
    B -->|Model suggestion| C["Requester confirms direction"] --> P
    B -->|Missing details| D["Ask for clarification"]
    P -->|Allowed but incomplete| R["Review proposed rules"]
    P -->|Denied or already allowed| X["Record outcome"]
    R -->|Decline| X
    R -->|Approve| W["Apply and read back rules"]
    W -->|Mismatch| F["Restore original rules"]
    W -->|Match| V["Change verified"]
    V -->|Roll back| U["Remove only this ticket's additions"]
```

The [policy](src/cloudops_agent/policy.py) determines which rules are missing and whether the connection is allowed. The [operator step](src/cloudops_agent/workflow.py) checks again before writing. If another ticket changed the plan during review, the app stops and asks for a fresh ticket.

The web app saves history in `outputs/folio.sqlite`. Run `cloudops verify` from the same directory to replay changes and rollbacks. It checks each rule against the original inventory or the ticket that added it.

## Search the runbooks

The web app shows guidance for the current role. The command line also defaults to keyword search and returns only sections that role can read.

```sh
cloudops guide "rollback" --role operator
cloudops guide "审批" --role reviewer
```

To compare keyword search with hybrid search, try the [optional command-line retriever](src/cloudops_agent/neural.py). It combines keyword and vector matches from Qdrant and uses BGE to rerank them.

```sh
python -m pip install '.[neural]'
cloudops guide "rollback" --role operator --neural
```

## Development

```sh
python -m pip install -e '.[dev]'
ruff check src scripts tests
ruff format --check src scripts tests
python -m pytest -q
```
