import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from backend.local_storage import migrate_legacy_database, product_database_path


class LocalStorageTest(unittest.TestCase):
    def test_path_is_independent_of_checkout(self):
        with patch.dict(os.environ, {"PRODUCT_DATABASE_PATH": ""}):
            path = product_database_path()
            self.assertEqual(path.parent.name, "SpasiboTravel")
            self.assertEqual(path.name, "product.sqlite3")

    def test_migration_preserves_source_and_never_overwrites(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "old.sqlite3"
            destination = Path(folder) / "new.sqlite3"
            with closing(sqlite3.connect(source)) as connection:
                connection.executescript("CREATE TABLE users (id INTEGER); CREATE TABLE trips (id INTEGER); INSERT INTO users VALUES (1); INSERT INTO trips VALUES (2);")
            self.assertTrue(migrate_legacy_database(destination, source))
            self.assertTrue(source.exists())
            with closing(sqlite3.connect(destination)) as connection:
                self.assertEqual(connection.execute("SELECT id FROM trips").fetchone()[0], 2)
                connection.execute("INSERT INTO trips VALUES (3)")
                connection.commit()
            self.assertFalse(migrate_legacy_database(destination, source))
            with closing(sqlite3.connect(destination)) as connection:
                self.assertEqual(connection.execute("SELECT count(*) FROM trips").fetchone()[0], 2)

    def test_invalid_legacy_database_is_not_imported(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "old.sqlite3"
            destination = Path(folder) / "new.sqlite3"
            with closing(sqlite3.connect(source)) as connection:
                connection.execute("CREATE TABLE unrelated (id INTEGER)")
            with self.assertRaises(RuntimeError):
                migrate_legacy_database(destination, source)
            self.assertFalse(destination.exists())
