# Test Plan

> Phased test rollout for this project. Strategy is frozen at the top
> (§1–§5); cookbook patterns at the bottom (§6) fill in as phases ship.
> Read before writing any new test.
>
> Refresh: re-run `/10x-test-plan --refresh` when stale (see §8).
>
> Last updated: 2026-12-31

## 1. Strategy

Tests follow three non-negotiable principles for this project:

1. **Cost × signal.** The cheapest test that gives a real signal for the
   risk wins. Do not promote to e2e because e2e "feels safer." Do not put a
   vision model on top of a deterministic visual diff that already catches
   the regression.
2. **User concerns are first-class evidence.** Risks anchored in "the
   team is worried about X, and the failure would surface somewhere in
   <area>" carry the same weight as PRD lines or hot-spot data.
3. **Risks are scenarios, not code locations.** This plan documents *what
   could fail* and *why we believe it's likely* — drawn from documents,
   interview, and codebase *signal* (churn, structure, test base). It does
   NOT claim to know which line owns the failure. That knowledge is
   produced by `/10x-research` during each rollout phase. If the plan and
   research disagree about where the failure lives, research is the
   ground truth.

Hot-spot scope used for likelihood weighting: `accounts`, `marketdata`,
`detection`, `watchlist`, `stock_guard`. The 30-day scan had only 3 commits
(below the 5-commit threshold), so it was skipped; a 60-day view
(`watchlist/` 26 file-touches, `detection/` 18) is used as weak supporting
evidence only.

Test-base profile: **sparse but broad.** Django's built-in runner, one
`tests.py` per app (4 files, about 87 tests), run by CI. No typing, lint or
coverage tooling is configured yet.

## 2. Risk Map

