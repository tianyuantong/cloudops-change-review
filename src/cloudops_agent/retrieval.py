"""Search the runbook sections visible to the active demo role."""

from __future__ import annotations

import math
import re
from collections import Counter
from pathlib import Path
from typing import Literal, Protocol

import yaml

from cloudops_agent.models import RetrievedChunk, Role, RunbookChunk

DEFAULT_TOP_N_FINAL = 3
TOKEN_PATTERN = re.compile(r"[a-zA-Z0-9_]+|[\u3400-\u9fff]")
BM25_K1 = 1.5
BM25_B = 0.75

RetrievalMode = Literal["dense_only", "sparse_only", "hybrid_rrf", "hybrid_rerank"]


class Retriever(Protocol):
    """Contract for RBAC-enforced runbook retrieval."""

    def retrieve(
        self,
        query: str,
        role: Role,
        top_n: int = DEFAULT_TOP_N_FINAL,
        mode: RetrievalMode = "hybrid_rerank",
    ) -> list[RetrievedChunk]:
        """Return top_n chunks visible to `role`."""


def load_runbook_chunks(runbooks_dir: Path) -> list[RunbookChunk]:
    """Parse markdown runbooks with YAML frontmatter into section-level chunks."""
    if not runbooks_dir.exists():
        raise FileNotFoundError(f"Runbooks directory does not exist: {runbooks_dir}")

    chunks: list[RunbookChunk] = []
    for md_path in sorted(runbooks_dir.glob("*.md")):
        raw_text = md_path.read_text(encoding="utf-8")
        meta, body = _split_frontmatter(raw_text, md_path)
        doc_id = str(meta["doc_id"])
        title = str(meta["title"])
        category = str(meta.get("category", "general"))
        allowed_roles = [Role(r) for r in meta["allowed_roles"]]

        sections = _split_markdown_sections(body)
        for idx, (section_name, section_text) in enumerate(sections):
            content = f"{title} — {section_name}\n{section_text}".strip()
            chunks.append(
                RunbookChunk(
                    chunk_id=f"{doc_id}#s{idx}",
                    doc_id=doc_id,
                    title=title,
                    section=section_name,
                    content=content,
                    allowed_roles=allowed_roles,
                    category=category,
                )
            )
    return chunks


def _split_frontmatter(raw_text: str, path: Path) -> tuple[dict, str]:
    if not raw_text.startswith("---"):
        raise ValueError(f"Runbook missing YAML frontmatter: {path}")
    parts = raw_text.split("---", 2)
    if len(parts) < 3:
        raise ValueError(f"Malformed YAML frontmatter in {path}")
    meta = yaml.safe_load(parts[1])
    return dict(meta), parts[2].strip()


def _split_markdown_sections(body: str) -> list[tuple[str, str]]:
    sections: list[tuple[str, str]] = []
    current_heading = "Overview"
    current_lines: list[str] = []
    for line in body.splitlines():
        if line.startswith("## "):
            text = "\n".join(current_lines).strip()
            if text and not text.startswith("# "):
                sections.append((current_heading, text))
            current_heading = line[3:].strip()
            current_lines = []
        elif not line.startswith("# "):
            current_lines.append(line)
    tail = "\n".join(current_lines).strip()
    if tail:
        sections.append((current_heading, tail))
    return sections


def _tokenize(text: str) -> list[str]:
    return [tok.lower() for tok in TOKEN_PATTERN.findall(text)]


class LexicalRBACRetriever:
    """Score visible sections with BM25. English words and Chinese characters form tokens."""

    def __init__(self, chunks: list[RunbookChunk]) -> None:
        self._chunks = list(chunks)
        self._tokens = [_tokenize(c.content) for c in self._chunks]
        self._avg_len = (
            sum(len(t) for t in self._tokens) / len(self._tokens) if self._tokens else 1.0
        )
        doc_freq: Counter[str] = Counter()
        for toks in self._tokens:
            for term in set(toks):
                doc_freq[term] += 1
        num_docs = max(len(self._chunks), 1)
        self._idf = {
            term: math.log(1.0 + (num_docs - df + 0.5) / (df + 0.5))
            for term, df in doc_freq.items()
        }

    def retrieve(
        self,
        query: str,
        role: Role,
        top_n: int = DEFAULT_TOP_N_FINAL,
        mode: RetrievalMode = "hybrid_rerank",
    ) -> list[RetrievedChunk]:
        del mode
        query_terms = _tokenize(query)
        scored: list[tuple[float, RunbookChunk]] = []
        for chunk, doc_tokens in zip(self._chunks, self._tokens, strict=True):
            if role not in chunk.allowed_roles:
                continue
            tf = Counter(doc_tokens)
            doc_len = len(doc_tokens)
            score = 0.0
            for term in query_terms:
                if term not in tf:
                    continue
                freq = tf[term]
                idf = self._idf.get(term, 0.0)
                denom = freq + BM25_K1 * (1.0 - BM25_B + BM25_B * doc_len / self._avg_len)
                score += idf * (freq * (BM25_K1 + 1.0)) / denom
            if score > 0.0:
                scored.append((score, chunk))

        scored.sort(key=lambda item: item[0], reverse=True)
        return [
            RetrievedChunk(
                chunk_id=chunk.chunk_id,
                doc_id=chunk.doc_id,
                title=chunk.title,
                section=chunk.section,
                content=chunk.content,
                allowed_roles=chunk.allowed_roles,
                sparse_score=score,
                fused_score=score,
            )
            for score, chunk in scored[:top_n]
        ]
