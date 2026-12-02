"""Recuperación de contraseña: enlace por correo, de un solo uso y sin filtrar cuentas."""

from datetime import datetime, timedelta, timezone

import pytest
from jose import jwt

from app.core.config import settings
from app.core.security import ALGORITHM, create_access_token, create_reset_token


@pytest.fixture
def correos(monkeypatch):
    """Captura los correos que el endpoint intentaría enviar."""
    enviados = []
    monkeypatch.setattr(
        "app.api.routes.auth.send_email",
        lambda to, subject, body: enviados.append((to, body)) or True,
    )
    return enviados


def _token_del_correo(correos) -> str:
    cuerpo = correos[-1][1]
    return cuerpo.split("token=")[1].split()[0]


def _reset(client, token, clave="Nueva1234"):
    return client.post(
        "/api/auth/reset-password", json={"token": token, "new_password": clave}
    )


def _login(client, correo, clave):
    return client.post("/api/auth/login", data={"username": correo, "password": clave})


def test_flujo_completo_cambia_la_clave(client, customer, correos):
    res = client.post("/api/auth/forgot-password", json={"email": customer.email})
    assert res.status_code == 204
    assert correos[0][0] == customer.email

    assert _reset(client, _token_del_correo(correos)).status_code == 204
    assert _login(client, customer.email, "Nueva1234").status_code == 200
    assert _login(client, customer.email, "Clave1234").status_code == 401


def test_correo_inexistente_responde_igual_y_no_envia(client, correos):
    res = client.post("/api/auth/forgot-password", json={"email": "nadie@test.cl"})
    assert res.status_code == 204
    assert correos == []


def test_cuenta_desactivada_no_recibe_correo(client, customer, db, correos):
    customer.is_active = False
    db.commit()
    res = client.post("/api/auth/forgot-password", json={"email": customer.email})
    assert res.status_code == 204
    assert correos == []


def test_el_enlace_sirve_una_sola_vez(client, customer, correos):
    client.post("/api/auth/forgot-password", json={"email": customer.email})
    token = _token_del_correo(correos)

    assert _reset(client, token).status_code == 204
    assert _reset(client, token, "Otra12345").status_code == 400


def test_token_vencido_se_rechaza(client, customer):
    ahora = datetime.now(timezone.utc)
    vencido = jwt.encode(
        {
            "sub": str(customer.id),
            "type": "reset",
            "fp": "x",
            "exp": ahora - timedelta(minutes=1),
        },
        settings.SECRET_KEY,
        algorithm=ALGORITHM,
    )
    assert _reset(client, vencido).status_code == 400


def test_un_token_de_sesion_no_sirve_para_restablecer(client, customer):
    assert _reset(client, create_access_token(customer.id, "customer")).status_code == 400


def test_un_token_de_recuperacion_no_sirve_como_sesion(client, customer):
    token = create_reset_token(customer.id, customer.hashed_password)
    res = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert res.status_code == 401


def test_clave_debil_se_rechaza_sin_gastar_el_enlace(client, customer):
    token = create_reset_token(customer.id, customer.hashed_password)
    assert _reset(client, token, "sololetras").status_code == 422
    assert _reset(client, token).status_code == 204


def test_token_basura_se_rechaza(client):
    assert _reset(client, "esto-no-es-un-jwt").status_code == 400
