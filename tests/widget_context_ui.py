"""Playwright through the served MVP and two ordinary browser tabs; no external network."""
from contextlib import ExitStack
import os, secrets, socket, tempfile, threading, time
from pathlib import Path
from unittest.mock import patch
import uvicorn
from playwright.sync_api import sync_playwright
from tests.widget_context_fixture import setup_sources, future_day


def exercise(browser, url, width):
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
    # Choose a product without reusing a turn from the old selection; exercise browser back.
    p.locator(".tripPolicyOption button").last.click()
    p.wait_for_function("location.hash.includes('/checkout/') || document.querySelector('.tripPolicySelected')")
    if "/checkout/" in p.url:p.go_back();p.wait_for_timeout(80)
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
    print("PASS",width,"widget button, 380m, follow-up, general, delayed/new chat, tabs, cards, saved trips, logout, own second account")


def main():
    with ExitStack() as stack:
        d=Path(stack.enter_context(tempfile.TemporaryDirectory()))
        stack.enter_context(patch.dict(os.environ,{"PRODUCT_DATABASE_PATH":str(d/"p.sqlite3"),"LEGACY_DATABASE_PATH":str(d/"l.sqlite3")}))
        from backend import product_api as api, server
        assert api.DATABASE==d/"p.sqlite3" and server.DATABASE==d/"l.sqlite3"
        setup_sources(stack,api,server)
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
                for width in (1440,390):exercise(b,url,width)
                b.close()
        finally:
            service.should_exit=True;t.join(8)

if __name__=="__main__": main()
