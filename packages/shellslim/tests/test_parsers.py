from pathlib import Path

from repoloop_core.tokens import estimate_tokens
from shellslim.compress import compress_output
from shellslim.parsers.git import parse_git
from shellslim.parsers.linters import parse_linter
from shellslim.parsers.pkgmgr import parse_pkgmgr
from shellslim.parsers.pytest_parser import parse_pytest

FIXTURES = Path(__file__).parent / "fixtures"


def _read(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def test_pytest_pass_is_summary_only() -> None:
    parsed = parse_pytest(_read("pytest-pass.txt"), exit_code=0)
    assert parsed.passed
    assert "passed" in parsed.summary
    assert parsed.body_lines == ["3 warning lines omitted"]


def test_pytest_fail_keeps_file_line_and_assertions() -> None:
    parsed = parse_pytest(_read("pytest-fail.txt"), exit_code=1)
    text = "\n".join(parsed.body_lines)
    assert "test_fail.py:2" in text
    assert "AssertionError: expected 3 context lines, got 0" in text
    assert "FileNotFoundError: latest.json" in text
    assert any(loc.line == 2 for loc in parsed.locations)


def test_ruff_and_pyright_keep_locations() -> None:
    ruff = parse_linter(_read("ruff-fail.txt"), exit_code=1, tool="ruff")
    pyright = parse_linter(_read("pyright-fail.txt"), exit_code=1, tool="pyright")
    ruff_text = "\n".join(ruff.body_lines)
    pyright_text = "\n".join(pyright.body_lines)
    assert "shellslim-ruff-bad.py:1:8" in ruff_text
    assert "F401" in ruff_text
    assert "shellslim-pyright-bad.py:2:12" in pyright_text
    assert 'Type "int" is not assignable to return type "str"' in pyright_text
    assert "reportReturnType" in pyright_text


def test_git_and_uv_summaries() -> None:
    status = parse_git(_read("git-status.txt"), exit_code=0, command="git status")
    diff = parse_git(_read("git-diff.txt"), exit_code=0, command="git diff")
    log = parse_git(_read("git-log.txt"), exit_code=0, command="git log --oneline")
    uv = parse_pkgmgr(_read("uv-sync.txt"), exit_code=0)
    assert "branch main" in "\n".join(status.body_lines)
    assert "files" in diff.summary
    assert log.body_lines
    assert "resolved" in "\n".join(uv.body_lines)


def test_git_status_short_keeps_staged_and_untracked_paths() -> None:
    status = parse_git(
        _read("git-status-short.txt"),
        exit_code=0,
        command="git status --short --branch",
    )
    text = "\n".join(status.body_lines)
    assert "branch main" in text
    assert "staged 2 | unstaged 1 | untracked 1" in text
    assert "AGENTS.md" in text
    assert "packages/core/src/repoloop_core/suite.py" in text
    assert "README.md" in text
    assert "tests/test_suite_stack.py" in text
    assert "4 paths" in status.summary


def test_pytest_quiet_summary() -> None:
    parsed = parse_pytest("............. [100%]\n13 passed in 0.08s\n", exit_code=0)
    assert parsed.summary == "13 passed in 0.08s"


def test_pytest_pass_saves_tokens(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("SHELLSLIM_CACHE_DIR", str(tmp_path))
    raw = _read("pytest-pass.txt")
    result = compress_output("pytest -v", raw, exit_code=0, spill=True)
    assert result.compact_tokens < result.raw_tokens
    saved = 1 - (result.compact_tokens / result.raw_tokens)
    assert saved >= 0.60
    assert "PASSED" not in result.text
    assert result.spill_path
    assert Path(result.spill_path).is_file()
    assert estimate_tokens(result.text) == result.compact_tokens
