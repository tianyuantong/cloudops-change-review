"""Load the closed, synthetic service catalog used by each parser and the simulator."""

from dataclasses import dataclass
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field

DATA = Path(__file__).parent / "data"


class Flow(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)
    source: str
    destination: str
    port: int = Field(ge=1, le=65535)


@dataclass(frozen=True)
class Catalog:
    nodes: dict[str, str]
    services: dict[str, int]
    routes: frozenset[Flow]
    holds: frozenset[Flow]
    installed: frozenset[str]

    def grants(self, flow: Flow) -> tuple[str, str]:
        """Both enforcement points must permit the same directed connection."""
        src = self.nodes[flow.source]
        dst = self.nodes[flow.destination]
        key = f"{flow.source} → {flow.destination} · TCP/{flow.port}"
        return f"{src} / outbound / {key}", f"{dst} / inbound / {key}"

    def valid(self, flow: Flow) -> bool:
        return (
            flow.source in self.nodes
            and flow.destination in self.nodes
            and flow.source != flow.destination
            and flow.port in self.services.values()
        )


def load_catalog() -> Catalog:
    spec = yaml.safe_load((DATA / "printshop.yaml").read_text(encoding="utf-8"))

    def connection(src: str, dst: str, service: str) -> Flow:
        return Flow(source=src, destination=dst, port=spec["services"][service])

    routes = frozenset(connection(*row) for row in spec["routes"])
    holds = frozenset(connection(*row) for row in spec["holds"])
    catalog = Catalog(spec["nodes"], spec["services"], routes, holds, frozenset())
    if not holds <= routes or not all(catalog.valid(flow) for flow in routes):
        raise ValueError("Invalid catalog routes")
    grants = set()
    for src, dst, service, direction in spec["installed"]:
        flow = connection(src, dst, service)
        if flow not in routes or flow in holds:
            raise ValueError("Baseline outside permitted routes")
        grants.add(catalog.grants(flow)[("outbound", "inbound").index(direction)])
    return Catalog(catalog.nodes, catalog.services, routes, holds, frozenset(grants))


CATALOG = load_catalog()
