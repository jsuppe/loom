// orders.hpp — reference implementation, single-header C++20.
// Never shown to the planning or executor agents.
#pragma once

#include <stdexcept>
#include <string>
#include <vector>
#include <unordered_map>
#include <set>
#include <optional>
#include <utility>
#include <sstream>
#include <iomanip>

enum class OrderStatus { New, Paid, Shipped, Delivered, Cancelled };

struct Item {
    std::string name;
    double      price;
    int         quantity;
};

class OrderError : public std::runtime_error {
public:
    using std::runtime_error::runtime_error;
};

class InvalidOrderError : public OrderError {
public:
    using OrderError::OrderError;
};

class OrderNotFoundError : public OrderError {
public:
    using OrderError::OrderError;
};

class InvalidTransitionError : public OrderError {
public:
    using OrderError::OrderError;
};

class Order {
public:
    std::string       id;
    std::string       customer_id;
    std::vector<Item> items;
    OrderStatus       status;

    Order(std::string id,
          std::string customer_id,
          std::vector<Item> items,
          OrderStatus status = OrderStatus::New)
        : id(std::move(id)),
          customer_id(std::move(customer_id)),
          items(std::move(items)),
          status(status)
    {
        if (this->customer_id.empty()) {
            throw InvalidOrderError("customer_id must be non-empty");
        }
        if (this->items.empty()) {
            throw InvalidOrderError("items must be non-empty");
        }
        for (const auto& it : this->items) {
            if (it.name.empty()) {
                throw InvalidOrderError("item name must be non-empty");
            }
            if (it.price <= 0.0) {
                throw InvalidOrderError("item price must be > 0");
            }
            if (it.quantity < 1) {
                throw InvalidOrderError("item quantity must be >= 1");
            }
        }
    }

    double total() const {
        double sum = 0.0;
        for (const auto& it : items) {
            sum += it.price * static_cast<double>(it.quantity);
        }
        return sum;
    }
};

class OrderHistory {
public:
    struct Transition {
        std::optional<OrderStatus> from_status;
        OrderStatus                to_status;
        long                       timestamp;
    };

    void record(const std::string& order_id,
                std::optional<OrderStatus> from,
                OrderStatus to)
    {
        long ts = counter_++;
        entries_[order_id].push_back({from, to, ts});
    }

    std::vector<Transition> get_transitions(const std::string& order_id) const
    {
        auto it = entries_.find(order_id);
        if (it == entries_.end()) return {};
        return it->second;
    }

private:
    std::unordered_map<std::string, std::vector<Transition>> entries_;
    long counter_ = 0;
};

class OrderService {
public:
    explicit OrderService(OrderHistory& history) : history_(history) {}

    Order place_order(const std::string& customer_id, std::vector<Item> items)
    {
        std::ostringstream oss;
        oss << "ord-" << std::setw(6) << std::setfill('0') << id_counter_++;
        std::string id = oss.str();
        Order order(id, customer_id, std::move(items));
        orders_.emplace(id, order);
        history_.record(id, std::nullopt, OrderStatus::New);
        return orders_.at(id);
    }

    Order& get_order(const std::string& order_id)
    {
        auto it = orders_.find(order_id);
        if (it == orders_.end()) {
            throw OrderNotFoundError("order " + order_id + " not found");
        }
        return it->second;
    }

    void mark_paid(const std::string& order_id)  { transition_(order_id, OrderStatus::Paid); }
    void ship(const std::string& order_id)       { transition_(order_id, OrderStatus::Shipped); }
    void deliver(const std::string& order_id)    { transition_(order_id, OrderStatus::Delivered); }
    void cancel(const std::string& order_id)     { transition_(order_id, OrderStatus::Cancelled); }

private:
    void transition_(const std::string& order_id, OrderStatus to)
    {
        Order& order = get_order(order_id);
        static const std::set<std::pair<OrderStatus, OrderStatus>> ALLOWED = {
            {OrderStatus::New,     OrderStatus::Paid},
            {OrderStatus::Paid,    OrderStatus::Shipped},
            {OrderStatus::Shipped, OrderStatus::Delivered},
            {OrderStatus::New,     OrderStatus::Cancelled},
            {OrderStatus::Paid,    OrderStatus::Cancelled},
        };
        if (!ALLOWED.count({order.status, to})) {
            throw InvalidTransitionError("disallowed transition");
        }
        OrderStatus from = order.status;
        order.status = to;
        history_.record(order_id, from, to);
    }

    OrderHistory&                                history_;
    std::unordered_map<std::string, Order>       orders_;
    long                                         id_counter_ = 1;
};
