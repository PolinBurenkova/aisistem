"""Minimal PostgreSQL helper built on top of the `psql` CLI.

`psycopg2` is a compiled dependency and is not available in the offline environment, so the
toolbox talks to PostgreSQL through the official `psql` client (present in every PostgreSQL
installation).  Connection parameters are taken from the environment, which keeps passwords out
of the code and out of the repository:

    PGHOST      (default 127.0.0.1)
    PGPORT      (default 5432)
    PGUSER      (default postgres)
    PGPASSWORD  (required for scram-sha-256 authentication)
    PGDATABASE  (default recsys)

The same names are understood by `psql`, so the scripts can also be used directly:

    psql -c "select count(*) from recs_personal"
"""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

DEFAULT_PSQL_CANDIDATES = [
    os.getenv("PSQL_PATH", ""),
    r"D:\PostgreSQL\17\bin\psql.exe",
    r"C:\Program Files\PostgreSQL\17\bin\psql.exe",
    r"C:\Program Files\PostgreSQL\16\bin\psql.exe",
    "psql",
]


def find_psql() -> str:
    """Returns the path to the `psql` executable."""
    for candidate in DEFAULT_PSQL_CANDIDATES:
        if not candidate:
            continue
        if candidate == "psql":
            found = shutil.which("psql")
            if found:
                return found
        elif Path(candidate).exists():
            return candidate
    raise FileNotFoundError(
        "psql не найден. Укажите путь через PSQL_PATH или добавьте PostgreSQL в PATH."
    )


def connection_env() -> dict[str, str]:
    """Environment for `psql` calls (password is passed only through the environment)."""
    env = os.environ.copy()
    # Parity with the reference toolbox: DB_DESTINATION_* is understood as a fallback.
    fallback = {
        "PGHOST": "DB_DESTINATION_HOST",
        "PGPORT": "DB_DESTINATION_PORT",
        "PGDATABASE": "DB_DESTINATION_NAME",
        "PGUSER": "DB_DESTINATION_USER",
        "PGPASSWORD": "DB_DESTINATION_PASSWORD",
    }
    for pg_name, legacy_name in fallback.items():
        if not env.get(pg_name) and env.get(legacy_name):
            env[pg_name] = env[legacy_name]

    env.setdefault("PGHOST", "127.0.0.1")
    env.setdefault("PGPORT", "5432")
    env.setdefault("PGUSER", "postgres")
    env.setdefault("PGSSLMODE", "prefer")
    return env


def psql(
    sql: str | None = None,
    *,
    dbname: str | None = None,
    file: str | None = None,
    quiet: bool = False,
    check: bool = True,
) -> str:
    """Runs `psql` with the given SQL (or a .sql file) and returns stdout."""
    command = [find_psql(), "-v", "ON_ERROR_STOP=1", "-X", "-q"]
    if dbname:
        command += ["-d", dbname]
    if file:
        command += ["-f", file]
    if sql:
        command += ["-c", sql]
    if quiet:
        command += ["-t", "-A"]

    # On Windows psql may write diagnostics to the console instead of the stderr pipe, so the
    # streams are merged and decoded explicitly: this keeps error messages visible.
    result = subprocess.run(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=connection_env(),
    )
    output = (result.stdout or "").strip()
    if check and result.returncode != 0:
        # A rare transient on Windows: psql exits without any message. Retry once.
        if not output:
            result = subprocess.run(
                command,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=connection_env(),
            )
            output = (result.stdout or "").strip()
        if result.returncode != 0:
            raise RuntimeError(
                f"psql завершился с кодом {result.returncode}: {output or 'пустой вывод'}\n"
                f"команда: {' '.join(command)}"
            )
    return output


def database_exists(dbname: str) -> bool:
    """Checks whether a database exists."""
    output = psql(
        f"SELECT 1 FROM pg_database WHERE datname = '{dbname}'",
        dbname="postgres",
        quiet=True,
    )
    return output.strip() == "1"


def create_database(dbname: str) -> None:
    """Creates a database if it does not exist yet."""
    if database_exists(dbname):
        print(f"database '{dbname}' already exists")
        return
    psql(f'CREATE DATABASE "{dbname}"', dbname="postgres")
    print(f"database '{dbname}' created")


def table_exists(table: str, dbname: str) -> bool:
    """Checks whether a table exists in the given database."""
    output = psql(
        f"SELECT to_regclass('public.{table}') IS NOT NULL",
        dbname=dbname,
        quiet=True,
    )
    return output.strip() == "t"


def table_columns(table: str, dbname: str) -> list[str]:
    """Returns the column names of a table."""
    output = psql(
        "SELECT column_name FROM information_schema.columns "
        f"WHERE table_name = '{table}' ORDER BY ordinal_position",
        dbname=dbname,
        quiet=True,
    )
    return [line for line in output.splitlines() if line.strip()]


def count_rows(table: str, dbname: str) -> int:
    """Returns the number of rows in a table."""
    return int(psql(f"SELECT count(*) FROM {table}", dbname=dbname, quiet=True) or 0)


def copy_from_csv(table: str, csv_path: str, dbname: str, columns: str = "") -> None:
    """Loads a CSV file into a table with `\\copy` (client-side COPY, no server file access)."""
    path = os.path.abspath(csv_path).replace("\\", "/")
    target = f"{table} ({columns})" if columns else table
    psql(
        f"\\copy {target} FROM '{path}' WITH (FORMAT csv, HEADER true, ENCODING 'UTF8')",
        dbname=dbname,
    )


def copy_to_csv(query: str, csv_path: str, dbname: str) -> None:
    """Exports a query result to a CSV file with `\\copy`."""
    path = os.path.abspath(csv_path).replace("\\", "/")
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    psql(f"\\copy ({query}) TO '{path}' WITH (FORMAT csv, HEADER true)", dbname=dbname)
