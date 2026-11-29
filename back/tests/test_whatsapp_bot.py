"""Pruebas de la lógica del bot de WhatsApp (sin red: solo base de datos y funciones puras)."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.bot import BotConversation, BotMessage
from app.models.order import Order, OrderStatus
from app.services import bot

REMITENTE = "56911112222"


def _mensaje(db: Session, texto: str | None, message_id: str = "wamid.1", sender: str = REMITENTE):
    return bot.handle_incoming(
        db, sender=sender, message_id=message_id, message_type="text", text=texto
    )


def _conversacion(db: Session, sender: str = REMITENTE) -> BotConversation:
    return db.query(BotConversation).filter(BotConversation.external_user_id == sender).one()


def _pedido(db: Session, customer, telefono: str = "+56 9 1111 2222") -> Order:
    pedido = Order(
        user_id=customer.id,
        status=OrderStatus.PENDING,
        subtotal=Decimal("5000"),
        shipping=Decimal("3500"),
        total=Decimal("8500"),
        shipping_phone=telefono,
    )
    db.add(pedido)
    db.commit()
    db.refresh(pedido)
    return pedido


def test_precio_responde_con_precio_y_avisa_a_la_tienda(db, product_factory):
    product_factory(sku="NARUTO-1", title="Naruto — Tomo 1", price=5000, stock=3)

    reply = _mensaje(db, "precio naruto")

    assert "$5.000" in reply.text
    assert reply.store_notice is not None
    assert "Posible venta" in reply.store_notice
    assert REMITENTE in reply.store_notice


def test_mismo_producto_dentro_de_6_horas_no_genera_aviso_pero_responde(db, product_factory):
    product_factory(sku="NARUTO-1", title="Naruto — Tomo 1", price=5000, stock=3)
    _mensaje(db, "precio naruto", message_id="wamid.1")

    reply = _mensaje(db, "precio naruto", message_id="wamid.2")

    assert reply is not None
    assert "$5.000" in reply.text
    assert reply.store_notice is None


def test_aviso_vuelve_a_salir_cuando_la_marca_tiene_mas_de_6_horas(db, product_factory):
    producto = product_factory(sku="NARUTO-1", title="Naruto — Tomo 1", price=5000, stock=3)
    _mensaje(db, "precio naruto", message_id="wamid.1")

    hace_7_horas = (datetime.now(timezone.utc) - timedelta(hours=7)).isoformat()
    conversacion = _conversacion(db)
    conversacion.context = {"lead_notified": {producto.sku: hace_7_horas}}
    db.commit()

    reply = _mensaje(db, "precio naruto", message_id="wamid.3")

    assert reply.store_notice is not None
    assert "Posible venta" in reply.store_notice


def test_stock_agotado_responde_agotado_sin_aviso(db, product_factory):
    product_factory(sku="NARUTO-0", title="Naruto — Tomo 9", stock=0)

    reply = _mensaje(db, "stock naruto")

    assert "Agotado" in reply.text
    assert reply.store_notice is None


def test_precio_con_dos_coincidencias_pide_precisar_sin_aviso(db, product_factory):
    product_factory(sku="ONE-1", title="One Piece — Tomo 1", price=5000, stock=3)
    product_factory(sku="ONE-2", title="One Piece — Tomo 2", price=5000, stock=3)

    reply = _mensaje(db, "precio one")

    assert "Encontré varios" in reply.text
    assert reply.store_notice is None


def test_buscar_lista_los_productos_con_precio(db, product_factory):
    product_factory(sku="ONE-1", title="One Piece — Tomo 1", price=5000, stock=3)
    product_factory(sku="ONE-2", title="One Piece — Tomo 2", price=7000, stock=3)

    reply = _mensaje(db, "buscar one")

    assert "One Piece — Tomo 1" in reply.text
    assert "$5.000" in reply.text
    assert "One Piece — Tomo 2" in reply.text
    assert "$7.000" in reply.text


def test_precio_de_producto_inexistente_responde_que_no_lo_encontro(db, product_factory):
    product_factory(sku="NARUTO-1", title="Naruto — Tomo 1", price=5000, stock=3)

    reply = _mensaje(db, "precio inexistente")

    assert "No encontré" in reply.text
    assert reply.store_notice is None


def test_acepta_mayusculas_tildes_y_espacios_dobles(db, product_factory):
    product_factory(sku="NARUTO-1", title="Naruto — Tomo 1", price=5000, stock=3)

    precio = _mensaje(db, "PRECIO Naruto — Tomo 1", message_id="wamid.1")
    stock = _mensaje(db, "Stock  naruto", message_id="wamid.2")

    assert "$5.000" in precio.text
    assert "Disponible (3 unid.)" in stock.text


def test_caracteres_especiales_en_busqueda_no_rompen_ni_devuelven_todo(db, product_factory):
    product_factory(sku="NARUTO-1", title="Naruto — Tomo 1", price=5000, stock=3)

    por_ciento = _mensaje(db, "buscar 100%", message_id="wamid.1")
    guion_bajo = _mensaje(db, "buscar a_b", message_id="wamid.2")

    for reply in (por_ciento, guion_bajo):
        assert "No encontré" in reply.text
        assert "Encontré esto" not in reply.text


def test_humano_marca_la_conversacion_y_avisa_a_la_tienda(db):
    reply = _mensaje(db, "humano")

    conversacion = _conversacion(db)
    assert conversacion.status == "needs_human"
    assert reply.store_notice is not None
    assert "Atención" in reply.store_notice
    assert reply.resolved_by_bot is False


def test_pedido_muestra_estado_solo_al_telefono_del_pedido(db, customer):
    pedido = _pedido(db, customer)

    propio = _mensaje(db, f"pedido {pedido.id}", message_id="wamid.1", sender=REMITENTE)
    ajeno = _mensaje(db, f"pedido {pedido.id}", message_id="wamid.2", sender="56933334444")
    inexistente = _mensaje(db, "pedido 99999", message_id="wamid.3", sender="56933334444")

    assert "Esperando pago" in propio.text
    assert "$8.500" in propio.text
    assert "No encontramos un pedido" in ajeno.text
    assert ajeno.text == inexistente.text


def test_pedido_sin_numero_pide_el_numero(db):
    reply = _mensaje(db, "pedido abc")

    assert "Escribe el número de tu pedido" in reply.text


def test_pago_no_expone_datos_bancarios(db, monkeypatch):
    monkeypatch.setattr(settings, "BANK_ACCOUNT_NUMBER", "123456789")

    reply = _mensaje(db, "pago")

    assert "123456789" not in reply.text
    assert "transferencia" in reply.text.lower()


def test_texto_desconocido_devuelve_el_menu(db):
    reply = _mensaje(db, "hola")

    assert "buscar <texto>" in reply.text


def test_mensaje_que_no_es_texto_responde_que_solo_entiende_texto(db):
    reply = bot.handle_incoming(
        db, sender=REMITENTE, message_id="wamid.img", message_type="image", text=None
    )

    assert "solo entiendo mensajes de texto" in reply.text
    assert reply.intent == "no_texto"


def test_mismo_message_id_dos_veces_no_se_procesa_de_nuevo(db, product_factory):
    product_factory(sku="NARUTO-1", title="Naruto — Tomo 1", price=5000, stock=3)
    _mensaje(db, "precio naruto", message_id="wamid.X")

    segunda = _mensaje(db, "precio naruto", message_id="wamid.X")

    assert segunda is None
    entrantes = (
        db.query(BotMessage)
        .filter(BotMessage.external_message_id == "wamid.X", BotMessage.direction == "in")
        .count()
    )
    salientes = db.query(BotMessage).filter(BotMessage.direction == "out").count()
    assert entrantes == 1
    assert salientes == 1


def test_se_guardan_los_mensajes_entrante_y_saliente(db, product_factory):
    product_factory(sku="NARUTO-1", title="Naruto — Tomo 1", price=5000, stock=3)

    _mensaje(db, "precio naruto")

    entrante = db.query(BotMessage).filter(BotMessage.direction == "in").one()
    saliente = db.query(BotMessage).filter(BotMessage.direction == "out").one()
    assert entrante.intent == "precio"
    assert saliente.resolved_by_bot is True
