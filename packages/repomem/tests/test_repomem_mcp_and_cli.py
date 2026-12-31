from pathlib import Path

import pytest

from repomem.cli import main
from repomem.mcp_server import create_mcp_server
from repomem.toolbox import RepoMemToolbox


def test_cli_add_and_search(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("REPOMEM_CACHE_DIR", str(tmp_path / "cache"))
    repo = tmp_path / "repo"
    repo.mkdir()
    assert (
        main(
            [
                "--repo",
                str(repo),
                "add",
                "--kind",
                "decision",
                "--title",
                "Use Mode B on NAS",
                "--text",
                "Snapshot archives are safer than live Lance files.",
                "--path",
                "docs/schema-and-storage-modes.md",
            ]
        )
        == 0
    )
    capsys.readouterr()
    assert main(["--repo", str(repo), "search", "snapshot"]) == 0
    assert "Mode B" in capsys.readouterr().out
    assert main(["--repo", str(repo), "catalog"]) == 0
    assert "Use Mode B on NAS" in capsys.readouterr().out


@pytest.mark.asyncio
async def test_mcp_precheck(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REPOMEM_CACHE_DIR", str(tmp_path / "cache"))
    repo = tmp_path / "repo"
    repo.mkdir()
    tools = RepoMemToolbox(repo)
    tools.remember(
        "failed_attempt",
        "Live Lance on SMB",
        "Do not open .lance files over SMB.",
        paths=["docs/schema-and-storage-modes.md"],
    )
    server = create_mcp_server(tools)
    result = await server.call_tool("precheck", {"paths": ["docs/schema-and-storage-modes.md"]})
    assert "SMB" in str(result)
