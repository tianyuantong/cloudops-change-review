"""A local change ledger. Each writer gets an isolated SQLite connection and transaction."""

import hashlib
import json
import sqlite3
from collections.abc import Iterator, Set
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel

from .catalog import CATALOG, Flow
from .models import Role
from .parsers import Mode, Predict, parse
from .policy import Plan, plan

Action = Literal["approve", "decline", "apply", "rollback"]
TRANSITIONS = {
    "approve": (Role.REVIEWER, "pending", "approved"),
    "decline": (Role.REVIEWER, "pending", "declined"),
    "apply": (Role.OPERATOR, "approved", "verified"),
    "rollback": (Role.OPERATOR, "verified", "rolled_back"),
}
GENESIS = "0" * 64


class Conflict(Exception):
    """An action would depart from the reviewed plan or current state."""


class IntegrityError(Exception):
    """Stored events and the simulated inventory disagree."""


class Event(BaseModel):
    action: str
    actor: Role
    status: str
    message: str
    time: str
    digest: str


class Change(BaseModel):
    id: str
    ticket: str
    parser: Mode
    proposal: Plan
    status: str
    events: list[Event]


def _inventory(db: sqlite3.Connection) -> dict[str, str]:
    return dict(db.execute("SELECT grant_name, owner FROM grants"))


def _read(db: sqlite3.Connection, change_id: str) -> Change:
    history = list(
        db.execute(
            "SELECT record, digest FROM events WHERE ticket_id = ? ORDER BY seq", (change_id,)
        )
    )
    if not history:
        raise KeyError(change_id)
    records = [dict(json.loads(raw), digest=digest) for raw, digest in history]
    first = records[0]
    events = [Event(**record) for record in records]
    latest = next(record["proposal"] for record in reversed(records) if "proposal" in record)
    return Change(
        id=change_id,
        ticket=first["ticket"],
        parser=first["parser"],
        proposal=Plan.model_validate(latest),
        status=events[-1].status,
        events=events,
    )


def _digest(previous: str, record: str) -> str:
    return hashlib.sha256((previous + record).encode()).hexdigest()


def _append(
    db: sqlite3.Connection,
    change_id: str,
    action: str,
    actor: Role,
    status: str,
    message: str,
    **extra: object,
) -> None:
    previous = db.execute("SELECT digest FROM events ORDER BY seq DESC LIMIT 1").fetchone()
    record = json.dumps(
        {
            "id": change_id,
            "action": action,
            "actor": actor,
            "status": status,
            "time": datetime.now(UTC).isoformat(),
            "message": message,
            **extra,
        },
        sort_keys=True,
        ensure_ascii=False,
    )
    digest = _digest(previous[0] if previous else GENESIS, record)
    db.execute(
        "INSERT INTO events(ticket_id,record,digest) VALUES (?,?,?)", (change_id, record, digest)
    )


def _audit(db: sqlite3.Connection) -> str:
    """Replay the log and compare the recorded owners with the inventory."""
    expected = dict.fromkeys(CATALOG.installed, "baseline")
    previous = GENESIS
    plans = {}
    for change_id, raw, digest in db.execute(
        "SELECT ticket_id,record,digest FROM events ORDER BY seq"
    ):
        if _digest(previous, raw) != digest:
            raise IntegrityError("Event checksum mismatch")
        previous = digest
        event = json.loads(raw)
        if event["id"] != change_id:
            raise IntegrityError("Event assigned to another ticket")
        if "proposal" in event:
            plans[change_id] = event["proposal"]["additions"]
        if event["status"] == "verified":
            expected.update(dict.fromkeys(plans[change_id], change_id))
        if event["status"] == "rolled_back":
            for grant in plans[change_id]:
                del expected[grant]
    if _inventory(db) != expected:
        raise IntegrityError("Inventory differs from the ledger")
    return previous


def _apply(db: sqlite3.Connection, change: Change, simulate_failure: bool) -> None:
    proposal = change.proposal
    before = _inventory(db)
    if plan(proposal.flow, before.keys()) != proposal:
        raise Conflict("The inventory or policy changed. Submit a fresh ticket.")
    expected = before | dict.fromkeys(proposal.additions, change.id)
    db.execute("SAVEPOINT attempt")
    # Drop the final write to exercise the same read-back check as the normal path.
    additions = proposal.additions[:-1] if simulate_failure else proposal.additions
    db.executemany("INSERT INTO grants VALUES (?, ?)", [(item, change.id) for item in additions])
    if _inventory(db) != expected:
        db.execute("ROLLBACK TO attempt")
        db.execute("RELEASE attempt")
        if _inventory(db) != before:
            raise IntegrityError("Failed to restore the snapshot")
        _append(
            db,
            change.id,
            "apply",
            Role.OPERATOR,
            "restored",
            "Read-back failed. Restored and checked the original inventory.",
        )
        return
    db.execute("RELEASE attempt")
    _append(
        db,
        change.id,
        "apply",
        Role.OPERATOR,
        "verified",
        "Read-back matched the plan. Both sides are present.",
    )


