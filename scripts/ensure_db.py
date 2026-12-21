"""确保目标 PostgreSQL 数据库存在：python scripts/ensure_db.py <sqlalchemy_url> <dbname>"""

from __future__ import annotations

import sys

import psycopg
from sqlalchemy.engine import make_url


def main() -> int:
    if len(sys.argv) != 3:
        print("usage: ensure_db.py <sqlalchemy_url> <dbname>", file=sys.stderr)
        return 2
    url = make_url(sys.argv[1])
    target = sys.argv[2]
    admin_url = url.set(database="postgres", drivername="postgresql")
    dsn = admin_url.render_as_string(hide_password=False)
    with psycopg.connect(dsn, autocommit=True) as conn, conn.cursor() as cur:
        cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (target,))
        if cur.fetchone():
            print(f"database exists: {target}")
            return 0
        cur.execute(f'CREATE DATABASE "{target}"')
        print(f"database created: {target}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
