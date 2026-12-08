import re
from secrets import token_urlsafe

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

USERNAME_PATTERN = r"^[a-z0-9][a-z0-9._-]{2,63}$"
password_hasher = PasswordHasher()
_dummy_hash = password_hasher.hash(token_urlsafe(32))


def validate_credentials(username: str, password: str) -> None:
    if not re.fullmatch(USERNAME_PATTERN, username):
        raise ValueError("Use 3–64 lowercase letters, digits, dots, underscores or hyphens.")
    if not 14 <= len(password) <= 256:
        raise ValueError("Use a password of 14–256 characters.")


def verify_password(stored_hash: str | None, password: str) -> bool:
    try:
        password_hasher.verify(stored_hash or _dummy_hash, password)
    except (InvalidHashError, VerificationError):
        return False
    return stored_hash is not None
