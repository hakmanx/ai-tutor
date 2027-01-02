"""Browser and Make acceptance for the local outbox. Only disposable copies."""
import json
import shutil
import socket
import tempfile
from pathlib import Path

from playwright.sync_api import expect, sync_playwright
from browser_erasure import BASE, make


def exercise(root):
    for name in ("run.py", "Makefile", "domain.py", "retention.py", "outbox.py", "engine.py"):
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
        page = browser.new_page()
        page.set_default_timeout(5000)
        page.on("pageerror", lambda e: errors.append(str(e)))

        def restrict(route):
            if route.request.url.startswith(url):
                return route.continue_()
            errors.append("external request")
            route.abort()

        page.route("**/*", restrict)

        def check(mode, label, attempts, create=True):
            make(root, "demo", "DELIVERY=" + mode)
            try:
                page.goto(url)
                expect(page.locator("#workspace")).to_be_visible()
                if create:
                    if not page.locator('[data-action="start"]').is_visible():
                        page.once("dialog", lambda dialog: dialog.accept())
                        page.locator("#reset").click()
                    page.locator('[data-action="start"]').click()
                    expect(page.locator("#waiting")).to_be_hidden()
                page.locator('[data-tab="diagnostics"]').click()
                row = page.locator("#deliveries article").first
                expect(row).to_be_visible()
                for _ in range(8):
                    if label in row.inner_text():
                        break
                    page.locator("#reload-events").click()
                expect(row).to_contain_text(label)
                expect(row).to_contain_text(f"попыток {attempts}")
                return row.locator("code").inner_text()
            finally:
                make(root, "stop-demo")

        check("normal", "Принято имитатором", 1)
        queued = check("paused", "В очереди", 0)
        make(root, "backup-demo")
        assert queued == check("normal", "Принято имитатором", 1, False)
        make(root, "restore-demo")
        assert queued == check("normal", "Доставка неизвестна", 0, False)
        unknown = check("lost", "Доставка неизвестна", 1)
        assert unknown == check("normal", "Доставка неизвестна", 1, False)
        failure = check("reject", "Очередь ошибок", 1)
        make(root, "retry-demo", "EVENT=" + failure)
        assert failure == check("normal", "Принято имитатором", 2, False)
        assert not errors, errors
        print(meta["module"], "A06 PASS", browser.version)
        browser.close()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        exercise(Path(tmp))
