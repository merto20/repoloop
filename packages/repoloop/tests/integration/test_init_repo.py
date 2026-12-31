"""Integration tests for `repoloop init`."""

from __future__ import annotations

import json
import subprocess
import tomllib
from pathlib import Path

import pytest
from typer.testing import CliRunner

from repoloop.cli import app
from repoloop.storage.builder import connect_lancedb
from repoloop.storage.schemas import get_latest_meta
from repoloop.storage.staleness import check_staleness


def _git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True)
    return proc.stdout.strip()


def _empty_git_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "app.py").write_text(
        "def greet(name: str) -> str:\n    return f'hello {name}'\n",
        encoding="utf-8",
    )
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Tester")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "initial")
    return repo


def _hash_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("REPOLOOP_EMBEDDING_PROVIDER", "hash")
    monkeypatch.setenv("REPOLOOP_EMBEDDING_MODEL", "hash-v1")
    monkeypatch.setenv("REPOLOOP_EMBEDDING_DIMS", "64")
    monkeypatch.setenv("REPOLOOP_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("REPOLOOP_LOCAL_DB_PATH", str(tmp_path / "init.lance"))


@pytest.mark.integration
def test_init_creates_config_index_and_mcp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _empty_git_repo(tmp_path)
    _hash_env(monkeypatch, tmp_path)
    runner = CliRunner()
    result = runner.invoke(app, ["init", "--repo", str(repo)])
    assert result.exit_code == 0, result.output
    assert (repo / ".repoloop.toml").is_file()
    assert (repo / ".cursor" / "mcp.json").is_file()
    assert (repo / ".mcp.json").is_file()
    assert (repo / ".vscode" / "mcp.json").is_file()
    assert (repo / "AGENTS.md").is_file()
    assert (repo / ".github" / "copilot-instructions.md").is_file()
    assert (repo / "CLAUDE.md").is_file()
    assert (repo / "GEMINI.md").is_file()
    assert (repo / ".agents" / "mcp_config.json").is_file()
    assert (repo / ".codex" / "config.toml").is_file()
    assert "Initialized" in result.output
    assert "repoloop ensure" in result.output

    cursor_mcp = json.loads((repo / ".cursor" / "mcp.json").read_text(encoding="utf-8"))
    assert "repoloop" in cursor_mcp["mcpServers"]
    assert "docindex" in cursor_mcp["mcpServers"]
    assert "repomem" in cursor_mcp["mcpServers"]
    assert "sessionattach" not in cursor_mcp["mcpServers"]
    assert "localcache" not in cursor_mcp["mcpServers"]

    root_mcp = json.loads((repo / ".mcp.json").read_text(encoding="utf-8"))
    assert root_mcp["mcpServers"]["repoloop"]["args"] == ["mcp", "--repo", "."]
    assert root_mcp["mcpServers"]["repoloop"]["type"] == "stdio"
    vscode_mcp = json.loads((repo / ".vscode" / "mcp.json").read_text(encoding="utf-8"))
    assert "repomem" in vscode_mcp["servers"]
    antigravity_mcp = json.loads((repo / ".agents" / "mcp_config.json").read_text(encoding="utf-8"))
    assert "repoloop" in antigravity_mcp["mcpServers"]
    assert "type" not in antigravity_mcp["mcpServers"]["repoloop"]
    codex_mcp = tomllib.loads((repo / ".codex" / "config.toml").read_text(encoding="utf-8"))
    assert "repoloop" in codex_mcp["mcp_servers"]
    assert "docindex" in codex_mcp["mcp_servers"]
    assert "repomem" in codex_mcp["mcp_servers"]

    toml = (repo / ".repoloop.toml").read_text(encoding="utf-8")
    assert 'mode = "snapshot"' in toml
    assert "telemetry = true" in toml

    db = connect_lancedb(tmp_path / "init.lance")
    meta = get_latest_meta(db)
    assert meta is not None
    assert check_staleness(repo, meta).state in {"synced", "dirty"}


@pytest.mark.integration
def test_init_leaves_existing_toml_unchanged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _empty_git_repo(tmp_path)
    _hash_env(monkeypatch, tmp_path)
    original = (
        'repo_id = "keep-me"\n'
        'mode = "snapshot"\n'
        "[embeddings]\n"
        'provider = "hash"\n'
        'model = "hash-v1"\n'
        "dims = 64\n"
    )
    (repo / ".repoloop.toml").write_text(original, encoding="utf-8")
    _git(repo, "add", ".repoloop.toml")
    _git(repo, "commit", "-m", "add config")

    runner = CliRunner()
    result = runner.invoke(app, ["init", "--repo", str(repo)])
    assert result.exit_code == 0, result.output
    assert (repo / ".repoloop.toml").read_text(encoding="utf-8") == original
    assert "kept:" in result.output
    assert ".repoloop.toml" in result.output


@pytest.mark.integration
def test_init_force_overwrites_toml(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _empty_git_repo(tmp_path)
    _hash_env(monkeypatch, tmp_path)
    (repo / ".repoloop.toml").write_text('repo_id = "old"\nmode = "snapshot"\n', encoding="utf-8")
    runner = CliRunner()
    result = runner.invoke(app, ["init", "--repo", str(repo), "--force"])
    assert result.exit_code == 0, result.output
    rewritten = (repo / ".repoloop.toml").read_text(encoding="utf-8")
    assert 'repo_id = "old"' not in rewritten
    assert "telemetry = true" in rewritten


@pytest.mark.integration
def test_init_doctor_reports_ready(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _empty_git_repo(tmp_path)
    _hash_env(monkeypatch, tmp_path)
    runner = CliRunner()
    init_res = runner.invoke(app, ["init", "--repo", str(repo)])
    assert init_res.exit_code == 0, init_res.output
    doctor = runner.invoke(app, ["doctor", "--repo", str(repo)])
    assert doctor.exit_code == 0, doctor.output
    assert "Tables verified" in doctor.output
    assert "Git alignment:" in doctor.output


def _mcp_servers(repo: Path, rel_path: str) -> dict[str, dict[str, object]]:
    payload = json.loads((repo / rel_path).read_text(encoding="utf-8"))
    key = "servers" if "servers" in payload else "mcpServers"
    servers = payload[key]
    assert isinstance(servers, dict)
    return servers


@pytest.mark.integration
def test_init_with_companions_installs_memory_hooks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _empty_git_repo(tmp_path)
    _hash_env(monkeypatch, tmp_path)
    runner = CliRunner()
    result = runner.invoke(app, ["init", "--repo", str(repo), "--with-companions"])
    assert result.exit_code == 0, result.output
    assert (repo / ".repomem" / "events.jsonl").is_file()
    assert (repo / ".cursor" / "hooks" / "ensure-index.py").is_file()
    assert (repo / ".cursor" / "hooks" / "memory-precheck.py").is_file()
    assert (repo / ".cursor" / "hooks" / "memory-reflect.py").is_file()
    hooks = json.loads((repo / ".cursor" / "hooks.json").read_text(encoding="utf-8"))
    commands = {
        item["command"]
        for event in hooks["hooks"].values()
        for item in event
        if isinstance(item, dict)
    }
    assert ".cursor/hooks/ensure-index.py" in commands
    assert ".cursor/hooks/memory-precheck.py" in commands
    assert ".cursor/hooks/memory-reflect.py" in commands
    assert (repo / ".github" / "hooks" / "ensure-index.py").is_file()
    assert (repo / ".github" / "hooks" / "memory-precheck.py").is_file()
    assert (repo / ".github" / "hooks" / "memory-reflect.py").is_file()
    copilot_hooks = json.loads(
        (repo / ".github" / "hooks" / "repoloop.json").read_text(encoding="utf-8")
    )
    copilot_commands = {
        item["command"]
        for event in copilot_hooks["hooks"].values()
        for item in event
        if isinstance(item, dict)
    }
    assert "python3 .github/hooks/ensure-index.py" in copilot_commands
    assert "python3 .github/hooks/memory-precheck.py" in copilot_commands
    assert "python3 .github/hooks/memory-reflect.py" in copilot_commands
    assert "agentStop" in copilot_hooks["hooks"]
    assert (repo / ".claude" / "hooks" / "ensure-index.py").is_file()
    assert (repo / ".claude" / "hooks" / "memory-precheck.py").is_file()
    assert (repo / ".claude" / "hooks" / "memory-reflect.py").is_file()
    claude_settings = json.loads((repo / ".claude" / "settings.json").read_text(encoding="utf-8"))
    claude_commands = {
        item["command"]
        for event in claude_settings["hooks"].values()
        for group in event
        if isinstance(group, dict)
        for item in group.get("hooks", [])
        if isinstance(item, dict)
    }
    assert "python3 .claude/hooks/ensure-index.py" in claude_commands
    assert "python3 .claude/hooks/memory-precheck.py" in claude_commands
    assert "python3 .claude/hooks/memory-reflect.py" in claude_commands
    assert "SessionStart" in claude_settings["hooks"]
    assert "Stop" in claude_settings["hooks"]
    assert (repo / ".agents" / "hooks" / "ensure-index.py").is_file()
    assert (repo / ".agents" / "hooks" / "memory-precheck.py").is_file()
    assert (repo / ".agents" / "hooks" / "memory-reflect.py").is_file()
    antigravity_hooks = json.loads((repo / ".agents" / "hooks.json").read_text(encoding="utf-8"))
    session = antigravity_hooks["repoloop-session"]["SessionStart"][0]
    precheck = antigravity_hooks["repoloop-precheck"]["PostToolUse"][0]["hooks"][0]
    reflect = antigravity_hooks["repoloop-reflect"]["Stop"][0]
    assert session["command"] == "python3 ./hooks/ensure-index.py"
    assert precheck["command"] == "python3 ./hooks/memory-precheck.py"
    assert reflect["command"] == "python3 ./hooks/memory-reflect.py"
    assert (repo / ".codex" / "hooks" / "ensure-index.py").is_file()
    assert (repo / ".codex" / "hooks" / "memory-precheck.py").is_file()
    assert (repo / ".codex" / "hooks" / "memory-reflect.py").is_file()
    codex_hooks = json.loads((repo / ".codex" / "hooks.json").read_text(encoding="utf-8"))
    codex_commands = {
        item["command"]
        for event in codex_hooks["hooks"].values()
        for group in event
        if isinstance(group, dict)
        for item in group.get("hooks", [])
        if isinstance(item, dict)
    }
    assert (
        'python3 "$(git rev-parse --show-toplevel)/.codex/hooks/ensure-index.py"' in codex_commands
    )
    assert (
        'python3 "$(git rev-parse --show-toplevel)/.codex/hooks/memory-precheck.py"'
        in codex_commands
    )
    assert (
        'python3 "$(git rev-parse --show-toplevel)/.codex/hooks/memory-reflect.py"'
        in codex_commands
    )


@pytest.mark.integration
def test_init_sessionattach_flag_adds_only_that_server(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _empty_git_repo(tmp_path)
    _hash_env(monkeypatch, tmp_path)
    runner = CliRunner()
    first = runner.invoke(app, ["init", "--repo", str(repo), "--sessionattach"])
    assert first.exit_code == 0, first.output
    for rel_path in (".cursor/mcp.json", ".mcp.json", ".vscode/mcp.json"):
        servers = _mcp_servers(repo, rel_path)
        assert "sessionattach" in servers
        assert "localcache" not in servers
    agents = _mcp_servers(repo, ".agents/mcp_config.json")
    assert "sessionattach" in agents
    codex = tomllib.loads((repo / ".codex" / "config.toml").read_text(encoding="utf-8"))
    assert "sessionattach" in codex["mcp_servers"]
    assert "localcache" not in codex["mcp_servers"]


@pytest.mark.integration
def test_init_rerun_adds_only_flagged_optional_servers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _empty_git_repo(tmp_path)
    _hash_env(monkeypatch, tmp_path)
    runner = CliRunner()
    first = runner.invoke(app, ["init", "--repo", str(repo)])
    assert first.exit_code == 0, first.output
    original_toml = (repo / ".repoloop.toml").read_text(encoding="utf-8")

    add_session = runner.invoke(app, ["init", "--repo", str(repo), "--sessionattach"])
    assert add_session.exit_code == 0, add_session.output
    assert "Updated MCP servers" in add_session.output
    assert (repo / ".repoloop.toml").read_text(encoding="utf-8") == original_toml
    cursor = _mcp_servers(repo, ".cursor/mcp.json")
    assert "sessionattach" in cursor
    assert "localcache" not in cursor
    assert cursor["repoloop"]["command"] == "repoloop"

    add_cache = runner.invoke(app, ["init", "--repo", str(repo), "--localcache"])
    assert add_cache.exit_code == 0, add_cache.output
    cursor = _mcp_servers(repo, ".cursor/mcp.json")
    vscode = _mcp_servers(repo, ".vscode/mcp.json")
    assert "sessionattach" in cursor
    assert "localcache" in cursor
    assert vscode["localcache"]["type"] == "stdio"
    root_servers = _mcp_servers(repo, ".mcp.json")
    assert "sessionattach" in root_servers
    assert "localcache" in root_servers
    agents = _mcp_servers(repo, ".agents/mcp_config.json")
    assert "sessionattach" in agents
    assert "localcache" in agents
    codex = tomllib.loads((repo / ".codex" / "config.toml").read_text(encoding="utf-8"))
    assert "sessionattach" in codex["mcp_servers"]
    assert "localcache" in codex["mcp_servers"]


@pytest.mark.integration
def test_init_codex_toml_keeps_unrelated_settings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _empty_git_repo(tmp_path)
    _hash_env(monkeypatch, tmp_path)
    config = repo / ".codex" / "config.toml"
    config.parent.mkdir(parents=True)
    config.write_text('model = "gpt-5.4"\n', encoding="utf-8")
    runner = CliRunner()
    result = runner.invoke(app, ["init", "--repo", str(repo), "--force"])
    assert result.exit_code == 0, result.output
    payload = tomllib.loads(config.read_text(encoding="utf-8"))
    assert payload["model"] == "gpt-5.4"
    assert "repoloop" in payload["mcp_servers"]
