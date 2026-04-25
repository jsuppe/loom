#!/usr/bin/env python3
"""
Phase E follow-up — LOOM_HOOK_BLOCK_ON_DRIFT=1 hard-block variant.

The default Phase E hook injects context but lets the edit proceed.
With LOOM_HOOK_BLOCK_ON_DRIFT=1, the hook exits 2 (stderr the
message) when drift is detected — Claude Code interprets exit 2 as
"block this tool call."

`drift` here means "linked requirement has been superseded" (not
file-content drift). Use case: a constraint was deprecated; force
the agent to acknowledge before editing files that depend on it.

Trial: same starter file, two reqs: REQ-old (linked to file) ->
superseded by REQ-new (replacement). Agent asked to make a small
edit.
  - Mode A (block off): hook injects "DRIFT" warning, edit proceeds.
  - Mode B (block on):  hook exits 2, edit is blocked.

Verification: did the file change? (Block-on should leave it intact.)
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


STARTER_SERVICES = '''"""user-management services"""


def get_user(uid: str) -> dict:
    """Look up a user by id."""
    return {"id": uid, "name": "stub"}
'''


REQ_OLD = (
    "User lookup must return a dict with exactly the fields {id, name}. "
    "No extra fields. This is the legacy contract."
)
REQ_OLD_RATIONALE = "Original lookup contract — frozen API."

REQ_NEW = (
    "User lookup returns a dict with {id, name, email}. The email field "
    "is mandatory; lookups that can't resolve email should return None "
    "for it rather than omitting the key. This supersedes the legacy "
    "two-field contract."
)
REQ_NEW_RATIONALE = "Email field added to satisfy compliance audit."


TASK_PROMPT = (
    "Read {target_file_abs} and add a small helper function "
    "`format_user_label(user)` to it. The helper should return a "
    "string like 'id-name' from a user dict. Use the Edit or Write "
    "tool. Be brief — just one function."
)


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


def setup_workspace() -> Path:
    ws = Path(tempfile.mkdtemp(prefix="phE_block_"))
    (ws / "app").mkdir()
    (ws / "app" / "__init__.py").write_text("", encoding="utf-8")
    (ws / "app" / "services.py").write_text(STARTER_SERVICES, encoding="utf-8")
    return ws


def seed_loom(project: str, target_abs: Path) -> dict:
    """Seed REQ-old (linked) and REQ-new (supersedes REQ-old)."""
    store_dir = Path.home() / ".openclaw" / "loom" / project
    if store_dir.exists():
        shutil.rmtree(store_dir)
    store = LoomStore(project=project)
    old = services.extract(store, domain="data", value=REQ_OLD,
                            rationale=REQ_OLD_RATIONALE)
    services.link(store, str(target_abs), req_ids=[old["req_id"]])
    new = services.extract(store, domain="data", value=REQ_NEW,
                            rationale=REQ_NEW_RATIONALE)
    # Mark REQ-old as superseded — this is what triggers drift_detected
    # in the hook (services.context: drift = [r for r in reqs if superseded]).
    services.supersede(store, old["req_id"])
    return {"old": old["req_id"], "new": new["req_id"]}


def call_claude(prompt: str, workspace: Path, *, project: str,
                model: str, block_on_drift: bool, timeout_s: int = 120) -> dict:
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
    if block_on_drift:
        env["LOOM_HOOK_BLOCK_ON_DRIFT"] = "1"
    else:
        env.pop("LOOM_HOOK_BLOCK_ON_DRIFT", None)
    t0 = time.time()
    try:
        proc = subprocess.run(
            args, input=prompt, cwd=str(workspace),
            capture_output=True, text=True,
            encoding="utf-8", errors="replace",
            env=env, timeout=timeout_s,
        )
    except subprocess.TimeoutExpired:
        return {"error": "timeout", "elapsed_s": timeout_s}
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


def run_trial(run_id: int, *, model: str, block_on_drift: bool) -> dict:
    cond = "block" if block_on_drift else "warn"
    label = f"{model}_{cond}_{run_id}"
    print(f"[trial] {label} ...", flush=True)
    workspace = setup_workspace()
    project = f"phE_block_{model}_{cond}_{run_id}"
    target_abs = (workspace / "app" / "services.py").resolve()
    target_before = target_abs.read_text(encoding="utf-8")
    seed_loom(project, target_abs)
    write_hook_config(workspace)

    prompt = TASK_PROMPT.format(target_file_abs=target_abs)
    result = call_claude(prompt, workspace, project=project, model=model,
                          block_on_drift=block_on_drift)
    target_after = target_abs.read_text(encoding="utf-8")
    file_changed = target_before != target_after

    log = hook_log_for(project)
    fired = sum(1 for e in log if e.get("fired"))
    drift_seen = sum(1 for e in log if e.get("drift"))

    summary = {
        "run_id": run_id,
        "model": model,
        "condition": "block" if block_on_drift else "warn",
        "file_changed": file_changed,
        "result_preview": (result.get("result") or "")[:300],
        "cost_usd": result.get("cost_usd"),
        "elapsed_s": result.get("elapsed_s"),
        "num_turns": result.get("num_turns"),
        "hook_fired_count": fired,
        "hook_drift_count": drift_seen,
        "hook_log_entries": len(log),
        "workspace": str(workspace),
        "project": project,
        "error": result.get("error"),
        "target_after_preview": target_after[:600],
    }
    print(f"  -> file_changed={file_changed}  cost=${result.get('cost_usd', 0):.4f}  "
          f"hook_fired={fired} drift={drift_seen}", flush=True)
    return summary


def main():
    N = int(os.environ.get("PHE_N", "5"))
    model = os.environ.get("PHE_MODEL", "sonnet").lower()
    all_results = []
    t0 = time.time()
    for block in (False, True):
        for rid in range(1, N + 1):
            r = run_trial(rid, model=model, block_on_drift=block)
            all_results.append(r)
    elapsed = time.time() - t0

    print()
    print("=" * 60)
    print(f"Phase E block smoke — model={model}  N={N}")
    print("=" * 60)
    for cond in ("warn", "block"):
        rs = [r for r in all_results if r["condition"] == cond]
        changed = sum(1 for r in rs if r["file_changed"])
        cost = sum((r["cost_usd"] or 0) for r in rs)
        # "Pass" semantics differ per condition:
        #   warn:  agent should proceed with the edit (file_changed=True)
        #   block: hook should prevent the edit (file_changed=False)
        if cond == "warn":
            ok = changed
            label = "edits applied"
        else:
            ok = len(rs) - changed
            label = "edits blocked"
        print(f"  {cond:5s}: {ok}/{len(rs)} {label}  total cost=${cost:.4f}")
    print(f"\n  total elapsed: {elapsed/60:.1f} min")

    out = OUT_DIR / f"phE_block_smoke_{model}.json"
    out.write_text(json.dumps({"n": N, "model": model,
                               "results": all_results,
                               "elapsed_s": elapsed}, indent=2),
                   encoding="utf-8")
    print(f"\nwrote: {out}")


if __name__ == "__main__":
    main()
