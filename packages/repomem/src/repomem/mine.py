"""Mine Cursor, Copilot, Claude Code, Antigravity, and Codex transcripts for uncaptured corrections and preferences."""

from __future__ import annotations

import json
import os
import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote, urlparse

from repomem.store import MemoryStore

USER_QUERY_RE = re.compile(r"<user_query>\s*(.*?)\s*</user_query>", re.DOTALL | re.IGNORECASE)
CORRECTION_MARKERS = (
    "no,",
    "no.",
    "wrong",
    "don't",
    "do not",
    "instead",
    "actually",
    "that's not",
    "that is not",
    "not that",
    "stop ",
    "never ",
)
PREFERENCE_MARKERS = (
    "always ",
    "prefer ",
    "please ",
    "i want ",
    "from now on",
)
COPILOT_USER_TYPES = {"user.message", "user_message", "user"}


@dataclass(frozen=True)
class MineCandidate:
    id: str
    title: str
    text: str
    reason: str
    transcript: str


def default_transcripts_dir(repo: Path) -> Path:
    slug = str(repo.resolve()).lstrip("/").replace("/", "-")
    return Path.home() / ".cursor" / "projects" / slug / "agent-transcripts"


def default_transcript_dirs(repo: Path) -> list[Path]:
    dirs: list[Path] = []
    cursor_dir = default_transcripts_dir(repo)
    if cursor_dir.is_dir():
        dirs.append(cursor_dir)
    dirs.extend(_vscode_transcript_dirs(repo))
    dirs.extend(_copilot_cli_transcript_dirs(repo))
    dirs.extend(_claude_transcript_dirs(repo))
    dirs.extend(_antigravity_transcript_dirs(repo))
    dirs.extend(_codex_transcript_dirs())
    return dirs


def mine_transcripts(
    repo: Path,
    store: MemoryStore,
    *,
    transcripts_dir: Path | None = None,
) -> list[MineCandidate]:
    roots = [transcripts_dir] if transcripts_dir is not None else default_transcript_dirs(repo)
    filter_codex = transcripts_dir is None
    known = _known_text(store)
    candidates: list[MineCandidate] = []
    seen: set[str] = set()
    for root in roots:
        if root is None:
            continue
        if root.is_file():
            paths = [root]
        elif root.is_dir():
            paths = sorted(root.rglob("*.jsonl"))
        else:
            continue
        for path in paths:
            if path.parent.name == "chunks":
                continue
            if (
                filter_codex
                and path.name.startswith("rollout-")
                and not _codex_rollout_matches(path, repo)
            ):
                continue
            if (
                path.name == "transcript.jsonl"
                and (path.parent / "transcript_full.jsonl").is_file()
            ):
                continue
            for text in _user_texts(path):
                reason = _classify(text)
                if reason is None:
                    continue
                compact = " ".join(text.split())
                key = compact.casefold()
                if key in seen or _already_captured(compact, known):
                    continue
                seen.add(key)
                title = compact[:72].rstrip(" .")
                candidates.append(
                    MineCandidate(
                        id=f"cand_{len(candidates) + 1:03d}",
                        title=title or "transcript note",
                        text=compact,
                        reason=reason,
                        transcript=str(path),
                    )
                )
    return candidates


def render_candidates(candidates: list[MineCandidate]) -> str:
    if not candidates:
        return "No transcript candidates."
    lines = ["id | reason | title", "--- | --- | ---"]
    for item in candidates:
        lines.append(f"{item.id} | {item.reason} | {item.title}")
    return "\n".join(lines)


def write_candidates(
    store: MemoryStore,
    candidates: list[MineCandidate],
    ids: list[str],
) -> list[str]:
    wanted = {item.strip() for item in ids if item.strip()}
    written: list[str] = []
    by_id = {item.id: item for item in candidates}
    for cand_id in wanted:
        item = by_id.get(cand_id)
        if item is None:
            continue
        event = store.remember(
            kind="gotcha" if item.reason == "correction" else "convention",
            title=item.title,
            text=item.text,
            tags=["mine", item.reason],
        )
        written.append(event.id)
    return written


def remember_corrections(
    store: MemoryStore,
    candidates: list[MineCandidate],
) -> list[str]:
    ids = [
        item.id
        for item in candidates
        if item.reason == "correction" and "this turn edited files" not in item.text.casefold()
    ]
    return write_candidates(store, candidates, ids)


def _user_texts(path: Path) -> list[str]:
    texts: list[str] = []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return texts
    for raw in lines:
        line = raw.strip()
        if not line:
            continue
        try:
            payload = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(payload, dict):
            continue
        blob = (
            _cursor_user_text(payload)
            or _claude_user_text(payload)
            or _antigravity_user_text(payload)
            or _codex_user_text(payload)
            or _copilot_user_text(payload)
        )
        if not blob:
            continue
        match = USER_QUERY_RE.search(blob)
        texts.append(match.group(1).strip() if match else blob)
    return texts


