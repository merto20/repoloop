from pathlib import Path

from repoloop.mcp_server.locations import (
    enclosing_symbol,
    extract_frames,
    parse_location,
    relativize_path,
)
from repoloop.storage.query import SymbolHit


def _symbol(name: str, start: int, end: int) -> SymbolHit:
    return SymbolHit(
        symbol_id=name,
        rel_path="src/auth/service.py",
        language="python",
        name=name,
        qualified_name=name,
        kind="function",
        signature=f"def {name}()",
        docstring=None,
        parent_symbol=None,
        start_line=start,
        end_line=end,
    )


def test_parse_location_variants() -> None:
    frame = parse_location("src/auth/service.py:10:4")
    assert frame is not None
    assert frame.path == "src/auth/service.py"
    assert frame.line == 10
    assert frame.column == 4
    assert parse_location("src/auth/service.py") is not None


def test_extract_frames_from_shellslim_fail_line() -> None:
    frames = extract_frames(traceback_text="FAIL tests/test_auth.py:4 test_authenticate")
    assert [(frame.path, frame.line) for frame in frames] == [("tests/test_auth.py", 4)]


def test_extract_frames_from_pytest_ruff_and_traceback() -> None:
    text = """
FAIL src/auth/service.py:10 test_authenticate
src/auth/service.py:10: in authenticate
  File "src/auth/tokens.py", line 5, in verify_token
 --> packages/repoloop/src/repoloop/cli.py:12:3
  /tmp/app.py:2:12 - error: bad return
"""
    frames = extract_frames(traceback_text=text)
    paths = {(frame.path, frame.line) for frame in frames}
    assert ("src/auth/service.py", 10) in paths
    assert ("src/auth/tokens.py", 5) in paths
    assert ("packages/repoloop/src/repoloop/cli.py", 12) in paths
    assert ("/tmp/app.py", 2) in paths
    assert ("src", None) not in paths
    assert ("tests", None) not in paths


def test_relativize_and_enclosing_symbol(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    target = repo / "src" / "auth" / "service.py"
    target.parent.mkdir(parents=True)
    target.write_text("x = 1\n", encoding="utf-8")
    assert relativize_path(str(target), repo) == "src/auth/service.py"
    assert relativize_path("/etc/passwd", repo) is None

    symbols = [_symbol("AuthService", 6, 15), _symbol("authenticate", 9, 11)]
    chosen = enclosing_symbol(symbols, 10)
    assert chosen is not None
    assert chosen.name == "authenticate"
