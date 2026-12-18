"""Public HTTP regression for recorded GigaChat formatting and the narrowed first prompts."""
from contextlib import ExitStack
from datetime import datetime
import io
import json
from pathlib import Path
import socket
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from backend import flight_weather as fw, gigachat_client as gc, product_api as api, server
from tests.asgi_client import ASGITestClient
from tests.widget_context_fixture import future_day, setup_sources


EURO = "Евроинс Туристическое Страхование"
ALFA = "АльфаТревел Классик C"
CANCEL_Q = "Если рейс вообще отменён, учебная страховка Евроинс тоже покрывает это?"
CANCEL = "Учебная карточка Евроинс не подтверждает покрытие отмены рейса."
PRICE_Q = "Какой у неё ценник в демо?"
PRICE_CAPTURED = (
    "Карточка: Евроинс Туристическое Страхование  \n"
    "Цена по каталогу: 428,66 ₽ (учебный пример, не актуальный тариф)  \n"
    "Покрытие отмены: Учебная карточка не подтверждает наличие такого покрытия."
)
PRICE = f"По учебному каталогу {EURO} стоит 428,66 ₽; это не действующий тариф."
CATALOG_Q = "Назови обе доступные учебные карточки страхования."
CATALOG = f"В каталоге два учебных варианта: сначала {ALFA}, затем {EURO}."
SECOND_Q = "Что за вторая карточка?"
SECOND = f"Под номером два в учебном каталоге идёт «{EURO}»."
MISSING_Q = "А какая выплата?"
MISSING = "Для расчёта по Евроинсу уточните, сколько минут длилась задержка вылета."
WX_Q = "Что показывает погодный прогноз для выбранного рейса и чего он не подтверждает?"
HEADERS = {"X-Requested-With": "XMLHttpRequest"}