The top failure scenarios this project must protect against, ordered by
risk = impact × likelihood. Risks are failure scenarios in user / business
terms, not test names. The Source column cites the *evidence that surfaced
this risk* — never a specific file as "where the failure lives" (that is
research's job, see §1 principle #3).

| # | Risk (failure scenario) | Impact | Likelihood | Source (evidence — not anchor) |
|---|-------------------------|--------|------------|--------------------------------|
| 1 | One slow, failing or rate-limited ticker hangs or blanks the whole watchlist page after login | High | High | interview Q1; PRD Guardrails + NFR responsiveness/partial failure; archive `scan-on-login-flagged-list` and `formation-detection-service` review follow-ups (sequential fetch vs 8 credits/min); hot-spot dir `watchlist/` (26 file-touches/60d) |
| 2 | Detection flags a stale, invalidated or downtrend-bounce formation, or misses a real forming one, on real noisy market data | High | High | interview Q2, Q4; PRD FR-009 + Business Logic; archive `formation-detection-service` plan; recent detection-fix commit; hot-spot dir `detection/` (18 file-touches/60d) |
| 3 | A choppy real-world series makes detection so slow that it ties up web workers for every user | High | Medium | archive `formation-detection-service` follow-ups F1 (measured about 2.9 s/symbol, unresolved); interview Q4 |
| 4 | A logged-in user can see or alter another user's watchlist or signals | High | Medium | PRD Guardrails + Access Control; interview Q3; hot-spot dir `watchlist/`; abuse lens (ownership, not just authentication) |
| 5 | Prod looks healthy (health endpoint 200) while the DB or provider key is broken, so users hit errors nobody sees | High | Medium | `lessons.md` (two entries burned here); tech-stack: Railway deploy with a DB-free healthcheck |
| 6 | After a view or template change, mixed row states (flagged, unflagged, unavailable) render wrongly: "unavailable" looks like "no signal", or strength grades are lost | Medium | High | interview Q3; PRD FR-010 + US-01 acceptance criteria; hot-spot dir `watchlist/` (26 file-touches/60d) |
| 7 | Free-text ticker input or mass adds burn the shared free-tier API quota or send junk to the provider, degrading the scan for everyone | Medium | Medium | PRD FR-003 Socrates note; roadmap S-01 risk; archive `price-data-fetch-boundary` research (8 credits/min); abuse lens (untrusted input, resource abuse) |

### Risk Response Guidance

| Risk | What would prove protection | Must challenge | Context `/10x-research` must ground | Likely cheapest layer | Anti-pattern to avoid |
|------|-----------------------------|----------------|--------------------------------------|-----------------------|-----------------------|
| #1 | With one ticker failing or slow, the page still returns within the responsiveness budget, every other row is scanned, and the bad row is marked unavailable | "Per-row error handling exists, so the page is safe" — timeouts, ordering and rate-limit behaviour are unverified | Where the scan is orchestrated, provider timeout values, cache and rate-limit handling, what happens on a cold cache | integration, faking only at the HTTP edge | Mocking internal services so the failure never crosses the real boundary |
| #2 | Realistic labelled series (clean pattern, stale, invalidated, bounce, no pattern) land in the expected grade band | "Tests pass on synthetic series, so detection is right" — expected grades must come from the product definition, not current output | The grading rule from the PRD, the open threshold decision, where realistic fixtures can come from | unit / integration on the detection service | Oracle problem: expected values copied from the implementation's own output |
| #3 | The worst plausible series scores within an agreed time budget, so one choppy symbol cannot stall a worker | "Typical series are fast" | Series length cap, candidate-enumeration bounds, how many symbols are scored per request | integration with a performance budget | A timing assertion so loose it can never fail |
| #4 | User B gets 404/403 and sees no data belonging to A on every list, add and delete path | "A login requirement means data is isolated" | Ownership scoping on every read and write path, URL identifiers, scan-result access | integration with two users | Testing only the single-user happy path |
| #5 | A smoke check against a DB-touching route fails when the DB is unreachable even though the health endpoint is up | "Green health check means healthy" | What the health endpoint checks, which routes touch the DB, deploy-time hooks | pre-prod smoke / pipeline gate | Asserting only on the health endpoint |
| #6 | A rendered page with mixed row states shows a distinct flag, grade or unavailable message per row | "A 200 response means the page is right" | The row states the view hands the template, the template branches per state | integration through the Django test client with HTML assertions | A full-page snapshot that asserts nothing meaningful |
| #7 | Malformed or oversized ticker input is rejected before any provider call, and repeated adds do not burn extra credits | "The provider validates tickers for us" | Add-form validation rules, any cap on adds, cache semantics, quota accounting | integration with the provider faked at the HTTP edge | Over-mocking so validation never runs |

## 3. Phased Rollout

Each row is a discrete rollout phase that will open its own change folder
via `/10x-new`. Status moves left-to-right through the values below; the
orchestrator updates Status as artifacts appear on disk.

| # | Phase name | Goal (one line) | Risks covered | Test types | Status | Change folder |
|---|------------|-----------------|----------------|------------|--------|---------------|
| 1 | Scan resilience and rendering | Prove one bad row never blocks the page and mixed row states render distinctly | #1, #6 | integration (HTTP-edge fake) | complete | `context/changes/testing-scan-resilience-and-rendering/` |
| 2 | Detection on realistic data | Prove independently labelled realistic series grade correctly and stay within a time budget | #2, #3 | unit + integration | complete | `context/changes/testing-detection-on-realistic-data/` |
| 3 | Isolation and input abuse | Prove per-user isolation on every watchlist path and that junk input and mass adds cannot burn shared quota | #4, #7 | integration (two users) | complete | `context/changes/testing-isolation-and-input-abuse/` |
| 4 | Quality-gates wiring | Add typecheck and lint, and a DB-touching pre-prod smoke, so the floor holds in CI | #5, cross-cutting | gates | not started | — |

## 4. Stack

The classic test base for this project. AI-native tools (if any) carry a
`checked:` date so future readers can see which lines need re-verification.

| Layer | Tool | Version | Notes |
|-------|------|---------|-------|
| unit + integration | Django `TestCase` via `manage.py test` | Django 6.1.1 | Already used in all four apps; CI runs it |
| API mocking | none yet (stdlib `unittest.mock` / httpx transport) — see Phase 1 | httpx 0.28.1 | Fake only at the provider HTTP edge |
| e2e | Django test client (existing end-to-end flow test) | Django 6.1.1 | No browser e2e warranted: server-rendered pages |
| typecheck | mypy — none yet, see Phase 4 | n/a | `AGENTS.md` and tech-stack promise mypy in CI; `dev = []` today |
| lint / format | ruff — none yet, see Phase 4 | n/a | Config belongs in `pyproject.toml` |
| accessibility | none | n/a | Not a PRD concern for MVP |
| (optional) AI-native | none — checked: 2026-12-31 | n/a | When NOT to use: deterministic server-rendered HTML is already cheap to assert; add only if a screen proves DOM-unreachable |

Test base: sparse but broad (4 files, about 87 tests, one per app).

**Stack grounding tools (current session):**
- Docs: none (no Context7 or framework-docs MCP exposed) — local manifest and lockfile used; checked: 2026-12-31
- Search: `websearch` / `webfetch` tools available — not used, no tool recommendation here depends on external status; checked: 2026-12-31
- Runtime/browser: none (no Playwright or browser MCP) — not used; checked: 2026-12-31
- Provider/platform: Jira MCP only — not relevant to quality gates; GitHub Actions CI inspected from the repo; checked: 2026-12-31

## 5. Quality Gates

| Gate | Where | Required? | Catches |
|------|-------|-----------|---------|
| Django system check + migration drift | local + CI | required (wired) | config and schema drift |
| unit + integration (`manage.py test`) | local + CI | required (wired); grows with §3 Phases 1–3 | logic regressions |
| deploy checklist (`check --deploy`) | CI | required (wired) | insecure production settings |
| typecheck (mypy) | local + CI | required after §3 Phase 4 | type drift in an untyped framework |
| lint (ruff) | local + CI | required after §3 Phase 4 | syntactic and style drift |
| pre-prod smoke on a DB-touching route | between merge + prod | required after §3 Phase 4 | silent outage behind a DB-free health endpoint |
| post-edit hook | local (agent loop) | optional | edit-time regressions |

## 6. Cookbook Patterns

How to add new tests in this project. Each sub-section is filled in once
the relevant rollout phase ships; before that, the sub-section reads
"TBD — see §3 Phase <N>."

### 6.1 Adding a unit test

- Location: `detection/tests.py`.
- Naming convention: `<Concern>Tests` on a class that states the layer, e.g.
  `PivotTests`, `ScoreFormationTests`, `RealisticGradingTests`,
  `WorstCaseTimingTests`.
- Reference tests: `RealisticGradingTests`
  (`test_plantedFixturesYieldGeometrySpecifiedPatternAndStage`,
  `test_textbookDoubleTopOutranksMarginalVariantOfSameFamily`,
  `test_saturatedGeometryReachesTopBandWhileMarginalDoesNot`,
  `test_noisyNegativeFixturesReturnNoFormation`) plus `WorstCaseTimingTests`
  (`test_worstCaseSeriesScoresWithinBudgetForEverySeed`) and the scan-level
  guard `HTTPEdgeScanTests.test_costlyScoreDoesNotBlankPageWhileNormalRowStillRenders`
  in `watchlist/tests.py`.
- Rules the reference tests encode:
  - **Derive expectations, never copy output.** Assert the *geometry-specified*
    `pattern`/`stage`, the relative *ordering* of two fixtures' `score`, or a
    *derived* band (a fixture engineered so every documented sub-score component
    saturates must land in the top band) — never a `grade` literal or
    set-membership value read back from a run of `score_formation`. This is the
    §2 oracle anti-pattern (`test-plan.md:63`): expected values copied from the
    implementation's own output.
  - Call the DB-free seam directly: `score_formation(_price_series(candles))`
    (`AGENTS.md` Hard rules). A `PriceSeries` is built from an in-memory candle
    tuple, so the detection layer needs no database.
  - **Seed the noise; do not hand-roll a second noise mechanism.** Realistic
    series come from the one builder `_noisy_candles(...)` (a seeded Gaussian
    walk from `random.Random(seed)` plus planted "legs"); per-case fixtures add
    named `*_LEGS` tuples and go through `_realistic_candles` /
    `_worst_case_candles`. Reuse it rather than adding another random generator;
    fixtures are fully deterministic (fixed seeds) and under 500 bars.
  - Performance assertions carry a *real, can-fail bound tied to a deployment
    knob*. `WorstCaseTimingTests` scores a full-length high-sigma noise series
    (many pivots, no planted pattern) across a fixed seed sweep and requires
    every seed under `1.5 s` — half the `3 s` per-row HTTP knob
    (`stock_guard/settings.py:202`), so the guard cannot pass on one lucky seed.
- Run command: `uv run python manage.py test detection`.

### 6.2 Adding an integration test

- Location: `watchlist/tests.py`.
- Naming convention: `<Concern>Tests` on a class that states the layer, e.g.
  `HTTPEdgeScanTests` for tests that drive the HTTP edge; existing examples are
  `EndToEndFlowTests`, `WatchlistListTests`.
- Reference test: `HTTPEdgeScanTests.test_mixedRowStatesRenderDistinctly`
  (plus `test_slowRowDegradesWhileGradedRowStillRenders` and
  `test_failingProviderRowDegradesWithoutBlockingGradedRows`).
- Rules the reference test encodes:
  - Fake only at the provider HTTP edge —
    `patch("marketdata.services.twelvedata.fetch_daily", side_effect=...)` —
    never `watchlist.services.fetch_daily_candles` / `.score_formation`. A
    `side_effect` keyed on `symbol` lets each row independently return candles,
    raise `ProviderError(reason, message)`, or sleep past the scan budget.
  - Use `TransactionTestCase` (not `TestCase`) whenever a scan runs: a worker
    thread writes `DailyCandle` on its own SQLite connection, which cannot write
    while a `TestCase`'s wrapping transaction is held.
  - Set `TWELVE_DATA_API_KEY` via `override_settings`, or the fetch boundary
    short-circuits to `not_configured` before reaching the fake. The slow-row
    test also overrides `WATCHLIST_SCAN_BUDGET_SECONDS` (kept small) with a
    modest sleep so the worker does not slow the suite.
  - Assert per `symbol`, not row position: rows keep input (queryset) order.
    Deterministic fixtures: the graded row reuses
    `_planted_double_top(FORMING_DOUBLE_TOP_LEGS)`; the no-formation row uses a
    series shorter than `MIN_BARS = 60` (all-`none` score).
  - Assert on rendered HTML text (`assertContains`) for the graded badge,
    `"No formation"`, and the unavailable message.
- Run command: `uv run python manage.py test watchlist`.

### 6.3 Adding an e2e test

- Existing reference: the end-to-end flow test archived under `context/archive/2026-11-13-end-to-end-flow-test/`. Run: `uv run python manage.py test`. Further guidance TBD — see §3 Phase 1.

### 6.4 Adding a test for a new view / endpoint

- Location: `watchlist/tests.py`.
- Naming convention: `<Concern>Tests` on a class that states the concern, e.g.
  `IsolationTests`; place it alongside the existing HTTP-edge classes
  (`EndToEndFlowTests`, `HTTPEdgeScanTests`).
- Reference test: `IsolationTests` — `test_listShowsOnlyActingUsersRowWhenBothUsersHoldSameSymbol`,
  `test_addSucceedsWhenAnotherUserAlreadyHoldsTheSymbol`,
  `test_removeIsScopedToActingUsersPkWhenBothUsersHoldSameSymbol`.
- Rules the reference test encodes:
  - Make **both** users hold the **same** symbol so the test distinguishes
    user-scoping from per-user uniqueness; a leak surfaces as the other user's
    row or PK, never as a symbol-text difference.
  - Key assertions on the **PK in the rendered delete URL**
    (`/watchlist/<pk>/delete/`), not the symbol text: the acting user's PK is
    present and the other user's is absent
    (`watchlist/templates/watchlist/list.html:40`). Also assert
    `response.context["items"]` equals the acting user's queryset.
  - Use `TransactionTestCase` (not `TestCase`) whenever a scan runs on `GET /`:
    a worker thread writes `DailyCandle` on its own SQLite connection, which
    cannot write while a `TestCase`'s wrapping transaction is held.
  - Fake only at the provider HTTP edge —
    `patch("marketdata.services.twelvedata.fetch_daily", side_effect=...)` —
    never `watchlist.services.fetch_daily_candles` / `.score_formation`. A
    `side_effect` keyed on `symbol` lets each symbol return its own candles.
  - Set `TWELVE_DATA_API_KEY` via `override_settings`, or the fetch boundary
    short-circuits to `not_configured` before reaching the fake.
- Run command: `uv run python manage.py test watchlist.tests.IsolationTests`.

### 6.5 Adding a test for input validation and quota abuse

- Location: `watchlist/tests.py`.
- Naming convention: `<Concern>Tests` on a class that states the concern, e.g.
  `InputAbuseTests`; place it alongside the existing HTTP-edge classes
  (`EndToEndFlowTests`, `HTTPEdgeScanTests`, `IsolationTests`).
- Reference test: `InputAbuseTests` —
  `test_malformedSymbolInputStoresNothingAndNeverCallsProvider`,
  `test_validAddSpendsNoProviderCredit`,
  `test_secondUsersScanOfFreshSymbolMakesNoSecondProviderCall`.
- Rules the reference test encodes:
  - Fake only at the provider HTTP edge —
    `patch("marketdata.services.twelvedata.fetch_daily", side_effect=...)` —
    never `watchlist.services.fetch_daily_candles` / `.score_formation`, and
    assert provider call counts (`fetch.assert_not_called()` / `fetch.call_count`).
  - Prove malformed or over-length input (`"1BAD!"`, `"AAPL; DROP"`, a
    17-character symbol, a leading-digit symbol) makes **zero** provider calls
    and stores nothing: a `200` with a `symbol` form error, no `WatchlistItem`
    and no `DailyCandle` — the junk never becomes a symbol the scan would later
    pay for (`watchlist/forms.py:8,22-33`).
  - Prove the add POST itself spends no credit: a format-valid symbol posted
    from an empty list redirects (do **not** follow it —
    `fetch_redirect_response=False`) and the provider fake is never called;
    credit is spent only on a `GET /` render (`watchlist/views.py:24,28`).
  - Prove the global cache serves a second user without a second provider call
    by patching `django.utils.timezone.now` to a fixed instant at/after a weekday
    16:00 ET close (`marketdata/tests.py:317`): the first user's render calls the
    provider **once** and stores a fresh `fetched_at` (>= `_last_completed_close`),
    so the second user's render is the same `(symbol, date)` cache hit and
    `call_count` stays `1` (`marketdata/services.py:64-75`).
  - Use `TransactionTestCase` (not `TestCase`) whenever a scan runs — a worker
    thread writes `DailyCandle` on its own SQLite connection — and set
    `TWELVE_DATA_API_KEY` via `override_settings` or the boundary short-circuits
    to `not_configured` before reaching the fake.
  - **Deliberately absent: a per-user watchlist cap.** None exists, and adding
    one is a product-policy change, not a test concern; these tests do not lock
    in unlimited adds.
- Run command: `uv run python manage.py test watchlist.tests.InputAbuseTests`.

### 6.6 Per-rollout-phase notes

(Optional. After each phase lands, `/10x-implement` appends a 2–3 line note
here capturing anything surprising the phase taught.)

## 7. What We Deliberately Don't Test

- **Django built-in auth internals** (password hashing, session machinery, admin) — the framework is the test. Re-evaluate if custom auth or a token scheme replaces Django's. (Source: Phase 2 interview Q5.)
- **Live provider calls in CI** — fake at the HTTP edge only; real-API checks belong to manual smoke. (Source: archive `price-data-fetch-boundary` constraints, 8 credits/min.)
- **Signal profitability / backtesting** — PRD non-goal. (Source: PRD §Non-Goals.)

## 8. Freshness Ledger

- Strategy (§1–§5) last reviewed: 2026-12-31
- Stack versions last verified: 2026-12-31
- AI-native tool references last verified: 2026-12-31

Refresh (`/10x-test-plan --refresh`) when:

- a new top-3 risk surfaces from the roadmap or archive,
- a recommended tool's `checked:` date is older than three months,
- the project's tech stack changes (new framework, new test runner),
- §7 negative-space no longer matches what the team believes.
