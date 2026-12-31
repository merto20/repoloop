"""Language detection and Tree-sitter grammar/query registry."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path, PurePosixPath
from typing import Literal

import tree_sitter
import tree_sitter_language_pack as tslp

QUERIES_DIR = Path(__file__).parent / "queries"


@dataclass(frozen=True)
class LanguageSpec:
    """Registered language metadata."""

    name: str
    tier: Literal[1, 2]
    grammar: str | None = None
    query_file: str | None = None


EXTENSION_MAP: dict[str, LanguageSpec] = {
    # Tier 1: full AST symbols, edges, and AST chunking
    ".py": LanguageSpec(name="python", tier=1, grammar="python", query_file="python.scm"),
    ".pyi": LanguageSpec(name="python", tier=1, grammar="python", query_file="python.scm"),
    ".ts": LanguageSpec(
        name="typescript", tier=1, grammar="typescript", query_file="typescript.scm"
    ),
    ".mts": LanguageSpec(
        name="typescript", tier=1, grammar="typescript", query_file="typescript.scm"
    ),
    ".cts": LanguageSpec(
        name="typescript", tier=1, grammar="typescript", query_file="typescript.scm"
    ),
    ".tsx": LanguageSpec(name="tsx", tier=1, grammar="tsx", query_file="typescript.scm"),
    ".js": LanguageSpec(
        name="javascript", tier=1, grammar="javascript", query_file="javascript.scm"
    ),
    ".mjs": LanguageSpec(
        name="javascript", tier=1, grammar="javascript", query_file="javascript.scm"
    ),
    ".cjs": LanguageSpec(
        name="javascript", tier=1, grammar="javascript", query_file="javascript.scm"
    ),
    ".jsx": LanguageSpec(
        name="javascript", tier=1, grammar="javascript", query_file="javascript.scm"
    ),
    ".go": LanguageSpec(name="go", tier=1, grammar="go", query_file="go.scm"),
    ".rs": LanguageSpec(name="rust", tier=1, grammar="rust", query_file="rust.scm"),
    ".java": LanguageSpec(name="java", tier=1, grammar="java", query_file="java.scm"),
    # Tier 2: structured fallback chunking
    ".md": LanguageSpec(name="markdown", tier=2),
    ".markdown": LanguageSpec(name="markdown", tier=2),
    ".mdx": LanguageSpec(name="markdown", tier=2),
    ".yml": LanguageSpec(name="yaml", tier=2),
    ".yaml": LanguageSpec(name="yaml", tier=2),
    ".toml": LanguageSpec(name="toml", tier=2),
    ".json": LanguageSpec(name="json", tier=2),
    ".jsonc": LanguageSpec(name="json", tier=2),
    ".tf": LanguageSpec(name="terraform", tier=2),
    ".tfvars": LanguageSpec(name="terraform", tier=2),
    ".hcl": LanguageSpec(name="terraform", tier=2),
    ".sql": LanguageSpec(name="sql", tier=2),
}

FILENAME_MAP: dict[str, LanguageSpec] = {
    "dockerfile": LanguageSpec(name="dockerfile", tier=2),
    "makefile": LanguageSpec(name="makefile", tier=2),
}


def detect_language(rel_path: str) -> LanguageSpec:
    """Detect LanguageSpec for a POSIX relative path, defaulting to plain text Tier 2."""
    p = PurePosixPath(rel_path)
    lower_name = p.name.lower()
    if lower_name in FILENAME_MAP:
        return FILENAME_MAP[lower_name]
    ext = p.suffix.lower()
    if ext in EXTENSION_MAP:
        return EXTENSION_MAP[ext]
    return LanguageSpec(name="text", tier=2)


@lru_cache(maxsize=16)
def get_ts_language(grammar_name: str) -> tree_sitter.Language:
    """Load and cache a Tree-sitter Language object."""
    return tslp.get_language(grammar_name)


def get_parser(spec: LanguageSpec) -> tree_sitter.Parser | None:
    """Return a Tree-sitter Parser for Tier 1 specs, else None."""
    if spec.tier != 1 or not spec.grammar:
        return None
    return tree_sitter.Parser(get_ts_language(spec.grammar))


@lru_cache(maxsize=16)
def get_query(spec: LanguageSpec) -> tree_sitter.Query | None:
    """Load and compile the .scm query for a Tier 1 language spec."""
    if spec.tier != 1 or not spec.grammar or not spec.query_file:
        return None
    qpath = QUERIES_DIR / spec.query_file
    if not qpath.is_file():
        return None
    scm_text = qpath.read_text(encoding="utf-8")
    return tree_sitter.Query(get_ts_language(spec.grammar), scm_text)
