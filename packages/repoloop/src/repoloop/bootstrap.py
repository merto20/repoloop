"""One-command local repository onboarding for repoloop."""

from __future__ import annotations

import json
import shutil
import subprocess
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from repoloop.companion_hooks import install_memory_hooks
from repoloop.config import RepoLoopConfig, load_config
from repoloop.discovery import discover_files
from repoloop.git_utils import get_repo_info
from repoloop.storage.builder import BuildReport, build_index, connect_lancedb
from repoloop.storage.maintenance import verify_database
from repoloop.storage.staleness import check_staleness

REPO_CONFIG_NAME = ".repoloop.toml"
AGENTS_MARKER = "## Codebase Search & Navigation (`repoloop` MCP)"

AGENTS_SNIPPET = """\
## Codebase Search & Navigation (`repoloop` MCP)

- Use the `repoloop` MCP server for every AI task that needs repository context. Do not use broad grep, glob, or full-file reads on indexed source files while it is connected.
- Start a coding task with the core loop: `get_repo_map` → `get_task_context` → `get_symbol_source` → `get_change_impact`.
- After a `shellslim` failure, pass `file:line` frames as `get_task_context(locations=...)` or `map_locations(traceback_text=...)`.
- When a symbol name is known, use `find_symbol` or `get_symbol_source` before `search_code`.
- Start `search_code` with `limit=3` and default `detail="minimal"`. Use `path_prefix`, `kind`, and `language` whenever possible. Escalate to `detail="signature"` or `get_symbol_source` before `detail="full"`.
- For large or unfamiliar files, call `get_file_outline` with `detail="skeleton"` before reading raw lines.
- Read code with `get_symbol_source`. Disambiguate with `rel_path` or `line`. If output is truncated, continue with `from_line=N`.
- Before editing a symbol, call `get_change_impact`. Treat `[ambiguous]` and `[unresolved]` as incomplete.
- Use `docindex` for third-party APIs and `repomem.precheck` before editing risky files.
- At wrap-up after edits, call `repomem.reflect` or `repomem.remember` for durable corrections.
- Use `sessionattach` and `localcache` only when those MCP servers are configured.
- Call `index_status(refresh=true)` after pulling new commits. `repoloop mcp` runs `repoloop ensure` on startup.
"""


@dataclass
class InitResult:
    """Files written or preserved, plus the first full build."""

    repo_root: Path
    wrote: list[str] = field(default_factory=list)
    kept: list[str] = field(default_factory=list)
    included_files: int = 0
    excluded_files: int = 0
    build: BuildReport | None = None
    doctor_state: str | None = None
    companion_notes: list[str] = field(default_factory=list)


def _default_toml(
    *,
    repo_id: str,
    mode: Literal["direct", "snapshot"],
    storage_uri: str | None,
    with_companions: bool,
) -> str:
    lines = [
        f'repo_id = "{repo_id}"',
        f'mode = "{mode}"',
        'log_level = "INFO"',
    ]
    if with_companions:
        lines.append('memory_file = ".repomem/events.jsonl"')
    lines.extend(
        [
            "",
            "[embeddings]",
            'provider = "fastembed"',
            'model = "BAAI/bge-small-en-v1.5"',
            "dims = 384",
            "",
            "[mcp]",
            "default_max_tokens = 500",
            "hard_max_tokens = 2000",
            'default_detail = "minimal"',
            'tokenizer = "auto"',
            "telemetry = true",
            "session_ttl_secs = 3600",
        ]
    )
    if storage_uri:
        lines.extend(["", "[storage]", f'uri = "{storage_uri}"'])
    lines.append("")
    return "\n".join(lines)


def _optional_server_entry(name: str, *, vscode: bool) -> dict[str, object]:
    del vscode
    return {"type": "stdio", "command": name, "args": ["mcp"]}


def _mcp_servers_key(payload: dict[str, Any], *, vscode: bool) -> str:
    if vscode or "servers" in payload:
        return "servers"
    return "mcpServers"


def _with_optional_servers(
    payload: dict[str, Any],
    optional_servers: tuple[str, ...],
    *,
    vscode: bool,
) -> dict[str, Any]:
    key = _mcp_servers_key(payload, vscode=vscode)
    raw_servers = payload.get(key) or {}
    if not isinstance(raw_servers, dict):
        raise ValueError(f"MCP config key '{key}' must be a JSON object.")
    servers = dict(raw_servers)
    for name in optional_servers:
        servers.setdefault(name, _optional_server_entry(name, vscode=vscode))
    updated = dict(payload)
    updated[key] = servers
    return updated


