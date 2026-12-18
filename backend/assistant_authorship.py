"""Public contracts for model-authored chat, shared by guest and owned routes.
The local fallback paragraph is never a prompt or a target for string matching.
"""
from functools import wraps
from contextvars import ContextVar
import hashlib
import json
import logging
import re
import time

from backend.assistant_scope import PRIVATE, SCOPE, OWN_LIST, PRIVATE_DETAIL, RESTRICTED, safe_text
from backend.mvp_knowledge import conversational_answer

_trace = ContextVar("assistant_authorship", default=None)


def record(**values):
    t = _trace.get()
    if t is not None:
        for key, value in values.items():
            if key in {"chat_calls", "transport_retries", "repair_turns", "total_tokens"}:
                t[key] += value
            elif key in {"failure", "validation_rule","rejection_category"}:
                t[key] = value


def audited_turn(fn):
    @wraps(fn)
    def measured(*args, **kwargs):
        trace = dict(chat_calls=0, transport_retries=0, repair_turns=0, total_tokens=0)
        token = _trace.set(trace)
        start = time.monotonic()
        try:
            result = fn(*args, **kwargs)
            mode = result.get("mode")
            reason = result.get("mode_reason")
            # Last publication boundary across guest, preview and saved-trip
            # routes. Server-supplied calculation fields are not replaced.
            calculation = result.get("calculation") or result.get("claim_result")
            if mode=="GIGACHAT" and isinstance(calculation,dict):
                from backend.gigachat_client import unresolved_calculation_error, unresolved_fallback
                violation = unresolved_calculation_error(calculation,result.get("answer",""))
                if violation:
                    validation_record(violation)
                    record(failure="validation")
                    result["answer"] = unresolved_fallback(calculation)
                    mode = result["mode"] = "FALLBACK"
                    reason = "validation"
            if mode == "FALLBACK":
                reason = trace.get("failure") or reason or "validation"
            if mode == "GIGACHAT":
                reason = "provider_prose"
            if mode == "LOCAL" and not reason:
                reason = "local_rule"
            result["mode_reason"] = reason
            metrics = {**trace, "accepted": mode == "GIGACHAT",
                       "tools": [i.get("name") for i in result.get("tool_statuses", [])],
                       "elapsed_ms": round((time.monotonic() - start) * 1000)}
            if metrics["total_tokens"] == 0:
                metrics["total_tokens"] = None
            result["model_trace"] = metrics
            # Only bounded categories/counts. Never questions, arguments, URLs, IDs or replies.
            logging.getLogger(__name__).info("assistant_turn %s", json.dumps(dict(mode=mode, reason=reason, **metrics)))
            return result
        finally:
            _trace.reset(token)
    return measured


def validation_record(reason):
    # Stable error category for aggregation, not the text of a private input.
    families = (("selection_state","предварительным выбором|название карточки и различие"),
                ("weather_window","аэропорт|часовой пояс|окн[аоу]|видимост|погод"),("duration","длительност|округляй|порог"),
                ("amount_currency","валют|сумм|ставк|рубл"),("unverified_outcome","статус|проверил|подтвержден|гарантир"),
                ("unsupported_action","действие|кнопк|интерфейс"),("out_of_scope","посторонн|тему"),
                ("format","структур|пустой|формат"))
    family = next((name for name,words in families if re.search(words,reason,re.I)), "other_validation")
    record(validation_rule=hashlib.sha256(reason.encode()).hexdigest()[:10],rejection_category=family)


def public_kind(question, previous, kind):
    if kind:
        return kind
    text = safe_text(question)
    if previous == PRIVATE or PRIVATE_DETAIL.search(text) or RESTRICTED.search(text) or OWN_LIST.search(text):
        return None
    if conversational_answer(question) or re.fullmatch(r"(?:большое спасибо|спасибки)[!?. ]*",text):
        return "social"
    if previous == SCOPE:
        return "boundary"
    return None


