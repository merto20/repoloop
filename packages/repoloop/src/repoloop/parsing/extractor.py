"""Tree-sitter symbol, signature, docstring, and dependency edge extraction."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import PurePosixPath

import tree_sitter

from repoloop.parsing.registry import LanguageSpec, detect_language, get_parser, get_query


@dataclass(frozen=True)
class ExtractedSymbol:
    """Normalized code symbol ready for the LanceDB `symbols` table."""

    symbol_id: str
    rel_path: str
    language: str
    name: str
    qualified_name: str
    kind: str
    signature: str
    docstring: str | None
    parent_symbol: str | None
    start_line: int
    end_line: int

    def to_record(self) -> dict[str, object]:
        return {
            "symbol_id": self.symbol_id,
            "rel_path": self.rel_path,
            "language": self.language,
            "name": self.name,
            "qualified_name": self.qualified_name,
            "kind": self.kind,
            "signature": self.signature,
            "docstring": self.docstring,
            "parent_symbol": self.parent_symbol,
            "start_line": self.start_line,
            "end_line": self.end_line,
        }


@dataclass(frozen=True)
class ExtractedEdge:
    """Normalized relationship edge ready for the LanceDB `edges` table."""

    edge_id: str
    from_path: str
    from_symbol: str | None
    to_target: str
    to_path: str | None
    kind: str
    line: int

    def to_record(self) -> dict[str, object]:
        return {
            "edge_id": self.edge_id,
            "from_path": self.from_path,
            "from_symbol": self.from_symbol,
            "to_target": self.to_target,
            "to_path": self.to_path,
            "kind": self.kind,
            "line": self.line,
        }


@dataclass(frozen=True)
class FileExtraction:
    """Result of parsing a single file."""

    rel_path: str
    language: str
    symbols: list[ExtractedSymbol]
    edges: list[ExtractedEdge]


def _stable_id(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def _node_text(node: tree_sitter.Node, source: bytes) -> str:
    return source[node.start_byte : node.end_byte].decode("utf-8", errors="replace")


def _extract_signature(node: tree_sitter.Node, source: bytes) -> str:
    raw = _node_text(node, source)
    lines = raw.splitlines()
    if not lines:
        return ""
    header_parts: list[str] = []
    for line in lines[:5]:
        stripped = line.strip()
        if not stripped:
            continue
        header_parts.append(stripped)
        if stripped.endswith("{") or stripped.endswith(":") or "=>" in stripped:
            break
    sig = " ".join(header_parts)
    if sig.endswith("{"):
        sig = sig[:-1].strip()
    return sig[:300]


def _extract_python_docstring(node: tree_sitter.Node, source: bytes) -> str | None:
    body = node.child_by_field_name("body")
    if body is None or not body.named_children:
        return None
    first = body.named_children[0]
    str_node: tree_sitter.Node | None = None
    if first.type in {"docstring", "string"}:
        str_node = first
    elif first.type == "expression_statement" and first.named_children:
        expr = first.named_children[0]
        if expr.type in {"docstring", "string"}:
            str_node = expr
    if str_node is not None:
        raw = _node_text(str_node, source).strip()
        for quote in ('"""', "'''", '"', "'"):
            if raw.startswith(quote) and raw.endswith(quote) and len(raw) >= 2 * len(quote):
                return raw[len(quote) : -len(quote)].strip()[:500]
        return raw[:500]
    return None


def _extract_leading_comment(node: tree_sitter.Node, lines: list[str]) -> str | None:
    start_idx = node.start_point.row - 1
    if start_idx < 0:
        return None
    collected: list[str] = []
    idx = start_idx
    while idx >= 0 and len(collected) < 12:
        stripped = lines[idx].strip()
        if not stripped:
            if collected:
                break
            idx -= 1
            continue
        if stripped.startswith(("//", "///", "/*", "*", "*/", "#")):
            cleaned = re.sub(r"^(///|//|/\*\*|/\*|\*/|\*|#)\s?", "", stripped).strip()
            if cleaned:
                collected.append(cleaned)
            idx -= 1
            continue
        break
    if not collected:
        return None
    collected.reverse()
    return "\n".join(collected)[:500]


def _find_enclosing_parent(node: tree_sitter.Node, source: bytes, language: str) -> str | None:
    cur = node.parent
    while cur is not None:
        if cur.type in {
            "class_definition",
            "class_declaration",
            "interface_declaration",
            "trait_item",
            "enum_declaration",
        }:
            name_node = cur.child_by_field_name("name")
            if name_node is not None:
                return _node_text(name_node, source).strip()
        if cur.type == "impl_item" and language == "rust":
            type_node = cur.child_by_field_name("type")
            if type_node is not None:
                return _node_text(type_node, source).strip()
        cur = cur.parent
    return None


def _find_go_receiver(node: tree_sitter.Node, source: bytes) -> str | None:
    recv = node.child_by_field_name("receiver")
    if recv is None:
        return None
    text = _node_text(recv, source)
    match = re.search(r"\*?\s*([A-Za-z_][A-Za-z0-9_]*)\s*\)$", text.strip())
    return match.group(1) if match else None


