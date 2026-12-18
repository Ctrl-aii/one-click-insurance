"""Deployment contract and migration rehearsals. No Docker daemon or real databases."""
import os
import secrets
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

from backend import product_api, server
from backend.local_storage import migrate_legacy_database, product_database_path
from tests.asgi_client import ASGITestClient
from tests.widget_context_fixture import direct_schedule_row


class AuditStorageTest(unittest.TestCase):
    def test_build_inputs_and_database_are_in_the_compose_mount(self):
        root = Path(__file__).resolve().parents[1]
        docker = (root / "Dockerfile").read_text(encoding="utf-8")
        compose = (root / "compose.yaml").read_text(encoding="utf-8")
        excluded = (root / ".dockerignore").read_text(encoding="utf-8").splitlines()
        for line in docker.splitlines():
            if line.startswith("COPY "):
                source = line.split()[1]
                self.assertTrue((root / source).exists(), source)
                self.assertNotIn(source, {".", "./", "data/", ".env.local"})
        for pattern in (".env", ".env.*", "data", "**/*.sqlite*"):
            self.assertIn(pattern, excluded)
        self.assertIn("PRODUCT_DATABASE_PATH=/app/data/product.sqlite3", docker)
        self.assertIn("PRODUCT_DATABASE_PATH: /app/data/product.sqlite3", compose)
        self.assertIn("./data:/app/data", compose)
        self.assertIn("./.env.local:/app/.env.local:ro", compose)

    def test_v2_reopens_same_application_data_across_lifespans(self):
        headers = {"X-Requested-With": "XMLHttpRequest"}
        credentials = {"login": "qa" + secrets.token_hex(4), "password": secrets.token_urlsafe(16)}
        with tempfile.TemporaryDirectory() as folder:
            volume = Path(folder) / "data"
            path = volume / "product.sqlite3"
            with patch.dict(os.environ, {"PRODUCT_DATABASE_PATH": str(path)}), patch.object(
                product_api, "DATABASE", path
            ), patch.object(server, "DATABASE", volume / "policies.sqlite3"), patch.object(
                product_api, "resolve_place", side_effect=lambda i: {"name": str(i), "latitude": 10*i, "longitude": 20*i}
            ), patch.object(product_api.rasp, "configured", return_value=True), patch.object(
                product_api.rasp, "search", side_effect=lambda _,__,day: [direct_schedule_row(day,"SU1346")]
            ):
                self.assertEqual(path.resolve(), product_database_path())
                with ASGITestClient(server.app) as client:
                    self.assertIn(client.get("/").status_code, {302, 307, 308})
                    self.assertEqual(200, client.get("/mvp/").status_code)
                    self.assertEqual(401, client.get("/api/v2/auth/me").status_code)
                    self.assertEqual(200, client.post("/api/v2/auth/register", headers=headers,
                                                      json={**credentials, "agreement_accepted": True}).status_code)
                    trip = client.post("/api/v2/trips", headers=headers, json={
                        "origin_id": 1, "destination_id": 2, "departure_date": (date.today() + timedelta(days=3)).isoformat(),
                        "flight_number": "SU1346",
                    }).json()["id"]
                    policy = client.post(f"/api/v2/trips/{trip}/checkout", headers=headers,
                                         json={"product_id": "EVRO-SR"}).json()["policy"]["id"]
                for _ in range(2):
                    with ASGITestClient(server.app) as client:
                        self.assertEqual(200, client.post("/api/v2/auth/login", headers=headers, json=credentials).status_code)
                        rows = client.get("/api/v2/trips").json()["trips"]
                        self.assertEqual([(trip, policy, "EVRO-SR", 1)], [
                            (t["id"], t["policy_id"], t["product_id"], t["checkout_completed"]) for t in rows
                        ])

    def test_pre_checkout_schema_preserves_links_without_declaring_a_purchase(self):
        with tempfile.TemporaryDirectory() as folder:
            old = Path(folder) / "legacy.sqlite3"
            new = Path(folder) / "current.sqlite3"
            with closing(sqlite3.connect(old)) as db:
                db.executescript("""
                    CREATE TABLE users(id TEXT PRIMARY KEY, login TEXT, salt TEXT, password_hash TEXT, created_at TEXT);
                    CREATE TABLE trips(id TEXT PRIMARY KEY, user_id TEXT, origin TEXT, destination TEXT,
                      destination_lat REAL, destination_lon REAL, departure_date TEXT, flight_number TEXT, created_at TEXT);
                    CREATE TABLE product_policies(id TEXT PRIMARY KEY, trip_id TEXT UNIQUE, user_id TEXT,
                      plan_id TEXT, price_rub INTEGER, created_at TEXT);
                    CREATE TABLE product_claims(id TEXT PRIMARY KEY, policy_id TEXT, user_id TEXT, event_type TEXT,
                      delay_hours REAL, status TEXT, amount_rub INTEGER, created_at TEXT);
                    INSERT INTO users VALUES ('u','synthetic','','','2026-01-01');
                    INSERT INTO trips VALUES ('t','u','Москва','Апатиты',67,33,'2026-12-21','SU1346','2026-12-01');
                    INSERT INTO trips VALUES ('draft','u','Москва','Сочи',44,40,'2026-12-21','SU001','2026-12-01');
                    INSERT INTO product_policies VALUES ('p','t','u','basic',390,'2026-12-01');
                    INSERT INTO product_claims VALUES ('c','p','u','delay',4.5,'test',0,'2026-12-01');
                """)
            before = old.read_bytes()
            self.assertTrue(migrate_legacy_database(new, old))
            with patch.object(product_api, "DATABASE", new), patch.dict(os.environ, {"PRODUCT_DATABASE_PATH": str(new)}):
                for _ in range(2):
                    product_api.initialize_database()
                    self.assertFalse(migrate_legacy_database(new, old))
                    self.assertEqual(before, old.read_bytes())
                    trips = product_api.list_trips("u")["trips"]
                    self.assertEqual({("t", "p", 0), ("draft", None, 0)}, {
                        (t["id"], t["policy_id"], t["checkout_completed"]) for t in trips
                    })
                    with product_api.database() as db:
                        rows = db.execute("""
                            SELECT t.id, p.id, c.id, c.delay_minutes FROM trips t
                            JOIN product_policies p ON t.id=p.trip_id AND t.user_id=p.user_id
                            JOIN product_claims c ON p.id=c.policy_id AND p.user_id=c.user_id
                        """).fetchall()
                        self.assertEqual([("t", "p", "c", 270)], list(map(tuple, rows)))
                        self.assertEqual("ok", db.execute("PRAGMA quick_check").fetchone()[0])
