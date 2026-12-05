"""Shows the contents of a recommendation table stored in PostgreSQL.

Usage:
    python postgres_scripts/show_table.py --table-name candidates_ranked
    python postgres_scripts/show_table.py --table-name default_recs --limit 5

Connection parameters come from the standard `PG*` environment variables
(or the legacy `DB_DESTINATION_*` names, see `pg.py`).
"""
from __future__ import annotations

import argparse
import os
import sys

try:  # Windows consoles may default to a non-UTF-8 code page
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001 - older interpreters
    pass

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import pg  # noqa: E402


def extract_table(table_name: str, limit: int | None = None, dbname: str | None = None) -> str:
    """Returns the table contents as formatted text (psql aligned output)."""
    dbname = dbname or os.getenv("PGDATABASE", "recsys")
    if not pg.table_exists(table_name, dbname):
        raise SystemExit(f"Table '{table_name}' does not exist in database '{dbname}'")

    query = f"SELECT * FROM {table_name}"
    if limit:
        query += f" LIMIT {limit}"
    return pg.psql(f"{query};", dbname=dbname)


def main() -> None:
    parser = argparse.ArgumentParser(description="Show a table from PostgreSQL")
    parser.add_argument("-tn", "--table-name", required=True)
    parser.add_argument("-l", "--limit", type=int, default=10)
    parser.add_argument("--dbname", default=os.getenv("PGDATABASE", "recsys"))
    args = parser.parse_args()

    print(f"database '{args.dbname}', table '{args.table_name}', rows: "
          f"{pg.count_rows(args.table_name, args.dbname):,}")
    print(extract_table(args.table_name, args.limit, args.dbname))


if __name__ == "__main__":
    main()
