from datetime import datetime, timedelta, timezone
from math import isfinite
from urllib.parse import urlencode


def weather_factors(temperature, wind, snow, visibility):
    factors = []
    for key, value, medium, high, below, label, unit, divisor in (
        ("temperature", temperature, -25, -35, True, "мороз до", "°C", 1),
        ("wind", wind, 45, 70, False, "порывы ветра до", "км/ч", 1),
        ("snow", snow, 1, 3, False, "снегопад за интервал", "см", 1),
        ("visibility", visibility, 3000, 1000, True, "низкая видимость", "км", 1000),
    ):
        if value is None or not (value <= medium if below else value >= medium):
            continue
        level = "HIGH" if (value <= high if below else value >= high) else "MEDIUM"
        number = f"{value / divisor:g}".replace(".", ",").replace("-", "−")
        factors.append({"key": key, "level": level, "text": f"{label} {number} {unit}"})
    return factors


def weather_level(temperature, wind, snow, visibility):
    factors = weather_factors(temperature, wind, snow, visibility)
    return "HIGH" if any(item["level"] == "HIGH" for item in factors) else "MEDIUM" if factors else "UNKNOWN" if any(value is None for value in (temperature, wind, snow, visibility)) else "LOW"


def hourly_airport_forecast(airport, city, role, timestamp, coordinates, fetch, scenario=None):
    result = {"airport": airport or "Аэропорт не указан", "city": city, "role": role, "event_at": timestamp, "risk_level": "UNKNOWN", "risk_factors": [], "available": False, "reason": "Нет времени рейса с часовым поясом."}
    try:
        event = datetime.fromisoformat(timestamp)
        if event.utcoffset() is None:
            return result
    except (ValueError, TypeError):
        return result
    start, end = event - timedelta(hours=2), event + timedelta(hours=2)
    result.update(window_start=start.isoformat(), window_end=end.isoformat(), timezone=event.strftime("UTC%z"))
    if scenario == "unavailable":
        result["reason"] = "Демо-сценарий: погодные данные недоступны."
        return result
    if scenario:
        metrics = {"temperature": -5, "wind": 15, "snow": 0, "visibility": 10000} if scenario == "low" else {"temperature": -12, "wind": 75, "snow": 5, "visibility": 700}
    else:
        if not coordinates:
            result["reason"] = "Не удалось определить координаты выбранного аэропорта."
            return result
        now = datetime.now(timezone.utc)
        if start.astimezone(timezone.utc).date() < now.date() or (end.astimezone(timezone.utc).date() - now.date()).days > 15:
            result["reason"] = "Интервал вне доступного горизонта прогноза."
            return result
        url = "https://api.open-meteo.com/v1/forecast?" + urlencode({
            "latitude": coordinates["latitude"], "longitude": coordinates["longitude"],
            "hourly": "temperature_2m,wind_gusts_10m,snowfall,visibility",
            "start_date": start.astimezone(timezone.utc).date().isoformat(),
            "end_date": end.astimezone(timezone.utc).date().isoformat(),
            "timezone": "GMT", "timeformat": "unixtime",
            "wind_speed_unit": "kmh", "temperature_unit": "celsius", "precipitation_unit": "mm",
        })
        try:
            hourly = fetch(url)["hourly"]
            times = hourly["time"]
            expected = set(range(int(start.timestamp()) // 3600 * 3600 + (3600 if start.timestamp() % 3600 else 0), int(end.timestamp()) // 3600 * 3600 + 1, 3600))
            indices = [index for index, value in enumerate(times) if value in expected]
            metrics = {}
            for name, field in (("temperature", "temperature_2m"), ("wind", "wind_gusts_10m"), ("snow", "snowfall"), ("visibility", "visibility")):
                required = expected
                selected = indices
                if name == "snow":
                    last = int(end.timestamp()) // 3600 * 3600 + (3600 if end.timestamp() % 3600 else 0)
                    required = set(range(int(start.timestamp()) // 3600 * 3600 + 3600, last + 1, 3600))
                    selected = [index for index, value in enumerate(times) if value in required]
                samples = [hourly.get(field, [])[index] if index < len(hourly.get(field, [])) else None for index in selected]
                valid = [value for value in samples if isinstance(value, (int, float)) and not isinstance(value, bool) and isfinite(value) and (name == "temperature" or value >= 0)]
                aggregate = min if name in {"temperature", "visibility"} else sum if name == "snow" else max
                metrics[name] = aggregate(valid) if valid else None
                if name == "snow" and len(valid) == len(samples) and valid:
                    metrics[name] = sum(value * max(0, min(times[index], end.timestamp()) - max(times[index] - 3600, start.timestamp())) / 3600 for index, value in zip(selected, valid))
                if len(valid) != len(required) or {times[index] for index in selected} != required:
                    result["incomplete_samples"] = True
        except (OSError, ValueError, KeyError, TypeError, IndexError):
            result["reason"] = "Источник погоды недоступен или вернул некорректные данные."
            return result
    level = weather_level(**metrics)
    available = all(value is not None for value in metrics.values()) and not result.get("incomplete_samples", False)
    if not available and level == "LOW":
        level = "UNKNOWN"
    result.update(metrics=metrics, risk_level=level, risk_factors=weather_factors(**metrics), available=available, reason="" if available else "Не все часы или погодные показатели доступны.")
    return result


def flight_weather_advice(trip, fetch, locate_airport, scenario=None):
    endpoints = []
    for role, prefix, time_key in (("Вылет", "origin", "departure_at"), ("Прилёт", "destination", "arrival_at")):
        city, airport = trip.get(prefix, ""), trip.get(prefix + "_airport", "")
        coordinates = None
        if not scenario and airport and trip.get(prefix + "_lat") is not None and trip.get(prefix + "_lon") is not None:
            try:
                coordinates = locate_airport(airport, trip[prefix + "_lat"], trip[prefix + "_lon"])
            except (OSError, ValueError, KeyError, TypeError):
                coordinates = None
        endpoints.append(hourly_airport_forecast(airport, city, role, trip.get(time_key), coordinates, fetch, scenario))
    elevated = any(item["risk_level"] in {"HIGH", "MEDIUM"} for item in endpoints)
    complete = all(item["available"] for item in endpoints)
    risk = "high" if elevated else "low" if complete else "unavailable"
    title = {"high": "Повышенный погодный риск", "low": "Обычный прогноз для рейса", "unavailable": "Погодных данных недостаточно"}[risk]
    messages = []
    for item in endpoints:
        label = f"{item['role']} · {item['airport']} ({item['city']})"
        if item["risk_factors"]:
            messages.append(label + ": повышенный риск из-за факторов — " + ", ".join(factor["text"] for factor in item["risk_factors"]) + ".")
        metrics = item.get("metrics", {})
        if metrics:
            values = [f"температура {metrics['temperature']:g} °C" if metrics.get("temperature") is not None else "", f"порывы до {metrics['wind']:g} км/ч" if metrics.get("wind") is not None else "", f"видимость от {metrics['visibility'] / 1000:g} км" if metrics.get("visibility") is not None else "", f"снегопад {metrics['snow']:g} см в интервале" if metrics.get("snow") is not None else ""]
            item["summary"] = ", ".join(value for value in values if value) + ". " + item["reason"]
            messages.append(label + ": " + item["summary"])
        else:
            item["summary"] = item["reason"]
            messages.append(label + ": " + item["reason"])
    recommendation = "Погодные факторы могут осложнить рейс. Сравните условия страховок с учётом возможных расходов при задержке." if elevated else "Выраженных погодных факторов в проверенных интервалах не видно. Это не гарантирует вылет по расписанию." if complete else "Полную оценку дать нельзя. Проверьте прогноз ближе к поездке; сравнить страховки можно и без погодных данных."
    if elevated and not complete:
        recommendation += " Оценка неполная: часть погодных данных недоступна."
    return {"status": "SIMULATED" if scenario else "LIVE" if complete else "PARTIAL" if any(item.get("metrics") for item in endpoints) else "UNAVAILABLE", "source": "Демо-сценарий" if scenario else "Open-Meteo", "demo": bool(scenario), "risk": risk, "title": title, "message": " ".join(messages), "recommendation": recommendation, "notice": "Прогноз не подтверждает задержку рейса. Пороговые значения — ориентир MVP, а не ограничения аэропорта.", "airports": endpoints, "window_hours": 2, "complete": complete}
