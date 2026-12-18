"""Playwright through the served MVP and two ordinary browser tabs; no external network."""
from contextlib import ExitStack
from datetime import date, timedelta
import json, os, secrets, socket, tempfile, threading, time
from pathlib import Path
from unittest.mock import patch
import uvicorn
from playwright.sync_api import sync_playwright
from tests.widget_context_fixture import setup_sources, future_day
from tests.test_connections import sample


def check_saved_trip_search(page, url, post, seed_archived_trip):
    """Viewing a saved ticket is not a search, even after reload or browser history."""
    ticket_day = future_day()
    draft_day = (date.fromisoformat(ticket_day) + timedelta(days=1)).isoformat()
    trip = post("/trips", origin_id=2, destination_id=3, departure_date=ticket_day,
                flight_number="SU456", schedule_selected=True, passenger_count=3, flight_class="Бизнес")
    post("/trips/" + trip["id"] + "/checkout", product_id="EVRO-SR")
    ticket_url = url + "/mvp/#/trips/" + trip["id"]
    home = page.locator("a[data-section=home]")
    trips = page.locator("a[data-section=trips]")

    def check_ticket():
        card = page.locator(".ticketsGrid .flightCard")
        card.wait_for()
        assert page.url == ticket_url
        assert ["Апатиты", "Казань"] == card.locator(".flightTimes > div:not(.flightLine) small:last-child").all_text_contents()
        assert "3 пассажир(а)" in card.inner_text() and "Бизнес" in card.inner_text()
        ctx = page.evaluate("window.currentAssistantTripContext()")
        assert (ctx["origin"], ctx["destination"], ctx["flight_number"]) == ("Апатиты", "Казань", "SU456")

    def open_ticket():
        trips.click()
        page.locator(".savedTripCard", has_text="Апатиты — Казань").get_by_role("button").click()
        check_ticket()

    def check_home(origin="", destination=""):
        page.locator("#from").wait_for()
        values = [page.input_value("#from"), page.input_value("#to")]
        assert values == [origin, destination], ("Search form inherited a saved trip", values)
        assert page.evaluate("window.currentAssistantTripContext()") is None

    # Actual entry and navigation controls, including direct URL in a new document.
    page.goto(ticket_url)
    check_ticket()
    home.click()
    check_home()
    assert "1 , эконом" in page.locator(".pair").first.inner_text() and "Когда" in page.locator(".pair").first.inner_text()
    page.fill("#from", "Мос")
    page.go_back()
    check_ticket()
    page.go_forward()
    check_home("Мос")
    open_ticket()
    page.locator(".brand").click()
    check_home("Мос")

    # Keep actual selected place IDs, the calendar, and passenger/class controls, not just their text.
    for field, city in [("from", "Москва"), ("to", "Апатиты")]:
        page.fill("#" + field, city)
        page.locator("#" + field + "List button").first.click()
    page.locator(".pair button").first.click()
    page.locator(f'[data-date="{draft_day}"]').click()
    page.locator(".sheet > button.black").click()
    page.locator(".pair button").nth(1).click()
    page.locator(".counter").nth(1).get_by_role("button", name="+").click()
    page.get_by_role("button", name="Первый", exact=True).click()
    page.keyboard.press("Escape")
    original_controls = page.locator(".pair").first.inner_text()
    open_ticket()
    home.click()
    check_home("Москва", "Апатиты")
    assert page.locator(".pair").first.inner_text() == original_controls
    page.go_back()
    check_ticket()
    page.go_forward()
    check_home("Москва", "Апатиты")

    with page.expect_request(lambda r: "/api/v2/flights?" in r.url) as req:
        page.get_by_role("button", name="Найти билеты", exact=True).click()
    assert "origin_id=1" in req.value.url and "destination_id=2" in req.value.url
    page.locator(".scheduleResultsGrid button").first.wait_for()
    open_ticket()
    page.go_back()
    page.locator(".savedTripCard").first.wait_for()
    page.go_back()
    page.locator(".scheduleResultsGrid button").first.wait_for()
    assert page.locator("#app h1").inner_text() == "Москва — Апатиты"
    with page.expect_response(lambda r: r.url.endswith("/trips") and r.request.method == "POST") as created:
        page.locator(".scheduleResultsGrid button").first.click()
    data = created.value.json()
    assert (data["origin"], data["destination"], data["passenger_count"], data["flight_class"]) == ("Москва", "Апатиты", 2, "Первый")
    assert data["departure_date"] == draft_day

    # New results and Back never present a connecting flight for selection.
    page.go_back()
    page.locator(".scheduleResultsGrid button").first.wait_for()
    assert page.locator(".scheduleResultsGrid .connectionCard").count() == 0

    # Existing trips from before the product change are still readable.
    archived = seed_archived_trip(draft_day)
    page.goto(url + "/mvp/#/trips/" + archived)
    detail=page.locator(".ticketsGrid .connectionCard")
    detail.wait_for()
    page.reload()
    detail.wait_for()
    assert "SU 101" in detail.inner_text() and "S7 202" in detail.inner_text() and "85 мин" in detail.inner_text()
    assert "Смена аэропорта" in detail.inner_text()
    assert page.get_by_role("button", name="Перейти к оформлению").count()==0
    assert "Без пересадок" not in page.locator("#app").inner_text()
    assert detail.locator(".connectionLeg").evaluate_all("""legs => {
        if (legs.length !== 2 || legs[0].getBoundingClientRect().bottom >= legs[1].getBoundingClientRect().top) return false;
        return legs.every(leg => {
            const rows = [...leg.querySelectorAll("strong, small")].map(row => row.getBoundingClientRect());
            return rows.length === 3 && rows.every((r,i) => !i || r.top > rows[i-1].bottom);
        });
    }""")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


