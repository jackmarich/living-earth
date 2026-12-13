# Living Earth v2 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add ships, wildfires, storms and a 24-hour replay to the live globe at earth.jackmarich.com.

**Architecture:** Three new collectors (Open Waters AIS vector tiles, NASA FIRMS CSV, GDACS cyclones) emit the existing `Event` format into Redis streams; the writer stores them; the API's `LiveState` serves them over the existing snapshot+delta WebSocket; the web app adds one deck.gl layer per kind. Replay adds time-sliced REST queries and a browser-side controller that feeds the same `KindStore`s on a replay clock.

**Tech Stack:** Python 3.12 (asyncio, httpx, redis-py, asyncpg, FastAPI), TimescaleDB/PostGIS, React + TS + Vite, MapLibre v5 globe, deck.gl 9, Vitest, pytest.

**Spec:** `docs/specs/2026-12-12-living-earth-design.md` (v2 parts: ships, fires, storms, replay). The source changes below override the spec; they were decided with the author on 2026-12-13.

## Global Constraints

- **Ships source: Open Waters AIS, not aisstream** (aisstream shuts down 2026-12-31). Anonymous vector tiles `GET https://ais.openwaters.io/v1/vessels/tiles/{z}/{x}/{y}` (Mapbox Vector Tile, layer `vessels`, extent 4096, Point features). Limit 600 tile requests/min per address; tiles over 2,000 vessels are thinned. Every request sends `User-Agent: living-earth/2 (+https://earth.jackmarich.com)`. Free tier is non-commercial (fits). No API key.
- **Ship details on click:** the browser fetches `https://ais.openwaters.io/v1/vessels/{mmsi}` directly (CORS `*`, 120/min per viewer address) for destination, ETA, callsign, IMO, draught and the `attribution` object. The server never proxies or stores it. CSP `connect-src` must allow `https://ais.openwaters.io`.
- **Fires source: NASA FIRMS public 24 h CSVs, no key:** `https://firms.modaps.eosdis.nasa.gov/data/active_fire/noaa-20-viirs-c2/csv/J1_VIIRS_C2_Global_24h.csv` and `.../noaa-21-viirs-c2/csv/J2_VIIRS_C2_Global_24h.csv`. Drop `confidence == "low"`. Aggregate to a **0.1° grid cell** for the live layer (about 29k cells/day measured on 2026-12-13).
- **Storms source: GDACS** (global; NHC covers only the Atlantic and E. Pacific). Event list `https://www.gdacs.org/gdacsapi/api/events/geteventlist/SEARCH?eventlist=TC&fromdate=<YYYY-MM-DD>&todate=<YYYY-MM-DD>` (HTTP 204 = no events) and geometry `https://www.gdacs.org/gdacsapi/api/polygons/getgeometry?eventtype=TC&eventid=<id>&episodeid=<ep>`. Current = `properties.iscurrent == "true"`. Send a browser-like User-Agent (`Mozilla/5.0 (compatible; living-earth/2; +https://earth.jackmarich.com)`); a bare client UA times out.
- **Attribution (UI footer, detail panels, README, docs/data-sources.md):** ships "Ship data: Open Waters AIS" linking https://openwaters.io/ais/ plus, in the ship panel, the per-ship upstream credit (`attribution` from the detail call, else the tile `source`); fires "Fire data: NASA FIRMS" linking https://firms.modaps.eosdis.nasa.gov; storms "Storm data: GDACS" linking https://www.gdacs.org.
- New `Source` literals: `openwaters`, `firms`, `gdacs`. New kinds use the existing `Kind` literals `vessel`, `fire`, `storm`.
- Every collector records a `FetchRecord` per poll exactly as `collectors/usgs.py` / `collectors/adsbfi.py` do (ok/cause upstream|internal, n_events, lag), so the status page and `scripts/gap_report.py` cover it. `api/status.py` `SOURCES` becomes `["usgs", "adsbfi", "openwaters", "firms", "gdacs"]`.
- Live TTLs: vessel 1,800 s after its observation; fire cell 24 h after its newest detection; storm 6 h after its last GDACS update (GDACS updates every 6 h; a storm that is no longer current is removed at once).
- Ship stored positions: a collector emits a ship at most **once per 300 s** (first sight at once). Drop tile features with `age_s > 1800` or `kind != "vessel"` (base stations, AtoNs).
- No new heavy dependencies: the MVT decoder is hand-written (protobuf varints, ~100 lines). `constraints.txt` stays the pin source; regenerate with `scripts/freeze_constraints.py` only if a dependency is added.
- Server memory: total compose `mem_limit`s stay ≤ 3,456 MB on the 4 GB box (re-split if a new service is added; collectors run in the existing `collectors` service).
- Frontend performance: the globe with planes + ships + fire cells must stay smooth. New point layers use `parameters: NO_DEPTH` (`depthCompare: 'always'`) like existing layers. Ships reuse `MotionExtension` (speed + heading prediction) with `orient: true`.
- Commits end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Never push. Work on branch `living-earth-v2`.
- Tests: Python unit `.venv/bin/pytest -q`; integration `DB_PORT=5433 DATABASE_URL=postgresql://living:living@localhost:5433/living .venv/bin/pytest -q -m integration` (dev DB from `infra/docker-compose.dev.yml`); web `cd web && npx vitest run && npx tsc -b && npm run lint && npm run build`. Python style: `.venv/bin/ruff check` and `.venv/bin/ruff format --check` on changed files.

