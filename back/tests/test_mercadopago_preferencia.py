"""La preferencia de Mercado Pago debe cobrar el total del pedido, envío incluido.

El webhook solo confirma el pedido si lo cobrado es igual a ``order.total``
(productos + envío). Si la preferencia omitiera el envío, Mercado Pago cobraría
menos y el pedido no pasaría nunca a pagado.
"""

from decimal import Decimal
from types import SimpleNamespace

from app.api.routes.payments import _amount_matches
from app.services.payments import mercadopago


class _SdkFalso:
    """Reemplaza al SDK: guarda la preferencia que se le envía y devuelve una respuesta válida."""

    def __init__(self):
        self.enviada = None

    def preference(self):
        return self

    def create(self, preferencia):
        self.enviada = preferencia
        return {"status": 201, "response": {"init_point": "https://mp.test/pagar", "id": "pref-1"}}


def _pedido(subtotal: int, envio: int, cantidad: int = 1) -> SimpleNamespace:
    item = SimpleNamespace(
        product=SimpleNamespace(title="Naruto — Tomo 1"),
        quantity=cantidad,
        unit_price=Decimal(subtotal) / cantidad,
    )
    return SimpleNamespace(
        id=7,
        items=[item],
        subtotal=Decimal(subtotal),
        shipping=Decimal(envio),
        total=Decimal(subtotal + envio),
    )


def _crear(monkeypatch, pedido) -> dict:
    sdk = _SdkFalso()
    monkeypatch.setattr(mercadopago, "sdk", sdk)
    mercadopago.create_preference(pedido)
    return sdk.enviada


def test_la_preferencia_incluye_el_envio_como_linea_aparte(monkeypatch):
    preferencia = _crear(monkeypatch, _pedido(subtotal=5000, envio=3500))

    assert preferencia["shipments"] == {"cost": 3500.0, "mode": "not_specified"}


def test_productos_mas_envio_suman_el_total_del_pedido(monkeypatch):
    pedido = _pedido(subtotal=10000, envio=3500, cantidad=2)
    preferencia = _crear(monkeypatch, pedido)

    productos = sum(i["unit_price"] * i["quantity"] for i in preferencia["items"])
    cobrado = productos + preferencia["shipments"]["cost"]
    # Es lo mismo que comprueba el webhook antes de marcar el pedido como pagado.
    assert _amount_matches(cobrado, pedido.total)


def test_sin_envio_no_se_agrega_shipments(monkeypatch):
    """Con envío gratis (sobre el umbral) no se manda un costo de 0."""
    preferencia = _crear(monkeypatch, _pedido(subtotal=35000, envio=0))

    assert "shipments" not in preferencia
    assert preferencia["external_reference"] == "7"
