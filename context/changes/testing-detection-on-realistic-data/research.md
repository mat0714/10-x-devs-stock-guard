---
date: 2026-12-31T11:18:09Z
researcher: Kilo (10x-research)
git_commit: 9f94e48
branch: main
repository: 10-x-devs-stock-guard
topic: "Detection on realistic data"
tags: [research, codebase, detection, patterns, pivots, test-plan, grading]
status: complete
last_updated: 2026-12-31
last_updated_by: Kilo (10x-research)
---

# Research: Detection on realistic data

**Date**: 2026-12-31T11:18:09Z
**Researcher**: Kilo (10x-research)
**Git Commit**: 9f94e48
**Branch**: main
**Repository**: 10-x-devs-stock-guard

## Research Question

Ground the test-plan rollout Phase 2, "Detection on realistic data"
(`context/foundation/test-plan.md:79`, covering risks #2 and #3,
`test-plan.md:51-52`): how does the detection service grade a series, what
evidence defines the expected grades, where realistic fixtures could come from,
what bounds the runtime, and what the current tests already prove — so a test
proving "independently labelled realistic series grade correctly and stay within
a time budget" can be written without copying the implementation's own output
(the test-plan's named oracle anti-pattern, `test-plan.md:63`).

## Summary

- **The engine and its math are real; the "expected grades" are not
  independently sourced.** `score_formation` (`detection/services.py:61`)
  returns a grade via two constants — `GRADE_MEDIUM = 0.45` and
  `GRADE_HIGH = 0.70` (`detection/services.py:26-27`) — that appear **only** in
  the implementation and the archived implementation plan
  (`context/archive/2026-11-08-formation-detection-service/plan.md:181`), never
  in the PRD, roadmap or any foundation doc. The PRD explicitly refuses to pin
  the number (`context/foundation/prd.md:110,141`). Every existing grade
  assertion encodes the current code's own band (e.g. the literal `0.45` at
  `detection/tests.py:256` mirrors `GRADE_MEDIUM`), which is exactly risk #2's
  oracle anti-pattern (`test-plan.md:63`).
- **No independent oracle exists in the repo.** No labelled dataset, golden
  file, captured real market series, or documented expected-grade table is
  present anywhere (searched `fixtures/`, `data/`, `golden/`, `samples/`,
  `cassettes/`, and every data file extension — none found). The S-02 review
  records the same blind spot: "No labelled data to quantify missed signals"
  (`context/archive/2026-11-08-formation-detection-service/reviews/impl-review.md:40`).
  So Phase 2's "independently labelled" series must be created, not discovered.
- **All test series are synthetic.** Series come from two builders in
  `detection/tests.py`: `_series` (hand-built constant-step "legs",
  `:129`) and `_noisy_candles` (seeded Gaussian walk, `seed=19`, `sigma=4.0`,
  `:213`). Only **one** test scores a noisy series — a clean forming
  head-and-shoulders planted on a noise prefix
  (`detection/tests.py:383-408`). Every stale / invalidated / downtrend-bounce /
  no-pattern case is exercised **only on clean linear legs** (`:310-379`).
- **Runtime is bounded by the starting-pivot window, not the nested loops.**
  `MAX_PIVOT_LOOKBACK = 20` (`detection/patterns.py:24`) caps only the eligible
  *opening* pivot; the inner loops still run to `len(pivots)`
  (`patterns.py:83-93` double top; `:177-207` four nested loops for H&S). The
  only timing guard is a single-seed assertion `elapsed < 1.0` s on
  `_noisy_candles()` (`detection/tests.py:389-392`).
- **A pathological score can keep burning CPU after its row degrades.** On
  timeout `scan_watchlist` records `"still scanning"` and moves on, but
  `pool.shutdown(wait=False, cancel_futures=True)` (`watchlist/services.py:75`)
  cannot stop an already-running task, and `score_formation` is called with no
  timeout (`watchlist/services.py:85`). This is the concrete mechanism behind
  risk #3's "one choppy symbol ties up web workers".

## Detailed Findings

### The grading rule (risk #2 — where "correct" is defined)

- `score_formation(price_series) -> FormationScore` (`detection/services.py:61`);
  `FormationScore` carries `pattern` ∈ {`double_top`, `head_shoulders`, `none`},
  `stage` ∈ {`forming`, `confirmed`, `none`}, `grade` ∈ {`low`, `medium`,
  `high`, `none`}, a `score` float and `evidence` (`detection/services.py:43-49`,
  and the archived contract at
  `context/archive/2026-11-08-formation-detection-service/plan.md:176-195`).
