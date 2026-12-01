"""Verificación del webhook de Instagram: un token vacío nunca debe validar."""

from fastapi.testclient import TestClient

from app.core.config import settings

RUTA = "/api/webhooks/instagram"


def _verificar(client: TestClient, token: str):
    return client.get(
        RUTA,
        params={"hub.mode": "subscribe", "hub.verify_token": token, "hub.challenge": "reto"},
    )


def test_token_vacio_configurado_no_valida(client: TestClient, monkeypatch):
    """Antes, con INSTAGRAM_VERIFY_TOKEN vacío, enviar token vacío daba 200."""
    monkeypatch.setattr(settings, "INSTAGRAM_VERIFY_TOKEN", "")
    assert _verificar(client, "").status_code == 403


def test_token_correcto_valida(client: TestClient, monkeypatch):
    monkeypatch.setattr(settings, "INSTAGRAM_VERIFY_TOKEN", "token-de-prueba")
    res = _verificar(client, "token-de-prueba")
    assert res.status_code == 200
    assert res.text == "reto"


def test_token_incorrecto_no_valida(client: TestClient, monkeypatch):
    monkeypatch.setattr(settings, "INSTAGRAM_VERIFY_TOKEN", "token-de-prueba")
    assert _verificar(client, "otro").status_code == 403
