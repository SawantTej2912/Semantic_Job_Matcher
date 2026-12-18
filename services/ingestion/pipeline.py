"""
Multi-source ingestion: fetch every configured board, normalize, filter, enrich, and hand
postings to a sink.

  python -m services.ingestion.pipeline --direct            # write straight to Postgres
  python -m services.ingestion.pipeline                     # publish to Kafka (consumer writes)
  python -m services.ingestion.pipeline --source lever --board palantir --direct

Message protocol on the Kafka topic (single partition, so order is preserved per run):
  {"type": "posting", "run_id", "source", "board", "posting": {...}, "payload": {...}}
  {"type": "board_complete", "run_id", "source", "board", "seen": [job_uid...], "fetched", "filtered"}
  {"type": "board_failed", "run_id", "source", "board", "error"}
"""
import argparse
import json
import os
import time
import traceback
import uuid
from datetime import datetime, timezone
from typing import Iterable, List, Optional, Tuple

import yaml

from services.ingestion.enrich import enrich
from services.ingestion.http import BoardNotFound, HttpClient
from services.ingestion.models import JobPosting, RawPosting
from services.ingestion.sources import ADAPTERS, BoardConfig
from services.ingestion.text import looks_english

SOURCES_FILE = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..', 'config', 'sources.yaml'))
MIN_DESCRIPTION_CHARS = 200
TOPIC = os.getenv('KAFKA_JOBS_TOPIC', 'jobs_raw')


def load_boards(path: str = SOURCES_FILE, source: Optional[str] = None,
                board: Optional[str] = None) -> List[Tuple[str, BoardConfig]]:
    with open(path, encoding='utf-8') as f:
        config = yaml.safe_load(f) or {}
    boards = []
    for source_name, entries in (config.get('sources') or {}).items():
        if source_name not in ADAPTERS:
            raise ValueError(f"Unknown source '{source_name}' in {path}")
        if source and source_name != source:
            continue
        for entry in entries or []:
            cfg = BoardConfig(entry if isinstance(entry, dict) else {'token': entry})
            if board and cfg.token != board:
                continue
            boards.append((source_name, cfg))
    return boards


def keep_posting(posting: JobPosting) -> bool:
    if not posting.title or len(posting.description_text) < MIN_DESCRIPTION_CHARS:
        return False
    if posting.language and not posting.language.lower().startswith('en'):
        return False
    return looks_english(posting.description_text)


def fetch_board(adapter, board: BoardConfig) -> Tuple[List[RawPosting], int, int]:
    """Returns (kept postings, fetched count, filtered count)."""
    kept: List[RawPosting] = []
    fetched = filtered = 0
    for raw in adapter.fetch_and_normalize(board):
        fetched += 1
        if not keep_posting(raw.posting):
            filtered += 1
            continue
        enrich(raw.posting)
        kept.append(raw)
    return kept, fetched, filtered


class DirectSink:
    """Writes to Postgres in-process (bulk backfill, tests)."""

    def __init__(self):
        from services.ingestion import store
        self.store = store

    def board_started(self, run_id, source, board, started_at):
        self.store.ensure_run(run_id, source, board, started_at)

    def posting(self, run_id, raw: RawPosting):
        return self.store.upsert_posting(run_id, raw.posting, raw.payload)

    def board_complete(self, run_id, source, board, seen, fetched, filtered):
        return self.store.complete_board(run_id, source, board, seen, fetched, filtered)

    def board_failed(self, run_id, source, board, error):
        self.store.ensure_run(run_id, source, board)
        self.store.fail_board(run_id, error)

    def close(self):
        pass


