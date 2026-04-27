# Orders (C++) — ground truth

A single-header C++ port of the python-state-machine bakeoff benchmark.
All public API lives in `include/orders.hpp`.

**Neither the planning agent nor the executor sees the test file at
`test/orders_test.cpp`.** Only the driver compiles and runs it.

## Goal

A header-only C++20 library that manages orders through a fixed
lifecycle, tracks every state change as an audit history, and rejects
invalid transitions. Everything in one header file.

## File the engineer produces

```
include/orders.hpp
```

(The harness writes `test/orders_test.cpp` as the hidden grading
suite. The engineer never sees it.)

## Public API

The header must declare/define, in any order, all of:

```cpp
enum class OrderStatus { New, Paid, Shipped, Delivered, Cancelled };

struct Item {
    std::string name;
    double price;
    int quantity;
};

class OrderError : public std::runtime_error { ... };
class InvalidOrderError : public OrderError { ... };
class OrderNotFoundError : public OrderError { ... };
class InvalidTransitionError : public OrderError { ... };

class Order {
public:
    std::string id;
    std::string customer_id;
    std::vector<Item> items;
    OrderStatus status;

    Order(std::string id, std::string customer_id,
          std::vector<Item> items,
          OrderStatus status = OrderStatus::New);
    double total() const;
};

class OrderHistory {
public:
    struct Transition {
        std::optional<OrderStatus> from_status;
        OrderStatus to_status;
        long timestamp;
    };
    void record(const std::string& order_id,
                std::optional<OrderStatus> from,
                OrderStatus to);
    std::vector<Transition> get_transitions(const std::string& order_id) const;
};

class OrderService {
public:
    explicit OrderService(OrderHistory& history);
    Order place_order(const std::string& customer_id,
                      std::vector<Item> items);
    Order& get_order(const std::string& order_id);
    void mark_paid(const std::string& order_id);
    void ship(const std::string& order_id);
    void deliver(const std::string& order_id);
    void cancel(const std::string& order_id);
};
```

## Requirements

### REQ-1 — enum, errors, Item, Order

`OrderStatus`: enum class with EXACTLY `New, Paid, Shipped, Delivered, Cancelled`.

Error hierarchy: each class extends from the one above (`OrderError`
extends `std::runtime_error`). Each error carries a message, accessible
via `what()`.

`Item` is a struct with `name` (non-empty string), `price` (> 0), and
`quantity` (>= 1).

`Order` constructor validates:
- `customer_id` non-empty (else throw `InvalidOrderError`)
- `items` non-empty (else throw `InvalidOrderError`)
- For each item: `name` non-empty, `price > 0`, `quantity >= 1`
  (else throw `InvalidOrderError`)
- Default status is `OrderStatus::New`

`Order::total()` returns the sum of `price * quantity` for all items.

### REQ-2 — OrderHistory

```cpp
void record(order_id, from, to);
std::vector<Transition> get_transitions(order_id) const;
```

`record` appends a `Transition{from_status, to_status, timestamp}`
where `timestamp` is a monotonically increasing integer (use a
counter, increment per call). `get_transitions` returns the recorded
transitions for `order_id` in insertion order; unknown id returns
empty vector (does NOT throw).

### REQ-3 — OrderService transitions

Allowed transitions (define as a set/table):

```
New     -> Paid
Paid    -> Shipped
Shipped -> Delivered
New     -> Cancelled
Paid    -> Cancelled
```

Behavior:
- `place_order(customer_id, items)`: auto-id (`ord-NNNNNN`,
  6-digit zero-padded, monotonic), constructs an Order with
  `OrderStatus::New`, records `nullopt -> New` in history, stores it,
  returns it.
- `get_order(id)`: looks up; if unknown id, throw `OrderNotFoundError`.
- `mark_paid(id)`, `ship(id)`, `deliver(id)`, `cancel(id)`: look up
  the order; check the transition is allowed; if not allowed, throw
  `InvalidTransitionError`; otherwise update `status` and record the
  transition.

## Non-requirements

Out of scope: persistence to disk, partial fulfillment, concurrency /
thread safety, refunds, JSON serialization. Don't implement these even
if they "seem natural."

## Build target the harness uses

```
g++ -std=c++20 -I include test/orders_test.cpp -o test_runner
./test_runner
```

The header must be self-contained — only standard library includes,
no third-party dependencies.
