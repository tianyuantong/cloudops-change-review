import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

import pytest

from cloudops_agent.catalog import CATALOG, Flow
from cloudops_agent.evaluation import replay
from cloudops_agent.models import Role
from cloudops_agent.workflow import Conflict, IntegrityError, Ledger, verify_ledger

REQUESTER = Role.REQUESTER
REVIEWER = Role.REVIEWER
OPERATOR = Role.OPERATOR
UPLOAD = "proof → vault https"
PARTIAL = "stats → proof metrics"
UNCERTAIN = "proof 和 vault 之间走 HTTPS，谁发起还没定。"


@pytest.fixture
def ledger(tmp_path: Path) -> Ledger:
    return Ledger(tmp_path / "events.sqlite")


def approve(ledger: Ledger, ticket: str = UPLOAD) -> str:
    submitted = ledger.submit(REQUESTER, ticket)
    return ledger.act(submitted.id, REVIEWER, "approve").id


def test_partial_change_preserves_unrelated_grants_and_survives_restart(ledger: Ledger) -> None:
    first = approve(ledger, PARTIAL)
    applied = ledger.act(first, OPERATOR, "apply")
    assert applied.status == "verified"
    assert applied.proposal.additions == ("studio / inbound / stats → proof · TCP/9090",)
    other = approve(ledger)
    ledger.act(other, OPERATOR, "apply")
    ledger = Ledger(ledger.path)
    assert ledger.act(first, OPERATOR, "rollback").status == "rolled_back"
    assert set(ledger.inventory()) == CATALOG.installed.union(ledger.get(other).proposal.additions)
    assert ledger.get(first).events[-1].digest == verify_ledger(ledger.path)


@pytest.mark.parametrize("text", [UPLOAD, PARTIAL])
def test_readback_failure_restores_snapshot_and_cannot_retry(ledger: Ledger, text: str) -> None:
    before = ledger.inventory()
    key = approve(ledger, text)
    failed = ledger.act(key, OPERATOR, "apply", simulate_failure=True)
    assert failed.status == "restored"
    assert ledger.act(key, OPERATOR, "apply") == failed
    assert ledger.inventory() == before


def test_race_between_conflicting_approvals(ledger: Ledger) -> None:
    keys = [approve(ledger), approve(ledger)]

    def apply(key: str) -> str:
        try:
            return ledger.act(key, OPERATOR, "apply").status
        except Conflict:
            return "conflict"

    with ThreadPoolExecutor(max_workers=2) as workers:
        assert sorted(workers.map(apply, keys)) == ["conflict", "verified"]
    assert ledger.submit(REQUESTER, UPLOAD).status == "no_change"


def test_duplicate_transitions_are_idempotent(ledger: Ledger) -> None:
    key = approve(ledger)
    repeated = ledger.act(key, REVIEWER, "approve")
    assert len(repeated.events) == 2
    with ThreadPoolExecutor(max_workers=2) as workers:
        first, second = workers.map(lambda _: ledger.act(key, OPERATOR, "apply"), range(2))
    assert first == second
    assert len(second.events) == 3
    restored = ledger.act(key, OPERATOR, "rollback")
    assert ledger.act(key, OPERATOR, "rollback") == restored
    with pytest.raises(Conflict):
        ledger.act(key, OPERATOR, "apply")


def test_roles_and_transition_order(ledger: Ledger) -> None:
    with pytest.raises(PermissionError):
        ledger.submit(OPERATOR, UPLOAD)
    key = ledger.submit(REQUESTER, UPLOAD).id
    with pytest.raises(PermissionError):
        ledger.act(key, REQUESTER, "approve")
    with pytest.raises(Conflict):
        ledger.act(key, OPERATOR, "apply")
    assert ledger.act(key, REVIEWER, "decline").status == "declined"
    with pytest.raises(Conflict):
        ledger.act(key, REVIEWER, "approve")
    assert set(ledger.inventory()) == CATALOG.installed


@pytest.mark.parametrize(
    ("ticket", "status"),
    [
        ("render -> press ipps", "denied"),
        ("desk -> vault https", "denied"),
        ("desk -> proof https", "no_change"),
        ("proof -> vault", "review"),
    ],
)
def test_non_actionable_tickets_stay_closed(ledger: Ledger, ticket: str, status: str) -> None:
    item = ledger.submit(REQUESTER, ticket)
    assert item.status == status
    assert not item.proposal.additions
    with pytest.raises(Conflict):
        ledger.act(item.id, REVIEWER, "approve")
    with pytest.raises(Conflict):
        ledger.confirm(item.id, REQUESTER, Flow(source="proof", destination="vault", port=443))


def test_model_guess_requires_separate_requester_confirmation(ledger: Ledger) -> None:
    suggestion = ledger.submit(REQUESTER, UNCERTAIN, "hybrid", replay())
    assert suggestion.status == "review"
    assert suggestion.proposal.additions == ()
    with pytest.raises(Conflict):
        ledger.act(suggestion.id, REVIEWER, "approve")
    corrected = Flow(source="vault", destination="proof", port=443)
    with pytest.raises(PermissionError):
        ledger.confirm(suggestion.id, REVIEWER, corrected)
    with pytest.raises(Conflict):
        ledger.confirm(suggestion.id, REQUESTER, corrected.model_copy(update={"port": 5432}))
    changed = ledger.confirm(suggestion.id, REQUESTER, corrected)
    assert changed.ticket == UNCERTAIN
    assert changed.proposal.flow == corrected
    assert changed.status == "pending"
    assert ledger.confirm(changed.id, REQUESTER, corrected) == changed
    ledger.act(changed.id, REVIEWER, "approve")
    ledger.act(changed.id, OPERATOR, "apply")
    assert CATALOG.installed.union(CATALOG.grants(corrected)) == set(ledger.inventory())


def test_confirmation_uses_current_inventory(ledger: Ledger) -> None:
    suggestion = ledger.submit(REQUESTER, UNCERTAIN, "hybrid", replay())
    ledger.act(approve(ledger), OPERATOR, "apply")
    item = ledger.confirm(
        suggestion.id, REQUESTER, Flow(source="proof", destination="vault", port=443)
    )
    assert item.status == "no_change"


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE events SET record='{}' WHERE seq=1",
        "UPDATE events SET ticket_id='moved' WHERE seq=1",
        "DELETE FROM grants WHERE owner='baseline'",
        "UPDATE grants SET owner='wrong' WHERE owner!='baseline'",
    ],
)
def test_inventory_or_log_edits_stop_operations(ledger: Ledger, sql: str) -> None:
    key = approve(ledger)
    ledger.act(key, OPERATOR, "apply")
    with closing(sqlite3.connect(ledger.path)) as db, db:
        db.execute(sql)
    with pytest.raises(IntegrityError):
        verify_ledger(ledger.path)
    with pytest.raises(IntegrityError):
        ledger.act(key, OPERATOR, "rollback")
