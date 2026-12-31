"""
Storage for the password and the cookies in the system's keychain.

That is the Keychain on macOS, the Credential Manager on Windows, and the
Secret Service or KWallet on a Linux desktop. The entries are named after the
account, so that all folders with the same account share one login.
"""

import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import click
from filelock import FileLock

SERVICE = "lahella-cli"
LOCK_FILE = Path(click.get_app_dir("lahella-cli")) / "keychain.lock"

# Windows allows 2560 bytes for an entry, and keyring needs two for a character.
MAX_LENGTH = 1200 if sys.platform == "win32" else None


class CredentialError(Exception):
    """The keychain is missing, or it refused a request."""


def check_keychain() -> None:
    """Raise CredentialError if this system has no keychain."""
    _keyring()


def load(name: str) -> str | None:
    """Get a secret, or None if there is none."""

    def get(keyring: Any) -> str | None:
        return "".join(_parts(keyring, name)) or None

    return _locked("read", get)


def save(name: str, secret: str) -> None:
    def put(keyring: Any) -> None:
        n_old = len(_parts(keyring, name))
        size = MAX_LENGTH or len(secret)
        parts = [secret[i : i + size] for i in range(0, len(secret), size)]
        for i, part in enumerate(parts):
            keyring.set_password(SERVICE, _entry(name, i), part)
        for i in range(len(parts), n_old):
            keyring.delete_password(SERVICE, _entry(name, i))

    _locked("save to", put)


def delete(name: str) -> bool:
    """Forget a secret; returns whether there was one."""

    def remove(keyring: Any) -> bool:
        n_old = len(_parts(keyring, name))
        for i in reversed(range(n_old)):
            keyring.delete_password(SERVICE, _entry(name, i))
        return n_old > 0

    return _locked("delete from", remove)


def _entry(name: str, i: int) -> str:
    return f"{name} ({i + 1})" if i else name


def _parts(keyring: Any, name: str) -> list[str]:
    parts: list[str] = []
    while part := keyring.get_password(SERVICE, _entry(name, len(parts))):
        parts.append(part)
        if MAX_LENGTH is None:
            break
    return parts


def _keyring() -> Any:
    import keyring  # slow on some systems, and not needed by all commands
    from keyring.backends.fail import Keyring as NoKeyring

    if isinstance(keyring.get_keyring(), NoKeyring):
        raise CredentialError("this system has no keychain that lahella can use")
    return keyring


def _locked[T](action: str, function: Callable[[Any], T]) -> T:
    """Call a function with the keyring module, letting only one process in at a time."""
    keyring = _keyring()
    try:
        LOCK_FILE.parent.mkdir(parents=True, exist_ok=True)
        with FileLock(LOCK_FILE, timeout=60):
            return function(keyring)
    except Exception as e:  # each system has its own exceptions
        raise CredentialError(f"could not {action} the system keychain: {e}") from e
