"""Security utilities: password hashing and JWT tokens."""

import hashlib
from datetime import datetime, timedelta, timezone
from jose import jwt, JWTError
import bcrypt

from app.core.config import settings

ALGORITHM = "HS256"


def hash_password(password: str) -> str:
    """Hash a password using bcrypt."""
    # bcrypt 5.0.0+ requires bytes and has 72 byte limit
    password_bytes = password.encode('utf-8')[:72]
    return bcrypt.hashpw(password_bytes, bcrypt.gensalt()).decode('utf-8')


def verify_password(plain: str, hashed: str) -> bool:
    """Verify a plain password against its hash."""
    plain_bytes = plain.encode('utf-8')[:72]
    hashed_bytes = hashed.encode('utf-8')
    return bcrypt.checkpw(plain_bytes, hashed_bytes)


def create_token(subject: str, role: str, kind: str = "access", version: int = 0) -> str:
    """Create a JWT token (access or refresh)."""
    if kind == "access":
        expire = datetime.now(timezone.utc) + timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)
    else:
        expire = datetime.now(timezone.utc) + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS)

    payload = {
        "sub": subject,
        "role": role,
        "type": kind,
        "ver": version,
        "exp": expire,
        "iat": datetime.now(timezone.utc),
    }
    return jwt.encode(payload, settings.SECRET_KEY, algorithm=ALGORITHM)


def decode_token(token: str) -> dict:
    """Decode and validate a JWT token."""
    try:
        return jwt.decode(token, settings.SECRET_KEY, algorithms=[ALGORITHM])
    except JWTError as exc:
        raise ValueError("Token inválido o expirado") from exc


def create_access_token(user_id: int, role: str, version: int = 0) -> str:
    return create_token(str(user_id), role, "access", version)


def create_refresh_token(user_id: int, role: str, version: int = 0) -> str:
    return create_token(str(user_id), role, "refresh", version)


def session_is_current(payload: dict, token_version: int) -> bool:
    """False si la sesión fue revocada. Los tokens emitidos antes de "ver" valen como versión 0."""
    return payload.get("ver", 0) == token_version


RESET_TOKEN_MINUTES = 30


def _password_fingerprint(hashed_password: str) -> str:
    """Huella corta del hash actual: cambia en cuanto se cambia la contraseña."""
    return hashlib.sha256(hashed_password.encode()).hexdigest()[:16]


def create_reset_token(user_id: int, hashed_password: str) -> str:
    """Token de recuperación: dura poco y solo sirve mientras la contraseña no cambie."""
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(user_id),
        "type": "reset",
        "fp": _password_fingerprint(hashed_password),
        "exp": now + timedelta(minutes=RESET_TOKEN_MINUTES),
        "iat": now,
    }
    return jwt.encode(payload, settings.SECRET_KEY, algorithm=ALGORITHM)


def reset_token_matches(payload: dict, hashed_password: str) -> bool:
    """True si el token de recuperación sigue vigente para esa contraseña (un solo uso)."""
    return payload.get("type") == "reset" and payload.get("fp") == _password_fingerprint(
        hashed_password
    )


VERIFY_TOKEN_HOURS = 24


def create_verify_token(user_id: int, email: str) -> str:
    """Token para confirmar un correo: deja de servir si la cuenta cambia de correo."""
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(user_id),
        "type": "verify",
        "fp": _password_fingerprint(email),
        "exp": now + timedelta(hours=VERIFY_TOKEN_HOURS),
        "iat": now,
    }
    return jwt.encode(payload, settings.SECRET_KEY, algorithm=ALGORITHM)


def verify_token_matches(payload: dict, email: str) -> bool:
    return payload.get("type") == "verify" and payload.get("fp") == _password_fingerprint(email)
