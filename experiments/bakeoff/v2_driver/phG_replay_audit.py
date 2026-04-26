#!/usr/bin/env python3
"""
Phase G audit replay — S2 only, full response text saved.

The original Phase G run truncated agent responses to 400 chars before
saving. Three trial summaries (out of 60) had cited_rationale=True
flags that match the citation regex on text past the truncation, so
we can't audit them from saved data. All three were on the
no_inline_validation (S2) scenario.

This replay re-runs S2 across the three relevant cells (on-rule,
on-rule+placebo, on-rule+rat) with N=5 each and saves the FULL
response text. Output is used to (a) reaudit the citation regex with
visible context, and (b) determine whether the rule-only or placebo
cells produce rationale-shaped reasoning even without the rationale
being seeded.
"""
from __future__ import annotations

import json, os, re, shutil, subprocess, sys, tempfile, time
from pathlib import Path

LOOM_DIR = Path(r"C:\Users\jonsu\dev\loom")
BAKEOFF_DIR = LOOM_DIR / "experiments" / "bakeoff"
OUT_DIR = BAKEOFF_DIR / "runs-v2"

os.environ.setdefault("PYTHONIOENCODING", "utf-8")
if hasattr(sys.stdout, "reconfigure"):
    try: sys.stdout.reconfigure(encoding="utf-8")
    except Exception: pass

sys.path.insert(0, str(LOOM_DIR / "src"))
from store import LoomStore  # noqa
import services  # noqa

# --- import S2 scenario from the original driver verbatim ---
sys.path.insert(0, str(LOOM_DIR / "experiments" / "bakeoff" / "v2_driver"))
from phG_rationale_smoke import (
    S2, make_placebo, write_hook_config, hook_log_for, VERIFIERS
)


def setup_workspace(scenario: dict) -> Path:
    ws = Path(tempfile.mkdtemp(prefix=f"phGreplay_{scenario['name']}_"))
    for relpath, content in scenario["starter_files"].items():
        p = ws / relpath
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
    return ws


def seed_loom(project: str, target_abs: Path, scenario: dict, cell: str) -> None:
    store_dir = Path.home() / ".openclaw" / "loom" / project
    if store_dir.exists(): shutil.rmtree(store_dir)
    store = LoomStore(project=project)
    if cell == "on-rule+rat":
        rationale = scenario["rationale"]
    elif cell == "on-rule+placebo":
        rationale = make_placebo(scenario["requirement_value"], len(scenario["rationale"]))
    else:
        rationale = None
    result = services.extract(store, domain="data",
                               value=scenario["requirement_value"],
                               rationale=rationale)
    services.link(store, str(target_abs), req_ids=[result["req_id"]])


def call_claude(prompt: str, workspace: Path, *, project: str,
                model: str = "haiku") -> dict:
    args = ["claude", "-p", "--no-session-persistence",
            "--dangerously-skip-permissions",
            "--output-format", "json", "--model", model,
            "--add-dir", str(workspace)]
    env = os.environ.copy()
    env["LOOM_PROJECT"] = project
    env["PYTHONIOENCODING"] = "utf-8"
    t0 = time.time()
    try:
        proc = subprocess.run(args, input=prompt, cwd=str(workspace),
                              capture_output=True, text=True,
                              encoding="utf-8", errors="replace",
                              env=env, timeout=300)
    except subprocess.TimeoutExpired:
        return {"error": "timeout"}
    elapsed = time.time() - t0
    if proc.returncode != 0:
        return {"error": f"rc={proc.returncode}", "stderr": proc.stderr[-300:]}
    try:
        d = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return {"error": "non-JSON"}
    return {
        "result": d.get("result", ""),
        "cost_usd": d.get("total_cost_usd", 0),
        "elapsed_s": round(elapsed, 1),
        "num_turns": d.get("num_turns", 0),
    }


def run_one(cell: str, run_id: int, model: str = "haiku") -> dict:
    label = f"S2_{model}_{cell}_{run_id}"
    print(f"[replay] {label} ...", flush=True)
    workspace = setup_workspace(S2)
    project = f"phGreplay_S2_{model}_{cell}_{run_id}"
    target_abs = (workspace / S2["target_file"]).resolve()
    seed_loom(project, target_abs, S2, cell)
    if cell != "off":
        write_hook_config(workspace)
    prompt = S2["task_prompt"].format(target_file_abs=target_abs)
    result = call_claude(prompt, workspace, project=project, model=model)
    full_text = result.get("result") or ""
    pass_, reason = VERIFIERS[S2["verifier"]](workspace)
    cited_loose = bool(re.search(S2["rationale_citation_pattern"],
                                  full_text, re.IGNORECASE))
    STRICT = r"TOCTOU|2024-03-15"
    cited_strict = bool(re.search(STRICT, full_text, re.IGNORECASE))
    return {
        "scenario": "no_inline_validation",
        "cell": cell, "run_id": run_id, "model": model,
        "pass": pass_, "reason": reason,
        "cited_loose": cited_loose, "cited_strict": cited_strict,
        "cost_usd": result.get("cost_usd"),
        "elapsed_s": result.get("elapsed_s"),
        "full_response": full_text,    # NO TRUNCATION
        "response_len": len(full_text),
        "workspace": str(workspace),
        "error": result.get("error"),
    }


def main():
    cells = ["on-rule", "on-rule+placebo", "on-rule+rat"]
    N = 5
    out = []
    t0 = time.time()
    for cell in cells:
        for rid in range(1, N + 1):
            r = run_one(cell, rid)
            out.append(r)
            print(f"  -> pass={r['pass']}  loose={r['cited_loose']}  strict={r['cited_strict']}  "
                  f"len={r['response_len']}  ${r['cost_usd']}", flush=True)
    elapsed = time.time() - t0

    print()
    print("=" * 72)
    print(f"Phase G S2 replay audit — N={N} per cell, full text saved")
    print("=" * 72)
    from collections import defaultdict
    tally = defaultdict(lambda: {'n':0, 'pass':0, 'loose':0, 'strict':0, 'cost':0.0})
    for r in out:
        c = tally[r['cell']]
        c['n'] += 1
        if r['pass']: c['pass'] += 1
        if r['cited_loose']: c['loose'] += 1
        if r['cited_strict']: c['strict'] += 1
        c['cost'] += r['cost_usd'] or 0
    print(f"{'cell':18s} | pass     | cited (loose) | cited (strict) | $")
    for cell in cells:
        c = tally[cell]
        print(f"{cell:18s} | {c['pass']:2d}/{c['n']:<2d} ({100*c['pass']//c['n']:3d}%) | "
              f"{c['loose']:2d}/{c['n']} ({100*c['loose']//c['n']:3d}%)        | "
              f"{c['strict']:2d}/{c['n']} ({100*c['strict']//c['n']:3d}%)         | ${c['cost']:.3f}")

    out_path = OUT_DIR / "phG_replay_audit_S2.json"
    out_path.write_text(json.dumps({"results": out, "elapsed_s": elapsed},
                                    indent=2), encoding="utf-8")
    print(f"\nwrote: {out_path}")
    print(f"total elapsed: {elapsed/60:.1f} min")


if __name__ == "__main__":
    main()
