# What the model adds

Run `cloudops evaluate --by-group` to replay the comparison. Use `cloudops evaluate --errors` to see the reference fields and output for each disagreement.

## Inputs and labels

Each [row](src/cloudops_agent/data/cases.json) contains a group, a ticket, a reference connection or `null`, and an expected outcome. The connection has a client, a server and a TCP port. The reference outcomes include 15 requests for approval, six denials, three existing connections and eight requests for clarification.

Each parser starts from the same [fictional inventory](src/cloudops_agent/data/printshop.yaml). No outcome changes the next case. The author wrote both the examples and the grammar. These cases check behavior and expose regressions. They cannot estimate production accuracy, time saved or incident reduction.

| Group | Example | Explicit | Enhanced | Model | Rules first |
| --- | --- | ---: | ---: | ---: | ---: |
| Numeric port | `proof -> vault tcp/443` | 8/8 | 8/8 | 8/8 | 8/8 |
| Service alias | `press ← stats metrics` | 0/8 | 8/8 | 7/8 | 8/8 |
| Free text | `从 render 向 vault 发起 HTTPS 连接。` | 0/8 | 0/8 | 8/8 | 8/8 |
| Unresolved | `proof -> vault` | 8/8 | 8/8 | 7/8 | 7/8 |

The first three rows count exact connections. The last row counts correct requests for clarification. The model column includes deterministic input and output checks.

## Read the scorecard

| Field | What it counts |
| --- | --- |
| Fields | Correct client, server and port together on the 24 fully specified tickets |
| Outcome | Match with the reference decision across all 32 cases |
| Review | Tickets needing clarification, including correct abstentions |
| Wrong proposals | Pending proposals with the wrong flow or with a reference outcome other than pending |
| Model calls | Logical requests per strategy, including invalid replies, before sharing replies across strategies |

`pending` requires reviewer approval. `review` requires more information. `denied` and `no_change` stop the process. The [comparison](src/cloudops_agent/evaluation.py) uses [one policy](src/cloudops_agent/policy.py) after extraction for all four strategies.

### Why a lookup table matters

The explicit parser recognizes a forward connection with a numeric port. Adding only the service table solves four of eight alias cases. The remaining four put the server first. Adding the reverse grammar solves those too. Both the enhanced rules and the model use the same node names and service table.

Four requests hit a common early check for qualifiers or compound requests. The model strategy therefore asks for 28 replies. The rules-first strategy resolves another 16 requests before the model, leaving 12. Both paths use identical replies when they request the same prompt. The recorder captures all 32 replies, including the four that the evaluator skips.

### Two instructive failures

1. **Service mistaken for a host.** On `press ← stats metrics`, Qwen returned `metrics` as the server. The inventory check rejected the unknown server. The rules-first path read the arrow correctly.
2. **Plausible but unsupported direction.** The ticket `proof 和 vault 之间走 HTTPS，谁发起还没定。` names both endpoints and says the initiator is undecided. The model supplied `proof → vault`. Both directions are permitted for this service. A catalog check alone cannot recover the missing intent.

### What the workshop changes

The [workflow](src/cloudops_agent/workflow.py) places any interpretation supported only by the model in `review`. It proposes no grants. The requester can explicitly confirm either direction for the same pair and service. The server records the original ticket and confirmation, checks the latest inventory and enforces the policy again. A new service or endpoint requires a new request.

| Rules-first path | Matching outcomes | Need clarification | Wrong proposals |
| --- | ---: | ---: | ---: |
| Before the confirmation requirement | 31/32 | 7 | 1 |
| Workshop before any requester input | 24/32 | 16 | 0 |

The second row includes ten pending requests, four denials and two existing connections. The eight well-specified prose tickets also wait for confirmation. No simulated user response is scored. The current evidence supports assisted form filling. It does not show fewer human reviews than enhanced rules.

## Replay offline

The bundled [recording](src/cloudops_agent/data/replay.json) contains the model identifier, weight fingerprint, runtime, decoding settings and responses keyed by a hash of the exact prompt. The [prompt](src/cloudops_agent/parsers.py) contains no reference decisions or permitted routes. A changed case file or missing prompt stops replay.

## Use a local model

With an OpenAI-compatible chat server listening on loopback, supply the server's model name. The following commands use the example port 18947. Only the second command opens the workshop.

~~~sh
cloudops evaluate --url http://127.0.0.1:18947/v1 --model Qwen3-8B --by-group
cloudops serve --url http://127.0.0.1:18947/v1 --model Qwen3-8B
~~~

For a new recording, place the locally served file at `outputs/model.gguf` and supply the actual runtime in the command below. The recorder reads the file to compute a fingerprint. The operator must ensure the server uses that same file.

~~~sh
python scripts/record.py --url http://127.0.0.1:18947/v1 --model Qwen3-8B \
  --runtime 'llama.cpp c1d0e7a00, CPU, 4 threads, context 1024, one slot, reasoning budget 0' \
  --weights outputs/model.gguf --output outputs/new-replies.json
cloudops evaluate --recording outputs/new-replies.json --by-group
~~~

### Rebuild the recorded model file

This step is optional. The original run used the local snapshot `mlx-community/Qwen3-8B-4bit` at revision `545dc4251c05440727734bcd94334791f6ab0192`. Set `SNAPSHOT` to that snapshot directory. The [repacking script](scripts/repack_qwen.py) checks the input fingerprint, copies the four-bit codes and splits each group into two Q4_1 blocks. It converts the shared scale and bias to half precision.

~~~sh
python -m pip install gguf==0.19.0 numpy==2.5.5
mkdir -p outputs
python scripts/repack_qwen.py "$SNAPSHOT" outputs/model.gguf
llama-server -m outputs/model.gguf -ngl 0 --device none -t 4 -tb 4 -np 1 -c 1024 \
  --host 127.0.0.1 --port 18947 --jinja --reasoning-budget 0 --no-webui
~~~

The capture used Python 3.12 on an Apple silicon CPU, temperature zero, thinking disabled and an 80-token limit. Exact replies can vary with the server and hardware. The offline comparison always uses the saved replies.
