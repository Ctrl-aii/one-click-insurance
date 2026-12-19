"""Public UI entry, six Chromium viewport sizes. Uses private temporary synthetic SQLite only."""
import os
import secrets
import socket
import subprocess
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse
import uvicorn
from playwright.sync_api import sync_playwright
from tests.audit_browser import PLACES, FLIGHTS, DemoTime, forecast


def calendar_edges(browser, base):
    for zone, instant, yesterday, today in [
        ("Asia/Yekaterinburg","2026-12-17T19:30:00+00:00","2026-12-17","2026-12-18"),
        ("America/Los_Angeles","2026-12-18T01:30:00+00:00","2026-12-16","2026-12-17"),
        ("UTC","2027-01-01T00:01:00+00:00","2026-12-31","2027-01-01"),
        ("UTC","2028-02-29T10:00:00+00:00","2028-02-28","2028-02-29"),
        ("Asia/Yekaterinburg","2026-12-17T18:59:50+00:00","2026-12-16","2026-12-17"),
    ]:
        ctx=browser.new_context(timezone_id=zone,locale="ru-RU")
        ctx.route("**/*",lambda r:r.continue_() if r.request.url.startswith(base) else r.abort())
        p=ctx.new_page(); p.clock.install(time=datetime.fromisoformat(instant))
        p.goto(base+"/mvp/");p.locator(".pair button").first.click()
        btn=lambda d:p.locator("[data-date='"+d+"']")
        assert not btn(yesterday).count() or btn(yesterday).is_disabled()
        assert btn(today).is_enabled()
        if "18:59:50" in instant:
            btn(today).click(); p.clock.fast_forward(12000)
            assert btn(today).is_disabled() and btn("2026-12-18").is_enabled()
            assert not p.locator(".chosen[data-date]").count()
        ctx.close()
        print("PASS calendar",zone,instant,flush=True)


def run_flow(browser, base, width, product):
    ctx=browser.new_context(viewport={"width":width,"height":820},locale="ru-RU",timezone_id="Asia/Yekaterinburg")
    ctx.route("**/*",lambda r:r.continue_() if r.request.url.startswith((base,"blob:","data:")) else r.abort())
    p=ctx.new_page(); p.set_default_timeout(7000)
    p.clock.install(time=datetime(2026,12,17,12,tzinfo=timezone.utc)); errors=[]
    p.on("pageerror",lambda e:errors.append(str(e)))
    p.goto(base+"/mvp/"); p.wait_for_function("location.hash==='#/home'")
    click=lambda css:p.locator(css).first.click()
    def ask(q):
        answer_bodies=p.locator("#chatLog .bubble.ai > div")
        previous_count=answer_bodies.count()
        p.fill("#msg",q)
        with p.expect_response(lambda r:r.url.endswith("assistant")) as resp: p.press("#msg","Enter")
        r=resp.value.json()
        answer_bodies.nth(previous_count).wait_for()
        assert p.locator("#chatLog .answerMode").count() == 0
        return r
    click(".assistantBannerBtn")
    assert not p.is_checked("#externalAiConsent")
    assert "Евроинс" in ask("Какие есть страховки?")["answer"]
    p.fill("#msg","черновик"); p.keyboard.press("Escape")
    assert not p.locator(".floatingChat").count() and p.locator(".assistantBannerBtn").evaluate("e=>e===document.activeElement")
    click(".assistantBannerBtn"); assert p.input_value("#msg")=="черновик";p.keyboard.press("Escape")
    click(".profileIcon");click(".authTabs button:last-child")
    p.keyboard.press("Escape");assert p.locator(".profileIcon").evaluate("e=>e===document.activeElement")
    click(".profileIcon");click(".authTabs button:last-child")
    p.fill("[name=login]","demo"+secrets.token_hex(4));p.fill("[name=password]",secrets.token_urlsafe(16))
    p.check("[name=agreement_accepted]");click("#flight-auth-form button[type=submit]")
    p.locator("#flight-auth-form").wait_for(state="hidden")
    p.fill("#from","Моск");click("#fromList button");p.fill("#to","Апат");click("#toList button")
    click(".pair button");click('[data-date="2026-12-21"]'); click(".sheet > button.black")
    click("section:has(.searchfields) > button.black");click(".scheduleResultsGrid button")
    p.wait_for_selector(".weatherAdvice")
    if product is not None:
        click(".insuranceLinks button:last-child");p.locator(".productCompareOption button").nth(product).click()
    if not p.locator("#demoCheckoutSubmit").count(): click(".tripPay button")
    quoted=p.locator(".checkoutSummary .checkoutTotal strong").inner_text()
    expected=("133,30","428,66")[product] if product is not None else "0"
    assert expected in p.locator(".checkoutPriceLine").nth(1).inner_text()
    p.reload();p.wait_for_selector("#demoCheckoutSubmit")
    assert quoted==p.locator(".checkoutSummary .checkoutTotal strong").inner_text()
    assert expected in p.locator(".checkoutPriceLine").nth(1).inner_text()
    p.fill("#checkoutEmail","demo@example.test");p.fill("#checkoutPhone","+7 900 000 00 00")
    click("#demoCheckoutSubmit");p.wait_for_selector(".confirmation")
    with p.expect_download() as dl:click('button:has-text("Скачать билет")')
    text=" ".join(subprocess.check_output(["pdftotext",str(dl.value.path()),"-"]).decode().split())
    for item in ("SU 1346","Москва","Апатиты","21.12.2026","не действителен для посадки",
                 {0:"АльфаТревел",1:"Евроинс",None:"без страховки"}[product]):assert item in text,(width,item)
    click(".confirmActions button");p.wait_for_selector(".savedTripCard")
    p.reload();p.wait_for_selector(".savedTripCard");click(".savedTripCard button")
    p.wait_for_selector(".ticketsGrid"); u=p.url
    p.go_back();p.wait_for_selector(".savedTripCard");p.go_forward();p.wait_for_selector(".ticketsGrid")
    p.reload();p.wait_for_selector(".ticketsGrid");assert p.url==u
    if product is not None:
        click(".ticketCalculatorAction");p.check("#mvp-carrier-proof")
        if product==1:
            p.select_option("#mvp-territory-ok","true");p.select_option("#mvp-previous-payout","false")
        p.fill("#payoutHours","4");p.fill("#payoutMinutes","0");click("#payoutCalcSubmit")
        symbol=("0 ₽","50 €")[product]
        assert p.locator(".payoutAmount").inner_text()==symbol
        click(".floatingAI")
        r=ask("Объясни мой расчёт")
        assert r["mode"]=="LOCAL" and symbol in r["answer"]
        p.keyboard.press("Escape");assert p.locator(".payoutAmount").inner_text()==symbol
    assert p.evaluate("document.documentElement.scrollWidth<=innerWidth")
    click(".profileIcon");click(".authSheet button.alt");p.wait_for_selector("#from");assert not errors,errors
    ctx.close()
    print(f"PASS {width}px {('без страховки' if product is None else ['Альфа','Евроинс'][product])}: UI/PDF/history/focus/logout",flush=True)


