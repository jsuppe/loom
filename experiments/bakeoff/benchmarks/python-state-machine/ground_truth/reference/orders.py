"""Reference implementation of the orders state-machine benchmark.

Never shown to either agent. Used to verify the ground-truth test
suite is internally consistent — `pytest` against this file should
hit 20/20 green.
"""
from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional


# ---- errors ---------------------------------------------------------

class OrderError(Exception):
    """Base for order-related errors."""


class InvalidOrderError(OrderError):
    """Raised when an order's input data is malformed."""


class OrderNotFoundError(OrderError):
    """Raised when a service operation targets an unknown order id."""


class InvalidTransitionError(OrderError):
    """Raised when a state transition is not allowed from the current status."""


# ---- model ----------------------------------------------------------

class OrderStatus(Enum):
    NEW = "new"
    PAID = "paid"
    SHIPPED = "shipped"
    DELIVERED = "delivered"
    CANCELLED = "cancelled"


@dataclass
class Order:
    id: str
    customer_id: str
    items: list[tuple[str, float, int]]
    status: OrderStatus = OrderStatus.NEW

    def __post_init__(self) -> None:
        if not isinstance(self.customer_id, str) or not self.customer_id:
            raise InvalidOrderError("customer_id must be a non-empty string")
        if not self.items:
            raise InvalidOrderError("items must be non-empty")
        for entry in self.items:
            if not isinstance(entry, tuple) or len(entry) != 3:
                raise InvalidOrderError(
                    "each item must be a (name, price, quantity) tuple"
                )
            name, price, qty = entry
            if not isinstance(name, str) or not name:
                raise InvalidOrderError("item name must be a non-empty string")
            if not isinstance(price, (int, float)) or price <= 0:
                raise InvalidOrderError("item price must be > 0")
            if not isinstance(qty, int) or qty < 1:
                raise InvalidOrderError("item quantity must be >= 1")

    @property
    def total(self) -> float:
        return sum(price * qty for (_, price, qty) in self.items)


# ---- history --------------------------------------------------------

class OrderHistory:
    def __init__(self) -> None:
        self._entries: dict[str, list[dict]] = {}
        self._counter = itertools.count()

    def record(
        self,
        order_id: str,
        from_status: Optional[OrderStatus],
        to_status: OrderStatus,
    ) -> None:
        ts = next(self._counter)
        self._entries.setdefault(order_id, []).append({
            "from_status": from_status,
            "to_status": to_status,
            "timestamp": ts,
        })

    def get_transitions(self, order_id: str) -> list[dict]:
        return list(self._entries.get(order_id, []))


# ---- service --------------------------------------------------------

_ALLOWED_TRANSITIONS = {
    (OrderStatus.NEW, OrderStatus.PAID),
    (OrderStatus.PAID, OrderStatus.SHIPPED),
    (OrderStatus.SHIPPED, OrderStatus.DELIVERED),
    (OrderStatus.NEW, OrderStatus.CANCELLED),
    (OrderStatus.PAID, OrderStatus.CANCELLED),
}


class OrderService:
    def __init__(self, history: OrderHistory) -> None:
        self._history = history
        self._orders: dict[str, Order] = {}
        self._id_counter = itertools.count(1)

    def _next_id(self) -> str:
        return f"ord-{next(self._id_counter):06d}"

    def _get(self, order_id: str) -> Order:
        try:
            return self._orders[order_id]
        except KeyError:
            raise OrderNotFoundError(f"order {order_id!r} not found")

    def _transition(self, order: Order, to_status: OrderStatus) -> None:
        if (order.status, to_status) not in _ALLOWED_TRANSITIONS:
            raise InvalidTransitionError(
                f"cannot go from {order.status} to {to_status}"
            )
        from_status = order.status
        order.status = to_status
        self._history.record(order.id, from_status, to_status)

    def place_order(
        self,
        customer_id: str,
        items: list[tuple[str, float, int]],
    ) -> Order:
        order_id = self._next_id()
        order = Order(id=order_id, customer_id=customer_id, items=items)
        self._orders[order_id] = order
        self._history.record(order_id, None, OrderStatus.NEW)
        return order

    def get_order(self, order_id: str) -> Order:
        return self._get(order_id)

    def mark_paid(self, order_id: str) -> None:
        self._transition(self._get(order_id), OrderStatus.PAID)

    def ship(self, order_id: str) -> None:
        self._transition(self._get(order_id), OrderStatus.SHIPPED)

    def deliver(self, order_id: str) -> None:
        self._transition(self._get(order_id), OrderStatus.DELIVERED)

    def cancel(self, order_id: str) -> None:
        self._transition(self._get(order_id), OrderStatus.CANCELLED)
