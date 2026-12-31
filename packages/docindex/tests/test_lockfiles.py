from pathlib import Path

from docindex.lockfiles import parse_repo_dependencies


def test_parse_uv_lock_and_other_lockfiles(tmp_path: Path) -> None:
    (tmp_path / "uv.lock").write_text(
        """
version = 1

[[package]]
name = "LanceDB"
version = "0.20.1"
source = { registry = "https://pypi.org/simple" }

[[package]]
name = "repoloop"
version = "0.1.0"
source = { editable = "packages/repoloop" }
""".strip()
        + "\n",
        encoding="utf-8",
    )
    (tmp_path / "package-lock.json").write_text(
        '{"packages": {"node_modules/typescript": {"version": "5.8.0"}}}',
        encoding="utf-8",
    )
    (tmp_path / "Cargo.lock").write_text(
        '[[package]]\nname = "serde"\nversion = "1.0.0"\n',
        encoding="utf-8",
    )
    (tmp_path / "go.mod").write_text(
        "module example.com/app\n\nrequire (\n\tgithub.com/pkg/errors v0.9.1\n)\n",
        encoding="utf-8",
    )

    deps = {(dep.ecosystem, dep.name, dep.version) for dep in parse_repo_dependencies(tmp_path)}
    assert ("pypi", "lancedb", "0.20.1") in deps
    assert ("npm", "typescript", "5.8.0") in deps
    assert ("cargo", "serde", "1.0.0") in deps
    assert ("go", "github.com/pkg/errors", "v0.9.1") in deps
