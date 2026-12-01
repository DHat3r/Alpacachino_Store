"""Pruebas de webhooks de pago: idempotencia y confirmación de pedido (RF-05)."""

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.core.config import settings
from app.models.order import Order, OrderStatus
from app.models.payment import Payment, PaymentEvent
from app.models.product import Inventory


@pytest.fixture(autouse=True)
def fake_payment_gateway(monkeypatch):
    """Simula la creación de preferencia y el envío de correo."""
    monkeypatch.setattr(
        "app.api.routes.orders.create_payment_preference",
        lambda order: {"init_point": "https://sandbox.pago.test/123", "external_id": "ext-123"},
    )
    # Evita encolar tareas en Celery durante los tests
    monkeypatch.setattr(
        "app.api.routes.payments.send_order_confirmation",
        SimpleNamespace(delay=lambda *a, **k: None),
    )
    # Los webhooks solo existen con su proveedor activo y exigen firma válida.
    monkeypatch.setattr(settings, "PAYMENT_PROVIDER", "mercadopago")
    monkeypatch.setattr(settings, "MP_WEBHOOK_SECRET", "secreto-de-prueba")
    monkeypatch.setattr(
        "app.api.routes.payments.mercadopago.verify_webhook_signature",
        lambda data_id, request_id, signature: signature == "firma-valida",
    )


def _create_pending_order(client: TestClient, auth_headers, product, qty: int = 1) -> int:
    res = client.post(
        "/api/orders/checkout",
        headers=auth_headers,
        json={
            "items": [{"product_id": str(product.id), "quantity": qty}],
            "shipping_address": "Av. Siempre Viva 742, Santiago",
        },
    )
    assert res.status_code == 201, res.text
    return res.json()["order_id"]


FIRMA = {"x-signature": "firma-valida"}


def _fake_gateway(monkeypatch, db, order_id, status="approved", amount=None):
    """La pasarela responde con el monto del pedido, salvo que se indique otro."""
    total = db.get(Order, order_id).total if amount is None else amount
    monkeypatch.setattr(
        "app.api.routes.payments.mercadopago.get_payment",
        lambda payment_id: {
            "status": status,
            "external_reference": str(order_id),
            "id": payment_id,
            "transaction_amount": float(total),
        },
    )


def test_webhook_aprobado_confirma_pedido(
    client: TestClient, auth_headers, product_factory, db, monkeypatch
):
    product = product_factory(stock=4)
    order_id = _create_pending_order(client, auth_headers, product, qty=2)

    _fake_gateway(monkeypatch, db, order_id)

    res = client.post(
        "/api/payments/webhook/mercadopago", json={"data": {"id": "987654"}}, headers=FIRMA
    )
    assert res.status_code == 200
    assert res.json()["status"] == "ok"

    db.expire_all()
    order = db.get(Order, order_id)
    assert order.status == OrderStatus.PAID
    assert order.paid_at is not None

    inv = db.get(Inventory, product.id)
    assert inv.quantity == 2
    assert inv.reserved == 0

    assert db.query(Payment).count() == 1
    assert db.query(PaymentEvent).count() == 1


def test_webhook_duplicado_es_idempotente(
    client: TestClient, auth_headers, product_factory, db, monkeypatch
):
    product = product_factory(stock=4)
    order_id = _create_pending_order(client, auth_headers, product)

    _fake_gateway(monkeypatch, db, order_id)

    payload = {"data": {"id": "111222"}}
    first = client.post("/api/payments/webhook/mercadopago", json=payload, headers=FIRMA)
    second = client.post("/api/payments/webhook/mercadopago", json=payload, headers=FIRMA)

    assert first.json()["status"] == "ok"
    assert second.json()["status"] == "duplicado-ignorado"
    assert db.query(PaymentEvent).count() == 1
    assert db.query(Payment).count() == 1


def test_webhook_no_aprobado_no_cambia_pedido(
    client: TestClient, auth_headers, product_factory, db, monkeypatch
):
    product = product_factory(stock=4)
    order_id = _create_pending_order(client, auth_headers, product)

    _fake_gateway(monkeypatch, db, order_id, status="rejected")

    res = client.post(
        "/api/payments/webhook/mercadopago", json={"data": {"id": "555"}}, headers=FIRMA
    )
    assert res.json()["status"] == "no-aprobado"

    db.expire_all()
    assert db.get(Order, order_id).status == OrderStatus.PENDING
    assert db.get(Inventory, product.id).reserved == 1


