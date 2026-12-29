"""Streaming authenticated encryption for AOP backup artifacts.

Format (binary, big-endian):
  magic          8 bytes  b"AOPBKV1\\n"
  salt          16 bytes  random HKDF salt
  chunk_size     4 bytes  plaintext chunk size used by the writer
  records        repeated:
    ct_len       4 bytes  ciphertext length (0 marks the final record)
    nonce      12 bytes  random per-record AES-GCM nonce
    ciphertext ct_len bytes (includes the 16-byte GCM tag)
  final record: ct_len=0, nonce, AES-GCM tag of empty plaintext with AAD b"end"

Each data record uses AAD b"data" + 8-byte record index, so reordering,
truncation, tampering and trailing bytes are all rejected.
"""

from __future__ import annotations

import os
import secrets
import struct
import tempfile
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

MAGIC = b"AOPBKV1\n"
SALT_LEN = 16
NONCE_LEN = 12
TAG_LEN = 16
HEADER_LEN = len(MAGIC) + SALT_LEN + 4
DEFAULT_CHUNK_SIZE = 1024 * 1024
MAX_CHUNK_SIZE = 16 * 1024 * 1024
KEY_INFO = b"aop-backup-v1"


class BackupCryptoError(RuntimeError):
    pass


def _derive_key(secret: str, salt: bytes) -> bytes:
    if not secret:
        raise BackupCryptoError("Backup encryption key is empty")
    return HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=salt,
        info=KEY_INFO,
    ).derive(secret.encode("utf-8"))


def _temp_path(output: Path) -> tuple[int, Path]:
    output.parent.mkdir(parents=True, exist_ok=True)
    handle, name = tempfile.mkstemp(prefix=f".{output.name}.", suffix=".tmp", dir=output.parent)
    return handle, Path(name)


def encrypt_file(
    source: str | os.PathLike[str],
    output: str | os.PathLike[str],
    secret: str,
    *,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
) -> None:
    if chunk_size <= 0 or chunk_size > MAX_CHUNK_SIZE:
        raise BackupCryptoError("Invalid backup encryption chunk size")
    source_path = Path(source)
    output_path = Path(output)
    salt = secrets.token_bytes(SALT_LEN)
    cipher = AESGCM(_derive_key(secret, salt))
    handle, temp_path = _temp_path(output_path)
    os.close(handle)
    try:
        with source_path.open("rb") as src, temp_path.open("wb") as dst:
            dst.write(MAGIC + salt + struct.pack(">I", chunk_size))
            index = 0
            while True:
                chunk = src.read(chunk_size)
                if not chunk:
                    break
                nonce = os.urandom(NONCE_LEN)
                aad = b"data" + struct.pack(">Q", index)
                ciphertext = cipher.encrypt(nonce, chunk, aad)
                dst.write(struct.pack(">I", len(ciphertext)) + nonce + ciphertext)
                index += 1
            nonce = os.urandom(NONCE_LEN)
            tag = cipher.encrypt(nonce, b"", b"end")
            dst.write(struct.pack(">I", 0) + nonce + tag)
        os.replace(temp_path, output_path)
    except OSError as exc:
        temp_path.unlink(missing_ok=True)
        raise BackupCryptoError(f"Unable to write encrypted backup: {exc}") from exc
    except Exception:
        temp_path.unlink(missing_ok=True)
        raise


