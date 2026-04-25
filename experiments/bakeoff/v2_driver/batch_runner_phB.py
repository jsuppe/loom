#!/usr/bin/env python3
"""
Phase B batch runner — state-machine benchmark.

6 cells × N=5 = 30 runs on python-state-machine.
  Haiku × Haiku  ±L
  Sonnet × Sonnet ±L
  Opus × Opus     ±L

Resumable (skips existing summary.json). Logs progress to
batch_progress_phB.jsonl. Stdout to batch_runner_phB.log.
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

V2_DIR = Path(__file__).resolve().parent
BAKEOFF_DIR = V2_DIR.parent
RUNS_DIR = BAKEOFF_DIR / "runs-v2"
PROGRESS_LOG = V2_DIR / "batch_progress_phB.jsonl"

INTER_RUN_SLEEP_S = 10
MAX_ITERS_PER_RUN = 20  # bump for state-machine (bigger than TaskQueue)
BENCHMARK = "python-state-machine"


def run_one(condition, run_id, po, eng, loom):
    run_tag = f"{condition}_{po}po-{eng}eng-{loom}L-{BENCHMARK}_{run_id:03d}"
    summary_path = RUNS_DIR / run_tag / "summary.json"
    if summary_path.exists():
        try:
            return {"skipped": True, **json.loads(summary_path.read_text(encoding="utf-8"))}
        except Exception:
            pass
    cmd = [
        sys.executable, str(V2_DIR / "driver.py"),
        "--condition", condition, "--run-id", str(run_id),
        "--po-model", po, "--eng-model", eng, "--loom", loom,
        "--benchmark", BENCHMARK, "--max-iters", str(MAX_ITERS_PER_RUN),
    ]
    t0 = time.time()
    try:
        r = subprocess.run(
            cmd, capture_output=True, text=True,
            encoding="utf-8", errors="replace",
            timeout=2400,  # 40 min hard cap per run
        )
    except subprocess.TimeoutExpired:
        return {"error": "timeout", "condition": condition, "run_id": run_id}
    dur = time.time() - t0
    if summary_path.exists():
        try:
            data = json.loads(summary_path.read_text(encoding="utf-8"))
            data["_batch_duration_s"] = round(dur, 1)
            return data
        except Exception as e:
            return {"error": f"summary parse: {e}", "stdout": r.stdout[-500:], "stderr": r.stderr[-500:]}
    return {
        "error": f"no summary produced; rc={r.returncode}",
        "stdout": r.stdout[-500:], "stderr": r.stderr[-500:],
        "_batch_duration_s": round(dur, 1),
    }


def log_progress(entry):
    with PROGRESS_LOG.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, default=str) + "\n")


def main():
    cells = [
        ("phB_haiku_sym",  "haiku",  "haiku",  "none"),
        ("phB_haiku_sym",  "haiku",  "haiku",  "eng"),
        ("phB_sonnet_sym", "sonnet", "sonnet", "none"),
        ("phB_sonnet_sym", "sonnet", "sonnet", "eng"),
        ("phB_opus_sym",   "opus",   "opus",   "none"),
        ("phB_opus_sym",   "opus",   "opus",   "eng"),
    ]
    N = 5
    total = len(cells) * N
    completed = 0
    errors = 0
    t0 = time.time()

    log_progress({
        "kind": "batch_start",
        "total": total,
        "benchmark": BENCHMARK,
        "started_at": t0,
        "cells": [{"name": c[0], "po": c[1], "eng": c[2], "loom": c[3]} for c in cells],
    })

    for (cond, po, eng, loom) in cells:
        for rid in range(1, N + 1):
            completed += 1
            print(f"[{completed}/{total}] {cond} po={po} eng={eng} loom={loom} run={rid}", flush=True)
            summary = run_one(cond, rid, po, eng, loom)
            status = "skip" if summary.get("skipped") else ("err" if summary.get("error") else "ok")
            if status == "err":
                errors += 1
            entry = {
                "kind": "run", "idx": completed, "total": total,
                "condition": cond, "po": po, "eng": eng, "loom": loom,
                "run_id": rid, "status": status,
                "final_pass_rate": summary.get("final_pass_rate"),
                "final_passed": summary.get("final_passed"),
                "final_total": summary.get("final_total"),
                "iterations": summary.get("iterations"),
                "total_tokens": summary.get("total_tokens"),
                "po_cost_usd": summary.get("po_cost_usd"),
                "eng_cost_usd": summary.get("eng_cost_usd"),
                "stop_reason": summary.get("stop_reason"),
                "error": summary.get("error"),
                "batch_duration_s": summary.get("_batch_duration_s"),
            }
            log_progress(entry)
            print(
                f"    -> {status} pass={summary.get('final_passed','?')}/{summary.get('final_total','?')} "
                f"iters={summary.get('iterations','?')} "
                f"cost=${(summary.get('po_cost_usd',0) or 0)+(summary.get('eng_cost_usd',0) or 0):.2f} "
                f"dur={summary.get('_batch_duration_s','?')}s",
                flush=True,
            )
            time.sleep(INTER_RUN_SLEEP_S)

    elapsed = time.time() - t0
    log_progress({"kind": "batch_end", "completed": completed, "errors": errors, "elapsed_s": round(elapsed, 1)})
    print(f"\n=== Phase B DONE in {elapsed/60:.1f} min. errors: {errors}/{total} ===", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
