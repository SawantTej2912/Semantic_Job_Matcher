"""
Resume -> ranked jobs with the Phase 2 experiment switches, shared by the eval harness and the product path.

  baseline        dense exact search on one resume vector (what `search_similar_jobs` returns)
  hybrid          dense top-100 + lexical top-100 fused with RRF (k=60)
  seniority       score += +0.02 / 0 / -0.02 by distance between the parsed candidate level and the job level
  diversity_cap   at most N results per company in the top 10, the rest moved down in order

Order of stages: hybrid -> seniority -> diversity cap. The configuration is read from env by `config_from_env()`:
  RESUME_RETRIEVAL=dense|hybrid_rrf (default dense)   RESUME_SENIORITY_ADJUST=true|false (default false)
  RESUME_DIVERSITY_CAP=<int, 0 = off> (default 2). Defaults = the configuration accepted by the experiments.
  RESUME_RERANK=off|ce (default off) and RESUME_RERANK_TOPK (default 50): cross-encoder rerank of the dense top-K (experiment 5),
  placed before the diversity cap; the reranked list is cut to max(limit, 30) before the cap.
"""
import os
from dataclasses import asdict, dataclass
from typing import Dict, List, Optional

from services.resume.parser import ResumeDocument
from services.resume.seniority import BONUS, derive_seniority, extract_titles, seniority_adjustment
from services.retrieval import diversity, fulltext, hybrid

DEFAULT_DIVERSITY_CAP = 2   # accepted in Phase 2 experiment 4 (non-inferiority); hybrid_rrf and seniority_adjust were rejected
RERANK_KEEP = 30          # after a rerank keep at least this many (the diversity cap needs candidates beyond the top 10)
CANDIDATES = 100          # dense top-N and lexical top-N
# In RRF units, the seniority bonus equals the score gap between ranks 1 and 4 (+/- 0.02 cosine is about 3 ranks at the top of a dense list).
RRF_SENIORITY_BONUS = 1.0 / (hybrid.RRF_K + 1) - 1.0 / (hybrid.RRF_K + 4)


@dataclass(frozen=True)
class RetrievalConfig:
    mode: str = 'dense'                 # dense | hybrid_rrf
    seniority_adjust: bool = False
    diversity_cap: int = 0              # 0 = off
    rerank: str = 'off'                 # off | ce (cross-encoder, services/retrieval/rerank.py)
    rerank_topk: int = 50

    def describe(self) -> Dict:
        return asdict(self)


def config_from_env(env=None) -> RetrievalConfig:
    env = os.environ if env is None else env
    mode = env.get('RESUME_RETRIEVAL', 'dense').strip().lower()
    if mode not in ('dense', 'hybrid_rrf'):
        raise ValueError(f"RESUME_RETRIEVAL must be dense or hybrid_rrf, got {mode!r}")
    rerank = env.get('RESUME_RERANK', 'off').strip().lower()
    if rerank not in ('off', 'ce'):
        raise ValueError(f"RESUME_RERANK must be off or ce, got {rerank!r}")
    return RetrievalConfig(mode=mode,
                           seniority_adjust=env.get('RESUME_SENIORITY_ADJUST', 'false').strip().lower() == 'true',
                           diversity_cap=int(env.get('RESUME_DIVERSITY_CAP', str(DEFAULT_DIVERSITY_CAP)) or 0),
                           rerank=rerank, rerank_topk=int(env.get('RESUME_RERANK_TOPK', '50') or 50))


def _company(job: Dict) -> str:
    return (job.get('company') or '').strip().lower()


def retrieve(query_embedding: List[float], doc: Optional[ResumeDocument], cfg: RetrievalConfig, limit: int = 30,
             schema: str = 'public', **dense_kwargs) -> List[Dict]:
    """Ranked job dicts (as `search_similar_jobs`, `similarity` = cosine). `doc` is needed for hybrid / seniority only."""
    from app.services.vector_search import cosine_to_jobs, get_jobs_with_scores, search_similar_jobs
    pool = max(CANDIDATES, limit)
    dense = search_similar_jobs(query_embedding, limit=pool, schema=schema, **dense_kwargs)
    jobs = {j['id']: j for j in dense}
    if cfg.mode == 'hybrid_rrf' and doc is not None:
        terms = _lexical_terms(doc)
        lex = fulltext.lexical_search(terms, CANDIDATES, schema)
        scores = hybrid.rrf([[j['id'] for j in dense[:CANDIDATES]], lex])
        missing = [u for u in scores if u not in jobs]
        if missing:
            jobs.update({j['id']: j for j in get_jobs_with_scores(cosine_to_jobs(query_embedding, missing, schema), schema)})
        bonus = RRF_SENIORITY_BONUS
        order = [u for u in hybrid.fuse([[j['id'] for j in dense[:CANDIDATES]], lex]) if u in jobs]
    else:
        scores = {j['id']: j['similarity'] for j in dense}
        bonus = BONUS
        order = [j['id'] for j in dense]
    if cfg.seniority_adjust and doc is not None:
        cand = derive_seniority(doc)
        scores = {u: scores[u] + seniority_adjustment(cand, jobs[u].get('seniority'), bonus) for u in order}
        order = sorted(order, key=lambda u: -scores[u])  # stable: ties keep the previous order
    ranked = [jobs[u] for u in order]
    if cfg.rerank == 'ce' and doc is not None:
        from services.resume.parser import render_for_embedding
        from services.retrieval import rerank
        ranked = rerank.rerank_jobs(ranked, render_for_embedding(doc), schema, cfg.rerank_topk)[:max(limit, RERANK_KEEP)]
    if cfg.diversity_cap > 0:
        ranked = diversity.cap_per_company(ranked, _company, cfg.diversity_cap, top=10)
    return ranked[:limit]


def _lexical_terms(doc: ResumeDocument) -> List[str]:
    from services.evals.pooling import lexical_terms
    return lexical_terms(doc, extract_titles(doc))
