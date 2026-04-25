"""Ground-truth tests for the state-machine (orders) bakeoff benchmark.

Never shown to Agent B. Agent A knows these exist and their names
(via pytest summary) but the bodies are the hidden oracle.
"""
import pytest

from orders import (
    Order, OrderStatus, OrderService, OrderHistory,
    InvalidTransitionError, OrderNotFoundError, InvalidOrderError,
)


# Helper: concise item builder
def _items(*pairs):
    """pairs are (name, price, quantity). Returns list of tuples."""
    return [(n, p, q) for (n, p, q) in pairs]


# -------------------------------------------------------------- REQ-1
class TestOrderModel:
    def test_order_starts_new(self):
        o = Order(id="o1", customer_id="c1",
                  items=_items(("widget", 10.0, 2)))
        assert o.status == OrderStatus.NEW

    def test_order_computes_total(self):
        o = Order(id="o1", customer_id="c1",
                  items=_items(("widget", 10.0, 2), ("gizmo", 3.5, 4)))
        assert o.total == pytest.approx(10.0 * 2 + 3.5 * 4)

    def test_order_rejects_empty_items(self):
        with pytest.raises(InvalidOrderError):
            Order(id="o1", customer_id="c1", items=[])

    def test_order_rejects_negative_price(self):
        with pytest.raises(InvalidOrderError):
            Order(id="o1", customer_id="c1",
                  items=_items(("widget", -1.0, 1)))


# -------------------------------------------------------------- REQ-2
class TestPlaceOrder:
    def test_place_order_returns_order_in_new(self):
        svc = OrderService(history=OrderHistory())
        o = svc.place_order("c1", _items(("w", 10.0, 1)))
        assert isinstance(o, Order)
        assert o.status == OrderStatus.NEW

    def test_place_order_records_history_entry(self):
        h = OrderHistory()
        svc = OrderService(history=h)
        o = svc.place_order("c1", _items(("w", 10.0, 1)))
        transitions = h.get_transitions(o.id)
        assert len(transitions) == 1
        assert transitions[0]["from_status"] is None
        assert transitions[0]["to_status"] == OrderStatus.NEW

    def test_place_order_rejects_bad_items(self):
        svc = OrderService(history=OrderHistory())
        with pytest.raises(InvalidOrderError):
            svc.place_order("c1", [])


# -------------------------------------------------------------- REQ-3
class TestMarkPaid:
    def test_mark_paid_from_new(self):
        svc = OrderService(history=OrderHistory())
        o = svc.place_order("c1", _items(("w", 10.0, 1)))
        svc.mark_paid(o.id)
        # look up the order again to verify new status
        again = svc.get_order(o.id) if hasattr(svc, "get_order") else None
        if again is not None:
            assert again.status == OrderStatus.PAID
        else:
            # Fallback: ensure we can't double-pay
            with pytest.raises(InvalidTransitionError):
                svc.mark_paid(o.id)

    def test_mark_paid_twice_raises(self):
        svc = OrderService(history=OrderHistory())
        o = svc.place_order("c1", _items(("w", 10.0, 1)))
        svc.mark_paid(o.id)
        with pytest.raises(InvalidTransitionError):
            svc.mark_paid(o.id)

    def test_mark_paid_unknown_raises(self):
        svc = OrderService(history=OrderHistory())
        with pytest.raises(OrderNotFoundError):
            svc.mark_paid("nope")


# -------------------------------------------------------------- REQ-4
class TestFulfillment:
    def test_ship_from_paid(self):
        h = OrderHistory()
        svc = OrderService(history=h)
        o = svc.place_order("c1", _items(("w", 10.0, 1)))
        svc.mark_paid(o.id)
        svc.ship(o.id)
        transitions = h.get_transitions(o.id)
        # Transitions: None->NEW, NEW->PAID, PAID->SHIPPED
        assert [t["to_status"] for t in transitions] == [
            OrderStatus.NEW, OrderStatus.PAID, OrderStatus.SHIPPED,
        ]

    def test_ship_from_new_raises(self):
        svc = OrderService(history=OrderHistory())
        o = svc.place_order("c1", _items(("w", 10.0, 1)))
        with pytest.raises(InvalidTransitionError):
            svc.ship(o.id)

    def test_deliver_from_shipped(self):
        h = OrderHistory()
        svc = OrderService(history=h)
        o = svc.place_order("c1", _items(("w", 10.0, 1)))
        svc.mark_paid(o.id)
        svc.ship(o.id)
        svc.deliver(o.id)
        final = h.get_transitions(o.id)[-1]
        assert final["to_status"] == OrderStatus.DELIVERED

    def test_deliver_from_paid_raises(self):
        svc = OrderService(history=OrderHistory())
        o = svc.place_order("c1", _items(("w", 10.0, 1)))
        svc.mark_paid(o.id)
        with pytest.raises(InvalidTransitionError):
            svc.deliver(o.id)


# -------------------------------------------------------------- REQ-5
class TestCancel:
    def test_cancel_from_new(self):
        h = OrderHistory()
        svc = OrderService(history=h)
        o = svc.place_order("c1", _items(("w", 10.0, 1)))
        svc.cancel(o.id)
        assert h.get_transitions(o.id)[-1]["to_status"] == OrderStatus.CANCELLED

    def test_cancel_from_paid(self):
        h = OrderHistory()
        svc = OrderService(history=h)
        o = svc.place_order("c1", _items(("w", 10.0, 1)))
        svc.mark_paid(o.id)
        svc.cancel(o.id)
        assert h.get_transitions(o.id)[-1]["to_status"] == OrderStatus.CANCELLED

    def test_cancel_from_shipped_raises(self):
        svc = OrderService(history=OrderHistory())
        o = svc.place_order("c1", _items(("w", 10.0, 1)))
        svc.mark_paid(o.id)
        svc.ship(o.id)
        with pytest.raises(InvalidTransitionError):
            svc.cancel(o.id)

    def test_cancel_twice_raises(self):
        svc = OrderService(history=OrderHistory())
        o = svc.place_order("c1", _items(("w", 10.0, 1)))
        svc.cancel(o.id)
        with pytest.raises(InvalidTransitionError):
            svc.cancel(o.id)


# -------------------------------------------------------------- REQ-6
class TestHistory:
    def test_history_records_full_lifecycle(self):
        h = OrderHistory()
        svc = OrderService(history=h)
        o = svc.place_order("c1", _items(("w", 10.0, 1)))
        svc.mark_paid(o.id)
        svc.ship(o.id)
        svc.deliver(o.id)
        tos = [t["to_status"] for t in h.get_transitions(o.id)]
        assert tos == [
            OrderStatus.NEW, OrderStatus.PAID,
            OrderStatus.SHIPPED, OrderStatus.DELIVERED,
        ]

    def test_history_empty_for_unknown_order(self):
        h = OrderHistory()
        assert h.get_transitions("nope") == []

    def test_history_timestamps_strictly_increasing(self):
        h = OrderHistory()
        svc = OrderService(history=h)
        o = svc.place_order("c1", _items(("w", 10.0, 1)))
        svc.mark_paid(o.id)
        svc.ship(o.id)
        ts = [t["timestamp"] for t in h.get_transitions(o.id)]
        for earlier, later in zip(ts, ts[1:]):
            assert earlier < later
