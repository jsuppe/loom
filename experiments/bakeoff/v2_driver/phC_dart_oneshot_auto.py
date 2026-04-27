#!/usr/bin/env python3
"""
Phase C — Dart multi-file Phase D AUTO.

Tests whether the Opus-plans / qwen-executes asymmetric pipeline
transfers from Python single-file to Dart multi-file. Per-benchmark
config in `experiments/bakeoff/benchmarks/dart-orders/ground_truth/`.

Architecture:
  1. Opus reads the README, writes ONE comprehensive spec covering
     all four Dart files (types.dart, history.dart, service.dart,
     orders.dart barrel).
  2. The driver creates 4 Loom Tasks, one per target file. Each task
     references the same spec but has its own files_to_modify and a
     small per-file gating test.
  3. loom_exec --next --loop drains the queue with qwen3.5 in
     replace mode (the dart_test runner uses replace by default).
  4. Final grading runs `dart test test/orders_test.dart` against the
     hidden suite.

Default: qwen3.5:latest executor, Opus planner. Override via
PHC_EXEC_MODEL and PHC_PLANNER_MODEL env vars.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

LOOM_DIR = Path(r"C:\Users\jonsu\dev\loom")
BAKEOFF_DIR = LOOM_DIR / "experiments" / "bakeoff"
OUT_DIR = BAKEOFF_DIR / "runs-v2"
BENCHMARK_DIR = BAKEOFF_DIR / "benchmarks" / "dart-orders" / "ground_truth"
HIDDEN_TEST = BENCHMARK_DIR / "tests" / "orders_test.dart"
README = BENCHMARK_DIR / "README.md"

os.environ.setdefault("PYTHONIOENCODING", "utf-8")
if hasattr(sys.stdout, "reconfigure"):
    try: sys.stdout.reconfigure(encoding="utf-8")
    except Exception: pass

sys.path.insert(0, str(LOOM_DIR / "src"))
from store import LoomStore  # noqa
import services  # noqa


PROJECT = "phC_dart_oneshot_auto"

# Order matters: types first (no deps), then history + service (deps on types).
# The barrel `lib/orders.dart` is NOT a qwen task — the driver pre-writes it
# as a static template since it's mechanical (3 export statements). This was
# changed after the original Phase C N=5 run had qwen produce empty barrels
# in 3/5 trials, killing the chain.
TARGET_FILES = ["lib/types.dart", "lib/history.dart", "lib/service.dart"]
BARREL_PATH = "lib/orders.dart"
BARREL_CONTENT = (
    "/// orders.dart — barrel re-exporting the multi-file public API.\n"
    "/// Pre-written by the Phase C driver; not a qwen task.\n\n"
    "export 'types.dart';\n"
    "export 'history.dart';\n"
    "export 'service.dart';\n"
)

PUBSPEC = """name: orders
description: Dart bakeoff workspace.
publish_to: none
environment:
  sdk: '>=3.4.0 <4.0.0'
dev_dependencies:
  test: ^1.24.0
"""

# Tiny per-task gating tests. Each verifies the file at least imports
# and exposes the basic surface; not a deep correctness check. The
# real correctness gate is the hidden suite, run after all 4 tasks.
GATING_TESTS = {
    "lib/types.dart": '''
import 'package:test/test.dart';
import 'package:orders/types.dart';

void main() {
  test('types.dart imports and OrderStatus has 5 values', () {
    expect(OrderStatus.values.length, 5);
  });
  test('Order constructor + total works on simple input', () {
    final o = Order(
      id: 'x', customerId: 'c',
      items: [(name: 'w', price: 2.0, quantity: 3)],
    );
    expect(o.total, 6);
  });
  test('error hierarchy', () {
    expect(InvalidOrderError('x'), isA<OrderError>());
  });
}
''',
    "lib/history.dart": '''
import 'package:test/test.dart';
import 'package:orders/history.dart';
import 'package:orders/types.dart';

void main() {
  test('record + getTransitions roundtrips', () {
    final h = OrderHistory();
    h.record('o1', null, OrderStatus.new_);
    h.record('o1', OrderStatus.new_, OrderStatus.paid);
    final ts = h.getTransitions('o1');
    expect(ts.length, 2);
    expect(ts[1]['toStatus'], OrderStatus.paid);
  });
  test('unknown returns empty', () {
    expect(OrderHistory().getTransitions('nope'), isEmpty);
  });
}
''',
    "lib/service.dart": '''
import 'package:test/test.dart';
import 'package:orders/service.dart';
import 'package:orders/history.dart';
import 'package:orders/types.dart';

void main() {
  test('placeOrder and markPaid sequence', () {
    final svc = OrderService(OrderHistory());
    final o = svc.placeOrder('c', [(name: 'w', price: 1.0, quantity: 1)]);
    expect(o.status, OrderStatus.new_);
    svc.markPaid(o.id);
    expect(svc.getOrder(o.id).status, OrderStatus.paid);
  });
}
''',
}

GATING_TEST_TARGETS = {
    "lib/types.dart": "test/_gate_types.dart",
    "lib/history.dart": "test/_gate_history.dart",
    "lib/service.dart": "test/_gate_service.dart",
}


PLANNER_SYSTEM = """\
You are a senior Dart architect writing an implementation specification
for a multi-file Dart library. The downstream executor is a small
local model (qwen3.5, 9.7B parameters) that will write each file in
a single replace-mode pass. Your spec must be self-contained,
exhaustive about Dart-specific syntax, and explicit about which
symbols live in which file.

