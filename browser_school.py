"""T02/T07 on an isolated make demo instance, no external page requests."""
from contextlib import contextmanager
import json
import shutil
import socket
import tempfile
from pathlib import Path

from playwright.sync_api import expect, sync_playwright
from browser_erasure import BASE, service


@contextmanager
def local_browser(root):
    for name in ("run.py", "engine.py", "retention.py", "outbox.py", "domain.py", "Makefile"):
        shutil.copyfile(BASE / name, root / name)
    shutil.copytree(BASE / "web", root / "web")
    meta = json.loads((BASE / "module.json").read_text())
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        meta["port"] = sock.getsockname()[1]
    (root / "module.json").write_text(json.dumps(meta))
    url = f"http://127.0.0.1:{meta['port']}/"
    errors = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=shutil.which("chromium"), headless=True)
        page = browser.new_page(viewport={"width": 1180, "height": 900}, timezone_id="UTC")
        page.set_default_timeout(5000)
        page.on("pageerror", lambda error: errors.append(str(error)))

        def restrict(route):
            if route.request.url.startswith(url):
                return route.continue_()
            errors.append("external request")
            route.abort()

        page.route("**/*", restrict)

        def click(name):
            page.get_by_role("button", name=name, exact=True).click()
            expect(page.locator("#waiting")).to_be_hidden()
            expect(page.locator("#warning")).to_be_hidden()

        yield url, page, click
        assert not errors, errors
        print("Chromium", browser.version)
        browser.close()


def exercise(root, screenshot=None):
    with local_browser(root) as (url, page, click):
        def conflict():
            expect(page.locator("#versions li")).to_have_count(2)
            expect(page.locator("#conflict li")).to_have_count(2)
            expect(page.locator("#shortfall")).to_contain_text("не хватает 23 мин")
            expect(page.locator("#budget")).to_contain_text("17 из 40 мин")
            expect(page.locator("#school-due")).to_contain_text("3 сентября, 08:00")
            expect(page.locator("#days .booked")).to_have_count(1)

        with service(root):
            page.goto(url)
            click("Источники и план")
            click("Импортировать задание")
            expect(page.locator("#school-due")).to_contain_text("5 сентября, 08:00")
            expect(page.locator("#days .booked strong")).to_have_text(["17 мин", "17 мин", "6 мин"])
            click("Повторить импорт")
            expect(page.locator("#sync-result")).to_contain_text("одно задание")
            expect(page.locator("#versions li")).to_have_count(1)
            expect(page.locator("#budget")).to_contain_text("40 из 40 мин")
            expect(page.locator("#conflict")).to_be_hidden()
            click("Получить новый срок из источника")
            conflict()
            if screenshot:
                page.locator("#school").screenshot(path=screenshot)
            click("Журнал")
            expect(page.locator("#events")).to_contain_text("Получен новый срок")
        with service(root):
            page.set_viewport_size({"width": 360, "height": 780})
            page.goto(url)
            click("Источники и план")
            conflict()
            click("Повторить импорт")
            conflict()
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    print("T02 T07 PASS 1180 / 360")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        exercise(Path(tmp))
