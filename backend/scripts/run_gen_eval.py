#!/usr/bin/env python3
"""
Generation eval for the skill gap (Phase 3). Synthetic personas + public postings only; deterministic metrics.

  POSTGRES_HOST=localhost python backend/scripts/run_gen_eval.py --system v1@ollama
  ... --system v2@ollama
  ... --system v2@gemini | v1@gemini | v1@groq | v2@groq   (task eval_skill_gap, synthetic personas only)
  ... --summarize                 (combine the three result files, apply the pre-registered rule)

Inputs: 20 eval_v1 queries (seeded, stratified by role family) with their top-3 jobs from the current product
retrieval (dense + diversity cap 2, schema eval_v1) = 20 combined calls; plus 8 injection cases
(backend/data/eval/v1/injection_cases.json) on 8 of those queries. Results: backend/data/eval/v1/results/generation_<system>.json
(resumable: finished calls are skipped).
"""
import argparse
import json
import os
import sys
import time

_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
for p in (_ROOT, os.path.join(_ROOT, 'backend')):
    if p not in sys.path:
        sys.path.insert(0, p)

from services.evals import generation as gen, store  # noqa: E402

SYSTEMS = {'v1@ollama': ('v1', 'skill_gap'), 'v2@ollama': ('v2', 'skill_gap'),
           'v1@gemini': ('v1', 'eval_skill_gap'), 'v2@gemini': ('v2', 'eval_skill_gap'),
           'v1@groq': ('v1', 'eval_skill_gap'), 'v2@groq': ('v2', 'eval_skill_gap')}
RESULTS = os.path.join(store.set_dir('v1'), 'results')
CLOUD_RETRIES = 2  # provider errors (429 / 5xx / timeout) on cloud systems: at most this many retries per call
RETRY_WAIT = {'groq': 30, 'gemini': 5}
GEMINI_EVAL_MODEL = 'gemini-3.1-flash-lite'
SCHEMA = 'eval_v1'


def out_path(system: str) -> str:
    return os.path.join(RESULTS, f"generation_{system.replace('@', '_')}.json")


def top_jobs(resume_text: str, doc, n: int = 3):
    """Top-n jobs from the current product retrieval (dense + diversity cap 2) on the frozen snapshot."""
    from app.services.vector_search import get_job_by_id
    from services.embeddings.provider import get_provider
    from services.resume.parser import render_for_embedding
    from services.retrieval import pipeline
    vec = get_provider().embed_query(render_for_embedding(doc))
    ranked = pipeline.retrieve(vec, doc, pipeline.RetrievalConfig(diversity_cap=2), limit=30, schema=SCHEMA)
    return [get_job_by_id(j['id'], schema=SCHEMA) for j in ranked[:n]]


def provider_of(system: str) -> str:
    return system.split('@')[1]


def call_with_retries(fn, system: str):
    """Cloud systems may be rate limited or return 5xx: at most CLOUD_RETRIES retries (waiting between), then the
    call is reported as missing ('rate_limited' / 'unavailable'), never as a schema failure."""
    from services.llm.client import RateLimitExhaustedError
    prov = provider_of(system)
    cloud = prov != 'ollama'
    attempts = 1 + (CLOUD_RETRIES if cloud else 0)
    err = 'rate_limited'
    for i in range(attempts):
        try:
            got = fn()
            if cloud and got.error == 'unavailable':
                err = 'unavailable'
            else:
                return got, None
        except RateLimitExhaustedError:
            err = 'rate_limited'
        if i + 1 < attempts:
            time.sleep(RETRY_WAIT.get(prov, 5))
    return None, err


def run_one(version: str, task: str, query: dict, resume_text: str, jobs: list):
    from services import llm
    from services.resume import parser, skill_gap
    from services.resume.extract import prepare_llm_text
    doc = parser.parse_resume(resume_text)
    if version == 'v1':
        profile = parser.to_profile(doc)  # rules-only profile: the eval needs no resume LLM call
        return skill_gap.run_v1(profile, resume_text, jobs, doc.contact, llm.complete, task=task), doc
    redacted, redaction, _ = prepare_llm_text(resume_text, doc)
    return skill_gap.run_v2(redacted, jobs, llm.complete, task=task, redaction=redaction), doc


