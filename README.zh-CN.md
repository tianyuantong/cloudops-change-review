# CloudOps Change Review

[![CI](https://img.shields.io/github/actions/workflow/status/tianyuantong/cloudops-change-review/ci.yml?branch=main&style=flat-square&label=CI&color=0f5349)](https://github.com/tianyuantong/cloudops-change-review/actions/workflows/ci.yml)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-0f5349?style=flat-square)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/License-MIT-0f5349?style=flat-square)](LICENSE)

[English](README.md) · 简体中文 · [**在线体验交互演示 →**](https://tianyuantong.github.io/demos/cloudops.html)

CloudOps 是一个本地防火墙变更模拟器。你可以用中英文提交工单，扮演审批人和操作员，看看一条规则怎样生效、怎样撤回。示例里的印刷厂 Folio Press 是虚构的，所有变更都写入本机的 SQLite 数据库。

**试试默认工单 `stats → proof metrics`。** 监控主机 `stats` 要去 `proof` 采集指标。`stats` 已经允许发出请求，只有 `proof` 缺少入站规则。审批时只需补这一条。回滚后，原有的出站规则保持不变。

![默认工单保留出站规则，只新增入站规则。右侧显示变更记录和审批手册。](docs/change-desk.png)

## 什么时候值得用模型？

`press ← stats metrics` 把服务端写在前面。规则只要能识别反向箭头，再查一下服务名，就能读懂。换成 `We need stats to collect metrics from press.`，规则读不懂，模型却能找出同一条连接。

在 [32 张模拟工单](src/cloudops_agent/data/cases.json)里，系统先筛出 4 张需要补充信息的工单。**先用规则处理另外 16 张，模型调用从 28 次降到 12 次。** 这里统计每种方案需要的模型回复数，离线评测直接读取[录制结果](src/cloudops_agent/data/replay.json)。

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/parser-comparison-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="docs/parser-comparison-light.svg">
  <img alt="32 条合成回归工单上的解析策略对比" src="docs/parser-comparison-light.svg">
</picture>

| 解析方式 | 连接信息正确 | 处理结果符合预期 | 错送审批 | 模型调用 |
| --- | ---: | ---: | ---: | ---: |
| 规则只识别正向连接和端口号 | 8/24 | 16/32 | 0 | 0 |
| 加上服务名和反向箭头 | 16/24 | 24/32 | 0 | 0 |
| Qwen3-8B 加输入校验 | 23/24 | 30/32 | 1 | 28 |
| 先用规则，再用模型 | 24/24 | 31/32 | 1 | 12 |
| 再请申请人确认模型建议（默认） | 24/24 | 24/32 | 0 | 12 |

24 张工单给足了信息，发起端、接收端和端口全对才算读对。另有 8 张故意留了疑问，系统应该请申请人补充信息。

### 为什么要让申请人再确认一次？

> proof 和 vault 之间走 HTTPS，谁发起还没定。

模型猜了 `proof → vault`。[服务目录](src/cloudops_agent/data/printshop.yaml)允许两个方向，查目录也看不出申请人想选哪个。

默认流程会请申请人确认模型给出的方向。这样拦下了这次错误，也让 8 张信息完整的自然语言工单多等了一步。**等待确认或补充信息的工单从 7 张增至 16 张。** 统计时申请人还没回答。原来猜错的那张改判正确，但另有 8 张转为等待确认，所以符合预期的结果从 31 张降到 24 张。

```sh
cloudops evaluate --by-group
cloudops evaluate --errors
```

[查看各组结果与出错的工单](RESULTS.md)

## 跑一遍审批和回滚

在项目根目录使用 Python 3.11 或更新版本。

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install .
cloudops demo
cloudops serve
```

`cloudops demo` 在临时数据库里跑完一次变更和回滚。`cloudops serve` 启动网页。打开 `http://127.0.0.1:8765`，按页面提示提交、审批、执行，再点 **Roll back**。

**自己写工单时，默认只用规则解析。** 离线演示按工单原文匹配示例，按需回放预先录好的 Qwen3-8B 回复。要让模型读你新写的句子，请[接入本地模型](RESULTS.md#use-a-local-model)。

| 再试一张工单 | 看看会发生什么 |
| --- | --- |
| `proof → vault https` | 审批后勾选 **Simulate a missing write**。系统发现少写了一条规则，自动恢复原状。 |
| `render → press ipps` | 这条连接平时允许，但印刷团队暂时停用了它。 |
| `desk → proof https` | 两侧都已放行，无需变更。 |
| `We need stats to collect metrics from press.` | 提交后，试着确认反方向 `press → stats`，看看系统为什么拒绝。 |

## 一张工单怎么走

```mermaid
flowchart TD
    A["提交工单"] --> B{"解析结果"}
    B -->|规则读懂| P["核对策略和现有规则"]
    B -->|模型给出建议| C["申请人确认方向"] --> P
    B -->|信息不足| D["请申请人补充信息"]
    P -->|允许且缺少规则| R["审批人核对新增规则"]
    P -->|策略禁止或已放行| X["记录结果"]
    R -->|拒绝| X
    R -->|批准| W["操作员执行并读回规则"]
    W -->|与计划不符| F["恢复原状"]
    W -->|与计划一致| V["变更生效"]
    V -->|需要回滚| U["只撤销本单新增的规则"]
```

[策略判断](src/cloudops_agent/policy.py)决定连接是否允许、两侧各缺什么。[执行程序](src/cloudops_agent/workflow.py)在写入前重新计算一次。审批期间如果别的工单已经补了规则，原计划就会失效。

网页把历史记录保存在 `outputs/folio.sqlite`。在启动服务的目录运行 `cloudops verify`，可以核对每条规则的来源。原有规则应保持不变，新增规则应能追溯到对应的工单。

## 查操作手册

网页按当前角色显示操作提示。命令行默认也用关键词搜索，只返回该角色能看的章节。

```sh
cloudops guide "rollback" --role operator
cloudops guide "审批" --role reviewer
```

想比较关键词和向量检索，可以给命令行加上 `--neural`。[这个选项](src/cloudops_agent/neural.py)合并 Qdrant 返回的关键词和向量检索结果，再用 BGE 重新排序。

```sh
python -m pip install '.[neural]'
cloudops guide "rollback" --role operator --neural
```

## 开发与测试

```sh
python -m pip install -e '.[dev]'
ruff check src scripts tests
ruff format --check src scripts tests
python -m pytest -q
```
