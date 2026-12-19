"""
Human audit of LLM labels: deterministic stratified sample, label store, and agreement statistics.

The sample is ~20% of judged pairs, taken per LLM-grade stratum by md5 order, then interleaved across strata by
within-stratum rank so any prefix is itself roughly stratified (the user can stop early). The LLM grade is never
sent to the labelling UI.
"""
import hashlib
import json
import math
import os
from typing import Dict, Iterable, List, Optional, Set, Tuple

from services.evals import store

AUDIT_FRACTION = 0.2
AUDIT_SEED = 'audit-v1'
LABELER = 'user'
QUEUE_SEED = 13
HOLDOUT_LABELER = 'user_holdout'  # never mixed with the 'user' labels of the audit / review queues
HOLDOUT_SEED = 14
HOLDOUT_N = 50
QUEUE_SYSTEM = 'diversity_cap'  # the current product path; its stored top-10 defines 'in the product top-10'


def _h(qid: str, uid: str) -> str:
    return hashlib.md5(f"{AUDIT_SEED}|{qid}|{uid}".encode()).hexdigest()


def audit_sample(llm_labels: Dict[str, Dict[str, int]], fraction: float = AUDIT_FRACTION) -> List[Tuple[str, str]]:
    strata: Dict[int, List[Tuple[str, str]]] = {}
    for qid, by_job in llm_labels.items():
        for uid, g in by_job.items():
            strata.setdefault(g, []).append((qid, uid))
    keyed = []
    for g, pairs in strata.items():
        pairs.sort(key=lambda p: _h(*p))
        take = min(len(pairs), max(1, math.ceil(len(pairs) * fraction)))
        for rank, p in enumerate(pairs[:take]):
            keyed.append(((rank + 0.5) / take, g, p))  # interleave strata by relative rank
    keyed.sort(key=lambda t: (t[0], t[1], _h(*t[2])))
    return [p for _, _, p in keyed]


def cohen_kappa_quadratic(a: List[int], b: List[int], k: int = 4) -> float:
    n = len(a)
    if n == 0:
        return float('nan')
    obs = [[0] * k for _ in range(k)]
    for x, y in zip(a, b):
        obs[x][y] += 1
    ra = [sum(r) for r in obs]
    cb = [sum(obs[i][j] for i in range(k)) for j in range(k)]
    num = den = 0.0
    for i in range(k):
        for j in range(k):
            w = (i - j) ** 2 / (k - 1) ** 2
            num += w * obs[i][j] / n
            den += w * ra[i] * cb[j] / (n * n)
    return 1.0 - num / den if den else float('nan')


def _nn(x):
    return None if isinstance(x, float) and math.isnan(x) else x


def agreement(human: List[int], llm: List[int]) -> dict:
    n = len(human)
    conf = [[0] * 4 for _ in range(4)]  # rows human, cols llm
    for h, l in zip(human, llm):
        conf[h][l] += 1
    return {
        'n': n,
        'exact': sum(h == l for h, l in zip(human, llm)) / n if n else None,
        'within_1': sum(abs(h - l) <= 1 for h, l in zip(human, llm)) / n if n else None,
        'weighted_kappa_quadratic': _nn(cohen_kappa_quadratic(human, llm)),  # None when undefined (no variance)
        'confusion_human_rows_llm_cols': conf,
    }


def frozen_audit_path(eval_set: str) -> str:
    return os.path.join(store.set_dir(eval_set), 'audit_pairs.json')


def frozen_audit_pairs(eval_set: str) -> Optional[Set[Tuple[str, str]]]:
    """The pairs of the original blind audit (synthetic ids only), frozen so later review labels cannot change its statistics."""
    path = frozen_audit_path(eval_set)
    if not os.path.isfile(path):
        return None
    with open(path, encoding='utf-8') as f:
        return {(p[0], p[1]) for p in json.load(f)['pairs']}  # [query_id, job_uid, human grade]


def agreement_for_set(eval_set: str, labeler: str = LABELER, audit_only: bool = False) -> Optional[dict]:
    llm = store.load_labels(eval_set, 'llm')
    human = store.load_labels(eval_set, 'human', labeler)
    only = frozen_audit_pairs(eval_set) if audit_only else None
    h, l = [], []
    for qid, by_job in human.items():
        for uid, g in by_job.items():
            if only is not None and (qid, uid) not in only:
                continue
            if uid in llm.get(qid, {}):
                h.append(g)
                l.append(llm[qid][uid])
    return agreement(h, l) if h else None


def next_item(eval_set: str, labeler: str = LABELER) -> dict:
    """Next unaudited pair (without the LLM grade) plus progress."""
    llm = store.load_labels(eval_set, 'llm')
    held = holdout_pairs(eval_set)
    sample = [p for p in audit_sample(llm) if p not in held]  # holdout pairs must stay unseen until the holdout check
    done = store.load_labels(eval_set, 'human', labeler)
    done_pairs = {(q, u) for q, by in done.items() for u in by}
    n_done = sum(1 for p in sample if p in done_pairs)
    item = {'done': n_done, 'total': len(sample), 'pair': None}
    for qid, uid in sample:
        if (qid, uid) not in done_pairs:
            item['pair'] = (qid, uid)
            break
    return item


def _qkey(qid: str, uid: str, seed: int) -> str:
    return hashlib.md5(f"{seed}|{qid}|{uid}".encode()).hexdigest()


