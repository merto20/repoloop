from shellslim.classifier import classify, should_wrap, split_command, unwrap_command


def test_unwrap_uv_run_pytest() -> None:
    assert unwrap_command(split_command("uv run pytest -q")) == ["pytest", "-q"]
    assert classify("uv run pytest -q") == "pytest"
    assert classify("uv run --package repoloop pytest -v") == "pytest"
    assert classify("python -m pytest -q") == "pytest"


def test_classify_common_commands() -> None:
    assert classify("pytest -q") == "pytest"
    assert classify("python -m pytest tests") == "pytest"
    assert classify("ruff check packages") == "linter"
    assert classify("pyright packages") == "linter"
    assert classify("git status") == "git"
    assert classify("uv sync --all-packages") == "pkgmgr"
    assert classify("echo hello") == "generic"


def test_should_wrap_skips_shellslim_and_generic() -> None:
    assert should_wrap("pytest -q")
    assert should_wrap("git diff")
    assert not should_wrap("echo hello")
    assert not should_wrap("shellslim -- pytest -q")
    assert not should_wrap(".venv/bin/shellslim -- pytest")
    assert not should_wrap("ruff check packages && pytest -q")
