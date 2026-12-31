from repoloop_core.tokens import estimate_tokens, truncate_to_tokens


def test_estimate_tokens_ascii_and_unicode() -> None:
    assert estimate_tokens("") == 0
    assert estimate_tokens("abc") == 1
    assert estimate_tokens("abcd") == 2
    assert estimate_tokens("😀") >= 1


def test_truncate_to_tokens_keeps_fitting_text() -> None:
    text = "hello world"
    assert truncate_to_tokens(text, 100) == text


def test_truncate_to_tokens_respects_budget() -> None:
    text = "abcdefghijklmnopqrstuvwxyz" * 20
    truncated = truncate_to_tokens(text, 8)
    assert truncated.endswith("…")
    assert estimate_tokens(truncated) <= 8
    assert truncated != text
