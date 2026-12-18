"""Offline regression at /mvp/: select the second same-number departure and check its saved artifacts.
Run: CHROMIUM_PATH=/path/to/chromium python -m tests.flight_selection_ui
"""
import os
import secrets
import socket
import tempfile
import threading
import time
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

import uvicorn
from playwright.sync_api import sync_playwright
from tests.audit_browser import DemoTime, FLIGHTS, HEADERS, PLACES, forecast


def run_browser(base, rows, failed, old_started, old_release):
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH"))
        ctx = browser.new_context(locale="ru-RU", timezone_id="Asia/Yekaterinburg", viewport={"width":390, "height":844})
        ctx.route("**/*", lambda route: route.continue_() if route.request.url.startswith((base, "blob:", "data:")) else route.abort())
        page = ctx.new_page()
        page.clock.install(time=DemoTime.now())
        page.set_default_timeout(10000)
        page.goto(base + "/mvp/")
        login = ctx.request.post(base+"/api/v2/auth/register", headers=HEADERS, data={
            "login":"qa"+secrets.token_hex(5), "password":secrets.token_urlsafe(16), "agreement_accepted": True})
        assert login.status == 200
        page.evaluate("restoreFlightAccount()")
        with page.expect_request(lambda req: "/api/v2/places?" in req.url):
            page.fill("#from", "Мо")
        for _ in range(50):
            if old_started.is_set():
                break
            page.wait_for_timeout(50)
        assert old_started.is_set()
        page.fill("#from", "Москва")
        page.wait_for_selector("#fromList button")
        with page.expect_response(lambda r:r.status == 503 and "/places?" in r.url):
            old_release.set()
        page.locator("#fromList button").first.click()
        page.fill("#to", "Апат")
        page.locator("#toList button").first.click()
        page.locator(".pair button").first.click()
        day = page.locator('[data-date="2026-12-21"]')
        day.focus()
        page.keyboard.press("Enter")
        assert day.evaluate("el => el === document.activeElement")
        page.locator(".sheet > button.black").click()
        page.locator(".pair button").nth(1).click()
        for i in range(8):
            page.locator(".counter").nth(i % 2).get_by_role("button", name="+", exact=True).click()
        assert page.locator(".counter button:disabled").count() == 3
        failed.set()
        page.locator(".sheet > button.black").click()
        retry = page.get_by_role("button", name="Обновить поиск")
        retry.wait_for()
        assert "недоступен" in page.locator("#app").inner_text()
        failed.clear()
        retry.click()
        page.wait_for_selector(".scheduleResultsGrid button")
        with page.expect_response(lambda r:r.request.method=="POST" and r.url.endswith("/trips")) as response:
            page.locator(".scheduleResultsGrid button").nth(1).click()
        trip = response.value.json()
        assert response.value.status == 200 and trip["passenger_count"] == 9
        assert trip["departure_at"] == rows[1]["departure"]
        page.wait_for_selector(".weatherAdvice")
        assert "18:10" in page.locator(".flightCard .flightTimes").first.inner_text()
        page.locator(".tripPay button").first.click()
        page.fill("#checkoutEmail", "qa@example.test")
        page.fill("#checkoutPhone", "+7 900 000 00 00")
        page.click("#demoCheckoutSubmit")
        page.wait_for_selector(".confirmation")
        with page.expect_download() as download:
            page.get_by_role("button", name="Добавить в календарь", exact=False).click()
        assert "DTSTART:20261221T151000Z" in Path(download.value.path()).read_text()
        page.locator(".confirmActions button").first.click()
        assert "18:10" in page.locator(".savedTripCard .savedTripDetails").first.inner_text()
        page.reload()
        page.locator(".savedTripCard button").first.click()
        assert "18:10" in page.locator(".flightCard .flightTimes").first.inner_text()
        weather = ctx.request.get(base+"/api/v2/trips/"+trip["id"]+"/weather?scenario=high").json()
        assert weather["airports"][0]["event_at"] == rows[1]["departure"]
        browser.close()


def main():
    with tempfile.TemporaryDirectory() as d, patch.dict(os.environ, {"PRODUCT_DATABASE_PATH":d+"/p.sqlite3", "LEGACY_DATABASE_PATH":d+"/l.sqlite3"}):
        from backend import flight_weather, product_api as api, rasp, server
        rows = [dict(FLIGHTS[0]), dict(FLIGHTS[0], departure="2026-12-21T18:10:00+03:00", arrival="2026-12-21T20:40:00+03:00")]
        failed, old_started, old_release = (threading.Event() for _ in range(3))
        def fake_json(url):
            q = parse_qs(urlparse(url).query)
            if "/v1/search?" in url:
                term = q["name"][0]
                if term == "Мо":
                    old_started.set()
                    old_release.wait(10)
                    raise TimeoutError("synthetic stale response")
                return {"results":[p for p in PLACES if term.casefold() in p["name"].casefold()]}
            if "/v1/get?" in url:
                if failed.is_set():
                    raise TimeoutError("synthetic upstream failure")
                return PLACES[int(q["id"][0])-1]
            return forecast(url)

        api.datetime = flight_weather.datetime = DemoTime
        api.fetch_json = fake_json
        rasp.has_airport = rasp.configured = lambda *a:True
        rasp.airport_coordinates = lambda name,lat,lon:{"latitude":lat,"longitude":lon}
        rasp.search = lambda *a: rows
        rasp.search_itineraries = lambda *a:(rows,[],True)
        api.gigachat_configured = server.gigachat_configured = lambda:False
        with socket.socket() as sock:
            sock.bind(("127.0.0.1",0))
            base = f"http://127.0.0.1:{sock.getsockname()[1]}"
            service = uvicorn.Server(uvicorn.Config(server.app, log_level="error", access_log=False))
            thread = threading.Thread(target=service.run, kwargs={"sockets":[sock]}, daemon=True)
            thread.start()
            try:
                for _ in range(200):
                    if service.started: break
                    time.sleep(.025)
                assert service.started
                run_browser(base, rows, failed, old_started, old_release)
                print("PASS: stale lookup, day focus, passenger cap, geocoder retry, exact flight and saved artifacts")
            finally:
                old_release.set()
                service.should_exit = True
                thread.join(10)


if __name__ == "__main__":
    main()
