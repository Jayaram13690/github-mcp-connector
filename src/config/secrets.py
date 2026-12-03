"""Secret handling helpers: HKDF subkeys and safe private-key file loading.

Nothing here logs or returns key material in error messages.
"""

from __future__ import annotations

import base64
import os
import stat
from pathlib import Path

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives.serialization import load_pem_private_key

MIN_MASTER_KEY_CHARS = 32
_MAX_KEY_FILE_BYTES = 16 * 1024


def derive_key(master: str, purpose: str, length: int = 32) -> bytes:
    """HKDF-SHA256 subkey for one purpose. Different purposes give unrelated keys.

    No salt: the master key is high-entropy random (not a password), which is the case HKDF
    without a salt is designed for.
    """
    return HKDF(
        algorithm=hashes.SHA256(), length=length, salt=None, info=f"github-mcp:{purpose}".encode()
    ).derive(master.encode())


def derived_jwt_signing_key(master: str) -> str:
    return base64.urlsafe_b64encode(derive_key(master, "oauth-jwt")).decode()


def derived_fernet_key(master: str) -> str:
    return base64.urlsafe_b64encode(derive_key(master, "storage-fernet")).decode()


def normalize_pem(text: str) -> str:
    """Env files carry a PEM on one line with literal backslash-n sequences; restore real newlines."""
    return text.replace("\\n", "\n").strip() + "\n"


def parse_rsa_private_key(pem: str) -> rsa.RSAPrivateKey:
    """Parse an unencrypted RSA private key PEM (what GitHub issues). Raises ValueError without leaking content."""
    try:
        key = load_pem_private_key(normalize_pem(pem).encode(), password=None)
    except (ValueError, TypeError):
        raise ValueError("not a valid unencrypted PEM private key") from None
    if not isinstance(key, rsa.RSAPrivateKey):
        raise ValueError("not an RSA private key (GitHub App keys are RSA)")
    return key


def key_file_is_too_open(mode: int) -> bool:
    """True when group or others can read/write the file (POSIX permission bits)."""
    return bool(mode & (stat.S_IRWXG | stat.S_IRWXO))


def read_private_key_file(path: str, *, check_permissions: bool = os.name != "nt") -> str:
    """Read a PEM file and return it normalized. Raises ValueError with a safe message."""
    file = Path(path).expanduser()
    if not file.is_file():
        raise ValueError(f"GITHUB_APP_PRIVATE_KEY_FILE does not point to a file: {file}")
    info = file.stat()
    if info.st_size == 0 or info.st_size > _MAX_KEY_FILE_BYTES:
        raise ValueError("GITHUB_APP_PRIVATE_KEY_FILE has an implausible size for a private key")
    if check_permissions and key_file_is_too_open(info.st_mode):
        raise ValueError(
            f"GITHUB_APP_PRIVATE_KEY_FILE {file} is readable by group/others; run: chmod 600 {file}"
        )
    pem = file.read_text(encoding="utf-8")
    parse_rsa_private_key(pem)  # validate now so a bad file stops startup, not the first agent call
    return normalize_pem(pem)
