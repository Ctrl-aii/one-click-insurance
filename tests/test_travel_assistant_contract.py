"""Public assistant API contracts, ephemeral SQLite, no provider credentials or real network."""
from contextlib import ExitStack
import json
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from backend import assistant_render, gigachat_client as giga, product_api as api, server
from backend.ai_budget import TurnBudget
from backend.assistant_contract import public_trip
from backend.assistant_tools import call_tool
from tests.asgi_client import ASGITestClient
from tests.widget_context_fixture import direct_schedule_row


HEADER = {"X-Requested-With": "XMLHttpRequest"}

def confirmed_plan(_kind, source, *, plan, **_):
    if len(plan["facts"]) == 1:
        return source
    return json.dumps({"heading":2,"layout":"steps","grouping":"separate"})



class TravelAssistantContract(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        directory = Path(stack.enter_context(TemporaryDirectory()))
        stack.enter_context(patch.object(api, "DATABASE", directory / "product.sqlite3"))
        stack.enter_context(patch.object(server, "DATABASE", directory / "legacy.sqlite3"))
        stack.enter_context(patch.object(api, "migrate_legacy_database"))
        for module in (api, server):
            stack.enter_context(patch.object(module, "gigachat_configured", return_value=False))
            stack.enter_context(patch.object(module, "model_budget", TurnBudget()))
            stack.enter_context(patch.object(module, "search_official", return_value=[]))
        stack.enter_context(patch.object(api.rasp, "configured", return_value=False))
        self.clients = [stack.enter_context(ASGITestClient(server.app)) for _ in range(2)]
        self.day = (date.today() + timedelta(days=14)).isoformat()

    def post(self, client, route, **body):
        response = client.post(route, headers=HEADER, json=body)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def own_trip(self, index):
        c = self.clients[index]
        login = f"qa-travel-{index}"
        password = f"correct-travel-test-{index}"
        self.post(c, "/api/v2/auth/register", login=login, password=password, agreement_accepted=True)
        self.post(c, "/api/v2/auth/logout")
        self.post(c, "/api/v2/auth/login", login=login, password=password)
        self.assertEqual(c.get("/api/v2/auth/me").json()["login"], login)
        cities = ("Москва", ("Сочи","Казань")[index])
        places = [{"id": i+1, "name": name, "country_code":"RU","latitude":55.0+i,"longitude":37.0+i} for i, name in enumerate(cities)]
        number = f"SU12{index}"
        with patch.object(api,"resolve_place",side_effect=lambda pid: places[pid-1]), \
             patch.object(api.rasp,"configured",return_value=True), \
             patch.object(api.rasp,"search",side_effect=lambda _,__,day:[direct_schedule_row(day,number,destination_airport=cities[1])]):
            row = self.post(c, "/api/v2/trips", origin_id=1, destination_id=2, departure_date=self.day, flight_number=number)
        self.assertEqual([x["id"] for x in c.get("/api/v2/trips").json()["trips"]], [row["id"]])
        return row

    def test_api_guides_on_four_routes_with_and_without_consent(self):
        c=self.clients[0]; row=self.own_trip(0)
        cases=[
            ("NAV","Где посмотреть мои чаты?", "Переключить чат"),
            ("MOVE","Как добраться из аэропорта в город?", "Транспорт"),
            ("DELAY","Что делать при задержке рейса?", "подтверждение задержки"),
            ("VIS","Почему низкая видимость может повлиять на рейс?", "погодный риск"),
            ("CALC","Объясни, как работает ваш калькулятор", "длительность задержки в минутах"),
            ("RAIL","Какие риски при железнодорожной поездке?", "для ЖД нельзя"),
            ("OTHER","Подбери рецепт пирога", "посторонней"),
        ]
        for route in ("/api/mvp/assistant","/api/assistant","/api/v2/assistant/flight-advice","/api/v2/assistant"):
            for consent in (False,True):
                for ident,question,expected in cases:
                    with self.subTest(id=ident, route=route, consent=consent), patch.object(server, "gigachat_configured", return_value=True), patch.object(api,"gigachat_configured",return_value=True), patch.object(api,"gigachat_explain_with_tools",side_effect=giga.GigaChatError("offline")) as a, patch.object(server,"gigachat_explain_with_tools",side_effect=giga.GigaChatError("offline")) as b, patch.object(assistant_render,"explain_confirmed_answer",side_effect=confirmed_plan) as draft, patch.dict("os.environ", {"GIGACHAT_MAX_TURNS_PER_MINUTE":"100"}):
                        kwargs={"trip_id":row["id"]} if route=="/api/v2/assistant" else {}
                        result=self.post(c,route,question=question,external_ai_consent=consent,**kwargs)
                        self.assertEqual(result["mode"],"FALLBACK" if consent else "LOCAL")
                        self.assertEqual(a.call_count+b.call_count,int(consent))
                        draft.assert_not_called()
                        self.assertIn(expected,result["answer"])
                        self.assertNotIn("133,30",result["answer"])
                        self.assertFalse(result["tool_calls"])

    def test_each_account_sees_its_own_trip_and_own_answer(self):
        for i in range(2):
            row=self.own_trip(i)
            result=self.post(self.clients[i],"/api/v2/assistant",question="Куда я лечу?",trip_id=row["id"])
            self.assertEqual(result["mode"],"LOCAL")
            self.assertIn(row["destination"],result["answer"])

    def test_guest_calculator_price_and_modes(self):
        c=self.clients[0]
        for name,currency,amount in [("Альфа","RUB",0),("Евроинс","EUR",50)]:
            question=f"Сколько составит выплата по страховке {name} при задержке рейса ровно на 4 часа, если все остальные условия выполнены?"
            r=self.post(c,"/api/mvp/assistant",question=question)
            self.assertEqual((r["claim_result"]["amount"],r["claim_result"]["currency"]),(amount,currency))
            self.assertTrue(r["claim_result"]["hypothetical"])
        q="Сколько стоит полис Евроинс?"
        with patch.object(server,"gigachat_configured",return_value=True),patch.object(server,"gigachat_explain_with_tools",side_effect=giga.GigaChatError("Недоступен")) as agent:
            r=self.post(c,"/api/mvp/assistant",question=q,external_ai_consent=True)
            self.assertEqual(r["mode"],"FALLBACK"); self.assertIn("428,66",r["answer"]); self.assertIsNone(r["claim_result"]); agent.assert_called_once()

    def test_provider_projection_and_modes(self):
        c=self.clients[0]; q="Почему страховка полезна для моей поездки?"
        preview={"origin":"Москва","destination":"Небольшой посёлок","flight_number":"SU 123","departure_date":self.day}
        self.assertEqual(public_trip(preview)["destination"],None)
        def model(question,handlers,**kwargs):
            fact=next(f for f in kwargs["facts"] if f["rule_id"]=="SELECTED-TRIP-CONTEXT")
            self.assertNotIn("посёлок",str(fact)); self.assertIn("Москва",fact["text"])
            result=call_tool("get_trip_context",{},handlers)
            self.assertEqual(result["trip"]["flight_number"],"SU 123")
            self.assertIsNone(result["trip"]["destination"])
            return {"answer":"Подтверждённая задержка может привести к финансовым потерям.", "mode":"GIGACHAT"}
        with patch.object(server,"gigachat_configured",return_value=True),patch.object(server,"gigachat_explain_with_tools",side_effect=model):
            self.assertEqual(self.post(c,"/api/mvp/assistant",question=q,trip_context=preview,external_ai_consent=True)["mode"],"GIGACHAT")
        with patch.object(api,"gigachat_configured",return_value=True),patch.object(api,"gigachat_explain_with_tools",return_value={"mode":"FALLBACK","answer":"Проверенного прогноза нет."}):
            self.assertEqual(self.post(c,"/api/v2/assistant/flight-advice",question="Какая погода?",external_ai_consent=True)["mode"],"FALLBACK")

    def test_weather_for_named_city_and_missing_location(self):
        c = self.clients[0]
        with patch.object(server, "airport_weather") as yakutsk, patch.object(api,"resolve_question_city", return_value={"name":"Сочи","latitude":43.6,"longitude":39.7}), patch.object(api,"fetch_json",return_value={
                "daily":{"time":[self.day],"temperature_2m_min":[5],"wind_gusts_10m_max":[18],"snowfall_sum":[0]}}):
            r=self.post(c,"/api/mvp/assistant",question=f"Какая погода в Сочи {self.day}?")
            self.assertEqual((r["mode"],r["source_status"]),("LOCAL","LIVE"))
            self.assertIn("Сочи",r["answer"]); self.assertIn("не подтверждает задержку",r["answer"])
            r=self.post(c,"/api/mvp/assistant",question="Какая погода завтра?")
            self.assertEqual(r["source_status"], "NEED_INFO")
            self.assertIn("город",r["answer"]); yakutsk.assert_not_called()

    def test_catalog_metadata_not_a_travel_or_coverage_answer(self):
        from backend.product_rules import current_product_context_facts as retrieve
        self.assertEqual(retrieve("Как попасть из аэропорта в центр?"),[])
        self.assertFalse(any(f["rule_id"].endswith("-PRICE") for f in retrieve("Что входит в покрытие Альфы?")))
        self.assertTrue(any(f["rule_id"]=="EVRO-SR-PRICE" for f in retrieve("Сколько стоит полис Евроинс?")))

    def test_schedule_without_provider_does_not_show_forecast(self):
        c=self.clients[0]
        with patch.object(api,"resolve_question_city",side_effect=lambda name: {"name":name}):
            r=self.post(c,"/api/v2/assistant/flight-advice",question="Найди рейсы из Москвы в Сочи завтра")
        self.assertEqual(r["mode"],"LOCAL")
        self.assertIn("расписание",r["answer"]); self.assertNotIn("прогноз",r["answer"].lower())

    def test_hypothetical_calculation_does_not_submit_a_claim(self):
        c=self.clients[0]; row=self.own_trip(0)
        self.post(c, "/api/v2/trips/"+row["id"]+"/policy", product_id="EVRO-SR")
        r=self.post(c,"/api/v2/assistant",trip_id=row["id"],question="Сколько выплатит Евроинс при задержке рейса на 4 часа, если остальные условия выполнены?")
        self.assertEqual((r["calculation"]["amount"],r["calculation"]["currency"]),(50,"EUR"))
        with api.database() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM product_claims").fetchone()[0],0)
