"""Revocación de sesiones y verificación de correo."""

import pytest

from app.core.config import settings
from app.core.security import create_access_token, create_verify_token


@pytest.fixture
def correos(monkeypatch):
    enviados = []
    monkeypatch.setattr(
        "app.api.routes.auth.send_email",
        lambda to, subject, body: enviados.append((to, body)) or True,
    )
    return enviados


def _login(client, correo, clave="Clave1234"):
    res = client.post("/api/auth/login", data={"username": correo, "password": clave})
    assert res.status_code == 200, res.text
    return res.json()


def _me(client, access):
    return client.get("/api/auth/me", headers={"Authorization": f"Bearer {access}"}).status_code


def _refresh(client, refresh):
    return client.post("/api/auth/refresh", json={"refresh_token": refresh}).status_code


def test_logout_revoca_todas_las_sesiones(client, customer):
    una, otra = _login(client, customer.email), _login(client, customer.email)

    res = client.post("/api/auth/logout", json={"refresh_token": una["refresh_token"]})

    assert res.status_code == 204
    assert _refresh(client, una["refresh_token"]) == 401
    assert _refresh(client, otra["refresh_token"]) == 401
    assert _me(client, otra["access_token"]) == 401
    assert _me(client, _login(client, customer.email)["access_token"]) == 200


def test_cambiar_clave_cierra_las_demas_y_renueva_la_actual(client, customer):
    vieja = _login(client, customer.email)

    res = client.post(
        "/api/auth/change-password",
        headers={"Authorization": f"Bearer {vieja['access_token']}"},
        json={"current_password": "Clave1234", "new_password": "Nueva1234"},
    )

    assert res.status_code == 200
    assert _refresh(client, vieja["refresh_token"]) == 401
    assert _me(client, res.json()["access_token"]) == 200


def test_un_token_sin_version_sigue_valiendo(client, customer):
    assert _me(client, create_access_token(customer.id, "customer")) == 200


def test_registro_envia_enlace_y_verificar_marca_la_cuenta(client, db, correos):
    res = client.post(
        "/api/auth/register",
        json={"email": "nueva@test.cl", "username": "nueva", "password": "Clave1234", "accept_terms": True},
    )
    assert res.status_code == 201
    assert res.json()["is_verified"] is False
    token = correos[-1][1].split("token=")[1].split()[0]

    assert client.post("/api/auth/verify-email", json={"token": token}).status_code == 204
    sesion = _login(client, "nueva@test.cl")
    me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {sesion['access_token']}"})
    assert me.json()["is_verified"] is True


def test_un_token_de_sesion_no_verifica_el_correo(client, customer):
    token = create_access_token(customer.id, "customer")
    assert client.post("/api/auth/verify-email", json={"token": token}).status_code == 400


def test_un_token_de_verificacion_no_sirve_como_sesion(client, customer):
    assert _me(client, create_verify_token(customer.id, customer.email)) == 401


@pytest.mark.parametrize("exigir,esperado", [(True, 403), (False, 201)])
def test_compra_sin_verificar_segun_configuracion(
    client, db, customer, auth_headers, product_factory, monkeypatch, exigir, esperado
):
    monkeypatch.setattr(settings, "REQUIRE_VERIFIED_EMAIL", exigir)
    monkeypatch.setattr(settings, "PAYMENT_PROVIDER", "manual")
    customer.is_verified = False
    db.commit()
    product = product_factory()

    res = client.post(
        "/api/orders/checkout",
        headers=auth_headers,
        json={
            "items": [{"product_id": str(product.id), "quantity": 1}],
            "shipping_name": "Cliente Prueba",
            "shipping_address": "Calle Falsa 123",
            "shipping_phone": "+56912345678",
            "shipping_region": "Metropolitana",
            "shipping_comuna": "Santiago",
        },
    )

    assert res.status_code == esperado, res.text