def _rollback(db: sqlite3.Connection, change: Change) -> None:
    installed = _inventory(db)
    if any(installed.get(grant) != change.id for grant in change.proposal.additions):
        raise Conflict("This ticket no longer owns its additions.")
    db.execute("DELETE FROM grants WHERE owner = ?", (change.id,))
    _append(
        db,
        change.id,
        "rollback",
        Role.OPERATOR,
        "rolled_back",
        "Removed only this ticket’s additions. Other grants are intact.",
    )


def checked_plan(ticket: str, flow: Flow | None, installed: Set[str]) -> Plan:
    """A model-only interpretation can be shown, but cannot enter the approval queue."""
    if flow is not None and flow != parse(ticket, "enhanced"):
        return Plan(
            flow=flow,
            decision="review",
            reason=(
                "The model suggested this route. Ask the requester to confirm who initiates "
                "the connection and which service they need."
            ),
        )
    return plan(flow, installed)


def verify_ledger(path: Path) -> str:
    """Open an existing database without initializing or repairing it."""
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db, db:
        db.execute("BEGIN")
        return _audit(db)


class Ledger:
    """Serialize writers with BEGIN IMMEDIATE. Keep parsing outside the transaction."""

    def __init__(self, path: Path) -> None:
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            fresh = not db.execute("SELECT 1 FROM sqlite_master WHERE type='table'").fetchone()
            db.execute("""CREATE TABLE IF NOT EXISTS events (
                seq INTEGER PRIMARY KEY, ticket_id TEXT, record TEXT, digest TEXT
            )""")
            db.execute("CREATE INDEX IF NOT EXISTS lookup ON events(ticket_id)")
            db.execute(
                "CREATE TABLE IF NOT EXISTS grants (grant_name TEXT PRIMARY KEY, owner TEXT)"
            )
            if fresh:
                db.executemany(
                    "INSERT OR IGNORE INTO grants VALUES (?, 'baseline')",
                    [(grant,) for grant in CATALOG.installed],
                )
            _audit(db)

    @contextmanager
    def _session(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            _audit(db)
            yield db
            if write:
                _audit(db)

    def verify(self) -> str:
        return verify_ledger(self.path)

    def inventory(self) -> dict[str, str]:
        with self._session() as db:
            return _inventory(db)

    def get(self, change_id: str) -> Change:
        with self._session() as db:
            return _read(db, change_id)

    def recent(self) -> list[dict[str, str]]:
        with self._session() as db:
            rows = db.execute("""
                SELECT ticket_id, record FROM events
                WHERE seq IN (SELECT MAX(seq) FROM events GROUP BY ticket_id)
                ORDER BY seq DESC LIMIT 20""")
            return [{"id": key, "status": json.loads(raw)["status"]} for key, raw in rows]

    def submit(
        self, role: Role, ticket: str, mode: Mode = "enhanced", predict: Predict | None = None
    ) -> Change:
        if role != Role.REQUESTER:
            raise PermissionError("A requester must submit the ticket.")
        if not ticket.strip() or len(ticket) > 500:
            raise ValueError("Use 1 to 500 characters.")
        flow = parse(ticket, mode, predict)
        with self._session(write=True) as db:
            proposal = checked_plan(ticket, flow, _inventory(db).keys())
            change_id = uuid4().hex
            _append(
                db,
                change_id,
                "submit",
                role,
                proposal.decision,
                proposal.reason,
                proposal=proposal.model_dump(),
                ticket=ticket,
                parser=mode,
            )
            return _read(db, change_id)

    def confirm(self, change_id: str, role: Role, flow: Flow) -> Change:
        """Only the requester can resolve a suggested pair. Always re-plan against current state."""
        if role != Role.REQUESTER:
            raise PermissionError("Only the requester can confirm the connection.")
        with self._session(write=True) as db:
            change = _read(db, change_id)
            suggested = change.proposal.flow
            if change.events[-1].action == "confirm" and suggested == flow:
                return change
            if change.status != "review" or not suggested:
                raise Conflict("There is no suggestion to confirm.")
            if {flow.source, flow.destination} != {
                suggested.source,
                suggested.destination,
            } or flow.port != suggested.port:
                raise Conflict("A different service or endpoint requires a new ticket.")
            proposal = plan(flow, _inventory(db).keys())
            message = f"Confirmed {flow.source} → {flow.destination} on TCP/{flow.port}."
            _append(
                db,
                change_id,
                "confirm",
                role,
                proposal.decision,
                message,
                proposal=proposal.model_dump(),
            )
            return _read(db, change_id)

    def act(
        self, change_id: str, role: Role, action: Action, *, simulate_failure: bool = False
    ) -> Change:
        if action not in TRANSITIONS or (simulate_failure and action != "apply"):
            raise Conflict("Invalid action or failure simulation.")
        required, start, end = TRANSITIONS[action]
        if role != required:
            raise PermissionError(f"Only the {required} can perform this action.")
        with self._session(write=True) as db:
            change = _read(db, change_id)
            if change.events[-1].action == action:
                return change
            if change.status != start:
                raise Conflict(f"Cannot {action} a ticket in state {change.status}.")
            if action == "apply":
                _apply(db, change, simulate_failure)
            elif action == "rollback":
                _rollback(db, change)
            else:
                _append(db, change_id, action, role, end, f"Reviewer {end} the exact change list.")
            return _read(db, change_id)
