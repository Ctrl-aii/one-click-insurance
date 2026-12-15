def weather_advice(city, target, temperature=None, wind=None, snow=None, scenario=None):
    demo = scenario is not None
    if scenario == "low":
        temperature, wind, snow = -5, 15, 0
    elif scenario == "high":
        temperature, wind, snow = -12, 75, 5
    available = scenario != "unavailable" and all(value is not None for value in (temperature, wind, snow))
    factors = []
    if available:
        if snow >= 3:
            factors.append(f"снегопад до {snow:g} см за сутки")
        if wind >= 70:
            factors.append(f"порывы ветра до {wind:g} км/ч")
        if temperature <= -35:
            factors.append(f"мороз до {temperature:g} °C")
    if not available:
        message = "Прогноз недоступен. Оценить погодные факторы пока нельзя."
        recommendation = "Проверьте прогноз ближе к вылету. Сравнить условия страховок можно и без погодных данных."
    elif factors:
        message = "По прогнозу в городе вылета " + ", ".join(factors) + ". Эти условия могут повлиять на рейс."
        recommendation = "Если хотите защититься от расходов при задержке, сравните условия страховок. Выплата зависит от условий выбранного полиса и подтверждения события."
    else:
        message = "По прогнозу в городе вылета выраженных погодных факторов не видно."
        recommendation = "Это не гарантирует вылет по расписанию. Сравните условия страховок с учётом возможных расходов при задержке."
    return {
        "status": "SIMULATED" if demo else "LIVE" if available else "UNAVAILABLE",
        "source": "Демо-сценарий" if demo else "Open-Meteo",
        "demo": demo, "city": city, "date": target,
        "risk": "unavailable" if not available else "high" if factors else "low",
        "message": message, "recommendation": recommendation,
        "notice": "Прогноз не подтверждает задержку рейса.",
    }
