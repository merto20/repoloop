"""CI-safe checks for the coding-task eval harness."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

EVAL_ROOT = Path(__file__).resolve().parents[1] / "eval"


def test_eval_manifest_covers_three_repos_and_ten_tasks() -> None:
    repos = json.loads((EVAL_ROOT / "repos.json").read_text(encoding="utf-8"))
    tasks = json.loads((EVAL_ROOT / "tasks.json").read_text(encoding="utf-8"))
    languages = {repo["language"] for repo in repos}
    kinds = {task["kind"] for task in tasks}

    assert len(repos) == 3
    assert languages >= {"python", "typescript", "go"}
    assert len(tasks) == 10
    assert kinds >= {
        "find_symbol",
        "call_path",
        "failing_test",
        "change_with_callers",
        "api_lookup",
    }
    assert {task["repo"] for task in tasks} == {repo["id"] for repo in repos}


def test_eval_score_helpers_detect_gold_hits() -> None:
    spec = importlib.util.spec_from_file_location("run_eval", EVAL_ROOT / "run_eval.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)

    found_file, found_symbol = module.score_output(
        "src/markupsafe/__init__.py escape",
        ["src/markupsafe/__init__.py"],
        ["escape"],
    )
    assert found_file
    assert found_symbol


def test_companion_defaults_follow_eval_scores() -> None:
    report = json.loads((EVAL_ROOT / "results" / "companions.json").read_text(encoding="utf-8"))
    decisions = report["decisions"]
    assert decisions["docindex"]["default"] is True
    assert decisions["repomem"]["default"] is True
    assert decisions["shellslim"]["default"] is True
    assert decisions["sessionattach"]["default"] is False
    assert decisions["localcache"]["default"] is False
