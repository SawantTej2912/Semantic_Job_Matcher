#!/usr/bin/env python3
"""Human vs LLM agreement on audited pairs: weighted kappa (quadratic), exact / +-1 agreement, confusion matrix.

  POSTGRES_HOST=localhost python backend/scripts/eval_agreement.py --eval-set v1
"""
import argparse
import os
import sys

_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
sys.path.insert(0, _ROOT)

from services.evals import audit  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--eval-set', default='v1')
    ap.add_argument('--labeler', default=audit.LABELER)
    ap.add_argument('--audit-only', action='store_true',
                    help='only the frozen pairs of the original blind audit (backend/data/eval/<set>/audit_pairs.json)')
    args = ap.parse_args()
    res = audit.agreement_for_set(args.eval_set, args.labeler, audit_only=args.audit_only)
    if res is None:
        print("no human labels yet")
        return
    print(f"audited pairs: {res['n']}")
    print(f"exact agreement: {res['exact']:.3f}   within +-1: {res['within_1']:.3f}")
    k = res['weighted_kappa_quadratic']
    print(f"weighted kappa (quadratic): {'undefined (no variance)' if k is None else f'{k:.3f}'}")
    print("confusion (rows = human 0..3, cols = LLM 0..3):")
    for g, row in enumerate(res['confusion_human_rows_llm_cols']):
        print(f"  human {g}: " + ' '.join(f"{c:4d}" for c in row))


if __name__ == '__main__':
    main()
