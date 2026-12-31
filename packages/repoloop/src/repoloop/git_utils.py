"""Git repository introspection utilities."""

from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path


class GitError(RuntimeError):
    """Raised when a git invocation fails."""


@dataclass(frozen=True)
class GitRepoInfo:
    """Snapshot of local git repository identity and state."""

    root: Path
    repo_id: str
    repo_url: str
    commit_sha: str
    branch: str


@dataclass(frozen=True)
class DirtyStatus:
    """Working tree modifications relative to HEAD."""

    modified: frozenset[str]
    untracked: frozenset[str]
    deleted: frozenset[str]

    @property
    def all_dirty(self) -> frozenset[str]:
        return self.modified | self.untracked | self.deleted

    @property
    def is_dirty(self) -> bool:
        return bool(self.modified or self.untracked or self.deleted)


def _run_git(args: list[str], cwd: Path, *, check: bool = True) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        ["git", "--no-pager", *args],
        cwd=str(cwd),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=False,
    )
    if check and proc.returncode != 0:
        raise GitError(f"git {' '.join(args)} failed: {proc.stderr.strip()}")
    return proc


def find_repo_root(start: Path | None = None) -> Path:
    """Resolve the git repository root from the given path or cwd."""
    cwd = (start or Path.cwd()).resolve()
    if cwd.is_file():
        cwd = cwd.parent
    proc = _run_git(["rev-parse", "--show-toplevel"], cwd=cwd, check=False)
    if proc.returncode != 0:
        return cwd
    return Path(proc.stdout.strip()).resolve()


def canonical_repo_id(repo_url: str, root: Path) -> str:
    """Derive a stable, filesystem-safe repo_id from remote URL or directory name."""
    if repo_url:
        cleaned = repo_url.strip()
        cleaned = re.sub(r"\.git$", "", cleaned)
        # SSH format: git@github.com:org/repo
        ssh_match = re.match(r"^[^@]+@([^:]+):(.+)$", cleaned)
        if ssh_match:
            slug = ssh_match.group(2)
        else:
            # HTTPS / file / ssh:// URL
            slug = re.sub(r"^[a-zA-Z0-9+.-]+://[^/]+/", "", cleaned)
        slug = slug.strip("/")
        slug = re.sub(r"[^A-Za-z0-9._-]+", "-", slug)
        if slug:
            return slug
    fallback = re.sub(r"[^A-Za-z0-9._-]+", "-", root.name).strip("-")
    return fallback or "repo"


def get_repo_info(start: Path | None = None, repo_id_override: str | None = None) -> GitRepoInfo:
    """Collect root, canonical repo_id, remote URL, HEAD SHA, and branch."""
    root = find_repo_root(start)
    remote_proc = _run_git(["config", "--get", "remote.origin.url"], cwd=root, check=False)
    repo_url = remote_proc.stdout.strip() if remote_proc.returncode == 0 else ""

    head_proc = _run_git(["rev-parse", "HEAD"], cwd=root, check=False)
    commit_sha = head_proc.stdout.strip() if head_proc.returncode == 0 else "uncommitted"

    branch_proc = _run_git(["rev-parse", "--abbrev-ref", "HEAD"], cwd=root, check=False)
    branch = branch_proc.stdout.strip() if branch_proc.returncode == 0 else "detached"

    repo_id = repo_id_override or canonical_repo_id(repo_url, root)
    return GitRepoInfo(
        root=root,
        repo_id=repo_id,
        repo_url=repo_url,
        commit_sha=commit_sha,
        branch=branch,
    )


def get_dirty_status(repo_root: Path) -> DirtyStatus:
    """Return POSIX repo-relative paths for modified, untracked, and deleted files."""
    proc = _run_git(["status", "--porcelain", "-z", "-uall"], cwd=repo_root, check=False)
    if proc.returncode != 0:
        return DirtyStatus(frozenset(), frozenset(), frozenset())

    modified: set[str] = set()
    untracked: set[str] = set()
    deleted: set[str] = set()

    entries = proc.stdout.split("\0")
    i = 0
    while i < len(entries):
        entry = entries[i]
        i += 1
        if len(entry) < 4:
            continue
        status_xy = entry[:2]
        path_str = entry[3:].replace("\\", "/")
        # Renames/copies emit an extra NUL-separated original path
        if status_xy[0] in {"R", "C"} and i < len(entries):
            orig = entries[i].replace("\\", "/")
            i += 1
            deleted.add(orig)
            modified.add(path_str)
            continue
        if status_xy == "??":
            untracked.add(path_str)
        elif "D" in status_xy:
            deleted.add(path_str)
        else:
            modified.add(path_str)

    return DirtyStatus(
        modified=frozenset(modified),
        untracked=frozenset(untracked),
        deleted=frozenset(deleted),
    )


