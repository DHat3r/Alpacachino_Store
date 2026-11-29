"""Pruebas del endpoint de webhook de WhatsApp: firma, formato del payload y avisos (sin red)."""

import hashlib
import hmac
import json

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.bot import BotMessage
from app.services import bot, whatsapp

SECRETO = "secreto-de-prueba"
RUTA = "/api/webhooks/whatsapp"
# Se guarda antes de que el fixture autouse lo reemplace, para probar el real.
NOTIFY_STORE_ORIGINAL = whatsapp.notify_store


@pytest.fixture(autouse=True)
def dobles_whatsapp(monkeypatch):
    """Reemplaza el envío real por listas que acumulan las llamadas. Devuelve (enviados, avisos)."""
    enviados: list[tuple[str, str]] = []
    avisos: list[str] = []

    def doble_envio(to: str, body: str) -> bool:
        enviados.append((to, body))
        return True

    def doble_aviso(text: str) -> bool:
        avisos.append(text)
        return True

    monkeypatch.setattr(settings, "WHATSAPP_APP_SECRET", SECRETO)
    monkeypatch.setattr("app.services.whatsapp.send_text", doble_envio)
    monkeypatch.setattr("app.services.whatsapp.notify_store", doble_aviso)
    return enviados, avisos


@pytest.fixture
def pago_falso(monkeypatch):
    monkeypatch.setattr(
        "app.api.routes.orders.create_payment_preference",
        lambda order: {"init_point": "https://sandbox.pago.test/123", "external_id": "ext-123"},
    )


def firmar(body_bytes: bytes, secret: str) -> str:
    return "sha256=" + hmac.new(secret.encode(), body_bytes, hashlib.sha256).hexdigest()


def payload_meta(sender: str, message_id: str, text: str) -> dict:
    return {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "1",
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "messaging_product": "whatsapp",
                            "metadata": {"display_phone_number": "56900000000", "phone_number_id": "123"},
                            "contacts": [{"profile": {"name": "Ana"}, "wa_id": sender}],
                            "messages": [
                                {
                                    "from": sender,
                                    "id": message_id,
                                    "timestamp": "1700000000",
                                    "type": "text",
                                    "text": {"body": text},
                                }
                            ],
                        },
                    }
                ],
            }
        ],
    }


def enviar(client: TestClient, cuerpo: bytes, secreto: str = SECRETO):
    return client.post(
        RUTA,
        content=cuerpo,
        headers={"X-Hub-Signature-256": firmar(cuerpo, secreto), "Content-Type": "application/json"},
    )


def test_firma_valida_responde_y_avisa_a_la_tienda(client, product_factory, dobles_whatsapp):
    enviados, avisos = dobles_whatsapp
    product_factory(sku="NARUTO-1", title="Naruto — Tomo 1", price=5000, stock=3)
    cuerpo = json.dumps(payload_meta("56911112222", "wamid.1", "precio naruto")).encode()

    res = enviar(client, cuerpo)

    assert res.status_code == 200
    assert res.json() == {"status": "received"}
    assert len(enviados) == 1
    assert enviados[0][0] == "56911112222"
    assert "$5.000" in enviados[0][1]
    assert len(avisos) == 1
    assert "Posible venta" in avisos[0]


def test_firma_invalida_responde_403_y_no_guarda_nada(client, db: Session, dobles_whatsapp):
    enviados, avisos = dobles_whatsapp
    cuerpo = json.dumps(payload_meta("56911112222", "wamid.1", "hola")).encode()

    res = enviar(client, cuerpo, secreto="otro-secreto")

    assert res.status_code == 403
    assert enviados == []
    assert avisos == []
    assert db.query(BotMessage).count() == 0


def test_sin_cabecera_de_firma_responde_403(client, dobles_whatsapp):
    enviados, _ = dobles_whatsapp
    cuerpo = json.dumps(payload_meta("56911112222", "wamid.1", "hola")).encode()

    res = client.post(RUTA, content=cuerpo, headers={"Content-Type": "application/json"})

    assert res.status_code == 403
    assert enviados == []


def test_sin_secreto_configurado_responde_403_aunque_la_firma_coincida(
    client, monkeypatch, dobles_whatsapp
):
    enviados, _ = dobles_whatsapp
    monkeypatch.setattr(settings, "WHATSAPP_APP_SECRET", "")
    cuerpo = json.dumps(payload_meta("56911112222", "wamid.1", "hola")).encode()

    res = enviar(client, cuerpo, secreto="")

    assert res.status_code == 403
    assert enviados == []


def test_cuerpo_que_no_es_json_firmado_responde_400(client):
    res = enviar(client, b"esto no es json")

    assert res.status_code == 400


def test_cuerpo_json_que_no_es_objeto_firmado_responde_400(client):
    res = enviar(client, b"[]")

    assert res.status_code == 400


def test_mensaje_duplicado_se_responde_una_sola_vez(client, product_factory, dobles_whatsapp):
    enviados, _ = dobles_whatsapp
    product_factory(sku="NARUTO-1", title="Naruto — Tomo 1", price=5000, stock=3)
    cuerpo = json.dumps(payload_meta("56911112222", "wamid.1", "precio naruto")).encode()

    primera = enviar(client, cuerpo)
    segunda = enviar(client, cuerpo)

    assert primera.status_code == 200
    assert segunda.status_code == 200
    assert len(enviados) == 1


