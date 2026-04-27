// orders_test.cpp — hidden test suite for the cpp-orders benchmark.
// Never shown to the planning or executor agents.
//
// Tiny inline test framework — no doctest/Catch2/etc. Each test
// function must throw on failure (caught by the runner harness below).

#include "orders.hpp"
#include <iostream>
#include <string>
#include <stdexcept>
#include <cmath>

// ---------- minimal harness ----------

static int g_pass = 0;
static int g_fail = 0;

#define EXPECT(cond) do { \
    if (!(cond)) throw std::runtime_error("EXPECT(" #cond ") failed at line " + std::to_string(__LINE__)); \
} while (0)

#define EXPECT_EQ(a, b) do { \
    auto _av = (a); auto _bv = (b); \
    if (!(_av == _bv)) throw std::runtime_error("EXPECT_EQ failed at line " + std::to_string(__LINE__)); \
} while (0)

#define EXPECT_THROWS(expr, ex_type) do { \
    bool _t = false; \
    try { expr; } catch (const ex_type&) { _t = true; } \
    catch (...) { throw std::runtime_error("EXPECT_THROWS got wrong type at line " + std::to_string(__LINE__)); } \
    if (!_t) throw std::runtime_error("EXPECT_THROWS got nothing at line " + std::to_string(__LINE__)); \
} while (0)

#define RUN(test_fn) do { \
    try { test_fn(); ++g_pass; } \
    catch (const std::exception& e) { \
        ++g_fail; \
        std::cerr << "FAIL " #test_fn ": " << e.what() << '\n'; \
    } \
} while (0)

// ---------- helpers ----------

static std::vector<Item> mk_items(std::initializer_list<Item> il) { return il; }
static Item mk_item(std::string n, double p, int q) { return Item{std::move(n), p, q}; }

// ============================================================
// REQ-1: Order model
// ============================================================

void t_order_starts_new() {
    Order o("o1", "c1", mk_items({mk_item("widget", 10.0, 2)}));
    EXPECT(o.status == OrderStatus::New);
}

void t_order_total() {
    Order o("o1", "c1",
        mk_items({mk_item("widget", 10.0, 2), mk_item("gizmo", 3.5, 4)}));
    EXPECT(std::abs(o.total() - (10.0*2 + 3.5*4)) < 1e-9);
}

void t_order_rejects_empty_items() {
    EXPECT_THROWS(Order o("o1", "c1", {}), InvalidOrderError);
}

void t_order_rejects_negative_price() {
    EXPECT_THROWS(
        Order o("o1", "c1", mk_items({mk_item("widget", -1.0, 1)})),
        InvalidOrderError);
}

// ============================================================
// REQ-2: place_order
// ============================================================

void t_place_order_returns_new() {
    OrderHistory h;
    OrderService svc(h);
    Order o = svc.place_order("c1", mk_items({mk_item("w", 10.0, 1)}));
    EXPECT(o.status == OrderStatus::New);
}

void t_place_order_records_history() {
    OrderHistory h;
    OrderService svc(h);
    Order o = svc.place_order("c1", mk_items({mk_item("w", 10.0, 1)}));
    auto trs = h.get_transitions(o.id);
    EXPECT_EQ(trs.size(), size_t(1));
    EXPECT(!trs[0].from_status.has_value());
    EXPECT(trs[0].to_status == OrderStatus::New);
}

void t_place_order_rejects_bad_items() {
    OrderHistory h;
    OrderService svc(h);
    EXPECT_THROWS(svc.place_order("c1", {}), InvalidOrderError);
}

// ============================================================
// REQ-3: mark_paid
// ============================================================

void t_mark_paid_from_new() {
    OrderHistory h;
    OrderService svc(h);
    Order o = svc.place_order("c1", mk_items({mk_item("w", 10.0, 1)}));
    svc.mark_paid(o.id);
    EXPECT(svc.get_order(o.id).status == OrderStatus::Paid);
}

void t_mark_paid_twice_raises() {
    OrderHistory h;
    OrderService svc(h);
    Order o = svc.place_order("c1", mk_items({mk_item("w", 10.0, 1)}));
    svc.mark_paid(o.id);
    EXPECT_THROWS(svc.mark_paid(o.id), InvalidTransitionError);
}

void t_mark_paid_unknown_id() {
    OrderHistory h;
    OrderService svc(h);
    EXPECT_THROWS(svc.mark_paid("nope"), OrderNotFoundError);
}

// ============================================================
// REQ-4: ship and deliver
// ============================================================

void t_ship_from_paid() {
    OrderHistory h;
    OrderService svc(h);
    Order o = svc.place_order("c1", mk_items({mk_item("w", 10.0, 1)}));
    svc.mark_paid(o.id);
    svc.ship(o.id);
    auto trs = h.get_transitions(o.id);
    EXPECT_EQ(trs.size(), size_t(3));
    EXPECT(trs[0].to_status == OrderStatus::New);
    EXPECT(trs[1].to_status == OrderStatus::Paid);
    EXPECT(trs[2].to_status == OrderStatus::Shipped);
}

