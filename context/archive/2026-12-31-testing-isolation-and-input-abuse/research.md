---
date: 2026-12-31T13:07:42+01:00
researcher: mkolodziejczyk@atsi.zab
git_commit: 41add2c3a6fb720b0f574285d49fa3d0b6be35b6
branch: main
repository: 10-x-devs-stock-guard
topic: "What must tests prove for per-user isolation on every watchlist path, and that junk ticker input / mass adds cannot burn the shared price-API quota (test-plan §3 Phase 3)?"
tags: [research, codebase, watchlist, isolation, input-validation, quota, marketdata, test-plan-phase-3]
status: complete
last_updated: 2026-12-31
last_updated_by: mkolodziejczyk@atsi.zab
---

# Research: Isolation on every watchlist path, and junk-input / mass-add quota abuse

**Date**: 2026-12-31T13:07:42+01:00
**Researcher**: mkolodziejczyk@atsi.zab
**Git Commit**: 41add2c3a6fb720b0f574285d49fa3d0b6be35b6
**Branch**: main
**Repository**: 10-x-devs-stock-guard

## Research Question

Ground rollout **Phase 3** of `context/foundation/test-plan.md` (§3 row 3, "Isolation
and input abuse"; risks #4 and #7). Two questions for `/10x-plan`:

1. **Isolation (risk #4):** enumerate every read/write path that reaches a
   `WatchlistItem`, a scan result, or user-associated market data, and state for each
   whether it is scoped to the acting user.
2. **Input abuse (risk #7):** map the ticker-input validation, any cap on the number
   of adds, the market-data cache semantics, and shared-quota accounting, so the
   cheapest test that gives a real signal can be chosen.

This document is research only. It does not approve a plan, does not edit the
roadmap, and makes no code change.

## Summary

**Isolation (risk #4) — all paths in the inspected set are user-scoped.** The project
exposes exactly one primary-key-bearing URL, `watchlist/<int:pk>/delete/`
(`watchlist/urls.py:7-11`). Its view looks the row up with
`get_object_or_404(WatchlistItem, pk=pk, user=request.user)` (`watchlist/views.py:39`),
so a foreign PK returns **404, not 403**. The list/add view reads
`request.user.watchlist_items.all()` (`watchlist/views.py:27`) and the add form forces
`instance.user = self.user` on save (`watchlist/forms.py:35-39`) with a user-scoped
duplicate check (`watchlist/forms.py:29-31`). No project model is registered in Django
admin (`watchlist/admin.py:1-3`, `marketdata/admin.py:1-3` are stubs), so `/admin/`
cannot reach `WatchlistItem` or `DailyCandle` even for a superuser. `DailyCandle`
carries **no user FK** and is intentionally shared market data
(`marketdata/models.py:4-20`), and formation scores are computed per request and never
persisted (`detection/services.py:61`), so there is no per-user scan-result store to
leak. **No cross-user access path was found in this inspected set.**

**Input abuse (risk #7) — validation exists; a cap does not.** Ticker format is gated
by one regex before a row is saved (`watchlist/forms.py:8, 22-33`), re-normalized at
the fetch boundary where blank/empty input returns `invalid_symbol` without any
provider call (`marketdata/services.py:56-62`). There is **no cap on the number of
watchlist items and no request throttle** anywhere in this inspected path set. The add
POST itself makes no provider call; credit spend happens on the next list render,
where `scan_watchlist` issues one fetch per item (`watchlist/views.py:24, 28`;
`watchlist/services.py:55-57`). The `DailyCandle` cache is **global per `(symbol,
date)`** and fresh until the last completed NYSE close, so a cache hit avoids the
provider call entirely and is **shared across users** (`marketdata/services.py:66-75,
179-192`). **No credit/quota accounting, retry, or backoff exists**; a 429 is only
classified as `rate_limited` (`marketdata/providers/twelvedata.py:40-44, 80-81`).
Under the historically recorded Twelve Data basic allowance of 8 credits/min, an
uncached 12-symbol scan costs 12 credits — above the per-minute cap
(`context/archive/2026-10-18-price-data-fetch-boundary/research.md:45, 76`).

## Detailed Findings

### A. Isolation surface (risk #4)

**Model.** `WatchlistItem.user` is a `ForeignKey(settings.AUTH_USER_MODEL,
on_delete=CASCADE, related_name="watchlist_items")` (`watchlist/models.py:6-10`), with a
per-user `UniqueConstraint(fields=["user", "symbol"])` (`watchlist/models.py:16-21`).
`AUTH_USER_MODEL` is not overridden, so the user model is Django's default `User`.

**Read path (list).** `index` is `@login_required` (`watchlist/views.py:11`) and reads
only `request.user.watchlist_items.all()` (`watchlist/views.py:27`). `Meta.ordering =
["symbol", "id"]` fixes row order (`watchlist/models.py:22`).

**Write path (add).** The POST branch builds `WatchlistItemForm(request.POST,
user=request.user)` (`watchlist/views.py:14`); the form's `save()` sets
`instance.user = self.user` before insert (`watchlist/forms.py:35-39`) and the duplicate
check is scoped to `user=self.user` (`watchlist/forms.py:29-31`). A concurrent duplicate
is caught as `IntegrityError` and re-rendered as a form error
(`watchlist/views.py:17-22`).

**Delete path.** `remove` is `@login_required` + `@require_POST`
(`watchlist/views.py:36-37`) and uses the user-filtered lookup above
(`watchlist/views.py:39`); a GET returns 405 (`watchlist/tests.py:149-155`) and a
foreign PK returns 404 while the row survives (`watchlist/tests.py:157-164`).

**Admin.** `watchlist/admin.py`, `marketdata/admin.py` and `accounts/admin.py` are empty
stubs (`:1-3` each); no `admin.site.register`/`ModelAdmin` exists in this inspected set.
`stock_guard/urls.py:29` still mounts `/admin/`, but it exposes only models Django
registers by default (`User`, `Group`) — the project models have no admin URL.
`/admin/` login itself requires `is_staff` (stock `AdminSite.has_permission`); no custom
restriction was found in the repo, and a plain non-staff user cannot log in.

**Shared, non-personal data.** `DailyCandle` has fields `symbol, date, open, high, low,
close, volume, fetched_at` and `UniqueConstraint(fields=["symbol", "date"])`, with **no
user FK** (`marketdata/models.py:4-20`); every read/write filters on `symbol` only
(`marketdata/services.py:66, 150-157, 162`). Formation scores are returned by
`score_formation(price_series)` (`detection/services.py:61`) and are **not persisted**
— there is no score model. This inspected set therefore has no per-user scan-result
storage. `PRD` Access Control confirms the rule: each user sees only their own account
and watchlist (`context/foundation/prd.md:122-125`).

### B. Ticker input validation (risk #7)

- **Format gate.** `SYMBOL_PATTERN = re.compile(r"^[A-Z][A-Z0-9.\-]{0,15}$")`
  (`watchlist/forms.py:8`): 1–16 chars, first char a letter, then letters/digits/`.`/`-`.
  Enforced in `clean_symbol` with an inline error (`watchlist/forms.py:24-28`).
- **Normalization.** `strip().upper()` at the form (`watchlist/forms.py:23`) and again at
  the fetch boundary (`marketdata/services.py:56-58`), so storage and lookup agree
  (`context/archive/2026-11-01-own-watchlist-crud/plan.md:48`).
- **Duplicates.** Per-user, not global (`watchlist/forms.py:29-31`), so two users may
  each hold the same symbol; the DB constraint is `(user, symbol)`
  (`watchlist/models.py:16-21`).
- **Width.** `WatchlistItem.symbol` and `DailyCandle.symbol` are both
  `CharField(max_length=16)` (`watchlist/models.py:11`, `marketdata/models.py:5`), so an
  over-length ticker fails both the regex and the field `max_length`.
- **Second gate at the boundary.** Blank symbol or `bars < 1` returns
  `PriceUnavailable(reason="invalid_symbol")` **without a provider call**
  (`marketdata/services.py:56-62`); the same path is asserted in
  `marketdata/tests.py:483, 564`.
- **No existence check.** Format-valid but unknown tickers are not pre-validated; they
  pass the form and are only rejected as `symbol_not_found` after the provider call
  (`marketdata/providers/twelvedata.py:78-79`). Add-time provider verification was
  explicitly out of scope (`context/archive/2026-11-01-own-watchlist-crud/plan.md:32`).
- **No cap / no throttle.** No `MAX_ITEMS`-style guard, no count check, and no throttle
  middleware or rate-limit package exists in this inspected set; `INSTALLED_APPS` /
  `MIDDLEWARE` carry none (`stock_guard/settings.py:47-69`). The only request-scoped
  bound is scan concurrency, `MAX_SCAN_WORKERS = 32`
  (`watchlist/services.py:19, 52-54`), which does not bound how many symbols a user may
  store.

### C. Cache semantics and quota accounting (risk #7)

- **Cache decision.** `fetch_daily_candles` reads `Max("fetched_at")` for the symbol
  (`marketdata/services.py:66-68`); if that timestamp is at/after the last completed
  16:00 New York close it returns the stored series with `reason="cached"` and makes
  **no** provider call (`marketdata/services.py:69-75`); otherwise it fetches, upserts
  with `bulk_create(update_conflicts=True)` and prunes to the lookback window
  (`marketdata/services.py:82-107, 124-157`).
- **Cache is global, not per-user.** `DailyCandle` is keyed by `(symbol, date)`
  (`marketdata/models.py:15-20`) and read by `symbol` alone
  (`marketdata/services.py:66, 162`); a second user's scan of an already-fresh symbol is
  therefore served from cache with no extra credit.
- **Freshness clock.** `_last_completed_close` returns the most recent weekday 16:00
  America/New_York whose close has passed, in UTC — skipping weekends only (holidays and
  half-days are documented as one extra refetch) (`marketdata/services.py:179-192`).
- **Concurrency (documented, not enforced).** The freshness read, provider call and
  upsert are unlocked and assume a single worker, so two concurrent callers for the same
  symbol may both hit the provider (`marketdata/services.py:48-50`).
- **No quota accounting.** No credit counter, token bucket, retry or backoff exists in
  this inspected set; `twelvedata.fetch_daily` issues exactly one `client.get(...)`
  (`marketdata/providers/twelvedata.py:40-44`) and maps 429 only to the `rate_limited`
  reason (`marketdata/providers/twelvedata.py:80-81`), surfaced as a stale/unavailable
  row via `_failure` (`marketdata/services.py:92-93, 110-121`).
- **Cost model recorded upstream.** The provider research records Twelve Data basic at
  8 credits/min and 800 req/day, a 12-symbol uncached scan as 12 credits (above the
  per-minute cap), and caching as a functional requirement rather than an optimisation
  (`context/archive/2026-10-18-price-data-fetch-boundary/research.md:45, 76, 167`); the
  roadmap F-02 risk line repeats that caching was built in because of the 8 credits/min
  limit (`context/foundation/roadmap.md:99`).

### D. Existing test coverage and gaps

Coverage relevant to this phase (all in `watchlist/tests.py` unless noted):

- `WatchlistListTests.test_listReturnsOnlyOwnRowsWhenAnotherUserHasItems` — Alice's list
  omits Bob's row (`watchlist/tests.py:94-106`). Note Alice holds `AAPL` and Bob holds
  `MSFT` (`:95-96`) — distinct symbols.
- `RemoveWatchlistItemTests.test_removeReturnsNotFoundAndKeepsRowWhenRowBelongsToAnotherUser`
  — foreign PK → 404, row kept (`watchlist/tests.py:157-164`).
- `AddWatchlistItemTests.test_homeReturnsLoginRedirectWhenVisitorIsAnonymous`
  (`watchlist/tests.py:67-72`); duplicate and bad-format adds produce form errors with
  zero rows created (`:43-57`).
- Provider cache-hit without a call is unit-tested at the service level
  (`marketdata/tests.py:317`), and the invalid-symbol no-call path at
  `marketdata/tests.py:483, 564`.

Gaps in this inspected set (candidate test targets; none currently asserts them):

- No test that two different users may each store the **same** symbol (per-user
  uniqueness), nor that Bob's add of a symbol Alice holds succeeds.
- `AddWatchlistItemTests` patches `watchlist.services.fetch_daily_candles`
  (`watchlist/tests.py:29-34`) and does **not** assert a provider call count, so the
  "malformed input never reaches the provider" property is not proven at the HTTP edge.
- No test that a format-valid but unknown ticker (`symbol_not_found`) is handled per row.
- No cap/throttle test — none can pass because no cap exists.
- No two-user test proving the shared cache serves the second user without a second
  provider call.

## Code References

- `watchlist/models.py:6-22` — `WatchlistItem` user FK, `(user, symbol)` constraint,
  ordering.
- `watchlist/views.py:11-41` — `index` (list + add) and `remove`; `request.user` scoping
  and 404-on-foreign-PK.
- `watchlist/forms.py:8, 22-39` — symbol regex, normalization, per-user duplicate check,
  forced ownership on save.
- `watchlist/urls.py:5-11` — the sole PK-bearing route `watchlist/<int:pk>/delete/`.
- `watchlist/templates/watchlist/list.html:25-44` — rows render only the caller's own
  items/PKs.
- `watchlist/admin.py:1-3`, `marketdata/admin.py:1-3`, `accounts/admin.py:1-3` — no
  admin registration.
- `marketdata/models.py:4-20` — `DailyCandle` with no user FK (shared).
- `marketdata/services.py:40-107, 124-192` — fetch boundary, global cache, freshness
  clock, prune.
- `marketdata/providers/twelvedata.py:40-44, 75-82` — single GET, no retry/backoff, 429
  classification.
- `detection/services.py:24, 61-69` — `MIN_BARS = 60`, `score_formation`, non-persisted
  score.
- `stock_guard/settings.py:47-69, 191-203` — apps/middleware (no throttle), market-data
  and scan knobs.
- `context/archive/2026-10-18-price-data-fetch-boundary/research.md:45, 76, 167` —
  8 credits/min, 12-symbol scan cost, caching as requirement.
- `context/archive/2026-11-01-own-watchlist-crud/plan.md:32, 48, 50` — add-time
  no-provider-verification, normalization parity, 404-not-403 delete.

## Architecture Insights

- Isolation here is enforced by **convention at each view/form** rather than by a shared
  accessor: `request.user` scoping appears in the read queryset, the form's duplicate
  check, `save()`, and the delete lookup. A future path that misses one of these would
  break isolation silently — which is exactly what a two-user integration test guards.
- Because the price cache and the former-"scan-result" data are either global
  (`DailyCandle`) or ephemeral (`score_formation` output), the isolation risk is confined
  to `WatchlistItem` rows (and the flags derived from them on a render), not to a stored
  per-user signal table.
- The quota risk is a **product-policy gap**, not a bug: the code validates input and
  caches correctly, but nothing bounds the count of symbols a single account may add,
  and the only per-request bound (scan workers) caps concurrency, not credit spend.

## Historical Context (from prior changes)

- `context/archive/2026-11-01-own-watchlist-crud/plan.md:29-38, 44-50` — S-01 built the
  list surface; it deliberately deferred provider-side ticker verification and set the
  POST-only, user-scoped delete contract (404-not-403).
- `context/archive/2026-10-18-price-data-fetch-boundary/research.md` — provider selection
  and the 8-credits/min constraint; `:167` states caching is a functional requirement.
  Its follow-ups fixed the boundary's error typing and no-call paths
  (`context/archive/2026-10-18-price-data-fetch-boundary/follow-ups/review-fixes.md:8-12`).
- `context/foundation/test-plan.md:80, 198, 202` — the orchestrator already scoped this
  phase ("two-user ownership pattern", "input validation and quota abuse") and expects
  §6.4/§6.5 cookbook entries.
- `context/foundation/lessons.md` — no entry in this inspected set applies to watchlist
  isolation or quota; the four recorded lessons concern deploy/healthcheck/secret
  rotation.

## Related Research

- `context/archive/2026-10-18-price-data-fetch-boundary/research.md` — the quota/caching
  provenance this phase builds on.
- `context/archive/2026-11-13-scan-on-login-flagged-list/` and
  `context/archive/2026-11-08-formation-detection-service/` — the scan orchestration and
  detection engine the isolation tests will render through.

## Open Questions

1. **Is a per-user watchlist cap in scope for this phase?** No cap exists
   (Section B). The PRD bounds only the persona scale ("a dozen stocks",
   `context/foundation/prd.md:95`) and does not require a hard cap. If a cap is wanted,
   it is a product decision and a code change, not just a test.
2. **Is an add-endpoint throttle in scope?** None exists (Section B); the PRD/Access
   Control are silent. Same decision class as (1).
3. **Provider facts are point-in-time (2026-10-18).** The 8-credits/min figure is from
   the archived provider research; re-verify before asserting a numeric credit budget in
   a plan (per `lessons.md:5-10`).
