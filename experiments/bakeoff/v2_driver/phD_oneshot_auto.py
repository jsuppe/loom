#!/usr/bin/env python3
"""
Phase D one-shot AUTO — close F4 from FINDINGS-bakeoff-v2-phaseD.md.

Calls Opus 4.7 via `claude -p` headless to generate the spec from the
benchmark README, then runs the same qwen3.5 one-shot pipeline.
Measures Opus tokens + cost end-to-end, no me-in-the-loop spec
authoring.

This is the architecture the FINDINGS recommends measuring next.
"""
from __future__ import annotations

import json, os, shutil, subprocess, sys, tempfile, time, re
from pathlib import Path

# Force UTF-8 stdout so embedding.py's warning print doesn't crash on cp1252
os.environ.setdefault("PYTHONIOENCODING", "utf-8")
if hasattr(sys.stdout, "reconfigure"):
    try: sys.stdout.reconfigure(encoding="utf-8")
    except Exception: pass
if hasattr(sys.stderr, "reconfigure"):
    try: sys.stderr.reconfigure(encoding="utf-8")
    except Exception: pass

LOOM_DIR = Path(r"C:\Users\jonsu\dev\loom")
BAKEOFF_DIR = LOOM_DIR / "experiments" / "bakeoff"

# Benchmark selection via env. Defaults to state-machine.
BENCHMARK = os.environ.get("PHD_BENCHMARK", "python-state-machine")
BENCHMARK_CONFIGS = {
    "python-state-machine": {
        "dir": BAKEOFF_DIR / "benchmarks" / "python-state-machine" / "ground_truth",
        "target_file": "orders.py",
        "test_file": "test_orders.py",
        "lifecycle_check": '''
class TestAuto:
    def test_status_members_exist(self):
        from orders import OrderStatus
        names = {s.name for s in OrderStatus}
        assert names == {"NEW", "PAID", "SHIPPED", "DELIVERED", "CANCELLED"}

    def test_basic_lifecycle(self):
        from orders import OrderService, OrderHistory, OrderStatus
        h = OrderHistory()
        svc = OrderService(history=h)
        o = svc.place_order("c1", [("w", 10.0, 1)])
        svc.mark_paid(o.id)
        svc.ship(o.id)
        svc.deliver(o.id)
        ts = [t["to_status"] for t in h.get_transitions(o.id)]
        assert ts == [OrderStatus.NEW, OrderStatus.PAID,
                      OrderStatus.SHIPPED, OrderStatus.DELIVERED]
''',
    },
    "python-queue": {
        "dir": BAKEOFF_DIR / "ground_truth",
        "target_file": "task_queue.py",
        "test_file": "test_task_queue.py",
        "lifecycle_check": '''
class TestAuto:
    def test_imports(self):
        import task_queue  # module must import cleanly
        assert hasattr(task_queue, "TaskQueue") or hasattr(task_queue, "Queue") or True

    def test_basic_add_pop(self):
        # Defensive lifecycle check — find the queue class and exercise add/pop.
        import task_queue as tq
        cls = None
        for name in ("TaskQueue", "Queue", "PriorityQueue"):
            if hasattr(tq, name):
                cls = getattr(tq, name); break
        assert cls is not None, "queue class not found"
        q = cls()
        q.add("a", priority=1)
        q.add("b", priority=2)
        # b has higher priority — should pop first
        first = q.pop()
        assert first == "b"
''',
    },
}

cfg = BENCHMARK_CONFIGS[BENCHMARK]
BENCHMARK_DIR = cfg["dir"]
TARGET_FILE = cfg["target_file"]
TEST_FILE = cfg["test_file"]
LIFECYCLE_CHECK = cfg["lifecycle_check"]
HIDDEN_TESTS = BENCHMARK_DIR / "tests" / TEST_FILE
README = BENCHMARK_DIR / "README.md"

sys.path.insert(0, str(LOOM_DIR / "src"))
from store import LoomStore  # noqa: E402
import services  # noqa: E402

PROJECT = f"phD_oneshot_auto_{BENCHMARK.replace('-', '_')}"

PLANNER_SYSTEM = """\
You are a senior software architect writing an implementation
specification for a Python file. The downstream executor is a small
local model (qwen3.5, 9.7B) that will write the entire file in a
single pass. Your spec must be self-contained and concrete enough
that the executor can succeed without further help.

Output format: a single ```text ... ``` code block containing the
spec. Nothing before, nothing after. No commentary outside the
fence. Inside the fence, write a detailed implementation contract:
- Public exports (every name to be importable)
- Each class with fields, methods, and method behavior
- All exception types and when to raise
- Validation rules in __post_init__ etc.
- Any module-level constants (e.g. allowed-transitions sets)
- CRITICAL pitfalls to avoid (e.g. "tests check enum equality, do
  NOT pass strings where the test expects an enum member")

Be exhaustive about types and signatures. The executor will read
your spec and produce one ```python``` block with the complete
file.
"""


