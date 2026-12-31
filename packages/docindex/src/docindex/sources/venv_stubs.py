"""Offline extraction of Python stubs, signatures, docstrings, and READMEs."""

from __future__ import annotations

import ast
import re
from pathlib import Path

from docindex.chunker import chunk_api, chunk_markdown
from docindex.models import Chunk, Dependency

_SKIP_DIRS = {"__pycache__", "tests", "test", "testing"}
_MAX_FILES = 400
_MAX_FILE_BYTES = 1_000_000
_DIST_INFO_RE = re.compile(r"^(?P<name>.+)-(?P<version>[^-]+)\.dist-info$")


def find_site_packages(repo: Path) -> Path | None:
    venv = repo / ".venv"
    unix = sorted(venv.glob("lib/python*/site-packages"))
    if unix:
        return unix[-1]
    windows = venv / "Lib" / "site-packages"
    if windows.is_dir():
        return windows
    return None


def extract_python_dependency(site_packages: Path, dep: Dependency) -> list[Chunk]:
    root = _package_root(site_packages, dep.name)
    chunks: list[Chunk] = []
    if root is not None:
        chunks.extend(_extract_api_chunks(root, dep.library_id))
        readme = _find_readme(root)
        if readme is not None:
            chunks.extend(
                chunk_markdown(
                    readme.read_text(encoding="utf-8", errors="replace"),
                    library_id=dep.library_id,
                    page_path=readme.name,
                )
            )
    dist_readme = _dist_info_readme(site_packages, dep)
    if dist_readme is not None:
        chunks.extend(
            chunk_markdown(
                dist_readme.read_text(encoding="utf-8", errors="replace"),
                library_id=dep.library_id,
                page_path=dist_readme.name,
            )
        )
    return _dedupe(chunks)


def _package_root(site_packages: Path, dist_name: str) -> Path | None:
    import_name = dist_name.replace("-", "_")
    for candidate in (
        site_packages / import_name,
        site_packages / dist_name,
        site_packages / f"{import_name}.py",
        site_packages / f"{dist_name}.py",
    ):
        if candidate.exists():
            return candidate
    top_level = _top_level_name(site_packages, dist_name)
    if top_level:
        candidate = site_packages / top_level
        if candidate.exists():
            return candidate
        module = site_packages / f"{top_level}.py"
        if module.exists():
            return module
    return None


