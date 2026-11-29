"""Cliente mínimo de la API de WhatsApp Cloud (Meta).

Ninguna función lanza excepciones hacia afuera: un fallo de red o de Meta
se registra en el log y devuelve False.
"""

import logging

import httpx

from app.core.config import settings

logger = logging.getLogger(__name__)

GRAPH_URL = "https://graph.facebook.com/v21.0"
TIMEOUT_SECONDS = 5.0


def _digits(number: str) -> str:
    """Devuelve solo los dígitos del número (quita +, espacios y guiones)."""
    return "".join(ch for ch in number if ch.isdigit())


def _enabled() -> bool:
    """True solo si el token y el id del número de teléfono están definidos."""
    return bool(settings.WHATSAPP_TOKEN and settings.WHATSAPP_PHONE_NUMBER_ID)


def _mask(number: str) -> str:
    """Oculta el número para los logs: solo quedan los últimos 4 dígitos."""
    return "***" + _digits(number)[-4:]


def _post(payload: dict, to: str) -> bool:
    """Envía un payload a la API de mensajes. Devuelve True si Meta responde 2xx."""
    if not _enabled():
        logger.info("WhatsApp no configurado; mensaje no enviado")
        return False

    try:
        res = httpx.post(
            f"{GRAPH_URL}/{settings.WHATSAPP_PHONE_NUMBER_ID}/messages",
            json=payload,
            headers={"Authorization": f"Bearer {settings.WHATSAPP_TOKEN}"},
            timeout=TIMEOUT_SECONDS,
        )
    except Exception as exc:  # httpx.HTTPError y cualquier otro error de red
        logger.warning(
            "Error de red al enviar WhatsApp a %s: %s",
            _mask(to),
            type(exc).__name__,
        )
        return False

    if 200 <= res.status_code < 300:
        return True

    logger.warning(
        "WhatsApp rechazó el mensaje a %s: HTTP %s %s",
        _mask(to),
        res.status_code,
        res.text[:200],
    )
    return False


def send_text(to: str, body: str) -> bool:
    """Envía un mensaje de texto libre (solo dentro de la ventana de 24 h)."""
    payload = {
        "messaging_product": "whatsapp",
        "to": _digits(to),
        "type": "text",
        "text": {"body": body[:4096]},
    }
    return _post(payload, to)


def send_template(to: str, template: str, params: list[str], language: str = "es") -> bool:
    """Envía una plantilla aprobada por Meta con parámetros en el cuerpo."""
    payload = {
        "messaging_product": "whatsapp",
        "to": _digits(to),
        "type": "template",
        "template": {
            "name": template,
            "language": {"code": language},
            "components": [
                {
                    "type": "body",
                    "parameters": [{"type": "text", "text": p[:1024]} for p in params],
                }
            ],
        },
    }
    return _post(payload, to)


def notify_store(text: str) -> bool:
    """Avisa a la tienda por WhatsApp. Usa plantilla si WHATSAPP_NOTIFY_TEMPLATE está definida."""
    if not settings.WHATSAPP_STORE_NUMBER:
        logger.info("WHATSAPP_STORE_NUMBER no definido; aviso omitido")
        return False

    if settings.WHATSAPP_NOTIFY_TEMPLATE:
        ok = send_template(settings.WHATSAPP_STORE_NUMBER, settings.WHATSAPP_NOTIFY_TEMPLATE, [text])
    else:
        ok = send_text(settings.WHATSAPP_STORE_NUMBER, text)

    if not ok:
        logger.warning("Aviso a la tienda no entregado: %s", text[:200])
    return ok
