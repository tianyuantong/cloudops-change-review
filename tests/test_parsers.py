import json
from pathlib import Path

import pytest

from cloudops_agent.catalog import CATALOG, DATA, Flow
from cloudops_agent.evaluation import (
    cases,
    compare,
    mapping_report,
    replay,
    summarize,
    workflow_report,
)
from cloudops_agent.parsers import local_model, parse, prompt_messages
from cloudops_agent.policy import plan


def test_fixtures_have_unique_inputs_and_consistent_labels() -> None:
    samples = cases()
    assert len(samples) == len({case.ticket for case in samples}) == 32
    for case in samples:
        assert plan(case.flow).decision == case.decision
        if case.group in {"alias", "form"}:
            assert parse(case.ticket, "enhanced") == case.flow
        if case.group == "unclear":
            assert parse(case.ticket, "enhanced") is None


def test_rules_and_model_see_the_same_service_vocabulary() -> None:
    request = "vault <- proof HTTPS"
    assert parse(request, "explicit") is None
    assert parse(request, "hybrid") == Flow(source="proof", destination="vault", port=443)
    system = prompt_messages(request)[0]["content"]
    assert json.dumps(CATALOG.services, sort_keys=True) in system
    assert "pending" not in system


@pytest.mark.parametrize(
    "raw",
    [
        "ignored",
        "null",
        '{"source":"proof","destination":"vault","port":"443"}',
        '{"source":"proof","destination":"vault","port":443,"decision":"approved"}',
        '{"source":"proof","destination":"vault","port":5432}',
        '{"source":"proof","destination":"press","port":443}',
        '{"source":"vault","destination":"proof","port":443}',
    ],
)
def test_invalid_model_extractions_fail_closed(raw: str) -> None:
    assert parse("proof → vault https", "model", lambda _: raw) is None


@pytest.mark.parametrize(
    "ticket",
    [
        "proof -> vault",
        "proof -> vault or press https",
        "proof -> vault https tcp/631",
        "Allow proof to vault HTTPS temporarily until Monday",
        "proof -> vault UDP/443",
        "允许 proof 访问 vault https；再开放其他端口",
        "Temporary proof → vault https",
        "proof -> vault: cancel",
        "proof -> vault port 999999",
    ],
)
def test_missing_or_conflicting_fields(ticket: str) -> None:
    assert parse(ticket, "enhanced") is None


@pytest.mark.parametrize(
    "url",
    [
        "https://example.invalid/v1",
        "http://127.0.0.1.example.invalid/v1",
        "http://user@localhost/v1",
        "http://localhost/v1?q=a",
        "file:///dev/null",
    ],
)
def test_live_parser_is_loopback_only(url: str) -> None:
    with pytest.raises(ValueError):
        local_model(url, "test")


def test_frozen_scorecard_and_deployment_gate() -> None:
    assert "4/8 exact" in mapping_report()
    records = compare(replay())
    rows = {
        mode: summarize(row for row in records if row.mode == mode)
        for mode in ("explicit", "enhanced", "model", "hybrid")
    }
    assert [
        (r["exact"], r["matched"], r["review"], r["wrong"], r["calls"]) for r in rows.values()
    ] == [(8, 16, 24, 0, 0), (16, 24, 16, 0, 0), (23, 30, 8, 1, 28), (24, 31, 7, 1, 12)]
    assert "16 need details · 0 wrong proposals · 24/32" in workflow_report(records)


def test_replay_rejects_unseen_inputs_and_missing_prompts(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        replay()("a different prompt")
    changed = json.loads((DATA / "replay.json").read_text(encoding="utf-8"))
    changed["responses"].popitem()
    path = tmp_path / "changed.json"
    path.write_text(json.dumps(changed))
    with pytest.raises(ValueError, match="prompts"):
        replay(path)