def exercise(browser, url, width, seed_archived_trip):
    context=browser.new_context(viewport={"width":width,"height":844},locale="ru-RU")
    context.route("**/*",lambda r:r.continue_() if r.request.url.startswith(url+"/") else r.abort())
    context.set_default_timeout(6000)
    p=context.new_page()
    errors=[]
    p.on("pageerror",lambda e:errors.append(str(e)))
    def post(path,**body):
        res=context.request.post(url+"/api/v2"+path,headers={"X-Requested-With":"XMLHttpRequest"},data=body)
        assert res.ok,(res.status,res.text())
        return res.json()
    def trip(dest,product="draft"):
        t=post("/trips",origin_id=1,destination_id=dest,departure_date=future_day(),flight_number="SU123" if dest==2 else "SU456",schedule_selected=True)
        if product!="draft":post("/trips/"+t["id"]+"/checkout",product_id=product)
        return t["id"]
    def open_trip(pg,tid,saved=False):
        pg.goto(url+"/mvp/?weatherDemo=1#/"+("trips" if saved else "flight")+"/"+tid)
        pg.wait_for_function("([id,n])=>flightState.tripId===id && page===n && flightState.weather?.snapshot_id && document.querySelector('.weatherAdvice')?.textContent.includes('Прогноз ±2 часа')",arg=[tid,5 if saved else 1])
    def open_chat(pg):
        if not pg.locator("#msg").count():pg.locator(".floatingAI").click()
    def close(pg):
        if pg.locator("#msg").count():pg.get_by_role("button",name="Закрыть чат",exact=True).click()
    def send(pg,q,button=False):
        if not button:open_chat(pg);pg.locator("#msg").fill(q)
        with pg.expect_response(lambda r:r.url.endswith("/assistant")) as resp:
            if button:pg.get_by_role("button",name="Почему мне это полезно?").click()
            else:pg.locator("#msg").press("Enter")
        r=resp.value; data=r.json(); assert r.ok,data
        pg.locator(".bubble.ai").last.get_by_text("Ответ",exact=True).wait_for()
        try: pg.wait_for_function("txt=>document.querySelector('#chatLog')?.innerText.includes(txt)",arg=data["answer"][:55])
        except Exception:
            print("UI mismatch at",pg.url.split("#")[0],"answer:",data["answer"][:75],"display:",pg.locator("#chatLog").inner_text()[-450:],"errors:",errors,flush=True)
            raise
        return data,r.request.post_data_json
    user="qa-"+secrets.token_hex(4)
    post("/auth/register",login=user,password="demo-only-password",agreement_accepted=True)
    check_saved_trip_search(p, url, post, lambda day: seed_archived_trip(user, day))
    high=trip(2); low=trip(3)
    open_trip(p,high)
    assert "Хибины" in p.locator(".weatherAdvice").inner_text() and "0,38 км" in p.locator(".weatherAdvice").inner_text()
    r,body=send(p,"",button=True)
    assert body["entry_point"]=="widget_benefit" and body["weather_snapshot_id"] and r["mode"]=="LOCAL"
    for t in ("380 м","Хибины","13:00","17:00","UTC+03:00"):assert t in r["answer"]
    r,_=send(p,"А почему?");assert "380 м" in r["answer"]
    r,_=send(p,"Почему туман может повлиять на рейс?");assert "Хибины" not in r["answer"]
    # Hold an ordinary request while opening a new conversation.
    held=[];p.route("**/api/v2/assistant",lambda rt:held.append(rt),times=1)
    p.fill("#msg","Чё тут за риск?");p.press("#msg","Enter");p.wait_for_timeout(100);assert len(held)==1
    p.get_by_role("button",name="Новый чат").click();held[0].continue_()
    p.wait_for_timeout(120)
    assert "380 м" not in p.locator("#chatLog").inner_text()
    # Two independent visible levels on the same or different trip, one cookie session.
    p2=context.new_page();open_trip(p2,low)
    r,b2=send(p2,"",True);assert "LOW" in r["answer"] and "380 м" not in r["answer"]
    r,b=send(p,"Что значит эта плашка сверху?");assert "380 м" in r["answer"] and b["history"]==[]
    assert b2["trip_id"]!=b["trip_id"]
    close(p);close(p2)
    # Choosing or clearing a product updates this flight, without adding a history entry.
    flight_url = p.url
    history_length = p.evaluate("history.length")
    insurance = p.locator(".tripPolicyOption")
    total = p.locator(".tripPay")
    for idx, name, price in ((0, "АльфаТревел", "133,30"), (1, "Евроинс", "428,66")):
        insurance.nth(idx).get_by_role("button", name="Выбрать за", exact=False).click()
        assert p.url == flight_url
        assert p.evaluate("history.length") == history_length
        assert insurance.locator(".tripPolicyClear").count() == 1
        assert name in p.locator(".tripPolicyOption.isSelected strong").inner_text()
        assert price in total.inner_text()
    insurance.nth(1).get_by_role("button", name="снять выбор", exact=False).press("Enter")
    assert p.url == flight_url and insurance.locator(".tripPolicyClear").count() == 0
    assert "Страховка: 0" in total.inner_text()
    insurance.nth(0).get_by_role("button", name="Выбрать за", exact=False).press("Enter")
    p.reload()
    insurance.nth(0).locator(".tripPolicyClear").wait_for()
    assert p.url == flight_url and "133,30" in total.inner_text()
    p.get_by_role("button", name="Перейти к оформлению", exact=True).click()
    p.get_by_role("heading", name="Демо-оформление поездки").wait_for()
    assert "/checkout/" in p.url and "133,30" in p.locator("#app").inner_text()
    p.go_back()
    insurance.nth(0).locator(".tripPolicyClear").wait_for()
    assert p.url == flight_url
    for product in ("ALFA-SR","EVRO-SR",None):
        saved=trip(2,product);open_trip(p,saved,True)
        r,b=send(p,"Что с погодой в аэропорту прилёта?")
        assert b["product_id"]==product and b["trip_id"]==saved and "380 м" in r["answer"] and b["history"]==[]
        if product:
            q="Сколько стоит "+("Евроинс" if product=="ALFA-SR" else "Альфа")+"?"
            result,_=send(p,q)
            assert ("428,66" if product=="ALFA-SR" else "133,30") in result["answer"]
        close(p)
    # Normal logout in the other tab clears both tabs. Re-login with a second fixture account.
    old=[];open_chat(p)
    # Start an old-owner ordinary request; capture its valid response, delay only delivery.
    p.route("**/api/v2/assistant",lambda rt:old.append((rt,rt.fetch())),times=1)
    p.fill("#msg","Что с погодой в аэропорту прилёта?");p.press("#msg","Enter")
    p.wait_for_timeout(100);assert old
    p2.locator(".profileIcon").click();p2.get_by_role("button",name="Выйти",exact=True).click()
    p.wait_for_function("location.hash==='#/home'")
    old[0][0].fulfill(response=old[0][1]);p.wait_for_timeout(75)
    assert "Хибины" not in p.locator("#app").inner_text()
    post("/auth/register",login=user+"b",password="demo-only-password",agreement_accepted=True)
    second=trip(3);open_trip(p,second)
    r,b=send(p,"",True);assert b["history"]==[] and "Казань" in r["answer"] and "Хибины" not in p.locator("#chatLog").inner_text()
    assert not errors,errors
    context.close()
    print("PASS",width,"saved ticket/search isolation, partial and selected draft, history/results/reselection, widget button, 380m, follow-up, general, delayed/new chat, tabs, cards, saved trips, logout, own second account")


