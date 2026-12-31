"""Load sessionattach allowlists from env and optional .sessionattach.toml."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

DEFAULT_ORIGINS = (
    "http://localhost",
    "http://127.0.0.1",
    "https://localhost",
    "https://127.0.0.1",
)
DEFAULT_LOGIN_PATHS = ("/login", "/signin", "/sign-in", "/auth/login")
CHROME_START_HINT = (
    "Start Chrome with a dedicated profile and remote debugging, for example:\n"
    "  google-chrome --remote-debugging-port=9222 --user-data-dir=$HOME/.chrome-agent-dev\n"
    "  /Applications/Google\\ Chrome.app/Contents/MacOS/Google\\ Chrome "
    "--remote-debugging-port=9222 --user-data-dir=$HOME/.chrome-agent-dev"
)


def _split_csv(value: str | None) -> list[str]:
    if not value:
        return []
    return [item.strip() for item in value.split(",") if item.strip()]


def _as_str_list(value: object) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [str(item) for item in value]
    return []


@dataclass
class SessionAttachConfig:
    chrome_cdp_url: str = "http://127.0.0.1:9222"
    allowed_origins: list[str] = field(default_factory=lambda: list(DEFAULT_ORIGINS))
    ready_marker: str | None = None
    login_paths: list[str] = field(default_factory=lambda: list(DEFAULT_LOGIN_PATHS))
    tmux_sessions: list[str] = field(default_factory=list)
    db_urls: list[str] = field(default_factory=list)
    dap_endpoints: list[str] = field(default_factory=lambda: ["127.0.0.1:5678"])
    db_row_limit: int = 50
    repo_root: Path = field(default_factory=Path.cwd)

    def origin_allowed(self, url: str) -> bool:
        parsed = urlparse(url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            return False
        origin = f"{parsed.scheme}://{parsed.hostname}"
        port_origin = origin if parsed.port is None else f"{origin}:{parsed.port}"
        for allowed in self.allowed_origins:
            allowed = allowed.rstrip("/")
            if allowed in {origin, port_origin, url.rstrip("/")}:
                return True
            if port_origin.startswith(allowed + ":") or url.startswith(allowed + "/"):
                return True
            if allowed.endswith(":*"):
                prefix = allowed[:-2]
                if port_origin == prefix or port_origin.startswith(prefix + ":"):
                    return True
        return False

    def tmux_allowed(self, session_name: str) -> bool:
        if not self.tmux_sessions:
            return True
        return session_name in self.tmux_sessions

    def db_allowed(self, url: str) -> bool:
        if self.db_urls:
            return url in self.db_urls and _is_local_db_url(url)
        return _is_local_db_url(url)

    def dap_allowed(self, endpoint: str) -> bool:
        return endpoint in self.dap_endpoints or _is_local_dap(endpoint)


def _is_local_db_url(url: str) -> bool:
    if url.startswith("sqlite:"):
        return True
    parsed = urlparse(url)
    if parsed.scheme in {"postgresql", "postgres", "pgsql"}:
        host = parsed.hostname or ""
        query_host = ""
        if parsed.query:
            for part in parsed.query.split("&"):
                key, _, value = part.partition("=")
                if key == "host":
                    query_host = value
        unix_socket = query_host.startswith("/") or (host == "" and parsed.path.startswith("/"))
        return host in {"127.0.0.1", "localhost"} or unix_socket
    return parsed.scheme == "" and Path(url).exists()


def _is_local_dap(endpoint: str) -> bool:
    host, _, port = endpoint.partition(":")
    return host in {"127.0.0.1", "localhost"} and port.isdigit()


def load_config(repo_root: Path | None = None) -> SessionAttachConfig:
    root = (repo_root or Path.cwd()).resolve()
    data: dict[str, object] = {}
    config_path = Path(os.environ.get("SESSIONATTACH_CONFIG", root / ".sessionattach.toml"))
    if config_path.is_file():
        data = tomllib.loads(config_path.read_text(encoding="utf-8"))

    chrome = data.get("chrome") if isinstance(data.get("chrome"), dict) else {}
    tmux = data.get("tmux") if isinstance(data.get("tmux"), dict) else {}
    db = data.get("db") if isinstance(data.get("db"), dict) else {}
    dap = data.get("dap") if isinstance(data.get("dap"), dict) else {}
    assert isinstance(chrome, dict)
    assert isinstance(tmux, dict)
    assert isinstance(db, dict)
    assert isinstance(dap, dict)

    origins = _split_csv(os.environ.get("SESSIONATTACH_ALLOWED_ORIGINS")) or _as_str_list(
        chrome.get("allowed_origins")
    )
    tmux_sessions = _split_csv(os.environ.get("SESSIONATTACH_TMUX_SESSIONS")) or _as_str_list(
        tmux.get("sessions")
    )
    db_urls = _split_csv(os.environ.get("SESSIONATTACH_DB_URLS")) or _as_str_list(db.get("urls"))
    database_url = os.environ.get("DATABASE_URL")
    if database_url and database_url not in db_urls and _is_local_db_url(database_url):
        db_urls.append(database_url)
    dap_endpoints = _split_csv(os.environ.get("SESSIONATTACH_DAP_ENDPOINTS")) or _as_str_list(
        dap.get("endpoints")
    )

    return SessionAttachConfig(
        chrome_cdp_url=os.environ.get(
            "SESSIONATTACH_CHROME_CDP", str(chrome.get("cdp_url") or "http://127.0.0.1:9222")
        ),
        allowed_origins=origins or list(DEFAULT_ORIGINS),
        ready_marker=os.environ.get("SESSIONATTACH_READY_MARKER")
        or (str(chrome["ready_marker"]) if chrome.get("ready_marker") else None),
        login_paths=_as_str_list(chrome.get("login_paths")) or list(DEFAULT_LOGIN_PATHS),
        tmux_sessions=tmux_sessions,
        db_urls=db_urls,
        dap_endpoints=dap_endpoints or ["127.0.0.1:5678"],
        db_row_limit=int(db.get("row_limit") or 50),
        repo_root=root,
    )
