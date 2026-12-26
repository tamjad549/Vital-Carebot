"""Create a consistent, timestamped backup of the SQLite database (and optional RAG data dir).

Uses SQLite's online backup API so backups are safe even if the file is open in WAL mode.
For PostgreSQL, use `pg_dump --format=custom "$DATABASE_URL" > backup.dump`.
"""
from __future__ import annotations

import argparse
import shutil
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from app.config import settings


def _sqlite_path(database_url: str) -> Path:
    if not database_url.startswith("sqlite:///"):
        raise SystemExit("This helper only backs up local SQLite databases. For PostgreSQL, use pg_dump.")
    raw = database_url[len("sqlite:///"):]
    path = Path(raw)
    if not path.is_absolute():
        path = (Path(__file__).resolve().parent / path).resolve()
    return path


def main() -> None:
    parser = argparse.ArgumentParser(description="Back up Vital CareBot SQLite database safely.")
    parser.add_argument("--out-dir", default="./backups", help="Directory where backup files will be written")
    parser.add_argument("--include-rag", action="store_true", help="Also archive RAG uploads and vector store")
    args = parser.parse_args()

    db_path = _sqlite_path(settings.database_url)
    if not db_path.is_file():
        raise SystemExit(f"Database file not found: {db_path}")

    out_dir = Path(args.out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup_file = out_dir / f"{db_path.stem}-{stamp}.sqlite3"

    src = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
    dst = sqlite3.connect(str(backup_file))
    try:
        src.backup(dst)
        dst.execute("PRAGMA integrity_check").fetchone()
    finally:
        dst.close()
        src.close()

    print(f"Database backup created: {backup_file} ({backup_file.stat().st_size} bytes)")

    if args.include_rag:
        rag_dir = Path(settings.rag_data_dir)
        if not rag_dir.is_absolute():
            rag_dir = (Path(__file__).resolve().parent / rag_dir).resolve()
        if rag_dir.is_dir():
            archive = shutil.make_archive(str(out_dir / f"rag-data-{stamp}"), "zip", root_dir=str(rag_dir))
            print(f"RAG data backup created: {archive}")
        else:
            print(f"RAG data directory not found, skipped: {rag_dir}")


if __name__ == "__main__":
    main()