def _cursor_user_text(payload: dict) -> str:
    if payload.get("role") != "user":
        return ""
    message = payload.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    chunks: list[str] = []
    if isinstance(content, list):
        for part in content:
            if isinstance(part, dict) and part.get("type") == "text":
                chunks.append(str(part.get("text") or ""))
    elif isinstance(content, str):
        chunks.append(content)
    return "\n".join(chunks).strip()


def _claude_user_text(payload: dict) -> str:
    if payload.get("type") != "user":
        return ""
    message = payload.get("message")
    if not isinstance(message, dict):
        return ""
    role = message.get("role")
    if role not in {None, "user"}:
        return ""
    content = message.get("content")
    chunks: list[str] = []
    if isinstance(content, list):
        for part in content:
            if isinstance(part, dict) and part.get("type") == "text":
                chunks.append(str(part.get("text") or ""))
    elif isinstance(content, str):
        chunks.append(content)
    return "\n".join(chunks).strip()


def _antigravity_user_text(payload: dict) -> str:
    if payload.get("type") != "USER_INPUT":
        return ""
    source = payload.get("source")
    if source not in {None, "USER_EXPLICIT", "USER"}:
        return ""
    text = _coerce_text(payload.get("content"))
    start = text.find("<USER_REQUEST>")
    if start >= 0:
        rest = text[start + len("<USER_REQUEST>") :]
        end = rest.rfind("</USER_REQUEST>")
        if end >= 0:
            return rest[:end].strip()
    return text


def _codex_user_text(payload: dict) -> str:
    event_type = str(payload.get("type") or "")
    inner = payload.get("payload")
    if (
        event_type == "event_msg"
        and isinstance(inner, dict)
        and inner.get("type") == "user_message"
    ):
        return str(inner.get("message") or "").strip()
    if event_type != "response_item" or not isinstance(inner, dict):
        return ""
    if inner.get("type") != "message" or inner.get("role") != "user":
        return ""
    content = inner.get("content")
    chunks: list[str] = []
    if isinstance(content, list):
        for part in content:
            if isinstance(part, dict) and part.get("type") in {"input_text", "text"}:
                chunks.append(str(part.get("text") or ""))
    elif isinstance(content, str):
        chunks.append(content)
    return "\n".join(chunks).strip()


def _codex_home() -> Path:
    raw = os.environ.get("CODEX_HOME")
    if raw:
        return Path(raw).expanduser()
    return Path.home() / ".codex"


def _codex_transcript_dirs() -> list[Path]:
    path = _codex_home() / "sessions"
    return [path] if path.is_dir() else []


def _codex_rollout_matches(path: Path, repo: Path) -> bool:
    try:
        with path.open(encoding="utf-8") as handle:
            first = ""
            for raw in handle:
                if raw.strip():
                    first = raw
                    break
    except OSError:
        return False
    if not first:
        return False
    try:
        payload = json.loads(first)
    except json.JSONDecodeError:
        return False
    if not isinstance(payload, dict) or payload.get("type") != "session_meta":
        return False
    meta = payload.get("payload")
    if not isinstance(meta, dict):
        return False
    thread_source = str(meta.get("thread_source") or "")
    if thread_source in {"subagent", "guardian_review"}:
        return False
    source = meta.get("source")
    if isinstance(source, dict) and "subagent" in source:
        return False
    cwd = meta.get("cwd")
    if not isinstance(cwd, str) or not cwd.strip():
        return False
    try:
        resolved = Path(cwd).expanduser().resolve()
        target = repo.resolve()
    except OSError:
        return False
    return resolved == target or target in resolved.parents


def _copilot_user_text(payload: dict) -> str:
    event_type = str(payload.get("type") or "")
    if event_type not in COPILOT_USER_TYPES:
        return ""
    data = payload.get("data")
    if isinstance(data, str):
        return data.strip()
    if not isinstance(data, dict):
        return _coerce_text(payload.get("content") or payload.get("text") or payload.get("message"))
    for key in ("content", "text", "message", "prompt", "value"):
        blob = _coerce_text(data.get(key))
        if blob:
            return blob
    return ""


def _coerce_text(value: object) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, dict):
        for key in ("text", "content", "message"):
            nested = value.get(key)
            if isinstance(nested, str) and nested.strip():
                return nested.strip()
        return ""
    if isinstance(value, list):
        chunks: list[str] = []
        for part in value:
            if isinstance(part, str):
                chunks.append(part)
            elif isinstance(part, dict) and part.get("type") in {None, "text"}:
                chunks.append(str(part.get("text") or part.get("content") or ""))
        return "\n".join(chunk for chunk in chunks if chunk).strip()
    return ""


def _classify(text: str) -> str | None:
    lowered = text.casefold()
    if any(marker in lowered for marker in CORRECTION_MARKERS):
        return "correction"
    if any(marker in lowered for marker in PREFERENCE_MARKERS):
        return "preference"
    return None


def _known_text(store: MemoryStore) -> list[str]:
    known: list[str] = []
    for event in store.active():
        known.append(event.title.casefold())
        known.append(event.text.casefold())
    return known


def _already_captured(text: str, known: list[str]) -> bool:
    needle = text.casefold()
    return any(needle in item or item in needle for item in known if item)


