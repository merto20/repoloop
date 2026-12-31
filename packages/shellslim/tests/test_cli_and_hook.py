import json
from pathlib import Path

from shellslim.cli import main
from shellslim.hook import rewrite_command
from shellslim.spill import read_spill


def test_cli_run_and_log(monkeypatch, tmp_path: Path, capsys) -> None:
    monkeypatch.setenv("SHELLSLIM_CACHE_DIR", str(tmp_path))
    code = main(["--", "python3", "-c", "print('hello-shellslim')"])
    captured = capsys.readouterr()
    assert code == 0
    assert "shellslim:" in captured.out
    assert "hello-shellslim" in captured.out or "full log:" in captured.out


def test_cli_propagates_exit_code(monkeypatch, tmp_path: Path, capsys) -> None:
    monkeypatch.setenv("SHELLSLIM_CACHE_DIR", str(tmp_path))
    code = main(["--", "python3", "-c", "raise SystemExit(7)"])
    captured = capsys.readouterr()
    assert code == 7
    assert "exit=7" in captured.out


def test_cli_log_round_trip(monkeypatch, tmp_path: Path, capsys) -> None:
    monkeypatch.setenv("SHELLSLIM_CACHE_DIR", str(tmp_path))
    main(["--", "python3", "-c", "print('keep-me')"])
    out = capsys.readouterr().out
    assert "full log:" in out
    log_path = out.split("full log:", 1)[1].split("(", 1)[0].strip()
    text = read_spill(log_path)
    assert "keep-me" in text


def test_hook_rewrites_pytest(tmp_path: Path) -> None:
    rewritten = rewrite_command("uv run pytest -q", tmp_path)
    assert rewritten is not None
    assert "shellslim" in rewritten
    assert "pytest -q" in rewritten
    assert rewrite_command("echo hi", tmp_path) is None
    assert rewrite_command(rewritten, tmp_path) is None


def test_hook_script_payload(monkeypatch, tmp_path: Path, capsys) -> None:
    monkeypatch.chdir(tmp_path)
    from shellslim.hook import main as hook_main

    payload = {
        "tool_name": "Shell",
        "tool_input": {"command": "pytest -q"},
        "cwd": str(tmp_path),
    }
    monkeypatch.setattr(
        "sys.stdin", type("S", (), {"read": staticmethod(lambda: json.dumps(payload))})
    )
    assert hook_main() == 0
    response = json.loads(capsys.readouterr().out)
    assert response["permission"] == "allow"
    assert "shellslim" in response["updated_input"]["command"]


def test_hook_copilot_payload(monkeypatch, tmp_path: Path, capsys) -> None:
    monkeypatch.chdir(tmp_path)
    from shellslim.hook import main as hook_main

    payload = {
        "toolName": "bash",
        "toolArgs": {"command": "pytest -q"},
        "cwd": str(tmp_path),
    }
    monkeypatch.setattr(
        "sys.stdin", type("S", (), {"read": staticmethod(lambda: json.dumps(payload))})
    )
    assert hook_main() == 0
    response = json.loads(capsys.readouterr().out)
    assert response["permissionDecision"] == "allow"
    assert "shellslim" in response["modifiedArgs"]["command"]


def test_hook_claude_payload(monkeypatch, tmp_path: Path, capsys) -> None:
    monkeypatch.chdir(tmp_path)
    from shellslim.hook import main as hook_main

    payload = {
        "session_id": "abc123",
        "transcript_path": str(tmp_path / "session.jsonl"),
        "cwd": str(tmp_path),
        "permission_mode": "default",
        "hook_event_name": "PreToolUse",
        "tool_name": "Bash",
        "tool_input": {"command": "pytest -q"},
    }
    monkeypatch.setattr(
        "sys.stdin", type("S", (), {"read": staticmethod(lambda: json.dumps(payload))})
    )
    assert hook_main() == 0
    response = json.loads(capsys.readouterr().out)
    specific = response["hookSpecificOutput"]
    assert specific["hookEventName"] == "PreToolUse"
    assert specific["permissionDecision"] == "allow"
    assert "shellslim" in specific["updatedInput"]["command"]
    assert "permissionDecision" not in response


def test_hook_antigravity_payload(monkeypatch, tmp_path: Path, capsys) -> None:
    monkeypatch.chdir(tmp_path)
    from shellslim.hook import main as hook_main

    payload = {
        "conversationId": "ec33ebf9-0cba-4100-8142-c61503f6c587",
        "workspacePaths": [str(tmp_path)],
        "transcriptPath": str(tmp_path / "transcript.jsonl"),
        "hookEventName": "PreToolUse",
        "cwd": str(tmp_path),
        "toolCall": {
            "name": "run_command",
            "args": {"CommandLine": "pytest -q", "WaitMsBeforeAsync": 5000},
        },
    }
    monkeypatch.setattr(
        "sys.stdin", type("S", (), {"read": staticmethod(lambda: json.dumps(payload))})
    )
    assert hook_main() == 0
    response = json.loads(capsys.readouterr().out)
    assert "shellslim" in response["overwrite"]["CommandLine"]
    assert "permissionDecision" not in response
    assert "hookSpecificOutput" not in response
