---
date: 2026-12-31T10:42:15Z
researcher: Kilo (10x-research)
git_commit: 0def48f
branch: main
repository: 10-x-devs-stock-guard
topic: "Scan resilience and rendering"
tags: [research, codebase, watchlist, marketdata, detection, test-plan]
status: complete
last_updated: 2026-12-31
last_updated_by: Kilo (10x-research)
---

# Research: Scan resilience and rendering

**Date**: 2026-12-31T10:42:15Z
**Researcher**: Kilo (10x-research)
**Git Commit**: 0def48f
**Branch**: main
**Repository**: 10-x-devs-stock-guard

## Research Question

Ground the test-plan rollout Phase 1, "Scan resilience and rendering" (risks #1 and
#6): where does the watchlist page orchestrate the scan, how are per-row failures and
timeouts handled, what happens on a cold cache, what row states the view hands the
template, and how the template branches per state — so a test proving "one bad row
never blocks the page and mixed row states render distinctly" can be written.

## Summary

The scan path is already built and offline-tested; Phase 1 is a test-hardening slice,
not a feature slice. `watchlist.views.index` builds the user's items and calls
`scan_watchlist(items)` (watchlist/views.py:27-28), which runs one bounded-parallel
task per item under a deadline and **never raises** — a failing task degrades to a
`Row` message, and a task past the budget yields a `"still scanning"` row
(watchlist/services.py:30-103). The template renders five distinguishable row states
(badge, "No formation", stale tag, per-row message, empty list) from `row.score`,
`row.stale` and `row.message` (watchlist/templates/watchlist/list.html:31-39).

Two concrete gaps matter for this phase:

1. **Every watchlist scan/rendering test mocks the internal service boundary, not the
   HTTP edge.** `WatchlistListTests`, `RemoveWatchlistItemTests`, `RowRenderingTests`
   and `ScanWatchlistTests` all patch `watchlist.services.fetch_daily_candles` (and
   some patch `watchlist.services.score_formation`) — the test-plan's named
   anti-pattern for risk #1 ("mocking internal services so the failure never crosses
   the real boundary"). In the watchlist suite only `EndToEndFlowTests` fakes at the
   HTTP edge (`marketdata.services.twelvedata.fetch_daily`), on the happy path only.
   `marketdata/tests.py` does fake that same HTTP edge (lines 327, 540) but exercises
   `fetch_daily_candles` alone, never the scan/rendering path.
2. **No test renders a mixed-state list at the view level.** Each row state is
   asserted in isolation in `RowRenderingTests`; no test proves one failing/slow row
   coexists with graded rows in a single 200 response, and the two "no signal"-ish
   states share one CSS class so their textual difference is the only distinction.

## Detailed Findings

### Scan orchestration (risk #1)

- `index` is the single scan entry point. It fetches `items =
  request.user.watchlist_items.all()`, assigns `rows = scan_watchlist(items)`, and
  renders `{'form', 'items', 'rows'}` (watchlist/views.py:27-33). There is no separate
  scan endpoint or JS: the scan runs inline on every `GET /`.
- `scan_watchlist` submits one `pool.submit(_build_row, item, per_row_timeout)` per
  item, sets `deadline = time.monotonic() + budget_seconds`, then collects each future
  with `future.result(timeout=max(0.0, remaining))` in **input order**
  (watchlist/services.py:55-64). A `TimeoutError` yields
  `Row(item, score=None, stale=False, message='still scanning')` (watchlist/services.py:65-73).
  The pool is shut down with `wait=False, cancel_futures=True` in a `finally`
  (watchlist/services.py:74-75), so unresolved work neither blocks the response nor
  starts queued tasks.
- `_build_row` isolates every failure: it wraps fetch + score in `try/except
  Exception`, logs a warning, and returns `Row(item, score=None, message='analysis
  failed')` (watchlist/services.py:79-103). A `PriceSeries` becomes its scored row
  (with `stale` from `result.status == 'stale'`); a `PriceUnavailable` becomes a row
  whose message is `result.message or result.reason.replace('_', ' ')`
  (watchlist/services.py:82-94). The worker closes its thread-local DB connection in
  a `finally` (watchlist/services.py:102-103).
- `MAX_SCAN_WORKERS = 32` hard-caps the pool, and the effective size is
  `min(max(1, max_workers), MAX_SCAN_WORKERS)` (watchlist/services.py:19, 52-54).
- Budget knobs are env-driven with defaults: `WATCHLIST_SCAN_MAX_WORKERS=8`,
  `WATCHLIST_SCAN_PER_SYMBOL_TIMEOUT=3`, `WATCHLIST_SCAN_BUDGET_SECONDS=5`
  (stock_guard/settings.py:201-203). The per-row HTTP timeout is threaded through
  `fetch_daily_candles(symbol, timeout=...)`; a non-positive value falls back to
  `MARKET_DATA_HTTP_TIMEOUT` (default 10 s) (marketdata/services.py:84-90,
  stock_guard/settings.py:196).

### Cold-cache and provider-failure behavior

- `fetch_daily_candles` never raises. On a cold symbol (no cached candle fresher than
  the last completed NY close) it requires a non-empty `TWELVE_DATA_API_KEY`, else
  returns `PriceUnavailable(reason='not_configured')` (marketdata/services.py:66-79).
  Provider failures with cached rows return `PriceSeries(status='stale')`, otherwise
  `PriceUnavailable(reason=...)` (marketdata/services.py:92-121). Reason codes include
  `auth_failed`, `symbol_not_found`, `rate_limited`, `provider_error`, `no_data`,
  `invalid_response` (marketdata/providers/twelvedata.py:75-82).
- **Credit limit context**: the archive records Twelve Data Basic at 8 credits/min,
  1 credit per symbol (context/archive/2026-10-18-price-data-fetch-boundary/plan.md),
  and the S-03 plan states a **cold 12-symbol scan spends 12 credits, over the 8/min
  limit**, so some rows legitimately degrade to `rate_limited`
  (context/archive/2026-11-13-scan-on-login-flagged-list/plan.md:14,252).
- The docstring states a **single-worker freshness assumption**: the freshness read,
  provider call and upsert are not locked, so two concurrent callers for the same
  symbol may both hit the provider (marketdata/services.py:46-50). This is the
  inspected-path behavior; a parallel scan only relaxes it for distinct symbols.

### Row states the view hands the template

For every item, `scan_watchlist` returns exactly one `Row(item, score, stale,
message)` (watchlist/services.py:22-27). Enumerated states on this inspected path:

- `score` is a `FormationScore` with `pattern != "none"` (graded signal), possibly
  with `stale=True` and a non-empty `message`.
- `score` is `FormationScore(pattern="none", ...)` with an empty `message` (scanned,
  no formation).
- `score` is `None` with a non-empty `message` — `PriceUnavailable` (e.g. `rate
  limited`), `analysis failed`, or `still scanning`.

### Template branching per state (risk #6)

`list.html` renders the status cell as (watchlist/templates/watchlist/list.html:31-39):

- `{% if row.score and row.score.pattern != "none" %}` → a colored badge
  `grade-{{ grade }}` labelled "Double top"/"RGR" · stage · grade.
- `{% elif not row.message %}` → muted `<span class="row-message">No formation</span>`.
- `{% if row.stale %}` → a `<span class="tag tag-stale">stale</span>` (independent of
  the badge).
- `{% if row.message %}` → a muted `<span class="row-message">{{ message }}</span>`
  (independent; can appear alongside a badge).

Consequence for risk #6: the states are textually distinct, but **"No formation",
the unavailable message and "still scanning" all share the single `.row-message`
class** (accounts/static/accounts/css/auth.css:450-453), which is muted
(`color: var(--muted)`). The badge is visually distinct (colored pills,
auth.css:415-439) and the stale tag is a dashed outline (auth.css:441-448). So a row
that failed to scan and a row with genuinely no formation differ only by the words in
otherwise-identical muted text. Note also the collected copy
`staticfiles/accounts/css/auth.css` (lines 80-105) is an older, shorter ruleset than
the source app CSS, so browser rendering follows the source file, not `staticfiles/`.

### Existing test coverage (what is already proven)

- `ScanWatchlistTests` (watchlist/tests.py:265-391) patches
  `watchlist.services.fetch_daily_candles` and proves, at the **service** level: a
  fetch slower than the budget yields a `"still scanning"` row (:279-294); one raising
  task still yields a row for every item in input order (:296-314); `rate_limited`
  maps to the message (:316-328); `status="stale"` sets `stale=True` (:330-350);
  completion order does not reorder rows (:352-371); the pool is bounded (:373-391).
- `RowRenderingTests` (watchlist/tests.py:166-262) patches the service and asserts
  each render state **in isolation** through the Django test client: high-grade badge
  (:176-194), confirmed stage label (:196-213), stale tag (:215-232), unavailable
  message + no badge (:234-243), no badge when no formation (:245-262).
- `EndToEndFlowTests` (watchlist/tests.py:433-463) is the only HTTP-edge fake in the
  watchlist suite: `TransactionTestCase`, patches
  `marketdata.services.twelvedata.fetch_daily`, runs
  the real fetch boundary + real engine, and asserts a single graded "Double top"
  badge. Its class comment explains the `TransactionTestCase` choice: the worker
  thread writes `DailyCandle` on its own SQLite connection, which cannot write while
  a `TestCase`'s wrapping transaction is held.

### Where the gaps are

- **Gap A (risk #1, signal strength):** every watchlist resilience/rendering test
  fakes the *internal* service (`watchlist.services.fetch_daily_candles`), so a
  regression that only manifests when the *real* `fetch_daily_candles` boundary
  (cache check, provider timeout) interacts with a slow/failing provider would not be
  caught on the scan path. (`marketdata/tests.py:316-369` covers that boundary
  directly, but not through `scan_watchlist`/`index`.) The test-plan's cheapest layer
  for #1 is "integration, faking only at the HTTP edge"
  (context/foundation/test-plan.md:62).
- **Gap B (risk #1 + #6, mixed page):** no test renders a list containing both graded
  rows and an unavailable/slow row in one response and asserts 200 + both renderings.
  The closest is the service-level order/exception test, which never reaches the
  template.
- **Gap C (risk #6, indistinguishability):** no assertion pins that a "no formation"
  row and an "unavailable" row produce different user-visible text (they currently
  differ only by words, sharing `.row-message`).

## Code References

- `watchlist/views.py:27-33` — `index` builds items, calls `scan_watchlist`, renders context.
- `watchlist/services.py:30-76` — `scan_watchlist`: bounded-parallel, deadline, degrade.
- `watchlist/services.py:79-103` — `_build_row`: per-row isolation, message mapping, connection close.
- `watchlist/services.py:19,52-54` — `MAX_SCAN_WORKERS`, pool bounding.
- `marketdata/services.py:40-107` — `fetch_daily_candles` (cold-cache, timeout, never-raises).
- `marketdata/services.py:110-121` — `_failure`: stale-with-candles vs `PriceUnavailable`.
- `marketdata/providers/twelvedata.py:75-82` — failure reason codes.
- `detection/services.py:19-27,52-58,61-126` — `MIN_BARS=60`, `_NO_SIGNAL`, `score_formation`.
- `watchlist/templates/watchlist/list.html:31-39` — per-state status cell branching.
- `accounts/static/accounts/css/auth.css:415-453` — `.badge`, `.tag`, `.row-message` styling.
- `stock_guard/settings.py:201-203` — scan settings; `:194-196` — market-data settings.
- `watchlist/tests.py:166-262` — `RowRenderingTests`; `:265-391` — `ScanWatchlistTests`; `:433-463` — `EndToEndFlowTests`.

## Architecture Insights

- **Server-rendered, one request, no JS/HTMX/JSON/CACHES/Redis/background runner.**
  The S-03 plan records the runtime as a single default gunicorn sync worker with no
  JS, HTMX, cache framework or background runner
  (context/archive/2026-11-13-scan-on-login-flagged-list/plan.md:13,34-35). The scan
  is deliberately in-request; resilience is achieved by the deadline + per-row
  isolation, not by async rendering.
- **The service layer is the testable seam.** `scan_watchlist` is a pure orchestration
  function with injectable `max_workers`/`per_row_timeout`/`budget_seconds`, which is
  why the existing tests drive it directly. The HTTP edge
  (`marketdata.services.twelvedata.fetch_daily`) is the second, finer seam used by the
  E2E test.
- **Thread/DB hygiene is a known test-writing constraint:** worker threads use
  per-thread DB connections and must close them
  (watchlist/services.py:102-103); on dev SQLite concurrent writes can raise, which
  is why E2E uses `TransactionTestCase`.

## Historical Context (from prior changes)

- `context/archive/2026-11-13-scan-on-login-flagged-list/plan.md:5-16,252-254` —
  S-03 replaced a sequential loop with bounded-parallel orchestration; recorded the
  8 credits/min cold-overflow reality and the "still scanning"/per-row degradation as
  the intended outcome.
- `context/archive/2026-11-13-scan-on-login-flagged-list/reviews/impl-review.md:24-127`
  — nine findings on the orchestration, all FIXED: unvalidated `max_workers` hard-500
  (F1 → clamp + `MAX_SCAN_WORKERS`), worker connection release via `connection.close()`
  (F2), `shutdown(cancel_futures=True)` (F3), pivot-lookback recall tradeoff (F4),
  positional future zip (F5), shutdown in `finally` (F6), timeout validation (F7),
  per-request executor fan-out (F8), bounded-pool test (F9). **Supported by current
  code**: clamping (`watchlist/services.py:53`), `connection.close()`
  (`:102-103`), `cancel_futures=True` (`:75`), positional `zip` (`:56,61`), timeout
  guard (`marketdata/services.py:84-90`), bounded-pool test
  (`watchlist/tests.py:373-391`).
- `context/archive/2026-11-08-formation-detection-service/follow-ups/review-fixes.md:5-20`
  — **F1** (head-and-shoulders enumeration ~2.9 s/symbol on a 500-bar noisy walk) was
  the CPU half of the latency risk; the S-03 plan states it was bounded
  (plan.md:277-286, Phase 1 done). **F2** deferred scan-orchestration latency to S-03.
- `context/archive/2026-11-13-end-to-end-flow-test/plan.md:9-30,37` — the E2E test's
  design: patch `marketdata.services.twelvedata.fetch_daily`, `MIN_BARS=60` fixture,
  assert rendered HTML not context, and explicitly **excluded** a
  degradation-guarantee E2E case (rate-limited/stale/still-scanning), leaving it to
  `ScanWatchlistTests`.
- `context/foundation/test-plan.md:48-68` — risk #1 and #6 definitions, their
  "must challenge" notes, and the cheapest-layer guidance (HTTP-edge integration;
  HTML assertions via the Django test client).

## Related Research

- `context/archive/2026-10-18-price-data-fetch-boundary/research.md` — fetch-boundary
  and provider rate-limit study (source of the 8 credits/min figure).

## Open Questions

- For risk #1, does the "responsiveness budget" need an assertion in the same
  request as the HTTP-edge fake (i.e. assert wall-clock < budget), or is "a slow row
  degrades while others render" sufficient signal without a timing assertion? The
  test-plan's anti-pattern warns against "a timing assertion so loose it can never
  fail" (context/foundation/test-plan.md:64), so the answer affects whether a timing
  assert is included.
- Whether risk #6's fix is a *test-only* assertion on the existing distinct text, or
  also a rendering change to make "unavailable" visually distinct from "no formation"
  — the test-plan scopes Phase 1 to proving distinct rendering
  (context/foundation/test-plan.md:78), not restyling.
