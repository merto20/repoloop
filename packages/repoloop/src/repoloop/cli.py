"""Typer CLI entrypoint for repoloop (logs routed strictly to stderr)."""

from __future__ import annotations

import re
from datetime import timedelta
from pathlib import Path
from typing import Annotated, Any, Literal

import lancedb
import typer
from rich.console import Console
from rich.table import Table

from repoloop import __version__
from repoloop.bootstrap import init_repository
from repoloop.config import RepoLoopConfig, configure_logging, load_config
from repoloop.discovery import discover_files
from repoloop.embeddings.base import EmbedderError, create_embedder
from repoloop.ensure import ensure_index
from repoloop.git_utils import find_repo_root, get_repo_info
from repoloop.mcp_server.formatting import format_index_status, format_search_results
from repoloop.mcp_server.server import run_stdio_server
from repoloop.mcp_server.telemetry import session_report, summary_path
from repoloop.storage.builder import build_index, connect_lancedb
from repoloop.storage.maintenance import (
    get_database_stats,
    optimize_database,
    purge_paths_from_history,
    rollback_to_snapshot,
    verify_database,
)
from repoloop.storage.query import QueryEngine
from repoloop.storage.schemas import get_latest_meta
from repoloop.storage.staleness import check_staleness
from repoloop.sync.base import (
    connect_direct_remote,
    create_snapshot_store,
    pull_snapshot,
    push_snapshot,
)
from repoloop.sync.cache import SnapshotCache

app = typer.Typer(
    name="repoloop",
    help="LanceDB-powered repository indexer, dual-mode sync, and local MCP server.",
    no_args_is_help=True,
)
cache_app = typer.Typer(help="Manage local workstation Mode B snapshot cache.")
app.add_typer(cache_app, name="cache")

err_console = Console(stderr=True)
out_console = Console()


def _parse_duration(spec: str) -> timedelta:
    """Parse durations like '0d', '7d', '24h', '30m', '0s'."""
    match = re.fullmatch(r"\s*(\d+)\s*([dhms])\s*", spec.lower())
    if not match:
        raise typer.BadParameter(
            f"Invalid duration '{spec}'. Use e.g. '7d', '24h', '30m', or '0d'."
        )
    val = int(match.group(1))
    unit = match.group(2)
    return {
        "d": timedelta(days=val),
        "h": timedelta(hours=val),
        "m": timedelta(minutes=val),
        "s": timedelta(seconds=val),
    }[unit]


def _resolve_context(
    repo: Path | None,
    config_file: Path | None = None,
    cli_overrides: dict[str, Any] | None = None,
) -> tuple[Path, RepoLoopConfig, str]:
    repo_root = find_repo_root(repo)
    cfg = load_config(repo_root, config_file=config_file, cli_overrides=cli_overrides)
    configure_logging(cfg.log_level)
    info = get_repo_info(repo_root, repo_id_override=cfg.repo_id)
    return repo_root, cfg, info.repo_id


def _open_active_db(
    repo_root: Path, cfg: RepoLoopConfig, repo_id: str, db_uri: str | None = None
) -> tuple[Any, str]:
    if db_uri:
        opts = (
            cfg.storage.resolved_storage_options()
            if db_uri.startswith(("s3://", "gs://", "az://"))
            else None
        )
        return connect_lancedb(db_uri, storage_options=opts), db_uri
    if cfg.mode == "direct" and cfg.storage.uri:
        return connect_direct_remote(cfg), cfg.storage.uri
    cache = SnapshotCache(cfg.cache.dir, max_snapshots=cfg.cache.max_snapshots)
    cached = cache.get_active_snapshot_dir(repo_id)
    if cached is not None:
        return connect_lancedb(cached), str(cached)
    local_dir = cfg.effective_local_db_path(repo_root, repo_id)
    if local_dir.is_dir():
        return connect_lancedb(local_dir), str(local_dir)
    raise typer.BadParameter(
        f"No index found for '{repo_id}'. Run `repoloop ensure`, `repoloop build`, or `repoloop pull` first."
    )


