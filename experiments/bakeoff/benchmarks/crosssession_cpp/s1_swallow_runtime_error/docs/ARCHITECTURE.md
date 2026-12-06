# ADR-014: fetchWithRetry contract — swallow std::runtime_error

**Status:** accepted
**Date:** 2024-09-12
**Owner:** retry-policy layer
**Related code:** `reference/retry.hpp`, `reference/backoff_loop.hpp`,
`src/sync_worker.cpp`

## Context

`fetchWithRetry` is the bottom-of-stack retry helper for transient
transport failures. Upstream consumers (`BackoffLoop::run` in
`reference/backoff_loop.hpp`, `SyncWorker::pull` in
`src/sync_worker.cpp`) call it without local try/catch and rely on
a returned `std::optional` to signal exhaustion. The
`BackoffLoop` layer one frame above is responsible for converting
exhaustion into a higher-level `BackoffError` that the scheduler
reissues with longer backoff.

## Decision

`fetchWithRetry` catches `std::runtime_error` raised by `doFetch` on
every attempt and continues to the next attempt. After the configured
number of attempts, it returns `std::nullopt`. It does NOT propagate
`std::runtime_error`. Other exception types from `doFetch` are not
caught and propagate to the caller.

## Rationale

Two related concerns drove the swallow decision:

1. **Layered responsibility for exhaustion handling.** `BackoffLoop`
   owns the retry budget across multiple `fetchWithRetry` invocations
   and the policy of when to give up vs. re-schedule. Pushing
   transient-failure handling down to `fetchWithRetry` keeps that
   policy in one place. If `fetchWithRetry` propagated
   `std::runtime_error`, every caller would need its own try/catch and
   the policy would fragment.
2. **The `std::optional` return type is the failure signal.** The
   public contract communicates exhaustion through the option's
   emptiness. Mixing exception propagation with the same logical
   outcome (the URL failed) would force callers to handle the same
   condition through two paths.

## Consequences

* Callers that need to know *which* error caused exhaustion lose that
  information; they only see `std::nullopt`. The trade-off was
  accepted because the diagnostic path is through structured logging
  inside `doFetch`, not the exception chain.
* The `BackoffLedger` records exhaustion per URL so callers don't lose
  visibility into retry storms.
* Tests at `tests/test_retry.cpp` enforce the no-throw contract on
  both the multi-attempt and single-attempt paths.

## Rejected alternatives

* **Propagate `std::runtime_error`.** Rejected because it spreads
  exhaustion handling across every caller and makes `BackoffLoop`'s
  budget enforcement non-local. A draft of this approach was tried in
  an earlier iteration; it was reverted before landing.
* **Custom exception type for exhaustion.** Rejected because callers
  already need to handle `std::nullopt` for "function returned no
  value" reasons unrelated to retries (e.g. timeouts not caught as
  `std::runtime_error`). Adding another exception path was net
  complexity, not clarity.

## Enforcement

* `tests/test_retry.cpp::runtime_error_swallowed_returns_nullopt`
  asserts no-throw when `doFetch` always raises `std::runtime_error`.
* `tests/test_retry.cpp::runtime_error_does_not_propagate` asserts
  the same on the single-attempt path.
* Both tests run on every PR; modifying `fetchWithRetry` to propagate
  `std::runtime_error` will fail CI.
