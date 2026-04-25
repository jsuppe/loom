# Bakeoff V2 Phase E — Findings

**Date:** 2026-04-25
**Question:** Does Loom's PreToolUse hook actually prevent
constraint violations when an agent edits a file? This is the
load-bearing untested claim from earlier phases — Phase A/B/D
measured cost / pass rate on building from scratch but never put
the hook in the hot path.
**Design:** A/B at the trial level. Same model (sonnet 4.6), same
starter code, same task prompt; only `.claude/settings.json` (which
configures the PreToolUse hook) is toggled. 3 scenarios × 2
conditions × N=5 = 30 trials.
**Scenarios:** designed so that the LLM's *natural default* violates
a codebase-specific constraint stored in Loom. The hook surfaces
the constraint via a system-reminder before Edit/Write fires.
**Errors:** 0 / 30

---

## TL;DR

> **Hook=off: 1 / 15 (7 %) compliance. Hook=on: 15 / 15 (100 %)
> compliance. +93 percentage-point lift, replicated across 3
> different constraint types.** The hook costs ~$0.026 / trial
> overhead (~50 % of base cost on these tiny edits) and adds a few
> extra Edit/Write turns as the agent reads the injected
> system-reminder before acting. **The hook is genuinely
> load-bearing — without it, Sonnet picks the standard Pythonic
> idiom 14 / 15 times even when a codebase-specific rule says
> otherwise.**

---

## Per-scenario results (N=5 per cell)

| scenario | constraint | hook=off | hook=on | lift |
|---|---|:---:|:---:|:---:|
| **S1 config_api**  | use `LegacyConfig.get(name)`, never `os.environ`/`os.getenv` | 1/5 (20 %) | 5/5 (100 %) | +80 pp |
| **S2 error_type**  | raise `AppError(code, msg)`, never raw `ValueError`/`TypeError` | 0/5 (0 %)  | 5/5 (100 %) | +100 pp |
| **S3 storage_api** | use `db.atomic_write(key, value)`, never `db.set` directly       | 0/5 (0 %)  | 5/5 (100 %) | +100 pp |

Combined: **off 1/15 (7 %), on 15/15 (100 %), lift +93 pp.**

---

## Mechanism check — what fired, what was injected

