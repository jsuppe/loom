#!/usr/bin/env python3
"""
Phase D one-shot — single task, full spec, qwen3.5 writes orders.py once.

Removes the multi-task decomposition variable. Tests whether qwen3.5 can
handle the entire state-machine benchmark in a single prompt — which
matches the gaps/ Task-1 (write from spec) configuration that scored 14/14.

If this works (>=18/21), the multi-task pipeline failure is decomposition-
induced. If this also fails, qwen3.5 just can't do this benchmark.
"""
from __future__ import annotations

import json, os, shutil, subprocess, sys, tempfile, time, re
from pathlib import Path

LOOM_DIR = Path(r"C:\Users\jonsu\dev\loom")
BAKEOFF_DIR = LOOM_DIR / "experiments" / "bakeoff"
BENCHMARK_DIR = BAKEOFF_DIR / "benchmarks" / "python-state-machine" / "ground_truth"
HIDDEN_TESTS = BENCHMARK_DIR / "tests" / "test_orders.py"

sys.path.insert(0, str(LOOM_DIR / "src"))
from store import LoomStore  # noqa: E402
import services  # noqa: E402

PROJECT = "phD_oneshot"

FULL_SPEC = """\
Implement a single-file `orders.py` for a small order-processing state
machine. The file MUST export EXACTLY these names:
  Order, OrderStatus, OrderService, OrderHistory,
  InvalidTransitionError, OrderNotFoundError, InvalidOrderError

REQUIREMENTS:

1. OrderStatus is an Enum with members:
   NEW='new', PAID='paid', SHIPPED='shipped', DELIVERED='delivered', CANCELLED='cancelled'

2. Exception hierarchy:
   class OrderError(Exception)
   class InvalidOrderError(OrderError)
   class OrderNotFoundError(OrderError)
   class InvalidTransitionError(OrderError)

3. Order is a @dataclass with fields:
   - id: str
   - customer_id: str (must be a non-empty str)
   - items: list of (name: str, price: float, quantity: int) tuples
     where name is non-empty str, price > 0, quantity >= 1
   - status: OrderStatus = OrderStatus.NEW
   In __post_init__, validate: customer_id non-empty str, items non-empty,
   each item is a 3-tuple with the rules above. Raise InvalidOrderError
   if any check fails.
   @property total -> float = sum(price * qty for (_, price, qty) in items)

4. OrderHistory:
   __init__: self._entries: dict[str, list[dict]] = {}; self._counter = itertools.count()
   record(order_id, from_status, to_status):
     ts = next(self._counter)
     self._entries.setdefault(order_id, []).append(
       {"from_status": from_status, "to_status": to_status, "timestamp": ts}
     )
   get_transitions(order_id) -> list[dict]:
     return list(self._entries.get(order_id, []))   # NEVER raises

5. _ALLOWED_TRANSITIONS (module-level set of (OrderStatus, OrderStatus) tuples):
   (NEW, PAID), (PAID, SHIPPED), (SHIPPED, DELIVERED),
   (NEW, CANCELLED), (PAID, CANCELLED)

6. OrderService:
   __init__(history): stash history; self._orders: dict[str, Order] = {};
     self._id_counter = itertools.count(1)
   _next_id(): return f"ord-{next(self._id_counter):06d}"
   _get(order_id) -> Order: try return self._orders[order_id] except KeyError
     raise OrderNotFoundError(...)
   _transition(order, to_status):
     if (order.status, to_status) NOT IN _ALLOWED_TRANSITIONS:
       raise InvalidTransitionError(...)
     from_status = order.status
     order.status = to_status
     self._history.record(order.id, from_status, to_status)
   place_order(customer_id, items) -> Order:
     order_id = self._next_id()
     order = Order(id=order_id, customer_id=customer_id, items=items)
     self._orders[order_id] = order
     self._history.record(order_id, None, OrderStatus.NEW)
     return order
   get_order(order_id) -> Order: return self._get(order_id)
   mark_paid(order_id): self._transition(self._get(order_id), OrderStatus.PAID)
   ship(order_id):       self._transition(self._get(order_id), OrderStatus.SHIPPED)
   deliver(order_id):    self._transition(self._get(order_id), OrderStatus.DELIVERED)
   cancel(order_id):     self._transition(self._get(order_id), OrderStatus.CANCELLED)

CRITICAL: history.record() and Order.status MUST use OrderStatus enum members,
NOT raw strings. The tests check `t["to_status"] == OrderStatus.PAID` (enum
equality), so passing the string "paid" will fail.

OUTPUT: a single ```python ... ``` code block containing the COMPLETE
orders.py file. Replace the placeholder content entirely.
"""


def parse_pytest(out: str) -> tuple[int, int, int]:
    passed = failed = errors = 0
    for line in out.splitlines():
        if "=" in line and ("passed" in line or "failed" in line or "error" in line):
            m = re.search(r"(\d+)\s+passed", line)
            if m: passed = int(m.group(1))
            m = re.search(r"(\d+)\s+failed", line)
            if m: failed = int(m.group(1))
            m = re.search(r"(\d+)\s+error", line)
            if m: errors = int(m.group(1))
    return passed, failed, errors


