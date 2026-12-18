import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlparse

os.environ["PRODUCT_DATABASE_PATH"] = str(Path(__file__).resolve().parents[1] / "data" / "mobile-qa.sqlite3")
from backend import product_api, rasp, server
import uvicorn

towns = [{"id": 1, "name": "Москва", "latitude": 55.75, "longitude": 37.61, "country_code": "RU"}, {"id": 2, "name": "Санкт-Петербург", "latitude": 59.93, "longitude": 30.31, "country_code": "RU"}]
product_api.resolve_place = lambda place_id: towns[place_id - 1]
rasp.configured = lambda: True
rasp.has_airport = lambda *args: True
rasp.airport_coordinates = lambda name, lat, lon: {"latitude": lat, "longitude": lon}
rasp.search = lambda origin, destination, day: [{"number": "FV 6805", "departure": day.isoformat() + "T10:00:00+03:00", "arrival": day.isoformat() + "T11:30:00+03:00", "carrier": "Россия", "origin_airport": "Шереметьево", "destination_airport": "Пулково"}]
rasp.search_itineraries = lambda *args: (rasp.search(*args), [], True)
rasp.search_connections = lambda *args: []
product_api.gigachat_configured = lambda: False
server.gigachat_configured = lambda: False


def fixture_json(url):
    if "geocoding" in url:
        query = parse_qs(urlparse(url).query).get("name", [""])[0].lower()
        return {"results": [town for town in towns if query in town["name"].lower()]}
    first = int(datetime.now(timezone.utc).timestamp()) // 3600 * 3600
    times = list(range(first, first + 16 * 86400, 3600))
    return {"hourly": {"time": times, "temperature_2m": [-10] * len(times), "wind_gusts_10m": [15] * len(times), "snowfall": [0] * len(times), "visibility": [10000] * len(times)}}


product_api.fetch_json = fixture_json
uvicorn.run(server.app, host="127.0.0.1", port=8768)
