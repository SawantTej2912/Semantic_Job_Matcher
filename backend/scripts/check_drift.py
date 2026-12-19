#!/usr/bin/env python3
"""
Corpus drift: live corpus (public.searchable_jobs) vs the frozen snapshot (eval_v1.searchable_jobs).

  POSTGRES_HOST=localhost python backend/scripts/check_drift.py [--snapshot v1] [--out backend/data/drift/latest.json]

Reports counts, the share of snapshot postings that are no longer live, the share of live postings that are not in the snapshot,
company distribution shift (Jensen-Shannon divergence, log base 2, over the top companies of either side + an "other" bucket),
top-skill frequency shift and median posting age. Output is aggregates and company / skill names only (job data is public).

Pre-registered rule (docs/guides/evaluation.md, written before the first run): a new snapshot is recommended if
>= 25% of the snapshot's jobs are gone OR >= 30% of live jobs are not in the snapshot OR company JSD >= 0.10.
The script only reports; cutting a snapshot is a user decision.
"""
import argparse
import json
import math
import os
import sys
from collections import Counter
from datetime import datetime, timezone
from statistics import median
from typing import Dict, Iterable, List, Optional, Sequence, Set

_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

THRESHOLDS = {'gone_share': 0.25, 'new_share': 0.30, 'company_jsd': 0.10}
TOP_COMPANIES = 50
TOP_SKILLS = 15
DEFAULT_OUT = os.path.join(_ROOT, 'backend', 'data', 'drift', 'latest.json')


def jsd(p: Dict[str, float], q: Dict[str, float]) -> float:
    """Jensen-Shannon divergence, log base 2 (0 = identical, 1 = disjoint). Inputs are counts or shares over any keys."""
    sp, sq = sum(p.values()), sum(q.values())
    if not sp or not sq:
        return float('nan')
    out = 0.0
    for k in set(p) | set(q):
        a, b = p.get(k, 0) / sp, q.get(k, 0) / sq
        m = (a + b) / 2
        if a:
            out += 0.5 * a * math.log2(a / m)
        if b:
            out += 0.5 * b * math.log2(b / m)
    return out


def set_shares(snapshot_uids: Set[str], live_uids: Set[str]) -> dict:
    gone = snapshot_uids - live_uids
    new = live_uids - snapshot_uids
    return {'snapshot_gone': len(gone), 'snapshot_gone_share': len(gone) / len(snapshot_uids) if snapshot_uids else None,
            'live_not_in_snapshot': len(new), 'live_not_in_snapshot_share': len(new) / len(live_uids) if live_uids else None}


def company_shift(snap_companies: Iterable[str], live_companies: Iterable[str], top: int = TOP_COMPANIES) -> dict:
    sc, lc = Counter(snap_companies), Counter(live_companies)
    ns, nl = sum(sc.values()) or 1, sum(lc.values()) or 1
    ranked = sorted(set(sc) | set(lc), key=lambda c: (-(sc[c] / ns + lc[c] / nl), c))
    keep = ranked[:top]

    def bucket(c: Counter):
        d = {k: c[k] for k in keep}
        d['(other)'] = sum(v for k, v in c.items() if k not in set(keep))
        return d

    ps, pl = bucket(sc), bucket(lc)
    movers = sorted(keep, key=lambda c: -abs(lc[c] / nl - sc[c] / ns))[:10]
    return {'jsd': jsd(ps, pl), 'top_n': top, 'companies_snapshot': len(sc), 'companies_live': len(lc),
            'largest_share_changes': [{'company': c, 'snapshot_share': round(sc[c] / ns, 4), 'live_share': round(lc[c] / nl, 4)}
                                      for c in movers]}


def skill_shift(snap_skills: Sequence[Sequence[str]], live_skills: Sequence[Sequence[str]], top: int = TOP_SKILLS) -> dict:
    """Share of postings containing each skill; top skills of either side and the mean absolute change in share."""
    def freq(rows):
        c = Counter()
        for r in rows:
            c.update(set(r))
        n = len(rows) or 1
        return {k: v / n for k, v in c.items()}

    fs, fl = freq(snap_skills), freq(live_skills)
    top_s = [k for k, _ in sorted(fs.items(), key=lambda kv: (-kv[1], kv[0]))[:top]]
    top_l = [k for k, _ in sorted(fl.items(), key=lambda kv: (-kv[1], kv[0]))[:top]]
    union = list(dict.fromkeys(top_l + top_s))
    rows = [{'skill': k, 'snapshot_share': round(fs.get(k, 0), 4), 'live_share': round(fl.get(k, 0), 4)} for k in union]
    return {'top_overlap': len(set(top_s) & set(top_l)), 'top_n': top,
            'mean_abs_share_change': round(sum(abs(r['live_share'] - r['snapshot_share']) for r in rows) / len(rows), 4) if rows else None,
            'skills': rows}


