"""Create an isolated headless Chrome context for synthetic workbench acceptance."""

from contextlib import contextmanager
import os


USER_CONFIG = {
    "channel": "chrome",
    "executable_path": None,
    "timeout_ms": 15000,
    "viewport": {"width": 1440, "height": 1080},
    "locale": "zh-CN",
    "timezone_id": "Asia/Shanghai",
}


@contextmanager
def headless_browser(*, executable_path=None, timeout_ms=None, viewport=None):
    from playwright.sync_api import sync_playwright

    target = executable_path or os.environ.get("WORKBENCH_CHROME_EXECUTABLE") or USER_CONFIG["executable_path"]
    launch = {"headless": True}
    if target:
        launch["executable_path"] = str(target)
    else:
        launch["channel"] = USER_CONFIG["channel"]
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(**launch)
        context = None
        try:
            context = browser.new_context(
                viewport=viewport if viewport is not None else dict(USER_CONFIG["viewport"]),
                locale=USER_CONFIG["locale"], timezone_id=USER_CONFIG["timezone_id"])
            context.set_default_timeout(timeout_ms if timeout_ms is not None else USER_CONFIG["timeout_ms"])
            yield context.new_page(), context
        finally:
            try:
                if context is not None:
                    context.close()
            finally:
                browser.close()
