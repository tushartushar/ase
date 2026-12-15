"""Coverage for app/resolution/reply.py (T028)."""

from datetime import datetime, timezone

from app.models import Order, OrderItem, OrderStatus
from app.refund_seam import RefundGround
from app.resolution.models import DecisionObject
from app.resolution.reply import stub_reply_composer, template_reply_composer


def make_order():
    now = datetime.now(timezone.utc)
    return Order(
        id="order-1",
        customer_name="Ada",
        items=[OrderItem(product="widget", quantity=1, unit_price=50.0)],
        status=OrderStatus.SHIPPED,
        created_at=now,
        updated_at=now,
        tenant_id="acme",
    )


def test_template_composer_describes_a_refund():
    order = make_order()
    decision = DecisionObject(
        tenant_id="acme", order_id=order.id, customer_name="Ada", ground=RefundGround.DAMAGED, amount=50.0
    )
    reply = template_reply_composer()(order, decision)
    assert "50.00" in reply


def test_template_composer_describes_no_refund():
    order = make_order()
    decision = DecisionObject(
        tenant_id="acme", order_id=order.id, customer_name="Ada", ground=RefundGround.NO_GROUND, amount=0.0
    )
    reply = template_reply_composer()(order, decision)
    assert "no refund applies" in reply


def test_stub_composer_returns_the_canned_reply():
    order = make_order()
    decision = DecisionObject(
        tenant_id="acme", order_id=order.id, customer_name="Ada", ground=RefundGround.DAMAGED, amount=50.0
    )
    assert stub_reply_composer("canned")(order, decision) == "canned"