- The final score is `min(1.0, sub_score + CONFIRMED_BOOST)` where
  `CONFIRMED_BOOST = 0.15` only for `stage == "confirmed"`
  (`detection/services.py:25,119-121`). `sub_score` is a weighted sum of five
  bounded components — symmetry 0.30, prior-trend 0.20, retrace 0.20,
  separation 0.15, slope 0.15 (`detection/patterns.py:8-16,318-359`).
- Grade mapping is `high` if `score >= GRADE_HIGH` (0.70), else `medium` if
  `score >= GRADE_MEDIUM` (0.45), else `low` (`detection/services.py:26-27,124-129`).
- The PRD defines only the *principle*: a graded indication (low/medium/high)
  rather than binary (`prd.md:58,90`), and "one threshold separates 'forming'
  from 'high-probability forming'" — with "the exact numerical cut-off … a
  downstream decision … not a value fixed by the product rule"
  (`prd.md:110`, restated `:139-141`). Roadmap S-02 records the cut-off as an
  unknown with `Block: no` (`context/foundation/roadmap.md:124-127`).
- Consequence: an expected grade band for a realistic series cannot today be
  derived numerically from a product document. The only product-level,
  code-independent statements available are qualitative: a textbook-symmetric
  double top with a clean prior advance, deep retrace and a neckline break
  should rank *higher* than a marginal half-formed one (derivable from the
  documented sub-score structure, `patterns.py:8-40`); and the pattern/stage
  labels (`double_top`/`head_shoulders`/`forming`/`confirmed`) *are*
  independently specified by the formation geometry
  (`context/archive/2026-11-08-formation-detection-service/research.md:113-123`).

### The open threshold decision (product choice, not yet made)

- The numeric cut-offs live in one place — `GRADE_MEDIUM`/`GRADE_HIGH`
  (`detection/services.py:26-27`) — and are described as "tunable in one place"
  in the S-02 plan (`context/archive/2026-11-08-formation-detection-service/plan.md:181`).
- No foundation artifact pins them: `0.45`/`0.70` do not appear in
  `prd.md`, `shape-notes.md`, `roadmap.md`, `tech-stack.md`, or `test-plan.md`.
- This is a genuine open product decision that Phase 2's plan must resolve or
  explicitly work around (see Open Questions).

### Where realistic fixtures can come from (risk #2)

- Current builders are all in-code: `_candles` (explicit tuples,
  `detection/tests.py:27`), `_series` (constant-step legs, `:129`),
  `_noisy_candles` (seeded Gaussian walk + planted legs, `:213-246`),
  `_price_series` wrapper (`:159`); `watchlist/tests.py` duplicates the leg
  builder as `_planted_double_top` (`:403`) and adds a flat `_short_series`
  (`:495`). `marketdata/tests.py` builds only flat candles for cache tests
  (`:283`).
- The only noise source in the suite is `_noisy_candles`, used once
  (`detection/tests.py:384`): seed `19` (`:199`), `prefix_bars=409` (`:197`),
  `sigma=4.0` (`:198`), planted head-and-shoulders legs (`:200-210`), 500 bars
  total.
- Offline calibration on stored history was proposed in the S-02 research
  ("replay the detector on stored history bar-by-bar … measure, per grade, how
  often a flagged forming pattern later breaks the neckline",
  `context/archive/2026-11-08-formation-detection-service/research.md:124`) but
  no such harness or dataset was ever built.

### Runtime bounds (risk #3)

- **Series length cap:** `MARKET_DATA_LOOKBACK_BARS` default 500
  (`stock_guard/settings.py:195`); the fetch boundary stores and prunes to this
  (`marketdata/services.py:60,103,150-157`). Below `MIN_BARS = 60` the engine
  returns the all-`none` result immediately (`detection/services.py:24,69-70`).
- **Candidate-enumeration bound:** `MAX_PIVOT_LOOKBACK = 20`
  (`detection/patterns.py:24`) restricts only the starting pivot
  (`patterns.py:81,175`); the inner loops run to `len(pivots)`
  (`patterns.py:83-93`, `:177-207`). `MIN_PIVOT_SEPARATION = 5`
  (`detection/services.py:23`) filters candidates but does not bound loop counts.
  Validity filters that shorten work: `TOP_PROXIMITY = 0.05`,
  `MAX_FORMING_AGE = 10`, `MAX_CONFIRMED_AGE = 30` (`patterns.py:38-40`).
