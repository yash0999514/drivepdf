"""Password hashing, validation and session token helpers."""
import hashlib
import hmac
import re
import secrets

COOKIE_NAME = "drivepdf_session"
SESSION_TTL = 30 * 24 * 60 * 60
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def token_digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=16384, r=8, p=1, dklen=32)
    return f"scrypt${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    parts = stored.split("$")
    if len(parts) != 3 or parts[0] != "scrypt":
        return False
    try:
        salt = bytes.fromhex(parts[1])
        expected = bytes.fromhex(parts[2])
    except ValueError:
        return False
    actual = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=16384, r=8, p=1, dklen=len(expected))
    return hmac.compare_digest(actual, expected)


def validate_signup(name: str, email: str, password: str) -> tuple[str, str, str]:
    clean_name = name.strip()
    if not 1 <= len(clean_name) <= 60:
        raise ValueError("Enter your name.")
    clean_email = email.strip().lower()
    if len(clean_email) > 120 or not EMAIL_RE.fullmatch(clean_email):
        raise ValueError("Enter a valid email address.")
    if not 8 <= len(password) <= 72:
        raise ValueError("Use a password with 8 to 72 characters.")
    return clean_name, clean_email, password
