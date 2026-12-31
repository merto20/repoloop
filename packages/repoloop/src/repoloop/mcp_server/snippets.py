"""Query-focused excerpts for search snippets that exceed the display caps."""

from __future__ import annotations

import itertools
import re

import tree_sitter

from repoloop.parsing.registry import EXTENSION_MAP, get_parser

_GRAMMAR_EXT = {
    "python": ".py",
    "typescript": ".ts",
    "tsx": ".tsx",
    "javascript": ".js",
    "go": ".go",
    "rust": ".rs",
    "java": ".java",
}

_WORD = re.compile(r"[^\W\d]\w{2,}")
_CAMEL_PART = re.compile(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])|\d+")
_STOPWORDS = frozenset(
    [
        "the",
        "and",
        "for",
        "with",
        "from",
        "that",
        "this",
        "are",
        "was",
        "how",
        "does",
        "what",
        "where",
        "which",
        "when",
        "into",
        "not",
        "all",
        "any",
        "can",
        "its",
        "has",
        "have",
        "use",
        "used",
        "using",
        "get",
        "got",
        "set",
        "new",
        "via",
        "per",
        "out",
        "our",
        "you",
        "your",
        "code",
        "file",
        "function",
        "method",
        "class",
        "def",
        "return",
        "self",
        "none",
        "true",
        "false",
    ]
)
_ASSIGN = re.compile(r"^\s*(?:(?:let|const|var|final|val)\s+)?([^\W\d]\w*)\s*(?::[^=\n]+)?=(?!=)")
_MAX_DEFINITIONS = 3

# Node types whose first line introduces a block that a match may depend on.
_BLOCK_TYPES = frozenset(
    {
        "if_statement",
        "elif_clause",
        "else_clause",
        "for_statement",
        "for_in_statement",
        "while_statement",
        "try_statement",
        "except_clause",
        "except_group_clause",
        "finally_clause",
        "with_statement",
        "match_statement",
        "case_clause",
        "if_expression",
        "for_expression",
        "while_expression",
        "loop_expression",
        "match_expression",
        "match_arm",
        "switch_statement",
        "switch_expression",
        "switch_block_statement_group",
        "catch_clause",
        "do_statement",
        "synchronized_statement",
        "expression_switch_statement",
        "switch_case",
    }
)
_FUNCTION_TYPES = frozenset(
    {
        "function_definition",
        "function_declaration",
        "method_definition",
        "method_declaration",
        "constructor_declaration",
        "function_item",
        "arrow_function",
        "function_expression",
        "generator_function_declaration",
        "lambda",
    }
)


def query_terms(query: str) -> set[str]:
    """Lowercase query words plus camelCase/snake_case parts, minus common stopwords."""
    terms: set[str] = set()
    for word in _WORD.findall(query):
        for term in (word, *word.split("_"), *_CAMEL_PART.findall(word)):
            if len(term) >= 3 and term.lower() not in _STOPWORDS:
                terms.add(term.lower())
    return terms


def _walk(node: tree_sitter.Node) -> list[tree_sitter.Node]:
    out: list[tree_sitter.Node] = []
    stack = [node]
    while stack:
        cur = stack.pop()
        out.append(cur)
        stack.extend(reversed(cur.children))
    return out


def _structure(
    lines: list[str], language: str
) -> tuple[dict[int, list[int]], dict[int, int]] | None:
    """Map each line to its enclosing block headers, and each line to its function header."""
    ext = _GRAMMAR_EXT.get(language)
    parser = get_parser(EXTENSION_MAP[ext]) if ext else None
    if parser is None:
        return None
    root = parser.parse("\n".join(lines).encode("utf-8")).root_node
    enclosing: dict[int, list[int]] = {}
    functions: dict[int, int] = {}
    for node in _walk(root):
        first, last = node.start_point.row, node.end_point.row
        if node.type in _BLOCK_TYPES:
            for row in range(first + 1, min(last, len(lines) - 1) + 1):
                enclosing.setdefault(row, []).append(first)
        elif node.type in _FUNCTION_TYPES:
            header = first
            # Include decorators and annotations attached above the definition.
            while node.parent is not None and node.parent.type == "decorated_definition":
                header = node.parent.start_point.row
                break
            for row in range(first, min(last, len(lines) - 1) + 1):
                functions[row] = header
    for headers in enclosing.values():
        headers.sort()
    return enclosing, functions


