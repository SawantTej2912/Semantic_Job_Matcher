"""
Kafka consumer: applies the ingestion message protocol (see services/ingestion/pipeline.py)
to Postgres. Embedding happens separately in the 'embedder' service.
"""
import json
import os
import time
from datetime import datetime

from confluent_kafka import Consumer, KafkaError

from services.db.migrate import apply_migrations, wait_for_postgres
from services.ingestion import store
from services.ingestion.models import JobPosting
from services.ingestion.pipeline import TOPIC

KAFKA_BROKER = os.getenv("KAFKA_BROKER", "kafka:9092")
GROUP_ID = "job_ingestion_group"


def get_kafka_consumer() -> Consumer:
    return Consumer({
        'bootstrap.servers': KAFKA_BROKER,
        'group.id': GROUP_ID,
        'auto.offset.reset': 'earliest',
        # Commit only after a message has been applied, so a crash replays it (handlers are idempotent).
        'enable.auto.commit': False,
    })


def wait_for_kafka(retries: int = 30) -> None:
    from confluent_kafka.admin import AdminClient
    for attempt in range(1, retries + 1):
        try:
            AdminClient({'bootstrap.servers': KAFKA_BROKER}).list_topics(timeout=5)
            return
        except Exception as e:
            print(f"Waiting for Kafka ({attempt}/{retries}): {e}")
            time.sleep(2)
    raise RuntimeError("Kafka did not become ready in time")


def handle_message(message: dict) -> None:
    kind = message.get('type')
    if kind == 'board_started':
        store.ensure_run(message['run_id'], message['source'], message['board'],
                         datetime.fromisoformat(message['started_at']))
    elif kind == 'posting':
        store.ensure_run(message['run_id'], message['source'], message['board'])
        posting = JobPosting.model_validate(message['posting'])
        status = store.upsert_posting(message['run_id'], posting, message['payload'])
        if status != 'unchanged':
            print(f"  {status}: {posting.job_uid} — {posting.title}")
    elif kind == 'board_complete':
        closed = store.complete_board(message['run_id'], message['source'], message['board'],
                                      message['seen'], message['fetched'], message['filtered'])
        print(f"✓ {message['source']}/{message['board']}: {len(message['seen'])} seen, {closed} closed")
    elif kind == 'board_failed':
        store.ensure_run(message['run_id'], message['source'], message['board'])
        store.fail_board(message['run_id'], message.get('error', 'unknown error'))
        print(f"✗ {message['source']}/{message['board']}: {message.get('error')}")
    else:
        print(f"Ignoring message of unknown type: {kind!r}")


def consume_forever() -> None:
    wait_for_kafka()
    wait_for_postgres()
    apply_migrations()

    consumer = get_kafka_consumer()
    consumer.subscribe([TOPIC])
    print(f"Consuming '{TOPIC}' from {KAFKA_BROKER}")
    try:
        while True:
            msg = consumer.poll(timeout=1.0)
            if msg is None:
                continue
            if msg.error():
                if msg.error().code() in (KafkaError._PARTITION_EOF, KafkaError.UNKNOWN_TOPIC_OR_PART):
                    time.sleep(1)
                    continue
                print(f"Consumer error: {msg.error()}")
                continue
            try:
                handle_message(json.loads(msg.value().decode('utf-8')))
            except Exception as e:
                # Poison messages are logged and skipped rather than blocking the partition.
                print(f"❌ Failed to apply message at offset {msg.offset()}: {type(e).__name__}: {e}")
            consumer.commit(message=msg, asynchronous=False)
    except KeyboardInterrupt:
        pass
    finally:
        consumer.close()


if __name__ == "__main__":
    consume_forever()
