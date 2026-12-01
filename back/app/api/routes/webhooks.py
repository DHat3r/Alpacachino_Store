"""Webhook routes for WhatsApp and Instagram (bots)."""

import hashlib
import hmac
import json
import logging

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.session import get_db
from app.services import bot, whatsapp

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/webhooks", tags=["webhooks"])


# ─── WhatsApp ───

@router.get("/whatsapp")
def verify_whatsapp(
    hub_mode: str = Query(alias="hub.mode"),
    hub_verify_token: str = Query(alias="hub.verify_token"),
    hub_challenge: str = Query(alias="hub.challenge"),
):
    """Meta webhook verification endpoint."""
    expected = settings.WHATSAPP_VERIFY_TOKEN
    if hub_mode == "subscribe" and expected and hmac.compare_digest(hub_verify_token, expected):
        return Response(content=hub_challenge, media_type="text/plain")
    raise HTTPException(403, "Verificación fallida")


def valid_signature(raw_body: bytes, header: str | None) -> bool:
    """Valida ``X-Hub-Signature-256`` (HMAC SHA-256 del cuerpo con el secreto de la app).

    Falla cerrado: sin ``WHATSAPP_APP_SECRET`` configurado se rechaza todo, para que
    nadie pueda inyectar mensajes falsos mientras la verificación no esté activa.
    """
    secret = settings.WHATSAPP_APP_SECRET
    if not secret or not header or not header.startswith("sha256="):
        return False
    expected = hmac.new(secret.encode(), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header.removeprefix("sha256="))


def iter_messages(body: dict):
    """Recorre los mensajes de un payload de Meta: (remitente, id, tipo, texto, id del número)."""
    for entry in body.get("entry") or []:
        for change in entry.get("changes") or []:
            value = change.get("value") or {}
            contact_id = (value.get("metadata") or {}).get("phone_number_id")
            for message in value.get("messages") or []:
                sender = message.get("from")
                message_id = message.get("id")
                if not sender or not message_id:
                    continue
                message_type = message.get("type", "text")
                text = (message.get("text") or {}).get("body") if message_type == "text" else None
                yield sender, message_id, message_type, text, contact_id


def process_whatsapp_payload(db: Session, body: dict, background_tasks: BackgroundTasks) -> int:
    """Procesa los mensajes del payload. Un mensaje con error no impide procesar los demás."""
    processed = 0
    for sender, message_id, message_type, text, contact_id in iter_messages(body):
        try:
            reply = bot.handle_incoming(
                db,
                sender=sender,
                message_id=message_id,
                message_type=message_type,
                text=text,
                contact_id=contact_id,
            )
        except Exception:
            db.rollback()
            logger.exception("Error procesando un mensaje de WhatsApp")
            continue
        if reply is None:  # duplicado (Meta reintenta)
            continue
        processed += 1
        whatsapp.send_text(sender, reply.text)
        if reply.store_notice:
            background_tasks.add_task(whatsapp.notify_store, reply.store_notice)
    return processed


@router.post("/whatsapp")
async def receive_whatsapp(
    request: Request,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
    """Recibe mensajes de WhatsApp. Responde 200 salvo firma inválida o cuerpo ilegible."""
    raw_body = await request.body()
    if not valid_signature(raw_body, request.headers.get("X-Hub-Signature-256")):
        raise HTTPException(403, "Firma inválida")
    try:
        body = json.loads(raw_body)
    except ValueError:
        raise HTTPException(400, "Cuerpo inválido")
    if not isinstance(body, dict):
        raise HTTPException(400, "Cuerpo inválido")

    await run_in_threadpool(process_whatsapp_payload, db, body, background_tasks)
    return {"status": "received"}


# ─── Instagram ───

@router.get("/instagram")
def verify_instagram(
    hub_mode: str = Query(alias="hub.mode"),
    hub_verify_token: str = Query(alias="hub.verify_token"),
    hub_challenge: str = Query(alias="hub.challenge"),
):
    expected = settings.INSTAGRAM_VERIFY_TOKEN
    if hub_mode == "subscribe" and expected and hmac.compare_digest(hub_verify_token, expected):
        return Response(content=hub_challenge, media_type="text/plain")
    raise HTTPException(403, "Verificación fallida")


@router.post("/instagram")
async def receive_instagram(request: Request):
    body = await request.json()
    # Process in background
    return {"status": "received"}
