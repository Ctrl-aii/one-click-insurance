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

    def test_direct_provider_defends_against_mixed_or_malformed_rows(self):
        connecting = sample(self.day)
        direct = deepcopy(connecting["details"][0])
        variants = [
            connecting,
            {**direct, "has_transfers": False, "details": connecting["details"]},
            {**direct, "segments": connecting["details"]},
            {**direct, "legs": connecting["details"]},
            {**direct, "transfers": ["Тестовая пересадка"]},
            {**direct, "thread": {**direct["thread"], "transport_type": "train"}},
            {**direct, "from": {"title": "Павелецкий", "station_type": "train_station"}},
            {**direct, "arrival": ""},
            {**direct, "departure": self.day.isoformat()+"T23:00:00"},
        ]
        direct["stops"] = "техническая остановка без смены рейса"
        variants.append({**direct, "thread": {**direct["thread"], "number": "SU 101 / S7 202"}})
        for rows, count in (([direct,*variants],1),(variants,0),([],0)):
            with self.subTest(count=count), patch.object(rasp, "_segments", return_value=rows) as schedule:
                self.assertEqual(len(rasp.search({}, {}, self.day)),count)
                schedule.assert_called_once_with({}, {}, self.day)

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

    def test_partial_outage_is_not_empty_and_has_no_transfer_query(self):
        with patch.object(rasp, "_segments", side_effect=OSError()) as source, self.assertRaises(OSError):
            rasp.search({}, {}, self.day)
        source.assert_called_once_with({}, {}, self.day)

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

    def test_new_mutations_are_direct_only_and_legacy_history_is_readable(self):
        import hashlib
        import json
        import socket
        from contextlib import ExitStack
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from tests.asgi_client import ASGITestClient
        from tests.widget_context_fixture import TOWNS
        from backend import product_api as api, server
        with TemporaryDirectory() as d, ExitStack() as stack:
            stack.enter_context(patch.object(api, "DATABASE", Path(d)/"product.sqlite3"))
            stack.enter_context(patch.object(server, "DATABASE", Path(d)/"legacy.sqlite3"))
            stack.enter_context(patch.object(api, "migrate_legacy_database"))
            stack.enter_context(patch.object(socket.socket, "connect", side_effect=AssertionError("network disabled")))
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
            self.assertEqual((r["status"],r["outcome"],r["flights"],r["connections"]),("LIVE","EMPTY",[],[]))
            route,=rasp._connections([sample(self.day)],self.day)
            body={**params,"connection_id":route["connection_id"],"schedule_selected":True,"operation_id":"transfer-op-10","passenger_count":2}
            for payload, code in ((body,409), ({**body,"connection_id":None,"flight_number":"SU101"},422),
                                  ({**params,"flight_number":"SU101"},422),
                                  ({**params,"flight_number":"SU101","itinerary":route},409)):
                self.assertEqual(post(a,"/trips",**payload).status_code,code)
            self.assertEqual(a.get("/api/v2/trips").json()["trips"],[])
            direct = sample(self.day)["details"][0]
            timetable.return_value=[direct, sample(self.day)]
            data=a.get("/api/v2/flights",params=params).json()
            self.assertEqual((data["status"],data["outcome"],data["connections"]),("LIVE","DIRECT_FLIGHTS",[]))
            flight,=data["flights"]
            payload={**params,"flight_number":"SU101","schedule_selected":True,"direct_id":flight["direct_id"]}
            self.assertEqual(post(a,"/trips",**{**payload,"direct_id":"f"*64}).status_code,409)
            direct_trip=post(a,"/trips",**payload).json()
            self.assertEqual((direct_trip["flight_source"],direct_trip["flight_number"]),("YANDEX_RASP","SU101"))
            self.assertNotIn("itinerary",direct_trip)
            self.assertEqual(post(a,"/trips/"+direct_trip["id"]+"/checkout",product_id=None).status_code,200)
            self.assertEqual(a.get("/api/v2/trips/"+direct_trip["id"]+"/ticket.pdf").content[:4],b"%PDF")
            timetable.return_value=[{**direct,"has_transfers":False,"details":sample(self.day)["details"]}]
            self.assertEqual(post(a,"/trips",**payload).status_code,409)
            timetable.side_effect=OSError("test outage")
            outage=a.get("/api/v2/flights",params=params)
            self.assertEqual((outage.status_code, outage.json()["status"], outage.json()["flights"], outage.json()["connections"]),(503,"UNAVAILABLE",[],[]))
            # Seed rows from the old version without using the disabled create path.
            with api.database() as db:
                owner=db.execute("SELECT id FROM users WHERE login='transfer-a'").fetchone()[0]
                for tid,done in (("a"*32,1),("b"*32,0)):
                    db.execute("""INSERT INTO trips
                        (id,user_id,origin,destination,destination_lat,destination_lon,departure_date,flight_number,created_at,
                        flight_source,checkout_completed,itinerary_json)
                        VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (tid,owner,"Москва","Апатиты",67.56,33.4,str(self.day),"SU 101 + S7 202",str(self.day),
                         "YANDEX_RASP_CONNECTION",done,json.dumps(route,ensure_ascii=False)))
                db.execute("INSERT INTO trip_operations VALUES (?,?,?,?)",(owner,"transfer-op-10","old-hash","b"*32))
            self.assertEqual(post(a,"/trips",**body).status_code,409)
            self.assertEqual(post(a,"/trips",**{**params,"operation_id":"transfer-op-10","flight_number":"SU101"}).status_code,409)
            for endpoint,payload in [("policy",{"plan_id":"basic"}),("checkout",{"product_id":"ALFA-SR"}),
                                     ("checkout",{"product_id":None}),("complete",{})]:
                self.assertEqual(post(a,"/trips/"+"b"*32+"/"+endpoint,**payload).status_code,409)
            self.assertEqual(post(b,"/trips/"+"a"*32+"/checkout",product_id=None).status_code,404)
            self.assertEqual(post(a,"/trips/"+"a"*32+"/checkout",product_id=None).status_code,200)
            self.assertEqual(post(a,"/trips/"+"a"*32+"/complete").status_code,200)
            rows={trip["id"]:trip for trip in a.get("/api/v2/trips").json()["trips"]}
            self.assertTrue(rows["a"*32]["checkout_completed"])
            self.assertFalse(rows["b"*32]["checkout_completed"])
            self.assertEqual(rows["a"*32]["itinerary"],route)
            self.assertEqual(rows["b"*32]["itinerary"],route)
            self.assertEqual(b.get("/api/v2/trips").json()["trips"],[])
            self.assertEqual(a.get("/api/v2/trips/"+"a"*32+"/ticket.pdf").content[:4],b"%PDF")
            self.assertEqual(a.get("/api/v2/trips/"+"b"*32+"/ticket.pdf").status_code,404)
            self.assertEqual(b.get("/api/v2/trips/"+"a"*32+"/ticket.pdf").status_code,404)
            self.assertEqual(a.get("/api/v2/trips/"+"a"*32+"/weather").json()["status"],"UNAVAILABLE")
            for question,want in [("Какие пересадки у моего рейса?","S7 202"),
                                  ("Сколько времени между рейсами?", "85 мин"),
                                  ("А что с видимостью у меня в аэропорту прилёта?", "прогноз"),
                                  ("Есть ли единый прогноз погоды на весь маршрут с пересадкой?", "Комплексный прогноз"),
                                  ("Есть ли погодный риск сразу для всего моего стыковочного маршрута?", "Комплексный прогноз"),
                                  ("Какая страховка на этом рейсе?","нельзя оформить страховку"),
                                  ("Сколько я получу, если будет 6 часов?", "нельзя оформить страховку"),
                                  ("Могу ли я получить 3750 рублей по Альфе?", "нельзя оформить страховку")]:
                answer=post(a,"/assistant",trip_id="a"*32,question=question,external_ai_consent=False).json()["answer"]
                self.assertIn(want, answer)
            for q in ["Что покрывает моя страховка при задержке?", "А если 6 часов?"]:
                history = [] if q.startswith("Что") else [{"role":"user","content":"Что покрывает моя страховка при задержке?"}]
                answer=post(a,"/assistant",trip_id="a"*32,question=q,external_ai_consent=False,history=history).json()["answer"]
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
            old_hash=hashlib.sha256(json.dumps(fields,ensure_ascii=False,separators=(",",":")).encode()).hexdigest()
            tid="c"*32
            with api.database() as db:
                owner=db.execute("SELECT id FROM users WHERE login='existing-user'").fetchone()[0]
                db.execute("""INSERT INTO trips
                    (id,user_id,origin,destination,destination_lat,destination_lon,departure_date,flight_number,created_at,flight_source)
                    VALUES (?,?,?,?,?,?,?,?,?,?)""",
                    (tid,owner,"Москва","Апатиты",67.56,33.4,str(self.day),"SU123",str(self.day),"MANUAL"))
                db.execute("INSERT INTO trip_operations VALUES (?,?,?,?)",(owner,op,old_hash,tid))
                db.execute("ALTER TABLE trips DROP COLUMN itinerary_json")  # previous release schema
            api.initialize_database()
            with patch.object(rasp,"configured",side_effect=AssertionError("historical replay called schedule")):
                replay=post("/trips",operation_id=op,**fields)
            self.assertEqual(replay.status_code,200)
            self.assertEqual((replay.json()["id"],replay.json()["flight_source"]),(tid,"MANUAL"))
            self.assertNotIn("itinerary",a.get("/api/v2/trips").json()["trips"][0])
