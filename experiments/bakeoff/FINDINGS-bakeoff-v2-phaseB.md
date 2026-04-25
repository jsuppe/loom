# Bakeoff V2 Phase B — Findings

**Date:** 2026-04-24
**Protocol:** `PROTOCOL-v2.md` + Amendment 1 (Claude Code subagents
via `claude -p` headless mode)
**Ground truth:** python-state-machine benchmark — Order +
OrderService + OrderHistory with transition guards, ~215 LoC
reference, 21 hidden pytest tests
**N:** 5 per cell, 6 cells, 30 runs total
**Cells:** Haiku/Sonnet/Opus symmetric ±Loom (no asymmetric pairs
this phase)
**Driver:** `v2_driver/driver.py` + per-benchmark `manifest.json`
routing to `orders.py` target
**Runtime:** 121.6 minutes wall-clock (~4.1 min average per run),
max_iters bumped to 20
**Errors:** 0 / 30

---

## TL;DR

> State-machine is harder than TaskQueue (6 iters median vs 5; 21
> tests vs 15; cross-object state) — but **still saturates at the
> Claude tier**. 29 / 30 runs hit 21/21 green. The one failure was a
> **Haiku + Loom** run that stalled at 15/21 for 5 consecutive
> iterations before the no-progress stop fired.
>
> Loom again adds modest cost overhead (+10% Haiku, +24% Sonnet,
> +22% Opus) with no measurable correctness benefit. Across **80
> total runs** (Phase A + Phase B), Loom has not improved pass rate,
> reduced iteration count, or reduced cost on any cell, and has now
> produced exactly one **regression** (Haiku+Loom, pass_trace stuck
> at 15 for 5 iters). This replicates Phase A's direction on a
> materially harder benchmark.

---

## Per-cell results (N=5 medians)

| PO | Eng | Loom | Pass 21/21 | iters | $/run | Loom overhead |
|---|---|:---:|:---:|:---:|:---:|:---:|
| Haiku  | Haiku  | − | 5/5 | 7 | 0.48 | — |
| Haiku  | Haiku  | + | **4/5** | 7 | 0.53 | **+10%** |
| Sonnet | Sonnet | − | 5/5 | 6 | 0.91 | — |
| Sonnet | Sonnet | + | 5/5 | 6 | 1.13 | **+24%** |
| Opus   | Opus   | − | 5/5 | 6 | 2.06 | — |
| Opus   | Opus   | + | 5/5 | 5 | 2.52 | **+22%** |

Mean pass rate: **0.943** (Haiku+Loom), **1.000** all other cells.

Costs are notional (pay-as-you-go API equivalent). Actual billing
via Max subscription — $0 out of pocket.

---

## The one failure, in detail

**Run:** `phB_haiku_sym_haikupo-haikueng-engL-python-state-machine_003`

- Pass trace: `[0, 0, 10, 13, 15, 15, 15, 15, 15]`
- Stop reason: `no_progress` (5 consecutive iterations with no
  improvement)
- Duration: 500.4 s (9 iters)
- Cost: $0.84
- 0 regressions — it wasn't breaking previously-passing tests; it
  simply couldn't close the last 6

The Haiku engineer reached 15/21 at iteration 5 and then spun. The
Loom context surface did not help it escape the plateau. No other
Haiku cell (with or without Loom) showed this pattern — the
baseline Haiku runs all finished cleanly at 21/21 within 3–15 iters.

**Sample size caveat:** N=5 is small. One failure in 5 is
consistent with either noise or a real weakness. We cannot claim
Loom *causes* the regression; we can claim Loom did not *prevent*
it either.

---

## Findings

### F1: State-machine stresses iteration count, not pass rate

Phase B median iters (6) is higher than Phase A (5); max iters hit
15 in one Haiku run. The benchmark did require more back-and-forth
— cross-object state (OrderService mutates Order and logs to
OrderHistory) and transition guards ((NEW,PAID), (PAID,SHIPPED),
etc.) are genuinely more structure than the single-object
TaskQueue. **But Claude-tier models still converge on 21/21.** The
pass-rate ceiling did not move.

### F2: Loom does not improve pass rate on harder benchmark either

29/30 runs landed at 21/21 regardless of Loom mode. The only
deviation is in the Loom+Haiku direction (4/5), i.e. *the direction
opposite to what we'd hope*. This is consistent with Phase A's
finding and extends it to a cross-object state-machine task.

### F3: Cost overhead reappears — distribution shifts slightly

| model tier | Phase A ovh | Phase B ovh |
|---|---|---|
| Haiku symmetric | +45% | +10% |
| Sonnet symmetric | +37% | +24% |
| Opus symmetric | +12% | +22% |

Two things change across benchmarks:

1. **Haiku overhead dropped sharply** (+45% → +10%). Baseline Haiku
   costs rose (more iters needed on state-machine), so Loom
   bookkeeping is a smaller *fraction* of the total.
