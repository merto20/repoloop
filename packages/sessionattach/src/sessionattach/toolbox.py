"""Token-budgeted session attach operations shared by the CLI and MCP server."""

from __future__ import annotations

import uuid
from typing import Any

from repoloop_core.stats import format_session_stats
from repoloop_core.telemetry import SessionTelemetry
from repoloop_core.tokens import estimate_tokens, truncate_to_tokens
from sessionattach.backends.chrome import ChromeBackend, ChromeState
from sessionattach.backends.dap import DapBackend, DapState
from sessionattach.backends.dbproxy import DbBackend, DbState
from sessionattach.backends.tmux import TmuxBackend, TmuxState
from sessionattach.config import SessionAttachConfig, load_config
from sessionattach.models import KINDS, Kind, LiveSession, SessionAttachError
from sessionattach.paths import telemetry_path

DEFAULT_MAX_TOKENS = 800
HARD_MAX_TOKENS = 2000


class SessionAttachToolbox:
    """List, attach, and drive already-running local sessions."""

    def __init__(
        self,
        config: SessionAttachConfig | None = None,
        *,
        chrome: Any | None = None,
        tmux: Any | None = None,
        db: Any | None = None,
        dap: Any | None = None,
        session_id: str = "default",
        telemetry: SessionTelemetry | None = None,
    ) -> None:
        self.config = config or load_config()
        self.chrome = chrome or ChromeBackend(self.config)
        self.tmux = tmux or TmuxBackend(self.config)
        self.db = db or DbBackend(self.config)
        self.dap = dap or DapBackend(self.config)
        self.sessions: dict[str, LiveSession] = {}
        self.telemetry = telemetry or SessionTelemetry(telemetry_path(), session_id)

    def list_targets(self, kind: str | None = None, *, max_tokens: int | None = None) -> str:
        budget = _budget(max_tokens)
        kinds = _parse_kind(kind)
        blocks: list[str] = []
        for item_kind in kinds:
            backend = self._backend(item_kind)
            try:
                targets = backend.list_targets()
            except SessionAttachError as exc:
                blocks.append(f"{item_kind}: {exc}")
                continue
            if not targets:
                blocks.append(f"{item_kind}: no allowlisted targets")
                continue
            lines = [f"{item_kind}:"]
            for target in targets:
                detail = f"  {target.detail}" if target.detail else ""
                lines.append(f"- {target.target_id}  {target.title}{detail}")
            blocks.append("\n".join(lines))
        text = "\n\n".join(blocks) if blocks else "No targets."
        return self._finish("list_targets", kind or "all", text, budget)

    def attach_session(self, kind: str, target: str, *, max_tokens: int | None = None) -> str:
        budget = _budget(max_tokens)
        parsed = _require_kind(kind)
        try:
            state = self._backend(parsed).attach(target)
        except SessionAttachError as exc:
            return self._finish("attach_session", target, str(exc), budget)
        handle = uuid.uuid4().hex[:12]
        self.sessions[handle] = LiveSession(
            handle=handle, kind=parsed, target_id=target, state=state
        )
        text = f"session_handle={handle}\nkind={parsed}\ntarget={target}"
        return self._finish("attach_session", target, text, budget)

    def check_ready(self, session_handle: str, *, max_tokens: int | None = None) -> str:
        budget = _budget(max_tokens)
        try:
            session = self._session(session_handle)
            text = self._backend(session.kind).check_ready(session.state)
        except SessionAttachError as exc:
            text = str(exc)
        return self._finish("check_ready", session_handle, text, budget)

    def detach_session(self, session_handle: str, *, max_tokens: int | None = None) -> str:
        budget = _budget(max_tokens)
        try:
            session = self._session(session_handle)
            self._backend(session.kind).detach(session.state)
            del self.sessions[session_handle]
            text = f"detached {session_handle}; left the user session running"
        except SessionAttachError as exc:
            text = str(exc)
        return self._finish("detach_session", session_handle, text, budget)

    def chrome_snapshot(self, session_handle: str, *, max_tokens: int | None = None) -> str:
        return self._chrome_action("chrome_snapshot", session_handle, max_tokens, "snapshot")

    def chrome_click(
        self, session_handle: str, selector: str, *, max_tokens: int | None = None
    ) -> str:
        return self._chrome_action("chrome_click", session_handle, max_tokens, "click", selector)

    def chrome_fill(
        self,
        session_handle: str,
        selector: str,
        value: str,
        *,
        max_tokens: int | None = None,
    ) -> str:
        return self._chrome_action(
            "chrome_fill", session_handle, max_tokens, "fill", selector, value
        )

    def chrome_console(self, session_handle: str, *, max_tokens: int | None = None) -> str:
        return self._chrome_action("chrome_console", session_handle, max_tokens, "console")

    def chrome_network(self, session_handle: str, *, max_tokens: int | None = None) -> str:
        return self._chrome_action("chrome_network", session_handle, max_tokens, "network")

    def tmux_capture(self, session_handle: str, *, max_tokens: int | None = None) -> str:
        return self._typed_action(
            "tmux_capture", session_handle, "tmux", max_tokens, lambda s: self.tmux.capture(s)
        )

    def tmux_send(
        self,
        session_handle: str,
        keys: str,
        *,
        enter: bool = True,
        max_tokens: int | None = None,
    ) -> str:
        return self._typed_action(
            "tmux_send",
            session_handle,
            "tmux",
            max_tokens,
            lambda s: self.tmux.send(s, keys, enter=enter),
        )

    def db_schemas(self, session_handle: str, *, max_tokens: int | None = None) -> str:
        return self._typed_action(
            "db_schemas", session_handle, "db", max_tokens, lambda s: self.db.schemas(s)
        )

    def db_query(self, session_handle: str, sql: str, *, max_tokens: int | None = None) -> str:
        return self._typed_action(
            "db_query", session_handle, "db", max_tokens, lambda s: self.db.query(s, sql)
        )

    def dap_threads(self, session_handle: str, *, max_tokens: int | None = None) -> str:
        return self._typed_action(
            "dap_threads", session_handle, "dap", max_tokens, lambda s: self.dap.threads(s)
        )

    def dap_stack(
        self,
        session_handle: str,
        thread_id: int | None = None,
        *,
        max_tokens: int | None = None,
    ) -> str:
        return self._typed_action(
            "dap_stack",
            session_handle,
            "dap",
            max_tokens,
            lambda s: self.dap.stack(s, thread_id),
        )

    def dap_variables(
        self,
        session_handle: str,
        frame_index: int = 0,
        *,
        max_tokens: int | None = None,
    ) -> str:
        return self._typed_action(
            "dap_variables",
            session_handle,
            "dap",
            max_tokens,
            lambda s: self.dap.variables(s, frame_index),
        )

    def dap_evaluate(
        self,
        session_handle: str,
        expression: str,
        frame_index: int = 0,
        *,
        max_tokens: int | None = None,
    ) -> str:
        return self._typed_action(
            "dap_evaluate",
            session_handle,
            "dap",
            max_tokens,
            lambda s: self.dap.evaluate(s, expression, frame_index),
        )

    def stats(self) -> str:
        return format_session_stats(self.telemetry.totals(), title="sessionattach session")

    def _chrome_action(
        self,
        tool: str,
        session_handle: str,
        max_tokens: int | None,
        method: str,
        *args: object,
    ) -> str:
        def run(state: ChromeState) -> str:
            return str(getattr(self.chrome, method)(state, *args))

        return self._typed_action(tool, session_handle, "chrome", max_tokens, run)

    def _typed_action(
        self,
        tool: str,
        session_handle: str,
        kind: Kind,
        max_tokens: int | None,
        fn: Any,
    ) -> str:
        budget = _budget(max_tokens)
        try:
            session = self._session(session_handle)
            if session.kind != kind:
                raise SessionAttachError(f"{tool} requires a {kind} session, got {session.kind}.")
            text = str(fn(session.state))
        except SessionAttachError as exc:
            text = str(exc)
        return self._finish(tool, session_handle, text, budget)

    def _session(self, handle: str) -> LiveSession:
        session = self.sessions.get(handle)
        if session is None:
            raise SessionAttachError(
                f"Unknown session_handle `{handle}`. Call attach_session first."
            )
        return session

    def _backend(self, kind: Kind) -> Any:
        return {"chrome": self.chrome, "tmux": self.tmux, "db": self.db, "dap": self.dap}[kind]

    def _finish(self, tool: str, target: str, text: str, budget: int) -> str:
        truncated = estimate_tokens(text) > budget
        rendered = truncate_to_tokens(text, budget)
        self.telemetry.record(
            tool=tool,
            operation=target,
            input_tokens=estimate_tokens(target),
            output_tokens=estimate_tokens(rendered),
            truncated=truncated,
        )
        return rendered


def _budget(max_tokens: int | None) -> int:
    if max_tokens is None:
        return DEFAULT_MAX_TOKENS
    if max_tokens < 1:
        return 1
    return min(max_tokens, HARD_MAX_TOKENS)


def _parse_kind(kind: str | None) -> tuple[Kind, ...]:
    if kind is None or kind == "":
        return KINDS
    return (_require_kind(kind),)


def _require_kind(kind: str) -> Kind:
    if kind not in KINDS:
        raise SessionAttachError(f"Unknown kind `{kind}`. Use chrome, tmux, db, or dap.")
    return kind  # type: ignore[return-value]


# Imported for type checkers / fake backends in tests.
_ = (ChromeState, TmuxState, DbState, DapState)