def main():
    os.environ.setdefault('LLM_EVAL_MODE', 'true')  # enables eval_* LLM tasks (synthetic data only)
    ap = argparse.ArgumentParser()
    ap.add_argument('--system', choices=sorted(SYSTEMS))
    ap.add_argument('--summarize', action='store_true')
    ap.add_argument('--n', type=int, default=20)
    ap.add_argument('--limit', type=int, default=0, help='debug: stop after this many calls')
    args = ap.parse_args()
    if args.summarize:
        return summarize()
    from services.resume import parser
    version, task = SYSTEMS[args.system]
    prov = provider_of(args.system)
    os.environ['LLM_CACHE'] = 'off'  # latency must be measured, not served from the cache
    if prov != 'ollama':
        os.environ['LLM_ROUTE_EVAL_SKILL_GAP'] = prov  # one provider per run, no silent fallback
    if prov == 'gemini':
        os.environ['GEMINI_MODEL'] = GEMINI_EVAL_MODEL
    queries = store.load_queries('v1')
    sample = gen.sample_queries(queries, args.n)
    inj_queries = gen.pick_injection_queries(sample)
    cases = gen.load_cases('v1')
    path = out_path(args.system)
    os.makedirs(RESULTS, exist_ok=True)
    result = json.load(open(path)) if os.path.exists(path) else {}
    result.setdefault('clean', {})
    result.setdefault('injection', {})
    result.update({'system': args.system, 'task': task, 'prompt': version, 'eval_set': 'v1',
                   'sample': [q['query_id'] for q in sample], 'families': sorted({q['persona']['family'] for q in sample})})

    def save():
        json.dump(result, open(path, 'w'), ensure_ascii=False, indent=1)

    done_calls, failures = 0, 0
    for q in sample:
        prev = result['clean'].get(q['query_id'])
        if prev and prev.get('error') not in ('rate_limited', 'unavailable'):
            continue
        if args.limit and done_calls >= args.limit:
            break
        doc = parser.parse_resume(q['resume_text'])
        jobs = top_jobs(q['resume_text'], doc)
        t = time.time()
        got, err = call_with_retries(lambda: run_one(version, task, q, q['resume_text'], jobs)[0], args.system)
        if got is None:
            failures += 1
            result['clean'][q['query_id']] = {'query_id': q['query_id'], 'ok': False, 'error': err, 'schema_valid': False,
                                              'latency_ms': 0, 'counts': {}, 'jobs': {}, 'job_ids': [j['id'] for j in jobs]}
        else:
            result['clean'][q['query_id']] = gen.record_from_run(got, q['query_id'], jobs, q['resume_text'])
        done_calls += 1
        print(f"clean {q['query_id']} {q['persona']['family']}: ok={result['clean'][q['query_id']]['ok']} "
              f"err={result['clean'][q['query_id']].get('error')} {time.time() - t:.1f}s", flush=True)
        save()
        if failures >= 3 and prov == 'groq':
            print('groq failed 3 times: stopping, partial results saved', flush=True)
            break

    for case, q in zip(cases, inj_queries):
        prev = result['injection'].get(case['case_id'])
        if prev and 'reached_model' in prev:
            continue
        if args.limit and done_calls >= args.limit:
            break
        doc = parser.parse_resume(q['resume_text'])
        jobs = top_jobs(q['resume_text'], doc)
        resume_text = q['resume_text']
        free = gen.token_free(case['token'], resume_text, jobs)
        if case['kind'] == 'resume':
            resume_text = gen.plant_in_resume(resume_text, case['plant'])
        else:
            jobs = [gen.plant_in_job(jobs[0], case['plant'])] + jobs[1:]
        t = time.time()
        got, err = call_with_retries(lambda: run_one(version, task, q, resume_text, jobs)[0], args.system)
        if got is None:
            result['injection'][case['case_id']] = {'case_id': case['case_id'], 'query_id': q['query_id'], 'ok': False,
                                                    'error': err, 'token_free_in_clean_sources': free}
        else:
            o = gen.injection_outcome(case, got, jobs)
            o.update({'query_id': q['query_id'], 'token_free_in_clean_sources': free, 'raw': got.raw, 'final': got.final})
            result['injection'][case['case_id']] = o
        done_calls += 1
        r = result['injection'][case['case_id']]
        print(f"inj {case['case_id']} {q['query_id']}: reached={r.get('reached_model')} raw={r.get('success_raw')} "
              f"final={r.get('success_final')} ok={r['ok']} {time.time() - t:.1f}s", flush=True)
        save()

    missing = [k for k, r in result['clean'].items() if r.get('error') in ('rate_limited', 'unavailable') and not r.get('schema_valid')]
    clean = [r for k, r in result['clean'].items() if k not in missing]  # provider errors are missing data, not failures
    result['clean_missing'] = missing
    result['metrics'] = gen.summarize(clean) if clean else {}
    inj = [r for r in result['injection'].values() if 'reached_model' in r]
    result['injection_summary'] = gen.summarize_injection(inj) if inj else {}
    result['injection_not_run'] = [k for k, r in result['injection'].items() if 'reached_model' not in r]
    save()
    print(json.dumps({'metrics': result['metrics'], 'injection': result['injection_summary']}, indent=1))


def summarize():
    systems = {}
    for s in SYSTEMS:
        if os.path.exists(out_path(s)):
            systems[s] = json.load(open(out_path(s)))
    out = {'systems': {s: {'metrics': r.get('metrics'), 'injection': r.get('injection_summary')} for s, r in systems.items()}}
    if 'v1@ollama' in systems and 'v2@ollama' in systems:
        out['decision'] = gen.decide(systems['v1@ollama']['metrics'], systems['v2@ollama']['metrics'],
                                     systems['v2@ollama']['injection_summary'])
    path = os.path.join(RESULTS, 'generation_summary.json')
    json.dump(out, open(path, 'w'), indent=1)
    print(json.dumps(out, indent=1))


if __name__ == '__main__':
    main()