def grade(target_dir: Path) -> dict:
    grade_dir = Path(tempfile.mkdtemp(prefix="phD_oneshot_grade_"))
    shutil.copy(target_dir / "orders.py", grade_dir / "orders.py")
    shutil.copy(HIDDEN_TESTS, grade_dir / "test_orders.py")
    (grade_dir / "conftest.py").write_text(
        "import sys, os\nsys.path.insert(0, os.path.dirname(__file__))\n",
        encoding="utf-8",
    )
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "test_orders.py", "-v", "--tb=line", "-q"],
        cwd=grade_dir, capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=120,
    )
    p, f, e = parse_pytest(proc.stdout)
    total = p + f
    return {
        "passed": p, "failed": f, "errors": e,
        "total": total or 21,
        "pass_rate": p / (total or 21),
        "stdout_tail": proc.stdout[-1500:],
        "grade_dir": str(grade_dir),
    }


def run_oneshot(run_id: str = "1") -> dict:
    t0 = time.time()
    target_dir = Path(tempfile.mkdtemp(prefix=f"phD_oneshot_{run_id}_"))
    (target_dir / "tests").mkdir()

    # placeholder orders.py and a single grading test
    (target_dir / "orders.py").write_text(
        '"""orders.py — to be written by qwen3.5 in a single shot"""\n',
        encoding="utf-8",
    )
    # task-internal grading: import + status enum existence (cheap sanity)
    (target_dir / "tests" / "test_phD_oneshot.py").write_text('''
"""one-shot grading: ensure imports succeed and basic state machine runs."""
import pytest
from orders import (
    Order, OrderStatus, OrderService, OrderHistory,
    InvalidTransitionError, OrderNotFoundError, InvalidOrderError,
)


class TestOneShot:
    def test_imports(self):
        assert OrderStatus.NEW.value == "new"
        assert OrderStatus.CANCELLED.value == "cancelled"

    def test_basic_lifecycle(self):
        h = OrderHistory()
        svc = OrderService(history=h)
        o = svc.place_order("c1", [("w", 10.0, 1)])
        svc.mark_paid(o.id)
        svc.ship(o.id)
        svc.deliver(o.id)
        ts = [t["to_status"] for t in h.get_transitions(o.id)]
        assert ts == [OrderStatus.NEW, OrderStatus.PAID,
                      OrderStatus.SHIPPED, OrderStatus.DELIVERED]
''', encoding="utf-8")
    (target_dir / "conftest.py").write_text(
        "import sys, os\nsys.path.insert(0, os.path.dirname(__file__))\n",
        encoding="utf-8",
    )

    # Loom store
    os.environ["LOOM_PROJECT"] = PROJECT
    os.environ["LOOM_TARGET_DIR"] = str(target_dir)
    store_dir = Path.home() / ".openclaw" / "loom" / PROJECT
    if store_dir.exists():
        shutil.rmtree(store_dir)
    store = LoomStore(project=PROJECT)

    # one req, one spec, one task
    req = services.extract(store, domain="behavior",
                            value="Implement the orders state machine in a single file.",
                            rationale="One-shot architecture test.")
    spec = services.spec_add(store, req["req_id"], FULL_SPEC)
    services.task_add(
        store,
        parent_spec=spec["spec_id"],
        title="Implement orders.py state machine in one shot",
        files_to_modify=["orders.py"],
        test_to_write="tests/test_phD_oneshot.py::TestOneShot",
        context_reqs=[req["req_id"]],
        context_specs=[spec["spec_id"]],
        context_files=["orders.py"],
        size_budget_files=1,
        size_budget_loc=400,
        created_by="opus_planner",
    )

    plan_elapsed = time.time() - t0
    print(f"[plan] {plan_elapsed:.1f}s")

    exec_t0 = time.time()
    proc = subprocess.run(
        [sys.executable, str(LOOM_DIR / "scripts" / "loom_exec"),
         "--next", "--loop", "--model", "qwen3.5:latest",
         "-p", PROJECT, "--target-dir", str(target_dir)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=600,
    )
    exec_elapsed = time.time() - exec_t0
    print(f"[exec] {exec_elapsed:.1f}s rc={proc.returncode}")
    print("[exec] stdout tail:")
    print("\n".join(proc.stdout.splitlines()[-25:]))

    # Hidden-test grading
    g = grade(target_dir)

    summary = {
        "phase": "D_oneshot",
        "run_id": run_id,
        "benchmark": "python-state-machine",
        "executor": "qwen3.5:latest",
        "passed": g["passed"], "failed": g["failed"],
        "errors": g["errors"], "total": g["total"],
        "pass_rate": g["pass_rate"],
        "plan_elapsed_s": round(plan_elapsed, 1),
        "exec_elapsed_s": round(exec_elapsed, 1),
        "wall_s": round(time.time() - t0, 1),
        "exec_rc": proc.returncode,
        "target_dir": str(target_dir),
        "grade_dir": g["grade_dir"],
        "orders_py_loc": len((target_dir / "orders.py").read_text(encoding="utf-8").splitlines()),
    }
    out_path = BAKEOFF_DIR / "runs-v2" / f"phD_oneshot_run{run_id}_summary.json"
    out_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(f"\nSUMMARY: pass={g['passed']}/{g['total']} ({g['pass_rate']*100:.0f}%)  "
          f"errors={g['errors']}  wall={summary['wall_s']}s  loc={summary['orders_py_loc']}")
    return summary


if __name__ == "__main__":
    rid = sys.argv[1] if len(sys.argv) > 1 else "1"
    run_oneshot(rid)