The library is split across three implementation files:

  lib/types.dart       — enum, error hierarchy, model class, Item typedef
  lib/history.dart     — OrderHistory class
  lib/service.dart     — OrderService class with transition logic

(The barrel lib/orders.dart re-exporting these three is pre-written
by the harness; do NOT include a section for it.)

For each file, give:
  - import declarations needed
  - public symbols with full signatures
  - method/getter bodies described concretely (not pseudocode)
  - field declarations (typed, with defaults where applicable)
  - any private helpers (prefix with `_`)
  - constructor behavior, including validation

Critical Dart specifics to call out for the executor:
  - `new` is reserved; use `new_` as an enum value name
  - Record types use the syntax `({String name, num price, int quantity})`
  - Errors should `implements Exception` (not `extends`)
  - Use `super.message` for forwarded constructor params in subclasses
  - The barrel file uses `export 'X.dart';` not `import`

Output ONE ```text``` code block containing the spec. Nothing before
or after the fence. Inside, organize as three sections labeled
`### lib/types.dart`, `### lib/history.dart`, `### lib/service.dart`,
in that order.
"""


def call_opus(prompt: str, model: str = "opus") -> dict:
    args = [
        "claude", "-p",
        "--no-session-persistence",
        "--dangerously-skip-permissions",
        "--output-format", "json",
        "--model", model,
        "--append-system-prompt", PLANNER_SYSTEM,
    ]
    t0 = time.time()
    proc = subprocess.run(
        args, input=prompt,
        capture_output=True, text=True,
        encoding="utf-8", errors="replace",
        timeout=600,
    )
    elapsed = time.time() - t0
    if proc.returncode != 0:
        raise RuntimeError(f"claude -p rc={proc.returncode}\n"
                           f"stderr: {proc.stderr[-500:]}")
    data = json.loads(proc.stdout)
    return {
        "content": data.get("result", ""),
        "duration_ms": data.get("duration_ms", int(elapsed * 1000)),
        "cost_usd": data.get("total_cost_usd") or data.get("cost_usd", 0),
    }


def extract_spec(opus_response: str) -> str:
    m = re.search(r"```(?:text|markdown)?\s*\n(.*?)\n```",
                  opus_response, re.DOTALL)
    return m.group(1).strip() if m else opus_response.strip()


def split_spec_by_file(spec_text: str) -> dict[str, str]:
    """Split Opus's spec into per-file sections by `### lib/...dart` headers.

    Falls back to giving each task the full spec if headers aren't present.
    """
    sections: dict[str, str] = {}
    pattern = re.compile(r"^### (lib/\S+\.dart)\s*$", re.MULTILINE)
    matches = list(pattern.finditer(spec_text))
    if not matches:
        # Fallback: every task gets the full spec
        return {f: spec_text for f in TARGET_FILES}
    for i, m in enumerate(matches):
        start = m.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(spec_text)
        sections[m.group(1)] = spec_text[start:end].strip()
    # If any target file is missing, give it the full spec
    for f in TARGET_FILES:
        sections.setdefault(f, spec_text)
    return sections


def parse_dart_test(stdout: str) -> tuple[int, int]:
    """Parse `dart test` output for passed and total test counts."""
    # dart test summary line examples:
    #   "00:00 +21: All tests passed!"
    #   "00:00 +18 -3: Some tests failed."
    #   "00:00 +0 -5 ~1: Some tests failed."
    last_line = ""
    for line in stdout.splitlines():
        if "+" in line and ":" in line:
            last_line = line
    m_pass = re.search(r"\+(\d+)", last_line)
    m_fail = re.search(r"-(\d+)", last_line)
    p = int(m_pass.group(1)) if m_pass else 0
    f = int(m_fail.group(1)) if m_fail else 0
    return p, p + f


def grade(workspace: Path) -> dict:
    """Run the hidden test suite against the workspace's lib/."""
    grade_dir = Path(tempfile.mkdtemp(prefix="phC_grade_"))
    # Copy entire workspace state
    shutil.copytree(workspace, grade_dir, dirs_exist_ok=True)
    # Drop in the hidden test file
    (grade_dir / "test").mkdir(exist_ok=True)
    shutil.copy(HIDDEN_TEST, grade_dir / "test" / "orders_test.dart")
    # Make sure pubspec deps are resolved in the grade dir
    pub_get = subprocess.run(
        ["dart", "pub", "get"], cwd=grade_dir,
        capture_output=True, text=True, timeout=180,
        encoding="utf-8", errors="replace",
        shell=(sys.platform == "win32"),
    )
    if pub_get.returncode != 0:
        return {"passed": 0, "total": 21,
                "error": f"pub get failed: {pub_get.stderr[-300:]}",
                "grade_dir": str(grade_dir)}
    # Run the hidden tests
    proc = subprocess.run(
        ["dart", "test", "test/orders_test.dart", "--reporter", "expanded"],
        cwd=grade_dir, capture_output=True, text=True, timeout=180,
        encoding="utf-8", errors="replace",
        shell=(sys.platform == "win32"),
    )
    p, total = parse_dart_test(proc.stdout)
    if total == 0:
        total = 21  # known test count
    return {
        "passed": p, "total": total,
        "pass_rate": p / total if total else 0,
        "stdout_tail": proc.stdout[-2000:],
        "grade_dir": str(grade_dir),
    }


