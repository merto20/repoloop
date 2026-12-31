"""Deterministic tar + zstd packaging, SHA-256 verification, safe extraction, and age encryption."""

from __future__ import annotations

import hashlib
import io
import os
import shutil
import subprocess
import tarfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

import zstandard as zstd


class PackagingError(RuntimeError):
    """Raised on archive creation, checksum verification, encryption, or extraction failure."""


class PathTraversalError(PackagingError):
    """Raised when a tar archive contains an unsafe or escaping path."""


@dataclass(frozen=True)
class PackagedArtifact:
    """Result of packaging a LanceDB directory into a compressed (and optionally encrypted) archive."""

    output_path: Path
    encrypted: bool
    compressed_bytes: int
    uncompressed_bytes: int
    compressed_sha256: str
    uncompressed_sha256: str


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


def _encrypt_with_age(src: Path, dst: Path, recipients: list[str]) -> None:
    if not recipients:
        raise PackagingError("age encryption enabled but no recipients were configured.")
    age_bin = shutil.which("age")
    if age_bin is None:
        raise PackagingError("`age` binary not found in PATH; install age or disable encryption.")
    cmd = [age_bin, "-e"]
    for recipient in recipients:
        cmd.extend(["-r", recipient])
    cmd.extend(["-o", str(dst), str(src)])
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise PackagingError(f"age encryption failed: {proc.stderr.strip()}")


def _decrypt_with_age(src: Path, dst: Path, identity_file: str | None) -> None:
    if not identity_file:
        raise PackagingError(
            "Encrypted snapshot requires `encryption.age_identity_file` or REPOLOOP_AGE_IDENTITY_FILE."
        )
    age_bin = shutil.which("age")
    if age_bin is None:
        raise PackagingError("`age` binary not found in PATH; install age to decrypt snapshots.")
    cmd = [age_bin, "-d", "-i", str(Path(identity_file).expanduser()), "-o", str(dst), str(src)]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise PackagingError(f"age decryption failed: {proc.stderr.strip()}")


def _deterministic_tar_bytes(source_dir: Path) -> bytes:
    """Create a deterministic tar byte stream from `source_dir` (sorted paths, zeroed metadata)."""
    root = source_dir.resolve()
    if not root.is_dir():
        raise PackagingError(f"Source directory does not exist: {root}")

    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.PAX_FORMAT) as tf:
        all_entries: list[Path] = []
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames.sort()
            filenames.sort()
            cur = Path(dirpath)
            for d in dirnames:
                all_entries.append(cur / d)
            for f in filenames:
                all_entries.append(cur / f)

        all_entries.sort(key=lambda p: p.relative_to(root).as_posix())
        for entry in all_entries:
            rel = entry.relative_to(root).as_posix()
            info = tf.gettarinfo(str(entry), arcname=rel)
            info.uid = 0
            info.gid = 0
            info.uname = ""
            info.gname = ""
            info.mtime = 0
            if entry.is_file():
                with entry.open("rb") as fh:
                    tf.addfile(info, fh)
            elif entry.is_dir():
                tf.addfile(info)

    return buf.getvalue()


def package_lance_dir(
    lance_dir: Path,
    output_path: Path,
    *,
    compression_level: int = 6,
    encrypt: bool = False,
    age_recipients: list[str] | None = None,
) -> PackagedArtifact:
    """Package a compacted LanceDB directory into deterministic `.lance.tar.zst` (or `.age`)."""
    tar_bytes = _deterministic_tar_bytes(lance_dir)
    uncompressed_bytes = len(tar_bytes)
    uncompressed_sha256 = hashlib.sha256(tar_bytes).hexdigest()

    output_path.parent.mkdir(parents=True, exist_ok=True)
    compressor = zstd.ZstdCompressor(level=compression_level)
    compressed_bytes_data = compressor.compress(tar_bytes)

    if encrypt:
        tmp_zst = output_path.with_suffix(output_path.suffix + ".tmp.zst")
        try:
            tmp_zst.write_bytes(compressed_bytes_data)
            _encrypt_with_age(tmp_zst, output_path, age_recipients or [])
        finally:
            tmp_zst.unlink(missing_ok=True)
    else:
        output_path.write_bytes(compressed_bytes_data)

    compressed_sha256 = sha256_file(output_path)
    compressed_bytes = output_path.stat().st_size

    return PackagedArtifact(
        output_path=output_path,
        encrypted=encrypt,
        compressed_bytes=compressed_bytes,
        uncompressed_bytes=uncompressed_bytes,
        compressed_sha256=compressed_sha256,
        uncompressed_sha256=uncompressed_sha256,
    )


