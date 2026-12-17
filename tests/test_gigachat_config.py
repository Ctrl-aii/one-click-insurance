import json
import unittest
from unittest.mock import patch

from backend.gigachat_client import explain
from backend.gigachat_config import CHAT_GENERATION, SYSTEM_PROMPT, generation_parameters


class GigaChatConfigurationTest(unittest.TestCase):
    def test_request_uses_central_config_without_raw_dialogue(self):
        response = {"choices": [{"message": {"content": "Да, поясню подробнее."}}]}
        history = [
            {"role": "user", "content": "Кто ты?"},
            {"role": "assistant", "content": "Я помощник по поездкам."},
        ]
        with patch("backend.gigachat_client.access_token", return_value="token"), patch("backend.gigachat_client.request_json", return_value=response) as request:
            self.assertEqual(explain("подробнее", [{"rule_id": "HELP-SCOPE", "text": "Помощник проекта."}], history=history), "Да, поясню подробнее.")
        payload = json.loads(request.call_args.args[1])
        self.assertEqual(payload["top_p"], CHAT_GENERATION["top_p"])
        self.assertEqual(payload["repetition_penalty"], CHAT_GENERATION["repetition_penalty"])
        self.assertEqual(payload["max_tokens"], 160)
        self.assertNotIn("temperature", payload)
        self.assertEqual(payload["messages"][0]["content"], SYSTEM_PROMPT)
        self.assertEqual([m["role"] for m in payload["messages"]], ["system", "user"])
        self.assertNotIn(history[1]["content"], payload["messages"][1]["content"])

    def test_generation_budget_grows_with_request_complexity(self):
        short = generation_parameters("Порог задержки?", CHAT_GENERATION)
        ordinary = generation_parameters("Объясни, какие документы нужны при отмене рейса", CHAT_GENERATION)
        complex_request = generation_parameters("Сравни оба тарифа по пунктам и сделай таблицу", CHAT_GENERATION)
        self.assertLess(short["max_tokens"], ordinary["max_tokens"])
        self.assertLess(ordinary["max_tokens"], complex_request["max_tokens"])
        high_budget = generation_parameters("Разбери подробно все условия, перечисли документы и сравни варианты по пунктам", {"top_p": 0.85, "max_tokens": 1536, "repetition_penalty": 1.05})
        self.assertEqual(high_budget["max_tokens"], 1536)

    def test_system_prompt_forbids_inventing_specific_expense_documents(self):
        self.assertIn("не придумывай чеки, квитанции, выписки и другие примеры", SYSTEM_PROMPT)


if __name__ == "__main__":
    unittest.main()
