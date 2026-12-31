from pathlib import Path

import pytest

from docindex.indexer import add_local_docs, sync_repo
from docindex.store import DocStore
from docindex.toolbox import DocIndexToolbox
from repoloop_core.tokens import estimate_tokens


def _write_fixture_repo(root: Path) -> None:
    (root / "uv.lock").write_text(
        """
version = 1

[[package]]
name = "demo-lib"
version = "1.2.3"
source = { registry = "https://pypi.org/simple" }
""".strip()
        + "\n",
        encoding="utf-8",
    )
    package = root / ".venv" / "lib" / "python3.12" / "site-packages" / "demo_lib"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text(
        '''
"""Demo library."""

def search(query: str, limit: int = 10) -> list[str]:
    """Return matching rows for a hybrid search query."""
    return [query][:limit]


class Table:
    """A searchable table."""

    def search(self, query: str) -> list[str]:
        """Search this table."""
        return [query]
'''.lstrip(),
        encoding="utf-8",
    )
    (package / "README.md").write_text(
        "# Demo Lib\n\nUse `search` for hybrid lookup.\n",
        encoding="utf-8",
    )
    (package / "_native.pyi").write_text(
        "def native_only() -> None: ...\n",
        encoding="utf-8",
    )
    dist = root / ".venv" / "lib" / "python3.12" / "site-packages" / "demo_lib-1.2.3.dist-info"
    dist.mkdir()
    (dist / "top_level.txt").write_text("demo_lib\n", encoding="utf-8")


def test_sync_query_and_signature(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DOCINDEX_CACHE_DIR", str(tmp_path / "cache"))
    repo = tmp_path / "repo"
    repo.mkdir()
    _write_fixture_repo(repo)
    store = DocStore(tmp_path / "cache" / "registry.sqlite")
    indexed = sync_repo(repo, store)
    assert [lib.library_id for lib in indexed] == ["pypi:demo-lib@1.2.3"]

    tools = DocIndexToolbox(store)
    resolved = tools.resolve_library("demo-lib", repo_path=str(repo))
    assert "pypi:demo-lib@1.2.3" in resolved

    queried = tools.query_docs("pypi:demo-lib@1.2.3", "hybrid search", max_tokens=800)
    assert estimate_tokens(queried) <= 800
    assert "search" in queried.lower()

    signature = tools.get_api_signature("pypi:demo-lib@1.2.3", "Table.search")
    assert "def Table.search" in signature or "def search" in signature
    assert estimate_tokens(signature) <= 250
    bare = tools.get_api_signature("pypi:demo-lib@1.2.3", "search")
    assert "demo_lib.search" in bare
    assert "Table.search" not in bare
    native = tools.get_api_signature("pypi:demo-lib@1.2.3", "native_only")
    assert "native_only" in native


def test_add_local_docs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DOCINDEX_CACHE_DIR", str(tmp_path / "cache"))
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "guide.md").write_text("# Install\n\nRun the indexer.\n", encoding="utf-8")
    store = DocStore(tmp_path / "cache" / "registry.sqlite")
    library = add_local_docs(store, docs, name="internal", version="1.0")
    assert library.library_id == "local:internal@1.0"
    hits = store.query(library.library_id, "indexer")
    assert hits
