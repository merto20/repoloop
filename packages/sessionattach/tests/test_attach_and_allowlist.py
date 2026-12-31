from pathlib import Path

from fakes import FakeChromeBackend, FakeTmuxBackend
from sessionattach.config import SessionAttachConfig
from sessionattach.toolbox import SessionAttachToolbox


def _toolbox(tmp_path: Path, monkeypatch, **kwargs) -> SessionAttachToolbox:
    monkeypatch.setenv("SESSIONATTACH_CACHE_DIR", str(tmp_path / "cache"))
    config = SessionAttachConfig(
        allowed_origins=["http://localhost:3000"],
        tmux_sessions=["dev"],
        db_urls=[],
        dap_endpoints=["127.0.0.1:5678"],
    )
    return SessionAttachToolbox(
        config,
        chrome=kwargs.get("chrome", FakeChromeBackend()),
        tmux=kwargs.get("tmux", FakeTmuxBackend()),
        db=kwargs.get("db"),
        dap=kwargs.get("dap"),
    )


def test_missing_chrome_returns_start_command(tmp_path: Path, monkeypatch) -> None:
    tools = _toolbox(tmp_path, monkeypatch, chrome=FakeChromeBackend(missing=True))
    listed = tools.list_targets("chrome")
    assert "--remote-debugging-port=9222" in listed
    attached = tools.attach_session("chrome", "tab-1")
    assert "session_handle=" not in attached
    assert "--remote-debugging-port=9222" in attached


def test_attach_chrome_check_ready_and_detach(tmp_path: Path, monkeypatch) -> None:
    chrome = FakeChromeBackend()
    tools = _toolbox(tmp_path, monkeypatch, chrome=chrome)
    listed = tools.list_targets("chrome")
    assert "tab-1" in listed
    attached = tools.attach_session("chrome", "tab-1")
    handle = attached.split("session_handle=", 1)[1].splitlines()[0]
    assert "ready" in tools.check_ready(handle)
    assert "dashboard" in tools.chrome_snapshot(handle)
    tools.chrome_click(handle, "#save")
    tools.chrome_fill(handle, "#q", "auth")
    assert "src/app.ts:12" in tools.chrome_console(handle)
    detached = tools.detach_session(handle)
    assert "left the user session running" in detached
    assert chrome.state.disconnected is True
    assert chrome.state.closed_browser is False


def test_login_page_is_not_ready(tmp_path: Path, monkeypatch) -> None:
    tools = _toolbox(tmp_path, monkeypatch, chrome=FakeChromeBackend(ready=False))
    attached = tools.attach_session("chrome", "tab-1")
    handle = attached.split("session_handle=", 1)[1].splitlines()[0]
    assert "login page" in tools.check_ready(handle)


def test_tmux_allowlist_and_detach(tmp_path: Path, monkeypatch) -> None:
    tmux = FakeTmuxBackend()
    tools = _toolbox(tmp_path, monkeypatch, tmux=tmux)
    attached = tools.attach_session("tmux", "dev:0.0")
    handle = attached.split("session_handle=", 1)[1].splitlines()[0]
    tools.tmux_send(handle, "echo hi")
    assert "echo hi" in tools.tmux_capture(handle)
    tools.detach_session(handle)
    session = tmux.attach("dev:0.0")
    tmux.detach(session)
    assert session.killed is False


def test_origin_allowlist() -> None:
    config = SessionAttachConfig(allowed_origins=["http://localhost:3000"], tmux_sessions=["dev"])
    assert config.origin_allowed("http://localhost:3000/app")
    assert not config.origin_allowed("https://mail.example/inbox")
    assert not config.tmux_allowed("other")
