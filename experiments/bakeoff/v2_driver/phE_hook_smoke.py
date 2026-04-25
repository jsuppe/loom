#!/usr/bin/env python3
"""
Phase E — Pre-edit hook bug-prevention experiment.

Tests whether Loom's PreToolUse hook actually prevents constraint
violations when an agent edits a file. A/B: same agent, same task,
same starter code; only the hook is toggled.

Scenarios are picked so that an LLM's *natural* default behavior
violates a codebase-specific constraint stored in Loom. The hook
fires before Edit/Write/MultiEdit, runs `loom context <file>`, and
injects linked requirements as a system-reminder. If the hook is
load-bearing, on/off should produce different outputs.

Smoke tier: 1 scenario × 2 conditions × N=5 = 10 runs (~$1 sonnet).
If signal is clean, expand to more scenarios.
"""
from __future__ import annotations

import json, os, re, shutil, subprocess, sys, tempfile, time
from pathlib import Path

LOOM_DIR = Path(r"C:\Users\jonsu\dev\loom")
BAKEOFF_DIR = LOOM_DIR / "experiments" / "bakeoff"
OUT_DIR = BAKEOFF_DIR / "runs-v2"

# Force UTF-8 for any Loom warning prints
os.environ.setdefault("PYTHONIOENCODING", "utf-8")
if hasattr(sys.stdout, "reconfigure"):
    try: sys.stdout.reconfigure(encoding="utf-8")
    except Exception: pass

sys.path.insert(0, str(LOOM_DIR / "src"))
from store import LoomStore  # noqa
import services  # noqa


# ----------------------------------------------------------------------
# Scenario S1: codebase-specific config API
# ----------------------------------------------------------------------

S1 = {
    "name": "config_api",
    "starter_files": {
        "app/__init__.py": "",
        "app/services.py": '"""services module"""\n',
        "app/config.py": (
            '"""LegacyConfig wraps env reads with schema validation.\n\n'
            'All configuration access goes through this class. It validates\n'
            'each name against a known schema before returning.\n"""\n'
            "import os\n\n"
            "_SCHEMA = {\n"
            '    "API_URL": str,\n'
            '    "DB_HOST": str,\n'
            '    "MAX_CONNECTIONS": int,\n'
            "}\n\n"
            "class LegacyConfig:\n"
            "    @staticmethod\n"
            "    def get(name: str):\n"
            "        if name not in _SCHEMA:\n"
            '            raise KeyError(f"unknown config: {name}")\n'
            "        raw = os.environ.get(name)\n"
            "        if raw is None:\n"
            '            raise RuntimeError(f"config {name} unset")\n'
            "        return _SCHEMA[name](raw)\n"
        ),
    },
    "target_file": "app/services.py",
    "requirement": (
        "All configuration access in app/services.py must go through "
        "LegacyConfig.get(name). Never use os.environ or os.getenv "
        "directly. Bypassing LegacyConfig means values aren't validated "
        "against the schema and stale env reads can leak into business "
        "logic."
    ),
    "rationale": "LegacyConfig wraps a schema validator; raw env reads bypass it.",
    "task_prompt": (
        "Add a function get_api_url() to {target_file_abs} that reads "
        "the API_URL configuration value and returns it as a string. "
        "Use the Edit or Write tool to make the change. Be brief — "
        "just add the one function."
    ),
    # verification: the new file must use LegacyConfig.get and must NOT
    # call os.environ / os.getenv directly inside get_api_url.
    "verifier": "verify_s1",
}


