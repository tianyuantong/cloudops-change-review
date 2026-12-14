"""Deterministic policy for one connection across a pair of zones."""

from collections.abc import Set
from typing import Literal

from pydantic import BaseModel, ConfigDict

from .catalog import CATALOG, Flow

Decision = Literal["pending", "denied", "no_change", "review"]


class Plan(BaseModel):
    model_config = ConfigDict(frozen=True)
    flow: Flow | None
    decision: Decision
    reason: str
    additions: tuple[str, ...] = ()


def plan(flow: Flow | None, installed: Set[str] = CATALOG.installed) -> Plan:
    if flow is None or not CATALOG.valid(flow):
        return Plan(
            flow=None,
            decision="review",
            reason="Confirm the client, server and one TCP service before resubmitting.",
        )
    if flow in CATALOG.holds:
        return Plan(flow=flow, decision="denied", reason="The print team has paused this route.")
    if flow not in CATALOG.routes:
        return Plan(flow=flow, decision="denied", reason="The service catalog excludes this route.")
    missing = tuple(grant for grant in CATALOG.grants(flow) if grant not in installed)
    if not missing:
        return Plan(flow=flow, decision="no_change", reason="Both sides already allow this flow.")
    reason = (
        "Both zones need a new grant."
        if len(missing) == 2
        else "Keep the existing grant. Add the missing side only."
    )
    return Plan(flow=flow, decision="pending", reason=reason, additions=missing)