def test_webhook_sin_payment_id(client: TestClient):
    res = client.post("/api/payments/webhook/mercadopago", json={"data": {}}, headers=FIRMA)
    assert res.status_code == 200
    assert res.json()["status"] == "no-payment-id"


# ─── Seguridad del servidor: el webhook no se puede falsificar ───


def test_webhook_sin_firma_se_rechaza(client, auth_headers, product_factory, db, monkeypatch):
    product = product_factory(stock=4)
    order_id = _create_pending_order(client, auth_headers, product)
    _fake_gateway(monkeypatch, db, order_id)

    res = client.post("/api/payments/webhook/mercadopago", json={"data": {"id": "1"}})
    assert res.status_code == 401

    db.expire_all()
    assert db.get(Order, order_id).status == OrderStatus.PENDING
    assert db.query(PaymentEvent).count() == 0


def test_webhook_firma_invalida_se_rechaza(client, auth_headers, product_factory, db, monkeypatch):
    product = product_factory(stock=4)
    order_id = _create_pending_order(client, auth_headers, product)
    _fake_gateway(monkeypatch, db, order_id)

    res = client.post(
        "/api/payments/webhook/mercadopago",
        json={"data": {"id": "1"}},
        headers={"x-signature": "ts=1,v1=falsa"},
    )
    assert res.status_code == 401
    db.expire_all()
    assert db.get(Order, order_id).status == OrderStatus.PENDING


def test_webhook_sin_secreto_configurado_falla_cerrado(
    client, auth_headers, product_factory, db, monkeypatch
):
    """Sin MP_WEBHOOK_SECRET antes se aceptaba todo sin firma; ahora se rechaza."""
    product = product_factory(stock=4)
    order_id = _create_pending_order(client, auth_headers, product)
    _fake_gateway(monkeypatch, db, order_id)
    monkeypatch.setattr(settings, "MP_WEBHOOK_SECRET", "")

    res = client.post(
        "/api/payments/webhook/mercadopago", json={"data": {"id": "1"}}, headers=FIRMA
    )
    assert res.status_code == 503
    db.expire_all()
    assert db.get(Order, order_id).status == OrderStatus.PENDING


def test_webhook_monto_distinto_no_confirma_pedido(
    client, auth_headers, product_factory, db, monkeypatch
):
    product = product_factory(stock=4)
    order_id = _create_pending_order(client, auth_headers, product)
    _fake_gateway(monkeypatch, db, order_id, amount=1)  # pagó $1 por un pedido mayor

    res = client.post(
        "/api/payments/webhook/mercadopago", json={"data": {"id": "77"}}, headers=FIRMA
    )
    assert res.json()["status"] == "monto-no-coincide"
    db.expire_all()
    assert db.get(Order, order_id).status == OrderStatus.PENDING
    assert db.query(Payment).count() == 0


def test_webhook_error_de_pasarela_no_filtra_detalle_y_permite_reintento(
    client, auth_headers, product_factory, db, monkeypatch
):
    product = product_factory(stock=4)
    order_id = _create_pending_order(client, auth_headers, product)

    def _falla(payment_id):
        raise RuntimeError("token-secreto-interno")

    monkeypatch.setattr("app.api.routes.payments.mercadopago.get_payment", _falla)
    res = client.post(
        "/api/payments/webhook/mercadopago", json={"data": {"id": "88"}}, headers=FIRMA
    )
    assert res.json() == {"status": "error-consultando-pasarela"}
    assert "token-secreto-interno" not in res.text
    assert db.query(PaymentEvent).count() == 0  # el reintento no quedará como duplicado

    _fake_gateway(monkeypatch, db, order_id)
    retry = client.post(
        "/api/payments/webhook/mercadopago", json={"data": {"id": "88"}}, headers=FIRMA
    )
    assert retry.json()["status"] == "ok"


def test_webhooks_apagados_con_pago_manual(client, monkeypatch):
    monkeypatch.setattr(settings, "PAYMENT_PROVIDER", "manual")

    mp = client.post(
        "/api/payments/webhook/mercadopago", json={"data": {"id": "1"}}, headers=FIRMA
    )
    wp = client.post("/api/payments/webhook/webpay", json={"token_ws": "tok"})
    assert mp.status_code == 404
    assert wp.status_code == 404