def setup_workspace() -> Path:
    ws = Path(tempfile.mkdtemp(prefix="phC_dart_"))
    (ws / "lib").mkdir()
    (ws / "test").mkdir()
    (ws / "pubspec.yaml").write_text(PUBSPEC, encoding="utf-8")
    # Tell loom_exec to use the dart_test runner (defaults to pytest).
    (ws / ".loom-config.json").write_text(
        json.dumps({"test_runner": "dart_test", "model": "qwen3.5:latest"},
                   indent=2),
        encoding="utf-8",
    )
    # Empty placeholders so qwen has a target file path that exists
    for tf in TARGET_FILES:
        (ws / tf).write_text("", encoding="utf-8")
    # Pre-write the barrel — mechanical (3 exports), shouldn't be a qwen task
    (ws / BARREL_PATH).write_text(BARREL_CONTENT, encoding="utf-8")
    # Per-task gating tests
    for tf, gate_path in GATING_TEST_TARGETS.items():
        (ws / gate_path).write_text(GATING_TESTS[tf], encoding="utf-8")
    # Resolve dependencies once up-front
    pub = subprocess.run(
        ["dart", "pub", "get"], cwd=ws,
        capture_output=True, text=True, timeout=180,
        encoding="utf-8", errors="replace",
        shell=(sys.platform == "win32"),
    )
    if pub.returncode != 0:
        raise RuntimeError(f"pub get failed in workspace: {pub.stderr[-500:]}")
    return ws


