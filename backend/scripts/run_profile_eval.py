#!/usr/bin/env python3
"""
Profile-extraction eval (cloud resume mode, Phase 3.5): the product's resume extraction (rules parse -> redact ->
ResumeExtractOut -> grounding) on the same 20 synthetic eval_v1 personas, for ollama / gemini / groq.

  POSTGRES_HOST=localhost python backend/scripts/run_profile_eval.py --system ollama
  ... --system gemini | groq        (task eval_resume_profile, synthetic personas only)
  ... --summarize

Metrics: schema-valid rate (valid JSON for ResumeExtractOut after the client's one retry; provider errors are
reported as missing, not as failures), grounding kept/total for skills, entries, bullets, names, latency.
Results: backend/data/eval/v1/results/profile_<system>.json (resumable).
"""
import argparse
import json
import os
import statistics
import sys
import time

_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
for p in (_ROOT, os.path.join(_ROOT, 'backend')):
    if p not in sys.path:
        sys.path.insert(0, p)

from services.evals import generation as gen, store  # noqa: E402

RESULTS = os.path.join(store.set_dir('v1'), 'results')
CLOUD_RETRIES = 2
RETRY_WAIT = {'groq': 30, 'gemini': 5}
GEMINI_EVAL_MODEL = 'gemini-3.1-flash-lite'
SYSTEMS = ('ollama', 'gemini', 'groq')


def out_path(system: str) -> str:
    return os.path.join(RESULTS, f'profile_{system}.json')


def one(task: str, q: dict) -> dict:
    from services import llm
    from services.llm.client import LLMUnavailableError, RateLimitExhaustedError
    from services.llm.schemas import ResumeExtractOut
    from services.resume import extract, parser
    from services.resume.grounding import Source, ground_extraction
    text = q['resume_text']
    doc = parser.parse_resume(text)
    redacted, _, _ = extract.prepare_llm_text(text, doc)
    try:
        res = llm.complete(task, messages=extract.build_messages(redacted), schema=ResumeExtractOut, max_tokens=2000)
    except RateLimitExhaustedError:
        return {'query_id': q['query_id'], 'error': 'rate_limited', 'schema_valid': False}
    except LLMUnavailableError as e:
        kinds = [r for _, r in e.reasons]
        if 'invalid_json' in kinds:
            return {'query_id': q['query_id'], 'error': 'invalid_json', 'schema_valid': False}
        return {'query_id': q['query_id'], 'error': 'unavailable', 'schema_valid': False, 'reasons': kinds}
    _, counts = ground_extraction(res.data or {}, Source(text))
    return {'query_id': q['query_id'], 'error': None, 'schema_valid': True, 'latency_ms': res.latency_ms,
            'provider': res.provider, 'model': res.model, 'counts': counts}


def summarize_records(records):
    missing = [r for r in records if r.get('error') in ('rate_limited', 'unavailable')]
    used = [r for r in records if r.get('error') not in ('rate_limited', 'unavailable')]
    ok = [r for r in used if r['schema_valid']]
    tot = lambda k: sum(r['counts'].get(k, 0) for r in ok)  # noqa: E731
    rate = lambda a, b: round(a / b, 4) if b else None  # noqa: E731
    lat = sorted(r['latency_ms'] for r in ok)
    return {'n_calls': len(used), 'n_missing': len(missing),
            'schema_valid_rate': rate(len(ok), len(used)),
            'skills_kept': tot('llm_skills_kept'), 'skills_total': tot('llm_skills_total'),
            'skill_keep_rate': rate(tot('llm_skills_kept'), tot('llm_skills_total')),
            'entries_kept': tot('entries_kept'), 'entries_total': tot('entries_total'),
            'entry_keep_rate': rate(tot('entries_kept'), tot('entries_total')),
            'bullets_kept': tot('bullets_kept'), 'bullets_total': tot('bullets_total'),
            'bullet_keep_rate': rate(tot('bullets_kept'), tot('bullets_total')),
            'names_grounded': tot('names_grounded'), 'names_total': tot('names_total'),
            'latency_ms_median': statistics.median(lat) if lat else None,
            'latency_ms_p90': lat[min(len(lat) - 1, int(round(0.9 * (len(lat) - 1))))] if lat else None}


def main():
    os.environ.setdefault('LLM_EVAL_MODE', 'true')
    ap = argparse.ArgumentParser()
    ap.add_argument('--system', choices=SYSTEMS)
    ap.add_argument('--summarize', action='store_true')
    ap.add_argument('--n', type=int, default=20)
    args = ap.parse_args()
    if args.summarize:
        out = {s: json.load(open(out_path(s))).get('metrics') for s in SYSTEMS if os.path.exists(out_path(s))}
        print(json.dumps(out, indent=1))
        return
    os.environ['LLM_CACHE'] = 'off'
    task = 'resume_profile'
    if args.system != 'ollama':
        task = 'eval_resume_profile'
        os.environ['LLM_ROUTE_EVAL_RESUME_PROFILE'] = args.system
    if args.system == 'gemini':
        os.environ['GEMINI_MODEL'] = GEMINI_EVAL_MODEL
    sample = gen.sample_queries(store.load_queries('v1'), args.n)
    path = out_path(args.system)
    os.makedirs(RESULTS, exist_ok=True)
    result = json.load(open(path)) if os.path.exists(path) else {}
    result.update({'system': args.system, 'task': task, 'records': result.get('records', {}),
                   'sample': [q['query_id'] for q in sample]})
    fails = 0
    for q in sample:
        done = result['records'].get(q['query_id'])
        if done and done.get('error') not in ('rate_limited', 'unavailable'):
            continue
        rec = None
        for i in range(1 + (CLOUD_RETRIES if args.system != 'ollama' else 0)):
            rec = one(task, q)
            if rec.get('error') not in ('rate_limited', 'unavailable'):
                break
            time.sleep(RETRY_WAIT.get(args.system, 5))
        result['records'][q['query_id']] = rec
        fails += rec.get('error') in ('rate_limited', 'unavailable')
        print(q['query_id'], rec.get('error'), rec.get('latency_ms'), flush=True)
        json.dump(result, open(path, 'w'), indent=1)
        if fails >= 3 and args.system == 'groq':
            print('groq failed 3 times: stopping, partial results saved', flush=True)
            break
    result['metrics'] = summarize_records(list(result['records'].values()))
    json.dump(result, open(path, 'w'), indent=1)
    print(json.dumps(result['metrics'], indent=1))


if __name__ == '__main__':
    main()