- **Historical cost:** the S-02 review measured 55 ms–5.4 s per symbol on
  realistic 500-bar random walks (87–250 pivots), worst 5.4 s
  (`context/archive/2026-11-08-formation-detection-service/reviews/impl-review.md:24-41`);
  the follow-up notes ~951k valid H&S candidate combinations at ~2.9 s/symbol
  (`.../follow-ups/review-fixes.md:9`). S-03 bounded this (per the Phase-1
  research, `context/archive/2026-12-31-testing-scan-resilience-and-rendering/research.md:229-232`).
- **Existing timing guard:** exactly one — `elapsed < 1.0` s around
  `score_formation(_price_series(candles))` on the single fixed-seed
  `_noisy_candles()` series, which also asserts `len(pivots) > 100`
  (`detection/tests.py:384-392`). No multi-seed sweep, no adversarial series.
- **Per-request orchestration:** one task per item, `WATCHLIST_SCAN_MAX_WORKERS`
  default 8 capped at `MAX_SCAN_WORKERS = 32` (`stock_guard/settings.py:201`,
  `watchlist/services.py:19,52-54`), per-row HTTP timeout 3 s
  (`settings.py:202`), total budget 5 s (`settings.py:203`). The per-row timeout
  reaches only the HTTP fetch (`watchlist/services.py:81`); `score_formation`
  is uncapped (`:85`).

### Existing test coverage and its gaps

- **Covered (synthetic, clean legs unless noted, `detection/tests.py`):** pivot
  primitives (`:42-126`); forming double top (`:250-257`); confirmed double top
  (`:259-265`); forming head-and-shoulders (`:267-273`); steady uptrend no-signal
  (`:275-282`); second peak outside tolerance (`:284-291`); below `MIN_BARS`
  (`:293-302`); empty candles (`:304-308`); stale-but-forming
  (`:310-317`); stale-confirmed-break (`:349-355`); rally above the top
  (`:357-363`); rally above the head (`:365-371`); downtrend-bounce rejection
  (`:373-379`); noisy planted H&S + `< 1.0 s` (`:382-408`); `score_symbol`
  output (`:411-453`).
- **Gap A (oracle):** all grade assertions are exact-band or set-membership
  values matching current output — `assertIn(grade, ("medium","high"))`
  (`:255,272`), `grade == "high"` (`:264`), the literal `0.45` (`:256`) — so
  they cannot fail on a wrong grade that still lands in the same band, and none
  is sourced from outside the implementation.
- **Gap B (realistic cases):** no noisy-series test exists for stale,
  invalidated, downtrend-bounce, no-pattern, or the double-top pattern; those
  are proven only on clean legs (`:275-379`).
- **Gap C (perf budget):** the sole timing assertion runs one fixed seed; risk
  #3 asks for "the worst plausible series … within an agreed time budget"
  (`test-plan.md:64`), and no budget is expressed against the 3 s per-row / 5 s
  scan settings.
- **Gap D (scan CPU):** no test asserts that a slow score cannot stall a scan
  worker; and the mechanism (uncancellable running task,
  `watchlist/services.py:75`) means a lax wall-clock assertion in the scan path
  could hide real CPU cost.

## Code References

- `detection/services.py:19-27` — tunable constants incl. `GRADE_MEDIUM=0.45`, `GRADE_HIGH=0.70`.
- `detection/services.py:43-49` — `FormationScore` result shape.
- `detection/services.py:61-129` — `score_formation`, `_final_score`, `_grade`.
- `detection/patterns.py:8-40` — sub-score weights, `MAX_PIVOT_LOOKBACK=20`, validity filters.
- `detection/patterns.py:81-150` — double-top enumeration (start bound + inner loops).
- `detection/patterns.py:175-298` — head-and-shoulders enumeration (four nested loops).
- `detection/pivots.py:31-134` — `atr_from_arrays`, `find_pivots_from_arrays` (causal ZigZag).
- `detection/tests.py:27,129,159,213` — series builders; `:250-408` — scoring cases; `:389-392` — timing assertion.
- `watchlist/services.py:30-103` — `scan_watchlist` bounded-parallel scan; `:75` shutdown; `:81-85` fetch-then-score.
- `stock_guard/settings.py:194-203` — lookback and scan knobs.
- `marketdata/services.py:40-121` — `fetch_daily_candles`, `PriceSeries`/`PriceUnavailable`, `_failure`.
- `context/foundation/prd.md:58,90,110,141` — graded-signal principle and deferred numeric threshold.
- `context/foundation/test-plan.md:51-52,60-64,79,126` — Phase 2 risks #2/#3 and oracle anti-pattern.

