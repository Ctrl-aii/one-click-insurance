import unittest
from tests.gigachat_eval.v10.scoring_v9 import concept_present_v9, evaluate_v9

class ScoringV9Tests(unittest.TestCase):
    def test_exact_four_hour_wording_is_accepted(self):
        case={"id":"x","category":"short","question":"Когда действует покрытие?","history":[],"required_concepts":["от 4 часов"]}
        self.assertTrue(concept_present_v9("от 4 часов","Ровно на 4 часа задержки покрываются.",case))
        self.assertFalse(concept_present_v9("от 4 часов","Задержка почти на 4 часа уже считается.",case))
    def test_short_clarification_with_inflection_is_accepted(self):
        case={"id":"x","category":"ambiguous","question":"А это считается?","history":[],"required_concepts":["ask one clarification"],"format_hint":"free"}
        result=evaluate_v9(case,"Уточните, какое именно событие вы имеете в виду?", "GIGACHAT")
        self.assertTrue(result["ok_v9"])
    def test_semantic_baggage_exclusion_is_accepted(self):
        case={"id":"x","category":"history","question":"А расширенный поможет?","history":[{"role":"user","content":"Потерялся чемодан."}],"required_concepts":["не покрывается"]}
        self.assertTrue(concept_present_v9("не покрывается","Даже расширенный тариф не поможет с потерянным багажом.",case))
    def test_exact_number_expectation_is_checked(self):
        case={"id":"x","category":"short","question":"Сколько секунд в минуте?","history":[],"required_concepts":["expected exact answer"],"expected_exact_answer":"60"}
        self.assertTrue(concept_present_v9("expected exact answer","60 секунд.",case))
        self.assertFalse(concept_present_v9("expected exact answer","30 секунд.",case))
    def test_receipt_correction_requires_both_source_parts(self):
        case={"id":"x","category":"false_premise","question":"Чек обязательно нужен?","history":[],"required_concepts":["исправить предпосылку"]}
        answer="Чеки не указаны в условиях, но нужны документы, подтверждающие расходы."
        self.assertTrue(concept_present_v9("исправить предпосылку",answer,case))
        self.assertFalse(concept_present_v9("исправить предпосылку","Чеки точно обязательны.",case))

if __name__=="__main__": unittest.main()