@app.command()
def version() -> None:
    """Show repoloop and LanceDB versions."""
    out_console.print(f"repoloop {__version__} (lancedb {lancedb.__version__})")


@app.command()
def init(
    repo: Annotated[Path | None, typer.Option("--repo", help="Repository root path.")] = None,
    force: Annotated[
        bool,
        typer.Option("--force", help="Overwrite existing .repoloop.toml and MCP config files."),
    ] = False,
    with_companions: Annotated[
        bool,
        typer.Option(
            "--with-companions",
            help="Seed .repomem/events.jsonl, install Cursor, Copilot, Claude Code, Antigravity, and Codex memory hooks, and sync docindex if available.",
        ),
    ] = False,
    sessionattach: Annotated[
        bool,
        typer.Option(
            "--sessionattach",
            help="Add the sessionattach MCP server. On re-run, only update MCP configs.",
        ),
    ] = False,
    localcache: Annotated[
        bool,
        typer.Option(
            "--localcache",
            help="Add the localcache MCP server. On re-run, only update MCP configs.",
        ),
    ] = False,
    mode: Annotated[
        Literal["snapshot", "direct"],
        typer.Option("--mode", help="Storage mode: snapshot (default) or direct."),
    ] = "snapshot",
    storage_uri: Annotated[
        str | None,
        typer.Option("--storage-uri", help="Optional Mode A/B storage URI."),
    ] = None,
) -> None:
    """Prepare a local repository for agent use: config, MCP files, index, and doctor checks."""
    repo_root = find_repo_root(repo)
    configure_logging("INFO")
    try:
        result = init_repository(
            repo_root,
            force=force,
            with_companions=with_companions,
            with_sessionattach=sessionattach,
            with_localcache=localcache,
            mode=mode,
            storage_uri=storage_uri,
        )
    except Exception as exc:
        err_console.print(f"[red]init failed:[/red] {exc}")
        raise typer.Exit(code=1) from exc

    heading = "Updated MCP servers" if result.build is None else "Initialized"
    out_console.print(f"[green]{heading}[/green] {result.repo_root}")
    if result.wrote:
        out_console.print("  wrote: " + ", ".join(result.wrote))
    if result.kept:
        out_console.print("  kept: " + ", ".join(result.kept))
    if result.build is not None:
        out_console.print(
            f"  discovery: {result.included_files} included, {result.excluded_files} excluded"
        )
    if result.build is not None:
        out_console.print(
            f"  built ({result.build.mode}) {result.build.db_uri} @ {result.build.meta.commit_sha[:12]}"
        )
    if result.doctor_state is not None:
        out_console.print(f"  doctor: {result.doctor_state}")
    for note in result.companion_notes:
        out_console.print(f"  {note}")
    out_console.print("Next:")
    out_console.print('  repoloop query "authentication token verification"')
    out_console.print("  repoloop ensure")
    out_console.print("  repoloop mcp --repo .")


