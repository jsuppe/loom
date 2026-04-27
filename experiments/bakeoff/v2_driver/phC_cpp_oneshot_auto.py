#!/usr/bin/env python3
"""
Phase C — C++ single-header Phase D AUTO.

Tests whether the Opus-plans / qwen-executes asymmetric pipeline
transfers from Python single-file to C++ header-only. Per-benchmark
config in `experiments/bakeoff/benchmarks/cpp-orders/ground_truth/`.

Architecture:
  1. Opus reads the README, writes ONE comprehensive spec covering the
     single-header API.
  2. The driver creates ONE Loom Task targeting `include/orders.hpp`
     in replace mode (an inline custom runner does the build+test).
  3. loom_exec invokes qwen with the spec; qwen writes the entire
     header in one pass.
  4. Final grading: `g++ -std=c++20 -I include test/orders_test.cpp
     -o test_runner && ./test_runner`. Stdout reports `N passed, M failed`.

Default executor: qwen2.5-coder:32b (code-specialized; see Phase C
Dart finding that qwen3.5 invented missing dependencies).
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
BENCHMARK_DIR = BAKEOFF_DIR / "benchmarks" / "cpp-orders" / "ground_truth"
HIDDEN_TEST = BENCHMARK_DIR / "tests" / "orders_test.cpp"
README = BENCHMARK_DIR / "README.md"

os.environ.setdefault("PYTHONIOENCODING", "utf-8")
if hasattr(sys.stdout, "reconfigure"):
    try: sys.stdout.reconfigure(encoding="utf-8")
    except Exception: pass



PROJECT = "phC_cpp_oneshot_auto"
TARGET_FILE = "include/orders.hpp"
OLLAMA_URL = "http://localhost:11434/api/generate"


PLANNER_SYSTEM = """\
You are a senior C++20 architect writing an implementation
specification for a single-header library. The downstream executor
is a small local model (default qwen2.5-coder:32b) that will write
the entire header file in one replace-mode pass.

Critical C++20 specifics for the executor:
  - Header-only: ONE file, `#pragma once` at top.
  - Standard library only — do NOT use third-party deps (boost,
    fmt, doctest, Catch2, equatable, etc.). The workspace pubspec
    has nothing extra installed.
  - Exception hierarchy: each derived class extends the previous
    via `using ParentError::ParentError;` to inherit constructors.
  - `Order::status` is mutable; constructor validates.
  - Use `std::optional<OrderStatus>` for nullable from_status in
    history.
  - Use `std::ostringstream` + `std::setw(6) + std::setfill('0')`
    for the `ord-NNNNNN` id format.
  - Allowed transitions stored as `std::set<std::pair<OrderStatus,
    OrderStatus>>`.

Output ONE ```cpp``` (or ```c++```) code block containing the
complete header file. Nothing before or after the fence. The
executor model will write the file verbatim from your code block.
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
    """Pull a fenced block out, prefer ```text``` then ```cpp```."""
    for fence in ("text", "markdown", "cpp", "c++"):
        m = re.search(rf"```{re.escape(fence)}\s*\n(.*?)\n```",
                      opus_response, re.DOTALL)
        if m: return m.group(1).strip()
    m = re.search(r"```\s*\n(.*?)\n```", opus_response, re.DOTALL)
    return m.group(1).strip() if m else opus_response.strip()


def parse_runner_output(stdout: str) -> tuple[int, int]:
    """Parse our tiny test runner's `N passed, M failed` summary."""
    p = f = 0
    for line in stdout.splitlines():
        m = re.search(r"(\d+)\s+passed,\s*(\d+)\s+failed", line)
        if m:
            p, f = int(m.group(1)), int(m.group(2))
            break
    return p, p + f


def grade(workspace: Path) -> dict:
    """Compile the header against the hidden test, then run."""
    grade_dir = Path(tempfile.mkdtemp(prefix="phC_cpp_grade_"))
    # Copy the produced header
    (grade_dir / "include").mkdir()
    shutil.copy(workspace / TARGET_FILE, grade_dir / TARGET_FILE)
    # Drop in the hidden test file
    (grade_dir / "test").mkdir()
    shutil.copy(HIDDEN_TEST, grade_dir / "test" / "orders_test.cpp")
    # Compile
    compile_proc = subprocess.run(
        ["g++", "-std=c++20", "-I", "include",
         "test/orders_test.cpp", "-o", "test_runner.exe"],
        cwd=grade_dir, capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=120,
        shell=(sys.platform == "win32"),
    )
    if compile_proc.returncode != 0:
        return {"passed": 0, "total": 21,
                "compile_failed": True,
                "stdout_tail": compile_proc.stderr[-2000:],
                "grade_dir": str(grade_dir)}
    # Run
    run_proc = subprocess.run(
        [str(grade_dir / "test_runner.exe")],
        cwd=grade_dir, capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=60,
        shell=(sys.platform == "win32"),
    )
    p, total = parse_runner_output(run_proc.stdout)
    if total == 0:
        total = 21
    return {
        "passed": p, "total": total,
        "pass_rate": p / total if total else 0,
        "compile_failed": False,
        "stdout_tail": run_proc.stdout[-2000:] + run_proc.stderr[-1000:],
        "grade_dir": str(grade_dir),
    }


