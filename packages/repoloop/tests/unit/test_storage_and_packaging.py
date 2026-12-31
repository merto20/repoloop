"""Unit tests for SQL filter escaping, adaptive ANN strategy, and safe tar packaging."""

from __future__ import annotations

import io
import tarfile
from pathlib import Path

import pytest
import zstandard as zstd

from repoloop.storage.indexing import select_ann_strategy
from repoloop.storage.query import build_filter_expression
from repoloop.storage.schemas import escape_like_prefix, escape_sql_literal
from repoloop.sync.tar_packager import (
    PackagingError,
    PathTraversalError,
    extract_snapshot_archive,
    package_lance_dir,
)


def test_sql_escaping_special_characters() -> None:
    assert escape_sql_literal("o'reilly") == "'o''reilly'"
    assert escape_like_prefix("src/a_b%c'd/") == r"'src/a\_b\%c''d/%'"
    pred = build_filter_expression(path_prefix="src/auth/", language="Python", kind="method")
    assert pred == "rel_path LIKE 'src/auth/%' AND language = 'python' AND kind = 'method'"


def test_adaptive_ann_thresholds() -> None:
    assert select_ann_strategy(0, 384).kind == "flat"
    assert select_ann_strategy(4_999, 384).kind == "flat"

    mid = select_ann_strategy(25_000, 384)
    assert mid.kind == "IVF_HNSW_SQ"
    assert mid.num_partitions == 158

    large = select_ann_strategy(150_000, 384)
    assert large.kind == "IVF_PQ"
    assert large.num_partitions == 387
    assert large.num_sub_vectors == 24
    assert 384 % (large.num_sub_vectors or 1) == 0


def test_deterministic_tar_packaging_and_checksum_verification(tmp_path: Path) -> None:
    src_dir = tmp_path / "sample.lance"
    (src_dir / "nested").mkdir(parents=True)
    (src_dir / "a.txt").write_text("alpha", encoding="utf-8")
    (src_dir / "nested" / "b.txt").write_text("beta", encoding="utf-8")

    out1 = tmp_path / "snap1.lance.tar.zst"
    out2 = tmp_path / "snap2.lance.tar.zst"
    pkg1 = package_lance_dir(src_dir, out1)
    pkg2 = package_lance_dir(src_dir, out2)

    assert pkg1.uncompressed_sha256 == pkg2.uncompressed_sha256
    assert pkg1.compressed_sha256 == pkg2.compressed_sha256

    dest = tmp_path / "extracted"
    extract_snapshot_archive(
        out1,
        dest,
        expected_compressed_sha256=pkg1.compressed_sha256,
        expected_uncompressed_sha256=pkg1.uncompressed_sha256,
    )
    assert (dest / "a.txt").read_text(encoding="utf-8") == "alpha"
    assert (dest / "nested" / "b.txt").read_text(encoding="utf-8") == "beta"

    with pytest.raises(PackagingError, match="Compressed SHA-256 mismatch"):
        extract_snapshot_archive(out1, tmp_path / "bad", expected_compressed_sha256="0" * 64)


@pytest.mark.parametrize(
    "bad_name,is_symlink",
    [
        ("../escape.txt", False),
        ("/etc/passwd", False),
        ("sub/../../escape.txt", False),
        ("link_escape", True),
    ],
)
def test_tar_path_traversal_and_symlink_rejection(
    tmp_path: Path,
    bad_name: str,
    is_symlink: bool,
) -> None:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tf:
        info = tarfile.TarInfo(name=bad_name)
        if is_symlink:
            info.type = tarfile.SYMTYPE
            info.linkname = "/etc/passwd"
            tf.addfile(info)
        else:
            payload = b"evil"
            info.size = len(payload)
            tf.addfile(info, io.BytesIO(payload))

    archive = tmp_path / "evil.lance.tar.zst"
    archive.write_bytes(zstd.ZstdCompressor().compress(buf.getvalue()))

    with pytest.raises(PathTraversalError):
        extract_snapshot_archive(archive, tmp_path / "out")
