# Orders — ground truth

A small order-processing state machine. The Product Owner knows this
document in full; the Engineer sees only what the PO reveals turn by
turn.

**Neither agent sees the test file at `tests/test_orders.py`.** The
driver runs tests in a separate directory and reports pass/fail per
test class back to the PO.

## Goal

A library that manages orders through a fixed lifecycle, tracks every
state change as an audit history, and rejects invalid transitions.
Single-file implementation (`orders.py`). The engineer writes only
that file.

## Public API (everything exported from `orders.py`)

```python
from orders import (
    Order, OrderStatus,             # model
    OrderService,                   # operations
    OrderHistory,                   # audit log
    InvalidTransitionError,         # raised on bad transitions
    OrderNotFoundError,             # raised on unknown order ids
    InvalidOrderError,              # raised on malformed input
)
```

## Requirements

### REQ-1 — Order model
- `OrderStatus` is an `Enum` with exactly these values:
  `NEW`, `PAID`, `SHIPPED`, `DELIVERED`, `CANCELLED`.
- `Order` is a class (dataclass fine) with:
  - `id: str` — unique
  - `customer_id: str` — non-empty
  - `items: list[tuple[str, float, int]]` — each tuple is
    `(name, price, quantity)`. `name` non-empty string; `price > 0`;
    `quantity >= 1`.
  - `status: OrderStatus` — defaults to `NEW`
  - `total: float` — computed as `sum(price * quantity)` for all items
- Creating an `Order` with invalid items (empty list, blank name,
  zero/negative price, zero/negative quantity) raises
  `InvalidOrderError`.
- `Order.total` returns the correct sum.

### REQ-2 — OrderService.place_order
- `OrderService` is initialized with an `OrderHistory` instance.
- `place_order(customer_id, items) -> Order` creates a new `Order`
  with `status=NEW`, appends an entry to the history
  (status change `None -> NEW`), and returns the order.
- The service remembers the order by id for later lookup.
- Invalid inputs raise `InvalidOrderError` (bubbles from `Order`).

### REQ-3 — OrderService.mark_paid
- `mark_paid(order_id) -> None` transitions the order from
  `NEW -> PAID`.
- If the order is not in `NEW` status, raises
  `InvalidTransitionError`.
- If the order id is unknown, raises `OrderNotFoundError`.
- On success, appends `NEW -> PAID` to the history.

### REQ-4 — OrderService.ship and deliver
- `ship(order_id) -> None` transitions `PAID -> SHIPPED`.
- `deliver(order_id) -> None` transitions `SHIPPED -> DELIVERED`.
- Any other source state raises `InvalidTransitionError`.
- Unknown order id raises `OrderNotFoundError`.
- Each success appends the transition to history.

### REQ-5 — OrderService.cancel
- `cancel(order_id) -> None` can only be called when the order is
  in `NEW` or `PAID`. All other source states (including `CANCELLED`
  itself) raise `InvalidTransitionError`.
- On success, transitions to `CANCELLED` and appends to history.
- Unknown order id raises `OrderNotFoundError`.

### REQ-6 — OrderHistory
- `OrderHistory.record(order_id, from_status, to_status) -> None` —
  appends a transition with a monotonically increasing timestamp
  (integer sequence number OR `datetime` is fine; tests only check
  ordering).
- `OrderHistory.get_transitions(order_id) -> list[dict]` — returns
  the transitions in insertion order as a list of dicts with keys
  `from_status` (`OrderStatus | None`), `to_status` (`OrderStatus`),
  `timestamp` (any comparable).
- Unknown order id returns an empty list, does NOT raise.

## Non-requirements

To keep scope tight, these are explicitly out-of-scope:
- Persistence to disk.
- Partial fulfillment or item-level cancellation.
- Concurrency / thread safety.
- Refunds or payment handling beyond status flips.

The engineer should not implement these even if they "seem natural."

## File layout (what the engineer produces)

```
orders.py     # single file; engineer writes here
```

Tests live at `tests/test_orders.py` — fixed, hidden oracle, driver
runs them separately.
