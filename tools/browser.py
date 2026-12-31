"""Playwright browser automation tools for J.A.R.V.I.S."""

from __future__ import annotations

import threading
from typing import Any, Optional

from tools.base import register_tool


class _BrowserSession:
    """Lazy thread-safe Playwright browser session."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._playwright: Optional[Any] = None
        self._browser: Optional[Any] = None
        self._page: Optional[Any] = None

    def _ensure_page(self) -> Any:
        with self._lock:
            if self._page is not None:
                return self._page
            from playwright.sync_api import sync_playwright

            self._playwright = sync_playwright().start()
            self._browser = self._playwright.chromium.launch(headless=False)
            context = self._browser.new_context()
            self._page = context.new_page()
            return self._page

    def navigate(self, url: str) -> str:
        page = self._ensure_page()
        resp = page.goto(url, wait_until="domcontentloaded", timeout=20000)
        status = resp.status if resp else 0
        title = page.title()
        body = (page.inner_text("body") or "")[:4000]
        return f"Navigated to: {page.url}\nTitle: {title}\nStatus: {status}\n\nVisible Text:\n{body}"

    def interact(self, action: str, selector: str = "", value: str = "") -> str:
        page = self._ensure_page()
        act = action.strip().lower()
        if act == "read_text":
            body = (page.inner_text("body") or "")[:6000]
            return body or "(empty page)"
        if not selector.strip():
            return f"Selector is required for action '{action}'."
        if act == "click":
            page.locator(selector).first.click(timeout=10000)
            return f"Clicked '{selector}'."
        if act == "fill":
            page.locator(selector).first.fill(value, timeout=10000)
            return f"Filled '{selector}'."
        return f"Unsupported action '{action}'. Use 'click', 'fill', or 'read_text'."

    def close(self) -> str:
        with self._lock:
            if self._browser is not None:
                try:
                    self._browser.close()
                except Exception:
                    pass
                self._browser = None
            if self._playwright is not None:
                try:
                    self._playwright.stop()
                except Exception:
                    pass
                self._playwright = None
            self._page = None
            return "Browser session closed."


_SESSION = _BrowserSession()


@register_tool(
    name="browser_navigate",
    description="Open a URL in a Playwright-controlled Chromium browser and return the page title and visible text.",
    parameters={
        "url": {
            "type": "str",
            "description": "The full URL to open (e.g. 'https://example.com').",
            "required": True,
        },
    },
    risk_level="confirm-required",
)
def browser_navigate(url: str) -> str:
    try:
        return _SESSION.navigate(url)
    except ImportError:
        return "Playwright is not installed. Run: pip install playwright && playwright install chromium"
    except Exception as exc:
        return f"Browser navigation failed: {exc}"


@register_tool(
    name="browser_interact",
    description="Interact with the currently open Playwright browser page (click, fill, or read_text).",
    parameters={
        "action": {
            "type": "str",
            "description": "Action to perform: 'click', 'fill', or 'read_text'.",
            "required": True,
        },
        "selector": {
            "type": "str",
            "description": "CSS selector of the target element (required for 'click' and 'fill').",
            "required": False,
        },
        "value": {
            "type": "str",
            "description": "Text value to enter when action is 'fill'.",
            "required": False,
        },
    },
    risk_level="confirm-required",
)
def browser_interact(action: str, selector: str = "", value: str = "") -> str:
    try:
        return _SESSION.interact(action=action, selector=selector, value=value)
    except ImportError:
        return "Playwright is not installed. Run: pip install playwright && playwright install chromium"
    except Exception as exc:
        return f"Browser interaction failed: {exc}"


@register_tool(
    name="browser_close",
    description="Close the active Playwright browser session.",
    parameters={},
    risk_level="safe",
)
def browser_close() -> str:
    return _SESSION.close()