def get_status_snapshot(repo_root: Path) -> tuple[str, str, DirtyStatus] | None:
    """Return `(commit_sha, branch, dirty_status)` in one `git status --porcelain=v2` call."""
    proc = _run_git(
        ["status", "--porcelain=v2", "--branch", "-z", "-uall"], cwd=repo_root, check=False
    )
    if proc.returncode != 0:
        return None

    commit_sha = "uncommitted"
    branch = "detached"
    modified: set[str] = set()
    untracked: set[str] = set()
    deleted: set[str] = set()

    entries = proc.stdout.split("\0")
    i = 0
    while i < len(entries):
        entry = entries[i]
        i += 1
        if not entry:
            continue
        if entry.startswith("# branch.oid "):
            oid = entry[len("# branch.oid ") :].strip()
            commit_sha = "uncommitted" if oid == "(initial)" else oid
        elif entry.startswith("# branch.head "):
            head = entry[len("# branch.head ") :].strip()
            branch = "detached" if head == "(detached)" else head
        elif entry.startswith("? "):
            untracked.add(entry[2:].replace("\\", "/"))
        elif entry.startswith("1 "):
            parts = entry.split(" ", 8)
            if len(parts) == 9:
                xy, path_str = parts[1], parts[8].replace("\\", "/")
                if "D" in xy:
                    deleted.add(path_str)
                else:
                    modified.add(path_str)
        elif entry.startswith("2 "):
            parts = entry.split(" ", 9)
            orig = entries[i].replace("\\", "/") if i < len(entries) else ""
            if i < len(entries):
                i += 1
            if len(parts) == 10:
                path_str = parts[9].replace("\\", "/")
                if orig:
                    deleted.add(orig)
                modified.add(path_str)
        elif entry.startswith("u "):
            parts = entry.split(" ", 10)
            if len(parts) == 11:
                modified.add(parts[10].replace("\\", "/"))

    return (
        commit_sha,
        branch,
        DirtyStatus(
            modified=frozenset(modified),
            untracked=frozenset(untracked),
            deleted=frozenset(deleted),
        ),
    )


def get_commit_distance(
    repo_root: Path, base_sha: str, target: str = "HEAD"
) -> tuple[int, int] | None:
    """Return (ahead, behind) commit counts for target relative to base_sha, or None if unreachable."""
    if not base_sha or base_sha == "uncommitted":
        return None
    proc = _run_git(
        ["rev-list", "--left-right", "--count", f"{base_sha}...{target}"],
        cwd=repo_root,
        check=False,
    )
    if proc.returncode != 0:
        return None
    parts = proc.stdout.strip().split()
    if len(parts) != 2:
        return None
    try:
        behind = int(parts[0])
        ahead = int(parts[1])
    except ValueError:
        return None
    return (ahead, behind)


def read_git_blob(repo_root: Path, commit_sha: str, rel_path: str, size: int) -> bytes | None:
    """Read a file's raw bytes at `commit_sha`, only if its size equals `size`."""
    if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", commit_sha):
        return None
    spec = f"{commit_sha}:{rel_path}"

    def _cat_file(flag: str) -> bytes | None:
        try:
            proc = subprocess.run(
                ["git", "--no-pager", "cat-file", flag, spec],
                cwd=str(repo_root),
                stdin=subprocess.DEVNULL,
                capture_output=True,
                check=False,
                timeout=10,
                env={**os.environ, "GIT_NO_LAZY_FETCH": "1"},
            )
        except (OSError, subprocess.TimeoutExpired):
            return None
        return proc.stdout if proc.returncode == 0 else None

    if (_cat_file("-s") or b"").strip() != str(size).encode():
        return None
    return _cat_file("blob")


def list_git_files(repo_root: Path, *, include_untracked: bool = False) -> list[str] | None:
    """List repo-relative POSIX paths using git ls-files (respects .gitignore).

    Returns None if the directory is not a git repository.
    """
    check_proc = _run_git(["rev-parse", "--is-inside-work-tree"], cwd=repo_root, check=False)
    if check_proc.returncode != 0:
        return None

    args = ["ls-files", "-z", "--cached"]
    if include_untracked:
        args.extend(["--others", "--exclude-standard"])
    proc = _run_git(args, cwd=repo_root, check=False)
    if proc.returncode != 0:
        return None
    raw_items = [p for p in proc.stdout.split("\0") if p]
    return sorted({p.replace("\\", "/") for p in raw_items})
