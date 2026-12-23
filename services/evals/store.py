"""Postgres access for eval sets (tables from migrations/004_evalsets.sql) and JSONL import/export."""
import json
import os
from typing import Dict, List, Optional, Set, Tuple

from services.db.postgres import connection

EVAL_SETS = {'v1': 'eval_v1'}  # eval_set -> snapshot schema
DATA_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..', 'backend', 'data', 'eval'))


def snapshot_schema(eval_set: str) -> str:
    if eval_set not in EVAL_SETS:
        raise ValueError(f"unknown eval set {eval_set!r}; known: {sorted(EVAL_SETS)}")
    return EVAL_SETS[eval_set]


def set_dir(eval_set: str) -> str:
    return os.path.join(DATA_DIR, eval_set)


def save_query(eval_set: str, query_id: str, persona: dict, resume_text: str, generator: dict) -> None:
    with connection() as conn, conn.cursor() as cur:
        cur.execute("""INSERT INTO eval_queries (eval_set, query_id, persona, resume_text, generator)
                       VALUES (%s, %s, %s, %s, %s)
                       ON CONFLICT (eval_set, query_id) DO NOTHING""",
                    (eval_set, query_id, json.dumps(persona), resume_text, json.dumps(generator)))


def load_queries(eval_set: str) -> List[dict]:
    with connection() as conn, conn.cursor() as cur:
        cur.execute("""SELECT query_id, persona, resume_text, generator FROM eval_queries
                       WHERE eval_set = %s ORDER BY query_id""", (eval_set,))
        return [{'query_id': q, 'persona': p, 'resume_text': r, 'generator': g} for q, p, r, g in cur.fetchall()]


def judged_pairs(eval_set: str) -> Set[Tuple[str, str]]:
    with connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT query_id, job_uid FROM eval_labels WHERE eval_set = %s AND label_source = 'llm'", (eval_set,))
        return set(cur.fetchall())


def add_labels(eval_set: str, query_id: str, labels: List[dict], source: str = 'llm', labeler: str = '') -> int:
    """labels: [{job_uid, grade, reason, provider, model}]. Idempotent on the unique key."""
    with connection() as conn, conn.cursor() as cur:
        for l in labels:
            cur.execute("""INSERT INTO eval_labels (eval_set, query_id, job_uid, grade, reason, judge_provider,
                                                    judge_model, label_source, labeler)
                           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                           ON CONFLICT (eval_set, query_id, job_uid, label_source, labeler)
                           DO UPDATE SET grade = EXCLUDED.grade, reason = EXCLUDED.reason, created_at = NOW()""",
                        (eval_set, query_id, l['job_uid'], int(l['grade']), l.get('reason'),
                         l.get('provider'), l.get('model'), source, labeler))
    return len(labels)


def load_labels(eval_set: str, source: str = 'llm', labeler: Optional[str] = None) -> Dict[str, Dict[str, int]]:
    """{query_id: {job_uid: grade}}."""
    sql = "SELECT query_id, job_uid, grade FROM eval_labels WHERE eval_set = %s AND label_source = %s"
    params = [eval_set, source]
    if labeler is not None:
        sql += " AND labeler = %s"
        params.append(labeler)
    out: Dict[str, Dict[str, int]] = {}
    with connection() as conn, conn.cursor() as cur:
        cur.execute(sql, params)
        for q, j, g in cur.fetchall():
            out.setdefault(q, {})[j] = g
    return out


LABEL_MODES = ('llm', 'human_over_llm')


def merge_human_over_llm(llm: Dict[str, Dict[str, int]], human: Dict[str, Dict[str, int]]) -> Dict[str, Dict[str, int]]:
    """LLM labels with the user's human label replacing the LLM grade on the pairs the user graded (never adds pairs)."""
    out = {q: dict(by) for q, by in llm.items()}
    for q, by in human.items():
        for u, g in by.items():
            if u in out.get(q, {}):
                out[q][u] = g
    return out