2. **Opus overhead rose** (+12% → +22%). State-machine gives Loom
   more surface area to describe (6 requirements + 5 transition
   rules) — more extract/link/sync calls per run.

Net direction unchanged: **+L always costs more than −L** in both
phases, every cell, no crossover.

### F4: Loom reduces Opus iterations slightly — possible, not clean

Opus+Loom median 5 iters vs Opus baseline median 6. N=5 cells so
this is at most a hint. Other cells show equal medians. If Loom has
any iteration-count benefit, it's small and shows up only at the
top of the capacity gradient — unlike the cost overhead, which is
universal.

### F5: The Haiku+Loom plateau is a yellow flag for "weak model + Loom"

V1 found qwen+Loom catastrophic (16× tokens, worse pass rate). V2
Phase A found Haiku+Loom fine (+45% cost, matched correctness).
V2 Phase B finds **one clear Haiku+Loom stall** where the weaker
model couldn't use the extra context to escape a local minimum.

This is one run. It's not a replication of the qwen failure mode
(no regression, no token blow-up). But the *pattern* is the same
family: weaker models + more context ≠ automatically better. Should
be tracked as Phase C and beyond add runs.

### F6: Stop reasons concentrated in `all_tests_pass`

29/30 stop reasons: `all_tests_pass`. 1/30: `no_progress`. Nothing
hit `max_iters` (20), nothing hit `regression_ceiling`. The driver's
harness behaved cleanly — no timeouts, no errors, no edge-case
stops. At this benchmark/model tier, the experiment is
well-behaved.

---

## Cost summary (full Phase B)

| | sum $ | median $ | avg $ |
|---|---|---|---|
| Loom side (15 runs) | ~$20.00 | $1.13 | $1.34 |
| Baseline side (15 runs) | ~$18.20 | $0.91 | $1.17 |
| **Phase B total** | **~$38.20** | — | — |

Notional. Covered by Max subscription; $0 actually spent.

Runtime: 121.6 min wall-clock for 30 runs, 10s inter-run sleep.

---

## Phase A + Phase B combined picture

80 total runs across two benchmarks. Headline metric: Loom has
produced **zero pass-rate wins** and **one pass-rate regression**.
Cost overhead is consistent (+10% to +48%), shrinks with model
capacity on the easy benchmark, and is roughly uniform on the
harder benchmark.

**The "Loom helps correctness" claim is still not supported by
this experiment.** Both benchmarks saturate Claude models; Loom
cannot demonstrate value on tasks the model can already solve
unaided.

What we've learned so far:
- Loom's in-session tool path is **not catastrophic** at the
  Claude tier (V1's qwen failure does not generalize).
- Loom carries **real cost overhead** on every cell tested.
- On weaker models with **harder tasks**, Loom *may* introduce
  distractor failures (N=1 stall — not yet generalizable).
- Loom's hypothesized value surfaces — cross-file state,
  long-context, regression prevention — **remain untested**.

---

## What we still don't know (unchanged from Phase A)

1. **Does Loom reduce regressions on tasks that span many files?**
   State-machine is still single-file. To see Loom-as-memory pay
   off, we need a benchmark where the agent cannot hold all the
   pieces simultaneously.
2. **Does Loom close the pass-rate gap on tasks beyond model
   capacity?** Both benchmarks saturate. We need a benchmark where
   *baseline Haiku fails* so we can measure whether Haiku+Loom
   recovers.
3. **Does Loom help with long-context iteration?** Claude Code
   trims context aggressively. Runs that fit in ~6 iters never
   stress this.
4. **Delegation architecture (Sonnet Eng + loom_exec → qwen
   codegen)?** Phase D, not yet run.

---

## Recommendations

1. **Do not expand Phase B.** N=5 per cell × 6 cells shows the
   same saturation picture as Phase A. More N won't clear the
   ceiling.
2. **Next phase (C) must use a harder benchmark.** Candidates:
   - A benchmark where Haiku baseline pass rate is meaningfully
     below 1.0 (so Loom has headroom to help).
   - A multi-file benchmark (Flutter, or a Python project with
     separate model/service/repo files).
   - A long-iteration benchmark (many small requirements in
     sequence, stressing memory).
3. **Do not claim Loom improves correctness** in any messaging
   based on Phases A + B. Claim is *not yet supported*.
4. **The Haiku+Loom stall is worth flagging** in any future
   writeup — single data point, but consistent with the "weaker
   models don't always benefit from more context" hypothesis.

---

## Publication commitment held

Per `PROTOCOL.md`: results published regardless of direction. Phase
B replicates Phase A's direction on a harder benchmark: **no Loom
correctness benefit observed; modest cost overhead in every cell;
one Haiku+Loom stall**. Honest result, consistent with Phase A.

---

## Raw data

All 30 run summaries preserved under `runs-v2/phB_*/` (per-run
`summary.json` + `events.jsonl`). Batch progress log:
`v2_driver/batch_progress_phB.jsonl`. Stdout:
`v2_driver/batch_runner_phB.log`.