def test_notificacion_de_estado_responde_200_y_no_envia_nada(client, dobles_whatsapp):
    enviados, avisos = dobles_whatsapp
    payload = {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "1",
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "messaging_product": "whatsapp",
                            "metadata": {"display_phone_number": "56900000000", "phone_number_id": "123"},
                            "statuses": [
                                {"id": "wamid.S", "status": "delivered", "recipient_id": "56911112222"}
                            ],
                        },
                    }
                ],
            }
        ],
    }

    res = enviar(client, json.dumps(payload).encode())

    assert res.status_code == 200
    assert enviados == []
    assert avisos == []


def test_payload_con_dos_mensajes_responde_a_los_dos(client, dobles_whatsapp):
    enviados, _ = dobles_whatsapp
    payload = payload_meta("56911112222", "wamid.1", "hola")
    mensajes = payload["entry"][0]["changes"][0]["value"]["messages"]
    mensajes.append(
        {
            "from": "56933334444",
            "id": "wamid.2",
            "timestamp": "1700000001",
            "type": "text",
            "text": {"body": "hola"},
        }
    )

    res = enviar(client, json.dumps(payload).encode())

    assert res.status_code == 200
    assert len(enviados) == 2


def test_error_en_un_mensaje_no_impide_responder_al_otro(client, monkeypatch, dobles_whatsapp):
    enviados, _ = dobles_whatsapp
    original = bot.handle_incoming

    def falla_si_es_malo(db, **kwargs):
        if kwargs["message_id"] == "malo":
            raise RuntimeError("fallo simulado")
        return original(db, **kwargs)

    monkeypatch.setattr(bot, "handle_incoming", falla_si_es_malo)
    payload = payload_meta("56911112222", "malo", "hola")
    mensajes = payload["entry"][0]["changes"][0]["value"]["messages"]
    mensajes.append(
        {
            "from": "56933334444",
            "id": "wamid.ok",
            "timestamp": "1700000001",
            "type": "text",
            "text": {"body": "hola"},
        }
    )

    res = enviar(client, json.dumps(payload).encode())

    assert res.status_code == 200
    assert len(enviados) == 1
    assert enviados[0][0] == "56933334444"


def test_verificacion_get_devuelve_el_challenge_con_token_correcto(client, monkeypatch):
    monkeypatch.setattr(settings, "WHATSAPP_VERIFY_TOKEN", "tok")

    res = client.get(
        RUTA,
        params={"hub.mode": "subscribe", "hub.verify_token": "tok", "hub.challenge": "abc123"},
    )

    assert res.status_code == 200
    assert res.text == "abc123"


def test_verificacion_get_con_token_incorrecto_responde_403(client, monkeypatch):
    monkeypatch.setattr(settings, "WHATSAPP_VERIFY_TOKEN", "tok")

    res = client.get(
        RUTA,
        params={"hub.mode": "subscribe", "hub.verify_token": "otro", "hub.challenge": "abc123"},
    )

    assert res.status_code == 403


def test_verificacion_get_sin_token_configurado_falla_cerrado(client, monkeypatch):
    monkeypatch.setattr(settings, "WHATSAPP_VERIFY_TOKEN", "")

    res = client.get(
        RUTA,
        params={"hub.mode": "subscribe", "hub.verify_token": "", "hub.challenge": "abc123"},
    )

    assert res.status_code == 403


def test_checkout_avisa_a_la_tienda_con_el_total(
    client, auth_headers, product_factory, dobles_whatsapp, pago_falso, monkeypatch
):
    _, avisos = dobles_whatsapp
    monkeypatch.setattr(settings, "WHATSAPP_STORE_NUMBER", "56999999999")
    product = product_factory(price=8990, stock=10)

    res = client.post(
        "/api/orders/checkout",
        headers=auth_headers,
        json={
            "items": [{"product_id": str(product.id), "quantity": 2}],
            "shipping_address": "Av. Siempre Viva 742, Santiago",
        },
    )

    assert res.status_code == 201, res.text
    assert len(avisos) == 1
    assert "Pedido nuevo #" in avisos[0]
    assert "$21.480" in avisos[0]


def test_checkout_sin_numero_de_tienda_no_avisa(
    client, auth_headers, product_factory, dobles_whatsapp, pago_falso, monkeypatch
):
    _, avisos = dobles_whatsapp
    monkeypatch.setattr(settings, "WHATSAPP_STORE_NUMBER", "")
    product = product_factory(price=8990, stock=10)

    res = client.post(
        "/api/orders/checkout",
        headers=auth_headers,
        json={
            "items": [{"product_id": str(product.id), "quantity": 2}],
            "shipping_address": "Av. Siempre Viva 742, Santiago",
        },
    )

    assert res.status_code == 201, res.text
    assert avisos == []


def test_checkout_responde_201_aunque_falle_el_envio_a_la_tienda(
    client, auth_headers, product_factory, pago_falso, monkeypatch
):
    monkeypatch.setattr("app.services.whatsapp.notify_store", NOTIFY_STORE_ORIGINAL)
    monkeypatch.setattr(settings, "WHATSAPP_TOKEN", "token-de-prueba")
    monkeypatch.setattr(settings, "WHATSAPP_PHONE_NUMBER_ID", "123456")
    monkeypatch.setattr(settings, "WHATSAPP_STORE_NUMBER", "56999999999")
    monkeypatch.setattr(settings, "WHATSAPP_NOTIFY_TEMPLATE", "")

    def red_caida(url, **kwargs):
        raise httpx.ConnectError("sin red")

    monkeypatch.setattr("app.services.whatsapp.httpx.post", red_caida)
    product = product_factory(price=8990, stock=10)

    res = client.post(
        "/api/orders/checkout",
        headers=auth_headers,
        json={
            "items": [{"product_id": str(product.id), "quantity": 2}],
            "shipping_address": "Av. Siempre Viva 742, Santiago",
        },
    )

    assert res.status_code == 201, res.text
