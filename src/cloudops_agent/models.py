"""Role and citation contracts for the printed runbooks."""

from enum import StrEnum

from pydantic import BaseModel


class Role(StrEnum):
    REQUESTER = "requester"
    REVIEWER = "reviewer"
    OPERATOR = "operator"


class RunbookChunk(BaseModel):
    chunk_id: str
    doc_id: str
    title: str
    section: str
    content: str
    allowed_roles: list[Role]
    category: str


class RetrievedChunk(BaseModel):
    chunk_id: str
    doc_id: str
    title: str
    section: str
    content: str
    allowed_roles: list[Role]
    dense_score: float = 0.0
    sparse_score: float = 0.0
    fused_score: float = 0.0
    rerank_score: float | None = None
