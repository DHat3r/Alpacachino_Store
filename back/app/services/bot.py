"""Lógica del bot de WhatsApp: comandos de consulta y avisos a la tienda.

El bot responde con comandos fijos (sin IA). Este módulo no envía nada por la
red: devuelve un ``BotReply`` y quien lo llama decide cómo entregarlo.
"""

import logging
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import and_, or_
from sqlalchemy.orm import Session, joinedload

from app.core.config import settings
from app.models.bot import BotChannel, BotConversation, BotMessage
from app.models.order import Order, OrderStatus
from app.models.product import Inventory, Product

logger = logging.getLogger(__name__)

# Un mismo cliente no genera más de un aviso por título dentro de esta ventana.
LEAD_NOTICE_COOLDOWN = timedelta(hours=6)
MAX_LIST_ITEMS = 5
MAX_SEARCH_WORDS = 5
NEEDS_HUMAN = "needs_human"

ORDER_STATUS_TEXT = {
    OrderStatus.PENDING: "Esperando pago",
    OrderStatus.PAID: "Pagado",
    OrderStatus.SHIPPED: "Despachado",
    OrderStatus.DELIVERED: "Entregado",
    OrderStatus.CANCELLED: "Cancelado",
    OrderStatus.EXPIRED: "Vencido (no se recibió el pago a tiempo)",
    OrderStatus.FAILED: "Fallido",
}


@dataclass
class BotReply:
    """Respuesta al cliente y, si corresponde, un aviso para la tienda."""

    text: str
    intent: str
    store_notice: str | None = None
    resolved_by_bot: bool = True


# ─── Utilidades de texto ───

