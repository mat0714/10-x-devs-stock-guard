# Scan Resilience and Rendering Implementation Plan

## Overview

Add HTTP-edge integration tests to the watchlist suite that prove the two
guarantees the current tests do not cover: one slow or failing provider row
never blocks the page (test-plan risk #1), and a list mixing graded,
no-formation and unavailable rows renders each state distinctly in a single
response (risk #6). The provider is faked only at the HTTP edge
(`marketdata.services.twelvedata.fetch_daily`), so the real fetch boundary,
the real detection service, the real bounded-parallel scan and the real
template all run. This is the Phase 1 slice of the test rollout
(`context/foundation/test-plan.md` §3).

## Current State Analysis

The scan path is already built and service-tested; this plan adds no product
behavior. What exists and what is missing:

- `watchlist.views.index` is the single scan entry point — it calls
  `scan_watchlist(items)` inline on every `GET /` and renders
  `{'form', 'items', 'rows'}` (watchlist/views.py:27-33).
- `scan_watchlist` runs one bounded-parallel task per item under a deadline
  and never raises: a raising task degrades to a message row, and a task past
  the budget yields a `"still scanning"` row (watchlist/services.py:30-76,
  79-103).
- The template renders five distinguishable row states from `row.score`,
  `row.stale` and `row.message` (watchlist/templates/watchlist/list.html:31-39):
  a graded badge, `"No formation"`, the stale tag, a per-row message, and the
  empty list.

### Key Discoveries:

- **Every existing watchlist resilience/rendering test mocks the internal
  service boundary, not the HTTP edge.** `WatchlistListTests`,
  `RemoveWatchlistItemTests`, `RowRenderingTests` and `ScanWatchlistTests`
  patch `watchlist.services.fetch_daily_candles` (and some patch
  `watchlist.services.score_formation`) — the test-plan's named anti-pattern
  for risk #1 (watchlist/tests.py:28, 86, 132, 177-178, 286, 319, 333).
- Only `EndToEndFlowTests` fakes at the HTTP edge
  (`marketdata.services.twelvedata.fetch_daily`) and only on the happy path
  (watchlist/tests.py:453-455).
- **`TransactionTestCase` is required** whenever a scan runs: a worker thread
  writes `DailyCandle` on its own SQLite connection, which cannot write while
  a `TestCase`'s wrapping transaction is held (documented at
  watchlist/tests.py:434-436).
- `fetch_daily_candles` never raises: a missing key yields
  `not_configured`, a provider failure with no cached rows yields
  `PriceUnavailable(reason=...)`, and `_build_row` maps the reason to a
  message via `result.message or result.reason.replace('_', ' ')`
  (marketdata/services.py:66-121; watchlist/services.py:89-94).
- `score_formation` returns the all-`none` score deterministically for a
  series shorter than `MIN_BARS = 60` (detection/services.py:24, 69-70).
- Scan knobs are env-driven with safe defaults
  (stock_guard/settings.py:201-203): `WATCHLIST_SCAN_MAX_WORKERS=8`,
  `WATCHLIST_SCAN_PER_SYMBOL_TIMEOUT=3`, `WATCHLIST_SCAN_BUDGET_SECONDS=5`.
  The provider-call seam is guarded by `TWELVE_DATA_API_KEY`
  (stock_guard/settings.py:196; marketdata/services.py:77-79).
- The two "no-signal"-ish states currently share one `.row-message` class and
  differ only by their words (list.html:35, 38) — risk #6's indistinguishability
  concern.

## Desired End State

`watchlist/tests.py` contains a new HTTP-edge integration test class that,
with the provider faked only at `marketdata.services.twelvedata.fetch_daily`,
proves through the Django test client and rendered HTML that:

- a slow provider row degrades to a message row while a graded row still
  renders, in one `200` response;
- a provider failure on one row yields a per-row unavailable message without
  blocking the graded rows;
- a list mixing graded, no-formation and unavailable rows returns `200` and
  renders all three states distinctly, with the "no formation" text and the
  "unavailable" text visibly different.

`context/foundation/test-plan.md` §6.2 records the pattern (location, naming,
reference test, run command). No production code changes.

### Verification:

- `uv run python manage.py test watchlist` passes, including the new class.
- `uv run python manage.py test` (full suite) passes.
- The new tests patch only `marketdata.services.twelvedata.fetch_daily` and
  assert rendered HTML, never `watchlist.services.*`.

## What We're NOT Doing

- **No production template or CSS change.** Risk #6 is settled as a test-only
  assertion on the existing distinct text; `list.html` and `auth.css` stay as
  they are (user decision, this session).
- **No wall-clock/timing assertion.** Responsiveness is proven by graceful
  degradation in one response, not a stopwatch bound (user decision, this
  session; the test-plan warns against a timing assertion so loose it can
  never fail).
- **No changes to the existing mocked service-level tests**
  (`ScanWatchlistTests`, `RowRenderingTests`). They stay as-is; this slice adds
  the HTTP-edge layer alongside them.
- **No new scan/detection behavior, no async rendering, no caching or
  concurrency changes.**
- **No work on test-plan Phases 2–4** (detection-on-realistic-data,
  isolation/input abuse, quality-gates wiring).

## Implementation Approach

One new `TransactionTestCase` class in `watchlist/tests.py`. It fakes the
provider at the finest seam the existing `EndToEndFlowTests` uses
(`marketdata.services.twelvedata.fetch_daily`) with a `side_effect` keyed on
symbol, so each row can independently return candles, raise a
`ProviderError`, or sleep past the scan budget. The real `fetch_daily_candles`
boundary, `score_formation`, `scan_watchlist` and the template all execute.
Assertions read rendered HTML via the test client, matching the existing style.

## Critical Implementation Details

- **Test class must be `TransactionTestCase`.** Worker threads write
  `DailyCandle` on their own SQLite connection; a `TestCase`'s held transaction
  makes that write fail and the row degrades to `"database table is locked"`.
  This is the same constraint the existing E2E test documents
  (watchlist/tests.py:434-436).
- **Fake seam is `marketdata.services.twelvedata.fetch_daily`**, not
  `watchlist.services.fetch_daily_candles` and not
  `watchlist.services.score_formation`. Patching the internal service is
  exactly the anti-pattern this slice exists to remove.
- **Deterministic "no formation" fixture.** A series shorter than
  `MIN_BARS = 60` maps to the all-`none` score with no dependence on pivot
  math (detection/services.py:69-70), so use a short candle series (e.g. 10
  bars) for the no-formation row. This makes the mixed-state test deterministic.
- **`TWELVE_DATA_API_KEY` must be set** for the fetch boundary to reach the
  provider seam; otherwise it short-circuits to `not_configured`
  (marketdata/services.py:77-79). Use `override_settings`.
- **Keep the slow-row sleep modest** (e.g. 0.3-0.5 s) with a small
  `WATCHLIST_SCAN_BUDGET_SECONDS` override; the timed-out worker thread is
  non-daemon and joined at interpreter exit, so a large sleep slows the suite.
- **Row order is preserved** (input order), so assert per-symbol, not position.

## Phase 1: HTTP-edge scan resilience and rendering tests

### Overview

Add the HTTP-edge integration test class covering risk #1 (a bad row never
blocks the page) and risk #6 (mixed row states render distinctly), then record
the pattern in the test-plan cookbook.

