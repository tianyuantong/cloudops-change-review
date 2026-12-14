---
doc_id: restore
title: Operator checklist
allowed_roles: [operator]
---
## Verify the change
Read the grants back after the write. The HTTPS upload needs both an outbound grant at proof and an inbound grant at vault. Compare the complete inventory with the expected set.

## Rollback
On verification failure restore the snapshot within the transaction. For a later rollback remove only the additions on the receipt. Keep unrelated grants and the original stats outbound grant.

## 回滚
验证失败时还原本次写入前的状态。手工回滚时只撤销工单新增的授权。
