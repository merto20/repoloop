from pathlib import Path

import pytest

from docindex.cli import main
from docindex.indexer import sync_repo
from docindex.mcp_server import create_mcp_server
from docindex.store import DocStore
from docindex.toolbox import DocIndexToolbox


def _fixture_repo(root: Path) -> None:
    (root / "uv.lock").write_text(
        """
version = 1

[[package]]
name = "demo-lib"
version = "1.2.3"
source = { registry = "https://pypi.org/simple" }
""".strip()
        + "\n",
        encoding="utf-8",
    )
    package = root / ".venv" / "lib" / "python3.12" / "site-packages" / "demo_lib"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text(
        'def ping() -> str:\n    """Return pong."""\n    return "pong"\n',
        encoding="utf-8",
    )


def test_cli_sync_and_list(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("DOCINDEX_CACHE_DIR", str(tmp_path / "cache"))
    repo = tmp_path / "repo"
    repo.mkdir()
    _fixture_repo(repo)
    assert main(["sync", "--repo", str(repo)]) == 0
    listed = capsys.readouterr().out
    assert "pypi:demo-lib@1.2.3" in listed
    assert main(["sig", "pypi:demo-lib@1.2.3", "ping"]) == 0
    assert "ping" in capsys.readouterr().out


@pytest.mark.asyncio
async def test_mcp_tools_register_and_query(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DOCINDEX_CACHE_DIR", str(tmp_path / "cache"))
    repo = tmp_path / "repo"
    repo.mkdir()
    _fixture_repo(repo)
    store = DocStore(tmp_path / "cache" / "registry.sqlite")
    sync_repo(repo, store)
    server = create_mcp_server(DocIndexToolbox(store))
    resolved = await server.call_tool(
        "resolve_library", {"name": "demo-lib", "repo_path": str(repo)}
    )
    assert "pypi:demo-lib@1.2.3" in str(resolved)
    signature = await server.call_tool(
        "get_api_signature", {"library_id": "pypi:demo-lib@1.2.3", "symbol": "ping"}
    )
    assert "pong" in str(signature) or "ping" in str(signature)
