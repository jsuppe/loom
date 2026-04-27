/// orders_test.dart — hidden test suite for the dart-orders benchmark.
///
/// Never shown to the planning or executor agents. The driver
/// runs this file with `dart test test/orders_test.dart`.

import 'package:test/test.dart';
import 'package:orders/orders.dart';

List<Item> _items(List<({String name, num price, int quantity})> xs) =>
    xs;

void main() {
  group('REQ-1: Order model', () {
    test('starts with status NEW', () {
      final o = Order(
        id: 'o1',
        customerId: 'c1',
        items: _items([(name: 'widget', price: 10.0, quantity: 2)]),
      );
      expect(o.status, OrderStatus.new_);
    });

    test('computes total', () {
      final o = Order(
        id: 'o1',
        customerId: 'c1',
        items: _items([
          (name: 'widget', price: 10.0, quantity: 2),
          (name: 'gizmo', price: 3.5, quantity: 4),
        ]),
      );
      expect(o.total, closeTo(10.0 * 2 + 3.5 * 4, 1e-9));
    });

    test('rejects empty items', () {
      expect(
        () => Order(id: 'o1', customerId: 'c1', items: []),
        throwsA(isA<InvalidOrderError>()),
      );
    });

    test('rejects negative price', () {
      expect(
        () => Order(
          id: 'o1',
          customerId: 'c1',
          items: _items([(name: 'widget', price: -1.0, quantity: 1)]),
        ),
        throwsA(isA<InvalidOrderError>()),
      );
    });
  });

  group('REQ-2: placeOrder', () {
    test('returns order in NEW', () {
      final svc = OrderService(OrderHistory());
      final o = svc.placeOrder(
        'c1',
        _items([(name: 'w', price: 10.0, quantity: 1)]),
      );
      expect(o, isA<Order>());
      expect(o.status, OrderStatus.new_);
    });

    test('records history entry', () {
      final h = OrderHistory();
      final svc = OrderService(h);
      final o = svc.placeOrder(
        'c1',
        _items([(name: 'w', price: 10.0, quantity: 1)]),
      );
      final transitions = h.getTransitions(o.id);
      expect(transitions.length, 1);
      expect(transitions[0]['fromStatus'], isNull);
      expect(transitions[0]['toStatus'], OrderStatus.new_);
    });

    test('rejects bad items', () {
      final svc = OrderService(OrderHistory());
      expect(
        () => svc.placeOrder('c1', []),
        throwsA(isA<InvalidOrderError>()),
      );
    });
  });

  group('REQ-3: markPaid', () {
    test('from NEW', () {
      final svc = OrderService(OrderHistory());
      final o = svc.placeOrder(
        'c1',
        _items([(name: 'w', price: 10.0, quantity: 1)]),
      );
      svc.markPaid(o.id);
      expect(svc.getOrder(o.id).status, OrderStatus.paid);
    });

    test('twice raises', () {
      final svc = OrderService(OrderHistory());
      final o = svc.placeOrder(
        'c1',
        _items([(name: 'w', price: 10.0, quantity: 1)]),
      );
      svc.markPaid(o.id);
      expect(
        () => svc.markPaid(o.id),
        throwsA(isA<InvalidTransitionError>()),
      );
    });

    test('unknown id raises', () {
      final svc = OrderService(OrderHistory());
      expect(
        () => svc.markPaid('nope'),
        throwsA(isA<OrderNotFoundError>()),
      );
    });
  });

  group('REQ-4: ship and deliver', () {
    test('ship from PAID', () {
      final h = OrderHistory();
      final svc = OrderService(h);
      final o = svc.placeOrder(
        'c1',
        _items([(name: 'w', price: 10.0, quantity: 1)]),
      );
      svc.markPaid(o.id);
      svc.ship(o.id);
      final tos = h
          .getTransitions(o.id)
          .map((t) => t['toStatus'])
          .toList();
      expect(tos, [
        OrderStatus.new_,
        OrderStatus.paid,
        OrderStatus.shipped,
      ]);
    });

    test('ship from NEW raises', () {
      final svc = OrderService(OrderHistory());
      final o = svc.placeOrder(
        'c1',
        _items([(name: 'w', price: 10.0, quantity: 1)]),
      );
      expect(
        () => svc.ship(o.id),
        throwsA(isA<InvalidTransitionError>()),
      );
    });

    test('deliver from SHIPPED', () {
      final h = OrderHistory();
      final svc = OrderService(h);
      final o = svc.placeOrder(
        'c1',
        _items([(name: 'w', price: 10.0, quantity: 1)]),
      );
      svc.markPaid(o.id);
      svc.ship(o.id);
      svc.deliver(o.id);
      expect(
        h.getTransitions(o.id).last['toStatus'],
        OrderStatus.delivered,
      );
    });

    test('deliver from PAID raises', () {
      final svc = OrderService(OrderHistory());
      final o = svc.placeOrder(
        'c1',
        _items([(name: 'w', price: 10.0, quantity: 1)]),
      );
      svc.markPaid(o.id);
      expect(
        () => svc.deliver(o.id),
        throwsA(isA<InvalidTransitionError>()),
      );
    });
  });

  group('REQ-5: cancel', () {
    test('from NEW', () {
      final h = OrderHistory();
      final svc = OrderService(h);
      final o = svc.placeOrder(
        'c1',
        _items([(name: 'w', price: 10.0, quantity: 1)]),
      );
      svc.cancel(o.id);
      expect(
        h.getTransitions(o.id).last['toStatus'],
        OrderStatus.cancelled,
      );
    });

    test('from PAID', () {
      final h = OrderHistory();
      final svc = OrderService(h);
      final o = svc.placeOrder(
        'c1',
        _items([(name: 'w', price: 10.0, quantity: 1)]),
      );
      svc.markPaid(o.id);
      svc.cancel(o.id);
      expect(
        h.getTransitions(o.id).last['toStatus'],
        OrderStatus.cancelled,
      );
    });

    test('from SHIPPED raises', () {
      final svc = OrderService(OrderHistory());
      final o = svc.placeOrder(
        'c1',
        _items([(name: 'w', price: 10.0, quantity: 1)]),
      );
      svc.markPaid(o.id);
      svc.ship(o.id);
      expect(
        () => svc.cancel(o.id),
        throwsA(isA<InvalidTransitionError>()),
      );
    });

    test('twice raises', () {
      final svc = OrderService(OrderHistory());
      final o = svc.placeOrder(
        'c1',
        _items([(name: 'w', price: 10.0, quantity: 1)]),
      );
      svc.cancel(o.id);
      expect(
        () => svc.cancel(o.id),
        throwsA(isA<InvalidTransitionError>()),
      );
    });
  });

  group('REQ-6: history', () {
    test('records full lifecycle', () {
      final h = OrderHistory();
      final svc = OrderService(h);
      final o = svc.placeOrder(
        'c1',
        _items([(name: 'w', price: 10.0, quantity: 1)]),
      );
      svc.markPaid(o.id);
      svc.ship(o.id);
      svc.deliver(o.id);
      final tos = h
          .getTransitions(o.id)
          .map((t) => t['toStatus'])
          .toList();
      expect(tos, [
        OrderStatus.new_,
        OrderStatus.paid,
        OrderStatus.shipped,
        OrderStatus.delivered,
      ]);
    });

    test('empty for unknown order', () {
      final h = OrderHistory();
      expect(h.getTransitions('nope'), isEmpty);
    });

    test('timestamps strictly increasing', () {
      final h = OrderHistory();
      final svc = OrderService(h);
      final o = svc.placeOrder(
        'c1',
        _items([(name: 'w', price: 10.0, quantity: 1)]),
      );
      svc.markPaid(o.id);
      svc.ship(o.id);
      final ts = h
          .getTransitions(o.id)
          .map((t) => t['timestamp'] as int)
          .toList();
      for (var i = 0; i + 1 < ts.length; i++) {
        expect(ts[i], lessThan(ts[i + 1]));
      }
    });
  });
}
