"""Public UI layout regression; no credentials, vendor calls or existing database.

Run: python -m tests.redesign_layout
Optional: CHROMIUM_PATH and REDESIGN_SCREENSHOTS (directory for viewport PNGs).
"""
import os
import socket
import tempfile
import threading
import time
from pathlib import Path
from unittest.mock import patch

import uvicorn
from playwright.sync_api import sync_playwright


SIZES = ((320, 720), (390, 844), (480, 870), (768, 1024), (1024, 768),
         (1280, 720), (1440, 900), (1734, 907), (1920, 1080), (2560, 1440),
         (3840, 2160))
CAPTURE = {(390, 844), (768, 1024), (1440, 900), (1734, 907), (1920, 1080)}
CENTER_IS_ACTION = """e => {const r=e.getBoundingClientRect();
 const hit=document.elementFromPoint(r.x+r.width/2,r.y+r.height/2);
 return hit && e.contains(hit);}"""


def check(browser, base, size, destination=None):
    width, height = size
    ctx = browser.new_context(viewport={"width": width, "height": height},
                              locale="ru-RU", reduced_motion="reduce")
    ctx.route("**/*", lambda route: route.continue_() if
              route.request.url.startswith(base + "/") else route.abort())
    try:
        page = ctx.new_page()
        errors = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.on("response", lambda r: errors.append(f"{r.status} {r.url}") if
                r.status >= 400 and not (r.status == 401 and r.url == base + "/api/v2/auth/me") else None)
        page.goto(base + "/mvp/", wait_until="networkidle")
        page.get_by_role("heading", name="Найдите свой рейс").wait_for()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), size
        if destination and size in CAPTURE:
            page.screenshot(path=str(destination / f"{width}x{height}.png"))
        row = page.locator(".homeSearchRow > section")
        first, second = [row.nth(i).bounding_box() for i in range(2)]
        if width < 768:
            assert second["y"] >= first["y"] + first["height"], size
        else:
            assert second["x"] >= first["x"] + first["width"], size
        for selector in (".assistantBannerBtn", ".searchfields .swap", ".homeSearchRow button.black",
                         ".profileIcon", ".categories button", ".headerLinks a"):
            for action in page.locator(selector).all():
                action.scroll_into_view_if_needed()
                assert action.evaluate(CENTER_IS_ACTION), (size, selector)
                assert action.bounding_box()["height"] >= 44, (size, selector)
        modes = page.get_by_role("group", name="Вид путешествия").get_by_role("button")
        for i in (1, 2, 3, 0):
            modes.nth(i).focus()
            modes.nth(i).press("Enter")
            assert modes.nth(i).get_attribute("aria-pressed") == "true", (size, i)
            assert page.locator(".modeTile[aria-pressed=true]").count() == 1
        page.locator(".assistantBannerBtn").click()
        assert page.locator("#msg").is_visible()
        assert not page.locator("#externalAiConsent").is_checked()
        page.keyboard.press("Escape")
        assert page.locator(".assistantBannerBtn").evaluate("e => e === document.activeElement")
        assert not errors, (size, errors)
        print(f"PASS {width}x{height}: bounds, layout, actions, keyboard, assistant", flush=True)
    finally:
        ctx.close()


def main():
    directory = os.getenv("REDESIGN_SCREENSHOTS")
    destination = Path(directory) if directory else None
    if destination:
        destination.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {
            "PRODUCT_DATABASE_PATH": temp + "/product.sqlite3",
            "LEGACY_DATABASE_PATH": temp + "/legacy.sqlite3",
            "GIGACHAT_ACCESS_TOKEN": "", "GIGACHAT_CREDENTIALS": "", "YANDEX_RASP_API_KEY": ""}):
        from backend.server import app
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            base = "http://127.0.0.1:" + str(sock.getsockname()[1])
            service = uvicorn.Server(uvicorn.Config(app, log_level="error", access_log=False))
            thread = threading.Thread(target=service.run, kwargs={"sockets": [sock]}, daemon=True)
            thread.start()
            try:
                for _ in range(200):
                    if service.started:
                        break
                    time.sleep(.025)
                assert service.started
                with sync_playwright() as pw:
                    browser = pw.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH"))
                    try:
                        for size in SIZES:
                            check(browser, base, size, destination)
                    finally:
                        browser.close()
            finally:
                service.should_exit = True
                thread.join(10)


if __name__ == "__main__":
    main()
