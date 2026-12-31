from pathlib import Path

from repoloop_core.stats import format_session_stats
from repoloop_core.telemetry import SessionTelemetry


def test_session_telemetry_round_trip(tmp_path: Path) -> None:
    store = SessionTelemetry(tmp_path / "telemetry.sqlite", "sess-1")
    store.record(tool="repoloop", operation="search_code", output_tokens=40)
    store.record(
        tool="repoloop",
        operation="get_symbol_source",
        output_tokens=120,
        truncated=True,
    )
    store.record(tool="core", operation="truncate", input_tokens=10, output_tokens=8)

    totals = store.totals()
    assert totals.calls == 3
    assert totals.output_tokens == 168
    assert totals.truncated == 1
    assert [item.tool for item in totals.tools] == ["core", "repoloop"]

    report = format_session_stats(totals)
    assert "Calls: 3" in report
    assert "repoloop: 2 calls" in report
    assert "core: 1 calls" in report