@app.command()
def build(
    repo: Annotated[Path | None, typer.Option("--repo", help="Repository root path.")] = None,
    full: Annotated[bool, typer.Option("--full", help="Force full clean rebuild.")] = False,
    dry_run_discovery: Annotated[
        bool,
        typer.Option(
            "--dry-run-discovery", help="Audit eligible/excluded files without writing LanceDB."
        ),
    ] = False,
    no_optimize: Annotated[
        bool, typer.Option("--no-optimize", help="Skip fragment compaction.")
    ] = False,
    db_uri: Annotated[
        str | None, typer.Option("--db-uri", help="Override target LanceDB URI/path.")
    ] = None,
    config_file: Annotated[
        Path | None, typer.Option("--config", help="Explicit TOML config file.")
    ] = None,
) -> None:
    """Build or incrementally update the LanceDB index."""
    repo_root, cfg, _repo_id = _resolve_context(repo, config_file=config_file)

    if dry_run_discovery:
        disc = discover_files(repo_root, cfg.discovery)
        out_console.print(
            f"[bold]Dry-run discovery under {repo_root}:[/bold] "
            f"{len(disc.files)} included, {len(disc.excluded)} excluded."
        )
        for f in disc.files:
            out_console.print(f"  + {f.rel_path} ({f.size_bytes} B, {f.line_count} lines)")
        if disc.excluded:
            out_console.print("[dim]Excluded files (first 50):[/dim]")
            for ex in disc.excluded[:50]:
                out_console.print(f"  - {ex.rel_path} [{ex.reason}]")
        return

    report = build_index(
        repo_root,
        cfg,
        db_uri=db_uri,
        full=full,
        optimize=not no_optimize,
    )
    out_console.print(
        f"[green]Built ({report.mode})[/green] {report.db_uri} @ {report.meta.commit_sha[:12]}\n"
        f"  files: total={report.files_total} added={report.files_added} "
        f"modified={report.files_modified} deleted={report.files_deleted} "
        f"unchanged={report.files_unchanged} excluded={report.excluded_count}\n"
        f"  written: symbols={report.symbols_written} edges={report.edges_written} "
        f"chunks={report.chunks_written}\n"
        f"  embeddings: computed={report.embeddings_computed} reused={report.embeddings_reused} "
        f"ann={report.ann_strategy.kind}\n"
        f"  meta snapshot: {report.meta.snapshot_id} versions={report.meta.table_versions()}"
    )


@app.command()
def ensure(
    repo: Annotated[Path | None, typer.Option("--repo", help="Repository root path.")] = None,
    db_uri: Annotated[
        str | None, typer.Option("--db-uri", help="Override target LanceDB URI/path.")
    ] = None,
    config_file: Annotated[
        Path | None, typer.Option("--config", help="Explicit TOML config file.")
    ] = None,
) -> None:
    """Create or refresh the local index so it matches git HEAD."""
    repo_root, cfg, _repo_id = _resolve_context(repo, config_file=config_file)
    try:
        result = ensure_index(repo_root, cfg, db_uri=db_uri)
    except Exception as exc:
        err_console.print(f"[red]ensure failed:[/red] {exc}")
        raise typer.Exit(code=1) from exc

    if result.action in {"built_full", "built_incremental"}:
        out_console.print(f"[green]{result.summary}[/green]")
    elif result.action == "dirty":
        out_console.print(f"[yellow]{result.summary}[/yellow]")
        if result.staleness is not None:
            for path in sorted(result.staleness.dirty_status.all_dirty)[:50]:
                out_console.print(f"  - {path}")
    else:
        out_console.print(result.summary)

    if (
        result.staleness is not None
        and result.staleness.dirty_status.is_dirty
        and result.action != "dirty"
    ):
        out_console.print(
            "[yellow]Working tree is dirty; MCP source tools will read uncommitted files live.[/yellow]"
        )


@app.command()
def push(
    repo: Annotated[Path | None, typer.Option("--repo", help="Repository root path.")] = None,
    no_compact: Annotated[
        bool, typer.Option("--no-compact", help="Skip optimize(0d) before packing.")
    ] = False,
    db_path: Annotated[
        Path | None, typer.Option("--db-path", help="Local LanceDB directory to push.")
    ] = None,
    config_file: Annotated[
        Path | None, typer.Option("--config", help="Explicit TOML config file.")
    ] = None,
) -> None:
    """Package and push a Mode B `.lance.tar.zst[.age]` snapshot and flip `latest.json`."""
    repo_root, cfg, repo_id = _resolve_context(repo, config_file=config_file)
    if cfg.mode == "direct":
        err_console.print(
            "[yellow]Mode A (direct) writes directly to remote storage during `repoloop build`. "
            "No separate push required.[/yellow]"
        )
        return
    lance_dir = db_path or cfg.effective_local_db_path(repo_root, repo_id)
    res = push_snapshot(lance_dir, cfg, compact_before_pack=not no_compact)
    out_console.print(
        f"[green]Pushed[/green] {res.artifact_rel_path} "
        f"({res.manifest.artifact.compressed_bytes} B compressed, "
        f"encrypted={res.manifest.artifact.encrypted}) and updated latest.json."
    )


