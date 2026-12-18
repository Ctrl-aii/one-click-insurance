"""Offline schedules, including an overnight connection with an airport change."""
from copy import deepcopy
from datetime import date, timedelta
from unittest import TestCase
from unittest.mock import patch

from backend import rasp


def sample(day):
    tomorrow = (day + timedelta(days=1)).isoformat()
    first = {"thread":{"number":"SU 101","transport_type":"plane","carrier":{"title":"Аэрофлот"}},
             "from":{"title":"Шереметьево"}, "to":{"title":"Кольцово"},
             "departure":f"{day}T21:00:00+03:00","arrival":tomorrow+"T01:00:00+05:00"}
    second = {"thread":{"number":"S7 202","transport_type":"plane","carrier":{"title":"S7"}},
              "from":{"title":"Другой аэропорт"}, "to":{"title":"Хибины"},
              "departure":tomorrow+"T02:25:00+05:00","arrival":tomorrow+"T03:20:00+03:00"}
    return {"has_transfers":True, "details":[first,{"is_transfer":True},second]}


class ConnectionTests(TestCase):
    def setUp(self):
        self.day = date.today() + timedelta(days=4)

    def test_mixed_schedule_has_exact_ids_and_offset_aware_layovers(self):
        s = sample(self.day)
        variants = [s,deepcopy(s)]
        another = deepcopy(s)
        # Same numbers, different flight time: two selectable options, not aliases.
        another["details"][2]["departure"] = another["details"][2]["departure"].replace("02:25", "02:35")
        variants.append(another)
        direct = deepcopy(s["details"][0])
        with patch.object(rasp, "_segments", return_value=[direct,*variants]) as mixed:
            directs, routes, available = rasp.search_itineraries({}, {}, self.day)
            mixed.assert_called_once_with({}, {}, self.day, True)
        self.assertTrue(available)
        self.assertEqual(len(directs),1)
        self.assertEqual(len(routes),2)
        self.assertNotEqual(routes[0]["connection_id"],routes[1]["connection_id"])
        self.assertEqual(routes[0]["layovers_minutes"],[85])
        self.assertEqual(routes[0]["arrival"], s["details"][2]["arrival"])

    def test_malformed_nonair_and_overlapping_legs_omitted_as_whole_routes(self):
        for problem in ("nonair","no_offset","overlap","missing","wrong_day","malformed_station"):
            s = sample(self.day)
            if problem == "nonair":
                s["details"].insert(1, {**s["details"][0],"thread":{"number":"T9","transport_type":"train"}})
            elif problem == "no_offset":
                s["details"][2]["arrival"] = "2026-01-01T04:00:00"
            elif problem == "overlap":
                s["details"][2]["departure"] = s["details"][0]["departure"]
            elif problem == "malformed_station":
                s["details"][2]["from"] = "Broken station"
            elif problem == "missing":
                del s["details"][2]["thread"]["number"]
            self.assertEqual(rasp._connections([s], self.day if problem != "wrong_day" else self.day + timedelta(days=1)), [],problem)

    def test_partial_outage_keeps_direct_flights(self):
        direct = sample(self.day)["details"][0]
        with patch.object(rasp, "_segments", side_effect=[OSError(),[direct]]) as source:
            flights, routes, available=rasp.search_itineraries({}, {}, self.day)
        self.assertEqual([x.args[-1] for x in source.call_args_list],[True,False])
        self.assertEqual((flights[0]["number"],routes,available),("SU 101",[],False))

    def test_layover_uses_offsets_and_handles_two_changes(self):
        day = self.day
        segment = sample(day)
        middle = segment["details"][2]
        middle["departure"] = middle["departure"].replace("02:25:00+05:00","03:25:00+06:00")
        third = deepcopy(middle)
        third.update({"from": middle["to"],"to":{"title":"Домодедово"},
                      "departure":middle["arrival"].replace("03:20:00","04:00:00"),
                      "arrival":middle["arrival"].replace("03:20:00","07:00:00")})
        segment["details"].append(third)
        parsed = rasp._connections([segment],day)[0]
        self.assertEqual(parsed["layovers_minutes"],[85,40])

    def test_owner_checkout_and_schedule_revalidation(self):
        from contextlib import ExitStack
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from tests.asgi_client import ASGITestClient
        from tests.widget_context_fixture import TOWNS
        from backend import product_api as api, server
        with TemporaryDirectory() as d, ExitStack() as stack:
            stack.enter_context(patch.object(api, "DATABASE", Path(d)/"product.sqlite3"))
            stack.enter_context(patch.object(server, "DATABASE", Path(d)/"legacy.sqlite3"))
            stack.enter_context(patch.object(api, "resolve_place", side_effect=lambda i:TOWNS[i-1]))
            stack.enter_context(patch.object(rasp, "configured", return_value=True))
            timetable = stack.enter_context(patch.object(rasp, "_segments", return_value=[sample(self.day)]))
            a=stack.enter_context(ASGITestClient(server.app))
            b=stack.enter_context(ASGITestClient(server.app))
            h={"X-Requested-With":"XMLHttpRequest"}
            def post(client, route, **body):
                return client.post("/api/v2"+route, headers=h, json=body)
            for c, name in [(a,"transfer-a"),(b,"transfer-b")]:
                self.assertEqual(post(c, "/auth/register",login=name,password="test-only-secret",agreement_accepted=True).status_code,200)
            params={"origin_id":1,"destination_id":2,"departure_date":self.day.isoformat()}
            r=a.get("/api/v2/flights",params=params).json()
            self.assertEqual(r["flights"],[])
            route,=r["connections"]
            body={**params,"connection_id":route["connection_id"],"schedule_selected":True,"operation_id":"transfer-op-10","passenger_count":2}
            trip=post(a,"/trips",**body).json()
            self.assertEqual(trip["itinerary"]["legs"],route["legs"])
            tid=trip["id"]
            self.assertEqual(post(a,"/trips",**body).json(),trip)
            self.assertEqual(post(a,"/trips",**{**body,"passenger_count":3}).status_code,409)
            timetable.return_value=[]
            self.assertEqual(post(a,"/trips",**{**body,"operation_id":"new-transfer-op"}).status_code,422)
            self.assertEqual(a.get("/api/v2/trips").json()["trips"][0]["itinerary"],trip["itinerary"])
            self.assertEqual(b.get("/api/v2/trips").json()["trips"],[])
            for endpoint,payload in [("policy",{"plan_id":"basic"}),("checkout",{"product_id":"ALFA-SR"})]:
                self.assertEqual(post(a,f"/trips/{tid}/{endpoint}",**payload).status_code,409)
            self.assertEqual(post(b,f"/trips/{tid}/checkout",product_id=None).status_code,404)
            self.assertEqual(post(a,f"/trips/{tid}/checkout",product_id=None).json()["policy"],None)
            self.assertEqual(post(a,f"/trips/{tid}/checkout",product_id=None).status_code,200)
            self.assertEqual(a.get(f"/api/v2/trips/{tid}/ticket.pdf").content[:4],b"%PDF")
            self.assertEqual(b.get(f"/api/v2/trips/{tid}/ticket.pdf").status_code,404)
            self.assertEqual(a.get(f"/api/v2/trips/{tid}/weather").json()["status"],"UNAVAILABLE")
            for question,want in [("Какие пересадки у моего рейса?","S7 202"),
                                  ("Сколько времени между рейсами?", "85 мин"),
                                  ("А что с видимостью у меня в аэропорту прилёта?", "прогноз"),
                                  ("Какая страховка на этом рейсе?","нельзя оформить страховку"),
                                  ("Сколько я получу, если будет 6 часов?", "нельзя оформить страховку"),
                                  ("Могу ли я получить 3750 рублей по Альфе?", "нельзя оформить страховку")]:
                answer=post(a,"/assistant",trip_id=tid,question=question,external_ai_consent=False).json()["answer"]
                self.assertIn(want, answer)
            for q in ["Что покрывает моя страховка при задержке?", "А если 6 часов?"]:
                history = [] if q.startswith("Что") else [{"role":"user","content":"Что покрывает моя страховка при задержке?"}]
                answer=post(a,"/assistant",trip_id=tid,question=q,external_ai_consent=False,history=history).json()["answer"]
                self.assertIn("нельзя оформить страховку",answer)

    def test_existing_direct_operation_replays_after_database_upgrade(self):
        import hashlib
        import json
        from contextlib import ExitStack
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from tests.asgi_client import ASGITestClient
        from tests.widget_context_fixture import TOWNS
        from backend import product_api as api, server
        with TemporaryDirectory() as folder, ExitStack() as stack:
            stack.enter_context(patch.object(api, "DATABASE", Path(folder)/"product.sqlite3"))
            stack.enter_context(patch.object(server, "DATABASE", Path(folder)/"legacy.sqlite3"))
            stack.enter_context(patch.object(api, "resolve_place", side_effect=lambda i: TOWNS[i-1]))
            a = stack.enter_context(ASGITestClient(server.app))
            headers = {"X-Requested-With":"XMLHttpRequest"}
            def post(route, **body):
                return a.post("/api/v2"+route, headers=headers, json=body)
            self.assertEqual(post("/auth/register",login="existing-user",password="test-only-secret",agreement_accepted=True).status_code,200)
            op="old-manual-001"
            fields={"calendar_zone":None, "origin_id":1, "destination_id":2, "departure_date":self.day.isoformat(),
                    "flight_number":"SU123", "schedule_selected":False, "passenger_count":1,"flight_class":"Эконом"}
            original=post("/trips",operation_id=op,**fields).json()
            old_hash=hashlib.sha256(json.dumps(fields,ensure_ascii=False,separators=(",",":")).encode()).hexdigest()
            with api.database() as db:
                current_hash=db.execute("SELECT request_hash FROM trip_operations WHERE operation_id=?",(op,)).fetchone()[0]
                self.assertEqual(current_hash,old_hash)
                db.execute("ALTER TABLE trips DROP COLUMN itinerary_json")  # previous release schema
            api.initialize_database()
            replay=post("/trips",operation_id=op,**fields)
            self.assertEqual(replay.status_code,200)
            self.assertEqual(replay.json(),original)
            self.assertNotIn("itinerary",a.get("/api/v2/trips").json()["trips"][0])