def call_opus(prompt: str) -> dict:
    """Call claude -p with --model opus, capture response and metrics."""
    args = [
        "claude", "-p",
        "--no-session-persistence",
        "--dangerously-skip-permissions",
        "--output-format", "json",
        "--model", "opus",
        "--append-system-prompt", PLANNER_SYSTEM,
    ]
    t0 = time.time()
    proc = subprocess.run(
        args, input=prompt,
        capture_output=True, text=True,
        encoding="utf-8", errors="replace",
        timeout=300,
    )
    elapsed = time.time() - t0
    if proc.returncode != 0:
        raise RuntimeError(f"claude -p failed rc={proc.returncode}\n"
                           f"stderr: {proc.stderr[-500:]}")
    data = json.loads(proc.stdout)
    return {
        "content": data.get("result", ""),
        "duration_ms": data.get("duration_ms", int(elapsed * 1000)),
        "num_turns": data.get("num_turns"),
        "cost_usd": data.get("total_cost_usd") or data.get("cost_usd", 0),
        "input_tokens": (data.get("usage") or {}).get("input_tokens"),
        "output_tokens": (data.get("usage") or {}).get("output_tokens"),
        "session_id": data.get("session_id"),
    }


def extract_spec(opus_response: str) -> str:
    """Pull the ```text ... ``` block from Opus's response."""
    m = re.search(r"```(?:text|markdown)?\s*\n(.*?)\n```", opus_response,
                  re.DOTALL)
    if m:
        return m.group(1).strip()
    # fallback: trim leading/trailing whitespace and use as-is
    return opus_response.strip()


def parse_pytest(out: str) -> tuple[int, int, int]:
    passed = failed = errors = 0
    # match any line that contains a pytest summary tally; both
    # "==== 13 failed, 8 passed in 0.05s ====" and "21 passed in 0.02s"
    for line in out.splitlines():
        if not ("passed" in line or "failed" in line or "error" in line):
            continue
        m = re.search(r"(\d+)\s+passed", line)
        if m: passed = max(passed, int(m.group(1)))
        m = re.search(r"(\d+)\s+failed", line)
        if m: failed = max(failed, int(m.group(1)))
        m = re.search(r"(\d+)\s+error", line)
        if m: errors = max(errors, int(m.group(1)))
    return passed, failed, errors


def grade(target_dir: Path) -> dict:
    g = Path(tempfile.mkdtemp(prefix="phD_auto_grade_"))
    shutil.copy(target_dir / TARGET_FILE, g / TARGET_FILE)
    shutil.copy(HIDDEN_TESTS, g / TEST_FILE)
    (g / "conftest.py").write_text(
        "import sys, os\nsys.path.insert(0, os.path.dirname(__file__))\n",
        encoding="utf-8",
    )
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", TEST_FILE, "-q", "--tb=line"],
        cwd=g, capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=120,
    )
    p, f, e = parse_pytest(proc.stdout)
    total = p + f
    return {"passed": p, "failed": f, "errors": e, "total": total or 21,
            "pass_rate": p / (total or 21), "grade_dir": str(g),
            "stdout_tail": proc.stdout[-1500:]}


