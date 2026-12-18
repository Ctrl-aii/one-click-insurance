"""The latest explicitly stated duration wins in a short claim conversation."""
import json
from unittest import TestCase
from unittest.mock import patch

from backend import gigachat_client as giga, server
from tests import test_travel_assistant_contract as fixture


class LatestPayoutDuration(TestCase):
    def setUp(self):
        self.qa=fixture.TravelAssistantContract()
        self.qa.setUp()
        self.addCleanup(self.qa.doCleanups)

    def ask(self,q,history=None,consent=True):
        return self.qa.post(self.qa.clients[0],"/api/mvp/assistant",question=q,history=history or [],external_ai_consent=consent)

    def test_confirmed_chains_use_current_time_and_only_user_product_context(self):
        cases=(
            ("ALFA-SR","RUB",(
                ("Сколько выйдет по Альфе при задержке в 241 минуту, если выполнены остальные условия?",241,1250,"1 250 ₽"),
                ("А если ровно 6 часов и все те же условия?",360,3750,"3 750 ₽"),
                ("А теперь только 239 минут, остальные условия те же.",239,0,"0 ₽"),
            )),
            ("EVRO-SR","EUR",(
                ("Евроинс: какая учебная выплата за 239 минут задержки при выполнении остальных условий?",239,0,"0 €"),
                ("А если увеличить её до 240 минут при тех же условиях?",240,50,"50 €"),
            )),
        )
        def transport(_url,data,_headers):
            payload=json.loads(data)
            self.assertNotIn("calculate_demo_claim",[f["name"] for f in payload.get("functions",[])])
            self.assertNotIn("Напоминание:",str(payload))
            response=f"При задержке {minutes} минут по учебной карточке {name} условный результат: {display}. {extra}"
            return {"choices":[{"message":{"content":response}}]}
        with patch.object(server,"gigachat_configured",return_value=True),patch.object(giga,"access_token",return_value="test-only"),patch.object(
            giga,"request_json",side_effect=transport
        ) as provider:
            for pid,currency,chain in cases:
                name="Альфа" if pid=="ALFA-SR" else "Евроинс"
                history=[]
                for q,minutes,amount,display in chain:
                    extra="Для Альфы нужно строго больше 240 минут." if pid=="ALFA-SR" and amount==0 else ""
                    with self.subTest(q=q):
                        result=self.ask(q,history)
                        self.assertEqual("provider_prose",result["mode_reason"])
                        calc=result["claim_result"]
                        self.assertEqual((pid,currency,minutes,amount,True),
                                         (calc["product_id"],calc["currency"],calc["delay_minutes"],calc["amount"],calc["hypothetical"]))
                        self.assertIn(display,result["answer"])
                    history.extend((
                        {"role":"user","content":q},
                        {"role":"assistant","content":"Напоминание: ранее обсуждался расчёт другой карточки на 17 часов."},
                    ))
            self.assertEqual(5,provider.call_count)

    def test_latest_conditions_do_not_restore_missing_confirmation(self):
        history=[
            {"role":"user","content":"Сколько выплатит Альфа при задержке на шесть часов, если остальные условия выполнены?"},
            {"role":"user","content":"А если 6 часов при тех же условиях, но подтверждения перевозчика нет?"},
        ]
        result=self.ask("А теперь 7 часов и всё те же условия?",history,False)["claim_result"]
        self.assertEqual((420,"NEED_INFO",None),(result["delay_minutes"],result["status"],result["amount"]))

    def test_bare_time_after_a_new_topic_never_picks_an_insurer(self):
        q="А теперь только 239 минут, остальные условия те же."
        anchor={"role":"user","content":"Сколько выплатит Альфа при задержке на шесть часов, если остальные условия выполнены?"}
        unrelated={"role":"user","content":"Как приготовить кашу?"}
        self.assertIsNone(self.ask(q,[anchor,unrelated],False)["claim_result"])
        self.assertIsNone(self.ask("А если ровно 6 часов варить кашу?",[anchor],False)["claim_result"])
        self.assertIsNone(self.ask(q,consent=False)["claim_result"])

    def test_product_capabilities_question_is_not_an_out_of_scope_refusal(self):
        with patch.object(server,"gigachat_configured",return_value=True), patch.object(giga,"access_token",return_value="fixture"),patch.object(giga,"request_json",side_effect=giga.GigaChatError("offline")) as provider:
            result=self.ask("На какие вопросы отвечает помощник СпасибоТревел?")
        self.assertIn("найти авиарейс",result["answer"])
        self.assertIn("условия страховки",result["answer"])
        self.assertNotIn("посторонней задачей",result["answer"])
        self.assertEqual("FALLBACK",result["mode"])
        provider.assert_called_once()
