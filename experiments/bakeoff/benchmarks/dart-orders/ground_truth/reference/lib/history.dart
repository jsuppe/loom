/// history.dart — audit log for order state transitions.

import 'types.dart';

class OrderHistory {
  final Map<String, List<Map<String, Object?>>> _entries = {};
  int _counter = 0;

  void record(String orderId, OrderStatus? from, OrderStatus to) {
    final ts = _counter++;
    _entries
        .putIfAbsent(orderId, () => <Map<String, Object?>>[])
        .add({
      'fromStatus': from,
      'toStatus': to,
      'timestamp': ts,
    });
  }

  List<Map<String, Object?>> getTransitions(String orderId) {
    return List.unmodifiable(_entries[orderId] ?? const []);
  }
}