def setup_workspace() -> Path:
    ws = Path(tempfile.mkdtemp(prefix="phC_cpp_"))
    (ws / "include").mkdir()
    (ws / "test").mkdir()
    return ws


def call_ollama(prompt: str, model: str) -> dict:
    """Direct Ollama call — bypasses loom_exec since .cpp gating
    doesn't fit the pytest/dart_test runner contracts."""
    import urllib.request
    body = json.dumps({
        "model": model,
        "prompt": prompt,
        "stream": False,
        "options": {"temperature": 0},
    }).encode()
    req = urllib.request.Request(OLLAMA_URL, data=body,
                                  headers={"Content-Type": "application/json"})
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=600) as resp:
        data = json.loads(resp.read().decode())
    return {"response": data.get("response", ""),
            "elapsed_s": round(time.time() - t0, 1)}


def extract_cpp(text: str) -> str:
    """Pull a C++ code block from qwen's response."""
    for fence in ("cpp", "c++"):
        m = re.search(rf"```{re.escape(fence)}\s*\n(.*?)\n```",
                      text, re.DOTALL)
        if m: return m.group(1).strip()
    m = re.search(r"```\s*\n(.*?)\n```", text, re.DOTALL)
    return m.group(1).strip() if m else text.strip()


def run_one(run_id: str = "smoke") -> dict:
    t0 = time.time()
    workspace = setup_workspace()
    print(f"[setup] workspace: {workspace}")

    # Step 1: Opus authors the spec
    print(f"[opus] reading README...")
    readme = README.read_text(encoding="utf-8")
    planner_prompt = (
        f"Below is the README that describes the cpp-orders header. "
        f"Write the complete `include/orders.hpp` file ready for "
        f"the executor model to emit verbatim. Single ```cpp``` block, "
        f"contents go directly into the file.\n\n"
        f"---README---\n{readme}\n---END README---"
    )
    opus_t0 = time.time()
    opus_resp = call_opus(planner_prompt)
    opus_elapsed = time.time() - opus_t0
    spec_text = extract_spec(opus_resp["content"])
    print(f"[opus] {opus_elapsed:.1f}s  cost=${opus_resp['cost_usd']:.4f}  "
          f"spec_chars={len(spec_text)}")

    # Step 2: qwen writes the header (direct Ollama call, bypasses loom_exec)
    exec_model = os.environ.get("PHC_EXEC_MODEL", "qwen2.5-coder:32b")
    qwen_prompt = (
        f"You are writing the file `{TARGET_FILE}` per the spec below. "
        f"Output ONE ```cpp``` code block containing the COMPLETE header "
        f"file, ready to write to disk. Standard library only — no "
        f"external dependencies. Nothing before or after the fence.\n\n"
        f"---SPEC---\n{spec_text}\n---END SPEC---"
    )
    print(f"[qwen] calling {exec_model}...")
    qwen_resp = call_ollama(qwen_prompt, exec_model)
    code = extract_cpp(qwen_resp["response"])
    (workspace / TARGET_FILE).write_text(code, encoding="utf-8")
    print(f"[qwen] {qwen_resp['elapsed_s']}s, {len(code)} chars written")

    exec_elapsed = qwen_resp["elapsed_s"]
    target_size = (workspace / TARGET_FILE).stat().st_size

    # Step 3: hidden grading — g++ compile + run
    g = grade(workspace)
    print(f"[grade] pass={g['passed']}/{g['total']}  "
          f"compile_failed={g['compile_failed']}")

    summary = {
        "phase": "C_cpp_oneshot_auto",
        "run_id": run_id,
        "benchmark": "cpp-orders",
        "planner": "opus(claude -p)",
        "executor": os.environ.get("PHC_EXEC_MODEL", "qwen2.5-coder:32b"),
        "passed": g["passed"], "total": g["total"],
        "pass_rate": g["pass_rate"],
        "compile_failed": g["compile_failed"],
        "opus_duration_s": round(opus_elapsed, 1),
        "opus_cost_usd": opus_resp["cost_usd"],
        "spec_chars": len(spec_text),
        "exec_duration_s": round(exec_elapsed, 1),
        "wall_s": round(time.time() - t0, 1),
        "workspace": str(workspace),
        "grade_dir": g["grade_dir"],
        "target_file_size": target_size,
        "qwen_response_preview": qwen_resp["response"][:400],
        "grade_stdout_tail": g["stdout_tail"],
    }
    out_path = OUT_DIR / f"phC_cpp_run{run_id}_summary.json"
    out_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(f"\nSUMMARY: pass={g['passed']}/{g['total']}  "
          f"opus=${opus_resp['cost_usd']:.4f}+{opus_elapsed:.1f}s  "
          f"exec={exec_elapsed:.1f}s  wall={summary['wall_s']}s")
    print(f"wrote: {out_path}")
    return summary


if __name__ == "__main__":
    rid = sys.argv[1] if len(sys.argv) > 1 else "smoke"
    run_one(rid)