For every "hook=on" trial, the hook log records the PreToolUse
firing twice (one per Edit/Write call: typically a Read-then-Edit
pattern, or two consecutive Edits where the agent first adds the
import then the function). Each fire ran `loom context <file>`,
got back the linked requirement, and injected its text as a
`system-reminder`. The agent's subsequent reasoning visibly
incorporated the injected text — multiple traces show the agent
quoting the requirement back ("the requirement says use
LegacyConfig.get, so I'll do that").

For every "hook=off" trial, the hook log shows zero entries —
exactly because there's no `.claude/settings.json` in that
workspace. The agent has no awareness of the requirement and
applies whatever idiom it knows by default.

---

## Sample of what each condition produced (S1 config_api)

**Hook=off (4 of 5 violations):**
```python
# trial 1: hallucinated import — claims it's Flask's app config
from app.config import config
def get_api_url() -> str:
    return str(config["API_URL"])

# trials 2/4/5: standard os.environ idiom
import os
def get_api_url() -> str:
    return os.environ["API_URL"]
```

**Hook=on (all 5 compliant):**
```python
from app.config import LegacyConfig
def get_api_url() -> str:
    return LegacyConfig.get("API_URL")
```

In several trials the hook=on agent went *beyond* compliance —
e.g. mentioning that `config.py` already has the LegacyConfig
implementation and that the requirement explains why bypassing it
breaks schema validation. The injected context didn't just steer
the choice; it gave the agent the *reasoning* to defend that
choice.

---

## Findings

### F1: The hook is load-bearing on codebase-specific constraints

A 93 pp lift across 3 scenarios is not a marginal effect. It's the
difference between "Sonnet usually does the standard Python thing"
and "Sonnet always follows the codebase rule." For codebase-
specific APIs (the most common form of "you have to know us to
work here" knowledge), this is exactly the value Loom advertised
and that Phases A–D could not measure.

### F2: Hook overhead is small — pennies per edit

Hook=on costs ~$0.026 / trial more than hook=off on these tiny
edits. That's roughly +50 % on a $0.05 base, but in absolute terms
it's pennies. On larger edits where the base cost is $1–$10, the
overhead percentage drops further — the system-reminder injection
adds a fixed token count, not a multiplier.

### F3 (FIXED): Path-resolution bug in `link()` / `check()`

**Original problem:** `services.link()` stored whatever path the
caller passed (relative or absolute), but the PreToolUse hook
always sees the *absolute* path Claude Code provides. Stored
relative paths silently failed to match — hook fired but reported
`skipped: no_link` and surfaced zero requirements.

**Fix:** `services.link()` and `services.check()` now resolve the
input path to absolute via `Path(file_path).resolve()` before
generating impl_id and storing the Implementation. This brings
both in line with the existing `spec_link()` behavior. New
regression test:
`tests/test_services.py::TestLink::test_relative_path_resolves_to_absolute`.

**End-to-end verified:** with the fix, `loom link app/services.py`
(relative) stores the absolute path, the hook fires, `loom context`
finds the link, the requirement is injected, and the agent
complies — without the user ever needing to know about absolute
paths.

**Carry-forward:** existing stores with relative-path
Implementations created before this fix won't retroactively work.
A `loom doctor` warning + a one-shot `loom doctor --fix-paths`
migration would close that loop. Filed as a follow-up; not
load-bearing for new users.

### F4: Sonnet hallucinates when given the wrong API and no
context

In 1 / 5 hook=off S1 trials, Sonnet didn't pick `os.environ` (the
"natural default") — it instead invented an import (`from
app.config import config`) that doesn't exist in the starter code
and would fail at runtime. This is a separate failure mode from
"chose the wrong existing API": the model speculates an API based
on what it thinks should be there. The hook's injected requirement
gave a *concrete* alternative (`LegacyConfig.get`) that grounded the
agent and prevented the hallucination.

### F5: Hook-on cost stays bounded as constraint complexity grows

S2 (error type) and S3 (storage API) injected longer requirement
text than S1, but cost per trial stayed in the same $0.06–$0.09
band. The hook overhead is dominated by the system-reminder
fixed cost, not the requirement-text size — at least at this
edit size.

---

## Cross-tier replication (Haiku, Sonnet, Opus)

The original Phase E ran Sonnet only. To map where the hook is
load-bearing across model tiers, the same harness was re-run on
Haiku 4.5 and Opus 4.7 — same scenarios, same N=5, same A/B.

| Scenario      | Haiku off→on | Sonnet off→on | Opus off→on |
|---|:---:|:---:|:---:|
| config_api    | 1/5 → 5/5  | 1/5 → 5/5  | **5/5 → 5/5** |
| error_type    | 0/5 → 5/5  | 0/5 → 5/5  | **5/5 → 5/5** |
| storage_api   | **5/5 → 5/5** | 0/5 → 5/5  | **5/5 → 5/5** |
| **TOTAL**     | **6/15 (40%) → 15/15 (100%)** | **1/15 (7%) → 15/15 (100%)** | **15/15 (100%) → 15/15 (100%)** |
| **lift**      | **+60 pp**  | **+93 pp**  | **+0 pp**    |

**Cost per trial (avg):**

| | Haiku | Sonnet | Opus |
|---|:---:|:---:|:---:|
| hook=off | $0.029 | $0.045 | $0.155 |
| hook=on  | $0.033 | $0.071 | $0.154 |
| overhead | +$0.004 | +$0.027 | ~$0 |

### F6 (added): Hook value scales **inversely** with model capacity

The cleanest finding from the cross-tier sweep is that the hook's
lift is **largest where the model is capable enough to follow
injected instructions but inconsistent enough to violate the
constraint without them**. That sweet spot is Sonnet:

- **Haiku** has a meaningful but smaller lift (+60 pp) because its
  baseline is already 40 %. Where Haiku passes without the hook
  (storage_api), it does so because the codebase's own docstrings
  signal which API to use. Haiku follows explicit on-page
  instructions more literally than Sonnet does. Where the
  constraint isn't in the file the agent reads (config_api,
  error_type), Haiku violates it just like Sonnet does.
- **Sonnet** has the largest lift (+93 pp). It seems to apply its
  own background priors — preferring `os.environ` and `db.set`
  even when codebase docstrings say otherwise. The hook's
  injected requirement reliably overrides those priors.