def priority_queue(llm_labels: Dict[str, Dict[str, int]], human_done: Iterable[Tuple[str, str]],
                   top10: Dict[str, Iterable[str]], seed: int = QUEUE_SEED) -> List[Tuple[str, str]]:
    """
    Review order for LLM labels that have no human label yet (the v1 judge over-grades 3s; see docs/guides/evaluation.md):
      tier 0  LLM grade 3
      tier 1  everything else in the current product top-10 for its query
      tier 2  LLM grade 2 (the grade 2-vs-3 confusion is where the judge and the user disagreed)
      tier 3  the rest
    Inside a tier, product top-10 pairs come first; then a stable md5 order with `seed`.
    """
    done = set(human_done)
    top = {q: set(u) for q, u in top10.items()}
    keyed = []
    for qid, by_job in llm_labels.items():
        for uid, g in by_job.items():
            if (qid, uid) in done:
                continue
            in_top = uid in top.get(qid, ())
            tier = 0 if g == 3 else 1 if in_top else 2 if g == 2 else 3
            keyed.append(((tier, 0 if in_top else 1, _qkey(qid, uid, seed)), (qid, uid)))
    keyed.sort(key=lambda t: t[0])
    return [p for _, p in keyed]


def product_top10(eval_set: str, system: str = QUEUE_SYSTEM) -> Dict[str, List[str]]:
    """Top-10 job_uids per query from the stored result of the product retrieval path ({} when not run yet)."""
    path = os.path.join(store.set_dir(eval_set), 'results', f'{system}.json')
    if not os.path.isfile(path):
        return {}
    with open(path, encoding='utf-8') as f:
        return {q: r[:10] for q, r in (json.load(f).get('rankings') or {}).items()}


def next_priority_item(eval_set: str, labeler: str = LABELER) -> dict:
    llm = store.load_labels(eval_set, 'llm')
    human = store.load_labels(eval_set, 'human', labeler)
    done_pairs = {(q, u) for q, by in human.items() for u in by}
    queue = priority_queue(llm, done_pairs | holdout_pairs(eval_set), product_top10(eval_set))
    return {'done': len(done_pairs), 'total': len(done_pairs) + len(queue), 'pair': queue[0] if queue else None}


# ---- blind random holdout for the rubric v2 check (frozen before any grading) ---------------------------------------

def frozen_holdout_path(eval_set: str) -> str:
    return os.path.join(store.set_dir(eval_set), 'holdout_pairs.json')


def _hold_key(qid: str, uid: str, seed: int) -> str:
    return hashlib.md5(f"holdout|{seed}|{qid}|{uid}".encode()).hexdigest()


def _allocate(counts: Dict[int, int], n: int) -> Dict[int, int]:
    """Largest-remainder allocation of n picks proportional to counts (ties: lower grade first)."""
    total = sum(counts.values())
    raw = {g: n * c / total for g, c in counts.items()}
    out = {g: int(v) for g, v in raw.items()}
    for g in sorted(raw, key=lambda g: (-(raw[g] - out[g]), g))[:n - sum(out.values())]:
        out[g] += 1
    return out


def holdout_sample(llm_labels: Dict[str, Dict[str, int]], excluded_pairs: Iterable[Tuple[str, str]],
                   excluded_queries: Iterable[str], n: int = HOLDOUT_N, seed: int = HOLDOUT_SEED) -> List[Tuple[str, str]]:
    """
    n pairs stratified by the v1 LLM grade in the proportions of the whole label set (the blind audit took a fixed
    fraction of every grade stratum, i.e. the same proportions), drawn by md5 order with `seed` from pairs that
    have no human label and whose persona was not written by Gemini. Strata are interleaved by within-stratum rank,
    as in audit_sample, so any prefix is roughly stratified.
    """
    ex_pairs, ex_q = set(excluded_pairs), set(excluded_queries)
    counts: Dict[int, int] = {}
    pools: Dict[int, List[Tuple[str, str]]] = {}
    for qid, by_job in llm_labels.items():
        for uid, g in by_job.items():
            counts[g] = counts.get(g, 0) + 1
            if qid not in ex_q and (qid, uid) not in ex_pairs:
                pools.setdefault(g, []).append((qid, uid))
    take = _allocate(counts, n)
    keyed = []
    for g, k in take.items():
        pool = sorted(pools.get(g, []), key=lambda p: _hold_key(*p, seed))
        if len(pool) < k:
            raise ValueError(f"grade {g}: need {k} eligible pairs, have {len(pool)}")
        for rank, p in enumerate(pool[:k]):
            keyed.append(((rank + 0.5) / k, g, p))
    keyed.sort(key=lambda t: (t[0], t[1], _hold_key(*t[2], seed)))
    return [p for _, _, p in keyed]


def holdout_list(eval_set: str) -> List[Tuple[str, str]]:
    """The frozen holdout pairs in frozen order ([] when not frozen). Contains no grades."""
    path = frozen_holdout_path(eval_set)
    if not os.path.isfile(path):
        return []
    with open(path, encoding='utf-8') as f:
        return [(p[0], p[1]) for p in json.load(f)['pairs']]


def holdout_pairs(eval_set: str) -> Set[Tuple[str, str]]:
    return set(holdout_list(eval_set))


def next_holdout_item(eval_set: str, labeler: str = HOLDOUT_LABELER) -> dict:
    """Next ungraded holdout pair in frozen order (no LLM grade) plus progress."""
    frozen = holdout_list(eval_set)
    done = store.load_labels(eval_set, 'human', labeler)
    done_pairs = {(q, u) for q, by in done.items() for u in by}
    item = {'done': sum(1 for p in frozen if p in done_pairs), 'total': len(frozen), 'pair': None}
    for p in frozen:
        if p not in done_pairs:
            item['pair'] = p
            break
    return item
