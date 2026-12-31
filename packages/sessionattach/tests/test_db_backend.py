import sqlite3
from pathlib import Path

from fakes import FakeChromeBackend, FakeTmuxBackend
from sessionattach.backends.dbproxy import DbBackend
from sessionattach.config import SessionAttachConfig
from sessionattach.models import SessionAttachError
from sessionattach.toolbox import SessionAttachToolbox


def _sqlite_url(path: Path) -> str:
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE users (id INTEGER, name TEXT)")
    conn.execute("INSERT INTO users VALUES (1, 'ada')")
    conn.commit()
    conn.close()
    return f"sqlite:///{path}"


def test_sqlite_schema_and_readonly_query(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("SESSIONATTACH_CACHE_DIR", str(tmp_path / "cache"))
    db_path = tmp_path / "app.db"
    url = _sqlite_url(db_path)
    config = SessionAttachConfig(db_urls=[url], db_row_limit=10)
    tools = SessionAttachToolbox(
        config,
        chrome=FakeChromeBackend(),
        tmux=FakeTmuxBackend(),
        db=DbBackend(config),
    )
    listed = tools.list_targets("db")
    assert url in listed
    attached = tools.attach_session("db", url)
    handle = attached.split("session_handle=", 1)[1].splitlines()[0]
    assert "users" in tools.db_schemas(handle)
    result = tools.db_query(handle, "SELECT id, name FROM users")
    assert "ada" in result
    rejected = tools.db_query(handle, "DELETE FROM users")
    assert "read-only" in rejected or "rejected" in rejected or "SELECT" in rejected
    tools.detach_session(handle)


def test_remote_db_url_is_rejected(tmp_path: Path) -> None:
    config = SessionAttachConfig(db_urls=["postgresql://db.example:5432/app"])
    backend = DbBackend(config)
    assert backend.list_targets() == []
    try:
        backend.attach("postgresql://db.example:5432/app")
    except SessionAttachError as exc:
        assert "allowlisted" in str(exc) or "local" in str(exc)
    else:
        raise AssertionError("expected remote database attach to fail")
