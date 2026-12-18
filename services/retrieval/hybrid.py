"""Hybrid dense + lexical retrieval pieces (Phase 2, experiment 2). Pure functions."""
from typing import Dict, List, Sequence

RRF_K = 60


def rrf(rankings: Sequence[Sequence[str]], k: int = RRF_K) -> Dict[str, float]:
    """Reciprocal Rank Fusion: score(d) = sum over rankings of 1 / (k + rank), rank starting at 1."""
    scores: Dict[str, float] = {}
    for ranking in rankings:
        for rank, uid in enumerate(ranking, start=1):
            scores[uid] = scores.get(uid, 0.0) + 1.0 / (k + rank)
    return scores


def fuse(rankings: Sequence[Sequence[str]], k: int = RRF_K) -> List[str]:
    """job_uids by descending RRF score (ties: the one ranked first in the earlier ranking, via stable sort)."""
    scores = rrf(rankings, k)
    order = list(dict.fromkeys(u for r in rankings for u in r))
    return sorted(order, key=lambda u: -scores[u])
