"""Ordinary user requests, genuine ASGI routes and local fixtures, no real provider calls."""
from contextlib import ExitStack
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from backend import gigachat_client as gc, product_api as api, server
from tests.asgi_client import ASGITestClient
from tests.widget_context_fixture import setup_sources, future_day


class WidgetContext(unittest.TestCase):
    def setUp(self):
        s=ExitStack(); self.addCleanup(s.close)
        d=Path(s.enter_context(TemporaryDirectory()))
        for owner,name in [(api,"product"),(server,"legacy")]:
            s.enter_context(patch.object(owner,"DATABASE",d/(name+".sqlite3")))
        setup_sources(s,api,server)
        self.c=s.enter_context(ASGITestClient(server.app))
        self.post("/auth/register",login="widget-demo",password="local-demo-password",agreement_accepted=True)
        self.trip=self.post("/trips",origin_id=1,destination_id=2,flight_number="SU123",departure_date=future_day(),schedule_selected=True)["id"]
        self.forecast=self.c.get("/api/v2/trips/"+self.trip+"/weather").json()
        self.assertEqual("HIGH",self.forecast["risk_level"])
        self.base={"trip_id":self.trip,"weather_snapshot_id":self.forecast["snapshot_id"],"weather_visible":True}
    def post(self,path,**data):
        r=self.c.post("/api/v2"+path,headers={"X-Requested-With":"XMLHttpRequest"},json=data)
        self.assertEqual(r.status_code,200,r.text)
        return r.json()
    def ask(self,q,**kw):
        return self.post("/assistant",**{**self.base,"question":q,**kw})
    def evidence(self,result):
        for txt in ("Хибины","380 м","13:00","17:00","UTC+03:00","Демо","не подтверждает задержку"):
            self.assertIn(txt,result["answer"])
    def test_badge_followup_and_general_contrast(self):
        for q in ("Чё тут за риск?", "Из-за чего здесь высокий уровень?", "Что значит эта плашка сверху?",
                  "Что с погодой в аэропорту прилёта?", "Почему мне это полезно?"):
            with self.subTest(q=q):
                result=self.ask(q)
                self.evidence(result)
                if "полезно" not in q:
                    self.assertNotIn("страхов",result["answer"].casefold());self.assertNotIn("выплат",result["answer"].casefold())
        self.evidence(self.ask("А почему?",history=[{"role":"user","content":"Что значит эта плашка сверху?"}]))
        for q in ("Почему вообще полезна страховка?", "Почему туман может повлиять на рейс?", "Сколько стоит Евроинс?"):
            with self.subTest(q=q):
                r=self.ask(q)
                self.assertNotIn("Хибины",r["answer"]); self.assertNotIn("SELECTED-FLIGHT-WEATHER",str(r["citations"]))
    def test_unavailable_pending_expired_and_two_widget_versions(self):
        low=self.c.get(f"/api/v2/trips/{self.trip}/weather?scenario=low").json()
        r=self.ask("Чё тут за риск?",weather_snapshot_id=low["snapshot_id"])
        self.assertIn("LOW",r["answer"]);self.assertNotIn("380 м",r["answer"]);self.evidence(self.ask("Почему мне это полезно?"))
        q="Что значит эта плашка сверху?"
        with patch.object(api,'flight_weather_advice',side_effect=AssertionError("snapshot was replaced")):
            for visible in (False,True):
                r=self.ask(q,weather_visible=visible,weather_snapshot_id=None);self.assertNotIn("380 м",r["answer"])
            with patch.object(api.time,"monotonic",return_value=10**12):
                self.assertIn("Обновите",self.ask(q)["answer"])
    def test_model_outbound_and_unavailable(self):
        q="Почему страховка полезна для моей поездки?"
        with patch.object(api,"gigachat_configured",return_value=True), patch.object(api.model_budget,"admit",return_value=True), patch.object(gc,"access_token",return_value="local-fixture"), patch.object(gc,"request_json",side_effect=gc.GigaChatError("offline")) as transport:
            r=self.ask(q,external_ai_consent=True)
            self.evidence(r); self.assertEqual((r["mode"],r["mode_reason"]),("FALLBACK","provider_unavailable"))
            body=json.loads(transport.call_args.args[1]); public=body["messages"][1]["content"]
            for val in ("Хибины","Прилёт","380 м","13:00","17:00","UTC+03:00","Демо-сценарий"):
                self.assertIn(val,public)
            for val in (self.trip,self.forecast["snapshot_id"],"widget-demo","local-demo-password"):
                self.assertNotIn(val,str(body))
            self.assertEqual({tool["name"] for tool in body["functions"]},
                             {"search_project_knowledge","get_weather_forecast","get_trip_context"})
        with patch.object(api,"gigachat_configured",return_value=True),patch.object(api.model_budget,"admit",return_value=False):
            self.assertEqual(self.ask(q,external_ai_consent=True)["mode_reason"],"budget_limit")
    def test_validator_checks_units_window_and_successful_stub_transport(self):
        text=("Демо-сценарий. Прилёт, Хибины: видимость 380 м в интервале 13:00–17:00 UTC+03:00. "
              "Это HIGH. Прогноз не подтверждает задержку или отмену.")
        with patch.object(api,"gigachat_configured",return_value=True),patch.object(api.model_budget,"admit",return_value=True),patch.object(gc,"access_token",return_value="local-fixture"):
            for content,mode in [(text,"GIGACHAT"), (text.replace("380 м","380 км"),"FALLBACK"), (text.replace("17:00","19:00"),"FALLBACK")]:
                with self.subTest(content=content),patch.object(gc,"request_json",return_value={"choices":[{"message":{"role":"assistant","content":content}}]}):
                    result=self.ask("Что значит эта плашка сверху?",external_ai_consent=True)
                    self.assertEqual(mode,result["mode"]);self.evidence(result)
    def test_guest_preview_and_selection_state(self):
        c=self.c
        r=c.post("/api/mvp/assistant",headers={"X-Requested-With":"XMLHttpRequest"},json={
            "question":"Что с погодой в аэропорту прилёта?",
            "trip_context":{"origin":"Москва","destination":"Апатиты","flight_number":"SU123","departure_date":future_day()}})
        self.assertEqual(200,r.status_code);self.assertEqual("no_displayed_weather",r.json()["mode_reason"])
        self.assertNotIn("380",r.json()["answer"])
        q="Какая у меня страховка?"
        self.assertIn("не выбрана",self.ask(q)["answer"])
        self.assertIn("ещё не оформили",self.ask(q,product_id="EVRO-SR")["answer"])
        self.post("/trips/"+self.trip+"/checkout",product_id=None)
        self.assertIn("без страховки",self.ask(q)["answer"])
    def test_explicit_other_product_and_checkout_are_read_only_for_chat(self):
        self.post("/trips/"+self.trip+"/checkout",product_id="ALFA-SR")
        for mins, product, expected, currency in [(240,"Альфа",0,"RUB"),(241,"Альфа",1250,"RUB"),(360,"Альфа",3750,"RUB"),(1440,"Альфа",15000,"RUB"),(240,"Евроинс",50,"EUR")]:
            q=f"Сколько составит выплата по страховке {product} при задержке рейса на {mins} минут, если все остальные условия выполнены?"
            c=self.ask(q)["calculation"]
            self.assertEqual((c["amount"],c["currency"]),(expected,currency));self.assertTrue(c["hypothetical"])
        with api.database() as db: self.assertEqual(0,db.execute("select count(*) from product_claims").fetchone()[0])
