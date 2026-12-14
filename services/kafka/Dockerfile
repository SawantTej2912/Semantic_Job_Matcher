FROM python:3.11-slim

WORKDIR /app

# Ingestion producer/consumer: no ML dependencies (embedding runs in the 'embedder' service)
COPY services/kafka/requirements.txt ./kafka_requirements.txt
RUN pip install --no-cache-dir -r kafka_requirements.txt

# Package code, source config and SQL migrations
COPY services/ ./services/
COPY config/ ./config/
COPY migrations/ ./migrations/

CMD ["python", "-m", "services.kafka.producer"]