def _extract_inheritance_targets(
    node: tree_sitter.Node,
    source: bytes,
    language: str,
) -> list[str]:
    targets: list[str] = []
    if language == "python" and node.type == "class_definition":
        supers = node.child_by_field_name("superclasses")
        if supers is not None:
            for child in supers.named_children:
                if child.type in {"identifier", "attribute"}:
                    targets.append(_node_text(child, source).strip())
    elif language in {"typescript", "tsx", "javascript"} and node.type in {
        "class_declaration",
        "interface_declaration",
    }:
        for child in node.named_children:
            if child.type in {"class_heritage", "extends_type_clause", "extends_clause"}:
                raw = _node_text(child, source)
                for match in re.findall(r"(?:extends|implements)\s+([A-Za-z0-9_.,\s]+)", raw):
                    for part in match.split(","):
                        cleaned = part.strip().split("<")[0].strip()
                        if cleaned:
                            targets.append(cleaned)
    elif language == "java" and node.type in {"class_declaration", "interface_declaration"}:
        for field_name in ("superclass", "interfaces"):
            clause = node.child_by_field_name(field_name)
            if clause is not None:
                raw = _node_text(clause, source)
                raw = re.sub(r"\b(extends|implements)\b", "", raw)
                for part in raw.split(","):
                    cleaned = part.strip().split("<")[0].strip()
                    if cleaned:
                        targets.append(cleaned)
    return targets


def resolve_import_path(
    from_path: str,
    target: str,
    language: str,
    known_paths: set[str],
) -> str | None:
    """Resolve an import target to an internal repo-relative POSIX path if present."""
    if not known_paths or not target:
        return None
    cleaned = target.strip().strip("'\"`")
    from_dir = PurePosixPath(from_path).parent

    candidates: list[str] = []

    if language == "python":
        if cleaned.startswith("."):
            dots = len(cleaned) - len(cleaned.lstrip("."))
            rest = cleaned[dots:]
            base = from_dir
            for _ in range(dots - 1):
                base = base.parent
            parts = [p for p in rest.split(".") if p]
            rel_base = base.joinpath(*parts) if parts else base
            candidates.extend(
                [
                    f"{rel_base.as_posix()}.py",
                    f"{rel_base.as_posix()}/__init__.py",
                ]
            )
        else:
            mod_path = cleaned.replace(".", "/")
            candidates.extend(
                [
                    f"{mod_path}.py",
                    f"{mod_path}/__init__.py",
                    f"src/{mod_path}.py",
                    f"src/{mod_path}/__init__.py",
                ]
            )
    elif language in {"typescript", "tsx", "javascript"}:
        if cleaned.startswith("."):
            joined = PurePosixPath(*PurePosixPath(from_dir / cleaned).parts)
            # Manually normalize '..' segments in POSIX style
            norm_parts: list[str] = []
            for part in (from_dir / cleaned).parts:
                if part == ".":
                    continue
                if part == "..":
                    if norm_parts:
                        norm_parts.pop()
                else:
                    norm_parts.append(part)
            base_str = "/".join(norm_parts)
            _ = joined
            for ext in ("", ".ts", ".tsx", ".js", ".jsx", "/index.ts", "/index.tsx", "/index.js"):
                candidates.append(f"{base_str}{ext}")
    elif language == "rust":
        if cleaned.startswith("crate::"):
            mod = cleaned[len("crate::") :].split("::")[0]
            candidates.extend([f"src/{mod}.rs", f"src/{mod}/mod.rs"])
        elif cleaned.startswith("super::"):
            mod = cleaned[len("super::") :].split("::")[0]
            base = from_dir.parent
            candidates.extend(
                [f"{(base / mod).as_posix()}.rs", f"{(base / mod / 'mod.rs').as_posix()}"]
            )
    elif language == "go":
        tail = cleaned.rstrip("/").split("/")[-1]
        for kp in known_paths:
            if kp.endswith(".go") and PurePosixPath(kp).parent.name == tail:
                return kp
    elif language == "java":
        rel = cleaned.replace(".", "/") + ".java"
        for kp in known_paths:
            if kp.endswith(rel):
                return kp

    for cand in candidates:
        norm = cand
        while norm.startswith("./"):
            norm = norm[2:]
        norm = norm.lstrip("/")
        if norm in known_paths:
            return norm
    return None


def _enclosing_symbol_for_line(symbols: list[ExtractedSymbol], line: int) -> str | None:
    best: ExtractedSymbol | None = None
    for sym in symbols:
        if sym.start_line <= line <= sym.end_line and (
            best is None or (sym.end_line - sym.start_line) < (best.end_line - best.start_line)
        ):
            best = sym
    return best.qualified_name if best else None