def run_one(run_id: str = "1") -> dict:
    t0 = time.time()
    workspace = setup_workspace()
    print(f"[setup] workspace: {workspace}")

    # Reset Loom store
    store_dir = Path.home() / ".openclaw" / "loom" / PROJECT
    if store_dir.exists():
        shutil.rmtree(store_dir)
    store = LoomStore(project=PROJECT)

    # Step 1: Opus authors the spec
    print(f"[opus] calling claude -p --model opus on README ...")
    readme = README.read_text(encoding="utf-8")
    planner_prompt = (
        f"Below is a benchmark README that describes a four-file Dart "
        f"library. Write a complete implementation spec, organized as "
        f"four `### lib/...dart` sections so a downstream executor "
        f"model can produce each file in a single replace pass. Output "
        f"ONLY a ```text``` block.\n\n"
        f"---README---\n{readme}\n---END README---"
    )
    opus_t0 = time.time()
    opus_resp = call_opus(planner_prompt)
    opus_elapsed = time.time() - opus_t0
    spec_text = extract_spec(opus_resp["content"])
    sections = split_spec_by_file(spec_text)
    print(f"[opus] {opus_elapsed:.1f}s  cost=${opus_resp['cost_usd']:.4f}  "
          f"spec_chars={len(spec_text)}  files_with_sections={len(sections)}")

    # Step 2: Loom seeding.
    # Tier 2 #4: each task sees the FULL architectural spec, not a
    # per-file slice. Previously qwen3.5 invented `History<T>` and
    # similar structures because it only saw the lib/history.dart
    # slice. With the full spec, qwen knows the cross-file shape:
    # what `OrderHistory` should look like in concert with `Order`.
    req = services.extract(
        store, domain="behavior",
        value="Implement the dart-orders multi-file library as specified.",
        rationale="Phase C end-to-end test of asymmetric pipeline on Dart.",
    )
    spec = services.spec_add(store, req["req_id"], spec_text)

    task_ids = []
    for i, tf in enumerate(TARGET_FILES):
        depends = [task_ids[i - 1]] if task_ids else []
        # Title points the executor at the file's section header in the
        # full spec; spec text contains every `### lib/X.dart` section.
        result = services.task_add(
            store,
            parent_spec=spec["spec_id"],
            title=f"Implement {tf} per the section labeled `### {tf}` in the spec",
            files_to_modify=[tf],
            test_to_write=GATING_TEST_TARGETS[tf],
            context_reqs=[req["req_id"]],
            context_specs=[spec["spec_id"]],
            context_files=[tf],
            depends_on=depends,
            size_budget_files=1,
            size_budget_loc=300,
            created_by="opus_planner_dart",
        )
        task_ids.append(result["id"])

    # Step 3: loom_exec — qwen drains the queue
    exec_t0 = time.time()
    exec_proc = subprocess.run(
        [sys.executable, str(LOOM_DIR / "scripts" / "loom_exec"),
         "--next", "--loop",
         "--model", os.environ.get("PHC_EXEC_MODEL", "qwen3.5:latest"),
         "-p", PROJECT, "--target-dir", str(workspace),
         # Tell loom_exec the runner is dart_test, not pytest
         ],
        capture_output=True, text=True,
        encoding="utf-8", errors="replace",
        timeout=900,
    )
    exec_elapsed = time.time() - exec_t0
    print(f"[exec] {exec_elapsed:.1f}s rc={exec_proc.returncode}")
    print("[exec] tail:")
    print("\n".join(exec_proc.stdout.splitlines()[-30:]))

    # Step 4: hidden grading
    g = grade(workspace)
    print(f"[grade] pass={g['passed']}/{g['total']}")

    # Final orders.dart structure summary
    file_sizes = {}
    for tf in TARGET_FILES:
        p = workspace / tf
        if p.exists():
            file_sizes[tf] = len(p.read_text(encoding="utf-8"))

    summary = {
        "phase": "C_dart_oneshot_auto",
        "run_id": run_id,
        "benchmark": "dart-orders",
        "planner": "opus(claude -p)",
        "executor": os.environ.get("PHC_EXEC_MODEL", "qwen3.5:latest"),
        "passed": g["passed"], "total": g["total"],
        "pass_rate": g["pass_rate"],
        "opus_duration_s": round(opus_elapsed, 1),
        "opus_cost_usd": opus_resp["cost_usd"],
        "spec_chars": len(spec_text),
        "exec_duration_s": round(exec_elapsed, 1),
        "exec_rc": exec_proc.returncode,
        "wall_s": round(time.time() - t0, 1),
        "workspace": str(workspace),
        "grade_dir": g["grade_dir"],
        "file_sizes": file_sizes,
        "spec_sections_found": list(sections.keys()),
        "exec_stdout_tail": "\n".join(exec_proc.stdout.splitlines()[-50:]),
        "grade_stdout_tail": g.get("stdout_tail", ""),
    }
    out_path = OUT_DIR / f"phC_dart_run{run_id}_summary.json"
    out_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(f"\nSUMMARY: pass={g['passed']}/{g['total']}  "
          f"opus=${opus_resp['cost_usd']:.4f}+{opus_elapsed:.1f}s  "
          f"qwen={exec_elapsed:.1f}s  wall={summary['wall_s']}s")
    print(f"wrote: {out_path}")
    return summary


if __name__ == "__main__":
    rid = sys.argv[1] if len(sys.argv) > 1 else "smoke"
    run_one(rid)
