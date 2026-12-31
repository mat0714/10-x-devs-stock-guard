# Isolation and Input Abuse — Plan Brief

> Full plan: `context/changes/testing-isolation-and-input-abuse/plan.md`
> Research: `context/changes/testing-isolation-and-input-abuse/research.md`

## What & Why

Close rollout Phase 3 of the project test plan
(`context/foundation/test-plan.md:80`): prove that no logged-in user can see or
alter another user's watchlist (risk #4), and that junk ticker input or mass adds
cannot silently burn the shared free-tier price-API quota (risk #7). The tests
are the deliverable; the value is turning two "we think this is safe" claims into
asserted guarantees.

## Starting Point

Every watchlist path is already user-scoped by convention — the list reads
`request.user.watchlist_items.all()`, the add form forces ownership, and delete
is a user-filtered lookup returning 404 on a foreign PK. Ticker format is gated
by a regex, the add POST makes no provider call, and the `(symbol, date)` price
cache is global and shared across users. What is missing is *proof*: no test
makes two users hold the **same** symbol, asserts malformed input makes zero
provider calls, or shows the shared cache absorbs a second user's scan.

## Desired End State

`watchlist/tests.py` holds two new HTTP-edge integration classes: one proving
isolation when Alice and Bob hold the same symbol (each sees only their own row,
each may add the other's symbol, neither can delete the other's row), and one
proving junk input stores nothing and costs nothing while a second user's scan of
a fresh symbol reuses the cache with no extra provider call. Test-plan §6.4 and
§6.5 document the two patterns.

## Key Decisions Made

| Decision | Choice | Why (1 sentence) | Source |
| --- | --- | --- | --- |
| Per-user cap / throttle | Do **not** implement; document the gap | Research found none exists and the PRD does not require one — a cap is a product-policy change, not a test | Plan |
| Shared-cache / quota proof | Include the second-user-no-second-provider-call test | It is the cheapest real signal for the "repeated access doesn't burn extra credits" branch and closes a listed research gap | Plan |
| No-cap coverage | Do **not** assert that unlimited adds succeed | Such a characterization test would lock in the absence of a cap and break the day one is added | Plan |
| Test seam | Fake only `marketdata.services.twelvedata.fetch_daily`, `TransactionTestCase` | Matches the established HTTP-edge pattern the archived Phase 1 used; scanning worker threads need a non-wrapping DB transaction | Research |
| §3 row | Flip Phase 3 to `complete` in the cookbook sub-phase | Matches the archived Phase 2 precedent | Plan |

## Scope

**In scope:** two-user isolation tests (same-symbol list/add/delete); malformed
and over-length input tests asserting zero provider calls; add-spends-no-credit
test; shared-cache second-user test; test-plan §6.4 and §6.5 fill-in; §3 row flip.

**Out of scope:** any production code, template, or settings change; a per-user
cap or request throttle; credit/quota accounting, retry, or backoff; test-plan
Phase 4 (quality gates); archived changes.

## Architecture / Approach

Both classes live in `watchlist/tests.py` as `TransactionTestCase`s, driving
`GET /` and `POST /` through the Django test client. The provider is faked only
at `marketdata.services.twelvedata.fetch_daily` with a symbol-keyed
`side_effect`, so the real fetch boundary, scan and template run. Isolation
assertions key on the PK in the rendered `delete` URL (both users share the
symbol text). Quota assertions use `fetch.call_count`, with the cache test
patching `django.utils.timezone.now` to make the second render a deterministic
cache hit.

## Phases at a Glance

| Phase | What it delivers | Key risk |
| --- | --- | --- |
| 1. Two-user isolation tests + §6.4 | `IsolationTests` proving scoping (not uniqueness) on list/add/delete; §6.4 cookbook | Same-symbol rows render identical text — assertions must key on the delete-URL PK |
| 2. Input-abuse & quota tests + §6.5 | `InputAbuseTests` proving zero-provider-call rejection, no-credit add, and shared-cache reuse; §6.5 cookbook; §3 row closed | The cache-hit test must patch the clock to be deterministic |

**Prerequisites:** research complete (done); no code or schema prerequisites.
**Estimated effort:** ~1–2 sessions, two test classes plus two documentation
sections.

## Open Risks & Assumptions

- The per-user cap / throttle remains absent; this change only documents it, so
  one account can still store unbounded symbols (bounded in practice by the
  global cache, not by a limit).
- Provider cost facts (8 credits/min) are point-in-time from 2026-10-18; the
  tests assert call **counts**, not credit numbers, so they do not depend on a
  re-verified figure.

## Success Criteria (Summary)

- `uv run python manage.py test watchlist` and the full suite pass with both new
  classes.
- Alice and Bob holding the same symbol are provably isolated on list, add, and
  delete.
- Malformed input is provably free (zero provider calls, no stored row), and the
  shared cache provably prevents a second user's scan from spending credit.
