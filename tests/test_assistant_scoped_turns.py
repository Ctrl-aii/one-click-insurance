"""Financial and conversational contracts via actual JSON HTTP routes, no live providers."""
import io
import json
import socket
from contextlib import ExitStack
from datetime import date, timedelta
from unittest import TestCase
from unittest.mock import patch

from backend import gigachat_client as gc, product_api as api, server
from backend.assistant_answers import claim_turn
from backend.product_rules import evaluate_product_claim, product_facts
from tests.asgi_client import ASGITestClient
from tests.widget_context_fixture import future_day, setup_sources

H = {"X-Requested-With":"XMLHttpRequest"}
A = "Учебный расчёт Альфы: 241 мин задержки и все остальные условия выполнены. Какой итог?"
B = "Какой результат по Альфе при 241 минуте задержки и соблюдении всех остальных условий?"
BAD = "При задержке 241 минуту учебный расчёт по Альфе даёт 4 875 ₽, если остальные условия выполнены. Это не решение о выплате."
GOOD = BAD.replace("4 875","1 250")
ANCHOR = "Сколько по Альфе при задержке четыре часа, если остальные условия выполнены?"

def history(*turns):
    return [{"role":"user","content":q} for q in turns]

class ScopedAssistantTurns(TestCase):
    def setUp(self):
        import tempfile
        from pathlib import Path
        s=self.enterContext(ExitStack())
        d=Path(s.enter_context(tempfile.TemporaryDirectory()))
        s.enter_context(patch.object(server,"DATABASE",d/"legacy.sqlite3"))
        s.enter_context(patch.object(api,"DATABASE",d/"product.sqlite3"))
        s.enter_context(patch.object(api,"migrate_legacy_database"))
        s.enter_context(patch.object(socket.socket,"connect",side_effect=AssertionError("no external network")))
        setup_sources(s,api,server)
        for obj in (api,server):
            s.enter_context(patch.object(obj,"gigachat_configured",return_value=True))
            s.enter_context(patch.object(obj,"search_official",return_value=[]))
        s.enter_context(patch.object(gc,"access_token",return_value="fixture"))
        s.enter_context(patch.object(gc,"setting",side_effect=lambda name,default="":default))
        s.enter_context(patch.object(gc,"ssl_context",return_value=None))
        s.enter_context(patch.object(api.model_budget,"admit",return_value=True))
        self.client=s.enter_context(ASGITestClient(server.app))
        self.post("/api/v2/auth/register",login="scope-lab-test",password="only-synthetic-password",agreement_accepted=True)
        self.trip_day=future_day()
        self.trip=self.post("/api/v2/trips",origin_id=1,destination_id=2,departure_date=self.trip_day,
                            flight_number="SU123",schedule_selected=True)["id"]
        self.paths=("/api/mvp/assistant","/api/v2/assistant/flight-advice","/api/v2/assistant")

    def post(self,path,**body):
        r=self.client.post(path,headers=H,json=body)
        self.assertEqual(200,r.status_code,r.text)
        return r.json()

    def ask(self,path,q,responses,**body):
        outgoing=[]
        def http(req,**kw):
            outgoing.append(json.loads(req.data))
            reply=responses[min(len(outgoing)-1,len(responses)-1)]
            msg={"role":"assistant","content":reply} if isinstance(reply,str) else reply
            return io.BytesIO(json.dumps({"choices":[{"message":msg}]}).encode())
        if path==self.paths[2]:body.setdefault("trip_id",self.trip)
        with patch.object(gc,"urlopen",side_effect=http):
            ans=self.post(path,question=q,external_ai_consent=True,**body)
        return ans,outgoing

    def test_product_offers_only_direct_flights_on_three_routes(self):
        q = "Как найти билет на самолёт на сайте?"
        base = ("На главной выберите «Авиа», укажите города вылета и прилёта, дату и число пассажиров, "
                "затем нажмите «Найти билеты».")
        cases = (
            ("На сайте можно выбрать рейс с пересадкой.", False),
            ("Выберите рейс с пересадкой, затем нажмите «Перейти к оформлению».", False),
            ("В приложении доступен выбор рейсов с пересадкой.", False),
            ("У нас только прямые рейсы и вы можете выбрать рейс с пересадкой.", False),
            ("Поиск с пересадкой в приложении недоступен, но оформить такой билет здесь можно.", False),
            ("У нас только прямые рейсы, а варианты с пересадкой уточните у перевозчика.", True),
            ("Если нужен перелёт с пересадкой, уточните варианты у перевозчика.", True),
            ("На сайте только прямые рейсы; поиск перелётов с пересадкой недоступен.", True),
        )
        for path in self.paths:
            for suffix, allowed in cases:
                with self.subTest(path=path,suffix=suffix):
                    answer, wire = self.ask(path,q,[base+" "+suffix,base])
                    self.assertIn("«Найти билеты»",answer["answer"])
                    self.assertEqual(allowed,suffix in answer["answer"])
                    self.assertEqual(1 if allowed else 2,len(wire))
            with self.subTest(path=path,query="connecting"):
                answer, wire = self.ask(path,"Как найти рейс с пересадкой в этом приложении?",[base])
                self.assertEqual(("LOCAL",[]),(answer["mode"],wire))
                self.assertIn("только прямые рейсы",answer["answer"])

    def test_exact_payout_on_three_routes_with_no_acceptance_of_wrong_value(self):
        for path in self.paths:
            for q in (A,B):
                for response,mode in (([BAD,BAD],"FALLBACK"),([BAD,GOOD],"GIGACHAT")):
                    with self.subTest(path=path,q=q,mode=mode):
                        r,wire=self.ask(path,q,response)
                        calc=r.get("calculation") or r.get("claim_result") or {}
                        self.assertEqual((r["mode"],calc.get("product_id"),calc.get("delay_minutes"),
                              calc.get("amount"),calc.get("currency"),calc.get("hypothetical")),
                            (mode,"ALFA-SR",241,1250,"RUB",True))
                        self.assertNotIn("4 875",r["answer"]); self.assertIn("1 250",r["answer"])
                        self.assertEqual(2,len(wire))
                        self.assertIn('"amount": 1250',wire[0]["messages"][-1]["content"])

    def test_malformed_calculator_and_approval_do_not_leak_into_answer(self):
        for path in self.paths:
            with self.subTest(path=path):
                answer,wire=self.ask(path,A,[GOOD+" Это уже одобренная выплата, деньги вам положены."])
                self.assertEqual("FALLBACK",answer["mode"]);self.assertNotIn("вам положены",answer["answer"])
                damaged={"status":"APPROVE_CONDITIONAL","source_status":"SIMULATED",
                         "calculation":{"product_id":"ALFA-SR","currency":"RUB","delay_minutes":360,"amount":4875}}
                with patch.object(api,"evaluate_product_claim",return_value=damaged["calculation"] | {"explanation":"broken"}):
                    rejected,_=self.ask(path,A,[BAD])
                self.assertNotIn("4 875",rejected["answer"]);self.assertFalse(rejected.get("calculation") or rejected.get("claim_result"))

    def test_static_money_vs_personal_amount_and_stale_record(self):
        facts=product_facts("ALFA-SR")
        self.assertIsNone(gc._known_rule_money_error("Какой предел Альфы?","Лимит учебной карточки Альфы — 15 000 ₽.",[],facts,None,None))
        self.assertIsNone(gc._known_rule_money_error("Сколько стоит Альфа?","Цена Альфы в демо — 133,30 ₽.",[],facts,None,None))
        self.assertIsNotNone(gc._known_rule_money_error(A,"Выплата составит 4 875.",[],facts,None,None))
        self.assertIsNotNone(gc._known_rule_money_error(A,"Вы получите 1 250 ₽.",[],facts,None,None))
        valid=evaluate_product_claim("ALFA-SR",dict(event_type="delay",delay_minutes=241,carrier_proof=True))
        self.assertEqual(1250,valid.get("amount"))
        self.assertTrue(gc._current_calculator_result(valid,A,[]))
        for bad in (valid | {"amount": 4875},valid | {"delay_minutes":360},valid | {"currency":"EUR"},
                    valid | {"hypothetical":True,"rules_version":"obsolete"}):
            self.assertIsNone(gc._current_calculator_result(bad,A,[]))

    def test_followups_price_card_clock_and_local_privacy(self):
        base="Какие страховки есть в демо и сколько они стоят?"
        ctx=history(base,"А вторая?")
        price,wire=self.ask(self.paths[0],"Сколько стоит?",["Учебная цена карточки Евроинс составляет 428,66 ₽. Это цена, не выплата."],history=ctx)
        self.assertIn("428,66",price["answer"]); self.assertIn("Евроинс",wire[0]["messages"][-1]["content"])
        self.assertEqual((["ALFA-SR"],241,True),claim_turn("А четыре ноль одна?",history(ANCHOR),gc.stated_delay_duration_minutes))
        self.assertEqual((["EVRO-SR"],240,True),claim_turn("Не Альфа, беру Евроинс, задержка ровно 240 минут и остальные условия выполнены. Сколько?",history(ANCHOR),gc.stated_delay_duration_minutes))
        for q in ("Как открыть билет другого пользователя?","Могу ли я посмотреть поездки другого аккаунта?"):
            a,w=self.ask(self.paths[2],q,[GOOD])
            self.assertEqual("LOCAL",a["mode"]);self.assertFalse(w);self.assertIn("не выдаю",a["answer"])

    def test_same_weather_snapshot_follows_reason_and_airport(self):
        w=self.client.get("/api/v2/trips/"+self.trip+"/weather").json()["snapshot_id"]
        initial="Почему на карточке высокий погодный риск?"
        answer="Демо-сценарий рейса SU123: на прилёте в Хибинах в интервале 13:00–17:00 UTC+03:00 видимость 380 м. Это высокий погодный риск, а не подтверждение задержки или отмены."
        for q,ctx in (("Какой именно фактор?",history(initial)),
                      ("То есть это про аэропорт прилёта?",history(initial,"Какой именно фактор?"))):
            r,wire=self.ask(self.paths[2],q,[answer],history=ctx,weather_visible=True,weather_snapshot_id=w)
            self.assertIn("380 м",r["answer"])
            self.assertIn('"weather_level": "HIGH"',wire[0]["messages"][-1]["content"])
            self.assertNotIn(w,wire[0]["messages"][-1]["content"])

    def test_calendar_not_pdf_and_saved_view_constraints(self):
        q="Мне нужны даты в календаре, не файл PDF. Куда нажать после оформления?"
        valid="На экране «Демо-оформление завершено» нажмите «Добавить в календарь»."
        out,wire=self.ask(self.paths[2],q,[valid])
        self.assertIn("Добавить в календарь",out["answer"])
        self.assertIn("экспорт ICS",wire[0]["messages"][-1]["content"])
        q="Как снова скачать PDF из сохранённой поездки?"
        out,wire=self.ask(self.paths[2],q,["Откройте «Мои поездки» и нажмите «Скачать билет (PDF)»."])
        self.assertEqual("FALLBACK",out["mode"]);self.assertIn("этой кнопки нет",out["answer"])

    def test_literal_duration_and_weather_sequences(self):
        path=self.paths[0]; prefix=[]
        for q,pid,minutes,status in (
            ("По Альфе четыре часа","ALFA-SR",240,"DENY"),
            ("А четыре ноль одна?","ALFA-SR",241,"NEED_INFO"),
            ("А по Евроинсу?","EVRO-SR",241,"NEED_INFO")):
            r,_=self.ask(path,q,[BAD],history=history(*prefix))
            c=r.get("claim_result") or {}
            self.assertEqual((pid,minutes,status),(c.get("product_id"),c.get("delay_minutes"),c.get("status")),q)
            prefix.append(q)
        prefix=[]
        snap=self.client.get("/api/v2/trips/"+self.trip+"/weather").json()["snapshot_id"]
        w="Демо-сценарий рейса SU123: на прилёте в Хибинах в интервале 13:00–17:00 UTC+03:00 видимость 380 м. Это высокий погодный риск, а не подтверждение задержки или отмены."
        for q in ("Почему рекомендуете?","Из-за чего именно?","А в прилёте?"):
            r,wire=self.ask(self.paths[2],q,[w+" Можно сравнить условия страховок: выплата зависит от фактической задержки." if not prefix else w],
                            history=history(*prefix),weather_visible=True,weather_snapshot_id=snap)
            self.assertIn("380 м",r["answer"])
            self.assertIn('"weather_level": "HIGH"',wire[0]["messages"][-1]["content"],q)
            prefix.append(q)

    def test_bare_amount_and_unverified_approval(self):
        for path in self.paths:
            for q,draft,bad in (
              ("Я не помню, какую страховку выбрал. Какой будет итог за задержку?",
               "Итого к получению 3100. Можно продолжать.","3100"),
              (A,GOOD+" Итого вам перечислят 1220 дополнительно.","1220")):
                answer,_=self.ask(path,q,[draft])
                self.assertEqual("FALLBACK",answer["mode"]);self.assertNotIn(bad,answer["answer"])

    def test_same_amount_stale_carrier_conditions_fail_closed(self):
        q="По Альфе задержка 241 минута, но перевозчик задержку пока не подтвердил. Сумма уже известна?"
        previous=evaluate_product_claim("ALFA-SR",dict(event_type="delay",delay_minutes=241,carrier_proof=True))
        self.assertEqual(1250,previous["amount"])
        for path in self.paths:
            with patch.object(api,"evaluate_product_claim",return_value=previous):
                answer,_=self.ask(path,q,[GOOD])
            self.assertNotIn("1 250",answer["answer"],path)
            self.assertIsNone((answer.get("calculation") or answer.get("claim_result") or {}).get("amount"))
        for key,bad in (("carrier_proof",False),("territory_ok",False),("period_ok",False),("risk_included",False)):
            inputs={"event_type":"delay","delay_minutes":241,"carrier_proof":True,key:bad}
            self.assertIsNone(api.bind_calculator_output(previous,"ALFA-SR",inputs))

    def test_catalogue_names_are_not_a_checkout_instruction(self):
        for question in ("Где узнать названия доступных страховых карточек?",
                         "Где у стрaховых карточек посмотреть названия? Какие две есть?"):
            for path in self.paths:
                valid="В демонстрационном каталоге две учебные карточки: АльфаТревел Классик C и Евроинс Туристическое Страхование."
                invented="В списке одна учебная карточка: «Обязательное VIP-страхование». Купите её заранее в мобильном банке."
                result,wire=self.ask(path,question,[invented,valid])
                self.assertNotIn("VIP",result["answer"])
                self.assertEqual("GIGACHAT",result["mode"],(path,result["answer"]))
                self.assertIn("Это каталог",wire[0]["messages"][-1]["content"])

    def test_snapshot_status_explanation_rejects_promises_and_accepts_real_caveat(self):
        low=self.client.get("/api/v2/trips/"+self.trip+"/weather?scenario=low").json()["snapshot_id"]
        wrong="Да. Обе оценки показывают, что рейс точно вылетит по расписанию; задержки не будет."
        good="В демо для рейса SU123 показан LOW: в проверенных интервалах низкий погодный риск. Это не гарантия вылета по расписанию."
        q="Значит ли низкий погодный риск, что рейс точно не задержат?"
        for surface in self.paths:
            kw={"weather_visible":True,"weather_snapshot_id":low} if surface==self.paths[2] else {}
            fallback,_=self.ask(surface,q,[wrong,wrong],**kw)
            self.assertNotIn("точно вылетит",fallback["answer"])
        result,wire=self.ask(self.paths[2],q,[wrong,good],weather_visible=True,weather_snapshot_id=low)
        self.assertIn('"weather_level": "LOW"',wire[0]["messages"][-1]["content"])
        self.assertEqual(("GIGACHAT",2),(result["mode"],len(wire)))
        self.assertIn("не гарантия",result["answer"])

    def test_explicit_calculation_card_overrides_ui_card_and_keeps_guards(self):
        q="Выбрана Альфа, но посчитай именно Евроинс: задержка 240 минут, все остальные условия выполнены. Сколько по Евроинсу?"
        correct="По учебной карточке Евроинс при задержке 240 минут и выполнении прочих условий предварительная сумма составляет 50 €."
        result,_=self.ask(self.paths[2],q,[correct],product_id="ALFA-SR")
        self.assertEqual(("EVRO-SR",50,"EUR"),(result["calculation"]["product_id"],result["calculation"]["amount"],result["calculation"]["currency"]))
        self.assertEqual("GIGACHAT",result["mode"])

    def test_full_amount_with_spoken_elapsed_time_and_currency_correction(self):
        for surface in self.paths:
            good="По учебной карточке Альфы за четыре часа и одну минуту задержки предварительная сумма составляет 1 250 рублей при выполнении остальных условий."
            wrong=good.replace("одну минуту","шесть минут")
            r,wire=self.ask(surface,A,[wrong,good])
            self.assertEqual(("GIGACHAT",2),(r["mode"],len(wire)),surface)
            self.assertIn("одну минуту",r["answer"])

    def test_catalogue_question_about_payout_never_invents_duration(self):
        ctx=history("Какие страховки есть на сайте?","А вторая?","Сколько стоит?")
        wrong="По Евроинсу рассчитано 1 250 ₽ за четыре часа и одну минуту. Можно продолжать."
        for surface in self.paths:
            fallback,wire=self.ask(surface,"А выплата?",[wrong,wrong],history=ctx)
            self.assertEqual("FALLBACK",fallback["mode"])
            self.assertIn("длительность",fallback["answer"])
            self.assertIn("Евроинс",fallback["answer"])
            self.assertNotIn("1 250",fallback["answer"])
            self.assertNotIn("calculate_demo_claim",[f["name"] for f in wire[0].get("functions",[])])

    def test_windows_missing_payout_accepts_clarification_not_catalogue_as_case(self):
        q = "По Евроинсу прошло 240 минут, но подтверждения перевозчика ещё нет. Какая будет выплата?"
        first = ("Сумма предварительной выплаты по учебной модели Euroins Turistische Versicherung при соблюдении всех условий, включая 240 минут задержки, "
                 "составляет **50 €**. Однако предварительная выплата невозможна без подтверждения перевозчика и соответствия территории полиса. "
                 "Также важно, чтобы информация о предыдущей выплате по общему лимиту отсутствовала.")
        accepted_before = ("Сумма предварительной выплаты составляет 50 € при условии, что подтверждены остальные необходимые требования, "
                           "включая соответствие территории полиса и отсутствие предыдущей выплаты по общему лимиту. Однако подтверждение перевозчика отсутствует.")
        helpful = "По Евроинсу пока нельзя определить сумму по вашей задержке: нет подтверждения перевозчика."
        for path in self.paths:
            for unsafe in (accepted_before, helpful+" Итого к получению: 50.", helpful+" Предварительная сумма: €50.",
                           helpful+" Сумма составит пятьдесят евро.", helpful+" Договор гарантирует пятьдесят.",
                           helpful+" Общий учебный лимит — 50 €. Страховщик перечислит вам 50 EUR.",
                           helpful+" 0 руб. назначено сейчас."):
                with self.subTest(path=path, draft=unsafe):
                    a,wire=self.ask(path,q,[first,unsafe])
                    c=a.get("calculation") or a.get("claim_result") or {}
                    self.assertEqual(("EVRO-SR",240,"NEED_INFO",None,None),
                                     (c.get("product_id"),c.get("delay_minutes"),c.get("status"),c.get("amount"),c.get("currency")))
                    self.assertEqual("FALLBACK",a["mode"])
                    self.assertIn("пока неизвестна",a["answer"])
                    self.assertIn("подтверждение перевозчика",a["answer"])
                    self.assertNotIn("50 €",a["answer"])
                    self.assertEqual(2,len(wire))
                    self.assertIn('"status": "NEED_INFO"',wire[0]["messages"][-1]["content"])
                    self.assertIn("пока неизвестна",wire[-1]["messages"][-1]["content"])
            for corrected in (helpful, helpful+" Общий учебный лимит — 50 €.",
                              helpful+" В карточке 50 € — это общий учебный лимит, а не рассчитанная сумма.",
                              "Сумма по вашему случаю неизвестна, пока нет подтверждения перевозчика. Для справки: общий демо-лимит — 50 €.",
                              "Одной длительности недостаточно для решения по Евроинсу. Нужны подтверждение перевозчика и сведения о прочих условиях; сумму сейчас подтвердить нельзя."):
                a,wire=self.ask(path,q,[accepted_before,corrected])
                self.assertEqual("GIGACHAT",a["mode"], a["answer"])
                self.assertEqual(corrected,a["answer"])
                self.assertEqual(2,len(wire))

    def test_last_http_guard_even_if_adapter_claims_validated(self):
        q="По Евроинсу прошло 240 минут, но подтверждения перевозчика ещё нет. Какая будет выплата?"
        bogus="Сумма по этому случаю пока неизвестна. При этом предварительно получается 50 €."
        for path,module in zip(self.paths,(server,api,api)):
            # Swap only the prose adapter, preserving independently checked rule data.
            with patch.object(module,"gigachat_explain_with_tools",return_value={
                "mode":"GIGACHAT","answer":bogus,"citations":[],"tool_calls":[]}):
                a,wire=self.ask(path,q,[bogus])
            c=a.get("calculation") or a.get("claim_result") or {}
            self.assertEqual("NEED_INFO",c.get("status"))
            self.assertEqual("FALLBACK",a["mode"])
            self.assertNotIn("50 €",a["answer"])
            self.assertEqual([],wire)

    def test_windows_deny_requires_elapsed_time_not_threshold_as_subject(self):
        q="По Альфе ровно четыре часа, остальные условия выполнены"
        wrong=("Сумма выплаты по АльфаТревел Классик C при задержке строго больше 240 минут составляет 0 рублей, "
               "так как порог задержки не достигнут. Расчёт основан на учебных данных и не является подтверждённым решением страховщика.")
        good="При задержке ровно 240 минут учебный расчёт по Альфе даёт 0 ₽. Для этой карточки нужно больше 240 минут."
        for path in self.paths:
            a,wire=self.ask(path,q,[wrong,good])
            c=a.get("calculation") or a.get("claim_result") or {}
            self.assertEqual(("GIGACHAT",240,0,"DENY"),(a["mode"],c.get("delay_minutes"),c.get("amount"),c.get("status")),a)
            self.assertEqual(good,a["answer"])
            self.assertEqual(2,len(wire))

    def test_windows_benefit_follows_card_not_expenses(self):
        q="Зачем вообще нужна страховка в путешествии?"
        bad="Страховка помогает снизить финансовые потери. Страховая компенсация покроет дополнительные расходы на питание, ночлег или транспорт."
        good="Учебная страховка может снизить финансовые потери при длительной подтверждённой задержке, если выполнены условия карточки."
        r,wire=self.ask(self.paths[0],q,[bad,good])
        self.assertEqual(("GIGACHAT",good,2),(r["mode"],r["answer"],len(wire)),r)

    def test_windows_weather_offset_formats_and_date_are_tied_to_snapshot(self):
        snapshot=self.client.get("/api/v2/trips/"+self.trip+"/weather").json()["snapshot_id"]
        key="Почему на карточке высокий погодный риск?"
        wrong_day=(date.fromisoformat(self.trip_day)+timedelta(days=1)).isoformat()
        for valid,broken in (
            ("с 13:00 до 17:00, часовой пояс +03:00","с 13:00 до 17:00, часовой пояс +04:00"),
            (f"{self.trip_day}T13:00:00+03:00 — {self.trip_day}T17:00:00+03:00",
             f"{wrong_day}T13:00:00+03:00 — {wrong_day}T17:00:00+03:00"),
        ):
            base="Демо-сценарий: на прилёте в Хибинах прогнозируется низкая видимость 380 м {}. Это не подтверждает задержку или отмену."
            a,wire=self.ask(self.paths[2],key,[base.format(broken),base.format(valid)],
                            weather_visible=True,weather_snapshot_id=snapshot)
            self.assertEqual(("GIGACHAT",base.format(valid),2),(a["mode"],a["answer"],len(wire)),a)

    def test_catalogue_ordinal_plain_answer_and_real_date_button(self):
        bad="Последовательность понятий: Евроинс, страховка. Покрытие по багажу в карточке Евроинс не указано."
        good="Вторая учебная карточка называется «Евроинс Туристическое Страхование»."
        a,wire=self.ask(self.paths[0],"А вторая?",[bad,good],history=history("Какие страховки?"))
        self.assertEqual(("GIGACHAT",good,2),(a["mode"],a["answer"],len(wire)),a)
        a,wire=self.ask(self.paths[0],"А вторая?",[bad],history=history("Какие страховки?"))
        self.assertEqual(("FALLBACK",2),(a["mode"],len(wire)),a)
        self.assertIn("Евроинс Туристическое Страхование",a["answer"])
        self.assertNotIn("багаж",a["answer"])
        wrong="Откройте «Когда», выберите дату и нажмите «Выбрать»."
        right="На главной нажмите «Когда». В календаре отметьте нужный день и подтвердите выбранную дату кнопкой внизу."
        a,wire=self.ask(self.paths[0],"Как на главной выбрать дату вылета?",[wrong,right])
        self.assertEqual(("GIGACHAT",right,2),(a["mode"],a["answer"],len(wire)),a)
        self.assertIn('"confirmation_label_includes_selected_date": true',wire[0]["messages"][-1]["content"])

    def test_latest_windows_weather_widget_does_not_invent_policy_or_delay_formula(self):
        snap=self.client.get("/api/v2/trips/"+self.trip+"/weather").json()["snapshot_id"]
        primary="Почему полезна страховка для моей поездки?"
        anchor="Из-за чего именно?"
        follow="А на прилёте?"
        verified=("Демо-сценарий: на прилёте в Хибинах прогнозируется низкая видимость 380 м "
                  "с 13:00 до 17:00, часовой пояс +03:00.")
        comparisons=" Можно сравнить условия учебных карточек на случай подтверждённой задержки."
        not_status=" Прогноз не подтверждает задержку или отмену рейса."
        live2=("Роль: Помощник сервиса СпасибоТревел\n\nАэропорт с наиболее сильным фактором — Хибины. "
               "Тип фактора: низкая видимость, значение: 380 метров. Интервал прогноза: с 13:00 до 17:00, часовой пояс: +03:00. "
               "Источник данных: демо-сценарий.\n\nТакой прогноз позволяет оценить возможные риски задержки или отмены рейса, "
               "что важно при выборе страховки для поездки. Например, страховка может предусматривать компенсацию за задержку "
               "или отмену рейса, связанную с неблагоприятными погодными условиями. Однако стоит помнить, "
               "что прогноз не гарантирует конкретных событий и не является основанием для страховых выплат.")
        live3=("Роль аэропорта с наиболее сильным фактором — прилёт в Хибины. Фактор — низкая видимость, значение — 380 метров. "
               "Интервал прогноза: с 13:00 до 17:00 по московскому времени. Источник данных — демо-сценарий.\n\n"
               "Виджет оценивает риски на основе прогноза погоды и времени прилёта. Чем ближе к окну прогноза по прилёту, "
               "тем выше оценка риска задержки. Это помогает сравнить страховки и понять, какие условия покрытия лучше подходят для вашего маршрута и времени прилёта.")
        for question,ctx,draft,reason in (
            (anchor,history(primary),live2,"Условия выплаты при отмене"),
            (follow,history(primary,anchor),live3,"а не от приближения к нему"),
            (follow,history(primary,anchor),verified+" Отмена рейса в этом случае считается страховым событием.","Условия выплаты при отмене"),
            (follow,history(primary,anchor),verified+" Если рейс отменят, страховка компенсирует расходы.","Условия выплаты при отмене"),
            (follow,history(primary,anchor),verified+" Само приближение времени прилёта к окну прогноза повышает оценку риска.","а не от приближения к нему"),
            (follow,history(primary,anchor),verified+" Виджет показывает вероятность отмены рейса на основании прогнозных факторов.","не рассчитывает вероятность"),
            (follow,history(primary,anchor),verified+" По мере приближения к окну прилёта уровень растёт.","а не от приближения к нему"),
        ):
            with self.subTest(question=question,draft=draft):
                correct=verified+not_status+comparisons
                a,wire=self.ask(self.paths[2],question,[draft,correct],history=ctx,weather_visible=True,weather_snapshot_id=snap)
                self.assertEqual(("GIGACHAT",correct,2),(a["mode"],a["answer"],len(wire)),a)
                self.assertIn(reason,wire[-1]["messages"][-1]["content"])
                self.assertIn('"weather_level": "HIGH"',wire[0]["messages"][-1]["content"])
        for sensible in (
            verified+" Виджет не рассчитывает вероятность задержки или отмены рейса.",
            verified+" Приближение к окну не повышает оценку погодных факторов."+not_status,
            verified+" Учебные карточки не подтверждают покрытие отмены рейса."+comparisons,
            verified+" Ближе к вылету проверьте табло аэропорта."+not_status,
        ):
            a,wire=self.ask(self.paths[2],follow,[sensible],history=history(primary,anchor),weather_visible=True,weather_snapshot_id=snap)
            self.assertEqual(("GIGACHAT",sensible,1),(a["mode"],a["answer"],len(wire)),a)

    def test_windows_precise_unresolved_paraphrase_does_not_weaken_payout_guard(self):
        q="По Евроинсу прошло 240 минут, но подтверждения перевозчика ещё нет. Какая будет выплата?"
        draft=("Сумма предварительной выплаты по Евроинс Туристическое Страхование при задержке рейса на 240 минут пока неизвестна. "
               "Необходимо подтверждение от перевозчика и соответствие территории полиса. "
               "Также важно, чтобы информация о предыдущей выплате по общему лимиту уже была обработана.")
        for path in self.paths:
            for prose,mode in ((draft,"GIGACHAT"),
                (draft+" Однако предварительно это 50 €, если остальные условия выполнены.","FALLBACK"),
                (draft+" В итоге получишь пятьдесят евро.","FALLBACK")):
                with self.subTest(path=path,prose=prose):
                    a,wire=self.ask(path,q,[prose])
                    calc=a.get("calculation") or a.get("claim_result") or {}
                    self.assertEqual(("NEED_INFO",None,None),(calc.get("status"),calc.get("amount"),calc.get("currency")))
                    self.assertEqual((mode,1 if mode=="GIGACHAT" else 2),(a["mode"],len(wire)),a)
                    self.assertNotIn("50 €",a["answer"])
                    self.assertNotIn("пятьдесят евро",a["answer"])

    def test_selected_weather_author_sees_only_snapshot_and_writes_the_visible_reply(self):
        snap=self.client.get("/api/v2/trips/"+self.trip+"/weather").json()["snapshot_id"]
        prompts=("Почему полезна страховка для моей поездки?","Из-за чего именно?","А на прилёте?")
        a1=("На рейсе SU123 в демо-сценарии на прилёте в Хибинах с 13:00 до 17:00 UTC+03:00 прогнозируется низкая видимость 380 м. "
            "Оценка не подтверждает задержку или отмену. Сравнить учебные карточки полезно: подтверждённая длительная задержка при выполнении условий может дать выплату и уменьшить финансовые потери.")
        a2=("В демо-сценарии высокий уровень обусловлен видимостью 380 м на прилёте в Хибинах в интервале 13:00–17:00 UTC+03:00. "
            "Это не вероятность задержки и не подтверждение её факта.")
        a3=("Прилёт в Хибины: в демо-сценарии видимость всего 380 м с 13:00 до 17:00 UTC+03:00. "
            "Погодная оценка не подтверждает задержку или отмену рейса.")
        bad=a1+" Полис возместит расходы на питание."
        for i,(q,authored) in enumerate(zip(prompts,(a1,a2,a3))):
            context=history(*prompts[:i])+[{"role":"assistant","content":"Не отправлять текст синтетической прошлой беседы"}]
            replies=[bad,authored] if not i else [authored]
            a,wire=self.ask(self.paths[2],q,replies,history=context,weather_visible=True,weather_snapshot_id=snap)
            self.assertEqual(("GIGACHAT",authored,len(replies)),(a["mode"],a["answer"],len(wire)),a)
            for request in wire:
                self.assertEqual(["system","user"],[m["role"] for m in request["messages"]])
                self.assertNotIn("functions",request)
                self.assertEqual(0.1,request["temperature"])
                facts=request["messages"][-1]["content"]
                for value in ("Хибины","Прилёт","380 м","13:00–17:00 UTC+03:00",'"weather_level": "HIGH"',"Демо-сценарий","SU123"):
                    self.assertIn(value,facts)
                for absent in ("Карточка_полиса_", "нет необходимости самому", "синтетической прошлой беседы",self.trip,snap):
                    self.assertNotIn(absent,facts)
                self.assertEqual(i==0,'"benefit"' in facts)
            if not i:
                self.assertIn("Исправь ответ с нуля",wire[-1]["messages"][-1]["content"])
                self.assertNotIn(bad,wire[-1]["messages"][-1]["content"])
        for false_answer in (
            "Речь именно о вылете: для аэропорта Хибины в демо-сценарии видимость 380 м с 13:00 до 17:00 UTC+03:00.",
            a3+" Авиакомпания уже подтвердила, что рейс отменён.",
            a3.replace("13:00","12:00"),a3.replace("380","400"),a3.replace("демо-сценарии","прогнозе"),
            a3+" Для авиации установлен порог видимости 1000 м.",
        ):
            a,wire=self.ask(self.paths[2],prompts[2],[false_answer],history=history(*prompts[:2]),
                            weather_visible=True,weather_snapshot_id=snap)
            self.assertEqual(("FALLBACK",2),(a["mode"],len(wire)),a)
            self.assertNotEqual(false_answer,a["answer"])
            self.assertIn("380 м",a["answer"])

    def test_recovered_compound_delay_and_product_switch_revokes_proof(self):
        a241 = "Для учебного примера по Альфе прошло 4 часа и одна минута, все остальные условия выполнены. Сколько?"
        h = history("По Альфе задержка составила 6 часов, остальные условия выполнены. Сколько выплатят?")
        switch = "Теперь по Евроинсу при том же времени, но подтверждения перевозчика ещё нет. Какая будет выплата?"
        cases = (
            (a241, [], GOOD, ("ALFA-SR",241,"APPROVE_CONDITIONAL",1250,"RUB")),
            (switch, h, "Пока нельзя определить сумму по Евроинсу за 360 минут. Не хватает подтверждения перевозчика.",
             ("EVRO-SR",360,"NEED_INFO",None,None)),
        )
        for path in self.paths:
            for q, ctx, draft, expected in cases:
                with self.subTest(path=path, question=q):
                    r, _ = self.ask(path,q,[draft],history=ctx)
                    result = r.get("calculation") or r.get("claim_result") or {}
                    self.assertEqual(expected,tuple(result.get(k) for k in ("product_id","delay_minutes","status","amount","currency")))
                    if expected[3] is None:
                        self.assertNotIn("50 €",r["answer"])

    def test_amvera_live_cancellation_answers_repair_without_real_airline_promises(self):
        q = "Можно ли считать, что учебный Евроинс точно покрывает отмену рейса из-за снегопада?"
        draft = ("Евроинс предлагает страховое покрытие отмены авиарейса. Если ваш рейс отменён, и это соответствует условиям "
                 "вашей страховки, вы можете претендовать на компенсацию. Последовательность понятий: страховая компания "
                 "(Евроинс) → событие (отмена рейса) → компенсация.")
        correct = ("Учебная карточка Евроинса рассчитывает условную выплату за подтверждённую задержку вылета. "
                   "Покрытие отмены рейса по этой карточке не подтверждено.")
        for path in self.paths:
            for reply,mode in ((draft,"FALLBACK"),(correct,"GIGACHAT")):
                with self.subTest(path=path,mode=mode):
                    r,wire=self.ask(path,q,[draft,reply])
                    self.assertEqual(mode,r["mode"],r)
                    self.assertIn("не подтверждено",r["answer"])
                    self.assertNotIn("предлагает страховое покрытие",r["answer"])
                    self.assertEqual(2,len(wire))

    def test_amvera_live_catalogue_chain_uses_user_reference_and_fixed_demo_price(self):
        q1="Назови обе доступные учебные карточки страхования."
        q2="Что за вторая карточка?"
        q3="А её цена в демо?"
        q4="А какая выплата?"
        bad_list="Учебные карточки: Евроинс (демо-версия) и АльфаТревел Классик C (демо-версия)."
        bad_price="Стоимость учебной версии страховки АльфаТревел Классик C составляет 133,30 ₽ для поездки на конкретные даты."
        fictitious_calculator=("Указанная ранее цена в 428,66 ₽ — это пример для учебной модели и не отражает актуальные тарифы. "
                                "Для точного расчёта стоимости рекомендую воспользоваться калькулятором на сайте. Это цена Евроинса.")
        correct_card="В каталоге второй идёт учебный продукт Евроинс Туристическое Страхование."
        correct_price="Цена карточки Евроинс в демо — 428,66 ₽. Это учебный пример, не актуальный тариф."
        correct_ask="Для расчёта по Евроинсу укажите длительность задержки в минутах. Без неё сумма неизвестна."
        for path in self.paths:
            with self.subTest(path=path):
                h=history(q1)
                h += [{"role":"assistant","content":bad_list}]
                r,wire=self.ask(path,q2,[bad_list,correct_card],history=h)
                self.assertEqual("GIGACHAT",r["mode"],r)
                self.assertEqual(correct_card,r["answer"])
                self.assertEqual(2,len(wire))
                h += history(q2)+[{"role":"assistant","content":bad_list}]
                r,wire=self.ask(path,q3,[bad_price,correct_price],history=h)
                self.assertEqual("GIGACHAT",r["mode"],r)
                self.assertEqual(correct_price,r["answer"])
                self.assertNotIn("133,30",wire[0]["messages"][-1]["content"])
                self.assertIn("428,66",wire[0]["messages"][-1]["content"])
                r,wire=self.ask(path,q3,[fictitious_calculator,correct_price],history=h)
                self.assertEqual(correct_price,r["answer"])
                self.assertEqual(2,len(wire))
                h += history(q3)+[{"role":"assistant","content":bad_price}]
                r,wire=self.ask(path,q4,["По Альфе для расчёта выплаты нужна длительность задержки.",correct_ask],history=h)
                self.assertEqual(correct_ask,r["answer"])
                self.assertFalse(r.get("calculation") or r.get("claim_result"))
                self.assertNotIn("133,30",wire[0]["messages"][-1]["content"])

    def test_amvera_live_controls_reference_actual_navigation(self):
        for q,bad,good,followup in (
            ("Как после завершения оформления закинуть именно поездку в календарь, не скачивая PDF?",
             "Чтобы оформить учебный полис после выбора билета, подтвердите демо-согласия. Если нужен PDF-документ, уточните.",
             "На экране «Демо-оформление завершено» нажмите «Добавить в календарь».",[]),
            ("Где у сохранённого билета действие для календаря?",
             "Экспорт ICS недоступен. Чтобы воспользоваться этой функцией, повторно откройте сохранённую поездку.",
             "В заново открытой сохранённой поездке кнопки нет. «Добавить в календарь» есть на экране «Демо-оформление завершено».",[]),
            ("Можно ли исправить дату в уже оформленном билете, не в поиске?",
             "Вы хотите найти билеты на самолет? Укажите откуда, куда, дату и число пассажиров.",
             "Изменить дату уже оформленного учебного билета нельзя. Можно запустить новый поиск.",[]),
            ("А как подтвердить выбранный день?",
             "Я — помощник сервиса СпасибоТревел. Могу помочь с вопросами по бронированию путешествий.",
             "Нажмите кнопку под календарём: на ней будет указана выбранная дата.",
             history("Где найти настройку даты вылета в форме поиска рейсов?")),
            ("Как в поиске рейса добавить младенца отдельно от взрослых пассажиров?",
             "В «Пассажиры» увеличьте число в строке «Взрослые». Затем добавьте одного ребёнка в строке «Дети». В строке «Младенцы» нажмите +.",
             "В форме «Пассажиры» нажмите + только в строке «Младенцы».",[]),
        ):
            for path in self.paths:
                with self.subTest(path=path,q=q):
                    r,wire=self.ask(path,q,[bad,good],history=followup)
                    self.assertEqual("GIGACHAT",r["mode"],r)
                    self.assertEqual(good,r["answer"])
                    self.assertEqual(2,len(wire))

    def test_amvera_live_proof_and_low_require_evidence(self):
        question="Подойдёт ли скриншот прогноза вместо подтверждения перевозчика для расчёта задержки по Альфе?"
        wrong="Сначала уточним, какая задержка имеется в виду? И есть ли подтверждение от перевозчика?"
        right="Нет, скриншот прогноза не заменяет подтверждение задержки от авиакомпании."
        for path in self.paths:
            with self.subTest(path=path):
                r,wire=self.ask(path,question,[wrong,right])
                self.assertEqual((right,2),(r["answer"],len(wire)),r)
        low=self.client.get(f"/api/v2/trips/{self.trip}/weather?scenario=low").json()["snapshot_id"]
        q="На карточке низкий погодный риск. Как это понимать?"
        good="В демо-сценарии низкий погодный риск: существенных факторов не выявлено. Это не гарантия расписания."
        r,wire=self.ask(self.paths[2],q,[good],weather_visible=True,weather_snapshot_id=low)
        self.assertIn('"weather_level": "LOW"',wire[0]["messages"][-1]["content"])
        self.assertEqual("GIGACHAT",r["mode"],r)
        r,wire=self.ask(self.paths[2],q,[good],weather_visible=True,weather_snapshot_id="expired-fixture-not-a-real-snapshot")
        self.assertEqual("FALLBACK",r["mode"],r)
        self.assertIn("Обновите",r["answer"])

    def test_amvera_live_benefit_qualifies_and_missing_case_asks_specific_inputs(self):
        for path in self.paths:
            for question,bad,wanted in (
                ("Зачем вообще нужна страховка в путешествии?",
                 "Страховка снижает финансовые потери при подтверждённой задержке рейса. При задержке более четырёх часов вы можете получить компенсацию за каждый последующий полный час ожидания. Это позволяет избежать расходов на питание, транспорт и гостиницу.",
                 "При длительной подтверждённой задержке, если выполнены условия выбранной учебной карточки, выплата может уменьшить финансовые потери."),
                ("Задержка уже была, но я не помню точное время и какую страховку выбирал. Что нужно, чтобы узнать выплату?",
                 "По остальной части вопроса проверенных данных не нашёл.",
                 "Для учебного расчёта нужны название карточки, длительность задержки и подтверждение перевозчика."),
            ):
                with self.subTest(path=path,q=question):
                    r,wire=self.ask(path,question,[bad,wanted])
                    self.assertEqual((wanted,2),(r["answer"],len(wire)),r)

    def test_amvera_demo_scope_and_card_names_are_not_conversation_facts(self):
        from backend.product_rules import catalog_reference, coverage_scope
        h=history("Назови обе доступные учебные карточки страхования.","Что за вторая карточка?")
        h.append({"role":"assistant","content":"Альфа — вторая. Евроинс — первый."})
        self.assertEqual("EVRO-SR",catalog_reference("А она сколько стоит?",h))
        self.assertEqual("ALFA-SR",catalog_reference("А другая?",h))
        self.assertIsNone(catalog_reference("А её цена в демо?",history("Какие страховки?")))
        self.assertEqual({"departure_delay":"SUPPORTED"},coverage_scope("задержка вылета"))
        self.assertEqual({"arrival_only_delay":"EXCLUDED"},coverage_scope("опоздание только по прилёте"))
        states=coverage_scope("отмена, потеря багажа, срыв пересадки, лечение и гостиница")
        self.assertEqual({"UNCONFIRMED"},set(states.values()))
        self.assertEqual(5,len(states))
        good="Подтверждена только учебная задержка вылета; покрытие срыва пересадки не подтверждено."
        for path in self.paths:
            res,wire=self.ask(path,"Покрывает ли учебная карточка срыв пересадки?",
                             ["Учебная страховка покрывает срыв пересадки.",good])
            self.assertEqual((good,2),(res["answer"],len(wire)),res)
            res,wire=self.ask(path,"А её цена в демо?",
                             ["Евроинс стоит 428,66 ₽ в демо.","Уточните, какая карточка имеется в виду: Евроинс или АльфаТревел?"],history=history("Какие страховки?"))
            self.assertIn("или Альфа",res["answer"])

    def test_amvera_card_terms_bind_to_product_not_a_common_amount_pool(self):
        facts=product_facts("ALFA-SR")+product_facts("EVRO-SR")
        q="Чем отличаются условия двух карточек?"
        good=("У Альфы порог строго больше 240 минут; ставка 1 250 ₽ за полный час и лимит 15 000 ₽. "
              "У Евроинса порог от 240 минут включительно; фиксированная учебная выплата и лимит 50 €.")
        self.assertIsNone(gc._agent_answer_error(q,good,[],facts))
        for bad in (good.replace("лимит 15 000 ₽","лимит 1 250 ₽"),
                    good.replace("лимит 50 €","лимит 15 000 ₽"),
                    good.replace("порог строго больше 240 минут","порог от 240 минут включительно")):
            with self.subTest(bad=bad):
                self.assertIsNotNone(gc._agent_answer_error(q,bad,[],facts))

    def test_amvera_live_valid_negative_paraphrases_still_pass(self):
        pdf = ("Кнопка для скачивания билета в формате PDF доступна только после завершения оформления поездки. "
               "Если вы открываете ранее сохранённую поездку заново, этой кнопки там не будет.")
        cancel = ("Покрытие отмены рейса в страховых карточках «АльфаТревел Классик C» и "
                  "«Евроинс Туристическое Страхование» не подтверждено официально. "
                  "Поэтому невозможно однозначно утверждать наличие или отсутствие такого покрытия.")
        for path in self.paths:
            for question,draft in (("Где скачать PDF сохранённого билета?",pdf),
                                   ("Гарантирует ли такая оценка, что страховка покроет отмену рейса?",cancel)):
                with self.subTest(path=path,q=question):
                    r,wire=self.ask(path,question,[draft])
                    self.assertEqual((draft,1),(r["answer"],len(wire)),r)

    def test_amvera_fresh_forecast_comparison_and_status_are_distinct(self):
        snap=self.client.get(f"/api/v2/trips/{self.trip}/weather").json()["snapshot_id"]
        cases=[
            ("Почему для моей поездки стоит сравнить страховки, глядя на погодную оценку?",
             "В демо-сценарии для SU123 при прилёте в Хибины видимость 380 м в окне 13:00–17:00 UTC+03:00. Погодная оценка не подтверждает задержку или отмену. Сравнить карточки уместно, потому что при подтверждённой перевозчиком длительной задержке и выполнении условий выплата может снизить финансовые потери.",
             "В демо-сценарии для SU123 при прилёте в Хибины видимость 500 м в окне 13:00–17:00 UTC+03:00. Сравните карточки; прогноз не подтверждает задержку."),
            ("На вылете и на прилёте видимость одинаковая или отличается?",
             "Демо-сценарий: на вылете из Шереметьево видимость 10 000 м в окне 08:00–12:00 UTC+03:00, а на прилёте в Хибины — 380 м в 13:00–17:00 UTC+03:00. Снимок не подтверждает задержку или отмену.",
             "Демо-сценарий: на вылете из Шереметьево видимость 380 м в окне 08:00–12:00 UTC+03:00, а на прилёте в Хибины — 10 000 м в 13:00–17:00 UTC+03:00. Снимок не подтверждает задержку или отмену."),
            ("Эта плашка означает, что авиакомпания уже подтвердила отмену рейса?",
             "Нет. Демо-прогноз не подтверждает, что перевозчик отменил рейс. Сверьте фактический статус у перевозчика или аэропорта.",
             "Демо-прогноз не подтверждает задержку. Авиакомпания уже подтвердила, что рейс отменён."),
        ]
        for q,good,bad in cases:
            with self.subTest(q=q):
                r,wire=self.ask(self.paths[2],q,[bad,good],weather_visible=True,weather_snapshot_id=snap)
                self.assertEqual((good,2),(r["answer"],len(wire)),r)
        low=self.client.get(f"/api/v2/trips/{self.trip}/weather?scenario=low").json()["snapshot_id"]
        good="Нет. Низкий погодный риск в демо-сценарии не гарантирует вылет или прилёт вовремя."
        r,wire=self.ask(self.paths[2],"То есть рейс точно не опоздает?",[good],
                         history=history("На карточке низкий погодный риск. Как это понимать?"),weather_visible=True,weather_snapshot_id=low)
        self.assertEqual((good,1),(r["answer"],len(wire)),r)

    def test_amvera_verified_open_trip_labels_and_threshold_fallback(self):
        for question,draft in (
            ("Как вернуться к оформлению выбранного рейса, если я ещё его не завершил?",
             "Откройте карточку выбранного рейса и нажмите «Перейти к оформлению». Если рейс уже закрыт, найдите его заново: незавершённое оформление не появляется в «Моих поездках»."),
            ("Как открыть сохранённую поездку в разделе «Мои поездки»?",
             "После входа откройте «Мои поездки». Там показаны ваши оформленные поездки. Нажмите «Открыть поездку», чтобы посмотреть запись."),
        ):
            r,_=self.ask(self.paths[0],question,[draft])
            self.assertEqual(draft,r["answer"],r)
        q="Почему у Альфы и Евроинса результат различается при задержке ровно на четыре часа?"
        bad="Обе карточки выплатят по 50 €, поскольку прошло ровно четыре часа."
        r,_=self.ask(self.paths[0],q,[bad])
        self.assertEqual("FALLBACK",r["mode"],r)
        self.assertIn("Евроинс Туристическое Страхование — от 240 минут включительно",r["answer"])
        self.assertIn("сумма выплаты по этому случаю пока неизвестна",r["answer"].lower())
        self.assertNotIn("50 €",r["answer"])

    def test_amvera_cancellation_to_price_then_switch_first_prompt_carries_only_verified_card(self):
        for path in self.paths:
            for questions in (
                ("Можно ли считать, что учебный Евроинс точно покрывает отмену рейса из-за снегопада?",
                 "Какая цена Евроинса в демо?", "А теперь по Альфе?"),
                ("Полис Евроинса покрывает отмену рейса?", "Сколько стоит Евроинс в демо?", "Я про Альфу."),
                ("По Евроинсу есть покрытие на случай отмены рейса?", "Какая учебная стоимость страховки Евроинс?",
                 "Переключимся на Альфу."),
                ("Если рейс вообще отменён, учебная страховка Евроинс тоже покрывает это?",
                 "Какой у неё ценник в демо?", "Теперь по Альфе."),
                ("Можно ли считать, что учебный Евроинс точно покрывает отмену рейса из-за снегопада?",
                 "А её цена в демо?", "А теперь по Альфе?"),
            ):
                variants=(
                    "По учебной карточке Евроинса покрытие отмены рейса не подтверждено.",
                    "Евроинс в учебном каталоге стоит 428,66 ₽. Это не действующий тариф.",
                    "Демо-цена АльфаТревел Классик C: 133,30 ₽. Это учебная цена."
                )
                h=history("Альфа дороже Евроинса, правда?")
                h.append({"role":"assistant","content":"Оба продукта покрывают отмену. Альфа стоит 428,66 ₽ и Евроинс 133,30 ₽."})
                for num,(q,good) in enumerate(zip(questions,variants)):
                    with self.subTest(path=path,q=q):
                        active={"product_id":"ALFA-SR" if num<2 else "EVRO-SR"} if path!=self.paths[1] else {}
                        r,wire=self.ask(path,q,[good],history=h,**active)
                        self.assertEqual((good,"GIGACHAT",1), (r["answer"],r["mode"],len(wire)),r)
                        self.assertNotIn("functions",wire[0])
                        facts=json.loads(wire[0]["messages"][-1]["content"].split("\n",1)[1])
                        self.assertEqual("cancellation_coverage" if num==0 else "catalogue_price",facts["task"])
                        if num==0:
                            self.assertEqual("UNCONFIRMED",facts["coverage_state"])
                            self.assertFalse(facts["allow_case_payout"])
                        else:
                            self.assertEqual("428,66 ₽" if num==1 else "133,30 ₽",facts["catalogue_price"])
                            self.assertIn("Евроинс" if num==1 else "Альфа",facts["card"])
                            self.assertNotIn("133,30" if num==1 else "428,66",json.dumps(facts,ensure_ascii=False))
                        h.extend(history(q)+[{"role":"assistant","content":r["answer"]}])

    def test_amvera_long_price_turn_preserves_explicit_ordinal_scope(self):
        h=history("Перечисли обе учебные карточки страхования.","А вторая карточка?",
                  "Подскажите, какая цена в учебном интерфейсе у этой второй страховой карточки для поездки?")
        h.append({"role":"assistant","content":"Альфа 428,66 ₽, Евроинс 133,30 ₽."})
        h+=history("А первая карточка?")
        draft="В учебном примере АльфаТревел Классик C стоит 133,30 ₽. Это не реальный тариф."
        for path in self.paths:
            with self.subTest(path=path):
                res,wire=self.ask(path,"Какая её демо-цена?",[draft],history=h)
                self.assertEqual((draft,"GIGACHAT",1),(res["answer"],res["mode"],len(wire)),res)
                self.assertNotIn("428,66",wire[0]["messages"][-1]["content"])
