"""Loads the recommendation artefacts (CSV) into a local PostgreSQL database.

Why this script exists
----------------------
The reference project stores the recommendation tables in PostgreSQL and loads them with the
Airflow DAGs.  In this adaptation the tables are produced by `recsys/offline_pipeline.py` as CSV,
so the loading step is a standalone, idempotent command:

    1. create the database if it does not exist (`recsys` by default);
    2. apply `postgres_scripts/schema.sql` (idempotent DDL + indexes);
    3. TRUNCATE + COPY each artefact into its table;
    4. verify row counts and print a summary.

Connection comes from the standard `PG*` environment variables (the password is never hardcoded):

    PGHOST=127.0.0.1 PGPORT=5432 PGUSER=postgres PGPASSWORD=... python postgres_scripts/load_all.py

Usage
-----
    python postgres_scripts/load_all.py
    python postgres_scripts/load_all.py --dbname recsys --recs-dir fastapi_service/recommendations
    python postgres_scripts/load_all.py --dry-run          # только показать план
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

# (table, csv file, expected columns) — порядок совпадает со схемой
ARTEFACTS = [
    ("catalog", "catalog.csv",
     ["item_id", "category_id", "parent_id", "available", "price"]),
    ("default_recs", "default_recs.csv",
     ["id", "item_id", "items_selected", "score", "rank"]),
    ("candidates_ranked", "personal_recs.csv",
     ["user_id", "item_id", "rank", "cb_score"]),
    ("online_recs", "similar_items.csv",
     ["id", "rec_id", "itemid_1", "itemid_2", "score"]),
]


def load(dbname: str, recs_dir: str, truncate: bool = True, dry_run: bool = False) -> dict[str, int]:
    """Creates the database/schema and copies every artefact; returns row counts."""
    schema_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "schema.sql")

    missing = [name for _, name, _ in ARTEFACTS if not os.path.exists(os.path.join(recs_dir, name))]
    if missing:
        raise SystemExit(
            f"Не найдены артефакты: {', '.join(missing)}\n"
            "Сначала выполните: python recsys/offline_pipeline.py"
        )

    print(f"host={os.getenv('PGHOST', '127.0.0.1')} port={os.getenv('PGPORT', '5432')} "
          f"user={os.getenv('PGUSER', 'postgres')} db={dbname}")
    print(f"artefacts: {os.path.abspath(recs_dir)}")
    if dry_run:
        for table, name, columns in ARTEFACTS:
            print(f"  {name:20s} -> {table:18s} ({', '.join(columns)})")
        return {}

    pg.create_database(dbname)
    pg.psql(file=schema_path, dbname=dbname)
    print("schema applied")

    counts = {}
    for table, name, columns in ARTEFACTS:
        if truncate:
            pg.psql(f"TRUNCATE TABLE {table}", dbname=dbname)
        pg.copy_from_csv(table, os.path.join(recs_dir, name), dbname, ", ".join(columns))
        counts[table] = pg.count_rows(table, dbname)
        print(f"  loaded {name:20s} -> {table:18s} {counts[table]:>8,} rows")

    return counts


def main() -> None:
    parser = argparse.ArgumentParser(description="CSV artefacts -> PostgreSQL")
    parser.add_argument("--dbname", default=os.getenv("PGDATABASE", "recsys"))
    parser.add_argument("--recs-dir", default=os.path.join("fastapi_service", "recommendations"))
    parser.add_argument("--no-truncate", action="store_true",
                        help="не очищать таблицы перед загрузкой (по умолчанию TRUNCATE)")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    counts = load(args.dbname, args.recs_dir, truncate=not args.no_truncate, dry_run=args.dry_run)
    if counts:
        total = sum(counts.values())
        print(f"\nГотово: {len(counts)} таблиц, {total:,} строк в базе '{args.dbname}'.")
        print("Проверка: python postgres_scripts/show_table.py --table-name candidates_ranked")


if __name__ == "__main__":
    main()
