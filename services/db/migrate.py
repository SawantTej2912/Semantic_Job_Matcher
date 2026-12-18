"""
Apply numbered SQL migrations from migrations/ in order, once each.

Usage: python -m services.db.migrate
"""
import os
import sys
import time

from services.db.postgres import connection, get_connection

MIGRATIONS_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..', 'migrations'))


def wait_for_postgres(retries: int = 30, delay: float = 2.0) -> None:
    for attempt in range(1, retries + 1):
        try:
            get_connection().close()
            return
        except Exception as e:
            print(f"Waiting for PostgreSQL ({attempt}/{retries}): {e}")
            time.sleep(delay)
    raise RuntimeError("PostgreSQL did not become ready in time")


def apply_migrations() -> list:
    files = sorted(f for f in os.listdir(MIGRATIONS_DIR) if f.endswith('.sql'))
    applied_now = []
    with connection() as conn, conn.cursor() as cur:
        # Serialize concurrent migrators (backend, consumer, embedder may start together).
        cur.execute("SELECT pg_advisory_xact_lock(7342001)")
        cur.execute("""
            CREATE TABLE IF NOT EXISTS schema_migrations (
                version TEXT PRIMARY KEY,
                applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
        """)
        cur.execute("SELECT version FROM schema_migrations")
        done = {row[0] for row in cur.fetchall()}
        for name in files:
            if name in done:
                continue
            with open(os.path.join(MIGRATIONS_DIR, name), encoding='utf-8') as f:
                cur.execute(f.read())
            cur.execute("INSERT INTO schema_migrations (version) VALUES (%s)", (name,))
            applied_now.append(name)
    return applied_now


if __name__ == '__main__':
    wait_for_postgres()
    applied = apply_migrations()
    print(f"Applied migrations: {applied}" if applied else "Schema up to date")
    sys.exit(0)