def _indent_structure(lines: list[str]) -> tuple[dict[int, list[int]], dict[int, int]]:
    """Fallback for unparsable fragments: treat less-indented preceding lines as headers."""
    enclosing: dict[int, list[int]] = {}
    indents = [len(line) - len(line.lstrip()) for line in lines]
    for row, line in enumerate(lines):
        if not line.strip():
            continue
        headers: list[int] = []
        level = indents[row]
        for prev in range(row - 1, -1, -1):
            if lines[prev].strip() and indents[prev] < level:
                headers.append(prev)
                level = indents[prev]
        enclosing[row] = sorted(headers)
    return enclosing, {}


def focus_snippet(
    lines: list[str],
    query: str,
    language: str,
    *,
    max_lines: int,
    max_chars: int,
) -> tuple[str, list[int]] | None:
    """Return an excerpt around query matches, plus the indexes of shown source lines.

    Returns None when no query term occurs in `lines`, so the caller can fall back
    to prefix truncation.
    """
    terms = query_terms(query)
    lowered = [line.lower() for line in lines]
    hits = {
        row: sum(term in lowered[row] for term in terms)
        for row in range(len(lines))
        if any(term in lowered[row] for term in terms)
    }
    if not hits:
        return None

    structure = _structure(lines, language) or _indent_structure(lines)
    enclosing, functions = structure

    # Required context: signature, enclosing headers, and nearby definitions of used names.
    required: set[int] = set()
    for row in hits:
        if row in functions:
            required.add(functions[row])
        required.update(enclosing.get(row, []))
        names = set(re.findall(r"[^\W\d]\w*", lines[row]))
        found = 0
        for prev in range(row - 1, -1, -1):
            match = _ASSIGN.match(lines[prev])
            if match and match.group(1) in names and found < _MAX_DEFINITIONS:
                required.add(prev)
                found += 1

    shown = set(hits) | required

    def _fits(rows: set[int]) -> bool:
        ordered = sorted(rows)
        gaps = sum(1 for a, b in itertools.pairwise(ordered) if b != a + 1)
        total_lines = len(ordered) + gaps
        if total_lines > max_lines:
            return False
        total_chars = sum(len(lines[r]) for r in ordered) + gaps * 3 + max(0, total_lines - 1)
        return total_chars <= max_chars

    # Spend the remaining budget on lines next to matches, then on signature lines.
    order = sorted(hits, key=lambda r: (-hits[r], r))
    candidates = [r + d for r in order for d in (1, -1, 2, -2)]
    if not functions:
        candidates.append(0)
    for row in candidates:
        if 0 <= row < len(lines) and row not in shown:
            trial = shown | {row}
            if _fits(trial):
                shown = trial

    # Drop the least important lines until the excerpt fits the caps.
    def priority(row: int) -> tuple[int, int]:
        if row in hits:
            return (3, hits[row])
        if row in required:
            return (2, 0)
        return (1, 0)

    if not _fits(shown):
        ranked = sorted(shown, key=lambda r: (priority(r), -r))
        # Batch-drop excess lines beyond max_lines first to avoid O(L^2) trimming.
        if len(ranked) > max_lines:
            drop = len(ranked) - max_lines
            shown.difference_update(ranked[:drop])
            ranked = ranked[drop:]
        for row in ranked:
            if len(shown) <= 1 or _fits(shown):
                break
            shown.discard(row)
    text, kept = _render(lines, shown)
    if len(text) > max_chars or text.count("\n") >= max_lines:
        return None
    return text, kept


def _render(lines: list[str], shown: set[int]) -> tuple[str, list[int]]:
    """Join shown lines, marking each gap with `...`."""
    out: list[str] = []
    kept: list[int] = []
    prev: int | None = None
    for row in sorted(shown):
        if prev is not None and row != prev + 1:
            out.append("...")
        out.append(lines[row])
        kept.append(row)
        prev = row
    return "\n".join(out), kept
