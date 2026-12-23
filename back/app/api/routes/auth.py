"""API routes for authentication and profile."""

import secrets
from datetime import datetime, timezone

from fastapi import APIRouter, BackgroundTasks, Body, Depends, HTTPException, Query, Request, status
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.config import settings
from app.core.rate_limit import limiter
from app.core.security import (
    create_access_token,
    create_refresh_token,
    create_reset_token,
    create_verify_token,
    decode_token,
    hash_password,
    reset_token_matches,
    session_is_current,
    verify_password,
    verify_token_matches,
)
from app.db.session import get_db
from app.models.user import User, UserRole
from app.services.email import send_email
from app.schemas.user import (
    ForgotPassword,
    PasswordChange,
    ProfileUpdate,
    RefreshRequest,
    ResetPassword,
    TokenPair,
    UserCreate,
    UserOut,
    VerifyEmail,
)

router = APIRouter(prefix="/auth", tags=["auth"])


def _token_pair(user: User) -> TokenPair:
    return TokenPair(
        access_token=create_access_token(user.id, user.role.value, user.token_version),
        refresh_token=create_refresh_token(user.id, user.role.value, user.token_version),
    )


def _revoke_sessions(user: User) -> None:
    """Invalida todos los tokens ya emitidos. Falta el commit de quien llama."""
    user.token_version = User.token_version + 1


def _send_verification(background: BackgroundTasks, user: User) -> None:
    enlace = f"{settings.PUBLIC_SITE_URL}/verificar?token={create_verify_token(user.id, user.email)}"
    background.add_task(
        send_email,
        user.email,
        "Confirma tu correo — AlpacachinoStore",
        f"Confirma tu correo con este enlace (dura 24 horas):\n{enlace}\n\n"
        "Si no creaste una cuenta, ignora este mensaje.",
    )


@router.post("/register", response_model=UserOut, status_code=201)
@limiter.limit("5/minute")
def register(
    request: Request,
    payload: UserCreate,
    background: BackgroundTasks,
    db: Session = Depends(get_db),
):
    # Check if email exists
    if db.query(User).filter(User.email == payload.email.lower()).first():
        raise HTTPException(status.HTTP_409_CONFLICT, "El correo ya está registrado")

    # Check if username exists
    if db.query(User).filter(User.username == payload.username).first():
        raise HTTPException(status.HTTP_409_CONFLICT, "El nombre de usuario ya está en uso")

    user = User(
        email=payload.email.lower(),
        username=payload.username,
        hashed_password=hash_password(payload.password),
        role=UserRole.CUSTOMER,
        terms_accepted_at=datetime.now(timezone.utc),
        terms_version=settings.TERMS_VERSION,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    _send_verification(background, user)
    return user


@router.post("/login", response_model=TokenPair)
@limiter.limit("10/minute")
def login(
    request: Request,
    form: OAuth2PasswordRequestForm = Depends(),
    db: Session = Depends(get_db),
):
    user = db.query(User).filter(User.email == form.username.lower()).first()
    if not user or not verify_password(form.password, user.hashed_password):
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "Correo o contraseña incorrectos",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if not user.is_active:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "La cuenta está desactivada. Contacta al administrador.",
        )

    user.last_login = datetime.now(timezone.utc)
    db.commit()

    return _token_pair(user)


@router.post("/refresh", response_model=TokenPair)
def refresh(
    body: RefreshRequest | None = Body(None),
    token: str | None = Query(None, description="Compatibilidad: token por query"),
    db: Session = Depends(get_db),
):
    """Renueva el par de tokens. Preferir ``{"refresh_token": "..."}`` en el body."""
    raw = (body.refresh_token if body else None) or token
    if not raw:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Falta el refresh token")

    try:
        payload = decode_token(raw)
        if payload.get("type") != "refresh":
            raise ValueError
        user_id = int(payload["sub"])
    except (ValueError, KeyError):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Token de refresco inválido")

    user = db.get(User, user_id)
    if not user or not user.is_active:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Usuario inactivo")
    if not session_is_current(payload, user.token_version):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Token de refresco inválido")

    return _token_pair(user)


@router.post("/logout", status_code=204)
def logout(body: RefreshRequest, db: Session = Depends(get_db)):
    """Cierra la sesión en todos los dispositivos.

    Recibe el refresh token para funcionar aunque el de acceso ya haya vencido.
    Responde 204 aunque el token no sirva: no hay nada que cerrar.
    """
    try:
        payload = decode_token(body.refresh_token)
        user = db.get(User, int(payload["sub"]))
    except (ValueError, KeyError):
        return
    if user and payload.get("type") == "refresh" and session_is_current(payload, user.token_version):
        _revoke_sessions(user)
        db.commit()


