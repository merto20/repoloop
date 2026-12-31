from pathlib import Path

from repoloop.memory import matching_memory_lines


def test_matching_memory_lines_filters_active_gotchas(tmp_path: Path) -> None:
    memory = tmp_path / "events.jsonl"
    memory.write_text(
        '{"id":"mem_0001","kind":"gotcha","status":"active","title":"A","text":"one",'
        '"paths":["src/a.py"],"symbols":["foo"],"supersedes":null}\n'
        '{"id":"mem_0002","kind":"decision","status":"active","title":"B","text":"two",'
        '"paths":["src/a.py"],"symbols":[],"supersedes":null}\n'
        '{"id":"mem_0003","kind":"failed_attempt","status":"active","title":"C","text":"three",'
        '"paths":["src/b.py"],"symbols":[],"supersedes":null}\n'
        '{"id":"mem_0004","kind":"fix","status":"obsolete","title":"Resolved mem_0001",'
        '"text":"done","paths":["src/a.py"],"symbols":[],"supersedes":"mem_0001"}\n',
        encoding="utf-8",
    )
    lines = matching_memory_lines(tmp_path, "events.jsonl", paths=["src/a.py"], symbols=["foo"])
    assert len(lines) == 1
    assert "mem_0002" in lines[0]
    lines = matching_memory_lines(tmp_path, "events.jsonl", paths=["src/b.py"])
    assert len(lines) == 1
    assert "mem_0003" in lines[0]
