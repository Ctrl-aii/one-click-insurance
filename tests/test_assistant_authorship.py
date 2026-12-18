"""Privacy-safe semantics, state guard, capability boundaries and authored-prose regressions."""
from unittest import TestCase
from backend.assistant_authorship import author_fact, public_output_error, safe_calculation
from backend.assistant_scope import public_brief, ui_subject
from backend.gigachat_client import _calculation_duration_matches
from backend import gigachat_client as gc
from unittest.mock import patch

class AuthorshipContract(TestCase):
    def test_projection_surfaces_the_meaning_not_identifying_user_text(self):
        for question,distinct in (
            ("Как добавить ребёнка в поиск рейсов?","ребёнок"),
            ("Как добавить взрослого в поиск рейсов?","взрослый"),
            ("Как уменьшить число пассажиров?","уменьшить"),
            ("Можно скачать билет в PDF?","PDF"),
            ("Как добавить билет в календарь?","календарь"),
        ):
            with self.subTest(question=question):
                brief=public_brief(question+" Моя тайная метка ЛиловыйПлющ")
                self.assertIn(distinct,brief); self.assertNotIn("ЛиловыйПлющ",brief)
        self.assertEqual("уточнить дату билета",ui_subject("Как изменить дату в авиабилете?"))
        self.assertEqual("дата вылета",ui_subject("Как изменить дату в поиске авиабилетов?"))
        self.assertEqual("дата оформленного билета",ui_subject("Как изменить дату в купленном билете?"))

    def test_selected_policy_is_not_an_issued_policy(self):
        for st,good,bad in (
            ({"product":"EVRO-SR","issued":False},"Выбрана карточка Евроинс, но страховка ещё не оформлена.","Для поездки оформлена страховка Евроинс."),
            ({"product":"ALFA-SR","issued":True},"Для поездки оформлена учебная карточка АльфаТревел.","АльфаТревел только выбрана, но ещё не оформлена."),
            ({"product":None,"issued":False,"checkout_completed":True},"Поездка оформлена без страховки.","Для вашей поездки оформлена учебная страховка Евроинс."),
        ):
            with self.subTest(state=st):
                meta={"surface":"selection","state":st}
                self.assertIsNone(public_output_error(meta,good))
                self.assertTrue(public_output_error(meta,bad))

    def test_monetary_tools_do_not_forward_ready_sentences(self):
        calculation={"amount":1250,"currency":"RUB","delay_minutes":241,"explanation":"Серверная реплика","user_id":"internal"}
        self.assertEqual({"amount":1250,"currency":"RUB","delay_minutes":241},safe_calculation(calculation))
        self.assertFalse(_calculation_duration_matches("При 251 минуте задержки сумма...",241,"APPROVE_CONDITIONAL"))
        self.assertTrue(_calculation_duration_matches("При 241 минуте задержки сумма...",241,"APPROVE_CONDITIONAL"))

    def test_calculator_arguments_do_not_create_facts(self):
        proposed={"event_type":"delay","product_id":"ALFA-SR","delay_minutes":360,"all_other_conditions_met":True,
                  "carrier_proof":True,"territory_ok":True,"expense_documents":True,"previous_payout_paid":False}
        bound=gc._bound_model_calculator_inputs(proposed,"Учебный расчёт по Евроинсу для задержки 241 минута?",[])
        self.assertEqual({"event_type":"delay","delay_minutes":241},bound)
        self.assertEqual({"event_type":"delay"},gc._bound_model_calculator_inputs(proposed,"Можно узнать сумму?",[]))

    def test_one_model_repair_and_no_plan_roundtrip(self):
        from backend.assistant_authorship import audited_turn
        fact=author_fact("navigation","Как добавить ребёнка в поиск рейсов?",[])
        drafts=iter(["Нажмите «Выплатить».","На главной откройте «Пассажиры», затем нажмите плюс в строке «Дети»."])
        sent=[]
        def http(url,data,headers):
            import json
            wire=json.loads(data);sent.append(wire)
            return {"choices":[{"message":{"content":next(drafts)}}]}
        with patch.object(gc,"access_token",return_value="fixture"),patch.object(gc,"request_json",side_effect=http):
            result=audited_turn(gc.explain_with_tools)("Как добавить ребёнка в поиск рейсов?",{},facts=[fact])
        self.assertEqual(("GIGACHAT",1,2),(result["mode"],result["model_trace"]["repair_turns"],len(sent)))
        self.assertIn("ребёнок",sent[0]["messages"][-1]["content"]);self.assertNotIn("Данные для компоновки",str(sent))
        self.assertTrue(result["answer"].endswith("«Дети»."))
