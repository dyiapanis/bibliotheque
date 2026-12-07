"""Bibliothèque search: query embed + store KNN."""
from __future__ import annotations

import numpy as np

from . import store
from .engine import embed_query


def search(root: str, query: str, k: int = 5, kind: str | None = None,
           include_thumbnails: bool = True) -> list[dict]:
    """Hybrid: semantic (EG2 cosine) + keyword (FTS5 BM25) fused by RRF.

    """
    qvec = embed_query(query)
    c = store.connect(root)
    try:
        store.stamp_touch(c)  # first touch claims (or verifies) the embedder stamp
        semantic = store.search(c, qvec, k=max(k, 10), kind=kind,
                                include_thumbnails=include_thumbnails)
        keyword = store.keyword_search(c, query, k=max(k, 10), kind=kind,
                                       include_thumbnails=include_thumbnails)
        blended = store.rrf_blend(semantic, keyword, k=k)
        # semantic-only corpora (no fts rows, e.g. legacy stores) fall back cleanly
        return blended if blended else semantic
    finally:
        c.close()