## Architecture Insights

- Detection is a pure, DB-free service (`score_formation(price_series)`) —
  the mandated seam (`AGENTS.md` Hard rules) — so Phase 2's unit layer can call
  it directly with in-memory `PriceSeries`. The one integration seam already
  used by Phase 1 is the provider HTTP edge
  (`marketdata.services.twelvedata.fetch_daily`), documented in
  `test-plan.md:138-156`.
- Thresholds are code constants deliberately kept "tunable in one place"
  (`detection/services.py:19-27`), so a Phase 2 test can either assert against
  the named constants (implementation-coupled) or against an independently
  justified expectation (the intended signal).
- The score→grade mapping is a small pure function (`_grade`,
  `detection/services.py:124-129`); its two boundary values (exactly 0.45 and
  0.70) are the natural deterministic test points if a numeric oracle is
  adopted, but they test the mapping, not the detection quality.

## Historical Context (from prior changes)

- `context/archive/2026-11-08-formation-detection-service/plan.md:176-195` —
  pinned the grade contract and constants; `:181` is the only place the numeric
  values appear as an expectation.
- `context/archive/2026-11-08-formation-detection-service/research.md:113-157` —
  algorithm sketch and the deferred offline-calibration step (never built);
  follow-up open questions on ATR multiple, min separation, and peak tolerance.
- `context/archive/2026-11-08-formation-detection-service/reviews/impl-review.md:24-41` —
  measured H&S cost up to 5.4 s/symbol; `:83-85` notes confirmation is derived
  from a pivot low, not a literal bar close.
- `context/archive/2026-11-08-formation-detection-service/follow-ups/review-fixes.md:5-20` —
  F1 enumeration bound and F2 scan-latency deferral.
- `context/archive/2026-12-31-testing-scan-resilience-and-rendering/research.md:213-240` —
  Phase 1 established the HTTP-edge fake pattern and recorded that the S-03
  fixes bounded the enumeration (`:229-232`).
- `context/foundation/test-plan.md:60-64,126` — risk #2/#3 response guidance and
  the §6.1 cookbook promise of "independently derived expectations".
- `context/foundation/lessons.md:5-31` — all three entries concern deploy/infra
  and none applies to detection grading; no known-pattern prior narrows this phase.

## Related Research

- `context/archive/2026-11-08-formation-detection-service/research.md` — the
  detection algorithm, library table and calibration proposal.
- `context/archive/2026-12-31-testing-scan-resilience-and-rendering/research.md` —
  Phase 1's scan-path/HTTP-edge findings and test seams.
- `context/archive/2026-10-18-price-data-fetch-boundary/research.md` — provider
  rate-limit (8 credits/min) context for the scan path.

## Open Questions

1. **How should "expected grades" be made independent?** No labelled dataset
   and no product-pinned thresholds exist. Options: (a) hand-derive expectations
   from the documented sub-score geometry and assert *ordering* (a textbook
   pattern outranks a marginal one) rather than exact grades; (b) build a small
   labelled fixture set (chart-verified patterns) and assert pattern/stage plus
   a justified grade band; (c) pin the numeric cut-offs as a product decision
   first, then test the mapping at its boundaries. This is a product/plan choice,
   not resolvable from the codebase.
2. **What realistic fixtures should Phase 2 commit?** The suite has one seeded
   noisy generator (`_noisy_candles`, seed 19). Should Phase 2 add seeded noise
   for double top / stale / invalidated / downtrend-bounce / no-pattern, a
   small committed real-series fixture set, or both? No captured data exists to
   reuse.
3. **What is the "agreed time budget" for risk #3?** The only existing bound is
   a single-seed `< 1.0` s (`detection/tests.py:389-392`); the scan path's
   knobs are 3 s per row / 5 s budget (`settings.py:202-203`). A budget must be
   chosen (and, to avoid the "can never fail" anti-pattern, exercised on a
   deliberately costly series).
4. **Should Phase 2 cover the scan-path CPU risk?** Given an uncancellable
   running score can outlive its row (`watchlist/services.py:75`), is a
   detection-service timing test sufficient, or does the phase also need a
   scan-level guard?
