"""Ordinary product traffic from the live acceptance run, offline HTTP mocks."""
import json
from contextlib import ExitStack
from unittest import TestCase
from unittest.mock import patch

from backend import gigachat_client as giga, server
from backend.assistant_plan import compose_answer, prepare_answer_plan
from tests import test_travel_assistant_contract as fixture


CASES = (
    ("Я на главной. Как начать искать авиабилеты?", ("«Авиа»", "«Найти билеты»")),
    ("Где поменять местами город отправления и город назначения?", ("Поменять города местами",)),
    ("Где в поиске рейсов выбрать количество пассажиров?", ("«Пассажиры»",)),
    ("Как найти поездки, которые я уже сохранил?", ("«Мои поездки»",)),
    ("Где переключиться на один из прошлых разговоров с помощником?", ("«Переключить чат»",)),
    ("Погодный прогноз предупреждает о риске. Это уже означает, что рейс задержан?", ("не подтверждает задержку", "авиакомпании")),
    ("Как низкая видимость влияет на посадку самолётов?", ("низкой видимости", "посадку")),
    ("В аэропорту официально объявили задержку вылета. Какие документы стоит сохранить?", ("посадочный талон", "подтверждение задержки")),
    ("Можно ли у вас сравнить страховки для поездки на поезде?", ("ЖД нельзя",)),
    ("Страховка из демо покрывает опоздание багажа?", ("не подтверждена", "не багаж")),
    ("На какой территории действует учебный полис Евроинс?", ("территории", "российского рейса")),
    ("Сколько стоит Евроинс в вашем учебном примере?", ("428,66 ₽",)),
    ("Задержка 240 минут. Если остальные условия выполнены, сколько составит учебная выплата по каждой карточке?", ("0 ₽", "50 €")),
    ("Альфа: какая сумма по учебной карточке при задержке 241 минуту, если остальные условия выполнены?", ("1 250 ₽",)),
    ("Где на главной начать поиск рейсов?", ("«Найти билеты»",)),
    ("Как сделать блинчики на молоке?", ("посторонней",)),
)