def _vscode_transcript_dirs(repo: Path) -> list[Path]:
    target = repo.resolve()
    found: list[Path] = []
    for user_dir in _vscode_user_dirs():
        storage = user_dir / "workspaceStorage"
        if not storage.is_dir():
            continue
        try:
            entries = list(storage.iterdir())
        except OSError:
            continue
        for workspace_dir in entries:
            if not workspace_dir.is_dir():
                continue
            if not _workspace_matches(workspace_dir / "workspace.json", target):
                continue
            transcripts = workspace_dir / "GitHub.copilot-chat" / "transcripts"
            if transcripts.is_dir():
                found.append(transcripts)
    return found


def _vscode_user_dirs() -> list[Path]:
    home = Path.home()
    dirs = [
        home / "Library" / "Application Support" / "Code" / "User",
        home / "Library" / "Application Support" / "Code - Insiders" / "User",
        home / ".config" / "Code" / "User",
        home / ".config" / "Code - Insiders" / "User",
    ]
    appdata = os.environ.get("APPDATA")
    if appdata:
        dirs.append(Path(appdata) / "Code" / "User")
        dirs.append(Path(appdata) / "Code - Insiders" / "User")
    return dirs


def _workspace_matches(workspace_json: Path, repo: Path) -> bool:
    if not workspace_json.is_file():
        return False
    try:
        payload = json.loads(workspace_json.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    if not isinstance(payload, dict):
        return False
    for key in ("folder", "workspace"):
        raw = payload.get(key)
        if not isinstance(raw, str):
            continue
        path = _uri_to_path(raw)
        if path is not None and path.resolve() == repo:
            return True
    return False


def _uri_to_path(raw: str) -> Path | None:
    parsed = urlparse(raw)
    if parsed.scheme == "file":
        return Path(unquote(parsed.path))
    candidate = Path(raw)
    return candidate if candidate.is_absolute() else None


def _claude_config_dir() -> Path:
    override = os.environ.get("CLAUDE_CONFIG_DIR")
    return Path(override) if override else Path.home() / ".claude"


def _claude_project_slug(repo: Path) -> str:
    return "".join(ch if ch.isalnum() else "-" for ch in str(repo.resolve()))


def _claude_transcript_dirs(repo: Path) -> list[Path]:
    path = _claude_config_dir() / "projects" / _claude_project_slug(repo)
    return [path] if path.is_dir() else []


def _antigravity_transcript_dirs(repo: Path) -> list[Path]:
    target = repo.resolve()
    found: list[Path] = []
    for name in ("antigravity-ide", "antigravity", "antigravity-cli"):
        brain = Path.home() / ".gemini" / name / "brain"
        if not brain.is_dir():
            continue
        allowed = _antigravity_conversation_ids(brain.parent / "conversation_summaries.db", target)
        if not allowed:
            continue
        try:
            conversations = list(brain.iterdir())
        except OSError:
            continue
        for conv in conversations:
            if not conv.is_dir():
                continue
            if conv.name not in allowed:
                continue
            logs = conv / ".system_generated" / "logs"
            if logs.is_dir():
                found.append(logs)
    return found


def _antigravity_conversation_ids(db_path: Path, repo: Path) -> set[str]:
    if not db_path.is_file():
        return set()
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    except sqlite3.Error:
        return set()
    try:
        rows = conn.execute(
            "SELECT conversation_id, workspace_uris FROM conversation_summaries"
        ).fetchall()
    except sqlite3.Error:
        return set()
    finally:
        conn.close()
    matched: set[str] = set()
    needle = str(repo)
    for conv_id, uris in rows:
        blob = str(uris or "")
        if needle in blob or repo.as_uri() in blob:
            matched.add(str(conv_id))
    return matched


def _copilot_cli_transcript_dirs(repo: Path) -> list[Path]:
    root = Path.home() / ".copilot" / "session-state"
    if not root.is_dir():
        return []
    target = repo.resolve()
    found: list[Path] = []
    try:
        entries = list(root.iterdir())
    except OSError:
        return []
    for session_dir in entries:
        events = session_dir / "events.jsonl"
        if not events.is_file():
            continue
        cwd = _session_cwd(events)
        if cwd is None or cwd.resolve() == target:
            found.append(session_dir)
    return found


def _session_cwd(events_path: Path) -> Path | None:
    try:
        lines = events_path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    for raw in lines:
        line = raw.strip()
        if not line:
            continue
        try:
            payload = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(payload, dict):
            continue
        data = payload.get("data") if isinstance(payload.get("data"), dict) else payload
        if not isinstance(data, dict):
            continue
        raw_context = data.get("context")
        context = raw_context if isinstance(raw_context, dict) else {}
        for raw_cwd in (data.get("cwd"), context.get("cwd"), payload.get("cwd")):
            if isinstance(raw_cwd, str) and raw_cwd.strip():
                path = _uri_to_path(raw_cwd) or Path(raw_cwd)
                return path
        if payload.get("type") not in {None, "session.start"}:
            break
    return None
