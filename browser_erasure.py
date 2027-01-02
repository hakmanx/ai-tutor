"""Standalone A05 + browser diagnostics on a disposable installation."""
from contextlib import contextmanager
from pathlib import Path
import json
import shutil
import socket
import subprocess
import tempfile

from playwright.sync_api import expect, sync_playwright

BASE = Path(__file__).resolve().parent


def make(root, *args):
    subprocess.run(["make", "-s", *args], cwd=root, check=True, timeout=20)


@contextmanager
def service(root):
    make(root, "demo")
    try:
        yield
    finally:
        make(root, "stop-demo")


def exercise(root):
    for path in ("module.json", "run.py", "engine.py", "retention.py", "outbox.py", "domain.py", "Makefile"):
        shutil.copyfile(BASE / path, root / path)
    shutil.copytree(BASE / "web", root / "web")
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    meta = json.loads((root / "module.json").read_text())
    meta["port"] = port
    (root / "module.json").write_text(json.dumps(meta))
    url = f"http://127.0.0.1:{port}/"
    errors = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=shutil.which("chromium"), headless=True)
        page = browser.new_page(viewport={"width": 960, "height": 720})
        page.set_default_timeout(5000)
        page.on("pageerror", lambda error: errors.append(str(error)))

        def restrict(route):
            if route.request.url.startswith(url):
                return route.continue_()
            errors.append("external request")
            route.abort()

        page.route("**/*", restrict)
        diag = page.locator('[data-tab="diagnostics"]')
        info = page.locator("#retention")
        def download():
            with page.expect_download() as pending:
                page.get_by_role("button", name="Выгрузить мои данные").click()
            assert pending.value.suggested_filename == meta["module"] + "-result.json"
            result = json.loads(pending.value.path().read_text())
            assert set(result) == {"demo", "module", "revision", "updated", "result"}
            return result["result"]

        with service(root):
            page.goto(url)
            expect(page.locator('[data-action="start"]')).to_be_visible()
            heading = page.locator("#heading").inner_text()
            page.locator("#ai").select_option("offline")
            expect(page.locator("#status")).to_contain_text("недоступен")
            page.locator('[data-action="start"]').click()
            expect(page.locator("#heading")).not_to_have_text(heading)
            diag.click()
            expect(info).to_contain_text("вложений — 1")
            before = download()
            assert before["heading"] != heading
        make(root, "backup-demo")
        make(root, "erase-demo", "CONFIRM=ERASE-DEMO")
        make(root, "restore-demo")
        with service(root):
            page.locator('[data-tab="history"]').click()
            expect(page.locator("#error")).to_contain_text("Сеанс истёк")
            expect(page.locator("#workspace")).to_have_count(0)
            page.locator("#refresh").click()
            expect(page.locator("#heading")).to_have_text(heading)
            expect(page.locator("#ai")).to_have_value("mock")
            diag.click()
            expect(info).to_contain_text("Журнал удаления · поколение 1")
            expect(info).to_contain_text("заблокировано")
            expect(info).to_contain_text("Записей индекса — 0 · вложений — 0")
            after = download()
            assert after["heading"] == heading and before != after
        assert not errors, errors
        print(meta["module"], "A05 + export PASS", browser.version)
        browser.close()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        exercise(Path(tmp))
