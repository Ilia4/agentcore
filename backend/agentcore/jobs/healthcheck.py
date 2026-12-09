import os

from psycopg import Error, connect


def healthy() -> bool:
    url = os.environ.get("AGENTCORE_DATABASE_URL")
    if not url:
        return False
    if url.startswith("postgresql+psycopg://"):
        url = url.replace("postgresql+psycopg://", "postgresql://", 1)
    if not url.startswith("postgresql://"):
        return False
    try:
        with connect(url, connect_timeout=3) as db:
            db.execute("SET LOCAL statement_timeout = '2s'")
            db.execute("SELECT 1 FROM settings LIMIT 1")
    except Error:
        return False
    return True


if __name__ == "__main__":
    raise SystemExit(0 if healthy() else 1)
