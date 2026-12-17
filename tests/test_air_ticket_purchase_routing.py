"""Regression for the confirmed flight-ticket vs policy-intent mix-up."""
import json
from unittest import TestCase
from unittest.mock import patch

from backend import gigachat_client as giga, server
from backend.assistant_scope import navigation_reply, public_brief, safe_text
from tests import test_travel_assistant_contract as fixture


class AirTicketPurchaseRouting(TestCase):
    def setUp(self):
        self.qa = fixture.TravelAssistantContract()
        self.qa.setUp()
        self.addCleanup(self.qa.doCleanups)

    def ask(self, question, consent=True):
        return self.qa.post(self.qa.clients[0],"/api/mvp/assistant",question=question,external_ai_consent=consent)

    def test_first_steps_to_buy_airline_ticket_stay_in_flight_search(self):
        questions = [
            "Мне нужно купить билет на самолёт. С чего начать на сайте?",
            "Где купить авиабилет на вашем сайте?",
            "Нужно забронировать билет на рейс. Подскажите, что сделать первым.",
        ]
        def transport(_url,data,_headers):
            payload=json.loads(data)
            message=payload["messages"][-1]["content"]
            self.assertNotIn("functions",payload)
            self.assertIn("официальная навигация",message)
            self.assertIn("Найти билеты",message)
            self.assertNotIn("страхов",message.casefold())
            return {"choices":[{"message":{"content":'{"heading":1,"layout":"steps","grouping":"separate"}'}}]}
        with patch.object(server,"gigachat_configured",return_value=True), patch.object(giga,"access_token",return_value="test-only"), patch.object(
            giga,"request_json",side_effect=transport
        ) as provider:
            for q in questions:
                with self.subTest(q=q):
                    result=self.ask(q)
                    self.assertEqual("provider_grounded_plan",result["mode_reason"])
                    self.assertIn("«Найти билеты»",result["answer"])
                    self.assertNotIn("полис",result["answer"].casefold())
            self.assertEqual(3,provider.call_count)
            self.assertIn("Найти билеты",self.ask(questions[0],False)["answer"])
            self.assertEqual("LOCAL",self.ask("Мне нужно купить билет в кино. С чего начать?")["mode"])
            self.assertEqual(3,provider.call_count)

    def test_projection_distinguishes_air_ticket_from_policy_and_keeps_real_schedule_lookup(self):
        brief=public_brief("Где купить билет на самолёт из Москвы в Сочи завтра?")
        self.assertIn("поиск и покупка авиабилета",brief)
        self.assertNotIn("или полиса",brief)
        self.assertIn("Москва",brief)
        self.assertIsNone(navigation_reply(safe_text("Где купить билет на самолёт из Москвы в Сочи завтра?")))
        self.assertIsNone(navigation_reply(safe_text("Как оформить полис для авиабилета?")))
