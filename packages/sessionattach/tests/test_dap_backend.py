from __future__ import annotations

import json
import socket
import threading
from pathlib import Path

from fakes import FakeChromeBackend, FakeTmuxBackend
from sessionattach.backends.dap import DapBackend
from sessionattach.config import SessionAttachConfig
from sessionattach.models import SessionAttachError
from sessionattach.toolbox import SessionAttachToolbox


def _read_message(conn: socket.socket) -> dict:
    header = b""
    while b"\r\n\r\n" not in header:
        chunk = conn.recv(1)
        if not chunk:
            raise OSError("DAP probe connection closed")
        header += chunk
    length = 0
    for line in header.decode("ascii").split("\r\n"):
        if line.lower().startswith("content-length:"):
            length = int(line.split(":", 1)[1].strip())
    body = b""
    while len(body) < length:
        body += conn.recv(length - len(body))
    return json.loads(body.decode("utf-8"))


def _send_message(conn: socket.socket, payload: dict) -> None:
    body = json.dumps(payload).encode("utf-8")
    conn.sendall(f"Content-Length: {len(body)}\r\n\r\n".encode("ascii") + body)


class FakeAdapter(threading.Thread):
    def __init__(self) -> None:
        super().__init__(daemon=True)
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(5)
        self.port = self.sock.getsockname()[1]
        self.commands: list[str] = []

    def run(self) -> None:
        seq = 1
        while True:
            conn, _ = self.sock.accept()
            with conn:
                conn.settimeout(0.4)
                try:
                    request = _read_message(conn)
                except (OSError, TimeoutError, json.JSONDecodeError):
                    continue
                conn.settimeout(None)
                while True:
                    command = request.get("command")
                    self.commands.append(str(command))
                    body: dict = {}
                    if command == "threads":
                        body = {"threads": [{"id": 1, "name": "main"}]}
                    elif command == "stackTrace":
                        body = {
                            "stackFrames": [
                                {
                                    "id": 10,
                                    "name": "authenticate",
                                    "line": 18,
                                    "source": {"path": "src/auth/service.py"},
                                }
                            ]
                        }
                    elif command == "scopes":
                        body = {"scopes": [{"name": "Locals", "variablesReference": 3}]}
                    elif command == "variables":
                        body = {"variables": [{"name": "token", "value": "abc"}]}
                    elif command == "evaluate":
                        body = {"result": "3"}
                    _send_message(
                        conn,
                        {
                            "seq": seq,
                            "type": "response",
                            "request_seq": request.get("seq"),
                            "success": True,
                            "command": command,
                            "body": body,
                        },
                    )
                    seq += 1
                    if command == "disconnect":
                        return
                    try:
                        request = _read_message(conn)
                    except OSError:
                        break


def test_dap_inspect_and_blocks_continue(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("SESSIONATTACH_CACHE_DIR", str(tmp_path / "cache"))
    adapter = FakeAdapter()
    adapter.start()
    endpoint = f"127.0.0.1:{adapter.port}"
    config = SessionAttachConfig(dap_endpoints=[endpoint])
    backend = DapBackend(config)
    tools = SessionAttachToolbox(
        config,
        chrome=FakeChromeBackend(),
        tmux=FakeTmuxBackend(),
        dap=backend,
    )
    listed = tools.list_targets("dap")
    assert endpoint in listed
    attached = tools.attach_session("dap", endpoint)
    handle = attached.split("session_handle=", 1)[1].splitlines()[0]
    assert "main" in tools.dap_threads(handle)
    stack = tools.dap_stack(handle)
    assert "src/auth/service.py:18" in stack
    assert "token = abc" in tools.dap_variables(handle)
    assert tools.dap_evaluate(handle, "1+2") == "3"
    session = tools.sessions[handle]
    try:
        backend.request(session.state, "continue", {"threadId": 1})
    except SessionAttachError as exc:
        assert "inspect-only" in str(exc)
    else:
        raise AssertionError("expected continue to be blocked")
    tools.detach_session(handle)
    adapter.join(timeout=2)
    assert "continue" not in adapter.commands
    assert "disconnect" in adapter.commands
