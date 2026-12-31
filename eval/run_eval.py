"""Measure suite vs baseline retrieval on three real repositories."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from docindex.indexer import sync_repo
from docindex.store import DocStore
from docindex.toolbox import DocIndexToolbox
from repoloop.config import CacheConfig, EmbeddingsConfig, MCPConfig, RepoLoopConfig
from repoloop.embeddings.base import HashEmbedder
from repoloop.ensure import ensure_index
from repoloop.mcp_server.tools import RepoLoopToolbox
from repoloop.storage.builder import build_index
from repoloop_core.tokens import estimate_tokens

EVAL_ROOT = Path(__file__).resolve().parent
CACHE_DIR = EVAL_ROOT / ".cache"
RESULTS_DIR = EVAL_ROOT / "results"
REPOS_PATH = EVAL_ROOT / "repos.json"
TASKS_PATH = EVAL_ROOT / "tasks.json"


@dataclass
class PathScore:
    found_file: bool
    found_symbol: bool
    tokens: int
    elapsed_ms: float
    grep_fallback: bool = False
    correct_edit: bool | None = None
    output: str = ""


@dataclass
class TaskScore:
    task_id: str
    repo: str
    kind: str
    suite: PathScore
    baseline: PathScore


@dataclass
class StaleScore:
    repo: str
    missed_before_ensure: bool
    found_after_ensure: bool


@dataclass
class EvalReport:
    embedder: str
    tasks: list[TaskScore] = field(default_factory=list)
    stale: list[StaleScore] = field(default_factory=list)

    def summary(self) -> dict[str, Any]:
        suite_hits = sum(
            1 for task in self.tasks if task.suite.found_file and task.suite.found_symbol
        )
        base_hits = sum(
            1 for task in self.tasks if task.baseline.found_file and task.baseline.found_symbol
        )
        suite_tokens = sum(task.suite.tokens for task in self.tasks)
        base_tokens = sum(task.baseline.tokens for task in self.tasks)
        suite_ms = sum(task.suite.elapsed_ms for task in self.tasks)
        base_ms = sum(task.baseline.elapsed_ms for task in self.tasks)
        return {
            "tasks": len(self.tasks),
            "suite_hits": suite_hits,
            "baseline_hits": base_hits,
            "suite_tokens": suite_tokens,
            "baseline_tokens": base_tokens,
            "suite_elapsed_ms": round(suite_ms, 1),
            "baseline_elapsed_ms": round(base_ms, 1),
            "suite_grep_fallbacks": sum(1 for task in self.tasks if task.suite.grep_fallback),
            "stale_misses": sum(1 for item in self.stale if item.missed_before_ensure),
            "stale_recovered": sum(1 for item in self.stale if item.found_after_ensure),
            "embedder": self.embedder,
        }


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    )
    return proc.stdout.strip()


def ensure_clone(repo: dict[str, str]) -> Path:
    dest = CACHE_DIR / repo["id"]
    if not dest.exists():
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            ["git", "clone", repo["url"], str(dest)],
            check=True,
            capture_output=True,
            text=True,
        )
    git(dest, "fetch", "origin", repo["sha"])
    git(dest, "checkout", "--force", repo["sha"])
    git(dest, "clean", "-fdx")
    return dest


def copy_worktree(src: Path, dest: Path) -> Path:
    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(src, dest, ignore=shutil.ignore_patterns(".repoloop"))
    return dest


def make_config(cache_dir: Path, embedder_name: str) -> tuple[RepoLoopConfig, Any]:
    if embedder_name == "hash":
        embeddings = EmbeddingsConfig(provider="hash", model="hash-v1", dims=64)
        embedder: Any = HashEmbedder(dims=64)
    else:
        embeddings = EmbeddingsConfig(provider="fastembed")
        embedder = None
    cfg = RepoLoopConfig(
        embeddings=embeddings,
        cache=CacheConfig(dir=cache_dir),
        mcp=MCPConfig(default_max_tokens=800, hard_max_tokens=2000, telemetry=False),
    )
    return cfg, embedder


def index_repo(repo: Path, db_path: Path, cfg: RepoLoopConfig, embedder: Any) -> RepoLoopToolbox:
    build_index(repo, cfg, db_uri=db_path, embedder=embedder, full=True, optimize=False)
    return RepoLoopToolbox(repo, cfg, db_uri=db_path, embedder=embedder, startup_sync=False)


def contains_all(text: str, needles: list[str]) -> bool:
    lowered = text.lower()
    return all(needle.lower() in lowered for needle in needles)


def score_output(text: str, gold_files: list[str], gold_symbols: list[str]) -> tuple[bool, bool]:
    found_file = any(path in text for path in gold_files)
    found_symbol = any(symbol in text for symbol in gold_symbols)
    return found_file, found_symbol


def rg_search(repo: Path, terms: list[str]) -> list[Path]:
    hits: list[Path] = []
    seen: set[Path] = set()
    for term in terms:
        proc = subprocess.run(
            ["rg", "-l", "--hidden", "-g", "!.git", term, str(repo)],
            check=False,
            capture_output=True,
            text=True,
        )
        for line in proc.stdout.splitlines():
            path = Path(line)
            if path not in seen and path.is_file():
                seen.add(path)
                hits.append(path)
    return hits[:8]


def baseline_read(repo: Path, terms: list[str]) -> str:
    chunks: list[str] = []
    for path in rg_search(repo, terms):
        rel = path.relative_to(repo).as_posix()
        chunks.append(f"## {rel}\n{path.read_text(encoding='utf-8', errors='replace')}")
    return "\n\n".join(chunks)


def repo_python(repo: Path) -> str:
    candidate = repo / ".venv" / "bin" / "python"
    if candidate.exists():
        return str(candidate)
    return sys.executable


def run_command(repo: Path, command: list[str], pythonpath: str | None = None) -> str:
    env = os.environ.copy()
    env["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
    if pythonpath:
        env["PYTHONPATH"] = str(repo / pythonpath)
    resolved = list(command)
    if resolved and resolved[0] == "python":
        resolved[0] = repo_python(repo)
    proc = subprocess.run(
        resolved,
        cwd=repo,
        check=False,
        capture_output=True,
        text=True,
        env=env,
    )
    return (proc.stdout or "") + (proc.stderr or "")


def maybe_sync_docs(repo: Path, cache_dir: Path) -> DocIndexToolbox | None:
    store = DocStore(cache_dir / "docindex.sqlite")
    try:
        sync_repo(repo, store)
    except Exception:
        return DocIndexToolbox(store)
    return DocIndexToolbox(store)


def run_suite_task(
    task: dict[str, Any],
    repo: Path,
    tools: RepoLoopToolbox,
    docs: DocIndexToolbox | None,
) -> PathScore:
    started = time.perf_counter()
    parts = [
        tools.get_repo_map(max_tokens=400),
        tools.get_task_context(task["query"], max_tokens=800),
    ]
    symbol = task.get("symbol")
    if symbol:
        parts.append(tools.find_symbol(symbol, max_tokens=400))
        parts.append(tools.get_symbol_source(symbol, max_tokens=800))
        parts.append(tools.get_change_impact(symbol, max_tokens=800))
        parts.append(tools.get_dependencies(symbol, max_tokens=400))

    correct_edit: bool | None = None
    if task["kind"] == "failing_test":
        inject = task["inject"]
        target = repo / inject["path"]
        original = target.read_text(encoding="utf-8")
        if inject["old"] not in original:
            raise RuntimeError(f"inject text missing in {inject['path']}")
        target.write_text(original.replace(inject["old"], inject["new"], 1), encoding="utf-8")
        failure = run_command(repo, task["test_command"], task.get("pythonpath"))
        mapped = tools.map_locations(traceback_text=failure, max_tokens=800)
        seeded = tools.get_task_context("", traceback_text=failure, max_tokens=800)
        parts.extend([failure, mapped, seeded])
        correct_edit = any(path in mapped or path in seeded for path in task["gold_files"])
        target.write_text(original, encoding="utf-8")

    if task["kind"] == "api_lookup" and docs is not None:
        resolved = docs.resolve_library(task["library"], repo_path=str(repo))
        signature = docs.get_api_signature(task["library"], task["api_symbol"])
        parts.extend([resolved, signature])
        correct_edit = task["api_symbol"] in signature or task["library"] in resolved

    if task["kind"] == "change_with_callers":
        impact = parts[-2] if symbol else ""
        callers = task.get("gold_callers", [])
        correct_edit = any(caller in impact or caller in "".join(parts) for caller in callers)

    output = "\n\n".join(parts)
    found_file, found_symbol = score_output(output, task["gold_files"], task["gold_symbols"])
    return PathScore(
        found_file=found_file,
        found_symbol=found_symbol,
        tokens=estimate_tokens(output),
        elapsed_ms=(time.perf_counter() - started) * 1000.0,
        grep_fallback=not (found_file and found_symbol),
        correct_edit=correct_edit,
        output=output,
    )


def run_baseline_task(task: dict[str, Any], repo: Path) -> PathScore:
    started = time.perf_counter()
    output = baseline_read(repo, task["baseline_terms"])
    correct_edit: bool | None = None
    if task["kind"] == "failing_test":
        inject = task["inject"]
        target = repo / inject["path"]
        original = target.read_text(encoding="utf-8")
        target.write_text(original.replace(inject["old"], inject["new"], 1), encoding="utf-8")
        failure = run_command(repo, task["test_command"], task.get("pythonpath"))
        output = failure + "\n\n" + baseline_read(repo, task["baseline_terms"])
        correct_edit = any(path in output for path in task["gold_files"])
        target.write_text(original, encoding="utf-8")
    if task["kind"] == "api_lookup":
        correct_edit = contains_all(output, [task["library"], task["api_symbol"]])
    if task["kind"] == "change_with_callers":
        callers = task.get("gold_callers", [])
        correct_edit = any(caller in output for caller in callers)
    found_file, found_symbol = score_output(output, task["gold_files"], task["gold_symbols"])
    return PathScore(
        found_file=found_file,
        found_symbol=found_symbol,
        tokens=estimate_tokens(output),
        elapsed_ms=(time.perf_counter() - started) * 1000.0,
        correct_edit=correct_edit,
        output=output,
    )


def measure_stale(
    repo: Path,
    db_path: Path,
    cfg: RepoLoopConfig,
    embedder: Any,
    tools: RepoLoopToolbox,
) -> StaleScore:
    probe = "eval_stale_probe_zz9"
    probe_file = repo / "eval_stale_probe.py"
    probe_file.write_text(f"def {probe}() -> str:\n    return '{probe}'\n", encoding="utf-8")
    git(repo, "add", probe_file.name)
    git(repo, "commit", "-m", "eval stale probe")
    before = tools.search_code(probe, limit=3, detail="minimal")
    missed = probe not in before
    ensure_index(repo, cfg, db_uri=db_path, embedder=embedder)
    refreshed = RepoLoopToolbox(repo, cfg, db_uri=db_path, embedder=embedder, startup_sync=False)
    after = refreshed.search_code(probe, limit=3, detail="minimal")
    return StaleScore(
        repo=repo.name,
        missed_before_ensure=missed,
        found_after_ensure=probe in after,
    )


def prepare_markupsafe(repo: Path) -> None:
    pytest_bin = repo / ".venv" / "bin" / "pytest"
    if pytest_bin.exists():
        return
    subprocess.run(
        ["uv", "sync", "--group", "dev"],
        cwd=repo,
        check=False,
        capture_output=True,
        text=True,
    )


def render_markdown(report: EvalReport) -> str:
    summary = report.summary()
    lines = [
        "# Coding-task eval",
        "",
        f"- Embedder: `{summary['embedder']}`",
        f"- Suite hits: {summary['suite_hits']}/{summary['tasks']}",
        f"- Baseline hits: {summary['baseline_hits']}/{summary['tasks']}",
        f"- Suite tokens: {summary['suite_tokens']}",
        f"- Baseline tokens: {summary['baseline_tokens']}",
        f"- Suite time: {summary['suite_elapsed_ms']} ms",
        f"- Baseline time: {summary['baseline_elapsed_ms']} ms",
        f"- Suite grep fallbacks: {summary['suite_grep_fallbacks']}",
        f"- Stale misses before ensure: {summary['stale_misses']}",
        f"- Stale recovered after ensure: {summary['stale_recovered']}",
        "",
        "| Task | Kind | Suite hit | Baseline hit | Suite tokens | Baseline tokens | Suite edit |",
        "| :--- | :--- | :--- | :--- | ---: | ---: | :--- |",
    ]
    for task in report.tasks:
        suite_hit = "yes" if task.suite.found_file and task.suite.found_symbol else "no"
        base_hit = "yes" if task.baseline.found_file and task.baseline.found_symbol else "no"
        if task.suite.correct_edit is None:
            suite_edit = "n/a"
        else:
            suite_edit = "yes" if task.suite.correct_edit else "no"
        lines.append(
            f"| `{task.task_id}` | {task.kind} | {suite_hit} | {base_hit} | "
            f"{task.suite.tokens} | {task.baseline.tokens} | {suite_edit} |"
        )
    lines.append("")
    return "\n".join(lines)


def run_eval(embedder_name: str, work_root: Path | None = None) -> EvalReport:
    repos = {item["id"]: item for item in load_json(REPOS_PATH)}
    tasks = load_json(TASKS_PATH)
    report = EvalReport(embedder=embedder_name)
    root = work_root or (CACHE_DIR / "work")
    if root.exists():
        shutil.rmtree(root)
    root.mkdir(parents=True)

    indexed: dict[str, tuple[Path, Path, RepoLoopConfig, Any, RepoLoopToolbox]] = {}
    for repo_id, spec in repos.items():
        clone = ensure_clone(spec)
        work = copy_worktree(clone, root / repo_id)
        git(work, "config", "user.email", "eval@example.com")
        git(work, "config", "user.name", "Eval")
        if repo_id == "markupsafe":
            prepare_markupsafe(work)
        cache_dir = root / f"{repo_id}-cache"
        cfg, embedder = make_config(cache_dir, embedder_name)
        db_path = root / f"{repo_id}.lance"
        tools = index_repo(work, db_path, cfg, embedder)
        indexed[repo_id] = (work, db_path, cfg, embedder, tools)

    docs_cache = root / "docindex"
    docs_cache.mkdir()
    markupsafe_docs = maybe_sync_docs(indexed["markupsafe"][0], docs_cache)

    for task in tasks:
        work, _db, _cfg, _embedder, tools = indexed[task["repo"]]
        docs = markupsafe_docs if task["kind"] == "api_lookup" else None
        suite = run_suite_task(task, work, tools, docs)
        baseline = run_baseline_task(task, work)
        report.tasks.append(
            TaskScore(
                task_id=task["id"],
                repo=task["repo"],
                kind=task["kind"],
                suite=suite,
                baseline=baseline,
            )
        )

    for work, db_path, cfg, embedder, tools in indexed.values():
        report.stale.append(measure_stale(work, db_path, cfg, embedder, tools))
    return report


def write_report(report: EvalReport) -> None:
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    payload = {
        "summary": report.summary(),
        "tasks": [
            {
                "task_id": task.task_id,
                "repo": task.repo,
                "kind": task.kind,
                "suite": {k: v for k, v in asdict(task.suite).items() if k != "output"},
                "baseline": {k: v for k, v in asdict(task.baseline).items() if k != "output"},
            }
            for task in report.tasks
        ],
        "stale": [asdict(item) for item in report.stale],
    }
    (RESULTS_DIR / "latest.json").write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    (RESULTS_DIR / "latest.md").write_text(render_markdown(report), encoding="utf-8")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--embedder", choices=("fastembed", "hash"), default="fastembed")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    embedder_name = args.embedder
    if embedder_name == "fastembed":
        try:
            import fastembed  # noqa: F401
        except ImportError:
            embedder_name = "hash"
    report = run_eval(embedder_name)
    write_report(report)
    print(render_markdown(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