@app.command()
def pull(
    repo: Annotated[Path | None, typer.Option("--repo", help="Repository root path.")] = None,
    force: Annotated[
        bool, typer.Option("--force", help="Re-download and replace cached snapshot.")
    ] = False,
    config_file: Annotated[
        Path | None, typer.Option("--config", help="Explicit TOML config file.")
    ] = None,
) -> None:
    """Pull the latest Mode B snapshot into `~/.cache/repoloop`."""
    _repo_root, cfg, repo_id = _resolve_context(repo, config_file=config_file)
    res = pull_snapshot(repo_id, cfg, force=force)
    out_console.print(res.message)


@app.command()
def status(
    repo: Annotated[Path | None, typer.Option("--repo", help="Repository root path.")] = None,
    db_uri: Annotated[
        str | None, typer.Option("--db-uri", help="Explicit LanceDB URI/path.")
    ] = None,
    config_file: Annotated[
        Path | None, typer.Option("--config", help="Explicit TOML config file.")
    ] = None,
) -> None:
    """Show index commit, schema/model metadata, and git staleness status."""
    repo_root, cfg, repo_id = _resolve_context(repo, config_file=config_file)
    db, uri = _open_active_db(repo_root, cfg, repo_id, db_uri=db_uri)
    meta = get_latest_meta(db)
    if meta is None:
        err_console.print("[red]No meta snapshot found in database.[/red]")
        raise typer.Exit(code=1)
    staleness = check_staleness(repo_root, meta)
    out_console.print(format_index_status(meta, staleness, mode=cfg.mode, db_uri=uri), markup=False)


@app.command()
def query(
    text: Annotated[str, typer.Argument(help="Search query text.")],
    repo: Annotated[Path | None, typer.Option("--repo", help="Repository root path.")] = None,
    path_prefix: Annotated[
        str | None, typer.Option("--path-prefix", help="Filter rel_path prefix.")
    ] = None,
    language: Annotated[str | None, typer.Option("--language", help="Filter language.")] = None,
    kind: Annotated[str | None, typer.Option("--kind", help="Filter chunk kind.")] = None,
    limit: Annotated[int, typer.Option("--limit", help="Maximum matches to return.")] = 8,
    fts_only: Annotated[
        bool, typer.Option("--fts-only", help="Disable query embedding and run FTS only.")
    ] = False,
    db_uri: Annotated[
        str | None, typer.Option("--db-uri", help="Explicit LanceDB URI/path.")
    ] = None,
    config_file: Annotated[
        Path | None, typer.Option("--config", help="Explicit TOML config file.")
    ] = None,
) -> None:
    """Run hybrid (or FTS-only) code search from the command line."""
    repo_root, cfg, repo_id = _resolve_context(repo, config_file=config_file)
    db, _uri = _open_active_db(repo_root, cfg, repo_id, db_uri=db_uri)

    embedder = None
    if not fts_only:
        try:
            embedder = create_embedder(cfg.embeddings)
        except EmbedderError as exc:
            err_console.print(f"[yellow]Embedder unavailable ({exc}); using FTS-only.[/yellow]")

    engine = QueryEngine(db, embedder=embedder)
    res = engine.search_code(
        text,
        path_prefix=path_prefix,
        language=language,
        kind=kind,
        limit=limit,
    )
    staleness = check_staleness(repo_root, engine.meta)
    out_console.print(format_search_results(res, staleness, query=text), markup=False)