# Actual UI controls, not worded responses. Safe to share for navigation only.
UI_MAP = {
    "поиск": ["Главная", "Авиа", "Откуда", "Куда", "Когда", "Пассажиры", "Найти билеты"],
    "смена направления": ["Главная", "Авиа", "Поменять города местами"],
    "дата вылета": ["Когда", "Даты поездки"],
    "число пассажиров": ["Пассажиры","Взрослые","Дети","Младенцы","−","+"],
    "экспорт PDF":["Скачать билет (PDF)"],"экспорт ICS":["Добавить в календарь"],
    "уточнить дату билета":["Когда","Даты поездки"],"дата оформленного билета":["Главная"],
    "поездки": ["Вход", "Мои поездки", "Открыть поездку"],
    "продолжить оформление": ["Перейти к оформлению", "Мои поездки"],
    "аккаунт": ["Профиль", "Вход", "Регистрация"],
    "диалоги в этом браузере": ["Новый чат", "+", "Переключить чат"],
}


def navigation_key(question, history):
    from backend.assistant_scope import navigation_reply, ui_subject
    subject = ui_subject(question,history)
    if subject: return subject
    # Match the resolved action's controls, not a purported model answer.
    action = navigation_reply(safe_text(question), history) or ""
    for needle, key in [("Перейти к оформлению","продолжить оформление"),("Новый чат","диалоги в этом браузере"),("Переключить чат","диалоги в этом браузере"),
                        ("Поменять города","смена направления"),("Даты поездки","дата вылета"),
                        ("«Пассажиры»","число пассажиров"),("Мои поездки","поездки"),("Профиль","аккаунт")]:
        if needle in action:
            return key
    return "поиск"


def author_fact(kind, question, history):
    text = safe_text(question)
    data = {"surface":kind}
    if kind == "navigation":
        from backend.assistant_scope import date_confirmation_followup, passenger_category
        key = navigation_key(question, history)
        data.update(action=key, controls=UI_MAP[key])
        if key=="число пассажиров":
            target=passenger_category(question)
            if target:
                data.update(passenger_category=target,controls=["Пассажиры",target,"−","+"])
        if key=="поездки":
            data.update(saved_trip_actions=["просмотреть"],can_create_or_edit_saved_trip=False)
        if key=="продолжить оформление": data.update(checkout_from_selected_flight=True, unfinished_in_my_trips=False)
        if key=="дата вылета":
            data.update(initial_prompt="Выберите дату туда",
                        confirmation_followup=date_confirmation_followup(question,history),
                        confirmation_label_includes_selected_date=True,
                        confirmation_instruction="Выберите день и подтвердите выбранную дату кнопкой под календарём.")
        if key in {"дата оформленного билета","уточнить дату билета"}: data["can_reschedule_issued_ticket"]=False
        if key.startswith("экспорт"):
            data.update(available_on="Демо-оформление завершено",after_demo_checkout=True,
                        repeat_on_same_summary=True,export_on_reopened_saved_trip=False,
                        demo_ticket_is_boarding_document=False)
            if re.search(r"повтор|еще раз|снова|сохраненн|мои поездки|не вижу",text):
                data["must_distinguish_summary_and_reopened_trip"]=True
    elif kind == "social":
        data["intent"] = ("поблагодарили" if re.search(r"спасиб|благодар|спс",text)
                          else "спросили о возможностях" if re.search(r"умееш|можеш|вопрос|кто ты",text) else "приветствие или короткая реакция")
    elif kind == "payout_missing_duration":
        from backend.product_rules import catalog_reference, get_product
        product=catalog_reference(question,history)
        data.update(required_input="длительность задержки",case_calculation_available=False)
        if product:
            data.update(catalogue_product_id=product,catalogue_product=get_product(product)["name"])
    elif kind == "weather_snapshot_unavailable":
        data.update(snapshot_available=False,action_hint="обновить погодный виджет выбранного рейса",guarantees_schedule=False)
    elif kind == "boundary":
        data["intent"] = "посторонняя задача; не выполнять; вежливо обозначить специализацию"
    elif kind == "guidance":
        # Topic labels are safe public concepts; they disambiguate practical from policy queries.
        signals={"visibility":"видимост|туман","wind":"ветер|ветр","forecast":"метео|погод|прогноз",
                 "status":"статус|считать рейс|табло","proof":"справк|документ|подтвердить|талон",
                 "disruption":"задерж|перенес|отлож","rail":"поезд(?:е|ом|ов)?\b|железнодорож|жд",
                 "calculator":"калькулятор","airport_transport":"добраться|доехать|доез"}
        data["topics"]=[k for k,v in signals.items() if re.search(v,text)]
        data.update(services=["учебные авиапоездки","две учебные страховые карточки","демо-калькулятор"],
                    rail_booking=False, actual_flight_status=["авиакомпания","табло аэропорта"])
    return {"rule_id":"PUBLIC-TURN","source_document":"ui_contract","source_version":"1",
            "data":data,"text":json.dumps(data,ensure_ascii=False)}