def _top_level_name(site_packages: Path, dist_name: str) -> str | None:
    normalized = dist_name.replace("-", "_").lower()
    for dist_info in site_packages.glob("*.dist-info"):
        match = _DIST_INFO_RE.match(dist_info.name)
        if not match:
            continue
        if match.group("name").replace("_", "-").lower() != dist_name.replace("_", "-").lower():
            continue
        top_level = dist_info / "top_level.txt"
        if top_level.is_file():
            names = [
                line.strip()
                for line in top_level.read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
            if names:
                return names[0]
        return normalized
    return None


def _extract_api_chunks(root: Path, library_id: str) -> list[Chunk]:
    files = _iter_source_files(root)
    chunks: list[Chunk] = []
    for path in files:
        rel = path.name if root.is_file() else path.relative_to(root).as_posix()
        try:
            source = path.read_text(encoding="utf-8")
            tree = ast.parse(source)
        except (OSError, SyntaxError, UnicodeDecodeError):
            continue
        module = _module_name(root, path)
        chunks.extend(_chunks_from_tree(tree, library_id=library_id, page_path=rel, module=module))
    return chunks


def _iter_source_files(root: Path) -> list[Path]:
    if root.is_file():
        return [root]
    pyi = [
        path for path in root.rglob("*.pyi") if not any(part in _SKIP_DIRS for part in path.parts)
    ]
    stubbed = {path.with_suffix("") for path in pyi}
    python_sources = [
        path
        for path in root.rglob("*.py")
        if path.name != "conftest.py"
        and not any(part in _SKIP_DIRS for part in path.parts)
        and path.with_suffix("") not in stubbed
    ]
    sources = [*pyi, *python_sources]
    files: list[Path] = []
    for path in sorted(sources):
        try:
            if path.stat().st_size > _MAX_FILE_BYTES:
                continue
        except OSError:
            continue
        files.append(path)
        if len(files) >= _MAX_FILES:
            break
    return files


def _module_name(root: Path, path: Path) -> str:
    if root.is_file():
        return root.stem
    rel = path.relative_to(root).with_suffix("")
    parts = [root.name, *[part for part in rel.parts if part != "__init__"]]
    return ".".join(parts)


def _chunks_from_tree(
    tree: ast.AST,
    *,
    library_id: str,
    page_path: str,
    module: str,
) -> list[Chunk]:
    chunks: list[Chunk] = []
    for node in tree.body if isinstance(tree, ast.Module) else []:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and _is_public(node.name):
            symbol = f"{module}.{node.name}"
            chunks.append(
                chunk_api(
                    library_id=library_id,
                    page_path=page_path,
                    symbol=symbol,
                    signature=_function_signature(node),
                    docstring=ast.get_docstring(node) or "",
                )
            )
        elif isinstance(node, ast.ClassDef) and _is_public(node.name):
            class_symbol = f"{module}.{node.name}"
            chunks.append(
                chunk_api(
                    library_id=library_id,
                    page_path=page_path,
                    symbol=class_symbol,
                    signature=_class_signature(node),
                    docstring=ast.get_docstring(node) or "",
                )
            )
            for child in node.body:
                if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef) and _is_public(
                    child.name
                ):
                    chunks.append(
                        chunk_api(
                            library_id=library_id,
                            page_path=page_path,
                            symbol=f"{class_symbol}.{child.name}",
                            signature=_function_signature(child, owner=node.name),
                            docstring=ast.get_docstring(child) or "",
                        )
                    )
    return chunks


def _function_signature(
    node: ast.FunctionDef | ast.AsyncFunctionDef,
    *,
    owner: str | None = None,
) -> str:
    prefix = "async def" if isinstance(node, ast.AsyncFunctionDef) else "def"
    args = ast.unparse(node.args)
    returns = f" -> {ast.unparse(node.returns)}" if node.returns is not None else ""
    name = f"{owner}.{node.name}" if owner else node.name
    return f"{prefix} {name}({args}){returns}"


def _class_signature(node: ast.ClassDef) -> str:
    bases = ", ".join(ast.unparse(base) for base in node.bases)
    return f"class {node.name}({bases})" if bases else f"class {node.name}"


def _is_public(name: str) -> bool:
    return not name.startswith("_") or name in {"__init__", "__call__"}


def _find_readme(root: Path) -> Path | None:
    base = root if root.is_dir() else root.parent
    for name in ("README.md", "README.rst", "README.txt", "README"):
        candidate = base / name
        if candidate.is_file():
            return candidate
    return None


def _dist_info_readme(site_packages: Path, dep: Dependency) -> Path | None:
    prefix = dep.name.replace("-", "_").lower()
    for dist_info in site_packages.glob("*.dist-info"):
        stem = dist_info.name[: -len(".dist-info")].lower()
        if not stem.startswith(prefix) and not stem.startswith(dep.name.lower()):
            continue
        for name in ("README.md", "METADATA"):
            candidate = dist_info / name
            if candidate.is_file() and name == "README.md":
                return candidate
    return None


def _dedupe(chunks: list[Chunk]) -> list[Chunk]:
    seen: set[tuple[str, str, str]] = set()
    unique: list[Chunk] = []
    for chunk in chunks:
        key = (chunk.kind, chunk.symbol or chunk.heading_path, chunk.page_path)
        if key in seen:
            continue
        seen.add(key)
        unique.append(chunk)
    return unique
