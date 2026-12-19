"""Offline regression for a local Chromium + FastAPI. Run: python -m tests.audit_browser."""
import os
import secrets
import socket
import tempfile
import threading
import time
from datetime import date, datetime, timezone
from pathlib import Path
from unittest.mock import patch

import uvicorn
from playwright.sync_api import sync_playwright


class DemoDate(date):
    @classmethod
    def today(cls):
        return cls(2026, 12, 17)


class DemoTime(datetime):
    @classmethod
    def now(cls, tz=None):
        return cls(2026, 12, 17, 12, tzinfo=timezone.utc).astimezone(tz)


PLACES = [
    dict(id=1, name="Москва", country_code="RU", latitude=55.75, longitude=37.61),
    dict(id=2, name="Апатиты", country_code="RU", latitude=67.57, longitude=33.39),
]
FLIGHTS = [
    dict(number="SU 1346", carrier="Аэрофлот", departure="2026-12-21T11:50:00+03:00",
         arrival="2026-12-21T14:20:00+03:00", origin_airport="Шереметьево", destination_airport="Хибины"),
    dict(number="SU 8901", carrier="Перевозчик" * 7, departure="2026-12-21T23:40:00+03:00",
         arrival="2026-12-22T02:10:00+03:00", origin_airport="Шереметьево", destination_airport="Хибины"),
]
HEADERS = {"X-Requested-With": "XMLHttpRequest"}


def forecast(url):
    first = DemoTime.now(timezone.utc).timestamp()
    return {"hourly": {
        "time": [first + 3600*i for i in range(240)], "temperature_2m": [-4]*240,
        "snowfall": [0]*240, "wind_gusts_10m": [15]*240, "visibility": [380 if "67.57" in url else 8000]*240,
    }}