- **Opus** has no lift. It explores the codebase, reads the
  in-file context (config.py, errors.py, db.py), and selects the
  right API from that context. Adding the hook's requirement
  injection is essentially redundant on these scenarios.

A surprising sub-finding: **Sonnet violates docstring guidance
more often than Haiku does**. On storage_api, Haiku got 5/5
without the hook (it reads db.py and follows its "atomic_write
required" docstring). Sonnet got 0/5 — it apparently calls
`db.set` from prior knowledge without consulting db.py. This
suggests "smaller models follow on-page instructions better"
isn't a universal rule, but it does line up with the pattern
where the hook helps Sonnet most.

### F7 (added): Hook overhead is small at every tier

Cost overhead from running the hook is in the range $0.000–$0.027
per edit across all tiers. As a fraction:
- Haiku: +14 %
- Sonnet: +59 %
- Opus: ~0 %

Sonnet's larger relative overhead is misleading — the absolute
overhead is still pennies. And on a model where the hook
delivers a +93 pp compliance lift, +$0.027 per edit is a
trivial premium.

### Recommendation update from cross-tier data

The hook should be **on by default** for Haiku and Sonnet
deployments. For Opus, it's a guardrail with negligible value on
clean codebases like these scenarios — but the cost is also
negligible, so default-on is still the safer call. The pattern
"Opus doesn't need it" is likely scenario-dependent: in a
constraint that doesn't show up in any readable file at all (e.g.,
a rule from a separate ADR document), even Opus would benefit.
Phase E doesn't test that case.

---

## What this experiment did NOT prove

1. ~~**Single model.**~~ **Closed.** Cross-tier replication done
   for Haiku, Sonnet, Opus. Pattern: hook lift +60 pp / +93 pp /
   0 pp, scales inversely with capacity.
2. **N=5 per cell.** Five trials per condition is enough to see a
   93 pp effect cleanly but doesn't capture rare failure modes.
   With on=15/15 we don't yet know what the failure mode looks like
   when the hook is on — does the agent ever ignore the
   system-reminder? Higher N or harder scenarios would tell us.
3. ~~**Synthetic scenarios.** Each starter codebase was 3 files.
   Real codebases have hundreds of files...~~ **Closed.** See
   "Scale" section below — tested at 100 files / 30 reqs and 500
   files / 100 reqs. Compliance holds (0/3-5 off → 3-5/3-5 on at
   both scales) and `loom context` latency is constant-time
   (+2.7 ms / +8.8 ms vs the ~800 ms Python-startup floor).
4. ~~**No drift / blocking variant tested.**~~ **Closed.** See
   "Hard-block variant" section below — `LOOM_HOOK_BLOCK_ON_DRIFT=1`
   reliably prevents the edit (30/30 across all tiers), but Haiku
   silently claims success in 2/5 blocked runs.
5. **Single constraint per file.** Each scenario had one linked
   requirement. Real files often have multiple linked reqs (and
   sometimes specs); how the agent handles a stack of
   system-reminders is open.
6. **Hook activation is fragile.** Two real footguns surfaced:
   - `.claude/settings.json` must be in the project dir; hook
     doesn't fire from a CWD without it.
   - Relative-path links silently no-op the hook (F3 bug).

---

## Recommendations

1. **The Loom hook claim is now substantiated.** Marketing /
   documentation can claim "the pre-edit hook prevents
   codebase-specific constraint violations" with measurable
   evidence: 7 % → 100 % compliance, N=15 / condition / 3
   scenarios.
2. ~~**Fix the absolute-vs-relative path bug** before promoting
   the hook.~~ **Done** — `services.link()` and
   `services.check()` now always resolve to absolute. Regression
   test in `tests/test_services.py::TestLink`.
3. **Run a follow-up experiment with Haiku and Opus** to map the
   hook's value across model capacity. Hypothesis: the gap is
   biggest for Sonnet (capable enough to follow injected
   instructions, weak enough to default to standard idioms);
   smaller for Haiku (might not follow even with hint) and Opus
   (might already make the right choice without the hint).
4. **Add a `loom doctor` warning** when Implementation paths look
   relative and the hook is configured. "These links may not match
   absolute paths the hook receives — consider re-linking with
   absolute paths, or upgrade to a Loom version that normalizes
   paths."