### Changes Required:

#### 1. New HTTP-edge integration test class

**File**: `watchlist/tests.py`

**Intent**: Add a `TransactionTestCase` class that drives `GET /` through the
Django test client with the provider faked at the HTTP edge, and asserts on
rendered HTML that one slow/failing row degrades without blocking graded rows
and that a mixed-state list renders each state distinctly. Reuse the existing
`_planted_double_top` / `FORMING_DOUBLE_TOP_LEGS` helper (watchlist/tests.py:394-430)
for the graded row.

**Contract**: A `side_effect`-driven fake of
`marketdata.services.twelvedata.fetch_daily(symbol, *, bars, timeout, api_key, ...)`
that returns a candle list for graded/no-formation symbols, raises
`ProviderError(reason, message)` for the unavailable symbol, and sleeps past
the budget for the slow symbol. Class-level or per-test `override_settings`
for `TWELVE_DATA_API_KEY`, and — for the slow-row test —
`WATCHLIST_SCAN_BUDGET_SECONDS` / `WATCHLIST_SCAN_PER_SYMBOL_TIMEOUT`. Methods:
a slow-row degradation test, a failing-provider-row test, and a mixed-state
test asserting `200` plus a graded badge, the `"No formation"` text, the
unavailable message, and that the no-formation and unavailable texts differ.
The two fixture series (graded double-top; short `MIN_BARS`-under no-formation
series) are small local helpers.

