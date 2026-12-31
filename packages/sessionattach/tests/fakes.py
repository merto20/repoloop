"""In-memory backends for sessionattach tests."""

from __future__ import annotations

from dataclasses import dataclass, field

from sessionattach.models import Kind, SessionAttachError, Target


@dataclass
class FakeChromeState:
    url: str = "http://localhost:3000/app"
    title: str = "App"
    body: str = "ready dashboard"
    clicks: list[str] = field(default_factory=list)
    fills: list[tuple[str, str]] = field(default_factory=list)
    console: list[str] = field(default_factory=lambda: ["error: boom at src/app.ts:12"])
    network: list[str] = field(default_factory=lambda: ["FAILED GET http://localhost:3000/api"])
    disconnected: bool = False
    closed_browser: bool = False


class FakeChromeBackend:
    kind: Kind = "chrome"

    def __init__(self, *, ready: bool = True, missing: bool = False) -> None:
        self.ready = ready
        self.missing = missing
        self.state = FakeChromeState()
        if not ready:
            self.state.url = "http://localhost:3000/login"

    def list_targets(self) -> list[Target]:
        if self.missing:
            raise SessionAttachError(
                "No Chrome debug endpoint at http://127.0.0.1:9222. "
                "Start Chrome with --remote-debugging-port=9222"
            )
        return [
            Target(
                kind="chrome",
                target_id="tab-1",
                title=self.state.title,
                detail=self.state.url,
            )
        ]

    def attach(self, target_id: str) -> FakeChromeState:
        if self.missing:
            raise SessionAttachError(
                "No Chrome debug endpoint at http://127.0.0.1:9222. "
                "Start Chrome with --remote-debugging-port=9222"
            )
        if target_id not in {"tab-1", self.state.url}:
            raise SessionAttachError(f"No Chrome tab matched `{target_id}`.")
        return self.state

    def detach(self, state: FakeChromeState) -> None:
        state.disconnected = True
        state.closed_browser = False

    def check_ready(self, state: FakeChromeState) -> str:
        if "/login" in state.url:
            raise SessionAttachError(
                f"Chrome session is not ready: current URL looks like a login page ({state.url})."
            )
        return f"ready {state.url}"

    def snapshot(self, state: FakeChromeState) -> str:
        return f"{state.title}\n{state.url}\n\n{state.body}"

    def click(self, state: FakeChromeState, selector: str) -> str:
        state.clicks.append(selector)
        return f"clicked {selector}"

    def fill(self, state: FakeChromeState, selector: str, value: str) -> str:
        state.fills.append((selector, value))
        return f"filled {selector}"

    def console(self, state: FakeChromeState) -> str:
        return "\n".join(state.console)

    def network(self, state: FakeChromeState) -> str:
        return "\n".join(state.network)


@dataclass
class FakeTmuxState:
    target: str
    pane: str = "$ python\n"
    sent: list[str] = field(default_factory=list)
    killed: bool = False


class FakeTmuxBackend:
    kind: Kind = "tmux"

    def list_targets(self) -> list[Target]:
        return [Target(kind="tmux", target_id="dev:0.0", title="dev", detail="python in dev")]

    def attach(self, target_id: str) -> FakeTmuxState:
        if target_id not in {"dev", "dev:0.0"}:
            raise SessionAttachError(f"No tmux pane matched `{target_id}`.")
        return FakeTmuxState(target="dev:0.0")

    def detach(self, state: FakeTmuxState) -> None:
        state.killed = False

    def check_ready(self, state: FakeTmuxState) -> str:
        return f"ready {state.target}"

    def capture(self, state: FakeTmuxState) -> str:
        return state.pane

    def send(self, state: FakeTmuxState, keys: str, *, enter: bool = True) -> str:
        state.sent.append(keys)
        state.pane += keys + ("\n" if enter else "")
        return f"sent to {state.target}"