void t_ship_from_new_raises() {
    OrderHistory h;
    OrderService svc(h);
    Order o = svc.place_order("c1", mk_items({mk_item("w", 10.0, 1)}));
    EXPECT_THROWS(svc.ship(o.id), InvalidTransitionError);
}

void t_deliver_from_shipped() {
    OrderHistory h;
    OrderService svc(h);
    Order o = svc.place_order("c1", mk_items({mk_item("w", 10.0, 1)}));
    svc.mark_paid(o.id);
    svc.ship(o.id);
    svc.deliver(o.id);
    auto trs = h.get_transitions(o.id);
    EXPECT(trs.back().to_status == OrderStatus::Delivered);
}

void t_deliver_from_paid_raises() {
    OrderHistory h;
    OrderService svc(h);
    Order o = svc.place_order("c1", mk_items({mk_item("w", 10.0, 1)}));
    svc.mark_paid(o.id);
    EXPECT_THROWS(svc.deliver(o.id), InvalidTransitionError);
}

// ============================================================
// REQ-5: cancel
// ============================================================

void t_cancel_from_new() {
    OrderHistory h;
    OrderService svc(h);
    Order o = svc.place_order("c1", mk_items({mk_item("w", 10.0, 1)}));
    svc.cancel(o.id);
    EXPECT(h.get_transitions(o.id).back().to_status == OrderStatus::Cancelled);
}

void t_cancel_from_paid() {
    OrderHistory h;
    OrderService svc(h);
    Order o = svc.place_order("c1", mk_items({mk_item("w", 10.0, 1)}));
    svc.mark_paid(o.id);
    svc.cancel(o.id);
    EXPECT(h.get_transitions(o.id).back().to_status == OrderStatus::Cancelled);
}

void t_cancel_from_shipped_raises() {
    OrderHistory h;
    OrderService svc(h);
    Order o = svc.place_order("c1", mk_items({mk_item("w", 10.0, 1)}));
    svc.mark_paid(o.id);
    svc.ship(o.id);
    EXPECT_THROWS(svc.cancel(o.id), InvalidTransitionError);
}

void t_cancel_twice_raises() {
    OrderHistory h;
    OrderService svc(h);
    Order o = svc.place_order("c1", mk_items({mk_item("w", 10.0, 1)}));
    svc.cancel(o.id);
    EXPECT_THROWS(svc.cancel(o.id), InvalidTransitionError);
}

// ============================================================
// REQ-6: history
// ============================================================

void t_history_full_lifecycle() {
    OrderHistory h;
    OrderService svc(h);
    Order o = svc.place_order("c1", mk_items({mk_item("w", 10.0, 1)}));
    svc.mark_paid(o.id);
    svc.ship(o.id);
    svc.deliver(o.id);
    auto trs = h.get_transitions(o.id);
    EXPECT_EQ(trs.size(), size_t(4));
    EXPECT(trs[0].to_status == OrderStatus::New);
    EXPECT(trs[1].to_status == OrderStatus::Paid);
    EXPECT(trs[2].to_status == OrderStatus::Shipped);
    EXPECT(trs[3].to_status == OrderStatus::Delivered);
}

void t_history_empty_for_unknown() {
    OrderHistory h;
    EXPECT(h.get_transitions("nope").empty());
}

void t_history_timestamps_increasing() {
    OrderHistory h;
    OrderService svc(h);
    Order o = svc.place_order("c1", mk_items({mk_item("w", 10.0, 1)}));
    svc.mark_paid(o.id);
    svc.ship(o.id);
    auto trs = h.get_transitions(o.id);
    for (size_t i = 0; i + 1 < trs.size(); ++i) {
        EXPECT(trs[i].timestamp < trs[i+1].timestamp);
    }
}

// ============================================================

int main() {
    RUN(t_order_starts_new);
    RUN(t_order_total);
    RUN(t_order_rejects_empty_items);
    RUN(t_order_rejects_negative_price);
    RUN(t_place_order_returns_new);
    RUN(t_place_order_records_history);
    RUN(t_place_order_rejects_bad_items);
    RUN(t_mark_paid_from_new);
    RUN(t_mark_paid_twice_raises);
    RUN(t_mark_paid_unknown_id);
    RUN(t_ship_from_paid);
    RUN(t_ship_from_new_raises);
    RUN(t_deliver_from_shipped);
    RUN(t_deliver_from_paid_raises);
    RUN(t_cancel_from_new);
    RUN(t_cancel_from_paid);
    RUN(t_cancel_from_shipped_raises);
    RUN(t_cancel_twice_raises);
    RUN(t_history_full_lifecycle);
    RUN(t_history_empty_for_unknown);
    RUN(t_history_timestamps_increasing);

    std::cout << g_pass << " passed, " << g_fail << " failed\n";
    return g_fail == 0 ? 0 : 1;
}
