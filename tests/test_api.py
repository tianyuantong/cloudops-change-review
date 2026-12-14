import asyncio
from pathlib import Path

import httpx
from fastapi import FastAPI

from cloudops_agent.api import create_app
from cloudops_agent.catalog import DATA
from cloudops_agent.models import Role
from cloudops_agent.retrieval import LexicalRBACRetriever, load_runbook_chunks


def test_local_workshop(tmp_path: Path) -> None:
    asyncio.run(exercise(create_app(tmp_path / "local.sqlite")))


async def exercise(app: FastAPI) -> None:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
        assert "Change desk" in (await client.get("/")).text
        assert (await client.get("/web/app.js")).status_code == 200
        assert (
            await client.get("/api/demo", headers={"Host": "untrusted.invalid"})
        ).status_code == 400
        assert (await client.get("/api/history")).status_code == 401
        tokens = (await client.get("/api/demo")).json()["tokens"]

        def headers(role: str) -> dict[str, str]:
            return {"X-Demo-Token": tokens[role]}

        requester = headers("requester")
        ticket = {"text": "proof → vault https"}
        assert (
            await client.post("/api/preview", headers=requester, json=ticket)
        ).status_code == 200
        assert (await client.get("/api/history", headers=requester)).json()["recent"] == []
        invalid = await client.post(
            "/api/changes", headers=requester, json={**ticket, "role": "operator"}
        )
        assert invalid.status_code == 422
        created = await client.post("/api/changes", headers=requester, json=ticket)
        assert created.status_code == 201
        path = "/api/changes/" + created.json()["id"]
        denied = await client.post(path, headers=requester, json={"action": "approve"})
        assert denied.status_code == 403
        early = await client.post(path, headers=headers("operator"), json={"action": "apply"})
        assert early.status_code == 409
        await client.post(path, headers=headers("reviewer"), json={"action": "approve"})
        failure = await client.post(
            path, headers=headers("operator"), json={"action": "apply", "simulate_failure": True}
        )
        assert failure.json()["status"] == "restored"
        assert (await client.get(path, headers=requester)).json() == failure.json()
        assert (await client.get("/api/changes/missing", headers=requester)).status_code == 404
        assert (await client.get("/api/guide?q=rollback", headers=requester)).json() == []
        notes = await client.get("/api/guide?q=rollback", headers=headers("operator"))
        assert notes.json()[0]["doc_id"] == "restore"


def test_live_parser_outage_does_not_create_a_ticket(tmp_path: Path) -> None:
    def unavailable(_: str) -> str:
        raise httpx.ReadTimeout("model unavailable")

    async def check() -> None:
        app = create_app(tmp_path / "offline.sqlite", unavailable)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://localhost"
        ) as client:
            tokens = (await client.get("/api/demo")).json()["tokens"]
            client.headers["X-Demo-Token"] = tokens["requester"]
            assert (
                await client.post("/api/changes", json={"text": "free prose"})
            ).status_code == 503
            assert (await client.get("/api/history")).json()["recent"] == []
            assert (
                await client.post("/api/changes", json={"text": "proof → vault https"})
            ).status_code == 201

    asyncio.run(check())


def test_bilingual_visibility_filters() -> None:
    index = LexicalRBACRetriever(load_runbook_chunks(DATA / "runbooks"))
    for role in Role:
        hits = index.retrieve("审批 回滚 连接 client verify rollback", role, top_n=20)
        assert hits and all(role in chunk.allowed_roles for chunk in hits)
    assert index.retrieve("回滚", Role.OPERATOR)[0].doc_id == "restore"
    assert not index.retrieve("审批", Role.REQUESTER)
