"""Optional CPU retrieval over a private in-memory collection."""

from __future__ import annotations

import hashlib

from qdrant_client import QdrantClient
from qdrant_client.http import models as qmodels

from .models import RetrievedChunk, Role, RunbookChunk
from .retrieval import DEFAULT_TOP_N_FINAL, RetrievalMode

DEFAULT_RRF_K = 60
DEFAULT_TOP_K_CANDIDATES = 8
SPARSE_HASH_BUCKETS = 65536


class BGEQdrantRBACRetriever:
    """Two-stage RBAC retriever backed by Qdrant, BAAI/bge-m3, and BAAI/bge-reranker-v2-m3."""

    COLLECTION_NAME = "cloudops_runbooks"

    def __init__(
        self,
        chunks: list[RunbookChunk],
        embedding_model_name: str = "BAAI/bge-m3",
        reranker_model_name: str = "BAAI/bge-reranker-v2-m3",
        candidate_k: int = DEFAULT_TOP_K_CANDIDATES,
    ) -> None:
        from FlagEmbedding import BGEM3FlagModel, FlagReranker

        self._embedder = BGEM3FlagModel(
            embedding_model_name,
            use_fp16=False,
            devices="cpu",
        )
        self._reranker = FlagReranker(
            reranker_model_name,
            use_fp16=False,
            devices="cpu",
        )
        self._candidate_k = candidate_k
        self._client = QdrantClient(location=":memory:")
        self._index_chunks(chunks)

    def close(self) -> None:
        self._client.close()

    def _index_chunks(self, chunks: list[RunbookChunk]) -> None:
        texts = [c.content for c in chunks]
        encoded = self._embedder.encode(
            texts,
            return_dense=True,
            return_sparse=True,
            return_colbert_vecs=False,
        )
        dense_vecs = encoded["dense_vecs"]
        sparse_weights = encoded["lexical_weights"]
        dense_dim = int(dense_vecs.shape[1])

        self._client.create_collection(
            collection_name=self.COLLECTION_NAME,
            vectors_config={
                "dense": qmodels.VectorParams(
                    size=dense_dim,
                    distance=qmodels.Distance.COSINE,
                )
            },
            sparse_vectors_config={
                "sparse": qmodels.SparseVectorParams(),
            },
        )

        points: list[qmodels.PointStruct] = []
        for idx, chunk in enumerate(chunks):
            sparse_indices, sparse_vals = _lexical_dict_to_sparse(sparse_weights[idx])
            points.append(
                qmodels.PointStruct(
                    id=idx,
                    vector={
                        "dense": dense_vecs[idx].tolist(),
                        "sparse": qmodels.SparseVector(
                            indices=sparse_indices,
                            values=sparse_vals,
                        ),
                    },
                    payload={
                        "chunk_id": chunk.chunk_id,
                        "doc_id": chunk.doc_id,
                        "title": chunk.title,
                        "section": chunk.section,
                        "content": chunk.content,
                        "allowed_roles": [r.value for r in chunk.allowed_roles],
                        "category": chunk.category,
                    },
                )
            )
        self._client.upsert(collection_name=self.COLLECTION_NAME, points=points)

    def retrieve(
        self,
        query: str,
        role: Role,
        top_n: int = DEFAULT_TOP_N_FINAL,
        mode: RetrievalMode = "hybrid_rerank",
    ) -> list[RetrievedChunk]:
        encoded = self._embedder.encode(
            [query],
            return_dense=True,
            return_sparse=True,
            return_colbert_vecs=False,
        )
        q_dense = encoded["dense_vecs"][0].tolist()
        q_sparse_idx, q_sparse_val = _lexical_dict_to_sparse(encoded["lexical_weights"][0])
        rbac_filter = qmodels.Filter(
            must=[
                qmodels.FieldCondition(
                    key="allowed_roles",
                    match=qmodels.MatchValue(value=role.value),
                )
            ]
        )
        fetch_limit = max(self._candidate_k, top_n)

        dense_hits = (
            self._client.query_points(
                collection_name=self.COLLECTION_NAME,
                query=q_dense,
                using="dense",
                query_filter=rbac_filter,
                limit=fetch_limit,
            ).points
            if mode in ("dense_only", "hybrid_rrf", "hybrid_rerank")
            else []
        )
        sparse_hits = (
            self._client.query_points(
                collection_name=self.COLLECTION_NAME,
                query=qmodels.SparseVector(indices=q_sparse_idx, values=q_sparse_val),
                using="sparse",
                query_filter=rbac_filter,
                limit=fetch_limit,
            ).points
            if mode in ("sparse_only", "hybrid_rrf", "hybrid_rerank")
            else []
        )

        candidates = _fuse_candidates(dense_hits, sparse_hits, mode)
        if mode != "hybrid_rerank" or not candidates:
            return candidates[:top_n]

        pairs = [[query, c.content] for c in candidates]
        raw_scores = self._reranker.compute_score(pairs, normalize=True)
        scores = (
            [float(raw_scores)]
            if isinstance(raw_scores, (int, float))
            else [float(s) for s in raw_scores]
        )

        reranked = [
            cand.model_copy(update={"rerank_score": score})
            for cand, score in zip(candidates, scores, strict=True)
        ]
        reranked.sort(key=lambda c: c.rerank_score or 0.0, reverse=True)
        return reranked[:top_n]


