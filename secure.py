"""Per-user Windows storage. No plaintext fallback."""

import secrets
from pathlib import Path

import win32crypt


def seal(data):
    return win32crypt.CryptProtectData(data, "DotBridge", None, None, None, 1)


def unseal(blob):
    return win32crypt.CryptUnprotectData(blob, None, None, None, 1)[1]


def token(name):
    root = Path(__file__).resolve().parent / "runtime"
    root.mkdir(exist_ok=True)
    path = root / (name + ".dpapi")
    if not path.exists():
        with path.open("xb") as f:
            f.write(seal(secrets.token_urlsafe(48).encode()))
    return unseal(path.read_bytes()).decode()
