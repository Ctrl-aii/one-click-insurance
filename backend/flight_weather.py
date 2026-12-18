from datetime import datetime, timedelta, timezone
from math import ceil, isfinite
from urllib.parse import urlencode

from backend.assistant_contract import public_airport


def weather_factors(temperature, wind, snow, visibility):
    factors = []
    for key, value, medium, high, below, label, unit, divisor in (
        ("wind", wind, 45, 70, False, "порывы ветра до", "км/ч", 1),
        ("snow", snow, 1, 3, False, "снегопад за интервал", "см", 1),
        ("visibility", visibility, 4800, 1600, True, "низкая видимость", "км", 1000),
    ):
        if value is None or not (value < medium if below else value >= medium):
            continue
        level = "HIGH" if (value < high if below else value >= high) else "MEDIUM"
        number = f"{value / divisor:g}".replace(".", ",").replace("-", "−")
        factors.append({"key": key, "level": level, "text": f"{label} {number} {unit}"})
    return factors


def weather_level(temperature, wind, snow, visibility):
    factors = weather_factors(temperature, wind, snow, visibility)
    return "HIGH" if any(item["level"] == "HIGH" for item in factors) else "MEDIUM" if factors else "UNKNOWN" if any(value is None for value in (wind, snow, visibility)) else "LOW"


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
        metrics = {"temperature": -5, "wind": 15, "snow": 0, "visibility": 10000} if scenario == "low" else {"temperature": -31.4, "wind": 45, "snow": 1, "visibility": 1600} if scenario == "medium" else {"temperature": -12, "wind": 75, "snow": 5, "visibility": 700}
    else:
        if not coordinates:
            result["reason"] = "Не удалось определить координаты выбранного аэропорта."
            return result
        now = datetime.now(timezone.utc)
        # Snowfall is reported for the preceding hour, including a partial final hour.
        last = ceil(end.timestamp() / 3600) * 3600
        last_date = datetime.fromtimestamp(last, timezone.utc).date()
        if start.astimezone(timezone.utc).date() < now.date() or (last_date - now.date()).days > 15:
            result["reason"] = "Интервал вне доступного горизонта прогноза."
            return result
        url = "https://api.open-meteo.com/v1/forecast?" + urlencode({
            "latitude": coordinates["latitude"], "longitude": coordinates["longitude"],
            "hourly": "temperature_2m,wind_gusts_10m,snowfall,visibility",
            "start_date": start.astimezone(timezone.utc).date().isoformat(),
            "end_date": last_date.isoformat(),
            "timezone": "GMT", "timeformat": "unixtime",
            "wind_speed_unit": "kmh", "temperature_unit": "celsius", "precipitation_unit": "mm",
        })
        try:
            hourly = fetch(url)["hourly"]
            times = hourly["time"]
            expected = range(ceil(start.timestamp() / 3600) * 3600, int(end.timestamp()) + 1, 3600)
            snow_hours = range(int(start.timestamp()) // 3600 * 3600 + 3600, last + 1, 3600)
            indices = {timestamp: index for index, timestamp in enumerate(times)}
            metrics = {}
            for name, field in (("temperature", "temperature_2m"), ("wind", "wind_gusts_10m"), ("snow", "snowfall"), ("visibility", "visibility")):
                required = snow_hours if name == "snow" else expected
                series = hourly.get(field) or []
                valid = []
                for timestamp in required:
                    index = indices.get(timestamp)
                    value = series[index] if index is not None and index < len(series) else None
                    if not isinstance(value, (int, float)) or isinstance(value, bool) or not isfinite(value) or (name != "temperature" and value < 0):
                        continue
                    if name == "snow":
                        seconds = min(timestamp, end.timestamp()) - max(timestamp - 3600, start.timestamp())
                        value *= seconds / 3600
                    valid.append(value)
                aggregate = min if name in {"temperature", "visibility"} else sum if name == "snow" else max
                metrics[name] = aggregate(valid) if valid else None
                if name != "temperature" and len(valid) != len(required):
                    result["incomplete_samples"] = True
                    if name == "snow":
                        result["partial_snow"] = True
        except (OSError, ValueError, KeyError, TypeError, IndexError):
            result["reason"] = "Источник погоды недоступен или вернул некорректные данные."
            return result
    level = weather_level(**metrics)
    available = all(metrics[key] is not None for key in ("wind", "snow", "visibility")) and not result.get("incomplete_samples", False)
    if not available and level == "LOW":
        level = "UNKNOWN"
    result.update(metrics=metrics, risk_level=level, risk_factors=weather_factors(**metrics), available=available, reason=("Температура недоступна; она не влияет на уровень оценки." if metrics["temperature"] is None else "") if available else "Не все часы или оцениваемые погодные показатели доступны.")
    if result.get("partial_snow"):
        result["reason"] = "Неполные данные: известен только вклад доступных часов, полная сумма снега неизвестна."
        for factor in result["risk_factors"]:
            if factor["key"] == "snow":
                factor["text"] += " (по доступным часам, оценка неполная)"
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
    levels = [item["risk_level"] for item in endpoints]
    complete = all(item["available"] for item in endpoints)
    risk_level = "HIGH" if "HIGH" in levels else "MEDIUM" if "MEDIUM" in levels else "LOW" if complete else "UNKNOWN"
    elevated = risk_level in {"HIGH", "MEDIUM"}
    risk = risk_level.lower() if risk_level != "UNKNOWN" else "unavailable"
    title = {"HIGH": "HIGH · Выраженные погодные факторы", "MEDIUM": "MEDIUM · Умеренные погодные факторы", "LOW": "LOW · Существенных погодных факторов не выявлено", "UNKNOWN": "Погодных данных недостаточно"}[risk_level]
    messages = []
    for item in endpoints:
        label = f"{item['role']} · {item['airport']} ({item['city']})"
        if item["risk_factors"]:
            messages.append(label + ": факторы оценки — " + ", ".join(factor["text"] for factor in item["risk_factors"]) + ".")
        metrics = item.get("metrics", {})
        if metrics:
            values = [f"температура {metrics['temperature']:g} °C" if metrics.get("temperature") is not None else "", f"порывы до {metrics['wind']:g} км/ч" if metrics.get("wind") is not None else "", f"видимость от {metrics['visibility'] / 1000:g} км" if metrics.get("visibility") is not None else "", f"снегопад {metrics['snow']:g} см в интервале" if metrics.get("snow") is not None else ""]
            item["summary"] = ", ".join(value for value in values if value) + ". " + item["reason"]
            messages.append(label + ": " + item["summary"])
        else:
            item["summary"] = item["reason"]
            messages.append(label + ": " + item["reason"])
    if elevated:
        # Cite only factors that actually set the displayed level, in their own airport.
        # This sentence is also sent to the assistant: never interpolate a free-text label.
        details = []
        for endpoint in endpoints:
            factors = [f["text"] for f in endpoint["risk_factors"] if f["level"] == risk_level]
            if factors:
                airport = public_airport(endpoint["airport"])
                label = f"{endpoint['role']} · {airport}" if airport else endpoint["role"]
                details.append(label + ": " + ", ".join(factors))
        detail = "; ".join(details)
        if risk_level == "MEDIUM":
            recommendation = (f"Прогноз по аэропортам ({detail}). Эти факторы могут осложнить рейс, но не подтверждают задержку. "
                              "Сравните условия карточек: возможная выплата зависит от фактической задержки и условий полиса.")
        else:
            recommendation = (f"В проверенном интервале прогнозируются выраженные факторы ({detail}). "
                              "Такие условия могут осложнить рейс, но не гарантируют задержку. "
                              "Сравните пороги и лимиты карточек: возможная выплата зависит от условий полиса.")
    elif complete:
        recommendation = ("В проверенных интервалах существенных погодных факторов не выявлено. "
                          "Это не гарантирует вылет по расписанию. Можно сравнить условия карточек на случай задержки.")
    else:
        recommendation = ("Погодных данных недостаточно для полной оценки. Проверьте прогноз ближе к поездке. "
                          "Сравнить условия карточек можно независимо от прогноза.")
    if elevated and not complete:
        recommendation += " Оценка неполная: часть погодных данных недоступна."
    return {"status": "SIMULATED" if scenario else "LIVE" if complete else "PARTIAL" if any(item.get("metrics") for item in endpoints) else "UNAVAILABLE", "source": "Демо-сценарий" if scenario else "Open-Meteo", "demo": bool(scenario), "risk": risk, "risk_level": risk_level, "title": title, "message": " ".join(messages), "recommendation": recommendation, "notice": "Это оценка погодных факторов, а не вероятность задержки рейса. Снегопад оценивается по экспериментальным порогам MVP. Температура приведена как контекст.", "airports": endpoints, "window_hours": 2, "complete": complete}
