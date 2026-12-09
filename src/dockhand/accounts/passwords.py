"""Password hashing with argon2id.

A password is never stored. We store a hash: the output of a function that is quick to
check one guess against but deliberately slow and memory-hungry to compute, so someone who
steals the table cannot try billions of guesses. Each hash has its own random salt (so two
people with the same password get different hashes) and records its own settings, so
verify() needs nothing else. argon2-cffi's defaults follow the current recommendation
(RFC 9106).
"""

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

# Short passwords are easy to guess; very long ones would let anyone make the server spend
# time hashing megabytes. Long passphrases are welcome between the two.
MIN_LENGTH = 12
MAX_LENGTH = 128

_hasher = PasswordHasher()

# Checked when the email has no account, so a wrong email takes as long as a wrong password
# and the timing does not reveal which emails exist.
_DUMMY_HASH = _hasher.hash("dockhand-no-such-account")


class WeakPassword(ValueError):
    """The password is too short or too long."""


def check_strength(password: str) -> None:
    if len(password) < MIN_LENGTH:
        raise WeakPassword(f"Passwords need at least {MIN_LENGTH} characters.")
    if len(password) > MAX_LENGTH:
        raise WeakPassword(f"Passwords can have at most {MAX_LENGTH} characters.")


def hash_password(password: str) -> str:
    check_strength(password)
    return _hasher.hash(password)


def verify_password(password_hash: str | None, password: str) -> bool:
    """True if the password matches. With no hash (no such account), always False."""
    if len(password) > MAX_LENGTH:
        return False
    try:
        return _hasher.verify(password_hash or _DUMMY_HASH, password) and bool(password_hash)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False