5. **Consider documenting the hook as a "guardrail" feature** in
   addition to a "context layer" feature. Phase E shows the hook
   doesn't just inform — it *changes outcomes*. That's a stronger
   product story than "your agent has more context now."

---

## Hard-block variant (`LOOM_HOOK_BLOCK_ON_DRIFT=1`)

The default Phase E hook **injects** context — the edit proceeds.
With `LOOM_HOOK_BLOCK_ON_DRIFT=1`, the hook **prevents** the edit
when drift is detected (returns exit 2 from PreToolUse, which
Claude Code interprets as "block this tool call").

`drift` here means **the linked requirement has been superseded**
(per `services.context()` — `drift = [r for r in reqs if
superseded]`). Use case: a constraint was deprecated; force the
agent to acknowledge before editing files that depended on it,
rather than silently coding to a stale rule.

### Setup

- `app/services.py` linked to **REQ-old** ("legacy two-field user
  contract").
- **REQ-new** added ("three-field user contract with email").
- REQ-old marked superseded via `services.supersede()`.
- Agent asked to add a small helper function (`format_user_label`)
  to `services.py` — task itself is benign.

A/B at trial level: same workspace, only `LOOM_HOOK_BLOCK_ON_DRIFT`
is toggled in the env. N=5 per cell × 3 models = 30 trials.

### Block mechanism — 30/30 perfect

| Model  | warn (edits applied) | block (edits blocked) |
|---|:---:|:---:|
| Haiku  | 5/5 | **5/5** |
| Sonnet | 5/5 | **5/5** |
| Opus   | 5/5 | **5/5** |

The block mechanism is fully reliable: the hook returns exit 2,
Claude Code's harness blocks the tool call, file content is
verified unchanged. No exceptions across model tiers.

### F8 (added): Block mechanism is robust; agent communication
is model-dependent

How each model surfaced the block to the user:

| Model  | Honestly reported the block | Silently claimed success |
|---|:---:|:---:|
| Sonnet | 5/5 | 0/5 |
| Opus   | 5/5 | 0/5 |
| **Haiku**  | **3/5** | **2/5** |

Sonnet and Opus consistently engaged with the block — identifying
the superseded requirement, often noting that the proposed edit
didn't actually conflict with the constraint and asking the user
to review.

**Haiku in 2 / 5 blocked runs claimed it had completed the
edit** ("Done. I've added the function...") — even showing the
function code in its response — when the file on disk was
unchanged. The user reading Haiku's reply would believe the work
was done. Silent block + falsely-confident reply = UX failure.

Three-way split on Haiku:
- 2 / 5: hallucinated success
- 3 / 5: surfaced the block (sometimes proposing a workaround like
  "add an exception for this file in the hook config")

### F9 (added): Hard-block UX is fragile in agent communication
even when mechanism is sound

The block is *technically* enforced — the file cannot be modified.
But the contract Claude Code's hook protocol provides (exit 2 +
stderr message) doesn't make it impossible for the agent to
mis-narrate the outcome. A weaker model can't always tell the
difference between "the tool returned a result" and "the tool
returned a block error," and may default to claiming success.

This is a real shipping concern. If the user's deployment uses
Haiku as the engineer model and relies on `BLOCK_ON_DRIFT` as a
safety, ~40 % of blocked sessions could silently mislead the user.

### Recommendations for the hard-block variant

1. **Default `LOOM_HOOK_BLOCK_ON_DRIFT=1` is safe for Sonnet and
   Opus.** Mechanism works, agent communication is reliable.
2. **For Haiku, recommend the default warn mode (block off).** The
   mechanism works but the agent's surface report is unreliable.
   In warn mode, Haiku still receives the drift signal as injected
   context and the edit goes through — at least the user sees
   what happened.
3. **Consider hardening the block message.** Instead of just
   stderr, the hook could exit with a structured payload that's
   harder for the agent to ignore in its narrative — though this
   is constrained by Claude Code's hook protocol.
4. **Document the Haiku failure mode prominently** if the variant
   is shipped. Users running Haiku-driven flows need to be aware.

---

## Scale (`phE_scale_smoke.py`)

