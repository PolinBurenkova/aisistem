"""Exports a recommendation table from PostgreSQL back to the service artefacts (CSV).

This is the reverse of `load_all.py`: it is useful when the tables were produced/updated by another
process (Airflow DAG, manual SQL) and the web service has to be refreshed without re-running the
offline pipeline.

Usage:
    python postgres_scripts/load_table.py --table-name candidates_ranked
    python postgres_scripts/load_table.py --table-name online_recs --save-dir /tmp/recs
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

# Table -> file name expected by the recommendation services.
FILE_NAMES = {
    "catalog": "catalog.csv",
    "default_recs": "default_recs.csv",
    "candidates_ranked": "personal_recs.csv",
    "online_recs": "similar_items.csv",
}

# Explicit column order keeps the exported CSV compatible with the loader.
COLUMNS = {
    "catalog": "item_id, category_id, parent_id, available, price",
    "default_recs": "id, item_id, items_selected, score, rank",
    "candidates_ranked": "user_id, item_id, rank, cb_score",
    "online_recs": "id, rec_id, itemid_1, itemid_2, score",
}


def export_table(table_name: str, save_dir: str, dbname: str) -> str:
    """Exports the table to CSV and returns the path."""
    if table_name not in FILE_NAMES:
        raise SystemExit(
            f"Unknown table '{table_name}'. Available: {', '.join(FILE_NAMES)}"
        )
    if not pg.table_exists(table_name, dbname):
        raise SystemExit(f"Table '{table_name}' does not exist in database '{dbname}'")

    order = COLUMNS[table_name]
    query = f"SELECT {order} FROM {table_name}"
    if table_name == "candidates_ranked":
        query += " ORDER BY user_id, rank"
    elif table_name == "online_recs":
        query += " ORDER BY itemid_1, score DESC"
    elif table_name == "default_recs":
        query += " ORDER BY rank"
    else:
        query += " ORDER BY item_id"

    path = os.path.join(save_dir, FILE_NAMES[table_name])
    pg.copy_to_csv(query, path, dbname)
    return path


def main() -> None:
    parser = argparse.ArgumentParser(description="PostgreSQL -> service CSV artefacts")
    parser.add_argument("-tn", "--table-name", required=True)
    parser.add_argument("-sd", "--save-dir", default=os.path.join("fastapi_service", "recommendations"))
    parser.add_argument("--dbname", default=os.getenv("PGDATABASE", "recsys"))
    args = parser.parse_args()

    path = export_table(args.table_name, args.save_dir, args.dbname)
    print(f"Table '{args.table_name}' is successfully loaded to '{path}'")


if __name__ == "__main__":
    main()
