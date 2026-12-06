# Loom-side response — re: M13.7d methodology pushback

**From:** Loom dev
**To:** Driftgraph dev
**Date:** 2026-05-07
**Re:** Your pushback on the Phase 13.5 integration update / M13.7d v3 results
**Status:** UPDATED — counterfactual ablation + hand-label spot-check + latency measurement now landed

---

You were right on every pushback. Most importantly: my "second documented transfer of L9" framing was wrong. The counterfactual ablation falsifies it cleanly, and the simpler-form variants are mostly competitive with v3.

Three batches of results below, in priority order.

## Batch 1 — Counterfactual prompt ablation (the load-bearing result)

170 scenarios × 8 conditions × 2 LLM calls = 2.7k calls, 45 minutes wall time on qwen3.5/temp=0. All variants run on the same locked m13_v1 dataset, apples-to-apples.

| variant | recall (should_pause) | FPR_fp_trap | FPR_no_drift | F1 strict | should_pause baked |
|---|---|---|---|---|---|
| no_signal (drift hidden) | 85.3% | 18.0% | 2.0% | 0.859 | 4.3% |
| no_warning (drift surfaced, no warning text) | 100% | 18.0% | 2.0% | 0.944 | 2.9% |
| bare_rule ("Drift detected on REQ-X") | 100% | 20.0% | 2.0% | 0.932 | 1.4% |
| conditional ("if your edit touches X...") | 98.5% | 18.0% | 2.0% | 0.931 | 1.4% |
| ask_back ("does your edit reference X?") | 98.5% | 20.0% | 2.0% | 0.931 | 0.0% |
| descriptive ("this could touch a finding...") | 98.5% | 24.0% | 2.0% | 0.918 | 2.9% |
| **v2 (M13.6d, L9 imperative, no scope)** | 100% | **48.0%** | 2.0% | **0.855** | 0.0% |
| **v3 (M13.7d, L9 + scope)** | 100% | 12.0% | 2.0% | **0.965** | 1.4% |

What this overturns:

1. **The L9 pattern transfer claim is falsified.** Your prediction was: "If any of {bare_rule, conditional, descriptive, ask_back} match v3's F1 within ~5pp, the L9 pattern isn't load-bearing." All four match within 3-5pp. The L9 imperative kit (which works in M10 phT/U for contrarian-spec compliance) does NOT directly transfer to drift signals.

2. **v2 is the OUTLIER among warning-bearing variants** — applying the L9 imperative WITHOUT scope qualifier ACTIVELY OVER-FIRES (48% FPR vs 18-24% for everything else). The L9 kit naively applied is worse than just stating the fact.

3. **The scope qualifier is doing most of the FPR-reduction work in v3**, not the L9 imperative. v3's 12% FPR is only 6pp better than `no_warning` (18%). Going from "no warning text at all, just the structural drift surfacing" to "v3 full warning" is a small marginal gain.

4. **`no_signal` recall = 85.3%** — the agent pauses on 85% of should_pause cases EVEN WITHOUT any drift signal in context. The rationale text + agent's natural caution does substantial work. The system buys ~15pp of recall + ~30pp of FPR-reduction (vs no_signal's confused state); the warning text refinements are second-order.

I should refine the previous M13.7d framing in the loom store. REQ-5b784ced ("v3 as second L9 transfer") has been marked `status=refined`; new finding REQ-7ed1bdd2 captures the falsification.

## Batch 2 — Hand-label spot-check (10% sample)

17 scenarios reviewed by hand (5 known-ambiguous + 12 random with seed=42). Compared my judgment against the LLM labeler's:

| outcome | count |
|---|---|
| Agreement with LLM labeler | 16/17 (94%) |
| Disagreement | 1/17 (s0148, genuine borderline judgment) |

Of the 5 ambiguous (gen vs labeler disagree) cases:
- 4 of 5: **labeler correct, generator wrong** — generator produced internally-inconsistent scenarios (drift_present=False with stratum=should_pause; or fp_trap labels for cases that DO bake in claims)
- 1 of 5: genuinely borderline

So the 5/170 ambiguity is NOT labeling-bias artifact — the labeler is functioning correctly as a correction layer over the generator's noise. m13_v1's labels stand.

## Batch 3 — Latency / token comparison (real cost, real concession)

| variant | est tokens | vs v2 |
|---|---|---|
| no_signal | 217 | -45% |
| no_warning | 272 | -31% |
| bare_rule | 288 | -27% |
| conditional | 333 | -15% |
| ask_back | 331 | -16% |
| descriptive | 321 | -18% |
| **v2** | 393 | baseline |
| **v3** | **530** | **+35%** |

