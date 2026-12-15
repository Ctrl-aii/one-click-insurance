import argparse
import os
import sqlite3
import sys
import tempfile
from contextlib import closing
from pathlib import Path


LEGACY_DATABASE = Path(__file__).resolve().parent.parent / "data" / "product.sqlite3"


def product_database_path() -> Path:
    override = os.getenv("PRODUCT_DATABASE_PATH")
    if override:
        return Path(override).expanduser().resolve()
    if sys.platform == "win32":
        base = Path(os.getenv("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    else:
        base = Path(os.getenv("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    return base / "SpasiboTravel" / "product.sqlite3"


def migrate_legacy_database(destination: Path, source: Path = LEGACY_DATABASE) -> bool:
    if destination.exists() or not source.is_file() or source.resolve() == destination.resolve():
        return False
    destination.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(suffix=".sqlite3", dir=destination.parent)
    os.close(descriptor)
    temporary = Path(temporary_name)
    try:
        with closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)) as original:
            tables = {row[0] for row in original.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if not {"users", "trips"}.issubset(tables):
                raise RuntimeError("Legacy database does not contain accounts and trips tables.")
            with closing(sqlite3.connect(temporary)) as backup:
                original.backup(backup)
                if backup.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                    raise RuntimeError("Database backup integrity check failed.")
        try:
            if os.name == "nt":
                os.rename(temporary, destination)
            else:
                os.link(temporary, destination)
        except FileExistsError:
            return False
        return True
    finally:
        temporary.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--import-from", type=Path, required=True)
    args = parser.parse_args()
    destination = product_database_path()
    if not migrate_legacy_database(destination, args.import_from):
        parser.exit(1, "Import stopped: destination already exists or source was not found.\n")
    print(destination)


if __name__ == "__main__":
    main()
