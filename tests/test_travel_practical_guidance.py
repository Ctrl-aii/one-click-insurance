"""Practical travel questions seen on the public demo, with offline provider."""
import json
from unittest import TestCase
from unittest.mock import patch

from backend import gigachat_client as giga, server
from backend.assistant_scope import safe_text, travel_guide
from tests import test_travel_assistant_contract as fixture


class TravelPracticalGuidance(TestCase):
    def setUp(self):
        self.qa=fixture.TravelAssistantContract()
        self.qa.setUp()
        self.addCleanup(self.qa.doCleanups)

    def ask(self,q,consent=True):
        return self.qa.post(self.qa.clients[0],"/api/mvp/assistant",question=q,external_ai_consent=consent)

    def test_five_confirmed_travel_questions_use_grounded_model_guidance(self):
        cases=(
            ("На табло аэропорта уже подтвердили перенос вылета. Как мне действовать?",
                ("новое время вылета","табло","где ждать посадку"),("укажите город",)),
            ("Вылет задержали. Чем потом подтвердить факт задержки для страховщика?",
                ("маршрутную квитанцию","посадочный талон","подтверждение задержки"),("сообщите продолжительность",)),
            ("Если метеосводка показывает метель, можно уже считать рейс отменённым?",
                ("не подтверждает задержку или отмену","табло"),("город назначения",)),
            ("Почему сильный боковой ветер иногда приводит к задержке рейсов?",
                ("боковой ветер","взлёте и посадке","погод"),("выплата","компенсац")),
            ("В погодном виджете указан риск. Где узнать, что происходит с рейсом на самом деле?",
                ("онлайн-табло","авиакомпании","плановым расписанием или прогнозом"),("страховое событие",)),
        )
        def transport(_url,data,_headers):
            payload=json.loads(data)
            self.assertNotIn("functions",payload)
            self.assertIn("практические шаги по поездке",payload["messages"][1]["content"])
            return {"choices":[{"message":{"content":'{"heading":2,"layout":"paragraphs","grouping":"separate"}'}}]}
        with patch.object(server,"gigachat_configured",return_value=True),patch.object(giga,"access_token",return_value="mock"),patch.object(
            giga,"request_json",side_effect=transport
        ) as model:
            for n,(q,must,avoid) in enumerate(cases,1):
                with self.subTest(case=n):
                    answer=self.ask(q)
                    self.assertEqual("provider_grounded_plan",answer["mode_reason"])
                    for term in must:
                        self.assertIn(term,answer["answer"].lower())
                    for term in avoid:
                        self.assertNotIn(term,answer["answer"].lower())
                    self.assertIsNone(answer["claim_result"])
            self.assertEqual(5,model.call_count)
            self.assertEqual("LOCAL",self.ask(cases[0][0],False)["mode"])
            self.assertEqual(5,model.call_count)

    def test_requests_to_fetch_a_specific_status_or_explain_a_snapshot_are_not_canned(self):
        for question in [
            "Проверь фактический статус рейса SU 123.",
            "Погода на моей карточке поездки высокая. Почему?",
            "Из-за метели мой рейс отменён?",
            "Какая сумма выплаты за задержку по Альфе?",
        ]:
            self.assertIsNone(travel_guide(safe_text(question)),question)