class KafkaSink:
    """Publishes the message protocol above; services.kafka.consumer applies it to Postgres."""

    def __init__(self, broker: str):
        from confluent_kafka import Producer
        self.producer = Producer({
            'bootstrap.servers': broker,
            'client.id': 'job-ingestion-producer',
            'message.max.bytes': 5 * 1024 * 1024,
            'compression.type': 'gzip',
        })

    def _send(self, key: str, message: dict):
        self.producer.produce(TOPIC, key=key.encode(), value=json.dumps(message, default=str).encode())
        self.producer.poll(0)

    def board_started(self, run_id, source, board, started_at):
        self._send(f"{source}:{board}", {'type': 'board_started', 'run_id': run_id, 'source': source,
                                         'board': board, 'started_at': started_at.isoformat()})

    def posting(self, run_id, raw: RawPosting):
        p = raw.posting
        self._send(p.job_uid, {'type': 'posting', 'run_id': run_id, 'source': p.source, 'board': p.board,
                               'posting': p.model_dump(mode='json'), 'payload': raw.payload})

    def board_complete(self, run_id, source, board, seen, fetched, filtered):
        self._send(f"{source}:{board}", {'type': 'board_complete', 'run_id': run_id, 'source': source,
                                         'board': board, 'seen': list(seen), 'fetched': fetched,
                                         'filtered': filtered})
        self.producer.flush()

    def board_failed(self, run_id, source, board, error):
        self._send(f"{source}:{board}", {'type': 'board_failed', 'run_id': run_id, 'source': source,
                                         'board': board, 'error': error})
        self.producer.flush()

    def close(self):
        self.producer.flush()


def run(boards: Iterable[Tuple[str, BoardConfig]], sink, http: Optional[HttpClient] = None) -> dict:
    http = http or HttpClient()
    totals = {'boards': 0, 'failed_boards': 0, 'fetched': 0, 'kept': 0, 'filtered': 0}
    for source_name, board in boards:
        adapter = ADAPTERS[source_name](http)
        run_id = str(uuid.uuid4())
        started_at = datetime.now(timezone.utc)
        t0 = time.time()
        try:
            kept, fetched, filtered = fetch_board(adapter, board)
        except BoardNotFound:
            sink.board_failed(run_id, source_name, board.token, 'board not found (404)')
            totals['failed_boards'] += 1
            print(f"✗ {source_name}/{board.token}: board not found")
            continue
        except Exception as e:
            sink.board_failed(run_id, source_name, board.token, f"{type(e).__name__}: {e}")
            totals['failed_boards'] += 1
            print(f"✗ {source_name}/{board.token}: {type(e).__name__}: {e}")
            traceback.print_exc()
            continue
        sink.board_started(run_id, source_name, board.token, started_at)
        for raw in kept:
            sink.posting(run_id, raw)
        sink.board_complete(run_id, source_name, board.token, [r.posting.job_uid for r in kept], fetched, filtered)
        totals['boards'] += 1
        totals['fetched'] += fetched
        totals['kept'] += len(kept)
        totals['filtered'] += filtered
        print(f"✓ {source_name}/{board.token}: fetched {fetched}, kept {len(kept)}, "
              f"filtered {filtered} ({time.time() - t0:.1f}s)")
    sink.close()
    return totals


def main():
    parser = argparse.ArgumentParser(description='Fetch job postings from all configured sources.')
    parser.add_argument('--direct', action='store_true', help='Write to Postgres directly instead of Kafka')
    parser.add_argument('--source', choices=sorted(ADAPTERS), help='Only this source')
    parser.add_argument('--board', help='Only this board token')
    parser.add_argument('--config', default=SOURCES_FILE)
    args = parser.parse_args()

    boards = load_boards(args.config, args.source, args.board)
    if not boards:
        raise SystemExit('No boards matched.')
    if args.direct:
        from services.db.migrate import apply_migrations, wait_for_postgres
        wait_for_postgres()
        apply_migrations()
        sink = DirectSink()
    else:
        sink = KafkaSink(os.getenv('KAFKA_BROKER', 'localhost:29092'))
    totals = run(boards, sink)
    print(f"\nDone: {totals}")


if __name__ == '__main__':
    main()
