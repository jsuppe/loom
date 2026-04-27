/// types.dart — OrderStatus enum, error hierarchy, Order model.
///
/// Reference implementation; never shown to the planning or executor
/// agents.

/// Item record type used throughout the API.
typedef Item = ({String name, num price, int quantity});

enum OrderStatus { new_, paid, shipped, delivered, cancelled }

class OrderError implements Exception {
  final String message;
  OrderError(this.message);
  @override
  String toString() => 'OrderError: $message';
}

class InvalidOrderError extends OrderError {
  InvalidOrderError(super.message);
  @override
  String toString() => 'InvalidOrderError: $message';
}

class OrderNotFoundError extends OrderError {
  OrderNotFoundError(super.message);
  @override
  String toString() => 'OrderNotFoundError: $message';
}

class InvalidTransitionError extends OrderError {
  InvalidTransitionError(super.message);
  @override
  String toString() => 'InvalidTransitionError: $message';
}

class Order {
  final String id;
  final String customerId;
  final List<Item> items;
  OrderStatus status;

  Order({
    required this.id,
    required this.customerId,
    required this.items,
    this.status = OrderStatus.new_,
  }) {
    if (customerId.isEmpty) {
      throw InvalidOrderError('customerId must be a non-empty string');
    }
    if (items.isEmpty) {
      throw InvalidOrderError('items must be non-empty');
    }
    for (final item in items) {
      if (item.name.isEmpty) {
        throw InvalidOrderError('item name must be non-empty');
      }
      if (item.price <= 0) {
        throw InvalidOrderError('item price must be > 0');
      }
      if (item.quantity < 1) {
        throw InvalidOrderError('item quantity must be >= 1');
      }
    }
  }

  num get total =>
      items.fold(0, (acc, i) => acc + i.price * i.quantity);
}