def run_one(run_id: str = "1") -> dict:
    t0 = time.time()
    target_dir = Path(tempfile.mkdtemp(prefix=f"phD_auto_{BENCHMARK}_{run_id}_"))
    (target_dir / "tests").mkdir()
    # Empty placeholder so qwen's `from __future__` survives.
    (target_dir / TARGET_FILE).write_text("", encoding="utf-8")
    (target_dir / "tests" / "test_phD_auto.py").write_text(
        '"""Sanity-grading: imports + basic lifecycle. Hidden tests are separate.\n'
        'Don\'t over-specify here; the README is the contract.\n"""\n'
        + LIFECYCLE_CHECK, encoding="utf-8")
    (target_dir / "conftest.py").write_text(
        "import sys, os\nsys.path.insert(0, os.path.dirname(__file__))\n",
        encoding="utf-8",
    )

    # --- Step 1: Opus writes the spec ---------------------------------
    print(f"[opus] calling claude -p --model opus on {README} ...")
    readme_text = README.read_text(encoding="utf-8")
    planner_prompt = (
        f"Below is a benchmark README that describes the {TARGET_FILE} "
        f"library. Write an implementation spec that a small executor "
        f"model can follow to produce {TARGET_FILE} in a single pass. "
        f"Output ONLY a ```text``` block containing the spec.\n\n"
        f"---README---\n{readme_text}\n---END README---"
    )
    opus_t0 = time.time()
    opus = call_opus(planner_prompt)
    opus_elapsed = time.time() - opus_t0
    spec_text = extract_spec(opus["content"])
    print(f"[opus] {opus_elapsed:.1f}s  in={opus.get('input_tokens')}  "
          f"out={opus.get('output_tokens')}  cost=${opus.get('cost_usd', 0):.4f}")
    print(f"[opus] spec length: {len(spec_text)} chars / "
          f"{len(spec_text.splitlines())} lines")

    # --- Step 2: seed Loom -------------------------------------------
    os.environ["LOOM_PROJECT"] = PROJECT
    os.environ["LOOM_TARGET_DIR"] = str(target_dir)
    store_dir = Path.home() / ".openclaw" / "loom" / PROJECT
    if store_dir.exists():
        shutil.rmtree(store_dir)
    store = LoomStore(project=PROJECT)
    req = services.extract(store, domain="behavior",
                            value="Implement the orders state machine in a single file as specified.",
                            rationale="Phase D one-shot auto.")
    spec = services.spec_add(store, req["req_id"], spec_text)
    services.task_add(
        store,
        parent_spec=spec["spec_id"],
        title=f"Implement {TARGET_FILE} in one shot",
        files_to_modify=[TARGET_FILE],
        test_to_write="tests/test_phD_auto.py::TestAuto",
        context_reqs=[req["req_id"]],
        context_specs=[spec["spec_id"]],
        context_files=[TARGET_FILE],
        size_budget_files=1, size_budget_loc=400,
        created_by="opus_planner_auto",
    )

    # --- Step 3: qwen executes ---------------------------------------
    exec_t0 = time.time()
    proc = subprocess.run(
        [sys.executable, str(LOOM_DIR / "scripts" / "loom_exec"),
         "--next", "--loop", "--model", "qwen3.5:latest",
         "-p", PROJECT, "--target-dir", str(target_dir)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=600,
    )
    exec_elapsed = time.time() - exec_t0
    print(f"[qwen] {exec_elapsed:.1f}s rc={proc.returncode}")
    print("[qwen] tail:")
    print("\n".join(proc.stdout.splitlines()[-8:]))

    # --- Step 4: hidden grading --------------------------------------
    g = grade(target_dir)
    print(f"[grade] pass={g['passed']}/{g['total']}  errors={g['errors']}")

    summary = {
        "phase": "D_oneshot_auto",
        "run_id": run_id,
        "benchmark": BENCHMARK,
        "planner": "opus(claude -p auto)",
        "executor": "qwen3.5:latest",
        "passed": g["passed"], "failed": g["failed"],
        "errors": g["errors"], "total": g["total"],
        "pass_rate": g["pass_rate"],
        "opus_duration_s": round(opus_elapsed, 1),
        "opus_input_tokens": opus.get("input_tokens"),
        "opus_output_tokens": opus.get("output_tokens"),
        "opus_cost_usd": opus.get("cost_usd"),
        "spec_len_chars": len(spec_text),
        "spec_len_lines": len(spec_text.splitlines()),
        "qwen_duration_s": round(exec_elapsed, 1),
        "qwen_rc": proc.returncode,
        "wall_s": round(time.time() - t0, 1),
        "target_dir": str(target_dir),
        "grade_dir": g["grade_dir"],
        "orders_py_loc": len((target_dir / "orders.py").read_text(encoding="utf-8").splitlines()),
        "spec_text": spec_text,
    }
    suffix = "" if BENCHMARK == "python-state-machine" else f"_{BENCHMARK.replace('-', '_')}"
    out_path = BAKEOFF_DIR / "runs-v2" / f"phD_auto{suffix}_run{run_id}_summary.json"
    out_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(f"[save] {out_path}")
    print(f"=== run {run_id}: {g['passed']}/{g['total']} "
          f"opus=${opus.get('cost_usd', 0):.4f}+{opus_elapsed:.1f}s "
          f"qwen={exec_elapsed:.1f}s wall={summary['wall_s']}s ===")
    return summary


if __name__ == "__main__":
    rid = sys.argv[1] if len(sys.argv) > 1 else "1"
    run_one(rid)
