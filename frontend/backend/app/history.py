"""The older history: style checks, verification requests and the activity log.

Kept in JSON files, or in PostgreSQL if DATABASE_URL is set. The server also holds the records in
memory, so only one server process may write them.
"""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

from app.database import PostgresDatabase

_saving = threading.Lock()


def load_json_list(path: Path) -> list:
    """A damaged file is put aside, because the next save would replace it with a nearly empty one."""
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return data
    except ValueError:
        pass
    kept = path.with_name(f"{path.stem}.damaged-{time.strftime('%Y%m%d-%H%M%S')}-{time.time_ns() % 1000000:06d}.json")
    path.rename(kept)
    print(f"{path.name} could not be read. It was kept as {kept.name}, and an empty list is used.")
    return []


def save_json_list(path: Path, data: list) -> None:
    """Write a new file and then swap it in, so that a crash never leaves half a file."""
    new = path.with_name(f".{path.stem}.new.json")  # .json, so that Git ignores it too
    with _saving:
        try:
            with new.open("w", encoding="utf-8") as file:
                json.dump(data, file, indent=2, ensure_ascii=False)
                file.flush()
                os.fsync(file.fileno())
            os.replace(new, path)
        except OSError as error:
            print(f"Could not save {path.name}: {error}")
            new.unlink(missing_ok=True)


class DatabaseHistory:
    def __init__(self, database: PostgresDatabase):
        self._database = database

    def load(self, kind: str) -> list[dict]:
        with self._database.transaction() as run:
            rows = run("SELECT data FROM history WHERE kind = ? ORDER BY id", (kind,)).fetchall()
        return [json.loads(row[0]) for row in rows]

    def add(self, kind: str, record: dict) -> dict:
        with self._database.transaction() as run:
            run("SELECT pg_advisory_xact_lock(hashtext(?))", (f"history-{kind}",))
            number = run("SELECT coalesce(max(id), 0) + 1 FROM history WHERE kind = ?", (kind,)).fetchone()[0]
            record = record | {"id": number}
            run("INSERT INTO history VALUES (?, ?, ?, ?)", (kind, number, record.get("owner"), json.dumps(record)))
        return record

    def remove(self, kind: str, ids: list[int]) -> None:
        with self._database.transaction() as run:
            run("DELETE FROM history WHERE kind = ? AND id = ANY(?)", (kind, ids))

    def save_all(self, kind: str, records: list[dict]) -> None:
        """For the activity log, which is short and has no ids."""
        with self._database.transaction() as run:
            run("DELETE FROM history WHERE kind = ?", (kind,))
            for number, record in enumerate(records, 1):
                run("INSERT INTO history VALUES (?, ?, NULL, ?)", (kind, number, json.dumps(record)))
