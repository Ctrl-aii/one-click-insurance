import json
import ssl
from datetime import date, datetime, timedelta, timezone
from urllib.parse import urlencode
from urllib.request import HTTPSHandler, ProxyHandler, Request, build_opener


SOURCE_NAME = "Open-Meteo"
SOURCE_URL = "https://open-meteo.com/en/docs"
API_URL = "https://api.open-meteo.com/v1/forecast"
AIRPORT_LATITUDE = 62.0933
AIRPORT_LONGITUDE = 129.7710
TIMEZONE = timezone(timedelta(hours=9))


def unavailable(status: str, arrival_date: date, checked_at: str) -> dict:
    if status == "NOT_YET_AVAILABLE":
        signal = f"Прогноз на {arrival_date.strftime('%d.%m.%Y')} ещё не опубликован для этой даты."
        recommendation = "Проверьте погоду ближе к вылету. Пока нельзя оценить погодные условия для этой поездки."
    else:
        signal = "Не удалось получить прогноз погоды."
        recommendation = "Проверьте прогноз позже и уточните статус рейса у перевозчика."
    return {
        "forecast_place": "Аэропорт Якутск (YKS)",
        "forecast_valid_for": arrival_date.isoformat(),
        "forecasted_at": checked_at,
        "risk_level": "UNKNOWN",
        "risk_label": "Погодный риск пока не оценён",
        "signal": signal,
        "recommendation": recommendation,
        "source_status": status,
        "source_name": SOURCE_NAME,
        "source_url": SOURCE_URL,
    }


def fetch_open_meteo() -> dict:
    parameters = urlencode({
        "latitude": AIRPORT_LATITUDE,
        "longitude": AIRPORT_LONGITUDE,
        "hourly": "temperature_2m,wind_gusts_10m,visibility,snowfall",
        "forecast_days": 16,
        "timezone": "Asia/Yakutsk",
    })
    request = Request(f"{API_URL}?{parameters}", headers={"Accept": "application/json"})
    opener = build_opener(ProxyHandler({}), HTTPSHandler(context=ssl.create_default_context()))
    with opener.open(request, timeout=8) as response:
        return json.load(response)


def airport_weather(arrival_date: date, today: date | None = None) -> dict:
    now = datetime.now(TIMEZONE)
    checked_at = now.isoformat()
    today = today or now.date()
    days_from_today = (arrival_date - today).days
    if days_from_today < 0:
        return {
            "forecast_place": "Аэропорт Якутск (YKS)",
            "forecast_valid_for": arrival_date.isoformat(),
            "forecasted_at": checked_at,
            "risk_level": "UNKNOWN",
            "risk_label": "Прогноз погоды недоступен",
            "signal": f"Дата {arrival_date.strftime('%d.%m.%Y')} уже прошла.",
            "recommendation": "Прогноз погоды на прошедшую дату в этом сервисе недоступен.",
            "source_status": "UNAVAILABLE",
            "source_name": SOURCE_NAME,
            "source_url": SOURCE_URL,
        }
    if days_from_today > 15:
        return unavailable("NOT_YET_AVAILABLE", arrival_date, checked_at)

    try:
        hourly = fetch_open_meteo()["hourly"]
        indices = [
            index for index, value in enumerate(hourly["time"])
            if value.startswith(arrival_date.isoformat()) and 3 <= int(value[11:13]) <= 10
        ]
        if not indices:
            return unavailable("UNAVAILABLE", arrival_date, checked_at)
        temperatures = [hourly["temperature_2m"][index] for index in indices if isinstance(hourly["temperature_2m"][index], (int, float))]
        gusts = [hourly["wind_gusts_10m"][index] for index in indices if isinstance(hourly["wind_gusts_10m"][index], (int, float))]
        visibility = [hourly["visibility"][index] for index in indices if isinstance(hourly["visibility"][index], (int, float))]
        snowfall = [hourly["snowfall"][index] for index in indices if isinstance(hourly["snowfall"][index], (int, float))]
        if not temperatures or not gusts or not visibility or not snowfall:
            return unavailable("UNAVAILABLE", arrival_date, checked_at)
        lowest_temperature = min(temperatures)
        highest_gust = max(gusts)
        lowest_visibility = min(visibility)
        total_snowfall = sum(snowfall)
    except (OSError, ValueError, KeyError, TypeError, IndexError, json.JSONDecodeError):
        return unavailable("UNAVAILABLE", arrival_date, checked_at)

    high = lowest_temperature <= -35 or highest_gust >= 70 or lowest_visibility <= 1000 or total_snowfall >= 3
    medium = lowest_temperature <= -25 or highest_gust >= 45 or lowest_visibility <= 3000 or total_snowfall >= 1
    risk_level = "HIGH" if high else "MEDIUM" if medium else "LOW"
    risk_label = {
        "HIGH": "Погода может осложнить рейс",
        "MEDIUM": "Есть погодные факторы для проверки",
        "LOW": "Сильных погодных факторов не видно",
    }[risk_level]
    signal = (
        f"Прогноз у аэропорта Якутска утром {arrival_date.strftime('%d.%m')}: "
        f"до {lowest_temperature:g} °C, порывы ветра до {highest_gust:g} км/ч, "
        f"видимость от {lowest_visibility / 1000:g} км, снег {total_snowfall:g} см."
    )
    return {
        "forecast_place": "Аэропорт Якутск (YKS)",
        "forecast_valid_for": arrival_date.isoformat(),
        "forecasted_at": checked_at,
        "risk_level": risk_level,
        "risk_label": risk_label,
        "signal": signal,
        "recommendation": "Это ориентир по погоде, а не процент задержки. Перед поездкой проверьте статус рейса у перевозчика.",
        "source_status": "LIVE",
        "source_name": SOURCE_NAME,
        "source_url": SOURCE_URL,
    }