def main():
    with tempfile.TemporaryDirectory() as td, patch.dict(os.environ,{"PRODUCT_DATABASE_PATH":td+"/product.sqlite3",
              "LEGACY_DATABASE_PATH":td+"/legacy.sqlite3"}):
        from backend import server,product_api as pa,rasp,flight_weather
        assert pa.DATABASE.resolve()==Path(td,"product.sqlite3") and server.DATABASE==Path(td,"legacy.sqlite3")
        def fetch(url):
            if "geocoding" in url:
                q=parse_qs(urlparse(url).query)["name"][0].lower()
                return {"results":[p for p in PLACES if q in p["name"].lower()]}
            return forecast(url)
        pa.resolve_place=lambda i:PLACES[i-1]
        pa.fetch_json=fetch;rasp.has_airport=lambda *args:True;rasp.configured=lambda:True
        rasp.airport_coordinates=lambda name,lat,lon:{"latitude":lat,"longitude":lon}
        rasp.search=lambda *a:FLIGHTS
        server.gigachat_configured=pa.gigachat_configured=lambda:False
        flight_weather.datetime=pa.datetime=DemoTime
        with socket.socket() as sock:
            sock.bind(("127.0.0.1",0));base="http://127.0.0.1:"+str(sock.getsockname()[1])
            service=uvicorn.Server(uvicorn.Config(server.app,log_level="error",access_log=False))
            thread=threading.Thread(target=service.run,kwargs={"sockets":[sock]},daemon=True);thread.start()
            try:
                for _ in range(200):
                    if service.started:break
                    time.sleep(.025)
                assert service.started
                with sync_playwright() as pw:
                    browser=pw.chromium.launch(headless=True,executable_path=os.getenv("CHROMIUM_PATH"))
                    calendar_edges(browser,base)
                    for width,product in zip((320,360,390,430,768,1280),(0,1,None,0,1,None)):
                        run_flow(browser,base,width,product)
                    browser.close()
            finally:
                service.should_exit=True;thread.join(10)


if __name__=="__main__":
    main()