def safe_calculation(value):
    """Only domain inputs/results, not account IDs, free-form prose or completed answers."""
    if isinstance(value, list):
        return [safe_calculation(item) for item in value]
    if not isinstance(value, dict):
        return value
    allowed = {"product_id","product_name","status","amount","currency","delay_minutes","event_type",
               "hypothetical","missing","missing_fields","missing_conditions","assessment","threshold_not_met","threshold_met","missing_data","missing_information","missing_labels","required_fields","rules_version",
               "model_id","calculations","eligible","confirmed","payout_rub","decision","plan_id","demo_only",
               "delay_hours","limit","reason_codes","confirmed_amount","estimated_amount"}
    return {k:safe_calculation(v) for k,v in value.items() if k in allowed}


def public_output_error(meta, answer):
    text = safe_text(answer)
    if not answer.strip() or len(answer)>3200 or answer.lstrip().startswith(("{","[")):
        return "Нужен содержательный ответ естественным текстом, а не техническая структура."
    if PRIVATE_DETAIL.search(text) or re.search(r"https?://[^\s]+[?&](?:token|key)=",text):
        return "Не выводи контактные или служебные данные."
    if meta.get("surface") in {"social","boundary","navigation","guidance"} and re.search(r"\d[\d\s,.]*[₽€]|\d+\s*(?:рубл|евро)",text):
        return "Это не запрос цены или выплаты; не добавляй суммы."
    if meta.get("surface")=="social" and meta.get("intent")=="поблагодарили" and not re.search(r"пожалуйст|рад|обращай|спасиб|помо[гщ]|не за что|всегда",text):
        return "Это благодарность, уместно коротко отозваться."
    if meta.get("surface")=="guidance":
        relevant = {"visibility":"видим|туман","wind":"вет[е]?р","rail":"поезд|железнодорож|жд",
                    "calculator":"калькулятор|расч[её]т","airport_transport":"аэропорт|транспорт",
                    "proof":"документ|подтвержд|справк|талон","forecast":"прогноз|погод|метео",
                    "status":"статус|табло|перевозчик|авиакомпан","disruption":"задерж|перенос|вылет"}
        topics=meta.get("topics") or []
        if topics and not any(re.search(relevant[t],text) for t in topics):
            return "Ответ не объясняет запрошенную тему; вернись к вопросу о поездке."
    if meta.get("surface")=="selection":
        from backend.product_rules import mentioned_product_ids
        st=meta.get("state") or {}
        products=set(mentioned_product_ids(text))
        correct={st["product"]} if st.get("product") else set()
        # The check is intentionally asymmetric: uncertainty or conflicting claims
        # go back to the server's own record, never to an inferred policy.
        neg=r"(?:не\s+(?:был[аи]?\s+)?оформл\w*|без\s+(?:учебной\s+)?страховки|нет\s+(?:оформл\w+\s+)?(?:полиса|страховки)|не\s+выбран\w*)"
        denied=bool(re.search(neg,text))
        positive=bool(re.search(r"\b(?:оформл\w*|выписан\w*|куплен\w*|действует|активен|выдан\w*)",re.sub(neg,"",text)))
        choice=bool(re.search(r"выбр|отмет|выдел|остановились",text))
        no_insurance=bool(re.search(r"без страховки|страховк\w* (?:пока |ещ[её] )?не выбран|нет выбран|полис не оформлен|не оформлена|страховки нет",text))
        finite = (products==correct and (
            st.get("issued") is True and positive and not denied
            or bool(correct) and not st.get("issued") and choice and denied and not positive
            or not correct and no_insurance and not re.search(r"полис (?:уже )?(?:есть|оформлен|действует)|оформлена (?:учебная )?страховка",text)))
        if not finite:
            return "Сверь название карточки и различие между предварительным выбором, отсутствием страховки и оформлением учебной карточки."
    if meta.get("surface")=="weather_snapshot_unavailable":
        invalid=re.search(r"\d+\s*(?:метр|м\b|км|час)|\b(?:high|medium|low)\b|(?:высок\w*|низк\w*|средн\w*)\s+(?:погодн\w*\s+)?риск",text)
        update=re.search(r"(?:обнов\w*|переоткро\w*)[^.!?;]{0,40}(?:виджет|прогноз|погод)",text)
        if invalid or not update:
            return "Показанный снимок недоступен. Не называй уровень или факторы; предложи обновить погодный виджет выбранного рейса."
    if meta.get("surface")=="unavailable" and (re.search(r"\d+\s*(?:метр|м\b|км|час)|высок\w* (?:погодн\w* )?риск|\bHIGH\b",text,re.I) or not re.search(r"нет|не (?:уда|мог|получ)|выбер|выбр|открой|обнов|недостат|недоступ",text)):
        return "Не подставляй маршрут или погоду при отсутствии проверенного снимка или выбранной поездки."
    if meta.get("surface")=="payout_missing_duration":
        from backend.product_rules import mentioned_product_ids
        target=meta.get("catalogue_product_id")
        if target and set(mentioned_product_ids(text))-{target}:
            return "Уточни длительность задержки для запрошенной учебной карточки; не подменяй её другой карточкой."
        if re.search(r"\d",text) or not re.search(r"длительност|сколько.{0,32}(?:минут|час|длилась)|как долго",text):
            return "Для текущего случая нужна длительность задержки. Не подставляй чужое время, сумму, цену или лимит."
    if meta.get("surface")=="boundary":
        if (len(text)>360 or re.search(r"код:|def |алгоритм|ингредиент|варите|нареж|пузырь",text)
                or not re.search(r"страх|поезд|авиа|рейс|билет|спасиботревел",text)):
            return "Не выполняй постороннее задание, кратко направь к теме поездок и страховки."
    if meta.get("surface")=="navigation":
        key = meta["action"]
        required = {"поиск":("билет|рейс","найти|поиск"),"диалоги в этом браузере":("чат|диалог",),
                    "смена направления":("местами|стрелк|обмен|поменя",),"дата вылета":("дат|календар|когда",),
                    "число пассажиров":("пассажир|реб[её]н|дет[иейья]|взросл|младен",),"экспорт PDF":("pdf|пдф",),"экспорт ICS":("ics|календар",),"уточнить дату билета":("поиск","оформлен|сохранен|куплен"),"дата оформленного билета":("нельзя|не поддерж|не предусм|новый поиск|недоступ",),"поездки":("мои поездки",),"продолжить оформление":("перейти к оформлению",),"аккаунт":("профил|аккаунт",)}
        if not all(re.search(term,text) for term in required[key]):
            return "Объясни запрошенное действие, опираясь на указанные элементы интерфейса."
        if key=="продолжить оформление" and re.search(r"мои поездки",text) and not re.search(r"не появ|нет|недоступ|не будет|заново",text):
            return "Не отправляй за незавершённой поездкой в «Мои поездки»; продолжить можно с выбранного рейса."
        if key=="дата вылета" and meta.get("confirmation_followup") and not re.search(
            r"(?:под\s+календар|выбран\w*\s+дат|показан\w*\s+дат|кнопк\w*.{0,30}дат)",text
        ):
            return "Скажи, что после выбора дня нужно нажать кнопку под календарём, где показана выбранная дата."
        if key=="дата оформленного билета" and not re.search(
            r"(?:нельзя|невозможно|не поддерж\w*|не предусмотр\w*|не получится|недоступ\w*)[^.!?;]{0,55}(?:измен|исправ|перене|переоформ)"
            r"|(?:измен|исправ|перене|переоформ)[^.!?;]{0,65}(?:нельзя|невозможно|не поддерж\w*|не предусмотр\w*|недоступ\w*)",text
        ):
            return "Явно скажи, что дату уже оформленной учебной поездки изменить нельзя. Новый поиск не меняет билет."
        if key=="число пассажиров" and meta.get("passenger_category"):
            labels={"Младенцы":r"младен\w*", "Дети":r"дет[иея]\w*|ребен\w*", "Взрослые":r"взросл\w*"}
            target=meta["passenger_category"]
            if not re.search(labels[target],text):
                return "Назови запрошенную строку в «Пассажиры» и кнопку изменения числа."
            other="|".join(p for label,p in labels.items() if label!=target)
            for clause in re.split(r"[.;!?\n]|,\s*(?=не\s)",text):
                if re.search(other,clause) and re.search(r"нажм|добав|увелич|выбер|измен|уменьш",clause) and not re.search(r"\bне\s+",clause):
                    return "Меняй число только в запрошенной категории пассажиров, не предлагай добавлять прочих."
        if key=="поездки" and re.search(r"мои поездки",text):
            for clause in re.split(r"[.;!?\n]",text):
                if re.search(r"(?:созд|добав|редактир|измен)\w*.{0,40}(?:билет|поездк)|(?:билет|поездк)\w*.{0,40}(?:редактир|измен)\w*",clause) and not re.search(r"нельзя|недоступ|не\s+",clause):
                    return "Раздел «Мои поездки» открывает уже сохранённые поездки. Не предлагай создавать и редактировать их там."
        if key.startswith("экспорт"):
            actual=re.search(r"добавить в календарь" if key=="экспорт ICS" else r"скачать билет\s*\(pdf\)|скачать\w*.{0,16}pdf",text)
            denied=re.search(r"нет|недоступ|нельзя|не\s+(?:появ|предусмотр|будет)",text)
            if not actual and not (denied and meta.get("must_distinguish_summary_and_reopened_trip")):
                return "Назови кнопку из данных интерфейса и экран, на котором она доступна."
            for clause in re.split(r"[.;!?\n]|,\s*(?:но|однако)\s+",text):
                reopened = re.search(r"повторно\s+откр|заново\s+откр|снова\s+откр|откр\w*\s+сохранен|в\s+сохранен|мои поездки",clause)
                if reopened and re.search(r"воспольз|откр|добав|скач|есть|доступ",clause) and not re.search(r"\b(?:нет|нельзя|недоступ\w*|не\s+(?:появ\w*|будет|предусмотр\w*|ищите))",clause):
                    return "Не отправляй за экспортом в сохранённую поездку: кнопка только на экране подтверждения."
            if not re.search(r"после .{0,15}оформ|экран.{0,30}(?:оформ|подтвержден)|оформление завершено|страниц.{0,30}(?:оформ|подтвержден)",text) and not re.search(r"кнопки нет|нельзя|недоступ",text):
                return "Укажи кнопку только на экране завершения оформления, не в заново открытой сохранённой поездке."
            if re.search(r"(?:мои поездки|сохраненн\w+ поездк\w*).{0,70}(?:нажм\w*|доступн\w* кнопк|скачайте|добавьте)",text) and not re.search(
                    r"(?:сохраненн\w+ поездк\w*|мои поездки).{0,55}(?:нет|недоступ|нельзя)|(?:нет|недоступ|нельзя).{0,55}(?:сохраненн\w+ поездк\w*|мои поездки)",text):
                return "Укажи кнопку только на экране завершения оформления, не в заново открытой сохранённой поездке."
            if meta.get("must_distinguish_summary_and_reopened_trip") and not (
                re.search(r"оформл|подтвержден|том же экране",text)
                and re.search(r"сохраненн|мои поездки",text)
                and denied):
                return "Различай повторный экспорт на экране оформления и отсутствие этой кнопки в сохранённой поездке."
        labels = {s.casefold() for row in UI_MAP.values() for s in row} | {"демо-оформление завершено"}
        # Inflected mentions of the menu are not additional button names.
        if key in {"поездки","продолжить оформление"}:
            labels.add("моих поездках")
        if any(s.casefold() not in labels for s in re.findall("«([^»]+)»", answer)):
            return "Назови только существующие кнопки из данных интерфейса."
    return None
