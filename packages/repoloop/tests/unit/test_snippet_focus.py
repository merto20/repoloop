from repoloop.git_utils import DirtyStatus
from repoloop.mcp_server.formatting import MAX_SNIPPET_LINES, format_search_results
from repoloop.mcp_server.snippets import focus_snippet, query_terms
from repoloop.storage.query import SearchHit, SearchResult
from repoloop.storage.staleness import StalenessReport

LONG = [
    "def process_payment(order):",
    "    gateway = order.gateway",
    *[f"    step_{i} = {i}" for i in range(40)],
    "    try:",
    "        result = gateway.charge(order)",
    "    except TimeoutError:",
    "        raise PaymentFailed()",
    "    return result",
]


def test_query_terms_split_identifiers() -> None:
    terms = query_terms("processPayment timeout_error")
    assert {"processpayment", "process", "payment", "timeout", "error"} <= terms
    assert "the" not in query_terms("the payment")


def test_focus_keeps_signature_handler_and_match() -> None:
    focused = focus_snippet(LONG, "TimeoutError charge", "python", max_lines=25, max_chars=1200)
    assert focused is not None
    text, kept = focused
    assert text.splitlines()[0] == "def process_payment(order):"
    assert "gateway = order.gateway" in text
    assert "    try:" in text
    assert "except TimeoutError:" in text
    assert "raise PaymentFailed()" in text
    assert "..." in text.splitlines()
    assert len(text.splitlines()) <= MAX_SNIPPET_LINES
    assert "step_0 = 0" not in text
    assert kept[0] == 0


def test_no_query_match_falls_back() -> None:
    assert focus_snippet(LONG, "unrelated", "python", max_lines=25, max_chars=1200) is None


def test_search_output_uses_focused_excerpt() -> None:
    body = "\n".join(LONG)
    hit = SearchHit(
        "c1", "pay.py", "python", "process_payment", "function", 1, len(LONG), body, 0.5
    )
    status = StalenessReport(
        "synced", "abc", "abc", "main", 0, 0, DirtyStatus(frozenset(), frozenset(), frozenset())
    )
    focused = format_search_results(SearchResult([hit], "hybrid"), status, query="TimeoutError")
    assert "except TimeoutError:" in focused
    assert "def process_payment(order):" in focused
    assert "step_0 = 0" not in focused

    plain = format_search_results(SearchResult([hit], "hybrid"), status)
    assert "step_0 = 0" in plain
    assert "TimeoutError" not in plain
    assert "... [truncated]" in plain


def test_nested_function_keeps_innermost_header() -> None:
    nested = [
        "def outer():",
        *[f"    pad_{i} = {i}" for i in range(25)],
        "    def inner(order):",
        *[f"        step_{i} = {i}" for i in range(15)],
        "        return charge_order(order)",
    ]
    focused = focus_snippet(nested, "charge_order", "python", max_lines=25, max_chars=1200)
    assert focused is not None
    text, _ = focused
    assert "def inner(order):" in text
