"""Inspect-only Debug Adapter Protocol client for an already-running adapter."""

from __future__ import annotations

import contextlib
import json
import socket
from dataclasses import dataclass, field
from typing import Any

from sessionattach.config import SessionAttachConfig
from sessionattach.models import Kind, SessionAttachError, Target

DAP_START_HINT = "Start a debug adapter first, for example: python -m debugpy --listen 127.0.0.1:5678 -m your_app"
_FORBIDDEN = {
    "continue",
    "pause",
    "next",
    "stepIn",
    "stepOut",
    "stepBack",
    "reverseContinue",
    "setBreakpoints",
    "setFunctionBreakpoints",
    "setExceptionBreakpoints",
    "launch",
    "terminate",
    "restart",
}


@dataclass
class DapState:
    endpoint: str
    sock: socket.socket
    seq: int = 1
    thread_id: int | None = None
    frames: list[dict[str, Any]] = field(default_factory=list)


class DapBackend:
    kind: Kind = "dap"

    def __init__(self, config: SessionAttachConfig) -> None:
        self.config = config

    def list_targets(self) -> list[Target]:
        targets: list[Target] = []
        for endpoint in self.config.dap_endpoints:
            if not self.config.dap_allowed(endpoint):
                continue
            if _port_open(endpoint):
                targets.append(
                    Target(kind="dap", target_id=endpoint, title="debug adapter", detail=endpoint)
                )
        return targets

    def attach(self, target_id: str) -> DapState:
        if not self.config.dap_allowed(target_id):
            raise SessionAttachError(f"DAP endpoint `{target_id}` is not allowlisted.")
        host, port = _split_endpoint(target_id)
        try:
            sock = socket.create_connection((host, port), timeout=2)
        except OSError as exc:
            raise SessionAttachError(f"No debug adapter at {target_id}. {DAP_START_HINT}") from exc
        sock.settimeout(5)
        state = DapState(endpoint=target_id, sock=sock)
        self._request(
            state,
            "initialize",
            {
                "adapterID": "sessionattach",
                "linesStartAt1": True,
                "columnsStartAt1": True,
                "pathFormat": "path",
            },
        )
        with contextlib.suppress(SessionAttachError):
            # Some adapters are already attached and only need initialize.
            self._request(state, "attach", {"name": "sessionattach"})
        with contextlib.suppress(SessionAttachError):
            self._request(state, "configurationDone", {})
        return state

    def detach(self, state: DapState) -> None:
        with contextlib.suppress(SessionAttachError):
            self._request(state, "disconnect", {"terminateDebuggee": False})
        with contextlib.suppress(OSError):
            state.sock.close()

    def check_ready(self, state: DapState) -> str:
        threads = self.threads(state)
        if not threads.strip():
            raise SessionAttachError("Debug adapter attached, but no threads are available yet.")
        return f"ready {state.endpoint}"

    def threads(self, state: DapState) -> str:
        body = self._request(state, "threads", {})
        threads = body.get("threads") or []
        if threads and state.thread_id is None:
            state.thread_id = int(threads[0]["id"])
        lines = [f"{item.get('id')}: {item.get('name')}" for item in threads]
        return "\n".join(lines) if lines else "No threads."

    def stack(self, state: DapState, thread_id: int | None = None) -> str:
        tid = thread_id or state.thread_id
        if tid is None:
            self.threads(state)
            tid = state.thread_id
        if tid is None:
            raise SessionAttachError("No debugger thread is available to inspect.")
        body = self._request(state, "stackTrace", {"threadId": tid, "startFrame": 0, "levels": 20})
        frames = body.get("stackFrames") or []
        state.frames = frames
        lines: list[str] = []
        for frame in frames:
            source = (
                (frame.get("source") or {}).get("path")
                or (frame.get("source") or {}).get("name")
                or "?"
            )
            line = frame.get("line")
            name = frame.get("name")
            lines.append(f"{source}:{line} {name}")
        return "\n".join(lines) if lines else "Empty stack."

    def variables(self, state: DapState, frame_index: int = 0) -> str:
        if not state.frames:
            self.stack(state)
        if frame_index >= len(state.frames):
            raise SessionAttachError(f"No stack frame at index {frame_index}.")
        frame_id = int(state.frames[frame_index]["id"])
        scopes = self._request(state, "scopes", {"frameId": frame_id}).get("scopes") or []
        blocks: list[str] = []
        for scope in scopes:
            ref = int(scope.get("variablesReference") or 0)
            header = str(scope.get("name") or "scope")
            if ref <= 0:
                blocks.append(header)
                continue
            vars_body = self._request(state, "variables", {"variablesReference": ref})
            values = vars_body.get("variables") or []
            rendered = [f"  {item.get('name')} = {item.get('value')}" for item in values[:50]]
            blocks.append(header + "\n" + ("\n".join(rendered) if rendered else "  (empty)"))
        return "\n\n".join(blocks) if blocks else "No scopes."

    def evaluate(self, state: DapState, expression: str, frame_index: int = 0) -> str:
        frame_id = None
        if state.frames:
            if frame_index >= len(state.frames):
                raise SessionAttachError(f"No stack frame at index {frame_index}.")
            frame_id = int(state.frames[frame_index]["id"])
        args: dict[str, Any] = {"expression": expression, "context": "watch"}
        if frame_id is not None:
            args["frameId"] = frame_id
        body = self._request(state, "evaluate", args)
        return str(body.get("result") or "")

    def request(self, state: DapState, command: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if command in _FORBIDDEN:
            raise SessionAttachError(
                f"DAP command `{command}` is blocked. sessionattach is inspect-only."
            )
        return self._request(state, command, arguments)

    def _request(self, state: DapState, command: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if command in _FORBIDDEN:
            raise SessionAttachError(
                f"DAP command `{command}` is blocked. sessionattach is inspect-only."
            )
        message = {
            "seq": state.seq,
            "type": "request",
            "command": command,
            "arguments": arguments,
        }
        state.seq += 1
        try:
            _send(state.sock, message)
        except OSError as exc:
            raise SessionAttachError(f"DAP {command} send failed: {exc}") from exc
        while True:
            try:
                payload = _recv(state.sock)
            except TimeoutError as exc:
                raise SessionAttachError(f"DAP {command} timed out.") from exc
            if payload.get("type") == "response" and payload.get("command") == command:
                if not payload.get("success", False):
                    raise SessionAttachError(
                        f"DAP {command} failed: {payload.get('message') or 'unknown error'}"
                    )
                body = payload.get("body") or {}
                return body if isinstance(body, dict) else {}
            if payload.get("type") == "event" and payload.get("event") == "terminated":
                raise SessionAttachError("Debug adapter terminated the session.")


def _split_endpoint(endpoint: str) -> tuple[str, int]:
    host, _, port = endpoint.partition(":")
    if not host or not port.isdigit():
        raise SessionAttachError(f"Invalid DAP endpoint `{endpoint}`. Use host:port.")
    return host, int(port)


def _port_open(endpoint: str) -> bool:
    try:
        host, port = _split_endpoint(endpoint)
        with socket.create_connection((host, port), timeout=0.3):
            return True
    except (OSError, SessionAttachError):
        return False


def _send(sock: socket.socket, message: dict[str, Any]) -> None:
    body = json.dumps(message).encode("utf-8")
    header = f"Content-Length: {len(body)}\r\n\r\n".encode("ascii")
    sock.sendall(header + body)


def _recv(sock: socket.socket) -> dict[str, Any]:
    header = b""
    while b"\r\n\r\n" not in header:
        chunk = sock.recv(1)
        if not chunk:
            raise SessionAttachError("DAP connection closed.")
        header += chunk
        if len(header) > 8192:
            raise SessionAttachError("DAP header was too large.")
    length = 0
    for line in header.decode("ascii").split("\r\n"):
        if line.lower().startswith("content-length:"):
            length = int(line.split(":", 1)[1].strip())
    body = b""
    while len(body) < length:
        chunk = sock.recv(length - len(body))
        if not chunk:
            raise SessionAttachError("DAP connection closed while reading a message.")
        body += chunk
    payload = json.loads(body.decode("utf-8"))
    if not isinstance(payload, dict):
        raise SessionAttachError("DAP message was not an object.")
    return payload