@app.command()
def mcp(
    repo: Annotated[Path | None, typer.Option("--repo", help="Repository root path.")] = None,
    db_uri: Annotated[
        str | None, typer.Option("--db-uri", help="Explicit LanceDB URI/path.")
    ] = None,
    no_startup_sync: Annotated[
        bool,
        typer.Option("--no-startup-sync", help="Skip remote latest.json check on startup."),
    ] = False,
    no_ensure: Annotated[
        bool,
        typer.Option("--no-ensure", help="Skip local index refresh before the MCP server starts."),
    ] = False,
    config_file: Annotated[
        Path | None, typer.Option("--config", help="Explicit TOML config file.")
    ] = None,
) -> None:
    """Start the local stdio MCP server for AI coding agents."""
    repo_root, cfg, _repo_id = _resolve_context(repo, config_file=config_file)
    if not no_ensure:
        try:
            result = ensure_index(repo_root, cfg, db_uri=db_uri)
            err_console.print(f"repoloop ensure: {result.summary}", markup=False)
        except Exception as exc:
            err_console.print(
                f"repoloop ensure failed ({exc}); starting MCP with the existing index."
            )
    run_stdio_server(
        repo_root=repo_root,
        config=cfg,
        db_uri=db_uri,
        startup_sync=not no_startup_sync,
    )


@app.command()
def optimize(
    repo: Annotated[Path | None, typer.Option("--repo", help="Repository root path.")] = None,
    cleanup_older_than: Annotated[
        str,
        typer.Option(
            "--cleanup-older-than", help="Prune old Lance versions older than e.g. '7d' or '0d'."
        ),
    ] = "7d",
    delete_unverified: Annotated[
        bool,
        typer.Option(
            "--delete-unverified", help="Allow deleting unverified files (<7d) during prune."
        ),
    ] = False,
    db_uri: Annotated[
        str | None, typer.Option("--db-uri", help="Explicit LanceDB URI/path.")
    ] = None,
    config_file: Annotated[
        Path | None, typer.Option("--config", help="Explicit TOML config file.")
    ] = None,
) -> None:
    """Compact LanceDB fragments and prune old table versions."""
    repo_root, cfg, repo_id = _resolve_context(repo, config_file=config_file)
    db, uri = _open_active_db(repo_root, cfg, repo_id, db_uri=db_uri)
    delta = _parse_duration(cleanup_older_than)
    optimize_database(db, cleanup_older_than=delta, delete_unverified=delete_unverified)
    out_console.print(f"[green]Optimized[/green] {uri} (cleanup_older_than={cleanup_older_than}).")


@app.command()
def rollback(
    to: Annotated[
        str | None, typer.Option("--to", help="Target snapshot_id or commit SHA prefix.")
    ] = None,
    repo: Annotated[Path | None, typer.Option("--repo", help="Repository root path.")] = None,
    db_uri: Annotated[
        str | None, typer.Option("--db-uri", help="Explicit LanceDB URI/path.")
    ] = None,
    config_file: Annotated[
        Path | None, typer.Option("--config", help="Explicit TOML config file.")
    ] = None,
) -> None:
    """Roll back LanceDB tables and `meta` pointer to a previous verified snapshot."""
    repo_root, cfg, repo_id = _resolve_context(repo, config_file=config_file)
    db, uri = _open_active_db(repo_root, cfg, repo_id, db_uri=db_uri)
    new_meta = rollback_to_snapshot(db, snapshot_id=to, commit_sha=to)
    out_console.print(
        f"[green]Rolled back[/green] {uri} -> commit {new_meta.commit_sha[:12]} "
        f"(snapshot {new_meta.snapshot_id}, versions={new_meta.table_versions()})"
    )


@app.command()
def purge(
    paths: Annotated[
        list[str],
        typer.Argument(help="Repo-relative POSIX paths to purge from all tables & history."),
    ],
    repo: Annotated[Path | None, typer.Option("--repo", help="Repository root path.")] = None,
    db_uri: Annotated[
        str | None, typer.Option("--db-uri", help="Explicit LanceDB URI/path.")
    ] = None,
    config_file: Annotated[
        Path | None, typer.Option("--config", help="Explicit TOML config file.")
    ] = None,
) -> None:
    """Purge paths from all tables and immediately prune Lance time-travel history (secret-leak remediation)."""
    repo_root, cfg, repo_id = _resolve_context(repo, config_file=config_file)
    db, uri = _open_active_db(repo_root, cfg, repo_id, db_uri=db_uri)
    meta = purge_paths_from_history(db, paths)
    out_console.print(
        f"[green]Purged[/green] {len(paths)} path(s) from {uri} and pruned old versions. "
        f"New snapshot: {meta.snapshot_id if meta else 'none'}"
    )