def _lexical_dict_to_sparse(lexical_weights: dict) -> tuple[list[int], list[float]]:
    bucketed: dict[int, float] = {}
    for token_id, weight in lexical_weights.items():
        val = float(weight)
        if val <= 0.0:
            continue
        if isinstance(token_id, int) or (isinstance(token_id, str) and token_id.isdigit()):
            idx = int(token_id)
        else:
            idx = (
                int(hashlib.sha256(str(token_id).encode("utf-8")).hexdigest()[:8], 16)
                % SPARSE_HASH_BUCKETS
            )
        bucketed[idx] = max(bucketed.get(idx, 0.0), val)
    sorted_items = sorted(bucketed.items())
    return [i for i, _ in sorted_items], [v for _, v in sorted_items]


def _fuse_candidates(
    dense_hits: list,
    sparse_hits: list,
    mode: RetrievalMode,
) -> list[RetrievedChunk]:
    by_chunk: dict[str, RetrievedChunk] = {}
    for rank, point in enumerate(dense_hits, start=1):
        chunk = _point_to_chunk(point)
        rrf = 1.0 / (DEFAULT_RRF_K + rank)
        by_chunk[chunk.chunk_id] = chunk.model_copy(
            update={
                "dense_score": float(point.score),
                "fused_score": float(point.score) if mode == "dense_only" else rrf,
            }
        )

    for rank, point in enumerate(sparse_hits, start=1):
        chunk = _point_to_chunk(point)
        rrf = 1.0 / (DEFAULT_RRF_K + rank)
        existing = by_chunk.get(chunk.chunk_id)
        if existing is None:
            by_chunk[chunk.chunk_id] = chunk.model_copy(
                update={
                    "sparse_score": float(point.score),
                    "fused_score": float(point.score) if mode == "sparse_only" else rrf,
                }
            )
        else:
            by_chunk[chunk.chunk_id] = existing.model_copy(
                update={
                    "sparse_score": float(point.score),
                    "fused_score": existing.fused_score + rrf,
                }
            )

    fused = list(by_chunk.values())
    fused.sort(key=lambda c: c.fused_score, reverse=True)
    return fused


def _point_to_chunk(point) -> RetrievedChunk:
    payload = point.payload
    return RetrievedChunk(
        chunk_id=payload["chunk_id"],
        doc_id=payload["doc_id"],
        title=payload["title"],
        section=payload["section"],
        content=payload["content"],
        allowed_roles=[Role(r) for r in payload["allowed_roles"]],
    )
