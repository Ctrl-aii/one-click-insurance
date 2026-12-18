"""Offline regression: no provider calls, real data or charged keys."""
import os
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
from contextlib import ExitStack, closing
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from backend import assistant_render, product_api, server
from backend.ai_budget import TurnBudget
from backend.gigachat_client import GigaChatError
from backend.ticket_pdf import ticket_pdf
from tests.asgi_client import ASGITestClient
from tests.test_travel_assistant_contract import confirmed_plan
from tests.widget_context_fixture import direct_schedule_row


class AuditFixes(unittest.TestCase):
    def setUp(self):
        stack=self.enterContext(ExitStack())
        root=Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.root=root
        stack.enter_context(patch.dict(os.environ, {"PRODUCT_DATABASE_PATH":str(root/"synthetic.sqlite3")}))
        stack.enter_context(patch.object(product_api,"DATABASE",root/"synthetic.sqlite3"))
        stack.enter_context(patch.object(server,"DATABASE",root/"legacy.sqlite3"))
        self.assertEqual(product_api.DATABASE.resolve(), Path(os.environ["PRODUCT_DATABASE_PATH"]).resolve())
        self.c=stack.enter_context(ASGITestClient(server.app))
        stack.enter_context(patch.object(server,"search_official",return_value=[]))
        stack.enter_context(patch.object(server,"model_budget",TurnBudget()))
        stack.enter_context(patch.object(product_api,"model_budget",TurnBudget()))

    def ask(self,question,history=(),consent=False,**extra):
        r=self.c.post("/api/mvp/assistant",json={"question":question,"history":list(history),"external_ai_consent":consent,**extra})
        self.assertEqual(r.status_code,200);return r.json()

    def test_guest_calculator_and_catalog_modes(self):
        for configured in (False,True):
            with self.subTest(configured), patch.object(server,"gigachat_configured",return_value=configured), patch.object(server,"gigachat_explain_with_tools",side_effect=GigaChatError("offline")) as transport, patch.object(assistant_render,"explain_confirmed_answer",side_effect=GigaChatError("offline")) as draft:
                history=[]
                for q, expected in [
                    ("Какие есть страховки?",("Классик","Евроинс")),("А ещё варианты?",("Альфа","Евроинс")),
                    ("Чем они отличаются?",("строго больше","включительно")),("А сколько стоит второй?",("428,66",)),
                    ("А на четыре часа у него сколько?",("пока неизвестна","подтверждение перевозчика"))]:
                    ans=self.ask(q,history,consent=True)
                    self.assertEqual(ans["mode"],"FALLBACK" if configured else "LOCAL")
                    for text in expected:self.assertIn(text,ans["answer"])
                    if q=="А на четыре часа у него сколько?":
                        self.assertEqual("NEED_INFO",ans["claim_result"]["status"])
                        self.assertIsNone(ans["claim_result"]["amount"])
                        self.assertNotIn("50 €",ans["answer"])
                    history += [{"role":"user","content":q},{"role":"assistant","content":ans["answer"]}]
                for q,pid,amount in [
                    ("Сколько выплатят по Альфе при задержке ровно на 4 часа, если остальные условия выполнены?","ALFA-SR",0),
                    ("По Алфе, 4 часа 1 минута. Какая сумма при выполнении остальных условий?","ALFA-SR",1250),
                    ("По Альфе при задержке рейса на 6 часов какая сумма, если все остальные условия выполнены?","ALFA-SR",3750),
                    ("Какая выплата за задержку у Евроинса, если 240 минут и остальные условия соблюдены?","EVRO-SR",50)]:
                    result=self.ask(q,consent=True,product_id="EVRO-SR" if pid=="ALFA-SR" else "ALFA-SR")
                    calc=result["claim_result"]
                    self.assertEqual((calc["product_id"],calc["amount"],calc["hypothetical"]),(pid,amount,True))
                last="Сколько выплатят по Альфе при задержке на 6 часов, если остальные условия выполнены?"
                previous=[{"role":"user","content":last},{"role":"assistant","content":"Альфа: 3 750 ₽ по условиям примера."}]
                r=self.ask("А сколько стоит Евроинс?",previous,consent=True)
                self.assertIsNone(r.get("claim_result")); self.assertIn("428,66",r["answer"])
                self.assertEqual(transport.call_count,10 if configured else 0)
                draft.assert_not_called()

    def test_consent_defaults_off_and_program_facts_reach_model(self):
        def fake(question,tools,**kwargs):
            result=kwargs["claim_result"]
            self.assertEqual((50,"EUR"),(result["amount"],result["currency"]))
            return {"mode":"GIGACHAT","answer":"Учебная карточка Евроинса при соблюдении условий предусматривает 50 € за 240 минут."}
        with patch.object(server,"gigachat_configured",return_value=True), patch.object(server,"gigachat_explain_with_tools",side_effect=fake) as transport:
            self.assertEqual(self.ask("Какие есть страховки?")["mode"],"LOCAL")
            transport.assert_not_called()
            self.assertEqual(self.ask("По Евроинсу сколько выплатят при 4 часах, если все условия выполнены?",consent=True)["mode"],"GIGACHAT")
            transport.assert_called_once()

    def test_account_chat_does_not_send_without_consent(self):
        client=self.c
        headers={"X-Requested-With":"XMLHttpRequest"}
        client.post("/api/v2/auth/register",headers=headers,json={"login":"demo-reg","password":"testing-only-strong","agreement_accepted":True})
        place=lambda i:{"id":i,"name":str(i),"latitude":50.+i,"longitude":49.,"country_code":"RU"}
        with patch.object(product_api,"resolve_place",side_effect=place), \
             patch.object(product_api.rasp,"configured",return_value=True), \
             patch.object(product_api.rasp,"search",side_effect=lambda _,__,day:[direct_schedule_row(day,"SU123")]):
            trip=client.post("/api/v2/trips",headers=headers,json={"origin_id":1,"destination_id":2,"flight_number":"SU123","departure_date":product_api.calendar_today("UTC").isoformat()}).json()
        with patch.object(product_api,"gigachat_configured",return_value=True),patch.object(product_api,"gigachat_explain_with_tools",side_effect=GigaChatError("offline")) as provider:
            common={"trip_id":trip["id"], "question":"Сколько выплатят по Альфе при задержке 6 часов, если остальные условия выполнены?"}
            for consent in (False,True):
                body={**common,"external_ai_consent":True} if consent else common
                r=client.post("/api/v2/assistant",headers=headers,json=body).json()
                self.assertEqual((r["mode"],r["calculation"]["amount"]),("FALLBACK" if consent else "LOCAL",3750))
                self.assertEqual(provider.call_count,int(consent))
            r=client.post("/api/v2/assistant",headers=headers,json={"trip_id":trip["id"],"question":"А сколько стоит Евроинс?","history":[{"role":"user","content":common["question"]}]}).json()
            self.assertIsNone(r["calculation"]);self.assertIn("428,66",r["answer"])

    def test_calendar_at_local_midnight(self):
        class Clock(datetime):
            @classmethod
            def now(cls,tz=None):
                return datetime(2026,1,1,1,tzinfo=timezone.utc).astimezone(tz)
        with patch.object(product_api,"datetime",Clock):
            self.assertEqual(str(product_api.calendar_today("America/Los_Angeles")),"2025-12-31")
            for zone in ("UTC","Asia/Yekaterinburg"):
                self.assertEqual(str(product_api.calendar_today(zone)),"2026-01-01")

    def test_legacy_accounts_have_independent_normal_purchases(self):
        ids=[]
        for label in ("sample-a", "sample-b"):
            client=self.enterContext(ASGITestClient(server.app))
            r=client.post("/api/v2/auth/register",headers={"X-Requested-With":"XMLHttpRequest"},
                    json={"login":label,"password":"password-for-test-only","agreement_accepted":True})
            self.assertEqual(r.status_code,200)
            body={"flight_id":"S7-3007","departure_date":"2026-12-25","plan_id":"basic","consent":True,"booking_id":"booking-normal1"}
            p=client.post("/api/mvp/policies",json=body).json()
            self.assertEqual(p["booking_id"],body["booking_id"])
            self.assertEqual(client.post("/api/mvp/policies",json=body).json()["policy_id"],p["policy_id"])
            ids.append(p["policy_id"])
        self.assertNotEqual(*ids)

    def test_old_schema_prepared_without_reassigning_records(self):
        old=self.root/"old.sqlite3"
        with closing(sqlite3.connect(old)) as db, db:
            db.execute("CREATE TABLE mvp_policies(policy_id TEXT PRIMARY KEY,booking_id TEXT UNIQUE,flight_id TEXT,departure_date TEXT,plan_id TEXT,premium_rub INTEGER,policy_version TEXT,created_at TEXT)")
            db.execute("INSERT INTO mvp_policies VALUES ('fixture','booking','demo','2026-12-01','basic',390,'old','2026-12-01')")
        with patch.object(server,"DATABASE",old):
            server.initialize_database();server.initialize_database()
        with closing(sqlite3.connect(old)) as db, db:
            self.assertEqual(db.execute("SELECT policy_id,owner_key FROM mvp_policies").fetchall(),[("fixture",None)])
            self.assertEqual(db.execute("PRAGMA quick_check").fetchone()[0],"ok")

    def test_rate_budget_recovers(self):
        with patch.dict(os.environ,{"GIGACHAT_MAX_TURNS_PER_HOUR":"2","GIGACHAT_MAX_TURNS_PER_MINUTE":"1"}):
            limiter=TurnBudget()
            self.assertTrue(limiter.admit("sample",0)); self.assertFalse(limiter.admit("sample",1))
            self.assertTrue(limiter.admit("second",2)); self.assertFalse(limiter.admit("sample",62)); self.assertTrue(limiter.admit("sample",3601))

    @unittest.skipUnless(shutil.which("pdftotext"), "Poppler required")
    def test_pdf_text_for_all_three_products(self):
        for pid,price in (("EVRO-SR",428.66),("ALFA-SR",133.30),(None,0)):
            pdf=ticket_pdf(dict(origin="Москва",destination="Апатиты",flight_number="SU1346",carrier="Демонстрационная авиакомпания " * 8,departure_at="2026-12-21T23:40:00+03:00",arrival_at="2026-12-22T02:10:00+03:00",origin_airport="",destination_airport="",departure_date="2026-12-21",passenger_count=3,flight_class="Бизнес",product_id=pid,plan_id=None,price_rub=price,ticket_price_estimate_rub=10000))
            res=subprocess.run(["pdftotext","-","-"],input=pdf,capture_output=True,check=True)
            data=" ".join(res.stdout.decode().split())
            for expected in ("Москва","Апатиты","SU 1346","21.12.2026","22.12.2026","Пассажиров: 3","не действителен для посадки","30 000"):
                self.assertIn(expected,data)
            self.assertIn({"EVRO-SR":"428,66","ALFA-SR":"133,30"}.get(pid,"без страховки"),data)