## Review Focus

1. Open Waters tiles that are thinned (≥ 2,000 features) silently hide ships: the scheduler must split them into child tiles.
2. A ship seen in two overlapping tiles must not flicker between positions: keep the report with the newest observation.
3. FIRMS re-serves the same 24 h file every poll: detections must be de-duplicated so the stream and the DB do not grow 96× per day.
4. GDACS returns 204 (no content) when there are no cyclones, which is the normal case today: that is a successful empty poll, not an error, and the UI must say "No active tropical cyclones" rather than look broken.
5. Replay must never leave live data mixed with replayed data: entering replay clears the live stores, leaving it reconnects and resyncs.

---

### Task 1: Ships collector (Open Waters vector tiles)

**Files:**
- Create: `collectors/mvt.py`, `collectors/openwaters.py`, `tests/test_mvt.py`, `tests/test_openwaters.py`
- Modify: `collectors/__main__.py` (register `openwaters`), `shared/events.py` (Source literals), `api/status.py` (SOURCES), `infra/docker-compose.prod.yml` and `infra/docker-compose.dev.yml` (collector args, if collectors are listed there)
- Fixtures (already committed): `tests/fixtures/openwaters_tile_5_16_10.mvt`, `tests/fixtures/openwaters_tile_5_16_10.expected.json` (reference decode by mapbox-vector-tile with raw y-down tile coordinates: layer, extent, count 1009, first 25 features' x/y/properties)

**Interfaces:**
- Produces: `decode_points(data: bytes, layer: str) -> tuple[int, list[tuple[int, int, dict[str, Any]]]]` in `collectors/mvt.py`, returning `(extent, [(x, y, properties)])` for Point features (MoveTo, single point; multi-point features yield each point).
- Produces: `tile_to_lonlat(z: int, x: int, y: int, px: float, py: float, extent: int) -> tuple[float, float]` (Web Mercator; `py` grows downward).
- Produces: `parse_tile(data: bytes, z: int, x: int, y: int, now: datetime) -> list[Event]` in `collectors/openwaters.py`: kind `vessel`, source `openwaters`, `entity_id` = MMSI as string, `observed_at = now - age_s`, `speed_ms = sog * 0.514444` (sog in knots), `heading_deg` = `heading` if 0 ≤ heading < 360 else `cog` if 0 ≤ cog < 360 else None. `attrs`: `name`, `type` (AIS ship type int), `class`, `flag`, `length`, `beam`, `nav_status`, `upstream` (tile `source`). Drops features with `kind != "vessel"`, `age_s > 1800`, or missing/invalid MMSI or position.
- Produces: a `VesselTileScheduler` (mirror `collectors/tiles.py`'s scheduler style): base grid z = 4 (256 tiles); a tile whose response has ≥ 1,900 features is replaced by its 4 children (max z = 7); children whose parent later drops below 400 features merge back. Cadence by last feature count: ≥ 200 → 120 s, 1–199 → 300 s, 0 → 1,800 s. Requests start at a fixed rate of at most **2 per second** (well under 600/min). Keep tile state in Redis like adsbfi so restarts resume.
- Produces: `make_collector(client, redis) -> Collector` wired as `REGISTRY["openwaters"]`, emitting de-duplicated events: per MMSI keep the newest observation across tiles, and emit a ship again only when its observation is ≥ 300 s newer than the last emitted one.

- [ ] **Step 1:** Write `tests/test_mvt.py`: decoding the fixture gives extent 4096, 1009 points, and the first 25 `(x, y, properties)` equal the expected JSON exactly (float properties compared with `pytest.approx`). Plus hand-built tiny tiles: a two-feature layer with string/int/float/bool/sint values, a feature with a multi-point MoveTo (count 2), an unknown layer name → `[]`, and truncated bytes → `ValueError`.
- [ ] **Step 2:** Write `tests/test_openwaters.py`: `tile_to_lonlat(0,0,0, 2048, 2048, 4096) == (0, 0)` (approx); corners map to ±180 / ±85.0511; `parse_tile` on the fixture returns only vessels with `age_s ≤ 1800`, MMSI ids, knots → m/s, heading/cog fallback, and lon/lat inside tile 5/16/10's bounds; scheduler splits a tile reporting 1,950 features into 4 children at z+1, never beyond z 7, merges back below 400, honours the cadence tiers and the 2 req/s start rate; the emitter keeps the newest of two tiles' reports for one MMSI and suppresses a re-emit < 300 s newer. HTTP via `respx`; Redis via `fakeredis` (as existing collector tests do).
- [ ] **Step 3:** Run them, see them fail.
- [ ] **Step 4:** Implement `collectors/mvt.py` and `collectors/openwaters.py`; register in `collectors/__main__.py`; add `openwaters`, `firms`, `gdacs` to `Source`; set `api/status.py` `SOURCES` to the five feeds (fix any status/gap tests that pin the old list); add `openwaters` to the collectors service command in both compose files.
- [ ] **Step 5:** Run all Python tests and ruff; commit `feat(collectors): ships from Open Waters AIS vector tiles`.

### Task 2: Ships in storage, live state and API

**Files:**
- Modify: `writer/store.py` (store `vessel` events in `positions`, same COPY path as aircraft), `api/live_state.py` (vessel FIELDS, row, TTL), `api/seed.py` (seed vessels from the last 30 min of `positions`), `api/routes.py` (`GET /api/entity/vessel/{mmsi}` with a 6 h track), `api/stats.py` (ship counts by category)
- Test: `tests/test_live_state.py`, `tests/test_seed.py`, `tests/test_api_rest.py`, `tests/test_api_integration.py`, `tests/test_writer_integration.py`

**Interfaces:**
- Produces: `FIELDS["vessel"] = ["id", "lon", "lat", "speed_ms", "heading_deg", "t", "name", "cat", "flag"]` where `cat` is a short category string from the AIS type: `cargo` (70–79), `tanker` (80–89), `passenger` (60–69), `fishing` (30), `tug` (31, 32, 52), `pleasure` (36, 37), `highspeed` (40–49), else `other`. Put the mapping in `shared/ais.py` as `ship_category(type_code: int | None) -> str` (tested).
- Produces: `VESSEL_TTL_S = 1800.0`.
- Produces: `GET /api/entity/vessel/{mmsi}` → the live row as a dict plus `track: [[lon, lat, epoch], ...]` for the last 6 h, plus `attrs` from the latest stored position (`type`, `class`, `length`, `beam`, `nav_status`, `upstream`). 404 if not live.
- Produces: `/api/stats/now` gains `vessels: {total: int, by_cat: {cat: int}}` (keep existing keys unchanged).

- [ ] **Step 1:** Tests first: `ship_category` table; `LiveState.apply` of a vessel event yields the row above and expires after 1,800 s; snapshot includes `vessel` when requested; writer integration stores vessel positions; seed loads vessels; entity endpoint returns track sorted oldest-first, 6 h window (one point 5 h old included, one 7 h old excluded), 404 for unknown; stats count by category.
- [ ] **Step 2:** Run, see failures. **Step 3:** Implement. **Step 4:** Run all Python tests (unit + integration) and ruff.
- [ ] **Step 5:** Commit `feat(api): ships in storage, live state and details endpoint`.

### Task 3: Ships on the globe

**Files:**
- Create: `web/src/layers/vesselLayer.ts`, `web/src/layers/vesselLayer.test.ts`, `web/src/ui/vesselInfo.ts`, `web/src/ui/vesselInfo.test.ts`
- Modify: `web/src/live/protocol.ts` (FIELDS mirror), `web/src/layers/colors.ts` (+ test: category colors and legend), `web/src/pages/GlobePage.tsx` (kind, layer, selection, trail), `web/src/ui/DetailsPanel.tsx` (vessel body), `web/src/ui/LayersPanel.tsx` (Ships toggle with category legend, remove "Ships" from SOON), `web/src/ui/RightNowPanel.tsx` (ships total + by category), `web/src/ui/Attribution.tsx`, `infra/Caddyfile` (CSP `connect-src` + `https://ais.openwaters.io`)

**Interfaces:**
- Consumes: Task 2's `vessel` FIELDS and `/api/entity/vessel/{mmsi}`; existing `MotionExtension({ orient: true })`, `AircraftMotion`-style glide (generalise it so both kinds use one class keyed by store, or add a sibling; do not copy-paste the glide logic), `selectedTrail` from `layers/trail.ts`.
- Produces: `vesselMainLayer(o)` and `vesselOverlays(o)` mirroring `aircraftMainLayer` / `aircraftOverlays`; layer id `VESSEL_LAYER_ID = 'vessels'`. Icon: top-down hull silhouette (pointed bow, nose up) in the same canvas-atlas style; a moored/anchored or speed < 0.5 m/s ship uses a round dot. Colors by `cat` (cargo green, tanker red-orange, passenger blue, fishing yellow, tug/other grey, pleasure violet, highspeed cyan); sizes in metres clamped like aircraft but slightly smaller.
- Produces: `fetchVesselInfo(mmsi: string): Promise<VesselInfo | null>` (browser → `https://ais.openwaters.io/v1/vessels/{mmsi}`, in-memory cache per page, `null` on 404/network error, retry allowed after network errors) and `parseVesselInfo(body: unknown): VesselInfo | null` with `{ destination: string | null; eta: string | null; callsign; imo; draught; credit: string | null }` where `credit` joins the `attribution` object's values. ETA is shown as given ("12-14 01:00", no year).
- Details panel for a ship: name (else MMSI), category with color swatch, flag, length × beam, speed (kn), course, nav status text (AIS nav status code table 0–15), last report age, **From/To row as "→ DESTINATION · ETA"** (AIS gives only the destination; say "Destination" not "From"), track length, credit line "Ship data: Open Waters AIS · <credit>", link "Open on Open Waters ↗" to `https://openwaters.io/ais/?mmsi=<mmsi>` only if that URL format is confirmed by fetching the page during implementation; otherwise omit the link.

- [ ] **Step 1:** Vitest first: `parseVesselInfo` (fixture `tests/fixtures/openwaters_vessel_detail.json` copied or imported, plus a destination/ETA case), `fetchVesselInfo` cache/404/network behaviour (stubbed fetch), category colors, nav-status text, vessel layer builds with the right id and accessors (mirror `aircraftLayer.test.ts`).
- [ ] **Step 2:** Run, fail. **Step 3:** Implement and wire into GlobePage, panels, attribution and CSP.
- [ ] **Step 4:** `npx vitest run && npx tsc -b && npm run lint && npm run build`.
- [ ] **Step 5:** Commit `feat(web): ships on the globe with details, trail and destination`.

### Task 4: Wildfires end to end

**Files:**
- Create: `collectors/firms.py`, `tests/test_firms.py`, `infra/db/migrations/002_fires_storms.sql` (fires part), `web/src/layers/fireLayer.ts`, `web/src/layers/fireLayer.test.ts`
- Modify: `collectors/__main__.py`, compose files (collector args), `writer/store.py`, `api/live_state.py`, `api/seed.py`, `api/routes.py`, `api/stats.py`, web `protocol.ts`, `colors.ts`, `GlobePage.tsx`, `DetailsPanel.tsx`, `LayersPanel.tsx`, `RightNowPanel.tsx`, `Attribution.tsx`
- Fixture (committed): `tests/fixtures/firms_j2_viirs_24h_head.csv` (header + 399 rows)

**Interfaces:**
- Collector `firms`: every 900 s, fetch both CSVs with conditional GET (`If-Modified-Since` / `ETag`; 304 = successful poll with 0 events). Parse rows; drop `confidence == "low"`; detection time = `acq_date` + `acq_time` (HHMM, UTC). De-duplicate with a Redis set of detection keys `"{satellite}|{acq_date}{acq_time}|{lat:.5f}|{lon:.5f}"` expiring after 48 h, so each detection is emitted once. Emit one `Event` per new detection: kind `fire`, source `firms`, `entity_id` = the detection key, lon/lat, attrs `frp` (MW, float), `bright_ti4` (K), `confidence` (`nominal`/`high`), `satellite` (`N20`/`N21`), `daynight`.
- Storage: table `fire_detections (observed_at timestamptz, received_at timestamptz, geom geography(Point,4326), frp real, bright_ti4 real, confidence text, satellite text, daynight text, key text)`, hypertable on `observed_at`, 1-day chunks, retention 30 days, index `(observed_at DESC)` and gist on geom; writer inserts with `ON CONFLICT DO NOTHING` on a unique `(key, observed_at)` index.
- Live state aggregates detections into **0.1° cells**: `cell_id(lat, lon) = f"{round(lat*10)}:{round(lon*10)}"`. `FIELDS["fire"] = ["id", "lon", "lat", "frp", "n", "t", "t0"]`: centroid of the cell's detections (running mean), max FRP, detection count, newest and oldest detection epochs. TTL 24 h after `t`. Seed rebuilds cells from `fire_detections` of the last 24 h.
- `GET /api/entity/fire/{cell_id}`: the cell row plus up to 200 detections in that cell from the last 24 h (`[lon, lat, epoch, frp, satellite, confidence]`, newest first).
- `/api/stats/now` gains `fires: {cells: int, detections_24h: int, by_region: {region: cells}}` using the existing `api/regions.geojson` region lookup used for flights.
- Web: `fireLayer` = ScatterplotLayer of cells, radius from `n` (pixels, clamped 2–9), color from FRP on a yellow → orange → red → white-hot ramp, opacity fading from 1 to 0.25 as the cell's `t` ages 0 → 24 h; a soft additive glow (a second, larger, low-alpha ScatterplotLayer or blending) is welcome if it stays cheap. Layer id `FIRE_LAYER_ID = 'fires'`. Detail panel: "Fire activity" title, detections count, max FRP (MW), first/last seen ages, satellites, a short note "Satellite hotspots; can include gas flares and industrial heat". Layer panel: Fires toggle with FRP legend; Right-now: active fire cells by region.

- [ ] **Step 1:** Tests first (collector parse/dedupe/304/conditional headers with respx + fakeredis; live-state cell aggregation and expiry; writer integration with duplicate insert; entity endpoint; stats; web layer + colors).
- [ ] **Step 2:** Run, fail. **Step 3:** Implement. **Step 4:** All Python + web checks.
- [ ] **Step 5:** Commit `feat: wildfires from NASA FIRMS`.

### Task 5: Storms end to end

**Files:**
- Create: `collectors/gdacs.py`, `tests/test_gdacs.py`, `web/src/layers/stormLayer.ts`, `web/src/layers/stormLayer.test.ts`
- Modify: `infra/db/migrations/002_fires_storms.sql` (storms part; same migration file as Task 4 if Task 4 has not shipped to production yet, which it has not), `collectors/__main__.py`, compose files, `writer/store.py`, `api/live_state.py`, `api/seed.py`, `api/routes.py`, web `protocol.ts`, `GlobePage.tsx`, `DetailsPanel.tsx`, `LayersPanel.tsx`, `Attribution.tsx`
- Fixtures (committed): `tests/fixtures/gdacs_tc_eventlist.json` (5 past events, none current), `tests/fixtures/gdacs_tc_geometry_1001338.json` (CHAMPI-26: centroid point, track points `Point_Poly*`, track lines `Line_Line_*` with `forecast` flag, `Poly_Cones` uncertainty cone; wind-radius polygons removed)

**Interfaces:**
- Collector `gdacs`: every 900 s, list TC events for the last 10 days; keep `iscurrent == "true"`; for each current event whose `datemodified` changed since last poll (Redis), fetch geometry. 204 = success with 0 events. Emit one `Event` per current storm: kind `storm`, source `gdacs`, `entity_id` = `eventid`, lon/lat = the latest non-forecast track point (else the event point), `observed_at` = latest non-forecast track point time (else `todate`), attrs: `name` (`eventname`), `alert` (`Green|Orange|Red`), `wind_kmh` (`severitydata.severity`), `category` text, `countries`, `url` (`url.report`), `episode`, `past` (list of `[lon, lat, epoch, wind_kmh|null]` from track points/lines with `forecast == False`), `forecast` (same for forecast), `cone` (the `Poly_Cones` outer ring simplified to ≤ 200 points, `[[lon, lat], ...]`). A storm that was current and is no longer current gets an `Event` with attr `ended: true` so live state removes it.
- Storage: table `storms (id text PRIMARY KEY, name text, updated_at timestamptz, data jsonb)` upserted (latest data only); storm centre positions also go to `positions` (kind `storm`) for replay.
- Live: `FIELDS["storm"] = ["id", "lon", "lat", "wind_kmh", "t", "name", "alert"]`, TTL 6 h; `ended` removes immediately. `GET /api/entity/storm/{id}` returns the stored `data` (tracks and cone). `GET /api/storms/active` returns `[data, ...]` for all live storms (the globe draws every storm's track and cone, not only the selected one).
- Web: storm icon (spiral glyph drawn on the canvas atlas, colored by alert level), past track solid line, forecast track dashed (or dimmer), cone as a translucent polygon (SolidPolygonLayer or PolygonLayer, `NO_DEPTH`). Detail panel: name, alert level, max wind (km/h and kt), category text, countries, "Full report on GDACS ↗". Layer panel: "Storms" toggle; when 0 storms are live show "No active tropical cyclones" in the layer row (not an error).

- [ ] **Step 1:** Tests first (204, current filter, geometry parse into past/forecast/cone from the fixture with `iscurrent` patched to `"true"`, unchanged `datemodified` skips the geometry call, ended event; live-state removal; writer upsert; endpoints; web layer builds polygons/paths; empty-state text).
- [ ] **Step 2:** Run, fail. **Step 3:** Implement. **Step 4:** All checks.
- [ ] **Step 5:** Commit `feat: tropical cyclones from GDACS`.

### Task 6: Replay API

**Files:**
- Create: `api/replay.py`, `tests/test_replay_integration.py`
- Modify: `api/main.py` (router), `infra/db/migrations/003_replay.sql` (only if an index is needed beyond `positions_entity_idx`; e.g. `(kind, observed_at)` — check `EXPLAIN` on a seeded table)

**Interfaces:**
- `GET /api/replay/positions?kind=aircraft|vessel|storm&from=<epoch>&to=<epoch>`: `to - from ≤ 900` s and `from ≥ now - 24 h` (else 400). Returns `{ "kind", "from", "to", "fields": FIELDS[kind], "rows": [...] }` with rows in the live row format of that kind built from `positions` (for vessels, `name/cat/flag` from `attrs`), ordered by `t`. Aircraft rows are thinned to at most one per entity per 60 s (`time_bucket('60 seconds', observed_at)`, newest in bucket).
- `GET /api/replay/state?at=<epoch>`: the world at one instant for seeking: for aircraft/vessel/storm the latest position per entity in `[at - TTL, at]`, for earthquakes those with `observed_at` in `[at - 24h, at]` (earthquake row format), for fires the 0.1° cells aggregated from `fire_detections` in `[at - 24h, at]` (fire row format). Response: `{ "at", "layers": { kind: { "fields", "rows" } } }`. Must answer in under 3 s on a day of data; add indexes as needed and say in the commit which query plan you verified.
- Responses are JSON arrays of arrays (compact); Caddy already compresses.

- [ ] **Step 1:** Integration tests with seeded rows: window limits (400s), thinning to 60 s, kind filter, fields match live FIELDS, state-at-time includes/excludes by TTL and 24 h windows, fire cell aggregation at a past instant.
- [ ] **Step 2:** Run, fail. **Step 3:** Implement. **Step 4:** All Python checks.
- [ ] **Step 5:** Commit `feat(api): replay endpoints for the last 24 hours`.

### Task 7: Replay on the globe

**Files:**
- Create: `web/src/replay/ReplayController.ts`, `web/src/replay/ReplayController.test.ts`, `web/src/ui/Timeline.tsx`
- Modify: `web/src/pages/GlobePage.tsx`, `web/src/live/LiveClient.ts` (a way to pause the socket and clear/resync stores), `web/src/ui/ui.css`

**Interfaces:**
- Consumes: Task 6 endpoints; `KindStore` upsert/remove API; the `nowMs` function given to `MotionExtension` (replay passes the replay clock), `AircraftMotion`-style glide.
- `ReplayController`: `seek(atSec)` → clears all stores, loads `/api/replay/state?at=`, applies rows as a snapshot; `play(speed)` with speed ∈ {1, 10, 60}; a replay clock `nowSec()` advancing at `speed ×` wall time; prefetches the next 15-min `/api/replay/positions` slice per moving kind ahead of the clock and applies rows whose `t ≤ nowSec()` as upserts (in time order); removes entities whose last `t` is older than the kind's TTL relative to the replay clock; earthquakes and fires appear when the clock passes their time (they come from state snapshots taken every 15 min of replay time plus the quake/fire rows inside each slice: keep it simple and correct; fires may refresh at slice boundaries). Stops at "now" and hands back to live.
- `Timeline` (bottom-center bar): play/pause, speed buttons 1×/10×/60×, a scrubber over the last 24 h with hour ticks, the replay time in UTC, and a **LIVE** button (glows when live). Keyboard: space toggles play, Esc returns to live. Entering replay: pause the live socket, clear stores, seek. Leaving: clear stores, resume the socket (fresh snapshot). The header's "LIVE" dot turns to "REPLAY" with the time while replaying. Details panel works in replay from the store row (no live-only fetches for vessel destination is fine to keep).

- [ ] **Step 1:** Vitest first with a fake fetch and fake clock: seek loads state and fills stores; play at 60× applies slice rows in order as the clock passes them; entities expire by TTL; reaching now hands back to live; switching to live clears replay rows; prefetch requests the next slice before the clock reaches it.
- [ ] **Step 2:** Run, fail. **Step 3:** Implement + UI. **Step 4:** All web checks.
- [ ] **Step 5:** Commit `feat(web): 24-hour replay timeline`.

### Task 8: Status, docs, polish and production readiness

**Files:**
- Modify: `web/src/pages/StatusPage.tsx` + `statusModel.ts` (+ tests) for the five feeds (FIRMS and GDACS "bursty/rare" notes: FIRMS updates in satellite passes; GDACS "no active storms" is healthy), `tests/test_e2e_smoke.py` (new kinds present in snapshot fields), `README.md` (features, architecture diagram nodes, data attribution, numbers measured on the dev stack), `docs/data-sources.md` (Open Waters, FIRMS public CSV, GDACS: endpoints, terms, limits, why chosen), `docs/deploy.md` (anything new), `infra/docker-compose.prod.yml` (memory re-split if needed; collectors command), `.env.example` (nothing secret is needed — confirm)
- Verify the full local prod stack (`docs/deploy.md` "Running the prod stack locally") comes up healthy with all five feeds, then stop it.

- [ ] **Step 1:** Tests for status model changes. **Step 2:** Implement docs and status changes. **Step 3:** Full test suite + local prod stack check (all services healthy, `/api/status` lists 5 feeds, snapshot has 4 kinds).
- [ ] **Step 4:** Commit `docs+status: v2 feeds`.
