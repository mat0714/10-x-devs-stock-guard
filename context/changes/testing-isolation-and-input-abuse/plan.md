# Isolation and Input Abuse Implementation Plan

## Overview

Close test-plan rollout Phase 3 (`context/foundation/test-plan.md:80`, risks #4
and #7) by adding HTTP-edge integration tests to `watchlist/tests.py` that prove
per-user isolation on every watchlist path, and that junk ticker input can never
become a stored symbol while the global price cache prevents duplicated provider
calls. Then fill test-plan §6.4 and §6.5. **This change writes tests and
documentation only; no production code is changed.**

## Current State Analysis

Research (`context/changes/testing-isolation-and-input-abuse/research.md`)
enumerated every path that reaches a `WatchlistItem,` a scan result, or shared
market data, and mapped the input/cache/quota surface. What exists and what is
missing:

- Every read/write path is already user-scoped: the list reads
  `request.user.watchlist_items.all()` (`watchlist/views.py:27`), the add form
  forces `instance.user = self.user` with a per-user duplicate check
  (`watchlist/forms.py:29-39`), and delete is
  `get_object_or_404(WatchlistItem, pk=pk, user=request.user)` → **404, not
  403** (`watchlist/views.py:39`). No project model is registered in admin
  (`watchlist/admin.py:1-3`, `marketdata/admin.py:1-3`).
- `DailyCandle` has **no user FK** and is intentionally shared market data
  (`marketdata/models.py:4-20`); the cache is keyed by `(symbol, date)` and read
  by `symbol` alone (`marketdata/services.py:66-75`), so a second user's scan of
  an already-fresh symbol is served without a provider call. Formation scores are
  computed per request and never persisted (`detection/services.py:61`), so there
  is no per-user scan-result store to leak.
- Ticker format is gated by `SYMBOL_PATTERN = re.compile(r"^[A-Z][A-Z0-9.\-]{0,15}$")`
  (`watchlist/forms.py:8`); the add POST makes **no** provider call — credits are
  spent only on the next list render (`watchlist/views.py:24,28`).
- **No per-user cap and no request throttle exist** anywhere (`stock_guard/settings.py:47-69`).
  The only request-scoped bound is scan concurrency (`watchlist/services.py:19`).

Existing coverage (in `watchlist/tests.py`): list-omits-another-user's-rows with
**distinct** symbols (`:94-106`), foreign-PK delete → 404 (`:157-164`),
bad-format add produces a form error (`:52-57`), and the archived Phase 1
mixed-state test already renders a `symbol_not_found` row (`:557-576`).

### Key Discoveries:

- The test seam is fixed: fake the provider **only** at
  `marketdata.services.twelvedata.fetch_daily` and use `TransactionTestCase`
  (a scan runs on `GET /` and writes `DailyCandle` from a worker thread)
  (`watchlist/tests.py:466-609`).
- Isolation gaps to close: two users each holding the **same** symbol is not
  tested — every existing isolation test uses distinct symbols, so it cannot
  distinguish user-scoping from per-user uniqueness
  (`watchlist/tests.py:94-106,157-164`).
- Quota gaps to close: no test proves malformed input makes **zero** provider
  calls, that the add POST itself spends no credit, or that the shared cache
  serves a second user without a second provider call
  (`research.md:186-196`).
- The existing cache-hit-without-a-call guarantee is proven only at the service
  level via `patch("django.utils.timezone.now", ...)`
  (`marketdata/tests.py:317`); the two-user HTTP-level version does not exist.

## Desired End State

`watchlist/tests.py` contains two new `TransactionTestCase` classes that, with
the provider faked only at `marketdata.services.twelvedata.fetch_daily`, prove
through the Django test client and rendered HTML that:

- **Isolation (risk #4):** when Alice and Bob each store the **same** symbol,
  Alice's page renders only her own row (her `delete` URL, not Bob's), Bob's add
  of a symbol Alice already holds succeeds as Bob's own row, and neither user can
  delete the other's row (foreign PK → 404, row survives).
- **Input abuse (risk #7):** malformed and over-length tickers are rejected by
  the form with zero provider calls and no stored row; the add POST spends no
  provider credit; and a second user's scan of an already-fresh symbol triggers
  no second provider call (the shared cache absorbs it).

`context/foundation/test-plan.md` §6.4 and §6.5 record the two patterns, and the
§3 Phase 3 row is marked `complete`.

### Verification:

- `uv run python manage.py test watchlist` passes, including both new classes.
- `uv run python manage.py test` (full suite) passes.
- The new tests patch only `marketdata.services.twelvedata.fetch_daily` and
  assert rendered HTML and provider call counts.

## What We're NOT Doing

- **No per-user watchlist cap and no add-endpoint throttle** (user decision, this
  session). Research found neither exists; a cap is a product-policy change the
  PRD does not require, so it is recorded as a known gap, not implemented. Tests
  deliberately do **not** assert that unlimited adds succeed (that would lock in
  the absence of a cap and break the day one is added).
- **No production code, template, or settings change.**
- **No changes to the existing isolation/add/rendering tests** — new classes sit
  alongside them; overlap with `test_mixedRowStatesRenderDistinctly`'s
  `symbol_not_found` row is noted, not removed.
- **No credit/quota accounting, retry, or backoff** — none exists and none is in
  scope.
- **No work on test-plan Phases 4** (quality-gates wiring).
- **Not touching archived changes** under `context/archive/`.

## Implementation Approach

Two phases, mirroring the two §6 cookbook targets. Phase 1 adds a two-user
`IsolationTests` class and fills §6.4. Phase 2 adds an `InputAbuseTests` class
and fills §6.5. Both fake the provider at the HTTP edge with a `side_effect`
keyed on symbol, run the real fetch boundary / scan / template, and assert on
rendered HTML plus provider call counts.

## Critical Implementation Details

- **Both new classes must be `TransactionTestCase`.** A scan runs on `GET /`
  (and on the invalid-POST render), and its worker thread writes `DailyCandle` on
  its own SQLite connection, which a `TestCase`'s held transaction blocks —
  the row degrades to `"database table is locked"` (`watchlist/tests.py:434-436,467-470`).
- **Fake seam is `marketdata.services.twelvedata.fetch_daily`**, never
  `watchlist.services.fetch_daily_candles` / `.score_formation`. The
  `side_effect` signature is `fetch_daily(symbol, *, bars, timeout, api_key, ...)`
  (`marketdata/providers/twelvedata.py:14-22`).
- **`TWELVE_DATA_API_KEY` must be set** (`override_settings`) or the boundary
  short-circuits to `not_configured` before reaching the fake
  (`marketdata/services.py:77-79`).
- **For the shared-cache test, patch `django.utils.timezone.now`** to a fixed
  instant at/after a weekday 16:00 ET close, so the first render stores a fresh
  `fetched_at` and the second render is deterministically a cache hit
  (`marketdata/services.py:64-75,179-192`; pattern at `marketdata/tests.py:317`).

## Phase 1: Two-user isolation tests + §6.4

### Overview

Add a two-user isolation class that proves scoping (not merely uniqueness) on the
list, add, and delete paths when both users hold the same symbol, then record the
ownership pattern in cookbook §6.4.

### Changes Required:

#### 1. Two-user isolation test class

**File**: `watchlist/tests.py`

**Intent**: Add an `IsolationTests(TransactionTestCase)` class in which Alice and
Bob each store the **same** symbol, proving each path is scoped to the acting
user. Reuse the existing `_planted_double_top` / `FORMING_DOUBLE_TOP_LEGS`
helpers for the graded row and fake the provider at the HTTP edge with a
`side_effect` keyed on symbol. Methods:

- **Same-symbol list isolation:** Alice and Bob both hold `AAPL`; Alice's `GET /`
  renders only her own row. Because both rows share the symbol text, assert on the
  **PK in the rendered `delete` URL** — Alice's `/watchlist/<pk>/delete/` is
  present, Bob's is absent — plus `response.context["items"]` equals Alice's
  queryset (`watchlist/templates/watchlist/list.html:41`).
- **Add of a symbol another user holds:** Bob holds `AAPL`; Alice `POST`s `AAPL`
  and gets a redirect (success), creating Alice's own row; total rows become two.
  This proves uniqueness is per-user, not global (`watchlist/forms.py:29-31`).
- **Foreign-PK delete with an owned same-symbol row:** Alice and Bob both hold
  `AAPL`; Alice `POST`s delete with Bob's PK → 404 and both rows survive; Alice
  `POST`s delete with her own PK → redirect and only her row is gone
  (`watchlist/views.py:39`).

**Contract**: `TransactionTestCase`; `override_settings(TWELVE_DATA_API_KEY="test-key")`
and/or `WATCHLIST_SCAN_MAX_WORKERS=1`; provider faked at
`marketdata.services.twelvedata.fetch_daily`; assertions per **user identity and
PK**, not symbol text. No production change.

#### 2. Fill cookbook §6.4

**File**: `context/foundation/test-plan.md`

**Intent**: Replace the §6.4 "TBD — see §3 Phase 3" placeholder
(`test-plan.md:196-198`) with the two-user ownership pattern this change lands.

**Contract**: Update `### 6.4 Adding a test for a new view / endpoint` only:
location (`watchlist/tests.py`), class-naming convention, the reference test, and
the rules — fake only at the provider HTTP edge, use `TransactionTestCase`, make
both users hold the **same** symbol so the test distinguishes scoping from
uniqueness, and key assertions on the PK in the rendered `delete` URL, not the
symbol text. Leave §3 status untouched (Phase 2 closes the row).

### Success Criteria:

#### Automated Verification:

- Watchlist suite passes: `uv run python manage.py test watchlist`
- New isolation class is collected and passes: `uv run python manage.py test watchlist.tests.IsolationTests`

#### Manual Verification:

- Read `IsolationTests` and confirm every assertion distinguishes user-scoping
  from per-user uniqueness (both users hold the same symbol; assertions key on
  the delete-URL PK, not symbol text).

**Implementation Note**: After completing this phase and all automated verification passes, pause here for manual confirmation from the human that the manual testing was successful before proceeding to the next phase. Phase blocks use plain bullets — the corresponding `- [ ]` checkboxes live in the `## Progress` section at the bottom of the plan.

---

## Phase 2: Input-abuse & quota tests + §6.5

### Overview

Add an input-abuse class proving malformed input can never become a stored symbol
and that neither the add path nor a second user's scan duplicates provider
credit, then fill cookbook §6.5 and close the §3 row.

### Changes Required:

#### 1. Input-abuse and quota test class

**File**: `watchlist/tests.py`

**Intent**: Add an `InputAbuseTests(TransactionTestCase)` class that fakes the
provider at the HTTP edge and asserts provider call counts. Methods:

- **Malformed / over-length input is free and stores nothing:** for cases
  `"1BAD!"`, `"AAPL; DROP"`, a 17-character symbol, and a leading-digit symbol,
  `POST /` yields `200` with a `symbol` form error, creates no `WatchlistItem`
  and no `DailyCandle`, and the provider fake is **never called** — the junk
  never becomes a symbol the scan would later pay for
  (`watchlist/forms.py:22-33`).
- **A format-valid add spends no credit:** `POST` a valid symbol from an empty
  list and assert the provider fake was **not called** during the add — credit is
  spent only on a render (`watchlist/views.py:24,28`).
- **The shared cache absorbs a second user's scan:** with
  `patch("django.utils.timezone.now", return_value=<fixed instant at/after a
  weekday close>)`, Alice stores `AAPL` and `GET`s the page (provider called
  **once**, data stored fresh); then Bob stores `AAPL` and `GET`s the page — the
  provider fake's call count stays **1** because Bob's scan is served from the
  global `(symbol, date)` cache with no extra credit
  (`marketdata/services.py:64-75`).

**Contract**: `TransactionTestCase`;
`override_settings(TWELVE_DATA_API_KEY="test-key", WATCHLIST_SCAN_MAX_WORKERS=1)`;
provider faked only at `marketdata.services.twelvedata.fetch_daily` with a
symbol-keyed `side_effect`; the cache test additionally patches
`django.utils.timezone.now` (`marketdata/tests.py:317`). Assert via
`fetch.assert_not_called()` / `fetch.call_count`. No production change.

#### 2. Fill cookbook §6.5 and close the §3 row

**File**: `context/foundation/test-plan.md`

**Intent**: Replace the §6.5 "TBD — see §3 Phase 3" placeholder
(`test-plan.md:200-202`) with the input-validation/quota-abuse pattern, and mark
the §3 Phase 3 row `complete`.

**Contract**: Update `### 6.5 Adding a test for input validation and quota abuse`
only: location (`watchlist/tests.py`), class-naming convention, the reference
test, and the rules — fake only at the provider HTTP edge and assert call counts,
prove malformed input makes zero provider calls and stores nothing, and prove the
global cache serves a second user without a second provider call by patching
`django.utils.timezone.now`; note the deliberate absence of a per-user cap
(a future cap is a product change, not covered here). Then set the §3 table's
Phase 3 row `Status` to `complete` (`test-plan.md:80`), matching the archived
Phase 2 precedent.

### Success Criteria:

#### Automated Verification:

- Watchlist suite passes: `uv run python manage.py test watchlist`
- New input-abuse class is collected and passes: `uv run python manage.py test watchlist.tests.InputAbuseTests`
- Full suite passes: `uv run python manage.py test`

#### Manual Verification:

- Read `InputAbuseTests` and confirm it fakes only
  `marketdata.services.twelvedata.fetch_daily`, asserts provider call counts, and
  patches `django.utils.timezone.now` for the cache-hit test.
- Confirm `test-plan.md` §6.4 and §6.5 no longer read "TBD" and match the tests
  added, and that the §3 Phase 3 row `Status` is `complete`.

**Implementation Note**: After completing this phase and all automated verification passes, pause here for manual confirmation from the human that the manual testing was successful before proceeding. Phase blocks use plain bullets — the corresponding `- [ ]` checkboxes live in the `## Progress` section at the bottom of the plan.

---

## Testing Strategy

### Unit Tests:

- Not applicable — this slice is integration-level by design; the boundary-level
  no-call guarantees (`invalid_symbol`, cache hit) are already unit-tested in
  `marketdata/tests.py`.

### Integration Tests:

- Same-symbol two-user list isolation; per-user add uniqueness; foreign-PK delete
  while the owner's own same-symbol row survives.
- Malformed / over-length ticker → form error, no row, zero provider calls.
- Add POST spends no provider credit.
- Second user's scan of a fresh symbol → no second provider call (shared cache).

### Manual Testing Steps:

1. `uv run python manage.py test watchlist` and confirm both new classes are
   collected and green.
2. Inspect both classes to confirm no `watchlist.services.*` patch remains and
   provider call counts are asserted.
3. Check `test-plan.md` §6.4 / §6.5 read as usable cookbook entries and the §3
   Phase 3 row is `complete`.

## Performance Considerations

None in production — tests and documentation only. Suite wall-clock stays bounded
by reusing the small scan overrides and short fixtures the existing HTTP-edge
tests use; the cache test patches the clock rather than sleeping.

## Migration Notes

Not applicable — no schema or data changes.

## References

- Related research: `context/changes/testing-isolation-and-input-abuse/research.md`
- Test plan: `context/foundation/test-plan.md:53,56,80,196-202`
- Isolation paths: `watchlist/views.py:11-41`; `watchlist/forms.py:8,22-39`; `watchlist/models.py:6-22`
- Quota/cache surface: `marketdata/services.py:40-107,179-192`; `marketdata/providers/twelvedata.py:14-82`
- HTTP-edge test pattern: `watchlist/tests.py:466-609`
- Service-level cache test to mirror at HTTP level: `marketdata/tests.py:317`
- Archived phases: `context/archive/2026-12-31-testing-scan-resilience-and-rendering/plan.md`, `context/archive/2026-12-31-testing-detection-on-realistic-data/plan.md`

## Progress

> Convention: `- [ ]` pending, `- [x]` done. Append ` — <commit sha>` when a step lands. Do not rename step titles. See `references/progress-format.md`.

### Phase 1: Two-user isolation tests + §6.4

#### Automated

- [x] 1.1 Watchlist suite passes: `uv run python manage.py test watchlist` — 2ff35e9
- [x] 1.2 New isolation class is collected and passes: `uv run python manage.py test watchlist.tests.IsolationTests` — 2ff35e9

#### Manual

- [x] 1.3 Isolation tests distinguish user-scoping from per-user uniqueness (same symbol both users; assertions key on the delete-URL PK, not symbol text) — 2ff35e9

### Phase 2: Input-abuse & quota tests + §6.5

#### Automated

- [x] 2.1 Watchlist suite passes: `uv run python manage.py test watchlist` — 6bbf567
- [x] 2.2 New input-abuse class is collected and passes: `uv run python manage.py test watchlist.tests.InputAbuseTests` — 6bbf567
- [x] 2.3 Full suite passes: `uv run python manage.py test` — 6bbf567

#### Manual

- [x] 2.4 New tests fake only the provider HTTP edge, assert provider call counts, and patch `django.utils.timezone.now` for the cache test — 6bbf567
- [x] 2.5 test-plan §6.4 and §6.5 no longer read "TBD" and match the added tests; §3 Phase 3 row Status is `complete` — 6bbf567
