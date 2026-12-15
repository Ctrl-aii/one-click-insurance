import unittest

from backend.gigachat_client import _agent_answer_error, grounded_guard_fallback
from backend.product_rules import asks_for_insurance_benefit, current_product_context_facts, local_product_answer
from backend.server import MvpAssistantRequest, answer_mvp_question


class InsuranceBenefitTest(unittest.TestCase):
    def test_benefit_is_distinct_from_catalog(self):
        for question in ("Почему страховка полезна для моей поездки?", "Зачем нужна страховка?", "Чем полис помогает?"):
            self.assertTrue(asks_for_insurance_benefit(question))
        self.assertFalse(asks_for_insurance_benefit("Какие страховки есть?"))

    def test_local_answer_explains_benefit_for_selected_or_both_products(self):
        for products in (["ALFA-SR"], ["EVRO-SR"], ["ALFA-SR", "EVRO-SR"]):
            answer = local_product_answer(products, "Почему страховка полезна?")
            self.assertIn("финансовые потери", answer)
            self.assertIn("не гарантирует", answer)

    def test_agent_rejects_listing_without_explaining_benefit(self):
        question = "Почему страховка полезна для моей поездки?"
        facts = current_product_context_facts(question)
        error = _agent_answer_error(question, "Альфа: строго больше 240 минут. Евроинс: от 240 минут.", [], facts)
        self.assertTrue(error.startswith("Сначала объясни практическую пользу"))
        fallback = grounded_guard_fallback(question, error, facts=facts)
        self.assertIn("финансовые потери", fallback)
        self.assertIsNone(_agent_answer_error(question, "Страховка может помочь покрыть часть расходов при подтверждённой задержке. Выплата зависит от условий.", [], facts))

    def test_guest_endpoint_explains_selected_card_without_external_ai(self):
        response = answer_mvp_question(MvpAssistantRequest(question="Почему страховка полезна для моей поездки?", product_id="EVRO-SR"))
        self.assertIn("финансовые потери", response["answer"])
        self.assertIn("Евроинса", response["answer"])
        self.assertNotIn("Альфы", response["answer"])


if __name__ == "__main__":
    unittest.main()
