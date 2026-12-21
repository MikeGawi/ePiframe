"""Encryption of a backup with a password: AES-256-GCM (a changed file is noticed)
with a key made by scrypt. The file is ``MAGIC``, the salt, the nonce, the data."""

import os

from epiframe.backup import BackupError

MAGIC = b"ePiframe encrypted backup 1\n"
SALT = 16  # bytes
NONCE = 12
KEY = 32
COST = 2**15  # scrypt: 32 MiB of memory, as the passwords of the WebUI users


class PasswordNeeded(BackupError):
    """The backup is encrypted and no password was given."""


def encrypted(data: bytes) -> bool:
    return data.startswith(MAGIC)


def _key(password: str, salt: bytes) -> bytes:
    # loaded when needed: the other commands start faster on a Pi Zero
    from cryptography.hazmat.primitives.kdf.scrypt import Scrypt  # noqa: PLC0415

    return Scrypt(salt=salt, length=KEY, n=COST, r=8, p=1).derive(password.encode())


def encrypt(data: bytes, password: str) -> bytes:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM  # noqa: PLC0415

    salt, nonce = os.urandom(SALT), os.urandom(NONCE)
    sealed = AESGCM(_key(password, salt)).encrypt(nonce, data, MAGIC)
    return MAGIC + salt + nonce + sealed


def decrypt(data: bytes, password: str) -> bytes:
    """The data of an encrypted backup, as it is when it isn't encrypted."""
    if not encrypted(data):
        return data
    if not password:
        raise PasswordNeeded("The backup is encrypted: its password is needed")
    from cryptography.exceptions import InvalidTag  # noqa: PLC0415
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM  # noqa: PLC0415

    start = len(MAGIC)
    salt = data[start : start + SALT]
    nonce = data[start + SALT : start + SALT + NONCE]
    sealed = data[start + SALT + NONCE :]
    try:
        return AESGCM(_key(password, salt)).decrypt(nonce, sealed, MAGIC)
    except (InvalidTag, ValueError):
        raise BackupError("Wrong password, or the backup is damaged") from None
