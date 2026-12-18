import json
from typing import Callable

from backend.gigachat_config import MAX_TOOL_RESULT_CHARS


FUNCTIONS = [
    {
        "name": "search_project_knowledge",
        "description": "Ищет сведения в базе знаний проекта и условиях выбранного страхового продукта. Используй для вопросов о покрытии, ценах, лимитах, документах и функциях сервиса.",
        "parameters": {
            "type": "object",
            "properties": {"query": {"type": "string", "description": "Короткая формулировка того, что нужно найти."}},
            "required": ["query"],
        },
    },
    {
        "name": "get_trip_context",
        "description": "Получает данные о выбранной поездке и связанном учебном полисе пользователя. Вызывай, когда ответ зависит от его маршрута, даты, номера рейса или выбранной карточки.",
        "parameters": {"type": "object", "properties": {}},
    },
    {
        "name": "get_weather_forecast",
        "description": "Получает погодный прогноз Open-Meteo для указанного города и даты. Если город или дата не заданы, использует выбранную поездку. Прогноз не является статусом рейса.",
        "parameters": {
            "type": "object",
            "properties": {
                "city": {"type": "string", "description": "Город назначения; можно не указывать для погоды по выбранной поездке."},
                "date": {"type": "string", "description": "Дата прогноза в формате ГГГГ-ММ-ДД; можно не указывать для выбранной поездки."},
            },
        },
    },
    {
        "name": "search_flight_schedule",
        "description": "Ищет только прямые рейсы в Яндекс.Расписаниях между городами на указанную дату; не ищет стыковки. Это расписание, не фактический статус рейса и не наличие билетов.",
        "parameters": {
            "type": "object",
            "properties": {
                "origin": {"type": "string", "description": "Город отправления."},
                "destination": {"type": "string", "description": "Город прибытия."},
                "date": {"type": "string", "description": "Дата в формате ГГГГ-ММ-ДД."},
            },
            "required": ["origin", "destination", "date"],
        },
    },
    {
        "name": "search_official_information",
        "description": "Ищет свежую информацию на официальных сайтах перевозчиков, страховых компаний и государственных органов. Используй для актуальных правил, статуса сервиса или внешних фактов.",
        "parameters": {
            "type": "object",
            "properties": {"query": {"type": "string", "description": "Точный вопрос для поиска в официальных источниках."}},
            "required": ["query"],
        },
    },
    {
        "name": "calculate_demo_claim",
        "description": "Запускает программный предварительный расчёт. Карточка, прямо названная в текущем вопросе, важнее полиса открытой поездки. Обязательно используй для вопроса о сумме при указанной задержке. Для условного примера «все остальные условия выполнены» передай all_other_conditions_met=true; это допущение, а не проверка документов. Другие неизвестные поля пропускай. Не вычисляй сумму самостоятельно.",
        "parameters": {
            "type": "object",
            "properties": {
                "product_id": {"type": "string", "enum": ["ALFA-SR", "EVRO-SR"], "description": "Карточка, о которой спрашивает пользователь; если не названа, используется выбранный полис."},
                "all_other_conditions_met": {"type": "boolean", "description": "Только для явно заданного пользователем допущения, что все остальные условия выплаты выполнены. Не означает проверку реального полиса."},
                "event_type": {"type": "string", "enum": ["delay", "cancel", "baggage"], "description": "Тип события."},
                "delay_minutes": {"type": "integer", "minimum": 0, "maximum": 4320, "description": "Точная задержка в минутах, если сообщена."},
                "expenses_rub": {"type": "integer", "minimum": 0, "maximum": 1000000, "description": "Подтверждённые невозвратные расходы в рублях, если сообщены."},
                "carrier_proof": {"type": "boolean", "description": "Есть ли подтверждение перевозчика по словам пользователя."},
                "expense_documents": {"type": "boolean", "description": "Есть ли подтверждающие расходы документы, только если пользователь сообщил об этом."},
                "original_ticket": {"type": "boolean", "description": "Предоставлен ли исходный билет, только если пользователь сообщил об этом."},
                "boarding_pass": {"type": "boolean", "description": "Предоставлен ли посадочный талон, только если пользователь сообщил об этом."},
                "registration": {"type": "boolean", "description": "Подтверждена ли регистрация, только если пользователь сообщил об этом."},
                "risk_included": {"type": "boolean", "description": "Включён ли риск по карточке, если это сообщено или явно проверено."},
                "period_ok": {"type": "boolean", "description": "Соответствует ли событие периоду действия полиса, если это известно."},
                "territory_ok": {"type": "boolean", "description": "Соответствует ли территория условиям полиса, если это известно."},
                "purchase_location_ok": {"type": "boolean", "description": "Соответствует ли место оформления условиям, если это известно."},
                "previous_payout_paid": {"type": "boolean", "description": "Была ли уже выплата по общему лимиту, если это известно."},
            },
            "required": ["event_type"],
        },
    },
]

FUNCTIONS.append({
    "name": "compare_demo_claims",
    "description": "Запускает один и тот же программный расчёт по всем текущим учебным карточкам. Используй, если карточка ещё не выбрана и пользователь просит сравнить личный результат или сумму по карточкам. Передавай только сообщённые обстоятельства, неизвестные поля пропускай. Не вычисляй суммы самостоятельно и не трактуй учебный результат как одобрение выплаты.",
    "parameters": {
        "type": "object",
        "properties": dict(FUNCTIONS[-1]["parameters"]["properties"]),
        "required": ["event_type"],
    },
})

FUNCTIONS_BY_NAME = {function["name"]: function for function in FUNCTIONS}


def _valid_arguments(name, args):
    """Enforce the same simple typed contract that is advertised to the provider."""
    schema = FUNCTIONS_BY_NAME[name]["parameters"]
    if not isinstance(args, dict) or set(args) - schema["properties"].keys() or any(key not in args for key in schema.get("required", [])):
        return False
    types = {"boolean": bool, "integer": int, "string": str}
    for key, value in args.items():
        spec = schema["properties"][key]
        if type(value) is not types.get(spec["type"]):
            return False
        if spec.get("enum") and value not in spec["enum"]:
            return False
        if type(value) is int and not spec.get("minimum", value) <= value <= spec.get("maximum", value):
            return False
        if isinstance(value, str) and len(value) > {"query": 180, "city": 80, "origin": 80, "destination": 80}.get(key, 40):
            return False
    return True


def call_tool(name: str, arguments, handlers: dict[str, Callable]) -> dict:
    if name not in FUNCTIONS_BY_NAME:
        return {"status": "UNAVAILABLE", "message": "Запрошенный инструмент недоступен."}
    handler = handlers.get(name)
    if handler is None:
        return {"status": "UNAVAILABLE", "message": "Этот источник недоступен в текущем контексте."}
    if not _valid_arguments(name, arguments):
        return {"status": "INVALID_ARGUMENTS", "message": "Проверьте параметры выбранного инструмента."}
    try:
        result = handler(arguments)
        if not isinstance(result, dict):
            result = {"status": "OK", "result": result}
        encoded = json.dumps(result, ensure_ascii=False, default=str)
        if len(encoded) > MAX_TOOL_RESULT_CHARS:
            return {"status": "TOO_MUCH_DATA", "message": "Результат источника слишком велик. Повтори запрос с более узкой формулировкой."}
        return result
    except Exception:
        return {"status": "UNAVAILABLE", "message": "Инструмент не смог получить или обработать данные."}
