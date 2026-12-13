from math import atan2, cos, radians, sin, sqrt
import re


CITY_COORDINATES = {
    "москва": (55.7558, 37.6173),
    "санкт петербург": (59.9343, 30.3351),
    "петербург": (59.9343, 30.3351),
    "питер": (59.9343, 30.3351),
    "екатеринбург": (56.8389, 60.6057),
    "казань": (55.7961, 49.1064),
    "новосибирск": (55.0084, 82.9357),
    "омск": (54.9885, 73.3242),
    "челябинск": (55.1644, 61.4368),
    "якутск": (62.0355, 129.6755),
    "сочи": (43.5855, 39.7231),
    "краснодар": (45.0355, 38.9753),
    "самара": (53.1959, 50.1002),
    "уфа": (54.7388, 55.9721),
    "пермь": (58.0105, 56.2502),
    "тюмень": (57.1522, 65.5272),
    "иркутск": (52.2864, 104.2807),
    "владивосток": (43.1155, 131.8855),
    "хабаровск": (48.4802, 135.0719),
    "ростов на дону": (47.2357, 39.7015),
    "калининград": (54.7104, 20.4522),
    "псков": (57.8194, 28.3318),
    "нижний новгород": (56.2965, 43.9361),
    "саратов": (51.5336, 46.0343),
    "волгоград": (48.708, 44.5133),
    "мурманск": (68.9585, 33.0827),
    "архангельск": (64.5393, 40.5187),
    "минеральные воды": (44.2089, 43.1383),
    "сургут": (61.254, 73.3962),
    "новый уренгой": (66.0833, 76.6333),
    "петропавловск камчатский": (53.037, 158.6559),
}


def known_city_coordinates(name: str) -> dict | None:
    normalized = re.sub(r"[^a-zа-яё]+", " ", name.casefold()).strip()
    coordinates = CITY_COORDINATES.get(normalized)
    if not coordinates:
        return None
    return {"latitude": coordinates[0], "longitude": coordinates[1]}


def estimate_ticket_price_rub(origin: dict, destination: dict) -> int:
    origin_lat = radians(float(origin["latitude"]))
    destination_lat = radians(float(destination["latitude"]))
    latitude_delta = destination_lat - origin_lat
    longitude_delta = radians(float(destination["longitude"])) - radians(float(origin["longitude"]))
    haversine = sin(latitude_delta / 2) ** 2 + cos(origin_lat) * cos(destination_lat) * sin(longitude_delta / 2) ** 2
    haversine = min(1.0, max(0.0, haversine))
    distance_km = 6371 * 2 * atan2(sqrt(haversine), sqrt(1 - haversine))
    raw_price = max(4500, 4000 + distance_km * 4.5)
    return int((raw_price + 250) // 500) * 500
