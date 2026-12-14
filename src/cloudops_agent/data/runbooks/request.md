---
doc_id: request
title: Connection requests
allowed_roles: [requester, reviewer, operator]
---
## Identify the client
The client starts the connection. For an HTTPS upload from proof to vault, enter “proof → vault https”. Reversing the arrow changes the request.

## One service at a time
Use HTTPS for web traffic, IPPS for print jobs, postgres for database access or metrics for monitoring. Include one source and one destination. For a temporary request, ask a reviewer about the expiry.

## 连接方向
写明发起连接的客户端、接收连接的服务端和一个服务名。校样服务要上传文件到归档服务，可以写“允许 proof 访问 vault https”。
