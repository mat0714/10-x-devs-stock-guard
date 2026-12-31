# Scan Resilience and Rendering — Plan Brief

> Full plan: `context/changes/testing-scan-resilience-and-rendering/plan.md`
> Research: `context/changes/testing-scan-resilience-and-rendering/research.md`

## What & Why

Phase 1 of the test rollout hardens the watchlist scan path with integration
tests. The scan is already built and service-tested, but every existing
resilience/rendering test fakes the *internal* service, so a regression that
only appears when the real fetch boundary interacts with a slow or failing
provider would slip through. This slice re-fakes only at the provider HTTP
edge and asserts rendered HTML, proving risk #1 (one bad row never blocks the
page) and risk #6 (mixed row states render distinctly).

## Starting Point

`watchlist.views.index` calls `scan_watchlist(items)` inline on every `GET /`
(watchlist/views.py:27-33). Scan orchestration is bounded-parallel and never
raises (watchlist/services.py:30-103); the template renders five row states
from `row.score`, `row.stale` and `row.message`
(watchlist/templates/watchlist/list.html:31-39). Only `EndToEndFlowTests`
currently fakes at the HTTP edge, and only on the happy path.

## Desired End State

A new `TransactionTestCase` in `watchlist/tests.py` proves, through the Django
test client and rendered HTML: a slow row degrades while graded rows render in
one `200`; a failing provider row shows an unavailable message without
blocking others; and a mixed graded/no-formation/unavailable list renders all
three states distinctly. `test-plan.md` §6.2 documents the pattern.

## Key Decisions Made

| Decision | Choice | Why (1 sentence) | Source |
| -------- | ------ | ---------------- | ------ |
| Fake seam | `marketdata.services.twelvedata.fetch_daily` only | Faking the internal service is the named anti-pattern; the HTTP edge runs the real boundary | Research |
| Responsiveness proof | Graceful degradation, no wall-clock assert | Deterministic, never flakes; test-plan warns against loose timing assertions | Plan |
| Risk #6 fix | Test-only assertion on existing distinct text | Matches Phase 1's "prove distinct rendering, not restyle" scope; no production risk | Plan |
| Test class | `TransactionTestCase` | Worker threads write `DailyCandle` on their own connection, which needs a non-wrapping transaction | Research |
| No-formation fixture | Series shorter than `MIN_BARS=60` | Maps to the all-`none` score deterministically, independent of pivot math | Research |

## Scope

**In scope:** new HTTP-edge integration test class in `watchlist/tests.py`;
`test-plan.md` §6.2 cookbook fill-in.

**Out of scope:** production template/CSS changes; wall-clock assertions;
changes to existing mocked service-level tests; new scan/detection behavior;
test-plan Phases 2–4.

## Architecture / Approach

One `TransactionTestCase` fakes `marketdata.services.twelvedata.fetch_daily`
with a symbol-keyed `side_effect` (returns candles, raises `ProviderError`, or
sleeps past the budget), then drives `GET /` and asserts on HTML. The real
fetch boundary, detection, orchestration and template all run.

## Phases at a Glance

| Phase | What it delivers | Key risk |
| ----- | ---------------- | -------- |
| 1. HTTP-edge scan resilience and rendering tests | HTTP-edge integration tests + cookbook entry | Flaky/locked DB writes without `TransactionTestCase`; a slow fixture inflating suite time |

**Prerequisites:** none beyond the existing codebase; the provider seam and scan knobs already exist.
**Estimated effort:** ~1 session, single phase.

## Open Risks & Assumptions

- The short no-formation fixture reliably maps to `_NO_SIGNAL` (verified:
  detection/services.py:69-70).
- A timed-out worker thread lingers briefly; keeping the slow sleep small
  bounds suite time.

## Success Criteria (Summary)

- `uv run python manage.py test watchlist` and the full suite pass.
- The new tests fake only at the provider HTTP edge and assert rendered HTML.
- A mixed list proves one bad row never blocks the page and each row state
  renders distinctly.