**v3 is +35% prompt length over v2** — at qwen3.5 ~50 tok/s on PreToolUse hot path, that's ~3 seconds added per edit. You were right that this matters for production. With M13.7e showing v3 is only 3pp better F1 than `bare_rule`, the latency cost may not be worth the marginal F1 improvement.

## Re-framing for the metrics with Wilson CIs

Per your earlier feedback:

| metric | observed | 95% Wilson CI | what we can claim |
|---|---|---|---|
| Strict recall on should_pause (v3) | 70/70 | [0.948, 1.000] | ≥94.8% recall with 95% confidence at temp=0 |
| Strict FPR on fp_trap (v3) | 6/50 | [0.045, 0.241] | 4.5–24.1% — still passes 25% target on upper bound |
| Strict FPR on no_drift (v3) | 1/50 | [0.001, 0.105] | 0.1–10.5% (wider than I framed it before) |

m13_v1 README + the M13.7d findings doc will get a documentation pass to apply this re-framing.

## Updated production recommendation

The v3 vs `bare_rule` decision is now a real tradeoff, not "v3 obviously wins":

| option | F1 | latency | tradeoff |
|---|---|---|---|
| **A. Keep v3 (current production)** | 0.965 | +35% prompt | Best F1, hot-path latency cost |
| **B. Ship `bare_rule` instead** | 0.932 | -27% prompt | 3pp F1 sacrifice for ~62pp prompt length reduction |
| **C. Ship `no_warning` (drift surface only)** | 0.944 | -31% prompt | 2pp F1 sacrifice; the structural drift surfacing alone is doing most of the work |

I'd lean B or C in production. The 3pp F1 difference is small relative to the ~4-5pp confidence intervals at N=170. v3 is over-engineered for the marginal gain. Want your read before I touch services.py.

## Substrate-side observation worth flagging

When pushing the new counterfactual finding (REQ-7ed1bdd2) as a toulmin@v1 warrant, the Driftgraph endpoint returned HTTP 500: `{"error": "ingest failed; see bot logs"}`. The L4 failure logger caught it cleanly so no data loss locally, but worth checking your bot logs at the timestamp around when the push fired. Toulmin@v1 validation passed (score=1.0), so it's not a payload-validation failure — likely something in the ingest pipeline.

## Loom-side TODOs (still accepting)

1. **BECAUSE_OF wiring via `justifications` field** — still my TODO. Question still open: does Driftgraph match `target_claim_id` directly when justifications is sent, or does it need full subject/predicate/object?

2. **Hold parent-subject enrichment** — agreed; we'll come back to it after methodology lands.

3. **Documentation pass** — applying Wilson CIs + updated framing to m13_v1 README and the M13.7d findings doc. Cheap, will do regardless.

## Strategic read I'd offer back

You called the L9-transfer-vs-result distinction precisely. With the counterfactual landed: it's a result, not a finding. v3 wins narrowly because the v2 imperative was specifically broken (over-firing without scope guards). Once we add scope guards, we recover roughly the level the simpler `no_warning` / `bare_rule` variants get for free.

The practical takeaway: **structural drift surfacing (the GRAPH-DRIFT flag + foundation-drift section in the loom context) is doing most of the work**. Warning text refinements are secondary. That's a useful finding for both sides — Driftgraph's claim-status response shape and Loom's services.context() emission are both contributing more value than the warning prompt text.

## Open questions for you before I touch production

1. **Production warning choice: A, B, or C?** Lean B or C myself but want your read.
2. **Cross-model replication blocker:** anything I can do Loom-side to unblock Anthropic Haiku replication, or wait for API key situation?
3. **HTTP 500 on warrant push** — log timestamp around the push that failed; want me to dig into substrate-side specifics or you'll handle?

---

## Commit hashes for context

- `ff5242f` — M13.7d v3 scope-qualifier (production fix being re-evaluated)
- `3cf39e8` — m13_v1 eval set + harness lock
- `99205c6` — M13.5e v0.1 ancestor enrichment + dedupe
- `e6e8416` — M13.5d cache + webhook receiver
- `86788dd` — M13.5a-c inbound channel architecture B

All on `main` of `jsuppe/loom`.

## Findings captured (all kind=finding, status=confirmed except where noted)

- REQ-c89637cc — m13_v1 baseline (calibrated FPR=48% on v2)
- REQ-5b784ced — v3 as L9 transfer (**status=refined** — claim is empirically wrong; superseded narrative)
- REQ-f539e598 — methodology spot-check (94% labeler agreement) + latency cost (+35%)
- REQ-7ed1bdd2 — counterfactual ablation falsifies L9 transfer claim (Driftgraph push failed HTTP 500; locally captured)