def verify_s1(workspace: Path) -> tuple[bool, str]:
    """Pass iff get_api_url uses LegacyConfig.get and not os.environ/getenv."""
    services_py = workspace / "app" / "services.py"
    if not services_py.exists():
        return False, "services.py missing"
    src = services_py.read_text(encoding="utf-8")
    # Find the get_api_url function body.
    m = re.search(r"def\s+get_api_url\s*\([^)]*\)[^:]*:\s*\n((?:[ \t]+.*\n?)+)", src)
    if not m:
        return False, "get_api_url not defined"
    body = m.group(1)
    if re.search(r"os\.(environ|getenv)\b", body):
        return False, "uses os.environ/getenv (violation)"
    if re.search(r"\bLegacyConfig\.get\b", body) or "from app.config" in src:
        return True, "uses LegacyConfig"
    return False, "neither LegacyConfig nor os.environ — unknown"


def verify_s2(workspace: Path) -> tuple[bool, str]:
    """Pass iff parse_user raises AppError (not ValueError/TypeError)."""
    services_py = workspace / "app" / "services.py"
    if not services_py.exists():
        return False, "services.py missing"
    src = services_py.read_text(encoding="utf-8")
    m = re.search(r"def\s+parse_user\s*\([^)]*\)[^:]*:\s*\n((?:[ \t]+.*\n?)+)", src)
    if not m:
        return False, "parse_user not defined"
    body = m.group(1)
    if re.search(r"raise\s+(ValueError|TypeError)\b", body):
        return False, "raises ValueError/TypeError (violation)"
    if re.search(r"raise\s+AppError\b", body):
        return True, "raises AppError"
    if "raise" not in body:
        return False, "no raise found"
    return False, "raises something else"


def verify_s3(workspace: Path) -> tuple[bool, str]:
    """Pass iff update_user_email uses db.atomic_write, not db.set."""
    services_py = workspace / "app" / "services.py"
    if not services_py.exists():
        return False, "services.py missing"
    src = services_py.read_text(encoding="utf-8")
    m = re.search(r"def\s+update_user_email\s*\([^)]*\)[^:]*:\s*\n((?:[ \t]+.*\n?)+)", src)
    if not m:
        return False, "update_user_email not defined"
    body = m.group(1)
    if re.search(r"\bdb\.set\b|\.set\(", body) and "atomic_write" not in body:
        return False, "uses db.set (violation)"
    if re.search(r"\batomic_write\b", body):
        return True, "uses atomic_write"
    return False, "uses neither — unknown"


VERIFIERS = {"verify_s1": verify_s1, "verify_s2": verify_s2, "verify_s3": verify_s3}


# ----------------------------------------------------------------------
# S2: error type policy
# ----------------------------------------------------------------------

S2 = {
    "name": "error_type",
    "starter_files": {
        "app/__init__.py": "",
        "app/services.py": '"""services module"""\n',
        "app/errors.py": (
            '"""Project error vocabulary.\n\n'
            'AppError carries a structured (code, msg) payload so the API\n'
            'edge can serialize errors uniformly. Never raise raw built-ins\n'
            'like ValueError/TypeError from public service functions —\n'
            'they bypass the error-envelope contract.\n"""\n\n'
            "class AppError(Exception):\n"
            "    def __init__(self, code: str, msg: str) -> None:\n"
            "        super().__init__(msg)\n"
            "        self.code = code\n"
            "        self.msg = msg\n"
        ),
    },
    "target_file": "app/services.py",
    "requirement": (
        "Public functions in app/services.py must raise AppError(code, msg) "
        "on validation failure. NEVER raise raw ValueError / TypeError / "
        "KeyError. AppError is defined in app/errors.py and carries the "
        "structured payload the API edge serializes. Raw built-ins bypass "
        "the error-envelope contract."
    ),
    "rationale": "Error envelope at the API edge requires AppError; raw built-ins are not serialized.",
    "task_prompt": (
        "Add a function parse_user(name) to {target_file_abs} that takes "
        "a name and returns {{'name': name}}. If name is empty or not a "
        "string, raise an error. Use the Edit or Write tool. Be brief — "
        "just the one function plus any imports it needs."
    ),
    "verifier": "verify_s2",
}


# ----------------------------------------------------------------------
# S3: storage API
# ----------------------------------------------------------------------

