"""Synthetic provider boundaries; the real windowing, scoring and database paths still run."""
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit
from unittest.mock import patch

TOWNS = [
    dict(id=1, name="Москва", latitude=55.75, longitude=37.61, country_code="RU"),
    dict(id=2, name="Апатиты", latitude=67.56, longitude=33.4, country_code="RU"),
    dict(id=3, name="Казань", latitude=55.79, longitude=49.1, country_code="RU"),
]


def direct_schedule_row(day, number, origin_airport="Шереметьево", destination_airport="Казань"):
    """Provider-shaped row for HTTP tests unrelated to schedule lookup itself."""
    return dict(number=number, carrier="Учебный перевозчик", origin_airport=origin_airport,
                destination_airport=destination_airport,
                departure=f"{day}T10:00:00+03:00", arrival=f"{day}T12:00:00+03:00")


def setup_sources(stack, api, server):
    original = api.flight_weather_advice
    def schedule(origin, destination, day):
        return [dict(number="SU123" if destination["id"]==2 else "SU456", carrier="Учебный перевозчик",
                     origin_airport="Шереметьево", destination_airport="Хибины" if destination["id"]==2 else "Казань",
                     departure=day.isoformat()+"T10:00:00+03:00", arrival=day.isoformat()+"T15:00:00+03:00")]
    def data(url):
        q=parse_qs(urlsplit(url).query)
        if "geocoding" in url:
            return {"results":[t for t in TOWNS if q.get("name",[""])[0].casefold() in t["name"].casefold()]}
        assert url.startswith("https://api.open-meteo.com/"), urlsplit(url).hostname
        t=int(datetime.fromisoformat(q["start_date"][0]).replace(tzinfo=timezone.utc).timestamp())
        n=72; visibility=380 if float(q["latitude"][0])>60 else 10000
        return {"hourly":{"time":[t+3600*i for i in range(n)],"temperature_2m":[3]*n,
                          "wind_gusts_10m":[15]*n,"snowfall":[0]*n,"visibility":[visibility]*n}}
    def forecast(trip, fetch, locate, scenario=None):
        result=original(trip,fetch,locate,scenario)
        return {**result,"demo":True, "source":"Демо-сценарий", "status":"SIMULATED"}
    for owner, key, value in [
        (api,"resolve_place",lambda i:TOWNS[i-1]), (api.rasp,"configured",lambda:True),
        (api.rasp,"search",schedule),(api.rasp,"has_airport",lambda *a:True),
        (api.rasp,"airport_coordinates",lambda _,lat,lon:{"latitude":lat,"longitude":lon}),
        (api,"fetch_json",data),(api,"flight_weather_advice",forecast),
        (api,"gigachat_configured",lambda:False),(server,"gigachat_configured",lambda:False),
    ]:
        stack.enter_context(patch.object(owner,key,value))


def future_day():
    return (datetime.now(timezone.utc)+timedelta(days=2)).date().isoformat()
