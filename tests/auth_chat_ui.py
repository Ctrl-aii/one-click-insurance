"""Real Chromium, local FastAPI, ephemeral synthetic SQLite, no paid calls."""
import os
import secrets
import socket
import tempfile
import threading
import time
from pathlib import Path
from unittest.mock import patch

import uvicorn
from playwright.sync_api import sync_playwright


def exercise(browser, url, width):
    ctx = browser.new_context(viewport={"width":width,"height":844}, locale="ru-RU")
    ctx.route("**/*",lambda r: r.continue_() if r.request.url.startswith(url) else r.abort())
    p=ctx.new_page(); p.set_default_timeout(6000)
    errors=[]; p.on("pageerror", lambda err: errors.append(str(err)))
    p.on("console", lambda m: errors.append(m.text) if "Invalid regular expression" in m.text else None)
    held=[]
    def hold_first(route):
        if not held: held.append(route)
        else: route.continue_()
    p.route("**/api/v2/auth/me", hold_first)
    p.goto(url+"/mvp/"); p.locator(".profileIcon").click()
    p.locator(".authTabs button:last-child").click()
    user="demo-"+secrets.token_hex(4); password=secrets.token_urlsafe(18)
    p.fill("[name=login]","русский"); p.fill("[name=password]",password)
    p.check("[name=agreement_accepted]"); p.click("#flight-auth-form [type=submit]")
    assert "латинских" in p.locator("#flight-auth-status").inner_text()
    p.fill("[name=login]",user)
    # A perfectly normal delayed session restoration must not erase a partially typed form.
    assert held; held[0].continue_()
    p.wait_for_function("location.hash==='#/home'")
    assert p.input_value("[name=login]")==user and p.input_value("[name=password]")==password and p.is_checked("[name=agreement_accepted]")
    with p.expect_response(lambda r:r.url.endswith("/auth/register")) as req: p.click("#flight-auth-form [type=submit]")
    assert req.value.status==200
    p.locator(".authSheet").wait_for(state="hidden"); p.reload();p.wait_for_function("location.hash==='#/home'")
    p.locator(".profileIcon").click(); p.get_by_text("Вы вошли как",exact=False).wait_for()
    p.locator(".authSheet button.alt").click();p.locator(".authSheet").wait_for(state="hidden")
    p.locator(".profileIcon").click();p.fill("[name=login]",user);p.fill("[name=password]",password+"-typo");p.click("#flight-auth-form [type=submit]")
    p.get_by_text("Неверный логин или пароль.",exact=True).wait_for()
    p.fill("[name=password]",password)
    with p.expect_response(lambda r:r.url.endswith("/auth/login")) as req:p.press("[name=password]","Enter")
    assert req.value.status==200
    p.locator(".authSheet").wait_for(state="hidden")
    p.locator(".assistantBannerBtn").click();p.locator("#msg").fill("а что ты умеешь")
    with p.expect_response(lambda r:r.url.endswith("/assistant")) as req:p.press("#msg","Enter")
    assert "авиарейс" in req.value.json()["answer"] and req.value.json()["mode"]=="LOCAL"
    assert not errors,errors
    ctx.close()
    print(f"PASS {width}px: form survives delayed /me, Russian and wrong-password feedback, signup, F5, logout, login, chat")


def main():
    with tempfile.TemporaryDirectory() as td, patch.dict(os.environ, {"PRODUCT_DATABASE_PATH":td+"/p.sqlite3","LEGACY_DATABASE_PATH":td+"/l.sqlite3"}):
        from backend import server, product_api
        assert product_api.DATABASE==Path(td)/"p.sqlite3" and server.DATABASE==Path(td)/"l.sqlite3"
        with patch.object(server,"gigachat_configured",return_value=False), socket.socket() as sock:
            sock.bind(("127.0.0.1",0));url="http://127.0.0.1:"+str(sock.getsockname()[1])
            service=uvicorn.Server(uvicorn.Config(server.app,log_level="error",access_log=False))
            thread=threading.Thread(target=service.run,kwargs={"sockets":[sock]},daemon=True);thread.start()
            try:
                for _ in range(200):
                    if service.started:break
                    time.sleep(.025)
                assert service.started
                with sync_playwright() as pw:
                    b=pw.chromium.launch(headless=True,executable_path=os.getenv("CHROMIUM_PATH"))
                    for width in (1440,390):exercise(b,url,width)
                    b.close()
            finally:
                service.should_exit=True;thread.join(8)
if __name__=="__main__":main()