def median_age_days(timestamps: Sequence[Optional[datetime]], now: datetime) -> Optional[float]:
    ages = [(now - t).total_seconds() / 86400 for t in timestamps if t is not None]
    return round(median(ages), 1) if ages else None


def recommend(shares: dict, jsd_value: float) -> dict:
    checks = {
        'gone_share': (shares['snapshot_gone_share'] or 0) >= THRESHOLDS['gone_share'],
        'new_share': (shares['live_not_in_snapshot_share'] or 0) >= THRESHOLDS['new_share'],
        'company_jsd': (jsd_value if jsd_value == jsd_value else 0) >= THRESHOLDS['company_jsd'],
    }
    return {'rule': '>=25% of snapshot jobs gone OR >=30% of live jobs not in snapshot OR company JSD >=0.10',
            'thresholds': THRESHOLDS, 'triggered': checks, 'new_snapshot_recommended': any(checks.values())}


def load_side(schema: str):
    from services.db.postgres import connection
    if schema != 'public' and not schema.startswith('eval_'):
        raise ValueError(schema)
    with connection() as conn, conn.cursor() as cur:
        cur.execute(f"""SELECT job_uid, company_key, skills, COALESCE(source_posted_at, first_seen_at), source_posted_at IS NOT NULL,
                               first_seen_at FROM {schema}.searchable_jobs""")
        return cur.fetchall()


def snapshot_created(version: str) -> datetime:
    path = os.path.join(_ROOT, 'backend', 'data', 'snapshots', f'eval_{version}.manifest.json')
    return datetime.fromisoformat(json.load(open(path))['created_at'])


def compute(version: str, now: Optional[datetime] = None) -> dict:
    now = now or datetime.now(timezone.utc)
    created = snapshot_created(version)
    snap, live = load_side(f'eval_{version}'), load_side('public')
    shares = set_shares({r[0] for r in snap}, {r[0] for r in live})
    comp = company_shift([r[1] for r in snap], [r[1] for r in live])
    live_new_since = sum(1 for r in live if r[5] > created)
    return {
        'generated_at': now.isoformat(), 'snapshot': f'eval_{version}', 'snapshot_created_at': created.isoformat(),
        'counts': {'snapshot_searchable': len(snap), 'live_searchable': len(live)},
        **shares,
        'live_first_seen_after_snapshot': live_new_since,
        'live_first_seen_after_snapshot_share': live_new_since / len(live) if live else None,
        'note_new_share': 'live_not_in_snapshot_share includes postings the snapshot never held because it caps 250 postings per company; '
                          'live_first_seen_after_snapshot_share counts only postings first seen after the snapshot was cut',
        'company_shift': comp,
        'skill_shift': skill_shift([r[2] or [] for r in snap], [r[2] or [] for r in live]),
        'median_posting_age_days': {'snapshot_at_creation': median_age_days([r[3] for r in snap], created),
                                    'live_now': median_age_days([r[3] for r in live], now),
                                    'share_with_source_posted_at': {'snapshot': round(sum(1 for r in snap if r[4]) / len(snap), 3) if snap else None,
                                                                    'live': round(sum(1 for r in live if r[4]) / len(live), 3) if live else None}},
        'recommendation': recommend(shares, comp['jsd']),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--snapshot', default='v1')
    ap.add_argument('--out', default=DEFAULT_OUT)
    args = ap.parse_args()
    report = compute(args.snapshot)
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, 'w', encoding='utf-8') as f:
        json.dump(report, f, indent=2)
    c, r = report['counts'], report['recommendation']
    print(f"snapshot {c['snapshot_searchable']} / live {c['live_searchable']} searchable postings")
    print(f"snapshot jobs gone: {report['snapshot_gone']} ({report['snapshot_gone_share']:.1%})")
    print(f"live not in snapshot: {report['live_not_in_snapshot']} ({report['live_not_in_snapshot_share']:.1%}); "
          f"first seen after the snapshot: {report['live_first_seen_after_snapshot']} ({report['live_first_seen_after_snapshot_share']:.1%})")
    print(f"company JSD (top {report['company_shift']['top_n']} + other): {report['company_shift']['jsd']:.4f}")
    ss = report['skill_shift']
    print(f"top-{ss['top_n']} skills overlap {ss['top_overlap']}, mean abs share change {ss['mean_abs_share_change']}")
    print(f"median posting age (days): {report['median_posting_age_days']['snapshot_at_creation']} at snapshot, "
          f"{report['median_posting_age_days']['live_now']} live now")
    print(f"triggered: {r['triggered']} -> new snapshot recommended: {r['new_snapshot_recommended']}")
    print(f"wrote {args.out}")


if __name__ == '__main__':
    main()
