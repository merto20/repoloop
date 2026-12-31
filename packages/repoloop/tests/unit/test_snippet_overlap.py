from dataclasses import replace

from repoloop.git_utils import DirtyStatus
from repoloop.mcp_server.budget import ResponseBudget, estimate_tokens
from repoloop.mcp_server.formatting import format_search_results
from repoloop.storage.query import SearchHit, SearchResult
from repoloop.storage.staleness import StalenessReport


def _hit(start: int, end: int, path: str = "a.py", name: str = "run") -> SearchHit:
    header = f"# File: {path} | Symbol: {name} (function) | Lines: {start}-{end}"
    body = "\n".join(f"line_{i}()" for i in range(start, end + 1))
    return SearchHit(
        f"{path}:{start}:{end}:{name}",
        path,
        "python",
        name,
        "function",
        start,
        end,
        f"{header}\n{body}",
        0.9,
    )


def _render(*hits: SearchHit, limit: int = 2000) -> str:
    dirty = DirtyStatus(frozenset({"a.py"}), frozenset(), frozenset())
    status = StalenessReport("dirty", "abc", "abc", "main", 0, 0, dirty)
    return format_search_results(
        SearchResult(list(hits), "hybrid"), status, budget=ResponseBudget(limit)
    )


def test_reverse_overlap_merges_and_preserves_best_score() -> None:
    first = _hit(4, 8)
    output = _render(first, replace(_hit(1, 5), score=0.2), first, _hit(2, 3))
    assert "a.py:1-8" in output and "Snippets: 1" in output
    assert "[score=0.9000] [DIRTY]" in output
    assert "# File:" not in output
    assert output.count("line_4()") == 1
    assert output.index("line_1()") < output.index("line_8()")


def test_nested_hit_splits_lower_ranked_range_and_keeps_other_files() -> None:
    output = _render(_hit(3, 4, name="inner"), _hit(1, 6), _hit(1, 6, path="b.py"))
    assert output.index("a.py:3-4") < output.index("a.py:1-2") < output.index("a.py:5-6")
    assert "b.py:1-6" in output
    assert output.count("line_3()") == 2


def test_truncation_does_not_hide_unseen_lines() -> None:
    output = _render(_hit(1, 35), _hit(20, 40))
    assert "a.py:26-40" in output
    assert output.count("line_25()") == output.count("line_26()") == 1
    long = replace(_hit(1, 3), text="x" * 1199 + "\nline_2()\nline_3()")
    assert "line_2()" in _render(long, _hit(2, 4))


def test_budget_and_compact_modes() -> None:
    hits = [_hit(1, 15), _hit(10, 20)]
    output = _render(*hits, limit=100)
    assert estimate_tokens(output) <= 100
    assert output.count("```") % 2 == 0
    clean = DirtyStatus(frozenset(), frozenset(), frozenset())
    status = StalenessReport("synced", "abc", "abc", "main", 0, 0, clean)
    for detail in ("minimal", "signature"):
        compact = format_search_results(SearchResult(hits, "hybrid"), status, detail=detail)
        assert "a.py:1-15" in compact and "a.py:10-20" in compact
