"""Статика не должна отдавать базу данных, исходники и ключи.

Сервер раздаёт только каталог mvp/ по адресу /mvp. Тест защищает от возврата
StaticFiles(directory=ROOT), который раздавал весь корень проекта (см. PR #37).
"""

import unittest
from pathlib import Path

try:
    from fastapi.testclient import TestClient
    from backend import server
except ModuleNotFoundError:
    TestClient = None
    server = None
except RuntimeError:
    from tests.asgi_client import ASGITestClient as TestClient
    from backend import server

ROOT = Path(__file__).resolve().parent.parent


@unittest.skipIf(TestClient is None, "нужен FastAPI")
class StaticExposureTest(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(server.app, follow_redirects=False)

    def test_private_files_are_not_served(self):
        for path in (
            "/data/policies.sqlite3",
            "/data/product.sqlite3",
            "/backend/server.py",
            "/.env.local",
            "/.git/config",
            "/mvp/../data/policies.sqlite3",
            "/mvp/%2e%2e/data/policies.sqlite3",
        ):
            with self.subTest(path=path):
                self.assertNotEqual(self.client.get(path).status_code, 200)

    def test_mvp_interface_is_still_served(self):
        self.assertEqual(self.client.get("/mvp/").status_code, 200)

    def test_payout_calculator_assets_are_served(self):
        self.assertEqual(self.client.get("/mvp/calculator.js").status_code, 200)
        self.assertEqual(self.client.get("/mvp/calculator.css").status_code, 200)

    def test_only_mvp_directory_is_mounted(self):
        mounts = [route for route in server.app.routes if route.__class__.__name__ == "Mount"]
        for mount in mounts:
            with self.subTest(path=mount.path):
                self.assertEqual(Path(mount.app.directory).resolve(), (ROOT / "mvp").resolve())


if __name__ == "__main__":
    unittest.main()
