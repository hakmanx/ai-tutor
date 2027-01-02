"""T01. Inspect browser requests, persisted state and practice after a restart."""
import json
import tempfile
from pathlib import Path

from playwright.sync_api import expect
from browser_erasure import service
from browser_school import local_browser


def exercise(root, screenshot=None):
    with local_browser(root) as (url, page, click):
        requests = []
        page.on("request", lambda req: requests.append(
            (req.url, req.method, req.headers, req.post_data or "")))
        sockets = []
        page.on("websocket", lambda ws: sockets.append(ws.url))
        privacy = page.locator("#privacy-result")
        with service(root):
            page.goto(url)
            expect(page.locator("#privacy")).to_contain_text("Возрастной режим не подтверждён")
            expect(page.locator("input,textarea,[contenteditable=true]")).to_have_count(0)
            click("Проверить на примере ФИО и фото")
            expect(privacy).to_contain_text("Передача заблокирована")
            expect(page.locator("#ai")).to_be_hidden()
            expect(page.locator("#heading")).to_have_text("Доли целого")
            click("Начать урок")
            expect(page.locator("#heading")).to_have_text("Задание 1 из 5")
            if screenshot:
                page.locator("#work").screenshot(path=screenshot)
        with service(root):
            page.set_viewport_size({"width": 360, "height": 780})
            page.goto(url)
            expect(privacy).to_contain_text("Передача заблокирована")
            click("1/4")
            expect(page.locator("#heading")).to_have_text("Верно самостоятельно")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            click("Диагностика")
            expect(page.locator("#technical")).to_contain_text("Попыток имитации — 0")
        assert not sockets
        assert all(path.startswith(url) for path, *_ in requests)
        assert [json.loads(body) for _, method, _, body in requests if method == "POST"] == [
            {}, {"action": "privacy_probe"}, {"action": "start"}, {}, {"action": "answer_1_b"}]
        for marker in ("DEMO_NAME_", "data:image/png", "iVBORw0KGgo", "full_name", "photo"):
            assert marker not in json.dumps(requests)
            assert marker.encode() not in (root / ".demo" / "state.sqlite").read_bytes()
    print("T01 PASS 1180 / 360 · local requests", len(requests))


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        exercise(Path(tmp))
