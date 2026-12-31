"""Index repo dependencies and custom documentation sources."""

from __future__ import annotations

import time
from pathlib import Path

from docindex.chunker import chunk_markdown
from docindex.lockfiles import parse_repo_dependencies
from docindex.models import Chunk, Dependency, Library
from docindex.sources.github_docs import fetch_github_docs
from docindex.sources.llms_txt import fetch_llms_txt
from docindex.sources.node_types import extract_node_dependency
from docindex.sources.venv_stubs import extract_python_dependency, find_site_packages
from docindex.sources.web_docs import fetch_web_docs
from docindex.store import DocStore

_WORKSPACE_SKIP = {"repoloop", "repoloop-core", "repoloop-workspace", "shellslim", "docindex"}


def sync_repo(repo: Path, store: DocStore) -> list[Library]:
    repo = repo.resolve()
    site_packages = find_site_packages(repo)
    indexed: list[Library] = []
    for dep in parse_repo_dependencies(repo):
        if dep.name in _WORKSPACE_SKIP:
            continue
        chunks: list[Chunk] = []
        source_type = "missing"
        source_uri = str(repo)
        if dep.ecosystem == "pypi" and site_packages is not None:
            chunks = extract_python_dependency(site_packages, dep)
            source_type = "venv"
            source_uri = str(site_packages)
        elif dep.ecosystem == "npm":
            chunks = extract_node_dependency(repo, dep)
            source_type = "node_modules"
            source_uri = str(repo / "node_modules" / dep.name)
        if not chunks:
            continue
        library = Library(
            library_id=dep.library_id,
            ecosystem=dep.ecosystem,
            name=dep.name,
            version=dep.version,
            source_type=source_type,
            source_uri=source_uri,
            indexed_at=time.time(),
            chunk_count=len(chunks),
        )
        store.replace_library(library, chunks)
        indexed.append(library)
    return indexed


def add_local_docs(
    store: DocStore,
    path: Path,
    *,
    name: str,
    version: str,
) -> Library:
    path = path.resolve()
    library_id = f"local:{name}@{version}"
    chunks: list[Chunk] = []
    files = [path] if path.is_file() else sorted(path.rglob("*.md"))
    for file_path in files:
        rel = file_path.name if path.is_file() else file_path.relative_to(path).as_posix()
        chunks.extend(
            chunk_markdown(
                file_path.read_text(encoding="utf-8", errors="replace"),
                library_id=library_id,
                page_path=rel,
            )
        )
    library = Library(
        library_id=library_id,
        ecosystem="local",
        name=name,
        version=version,
        source_type="local",
        source_uri=str(path),
        indexed_at=time.time(),
        chunk_count=len(chunks),
    )
    store.replace_library(library, chunks)
    return library


def add_remote_docs(
    store: DocStore,
    *,
    library_id: str,
    github: str | None = None,
    tag: str | None = None,
    docs_path: str = "docs",
    url: str | None = None,
) -> Library:
    ecosystem, name, version = _split_library_id(library_id)
    chunks: list[Chunk] = []
    source_type = "remote"
    source_uri = url or github or library_id
    if github and tag:
        chunks = fetch_github_docs(github, tag, library_id=library_id, docs_path=docs_path)
        source_type = "github"
        source_uri = f"https://github.com/{github}/tree/{tag}/{docs_path}"
    elif url:
        if url.rstrip("/").endswith(("llms.txt", "llms-full.txt")):
            chunks = fetch_llms_txt(url, library_id=library_id)
            source_type = "llms.txt"
        else:
            chunks = fetch_web_docs(url, library_id=library_id)
            source_type = "web"
        source_uri = url
    library = Library(
        library_id=library_id,
        ecosystem=ecosystem,
        name=name,
        version=version,
        source_type=source_type,
        source_uri=source_uri,
        indexed_at=time.time(),
        chunk_count=len(chunks),
    )
    store.replace_library(library, chunks)
    return library


def resolve_dependency(repo: Path | None, name: str, ecosystem: str | None) -> Dependency | None:
    if repo is None:
        return None
    wanted = name.lower()
    for dep in parse_repo_dependencies(repo):
        if dep.name.lower() != wanted and dep.library_id.lower() != wanted:
            continue
        if ecosystem and dep.ecosystem != ecosystem:
            continue
        return dep
    return None


def _split_library_id(library_id: str) -> tuple[str, str, str]:
    if ":" not in library_id or "@" not in library_id:
        return "local", library_id, "0"
    ecosystem, rest = library_id.split(":", 1)
    name, version = rest.rsplit("@", 1)
    return ecosystem, name, version
