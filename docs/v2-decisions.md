# Living Earth v2: decisions and known small issues

Recorded during the v2 build (2026-12-13): ships, fires, storms, replay. Rulings are calls made on the author's behalf; each says what it costs if wrong. Deferred minors were judged not worth fixing before merge by per-task and whole-branch review (the final review triaged them; items it promoted were fixed in 4b2b3b3).

## Rulings (in order)

- Ruling R1: storms get their own migration `003_storms.sql`; replay indexes (if any) go in `004_replay.sql` — migrations are applied once by version, so editing 002 after T4 would never reach the dev or prod DB — cost if wrong: one extra small file.
- Ruling R2: accept the second split trigger (>=200 features with no shared 64-unit cell => thinned) and the `kind=vessel&max_age=1800` tile params — the live API thins by 64-unit cells, not by a 2,000 cap, so the verbatim >=1,900 rule alone never splits — cost if wrong: some extra child tiles polled.
- Ruling R3: raise MAX_Z from 7 to 8 (Dover Strait stays thinned at 7) — splits only happen where density demands it, so cost is a handful of extra tiles — cost if wrong: a few more requests/min, still far under 600/min.
- Ruling R4: one FetchRecord per tile poll is acceptable (~30k rows/day, fetches retention 30 d) — matches adsbfi's per-request records — cost if wrong: status/gap queries over ~1M fetch rows; revisit if /api/status slows.
- Ruling R5: "active fires by region" must cover the world (it's an approved user-facing feature) — fires use their own world region set (continents-level), not the 6 flight regions — cost if wrong: one small geojson/box table.
- Ruling R6: Redis is maxmemory 512mb noeviction; aircraft+vessel+fire streams at MAXLEN 200k (~120 MB each) + ~50 MB fire seen sets ≈ 410 MB -> too close; give streams per-kind MAXLEN (fire 50k, vessel 100k) — writer drains in seconds so retention in-stream is only a buffer — cost if wrong: a long writer outage loses older stream entries.
- Ruling R7: fold minors 2 (migration comment), 3 (skip >24h fires in live apply), 4 (clear backlog flag on error), 6 (fire snapshot size budget test), 8 (assert compression job) into the R5 fix round — cheap and in the files being touched. Minors 1 (mark-seen before publish) and 9 deferred.
- Ruling R8: storm TTL 9 h instead of 6 h — GDACS revises ~6-hourly so 6 h from datemodified drops storms on any late update — cost if wrong: an ended-but-unflagged storm lingers 3 h longer.
- Ruling R9: thin aircraft replay to 120 s buckets (was 60 s) — halves the ~150k-row slices; at 60x a fix every 2 s wall is plenty with glide — cost if wrong: slightly coarser replay tracks.
- Ruling R10: ended storms lingering up to 9 h in replay is accepted (storms rare; replay is approximate) — cost if wrong: a dead storm visible during replay.
- Ruling R11: 004_replay.sql is unshipped, so edit it in place to a partial index (kind <> 'aircraft') and fix the dev DB by hand — cost if wrong: none for prod.
- Ruling R12: replay semaphore 1 (2 concurrent slices +165 MB vs 512m API) — cost: replay requests queue
- Ruling R13: add `kinds` query param to /api/replay/state (server skips unrequested kinds); per-slice refresh asks only earthquake,fire — cuts ~1.4 s/56 MB per slice — cost if wrong: small API surface addition.
- Ruling R14: fold minor 1 (hand-back only while playing) and minor 4 (aria-valuetext while dragging) into the fix round.
- Ruling R15 (visual check, polish round 2 on Task 7 implementer): (a) footer attribution overlaps timeline bar — move attribution above/beside it; (b) fire glow far too large at globe zoom (Africa a solid orange blanket) — shrink glow and radius at low zoom; (c) Right Now panel shows live numbers during replay — label it "Live now" / dim it during replay — cost if wrong: small CSS/UI tweaks.
- Ruling R16: one fix wave covers final items 1-8 and 10; item 9 (asyncpg decode stall) deferred to post-deploy measurement — cost if wrong: brief live-feed hiccups during replay.

## Deferred minors

- Task 1: minor (deferred): throttle.admit advances before publish; publish failure suppresses ships up to 300 s
- Task 1: minor (deferred): stale Redis child rows after failed _save can undo a merge on restart (self-heals)
- Task 1: minor (deferred): looks_thinned can misfire on sparse 200-400 tiles -> split/merge oscillation; no re-split guard
- Task 1: minor (deferred): test_real_tiles_one_thinned_one_not only asserts thinned case
- Task 1: minor (deferred): test_demand_fits_budget docstring claims splits it doesn't model
- Task 1: minor (deferred): fmt: skip layouts and mangled f-string in drain_changes
- Task 1: minor (deferred): test_openwaters imports builders from test_mvt (shared helper module better)
- Task 2: minor (deferred): no unit test for vessel route 404/503 in test_api_rest.py (503 untested)
- Task 2: minor (deferred): entity attrs from last track point; fetches attrs json for every point
- Task 2: minor (deferred): _json_obj in routes.py duplicates _attrs in seed.py
- Task 3: minor (deferred): failed lookup shows same as "no destination"
- Task 3: minor (deferred): credit strips Open Waters prefix (documented deviation)
- Task 3: minor (deferred): RightNow third KPI wraps in 2-col grid
- Task 3: minor (deferred): no component test for VesselBody
- Task 4: minor (deferred): firms marks detections seen before publish (non-atomic)
- Task 5: minor (deferred): writer list named `aircraft` now holds storm positions too
- Task 5: minor (deferred): test asserts duplicate storm position row [t1,t1,t2] without comment
- Task 5: minor (deferred): StormBody prefers 5-min REST record over live row
- Task 5: minor (deferred): eventtype default "TC" hides malformed rows
- Task 5: minor (deferred): no test that an upstream error leaves gdacs `missing` count unchanged
- Task 6: minor (deferred): allow_nan=False -> 500 on any NaN; loose (400,422) test; _position_event overlaps seed helpers
- Task 6: minor (deferred): ~50-90 ms loop stall from asyncpg decode; client-disconnect thread can overlap a new request
- Task 7: minor (deferred): setKinds-during-replay and window-slid re-seek untested; Timeline/GlobePage wiring untested
- Task 7: minor (deferred): ui.css changes .col max-height at <=1240/<=760 px — needs visual pass
- Task 7: minor (deferred): replay details: Track row "…", RightNow quake click picks live quake
- Task 7: minor (deferred): 1241-1400 px .col height vs taller bottom stack not visually checked; fire core min 1.5 px harder to pick
- Task 8: minor (deferred): deploy.md backup note omits storms table; README 18.5k active cells vs plan's 29k/day needs one-line note; duplicated vessel fixture; empty href for unknown feed
- Final review: replay decodes up to ~75k rows on the event loop (~50-90 ms stall); measure on prod.
- Final review: if `beat()` raised during migrate, its error would replace the migrate result (not a real regression).