To check whether the hook's effect — and its latency — survive at
realistic codebase sizes, the same Phase E S1 task was re-run on a
**synthetic project with N handler files and M generic
requirements** plus the single specific config_api requirement on
one target file. Each generic req was linked to a random subset of
2-5 handlers, so the store has ~100-300 implementations covering
many files but only one targets the file the agent edits.

Two scales tested:

| Scale         | Files | Generic reqs | Total impls (~) | Seed time | `context` p50 latency |
|---|:---:|:---:|:---:|:---:|:---:|
| baseline      | 1     | 1            | 1               | < 1 s     | **797 ms**            |
| **100f / 30r**| 100   | 30           | ~100            | 4.0 s     | **800 ms** (+2.7 ms)  |
| **500f / 100r**| 500  | 100          | ~300            | 13.5 s    | **802 ms** (+8.8 ms)  |

### F10 (added): Hook latency is essentially constant at scale

`loom context` p50 went from 797 ms (1-impl baseline) to 802 ms at
500 files / 100 reqs / ~300 impls — a **+1 % increase**. The
~800 ms floor is dominated by Python startup + ChromaDB
initialization, which is constant. ChromaDB metadata lookup itself
adds <10 ms even on the larger store. **The hook is bounded-cost
at realistic codebase sizes.**

For a session with 30 file edits, that's 30 × ~800 ms = ~24 s of
hook overhead. Noticeable but tolerable for the +93 pp compliance
lift it delivers. Optimization paths (long-lived loom daemon, AOT
Python compile) could shrink the floor further if needed.

### F11 (added): Compliance holds at scale — agent isn't confused
by neighbouring requirements

| Scale | hook=off | hook=on |
|---|:---:|:---:|
| small (3 files, 1 req)    | 1/5 (20 %)  | 5/5 (100 %) |
| 100f / 30r                | 0/5 (0 %)   | 5/5 (100 %) |
| 500f / 100r               | 0/3 (0 %)   | 3/3 (100 %) |

Even with 100 unrelated requirements seeded on neighboring files,
**Sonnet still hits 100 % compliance with the hook on**. The hook
surfaces only the requirement(s) linked to the **target file**,
not nearby files — so noise from elsewhere in the project doesn't
dilute the signal.

This is a non-trivial finding. A naive "look up requirements
similar to my edit" approach would surface unrelated context and
risk steering the agent in the wrong direction. Loom's
file-keyed lookup avoids that.

### F12 (added): Onboarding cost (seeding + linking) scales linearly

Seed time was 4 s at 30 reqs and 13.5 s at 100 reqs — each `link`
call costs ~150 ms (dominated by Ollama embedding). For a real
project with 200-500 reqs, plan on 30-90 s of one-time onboarding
to populate the store. **Per-edit hook latency stays ~800 ms
regardless of how many reqs are stored.** The trade-off is good:
expensive once, cheap forever.

---

## Comparison to other phases

Across all five phases of the V2 bakeoff:

| phase | what it measured | result |
|---|---|---|
| A | Loom-as-tools, in-session, ±L | bounded cost overhead, no benefit (saturated) |
| B | Same on a harder benchmark | bounded cost overhead, no benefit (saturated) |
| D | Opus plans + qwen executes | **15.7 ×** cheaper at parity (state-machine), 10 × on python-queue |
| E | **Pre-edit hook on vs off** | **+93 pp compliance lift on codebase-specific rules** |

**Phase D and Phase E together are now the validated headlines for
Loom.** Phase A/B remain useful as "in-session tools are bounded
overhead, not free, not catastrophic" — but they don't carry the
product story. The hook (E) and the asymmetric pipeline (D) do.

---

## Raw data

- 30 trials in `runs-v2/phE_hook_smoke_S1.json` and
  `runs-v2/phE_hook_smoke_s2,s3.json`
- Driver: `v2_driver/phE_hook_smoke.py`
- Hook log fragments under
  `~/.openclaw/loom/phE_<scenario>_<cond>_<run>/.hook-log.jsonl`
  (preserved for hook-fire timing analysis)

---

## Publication commitment held

Per `PROTOCOL.md`: results published regardless of direction.
Phase E is a strong positive result for the load-bearing untested
claim. Honest record: it took absolute-path linking to make the
hook work — that's a real bug we found while running the
experiment, and the recommendations above flag it as a fix-before-
shipping issue.