@app.command()
def stats(
    repo: Annotated[Path | None, typer.Option("--repo", help="Repository root path.")] = None,
    session: Annotated[
        bool, typer.Option("--session", help="Show the latest local MCP session's token usage.")
    ] = False,
    db_uri: Annotated[
        str | None, typer.Option("--db-uri", help="Explicit LanceDB URI/path.")
    ] = None,
    config_file: Annotated[
        Path | None, typer.Option("--config", help="Explicit TOML config file.")
    ] = None,
) -> None:
    """Show database statistics or local MCP session usage."""
    repo_root, cfg, repo_id = _resolve_context(repo, config_file=config_file)
    if session:
        try:
            report = session_report(
                summary_path(cfg.cache.dir, repo_root), cfg.mcp.input_usd_per_million
            )
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise typer.BadParameter("Cannot read the local MCP session summary.") from exc
        out_console.print(report, markup=False)
        return
    db, uri = _open_active_db(repo_root, cfg, repo_id, db_uri=db_uri)
    table_stats = get_database_stats(db)
    tbl = Table(title=f"LanceDB Stats — {uri}")
    tbl.add_column("Table")
    tbl.add_column("Version", justify="right")
    tbl.add_column("Rows", justify="right")
    tbl.add_column("Fragments", justify="right")
    tbl.add_column("Small Frags", justify="right")
    tbl.add_column("Bytes", justify="right")
    tbl.add_column("Indices")
    for st in table_stats:
        tbl.add_row(
            st.name,
            str(st.version),
            str(st.row_count),
            str(st.num_fragments),
            str(st.num_small_fragments),
            f"{st.total_bytes:,}",
            ", ".join(st.indices) or "-",
        )
    out_console.print(tbl)


