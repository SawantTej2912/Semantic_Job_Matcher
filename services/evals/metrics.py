"""
Ranking metrics over graded labels (0-3) plus bootstrap confidence intervals. Pure python/numpy.

`ranking` = list of job_uids, best first. `labels` = {job_uid: grade} for the query (judged pairs only);
unjudged results count as grade 0. Relevant = grade >= 2.
"""
import math
from typing import Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np

REL_THRESHOLD = 2


def _gain(g: int) -> float:
    return 2.0 ** g - 1.0


def dcg(grades: Sequence[int]) -> float:
    return sum(_gain(g) / math.log2(i + 2) for i, g in enumerate(grades))


def ndcg_at_k(ranking: List[str], labels: Dict[str, int], k: int = 10) -> Optional[float]:
    """None when the query has no gain at all (ideal DCG = 0)."""
    ideal = dcg(sorted(labels.values(), reverse=True)[:k])
    if ideal == 0:
        return None
    return dcg([labels.get(u, 0) for u in ranking[:k]]) / ideal


def recall_at_k(ranking: List[str], labels: Dict[str, int], k: int) -> Optional[float]:
    relevant = {u for u, g in labels.items() if g >= REL_THRESHOLD}
    if not relevant:
        return None
    return len(relevant & set(ranking[:k])) / len(relevant)


def mrr_at_k(ranking: List[str], labels: Dict[str, int], k: int = 10) -> Optional[float]:
    if not any(g >= REL_THRESHOLD for g in labels.values()):
        return None
    for i, u in enumerate(ranking[:k]):
        if labels.get(u, 0) >= REL_THRESHOLD:
            return 1.0 / (i + 1)
    return 0.0


def judged_at_k(ranking: List[str], labels: Dict[str, int], k: int = 10) -> float:
    top = ranking[:k]
    return sum(1 for u in top if u in labels) / len(top) if top else 0.0


def precision_at_k(ranking: List[str], labels: Dict[str, int], k: int = 10) -> Optional[float]:
    """Binary precision (grade >= 2) over the top k; unjudged count as non-relevant. None when there is no ranking."""
    top = ranking[:k]
    if not top:
        return None
    return sum(1 for u in top if labels.get(u, 0) >= REL_THRESHOLD) / k


METRICS: Dict[str, Callable] = {
    'ndcg@10': lambda r, l: ndcg_at_k(r, l, 10),
    'recall@10': lambda r, l: recall_at_k(r, l, 10),
    'recall@30': lambda r, l: recall_at_k(r, l, 30),
    'mrr@10': lambda r, l: mrr_at_k(r, l, 10),
    'precision@10': lambda r, l: precision_at_k(r, l, 10),
    'judged@10': lambda r, l: judged_at_k(r, l, 10),
    'judged@30': lambda r, l: judged_at_k(r, l, 30),
}


def max_company_share_at_k(ranking: List[str], companies: Dict[str, str], k: int = 10) -> Optional[float]:
    """Largest number of results of one company in the top k, divided by k (diversity; lower is more diverse)."""
    top = ranking[:k]
    if not top:
        return None
    counts: Dict[str, int] = {}
    for u in top:
        c = companies.get(u, u)  # unknown company counts as its own company
        counts[c] = counts.get(c, 0) + 1
    return max(counts.values()) / k


def distinct_companies_at_k(ranking: List[str], companies: Dict[str, str], k: int = 10) -> Optional[float]:
    top = ranking[:k]
    if not top:
        return None
    return float(len({companies.get(u, u) for u in top}))


COMPANY_METRICS: Dict[str, Callable] = {
    'max_company_share@10': lambda r, c: max_company_share_at_k(r, c, 10),
    'distinct_companies@10': lambda r, c: distinct_companies_at_k(r, c, 10),
}


def per_query_metrics(rankings: Dict[str, List[str]], labels: Dict[str, Dict[str, int]],
                      companies: Optional[Dict[str, str]] = None) -> Dict[str, Dict[str, Optional[float]]]:
    """{metric: {query_id: value or None}} over queries that have labels. `companies` = {job_uid: company key}
    adds the diversity metrics (they need no labels)."""
    out = {m: {} for m in METRICS}
    if companies is not None:
        out.update({m: {} for m in COMPANY_METRICS})
    for qid, ranking in rankings.items():
        if qid not in labels:
            continue
        for m, fn in METRICS.items():
            out[m][qid] = fn(ranking, labels[qid])
        if companies is not None:
            for m, fn in COMPANY_METRICS.items():
                out[m][qid] = fn(ranking, companies)
    return out


