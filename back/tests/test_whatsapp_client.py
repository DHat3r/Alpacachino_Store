"""Pruebas del cliente de WhatsApp Cloud. No usan red: httpx.post se reemplaza."""

import httpx
import pytest

from app.core.config import settings
from app.services import whatsapp

POST_PATH = "app.services.whatsapp.httpx.post"


class _Respuesta:
    def __init__(self, status_code: int, text: str = "") -> None:
        self.status_code = status_code
        self.text = text


class _DobleHttpx:
    """Reemplaza httpx.post: registra cada llamada y devuelve o lanza lo indicado."""

    def __init__(self, respuesta: _Respuesta | None = None, error: Exception | None = None) -> None:
        self.llamadas: list[tuple[str, dict]] = []
        self.respuesta = respuesta or _Respuesta(200)
        self.error = error

    def __call__(self, url: str, **kwargs) -> _Respuesta:
        self.llamadas.append((url, kwargs))
        if self.error is not None:
            raise self.error
        return self.respuesta


@pytest.fixture
def configurado(monkeypatch):
    monkeypatch.setattr(settings, "WHATSAPP_TOKEN", "token-de-prueba")
    monkeypatch.setattr(settings, "WHATSAPP_PHONE_NUMBER_ID", "123456")
    monkeypatch.setattr(settings, "WHATSAPP_STORE_NUMBER", "56911112222")
    monkeypatch.setattr(settings, "WHATSAPP_NOTIFY_TEMPLATE", "")


def test_send_text_arma_url_cabecera_y_payload_y_devuelve_true_con_200(monkeypatch, configurado):
    doble = _DobleHttpx(_Respuesta(200))
    monkeypatch.setattr(POST_PATH, doble)

    assert whatsapp.send_text("+56 9 1234-5678", "Hola") is True

    url, kwargs = doble.llamadas[0]
    assert url == "https://graph.facebook.com/v21.0/123456/messages"
    assert kwargs["headers"] == {"Authorization": "Bearer token-de-prueba"}
    assert kwargs["timeout"] == whatsapp.TIMEOUT_SECONDS
    assert kwargs["json"] == {
        "messaging_product": "whatsapp",
        "to": "56912345678",
        "type": "text",
        "text": {"body": "Hola"},
    }


def test_send_text_devuelve_false_con_400_sin_lanzar(monkeypatch, configurado):
    doble = _DobleHttpx(_Respuesta(400, '{"error": "solicitud inválida"}'))
    monkeypatch.setattr(POST_PATH, doble)

    assert whatsapp.send_text("56912345678", "Hola") is False


def test_send_text_devuelve_false_sin_lanzar_si_hay_error_de_conexion(monkeypatch, configurado):
    doble = _DobleHttpx(error=httpx.ConnectError("sin red"))
    monkeypatch.setattr(POST_PATH, doble)

    assert whatsapp.send_text("56912345678", "Hola") is False


def test_send_text_sin_token_no_llama_a_httpx_y_devuelve_false(monkeypatch, configurado):
    monkeypatch.setattr(settings, "WHATSAPP_TOKEN", "")
    doble = _DobleHttpx()
    monkeypatch.setattr(POST_PATH, doble)

    assert whatsapp.send_text("56912345678", "Hola") is False
    assert doble.llamadas == []


def test_send_template_arma_components_con_los_parametros(monkeypatch, configurado):
    doble = _DobleHttpx(_Respuesta(200))
    monkeypatch.setattr(POST_PATH, doble)

    assert whatsapp.send_template("+56 9 1234-5678", "pedido_nuevo", ["Ana", "123"]) is True

    _, kwargs = doble.llamadas[0]
    assert kwargs["json"] == {
        "messaging_product": "whatsapp",
        "to": "56912345678",
        "type": "template",
        "template": {
            "name": "pedido_nuevo",
            "language": {"code": "es"},
            "components": [
                {
                    "type": "body",
                    "parameters": [
                        {"type": "text", "text": "Ana"},
                        {"type": "text", "text": "123"},
                    ],
                }
            ],
        },
    }


def test_notify_store_envia_texto_libre_sin_plantilla(monkeypatch, configurado):
    doble = _DobleHttpx(_Respuesta(200))
    monkeypatch.setattr(POST_PATH, doble)

    assert whatsapp.notify_store("Nuevo pedido") is True

    _, kwargs = doble.llamadas[0]
    assert kwargs["json"]["type"] == "text"
    assert kwargs["json"]["to"] == "56911112222"
    assert kwargs["json"]["text"] == {"body": "Nuevo pedido"}


def test_notify_store_usa_plantilla_si_esta_definida(monkeypatch, configurado):
    monkeypatch.setattr(settings, "WHATSAPP_NOTIFY_TEMPLATE", "aviso_tienda")
    doble = _DobleHttpx(_Respuesta(200))
    monkeypatch.setattr(POST_PATH, doble)

    assert whatsapp.notify_store("Nuevo pedido") is True

    _, kwargs = doble.llamadas[0]
    assert kwargs["json"]["type"] == "template"
    assert kwargs["json"]["template"]["name"] == "aviso_tienda"


def test_notify_store_devuelve_false_sin_numero_de_tienda(monkeypatch, configurado):
    monkeypatch.setattr(settings, "WHATSAPP_STORE_NUMBER", "")
    doble = _DobleHttpx()
    monkeypatch.setattr(POST_PATH, doble)

    assert whatsapp.notify_store("Nuevo pedido") is False
    assert doble.llamadas == []


def test_digits_deja_solo_los_numeros():
    assert whatsapp._digits("+56 9 1234-5678") == "56912345678"
