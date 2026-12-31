from pathlib import Path

import pytest

from localcache.cli import main
from localcache.mcp_server import create_mcp_server
from localcache.store import CacheStore
from localcache.toolbox import LocalCacheToolbox
from repoloop_core.telemetry import SessionTelemetry


def test_cli_put_and_stats(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("LOCALCACHE_CACHE_DIR", str(tmp_path / "cache"))
    assert main(["put", "hello cache", "--source", "cli"]) == 0
    out = capsys.readouterr().out
    assert "handle=lc_" in out
    assert main(["stats", "--session"]) == 0
    stats = capsys.readouterr().out
    assert "localcache session" in stats
    assert "Tokens stored:" in stats


@pytest.mark.asyncio
async def test_mcp_tools_register_put_get_list(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LOCALCACHE_CACHE_DIR", str(tmp_path / "cache"))
    store = CacheStore(tmp_path / "index.sqlite", tmp_path / "blobs")
    toolbox = LocalCacheToolbox(
        store, telemetry=SessionTelemetry(tmp_path / "telemetry.sqlite", "default")
    )
    server = create_mcp_server(toolbox)
    put = await server.call_tool(
        "cache_put",
        {"text": "mcp payload", "source": "repoloop", "session_id": "chat-1"},
    )
    assert "handle=lc_" in str(put)
    handle = toolbox.store.list_entries(session_id="chat-1")[0].handle
    got = await server.call_tool("cache_get", {"handle": handle})
    assert "mcp payload" in str(got)
    listed = await server.call_tool("cache_list", {"session_id": "chat-1"})
    assert handle in str(listed)