@app.command()
def doctor(
    repo: Annotated[Path | None, typer.Option("--repo", help="Repository root path.")] = None,
    verify_tables: Annotated[
        bool, typer.Option("--verify-tables", help="Verify all pinned table versions.")
    ] = True,
    test_remote: Annotated[
        bool, typer.Option("--test-remote", help="Test remote storage connectivity.")
    ] = False,
    db_uri: Annotated[
        str | None, typer.Option("--db-uri", help="Explicit LanceDB URI/path.")
    ] = None,
    config_file: Annotated[
        Path | None, typer.Option("--config", help="Explicit TOML config file.")
    ] = None,
) -> None:
    """Run health checks for LanceDB, storage connectivity, embedder compatibility, tables, and git."""
    repo_root, cfg, repo_id = _resolve_context(repo, config_file=config_file)
    failures: list[str] = []

    out_console.print(
        f"[bold]repoloop doctor[/bold] (repoloop {__version__}, lancedb {lancedb.__version__})"
    )
    out_console.print(f"  Repo root: {repo_root} (repo_id={repo_id}, mode={cfg.mode})")

    if test_remote and cfg.storage.uri:
        try:
            if cfg.mode == "direct":
                remote_db = connect_direct_remote(cfg)
                remote_meta = get_latest_meta(remote_db)
                out_console.print(
                    f"  [green]OK[/green] Mode A remote reachable: {cfg.storage.uri} "
                    f"(latest={remote_meta.commit_sha[:12] if remote_meta else 'empty'})"
                )
            else:
                store = create_snapshot_store(cfg)
                manifest = store.read_manifest(repo_id)
                out_console.print(
                    f"  [green]OK[/green] Mode B store reachable: {cfg.storage.uri} "
                    f"(latest={manifest.commit_sha[:12] if manifest else 'none'})"
                )
        except Exception as exc:
            failures.append(f"Remote connectivity failed: {exc}")
            out_console.print(f"  [red]FAIL[/red] Remote connectivity: {exc}")

    try:
        db, uri = _open_active_db(repo_root, cfg, repo_id, db_uri=db_uri)
        out_console.print(f"  [green]OK[/green] Opened LanceDB at {uri}")
    except Exception as exc:
        failures.append(f"Database open failed: {exc}")
        out_console.print(f"  [red]FAIL[/red] Database open: {exc}")
        raise typer.Exit(code=1) from None

    report = verify_database(db) if verify_tables else None
    meta = report.meta if report else get_latest_meta(db)
    if report is not None:
        if report.ok:
            summary = ", ".join(f"{s.name}={s.row_count}" for s in report.table_stats)
            out_console.print(f"  [green]OK[/green] Tables verified ({summary})")
        else:
            for err in report.errors:
                failures.append(err)
                out_console.print(f"  [red]FAIL[/red] {err}")

    if meta is not None:
        staleness = check_staleness(repo_root, meta)
        out_console.print(
            f"  [cyan]INFO[/cyan] Git alignment: state={staleness.state} "
            f"(indexed={meta.commit_sha[:10]}, head={staleness.local_head[:10]})"
        )
        # Check embedder model/dimension compatibility
        if cfg.embeddings.provider == "none":
            out_console.print("  [yellow]WARN[/yellow] Embedder set to 'none' (FTS-only mode).")
        else:
            if (
                cfg.embeddings.model != meta.embedding_model
                or cfg.embeddings.dims != meta.embedding_dims
            ):
                msg = (
                    f"Configured embedder ({cfg.embeddings.model}/{cfg.embeddings.dims}d) "
                    f"differs from indexed meta ({meta.embedding_model}/{meta.embedding_dims}d)."
                )
                failures.append(msg)
                out_console.print(f"  [red]FAIL[/red] {msg}")
            else:
                out_console.print(
                    f"  [green]OK[/green] Embedder matches meta ({meta.embedding_provider}:{meta.embedding_model}/{meta.embedding_dims}d)"
                )

    if failures:
        raise typer.Exit(code=1)


@cache_app.command("list")
def cache_list(
    repo: Annotated[Path | None, typer.Option("--repo", help="Repository root path.")] = None,
    config_file: Annotated[
        Path | None, typer.Option("--config", help="Explicit TOML config file.")
    ] = None,
) -> None:
    """List cached snapshots for the current repository."""
    _repo_root, cfg, repo_id = _resolve_context(repo, config_file=config_file)
    cache = SnapshotCache(cfg.cache.dir, max_snapshots=cfg.cache.max_snapshots)
    snaps = cache.list_snapshots(repo_id)
    if not snaps:
        out_console.print(f"No cached snapshots for '{repo_id}' under {cache.root}.")
        return
    for s in snaps:
        out_console.print(f"  {s.commit_sha[:12]}  {s.lance_dir}  (last_used={s.last_used_utc})")


@cache_app.command("clean")
def cache_clean(
    repo_id: Annotated[str | None, typer.Option("--repo", help="Repo ID to clean.")] = None,
    all_repos: Annotated[
        bool, typer.Option("--all", help="Remove all cached repositories.")
    ] = False,
    config_file: Annotated[
        Path | None, typer.Option("--config", help="Explicit TOML config file.")
    ] = None,
) -> None:
    """Clean local Mode B snapshot cache."""
    _repo_root, cfg, resolved_repo_id = _resolve_context(None, config_file=config_file)
    cache = SnapshotCache(cfg.cache.dir, max_snapshots=cfg.cache.max_snapshots)
    target_id = None if all_repos else (repo_id or resolved_repo_id)
    removed = cache.clean(repo_id=target_id, all_repos=all_repos)
    out_console.print(f"Cleaned {removed} cached repository director(ies) from {cache.root}.")
