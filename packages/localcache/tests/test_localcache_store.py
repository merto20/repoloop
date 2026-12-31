import time
from pathlib import Path

from localcache.store import CacheStore
from localcache.toolbox import LocalCacheToolbox
from repoloop_core.telemetry import SessionTelemetry


def _toolbox(tmp_path: Path) -> LocalCacheToolbox:
    store = CacheStore(tmp_path / "index.sqlite", tmp_path / "blobs", ttl_secs=3600)
    telemetry = SessionTelemetry(tmp_path / "telemetry.sqlite", "default")
    return LocalCacheToolbox(store, telemetry=telemetry)


def test_put_get_round_trip(tmp_path: Path) -> None:
    tools = _toolbox(tmp_path)
    put = tools.cache_put("alpha\nbeta\ngamma", "repoloop.get_symbol_source")
    assert "handle=lc_" in put
    handle = put.splitlines()[0].split("=", 1)[1]
    got = tools.cache_get(handle)
    assert "alpha" in got
    assert "gamma" in got
    peek = tools.cache_peek(handle)
    assert "summary=alpha" in peek
    assert "beta" not in peek


def test_get_respects_token_budget_and_from_line(tmp_path: Path) -> None:
    tools = _toolbox(tmp_path)
    body = "\n".join(f"line-{i} " + ("x" * 40) for i in range(40))
    put = tools.cache_put(body, "search_code")
    handle = put.splitlines()[0].split("=", 1)[1]
    sliced = tools.cache_get(handle, from_line=10, max_tokens=80)
    body = "\n".join(sliced.splitlines()[4:])
    assert "line-9" in body
    assert "line-0 " not in body
    assert sliced.endswith("…")
    assert "line-39" not in sliced


def test_path_stale_banner_and_invalidate(tmp_path: Path) -> None:
    tools = _toolbox(tmp_path)
    target = tmp_path / "service.py"
    target.write_text("v1\n", encoding="utf-8")
    put = tools.cache_put("cached source", "get_symbol_source", path=str(target))
    handle = put.splitlines()[0].split("=", 1)[1]
    target.write_text("v2\n", encoding="utf-8")
    stale = tools.cache_get(handle)
    assert "[STALE]" in stale
    dropped = tools.cache_invalidate(str(target))
    assert "Invalidated 1" in dropped
    missing = tools.cache_get(handle)
    assert "Unknown handle" in missing


def test_list_restores_session_handles(tmp_path: Path) -> None:
    tools = _toolbox(tmp_path)
    tools.cache_put("first blob", "shellslim", session_id="s1", task_id="t1")
    tools.cache_put("second blob", "docindex", session_id="s1", task_id="t2")
    listed = tools.cache_list(session_id="s1")
    assert "first blob" in listed
    assert "second blob" in listed
    assert listed.count("handle=lc_") == 2
    only_task = tools.cache_list(session_id="s1", task_id="t2")
    assert "second blob" in only_task
    assert "first blob" not in only_task


def test_rejects_secret_material(tmp_path: Path) -> None:
    tools = _toolbox(tmp_path)
    refused = tools.cache_put("-----BEGIN PRIVATE KEY-----\nabc\n", "notes")
    assert "Refusing to cache" in refused


def test_session_ttl_drops_idle_entries(tmp_path: Path) -> None:
    store = CacheStore(tmp_path / "index.sqlite", tmp_path / "blobs", ttl_secs=10)
    stamp = time.time()
    store.put(
        "old",
        source="test",
        path=None,
        file_digest=None,
        session_id="s",
        task_id=None,
        tokens=1,
        now=stamp,
    )
    removed = store.purge_expired(now=stamp + 11)
    assert removed == 1
    assert store.list_entries() == []