def normalize(text: str) -> str:
    """Minúsculas, sin tildes y con espacios simples."""
    decomposed = unicodedata.normalize("NFD", text.lower())
    without_accents = "".join(c for c in decomposed if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", without_accents).strip()


def parse_command(text: str) -> tuple[str, str]:
    """Separa la primera palabra (comando) del resto (argumento)."""
    normalized = normalize(text)
    command, _, argument = normalized.partition(" ")
    return command, argument.strip()


def format_price(value) -> str:
    """CLP con puntos de miles: 5000 -> $5.000."""
    return "$" + f"{int(value):,}".replace(",", ".")


def digits(value: str | None) -> str:
    return re.sub(r"\D", "", value or "")


def same_phone(a: str | None, b: str | None) -> bool:
    """Compara teléfonos por sus últimos 9 dígitos (ignora código de país y formato)."""
    da, db_ = digits(a), digits(b)
    if len(da) < 8 or len(db_) < 8:
        return False
    return da[-9:] == db_[-9:]


def _escape_like(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


# ─── Consultas ───

def find_products(db: Session, query: str, limit: int = MAX_LIST_ITEMS) -> list[Product]:
    """Productos activos cuyo título o autor contiene todas las palabras buscadas."""
    words = [w for w in normalize(query).split(" ") if w][:MAX_SEARCH_WORDS]
    if not words:
        return []
    stmt = db.query(Product).options(joinedload(Product.inventory)).filter(Product.is_active.is_(True))
    conditions = []
    for word in words:
        pattern = f"%{_escape_like(word)}%"
        conditions.append(
            or_(
                Product.title.ilike(pattern, escape="\\"),
                Product.author.ilike(pattern, escape="\\"),
            )
        )
    return stmt.filter(and_(*conditions)).order_by(Product.title).limit(limit).all()


def _available(product: Product) -> int:
    inventory: Inventory | None = product.inventory
    return inventory.available() if inventory else 0


def _stock_text(product: Product) -> str:
    units = _available(product)
    if units <= 0:
        return "Agotado"
    return f"Disponible ({units} unid.)" if units > 1 else "Disponible (1 unid.)"


def _product_line(product: Product) -> str:
    return f"• {product.title}: {format_price(product.price)} · {_stock_text(product)}"


# ─── Comandos ───

def menu_text() -> str:
    site = settings.PUBLIC_SITE_URL.rstrip("/")
    return (
        "Hola, soy el asistente de AlpacachinoStore. Puedes escribirme:\n"
        "• catalogo: ver el catálogo\n"
        "• buscar <texto>: buscar un título o autor\n"
        "• precio <título>: precio de un título\n"
        "• stock <título>: disponibilidad de un título\n"
        "• pedido <número>: estado de tu pedido\n"
        "• pago: cómo pagar\n"
        "• humano: hablar con una persona\n"
        f"Compra en {site}/catalogo"
    )


def _cmd_catalog() -> BotReply:
    site = settings.PUBLIC_SITE_URL.rstrip("/")
    return BotReply(
        text=f"Mira todo el catálogo en {site}/catalogo. "
        "Para buscar algo puntual escribe: buscar <título o autor>.",
        intent="catalogo",
    )


def _cmd_search(db: Session, argument: str) -> BotReply:
    if not argument:
        return BotReply(text="Escribe qué buscas, por ejemplo: buscar naruto", intent="buscar")
    products = find_products(db, argument)
    if not products:
        return BotReply(text="No encontré títulos con ese texto. Prueba con otra palabra.", intent="buscar")
    lines = "\n".join(_product_line(p) for p in products)
    return BotReply(text=f"Encontré esto:\n{lines}", intent="buscar")


def _cmd_price_or_stock(
    db: Session, conversation: BotConversation, sender: str, command: str, argument: str
) -> BotReply:
    if not argument:
        return BotReply(text=f"Escribe el título, por ejemplo: {command} naruto", intent=command)
    products = find_products(db, argument, limit=3)
    if not products:
        return BotReply(text="No encontré ese título. Prueba con buscar <texto>.", intent=command)
    if len(products) > 1:
        lines = "\n".join(_product_line(p) for p in products)
        return BotReply(
            text=f"Encontré varios, ¿cuál buscas? Escribe el título completo:\n{lines}",
            intent=command,
        )

    product = products[0]
    available = _available(product)
    if command == "precio":
        text = f"{product.title}: {format_price(product.price)}. {_stock_text(product)}."
    else:
        text = f"{product.title}: {_stock_text(product)}. Precio {format_price(product.price)}."

    notice = None
    if available > 0 and _register_lead(conversation, product):
        notice = (
            f"Posible venta: +{digits(sender)} preguntó por {product.title} "
            f"({format_price(product.price)}, {available} en stock)"
        )
    return BotReply(text=text, intent=command, store_notice=notice)


def _register_lead(conversation: BotConversation, product: Product) -> bool:
    """True si corresponde avisar a la tienda (y deja anotado el aviso)."""
    context = dict(conversation.context or {})
    leads = dict(context.get("lead_notified") or {})
    now = datetime.now(timezone.utc)
    last = leads.get(product.sku)
    if last:
        try:
            if now - datetime.fromisoformat(last) < LEAD_NOTICE_COOLDOWN:
                return False
        except ValueError:
            pass  # marca corrupta: se avisa y se reescribe
    leads[product.sku] = now.isoformat()
    context["lead_notified"] = leads
    conversation.context = context  # asignar un dict nuevo para que SQLAlchemy detecte el cambio
    return True


def _cmd_order(db: Session, sender: str, argument: str) -> BotReply:
    not_found = BotReply(
        text="No encontramos un pedido con ese número asociado a este teléfono. "
        "Revisa el número o escribe humano para que te ayude una persona.",
        intent="pedido",
    )
    number = re.sub(r"\D", "", argument.lstrip("#"))
    if not number or len(number) > 9:
        return BotReply(text="Escribe el número de tu pedido, por ejemplo: pedido 12", intent="pedido")
    order = db.get(Order, int(number))
    # Misma respuesta si no existe o si el teléfono no coincide: no se revela qué pedidos hay.
    if order is None or not same_phone(sender, order.shipping_phone):
        return not_found
    status = ORDER_STATUS_TEXT.get(order.status, order.status.value)
    return BotReply(
        text=f"Pedido #{order.id}: {status}. Total {format_price(order.total)}.",
        intent="pedido",
    )


def _cmd_payment() -> BotReply:
    site = settings.PUBLIC_SITE_URL.rstrip("/")
    hours = getattr(settings, "MANUAL_PAYMENT_HOURS", 24)
    return BotReply(
        text="Pagas por transferencia: 1) arma tu pedido en "
        f"{site}/catalogo, 2) al confirmarlo verás los datos para transferir, "
        f"3) transfiere y envía el comprobante. Reservamos tu stock {hours} horas.",
        intent="pago",
    )


def _cmd_human(conversation: BotConversation, sender: str, text: str) -> BotReply:
    conversation.status = NEEDS_HUMAN
    return BotReply(
        text="Listo, avisé a la tienda. Te escribirá una persona pronto.",
        intent="humano",
        store_notice=f"Atención: +{digits(sender)} pide hablar con una persona. Último mensaje: {text[:200]}",
        resolved_by_bot=False,
    )


def build_reply(db: Session, conversation: BotConversation, sender: str, text: str) -> BotReply:
    command, argument = parse_command(text)
    if command == "catalogo":
        return _cmd_catalog()
    if command == "buscar":
        return _cmd_search(db, argument)
    if command in ("precio", "stock"):
        return _cmd_price_or_stock(db, conversation, sender, command, argument)
    if command == "pedido":
        return _cmd_order(db, sender, argument)
    if command == "pago":
        return _cmd_payment()
    if command == "humano":
        return _cmd_human(conversation, sender, text)
    return BotReply(text=menu_text(), intent="menu")


# ─── Conversaciones ───

def already_processed(db: Session, message_id: str) -> bool:
    return (
        db.query(BotMessage.id)
        .filter(BotMessage.external_message_id == message_id, BotMessage.direction == "in")
        .first()
        is not None
    )


def get_or_create_conversation(db: Session, sender: str, contact_id: str | None) -> BotConversation:
    conversation = (
        db.query(BotConversation)
        .filter(
            BotConversation.channel == BotChannel.WHATSAPP,
            BotConversation.external_user_id == sender,
        )
        .first()
    )
    if conversation is None:
        conversation = BotConversation(
            channel=BotChannel.WHATSAPP,
            external_user_id=sender,
            external_contact_id=contact_id,
            status="active",
        )
        db.add(conversation)
        db.flush()
    return conversation


def handle_incoming(
    db: Session,
    *,
    sender: str,
    message_id: str,
    message_type: str,
    text: str | None,
    contact_id: str | None = None,
) -> BotReply | None:
    """Procesa un mensaje entrante. Devuelve None si ya se había procesado (duplicado)."""
    if already_processed(db, message_id):
        return None

    conversation = get_or_create_conversation(db, sender, contact_id)
    conversation.last_message_at = datetime.now(timezone.utc)

    inbound = BotMessage(
        conversation_id=conversation.id,
        direction="in",
        message_type=message_type,
        content=text,
        external_message_id=message_id,
    )
    db.add(inbound)

    if message_type != "text" or not text:
        reply = BotReply(
            text="Por ahora solo entiendo mensajes de texto.\n\n" + menu_text(),
            intent="no_texto",
        )
    else:
        reply = build_reply(db, conversation, sender, text)

    inbound.intent = reply.intent
    db.add(
        BotMessage(
            conversation_id=conversation.id,
            direction="out",
            message_type="text",
            content=reply.text,
            intent=reply.intent,
            resolved_by_bot=reply.resolved_by_bot,
        )
    )
    db.commit()
    return reply