def bootstrap_ci(values: Sequence[float], n_resamples: int = 1000, seed: int = 13, alpha: float = 0.05) -> Tuple[float, float, float]:
    """(mean, lo, hi): percentile bootstrap over queries."""
    v = np.asarray(values, dtype=float)
    if v.size == 0:
        return float('nan'), float('nan'), float('nan')
    rng = np.random.default_rng(seed)
    means = v[rng.integers(0, v.size, size=(n_resamples, v.size))].mean(axis=1)
    return float(v.mean()), float(np.quantile(means, alpha / 2)), float(np.quantile(means, 1 - alpha / 2))


def paired_bootstrap(a: Dict[str, float], b: Dict[str, float], n_resamples: int = 1000, seed: int = 13,
                     alpha: float = 0.05) -> dict:
    """Compare system b against a on shared queries: mean(b - a) with CI and P(diff <= 0) (one-sided bootstrap p)."""
    keys = sorted(set(a) & set(b))
    diff = np.asarray([b[k] - a[k] for k in keys], dtype=float)
    if diff.size == 0:
        return {'n': 0, 'mean_diff': float('nan'), 'ci': [float('nan'), float('nan')], 'p_le_zero': float('nan')}
    rng = np.random.default_rng(seed)
    means = diff[rng.integers(0, diff.size, size=(n_resamples, diff.size))].mean(axis=1)
    return {'n': int(diff.size), 'mean_diff': float(diff.mean()),
            'ci': [float(np.quantile(means, alpha / 2)), float(np.quantile(means, 1 - alpha / 2))],
            'p_le_zero': float((means <= 0).mean())}


def summarize(per_query: Dict[str, Dict[str, Optional[float]]], n_resamples: int = 1000, seed: int = 13) -> Dict[str, dict]:
    out = {}
    for m, by_q in per_query.items():
        vals = [v for v in by_q.values() if v is not None]
        mean, lo, hi = bootstrap_ci(vals, n_resamples, seed)
        out[m] = {'mean': mean, 'ci95': [lo, hi], 'n_queries': len(vals), 'n_excluded_no_relevant': len(by_q) - len(vals)}
    return out


def compare_systems(system_pq: Dict[str, Dict[str, Optional[float]]], baseline_pq: Dict[str, Dict[str, Optional[float]]],
                    query_ids: Sequence[str], metric_names: Sequence[str], n_resamples: int = 1000, seed: int = 13) -> Dict[str, dict]:
    """Per metric: system mean, baseline mean, delta and paired-bootstrap CI of the delta on `query_ids` where both are defined."""
    out = {}
    for m in metric_names:
        ids = [q for q in query_ids if system_pq[m].get(q) is not None and baseline_pq[m].get(q) is not None]
        a = {q: baseline_pq[m][q] for q in ids}
        b = {q: system_pq[m][q] for q in ids}
        pb = paired_bootstrap(a, b, n_resamples, seed)
        bonf = paired_bootstrap(a, b, n_resamples, seed, alpha=0.05 / 3)  # three variants compared in Phase 2 exp. 1
        out[m] = {'n': pb['n'], 'system_mean': float(np.mean(list(b.values()))) if ids else float('nan'),
                  'baseline_mean': float(np.mean(list(a.values()))) if ids else float('nan'),
                  'delta': pb['mean_diff'], 'delta_ci95': pb['ci'], 'delta_ci_bonferroni3': bonf['ci'], 'p_le_zero': pb['p_le_zero']}
    return out


def mean_delta_by_group(system_pq, baseline_pq, groups: Dict[str, List[str]], metric_names: Sequence[str]) -> Dict[str, dict]:
    """Mean (system - baseline) per group of query ids (means only, no CIs)."""
    out = {}
    for g, qids in sorted(groups.items()):
        out[g] = {'n_queries': len(qids)}
        for m in metric_names:
            d = [system_pq[m][q] - baseline_pq[m][q] for q in qids
                 if system_pq[m].get(q) is not None and baseline_pq[m].get(q) is not None]
            out[g][m] = float(np.mean(d)) if d else None
    return out
