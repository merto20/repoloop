"""Parse lockfiles to recover exact dependency versions."""

from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path

from docindex.models import Dependency

_PY_REQ_RE = re.compile(
    r"^\s*([A-Za-z0-9_.-]+)\s*(?:\[[^\]]+\])?\s*(?:==|===)\s*([A-Za-z0-9_.+-]+)"
)
_GO_REQ_RE = re.compile(r"^\s*([^\s]+)\s+(v[^\s]+)")
_CARGO_NAME_RE = re.compile(r'^name\s*=\s*"([^"]+)"')
_CARGO_VERSION_RE = re.compile(r'^version\s*=\s*"([^"]+)"')


def parse_repo_dependencies(repo: Path) -> list[Dependency]:
    found: dict[tuple[str, str], Dependency] = {}
    for dep in (
        *_parse_uv_lock(repo / "uv.lock"),
        *_parse_pyproject(repo / "pyproject.toml"),
        *_parse_package_lock(repo / "package-lock.json"),
        *_parse_cargo_lock(repo / "Cargo.lock"),
        *_parse_go_mod(repo / "go.mod"),
    ):
        found[(dep.ecosystem, dep.name.lower())] = dep
    return sorted(found.values(), key=lambda item: (item.ecosystem, item.name.lower()))


def _parse_uv_lock(path: Path) -> list[Dependency]:
    if not path.is_file():
        return []
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    deps: list[Dependency] = []
    for package in data.get("package", []):
        name = str(package.get("name") or "").strip()
        version = str(package.get("version") or "").strip()
        source = package.get("source") or {}
        if not name or not version:
            continue
        if isinstance(source, dict) and source.get("virtual"):
            continue
        if isinstance(source, dict) and source.get("editable"):
            continue
        deps.append(Dependency("pypi", _normalize_pypi(name), version))
    return deps


def _parse_pyproject(path: Path) -> list[Dependency]:
    if not path.is_file():
        return []
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    project = data.get("project") or {}
    raw_deps = list(project.get("dependencies") or [])
    optional = project.get("optional-dependencies") or {}
    if isinstance(optional, dict):
        for values in optional.values():
            raw_deps.extend(values or [])
    deps: list[Dependency] = []
    for item in raw_deps:
        match = _PY_REQ_RE.match(str(item))
        if match:
            deps.append(Dependency("pypi", _normalize_pypi(match.group(1)), match.group(2)))
    return deps


def _parse_package_lock(path: Path) -> list[Dependency]:
    if not path.is_file():
        return []
    data = json.loads(path.read_text(encoding="utf-8"))
    deps: list[Dependency] = []
    packages = data.get("packages") or {}
    if isinstance(packages, dict):
        for key, meta in packages.items():
            if not key.startswith("node_modules/") or not isinstance(meta, dict):
                continue
            name = key.split("node_modules/")[-1]
            version = str(meta.get("version") or "").strip()
            if name and version:
                deps.append(Dependency("npm", name, version))
        return deps
    legacy = data.get("dependencies") or {}
    if isinstance(legacy, dict):
        for name, meta in legacy.items():
            version = str((meta or {}).get("version") or "").strip()
            if name and version:
                deps.append(Dependency("npm", name, version))
    return deps


def _parse_cargo_lock(path: Path) -> list[Dependency]:
    if not path.is_file():
        return []
    deps: list[Dependency] = []
    name = ""
    version = ""
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if line == "[[package]]":
            if name and version:
                deps.append(Dependency("cargo", name, version))
            name = ""
            version = ""
            continue
        name_match = _CARGO_NAME_RE.match(line)
        if name_match:
            name = name_match.group(1)
            continue
        version_match = _CARGO_VERSION_RE.match(line)
        if version_match:
            version = version_match.group(1)
    if name and version:
        deps.append(Dependency("cargo", name, version))
    return deps


def _parse_go_mod(path: Path) -> list[Dependency]:
    if not path.is_file():
        return []
    deps: list[Dependency] = []
    in_require = False
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if line.startswith("require ("):
            in_require = True
            continue
        if in_require and line == ")":
            in_require = False
            continue
        target = line[8:].strip() if line.startswith("require ") else line
        if not in_require and not line.startswith("require "):
            continue
        match = _GO_REQ_RE.match(target)
        if match:
            deps.append(Dependency("go", match.group(1), match.group(2)))
    return deps


def _normalize_pypi(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()
