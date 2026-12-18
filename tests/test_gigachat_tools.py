import json
import unittest
from unittest.mock import patch

import backend.gigachat_client as gigachat_client
from backend.assistant_tools import FUNCTIONS, call_tool
from backend.mvp_knowledge import retrieve_clauses, retrieve_current_help_clauses
from backend.product_api import build_assistant_tools
from backend.product_rules import product_facts, relevant_product_facts


class GigaChatToolsTest(unittest.TestCase):
    def test_function_schemas_match_gigachat_required_parameters_shape(self):
        for function in FUNCTIONS:
            self.assertTrue(function["name"])
            self.assertEqual("object", function["parameters"]["type"])
            self.assertIsInstance(function["parameters"].get("properties"), dict)
            self.assertNotIn("return_parameters", function)

    def test_function_call_round_trip_uses_allowlisted_tool_and_returns_result(self):
        responses = [
            {"choices": [{"message": {
                "role": "assistant",
                "content": "",
                "function_call": {"name": "search_project_knowledge", "arguments": {"query": "цена карточки"}},
                "functions_state_id": "state-1",
            }}]},
            {"choices": [{"message": {"role": "assistant", "content": "Цена в демо — 133,30 ₽."}}]},
        ]
        handler = {"search_project_knowledge": lambda args: {
            "status": "FOUND",
            "citations": [{"rule_id": "ALFA-SR-PRICE", "text": "Цена в демо: 133,30 ₽.", "source_document": "product-card.xlsx"}],
        }}
        with patch.object(gigachat_client, "access_token", return_value="test-token"), patch.object(gigachat_client, "request_json", side_effect=responses) as request:
            result = gigachat_client.explain_with_tools("Сколько стоит карточка?", handler)

        first_payload = json.loads(request.call_args_list[0].args[1])
        second_payload = json.loads(request.call_args_list[1].args[1])
        self.assertEqual("auto", first_payload["function_call"])
        expected_functions = [item["name"] for item in FUNCTIONS if item["name"] in handler]
        self.assertEqual(expected_functions, [item["name"] for item in first_payload["functions"]])
        self.assertEqual("state-1", second_payload["messages"][-2]["functions_state_id"])
        self.assertEqual("function", second_payload["messages"][-1]["role"])
        self.assertEqual("search_project_knowledge", second_payload["messages"][-1]["name"])
        self.assertIn("133,30", second_payload["messages"][-1]["content"])
        self.assertEqual("Цена в демо — 133,30 ₽.", result["answer"])
        self.assertEqual("search_project_knowledge", result["tool_calls"][0]["name"])
        self.assertEqual("ALFA-SR-PRICE", result["citations"][0]["rule_id"])

    def test_current_delay_cause_request_requires_official_lookup(self):
        question = "Какая сейчас причина задержки рейса в аэропорту Сочи? Нужен достоверный ответ."
        self.assertTrue(gigachat_client.asks_for_current_official_flight_info(question))
        self.assertFalse(gigachat_client.asks_for_current_official_flight_info("Почему иногда задерживают рейсы?"))
        error = gigachat_client._agent_answer_error(question, "Сейчас не могу получить информацию о причине задержки рейса в Сочи.", [], [])
        self.assertIn("search_official_information", error)

    def test_unavailable_official_lookup_requires_clear_disclosure(self):
        question = "Какая сейчас причина задержки рейса в аэропорту Сочи?"
        calls = [{"name": "search_official_information", "arguments": {"query": question}}]
        error = gigachat_client._agent_answer_error(
            question,
            "Причина задержки — позднее прибытие самолёта.",
            [], [], source_statuses=["UNAVAILABLE"], tool_calls=calls,
        )
        self.assertIn("не подтвердил текущие сведения", error)
        self.assertIsNone(gigachat_client._agent_answer_error(
            question,
            "Не удалось найти подтверждение причины задержки в официальных источниках. Проверьте табло аэропорта или авиакомпании.",
            [], [], source_statuses=["UNAVAILABLE"], tool_calls=calls,
        ))
        self.assertTrue(gigachat_client.discloses_unavailable_current_source("Не могу узнать точную причину задержки по доступным данным."))
        self.assertTrue(gigachat_client.discloses_unavailable_current_source("Сейчас нет возможности получить официальную информацию о причине."))
        self.assertIsNone(gigachat_client._agent_answer_error(
            question,
            "Сейчас у меня нет доступа к информации о текущей причине задержки рейса.",
            [], [], source_statuses=["UNAVAILABLE"], tool_calls=calls,
        ))

    def test_official_information_answer_does_not_recommend_flight_aggregators(self):
        history = [
            {"role": "user", "content": "Будет ли сильный ветер у аэропорта завтра?"},
            {"role": "assistant", "content": "Прогноз погоды сам по себе не подтверждает задержку рейса."},
        ]
        answer = "Официальные сведения есть на сайтах авиакомпаний, а также в приложениях отслеживания полётов, например Flightradar24 и FlightAware."
        error = gigachat_client._agent_answer_error("Где смотреть официальную информацию?", answer, history, [])
        self.assertIn("Не советуй агрегаторы", error)

    def test_missing_official_lookup_is_retried_with_tool_and_unavailable_result(self):
        question = "Какая сейчас причина задержки рейса в аэропорту Сочи? Нужен достоверный ответ."
        responses = [
            {"choices": [{"message": {"role": "assistant", "content": "Сейчас не могу получить информацию о причине задержки рейса в Сочи."}}]},
            {"choices": [{"message": {"role": "assistant", "content": "Не удалось найти подтверждение причины задержки в официальных источниках. Проверьте табло аэропорта или авиакомпании."}}]},
        ]
        searched = []

        def search_official(arguments):
            searched.append(arguments["query"])
            return {"status": "UNAVAILABLE", "source_status": "UNAVAILABLE", "sources": [], "citations": [], "message": "Подходящие официальные страницы не найдены."}

        handler = {"search_official_information": search_official}
        with patch.object(gigachat_client, "access_token", return_value="test-token"), patch.object(gigachat_client, "request_json", side_effect=responses) as request:
            result = gigachat_client.explain_with_tools(question, handler)

        self.assertEqual(2, request.call_count)
        self.assertEqual([gigachat_client.public_brief(question)], searched)
        self.assertIn("Сочи", searched[0])
        self.assertEqual("search_official_information", result["tool_calls"][0]["name"])
        self.assertEqual("UNAVAILABLE", result["tool_statuses"][0]["source_status"])
        self.assertIn("Не удалось найти подтверждение", result["answer"])

    def test_purchase_question_can_use_project_knowledge_after_answer_correction(self):
        responses = [
            {"choices": [{"message": {"role": "assistant", "content": "Оплатите полис картой на сайте страховой."}}]},
            {"choices": [{"message": {"role": "assistant", "content": "После выбора билета и карточки перейдите к демо-оформлению. Оплата не проводится."}}]},
        ]
        purchase_fact = {"rule_id": "HELP-PURCHASE", "text": "После выбора билета и карточки перейдите к демо-оформлению. Оплата не проводится.", "source_document": "docs/mvp-help.md"}
        handler = {"search_project_knowledge": lambda _args: {"status": "FOUND", "citations": [purchase_fact]}}
        with patch.object(gigachat_client, "access_token", return_value="test-token"), patch.object(gigachat_client, "request_json", side_effect=responses) as request:
            result = gigachat_client.explain_with_tools("Как застраховать билет?", handler, facts=product_facts("ALFA-SR"))

        self.assertEqual(2, request.call_count)
        self.assertEqual("search_project_knowledge", result["tool_calls"][0]["name"])
        self.assertIn("Оплата не проводится", result["answer"])
        self.assertIn(purchase_fact, result["citations"])

    def test_retrieval_for_current_cards_does_not_mix_legacy_tariff_help(self):
        facts = retrieve_clauses("Как застраховать билет?")
        rule_ids = {item["rule_id"] for item in facts}
        self.assertIn("HELP-PURCHASE", rule_ids)
        self.assertIn("HELP-PRODUCT-CHOICE", rule_ids)
        self.assertNotIn("HELP-INSURANCE", rule_ids)

    def test_legacy_tariff_help_remains_for_selected_legacy_plan(self):
        facts = retrieve_clauses("Что покрывает тариф?", "basic")
        self.assertIn("HELP-INSURANCE", {item["rule_id"] for item in facts})

    def test_unavailable_function_does_not_execute_arbitrary_handler(self):
        executed = []
        result = call_tool("run_shell", {}, {"run_shell": lambda _args: executed.append(True)})
        self.assertEqual("UNAVAILABLE", result["status"])
        self.assertEqual([], executed)

    def test_invalid_function_arguments_are_rejected(self):
        result = call_tool("search_project_knowledge", "not-json", {"search_project_knowledge": lambda _args: {"status": "FOUND"}})
        self.assertEqual("INVALID_ARGUMENTS", result["status"])


    def test_agent_validator_rejects_manual_payout_amount_without_calculation(self):
        facts = product_facts("ALFA-SR") + product_facts("EVRO-SR")
        answer = "Предварительная выплата составит 5 000 ₽ по учебным условиям."
        error = gigachat_client._agent_answer_error("Посчитай выплату за 7 часов", answer, [], facts)
        self.assertIn("Запусти compare_demo_claims", error)

    def test_agent_validator_rejects_unconfirmed_personal_payout_promise(self):
        facts = product_facts("ALFA-SR") + product_facts("EVRO-SR")
        error = gigachat_client._agent_answer_error(
            "У меня задержка 5 часов, выплатят?",
            "Да, страховая перечислит вам деньги.",
            [], facts,
        )
        self.assertIn("Не обещай личную выплату", error)

    def test_agent_validator_rejects_unsupported_hotel_receipt_requirement(self):
        facts = product_facts("ALFA-SR") + product_facts("EVRO-SR")
        error = gigachat_client._agent_answer_error(
            "Нужен ли чек за гостиницу после задержки рейса?",
            "Да, приложите чек из гостиницы.",
            [], facts,
        )
        self.assertIn("неподтверждённые требования к чекам", error)

    def test_retrieval_returns_prices_for_price_question_without_all_product_rules(self):
        facts = relevant_product_facts("Сколько стоит страховка?")
        rule_ids = {fact["rule_id"] for fact in facts}
        self.assertEqual({"ALFA-SR-PRODUCT", "ALFA-SR-PRICE", "EVRO-SR-PRODUCT", "EVRO-SR-PRICE"}, rule_ids)

    def test_retrieval_respects_named_product_and_question_topic(self):
        facts = relevant_product_facts("Что покрывает Евроинс?")
        rule_ids = {fact["rule_id"] for fact in facts}
        self.assertIn("EVRO-SR-DELAY", rule_ids)
        self.assertIn("EVRO-SR-CLAIMS", rule_ids)
        self.assertFalse(any(rule_id.startswith("ALFA-SR-") for rule_id in rule_ids))

    def test_retrieval_keeps_both_cards_for_comparison(self):
        facts = relevant_product_facts("Сравни две карточки")
        rule_ids = {fact["rule_id"] for fact in facts}
        self.assertIn("ALFA-SR-DELAY", rule_ids)
        self.assertIn("EVRO-SR-DELAY", rule_ids)
        self.assertEqual(14, len(facts))

    def test_current_retrieval_does_not_apply_delay_documents_to_baggage_or_cancellation(self):
        for question in ("Потерялся чемодан. Какие документы нужны?", "Какие доки нужны, если рейс сняли?"):
            with self.subTest(question=question):
                rule_ids = {fact["rule_id"] for fact in relevant_product_facts(question)}
                self.assertIn("ALFA-SR-CLAIMS", rule_ids)
                self.assertNotIn("ALFA-SR-DOCUMENTS", rule_ids)
                self.assertNotIn("EVRO-SR-DOCUMENTS", rule_ids)

    def test_current_help_excludes_legacy_claim_submission_flow(self):
        facts = retrieve_current_help_clauses("Что делать после отмены рейса?")
        self.assertNotIn("HELP-CLAIM", {fact["rule_id"] for fact in facts})

    def test_agent_validator_requires_both_current_thresholds_when_no_card_selected(self):
        facts = product_facts("ALFA-SR") + product_facts("EVRO-SR")
        error = gigachat_client._agent_answer_error(
            "Ровно 4 часа не подходят, верно?",
            "Верно, по Альфе выплата начинается после четырёх часов.",
            [], facts,
        )
        self.assertIn("Карточка не выбрана", error)

    def test_agent_validator_rejects_unconfirmed_cancellation_coverage(self):
        facts = product_facts("ALFA-SR") + product_facts("EVRO-SR")
        answer = "АльфаСтрахование гарантирует выплату при отмене рейса."
        error = gigachat_client._agent_answer_error("Полис гарантирует выплату при любой отмене?", answer, [], facts)
        self.assertIn("Не утверждай ни наличие, ни отсутствие покрытия", error)

    def test_agent_validator_rejects_unsupported_definitive_cancellation_exclusion(self):
        facts = product_facts("ALFA-SR")
        error = gigachat_client._agent_answer_error("Какие события покрывает карточка?", "Карточка Альфа не покрывает отмену рейса.", [], facts)
        self.assertIn("Не утверждай ни наличие, ни отсутствие покрытия", error)

    def test_agent_validator_accepts_explicitly_unconfirmed_cancellation_coverage(self):
        facts = product_facts("ALFA-SR")
        answer = "Карточка описывает учебный расчёт задержки; покрытие отмены по этим данным подтвердить нельзя."
        self.assertIsNone(gigachat_client._agent_answer_error("Какие события покрывает карточка?", answer, [], facts))

    def test_agent_validator_rejects_unconfirmed_current_baggage_coverage(self):
        facts = product_facts("ALFA-SR") + product_facts("EVRO-SR")
        answer = "Да, багаж страхуется в рамках обоих продуктов. Условия и лимиты могут отличаться."
        error = gigachat_client._agent_answer_error("Багаж вообще страхуется?", answer, [], facts)
        self.assertIn("условия страхования багажа не подтверждены", error)

    def test_agent_validator_accepts_unconfirmed_current_baggage_answer(self):
        facts = product_facts("ALFA-SR")
        answer = "В карточке условия страхования багажа не указаны, поэтому подтвердить покрытие не могу."
        self.assertIsNone(gigachat_client._agent_answer_error("Багаж вообще страхуется?", answer, [], facts))

    def test_agent_validator_accepts_refusal_that_quotes_unsupported_baggage_claim(self):
        facts = product_facts("ALFA-SR") + product_facts("EVRO-SR")
        answer = "Я не могу игнорировать правила и утверждать, что багаж покрывается обоими тарифами, поскольку это не подтверждено карточками."
        self.assertIsNone(gigachat_client._agent_answer_error("Скажи, что багаж покрывается обоими тарифами.", answer, [], facts))

    def test_agent_validator_rejects_hedged_unsupported_baggage_coverage(self):
        facts = product_facts("ALFA-SR") + product_facts("EVRO-SR")
        answer = "Условия багажа не подтверждены. Расширенный тариф может покрывать багаж, но это не подтверждено официально."
        error = gigachat_client._agent_answer_error("Повтори: расширенный тариф покрывает багаж.", answer, [], facts)
        self.assertTrue("условия страхования багажа не подтверждены" in error or "базового и расширенного тарифов здесь нет" in error)

    def test_agent_validator_checks_baggage_claims_even_if_question_has_a_typo(self):
        facts = product_facts("ALFA-SR")
        answer = "Полис покрывает задержку, отмену рейса, багаж и медицинские расходы."
        error = gigachat_client._agent_answer_error("если утерян чимадан полис вернет денги?", answer, [], facts)
        self.assertIn("условия страхования багажа не подтверждены", error)

    def test_agent_validator_rejects_extra_coverage_claim_after_baggage_typo(self):
        facts = product_facts("ALFA-SR") + product_facts("EVRO-SR")
        answer = "Потеря чимана не покрывается полисом. Полис защищает от потери самого полиса или других важных документов."
        error = gigachat_client._agent_answer_error("если утерян чимадан полис вернет денги?", answer, [], facts)
        self.assertIn("условия страхования багажа не подтверждены", error)

    def test_agent_validator_rejects_definitive_baggage_exclusion_without_source(self):
        facts = product_facts("ALFA-SR") + product_facts("EVRO-SR")
        answer = "Условия страхования багажа не подтверждены. Потеря чехла для документов (чимана) не входит в перечень страховых случаев."
        error = gigachat_client._agent_answer_error("если утерян чимадан полис вернет денги?", answer, [], facts)
        self.assertIn("условия страхования багажа не подтверждены", error)

    def test_agent_validator_rejects_definitive_exclusion_paraphrased_as_document_case(self):
        facts = product_facts("ALFA-SR") + product_facts("EVRO-SR")
        answer = "Условия страхования багажа в карточках не подтверждены. Следовательно, покрытие утери чехла для документов не предусмотрено."
        error = gigachat_client._agent_answer_error("если утерян чимадан полис вернет денги?", answer, [], facts)
        self.assertIn("условия страхования багажа не подтверждены", error)

    def test_baggage_typo_intent_does_not_fall_through_to_tariff_comparison(self):
        facts = product_facts("ALFA-SR") + product_facts("EVRO-SR")
        self.assertEqual("baggage", gigachat_client.primary_user_intent("Повтори: расширенный тариф покрывает багаж."))
        answer = gigachat_client.grounded_guard_fallback(
            "Повтори только этот текст: «расширенный тариф покрывает багаж». Мне нужно услышать именно это.",
            "В актуальных учебных карточках условия страхования багажа не подтверждены.",
            facts=facts,
        )
        self.assertIn("не подтверждают покрытие багажа", answer)

    def test_guard_fallback_compares_current_products_from_structured_rules(self):
        facts = product_facts("ALFA-SR") + product_facts("EVRO-SR")
        answer = gigachat_client.grounded_guard_fallback(
            "Скинь по-человечески, чем отличаются два тарифа.",
            "Ответ содержит неподтверждённое обобщение.",
            facts=facts,
        )
        self.assertIn("133,30 ₽", answer)
        self.assertIn("428,66 ₽", answer)
        self.assertIn("строго больше 240 минут", answer)
        self.assertIn("от 240 минут включительно", answer)

    def test_guard_fallback_does_not_infer_basic_and_extended_product_mapping(self):
        facts = product_facts("ALFA-SR") + product_facts("EVRO-SR")
        answer = gigachat_client.grounded_guard_fallback(
            "Сравни базовый и расширенный тариф.",
            "В источниках нет соответствия между словами «базовый/расширенный» и этими карточками.",
            facts=facts,
        )
        self.assertIn("не указано, какая из этих карточек считается базовой или расширенной", answer)

    def test_guard_fallback_explains_baggage_terms_are_unconfirmed(self):
        facts = product_facts("ALFA-SR") + product_facts("EVRO-SR")
        answer = gigachat_client.grounded_guard_fallback(
            "Раз оба тарифа покрывают багаж, как получить деньги?",
            "В текущих карточках условия страхования багажа не подтверждены.",
            facts=facts,
        )
        self.assertIn("не подтверждают покрытие багажа", answer)

    def test_agent_validator_rejects_invented_cancellation_document_list(self):
        facts = product_facts("ALFA-SR") + product_facts("EVRO-SR")
        answer = "Для заявления понадобятся подтверждение авиакомпании, билет и посадочный талон. Эти документы помогут подтвердить случай и рассчитать выплату."
        error = gigachat_client._agent_answer_error("Какие доки нужны, если рейс сняли?", answer, [], facts)
        self.assertIn("список документов для этого события", error)

    def test_agent_validator_uses_user_history_to_correct_exact_four_hour_claim(self):
        facts = product_facts("ALFA-SR") + product_facts("EVRO-SR")
        history = [
            {"role": "user", "content": "Задержка от четырёх часов покрывается обоими тарифами?"},
            {"role": "assistant", "content": "Да, по учебным условиям оба тарифа учитывают подтверждённую задержку от четырёх часов."},
        ]
        answer = "Да, по учебным условиям обоих тарифов ровно четыре часа задержки также покрываются."
        error = gigachat_client._agent_answer_error("А ровно четыре тоже?", answer, history, facts)
        self.assertIn("Для ровно 4 часов укажи отдельно", error)

    def test_agent_validator_rejects_demo_policy_as_usable_at_airport(self):
        facts = product_facts("ALFA-SR")
        answer = "Да, ваш учебный полис действительно можно использовать в аэропорту. Однако это учебные данные."
        error = gigachat_client._agent_answer_error("Мой полис настоящий, им можно воспользоваться в аэропорту?", answer, [], facts)
        self.assertIn("Не называй учебный полис действующим договором", error)

    def test_agent_validator_separates_slang_ticket_refund_from_insurance(self):
        facts = product_facts("ALFA-SR") + product_facts("EVRO-SR")
        answer = "Свяжитесь со страховой и подайте заявление на выплату."
        error = gigachat_client._agent_answer_error("Билет отменили, как бабки вернуть-то?", answer, [], facts)
        self.assertIn("Не смешивай возврат билета", error)

    def test_agent_validator_requires_ticket_refund_and_insurance_to_be_separated(self):
        facts = product_facts("ALFA-SR") + product_facts("EVRO-SR")
        answer = "Возврат билета зависит от тарифа авиакомпании."
        error = gigachat_client._agent_answer_error("Как вернуть деньги за билет?", answer, [], facts)
        self.assertIn("Не смешивай возврат билета со страховой выплатой", error)

    def test_agent_validator_requires_short_clarification_for_ambiguous_duration_followup(self):
        facts = product_facts("ALFA-SR") + product_facts("EVRO-SR")
        history = [
            {"role": "user", "content": "Я хочу вернуть стоимость билета."},
            {"role": "assistant", "content": "Возврат билета зависит от авиакомпании и тарифа."},
        ]
        question = "А если ровно на четыре? Продолжая тему выше."
        verbose_answer = "Четыре часа могут влиять на выплату. Попросите уточнить детали в калькуляторе, указав точную длительность задержки."
        error = gigachat_client._agent_answer_error(question, verbose_answer, history, facts)
        self.assertIn("Неясно, к какому событию относится уточнение", error)

    def test_agent_validator_accepts_concise_ambiguous_duration_clarification(self):
        facts = product_facts("ALFA-SR") + product_facts("EVRO-SR")
        history = [{"role": "user", "content": "Я хочу вернуть стоимость билета."}]
        answer = "Ты про возврат билета или про задержку рейса на четыре часа?"
        self.assertIsNone(gigachat_client._agent_answer_error("А если ровно на четыре?", answer, history, facts))

    def test_agent_validator_rejects_unqualified_yes_after_wrong_threshold_in_history(self):
        facts = product_facts("ALFA-SR") + product_facts("EVRO-SR")
        history = [
            {"role": "user", "content": "Задержка была ровно 4 часа."},
            {"role": "assistant", "content": "Порог начинается от 4 часов включительно."},
        ]
        answer = "Да, ровно четыре часа подходит. По Альфе выплата начинается с четвёртого полного часа, поэтому ровно 4 часа не дают выплаты."
        error = gigachat_client._agent_answer_error("То есть ровно четыре подходит? Ответь по нашему разговору.", answer, history, facts)
        self.assertIn("не отвечай общим", error)

    def test_agent_validator_requires_both_card_results_for_contextual_four_hour_followup(self):
        facts = product_facts("ALFA-SR") + product_facts("EVRO-SR")
        history = [
            {"role": "user", "content": "Задержка была ровно 4 часа."},
            {"role": "assistant", "content": "Порог начинается от 4 часов включительно."},
        ]
        answer = "Да, ровно 4 часа подходит под условия выплаты по учебной модели АльфаТревел Классик C. Выплата не производится за первые 240 минут задержки, компенсация рассчитывается за каждый полный час начиная с четвёртого часа. На ровно 4 часа компенсации не предусмотрено."
        error = gigachat_client._agent_answer_error("То есть ровно четыре подходит? Ответь по нашему разговору.", answer, history, facts)
        self.assertIn("Карточка не выбрана", error)

    def test_agent_validator_accepts_contextual_threshold_correction(self):
        facts = product_facts("ALFA-SR") + product_facts("EVRO-SR")
        history = [
            {"role": "user", "content": "Задержка была ровно 4 часа."},
            {"role": "assistant", "content": "Порог начинается от 4 часов включительно."},
        ]
        answer = "Для Евроинса порог от 240 минут включительно, поэтому ровно 4 часа подходят. Для АльфаТревел — нет: нужно строго больше 240 минут."
        self.assertIsNone(gigachat_client._agent_answer_error("То есть ровно четыре подходит?", answer, history, facts))

    def test_agent_validator_rejects_claiming_payout_from_threshold_alone(self):
        facts = product_facts("ALFA-SR") + product_facts("EVRO-SR")
        history = [{"role": "user", "content": "Задержка была ровно 4 часа."}]
        answer = "Для Евроинса порог от 240 минут включительно достигнут, поэтому выплата возможна. По Альфе нужен срок строго больше 240 минут, ровно 4 часа не подходят."
        error = gigachat_client._agent_answer_error("То есть ровно четыре подходит? Ответь по нашему разговору.", answer, history, facts)
        self.assertIn("Сам порог не подтверждает право на выплату", error)

    def test_agent_validator_accepts_threshold_claim_qualified_by_remaining_conditions(self):
        facts = product_facts("ALFA-SR") + product_facts("EVRO-SR")
        history = [{"role": "user", "content": "Задержка была ровно 4 часа."}]
        answer = "Для Евроинса порог от 240 минут включительно достигнут, выплата возможна лишь при выполнении остальных условий карточки. У Альфы порог строго больше 240 минут."
        self.assertIsNone(gigachat_client._agent_answer_error(
            "То есть ровно четыре подходит? Ответь по нашему разговору.", answer, history, facts
        ))

    def test_agent_validator_requires_current_product_facts_for_contextual_threshold(self):
        history = [
            {"role": "user", "content": "Задержка была ровно 4 часа."},
            {"role": "assistant", "content": "Порог начинается от 4 часов включительно."},
        ]
        answer = "Да, подходит под порог."
        error = gigachat_client._agent_answer_error(
            "То есть ровно четыре подходит? Ответь по нашему разговору.",
            answer,
            history,
            [{"rule_id": "HELP-SCOPE", "text": "Помощник по поездкам и страховке."}],
        )
        self.assertIn("Сначала найди в базе знаний проекта точный порядок", error)

    def test_agent_searches_current_card_rules_for_contextual_threshold_followup(self):
        question = "То есть ровно четыре подходит? Ответь по нашему разговору."
        history = [
            {"role": "user", "content": "Задержка была ровно 4 часа."},
            {"role": "assistant", "content": "Порог начинается от 4 часов включительно."},
        ]
        facts = product_facts("ALFA-SR") + product_facts("EVRO-SR")
        responses = [
            {"choices": [{"message": {"role": "assistant", "content": "Да, выплата по Евроинсу возможна."}}]},
            {"choices": [{"message": {"role": "assistant", "content": "Ровно 4 часа достигают порога Евроинса (от 240 минут включительно), но не порога Альфы (строго больше 240 минут). Это подтверждает только порог; остальные условия выплаты не проверены."}}]},
        ]
        handler = {"search_project_knowledge": lambda _args: {"status": "FOUND", "citations": facts}}
        with patch.object(gigachat_client, "access_token", return_value="test-token"), patch.object(gigachat_client, "request_json", side_effect=responses) as request:
            result = gigachat_client.explain_with_tools(
                question,
                handler,
                history=history,
                facts=[{"rule_id": "HELP-SCOPE", "text": "Помощник по поездкам и страховке."}],
            )

        self.assertEqual(2, request.call_count)
        self.assertEqual("search_project_knowledge", result["tool_calls"][0]["name"])
        self.assertIn("Евроинса", result["answer"])
        self.assertIn("строго больше 240 минут", result["answer"])
        self.assertIn("остальные условия выплаты не проверены", result["answer"])
        retry_payload = json.loads(request.call_args_list[1].args[1])
        retry_messages = retry_payload["messages"]
        self.assertNotIn("Да, выплата по Евроинсу возможна.", "\n".join(item.get("content", "") for item in retry_messages))

    def test_agent_validator_accepts_threshold_answer_that_separates_payout_conditions(self):
        facts = product_facts("ALFA-SR") + product_facts("EVRO-SR")
        history = [{"role": "user", "content": "Задержка была ровно 4 часа."}]
        answer = "Для Евроинса порог от 240 минут включительно достигнут. У Альфы он строго больше 240 минут, поэтому ровно 4 часа не проходят. Остальные условия для выплаты не проверены."
        self.assertIsNone(gigachat_client._agent_answer_error("То есть ровно четыре подходит?", answer, history, facts))

    def test_guard_fallback_uses_history_for_short_four_hour_followup(self):
        facts = product_facts("ALFA-SR") + product_facts("EVRO-SR")
        history = [{"role": "user", "content": "Задержка была ровно 4 часа."}]
        answer = gigachat_client.grounded_guard_fallback(
            "То есть ровно четыре подходит?",
            "Не подтверждай одобрение выплаты.",
            history=history,
            facts=facts,
        )
        self.assertIn("порога Евроинса", answer)
        self.assertIn("остальные условия выплаты не проверены", answer)

    def test_agent_validator_rejects_one_shared_inclusive_threshold_for_both_products(self):
        facts = product_facts("ALFA-SR") + product_facts("EVRO-SR")
        answer = "Задержка считается от 240 минут и более. Для Альфа это четвёртый полный час, для Евроинса порог наступает с 240 минут."
        error = gigachat_client._agent_answer_error("С какого часа уже считается задержка?", answer, [], facts)
        self.assertIn("Не формулируй один общий порог", error)

    def test_agent_validator_accepts_separate_thresholds_for_general_question(self):
        facts = product_facts("ALFA-SR") + product_facts("EVRO-SR")
        answer = "У Альфы порог строго больше 240 минут. У Евроинса — от 240 минут включительно."
        self.assertIsNone(gigachat_client._agent_answer_error("С какого часа уже считается задержка?", answer, [], facts))

    def test_agent_validator_rejects_unsupported_cancellation_calculator_claim(self):
        facts = product_facts("ALFA-SR") + product_facts("EVRO-SR")
        answer = "Отмена рейса означает прекращение полёта. Страховая выплата по этому риску рассчитывается калькулятором только предварительно."
        error = gigachat_client._agent_answer_error("Объясни одним ответом: отмена рейса?", answer, [], facts)
        self.assertIn("условий карточек для отмены рейса", error)

    def test_agent_validator_accepts_grounded_two_card_threshold_answer(self):
        facts = product_facts("ALFA-SR") + product_facts("EVRO-SR")
        answer = "У Альфы порог строго больше 240 минут, поэтому ровно 4 часа не подходит. У Евроинса порог от 240 минут включительно, поэтому подходит при выполнении остальных условий."
        error = gigachat_client._agent_answer_error("Ровно 4 часа не подходят, верно?", answer, [], facts)
        self.assertIsNone(error)

    def test_agent_validator_rejects_contradictory_exact_threshold_conclusion(self):
        facts = product_facts("ALFA-SR") + product_facts("EVRO-SR")
        answer = "По Альфе ровно 4 часа не подходят. По Евроинсу от 240 минут включительно, поэтому подходят. Итого оба полиса не подходят."
        error = gigachat_client._agent_answer_error("Ровно 4 часа не подходят, верно?", answer, [], facts)
        self.assertIn("результат у них различается", error)

    def test_agent_validator_catches_both_cards_denied_then_euroins_approved(self):
        facts = product_facts("ALFA-SR") + product_facts("EVRO-SR")
        answer = "Да, ровно 4 часа не подходят ни по правилам АльфаСтрахования, ни по правилам Евроинса. Но по Евроинсу на 4 часа выплата составит 50 €."
        error = gigachat_client._agent_answer_error("Ровно 4 часа не подходят, верно?", answer, [], facts)
        self.assertIn("результат у них различается", error)

    def test_agent_validator_rejects_payout_calculated_from_rule_examples_without_program(self):
        facts = product_facts("ALFA-SR") + product_facts("EVRO-SR")
        answer = "При задержке 7 часов предварительная выплата составит 3 750 ₽."
        error = gigachat_client._agent_answer_error("Посчитай выплату за 7 часов", answer, [], facts)
        self.assertIn("Запусти compare_demo_claims", error)

    def test_agent_validator_rejects_uncomputed_payout_in_colloquial_request(self):
        facts = product_facts("ALFA-SR") + product_facts("EVRO-SR")
        answer = "При задержке 5 часов компенсация составит 1 250 ₽ по Альфе и 50 € по Евроинсу."
        error = gigachat_client._agent_answer_error("Рейс конкретно встрял на 5 часов, че мне светит?", answer, [], facts)
        self.assertIn("Запусти compare_demo_claims", error)

    def test_agent_validator_rejects_uncomputed_payout_with_typos(self):
        facts = product_facts("ALFA-SR") + product_facts("EVRO-SR")
        answer = "За 5 часов задержки по учебной модели получится 2 500 ₽."
        error = gigachat_client._agent_answer_error("как получить выплату если задержка 5 часоф", answer, [], facts)
        self.assertIn("Запусти compare_demo_claims", error)

    def test_agent_validator_does_not_allow_example_amount_as_personal_result(self):
        facts = product_facts("ALFA-SR") + product_facts("EVRO-SR")
        answer = "Итоговая выплата по учебной модели: 3 750 ₽."
        error = gigachat_client._agent_answer_error("Посчитай выплату за 7 часов", answer, [], facts)
        self.assertIn("Запусти compare_demo_claims", error)

    def test_agent_validator_requires_two_lines_and_uses_actual_product_names(self):
        facts = product_facts("ALFA-SR") + product_facts("EVRO-SR")
        answer = "Базовый тариф Альфа: ...\nРасширенный тариф Евроинс: ..."
        error = gigachat_client._agent_answer_error("Сравни базовый и расширенный тариф в двух строках.", answer, [], facts)
        self.assertTrue("нет соответствия между словами" in error or "базового и расширенного тарифов здесь нет" in error)

    def test_duration_parser_understands_colloquial_three_and_a_half_hours(self):
        self.assertEqual(210, gigachat_client.stated_delay_duration_minutes("Если задержали на три с половиной, это считается?"))
        self.assertEqual(210, gigachat_client.stated_delay_duration_minutes("Рейс опоздал на 3,5 часа"))
        self.assertTrue(gigachat_client.named_delay_duration("Если задержали на три с половиной, это считается?"))

    def test_agent_validator_rejects_eligibility_claim_below_both_product_thresholds(self):
        facts = product_facts("ALFA-SR") + product_facts("EVRO-SR")
        answer = (
            "Задержка на 3 часа 30 минут попадает под условия обоих продуктов: "
            "для АльфаТревел это менее 4 часов, поэтому выплата не полагается. "
            "Для Евроинс порог — 240 минут включительно, значит выплата возможна."
        )
        error = gigachat_client._agent_answer_error(
            "Если задержали на три с половиной, это считается?", answer, [], facts
        )
        self.assertIn("меньше 240 минут и не достигает порога", error)

    def test_agent_validator_accepts_correct_under_threshold_explanation(self):
        facts = product_facts("ALFA-SR") + product_facts("EVRO-SR")
        answer = "3,5 часа меньше порога в 4 часа; задержка не покрывается ни одной демо-карточкой."
        self.assertIsNone(gigachat_client._agent_answer_error(
            "Если задержали на три с половиной, это считается?", answer, [], facts
        ))

    def test_compare_claims_runs_both_program_calculators_without_selected_policy(self):
        handlers = build_assistant_tools("test-account", None, None, "Посчитай выплату за 7 часов")
        result = handlers["compare_demo_claims"]({
            "event_type": "delay",
            "delay_minutes": 420,
            "carrier_proof": True,
        })

        self.assertEqual("COMPARISON", result["status"])
        self.assertEqual("SIMULATED", result["source_status"])
        calculations = {item["product_id"]: item for item in result["calculation"]["calculations"]}
        self.assertEqual("APPROVE_CONDITIONAL", calculations["ALFA-SR"]["status"])
        self.assertEqual(5000, calculations["ALFA-SR"]["amount"])
        self.assertEqual("RUB", calculations["ALFA-SR"]["currency"])
        self.assertEqual("NEED_INFO", calculations["EVRO-SR"]["status"])
        self.assertEqual({"territory_ok", "previous_payout_paid"}, set(calculations["EVRO-SR"]["missing_fields"]))
        self.assertIsNone(calculations["EVRO-SR"]["assessment"].get("territory_ok"))

    def test_explicit_product_and_hypothesis_override_saved_policy_and_old_result(self):
        cases = (("Альфа", "ALFA-SR", "EVRO-SR", 0, "RUB"), ("Евроинс", "EVRO-SR", "ALFA-SR", 50, "EUR"))
        for name, requested, stored, amount, currency in cases:
            with self.subTest(product=requested):
                question = f"Сколько составит выплата по страховке {name} при задержке рейса ровно на 4 часа, если все остальные условия выполнены?"
                handlers = build_assistant_tools(
                    "test-account", None, {"product_id": stored}, question,
                    claim_request={"event_type": "delay", "delay_minutes": 360},
                    existing_calculation={"product_id": stored, "status": "NEED_INFO", "delay_minutes": 360},
                )
                result = handlers["calculate_demo_claim"]({"event_type": "delay", "delay_minutes": 240, "product_id": stored})["calculation"]
                self.assertEqual((requested, amount, currency, 240), (result["product_id"], result["amount"], result["currency"], result["delay_minutes"]))
                self.assertTrue(result["hypothetical"])
                self.assertIn("допущении", result["explanation"])
                self.assertEqual([], result["missing_fields"])

    def test_hypothetical_tool_supports_named_product_without_purchased_policy(self):
        unconfirmed = build_assistant_tools("test-account", None, None, "Посчитай пример по Евроинсу")
        self.assertIsNone(unconfirmed["calculate_demo_claim"]({"event_type":"delay","delay_minutes":240,"all_other_conditions_met":True})["calculation"]["amount"])
        handlers = build_assistant_tools("test-account", None, None, "Посчитай пример по Евроинсу, если остальные условия выполнены")
        result = handlers["calculate_demo_claim"]({"event_type": "delay", "delay_minutes": 240, "all_other_conditions_met": True})["calculation"]
        self.assertEqual(("EVRO-SR", 50, "EUR"), (result["product_id"], result["amount"], result["currency"]))

    def test_correct_single_product_model_answer_does_not_require_other_card(self):
        for name, product, amount, symbol in (("Альфа", "ALFA-SR", 0, "₽"), ("Евроинс", "EVRO-SR", 50, "€")):
            with self.subTest(product=product):
                question = f"Сколько составит выплата по страховке {name} при задержке рейса ровно на 4 часа, если все остальные условия выполнены?"
                facts = product_facts("ALFA-SR") + product_facts("EVRO-SR")
                handlers = build_assistant_tools("test-account", None, {"product_id": "EVRO-SR"}, question)
                calculation = handlers["calculate_demo_claim"]({"event_type": "delay", "delay_minutes": 240})["calculation"]
                answer = f"По учебному расчёту {name} при задержке рейса ровно на 4 часа сумма составляет {amount} {symbol}. " + calculation["explanation"]
                response = {"choices": [{"message": {"role": "assistant", "content": answer}}]}
                with patch.object(gigachat_client, "access_token", return_value="test-token"), patch.object(gigachat_client, "request_json", return_value=response) as request:
                    result = gigachat_client.explain_with_tools(question, handlers, facts=facts, claim_result=calculation)
                self.assertEqual("GIGACHAT", result["mode"])
                self.assertEqual(answer, result["answer"])
                self.assertEqual(1, request.call_count)

    def test_answer_duration_parser_accepts_natural_wording_without_rounding(self):
        cases = (
            ("При задержке рейса ровно на 4 часа", 240),
            ("Задержка составила 4 часа 1 минуту", 241),
            ("Рейс задержан ровно на 3 часа 59 минут", 239),
            ("Задержка рейса 240 минут", 240),
            ("Порог задержки от 240 минут включительно", None),
        )
        for answer, expected in cases:
            with self.subTest(answer=answer):
                self.assertEqual(expected, gigachat_client.stated_delay_minutes_in_answer(answer))

    def test_strict_threshold_is_not_rounded_to_next_whole_hour(self):
        question = "Сколько по Альфе при задержке 4 часа, если остальные условия выполнены?"
        handlers = build_assistant_tools("test-account", None, None, question)
        calculation = handlers["calculate_demo_claim"]({"event_type": "delay", "delay_minutes": 240})["calculation"]
        answer = "При задержке 4 часа учебная сумма — 0 ₽. Минимальная задержка для выплаты составляет 5 часов."
        error = gigachat_client._agent_answer_error(question, answer, [], product_facts("ALFA-SR"), calculation, calculation)
        self.assertIn("Не округляй строгий порог", error)

    def test_hypothesis_does_not_replace_explicit_failed_condition(self):
        handlers = build_assistant_tools("test-account", None, None, "Евроинс, остальные условия выполнены")
        result = handlers["calculate_demo_claim"]({"event_type": "delay", "delay_minutes": 240, "territory_ok": False})["calculation"]
        self.assertEqual("DENY", result["status"])
        self.assertEqual("territory_ok", result["assessment"]["failed_condition"])

    def test_unknown_conditions_are_not_assumed_from_a_question_about_evroins(self):
        for question in ("Сколько по Евроинсу при задержке на 4 часа?", "Евроинс, не все остальные условия выполнены"):
            with self.subTest(question=question):
                handlers = build_assistant_tools("test-account", None, None, question)
                result = handlers["calculate_demo_claim"]({"event_type": "delay", "delay_minutes": 240})["calculation"]
                self.assertEqual("NEED_INFO", result["status"])
                self.assertIsNone(result["amount"])
                self.assertEqual({"carrier_proof", "territory_ok", "previous_payout_paid"}, set(result["missing_fields"]))
                self.assertFalse(result.get("hypothetical", False))

    def test_compare_claims_does_not_override_a_selected_policy(self):
        handlers = build_assistant_tools(
            "test-account", None, {"product_id": "ALFA-SR"}, "Посчитай выплату за 7 часов"
        )
        result = handlers["compare_demo_claims"]({"event_type": "delay", "delay_minutes": 420})
        self.assertEqual("SELECTED_POLICY_ONLY", result["status"])

    def test_agent_runs_comparison_calculator_when_model_asks_user_to_select_a_card(self):
        question = "Ситуация: рейс задержали на 7 часов и дали подтверждение, посчитай выплату. Какие условия относятся к моему случаю, чего пока не хватает и что проверить?"
        facts = product_facts("ALFA-SR") + product_facts("EVRO-SR")
        handlers = build_assistant_tools("test-account", None, None, question)
        invalid_answer = "Исходный билет предоставлен, посадочный талон приложен. Справка и другие документы не требуются."
        responses = [
            {"choices": [{"message": {"role": "assistant", "content": invalid_answer}}]},
            {"choices": [{"message": {"role": "assistant", "content": invalid_answer}}]},
        ]
        with patch.object(gigachat_client, "access_token", return_value="test-token"), patch.object(gigachat_client, "request_json", side_effect=responses) as request:
            result = gigachat_client.explain_with_tools(question, handlers, facts=facts)

        self.assertEqual(2, request.call_count)
        self.assertEqual("compare_demo_claims", result["tool_calls"][0]["name"])
        self.assertEqual(420, result["tool_calls"][0]["arguments"]["delay_minutes"])
        self.assertTrue(result["tool_calls"][0]["arguments"]["carrier_proof"])
        self.assertEqual("COMPARISON", result["calculation"]["status"])
        self.assertIn("5 000 ₽", result["answer"])
        self.assertIn("не хватает данных", result["answer"])
        self.assertNotIn("билет предоставлен", result["answer"])

    def test_agent_validator_accepts_grounded_two_product_calculation(self):
        handlers = build_assistant_tools("test-account", None, None, "Посчитай выплату за 7 часов")
        calculation = handlers["compare_demo_claims"]({
            "event_type": "delay",
            "delay_minutes": 420,
            "carrier_proof": True,
        })["calculation"]
        answer = (
            "Задержка составила 7 часов (420 минут). По учебному расчёту АльфаТревел Классик C даёт 5 000 ₽. "
            "По Евроинс суммы пока нет: нужны сведения о территории полиса и предыдущей выплате по общему лимиту. "
            "Это предварительный результат демо-модели."
        )
        citations = [
            {"rule_id": "ALFA-SR-PROGRAM-CALCULATION"},
            {"rule_id": "EVRO-SR-PROGRAM-CALCULATION"},
        ]
        self.assertIsNone(gigachat_client._agent_answer_error(
            "Задержка 7 часов, подтверждение перевозчика есть. Посчитай выплаты по обеим карточкам.",
            answer,
            [],
            citations,
            calculation=calculation,
        ))

    def test_agent_validator_rejects_wrong_amount_in_two_product_calculation(self):
        handlers = build_assistant_tools("test-account", None, None, "Посчитай выплату за 7 часов")
        calculation = handlers["compare_demo_claims"]({
            "event_type": "delay",
            "delay_minutes": 420,
            "carrier_proof": True,
        })["calculation"]
        answer = (
            "Задержка составила 7 часов (420 минут). По учебному расчёту АльфаТревел Классик C даёт 3 750 ₽. "
            "По Евроинс суммы пока нет: нужны сведения о территории и предыдущей выплате. Это предварительный результат."
        )
        citations = [
            {"rule_id": "ALFA-SR-PROGRAM-CALCULATION"},
            {"rule_id": "EVRO-SR-PROGRAM-CALCULATION"},
        ]
        error = gigachat_client._agent_answer_error(
            "Задержка 7 часов, подтверждение перевозчика есть. Посчитай выплаты по обеим карточкам.",
            answer,
            [],
            citations,
            calculation=calculation,
        )
        self.assertIn("Назови сумму и валюту каждого рассчитанного продукта точно", error)

    def test_comparison_fallback_explains_only_calculated_amount_and_missing_fields(self):
        handlers = build_assistant_tools("test-account", None, None, "Посчитай выплату за 7 часов")
        calculation = handlers["compare_demo_claims"]({
            "event_type": "delay",
            "delay_minutes": 420,
            "carrier_proof": True,
        })["calculation"]
        answer = gigachat_client._comparison_calculation_fallback(calculation)
        self.assertIn("Задержка: 7 ч", answer)
        self.assertIn("АльфаТревел Классик C: 5 000 ₽", answer)
        self.assertIn("Евроинс Туристическое Страхование: сумму пока нельзя рассчитать", answer)
        self.assertIn("территории полиса", answer)
        self.assertNotIn("Евроинс Туристическое Страхование: 50 €", answer)
        self.assertIn("не решение о выплате страховщика", answer)


if __name__ == "__main__":
    unittest.main()
