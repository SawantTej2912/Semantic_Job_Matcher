"""
Validate the seed list without touching the database: report job counts per board and
the corpus size under per-company caps.

  python -m services.ingestion.probe [--source ashby] [--normalize]
"""
import argparse
from collections import Counter

from services.ingestion.http import BoardNotFound, HttpClient
from services.ingestion.pipeline import SOURCES_FILE, fetch_board, load_boards
from services.ingestion.sources import ADAPTERS


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--source', choices=sorted(ADAPTERS))
    parser.add_argument('--config', default=SOURCES_FILE)
    parser.add_argument('--normalize', action='store_true', help='Also normalize/filter (counts kept postings)')
    args = parser.parse_args()

    http = HttpClient()
    counts: Counter = Counter()
    for source, board in load_boards(args.config, args.source):
        adapter = ADAPTERS[source](http)
        try:
            if args.normalize:
                kept, fetched, filtered = fetch_board(adapter, board)
                n = len(kept)
                detail = f"fetched {fetched}, kept {n}, filtered {filtered}"
            else:
                n = len(adapter.fetch_board(board))
                detail = f"{n} postings"
        except BoardNotFound:
            print(f"  {source}/{board.token}: NOT FOUND")
            continue
        except Exception as e:
            print(f"  {source}/{board.token}: ERROR {type(e).__name__}: {e}")
            continue
        counts[(source, board.token)] = n
        print(f"  {source}/{board.token}: {detail}")

    by_source = Counter()
    for (source, _), n in counts.items():
        by_source[source] += n
    print(f"\nTotal: {sum(counts.values())} across {len(counts)} boards  {dict(by_source)}")
    for cap in (150, 250, 400):
        print(f"  capped at {cap}/board: {sum(min(n, cap) for n in counts.values())}")


if __name__ == '__main__':
    main()