def load_metric_labels(eval_set: str, mode: str = 'llm', labeler: str = 'user') -> Dict[str, Dict[str, int]]:
    """Labels used for metrics. Default 'llm' = the frozen v1 labels; 'human_over_llm' is an explicit opt-in."""
    if mode not in LABEL_MODES:
        raise ValueError(f"unknown label mode {mode!r}; known: {LABEL_MODES}")
    llm = load_labels(eval_set, 'llm')
    if mode == 'llm':
        return llm
    return merge_human_over_llm(llm, load_labels(eval_set, 'human', labeler))


def export_queries(eval_set: str) -> int:
    path = os.path.join(set_dir(eval_set), 'queries.jsonl')
    rows = load_queries(eval_set)
    with open(path, 'w', encoding='utf-8') as f:
        for r in rows:
            f.write(json.dumps({'query_id': r['query_id'], 'persona': r['persona'], 'resume_text': r['resume_text'],
                                'generator': r['generator']}, ensure_ascii=False) + '\n')
    return len(rows)


def export_labels(eval_set: str) -> int:
    path = os.path.join(set_dir(eval_set), 'labels_llm.jsonl')
    with connection() as conn, conn.cursor() as cur:
        cur.execute("""SELECT query_id, job_uid, grade, reason, judge_provider, judge_model FROM eval_labels
                       WHERE eval_set = %s AND label_source = 'llm' ORDER BY query_id, job_uid""", (eval_set,))
        rows = cur.fetchall()
    with open(path, 'w', encoding='utf-8') as f:
        for q, j, g, reason, prov, model in rows:
            f.write(json.dumps({'query_id': q, 'job_uid': j, 'grade': g, 'reason': reason,
                                'judge_provider': prov, 'judge_model': model}, ensure_ascii=False) + '\n')
    return len(rows)


def export_human_labels(eval_set: str) -> int:
    """Human grades (audit, holdout, review) -> labels_human.jsonl, so a fresh clone keeps them.
    Pairs are synthetic personas x public job postings; no real resume data is involved."""
    path = os.path.join(set_dir(eval_set), 'labels_human.jsonl')
    with connection() as conn, conn.cursor() as cur:
        cur.execute("""SELECT query_id, job_uid, grade, labeler FROM eval_labels
                       WHERE eval_set = %s AND label_source = 'human' ORDER BY labeler, query_id, job_uid""", (eval_set,))
        rows = cur.fetchall()
    with open(path, 'w', encoding='utf-8') as f:
        for q, j, g, labeler in rows:
            f.write(json.dumps({'query_id': q, 'job_uid': j, 'grade': g, 'labeler': labeler}) + '\n')
    return len(rows)


def import_jsonl(eval_set: str) -> Tuple[int, int]:
    """Load committed queries.jsonl / labels_llm.jsonl / labels_human.jsonl into the DB (fresh clone)."""
    nq = nl = 0
    qpath = os.path.join(set_dir(eval_set), 'queries.jsonl')
    if os.path.isfile(qpath):
        for line in open(qpath, encoding='utf-8'):
            r = json.loads(line)
            save_query(eval_set, r['query_id'], r['persona'], r['resume_text'], r.get('generator') or {})
            nq += 1
    lpath = os.path.join(set_dir(eval_set), 'labels_llm.jsonl')
    if os.path.isfile(lpath):
        by_q: Dict[str, list] = {}
        for line in open(lpath, encoding='utf-8'):
            r = json.loads(line)
            by_q.setdefault(r['query_id'], []).append({'job_uid': r['job_uid'], 'grade': r['grade'], 'reason': r.get('reason'),
                                                       'provider': r.get('judge_provider'), 'model': r.get('judge_model')})
        for q, labels in by_q.items():
            nl += add_labels(eval_set, q, labels)
    hpath = os.path.join(set_dir(eval_set), 'labels_human.jsonl')
    if os.path.isfile(hpath):
        for line in open(hpath, encoding='utf-8'):
            r = json.loads(line)
            nl += add_labels(eval_set, r['query_id'], [{'job_uid': r['job_uid'], 'grade': r['grade']}],
                             source='human', labeler=r['labeler'])
    return nq, nl
