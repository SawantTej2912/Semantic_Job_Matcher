"""
Cross-encoder reranking of the dense top-N (Phase 2, experiment 5).

Model: BAAI/bge-reranker-base via sentence-transformers `CrossEncoder` (lazy singleton, loaded once).
  RERANK_MODEL   Hugging Face model name (default BAAI/bge-reranker-base)
  RERANK_DEVICE  cpu | mps | cuda (default: mps when available, else cpu; Docker sets cpu)

A (query, document) pair must fit the model's 512 tokens:
  query    = first QUERY_TOKENS (220) tokens of the contact-free resume text (`render_for_embedding`)
  document = header (title / company / seniority, capped at HEADER_TOKENS) + the first tokens of the posting text,
             DOC_TOKENS (288) tokens in total
  220 + 288 + 4 special tokens = 512.
"""
import os
import threading
from functools import lru_cache
from typing import Callable, Dict, List, Optional, Sequence

DEFAULT_MODEL = 'BAAI/bge-reranker-base'
MAX_TOKENS = 512
SPECIAL_TOKENS = 4          # <s> q </s></s> d </s> for XLM-R style pair encoding
QUERY_TOKENS = 220
DOC_TOKENS = 288            # header + body
HEADER_TOKENS = 28
CHARS_PER_TOKEN_CAP = 8     # pre-slice long texts before tokenizing


def truncate_tokens(tokenizer, text: str, max_tokens: int) -> str:
    """The first `max_tokens` tokens of `text`, decoded back to text (unchanged if it already fits)."""
    if max_tokens <= 0 or not text:
        return ''
    text = text[:max_tokens * CHARS_PER_TOKEN_CAP]
    ids = tokenizer(text, add_special_tokens=False, truncation=False)['input_ids']
    if len(ids) <= max_tokens:
        return text
    return tokenizer.decode(ids[:max_tokens], skip_special_tokens=True).strip()


def build_query(tokenizer, resume_text: str) -> str:
    return truncate_tokens(tokenizer, ' '.join((resume_text or '').split()), QUERY_TOKENS)


def build_document(tokenizer, title: str, company: str, seniority: Optional[str], text: str) -> str:
    """Header (title, company, seniority) then the head of the posting text; <= DOC_TOKENS tokens in total."""
    header = ' | '.join(p for p in (title, company, seniority) if p)
    header = truncate_tokens(tokenizer, header, HEADER_TOKENS)
    used = len(tokenizer(header, add_special_tokens=False, truncation=False)['input_ids']) if header else 0
    body = truncate_tokens(tokenizer, ' '.join((text or '').split()), DOC_TOKENS - used - 1)
    return f"{header}\n{body}".strip()


def rerank_ids(ids: Sequence[str], scores: Sequence[float]) -> List[str]:
    """Ids ordered by score descending; ties keep the incoming (dense) order."""
    order = sorted(range(len(ids)), key=lambda i: -scores[i])
    return [ids[i] for i in order]


def rerank(jobs: List[Dict], query: str, doc_text: Callable[[Dict], str], scorer: Callable[[List[tuple]], Sequence[float]],
           top_n: int) -> List[Dict]:
    """Rerank the first `top_n` of `jobs` by cross-encoder score; items beyond top_n keep their order after them."""
    head, tail = jobs[:top_n], jobs[top_n:]
    if not head or not query:
        return list(jobs)
    scores = scorer([(query, doc_text(j)) for j in head])
    by_id = {j['id']: j for j in head}
    return [by_id[i] for i in rerank_ids([j['id'] for j in head], scores)] + tail


class RerankProvider:
    def __init__(self, model_name: Optional[str] = None, device: Optional[str] = None):
        from sentence_transformers import CrossEncoder
        import torch

        self.model_name = model_name or os.getenv('RERANK_MODEL', DEFAULT_MODEL)
        if device is None:
            device = os.getenv('RERANK_DEVICE') or ('mps' if torch.backends.mps.is_available() else 'cpu')
        self.device = device
        self._model = CrossEncoder(self.model_name, device=device, max_length=MAX_TOKENS)
        self.tokenizer = self._model.tokenizer
        self._lock = threading.Lock()  # shared by concurrent API requests

    def score(self, pairs: List[tuple], batch_size: int = 16) -> List[float]:
        if not pairs:
            return []
        with self._lock:
            out = self._model.predict(pairs, batch_size=batch_size, show_progress_bar=False)
        return [float(x) for x in out]


@lru_cache(maxsize=1)
def get_reranker() -> RerankProvider:
    return RerankProvider()


def fetch_job_texts(uids: Sequence[str], schema: str = 'public') -> Dict[str, Dict]:
    """{job_uid: {title, company, seniority, text}} from the jobs table (full description text)."""
    import re
    if not re.match(r'^(public|eval_[a-z0-9_]+)$', schema):
        raise ValueError(f"invalid schema name: {schema}")
    from services.db.postgres import connection
    with connection() as conn, conn.cursor() as cur:
        cur.execute(f"SELECT job_uid, title, company, seniority, description_text FROM {schema}.jobs WHERE job_uid = ANY(%s)",
                    (list(uids),))
        return {r[0]: {'title': r[1] or '', 'company': r[2] or '', 'seniority': r[3] or '', 'text': r[4] or ''}
                for r in cur.fetchall()}


def rerank_jobs(jobs: List[Dict], resume_text: str, schema: str = 'public', top_n: int = 50,
                provider: Optional[RerankProvider] = None) -> List[Dict]:
    """Cross-encoder rerank of the first `top_n` result dicts (as `search_similar_jobs`) for the given resume text."""
    provider = provider or get_reranker()
    head = jobs[:top_n]
    texts = fetch_job_texts([j['id'] for j in head], schema)
    tok = provider.tokenizer
    docs = {}
    for j in head:
        t = texts.get(j['id'], {})
        docs[j['id']] = build_document(tok, t.get('title') or j.get('position', ''), t.get('company') or j.get('company', ''),
                                       t.get('seniority') or j.get('seniority'), t.get('text', ''))
    return rerank(jobs, build_query(tok, resume_text), lambda j: docs[j['id']], provider.score, top_n)