def exercise(ctx, base, shots):
    errors = []
    ctx.route("**/*", lambda route: route.continue_() if route.request.url.startswith((base, "data:", "blob:")) else route.abort())
    p = ctx.new_page()
    p.clock.install(time=DemoTime.now(timezone.utc))
    p.set_default_timeout(10000)
    p.on("pageerror", lambda error: errors.append(str(error)))
    p.goto(base + "/?weatherDemo=1")
    p.wait_for_selector("#from")
    assert not p.input_value("#from") and not p.input_value("#to")

    def post(path, **data):
        reply = ctx.request.post(base + "/api/v2/" + path, headers=HEADERS, data=data)
        assert reply.status == 200, (path, reply.status)
        return reply.json()

    def trips():
        return ctx.request.get(base + "/api/v2/trips").json()["trips"]

    user = {"login": "qa" + secrets.token_hex(5), "password": secrets.token_urlsafe(16)}
    post("auth/register", **user, agreement_accepted=True)
    p.evaluate("restoreFlightAccount()")
    p.evaluate("""() => {
      const original = window.fetch;
      window.attempts = []; window.previews = 0;
      window.fetch = async (url, opts) => {
        const response = await original(url, opts);
        if (url === '/api/v2/trips' && opts?.method === 'POST') {
          attempts.push(JSON.parse(opts.body).operation_id);
          if (window.dropOnce) { window.dropOnce = false; throw Error('lost response'); }
          if (window.delayOnce) {
            window.delayOnce = false;
            await new Promise(resolve => setTimeout(resolve, 2400));
            window.lateReturned = true;
          }
        }
        if (String(url).endsWith('/claim-preview')) previews++;
        if (url === '/api/v2/assistant') await new Promise(resolve => setTimeout(resolve, 500));
        return response;
      };
    }""")

    def results():
        p.evaluate("""([places, flights]) => {
          flightState.places = {from: places[0], to: places[1]};
          from = places[0].name; to = places[1].name;
          date = '21 декабря'; counts = [2,0,0]; cls = 'Бизнес';
          flightState.flights = flights; flightState.connections = [];
          page = 10; render();
        }""", [PLACES, FLIGHTS])

    results()
    for width in (320, 375, 390, 768, 1366):
        p.set_viewport_size({"width": width, "height": 840})
        p.screenshot(path=shots / f"results-{width}.png", full_page=True, animations="disabled")
        assert p.evaluate("""() => {
          const cards = [...document.querySelectorAll('.scheduleResultsGrid .flightCard')];
          return document.documentElement.scrollWidth <= innerWidth && cards.length === 2 &&
            Math.abs(cards[0].offsetHeight - cards[1].offsetHeight) <= 1 &&
            cards.every(card => [...card.querySelectorAll('.flightTop *, .flightTimes *, .flightFooter *, button')].every(el => {
              const box = el.getBoundingClientRect(), outer = card.getBoundingClientRect();
              return box.width && box.left >= outer.left-1 && box.right <= outer.right+1 && box.bottom <= outer.bottom+1;
            }));
        }"""), width
    assert "2026-12-22" in p.locator(".flightCard").last.inner_text()
    for day, arrival in (("2026-11-30", "2026-12-01"), ("2026-12-31", "2027-01-01"), ("2026-12-31", "2026-12-30")):
        flight = dict(FLIGHTS[0], departure=day+"T21:40:00+09:00", arrival=arrival+"T22:30:00-03:00")
        assert "Прилёт " + arrival in p.evaluate("f => scheduleCard(f, 0)", flight)
        backwards = arrival < day
        first = dict(flight, destination_airport="Тестовая пересадка",
                     departure=day+("T00:15:00+14:00" if backwards else "T19:10:00+03:00"),
                     arrival=day+("T00:55:00+14:00" if backwards else "T22:20:00+03:00"))
        second = dict(flight, number="S7 123", origin_airport=first["destination_airport"],
                      departure=day+("T02:10:00+14:00" if backwards else "T23:05:00+03:00"),
                      arrival=arrival+("T22:30:00-11:00" if backwards else "T02:15:00+03:00"))
        connection = dict(legs=[first,second], transfers=[first["destination_airport"]], layovers_minutes=[75 if backwards else 45])
        arrival_label = date.fromisoformat(arrival).strftime("%d.%m.%Y")
        html = p.evaluate("i => connectionCard(i, 0)", connection)
        assert f'Прилёт: {flight["destination_airport"]} · {arrival_label}' in html
    print("B10, B11: dates and geometry passed")

    p.set_viewport_size({"width": 390, "height": 812})
    buttons = p.locator(".scheduleResultsGrid button")
    p.evaluate("window.delayOnce = true")
    buttons.first.dblclick(delay=25)
    p.wait_for_selector(".weatherAdvice h3")
    assert len(trips()) == 1 and p.evaluate("attempts.length") == 1
    results()
    p.evaluate("window.dropOnce = true")
    buttons.first.click()
    p.wait_for_selector(".scheduleResultsGrid button:enabled")
    p.wait_for_function("attempts.length === 2")
    buttons.first.click()
    p.wait_for_selector(".weatherAdvice h3")
    assert len(trips()) == 2 and p.evaluate("attempts[0] !== attempts[1] && attempts[1] === attempts[2]")
    results()
    p.evaluate("window.lateReturned = false; window.delayOnce = true")
    buttons.first.click()
    p.wait_for_function("attempts.length === 4")
    buttons.last.click()
    p.wait_for_selector(".weatherAdvice h3")
    p.wait_for_function("window.lateReturned")
    assert p.evaluate("flightState.selected.number") == "SU 8901"
    assert len(trips()) == 4 and not any(t["checkout_completed"] for t in trips())
    assert p.evaluate("document.documentElement.scrollWidth <= innerWidth")
    p.click(".insuranceLinks button:last-child")
    p.wait_for_selector(".productCompareOption")
    print("B08: double click, retry, new intent, reversed replies passed")

    def saved(page, product):
        page.evaluate("""async product => {
          await restoreFlightAccount();
          openSavedTrip(flightState.savedTrips.findIndex(item => item.product_id === product));
        }""", product)
        page.wait_for_selector(".ticketsGrid .weatherAdvice h3")

    for trip, product, amount in zip(trips(), ("ALFA-SR", "EVRO-SR"), ("0 ₽", "50 €")):
        post("trips/" + trip["id"] + "/checkout", product_id=product)
        saved(p, product)
        assert p.evaluate("document.documentElement.scrollWidth <= innerWidth")
        p.click(".ticketCalculatorAction")
        p.check("#mvp-carrier-proof")
        if product == "EVRO-SR":
            p.select_option("#mvp-territory-ok", "true")
            p.select_option("#mvp-previous-payout", "false")
        p.fill("#payoutHours", "4")
        p.fill("#payoutMinutes", "0")
        p.click("#payoutCalcSubmit")
        p.wait_for_selector(".payoutAmount")
        original = p.inner_text("#payoutCalcResult")
        preview_count = p.evaluate("previews")
        assert amount in original

        def check_form():
            assert p.inner_text("#payoutCalcResult") == original
            assert p.input_value("#payoutHours") == "4" and p.input_value("#payoutMinutes") == "0"
            assert p.is_checked("#mvp-carrier-proof") and p.evaluate("previews") == preview_count
            if product == "EVRO-SR":
                assert p.input_value("#mvp-territory-ok") == "true" and p.input_value("#mvp-previous-payout") == "false"

        p.click(".floatingAI")
        check_form()
        p.fill("#msg", "Объясни мой расчёт")
        with p.expect_response("**/api/v2/assistant") as event:
            p.click(".chatinput button")
            check_form()
        assert amount in event.value.json()["answer"]
        p.wait_for_function("amount => document.querySelector('#chatLog .bubble.ai:last-of-type > div')?.innerText.includes(amount)",arg=amount)
        assert p.locator("#chatLog .answerMode").count() == 0
        check_form()
        p.click(".floatingChat .close")
        check_form()
        p.fill("#payoutMinutes", "1")
        assert not p.locator(".payoutAmount").count()
        if product == "EVRO-SR":
            p.fill("#payoutMinutes", "0")
            for territory, previous, expected in (("false", "false", "0 €"), ("", "false", "—"), ("true", "true", "0 €"), ("true", "", "—")):
                p.select_option("#mvp-territory-ok", territory)
                p.select_option("#mvp-previous-payout", previous)
                p.click("#payoutCalcSubmit")
                assert p.inner_text(".payoutAmount") == expected
    assert sum(t["checkout_completed"] for t in trips()) == 2
    print("B03, B05, K03: state, program amounts and unknowns passed")
    partial = trips()[2]["id"]
    post("trips/" + partial + "/policy", product_id="ALFA-SR")
    assert any(t["id"] == partial and t["policy_id"] and not t["checkout_completed"] for t in trips())
    p.evaluate("restoreFlightAccount()")
    assert p.evaluate("flightState.savedTrips.length === 2")
    print("R01: a policy alone does not appear among completed trips")
    p.evaluate("""() => {
        const original = window.fetch;
        window.fetch = async (...args) => {
          const result = await original(...args);
          if (String(args[0]).endsWith('/claim-preview')) {
            await new Promise(resolve => setTimeout(resolve, 750));
            window.staleReceived = true;
          }
          return result;
        };
    }""")
    p.select_option("#mvp-previous-payout", "false")
    p.click("#payoutCalcSubmit")
    p.fill("#payoutHours", "5")
    p.wait_for_function("window.staleReceived")
    assert not p.locator(".payoutAmount").count()
    tab = ctx.new_page()
    tab.goto(base + "/?weatherDemo=1")
    for page, scenario in ((p, "high"), (tab, "low")):
        saved(page, "EVRO-SR")
        page.evaluate("scenario => setWeatherScenario(scenario)", scenario)
        page.wait_for_function("s => flightState.weather.demo && flightState.weather.risk === s", arg=scenario)
    for page, marker in ((p, "700 м"), (tab, "LOW")):
        page.click(".floatingAI")
        page.fill("#msg", "Почему мне предлагают страховку?")
        with page.expect_response("**/api/v2/assistant") as event:
            page.click(".chatinput button")
        assert marker in event.value.json()["answer"]
    tab.close()
    p.click(".floatingChat .close")
    print("B02: distinct recommendations in two tabs passed")
    p.evaluate("logoutFlight()")
    assert not p.input_value("#from") and not p.input_value("#to")
    post("auth/register", login="qa" + secrets.token_hex(5), password=secrets.token_urlsafe(16), agreement_accepted=True)
    for reload in (False, True):
        if reload:
            p.reload()
        p.evaluate("restoreFlightAccount()")
        assert p.evaluate("""!from && !to && !date && !flightState.places.from && !flightState.places.to &&
             !flightState.tripId && !flightState.selected && !mvpPolicy && !mvpClaimPreview &&
             counts.join() === '1,0,0' && cls === 'Эконом' && !checkoutDraft.phone && !checkoutDraft.email""")
        assert not trips()
    post("auth/logout")
    post("auth/login", **user)
    assert sum(t["checkout_completed"] for t in trips()) == 2
    assert not errors, errors
    print("B09: account isolation and re-login passed")


