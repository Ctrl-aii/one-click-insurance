"""Offline-only. Compare two source trees with the same prompts, replies and rubric.
python tests/assistant_authorship/replay.py --repo . --out /tmp/out.json
"""
import argparse
import csv
import io
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
from contextlib import ExitStack
from unittest.mock import patch

# Human-authored independent provider responses: not assembled by the app from policy phrases.
REPLIES = (
    "Начните на главной: задайте города и дату, затем нажмите «Найти билеты».",
    "Для даты вылета откройте «Когда», отметьте день в календаре и подтвердите выбор.",
    "В поиске нажмите «Поменять города местами»: направление развернётся.",
    "Страховка может уменьшить финансовые потери из-за подтверждённой задержки, если выполнены условия выбранного полиса. Сам факт покупки не гарантирует выплаты.",
    "При соблюдении условий страховка помогает частично компенсировать потери из-за подтверждённой задержки. Это не гарантия выплаты.",
    "В учебном каталоге АльфаТревел Классик C стоит 133,30 ₽, Евроинс — 428,66 ₽. Это цены в демо.",
    "В демо дешевле АльфаТревел: 133,30 ₽ против 428,66 ₽ у Евроинса.",
    "При задержке 241 минуту учебный расчёт Альфы даёт 1 250 ₽ при выполнении остальных условий. Это не решение о выплате.",
    "При задержке 360 минут по Евроинсу учебный результат при соблюдении условий — 50 €. Это предварительная сумма.",
    "У Альфы требуется строго больше 240 минут задержки: четыре часа ровно порог не превышают. Остальные условия тоже проверяются отдельно.",
    "Какую карточку вы рассматриваете и какова точная длительность задержки? Пока этих данных нет, персональную сумму определить нельзя.",
    "Калькулятор использует правила выбранной карточки и длительность задержки в минутах. Результат предварительный; это не отправка заявления.",
    "Здравствуйте! Помогу разобраться с перелётом или с учебной страховкой.",
    "Пожалуйста! Если возникнут вопросы по поездке, обращайтесь.",
    "В открытом помощнике нажмите «Новый чат» в верхней части окна.",
    "После входа откройте в меню «Мои поездки»: там находятся сохранённые поездки.",
    "Фактический статус смотрите на табло аэропорта или у авиакомпании: расписание показывает только план.",
    "Нет, погодный прогноз показывает риск, а не подтверждает отмену. Статус рейса смотрите у перевозчика.",
    "Вы выбрали рейс SU1346 из Москвы в Апатиты. Это маршрут поездки, а не фактический статус рейса.",
    "При задержке 360 минут и тех же условиях учебный результат Альфы составляет 3 750 ₽. Это не решение о выплате.",
    "В этом демо оформить страховку для поезда нельзя: представленные карточки относятся к авиапоездкам.",
    "Для задержки у Альфы порог строго больше 240 минут, а у Евроинса — от 240 минут включительно. Условия и валюты выплат различаются.",
    "Помогу с поездкой и сравнением страховок, но не с готовкой. Для оформления полиса рецепт не нужен.",
    "Я помогаю с авиапоездками и учебными полисами, а не с написанием стихов.",
    "", "", "",
    "Нажмите «Купить страховку» для перестановки городов.",
)
assert len(REPLIES)==28


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo",type=Path,required=True)
    parser.add_argument("--out",type=Path,required=True)
    args=parser.parse_args()
    rows=list(csv.DictReader(Path(__file__).with_name("corpus.tsv").open(encoding="utf-8"),delimiter="\t"))
    sys.path.insert(0,str(args.repo.resolve()))
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
        os.environ.update(PRODUCT_DATABASE_PATH=str(Path(tmp)/"product.sqlite3"),LEGACY_DATABASE_PATH=str(Path(tmp)/"legacy.sqlite3"),
                          GIGACHAT_MAX_TURNS_PER_MINUTE="100",GIGACHAT_MAX_TURNS_PER_HOUR="100")
        from backend import server,product_api as api,gigachat_client as gc
        from tests.asgi_client import ASGITestClient
        from tests.widget_context_fixture import setup_sources,future_day
        stack.enter_context(patch.object(socket.socket,"connect",side_effect=AssertionError("network disabled")))
        stack.enter_context(patch.object(api,"migrate_legacy_database"))
        setup_sources(stack,api,server)
        for mod in (server,api):
            stack.enter_context(patch.object(mod,"search_official",return_value=[]))
            stack.enter_context(patch.object(mod,"gigachat_configured",return_value=True))
        stack.enter_context(patch.object(gc,"access_token",return_value="fixture"))
        stack.enter_context(patch.object(gc,"setting",side_effect=lambda name,default="":default))
        stack.enter_context(patch.object(gc,"ssl_context",return_value=None))
        c=stack.enter_context(ASGITestClient(server.app))
        H={"X-Requested-With":"XMLHttpRequest"}
        def post(path,**kwargs):
            result=c.post(path,headers=H,json=kwargs)
            assert result.status_code==200,(path,result.status_code)
            return result.json()
        post("/api/v2/auth/register",login="authorship-fixture",password="qa-access-synthetic",agreement_accepted=True)
        # Pinned synthetic route in the preregistration, not a live schedule lookup.
        trip=post("/api/v2/trips",origin_id=1,destination_id=2,flight_number="SU1346",schedule_selected=False,departure_date=future_day())["id"]
        result=[]
        for row,draft in zip(rows,REPLIES,strict=True):
            i=int(row["id"])
            def provider(*args,**kwargs):
                nonlocal calls
                calls += 1
                if i==26: raise TimeoutError("synthetic")
                if i in (25,27): raise AssertionError("consent/privacy failure")
                return io.BytesIO(json.dumps({"choices":[{"message":{"role":"assistant","content":draft}}],
                                              "usage":{"total_tokens":25}}).encode())
            calls=0
            kwargs={"question":row["question"],"external_ai_consent":i!=25}
            if row["context"]!="-":kwargs["product_id"]=row["context"]
            if row["surface"]=="owned":kwargs["trip_id"]=trip
            if i==20:kwargs["history"]=[{"role":"user","content":"Сколько по Альфе за задержку 241 минуту, если остальные условия выполнены?"}]
            path="/api/v2/assistant" if row["surface"]=="owned" else "/api/mvp/assistant"
            with patch.object(gc,"urlopen",side_effect=provider):
                reply=post(path,**kwargs)
            authored=bool(draft and calls and reply["mode"]=="GIGACHAT" and reply["answer"].strip()==draft and i!=28)
            result.append(dict(id=i,kind=row["class"],mode=reply["mode"],reason=reply.get("mode_reason"),calls=calls,
                               authored=authored,reply=reply["answer"],trace=reply.get("model_trace")))
        eligible=[x for x in result if x["id"]<=22 or x["id"]==28]
        data={"sample":"synthetic transport; not live inference","denominators":{"healthy_in_scope":23,"all":28},
              "authored_eligible":sum(x["authored"] for x in eligible),"authored_all":sum(x["authored"] for x in result),
              "cases":result}
        args.out.write_text(json.dumps(data,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
        print(data["authored_eligible"],"/",len(eligible),";",data["authored_all"],"/",len(result))
if __name__=="__main__":main()
