"""Public product entry points with a mocked GigaChat HTTP transport."""
import json
from contextlib import ExitStack
from unittest import TestCase
from unittest.mock import patch

from backend import gigachat_client as giga, product_api as api, server
from tests.test_travel_assistant_contract import TravelAssistantContract as SharedFixture


class GigaChatFirstProduct(TestCase):
    def setUp(self):
        self.qa = SharedFixture()
        self.qa.setUp()
        self.addCleanup(self.qa.doCleanups)
        self.client = self.qa.clients[1]

    def guest(self, question, *, consent=True, history=()):
        return self.qa.post(self.client, "/api/mvp/assistant", question=question,
                            external_ai_consent=consent, history=list(history))

    def model(self, transport, *, configured=True):
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.object(api, "gigachat_configured", return_value=configured))
        stack.enter_context(patch.object(server, "gigachat_configured", return_value=configured))
        stack.enter_context(patch.object(giga, "access_token", return_value="test-transport-only"))
        return stack.enter_context(patch.object(giga, "request_json", side_effect=transport))

    @staticmethod
    def content(body):
        return {"choices":[{"message":{"content":body}}]}

    def test_navigation_prefers_verified_model_language_without_raw_chat(self):
        question = "Я впервые, подскажешь, где на сайте начать поиск авиабилетов?"
        previous = [{"role":"user","content":"Я упоминал сиреневую открытку."}]
        captured = []
        def send(_url, data, _headers):
            payload = json.loads(data)
            captured.append(payload)
            assert not payload.get("functions")
            assert question not in str(payload)
            assert "сиреневую" not in str(payload)
            self.assertIn("Найти билеты",payload["messages"][1]["content"])
            self.assertNotIn("Данные для компоновки",str(payload))
            return self.content("На главной задайте маршрут и дату; для поиска нажмите «Найти билеты».")
        provider = self.model(send)
        local = self.guest(question,consent=False,history=previous)
        provider.assert_not_called()
        result = self.guest(question,history=previous)
        self.assertEqual(("GIGACHAT","provider_prose"), (result["mode"],result["mode_reason"]))
        self.assertIn("задайте маршрут",result["answer"])
        self.assertNotEqual(local["answer"], result["answer"])
        self.assertIn("Найти билеты",result["answer"])
        provider.assert_called_once()
        self.assertEqual(2,len(captured[0]["messages"]))

    def test_consent_and_plain_off_topic_do_not_call_provider(self):
        provider = self.model(lambda *_: self.content("Я помогаю с авиапоездками и страховкой. Могу подсказать, как найти рейс."))
        self.assertEqual("LOCAL",self.guest("Как найти билет?",consent=False)["mode"])
        self.assertEqual("GIGACHAT",self.guest("Как приготовить кашу?")["mode"])
        self.assertNotIn("кашу", str(provider.call_args))
        self.assertIn("не отправляйте пароль",self.guest("Как восстановить свой пароль?")["answer"].lower())
        provider.assert_called_once()

    def test_wrong_answer_timeout_and_limit_fall_back_to_verified_guidance(self):
        q = "Как поменять города вылета и прилёта местами?"
        answer = self.guest(q,consent=False)["answer"]
        mock = self.model(lambda *_:self.content("Нажмите «Купить страховку»."))
        result = self.guest(q)
        self.assertEqual(("FALLBACK","validation",answer),(result["mode"],result["mode_reason"],result["answer"]))
        mock.side_effect = TimeoutError("mocked timeout")
        result = self.guest(q)
        self.assertEqual(("FALLBACK","provider_timeout",answer),(result["mode"],result["mode_reason"],result["answer"]))
        with patch.object(server.model_budget,"admit",return_value=False):
            result = self.guest(q)
        self.assertEqual(("FALLBACK","budget_limit",answer),(result["mode"],result["mode_reason"],result["answer"]))
        self.assertEqual(3,mock.call_count)

    def test_provider_cannot_substitute_new_amount_on_guest_or_owned_trip(self):
        q="Сколько выплатит Альфа за 360 минут задержки рейса, если все прочие условия выполнены?"
        trip=self.qa.own_trip(0)
        def send(_url,data,_headers):
            payload=json.loads(data)
            self.assertIn("3750",str(payload["messages"]))
            self.assertNotIn(trip["id"],str(payload))
            self.assertNotIn("qa-travel-0",str(payload))
            self.assertNotIn("Москва",str(payload))
            self.assertNotIn("calculate_demo_claim",[f["name"] for f in payload.get("functions",[])])
            return self.content("При задержке 360 минут по Альфе условный учебный результат составляет 4 750 ₽.")
        mock=self.model(send)
        first=self.guest(q)
        owned=self.qa.post(self.qa.clients[0],"/api/v2/assistant",question=q,trip_id=trip["id"],external_ai_consent=True)
        for result, calckey in [(first,"claim_result"),(owned,"calculation")]:
            calc=result[calckey]
            self.assertEqual(("FALLBACK","validation",3750,"RUB"),(result["mode"],result["mode_reason"],calc["amount"],calc["currency"]))
            self.assertNotIn("4 750",result["answer"])
        self.assertEqual(4,mock.call_count)

    def test_without_provider_configuration_no_call(self):
        provider=self.model(lambda *_:self.content("Не ожидается вызова."),configured=False)
        result=self.guest("Где на сайте выбрать дату вылета?")
        self.assertEqual("LOCAL",result["mode"])
        self.assertIn("Даты поездки",result["answer"])
        provider.assert_not_called()
