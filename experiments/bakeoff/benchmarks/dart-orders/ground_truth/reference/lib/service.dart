/// service.dart — OrderService with transition logic.

import 'types.dart';
import 'history.dart';

const _allowedTransitions = <(OrderStatus, OrderStatus)>{
  (OrderStatus.new_, OrderStatus.paid),
  (OrderStatus.paid, OrderStatus.shipped),
  (OrderStatus.shipped, OrderStatus.delivered),
  (OrderStatus.new_, OrderStatus.cancelled),
  (OrderStatus.paid, OrderStatus.cancelled),
};

class OrderService {
  final OrderHistory _history;
  final Map<String, Order> _orders = {};
  int _idCounter = 1;

  OrderService(this._history);

  String _nextId() {
    final n = _idCounter++;
    return 'ord-${n.toString().padLeft(6, '0')}';
  }

  Order _get(String orderId) {
    final o = _orders[orderId];
    if (o == null) {
      throw OrderNotFoundError('order $orderId not found');
    }
    return o;
  }

  void _transition(Order order, OrderStatus to) {
    if (!_allowedTransitions.contains((order.status, to))) {
      throw InvalidTransitionError(
        'cannot go from ${order.status} to $to',
      );
    }
    final from = order.status;
    order.status = to;
    _history.record(order.id, from, to);
  }

  Order placeOrder(String customerId, List<Item> items) {
    final id = _nextId();
    final order = Order(
      id: id,
      customerId: customerId,
      items: items,
    );
    _orders[id] = order;
    _history.record(id, null, OrderStatus.new_);
    return order;
  }

  Order getOrder(String orderId) => _get(orderId);

  void markPaid(String orderId) =>
      _transition(_get(orderId), OrderStatus.paid);

  void ship(String orderId) =>
      _transition(_get(orderId), OrderStatus.shipped);

  void deliver(String orderId) =>
      _transition(_get(orderId), OrderStatus.delivered);

  void cancel(String orderId) =>
      _transition(_get(orderId), OrderStatus.cancelled);
}
