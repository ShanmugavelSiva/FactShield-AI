"""Copy the user data of this computer into the PostgreSQL database of DATABASE_URL.

    venv/bin/python -m app.import_data             # show what would be copied
    venv/bin/python -m app.import_data --copy

The local files are only read. Everything is copied in one step, or nothing. The database must
still be empty, so that nothing in it can be overwritten or doubled.
"""

from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

from app.database import Database, shared_database
from app.rag.config import data_dir

HISTORY = Path(__file__).resolve().parent / "data"
TABLES = {
    "cases.db": {
        "cases": "id, owner, kind, created_at, title, verdict, claims, sources, data",
        "exchanges": "number, case_id, data", "shares": "token_hash, case_id, expires_at",
    },
    "accounts.db": {
        "accounts": "id, username, name_key, salt, password_hash, owner, created_at", "sessions": "token_hash, account_id, expires_at",
        "account_emails": "account_id, email, confirmed_at",
    },
}


def read_local(folder: Path, history: Path) -> dict[str, tuple[str, list[tuple]]]:
    found = {}
    for name, tables in TABLES.items():
        path = folder / name
        if not path.exists():
            continue
        source = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
        try:
            known = {row[0] for row in source.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            for table, columns in tables.items():
                if table == "account_emails" and table not in known:
                    continue  # a file from before addresses existed
                found[table] = columns, source.execute(f"SELECT {columns} FROM {table}").fetchall()
        finally:
            source.close()
    rows = []
    for kind in ("predictions", "verifications", "activity"):
        path = history / f"{kind}.json"
        if path.exists():  # a damaged file ends the import here, before anything is written
            for number, item in enumerate(json.loads(path.read_text(encoding="utf-8")), 1):
                rows.append((kind, int(item.get("id", number)), item.get("owner"), json.dumps(item)))
    found["history"] = "kind, id, owner, data", rows
    return found


def copy(found: dict[str, tuple[str, list[tuple]]], target: Database) -> None:
    with target.transaction() as run:
        used = [table for table in found if run(f"SELECT 1 FROM {table} LIMIT 1").fetchone()]
        if used:
            raise ValueError(f"The database already has data in: {', '.join(used)}. Nothing was copied.")
        for table, (columns, rows) in found.items():
            places = ", ".join("?" * len(columns.split(",")))
            for row in rows:
                run(f"INSERT INTO {table} ({columns}) VALUES ({places})", row)
        # Rows were given their old numbers, so the counters have to continue after them.
        for table, column in (("accounts", "id"), ("exchanges", "number")):
            run(f"SELECT setval(pg_get_serial_sequence('{table}', '{column}'), coalesce(max({column}), 0) + 1, false) FROM {table}")


def main(arguments: list[str]) -> int:
    if arguments not in ([], ["--copy"]):
        print("Use no argument to see what would be copied, or: --copy")
        return 2
    found = read_local(data_dir(), HISTORY)
    for table, (_, rows) in found.items():
        print(f"{table}: {len(rows)}")
    if not arguments:
        print("Nothing was copied. Add --copy to copy these records.")
        return 0
    target = shared_database()
    if target is None:
        print("DATABASE_URL is not set.")
        return 2
    try:
        copy(found, target)
    except ValueError as error:
        print(error)
        return 1
    print("Copied. The local files were not changed.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
