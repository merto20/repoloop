"""Unit tests for config precedence, git utils, and secret-safe file discovery."""

from __future__ import annotations

import subprocess
from pathlib import Path

from repoloop.config import DiscoveryConfig, load_config
from repoloop.discovery import discover_files
from repoloop.git_utils import canonical_repo_id


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def test_config_precedence(tmp_path: Path) -> None:
    user_cfg = tmp_path / "user.toml"
    user_cfg.write_text(
        'mode = "snapshot"\n[embeddings]\nmodel = "user-model"\ndims = 128\n',
        encoding="utf-8",
    )
    repo_dir = tmp_path / "repo"
    repo_dir.mkdir()
    (repo_dir / ".repoloop.toml").write_text(
        'repo_id = "my-repo"\n[embeddings]\nmodel = "repo-model"\n',
        encoding="utf-8",
    )

    cfg = load_config(
        repo_dir,
        user_config_file=user_cfg,
        env={
            "REPOLOOP_EMBEDDING_MODEL": "env-model",
            "REPOLOOP_STORAGE_URI": "s3://bucket/prefix",
            "REPOLOOP_STORAGE_OPT_AWS_ENDPOINT": "http://localhost:9000",
        },
        cli_overrides={"mode": "direct"},
    )
    assert cfg.repo_id == "my-repo"
    assert cfg.mode == "direct"
    assert cfg.embeddings.model == "env-model"
    assert cfg.embeddings.dims == 128
    assert cfg.storage.uri == "s3://bucket/prefix"
    assert cfg.storage.resolved_storage_options()["aws_endpoint"] == "http://localhost:9000"


def test_canonical_repo_id_formats(tmp_path: Path) -> None:
    assert canonical_repo_id("git@github.com:acme/repoloop.git", tmp_path) == "acme-repoloop"
    assert canonical_repo_id("https://github.com/acme/repoloop.git", tmp_path) == "acme-repoloop"
    assert canonical_repo_id("", tmp_path) == tmp_path.name


def test_discovery_excludes_secrets_gitignore_binaries_and_oversized(tmp_path: Path) -> None:
    _git(tmp_path, "init", "-b", "main")
    _git(tmp_path, "config", "user.email", "test@example.com")
    _git(tmp_path, "config", "user.name", "Tester")

    (tmp_path / ".gitignore").write_text("ignored.py\nbuild_out/\n", encoding="utf-8")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.py").write_text("def run():\n    return 42\n", encoding="utf-8")
    (tmp_path / "ignored.py").write_text("x = 1\n", encoding="utf-8")

    # Mandatory security denylist files (even if tracked!)
    (tmp_path / ".env").write_text("API_KEY=supersecret\n", encoding="utf-8")
    (tmp_path / ".env.production").write_text("DB_PASS=secret\n", encoding="utf-8")
    (tmp_path / "private.pem").write_text("-----BEGIN PRIVATE KEY-----\n", encoding="utf-8")
    (tmp_path / "server.key").write_text("keydata\n", encoding="utf-8")
    (tmp_path / "id_rsa").write_text("sshkey\n", encoding="utf-8")
    (tmp_path / "my_secret_tokens.txt").write_text("tok=123\n", encoding="utf-8")
    (tmp_path / "credentials.json").write_text('{"key": "val"}\n', encoding="utf-8")
    (tmp_path / "package-lock.json").write_text('{"lockfileVersion": 3}\n', encoding="utf-8")
    (tmp_path / "app.min.js").write_text("var a=1;\n", encoding="utf-8")

    # Binary and oversized files
    (tmp_path / "logo.bin").write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00IHDR")
    (tmp_path / "huge.py").write_text("a = 1\n" * 5000, encoding="utf-8")

    _git(
        tmp_path,
        "add",
        "-f",
        ".gitignore",
        "src/app.py",
        ".env",
        ".env.production",
        "private.pem",
        "server.key",
        "id_rsa",
        "my_secret_tokens.txt",
        "credentials.json",
        "package-lock.json",
        "app.min.js",
        "logo.bin",
        "huge.py",
    )
    _git(tmp_path, "commit", "-m", "initial")

    res = discover_files(tmp_path, DiscoveryConfig(max_file_bytes=4096))
    included = {f.rel_path for f in res.files}
    excluded_reasons = {e.rel_path: e.reason for e in res.excluded}

    assert included == {".gitignore", "src/app.py"}
    assert "ignored.py" not in included
    for secret in (
        ".env",
        ".env.production",
        "private.pem",
        "server.key",
        "id_rsa",
        "my_secret_tokens.txt",
        "credentials.json",
        "package-lock.json",
        "app.min.js",
    ):
        assert secret not in included
        assert excluded_reasons[secret] == "denylist"
    assert excluded_reasons["logo.bin"] == "binary"
    assert excluded_reasons["huge.py"] == "exceeds_max_file_bytes"