def main():
    with ExitStack() as stack:
        d=Path(stack.enter_context(tempfile.TemporaryDirectory()))
        stack.enter_context(patch.dict(os.environ,{"PRODUCT_DATABASE_PATH":str(d/"p.sqlite3"),"LEGACY_DATABASE_PATH":str(d/"l.sqlite3")}))
        from backend import product_api as api, server
        assert api.DATABASE==d/"p.sqlite3" and server.DATABASE==d/"l.sqlite3"
        setup_sources(stack,api,server)

        def seed_archived_trip(login, day):
            query_day = date.fromisoformat(day)
            itinerary, = api.rasp._connections([sample(query_day)],query_day)
            trip_id = secrets.token_hex(16)
            with api.database() as db:
                owner = db.execute("SELECT id FROM users WHERE login=?", (login,)).fetchone()[0]
                db.execute("""INSERT INTO trips
                    (id,user_id,origin,destination,destination_lat,destination_lon,departure_date,flight_number,
                     created_at,flight_source,checkout_completed,itinerary_json)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (trip_id,owner,"Москва","Апатиты",67.56,33.4,day,"SU 101 + S7 202",day,
                     "YANDEX_RASP_CONNECTION",1,json.dumps(itinerary,ensure_ascii=False)))
            return trip_id

        sock=stack.enter_context(socket.socket());sock.bind(("127.0.0.1",0))
        url="http://127.0.0.1:"+str(sock.getsockname()[1])
        service=uvicorn.Server(uvicorn.Config(server.app,log_level="error",access_log=False))
        t=threading.Thread(target=service.run,kwargs={"sockets":[sock]},daemon=True);t.start()
        try:
            for _ in range(200):
                if service.started:break
                time.sleep(.025)
            assert service.started
            with sync_playwright() as pw:
                b=pw.chromium.launch(headless=True,executable_path=os.environ.get("CHROMIUM_PATH"))
                for width in (1440,390):exercise(b,url,width,seed_archived_trip)
                b.close()
        finally:
            service.should_exit=True;t.join(8)

if __name__=="__main__": main()
