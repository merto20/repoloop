"""Attach to an already-running Chrome over the DevTools protocol."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlparse

from sessionattach.config import CHROME_START_HINT, SessionAttachConfig
from sessionattach.models import Kind, SessionAttachError, Target

PLAYWRIGHT_HINT = (
    "Chrome attach requires Playwright. Install the extra with: "
    "uv sync --package repoloop-attach --extra chrome && uv run playwright install chromium"
)


@dataclass
class ChromeState:
    playwright: Any
    browser: Any
    page: Any
    target_id: str
    console: list[str] = field(default_factory=list)
    network: list[str] = field(default_factory=list)
    closed_browser: bool = False


class ChromeBackend:
    kind: Kind = "chrome"

    def __init__(self, config: SessionAttachConfig) -> None:
        self.config = config

    def list_targets(self) -> list[Target]:
        pages = self._cdp_pages()
        targets: list[Target] = []
        for page in pages:
            url = str(page.get("url") or "")
            if page.get("type") not in {None, "page"}:
                continue
            if not self.config.origin_allowed(url):
                continue
            target_id = str(page.get("id") or url)
            targets.append(
                Target(
                    kind="chrome",
                    target_id=target_id,
                    title=str(page.get("title") or url),
                    detail=url,
                )
            )
        return targets

    def attach(self, target_id: str) -> ChromeState:
        pages = self._cdp_pages()
        match = next(
            (
                page
                for page in pages
                if str(page.get("id") or "") == target_id or str(page.get("url") or "") == target_id
            ),
            None,
        )
        if match is None:
            allowed = self.list_targets()
            if not allowed:
                raise SessionAttachError(
                    "No allowlisted Chrome tab is available on "
                    f"{self.config.chrome_cdp_url}. {CHROME_START_HINT}"
                )
            raise SessionAttachError(
                f"No Chrome tab matched `{target_id}`. "
                "Call list_targets(kind='chrome') and attach to a listed target_id."
            )
        url = str(match.get("url") or "")
        if not self.config.origin_allowed(url):
            raise SessionAttachError(f"Chrome tab origin is not allowlisted: {url}")
        playwright, browser = self._connect()
        page = self._find_page(browser, match)
        state = ChromeState(
            playwright=playwright,
            browser=browser,
            page=page,
            target_id=str(match.get("id") or target_id),
        )
        page.on("console", lambda msg: state.console.append(f"{msg.type}: {msg.text}"))
        page.on(
            "requestfailed",
            lambda req: state.network.append(f"FAILED {req.method} {req.url}"),
        )
        page.on(
            "response",
            lambda resp: (
                state.network.append(f"{resp.status} {resp.url}") if resp.status >= 400 else None
            ),
        )
        return state

    def detach(self, state: ChromeState) -> None:
        # Disconnect the driver only. browser.close() would quit the user's Chrome.
        state.playwright.stop()

    def check_ready(self, state: ChromeState) -> str:
        url = state.page.url
        if not self.config.origin_allowed(url):
            raise SessionAttachError(f"Attached Chrome tab left the origin allowlist: {url}")
        path = urlparse(url).path or "/"
        for login in self.config.login_paths:
            if path == login or path.startswith(login.rstrip("/") + "/"):
                raise SessionAttachError(
                    f"Chrome session is not ready: current URL looks like a login page ({url})."
                )
        if self.config.ready_marker:
            found = state.page.locator(self.config.ready_marker).count()
            if found < 1:
                raise SessionAttachError(
                    f"Chrome session is not ready: marker `{self.config.ready_marker}` was not found."
                )
        return f"ready {url}"

    def snapshot(self, state: ChromeState) -> str:
        title = state.page.title()
        url = state.page.url
        body = state.page.inner_text("body")
        return f"{title}\n{url}\n\n{body}"

    def click(self, state: ChromeState, selector: str) -> str:
        state.page.locator(selector).first.click()
        return f"clicked {selector}"

    def fill(self, state: ChromeState, selector: str, value: str) -> str:
        state.page.locator(selector).first.fill(value)
        return f"filled {selector}"

    def console(self, state: ChromeState) -> str:
        if not state.console:
            return "No console messages captured since attach."
        return "\n".join(state.console[-50:])

    def network(self, state: ChromeState) -> str:
        interesting = [line for line in state.network if line.startswith(("FAILED", "4", "5"))]
        if not interesting:
            return "No failed network requests captured since attach."
        return "\n".join(interesting[-50:])

    def _cdp_pages(self) -> list[dict[str, Any]]:
        endpoint = self.config.chrome_cdp_url.rstrip("/") + "/json/list"
        try:
            with urllib.request.urlopen(endpoint, timeout=1.5) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            raise SessionAttachError(
                f"No Chrome debug endpoint at {self.config.chrome_cdp_url}. {CHROME_START_HINT}"
            ) from exc
        if not isinstance(payload, list):
            raise SessionAttachError(f"Unexpected Chrome CDP listing from {endpoint}.")
        return [item for item in payload if isinstance(item, dict)]

    def _connect(self) -> tuple[Any, Any]:
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as exc:
            raise SessionAttachError(PLAYWRIGHT_HINT) from exc
        playwright = sync_playwright().start()
        try:
            browser = playwright.chromium.connect_over_cdp(self.config.chrome_cdp_url)
        except Exception as exc:
            playwright.stop()
            raise SessionAttachError(
                f"Could not attach to Chrome at {self.config.chrome_cdp_url}. {CHROME_START_HINT}"
            ) from exc
        return playwright, browser

    def _find_page(self, browser: Any, match: dict[str, Any]) -> Any:
        wanted_url = str(match.get("url") or "")
        for context in browser.contexts:
            for page in context.pages:
                if page.url == wanted_url:
                    return page
        if browser.contexts and browser.contexts[0].pages:
            return browser.contexts[0].pages[0]
        raise SessionAttachError("Chrome attached, but no page was available in the live context.")
