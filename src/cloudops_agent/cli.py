"""Command-line entry points for the simulator, evaluation and runbook search."""

import argparse
import json
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from .catalog import DATA
from .evaluation import compare, mapping_report, replay, report, workflow_report
from .models import Role
from .parsers import local_model
from .retrieval import LexicalRBACRetriever, load_runbook_chunks
from .workflow import Ledger, verify_ledger

DEFAULT_PATH = Path("outputs/folio.sqlite")


def demo() -> None:
    with TemporaryDirectory() as directory:
        ledger = Ledger(Path(directory) / "demo.sqlite")
        before = ledger.inventory()
        change = ledger.submit(Role.REQUESTER, "stats → proof metrics")
        print(f"Ticket   {change.ticket}\nPlan     {change.proposal.reason}")
        for grant in change.proposal.additions:
            print(f"       + {grant}")
        for role, action in [
            (Role.REVIEWER, "approve"),
            (Role.OPERATOR, "apply"),
            (Role.OPERATOR, "rollback"),
        ]:
            change = ledger.act(change.id, role, action)
            print(f"{change.status:12} {change.events[-1].message}")
        if ledger.inventory() != before:
            raise RuntimeError("Rollback changed the starting inventory")
        print("Initial inventory restored.")


def search(args: argparse.Namespace) -> None:
    chunks = load_runbook_chunks(DATA / "runbooks")
    role = Role(args.role)
    if args.neural:
        from .neural import BGEQdrantRBACRetriever

        with closing(BGEQdrantRBACRetriever(chunks)) as index:
            hits = index.retrieve(args.query, role)
    else:
        hits = LexicalRBACRetriever(chunks).retrieve(args.query, role)
    for hit in hits:
        print(f"[{hit.chunk_id}] {hit.content}\n")


def options() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="cloudops", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("demo", help="Approve, verify and roll back a disposable change")
    serve = commands.add_parser("serve", help="Open a local workshop on 127.0.0.1")
    serve.add_argument("--port", type=int, default=8765)
    verify = commands.add_parser("verify", help="Compare recorded grant owners with the inventory")
    for subcommand in (serve, verify):
        subcommand.add_argument("--db", type=Path, default=DEFAULT_PATH)
    evaluate = commands.add_parser("evaluate", help="Compare four extraction paths")
    evaluate.add_argument("--by-group", action="store_true")
    evaluate.add_argument("--errors", action="store_true")
    evaluate.add_argument("--recording", type=Path)
    for subcommand in (serve, evaluate):
        subcommand.add_argument("--url", help="Loopback chat server base URL, including /v1")
        subcommand.add_argument("--model", help="Model name for live queries")
    guide = commands.add_parser("guide", help="Find visible runbook sections")
    guide.add_argument("query")
    guide.add_argument("--role", choices=list(Role), default="requester")
    guide.add_argument("--neural", action="store_true", help="Use optional BGE and Qdrant on CPU")
    return parser


def main() -> None:
    parser = options()
    args = parser.parse_args()
    if args.command == "demo":
        return demo()
    if args.command == "guide":
        return search(args)
    if args.command == "verify":
        if not args.db.is_file():
            parser.error("No ledger found. Start the workshop first.")
        verify_ledger(args.db)
        print("Grant ownership matches the change log.")
        return
    if bool(args.url) != bool(args.model) or (args.url and getattr(args, "recording", None)):
        parser.error("Use --url and --model together, or supply only --recording")
    predict = local_model(args.url, args.model) if args.url else None
    if args.command == "serve":
        import uvicorn

        from .api import create_app

        uvicorn.run(create_app(args.db, predict), host="127.0.0.1", port=args.port)
        return
    print("Live model" if predict else "Recorded model replies", "· before requester confirmation")
    rows = compare(predict or (replay(args.recording) if args.recording else replay()))
    print(report(rows, by_group=args.by_group))
    print(mapping_report())
    print(workflow_report(rows))
    if args.errors:
        for row in rows:
            if row.parsed != row.case.flow or row.decision != row.case.decision:
                print(
                    json.dumps(
                        {
                            "mode": row.mode,
                            "ticket": row.case.ticket,
                            "expected": row.case.decision,
                            "observed": row.decision,
                            "expected_flow": row.case.flow.model_dump() if row.case.flow else None,
                            "parsed": row.parsed.model_dump() if row.parsed else None,
                        },
                        ensure_ascii=False,
                    )
                )
