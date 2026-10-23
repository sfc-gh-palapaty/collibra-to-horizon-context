"""Shared Snowflake helpers for the migration kit.

Connection comes from ~/.snowflake/connections.toml (name via --connection or SNOWFLAKE_CONNECTION).
"""
from __future__ import annotations

import os
import pathlib
from contextlib import contextmanager
from typing import Iterator

import snowflake.connector

from paths import EXPORTS, GENERATED, MAPPING, ROOT, WORK, writable  # noqa: F401  re-exported for scripts


def connection_name(cli_value: str | None = None) -> str:
    return cli_value or os.environ.get("SNOWFLAKE_CONNECTION", "default")


@contextmanager
def connect(name: str | None = None) -> Iterator[snowflake.connector.SnowflakeConnection]:
    con = snowflake.connector.connect(
        connection_name=connection_name(name),
        server_session_keep_alive=False,
    )
    try:
        yield con
    finally:
        con.close()


def run_file(con, path: pathlib.Path) -> list[tuple]:
    """Execute every statement in a SQL file; return rows of the last statement."""
    last = None
    for cur in con.execute_string(path.read_text(), remove_comments=True):
        last = cur
    return last.fetchall() if last is not None and last.description else []


def query(con, sql: str, params: tuple | None = None) -> list[dict]:
    cur = con.cursor(snowflake.connector.DictCursor)
    cur.execute(sql, params)
    return cur.fetchall()


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description="Run a SQL file against Snowflake")
    ap.add_argument("sql_file")
    ap.add_argument("--connection")
    args = ap.parse_args()
    with connect(args.connection) as c:
        for row in run_file(c, pathlib.Path(args.sql_file)):
            print(row)