#### 2. Test-plan cookbook fill-in

**File**: `context/foundation/test-plan.md`

**Intent**: Replace the §6.2 "TBD — see §3 Phase 1" placeholder with the
landed pattern so the next contributor can add an integration test the same
way.

**Contract**: §6.2 gains the location (`watchlist/tests.py`), the naming
convention of the new class, the reference test, and the run command
`uv run python manage.py test watchlist`. Leave §3 status (orchestrator-owned)
and all other sections untouched.

### Success Criteria:

#### Automated Verification:

- Watchlist suite passes: `uv run python manage.py test watchlist`
- Full test suite passes: `uv run python manage.py test`
- New tests patch only `marketdata.services.twelvedata.fetch_daily` — grep the
  new class and confirm no `watchlist.services.fetch_daily_candles` or
  `watchlist.services.score_formation` patch remains

#### Manual Verification:

- Read the new tests and confirm they fake only at the provider HTTP edge and
  assert rendered HTML across the three scenarios (slow, failing, mixed)
- Confirm `context/foundation/test-plan.md` §6.2 reflects the landed pattern
  (location, naming, reference test, run command)

**Implementation Note**: After completing this phase and all automated
verification passes, pause here for manual confirmation from the human that
the manual testing was successful before proceeding.

---

## Testing Strategy

### Unit Tests:

- Not applicable — this slice is integration-level by design; the service-level
  unit behavior is already covered by `ScanWatchlistTests`.

### Integration Tests:

- Slow provider row → `"still scanning"` row + graded row in one `200`.
- Failing provider row → unavailable message row + graded rows in one `200`.
- Mixed graded/no-formation/unavailable list → `200` with all three distinct
  states, and no-formation text ≠ unavailable text.

### Manual Testing Steps:

1. Run `uv run python manage.py test watchlist` and confirm the new class is
   collected and green.
2. Inspect the new class to confirm no `watchlist.services.*` patch remains.
3. Check `test-plan.md` §6.2 reads as a usable cookbook entry.

## Performance Considerations

None in production — no application code changes. Test wall-clock is kept
bounded by a small scan-budget override and a modest slow-row sleep.

## Migration Notes

Not applicable — no schema or data changes.

## References

- Related research: `context/changes/testing-scan-resilience-and-rendering/research.md`
- Related plan: `context/foundation/test-plan.md` §2 (risks #1, #6), §3 Phase 1, §6.2
- Similar implementation: `EndToEndFlowTests` (watchlist/tests.py:433-463)
- Scan orchestration: `watchlist/services.py:30-103`
- Fetch boundary: `marketdata/services.py:40-121`
- Provider reason codes: `marketdata/providers/twelvedata.py:75-82`
- Template row branching: `watchlist/templates/watchlist/list.html:31-39`

## Progress

> Convention: `- [ ]` pending, `- [x]` done. Append ` — <commit sha>` when a step lands. Do not rename step titles. See `references/progress-format.md`.

### Phase 1: HTTP-edge scan resilience and rendering tests

#### Automated

- [x] 1.1 Watchlist suite passes: `uv run python manage.py test watchlist` — 95ab10e
- [x] 1.2 Full test suite passes: `uv run python manage.py test` — 95ab10e
- [x] 1.3 New tests patch only the provider HTTP edge (no internal-service patches) — 95ab10e

#### Manual

- [x] 1.4 New tests fake only at the HTTP edge and assert rendered HTML across the three scenarios — 95ab10e
- [x] 1.5 test-plan.md §6.2 cookbook reflects the landed pattern — 95ab10e
