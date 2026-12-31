"""Attach to an existing tmux session without creating or killing it."""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass

from sessionattach.config import SessionAttachConfig
from sessionattach.models import Kind, SessionAttachError, Target

TMUX_START_HINT = (
    "Start or reuse a named tmux session first, for example: tmux new-session -A -s dev"
)


@dataclass
class TmuxState:
    target: str
    killed: bool = False


class TmuxBackend:
    kind: Kind = "tmux"

    def __init__(self, config: SessionAttachConfig) -> None:
        self.config = config

    def list_targets(self) -> list[Target]:
        self._require_tmux()
        output = self._run(
            [
                "list-panes",
                "-a",
                "-F",
                "#{session_name}\t#{window_index}\t#{pane_index}\t#{pane_title}\t#{pane_current_command}",
            ]
        )
        targets: list[Target] = []
        for line in output.splitlines():
            parts = line.split("\t")
            if len(parts) < 5:
                continue
            session, window, pane, title, command = parts[:5]
            if not self.config.tmux_allowed(session):
                continue
            target_id = f"{session}:{window}.{pane}"
            targets.append(
                Target(
                    kind="tmux",
                    target_id=target_id,
                    title=title or session,
                    detail=f"{command} in {session}",
                )
            )
        return targets

    def attach(self, target_id: str) -> TmuxState:
        session = target_id.split(":", 1)[0]
        if not self.config.tmux_allowed(session):
            raise SessionAttachError(f"tmux session `{session}` is not allowlisted.")
        matches = [
            item
            for item in self.list_targets()
            if item.target_id == target_id
            or item.target_id.startswith(target_id + ":")
            or item.target_id.split(":", 1)[0] == target_id
        ]
        if not matches:
            raise SessionAttachError(f"No tmux pane matched `{target_id}`. {TMUX_START_HINT}")
        exact = next((item for item in matches if item.target_id == target_id), matches[0])
        return TmuxState(target=exact.target_id)

    def detach(self, state: TmuxState) -> None:
        state.killed = False

    def check_ready(self, state: TmuxState) -> str:
        self.capture(state)
        return f"ready {state.target}"

    def capture(self, state: TmuxState) -> str:
        return self._run(["capture-pane", "-p", "-t", state.target])

    def send(self, state: TmuxState, keys: str, *, enter: bool = True) -> str:
        self._run(["send-keys", "-t", state.target, "--", keys])
        if enter:
            self._run(["send-keys", "-t", state.target, "Enter"])
        return f"sent to {state.target}"

    def _require_tmux(self) -> None:
        if shutil.which("tmux") is None:
            raise SessionAttachError(f"tmux is not installed or not on PATH. {TMUX_START_HINT}")

    def _run(self, args: list[str]) -> str:
        self._require_tmux()
        try:
            proc = subprocess.run(
                ["tmux", *args],
                check=False,
                capture_output=True,
                text=True,
                timeout=5,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise SessionAttachError(f"tmux command failed: {exc}") from exc
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or "tmux error").strip()
            raise SessionAttachError(f"{err}. {TMUX_START_HINT}")
        return proc.stdout
