# Living Earth v3: decisions and known small issues

Recorded during the v3 build (2026-12-13/14): unusual-activity detection (emergency squawks, circling aircraft, ships gone dark, port congestion) and the About the data page. Rulings are calls made on the author's behalf; each says what it costs if wrong. Deferred minors were judged not worth fixing before merge by per-task and whole-branch review.

## Design calls made before the plan

- Circling is detected geometrically (path at least 4 times the farthest distance from the start, at least 40 km, 30 min), not by summing turns: aircraft are sampled only every ~2.5 min, too sparse to count turns.
- Dark ships need 3 or more other ships reporting within 30 km, so a receiver gap is not blamed on the ship.
- Port congestion compares against each port's own median over 7 days and needs 72 h of history first.

## Rulings

- Ruling R1: Co-Authored-By trailer may name the model that wrote the commit (Sonnet 5.5 for implementer commits) — session attribution reminder names the session model; accurate attribution preferred — cost if wrong: cosmetic.
- Task 3: implemented e39366c (DONE_WITH_CONCERNS). Ruling R2: keep 55 ports (brief's list verbatim; '54' was a count typo) — cost if wrong: none.
- Ruling R3: one fix wave covers Important 1-2 and Minors 1-9 (vessel-feed guard as simple floor on recent_vessels; emergency samples >=30 s apart); Minor 10 (reopen index) deferred — cost if wrong: slow reopen lookup after years.
- Final fix wave: b6b6b05, 7868f8e. Ruling R4: vessel-feed guard raises VesselFeedDown (no reconcile, no counts, health error) instead of returning no hits — avoids falsely ending episodes — cost if wrong: /status shows detector failing during ship-feed outages (intended). Follow-up dispatched.
- Fix-wave re-review: all findings ADDRESSED; new Important: global stale couples vessel-feed outage to aircraft markers (~2h). Ruling R5: per-type staleness. Controller visual check: Unusual list overflowed panel (fixed by controller in ui.css minmax + title tooltip); per-row 'as of last check' squeezes labels -> move to status line. Fix round dispatched.

## Deferred minors

- Task 1 review: Needs fixes — Important: emergency bool_and NULL squawk (single-sample fire + KeyError). Minors: duration_ms includes lock wait (fixing); last_error never cleared (Task 5 must compare last_error_at vs last_ok_at — carried); am.asyncio in test (fixing); reconcile signature wrap (deferred, cosmetic).
- Task 2 review: Approved. Minors (deferred): percentile_cont computed twice; SET LOCAL work_mem persists through reconcile (harmless); no DETECTORS membership test; no ratio-boundary test.
- Task 3 fix round 1: ced8446, re-review Approved (nit deferred: sync test checks only days in SQL)
- Task 4 review: Approved. Minors deferred: config comment formatting (DARK_PORT_CLEARANCE_KM, DARK_NEIGHBOUR_KM); array_agg[1] vs LIMIT 1; re-check EXPLAIN on prod compressed chunks after deploy. Trailer per R1.
- Task 6 review: Approved (details.port key verified in analytics/ports.py:76). Minors to final wave: port stats ignore PortDetail.stale; raw lowercase status; >120-col lines. Deferred: markers while stale; UnusualList component test.
- Task 7 review: Approved. Minors to final wave (public copy): "five small collector programs" -> one process; drop "emergencies often resolved within minutes"; soften "never slows the live view"; verify "log of every request" vs fetches table. Deferred: long JSX lines.
- Task 8 review: Approved. Minors to final wave: deploy.md port_counts "refills" wording + split long paragraph. Accepted deviation: Redis-down returns 4 named detectors with nulls. Deferred: dead Loading branch; no emergency timing note.
- Ruling R3: one fix wave covers Important 1-2 and Minors 1-9 (vessel-feed guard as simple floor on recent_vessels; emergency samples >=30 s apart); Minor 10 (reopen index) deferred — cost if wrong: slow reopen lookup after years.
- Final review: an index for the reopen lookup on ended anomalies (not needed at expected volume).
- After deploy: watch per-detector duration_ms on /status for a full UTC day; dark-ship cost grows through the day.

## First run on production data (read-only, before merge)

Emergency 0 hits (0.06 s), circling 23 hits (0.52 s, mostly small aircraft on training or survey flights), ships gone dark 0 hits (0.79 s; ship history was only ~2.5 h old).