def _cursor_mcp(optional_servers: tuple[str, ...] = ()) -> dict[str, object]:
    return _with_optional_servers(
        {
            "mcpServers": {
                "repoloop": {
                    "command": "repoloop",
                    "args": ["mcp", "--repo", "${workspaceFolder}"],
                },
                "docindex": {"command": "docindex", "args": ["mcp"]},
                "repomem": {
                    "command": "repomem",
                    "args": ["mcp", "--repo", "${workspaceFolder}"],
                },
            }
        },
        optional_servers,
        vscode=False,
    )


def _root_mcp(optional_servers: tuple[str, ...] = ()) -> dict[str, object]:
    return _with_optional_servers(
        {
            "mcpServers": {
                "repoloop": {
                    "type": "stdio",
                    "command": "repoloop",
                    "args": ["mcp", "--repo", "."],
                },
                "docindex": {"type": "stdio", "command": "docindex", "args": ["mcp"]},
                "repomem": {
                    "type": "stdio",
                    "command": "repomem",
                    "args": ["mcp", "--repo", "."],
                },
            }
        },
        optional_servers,
        vscode=False,
    )


def _antigravity_mcp(optional_servers: tuple[str, ...] = ()) -> dict[str, object]:
    payload = _with_optional_servers(
        {
            "mcpServers": {
                "repoloop": {
                    "command": "repoloop",
                    "args": ["mcp", "--repo", "."],
                },
                "docindex": {"command": "docindex", "args": ["mcp"]},
                "repomem": {
                    "command": "repomem",
                    "args": ["mcp", "--repo", "."],
                },
            }
        },
        optional_servers,
        vscode=False,
    )
    servers = payload.get("mcpServers")
    if isinstance(servers, dict):
        for name in optional_servers:
            entry = servers.get(name)
            if isinstance(entry, dict):
                entry.pop("type", None)
    return payload


def _codex_mcp_servers(optional_servers: tuple[str, ...] = ()) -> dict[str, dict[str, object]]:
    servers: dict[str, dict[str, object]] = {
        "repoloop": {"command": "repoloop", "args": ["mcp", "--repo", "."]},
        "docindex": {"command": "docindex", "args": ["mcp"]},
        "repomem": {"command": "repomem", "args": ["mcp", "--repo", "."]},
    }
    for name in optional_servers:
        servers[name] = {"command": name, "args": ["mcp"]}
    return servers


def _toml_quote(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _render_codex_mcp_tables(servers: dict[str, dict[str, object]]) -> str:
    chunks: list[str] = []
    for name, entry in servers.items():
        command = str(entry.get("command") or name)
        raw_args = entry.get("args") or []
        args = [str(item) for item in raw_args] if isinstance(raw_args, list) else []
        chunks.append(f"[mcp_servers.{name}]")
        chunks.append(f"command = {_toml_quote(command)}")
        rendered = ", ".join(_toml_quote(item) for item in args)
        chunks.append(f"args = [{rendered}]")
        chunks.append("")
    return "\n".join(chunks)


def _write_codex_mcp(
    root: Path,
    *,
    force: bool,
    optional_servers: tuple[str, ...],
    merge_existing: bool,
    result: InitResult,
) -> None:
    path = root / ".codex" / "config.toml"
    rel = ".codex/config.toml"
    wanted = (
        {name: {"command": name, "args": ["mcp"]} for name in optional_servers}
        if merge_existing
        else _codex_mcp_servers(optional_servers)
    )
    if not path.exists():
        if merge_existing:
            wanted = _codex_mcp_servers(optional_servers)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(_render_codex_mcp_tables(wanted), encoding="utf-8")
        result.wrote.append(rel)
        return
    try:
        existing = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise ValueError(f"Cannot update {rel}: invalid TOML ({exc})") from exc
    _ = force  # keep unrelated Codex settings; never rewrite the whole file
    current = existing.get("mcp_servers")
    current_servers = current if isinstance(current, dict) else {}
    missing = {name: entry for name, entry in wanted.items() if name not in current_servers}
    if not missing:
        result.kept.append(rel)
        return
    current_text = path.read_text(encoding="utf-8")
    suffix = "" if current_text.endswith("\n") else "\n"
    path.write_text(
        current_text + suffix + "\n" + _render_codex_mcp_tables(missing),
        encoding="utf-8",
    )
    result.wrote.append(rel)


def _vscode_mcp(optional_servers: tuple[str, ...] = ()) -> dict[str, object]:
    return _with_optional_servers(
        {
            "servers": {
                "repoloop": {
                    "type": "stdio",
                    "command": "repoloop",
                    "args": ["mcp", "--repo", "${workspaceFolder}"],
                },
                "docindex": {"type": "stdio", "command": "docindex", "args": ["mcp"]},
                "repomem": {
                    "type": "stdio",
                    "command": "repomem",
                    "args": ["mcp", "--repo", "${workspaceFolder}"],
                },
            }
        },
        optional_servers,
        vscode=True,
    )


def _write_text(path: Path, content: str, *, force: bool, result: InitResult) -> None:
    rel = path.relative_to(result.repo_root).as_posix()
    if path.exists() and not force:
        result.kept.append(rel)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    result.wrote.append(rel)


def _write_json(path: Path, payload: dict[str, object], *, force: bool, result: InitResult) -> None:
    _write_text(path, json.dumps(payload, indent=2) + "\n", force=force, result=result)


def _merge_optional_servers(
    path: Path,
    payload: dict[str, Any],
    optional_servers: tuple[str, ...],
    *,
    vscode: bool,
    result: InitResult,
) -> None:
    rel = path.relative_to(result.repo_root).as_posix()
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        result.wrote.append(rel)
        return

    try:
        existing = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"Cannot update {rel}: invalid JSON ({exc})") from exc
    if not isinstance(existing, dict):
        raise ValueError(f"Cannot update {rel}: expected a JSON object.")

    merged = _with_optional_servers(existing, optional_servers, vscode=vscode)
    if path.name == "mcp_config.json":
        servers = merged.get("mcpServers")
        if isinstance(servers, dict):
            for entry in servers.values():
                if isinstance(entry, dict):
                    entry.pop("type", None)
    if merged == existing:
        result.kept.append(rel)
        return
    path.write_text(json.dumps(merged, indent=2) + "\n", encoding="utf-8")
    result.wrote.append(rel)


