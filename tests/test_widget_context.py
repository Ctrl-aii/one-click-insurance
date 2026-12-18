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
            for val in ("Хибины","Прилёт","380 м","13:00","17:00","+03:00",'"demo": true'):
                self.assertIn(val,public)
            for val in (self.trip,self.forecast["snapshot_id"],"widget-demo","local-demo-password"):
                self.assertNotIn(val,str(body))
            # A selected immutable snapshot needs no live lookup or catalog call.
            self.assertNotIn("functions",body)
            self.assertNotIn("function_call",body)
            self.assertNotIn("Карточка_полиса_",public)
            self.assertIn("benefit",public)
            self.assertIn("SU123",public)
            self.assertIn("Демо-сценарий",public)
            self.assertLess(len(public),1600)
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
    def test_selected_weather_incomplete_provider_finish_repeats_once(self):
        q="Что значит эта плашка сверху?"
        safe=("Демо-сценарий: на прилёте в Хибинах с 13:00 до 17:00 UTC+03:00 видимость 380 м. "
              "Прогноз не подтверждает задержку или отмену.")
        responses=[{"choices":[{"finish_reason":reason,"message":{"content":text}}]}
                   for reason,text in (("length",safe+"Также важно, что"),("stop",safe))]
        with patch.object(api,"gigachat_configured",return_value=True),patch.object(api.model_budget,"admit",return_value=True),patch.object(gc,"access_token",return_value="local-fixture"),patch.object(gc,"request_json",side_effect=responses) as transport:
            r=self.ask(q,external_ai_consent=True)
            self.assertEqual(("GIGACHAT",safe,2),(r["mode"],r["answer"],transport.call_count),r)

    def test_issue16_300m_model_candidates_through_http(self):
        # The widget is opened first, then its actual snapshot id is used by chat.
        # The trip and provider replies are fixtures, not a reconstruction of historical model output.
        with api.database() as db:
            db.execute("UPDATE trips SET flight_number=?,departure_at=?,arrival_at=? WHERE id=?",
                       ("SU 1346","2026-12-21T11:50:00+03:00","2026-12-21T14:20:00+03:00",self.trip))
        forecast = {**self.forecast, "source":"Open-Meteo", "demo":False, "status":"LIVE",
                    "airports":[{**self.forecast["airports"][0], "window_start":"2026-12-21T09:50:00+03:00",
                                 "window_end":"2026-12-21T13:50:00+03:00"},
                                {**self.forecast["airports"][1], "metrics":{"visibility":300},
                                 "window_start":"2026-12-21T12:20:00+03:00","window_end":"2026-12-21T16:20:00+03:00",
                                 "risk_factors":[{"key":"visibility","level":"HIGH","text":"низкая видимость 0,3 км"}]}]}
        with patch.object(api,"flight_weather_advice",return_value=forecast):
            shown=self.c.get("/api/v2/trips/"+self.trip+"/weather").json()
        self.base["weather_snapshot_id"]=shown["snapshot_id"]
        q="Почему мне может быть полезна страховка именно на этом рейсе?"
        ok=("Для рейса SU1346 Open-Meteo прогнозирует в Хибинах видимость 300 метров в интервале "
            "12:20–16:20 UTC+03:00. Это не означает, что рейс уже задержан. "
            "Сравните условия карточек: возможная выплата зависит от фактической задержки и условий полиса.")
        cases = [(ok,True),(ok.replace("300 метров","0,3 километра"),True),
                 (ok.replace("300 метров","310 метров"),False),(ok.replace("300 метров","300 км"),False),
                 (ok.replace("видимость 300 метров","расстояние 300 метров"),False),
                 (ok.replace("видимость 300 метров","около 300 м видимости"),True),
                 (ok.replace("в Хибинах","на вылете в аэропорту Хибины"),False),
                 (ok.replace("UTC+03:00","UTC+05:00"),False),
                 (ok+" Уровень LOW.",False),
                 (ok+" На вылете в Шереметьево уровень LOW, окно 09:50–13:50 UTC+03:00. На прилёте в Хибинах уровень HIGH.",True),
                 (ok.replace("16:20","18:20"),False),(ok.replace("Open-Meteo",""),False),
                 (ok.replace("Хибинах","Казани"),False),(ok.replace("SU1346","SU13460"),False),
                 (ok+" Рейс уже задержан.",False),(ok+" Рейс отменён.",False),
                 (ok+" Рейс обязательно задержат.",False),(ok+" Полис компенсирует гостиницу.",False)]
        with patch.object(api,"gigachat_configured",return_value=True),patch.object(api.model_budget,"admit",return_value=True),patch.object(gc,"access_token",return_value="local-fixture"):
            for candidate,accepted in cases:
                with self.subTest(candidate=candidate),patch.object(gc,"request_json",return_value={"choices":[{"message":{"content":candidate}}]}) as transport:
                    result=self.ask(q,external_ai_consent=True)
                    self.assertEqual(("GIGACHAT","provider_prose",1) if accepted else ("FALLBACK","validation",2),
                                     (result["mode"],result["mode_reason"],transport.call_count))
                    if not accepted:
                        self.assertIn("Хибины",result["answer"])
                        self.assertIn("300 м",result["answer"])
                        self.assertIn("SU 1346",result["answer"])
            responses=[{"choices":[{"message":{"content":candidate}}]} for candidate in (ok.replace("16:20","18:20"),ok)]
            with patch.object(gc,"request_json",side_effect=responses):
                result=self.ask(q,external_ai_consent=True)
                self.assertEqual(("GIGACHAT","provider_prose"),(result["mode"],result["mode_reason"]))
            with patch.object(gc,"request_json",side_effect=gc.GigaChatError("offline")):
                result=self.ask(q,external_ai_consent=True)
                self.assertEqual(("FALLBACK","provider_unavailable"),(result["mode"],result["mode_reason"]))
                self.assertIn("300 м",result["answer"])

    def test_weather_recommendation_neutral_disclaimer_and_grounded_repair(self):
        q = "Почему по погоде рекомендуют страховку для моего рейса?"
        good = ("Для рейса SU123, Демо-сценарий: на прилёте в Хибинах с 13:00 до 17:00 UTC+03:00 "
                "видимость 380 метров. Прогноз не подтверждает задержку или отмену. "
                "Сравните условия карточек: возможная выплата зависит от фактической задержки и условий полиса.")
        bad = good.replace("380 метров","310 метров")
        plan = '{"heading":3,"layout":"paragraphs","grouping":"paired"}'
        cases = [
            ([good], "GIGACHAT", "provider_prose"),
            ([good.replace("Прогноз не подтверждает задержку или отмену",
                           "По этим данным нельзя сделать вывод о задержке или отмене рейса")],
             "GIGACHAT", "provider_prose"),
            ([bad, good], "GIGACHAT", "provider_prose"),
            ([bad, '{"heading":99,"layout":"paragraphs","grouping":"paired"}'], "FALLBACK", "validation"),
        ]
        for unsafe in (" При отмене полис выплатит компенсацию.", " В Хибинах видимость 900 метров.",
                       " Для рейса SU 172 условия те же."):
            cases.append(([good + unsafe]*2, "FALLBACK", "validation"))
        with patch.object(api,"gigachat_configured",return_value=True), patch.object(api.model_budget,"admit",return_value=True), patch.object(gc,"access_token",return_value="fixture"):
            for drafts, mode, reason in cases:
                with self.subTest(drafts=drafts), patch.object(gc,"request_json",side_effect=[
                        {"choices":[{"message":{"content":d}}]} for d in drafts]) as transport:
                    result = self.ask(q,external_ai_consent=True)
                    self.assertEqual((mode,reason,len(drafts)), (result["mode"],result["mode_reason"], transport.call_count))
                    if drafts == [bad,good]:
                        self.assertEqual(good,result["answer"])
                        self.assertIn("SELECTED-FLIGHT-WEATHER",{f["rule_id"] for f in result["citations"]})
                        self.assertLessEqual(len(drafts),2)
                        self.assertNotIn(self.forecast["snapshot_id"], str(transport.call_args))
                        self.assertNotIn(self.trip, str(transport.call_args))

    def test_weather_plan_echo_is_not_provider_authorship(self):
        def answer(url, data, headers):
            msg = json.loads(data)["messages"][-1]["content"]
            draft = "Не знаю."
            if "Данные для компоновки: " in msg:
                plan = json.loads(msg.split("Данные для компоновки: ", 1)[1])
                draft = " ".join(f["text"].rstrip(".") for f in plan["facts"])
            return {"choices":[{"message":{"content":draft}}]}
        with patch.object(gc,"access_token",return_value="fixture"), patch.object(api,"gigachat_configured",return_value=True), patch.object(api.model_budget,"admit",return_value=True), patch.object(gc,"request_json",side_effect=answer) as transport:
            result = self.ask("Почему по погоде рекомендуют страховку для моего рейса?",external_ai_consent=True)
            self.assertEqual((result["mode"],result["mode_reason"],transport.call_count),("FALLBACK","validation",2))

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