class AnswerPlanProduct(TestCase):
    def setUp(self):
        self.qa = fixture.TravelAssistantContract()
        self.qa.setUp()
        self.addCleanup(self.qa.doCleanups)

    def ask(self, question, consent=True):
        return self.qa.post(self.qa.clients[0],"/api/mvp/assistant",question=question,external_ai_consent=consent)

    @staticmethod
    def content(text):
        return {"choices":[{"message":{"content":text}}]}

    def test_sixteen_live_formulations_with_mock_transport(self):
        # Distinct hand-written provider prose, not reformatting the program's answer.
        examples = (
            "Откройте «Авиа», заполните маршрут, дату и число пассажиров и нажмите «Найти билеты».",
            "Используйте «Поменять города местами» между полями направления.",
            "Нажмите «Пассажиры» и укажите нужное число путешественников.",
            "Сохранённые бронирования находятся в разделе «Мои поездки».",
            "Выберите нужный диалог через «Переключить чат».",
            "Погодный прогноз не подтверждает задержку. Сверьте статус у авиакомпании.",
            "При низкой видимости пилотам труднее выполнить посадку.",
            "Сохраните посадочный талон и подтверждение задержки от авиакомпании.",
            "Выбрать авиаполис для ЖД нельзя: предложения относятся к перелётам.",
            "Страховка относится к задержке рейса; защита багажа не подтверждена, здесь страхуется задержка, не багаж.",
            "Сведения о территории взяты из карточки Евроинса; применимость для российского рейса нужно уточнить.",
            "Цена Евроинса в демо: 428,66 ₽.",
            "При задержке 240 минут учебный расчёт по Альфе — 0 ₽, по Евроинсу — 50 €, если остальные условия выполнены.",
            "Предварительный учебный расчёт Альфы при задержке 241 минуту — 1 250 ₽ при соблюдении остальных условий.",
            "", "Я помогаю с авиабилетами и полисами; с посторонней задачей помочь не могу.",
        )
        def send(_url,data,_headers):
            self.assertNotIn("Данные для компоновки:",json.loads(data)["messages"][-1]["content"])
            return self.content(examples[index-1])
        with ExitStack() as stack:
            stack.enter_context(patch.dict("os.environ", {"GIGACHAT_MAX_TURNS_PER_MINUTE":"100"}))
            stack.enter_context(patch.object(server,"gigachat_configured",return_value=True))
            stack.enter_context(patch.object(giga,"access_token",return_value="mock"))
            transport=stack.enter_context(patch.object(giga,"request_json",side_effect=send))
            results=[]
            for index,(q,required) in enumerate(CASES,1):
                with self.subTest(index=index):
                    before=transport.call_count
                    result=self.ask(q,consent=index != 15)
                    results.append(result)
                    for term in required:
                        self.assertIn(term,result["answer"])
                    if index == 15:
                        self.assertEqual("LOCAL",result["mode"])
                        self.assertEqual(before,transport.call_count)
            self.assertGreater(sum(r["mode"]=="GIGACHAT" for r in results[:14]),7)
            self.assertEqual("GIGACHAT",results[15]["mode"])
            pair=results[12]["claim_result"]["calculations"]
            self.assertEqual({("ALFA-SR","RUB",0),("EVRO-SR","EUR",50)},
                             {(p["product_id"],p["currency"],p["amount"]) for p in pair})
            self.assertEqual(1250,results[13]["claim_result"]["amount"])

    def test_correction_once_for_json_shape_and_not_for_wrong_fact_ids(self):
        question=CASES[0][0]
        valid="Для поиска откройте «Авиа», укажите города и дату, затем нажмите «Найти билеты»."
        with patch.object(server,"gigachat_configured",return_value=True), patch.object(giga,"access_token",return_value="offline"), patch.object(
            giga,"request_json",side_effect=[self.content("{}"),self.content(valid),self.content('{"heading":1}'),self.content('{"heading":1}')]
        ) as transport:
            result=self.ask(question)
            self.assertEqual(("GIGACHAT","provider_prose",valid),(result["mode"],result["mode_reason"],result["answer"]))
            self.assertEqual(2,transport.call_count)
            self.assertIn("Проблема:",json.loads(transport.call_args.args[1])["messages"][-1]["content"])
            original=self.ask(question,consent=False)
            result=self.ask(question)
            self.assertEqual(("FALLBACK","validation",original["answer"]),(result["mode"],result["mode_reason"],result["answer"]))
            self.assertEqual(4,transport.call_count)

    def test_plain_echo_and_heading_only_are_not_model_answers(self):
        question=CASES[0][0]
        original=self.ask(question,consent=False)
        with patch.object(server,"gigachat_configured",return_value=True), patch.object(giga,"access_token",return_value="offline"), patch.object(
            giga,"request_json",return_value=self.content(original["answer"])
        ) as transport:
            result=self.ask(question)
            self.assertEqual(("FALLBACK",original["answer"]),(result["mode"],result["answer"]))
            transport.assert_called_once()
        plan=prepare_answer_plan("policy","Сумма: 50 €.")
        result,reason=compose_answer(plan,'{"heading":1,"layout":"paragraphs","grouping":"separate"}')
        self.assertEqual((None,"no_composition"),(result,reason))

    def test_wrong_order_or_missing_dependency_does_not_render_money(self):
        plan=prepare_answer_plan("calculation","Альфа: 0 ₽. Евроинс: 50 €.")
        for groups in ([[2],[1]], [[1]], [[1],[1]], [[1],[3]]):
            with self.subTest(groups=groups):
                result,reason=compose_answer(plan,json.dumps({"heading":2,"layout":"steps","groups":groups}))
                self.assertEqual((None,"facts"),(result,reason))
        result,reason=compose_answer(plan,json.dumps({"heading":2,"layout":"paragraphs","grouping":"separate"}))
        self.assertIsNone(reason)
        self.assertLess(result.index("Альфа: 0 ₽"),result.index("Евроинс: 50 €"))