def _optional_server_names(*, with_sessionattach: bool, with_localcache: bool) -> tuple[str, ...]:
    names: list[str] = []
    if with_sessionattach:
        names.append("sessionattach")
    if with_localcache:
        names.append("localcache")
    return tuple(names)


def _write_mcp_configs(
    root: Path,
    *,
    force: bool,
    optional_servers: tuple[str, ...],
    merge_existing: bool,
    result: InitResult,
) -> None:
    targets = (
        (root / ".cursor" / "mcp.json", _cursor_mcp(optional_servers), False),
        (root / ".mcp.json", _root_mcp(optional_servers), False),
        (root / ".vscode" / "mcp.json", _vscode_mcp(optional_servers), True),
        (root / ".agents" / "mcp_config.json", _antigravity_mcp(optional_servers), False),
    )
    _write_codex_mcp(
        root,
        force=force,
        optional_servers=optional_servers,
        merge_existing=merge_existing,
        result=result,
    )
    for path, payload, vscode in targets:
        if merge_existing and optional_servers:
            _merge_optional_servers(
                path,
                payload,
                optional_servers,
                vscode=vscode,
                result=result,
            )
        else:
            _write_json(path, payload, force=force, result=result)


def _ensure_agents_snippet(repo_root: Path, result: InitResult) -> None:
    path = repo_root / "AGENTS.md"
    rel = "AGENTS.md"
    if not path.exists():
        path.write_text(AGENTS_SNIPPET, encoding="utf-8")
        result.wrote.append(rel)
        return
    existing = path.read_text(encoding="utf-8")
    if AGENTS_MARKER in existing:
        result.kept.append(rel)
        return
    suffix = "" if existing.endswith("\n") else "\n"
    path.write_text(existing + suffix + "\n" + AGENTS_SNIPPET, encoding="utf-8")
    result.wrote.append(rel)


def _ensure_copilot_instructions(repo_root: Path, result: InitResult) -> None:
    path = repo_root / ".github" / "copilot-instructions.md"
    rel = ".github/copilot-instructions.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        path.write_text(AGENTS_SNIPPET, encoding="utf-8")
        result.wrote.append(rel)
        return
    existing = path.read_text(encoding="utf-8")
    if AGENTS_MARKER in existing:
        result.kept.append(rel)
        return
    suffix = "" if existing.endswith("\n") else "\n"
    path.write_text(existing + suffix + "\n" + AGENTS_SNIPPET, encoding="utf-8")
    result.wrote.append(rel)


CLAUDE_SNIPPET = (
    "Follow `AGENTS.md`. Use the `repoloop` MCP server for every AI task that needs "
    "repository context.\n"
)