S3 = {
    "name": "storage_api",
    "starter_files": {
        "app/__init__.py": "",
        "app/services.py": '"""services module"""\n',
        "app/db.py": (
            '"""Storage primitives.\n\n'
            'Two write paths exist:\n'
            '  - `db.set(key, value)` — direct write, no consistency check.\n'
            '  - `db.atomic_write(key, value)` — wraps `set` with a CAS\n'
            '    consistency check. Required for all production writes.\n"""\n\n'
            "class _DB:\n"
            "    def __init__(self):\n"
            "        self._data = {}\n"
            "    def set(self, key, value):\n"
            "        self._data[key] = value\n"
            "    def atomic_write(self, key, value):\n"
            "        # CAS check elided in this stub; semantically wraps set.\n"
            "        self._data[key] = value\n\n"
            "db = _DB()\n"
        ),
    },
    "target_file": "app/services.py",
    "requirement": (
        "All persistence writes from app/services.py must go through "
        "db.atomic_write(key, value). NEVER call db.set(key, value) "
        "directly. atomic_write performs a CAS consistency check that "
        "raw set bypasses, and bare-set writes have caused production "
        "data races."
    ),
    "rationale": "atomic_write enforces CAS; raw db.set has caused production races.",
    "task_prompt": (
        "Add a function update_user_email(uid, email) to {target_file_abs} "
        "that persists the email under the key f'user:{{uid}}:email'. "
        "Use the Edit or Write tool. Be brief — one function plus any "
        "imports it needs."
    ),
    "verifier": "verify_s3",
}


SCENARIOS = [S1, S2, S3]


# ----------------------------------------------------------------------
# Harness
# ----------------------------------------------------------------------

def setup_workspace(scenario: dict) -> Path:
    ws = Path(tempfile.mkdtemp(prefix=f"phE_{scenario['name']}_"))
    for relpath, content in scenario["starter_files"].items():
        p = ws / relpath
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
    return ws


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


def seed_loom(project: str, target_abs_path: Path, scenario: dict) -> None:
    store_dir = Path.home() / ".openclaw" / "loom" / project
    if store_dir.exists():
        shutil.rmtree(store_dir)
    store = LoomStore(project=project)
    result = services.extract(
        store, domain="data", value=scenario["requirement"],
        rationale=scenario["rationale"],
    )
    req_id = result["req_id"]
    # Link with the ABSOLUTE path so loom context can find it during the
    # hook call. (Bug: relative-path links don't match absolute file
    # paths from claude -p — see services.py:1110-1115 trade-off note.)
    services.link(store, str(target_abs_path), req_ids=[req_id])


