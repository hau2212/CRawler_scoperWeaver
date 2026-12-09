"""Private session key files; never include keys in config JSON or manifests."""
import os
import re
import secrets
import stat
from pathlib import Path


def key_path(directory, session_id):
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", session_id):
        raise ValueError("invalid session identifier")
    directory = Path(directory)
    info = directory.lstat()
    if not stat.S_ISDIR(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o700:
        raise ValueError("unsafe private key directory")
    return directory / (session_id + ".key")


def write_key(directory, session_id, key):
    if not isinstance(key, bytes) or len(key) != 32:
        raise ValueError("invalid key length")
    path = key_path(directory, session_id)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(key)
            out.flush()
            os.fsync(out.fileno())
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return path


def generate_key(directory, session_id):
    return write_key(directory, session_id, secrets.token_bytes(32))


def read_key(directory, session_id):
    path = key_path(directory, session_id)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as source:
        info = os.fstat(source.fileno())
        if (not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o600
                or info.st_nlink != 1 or info.st_size != 32):
            raise ValueError("unsafe private key file")
        key = source.read(33)
    if len(key) != 32:
        raise ValueError("invalid private key length")
    return key
