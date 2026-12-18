"""
Section-wise resume query (Phase 2, experiment 1).

Instead of one 512-token-truncated vector for the whole resume, each parsed section (heading + text; long sections
split into overlapping token windows) is embedded separately with `embed_query`. Candidates are the union of the top-N
jobs per section vector; every section vector is then scored against every candidate and the per-section cosine
similarities are aggregated per job:

  sections_max       max over section vectors
  sections_top2      mean of the two highest section similarities (the max when there is only one)
  sections_weighted  weighted mean over the sections that exist (chunks of a section share its weight)

The contact block is never included (it is not part of `doc.sections`). Pure functions are separated from the
database/model calls so they can be unit-tested.
"""
from typing import Callable, Dict, List, Optional, Sequence, Tuple

WINDOW_TOKENS = 400
WINDOW_OVERLAP = 50
CANDIDATES_PER_SECTION = 200
MODES = ('sections_max', 'sections_top2', 'sections_weighted')

SECTION_WEIGHTS = {'experience': 1.0, 'projects': 0.8, 'skills': 0.8, 'summary': 0.6, 'other': 0.4, 'education': 0.3}
DEFAULT_WEIGHT = SECTION_WEIGHTS['other']  # publications, certifications and anything unlisted

Offsets = Callable[[str], List[Tuple[int, int]]]  # text -> character span of every token (no special tokens)


def split_windows(text: str, offsets_fn: Offsets, window: int = WINDOW_TOKENS, overlap: int = WINDOW_OVERLAP) -> List[str]:
    """Split `text` into windows of at most `window` tokens, consecutive windows sharing `overlap` tokens."""
    if overlap >= window:
        raise ValueError("overlap must be smaller than the window")
    spans = offsets_fn(text)
    if len(spans) <= window:
        return [text]
    out, start, step = [], 0, window - overlap
    while True:
        end = min(start + window, len(spans))
        out.append(text[spans[start][0]:spans[end - 1][1]])
        if end == len(spans):
            return out
        start += step


def section_chunks(doc, provider, window: int = WINDOW_TOKENS, overlap: int = WINDOW_OVERLAP) -> List[Tuple[str, float, str]]:
    """[(section name, weight, text to embed)] in document order; empty sections skipped, long ones windowed."""
    tok = provider._model.tokenizer
    budget = provider.max_tokens - len(tok(provider.query_instruction, add_special_tokens=False)['input_ids']) - 2

    def offsets(t: str):
        return [tuple(o) for o in tok(t, add_special_tokens=False, return_offsets_mapping=True)['offset_mapping']]

    chunks = []
    for s in doc.sections:
        if not s.text.strip():
            continue
        heading = s.heading.strip()
        weight = SECTION_WEIGHTS.get(s.name, DEFAULT_WEIGHT)
        full = f"{heading}\n{s.text}".strip() if heading else s.text
        if len(offsets(full)) <= budget:
            chunks.append((s.name, weight, full))
            continue
        for w in split_windows(s.text, offsets, window, overlap):
            chunks.append((s.name, weight, f"{heading}\n{w}".strip() if heading else w))
    return chunks


# ------------------------------------------------------------------ aggregation (pure)

def aggregate(mode: str, sims: Sequence[float], weights: Sequence[float]) -> float:
    """Score of one job from its similarity to each section vector (`weights` aligned with `sims`)."""
    if not sims:
        raise ValueError("no section similarities")
    if mode == 'sections_max':
        return max(sims)
    if mode == 'sections_top2':
        top = sorted(sims, reverse=True)[:2]
        return sum(top) / len(top)
    if mode == 'sections_weighted':
        return sum(s * w for s, w in zip(sims, weights)) / sum(weights)
    raise ValueError(f"unknown mode {mode!r}; known: {MODES}")


def rank_scores(mode: str, per_section: Sequence[Dict[str, float]], weights: Sequence[float]) -> Dict[str, float]:
    """per_section[i] = {job_uid: cosine to section vector i}. Jobs are scored over the sections that returned them."""
    uids = set().union(*per_section) if per_section else set()
    scores = {}
    for u in uids:
        pairs = [(m[u], w) for m, w in zip(per_section, weights) if u in m]
        scores[u] = aggregate(mode, [p[0] for p in pairs], [p[1] for p in pairs])
    return scores


# ------------------------------------------------------------------ retrieval

def embed_sections(doc, provider=None) -> Tuple[List[List[float]], List[float], List[str]]:
    """(vectors, weights, section names) for the resume's section chunks."""
    from services.embeddings.provider import get_provider
    provider = provider or get_provider()
    chunks = section_chunks(doc, provider)
    return [provider.embed_query(t) for _, _, t in chunks], [w for _, w, _ in chunks], [n for n, _, _ in chunks]


def score_jobs(mode: str, vectors: Sequence[List[float]], weights: Sequence[float], schema: str,
               candidates_per_section: int = CANDIDATES_PER_SECTION) -> Dict[str, float]:
    """Aggregated score per candidate job: candidates = union of each vector's top-N, then one cosine query per vector."""
    from app.services.vector_search import cosine_to_jobs, nearest_job_uids
    candidates = list(dict.fromkeys(u for v in vectors for u in nearest_job_uids(v, candidates_per_section, schema)))
    per_section = [cosine_to_jobs(v, candidates, schema) for v in vectors]
    return rank_scores(mode, per_section, weights)


def rank_jobs(mode: str, vectors, weights, schema: str, limit: int = 30) -> List[str]:
    scores = score_jobs(mode, vectors, weights, schema)
    return [u for u, _ in sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))[:limit]]


def search_by_sections(doc, mode: str, limit: int, schema: str = 'public', min_similarity: float = 0.0,
                       vectors=None, weights=None) -> Tuple[List[Dict], Dict]:
    """Product path: ranked job dicts (similarity = aggregated score) and trace stats."""
    from app.services.vector_search import get_jobs_with_scores
    if vectors is None:
        vectors, weights, _ = embed_sections(doc)
    if not vectors:
        return [], {'query_mode': mode, 'section_vectors': 0}
    scores = score_jobs(mode, vectors, weights, schema)
    top = {u: s for u, s in sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))[:limit] if s >= min_similarity}
    return get_jobs_with_scores(top, schema), {'query_mode': mode, 'section_vectors': len(vectors)}
