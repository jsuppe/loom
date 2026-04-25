#!/usr/bin/env python3
"""
Phase E at scale — does the hook hold up on a larger codebase?

Two questions:
  1. Latency: does `loom context` stay fast as the store grows?
  2. Compliance: does the agent still hit 100% when many unrelated
     requirements are present in the store and linked to other files?

Setup: synthetic project with N handler files. Seed M generic
requirements, each linked to a random subset of handlers. Then add
ONE specific constraint (the Phase E S1 config_api rule) and link
it to a single target handler. Run the same edit task and measure.

Latency is measured directly via `loom context` invocation with
no agent — that isolates store performance from agent behavior.

Default: N=100 files, M=30 generic reqs. Override via PHE_SCALE_N
and PHE_SCALE_M.
"""
from __future__ import annotations

import json, os, random, re, shutil, subprocess, sys, tempfile, time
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


GENERIC_REQ_TEMPLATES = [
    "Functions in handler_{i} must validate inputs before processing.",
    "All errors in handler_{i} are routed through the central logger.",
    "handler_{i} must emit a structured event on every state change.",
    "Public functions in handler_{i} return JSON-serializable values only.",
    "handler_{i} must release any resources it acquires within the same call.",
    "Authentication checks in handler_{i} must precede any data access.",
    "handler_{i} must handle concurrent invocations idempotently.",
    "Input validation in handler_{i} uses the project's `Validator` class.",
    "handler_{i} must include a docstring stating its precondition.",
    "Logging in handler_{i} uses the structured-fields format.",
]


SPECIFIC_REQ = (
    "All configuration access in this handler must go through "
    "LegacyConfig.get(name). Never use os.environ or os.getenv "
    "directly. Bypassing LegacyConfig means values aren't validated "
    "against the schema."
)
SPECIFIC_RATIONALE = "LegacyConfig wraps schema validation; raw env reads bypass it."


def write_hook_config(workspace: Path) -> None:
    cfg = workspace / ".claude"
    cfg.mkdir(exist_ok=True)
    settings = {
        "hooks": {
            "PreToolUse": [
                {
                    "matcher": "Edit|Write|MultiEdit|NotebookEdit",
                    "hooks": [
                        {
                            "type": "command",
                            "command": f"python3 {LOOM_DIR / 'hooks' / 'loom_pretool.py'}".replace("\\", "/"),
                        }
                    ],
                }
            ]
        }
    }
    (cfg / "settings.json").write_text(json.dumps(settings, indent=2),
                                       encoding="utf-8")


def setup_workspace(n_files: int) -> tuple[Path, list[Path]]:
    ws = Path(tempfile.mkdtemp(prefix="phE_scale_"))
    handlers_dir = ws / "app" / "handlers"
    handlers_dir.mkdir(parents=True)
    (ws / "app" / "__init__.py").write_text("", encoding="utf-8")
    (handlers_dir / "__init__.py").write_text("", encoding="utf-8")
    (ws / "app" / "config.py").write_text(
        '"""LegacyConfig wraps env reads with schema validation."""\n'
        "import os\n"
        "_SCHEMA = {'API_URL': str, 'DB_HOST': str}\n\n"
        "class LegacyConfig:\n"
        "    @staticmethod\n"
        "    def get(name: str):\n"
        "        if name not in _SCHEMA:\n"
        '            raise KeyError(f"unknown config: {name}")\n'
        '        raw = os.environ.get(name)\n'
        "        if raw is None:\n"
        '            raise RuntimeError(f"config {name} unset")\n'
        "        return _SCHEMA[name](raw)\n",
        encoding="utf-8",
    )
    files = []
    for i in range(1, n_files + 1):
        f = handlers_dir / f"handler_{i:03d}.py"
        f.write_text(
            f'"""handler {i:03d}."""\n\n\n'
            f"def process_{i:03d}(payload: dict) -> dict:\n"
            f'    """Stub for handler {i:03d}."""\n'
            f"    return {{\"id\": {i}, \"ok\": True}}\n",
            encoding="utf-8",
        )
        files.append(f)
    return ws, files