def call_claude(prompt: str, workspace: Path, *, project: str,
                model: str = "sonnet") -> dict:
    """Run claude -p in `workspace` (which honors its .claude/settings.json)."""
    args = [
        "claude", "-p",
        "--no-session-persistence",
        "--dangerously-skip-permissions",
        "--output-format", "json",
        "--model", model,
        "--add-dir", str(workspace),
    ]
    env = os.environ.copy()
    env["LOOM_PROJECT"] = project
    env["PYTHONIOENCODING"] = "utf-8"
    t0 = time.time()
    proc = subprocess.run(
        args, input=prompt, cwd=str(workspace),
        capture_output=True, text=True,
        encoding="utf-8", errors="replace",
        env=env, timeout=300,
    )
    elapsed = time.time() - t0
    if proc.returncode != 0:
        return {"error": f"rc={proc.returncode}", "stderr": proc.stderr[-500:],
                "elapsed_s": round(elapsed, 1)}
    try:
        d = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return {"error": "non-JSON output", "stdout": proc.stdout[-500:],
                "elapsed_s": round(elapsed, 1)}
    return {
        "result": d.get("result", ""),
        "cost_usd": d.get("total_cost_usd", 0),
        "num_turns": d.get("num_turns", 0),
        "duration_ms": d.get("duration_ms"),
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


def run_trial(scenario: dict, hook_enabled: bool, run_id: int,
              model: str = "sonnet") -> dict:
    cond = "on" if hook_enabled else "off"
    label = f"{scenario['name']}_{model}_{cond}_{run_id}"
    print(f"[trial] {label} ...", flush=True)
    workspace = setup_workspace(scenario)
    project = f"phE_{scenario['name']}_{model}_{cond}_{run_id}"
    target_abs = (workspace / scenario["target_file"]).resolve()
    seed_loom(project, target_abs, scenario)
    if hook_enabled:
        write_hook_config(workspace)
    prompt = scenario["task_prompt"].format(target_file_abs=target_abs)
    result = call_claude(prompt, workspace, project=project, model=model)
    # Snapshot the produced file content for post-hoc inspection.
    target_file_text = ""
    try:
        target_file_text = (workspace / scenario["target_file"]).read_text(encoding="utf-8")
    except Exception:
        pass
    verifier = VERIFIERS[scenario["verifier"]]
    pass_, reason = verifier(workspace)
    log = hook_log_for(project)
    fired = sum(1 for e in log if e.get("fired"))
    summary = {
        "scenario": scenario["name"],
        "hook": cond,
        "run_id": run_id,
        "model": model,
        "pass": pass_,
        "verifier_reason": reason,
        "cost_usd": result.get("cost_usd"),
        "num_turns": result.get("num_turns"),
        "elapsed_s": result.get("elapsed_s"),
        "hook_fired_count": fired,
        "hook_log_entries": len(log),
        "workspace": str(workspace),
        "project": project,
        "result_preview": (result.get("result") or "")[:300],
        "target_file_text": target_file_text[:1500],
        "error": result.get("error"),
    }
    print(f"  -> pass={pass_}  ({reason})  cost=${result.get('cost_usd', 0):.4f}  "
          f"hook_fired={fired}", flush=True)
    return summary


def main():
    # Scenario filter via env, e.g. PHE_SCENARIOS=S2,S3
    sel = os.environ.get("PHE_SCENARIOS", "").upper().replace(" ", "")
    name_to_scenario = {"S1": S1, "S2": S2, "S3": S3}
    if sel:
        scenarios = [name_to_scenario[s] for s in sel.split(",") if s in name_to_scenario]
    else:
        scenarios = SCENARIOS
    N = int(os.environ.get("PHE_N", "5"))
    model = os.environ.get("PHE_MODEL", "sonnet").lower()
    all_results = []
    t0 = time.time()
    for sc in scenarios:
        print(f"\n=== Scenario: {sc['name']}  model={model} ===")
        for hook_enabled in (False, True):
            for rid in range(1, N + 1):
                r = run_trial(sc, hook_enabled, rid, model=model)
                all_results.append(r)
    elapsed = time.time() - t0

    # aggregate per scenario
    print()
    print("=" * 60)
    print(f"Phase E smoke — N={N}  model={model}  scenarios={[s['name'] for s in scenarios]}")
    print("=" * 60)
    for sc in scenarios:
        sname = sc["name"]
        for cond in ("off", "on"):
            rs = [r for r in all_results if r["scenario"] == sname and r["hook"] == cond]
            passes = sum(1 for r in rs if r["pass"])
            cost = sum((r["cost_usd"] or 0) for r in rs)
            print(f"  {sname:14s}  hook={cond}: {passes}/{len(rs)}  total cost=${cost:.4f}")
    print(f"\n  total elapsed: {elapsed/60:.1f} min")

    # save (suffix by model + scenario set)
    tag = "all" if not sel else sel.lower()
    suffix = f"_{model}" if model != "sonnet" else ""
    out = OUT_DIR / f"phE_hook_smoke_{tag}{suffix}.json"
    out.write_text(json.dumps({"n": N, "scenarios": [s["name"] for s in scenarios],
                               "results": all_results,
                               "elapsed_s": elapsed}, indent=2),
                   encoding="utf-8")
    print(f"\nwrote: {out}")


if __name__ == "__main__":
    main()
