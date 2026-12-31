# Detection on Realistic Data Implementation Plan

## Overview

Close test-plan rollout Phase 2 (`context/foundation/test-plan.md:79`, risks #2 and #3): prove that independently labelled realistic series grade correctly and stay within an agreed time budget — **without** copying the implementation's own output. This change writes tests only; no production code is changed unless the engine proves wrong.

## Current State Analysis

- The detection engine is real, but the *expected grades* are not independently sourced. `GRADE_MEDIUM = 0.45` and `GRADE_HIGH = 0.70` (`detection/services.py:26-27`) appear only in the implementation and the archived S-02 plan; the PRD explicitly refuses to pin the number (`context/foundation/prd.md:110,141`).
- Every existing grade assertion mirrors the code's own band (`detection/tests.py:255-256,264,272`) — the test-plan's named oracle anti-pattern (`test-plan.md:63`).
- No independent oracle exists in the repo (no fixtures/golden/captured series). All series are synthetic; only **one** test scores a noisy series (`_noisy_candles`, seed 19, `detection/tests.py:382-408`). Every stale / invalidated / downtrend-bounce / no-pattern case runs on **clean linear legs only** (`detection/tests.py:310-379`) — Gap B.
- The only timing guard is a single-seed `elapsed < 1.0` s (`detection/tests.py:389-392`) — Gap C; no budget is expressed against the 3 s per-row knob (`stock_guard/settings.py:202`).
- `score_formation` is called uncapped inside the scan (`watchlist/services.py:85`) and `pool.shutdown(wait=False, cancel_futures=True)` (`watchlist/services.py:75`) cannot stop an already-running task — the concrete mechanism behind risk #3.
- The scan test seam is established: `HTTPEdgeScanTests` in `watchlist/tests.py:466` uses `TransactionTestCase`, fakes only `marketdata.services.twelvedata.fetch_daily`, and overrides `WATCHLIST_SCAN_*` knobs.

## Desired End State

The detection suite proves, on realistic noisy series, that:
1. the geometry-specified **pattern** and **stage** labels are correct,
2. a textbook-clean pattern **outranks** a marginal one (ordering, independent of any constant),
3. a saturated textbook geometry lands in the top grade band while a saturated-absent / marginal one does not,
4. stale / invalidated / downtrend-bounce / no-pattern fixtures on noise return **no formation**, and
5. a deliberately worst-case series scores within an agreed budget across multiple seeds, and one scan-level test shows a costly score cannot blank the page.

Verification: `uv run python manage.py test detection` and `uv run python manage.py test watchlist` pass, and `context/foundation/test-plan.md` §6.1 is filled in.

### Key Discoveries:

- The **independent** expectation sources are: pattern/stage geometry (independently specified by formation shape), relative ordering (monotone in pattern quality), and a *derived* top-band floor for a fully saturated geometry — never a copied `0.45`/`0.70` literal. (`context/archive/2026-11-08-formation-detection-service/research.md:113-123`; `detection/patterns.py:8-40`.)
- The sub-score is a bounded weighted sum whose five components each clamp to `[0,1]` (`detection/patterns.py:301-359`); a fixture engineered so every component saturates can only reach the top band regardless of the exact cut-off.
- `_noisy_candles` (`detection/tests.py:213`) already accepts `planted_legs`, `seed`, `prefix_bars`, `sigma` — it can be reused as the realistic-fixture builder by supplying per-case legs plus the ramp that lifts the pattern above the noise prefix.
- The scan-level guard must keep the HTTP-edge rule (`test-plan.md:138-156`): fake `fetch_daily` to return a pathological real series so the *real* `score_formation` runs, rather than patching `score_formation` itself.

## What We're NOT Doing

- **Not pinning `GRADE_MEDIUM`/`GRADE_HIGH` as a product decision** — the PRD deliberately defers the number; the tests assert bands/ordering, not literals.
- **Not rewriting the existing oracle-coupled assertions** (`detection/tests.py:250-265,267-273`) — they still guard the wiring; new independent tests sit alongside them. (Overlap noted, not removed.)
- **Not committing captured real-market data** — none exists and no dataset is in scope; fixtures stay seeded-synthetic.
- **Not changing production code** (engine, thresholds, scan) — unless a new test exposes a genuine defect, in which case it is raised as a mismatch, not silently fixed.
- **Not adding mypy/ruff or CI wiring** — that is Phase 4 of the test plan.
- **Not touching archived changes** under `context/archive/`.

## Implementation Approach

Two phases. Phase 1 builds the realistic seeded-noise fixtures and the independent-oracle grading tests (closing Gaps A and B). Phase 2 adds the worst-case time budget, one scan-level guard (Gap C/D, risk #3), and the §6.1 cookbook entry. Both phases follow existing patterns: plain `TestCase` with in-memory `PriceSeries` for the detection layer; `HTTPEdgeScanTests`-style `TransactionTestCase` for the scan layer.

## Phase 1: Realistic fixtures + independent-oracle grading tests

### Overview

Add a parametrized seeded-noise fixture path and a new test class that grades realistic noisy series against independently derived expectations (geometry labels, ordering, derived band), plus noisy negative cases that today run only on clean legs.

### Changes Required:

#### 1. Parametrized noisy fixtures

**File**: `detection/tests.py`

**Intent**: Generalize the realistic-series source so each pattern case can be planted on a seeded noise prefix, reusing the existing `_noisy_candles` builder rather than adding a second mechanism. Add named leg tuples (each preceded by the existing ramp leg so the pattern sits at the top of the range) for: textbook forming double top, marginal/asymmetric forming double top, confirmed double top (neckline break), stale forming double top, invalidated double top (rally above top), downtrend-bounce double top, and a no-pattern series.

**Contract**: Reuse `_noisy_candles(*, seed, prefix_bars, sigma, planted_legs, ...)`; add module-level `*_LEGS` constants and, where a case needs a distinct geometry, a thin helper that calls it with the ramp prepended. Fixtures must be fully deterministic (fixed seeds), each returning a `PriceSeries`-ready candle tuple under 500 bars.

#### 2. Independent-oracle grading tests

**File**: `detection/tests.py`

**Intent**: Add a test class (e.g. `RealisticGradingTests`) that asserts against independently derived expectations — never against a copied grade literal:

- **Geometry labels**: each planted fixture yields the exact geometry-specified `pattern` and `stage` (e.g. a planted forming double top → `pattern="double_top"`, `stage="forming"`; a planted head-and-shoulders → `"head_shoulders"`).
- **Ordering**: the textbook-clean fixture's `score` is strictly greater than the marginal variant's `score` within the same pattern family. This assertion depends on no constant and cannot pass by luck.
- **Derived band**: a fixture engineered so every documented sub-score component saturates (near-perfect symmetry, deep retrace, strong prior advance, generous separation/break) must land in the top band (`grade == "high"`), while a deliberately marginal / absent one must not (`grade != "high"`). The band is a *derived* claim about a saturated weighted sum — not read from a test run — and the assertion must fail if the engine regresses. State this reasoning in a test comment.
- **Noisy negative cases** (closes Gap B): stale, invalidated (rally above top), downtrend-bounce, and no-pattern fixtures on noise each yield `pattern == "none"` and `evidence is None`.

**Contract**: Plain `django.test.TestCase`; call `score_formation(_price_series(candles))` directly (the mandated DB-free seam, `AGENTS.md` Hard rules). Assertions reference the fixture's construction intent, and must not use `GRADE_MEDIUM`/`GRADE_HIGH` or `assertIn(grade, ("medium","high"))` set-membership copied from current output.

### Success Criteria:

#### Automated Verification:

- Detection suite passes: `uv run python manage.py test detection`
- New realistic-grading tests are collected and pass: `uv run python manage.py test detection.tests.RealisticGradingTests`

#### Manual Verification:

- Read the new tests and confirm every expected value is derived from geometry/ordering/derived-band reasoning, not copied from a run of `score_formation`.
- Confirm at least one noisy fixture exists for each of forming double top, confirmed double top, stale, invalidated, downtrend-bounce, and no-pattern.

**Implementation Note**: After completing this phase and all automated verification passes, pause here for manual confirmation from the human that the manual testing was successful before proceeding to the next phase. Phase blocks use plain bullets — the corresponding `- [ ]` checkboxes live in the `## Progress` section at the bottom of the plan.

---

## Phase 2: Worst-case time budget + scan-level guard + cookbook

### Overview

Bound the runtime by a deliberate worst-case series over a multi-seed sweep, add one scan-level test proving a costly score cannot blank the page, and fill test-plan §6.1.

### Changes Required:

#### 1. Worst-case time budget (multi-seed)

**File**: `detection/tests.py`

**Intent**: Add a test asserting a deliberately costly series (high-sigma seeded noise, 500 bars, many pivots) scores within an agreed budget of **< 1.5 s** — half the 3 s per-row HTTP knob (`stock_guard/settings.py:202`), so a single choppy symbol cannot consume the per-row allowance. Assert across a sweep of several distinct seeds (e.g. 5) and require every seed to stay under budget, so the guard cannot pass on one lucky seed.

**Contract**: Extend `detection/tests.py`; use `time.perf_counter()` around `score_formation` on the costly series, loop over a fixed tuple of seeds, and assert `elapsed < 1.5` per seed. Reuse the noisy builder. The assertion is a real can-fail bound tied to a deployment knob, not a formality.

#### 2. Scan-level guard for a costly score

**File**: `watchlist/tests.py`

**Intent**: Add one test proving that a row whose *scoring* (not fetching) is costly does not blank the page. Fake only at the provider HTTP edge so the real `score_formation` runs against a pathological real series, set the scan budget small, and assert the page still returns with the normal row rendered (and the costly row either scored or marked `"still scanning"`).

**Contract**: Follow the `HTTPEdgeScanTests` pattern (`watchlist/tests.py:466`): `TransactionTestCase`, `patch("marketdata.services.twelvedata.fetch_daily", side_effect=fake_fetch)` returning the worst-case candle series for one symbol and a normal forming double-top series for the other, `override_settings(TWELVE_DATA_API_KEY=..., WATCHLIST_SCAN_BUDGET_SECONDS=<small>, WATCHLIST_SCAN_MAX_WORKERS=1)`. Assert on rendered HTML (`assertContains`) per symbol. Do **not** patch `watchlist.services.score_formation`.

#### 3. Fill the §6.1 cookbook entry

**File**: `context/foundation/test-plan.md`

**Intent**: Replace the `§6.1 Adding a unit test` placeholder (`test-plan.md:124-126`, currently "TBD — see §3 Phase 2") with the project's canonical recipe for a detection test with independently derived expectations.

**Contract**: Update the `### 6.1 Adding a unit test` subsection only: location (`detection/tests.py`), naming convention, the reference test added in this change, the seeded-noise fixture builder rule, the "derive expectations, never copy output" rule, and the run command `uv run python manage.py test detection`. Also flip the `§3` Phase 2 row `Status` to `complete` per the orchestrator's state machine.

### Success Criteria:

#### Automated Verification:

- Detection suite passes: `uv run python manage.py test detection`
- Watchlist suite passes: `uv run python manage.py test watchlist`
- Full suite passes: `uv run python manage.py test`

#### Manual Verification:

- Run `uv run python manage.py test detection` two or three times locally and confirm the worst-case timing test is stable (no flake near the 1.5 s bound).
- Confirm §6.1 no longer reads "TBD" and matches the tests actually added.

**Implementation Note**: After completing this phase and all automated verification passes, pause here for manual confirmation from the human that the manual testing was successful before proceeding. Phase blocks use plain bullets — the corresponding `- [ ]` checkboxes live in the `## Progress` section at the bottom of the plan.

---

## Testing Strategy

### Unit Tests:

- Realistic noisy series: exact pattern/stage labels, cross-fixture score ordering, derived top-band vs not-top-band, and noisy negative cases (stale, invalidated, downtrend-bounce, no-pattern).
- Worst-case runtime across a multi-seed sweep against a budget tied to the per-row knob.

### Integration Tests:

- One scan-level test (HTTP-edge fake) proving a costly score does not blank the page or block the normal row.

### Manual Testing Steps:

1. `uv run python manage.py test detection` and confirm the new grading + timing tests pass.
2. Inspect the new tests for oracle independence (no booked-in grade literals).
3. `uv run python manage.py test watchlist` and confirm the scan guard renders the good row.
4. Re-run the detection suite a couple of times to check timing stability.

## Performance Considerations

The worst-case timing test intentionally scores a pathological series; the 1.5 s bound is half the 3 s per-row HTTP timeout, tying the assertion to a real deployment knob. The multi-seed sweep keeps total added suite time modest (a handful of ~0.2–1 s scores). No production performance change.

## Migration Notes

Not applicable — tests and a documentation section only; no schema or data changes.

## References

- Related research: `context/changes/testing-detection-on-realistic-data/research.md`
- Test plan: `context/foundation/test-plan.md:51-64,79,124-126`
- Existing builders/tests: `detection/tests.py:129,213,382-408`
- Engine: `detection/services.py:19-27,61-129`; `detection/patterns.py:8-40,301-359`
- Scan path/edge pattern: `watchlist/services.py:75,85`; `watchlist/tests.py:466`
- Settings knobs: `stock_guard/settings.py:194-203`

## Progress

> Convention: `- [ ]` pending, `- [x]` done. Append ` — <commit sha>` when a step lands. Do not rename step titles. See `references/progress-format.md`.

### Phase 1: Realistic fixtures + independent-oracle grading tests

#### Automated

- [x] 1.1 Detection suite passes: `uv run python manage.py test detection` — 0b9a20d
- [x] 1.2 New realistic-grading tests collected and pass: `uv run python manage.py test detection.tests.RealisticGradingTests` — 0b9a20d

#### Manual

- [x] 1.3 New tests use geometry/ordering/derived-band expectations, not copied grades — 0b9a20d
- [x] 1.4 Noisy fixtures exist for forming/confirmed double top, stale, invalidated, downtrend-bounce, and no-pattern — 0b9a20d

### Phase 2: Worst-case time budget + scan-level guard + cookbook

#### Automated

- [x] 2.1 Detection suite passes after timing tests added: `uv run python manage.py test detection` — 0bf6f2a
- [x] 2.2 Watchlist suite passes with the scan guard: `uv run python manage.py test watchlist` — 0bf6f2a
- [x] 2.3 Full suite passes: `uv run python manage.py test` — 0bf6f2a

#### Manual

- [x] 2.4 Worst-case timing test is stable across repeated local runs — 0bf6f2a
- [x] 2.5 test-plan §6.1 no longer reads "TBD" and matches the added tests — 0bf6f2a