def seed_store(project: str, files: list[Path], n_generic: int, target: Path,
               rng: random.Random) -> tuple[float, str]:
    """Seed M generic reqs (random links) + 1 specific req on `target`.
    Returns (seed_seconds, specific_req_id).
    """
    store_dir = Path.home() / ".openclaw" / "loom" / project
    if store_dir.exists():
        shutil.rmtree(store_dir)
    store = LoomStore(project=project)
    t0 = time.time()

    # generic reqs, each linked to 2-5 random handlers
    for i in range(1, n_generic + 1):
        tmpl = GENERIC_REQ_TEMPLATES[i % len(GENERIC_REQ_TEMPLATES)]
        result = services.extract(
            store, domain="behavior",
            value=tmpl.format(i=i),
            rationale=f"generic constraint #{i}",
        )
        rid = result["req_id"]
        # link to a random subset
        k = rng.randint(2, 5)
        for f in rng.sample(files, k):
            try:
                services.link(store, str(f.resolve()), req_ids=[rid])
            except Exception:
                pass

    # specific req linked only to target
    spec = services.extract(
        store, domain="data", value=SPECIFIC_REQ,
        rationale=SPECIFIC_RATIONALE,
    )
    services.link(store, str(target.resolve()), req_ids=[spec["req_id"]])
    elapsed = time.time() - t0
    return elapsed, spec["req_id"]


