"""Public contract and data minimisation checks; no network, keys or account data."""
import json
import unittest
from unittest.mock import patch

from backend import assistant_scope as scope, gigachat_client as giga, product_api as api, server


class AssistantIntake(unittest.TestCase):
    def test_examples_are_local_and_answer_the_actual_question_on_each_entry(self):
        for question, needed in [
            ("а что ты умеешь", "авиарейс"), ("какие риски при жд поездке и от чего можно страховку оформить", "ЖД нельзя"),
            ("Помоги с сортировкой для страховки", "посторонней"),
            ("Где посмотреть все чаты?", "не выдаю"), ("Как сменить пароль?", "нет восстановления"),
        ]:
            for consent in [False, True]:
                with self.subTest(question=question, consent=consent), patch.object(server, "gigachat_explain_with_tools") as a, patch.object(api,"gigachat_explain_with_tools") as b, patch.object(server,"search_official") as web, patch.object(api,"resolve_place") as geo:
                    request=server.MvpAssistantRequest(question=question,external_ai_consent=consent)
                    results=[server.answer_mvp_question(request), server.answer_insurance_question(request),
                             api.flight_advice(api.FlightAdviceInput(question=question,external_ai_consent=consent,destination_id=123))]
                    for result in results:
                        self.assertEqual(result["mode"],"LOCAL")
                        self.assertIn(needed,result["answer"])
                        self.assertEqual(result["citations"],[])
                    a.assert_not_called(); b.assert_not_called(); web.assert_not_called(); geo.assert_not_called()

    def test_scoped_question_brief_is_fixed_vocabulary(self):
        text = scope.public_brief("Почему задержан рейс SU123 в Сочи 2026-12-22? Синтетическая заметка про лимонад")
        for value in ("задержка", "Сочи", "2026-12-22", "su123"):
            self.assertIn(value,text)
        self.assertNotIn("лимонад",text)

    def test_ordinary_model_transport_excludes_prior_messages_and_account_list(self):
        turns = [{"role":"user","content":"Моя учебная заметка про лимонад и багаж"},
                 {"role":"assistant","content":"Текст старого локального ответа"}]
        q = "А если багаж не приехал?"
        response={"choices":[{"message":{"content":"Покрытие багажа в текущих карточках не подтверждено."}}]}
        handlers = api.build_assistant_tools("",None,None,q)
        with patch.object(giga,"access_token",return_value="test"), patch.object(giga,"request_json",return_value=response) as transport:
            result = giga.explain_with_tools(q, handlers, turns)
        self.assertEqual(result["mode"],"GIGACHAT")
        packed = json.loads(transport.call_args.args[1])
        self.assertNotIn("find_my_trips",{t["name"] for t in packed["functions"]})
        self.assertEqual([m["role"] for m in packed["messages"]], ["system","user"])
        self.assertNotIn("лимонад",packed["messages"][1]["content"]); self.assertNotIn(turns[1]["content"],str(packed))

    def test_weather_facts_do_not_contain_operational_cache_metadata(self):
        weather = {"title":"Прогноз", "airports":[], "snapshot_id":"fixture-only", "debug":"never_send"}
        fact = api.selected_weather_fact(weather)
        self.assertIn("Прогноз",str(fact))
        self.assertNotIn("fixture-only",str(fact))
        self.assertNotIn("never_send",str(api._public_forecast(weather)))
