"""File system helpers."""

import fcntl
import os
import shutil
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path


def last_modified(path: str | os.PathLike[str]) -> float | None:
    """Return the modification time of ``path``, or ``None`` if it can't be read."""
    try:
        return os.stat(path).st_mtime
    except OSError:
        return None


def write_text_atomic(path: str | os.PathLike[str], text: str) -> None:
    """Replace the content of ``path`` with ``text`` atomically."""
    write_bytes_atomic(path, text.encode())


def write_bytes_atomic(path: str | os.PathLike[str], data: bytes) -> None:
    """Replace the content of ``path`` with ``data`` atomically.

    The data goes to a temporary file next to ``path`` that is renamed over it, so
    a power cut never leaves a truncated file. The mode of an existing file is kept.
    """
    target = Path(path)
    handle, temporary = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.")
    try:
        with os.fdopen(handle, "wb") as file:
            file.write(data)
        if target.exists():
            shutil.copymode(target, temporary)
        os.replace(temporary, target)
    except BaseException:
        os.remove(temporary)
        raise


@contextmanager
def try_lock(path: str | os.PathLike[str]) -> Iterator[bool]:
    """Hold the lock file ``path`` if it is free: yields whether it is held.

    ``flock`` (released when the process ends, also when it is killed); the file
    is opened read-only, so users without write access can lock it too.
    """
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(path, os.O_RDONLY | os.O_CREAT, 0o644)
    try:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
        else:
            yield True
    finally:
        os.close(descriptor)  # releases the lock
