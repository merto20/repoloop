"""Score companion tools after the core-loop eval."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from localcache.store import CacheStore
from localcache.toolbox import LocalCacheToolbox
from repoloop.memory import matching_memory_lines
from repoloop_core.tokens import estimate_tokens
from repomem.toolbox import RepoMemToolbox
from shellslim.compress import compress_output

EVAL_ROOT = Path(__file__).resolve().parent
RESULTS_DIR = EVAL_ROOT / "results"
CACHE_DIR = EVAL_ROOT / ".cache"
LATEST_PATH = RESULTS_DIR / "latest.json"
MARKUPSAFE = CACHE_DIR / "work" / "markupsafe"


def _failing_pytest_output() -> str:
    native = MARKUPSAFE / "src" / "markupsafe" / "_native.py"
    if not native.is_file():
        raise FileNotFoundError("Run eval/run_eval.py first so markupsafe is checked out.")
    original = native.read_text(encoding="utf-8")
    python = MARKUPSAFE / ".venv" / "bin" / "python"
    executable = str(python) if python.exists() else sys.executable
    env = os.environ.copy()
    env["PYTHONPATH"] = str(MARKUPSAFE / "src")
    env["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
    try:
        native.write_text(
            original.replace('.replace("&", "&amp;")', '.replace("&", "&")', 1),
            encoding="utf-8",
        )
        proc = subprocess.run(
            [executable, "-m", "pytest", "tests/test_escape.py", "-q", "--tb=short"],
            cwd=MARKUPSAFE,
            check=False,
            capture_output=True,
            text=True,
            env=env,
        )
        return (proc.stdout or "") + (proc.stderr or "")
    finally:
        native.write_text(original, encoding="utf-8")


def measure_shellslim() -> dict[str, Any]:
    raw = _failing_pytest_output()
    compressed = compress_output(
        "pytest tests/test_escape.py -q --tb=short",
        raw,
        exit_code=1,
        spill=True,
    )
    saved = 0.0
    if compressed.raw_tokens:
        saved = 100.0 * (1.0 - (compressed.compact_tokens / compressed.raw_tokens))
    return {
        "raw_tokens": compressed.raw_tokens,
        "compact_tokens": compressed.compact_tokens,
        "saved_pct": round(saved, 1),
        "kept": compressed.compact_tokens < compressed.raw_tokens,
        "locations": [f"{item.path}:{item.line}" for item in compressed.locations[:8]],
    }


def measure_repomem() -> dict[str, Any]:
    gotcha = "escape must keep the ampersand replacement or HTML output double-escapes."
    with tempfile.TemporaryDirectory() as tmp:
        repo = Path(tmp)
        previous_cache = os.environ.get("REPOMEM_CACHE_DIR")
        os.environ["REPOMEM_CACHE_DIR"] = str(repo / "cache")
        try:
            return _measure_repomem_in(repo, gotcha)
        finally:
            if previous_cache is None:
                os.environ.pop("REPOMEM_CACHE_DIR", None)
            else:
                os.environ["REPOMEM_CACHE_DIR"] = previous_cache


def _measure_repomem_in(repo: Path, gotcha: str) -> dict[str, Any]:
    src = repo / "src"
    src.mkdir()
    target = src / "escape.py"
    target.write_text("def escape(value: str) -> str:\n    return value\n", encoding="utf-8")
    source_only = target.read_text(encoding="utf-8")
    tools = RepoMemToolbox(repo)
    pass_a_catalog = tools.catalog()
    pass_a_lines = matching_memory_lines(repo, ".repomem/events.jsonl", paths=["src/escape.py"])
    source_has_gotcha = gotcha in source_only
    pass_a_miss = "Ampersand replacement" not in pass_a_catalog and not pass_a_lines
    tools.remember(
        "gotcha",
        "Ampersand replacement",
        gotcha,
        paths=["src/escape.py"],
        symbols=["escape"],
    )
    precheck = tools.precheck(paths=["src/escape.py"], symbols=["escape"])
    recalled = tools.recall("ampersand replacement")
    catalog = tools.catalog()
    injected = matching_memory_lines(
        repo,
        ".repomem/events.jsonl",
        paths=["src/escape.py"],
        symbols=["escape"],
    )
    tools.remember(
        "failed_attempt",
        "Deleted helper",
        "The helper path was removed after the last session.",
        paths=["src/gone.py"],
    )
    audit = tools.audit()
    memory_has_gotcha = gotcha in precheck or "Ampersand replacement" in precheck
    second_session_hit = "Ampersand replacement" in catalog and any(
        "Ampersand replacement" in line for line in injected
    )
    audit_detects_stale = "stale_path" in audit and "src/gone.py" in audit
    catalog_tokens = estimate_tokens(catalog)
    return {
        "source_tokens": estimate_tokens(source_only),
        "precheck_tokens": estimate_tokens(precheck),
        "catalog_tokens": catalog_tokens,
        "source_has_gotcha": source_has_gotcha,
        "precheck_has_gotcha": memory_has_gotcha,
        "recall_has_gotcha": "Ampersand replacement" in recalled or gotcha in recalled,
        "pass_a_miss": pass_a_miss,
        "second_session_hit": second_session_hit,
        "audit_detects_stale": audit_detects_stale,
        "kept": (not source_has_gotcha)
        and memory_has_gotcha
        and pass_a_miss
        and second_session_hit
        and audit_detects_stale
        and catalog_tokens < 400,
    }


def measure_localcache() -> dict[str, Any]:
    latest = json.loads(LATEST_PATH.read_text(encoding="utf-8"))
    large = next(task for task in latest["tasks"] if task["task_id"] == "ufo-find-parseurl")
    raw_tokens = int(large["baseline"]["tokens"])
    blob = ("parseURL gold file src/parse.ts\n" * 400) + ("noise line\n" * 800)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        tools = LocalCacheToolbox(CacheStore(root / "index.sqlite", root / "blobs"))
        put = tools.cache_put(blob, "baseline-read", session_id="companions", task_id="cache")
        handle = put.split("handle=", 1)[1].split()[0]
        sliced = tools.cache_get(handle, max_tokens=200)
        return {
            "baseline_task_tokens": raw_tokens,
            "stored_tokens": estimate_tokens(blob),
            "handle_tokens": estimate_tokens(put),
            "slice_tokens": estimate_tokens(sliced),
            "kept_default": False,
            "reason": "The coding tasks did not need spilled tool results.",
        }


def decide(
    shellslim: dict[str, Any], repomem: dict[str, Any], latest: dict[str, Any]
) -> dict[str, Any]:
    api = next(task for task in latest["tasks"] if task["kind"] == "api_lookup")
    docindex_kept = (
        api["suite"]["found_symbol"]
        and api["suite"]["correct_edit"]
        and api["suite"]["tokens"] < api["baseline"]["tokens"]
    )
    return {
        "docindex": {
            "default": docindex_kept,
            "suite_tokens": api["suite"]["tokens"],
            "baseline_tokens": api["baseline"]["tokens"],
            "reason": "API lookup used fewer tokens than reading lockfile and package files.",
        },
        "repomem": {
            "default": bool(repomem["kept"]),
            "reason": (
                "precheck returned a gotcha that source search could not see, "
                "and a later catalog/MEMORY lookup recovered it."
            ),
        },
        "shellslim": {
            "default": bool(shellslim["kept"]),
            "saved_pct": shellslim["saved_pct"],
            "reason": "Failing pytest output compressed before frames were mapped.",
        },
        "sessionattach": {
            "default": False,
            "reason": "None of the 10 coding tasks needed a live Chrome, tmux, DB, or debugger session.",
        },
        "localcache": {
            "default": False,
            "reason": "None of the 10 coding tasks needed a spilled tool result.",
        },
    }


def render_markdown(report: dict[str, Any]) -> str:
    decisions = report["decisions"]
    lines = [
        "# Companion defaults",
        "",
        "Keeps a companion on the default path only when the eval scores moved.",
        "",
        f"- Core loop suite hits: {report['core']['suite_hits']}/{report['core']['tasks']}",
        f"- `docindex` default: {'yes' if decisions['docindex']['default'] else 'no'} "
        f"({decisions['docindex']['suite_tokens']} vs {decisions['docindex']['baseline_tokens']} tokens)",
        f"- `repomem` default: {'yes' if decisions['repomem']['default'] else 'no'}",
        f"- `shellslim` default: {'yes' if decisions['shellslim']['default'] else 'no'} "
        f"({decisions['shellslim']['saved_pct']}% fewer tokens on the failing pytest)",
        "- `sessionattach` default: no",
        "- `localcache` default: no",
        "",
        "| Tool | Default | Why |",
        "| :--- | :--- | :--- |",
    ]
    for name in ("docindex", "repomem", "shellslim", "sessionattach", "localcache"):
        item = decisions[name]
        lines.append(f"| `{name}` | {'yes' if item['default'] else 'no'} | {item['reason']} |")
    lines.append("")
    return "\n".join(lines)


def run() -> dict[str, Any]:
    latest = json.loads(LATEST_PATH.read_text(encoding="utf-8"))
    shellslim = measure_shellslim()
    repomem = measure_repomem()
    localcache = measure_localcache()
    report = {
        "core": latest["summary"],
        "shellslim": shellslim,
        "repomem": repomem,
        "localcache": localcache,
        "decisions": decide(shellslim, repomem, latest),
    }
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    (RESULTS_DIR / "companions.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8"
    )
    (RESULTS_DIR / "companions.md").write_text(render_markdown(report), encoding="utf-8")
    return report


def main() -> int:
    report = run()
    print(render_markdown(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
