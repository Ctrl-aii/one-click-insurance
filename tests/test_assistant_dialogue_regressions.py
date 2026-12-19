"""Backward checks for ordinary product questions. No external requests."""
from unittest import TestCase
from unittest.mock import patch

from backend import assistant_render, product_api as api, server
from tests import test_travel_assistant_contract as fixture


def history(*q):
    return [{"role":"user","content":question} for question in q]


class DialogueRegressions(TestCase):
    def setUp(self):
        self.qa = fixture.TravelAssistantContract()
        self.qa.setUp()
        self.addCleanup(self.qa.doCleanups)
        self.guest = self.qa.clients[1]

    def ask(self, question, turns=None):
        return self.qa.post(self.guest, "/api/mvp/assistant", question=question,
                            history=turns or [], external_ai_consent=True)

    def test_navigation_variants_use_the_confirmed_provider_route(self):
        with patch.object(server, "gigachat_configured", return_value=True), patch.object(server, "gigachat_explain_with_tools",side_effect=server.GigaChatError("offline")) as provider, patch.object(assistant_render,"explain_confirmed_answer",side_effect=fixture.confirmed_plan) as draft:
            for q, expected in [
                ("Где у вас искать авиарейсы?", "Найти билеты"),
                ("Как поставить два пассажира?", "Пассажиры"),
                ("Как переставить местами пункты отправления и назначения?", "местами"),
                ("Вылет перенесли. Что делать сейчас?", "перевозчик"),
                ("Как выбрать троих пассажиров?", "Пассажиры"),
                ("Можно переставить города вылета и прилёта?", "Поменять города местами"),
                ("Где указать дату рейса?", "Даты поездки"),
                ("Как зарегистрироваться в СпасибоТревел?", "Регистрация"),
                ("Как найти сохранённую поездку?", "Мои поездки"),
                ("Где найти предыдущий разговор с помощником?", "Переключить чат"),
                ("Как начать новый диалог?", "Новый чат"),
                ("Как открыть новый вместо него?", "Новый чат"),
            ]:
                with self.subTest(q=q):
                    result=self.ask(q, history("Где найти старый диалог с помощником?"))
                    self.assertEqual(("FALLBACK","provider_unavailable"),(result["mode"],result["mode_reason"]))
                    self.assertIn(expected, result["answer"])
            self.assertEqual(provider.call_count,12)
            draft.assert_not_called()

    def test_latest_duration_and_card_are_not_taken_from_assistant_text(self):
        turns = history("Сколько по Альфе за задержку 4 часа 1 минуту, если остальные условия выполнены?")
        turns.append({"role": "assistant", "content": "Выплата Евроинса 50 € при задержке 240 минут."})
        with patch.object(server, "gigachat_configured", return_value=True), patch.object(server, "gigachat_explain_with_tools",side_effect=server.GigaChatError("offline")) as provider:
            for question, minutes, amount in [
                ("А если задержка 6 часов при тех же условиях?", 360, 3750),
                ("А за 359 минут?", 359, 2500),
                ("Тогда на шесть часов и 1 минуту?", 361, 3750),
            ]:
                with self.subTest(question=question):
                    result = self.ask(question, turns)["claim_result"]
                    self.assertEqual(("ALFA-SR", minutes, amount, "RUB"), (result["product_id"],result["delay_minutes"],result["amount"],result["currency"]))
            self.assertEqual(provider.call_count,3)

    def test_no_inherited_assumptions_if_conditions_changed_or_topic_interrupted(self):
        turns = history("Сколько выплатит Альфа за 241 минуту задержки, если остальные условия выполнены?")
        no_proof = self.ask("А если 6 часов, но подтверждения перевозчика нет?",turns)
        self.assertEqual("NEED_INFO",no_proof["claim_result"]["status"])
        self.assertIsNone(no_proof["claim_result"]["amount"])
        switched = self.ask("А если 8 часов по Евроинсу?",turns)
        self.assertEqual("EVRO-SR",switched["claim_result"]["product_id"])
        self.assertEqual("NEED_INFO",switched["claim_result"]["status"])
        unrelated = self.ask("А за 360 минут?",[*turns,*history("Как найти авиабилет?")])
        self.assertIsNone(unrelated["claim_result"])

    def test_new_euroins_policy_conversation_limits_and_coverages(self):
        turns = history("Какая выплата у Евроинса при задержке вылета на четыре часа, если все другие условия выполнены?",
                        "А при задержке на восемь часов сумма удвоится?")
        used = self.ask("И если по этому полису 50 евро уже выплатили?",turns)
        self.assertIn("0 €",used["answer"])
        self.assertEqual((0,"EUR"), (used["claim_result"]["amount"],used["claim_result"]["currency"]))
        self.assertNotIn("Альфа",used["answer"])
        self.assertIn("территорию",self.ask("Евроинс покрывает любой внутренний рейс России?")["answer"])
        self.assertIn("Калькулятор не переводит",self.ask("А в какой валюте выплата Евроинса, можно перевести в рубли?")["answer"])
        self.assertIn("не подтверждена",self.ask("Можно посчитать страховую выплату за потерю багажа?")["answer"])

    def test_exact_demo_amounts_after_price_detour_and_in_standalone_claim(self):
        turns = history("Какие страховки есть в демо и сколько стоит каждая в рублях?",
                        "А какая из них дешевле?")
        comparison = self.ask("Я про выплату, а не про цену: сколько по ним за задержку ровно 240 минут, если остальные условия выполнены?",turns)
        self.assertEqual({("ALFA-SR","RUB",0),("EVRO-SR","EUR",50)},
                         {(c["product_id"],c["currency"],c["amount"]) for c in comparison["claim_result"]["calculations"]})
        below = self.ask("По Евроинсу задержка составила 239 минут. Какой учебный результат, если остальные условия выполнены?")
        self.assertEqual((239,0,"EUR"), (below["claim_result"]["delay_minutes"],
                                        below["claim_result"]["amount"],below["claim_result"]["currency"]))
        difference = self.ask("Чем отличается погодная оценка от фактического статуса рейса?")
        self.assertIn("возможные риски",difference["answer"])
        self.assertIn("Фактический статус",difference["answer"])

    def test_owned_weather_continuation_checks_the_snapshot(self):
        trip = self.qa.own_trip(0); client = self.qa.clients[0]
        weather = {"risk_level":"HIGH","title":"Высокий риск","source":"Open-Meteo","airports":[
            {"role":"Вылет","airport":"Шереметьево","metrics":{"visibility":10000}},
            {"role":"Прилёт","airport":"Сочи","metrics":{"visibility":380},
             "risk_factors":[{"key":"visibility","text":"Низкая видимость"}]}]}
        with patch.object(api,"flight_weather_advice",return_value=weather), patch.object(api,"gigachat_configured",return_value=True), patch.object(api,"gigachat_explain_with_tools",side_effect=api.GigaChatError("offline")) as provider:
            owned = client.get(f'/api/v2/trips/{trip["id"]}/weather').json()
            common=dict(trip_id=trip["id"],weather_visible=True,external_ai_consent=True)
            before=history("Почему на карточке моего рейса высокий погодный риск?")
            result=self.qa.post(client,"/api/v2/assistant",question="Это относится к вылету или прилёту?",history=before,
                                weather_snapshot_id=owned["snapshot_id"],**common)
            self.assertIn("прилёт",result["answer"])
            self.assertIn("380 м",result["answer"])
            self.assertNotIn("полис",result["answer"])
            before.extend(history("Это относится к вылету или прилёту?"))
            result=self.qa.post(client,"/api/v2/assistant",question="Значит, отмена уже подтверждена?",history=before,
                                weather_snapshot_id=owned["snapshot_id"],**common)
            self.assertIn("не подтверждает",result["answer"])
            missing=self.qa.post(client,"/api/v2/assistant",question="Значит, отмена уже подтверждена?",history=before,**common)
            self.assertIn("Обновите",missing["answer"]); self.assertEqual("provider_unavailable",missing["mode_reason"])
            self.assertEqual(provider.call_count,3)

    def test_open_product_question_still_uses_the_mocked_provider(self):
        with patch.object(server,"gigachat_configured",return_value=True), patch.object(server,"gigachat_explain_with_tools",
             return_value={"answer":"Страховая защита может снизить потери при подтверждённой длительной задержке.", "mode":"GIGACHAT"}) as provider:
            result = self.ask("Почему страховка может пригодиться в путешествии?")
        self.assertEqual("GIGACHAT",result["mode"])
        provider.assert_called_once()