def validate_tar_member(member: tarfile.TarInfo, dest_dir: Path) -> Path:
    """Reject path traversal (`..`), absolute paths, symlinks/hardlinks, and device nodes."""
    name = member.name.replace("\\", "/")
    if not name or name.startswith("/") or name.startswith("~"):
        raise PathTraversalError(f"Unsafe absolute or empty tar member path: {member.name!r}")

    posix = PurePosixPath(name)
    if any(part == ".." for part in posix.parts):
        raise PathTraversalError(f"Tar member escapes destination via '..': {member.name!r}")

    if member.issym() or member.islnk():
        raise PathTraversalError(
            f"Symlink/hardlink member rejected in snapshot archive: {member.name!r}"
        )
    if not (member.isfile() or member.isdir()):
        raise PathTraversalError(f"Special tar member type rejected: {member.name!r}")

    dest_resolved = dest_dir.resolve()
    target = (dest_resolved / posix.as_posix()).resolve()
    try:
        target.relative_to(dest_resolved)
    except ValueError as exc:
        raise PathTraversalError(
            f"Tar member resolves outside destination directory: {member.name!r}"
        ) from exc
    return target


def extract_snapshot_archive(
    archive_path: Path,
    dest_dir: Path,
    *,
    expected_compressed_sha256: str | None = None,
    expected_uncompressed_sha256: str | None = None,
    encrypted: bool = False,
    age_identity_file: str | None = None,
) -> Path:
    """Verify checksums, optionally decrypt, safely validate all tar members, and extract."""
    if not archive_path.is_file():
        raise PackagingError(f"Archive not found: {archive_path}")

    if expected_compressed_sha256:
        actual_comp = sha256_file(archive_path)
        if actual_comp != expected_compressed_sha256:
            raise PackagingError(
                f"Compressed SHA-256 mismatch: expected {expected_compressed_sha256}, got {actual_comp}"
            )

    zst_source = archive_path
    tmp_decrypted: Path | None = None
    try:
        if encrypted:
            tmp_decrypted = archive_path.with_suffix(archive_path.suffix + ".dec.zst")
            _decrypt_with_age(archive_path, tmp_decrypted, age_identity_file)
            zst_source = tmp_decrypted

        decompressor = zstd.ZstdDecompressor()
        with zst_source.open("rb") as fh:
            tar_bytes = decompressor.decompress(fh.read())
    finally:
        if tmp_decrypted is not None:
            tmp_decrypted.unlink(missing_ok=True)

    if expected_uncompressed_sha256:
        actual_uncomp = hashlib.sha256(tar_bytes).hexdigest()
        if actual_uncomp != expected_uncompressed_sha256:
            raise PackagingError(
                f"Uncompressed SHA-256 mismatch: expected {expected_uncompressed_sha256}, got {actual_uncomp}"
            )

    dest_dir.mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(tar_bytes), mode="r:") as tf:
        members = tf.getmembers()
        validated: list[tuple[tarfile.TarInfo, Path]] = [
            (m, validate_tar_member(m, dest_dir)) for m in members
        ]
        for member, target in validated:
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
            elif member.isfile():
                target.parent.mkdir(parents=True, exist_ok=True)
                extracted = tf.extractfile(member)
                if extracted is None:
                    raise PackagingError(f"Failed to read tar member: {member.name}")
                with target.open("wb") as out_fh:
                    shutil.copyfileobj(extracted, out_fh)

    return dest_dir