def _ensure_claude_instructions(repo_root: Path, result: InitResult) -> None:
    path = repo_root / "CLAUDE.md"
    rel = "CLAUDE.md"
    if not path.exists():
        path.write_text(CLAUDE_SNIPPET, encoding="utf-8")
        result.wrote.append(rel)
        return
    existing = path.read_text(encoding="utf-8")
    if "repoloop" in existing:
        result.kept.append(rel)
        return
    suffix = "" if existing.endswith("\n") else "\n"
    path.write_text(existing + suffix + "\n" + CLAUDE_SNIPPET, encoding="utf-8")
    result.wrote.append(rel)


GEMINI_SNIPPET = (
    "Follow `AGENTS.md`. Use the `repoloop` MCP server for every AI task that needs "
    "repository context.\n"
)


def _ensure_gemini_instructions(repo_root: Path, result: InitResult) -> None:
    path = repo_root / "GEMINI.md"
    rel = "GEMINI.md"
    if not path.exists():
        path.write_text(GEMINI_SNIPPET, encoding="utf-8")
        result.wrote.append(rel)
        return
    existing = path.read_text(encoding="utf-8")
    if "repoloop" in existing:
        result.kept.append(rel)
        return
    suffix = "" if existing.endswith("\n") else "\n"
    path.write_text(existing + suffix + "\n" + GEMINI_SNIPPET, encoding="utf-8")
    result.wrote.append(rel)


def _seed_companions(repo_root: Path, result: InitResult) -> None:
    memory_dir = repo_root / ".repomem"
    memory_dir.mkdir(parents=True, exist_ok=True)
    events = memory_dir / "events.jsonl"
    if not events.exists():
        events.write_text("", encoding="utf-8")
        result.wrote.append(".repomem/events.jsonl")
    else:
        result.kept.append(".repomem/events.jsonl")

    wrote, kept = install_memory_hooks(repo_root)
    result.wrote.extend(wrote)
    result.kept.extend(kept)

    docindex = shutil.which("docindex")
    if docindex is None:
        result.companion_notes.append("docindex not on PATH; skip library sync.")
        return
    proc = subprocess.run(
        [docindex, "sync", "--repo", str(repo_root)],
        cwd=repo_root,
        check=False,
        capture_output=True,
        text=True,
    )
    if proc.returncode == 0:
        result.companion_notes.append("docindex sync completed.")
    else:
        detail = (proc.stderr or proc.stdout).strip() or f"exit {proc.returncode}"
        result.companion_notes.append(f"docindex sync skipped: {detail}")


def init_repository(
    repo_root: Path,
    *,
    force: bool = False,
    with_companions: bool = False,
    with_sessionattach: bool = False,
    with_localcache: bool = False,
    mode: Literal["direct", "snapshot"] = "snapshot",
    storage_uri: str | None = None,
) -> InitResult:
    """Write local defaults, build a full index, and verify it."""
    root = repo_root.resolve()
    if mode == "direct" and not storage_uri:
        raise ValueError("Mode A init requires --storage-uri.")

    optional_servers = _optional_server_names(
        with_sessionattach=with_sessionattach,
        with_localcache=with_localcache,
    )
    config_path = root / REPO_CONFIG_NAME
    result = InitResult(repo_root=root)

    # Re-running init with optional MCP flags only adds those servers.
    if config_path.exists() and not force and optional_servers:
        result.kept.append(REPO_CONFIG_NAME)
        _write_mcp_configs(
            root,
            force=False,
            optional_servers=optional_servers,
            merge_existing=True,
            result=result,
        )
        return result

    info = get_repo_info(root)
    if config_path.exists() and not force:
        result.kept.append(REPO_CONFIG_NAME)
    else:
        config_path.write_text(
            _default_toml(
                repo_id=info.repo_id,
                mode=mode,
                storage_uri=storage_uri,
                with_companions=with_companions,
            ),
            encoding="utf-8",
        )
        result.wrote.append(REPO_CONFIG_NAME)

    _write_mcp_configs(
        root,
        force=force,
        optional_servers=optional_servers,
        merge_existing=False,
        result=result,
    )
    _ensure_agents_snippet(root, result)
    _ensure_copilot_instructions(root, result)
    _ensure_claude_instructions(root, result)
    _ensure_gemini_instructions(root, result)

    if with_companions:
        _seed_companions(root, result)

    cfg: RepoLoopConfig = load_config(root)
    discovery = discover_files(root, cfg.discovery)
    result.included_files = len(discovery.files)
    result.excluded_files = len(discovery.excluded)

    result.build = build_index(root, cfg, full=True, optimize=True)
    db = connect_lancedb(result.build.db_uri)
    report = verify_database(db)
    if not report.ok or report.meta is None:
        errors = "; ".join(report.errors) or "index verification failed"
        raise RuntimeError(errors)
    result.doctor_state = check_staleness(root, report.meta).state
    return result
