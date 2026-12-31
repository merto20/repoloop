"""Deterministic repository map labels from indexed files, symbols, and imports."""

from __future__ import annotations

from pathlib import Path

from repoloop.config import DiscoveryConfig
from repoloop.discovery import is_excluded_path

_SKIP_PREFIXES = ("#!", "# -*-", "# coding")
_MAX_LABEL = 72
_PREAMBLE_BYTES = 4096
LOW_SIGNAL_PREFIXES = ("tests/fixtures/", "runbooks/", "docs/", ".github/")


def is_low_signal_path(rel_path: str) -> bool:
    """Return True for auxiliary directories that should collapse before core code."""
    return rel_path.startswith(LOW_SIGNAL_PREFIXES)


def module_doc(text: str, language: str) -> str | None:
    """Return a one-line module summary from a file preamble."""
    lines = text.splitlines()
    index = 0
    while index < len(lines):
        stripped = lines[index].strip()
        if (
            not stripped
            or stripped.startswith(_SKIP_PREFIXES)
            or stripped.startswith("from __future__ import")
        ):
            index += 1
            continue
        break
    if index >= len(lines):
        return None
    rest = "\n".join(lines[index:]).lstrip()
    if language == "python":
        for quote in ('"""', "'''"):
            if rest.startswith(quote):
                end = rest.find(quote, len(quote))
                if end != -1:
                    inner = rest[len(quote) : end].strip()
                    if inner:
                        return _clip(inner.splitlines()[0])
        if rest.startswith("#"):
            return _clip(rest.splitlines()[0].lstrip("#").strip())
    if language == "markdown":
        for line in lines:
            if line.lstrip().startswith("#"):
                return _clip(line.lstrip("# ").strip())
    if rest.startswith("/**"):
        body = rest[3:].split("*/", 1)[0]
        for line in body.splitlines():
            cleaned = line.strip().lstrip("*").strip()
            if cleaned:
                return _clip(cleaned)
    if rest.startswith("//"):
        return _clip(rest.splitlines()[0][2:].strip())
    if rest.startswith("#") and language != "python":
        return _clip(rest.splitlines()[0].lstrip("#").strip())
    if language in {"yaml", "toml", "json"}:
        first = rest.splitlines()[0].strip().strip("{").strip()
        if first:
            return _clip(first.split(":", 1)[0].strip(" \"'"))
    return None


def file_label(
    *,
    language: str,
    preamble: str | None,
    symbols: list[str],
    imports: list[str],
    rel_path: str,
) -> str:
    """Build a compact deterministic label for one file."""
    parts: list[str] = []
    doc = module_doc(preamble, language) if preamble else None
    if doc:
        parts.append(doc)
    elif symbols:
        parts.append(", ".join(symbols[:3]))
    else:
        parts.append(language)
    if imports:
        labels = [_import_label(rel_path, target) for target in imports[:2]]
        parts.append("imports " + ", ".join(labels))
    return _clip("; ".join(parts), _MAX_LABEL)


def read_preamble(
    repo_root: Path,
    rel_path: str,
    size_bytes: int,
    config: DiscoveryConfig,
    *,
    dirty: bool,
) -> str | None:
    """Read at most the first 4 KB of a local file for map labels."""
    if is_excluded_path(rel_path, config):
        return None
    root = repo_root.resolve()
    path = root / rel_path
    try:
        if path.resolve() != path or not path.is_file():
            return None
        actual_size = path.stat().st_size
        if actual_size > config.max_file_bytes:
            return None
        if not dirty and actual_size != size_bytes:
            return None
        with path.open("rb") as fh:
            data = fh.read(_PREAMBLE_BYTES)
    except (OSError, RuntimeError):
        return None
    return data.decode("utf-8", errors="replace")


def render_map(
    files: list[tuple[str, str]],
    *,
    dirty_paths: frozenset[str],
    collapsed: bool = False,
    include_labels: bool = True,
    collapse_low_signal: bool = False,
) -> list[str]:
    """Render an indented directory tree. `files` is `(rel_path, label)` in path order."""
    if not files:
        return ["No indexed files."]
    if collapsed:
        return _collapsed(files, dirty_paths)
    if collapse_low_signal:
        return _render_mixed(files, dirty_paths, include_labels=include_labels)
    lines: list[str] = []
    seen_dirs: set[str] = set()
    for rel_path, label in files:
        parts = rel_path.split("/")
        for depth, directory in enumerate(parts[:-1]):
            prefix = "/".join(parts[: depth + 1])
            if prefix in seen_dirs:
                continue
            seen_dirs.add(prefix)
            lines.append(f"{'  ' * depth}{directory}/")
        indent = "  " * (len(parts) - 1)
        dirty = " [DIRTY]" if rel_path in dirty_paths else ""
        suffix = f"  {label}" if include_labels and label else ""
        lines.append(f"{indent}{parts[-1]}{dirty}{suffix}")
    return lines


def _render_mixed(
    files: list[tuple[str, str]], dirty_paths: frozenset[str], *, include_labels: bool
) -> list[str]:
    """Keep primary code expanded while collapsing low-signal subtrees to file counts."""
    primary: list[tuple[str, str]] = []
    collapsed_groups: dict[str, list[str]] = {}
    for rel_path, label in files:
        matched = next((p for p in LOW_SIGNAL_PREFIXES if rel_path.startswith(p)), None)
        if matched:
            collapsed_groups.setdefault(matched, []).append(rel_path)
        else:
            primary.append((rel_path, label))
    lines = (
        render_map(primary, dirty_paths=dirty_paths, include_labels=include_labels)
        if primary
        else []
    )
    for prefix in sorted(collapsed_groups):
        paths = collapsed_groups[prefix]
        tag = " [DIRTY]" if any(p in dirty_paths for p in paths) else ""
        lines.append(f"{prefix}  {_file_count(len(paths))}{tag}")
    return lines or ["No indexed files."]


def _collapsed(files: list[tuple[str, str]], dirty_paths: frozenset[str]) -> list[str]:
    groups: dict[str, list[str]] = {}
    for rel_path, _label in files:
        directory = rel_path.rsplit("/", 1)[0] if "/" in rel_path else "."
        groups.setdefault(directory, []).append(rel_path)
    lines: list[str] = []
    for directory in sorted(groups):
        paths = groups[directory]
        dirty = any(path in dirty_paths for path in paths)
        tag = " [DIRTY]" if dirty else ""
        name = f"{directory}/" if directory != "." else "./"
        lines.append(f"{name}  {_file_count(len(paths))}{tag}")
    return lines


def _file_count(count: int) -> str:
    return "1 file" if count == 1 else f"{count} files"


def _import_label(rel_path: str, target: str) -> str:
    source_dir = rel_path.rsplit("/", 1)[0] if "/" in rel_path else ""
    target_dir, _, target_name = target.rpartition("/")
    if target_dir == source_dir:
        return target_name
    return target


def _clip(text: str, limit: int = 60) -> str:
    compact = " ".join(text.split())
    if len(compact) <= limit:
        return compact
    return compact[: limit - 3].rstrip() + "..."