def rotate_file(
    source: str | os.PathLike[str],
    output: str | os.PathLike[str],
    old_secret: str,
    new_secret: str,
) -> None:
    """Re-encrypt an AOP encrypted backup under a new key without plaintext on disk."""
    if old_secret == new_secret:
        raise BackupCryptoError("New backup key must differ from the old key")
    source_path = Path(source)
    output_path = Path(output)
    new_salt = secrets.token_bytes(SALT_LEN)
    new_cipher = AESGCM(_derive_key(new_secret, new_salt))
    handle, temp_path = _temp_path(output_path)
    os.close(handle)
    try:
        with source_path.open("rb") as src, temp_path.open("wb") as dst:
            header = src.read(HEADER_LEN)
            if len(header) != HEADER_LEN or not header.startswith(MAGIC):
                raise BackupCryptoError("Not an AOP encrypted backup file")
            old_salt = header[len(MAGIC) : len(MAGIC) + SALT_LEN]
            chunk_size = struct.unpack(">I", header[-4:])[0]
            if chunk_size <= 0 or chunk_size > MAX_CHUNK_SIZE:
                raise BackupCryptoError("Invalid encrypted backup chunk size")
            old_cipher = AESGCM(_derive_key(old_secret, old_salt))
            dst.write(MAGIC + new_salt + struct.pack(">I", chunk_size))
            index = 0
            while True:
                length_bytes = src.read(4)
                if len(length_bytes) != 4:
                    raise BackupCryptoError("Encrypted backup is truncated")
                ct_len = struct.unpack(">I", length_bytes)[0]
                nonce = src.read(NONCE_LEN)
                if len(nonce) != NONCE_LEN:
                    raise BackupCryptoError("Encrypted backup is truncated")
                if ct_len == 0:
                    tag = src.read(TAG_LEN)
                    if len(tag) != TAG_LEN:
                        raise BackupCryptoError("Encrypted backup is truncated")
                    try:
                        old_cipher.decrypt(nonce, tag, b"end")
                    except InvalidTag as exc:
                        raise BackupCryptoError(
                            "Encrypted backup failed authentication (wrong key or corrupted data)"
                        ) from exc
                    if src.read(1):
                        raise BackupCryptoError("Encrypted backup has unexpected trailing data")
                    break
                if ct_len < TAG_LEN or ct_len > chunk_size + TAG_LEN:
                    raise BackupCryptoError("Encrypted backup record has an invalid length")
                ciphertext = src.read(ct_len)
                if len(ciphertext) != ct_len:
                    raise BackupCryptoError("Encrypted backup is truncated")
                aad = b"data" + struct.pack(">Q", index)
                try:
                    plaintext = old_cipher.decrypt(nonce, ciphertext, aad)
                except InvalidTag as exc:
                    raise BackupCryptoError(
                        "Encrypted backup failed authentication (wrong key or corrupted data)"
                    ) from exc
                out_nonce = os.urandom(NONCE_LEN)
                out_ciphertext = new_cipher.encrypt(out_nonce, plaintext, aad)
                dst.write(struct.pack(">I", len(out_ciphertext)) + out_nonce + out_ciphertext)
                index += 1
            final_nonce = os.urandom(NONCE_LEN)
            final_tag = new_cipher.encrypt(final_nonce, b"", b"end")
            dst.write(struct.pack(">I", 0) + final_nonce + final_tag)
        os.replace(temp_path, output_path)
    except OSError as exc:
        temp_path.unlink(missing_ok=True)
        raise BackupCryptoError(f"Unable to re-encrypt backup: {exc}") from exc
    except Exception:
        temp_path.unlink(missing_ok=True)
        raise


def decrypt_file(
    source: str | os.PathLike[str],
    output: str | os.PathLike[str],
    secret: str,
) -> None:
    source_path = Path(source)
    output_path = Path(output)
    handle, temp_path = _temp_path(output_path)
    os.close(handle)
    try:
        with source_path.open("rb") as src, temp_path.open("wb") as dst:
            header = src.read(HEADER_LEN)
            if len(header) != HEADER_LEN or not header.startswith(MAGIC):
                raise BackupCryptoError("Not an AOP encrypted backup file")
            salt = header[len(MAGIC) : len(MAGIC) + SALT_LEN]
            chunk_size = struct.unpack(">I", header[-4:])[0]
            if chunk_size <= 0 or chunk_size > MAX_CHUNK_SIZE:
                raise BackupCryptoError("Invalid encrypted backup chunk size")
            cipher = AESGCM(_derive_key(secret, salt))
            index = 0
            while True:
                length_bytes = src.read(4)
                if len(length_bytes) != 4:
                    raise BackupCryptoError("Encrypted backup is truncated")
                ct_len = struct.unpack(">I", length_bytes)[0]
                nonce = src.read(NONCE_LEN)
                if len(nonce) != NONCE_LEN:
                    raise BackupCryptoError("Encrypted backup is truncated")
                if ct_len == 0:
                    tag = src.read(TAG_LEN)
                    if len(tag) != TAG_LEN:
                        raise BackupCryptoError("Encrypted backup is truncated")
                    try:
                        cipher.decrypt(nonce, tag, b"end")
                    except InvalidTag as exc:
                        raise BackupCryptoError(
                            "Encrypted backup failed authentication (wrong key or corrupted data)"
                        ) from exc
                    if src.read(1):
                        raise BackupCryptoError("Encrypted backup has unexpected trailing data")
                    break
                if ct_len < TAG_LEN or ct_len > chunk_size + TAG_LEN:
                    raise BackupCryptoError("Encrypted backup record has an invalid length")
                ciphertext = src.read(ct_len)
                if len(ciphertext) != ct_len:
                    raise BackupCryptoError("Encrypted backup is truncated")
                aad = b"data" + struct.pack(">Q", index)
                try:
                    plaintext = cipher.decrypt(nonce, ciphertext, aad)
                except InvalidTag as exc:
                    raise BackupCryptoError(
                        "Encrypted backup failed authentication (wrong key or corrupted data)"
                    ) from exc
                dst.write(plaintext)
                index += 1
        os.replace(temp_path, output_path)
    except OSError as exc:
        temp_path.unlink(missing_ok=True)
        raise BackupCryptoError(f"Unable to read encrypted backup: {exc}") from exc
    except Exception:
        temp_path.unlink(missing_ok=True)
        raise
