# Orders (Dart) — ground truth

A Dart port of the python-state-machine benchmark, split across
multiple files. Tests an order-processing state machine with audit
history and transition guards.

**Neither the planning agent nor the executor sees the test file at
`test/orders_test.dart`.** Only the driver runs the tests; it reports
pass/total back as the grading signal.

## Goal

A Dart library that manages orders through a fixed lifecycle, tracks
every state change as an audit history, and rejects invalid
transitions. Multi-file implementation under `lib/`, with tests
importing only the barrel `lib/orders.dart`.

## File layout (what the engineer produces)

```
pubspec.yaml         # already provided
lib/orders.dart      # barrel: re-exports the three implementation files
lib/types.dart       # OrderStatus + Order + error hierarchy
lib/history.dart     # OrderHistory class
lib/service.dart     # OrderService class
```

The hidden test file at `test/orders_test.dart` imports
`package:orders/orders.dart` and uses every public symbol below.

## Public API

The barrel `lib/orders.dart` must re-export, so all of these are
available via `import 'package:orders/orders.dart'`:

```dart
OrderStatus            // enum
Order                  // class
OrderService           // class
OrderHistory           // class
InvalidTransitionError // class extends OrderError
OrderNotFoundError     // class extends OrderError
InvalidOrderError      // class extends OrderError
```

## Requirements

### REQ-1 — types.dart: enum, errors, model

`OrderStatus` is an `enum` with exactly:
`new_`, `paid`, `shipped`, `delivered`, `cancelled`. (Use `new_` because
`new` is a Dart reserved word; tests reference members by these names.)

Error hierarchy:

```dart
class OrderError implements Exception { ... }
class InvalidOrderError extends OrderError { ... }
class OrderNotFoundError extends OrderError { ... }
class InvalidTransitionError extends OrderError { ... }
```

Each error carries a `message` field (String) and overrides `toString()`.

`Order` is a class with:

- `final String id`
- `final String customerId` (must be non-empty)
- `final List<({String name, num price, int quantity})> items`
   — list of records (Dart 3 record syntax). Each item: `name`
   non-empty string, `price > 0`, `quantity >= 1`.
- `OrderStatus status` (mutable, defaults to `OrderStatus.new_`)
- A computed getter `num get total` returning sum of price*quantity.

The constructor validates: empty `customerId`, empty `items`, blank
`name`, non-positive `price`, non-positive `quantity` all throw
`InvalidOrderError`.

### REQ-2 — history.dart: OrderHistory

```dart
class OrderHistory {
  // Internal: Map<String, List<Map<String, Object?>>>
  void record(String orderId, OrderStatus? from, OrderStatus to);
  List<Map<String, Object?>> getTransitions(String orderId);
}
```

Each call to `record` appends a map with keys `'fromStatus'`
(`OrderStatus?`), `'toStatus'` (`OrderStatus`), `'timestamp'` (an int
that monotonically increases across calls).
`getTransitions` returns transitions for `orderId` in insertion order;
unknown `orderId` returns `[]` (does not throw).

### REQ-3 — service.dart: OrderService + transitions

```dart
class OrderService {
  OrderService(this._history);
  Order placeOrder(String customerId, List<Item> items);
  Order getOrder(String orderId);
  void markPaid(String orderId);
  void ship(String orderId);
  void deliver(String orderId);
  void cancel(String orderId);
}
```

Where `Item` is the record type `({String name, num price, int quantity})`.

Internal allowed transitions (define as a set or table):

```
NEW → PAID, NEW → CANCELLED
PAID → SHIPPED, PAID → CANCELLED
SHIPPED → DELIVERED
```

Transition rules:
- `placeOrder` creates a new `Order` with `status: NEW`, auto-generates
  an id (`ord-NNNNNN`, monotonic), records `null → NEW` in history,
  remembers it for lookup, and returns it. Bubbles `InvalidOrderError`.
- `markPaid`/`ship`/`deliver`/`cancel` look up the order by id (raise
  `OrderNotFoundError` if unknown), check the source→target
  transition is allowed (raise `InvalidTransitionError` otherwise),
  update `status`, and record the transition in history.

### REQ-4 — orders.dart: barrel

```dart
export 'types.dart';
export 'history.dart';
export 'service.dart';
```

That's it.

## Non-requirements

Out of scope: persistence, partial fulfillment, concurrency, refunds,
serialization to JSON. Don't implement these even if they "seem
natural."
