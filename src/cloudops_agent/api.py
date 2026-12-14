"""A single-user, loopback-only workshop. The browser can play all three roles."""

import secrets
from pathlib import Path
from typing import Annotated

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .catalog import CATALOG, DATA, Flow
from .evaluation import cases, replay
from .models import RetrievedChunk, Role
from .parsers import InvalidReply, Mode, Predict, parse
from .retrieval import LexicalRBACRetriever, load_runbook_chunks
from .workflow import Action, Change, Conflict, IntegrityError, Ledger, checked_plan

WEB = Path(__file__).parent / "web"


class Ticket(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    text: str = Field(min_length=1, max_length=500)


class Step(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    action: Action
    simulate_failure: bool = False


def create_app(path: Path, predict: Predict | None = None) -> FastAPI:
    ledger = Ledger(path)
    retriever = LexicalRBACRetriever(load_runbook_chunks(DATA / "runbooks"))
    recorded = replay()
    fixtures = {case.ticket for case in cases()}
    tokens = {secrets.token_urlsafe(24): role for role in Role}
    app = FastAPI(title="CloudOps · Folio Press", docs_url=None, redoc_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])

    def actor(x_demo_token: Annotated[str | None, Header()] = None) -> Role:
        if x_demo_token not in tokens:
            raise HTTPException(401, "Reload the demo to start a local session.")
        return tokens[x_demo_token]

    DemoActor = Annotated[Role, Depends(actor)]

    def source(ticket: str) -> tuple[Mode, Predict | None]:
        if predict is not None:
            return "hybrid", predict
        if ticket in fixtures:
            return "hybrid", recorded
        return "enhanced", None

    @app.exception_handler(PermissionError)
    @app.exception_handler(Conflict)
    @app.exception_handler(IntegrityError)
    @app.exception_handler(KeyError)
    @app.exception_handler(httpx.HTTPError)
    @app.exception_handler(InvalidReply)
    async def failure(request: Request, exc: Exception) -> JSONResponse:
        if isinstance(exc, KeyError):
            return JSONResponse({"detail": "Ticket not found."}, status_code=404)
        if isinstance(exc, (httpx.HTTPError, InvalidReply)):
            return JSONResponse(
                {"detail": "Local parser unavailable. No change saved."}, status_code=503
            )
        code = 403 if isinstance(exc, PermissionError) else 409
        return JSONResponse({"detail": str(exc)}, status_code=code)

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(
            WEB / "index.html",
            headers={
                "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'; base-uri 'none'",
                "Cache-Control": "no-store",
            },
        )

    @app.get("/api/demo")
    def demo() -> JSONResponse:
        return JSONResponse(
            {
                "tokens": {role: key for key, role in tokens.items()},
                "nodes": CATALOG.nodes,
                "services": CATALOG.services,
                "live": predict is not None,
            },
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/api/examples")
    def examples(role: DemoActor) -> list[dict]:
        return [{"group": case.group, "text": case.ticket} for case in cases()]

    @app.get("/api/history")
    def history(role: DemoActor) -> dict:
        return {"recent": ledger.recent(), "head": ledger.verify()}

    @app.get("/api/guide")
    def guide(
        q: Annotated[str, Query(min_length=1, max_length=500)], role: DemoActor
    ) -> list[RetrievedChunk]:
        return retriever.retrieve(q, role, top_n=2)

    @app.post("/api/preview")
    def preview(ticket: Ticket, role: DemoActor) -> dict:
        mode, provider = source(ticket.text)
        flow = parse(ticket.text, mode, provider)
        proposal = checked_plan(ticket.text, flow, ledger.inventory().keys())
        return {"proposal": proposal, "parser": mode}

    @app.post("/api/changes", status_code=201)
    def submit(ticket: Ticket, role: DemoActor) -> Change:
        return ledger.submit(role, ticket.text, *source(ticket.text))

    @app.get("/api/changes/{change_id}")
    def read(change_id: str, role: DemoActor) -> Change:
        return ledger.get(change_id)

    @app.post("/api/changes/{change_id}/confirm")
    def confirm(change_id: str, flow: Flow, role: DemoActor) -> Change:
        return ledger.confirm(change_id, role, flow)

    @app.post("/api/changes/{change_id}")
    def advance(change_id: str, step: Step, role: DemoActor) -> Change:
        return ledger.act(change_id, role, step.action, simulate_failure=step.simulate_failure)

    app.mount("/web", StaticFiles(directory=WEB), name="assets")
    return app
