# Detection on Realistic Data — Plan Brief

> Full plan: `context/changes/testing-detection-on-realistic-data/plan.md`
> Research: `context/changes/testing-detection-on-realistic-data/research.md`

## What & Why

This is test-plan rollout Phase 2 (`context/foundation/test-plan.md:79`). It proves that the formation detector grades *realistic* (noisy) price series correctly and stays within a time budget — closing the two gaps the test plan calls out as risks #2 and #3. The hard part is the oracle: today's grade assertions simply mirror the implementation's own output (`detection/tests.py:255-256`), which is exactly the anti-pattern the test plan forbids.

## Starting Point

The detection engine (`detection/services.py`, `detection/patterns.py`) is complete and correct; the grading constants `GRADE_MEDIUM=0.45`/`GRADE_HIGH=0.70` live only in the code, and the PRD deliberately refuses to pin their values. Every existing test series is synthetic, only one test scores a noisy series, and every stale/invalidated/bounce/no-pattern case runs on perfectly clean legs. The only timing guard is a single-seed `< 1.0 s` assertion.

## Desired End State

The suite proves, on seeded noisy series, that pattern/stage labels are right, that a textbook-clean pattern outranks a marginal one, that a saturated geometry reaches the top band, that stale/invalidated/bounce/no-pattern cases return no formation, and that a deliberately worst-case series scores within `< 1.5 s` across several seeds — with one scan-level test showing a costly score cannot blank the page. `test-plan.md` §6.1 becomes the canonical "how to add a detection test" recipe.

## Key Decisions Made

| Decision | Choice | Why (1 sentence) | Source |
| --- | --- | --- | --- |
| Independent oracle | Geometry labels + strength ordering + derived bands | The only expected values derivable without copying the implementation's own output. | Plan |
| Fixture source | Parametrized seeded-noise builders | Consistent with the existing `_noisy_candles` style, deterministic and reviewable. | Plan |
| Time budget | Worst-case series `< 1.5 s`, multi-seed | Half the 3 s per-row knob; a can-fail bound tied to a real deployment setting. | Plan |
| Scan-path coverage | Include one scan-level guard | Risk #3's cheapest layer is integration; dropping it would leave a named risk uncovered. | Plan |
| Existing oracle-coupled tests | Leave in place, add alongside | They still guard wiring; rewriting is scope creep for a rollout phase. | Plan |
| Threshold pinning | Do not pin `0.45`/`0.70` | The PRD deliberately defers the number to downstream tuning. | Research |

## Scope

**In scope:** New detection tests on seeded noisy series; a worst-case timing test; one scan-level guard; filling test-plan §6.1 and flipping §3 Phase 2 to complete.

**Out of scope:** Pinning thresholds; rewriting existing grade assertions; committing captured market data; any production-code change; mypy/ruff/CI wiring (Phase 4); archived changes.

## Architecture / Approach

Detection is a pure, DB-free service, so the grading tests call `score_formation(PriceSeries)` directly. Realistic fixtures extend the existing seeded-Gaussian builder by planting per-case legs on a noise prefix. The scan guard follows Phase 1's `HTTPEdgeScanTests` pattern — `TransactionTestCase`, fake only at the provider HTTP edge, small scan budget — so the real engine runs against a pathological series.

## Phases at a Glance

| Phase | What it delivers | Key risk |
| --- | --- | --- |
| 1. Realistic fixtures + independent-oracle grading tests | Noisy fixtures and geometry/ordering/band assertions | Crafting a fixture whose components genuinely saturate so the derived band holds |
| 2. Worst-case time budget + scan-level guard + cookbook | Multi-seed `< 1.5 s` bound, one scan guard, §6.1 filled | Wall-clock flakiness on a loaded CI box |

**Prerequisites:** None — Phase 1 of the test plan (scan resilience) is complete.
**Estimated effort:** ~1–2 sessions across 2 phases.

## Open Risks & Assumptions

- A derived top-band assertion assumes the documented sub-score weights are the true contract; if the engine's bands were retuned, the "high" fixture may need re-engineering rather than a number tweak.
- The absolute `< 1.5 s` budget could flake on a heavily loaded CI machine; the multi-seed sweep and 2× headroom over the observed single-seed cost are the mitigations.
- No production code is expected to change; if a new test exposes a real defect, it is raised as a mismatch rather than silently fixed.

## Success Criteria (Summary)

- `uv run python manage.py test detection` and `uv run python manage.py test watchlist` pass.
- Every expected grade in the new tests traces to geometry, ordering, or a derived saturated geometry — never to a copied constant.
- A choppy worst-case series scores within budget, and a costly score cannot blank the page.
