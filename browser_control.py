"""T06 through Chromium with a fresh context after a service restart."""
from pathlib import Path
import tempfile

from playwright.sync_api import expect

from browser_erasure import service
from browser_school import local_browser


def exercise(root):
    with local_browser(root) as (url, page, click):
        with service(root):
            page.goto(url)
            click("Начать контрольную")
            responses = []
            page.on("response", lambda res: responses.append(res) if "/api/" in res.url else None)
            click("Сохранить 2/3")
            click("Попросить ключ контрольной")
            expect(page.locator("#facts")).to_contain_text("Ключ контрольной недоступен")
            expect(page.locator("#facts")).to_contain_text("2/3")
            for response in responses:
                assert "разделить 6 и 8 на 2" not in str(response.json())
                assert '"correct"' not in response.text()
        browser = page.context.browser
        page.context.close()
        with service(root):
            page = browser.new_page(viewport={"width": 360, "height": 780})
            requests = []
            page.on("request", lambda req: requests.append(req.url))
            page.route("**/*", lambda route: route.continue_() if route.request.url.startswith(url)
                       else route.abort())
            with page.expect_response(lambda res: res.url.endswith("/api/v1/session")) as session:
                page.goto(url)
            assert session.value.ok
            expect(page.locator("#heading")).to_have_text("Контрольная · дроби")
            expect(page.locator("#facts")).to_contain_text("2/3")
            expect(page.locator("#facts")).to_contain_text("Ключ контрольной недоступен")
            assert "разделить 6 и 8 на 2" not in page.locator("body").inner_text()
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            assert all(path.startswith(url) for path in requests)
            page.close()
    print("T06 PASS · draft restored in a new browser context")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        exercise(Path(tmp))
