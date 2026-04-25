#!/usr/bin/env python3
"""
Phase D smoke run — Opus-plans / qwen-executes pipeline on python-state-machine.

I (the user, acting as Opus) play the planner: write reqs + specs + tasks
directly into the Loom store via the LoomStore API. Then call `loom_exec
--loop` to drain the queue with qwen3.5:latest. Finally run the hidden
21-test suite to grade.

This is N=1 smoke. If it lands meaningful (e.g. >50% on hidden tests) we
scale to a small batch.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

# --- paths ---------------------------------------------------------
LOOM_DIR = Path(r"C:\Users\jonsu\dev\loom")
BAKEOFF_DIR = LOOM_DIR / "experiments" / "bakeoff"
BENCHMARK_DIR = BAKEOFF_DIR / "benchmarks" / "python-state-machine" / "ground_truth"
HIDDEN_TESTS = BENCHMARK_DIR / "tests" / "test_orders.py"

# Ensure we can import store/services from loom src
sys.path.insert(0, str(LOOM_DIR / "src"))
from store import LoomStore  # noqa: E402
import services  # noqa: E402

PROJECT = "phD_smoke"


# --- per-task grading tests ----------------------------------------
# These are coarser than the hidden 21 tests; they tell loom_exec
# "this task is done". Fair: hidden tests stay hidden.

TASK_TESTS = {
    "test_phD_t1.py": '''"""Task 1 grading: exceptions + OrderStatus enum exist."""
from orders import (
    OrderStatus, OrderError, InvalidOrderError,
    OrderNotFoundError, InvalidTransitionError,
)


class TestT1:
    def test_status_values(self):
        names = {s.name for s in OrderStatus}
        assert names == {"NEW", "PAID", "SHIPPED", "DELIVERED", "CANCELLED"}

    def test_exception_hierarchy(self):
        assert issubclass(InvalidOrderError, OrderError)
        assert issubclass(OrderNotFoundError, OrderError)
        assert issubclass(InvalidTransitionError, OrderError)
''',

    "test_phD_t2.py": '''"""Task 2 grading: Order dataclass with validation + total."""
import pytest
from orders import Order, OrderStatus, InvalidOrderError


class TestT2:
    def test_order_starts_new(self):
        o = Order(id="o1", customer_id="c1", items=[("w", 10.0, 2)])
        assert o.status == OrderStatus.NEW

    def test_order_total(self):
        o = Order(id="o1", customer_id="c1",
                  items=[("w", 10.0, 2), ("g", 3.0, 4)])
        assert o.total == pytest.approx(20.0 + 12.0)

    def test_empty_items_raises(self):
        with pytest.raises(InvalidOrderError):
            Order(id="o1", customer_id="c1", items=[])

    def test_negative_price_raises(self):
        with pytest.raises(InvalidOrderError):
            Order(id="o1", customer_id="c1", items=[("w", -1.0, 1)])
''',

    "test_phD_t3.py": '''"""Task 3 grading: OrderHistory primitive."""
from orders import OrderHistory, OrderStatus


class TestT3:
    def test_record_and_get(self):
        h = OrderHistory()
        h.record("o1", None, OrderStatus.NEW)
        h.record("o1", OrderStatus.NEW, OrderStatus.PAID)
        ts = h.get_transitions("o1")
        assert len(ts) == 2
        assert ts[0]["from_status"] is None
        assert ts[0]["to_status"] == OrderStatus.NEW
        assert ts[1]["to_status"] == OrderStatus.PAID

    def test_unknown_returns_empty(self):
        h = OrderHistory()
        assert h.get_transitions("nope") == []

    def test_timestamps_increasing(self):
        h = OrderHistory()
        h.record("o1", None, OrderStatus.NEW)
        h.record("o1", OrderStatus.NEW, OrderStatus.PAID)
        ts = [t["timestamp"] for t in h.get_transitions("o1")]
        assert ts[0] < ts[1]
''',

    "test_phD_t4.py": '''"""Task 4 grading: OrderService.place_order."""
import pytest
from orders import OrderService, OrderHistory, OrderStatus, InvalidOrderError


class TestT4:
    def test_place_order_returns_new_order(self):
        svc = OrderService(history=OrderHistory())
        o = svc.place_order("c1", [("w", 10.0, 1)])
        assert o.status == OrderStatus.NEW

    def test_place_order_records_history(self):
        h = OrderHistory()
        svc = OrderService(history=h)
        o = svc.place_order("c1", [("w", 10.0, 1)])
        ts = h.get_transitions(o.id)
        assert len(ts) == 1
        assert ts[0]["from_status"] is None
        assert ts[0]["to_status"] == OrderStatus.NEW

    def test_place_order_invalid(self):
        svc = OrderService(history=OrderHistory())
        with pytest.raises(InvalidOrderError):
            svc.place_order("c1", [])
''',

    "test_phD_t5.py": '''"""Task 5 grading: mark_paid, ship, deliver transitions."""
import pytest
from orders import (
    OrderService, OrderHistory, OrderStatus,
    InvalidTransitionError, OrderNotFoundError,
)


class TestT5:
    def _svc(self):
        h = OrderHistory()
        svc = OrderService(history=h)
        o = svc.place_order("c1", [("w", 10.0, 1)])
        return h, svc, o.id

    def test_mark_paid(self):
        h, svc, oid = self._svc()
        svc.mark_paid(oid)
        assert h.get_transitions(oid)[-1]["to_status"] == OrderStatus.PAID

    def test_ship_after_paid(self):
        h, svc, oid = self._svc()
        svc.mark_paid(oid)
        svc.ship(oid)
        assert h.get_transitions(oid)[-1]["to_status"] == OrderStatus.SHIPPED

    def test_deliver_after_shipped(self):
        h, svc, oid = self._svc()
        svc.mark_paid(oid)
        svc.ship(oid)
        svc.deliver(oid)
        assert h.get_transitions(oid)[-1]["to_status"] == OrderStatus.DELIVERED

    def test_ship_from_new_raises(self):
        h, svc, oid = self._svc()
        with pytest.raises(InvalidTransitionError):
            svc.ship(oid)

    def test_unknown_id(self):
        _, svc, _ = self._svc()
        with pytest.raises(OrderNotFoundError):
            svc.mark_paid("nope")
''',

    "test_phD_t6.py": '''"""Task 6 grading: cancel rules."""
import pytest
from orders import (
    OrderService, OrderHistory, OrderStatus, InvalidTransitionError,
)


class TestT6:
    def _svc(self):
        h = OrderHistory()
        svc = OrderService(history=h)
        o = svc.place_order("c1", [("w", 10.0, 1)])
        return h, svc, o.id

    def test_cancel_from_new(self):
        h, svc, oid = self._svc()
        svc.cancel(oid)
        assert h.get_transitions(oid)[-1]["to_status"] == OrderStatus.CANCELLED

    def test_cancel_from_paid(self):
        h, svc, oid = self._svc()
        svc.mark_paid(oid)
        svc.cancel(oid)
        assert h.get_transitions(oid)[-1]["to_status"] == OrderStatus.CANCELLED

    def test_cancel_from_shipped_raises(self):
        h, svc, oid = self._svc()
        svc.mark_paid(oid)
        svc.ship(oid)
        with pytest.raises(InvalidTransitionError):
            svc.cancel(oid)

    def test_cancel_twice_raises(self):
        h, svc, oid = self._svc()
        svc.cancel(oid)
        with pytest.raises(InvalidTransitionError):
            svc.cancel(oid)
''',
}


# --- Loom planning content (Opus role) -----------------------------

REQS = [
    ("data_model",
     "OrderStatus is an Enum with exactly NEW, PAID, SHIPPED, DELIVERED, "
     "CANCELLED. Define exception hierarchy: OrderError(Exception), "
     "InvalidOrderError, OrderNotFoundError, InvalidTransitionError all "
     "subclassing OrderError.",
     "Public model surface and error vocabulary."),

    ("data_model",
     "Order dataclass with: id (str), customer_id (non-empty str), items "
     "(list of (name, price, quantity) tuples; price>0, quantity>=1, name "
     "non-empty), status (OrderStatus, default NEW). Computed property "
     "total = sum(price*quantity). Empty items / blank name / non-positive "
     "price / non-positive quantity raise InvalidOrderError in __post_init__.",
     "Core domain object. Validation in __post_init__."),

    ("data_model",
     "OrderHistory class with internal dict[str, list[dict]]. "
     "record(order_id, from_status, to_status) appends "
     "{'from_status', 'to_status', 'timestamp'} where timestamp is "
     "monotonically increasing (use itertools.count). "
     "get_transitions(order_id) returns list in insertion order; unknown "
     "id returns []. Does NOT raise on unknown id.",
     "Audit log primitive consumed by OrderService."),

    ("behavior",
     "OrderService(history) constructor takes an OrderHistory. "
     "place_order(customer_id, items) creates a new Order with auto-id "
     "(format 'ord-NNNNNN' via itertools.count starting at 1), records "
     "None->NEW in history, stashes order in internal dict, returns the "
     "order. Bubbles InvalidOrderError if items invalid.",
     "Entry point for new orders."),

    ("behavior",
     "OrderService.mark_paid(order_id) transitions NEW->PAID. "
     "OrderService.ship(order_id) transitions PAID->SHIPPED. "
     "OrderService.deliver(order_id) transitions SHIPPED->DELIVERED. "
     "Each writes the transition to history. Any other source state "
     "raises InvalidTransitionError. Unknown order id raises "
     "OrderNotFoundError. Implement via shared _transition(order, "
     "to_status) helper that checks an _ALLOWED_TRANSITIONS set.",
     "Forward fulfillment lifecycle. Single helper enforces the rules."),

    ("behavior",
     "OrderService.cancel(order_id) is allowed only from NEW or PAID. "
     "Any other source state (including CANCELLED itself or SHIPPED or "
     "DELIVERED) raises InvalidTransitionError. Unknown id raises "
     "OrderNotFoundError. Successful cancel records to history. "
     "_ALLOWED_TRANSITIONS includes (NEW, CANCELLED) and (PAID, CANCELLED).",
     "Cancellation has stricter source-state rules than other transitions."),
]


SPECS = [
    # one spec per req. text = "implementation contract" for that req.
    "Implement OrderStatus enum (members: NEW='new', PAID='paid', "
    "SHIPPED='shipped', DELIVERED='delivered', CANCELLED='cancelled'). "
    "Define OrderError(Exception) base. Define InvalidOrderError, "
    "OrderNotFoundError, InvalidTransitionError each subclassing OrderError. "
    "All in the same file orders.py.",

    "Implement Order as @dataclass with the documented fields. "
    "Use __post_init__ to validate: customer_id is non-empty str; items "
    "non-empty; each item is a 3-tuple (str, number, int) with name "
    "non-empty, price>0, quantity>=1. Validation failures raise "
    "InvalidOrderError. @property def total -> float computes "
    "sum(price * qty for (_, price, qty) in self.items).",

    "Implement OrderHistory. __init__ creates self._entries: "
    "dict[str, list[dict]] = {} and self._counter = itertools.count(). "
    "record(order_id, from_status, to_status) -> None: ts = "
    "next(self._counter); appends {'from_status': from_status, "
    "'to_status': to_status, 'timestamp': ts} to "
    "self._entries.setdefault(order_id, []). "
    "get_transitions(order_id) -> list[dict]: return list("
    "self._entries.get(order_id, [])). Never raises.",

    "Implement OrderService.__init__(history): stash history; "
    "self._orders: dict[str, Order] = {}; self._id_counter = "
    "itertools.count(1). _next_id() returns f'ord-{n:06d}'. "
    "place_order(customer_id, items): order_id = self._next_id(); "
    "order = Order(id=order_id, customer_id=customer_id, items=items); "
    "self._orders[order_id] = order; self._history.record(order_id, "
    "None, OrderStatus.NEW); return order. Bubbles InvalidOrderError. "
    "Also add get_order(order_id) -> Order using internal _get helper "
    "that raises OrderNotFoundError on KeyError.",

    "Define module-level _ALLOWED_TRANSITIONS as a set of tuples: "
    "(NEW, PAID), (PAID, SHIPPED), (SHIPPED, DELIVERED). "
    "OrderService._transition(order, to_status) checks "
    "(order.status, to_status) in _ALLOWED_TRANSITIONS, raises "
    "InvalidTransitionError otherwise; updates order.status; calls "
    "self._history.record(order.id, from_status, to_status). "
    "mark_paid/ship/deliver(order_id) -> None: each calls "
    "self._transition(self._get(order_id), <target_status>).",

    "Extend _ALLOWED_TRANSITIONS to include (NEW, CANCELLED) and "
    "(PAID, CANCELLED). cancel(order_id) -> None calls "
    "self._transition(self._get(order_id), OrderStatus.CANCELLED). "
    "All other source states will fail the _ALLOWED_TRANSITIONS check "
    "and raise InvalidTransitionError automatically.",
]


def main():
    t0 = time.time()
    target_dir = Path(tempfile.mkdtemp(prefix="phD_smoke_"))
    print(f"[setup] target_dir: {target_dir}")

    # workspace layout
    (target_dir / "tests").mkdir()
    (target_dir / "orders.py").write_text(
        '"""orders.py — built incrementally by loom_exec / qwen3.5"""\n',
        encoding="utf-8",
    )
    # write per-task grading tests
    for fname, body in TASK_TESTS.items():
        (target_dir / "tests" / fname).write_text(body, encoding="utf-8")
    # conftest.py to put orders.py on sys.path for the per-task tests
    (target_dir / "conftest.py").write_text(
        "import sys, os\n"
        "sys.path.insert(0, os.path.dirname(__file__))\n",
        encoding="utf-8",
    )
    print(f"[setup] workspace: {len(list(target_dir.rglob('*')))} files")

    # --- Loom planning (acting as Opus) -----------------------------
    os.environ["LOOM_PROJECT"] = PROJECT
    os.environ["LOOM_TARGET_DIR"] = str(target_dir)
    # reset store
    store_dir = Path.home() / ".openclaw" / "loom" / PROJECT
    if store_dir.exists():
        shutil.rmtree(store_dir)
    store = LoomStore(project=PROJECT)

    # add reqs via services
    req_ids = []
    for domain, value, rationale in REQS:
        result = services.extract(store, domain=domain, value=value,
                                   rationale=rationale)
        req_ids.append(result["req_id"])
    print(f"[plan] {len(req_ids)} reqs added: {req_ids}")

    # add specs (one per req)
    spec_ids = []
    for req_id, spec_text in zip(req_ids, SPECS):
        result = services.spec_add(store, req_id=req_id, description=spec_text)
        spec_ids.append(result["spec_id"])
    print(f"[plan] {len(spec_ids)} specs added: {spec_ids}")

    # add tasks (one per spec, with per-task test target)
    task_specs = [
        ("Define OrderStatus enum + exception hierarchy",
         "tests/test_phD_t1.py::TestT1", []),
        ("Implement Order dataclass with validation and total",
         "tests/test_phD_t2.py::TestT2", [0]),  # depends on task 0 (exceptions)
        ("Implement OrderHistory class",
         "tests/test_phD_t3.py::TestT3", [0]),
        ("Implement OrderService.__init__ and place_order",
         "tests/test_phD_t4.py::TestT4", [1, 2]),  # needs Order + History
        ("Implement mark_paid + ship + deliver via _transition",
         "tests/test_phD_t5.py::TestT5", [3]),
        ("Implement cancel and extend allowed transitions",
         "tests/test_phD_t6.py::TestT6", [4]),
    ]
    task_ids = []
    for i, (title, test_target, deps) in enumerate(task_specs):
        depends_on = [task_ids[d] for d in deps] if deps else []
        result = services.task_add(
            store,
            parent_spec=spec_ids[i],
            title=title,
            files_to_modify=["orders.py"],
            test_to_write=test_target,
            context_reqs=[req_ids[i]],
            context_specs=[spec_ids[i]],
            # CRITICAL: include the current file so qwen extends instead
            # of redefining. Without this, the append contract collapses.
            context_files=["orders.py"],
            depends_on=depends_on,
            created_by="opus_planner",
        )
        task_ids.append(result["id"])
    print(f"[plan] {len(task_ids)} tasks added")
    plan_elapsed = time.time() - t0
    print(f"[plan] planning took {plan_elapsed:.1f}s")

    # --- Execute via loom_exec --loop -------------------------------
    print("[exec] launching loom_exec --next --loop --model qwen3.5:latest ...")
    exec_t0 = time.time()
    proc = subprocess.run(
        [sys.executable, str(LOOM_DIR / "scripts" / "loom_exec"),
         "--next", "--loop", "--model", "qwen3.5:latest",
         "-p", PROJECT, "--target-dir", str(target_dir)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=2400,  # 40 min cap
    )
    exec_elapsed = time.time() - exec_t0
    print(f"[exec] elapsed {exec_elapsed:.1f}s rc={proc.returncode}")
    print("[exec] STDOUT (last 80 lines):")
    print("\n".join(proc.stdout.splitlines()[-80:]))
    if proc.stderr:
        print("[exec] STDERR (last 30 lines):")
        print("\n".join(proc.stderr.splitlines()[-30:]))

    # --- Grade against hidden 21-test suite -------------------------
    grade_dir = Path(tempfile.mkdtemp(prefix="phD_grade_"))
    shutil.copy(target_dir / "orders.py", grade_dir / "orders.py")
    shutil.copy(HIDDEN_TESTS, grade_dir / "test_orders.py")
    (grade_dir / "conftest.py").write_text(
        "import sys, os\n"
        "sys.path.insert(0, os.path.dirname(__file__))\n",
        encoding="utf-8",
    )
    grade_proc = subprocess.run(
        [sys.executable, "-m", "pytest", "test_orders.py", "-v",
         "--tb=line", "-q"],
        cwd=grade_dir, capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=120,
    )
    print()
    print("=" * 60)
    print("HIDDEN TEST GRADING (21 tests)")
    print("=" * 60)
    print(grade_proc.stdout[-2000:])
    if grade_proc.stderr:
        print("STDERR:", grade_proc.stderr[-500:])

    # parse pass count from pytest output
    import re as _re
    out = grade_proc.stdout
    passed = failed = errors = 0
    for line in out.splitlines():
        if "=" in line and ("passed" in line or "failed" in line or "error" in line):
            m = _re.search(r"(\d+)\s+passed", line)
            if m: passed = int(m.group(1))
            m = _re.search(r"(\d+)\s+failed", line)
            if m: failed = int(m.group(1))
            m = _re.search(r"(\d+)\s+error", line)
            if m: errors = int(m.group(1))

    total = passed + failed
    if total == 0:
        # collection error: assume full test count
        total = 21
    summary = {
        "phase": "D_smoke",
        "benchmark": "python-state-machine",
        "planner": "opus(manual)",
        "executor": "qwen3.5:latest",
        "passed": passed, "failed": failed, "errors": errors, "total": total,
        "pass_rate": passed / total if total else 0,
        "plan_elapsed_s": round(plan_elapsed, 1),
        "exec_elapsed_s": round(exec_elapsed, 1),
        "exec_rc": proc.returncode,
        "wall_s": round(time.time() - t0, 1),
        "target_dir": str(target_dir),
        "grade_dir": str(grade_dir),
        "orders_py_loc": len((target_dir / "orders.py").read_text(encoding="utf-8").splitlines()),
    }
    print()
    print("SUMMARY:")
    print(json.dumps(summary, indent=2))
    # Tagged output if run_id given via env
    run_id = os.environ.get("PHD_RUN_ID", "smoke")
    out_path = BAKEOFF_DIR / "runs-v2" / f"phD_run_{run_id}_summary.json"
    out_path.parent.mkdir(exist_ok=True)
    out_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(f"\nwrote: {out_path}")
    return summary


if __name__ == "__main__":
    main()
