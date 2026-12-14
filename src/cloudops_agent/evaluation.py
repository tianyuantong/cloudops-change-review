"""Compare the parsers against the same labeled tickets and initial inventory."""

import hashlib
import json
from collections.abc import Iterable
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import get_args

from .catalog import CATALOG, DATA, Flow
from .parsers import Mode, Predict, mapping_only, parse, prompt_key
from .policy import Decision, plan
from .workflow import checked_plan


@dataclass(frozen=True)
class Case:
    group: str
    ticket: str
    flow: Flow | None
    decision: Decision


def cases() -> list[Case]:
    rows = json.loads((DATA / "cases.json").read_text(encoding="utf-8"))
    return [
        Case(
            group,
            ticket,
            Flow(source=triple[0], destination=triple[1], port=triple[2]) if triple else None,
            decision,
        )
        for group, ticket, triple, decision in rows
    ]


def replay(path: Path = DATA / "replay.json") -> Predict:
    fixture = json.loads(path.read_text(encoding="utf-8"))
    if (
        fixture["manifest"]["cases_sha256"]
        != hashlib.sha256((DATA / "cases.json").read_bytes()).hexdigest()
    ):
        raise ValueError("The recorded case set has changed")
    responses = fixture["responses"]
    if set(responses) != {prompt_key(case.ticket) for case in cases()}:
        raise ValueError("Recorded responses do not match the current prompts")

    def predict(ticket: str) -> str:
        try:
            return responses[prompt_key(ticket)]
        except KeyError as exc:
            raise ValueError("No recorded response for this ticket") from exc

    return predict


@dataclass(frozen=True)
class Observation:
    mode: Mode
    case: Case
    parsed: Flow | None
    decision: Decision
    used_model: bool

    @property
    def wrong_proposal(self) -> bool:
        return self.decision == "pending" and (
            self.case.decision != "pending" or self.parsed != self.case.flow
        )


def compare(predict: Predict) -> list[Observation]:
    """Cache across modes so both see the identical response to each prompt."""
    cached = lru_cache(maxsize=128)(predict)
    calls = 0

    def counted(ticket: str) -> str:
        nonlocal calls
        calls += 1
        return cached(ticket)

    observations = []
    for case in cases():
        for mode in get_args(Mode):
            before = calls
            flow = parse(case.ticket, mode, counted)
            observations.append(Observation(mode, case, flow, plan(flow).decision, calls > before))
    return observations


def summarize(observations: Iterable[Observation]) -> dict[str, int]:
    rows = list(observations)
    clear = [row for row in rows if row.case.flow is not None]
    return {
        "total": len(rows),
        "clear": len(clear),
        "exact": sum(row.parsed == row.case.flow for row in clear),
        "matched": sum(row.decision == row.case.decision for row in rows),
        "review": sum(row.decision == "review" for row in rows),
        "wrong": sum(row.wrong_proposal for row in rows),
        "calls": sum(row.used_model for row in rows),
    }


def report(observations: list[Observation], *, by_group: bool = False) -> str:
    lines = ["Group       Parser        Fields    Outcome   Review  Wrong proposals  Model calls"]
    groups = ["all"]
    if by_group:
        groups.extend(dict.fromkeys(row.case.group for row in observations))
    for group in groups:
        for mode in get_args(Mode):
            counts = summarize(
                row for row in observations if row.mode == mode and group in ("all", row.case.group)
            )
            exact = "{exact}/{clear}".format(**counts) if counts["clear"] else "—"
            actions = "{matched}/{total}".format(**counts)
            lines.append(
                f"{group:<12}{mode:<12}{exact:>7}   {actions:>8}{counts['review']:>9}"
                f"{counts['wrong']:>17}{counts['calls']:>13}"
            )
    return "\n".join(lines)


def mapping_report() -> str:
    """Isolate service-name lookup from the reverse-arrow grammar."""
    named = [case for case in cases() if case.group == "alias"]
    matched = sum(mapping_only(case.ticket) == case.flow for case in named)
    return f"Alias cases · forward grammar + service lookup alone · {matched}/{len(named)} exact"


def workflow_report(rows: list[Observation]) -> str:
    """Separate deployment policy from the extraction experiment."""
    hybrid = [row for row in rows if row.mode == "hybrid"]
    checked = [
        Observation(
            row.mode,
            row.case,
            row.parsed,
            checked_plan(row.case.ticket, row.parsed, CATALOG.installed).decision,
            row.used_model,
        )
        for row in hybrid
    ]
    counts = summarize(checked)
    pending = sum(row.decision == "pending" for row in checked)
    return (
        f"Workshop · before requester input · {pending} pending · "
        f"{counts['review']} need details · {counts['wrong']} wrong proposals · "
        f"{counts['matched']}/{counts['total']} matching outcomes"
    )