def extract_file(
    rel_path: str,
    source_text: str,
    *,
    known_paths: set[str] | None = None,
    spec: LanguageSpec | None = None,
) -> FileExtraction:
    """Extract symbols and edges from a single source file."""
    lang_spec = spec or detect_language(rel_path)
    parser = get_parser(lang_spec)
    query = get_query(lang_spec)

    if parser is None or query is None:
        return FileExtraction(rel_path=rel_path, language=lang_spec.name, symbols=[], edges=[])

    source_bytes = source_text.encode("utf-8")
    tree = parser.parse(source_bytes)
    lines = source_text.splitlines()
    cursor = tree_sitter.QueryCursor(query)
    matches = cursor.matches(tree.root_node)

    symbols: list[ExtractedSymbol] = []
    seen_symbol_spans: set[tuple[str, int, int]] = set()
    raw_edges: list[tuple[str, str, int, str | None]] = []  # (kind, target, line, explicit_from)

    def_capture_to_kind = {
        "class.def": ("class.name", "class"),
        "interface.def": ("interface.name", "interface"),
        "type.def": ("type.name", "type"),
        "function.def": ("function.name", "function"),
        "method.def": ("method.name", "method"),
        "constant.def": ("constant.name", "constant"),
    }

    for _pattern_idx, captures in matches:
        # Handle symbol definitions
        for def_key, (name_key, default_kind) in def_capture_to_kind.items():
            if def_key not in captures:
                continue
            def_node = captures[def_key][0]
            name_nodes = captures.get(name_key) or captures.get("type.name")
            if not name_nodes:
                continue
            name = _node_text(name_nodes[0], source_bytes).strip()
            start_line = def_node.start_point.row + 1
            end_line = def_node.end_point.row + 1

            # Go struct/interface match both specific and generic type_spec; keep the more specific one
            span_key = (name, start_line, end_line)
            if span_key in seen_symbol_spans:
                continue
            seen_symbol_spans.add(span_key)

            parent_symbol = _find_enclosing_parent(def_node, source_bytes, lang_spec.name)
            kind = default_kind
            if lang_spec.name == "go" and kind == "method":
                parent_symbol = _find_go_receiver(def_node, source_bytes)
            elif kind == "function" and parent_symbol is not None:
                kind = "method"

            qualified_name = f"{parent_symbol}.{name}" if parent_symbol else name
            signature = _extract_signature(def_node, source_bytes)
            if lang_spec.name == "python":
                docstring = _extract_python_docstring(def_node, source_bytes)
            else:
                docstring = _extract_leading_comment(def_node, lines)

            sym_id = _stable_id(f"{rel_path}:{qualified_name}:{start_line}")
            symbols.append(
                ExtractedSymbol(
                    symbol_id=sym_id,
                    rel_path=rel_path,
                    language=lang_spec.name,
                    name=name,
                    qualified_name=qualified_name,
                    kind=kind,
                    signature=signature,
                    docstring=docstring,
                    parent_symbol=parent_symbol,
                    start_line=start_line,
                    end_line=end_line,
                )
            )

            # Inheritance edges
            for base_target in _extract_inheritance_targets(def_node, source_bytes, lang_spec.name):
                raw_edges.append(("inherits", base_target, start_line, qualified_name))

        # Handle imports
        if "import.target" in captures:
            for target_node in captures["import.target"]:
                target = _node_text(target_node, source_bytes).strip().strip("'\"`")
                line = target_node.start_point.row + 1
                if target:
                    raw_edges.append(("imports", target, line, None))

        # Handle re-exports
        if "export.target" in captures:
            for target_node in captures["export.target"]:
                target = _node_text(target_node, source_bytes).strip().strip("'\"`")
                line = target_node.start_point.row + 1
                if target:
                    raw_edges.append(("exports", target, line, None))

        # Handle direct calls
        if "call.target" in captures:
            for target_node in captures["call.target"]:
                target = _node_text(target_node, source_bytes).strip()
                line = target_node.start_point.row + 1
                if target:
                    raw_edges.append(("calls", target, line, None))

    symbols.sort(key=lambda s: (s.start_line, s.end_line, s.qualified_name))

    known = known_paths or set()
    edges: list[ExtractedEdge] = []
    seen_edges: set[tuple[str | None, str, str, int]] = set()

    for edge_kind, target, line, explicit_from in raw_edges:
        from_symbol = explicit_from or _enclosing_symbol_for_line(symbols, line)
        dedup_key = (from_symbol, edge_kind, target, line)
        if dedup_key in seen_edges:
            continue
        seen_edges.add(dedup_key)

        to_path = (
            resolve_import_path(rel_path, target, lang_spec.name, known)
            if edge_kind in {"imports", "exports"}
            else None
        )
        edge_id = _stable_id(f"{rel_path}:{from_symbol or ''}:{edge_kind}:{target}:{line}")
        edges.append(
            ExtractedEdge(
                edge_id=edge_id,
                from_path=rel_path,
                from_symbol=from_symbol,
                to_target=target,
                to_path=to_path,
                kind=edge_kind,
                line=line,
            )
        )

    edges.sort(key=lambda e: (e.line, e.kind, e.to_target))
    return FileExtraction(rel_path=rel_path, language=lang_spec.name, symbols=symbols, edges=edges)
