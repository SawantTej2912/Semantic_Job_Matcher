"""
Kafka producer: periodically fetches all configured job boards and publishes postings.

  INGEST_INTERVAL_HOURS=12  re-fetch every 12h (freshness tracking needs repeated runs)
  INGEST_INTERVAL_HOURS=0   run once and exit
"""
import os
import time

from services.ingestion.pipeline import KafkaSink, load_boards, run

KAFKA_BROKER = os.getenv("KAFKA_BROKER", "kafka:9092")
INTERVAL_HOURS = float(os.getenv("INGEST_INTERVAL_HOURS", "12"))


def main() -> None:
    while True:
        started = time.time()
        totals = run(load_boards(), KafkaSink(KAFKA_BROKER))
        print(f"Ingestion pass done in {time.time() - started:.0f}s: {totals}", flush=True)
        if INTERVAL_HOURS <= 0:
            return
        time.sleep(INTERVAL_HOURS * 3600)


if __name__ == "__main__":
    main()