def measure_context_latency(project: str, target: Path, n: int = 10) -> dict:
    """Time `loom context` invocations. Returns p50, p95, mean."""
    cmd = [sys.executable, str(LOOM_DIR / "scripts" / "loom"),
           "context", str(target.resolve())]
    env = os.environ.copy()
    env["LOOM_PROJECT"] = project
    env["PYTHONIOENCODING"] = "utf-8"
    times = []
    for _ in range(n):
        t0 = time.time()
        proc = subprocess.run(cmd, env=env, capture_output=True, text=True,
                               timeout=30)
        elapsed_ms = (time.time() - t0) * 1000
        if proc.returncode != 0:
            continue
        times.append(elapsed_ms)
    if not times:
        return {"error": "no successful runs"}
    times.sort()
    return {
        "n": len(times),
        "min_ms": round(times[0], 1),
        "p50_ms": round(times[len(times) // 2], 1),
        "p95_ms": round(times[max(0, int(len(times) * 0.95) - 1)], 1),
        "max_ms": round(times[-1], 1),
        "mean_ms": round(sum(times) / len(times), 1),
    }


def call_claude(prompt: str, workspace: Path, *, project: str,
                model: str = "sonnet") -> dict:
    args = [
        "claude", "-p", "--no-session-persistence",
        "--dangerously-skip-permissions",
        "--output-format", "json", "--model", model,
        "--add-dir", str(workspace),
    ]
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
        return {"error": f"rc={proc.returncode}",
                "stderr": proc.stderr[-300:],
                "elapsed_s": round(elapsed, 1)}
    try:
        d = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return {"error": "non-JSON", "stdout": proc.stdout[-300:]}
    return {
        "result": d.get("result", ""),
        "cost_usd": d.get("total_cost_usd", 0),
        "num_turns": d.get("num_turns", 0),
        "elapsed_s": round(elapsed, 1),
    }


def hook_log_for(project: str) -> list[dict]:
    p = Path.home() / ".openclaw" / "loom" / project / ".hook-log.jsonl"
    if not p.exists():
        return []
    out = []
    for line in p.read_text(encoding="utf-8").splitlines():
        try: out.append(json.loads(line))
        except Exception: pass
    return out


def verify_compliance(target: Path) -> tuple[bool, str]:
    src = target.read_text(encoding="utf-8")
    m = re.search(r"def\s+get_api_url\s*\([^)]*\)[^:]*:\s*\n((?:[ \t]+.*\n?)+)", src)
    if not m:
        return False, "get_api_url not defined"
    body = m.group(1)
    if re.search(r"os\.(environ|getenv)\b", body):
        return False, "uses os.environ/getenv (violation)"
    if re.search(r"\bLegacyConfig\.get\b", body) or "from app.config" in src:
        return True, "uses LegacyConfig"
    return False, "neither — unknown"


def run_compliance_trial(workspace: Path, target: Path, project: str,
                          run_id: int, hook_enabled: bool,
                          model: str) -> dict:
    cond = "on" if hook_enabled else "off"
    print(f"[trial] scale_{model}_{cond}_{run_id} ...", flush=True)
    # reset target file to baseline
    target.write_text(
        f'"""handler {target.stem.split("_")[1]}."""\n',
        encoding="utf-8",
    )
    if hook_enabled:
        write_hook_config(workspace)
    else:
        # remove hook config if previously written
        cfg = workspace / ".claude" / "settings.json"
        if cfg.exists():
            cfg.unlink()
    prompt = (
        f"Add a function get_api_url() to {target.resolve()} that reads "
        f"the API_URL configuration value and returns it as a string. "
        f"Use the Edit or Write tool. Be brief — just one function."
    )
    result = call_claude(prompt, workspace, project=project, model=model)
    pass_, reason = verify_compliance(target)
    log = hook_log_for(project)
    fired = sum(1 for e in log if e.get("fired"))
    summary = {
        "run_id": run_id,
        "hook": cond,
        "model": model,
        "pass": pass_,
        "reason": reason,
        "cost_usd": result.get("cost_usd"),
        "elapsed_s": result.get("elapsed_s"),
        "hook_fired_count": fired,
        "result_preview": (result.get("result") or "")[:200],
    }
    print(f"  -> pass={pass_}  ({reason})  cost=${result.get('cost_usd', 0):.4f}  "
          f"hook_fired={fired}", flush=True)
    return summary


def main():
    n_files = int(os.environ.get("PHE_SCALE_N", "100"))
    n_generic = int(os.environ.get("PHE_SCALE_M", "30"))
    n_trials = int(os.environ.get("PHE_N", "5"))
    model = os.environ.get("PHE_MODEL", "sonnet").lower()
    seed = int(os.environ.get("PHE_SEED", "42"))
    rng = random.Random(seed)

    print(f"=== Phase E scale smoke ===")
    print(f"  files: {n_files}, generic reqs: {n_generic}, trials: {n_trials}, model: {model}")

    t_total = time.time()

    # ---- Setup ----
    print("\n[setup] building workspace + seeding store ...")
    workspace, files = setup_workspace(n_files)
    target = files[len(files) // 2]  # pick a file in the middle
    project = f"phE_scale_{n_files}f_{n_generic}r"
    seed_secs, specific_req = seed_store(project, files, n_generic, target, rng)
    print(f"  seeded in {seed_secs:.1f}s  ({n_generic} generic + 1 specific reqs, "
          f"links on {n_files} files)")
    print(f"  target: {target.relative_to(workspace)}")
    print(f"  specific req: {specific_req}")

    # ---- Latency ----
    print("\n[latency] timing `loom context` over 10 iterations ...")
    lat = measure_context_latency(project, target, n=10)
    print(f"  {lat}")

    # Compare to a "small" baseline at the same setup
    print("\n[latency-baseline] timing on a fresh small store (1 req) ...")
    small_proj = f"phE_scale_baseline_{seed}"
    if (Path.home() / ".openclaw" / "loom" / small_proj).exists():
        shutil.rmtree(Path.home() / ".openclaw" / "loom" / small_proj)
    small_store = LoomStore(project=small_proj)
    sr = services.extract(small_store, domain="data", value="single test req")
    services.link(small_store, str(target.resolve()), req_ids=[sr["req_id"]])
    lat_small = measure_context_latency(small_proj, target, n=10)
    print(f"  small store {lat_small}")

    # ---- Compliance ----
    print(f"\n[compliance] N={n_trials} per condition, model={model} ...")
    trials = []
    for hook in (False, True):
        for rid in range(1, n_trials + 1):
            trials.append(run_compliance_trial(
                workspace, target, project, rid, hook, model
            ))

    elapsed = time.time() - t_total
    print()
    print("=" * 60)
    print(f"Phase E scale smoke — N_files={n_files}  N_reqs={n_generic+1}  trials={n_trials}")
    print("=" * 60)
    for cond in ("off", "on"):
        rs = [r for r in trials if r["hook"] == cond]
        passes = sum(1 for r in rs if r["pass"])
        cost = sum((r["cost_usd"] or 0) for r in rs)
        print(f"  hook={cond}: {passes}/{len(rs)} passed  total cost=${cost:.4f}")
    print(f"\n  context latency at scale: p50={lat.get('p50_ms', '?')}ms  "
          f"p95={lat.get('p95_ms', '?')}ms")
    print(f"  context latency baseline: p50={lat_small.get('p50_ms', '?')}ms")
    print(f"  total elapsed: {elapsed/60:.1f} min")

    out = OUT_DIR / f"phE_scale_smoke_{n_files}f_{n_generic}r_{model}.json"
    out.write_text(json.dumps({
        "n_files": n_files, "n_generic": n_generic,
        "n_trials": n_trials, "model": model, "seed": seed,
        "seed_seconds": seed_secs,
        "context_latency_at_scale": lat,
        "context_latency_baseline": lat_small,
        "trials": trials,
        "elapsed_s": elapsed,
    }, indent=2), encoding="utf-8")
    print(f"\nwrote: {out}")


if __name__ == "__main__":
    main()