@router.post("/verify-email", status_code=204)
@limiter.limit("10/minute")
def verify_email(request: Request, payload: VerifyEmail, db: Session = Depends(get_db)):
    """Confirma el correo con el token del enlace."""
    invalido = HTTPException(status.HTTP_400_BAD_REQUEST, "El enlace no es válido o ya venció")
    try:
        data = decode_token(payload.token)
        user = db.get(User, int(data["sub"]))
    except (ValueError, KeyError):
        raise invalido
    if not user or not user.is_active or not verify_token_matches(data, user.email):
        raise invalido

    user.is_verified = True
    db.commit()


@router.post("/resend-verification", status_code=204)
@limiter.limit("3/minute")
def resend_verification(
    request: Request,
    background: BackgroundTasks,
    user: User = Depends(get_current_user),
):
    if not user.is_verified:
        _send_verification(background, user)


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(get_current_user)):
    return user


@router.patch("/me", response_model=UserOut)
def update_me(
    payload: ProfileUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Cambia el nombre de usuario (2.7)."""
    if (
        db.query(User)
        .filter(User.username == payload.username, User.id != user.id)
        .first()
    ):
        raise HTTPException(status.HTTP_409_CONFLICT, "El nombre de usuario ya está en uso")

    user.username = payload.username
    db.commit()
    db.refresh(user)
    return user


@router.post("/change-password", response_model=TokenPair)
def change_password(
    payload: PasswordChange,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Cambia la contraseña pidiendo la actual (2.7).

    Cierra las demás sesiones y devuelve tokens nuevos para la actual.
    """
    if not verify_password(payload.current_password, user.hashed_password):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "La contraseña actual no coincide")
    if verify_password(payload.new_password, user.hashed_password):
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, "La nueva contraseña debe ser distinta"
        )

    user.hashed_password = hash_password(payload.new_password)
    _revoke_sessions(user)
    db.commit()
    db.refresh(user)
    return _token_pair(user)


@router.post("/forgot-password", status_code=204)
@limiter.limit("3/minute")
def forgot_password(
    request: Request,
    payload: ForgotPassword,
    background: BackgroundTasks,
    db: Session = Depends(get_db),
):
    """Envía un enlace para restablecer la contraseña.

    Responde 204 siempre, exista o no la cuenta: así nadie puede averiguar
    qué correos están registrados.
    """
    user = db.query(User).filter(User.email == payload.email.lower()).first()
    if user and user.is_active:
        token = create_reset_token(user.id, user.hashed_password)
        enlace = f"{settings.PUBLIC_SITE_URL}/restablecer?token={token}"
        background.add_task(
            send_email,
            user.email,
            "Restablece tu contraseña — AlpacachinoStore",
            "Recibimos una solicitud para restablecer tu contraseña.\n\n"
            f"Entra aquí (el enlace dura 30 minutos y sirve una sola vez):\n{enlace}\n\n"
            "Si no fuiste tú, ignora este correo: tu contraseña no cambia.",
        )


@router.post("/reset-password", status_code=204)
@limiter.limit("10/minute")
def reset_password(
    request: Request, payload: ResetPassword, db: Session = Depends(get_db)
):
    """Cambia la contraseña con el token recibido por correo."""
    invalido = HTTPException(
        status.HTTP_400_BAD_REQUEST, "El enlace no es válido o ya venció"
    )
    try:
        data = decode_token(payload.token)
        user = db.get(User, int(data["sub"]))
    except (ValueError, KeyError):
        raise invalido
    if not user or not user.is_active or not reset_token_matches(data, user.hashed_password):
        raise invalido

    user.hashed_password = hash_password(payload.new_password)
    _revoke_sessions(user)
    # Quien usó el enlace demostró que controla el correo.
    user.is_verified = True
    db.commit()


@router.delete("/me", status_code=204)
def delete_me(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Anonimiza la cuenta conservando los pedidos (Ley 21.719).

    No se borra la fila: los pedidos tienen FK RESTRICT y deben conservarse
    por obligación tributaria. Se eliminan los datos personales y se
    desactiva el acceso; el contenido del foro queda como «usuario eliminado».
    """
    user.email = f"eliminado+{user.id}@invalid.local"
    user.username = f"usuario_eliminado_{user.id}"
    user.hashed_password = hash_password(secrets.token_urlsafe(32))
    user.is_active = False
    user.is_verified = False
    _revoke_sessions(user)
    db.commit()
