from pathlib import Path

import pytest

from repoloop.config import MCPConfig, load_config
from repoloop.mcp_server.budget import ResponseBudget, estimate_tokens


def test_budget_configuration(tmp_path: Path) -> None:
    (tmp_path / ".repoloop.toml").write_text(
        '[mcp]\ndefault_max_tokens = 90\nhard_max_tokens = 180\ndefault_detail = "signature"\n'
    )
    config = load_config(
        tmp_path,
        user_config_file=tmp_path / "missing",
        env={"REPOLOOP_MCP_HARD_MAX_TOKENS": "120"},
    ).mcp
    assert config.default_detail == "signature"
    assert ResponseBudget.resolve(config, None).limit == 90
    assert ResponseBudget.resolve(config, 200).limit == 120
    assert ResponseBudget.resolve(config, 20).limit == 20
    with pytest.raises(ValueError, match="positive"):
        ResponseBudget.resolve(config, 0)
    with pytest.raises(ValueError):
        MCPConfig(hard_max_tokens=-1)


def test_budget_counts_separators_and_whole_records() -> None:
    blocks = ["first()", "second(long_signature)", "third()"]
    budget = ResponseBudget(30, len)
    output = budget.render("header", blocks, compact="h", separator="\n\n")
    assert output == "header\n\nfirst()\n\n... [omitted]"
    assert len(output) == budget.limit


def test_first_snippet_shortens_at_line_boundary() -> None:
    block = "### a.py:1-2\n```python\none()\n" + "x" * 200 + "\n```"
    output = ResponseBudget(60, len).render("header", [block], compact="h")
    assert output.endswith("```python\none()\n... [truncated]\n```")
    assert len(output) <= 60


def test_compact_warning_and_tiny_budgets() -> None:
    compact = "[index: stale] [DIRTY]\nWarning: check working copy."
    for limit in range(1, 101):
        output = ResponseBudget(limit).render("x" * 500, ["😀" * 100], compact=compact)
        assert estimate_tokens(output) <= limit
        if limit >= 30:
            assert compact in output and "omitted" in output


def test_named_tokenizer(monkeypatch: pytest.MonkeyPatch) -> None:
    tiktoken = pytest.importorskip("tiktoken")
    from repoloop.mcp_server.budget import _counter

    class Encoding:
        def encode_ordinary(self, text: str) -> list[str]:
            return text.split()

    monkeypatch.setattr(tiktoken, "get_encoding", lambda name: Encoding())
    _counter.cache_clear()
    try:
        budget = ResponseBudget.resolve(MCPConfig(tokenizer="o200k_base"), 10)
        assert budget.count("one two three") == 3
    finally:
        _counter.cache_clear()
