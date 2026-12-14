# CloudOps Change Review

[![CI](https://img.shields.io/github/actions/workflow/status/tianyuantong/cloudops-change-review/ci.yml?branch=main&style=flat-square&label=CI&color=0f5349)](https://github.com/tianyuantong/cloudops-change-review/actions/workflows/ci.yml)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-0f5349?style=flat-square)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/License-MIT-0f5349?style=flat-square)](LICENSE)

[English](README.md) · 简体中文

一个本地网络变更评审工作台：解析中英文访问申请工单，核对跨区连接两侧的策略差量，并在 SQLite 账本中完成审批、下发、读回校验与回滚。标准工单由确定性规则直接处理，只有在遇到自由文本表述时才调用 Qwen3-8B。

项目按“跨安全区互访需同时核对源端出向与目的端入向策略”的双侧防火墙流程建模，内置一套脱敏的示例资产拓扑（`Folio Press`）。以 `stats → proof metrics` 为例，出向规则已存在，系统只提议补齐缺失的入向规则；回滚时也只撤回本次新增的入向规则，不影响原有出向放行。

![评审台界面：展示已存在的出向策略、待审批的入向增量、操作账本及按角色过滤的变更手册摘录。](docs/change-desk.png)

## 模型到底在什么地方有用？

**只靠服务名缩写，不足以引入大模型。** 给规则解析器补上服务目录表和反向箭头语法后，8 条带简称或服务端前置的工单全部零调用解出。Qwen3-8B 真正帮上忙的地方，是类似“*The HTTPS client is proof. Its server is vault.*”或中文自然语言这类非标句式。

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/parser-comparison-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="docs/parser-comparison-light.svg">
  <img alt="32 条合成回归工单上的解析策略对比" src="docs/parser-comparison-light.svg">
</picture>

| 解析策略 | 精准提取（24 条完整工单） | 结果匹配（32 条全集） | 误提单数 | 模型调用次数 |
| --- | ---: | ---: | ---: | ---: |
| 仅显式端口 | 8/24 | 16/32 | 0 | 0 |
| 增强规则（服务别名 + 反向箭头） | 16/24 | 24/32 | 0 | 0 |
| Qwen3-8B + 资产校验 | 23/24 | 30/32 | 1 | 28 |
| 规则优先，失败再走 Qwen3-8B | 24/24 | 31/32 | 1 | 12 |
| **规则优先 + 申请人确认护栏（默认）** | **24/24** | **24/32\*** | **0** | **12** |

*\*32 条测试集中有 8 条故意缺失关键信息。启用确认护栏后，所有仅靠模型给出的解析结果都先交申请人确认再进入审批队列，使流向评审员的误提单从 1 降为 0。*

**一次踩坑改写了架构。** 某条测试工单明确写了“谁发起连接还没定”，但模型依然猜了一个方向；由于该服务双向都符合策略，单纯的资产与规则校验拦不住这次幻觉。因此工作台改为将所有纯模型解析结果强制挂起等待申请人确认，在把模型调用量从 28 次压到 12 次（-57%）的同时，消除了未经确认的误提单。

```sh
cloudops evaluate --by-group
cloudops evaluate --errors
```

[回归测试用例](src/cloudops_agent/data/cases.json) · [完整实验与坏例分析（英文）](RESULTS.md) · [离线模型回放记录](src/cloudops_agent/data/replay.json)

## 工作流与核心机制

```mermaid
flowchart LR
    A["中英文工单"] --> B{"规则能识别？"}
    B -- "是" --> P["策略 + 资产核查"]
    B -- "否" --> C["Qwen3-8B 提取 / 追问"]
    C -- "申请人确认" --> P
    P -- "存在缺失策略" --> R["评审员审批"]
    P -- "拒绝或已存在" --> X["记录结论"]
    R -- "批准" --> W["下发并读回校验"]
    R -- "拒绝" --> X
    W -- "读回不一致" --> F["恢复变更前快照"]
    W -- "一致" --> V["已验证"]
    V -- "按需回滚" --> U["仅撤回本次新增"]
```

- **解析与策略分离。** 规则与模型共用同一份[服务目录](src/cloudops_agent/data/printshop.yaml)。连接方向经确认后，由确定性[策略引擎](src/cloudops_agent/policy.py)统一判断方向、临时冻结与已有放行，模型不直接修改防火墙状态。
- **串行执行与读回回滚。** [状态账本](src/cloudops_agent/workflow.py)串行化并发写入，下发前按最新状态重算变更计划（过期审批直接失败）；每次写入后做读回校验，一旦发现缺失自动恢复变更前快照。
- **哈希链审计。** 每条事件记录都嵌入上一条事件的摘要。`cloudops verify` 从事件链重放归属关系并与 SQLite 策略表对账，用于发现不一致的篡改。
- **按角色隔离的手册检索。** 检索只返回当前角色（`requester` / `reviewer` / `operator`）可见的操作段落并在界面旁标注出处；手册只作提示，不具备直接修改策略的权限。

## 本地运行

需要 Python 3.11+。默认安装包已内置示例资产、运维手册、测试工单与离线录制的 Qwen3-8B 回复，安装后可完全离线运行：

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install .
cloudops demo
cloudops serve
```

在浏览器打开 `http://127.0.0.1:8765`（单浏览器可切换申请人、评审员、操作员三个角色），推荐体验这 5 个场景：

| 输入工单 | 观察重点 |
| --- | --- |
| `stats → proof metrics` | 审批、下发再回滚，观察只有入向规则被新增和撤回。 |
| `proof → vault https` | 审批后勾选 **Simulate a missing write**，观察读回失败并自动恢复快照。 |
| `render → press ipps` | 验证生效中的临时冻结规则优先于常规允许路径。 |
| `desk → proof https` | 两侧规则均已存在，工单直接收敛为 `no_change`。 |
| `We need stats to collect metrics from press.` | 触发确认护栏；刻意选择 `press → stats` 验证策略拒绝反向访问。 |

`cloudops demo` 使用临时库；Web 界面会把历史写入 `outputs/folio.sqlite`，在同目录运行 `cloudops verify` 可核对哈希链与当前策略表。

## 可选神经检索（Qdrant）与本地模型

手册检索默认使用离线 BM25 关键词排序：

```sh
cloudops guide "rollback" --role operator
cloudops guide "审批" --role reviewer
```

如需开启基于 Qdrant + BGE 重排的 CPU 混合检索：

```sh
python -m pip install '.[neural]'
cloudops guide "rollback" --role operator --neural
```

[神经检索模块](src/cloudops_agent/neural.py)会先按角色过滤 Qdrant 查询，再融合稠密与稀疏排序并在内存中重排。如需把离线回复切换为本地 OpenAI 兼容模型服务，见 [RESULTS.md](RESULTS.md#use-a-local-model)。

## 开发与测试

```sh
python -m pip install -e '.[dev]'
ruff check src scripts tests
ruff format --check src scripts tests
python -m pytest -q
```

测试覆盖解析分歧、角色手册可见性、并发审批竞争、模拟写漏回滚、幂等重试、部分回滚与账本哈希校验。

> **边界说明：** 本仓库为基于 SQLite 的本地回环模拟器，使用虚构示例拓扑，不含任何云厂商凭据或真实网络设备驱动。