class SemanticPriceHTTP(TestCase):
    def setUp(self):
        stack=ExitStack()
        self.addCleanup(stack.close)
        temp=Path(stack.enter_context(TemporaryDirectory()))
        stack.enter_context(patch.object(api,"DATABASE",temp/"product.sqlite3"))
        stack.enter_context(patch.object(server,"DATABASE",temp/"legacy.sqlite3"))
        stack.enter_context(patch.object(socket.socket,"connect",side_effect=AssertionError("network disabled")))
        stack.enter_context(patch.object(socket,"getaddrinfo",side_effect=AssertionError("DNS disabled")))
        stack.enter_context(patch.object(api,"migrate_legacy_database"))
        setup_sources(stack,api,server)
        for obj in (api,server):
            stack.enter_context(patch.object(obj,"gigachat_configured",return_value=True))
            stack.enter_context(patch.object(obj,"search_official",return_value=[]))
        stack.enter_context(patch.object(api.model_budget,"admit",return_value=True))
        stack.enter_context(patch.object(gc,"access_token",return_value="fixture"))
        stack.enter_context(patch.object(gc,"setting",side_effect=lambda name, default="":default))
        stack.enter_context(patch.object(gc,"ssl_context",return_value=None))
        self.guest=stack.enter_context(ASGITestClient(server.app))
        self.owner=stack.enter_context(ASGITestClient(server.app))
        self.post(self.owner,"/api/v2/auth/register",{
            "login":"local-price-check","password":"fixture-training-only-4321","agreement_accepted":True})
        self.preview={"origin_id":1,"destination_id":2,"departure_date":future_day()}
        self.trip=self.post(self.owner,"/api/v2/trips",dict(self.preview,flight_number="SU123",schedule_selected=True))["id"]

    def post(self, client, endpoint, payload):
        r=client.post(endpoint,headers=HEADERS,json=payload)
        self.assertEqual(200,r.status_code,r.text)
        return r.json()

    def ask(self,where,q,drafts,h=(),consent=True,snapshot=None):
        body={"question":q,"history":list(h),"external_ai_consent":consent}
        if where=="preview":
            path="/api/v2/assistant/flight-advice"
            body.update(self.preview)
        elif where=="saved":
            path="/api/v2/assistant"
            body.update(trip_id=self.trip,product_id="ALFA-SR")
        else:
            path="/api/mvp/assistant"
        if snapshot:
            body.update(weather_visible=True,weather_snapshot_id=snapshot)
        wire=[]
        def provide(req,**opts):
            self.assertTrue(consent)
            self.assertEqual(gc.CHAT_URL,req.full_url)
            i=len(wire)
            wire.append(json.loads(req.data))
            return io.BytesIO(json.dumps({"choices":[{"finish_reason":"stop",
                "message":{"role":"assistant","content":drafts[min(i,len(drafts)-1)]}}]}).encode())
        with patch.object(gc,"urlopen",side_effect=provide):
            result=self.post(self.owner if where=="saved" else self.guest,path,body)
        return result,wire

    @staticmethod
    def turns(question,answer):
        return [{"role":"user","content":question},{"role":"assistant","content":answer}]

    def test_exact_recorded_price_is_published_on_first_attempt(self):
        for where in ("guest","preview","saved"):
            with self.subTest(where=where):
                previous=self.turns(CANCEL_Q,CANCEL)
                r,wire=self.ask(where,PRICE_Q,[PRICE_CAPTURED],previous)
                self.assertEqual("GIGACHAT",r["mode"])
                self.assertEqual(PRICE_CAPTURED,r["answer"])
                self.assertEqual(1,len(wire))
                fact=json.loads(wire[0]["messages"][-1]["content"].splitlines()[-1])
                self.assertEqual(("catalogue_price",EURO,"428,66 ₽"),(fact["task"],fact["card"],fact["catalogue_price"]))
                self.assertFalse(wire[0].get("functions"))
                self.assertFalse(r.get("calculation"))

    def test_line_breaks_do_not_validate_wrong_price_or_unverified_coverage(self):
        suffixes=[
            "Демо-цена: 133,30 ₽.",
            "Демо-цена: 428,66 €.",
            "Демо-цена: 428,66 USD.",
            "Демо-цена: 428,66 ₽, либо 5 USD.",
            "Демо-цена: 428,66 ₽. Реальная цена неизвестна, но актуальная цена подтверждена.",
            "Демо-цена: 428,66 ₽ не отражает условия, при этом это реальная цена.",
            "Демо-цена: 428,66 ₽. Это действующий тариф.",
            "Демо-цена: 428,66 ₽. Полис покрывает отмену рейса.",
            "Демо-цена: 428,66 ₽. Отмена рейса прямо исключена из договора.",
            "Демо-цена: 428,66 ₽. Выплата вам уже назначена: 50 €.",
        ]
        for where in ("guest","preview","saved"):
            for tail in suffixes:
                with self.subTest(where=where,tail=tail):
                    r,wire=self.ask(where,PRICE_Q,[EURO+"\n"+tail,PRICE],self.turns(CANCEL_Q,CANCEL))
                    self.assertEqual(2,len(wire))
                    self.assertEqual(PRICE,r["answer"])

    def test_money_roles_bind_to_the_value_and_currency_on_all_entrypoints(self):
        alpha="Сколько стоит учебная карточка Альфы?"
        both="Сколько стоят обе учебные карточки страхования?"
        a_price=f"{ALFA} — 133,30 ₽ в учебном каталоге."
        b_price=f"{ALFA}: цена в демо — 133,30 ₽; {EURO}: цена в демо — 428,66 ₽."
        cases=(
            (PRICE_Q,f"{EURO}\nУчебная цена — 50 €, общий лимит — 428,66 ₽.",
             f"{EURO}\nУчебная цена — 428,66 ₽, общий лимит — 50 €.",PRICE),
            (PRICE_Q,f"{EURO}: общий лимит — 428,66 ₽, а цена в демо — 50 €.",
             f"{EURO}: общий лимит — 50 €, а цена в демо — 428,66 ₽.",PRICE),
            (PRICE_Q,f"{EURO}: 50 € — учебная цена; 428,66 ₽ — общий лимит.",
             f"{EURO}: 428,66 ₽ — учебная цена; 50 € — общий лимит.",PRICE),
            (PRICE_Q,f"{EURO}: учебная цена 428,66 ₽. Лимит 50 €; цена со скидкой 50 €.",
             f"{EURO}\nДемо-цена — 428,66 ₽. Общий лимит — 50 €.",PRICE),
            (alpha,f"{ALFA}: цена в демо — 15 000 ₽, общий предел — 133,30 ₽.",
             f"{ALFA}: цена в демо — 133,30 ₽, общий предел — 15 000 ₽.",a_price),
            (alpha,f"{ALFA}: цена в демо — 1 250 ₽, ставка — 133,30 ₽ за каждый полный час.",
             f"{ALFA}: цена в демо — 133,30 ₽. Ставка — 1 250 ₽ за каждый полный час.",a_price),
            (both,f"{ALFA}\nЦена в демо: 133,30 ₽.\n{EURO}\nДемо-цена — 50 €, общий лимит — 428,66 ₽.",
             f"{ALFA}\nЦена в демо: 133,30 ₽.\n{EURO}\nДемо-цена — 428,66 ₽, общий лимит — 50 €.",b_price),
        )
        for where in ("guest","preview","saved"):
            for q,bad,good,repair in cases:
                with self.subTest(where=where,q=q,bad=bad):
                    h=self.turns(CANCEL_Q,CANCEL) if q==PRICE_Q else []
                    a,w=self.ask(where,q,[bad,repair],h)
                    self.assertEqual((repair,2),(a["answer"],len(w)))
                    a,w=self.ask(where,q,[good],h)
                    self.assertEqual((good,"GIGACHAT",1),(a["answer"],a["mode"],len(w)))

    def test_verified_price_does_not_authorize_unconfirmed_card_coverage(self):
        for where in ("guest","preview","saved"):
            for appendix,valid in (
                ("Карточка покрывает расходы на медицинскую помощь.",False),
                ("Карточка также возмещает расходы из-за сорванной пересадки.",False),
                ("Учебная карточка покроет расходы, если пропустить пересадку.",False),
                ("Страховщик возместит по ней медицинские расходы.",False),
                ("Расходы на питание покрыты по этой карточке.",False),
                ("Гостиница включена в покрытие этой карточки.",False),
                ("Страховка покрывает расходы на питание и проживание.",False),
                ("Евроинс исключает возмещение расходов на медицинскую помощь.",False),
                ("Карточка не подтверждает возмещение медицинских расходов. Она также оплачивает лечение.",False),
                ("Карточка не подтверждает покрытие медицинской помощи.",True),
                ("В этой карточке покрытие расходов при пропущенной пересадке не подтверждено. Варианты дальнейшего перелёта уточните у перевозчика.",True),
                ("Возмещение питания и проживания этой карточкой не подтверждено. О помощи при ожидании спросите у авиакомпании.",True),
            ):
                with self.subTest(where=where,appendix=appendix):
                    draft=f"{EURO} — учебная цена 428,66 ₽. {appendix}"
                    r,wire=self.ask(where,PRICE_Q,[draft,PRICE],self.turns(CANCEL_Q,CANCEL))
                    self.assertEqual((draft if valid else PRICE,1 if valid else 2),(r["answer"],len(wire)))

    def test_catalogue_amounts_preserve_kopecks_and_compound_roles(self):
        both = "Сравни цены обеих учебных страховок."
        alpha = "Сколько стоит Альфа в демо?"
        a_price = f"{ALFA} — 133,30 ₽ в учебном каталоге."
        b_price = f"{ALFA}: цена в демо — 133,30 ₽; {EURO}: цена в демо — 428,66 ₽."
        a_details = f"{ALFA}\nДемо-цена — 133,30 ₽, ставка выплаты — 1 250 ₽ в час, лимит выплаты — 15 000 ₽."
        b_details = (f"**{ALFA}**\nУчебная цена — 133,30 ₽.\nМаксимум выплаты — 15 000 ₽."
                     f"\n\n**{EURO}**\nУчебная цена — 428,66 ₽.\nОбщий лимит — 50 €.")
        exact = f"{EURO}\n428 рублей 66 копеек — учебная цена."
        cases = [
            (PRICE_Q, exact, None),
            (PRICE_Q, f"{EURO}: учебная цена — 428 руб. 66 коп.", None),
            (PRICE_Q, f"{EURO}: учебная цена — 428 руб. 65 коп.", PRICE),
            (PRICE_Q, f"{EURO}: **428,66 ₽** — демо-цена, **50 €** — общий лимит.", None),
            (PRICE_Q, f"{EURO}: **50 €** — демо-цена, **428,66 ₽** — общий лимит.", PRICE),
            (alpha, f"{ALFA}: учебная цена 133 рубля 30 копеек.", None),
            (PRICE_Q, f"{EURO}\nУчебная цена — 428 рублей 66 копеек. Общий лимит — 50 €.", None),
            (PRICE_Q, exact.replace("66 копеек", "65 копеек"), PRICE),
            (PRICE_Q, exact.replace("66 копеек", "166 копеек"), PRICE),
            (alpha, a_details, None),
            (alpha, a_details.replace("15 000 ₽", "15 000,01 ₽"), a_price),
            (alpha, a_details.replace("15 000 ₽", "15 000 рублей 1 копейка"), a_price),
            (alpha, a_details.replace("1 250 ₽ в час", "15 000 ₽ в час").replace("лимит выплаты — 15 000 ₽", "лимит выплаты — 1 250 ₽"), a_price),
            (both, b_details, None),
            (both, b_details.replace("Максимум выплаты — 15 000 ₽", "Максимум выплаты — 1 250 ₽"), b_price),
        ]
        for where in ("guest", "preview", "saved"):
            for q, draft, repair in cases:
                with self.subTest(where=where, q=q, draft=draft):
                    h = self.turns(CANCEL_Q, CANCEL) if q == PRICE_Q else []
                    answer, wire = self.ask(where, q, [draft] if repair is None else [draft, repair], h)
                    self.assertEqual((repair or draft, 2 if repair else 1), (answer["answer"], len(wire)))

    def test_coverage_uncertainty_does_not_authorize_another_claim(self):
        cases = [
            ("Полис не подтверждает покрытие питания и оплачивает проживание.", False),
            ("Покрытие расходов на питание не подтверждено; проживание включено в полис.", False),
            ("Питание не подтверждено, а проживание оплачивается.", False),
            ("Карточка прямо исключает покрытие потери багажа.", False),
            ("Питание не подтверждено и проживание оплачивается по справке перевозчика.", False),
            ("Покрытие потери багажа этой карточкой не подтверждено.", True),
            ("Полис не подтверждает покрытие питания и исключает расходы на проживание.", False),
            ("Карточка не подтверждает покрытие медицинской помощи и возмещает расходы на проживание.", False),
            ("Полис не подтверждает покрытие питания и проживания.", True),
            ("Полис не подтверждает покрытие питания и не подтверждает покрытие проживания.", True),
            ("Полис не подтверждает, что покрывает питание и оплачивает проживание.", True),
            ("Полис не подтверждает покрытие питания и оплату проживания.", True),
            ("Полис не подтверждает покрытие питания, при этом оплачивает проживание.", False),
            ("Покрытие расходов на питание не подтверждено; проживание уточните у перевозчика.", True),
            ("Покрытие расходов на питание не подтверждено; по правилам перевозчика гостиницу может оплатить авиакомпания.", True),
        ]
        for where in ("guest", "preview", "saved"):
            for claim, safe in cases:
                with self.subTest(where=where, claim=claim):
                    draft = f"{EURO}\nДемо-цена 428,66 ₽. {claim}"
                    answer, wire = self.ask(where, PRICE_Q, [draft, PRICE], self.turns(CANCEL_Q, CANCEL))
                    self.assertEqual((draft if safe else PRICE, 1 if safe else 2), (answer["answer"], len(wire)))

    def test_only_departure_delay_qualifies_for_demo_calculation(self):
        q = "Покрывает ли Евроинс задержку только по прибытию, если вылет по расписанию?"
        good = "Учебная карточка Евроинс не рассчитывает выплату за опоздание только по прибытию. Нужна задержка вылета."
        bad = "Евроинс покрывает задержку только по прибытию, даже если вылет был вовремя."
        for where in ("guest", "preview", "saved"):
            with self.subTest(where=where):
                answer, wire = self.ask(where, q, [bad, good])
                self.assertEqual((good, "GIGACHAT", 2), (answer["answer"], answer["mode"], len(wire)))
                answer, wire = self.ask(where, q, [good])
                self.assertEqual((good, "GIGACHAT", 1), (answer["answer"], answer["mode"], len(wire)))

    def test_price_disclaims_current_tariff_in_natural_word_order(self):
        for disclaimer in ("Реальная цена не подтверждена.","Актуальный тариф неизвестен.","Актуальный тариф не установлен."):
            with self.subTest(disclaimer=disclaimer):
                draft=f"{EURO} — учебная цена 428,66 ₽. {disclaimer}"
                r,wire=self.ask("guest",PRICE_Q,[draft],self.turns(CANCEL_Q,CANCEL))
                self.assertEqual(1,len(wire))
                self.assertEqual(draft,r["answer"])

    def test_two_card_amounts_are_not_interchangeable(self):
        q="Сколько стоят обе учебные карточки страхования?"
        good=f"{ALFA}\nЦена в демо: 133,30 ₽.\n\n{EURO}\nЦена в демо: 428,66 ₽."
        bad=f"{ALFA}\nЦена в демо: 428,66 ₽.\n\n{EURO}\nЦена в демо: 133,30 ₽."
        for where in ("guest","preview","saved"):
            with self.subTest(where=where):
                r,wire=self.ask(where,q,[bad,good])
                self.assertEqual(2,len(wire))
                self.assertEqual(good,r["answer"])

    def test_catalogue_and_ordinal_get_names_not_payout_or_booking_facts(self):
        for where in ("guest","preview","saved"):
            h=[]
            for q,ok,expected in [(CATALOG_Q,CATALOG,[ALFA,EURO]),(SECOND_Q,SECOND,[EURO])]:
                with self.subTest(where=where,q=q):
                    r,wire=self.ask(where,q,[ok],h)
                    self.assertEqual(1,len(wire))
                    self.assertEqual(ok,r["answer"])
                    body=wire[0]
                    self.assertFalse(body.get("functions"))
                    self.assertEqual({"task":"catalogue_identity","cards":expected},
                                     json.loads(body["messages"][-1]["content"].splitlines()[-1]))
                    h.extend(self.turns(q,r["answer"]))

    def test_catalogue_identity_retains_repair_on_unrequested_terms_and_wrong_order(self):
        for start in (
            f"В учебном каталоге первым идёт {EURO}, вторым {ALFA}.",
            f"В учебном каталоге {ALFA}, затем {EURO}. Выплата 50 €.",
            f"В учебном каталоге {ALFA}, затем {EURO} (EVRO-SR).",
        ):
            with self.subTest(start=start):
                r,wire=self.ask("guest",CATALOG_Q,[start,CATALOG])
                self.assertEqual(2,len(wire))
                self.assertEqual(CATALOG,r["answer"])

    def test_missing_duration_capsule_does_not_send_any_payout_figure(self):
        h=self.turns(CATALOG_Q,CATALOG)+self.turns(SECOND_Q,SECOND)+self.turns("А её цена в демо?",PRICE)
        for where in ("guest","preview","saved"):
            with self.subTest(where=where):
                r,wire=self.ask(where,MISSING_Q,[MISSING],h)
                self.assertEqual(1,len(wire))
                self.assertEqual(MISSING,r["answer"])
                body=wire[0]
                self.assertFalse(body.get("functions"))
                self.assertEqual({"task":"payout_missing_duration","card":EURO,
                    "needs":"длительность задержки вылета","case_calculation_available":False},
                    json.loads(body["messages"][-1]["content"].splitlines()[-1]))
                self.assertFalse(r.get("calculation"))
                invalid="За задержку по Евроинсу вы можете получить 50 € при выполнении условий."
                r,wire=self.ask(where,MISSING_Q,[invalid,MISSING],h)
                self.assertEqual(2,len(wire))
                self.assertEqual(MISSING,r["answer"])

    def test_no_consent_leaves_price_local_and_skips_provider(self):
        r,wire=self.ask("guest",PRICE_Q,[],self.turns(CANCEL_Q,CANCEL),consent=False)
        self.assertEqual([],wire)
        self.assertNotEqual("GIGACHAT",r["mode"])
        self.assertIn("428,66 ₽",r["answer"])

    def test_weather_first_prompt_contains_required_format_but_rejects_missing_source(self):
        def forecasts(url):
            q=parse_qs(urlsplit(url).query)
            epoch=int(datetime.fromisoformat(q["start_date"][0]+"T00:00:00+00:00").timestamp())
            return {"hourly":{"time":[epoch+i*3600 for i in range(72)],
                "temperature_2m":[-2]*72,"wind_gusts_10m":[15]*72,"snowfall":[0]*72,
                "visibility":[380 if float(q["latitude"][0])>60 else 860]*72}}
        with patch.object(api,"flight_weather_advice",side_effect=fw.flight_weather_advice), \
             patch.object(api,"fetch_json",side_effect=forecasts):
            f=self.owner.get(f"/api/v2/trips/{self.trip}/weather").json()
        self.assertTrue(f["complete"])
        invalid="Высокая оценка из-за видимости 380 м в Хибинах с 13:00 до 17:00. Прогноз не подтверждает задержку."
        good=("Open-Meteo: на прилёте в Хибины низкая видимость 380 м в интервале 13:00–17:00 UTC+03:00. "
              "Погодная оценка не подтверждает задержку или отмену рейса.")
        r,wire=self.ask("saved",WX_Q,[invalid,good],snapshot=f["snapshot_id"])
        self.assertEqual(2,len(wire))
        self.assertEqual(good,r["answer"])
        self.assertIn("не опускай источник или часовой пояс",wire[0]["messages"][0]["content"])
        self.assertIn("13:00–17:00 UTC+03:00",wire[0]["messages"][-1]["content"])
