from pathlib import Path

import pytest

from fakes import FakeChromeBackend, FakeTmuxBackend
from sessionattach.cli import main
from sessionattach.config import SessionAttachConfig
from sessionattach.mcp_server import create_mcp_server
from sessionattach.toolbox import SessionAttachToolbox


def test_cli_list(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("SESSIONATTACH_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.chdir(tmp_path)
    assert main(["list", "--kind", "db"]) == 0
    out = capsys.readouterr().out
    assert "db:" in out


@pytest.mark.asyncio
async def test_mcp_tools_register_and_attach(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SESSIONATTACH_CACHE_DIR", str(tmp_path / "cache"))
    toolbox = SessionAttachToolbox(
        SessionAttachConfig(allowed_origins=["http://localhost:3000"], tmux_sessions=["dev"]),
        chrome=FakeChromeBackend(),
        tmux=FakeTmuxBackend(),
    )
    server = create_mcp_server(toolbox)
    listed = await server.call_tool("list_targets", {"kind": "chrome"})
    assert "tab-1" in str(listed)
    attached = await server.call_tool("attach_session", {"kind": "chrome", "target": "tab-1"})
    assert "session_handle=" in str(attached)
