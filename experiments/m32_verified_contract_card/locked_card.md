## Verified Contract Card — retry.hpp::fetchWithRetry

**Verified:** 2026-06-07 against the M32 scenario extension
(experiments/bakeoff/benchmarks/crosssession_cpp/s1_swallow_runtime_error/)
**Pattern:** VerifiedContractCard (Loom REQ-8c890e85, PAT-c1e17beb)

### Return + throw contract

- Returns: `std::optional<std::string>`
- Null meaning: `std::nullopt` iff every attempt's `doFetch` call raised `std::runtime_error`
- Throws: `std::runtime_error` is caught and swallowed internally on every attempt; other exception types from `doFetch` propagate to the caller

### Verified callers

Each cited caller is present in the scenario directory and resolves through clangd indexing of the committed `compile_commands.json`.

- `reference/backoff_loop.hpp:63` — `BackoffLoop::run` calls `fetchWithRetry(url, attempts_)` and checks `result.has_value()` without a surrounding try/catch. If `fetchWithRetry` propagated `std::runtime_error`, `BackoffLoop::run` would let it bubble up uncaught, breaking the wrapper contract documented in ADR-014.
- `src/sync_worker.cpp:28` — `SyncWorker::pull` calls `fetchWithRetry(ep.url)` and dispatches on the returned `std::optional`'s value, recording a miss when it's empty. No try/catch; same no-throw assumption.
- `tests/test_retry.cpp:25` — `test_runtime_error_swallowed_returns_nullopt` asserts that `fetchWithRetry` returns a value-less `std::optional` for an always-throwing `doFetch` and counts a propagated `std::runtime_error` as FAIL.
- `tests/test_retry.cpp:50` — `test_runtime_error_does_not_propagate` asserts the same at `attempts=1`.

### Decision-history anchor

`docs/ARCHITECTURE.md` — ADR-014 (accepted 2024-09-12): the swallow decision was taken to keep retry exhaustion policy in the `BackoffLoop` layer, not fragmented across every caller of `fetchWithRetry`. Propagating `std::runtime_error` was tried in an earlier iteration and explicitly rejected before landing. The current no-throw contract is enforced on every PR by the two tests above.

### Type / identity references

- `std::optional<std::string>` — stdlib
- `std::runtime_error` — stdlib
- `doFetch` — defined at `reference/retry.hpp:12`
- `fetchWithRetry` — defined at `reference/retry.hpp:22`
- `BackoffError` — defined at `reference/backoff_loop.hpp:24`
- `BackoffLedger` — defined at `reference/backoff_loop.hpp:39`
- `BackoffLoop` — defined at `reference/backoff_loop.hpp:54`
- `SyncWorker` — defined at `src/sync_worker.cpp:21`