def main():
    with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"PRODUCT_DATABASE_PATH": str(Path(folder)/"product.sqlite3")}):
        from backend import flight_weather, product_api, rasp, server
        server.DATABASE = Path(folder)/"policies.sqlite3"
        product_api.date = DemoDate
        product_api.datetime = DemoTime
        flight_weather.datetime = DemoTime
        product_api.gigachat_configured = server.gigachat_configured = lambda: False
        product_api.resolve_place = lambda place_id: PLACES[place_id-1]
        product_api.fetch_json = forecast
        rasp.configured = lambda: True
        rasp.airport_coordinates = lambda name, lat, lon: {"latitude": lat, "longitude": lon}
        rasp.search = lambda *args: FLIGHTS
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            base = "http://127.0.0.1:" + str(sock.getsockname()[1])
            print(f"Test server {base}, PID {os.getpid()}")
            service = uvicorn.Server(uvicorn.Config(server.app, log_level="error", access_log=False))
            thread = threading.Thread(target=service.run, kwargs={"sockets": [sock]}, daemon=True)
            thread.start()
            try:
                for _ in range(200):
                    if service.started:
                        break
                    time.sleep(.025)
                assert service.started
                shots = Path(os.getenv("AUDIT_SHOTS", folder))
                shots.mkdir(parents=True, exist_ok=True)
                with sync_playwright() as pw:
                    browser = pw.chromium.launch(headless=True, executable_path=os.getenv("CHROMIUM_PATH"))
                    exercise(browser.new_context(locale="ru-RU", timezone_id="Asia/Yekaterinburg"), base, shots)
                    browser.close()
            finally:
                service.should_exit = True
                thread.join(10)


if __name__ == "__main__":
    main()
