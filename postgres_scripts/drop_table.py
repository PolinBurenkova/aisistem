"""Drops a recommendation table from PostgreSQL.

Usage:
    python postgres_scripts/drop_table.py --table-name candidates_ranked
"""
from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import pg  # noqa: E402


def drop_table(table_name: str, dbname: str) -> None:
    """Drops a table if it exists."""
    pg.psql(f"DROP TABLE IF EXISTS {table_name}", dbname=dbname)


def main() -> None:
    parser = argparse.ArgumentParser(description="Drop a table from PostgreSQL")
    parser.add_argument("-tn", "--table-name", required=True)
    parser.add_argument("--dbname", default=os.getenv("PGDATABASE", "recsys"))
    args = parser.parse_args()

    if not pg.table_exists(args.table_name, args.dbname):
        print(f"Table '{args.table_name}' does not exist")
        return

    drop_table(args.table_name, args.dbname)
    print(f"Table '{args.table_name}' has been dropped successfully")


if __name__ == "__main__":
    main()
