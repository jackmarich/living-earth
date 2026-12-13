# Living Earth v1 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ship v1 of Living Earth: live flights (adsb.fi community ADS-B feed) and earthquakes (USGS) on a smooth, polished 3D globe, with click details, a "right now" panel and a public status page, running unattended on one public HTTPS server.

**Architecture:** Python collectors convert each feed into one shared `Event` format and push to Redis Streams. A writer consumer group stores events in Postgres (TimescaleDB + PostGIS). A FastAPI process keeps live state in memory from the same streams, pushes batched changes over a WebSocket, and serves REST endpoints for details, stats and status. A React + MapLibre + deck.gl frontend predicts motion on the GPU between updates. Everything runs under Docker Compose behind Caddy on one VPS.

**Tech Stack:** Python 3.12 (httpx, redis-py asyncio, asyncpg, FastAPI, uvicorn, pytest, pytest-asyncio, fakeredis, respx), Redis 7, `timescale/timescaledb-ha:pg16` (includes PostGIS), React 18 + TypeScript + Vite, MapLibre GL JS v5 (globe projection), deck.gl v9.1+ (`@deck.gl/mapbox` `MapboxOverlay`, interleaved), Vitest, Docker Compose, Caddy, GitHub Actions.

**Spec:** `docs/specs/2026-12-12-living-earth-design.md` (relative to `2-living-earth/`). Read it before starting any task.

**Scope:** v1 only. Ships, fires, storms and replay (v2), anomalies and smart budgeting (v3) and the receiver (v4) get their own plans later. Don't build ahead, but don't block them: the `Event` format and the `positions` table already fit every kind.

## Global Constraints

- All paths below are relative to `2-living-earth/`, which becomes its own git repo in Task 1.
- Everything must fit one VPS with a 4 GB RAM target.
- Every timestamp is UTC and timezone-aware. Positions are WGS84 `lon`, `lat` in degrees.
- `Event` fields exactly as in the spec: `source`, `kind`, `entity_id`, `observed_at`, `received_at`, `lon`, `lat`, `alt_m`, `speed_ms`, `heading_deg`, `attrs`.
- Flights come from **adsb.fi open data** (OpenSky's terms forbid live-product use; see `docs/data-sources.md`). Public endpoint `https://opendata.adsb.fi/api/v3/lat/{lat}/lon/{lon}/dist/{dist}`, max 250 NM, **1 request/second** (send at most one every 1.1 s), no auth. Requests returning 400/401/403/404/429 count against the limit, so never send invalid ones. Terms: personal, non-commercial use; cite adsb.fi with a link to https://adsb.fi.
- USGS: poll "all earthquakes, past hour" GeoJSON every 60 s and upsert by event ID. Earthquakes are kept forever; the globe shows the last 24 h.
- Planes not seen for 15 minutes are removed from the live view (busy airspace refreshes every ~2–5 min, quiet airspace every ~30 min).
- Live updates: full snapshot on connect, then batched changes every 2 s; initial snapshot target under ~1 MB.
- Positions: TimescaleDB compression after 1 day, retention 7 days.
- Secrets (any API keys) live only in a server `.env`, never in the repo. `.env.example` lists names with empty values.
- Attribution for adsb.fi (with link) and USGS is always visible in the UI and listed in the README.
- Visual bar: dark, polished, "not a default map."
- No receiver code in v1. Nothing that would ever publish the author's location.
- Python dev setup uses `python3 -m venv .venv` + `pip install -e ".[dev]"` (uv isn't installed on this machine). Docker Desktop must be running for integration tests (`-m integration`).

## Review Focus

1. **adsb.fi aircraft with no position, `alt_baro: "ground"`, or missing `gs`/`track`.** Expect: no-position aircraft are skipped, ground aircraft are kept with `on_ground` true, and missing motion fields become `None`. Never a crash, and never a plane drawn at 0,0. Test in Task 5.
2. **A source is down for a long time, or returns garbage** (HTTP 5xx, timeout, HTML instead of JSON). Expect: the collector logs an `upstream` failure, backs off, keeps running, and the status page shows it. It never crashes the process or gets counted as our own gap. Test in Task 3.
3. **A plane crosses the antimeridian (±180°) or flies near a pole** between updates. Expect: predicted positions wrap correctly and the plane doesn't streak across the globe. Test in Task 9.
4. **The browser tab sleeps in the background and wakes up minutes later.** Expect: the client reconnects or resyncs from a fresh snapshot; planes don't fly off along stale predictions. Test in Task 10.
5. **USGS revises an earthquake's magnitude or location** after first reporting it. Expect: one row per quake, updated in place, and the globe updates the existing ring instead of adding a duplicate. Test in Task 6 (DB) and Task 7 (live state).

---

### Task 1: Repo scaffold and the shared `Event` format

**Files:**
- Create: `.gitignore`, `.env.example`, `pyproject.toml`, `README.md` (stub: one paragraph plus "see docs/specs")
- Create: `shared/__init__.py`, `shared/events.py`
- Test: `tests/test_events.py`

**Interfaces:**
- Produces:
  - `Kind = Literal["aircraft", "vessel", "earthquake", "fire", "storm"]`
  - `Source = Literal["opensky", "aisstream", "usgs", "firms", "nhc", "receiver"]`
  - `@dataclass(frozen=True) class Event` with the spec's fields. `alt_m`, `speed_ms`, `heading_deg` are `float | None`; `attrs: dict[str, Any]` defaults to empty.
  - `Event.to_fields(self) -> dict[str, str]`: flat string dict for Redis `XADD`. Datetimes as ISO 8601 with `+00:00`, `None` as `""`, `attrs` as compact JSON.
  - `Event.from_fields(fields: dict[bytes | str, bytes | str]) -> Event`: exact inverse.
  - `utcnow() -> datetime` (timezone-aware).

- [ ] **Step 1:** `git init` in `2-living-earth/`. Add `.gitignore` (`.venv/`, `__pycache__/`, `.env`, `node_modules/`, `dist/`). Add `.env.example` with `OPENSKY_CLIENT_ID=`, `OPENSKY_CLIENT_SECRET=`, `REDIS_URL=redis://redis:6379/0`, `DATABASE_URL=postgresql://living:living@db:5432/living`. Add `pyproject.toml` with packages `shared`, `collectors`, `writer`, `api` and a `dev` extra (pytest, pytest-asyncio, fakeredis, respx, ruff). Set pytest markers: `integration`.
- [ ] **Step 2: Write the failing tests** in `tests/test_events.py`:
  - `test_roundtrip_full`: an aircraft `Event` with every field set survives `from_fields(to_fields(e)) == e`.
  - `test_roundtrip_none_motion`: `alt_m=None, speed_ms=None, heading_deg=None` round-trips as `None`, not `0.0`.
  - `test_fields_are_strings`: every value of `to_fields()` is `str`.
  - `test_from_bytes`: `from_fields` accepts the `bytes` keys and values redis-py returns.
  - `test_naive_datetime_rejected`: constructing an `Event` with a naive datetime raises `ValueError` (validate in `__post_init__`).
- [ ] **Step 3:** Run `pytest tests/test_events.py -v`. Expected: FAIL (module missing).
- [ ] **Step 4:** Implement `shared/events.py`.
- [ ] **Step 5:** Run `pytest tests/test_events.py -v`. Expected: PASS.
- [ ] **Step 6:** Commit: `git add -A && git commit -m "scaffold repo and shared Event format"`

---

### Task 2: Week-one data terms check (gate for Task 5)

**Files:**
- Create: `docs/data-sources.md`

**Interfaces:**
- Produces: a decision recorded in `docs/data-sources.md`: which flight source v1 uses, plus the exact attribution text for each v1 source.

- [ ] **Step 1:** Read OpenSky's current terms of use and API docs, and the USGS earthquake feed's usage/credit guidance. For OpenSky, answer: may a free, non-commercial public website display its live data? What attribution is required? Note aisstream's terms too, for v2.
- [ ] **Step 2:** Write `docs/data-sources.md`. For each source: URL of the terms, the verdict (allowed / not allowed / unclear) with a short quote, required attribution text, limits, and auth method.
- [ ] **Step 3:** **Gate.** If OpenSky is "not allowed" or "unclear", stop and report to the author before Task 5. The fallback in the spec (adsb.lol / adsb.fi / airplanes.live) changes Task 5's parser, pacing and status fields. If "allowed", continue.
- [ ] **Step 4:** Commit: `git commit -m "record data source terms and attribution" -- docs/data-sources.md`

---

### Task 3: Collector runtime (stream publishing, polling loop, failure records)

**Files:**
- Create: `shared/streams.py`, `collectors/__init__.py`, `collectors/runtime.py`
- Create: `infra/docker-compose.dev.yml` (Redis 7 and `timescale/timescaledb-ha:pg16` with dev credentials, ports published to localhost)
- Test: `tests/test_streams.py`, `tests/test_runtime.py`

**Interfaces:**
- Consumes: `Event` (Task 1).
- Produces:
  - `stream_key(kind: Kind) -> str` → `"events:<kind>"`.
  - `FETCH_STREAM = "fetches"`.
  - `async def publish(redis, events: Sequence[Event]) -> int`: pipelined `XADD` with `maxlen=200_000, approximate=True`. Also `INCRBY stats:events_total` and `INCRBY stats:events_total:<source>`. Returns the count.
  - `@dataclass class FetchRecord`: `source: Source`, `at: datetime`, `ok: bool`, `cause: Literal["ok", "upstream", "internal"]`, `detail: str`, `n_events: int`, `duration_ms: int`, `lag_s: float | None` (median `received_at - observed_at` of the batch). Has `to_fields`/`from_fields` like `Event`.
  - `class UpstreamError(Exception)`: collectors raise it for anything that's the source's fault (HTTP ≥ 500, 429, timeout, connection error, non-JSON body, schema mismatch).
  - `async def run_polling(*, source: Source, fetch: Callable[[], Awaitable[list[Event]]], interval: Callable[[], float], redis, stop: asyncio.Event) -> None`: loop forever until `stop` is set. Call `fetch`, `publish` the events, then `XADD` a `FetchRecord` to `FETCH_STREAM` and `HSET health:<source>` with `last_ok_at`, `last_error_at`, `last_error`, `last_n_events`. `UpstreamError` → `cause="upstream"`; any other exception → `cause="internal"`. Neither kills the loop. After failures, back off exponentially (base = `interval()`, ×2 per consecutive failure, max 10 min). On success, sleep `interval()`.

- [ ] **Step 1: Write the failing tests** using `fakeredis.aioredis`:
  - `test_publish_writes_to_kind_stream`: 2 aircraft + 1 earthquake → `XLEN events:aircraft == 2`, `XLEN events:earthquake == 1`, `stats:events_total == 3`.
  - `test_polling_success_records_fetch`: a fetch returning 3 events → one `FetchRecord` with `ok=True, cause="ok", n_events=3`.
  - `test_upstream_error_recorded_and_loop_survives`: fetch raises `UpstreamError` then succeeds → two records, causes `["upstream", "ok"]`.
  - `test_internal_error_recorded_and_loop_survives`: fetch raises `KeyError` then succeeds → causes `["internal", "ok"]`.
  - `test_backoff_doubles_and_caps`: with a fake sleep, 5 consecutive failures at interval 60 sleep `[120, 240, 480, 600, 600]`. Make sleep injectable: `run_polling(..., sleep=asyncio.sleep)`.
  - `test_health_hash_updated`: after one success, `HGET health:usgs last_ok_at` is set.
- [ ] **Step 2:** Run `pytest tests/test_streams.py tests/test_runtime.py -v`. Expected: FAIL.
- [ ] **Step 3:** Implement `shared/streams.py` and `collectors/runtime.py`. Add `infra/docker-compose.dev.yml`.
- [ ] **Step 4:** Run the tests. Expected: PASS.
- [ ] **Step 5:** Commit: `git commit -m "collector runtime with stream publishing and failure records"`

---

### Task 4: USGS earthquake collector

**Files:**
- Create: `collectors/usgs.py`, `collectors/__main__.py` (runs collectors by name: `python -m collectors usgs opensky`)
- Create: `tests/fixtures/usgs_all_hour.json` (save a real response from `https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/all_hour.geojson`, trimmed to ~5 features, including one with `mag: null`)
- Test: `tests/test_usgs.py`

**Interfaces:**
- Consumes: `Event`, `UpstreamError`, `run_polling` (Tasks 1, 3).
- Produces:
  - `USGS_URL = "https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/all_hour.geojson"`, `USGS_INTERVAL_S = 60`.
  - `parse_usgs(doc: dict, received_at: datetime) -> list[Event]`: one `kind="earthquake"` event per feature. `entity_id = feature["id"]`. `observed_at` from `properties.time` (epoch ms). `lon, lat` from `geometry.coordinates[0:2]`. `attrs = {mag, place, depth_km (coordinates[2]), url, updated (ISO), magType}`. `alt_m`, `speed_ms`, `heading_deg` are `None`.
  - `async def fetch_usgs(client: httpx.AsyncClient) -> list[Event]`: GET with a 20 s timeout. Errors become `UpstreamError`.

- [ ] **Step 1: Write the failing tests:**
  - `test_parse_fixture_count`: the fixture yields one event per feature.
  - `test_parse_fields`: the first feature maps to the exact `entity_id`, `lon`, `lat`, `attrs["mag"]`, `attrs["depth_km"]` and `observed_at` from the fixture.
  - `test_null_mag_kept`: a feature with `mag: null` yields an event with `attrs["mag"] is None` (still shown, as a small ring).
  - `test_fetch_5xx_is_upstream` (respx): HTTP 503 → `UpstreamError`.
  - `test_fetch_html_is_upstream` (respx): 200 with an HTML body → `UpstreamError`.
- [ ] **Step 2:** Run `pytest tests/test_usgs.py -v`. Expected: FAIL.
- [ ] **Step 3:** Implement `collectors/usgs.py` and `collectors/__main__.py` (reads env, connects Redis, starts one `run_polling` per named collector, stops cleanly on SIGTERM).
- [ ] **Step 4:** Run the tests. Expected: PASS.
- [ ] **Step 5:** Commit: `git commit -m "USGS earthquake collector"`

---

### Task 5: adsb.fi flight collector with tile scheduler

_Rewritten 2026-12-12 after Task 2 found OpenSky's terms forbid live-product use. The design's fallback applies: adsb.fi open data. It has no public whole-world endpoint, so the collector tiles the globe into 250 NM circles and spends its 1 request/second on the busiest tiles first._

**Files:**
- Create: `collectors/tiles.py`, `collectors/adsbfi.py`
- Modify: `shared/events.py` (add `"adsbfi"` to `Source`), `collectors/__main__.py` (register `adsbfi`), `.env.example` (remove the `OPENSKY_*` lines)
- Create: `tests/fixtures/adsbfi_point.json` (make exactly **one** real request, e.g. `https://opendata.adsb.fi/api/v3/lat/51.47/lon/-0.45/dist/50`, then trim to ~6 aircraft, making sure the set includes one with `alt_baro: "ground"`, one without `lat`/`lon`, and one without `gs` or `track`; hand-edit to add any missing case)
- Test: `tests/test_tiles.py`, `tests/test_adsbfi.py`

**Interfaces:**
- Consumes: Tasks 1, 3.
- Produces:
  - `@dataclass(frozen=True) class Tile`: `id: str`, `lat: float`, `lon: float`.
  - `RADIUS_NM = 250`, `RADIUS_KM = 463.0`.
  - `make_tiles(lat_min=-60.0, lat_max=75.0) -> list[Tile]`: a hexagonal-style grid. Rows spaced `1.5 × RADIUS_KM` apart in latitude; within a row, centers spaced `√3 × RADIUS_KM` apart along the row's latitude circle, with alternate rows offset by half a spacing. Longitudes normalized to [-180, 180). Ids like `"r07c12"`.
  - `due_interval_s(count: int) -> float`: `count >= 50 → 120`, `10–49 → 300`, `1–9 → 600`, `0 → 1800`.
  - `class TileScheduler(tiles)`: `next_tile(now) -> Tile` returns the most overdue tile, i.e. the highest `(now - last_fetched) / due_interval_s(last_count)`. Never-fetched tiles come first; ties break by id. `record(tile_id, now, count) -> None`. `coverage(now) -> dict` → `{"tiles": int, "fetched_last_10min": int, "median_age_s": float}`.
  - `ADSBFI_URL = "https://opendata.adsb.fi/api/v3/lat/{lat:.4f}/lon/{lon:.4f}/dist/{dist}"`, `REQUEST_SPACING_S = 1.1`.
  - `parse_adsbfi(doc: dict, received_at: datetime) -> list[Event]`: reads the aircraft list (`ac`, or `aircraft` if that's what the real response uses; the fixture decides). Skips entries with no `lat`/`lon`. `source="adsbfi"`, `kind="aircraft"`, `entity_id = hex.lower()`. `observed_at = response time − seen_pos` (the response's `now` field; the fixture decides whether it's seconds or milliseconds; fall back to `received_at`). Feet to metres ×0.3048: `alt_m = alt_geom` if numeric, else `alt_baro` if numeric, else `0.0` when `alt_baro == "ground"`. Knots to m/s ×0.514444 for `speed_ms = gs`. `heading_deg = track`. `attrs = {callsign (flight, stripped), on_ground (bool), squawk, category, registration (r), type (t)}`, omitting missing keys.
  - `class LatestSeen`: `is_newer(e: Event) -> bool` remembers the newest `observed_at` per `entity_id` and returns False for duplicates from overlapping tiles. Prunes entries older than 1 h.
  - `async def fetch_tile(client, tile) -> list[Event]`: GET with a 20 s timeout and a generic User-Agent `living-earth/0.1 (portfolio project)`. Errors, 429, non-JSON and missing aircraft list → `UpstreamError`.
  - Collector wiring in `__main__.py`: one `run_polling(source="adsbfi", interval=lambda: REQUEST_SPACING_S, ...)` whose fetch picks `scheduler.next_tile(utcnow())`, fetches it, records the count, filters through `LatestSeen`, and writes `scheduler.coverage()` to Redis `HSET health:adsbfi tiles, fetched_last_10min, median_age_s`.

- [ ] **Step 1: Write the failing tests:**
  - `test_tiles_cover_sample`: for every integer lat in [-60, 75] and lon in [-180, 179], the haversine distance to the nearest tile center is ≤ `RADIUS_KM`.
  - `test_tile_count_reasonable`: `500 <= len(make_tiles()) <= 1200`.
  - `test_tile_lons_normalized`: every `-180 <= lon < 180`.
  - `test_due_intervals`: 0→1800, 1→600, 9→600, 10→300, 49→300, 50→120.
  - `test_never_fetched_first`.
  - `test_busy_before_quiet`: two tiles both fetched 600 s ago with counts 80 and 0 → the busy one is next.
  - `test_coverage_counts`.
  - `test_parse_units`: a fixture aircraft's `alt_geom` (ft) → `alt_m` within 0.5 m of ft × 0.3048; `gs` (kt) → `speed_ms` within 0.01 of kt × 0.514444; `heading_deg == track`.
  - `test_parse_ground`: `alt_baro: "ground"` → `attrs["on_ground"] is True`, `alt_m == 0.0`.
  - `test_parse_skips_no_position`.
  - `test_parse_missing_motion_is_none`: no `gs`/`track` → `speed_ms is None`, `heading_deg is None`.
  - `test_parse_observed_at_uses_seen_pos`.
  - `test_latest_seen_drops_duplicate`: same hex with the same or older `observed_at` → False; newer → True.
  - `test_fetch_429_is_upstream`, `test_fetch_html_is_upstream` (respx).
- [ ] **Step 2:** Run `.venv/bin/pytest tests/test_tiles.py tests/test_adsbfi.py -v`. Expected: FAIL.
- [ ] **Step 3:** Implement `collectors/tiles.py` and `collectors/adsbfi.py`, register in `__main__.py`, add the `Source` value, and clean `.env.example`.
- [ ] **Step 4:** Run the tests. Expected: PASS.
- [ ] **Step 5: Live check (one short run):** run `python -m collectors adsbfi` against a local Redis for 30 seconds. Expected: about 27 fetches at 1.1 s spacing, no 429s, events in `events:aircraft`. Stop it after that; don't leave it running.
- [ ] **Step 6:** Commit: `git commit -m "adsb.fi flight collector with tile scheduler"`

---

### Task 6: Database schema and the writer

**Files:**
- Create: `infra/db/migrations/001_init.sql`, `writer/__init__.py`, `writer/migrate.py`, `writer/main.py`, `writer/store.py`
- Test: `tests/test_writer_integration.py` (marked `integration`, uses `infra/docker-compose.dev.yml`)

**Interfaces:**
- Consumes: `Event`, `FetchRecord`, `stream_key`, `FETCH_STREAM` (Tasks 1, 3).
- Produces (SQL in `001_init.sql`):
  - Extensions `timescaledb`, `postgis`.
  - `positions(kind text, source text, entity_id text, observed_at timestamptz, received_at timestamptz, geom geography(Point,4326), alt_m real, speed_ms real, heading_deg real, attrs jsonb)`. Hypertable on `observed_at` with 1-day chunks. Index `(kind, entity_id, observed_at DESC)`. Compression segmented by `kind, entity_id`, policy after 1 day. Retention policy 7 days.
  - `earthquakes(id text primary key, observed_at timestamptz, updated_at timestamptz, geom geography(Point,4326), mag real, mag_type text, depth_km real, place text, url text, received_at timestamptz)`. Kept forever.
  - `fetches(source text, at timestamptz, ok bool, cause text, detail text, n_events int, duration_ms int, lag_s real)`. Hypertable on `at`, retention 30 days.
  - `schema_migrations(version text primary key, applied_at timestamptz)`.
- Produces (Python):
  - `writer/migrate.py`: `async def migrate(conn) -> list[str]` applies unapplied `infra/db/migrations/*.sql` in filename order, each in a transaction, and returns the versions applied.
  - `writer/store.py`: `async def store_events(conn, events: list[Event]) -> None` (aircraft → `positions` via `COPY`; earthquakes → `earthquakes` upsert `ON CONFLICT (id) DO UPDATE` only when the incoming `updated` is newer) and `async def store_fetches(conn, records: list[FetchRecord]) -> None`.
  - `writer/main.py`: consumer group `writer` on `events:aircraft`, `events:earthquake` and `fetches`. Reads up to 5,000 entries or 1 s, stores, then `XACK`s only after the DB commit. On startup it first claims its own pending entries (so a crash never loses data). Runs `migrate` on start.

- [ ] **Step 1: Write the failing integration tests** (start Docker Desktop first, then `docker compose -f infra/docker-compose.dev.yml up -d`):
  - `test_migrate_idempotent`: running `migrate` twice applies `["001_init"]`, then `[]`.
  - `test_store_aircraft_rows`: 3 aircraft events → 3 rows in `positions` with correct `ST_X/ST_Y`.
  - `test_earthquake_upsert_updates_in_place`: the same `id` with a newer `updated` and new `mag` leaves 1 row with the new `mag`.
  - `test_earthquake_older_update_ignored`: an older `updated` doesn't overwrite.
  - `test_writer_acks_after_commit`: publish 10 events, run one writer iteration → 10 rows and 0 pending in the group.
  - `test_writer_recovers_pending`: read without ack (simulated crash), restart the writer → rows stored once, pending is 0.
- [ ] **Step 2:** Run `pytest -m integration tests/test_writer_integration.py -v`. Expected: FAIL.
- [ ] **Step 3:** Implement the migration, `migrate.py`, `store.py` and `main.py`.
- [ ] **Step 4:** Run the tests. Expected: PASS.
- [ ] **Step 5:** Commit: `git commit -m "schema, migrations and stream writer"`

---

### Task 7: API live state and WebSocket

**Files:**
- Create: `api/__init__.py`, `api/live_state.py`, `api/ws.py`, `api/main.py` (FastAPI app; starts a background task that tails `events:aircraft` and `events:earthquake` with plain `XREAD` from `$`, not a consumer group, so every API instance sees everything)
- Test: `tests/test_live_state.py`, `tests/test_ws.py`

**Interfaces:**
- Consumes: `Event`, `stream_key` (Tasks 1, 3).
- Produces:
  - Wire field order, exported as `FIELDS = {"aircraft": ["id","lon","lat","alt_m","speed_ms","heading_deg","t","callsign","on_ground"], "earthquake": ["id","lon","lat","mag","depth_km","t","place"]}`. `t` is epoch seconds of `observed_at`, a float.
  - `class LiveState`: `apply(e: Event) -> None` (ignores events older than what's held for that entity); `expire(now: datetime) -> None` (aircraft unseen > 900 s, earthquakes older than 24 h); `snapshot(kinds: set[str]) -> dict` → `{"t": "snapshot", "server_time": float, "layers": {kind: {"fields": [...], "rows": [[...]]}}}`; `drain_changes() -> dict` → `{"t": "delta", "server_time": float, "layers": {kind: {"upsert": rows, "remove": [ids]}}}`; `counts() -> dict[str, int]`.
  - WebSocket `GET /ws`: on connect, wait up to 1 s for `{"t": "layers", "kinds": [...]}` (default: all), send `snapshot`, then every 2 s send the delta filtered to the client's kinds. Skip empty deltas, but send `{"t": "ping", "server_time": ...}` every 15 s. The client may send `{"t": "layers", ...}` or `{"t": "resync"}` at any time; both trigger a fresh snapshot. Enable permessage-deflate (uvicorn `--ws websockets`).

- [ ] **Step 1: Write the failing tests:**
  - `test_apply_newer_replaces_older`, `test_apply_older_ignored`.
  - `test_expire_aircraft_after_900s`: seen at T, `expire(T+901s)` → removed, and the id appears in the next delta's `remove`.
  - `test_earthquake_revision_updates_not_duplicates`: same id, new mag → 1 row in snapshot with the new mag, appears in the delta's `upsert`.
  - `test_snapshot_filtered_by_kinds`: `snapshot({"earthquake"})` has no `aircraft` key.
  - `test_snapshot_size_10k`: 10,000 synthetic aircraft → `len(json.dumps(snapshot).encode())` gzip-compressed is under 1,000,000 bytes. If it fails, round lon/lat to 4 decimals and other floats to 1, and record the measured size in the test.
  - `test_ws_snapshot_then_delta` (FastAPI `TestClient`): connect, send layers, receive a `snapshot`, apply one event, receive a `delta` containing it.
  - `test_ws_resync_sends_snapshot`.
- [ ] **Step 2:** Run `pytest tests/test_live_state.py tests/test_ws.py -v`. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the tests. Expected: PASS.
- [ ] **Step 5:** Commit: `git commit -m "live state and WebSocket updates"`

---

### Task 8: REST endpoints: details, right-now stats, status

**Files:**
- Create: `api/routes.py`, `api/regions.geojson` (5–8 named ocean/continent polygons, e.g. North Atlantic, North Pacific, Europe, North America; the builder picks the source, e.g. Natural Earth simplified, and credits it in the README), `api/stats.py`, `api/status.py`
- Test: `tests/test_api_integration.py` (marked `integration`)

**Interfaces:**
- Consumes: `LiveState` (Task 7), DB tables (Task 6), Redis `health:*` (including `health:adsbfi` coverage fields from Task 5) and `stats:*` keys (Tasks 3, 5).
- Produces:
  - `GET /api/entity/aircraft/{icao24}` → the live state row as an object plus `track`: the last 30 min of `[lon, lat, t]` from `positions`. 404 if unknown.
  - `GET /api/entity/earthquake/{id}` → the `earthquakes` row as an object. 404 if unknown.
  - `GET /api/stats/now` → `{"aircraft": int, "earthquakes_24h": int, "largest_quake_24h": {id, mag, place, t} | null, "regions": [{"name", "aircraft"}]}`. Region counts come from live state positions tested against `regions.geojson` with shapely, cached 10 s (no DB hit on the hot path).
  - `GET /api/status` → `{"uptime_s", "events_total", "events_total_by_source", "db_size_bytes", "flight_coverage": {"tiles", "fetched_last_10min", "median_age_s"}, "feeds": [{"source", "last_ok_at", "events_per_min" (last 10 min), "median_lag_s" (last 10 min), "errors_24h": {"upstream": int, "internal": int}}]}` from `fetches` and Redis.
  - `GET /api/healthz` → `200 {"ok": true}` only if Redis and Postgres answer within 2 s (for the uptime checker).

- [ ] **Step 1: Write the failing integration tests:**
  - `test_entity_aircraft_with_track`: seed positions → the response has `track` ordered by time.
  - `test_entity_404`.
  - `test_stats_now_largest_quake`: seed 3 quakes in 24 h and 1 older → `largest_quake_24h` is the largest of the 3.
  - `test_status_separates_upstream_and_internal`: seed `fetches` with 2 upstream and 1 internal failure → `errors_24h == {"upstream": 2, "internal": 1}`.
  - `test_healthz_ok`.
- [ ] **Step 2:** Run `pytest -m integration tests/test_api_integration.py -v`. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the tests. Expected: PASS.
- [ ] **Step 5:** Commit: `git commit -m "details, stats and status endpoints"`

---

### Task 9: Frontend scaffold, globe and GPU motion prediction

**Files:**
- Create: `web/` (Vite React TS template), `web/src/motion/predict.ts`, `web/src/motion/MotionExtension.ts`, `web/src/map/Globe.tsx`, `web/src/map/style.json` (custom dark style)
- Test: `web/src/motion/predict.test.ts`, `web/src/dev/synthetic.ts` (10,000 synthetic planes for the perf check)

**Interfaces:**
- Produces:
  - `predict(p: {lon: number, lat: number, speedMs: number | null, headingDeg: number | null}, dtSec: number): [lon, lat]`: great-circle destination point from heading and distance `speedMs * dtSec`. Returns the input unchanged if speed or heading is null, or speed < 1. Longitude normalized to [-180, 180). This is the reference implementation the shader must match.
  - `glide(from: [lon, lat], to: [lon, lat], u: number): [lon, lat]`: blend for `u` in [0, 1], taking the short way around the antimeridian. Glide duration constant `GLIDE_MS = 2000`.
  - `MotionExtension`: a deck.gl `LayerExtension` for `IconLayer`/`ScatterplotLayer`. Per-instance attributes: last real position, the previous predicted position at the moment of update (glide start), speed, heading and update time. Uniform: current time. The vertex shader computes the predicted position with the same math as `predict`, glides from the previous predicted position over `GLIDE_MS`, and wraps longitude.
  - `<Globe>`: MapLibre v5 map with `projection: "globe"`, the dark style and a slow auto-rotate (~3°/s) that stops permanently on the first user interaction. deck.gl attached via `MapboxOverlay({interleaved: true})`.

- [ ] **Step 1: Write the failing tests** (Vitest) in `predict.test.ts`:
  - `predict_east_along_equator`: 0,0 heading 90 at 250 m/s for 3,600 s → lon ≈ 8.08, lat ≈ 0 (±0.01).
  - `predict_stationary`: speed 0 → unchanged. `predict_null_heading` → unchanged.
  - `predict_crosses_antimeridian`: lon 179.9, heading 90, 250 m/s, 120 s → lon in [-180, -179.5], not > 180.
  - `predict_near_pole`: lat 89.9, heading 0, 250 m/s, 120 s → `lat <= 90`, no NaN.
  - `glide_short_way`: `glide([179, 0], [-179, 0], 0.5)` → lon ≈ ±180, not 0.
- [ ] **Step 2:** Run `cd web && npx vitest run`. Expected: FAIL.
- [ ] **Step 3:** Implement `predict.ts`, `MotionExtension.ts`, `Globe.tsx` and the dark style.
- [ ] **Step 4:** Run `npx vitest run`. Expected: PASS.
- [ ] **Step 5: Shader parity check:** in dev mode, render the synthetic planes with the extension and, for 20 random planes, compare the shader position (read back via deck.gl `project`/picking, or by temporarily rendering a CPU-positioned marker on top) against `predict()` after 60 s. They should overlap visually at zoom 6. Note the result in the commit message.
- [ ] **Step 6: Performance check:** `npm run dev`, load 10,000 synthetic moving planes, and record 10 s in Chrome DevTools Performance with 4× CPU throttling. Expected: steady ~60 fps, never below 30. If it misses, lighten the visuals before touching anything else.
- [ ] **Step 7:** Commit: `git commit -m "globe with GPU motion prediction"`

---

### Task 10: Live data client

**Files:**
- Create: `web/src/live/protocol.ts` (types mirroring Task 7's messages and `FIELDS`), `web/src/live/LiveClient.ts`, `web/src/live/useLive.ts`
- Test: `web/src/live/LiveClient.test.ts`

**Interfaces:**
- Consumes: the WebSocket protocol from Task 7.
- Produces:
  - `class LiveClient`: connects to `/ws`, sends `layers`, applies `snapshot`/`delta` into typed arrays per kind (stable index per entity id so deck.gl attributes update in place), and exposes `subscribe(cb)`. Reconnects with backoff (1, 2, 4… max 30 s) and sends `layers` again on reconnect. On `visibilitychange` to visible after more than 30 s hidden, or when no message arrives for 40 s, it sends `{"t": "resync"}` (or reconnects) and replaces state from the fresh snapshot. Keeps `serverOffsetMs` from `server_time` so prediction uses server time, not a skewed local clock.
  - `useLive(kinds)`: a React hook returning the latest arrays, the connection state (`"live" | "reconnecting"`) and `lastUpdate`.

- [ ] **Step 1: Write the failing tests** with a mock WebSocket:
  - `applies_snapshot_then_delta_upsert_and_remove`.
  - `resyncs_after_hidden_over_30s`: simulate hidden 31 s → visible → a `resync` message is sent and state is replaced, not merged.
  - `resyncs_on_40s_silence`.
  - `reconnect_backoff_caps_at_30s`.
- [ ] **Step 2:** Run `npx vitest run src/live`. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the tests. Expected: PASS.
- [ ] **Step 5:** Commit: `git commit -m "live data client with resync"`

---

### Task 11: Layers, panels, status page and visual polish

**Files:**
- Create: `web/src/layers/aircraftLayer.ts`, `web/src/layers/quakeLayer.ts`, `web/src/ui/LayersPanel.tsx`, `web/src/ui/RightNowPanel.tsx`, `web/src/ui/DetailsPanel.tsx`, `web/src/ui/Header.tsx`, `web/src/ui/Attribution.tsx`, `web/src/pages/StatusPage.tsx`, `web/src/App.tsx` (routes `/` and `/status`)
- Test: `web/src/layers/colors.test.ts`

**Interfaces:**
- Consumes: `useLive` (Task 10), `MotionExtension` (Task 9), `/api/entity`, `/api/stats/now` and `/api/status` (Task 8).
- Produces:
  - `altitudeColor(altM: number | null): [r, g, b]`: a continuous ramp from low to high altitude. Ground and null get a dim neutral.
  - `depthColor(depthKm: number | null): [r, g, b]`, `magRadiusPx(mag: number | null): number` (null → smallest size).
  - Aircraft: small arrow icons rotated by heading, colored by `altitudeColor`, using `MotionExtension`.
  - Earthquakes: rings sized by `magRadiusPx`, colored by `depthColor`. Quakes under 1 h old pulse (time uniform); older ones fade toward 30% opacity at 24 h.
  - Layer toggles for Flights and Earthquakes (others shown as "coming soon", disabled). Toggling sends `layers` so hidden data isn't streamed.
  - Click a plane or quake → `DetailsPanel` loads `/api/entity/...`. For planes, draw the 30-min `track` as a faint line.
  - `RightNowPanel` polls `/api/stats/now` every 10 s. `Header` shows `● LIVE` / `reconnecting` and UTC time. `Attribution` uses the exact text from `docs/data-sources.md`.
  - `/status`: renders `/api/status`, refreshing every 10 s. Upstream and internal errors are shown in separate columns.

- [ ] **Step 1: Write the failing tests:** `altitudeColor(null)` and `altitudeColor(0)` return the neutral color; `altitudeColor(12000) !== altitudeColor(1000)`; `magRadiusPx(null) === magRadiusPx(0)`; `magRadiusPx(7) > magRadiusPx(4)`.
- [ ] **Step 2:** Run `npx vitest run src/layers`. Expected: FAIL.
- [ ] **Step 3:** Implement the layers, panels and status page. Match the layout sketch in the spec's "What someone sees."
- [ ] **Step 4:** Run `npx vitest run`. Expected: PASS.
- [ ] **Step 5: Visual check:** run the full dev stack (`docker compose -f infra/docker-compose.dev.yml up`, collectors, writer, api, `npm run dev`). Screenshot the globe zoomed out, zoomed into Europe, with a plane's details open, and `/status`. Check against the anti-goals: no teleporting, not a default-looking map, attribution visible. Fix what fails.
- [ ] **Step 6:** Commit: `git commit -m "layers, panels, status page"`

---

### Task 12: Production deploy

**Author actions needed first** (the implementer asks the author and waits; it doesn't do these itself): rent the VPS (Hetzner CX22 or similar, ~4 GB RAM, Ubuntu 24.04), buy a domain or choose a subdomain, add the server's SSH key and host as GitHub Actions secrets, and sign up for an uptime checker (e.g. UptimeRobot, free).

**Files:**
- Create: `collectors/Dockerfile`, `writer/Dockerfile`, `api/Dockerfile` (one shared Python image is fine: `infra/python.Dockerfile` with different commands), `web/Dockerfile` (build static files, served by Caddy), `infra/docker-compose.prod.yml`, `infra/Caddyfile`, `infra/backup.sh`, `.github/workflows/deploy.yml`, `.github/workflows/test.yml`

**Interfaces:**
- Produces:
  - Compose services: `redis` (AOF on, `maxmemory 512mb`), `db`, `writer`, `collectors` (`python -m collectors usgs adsbfi`), `api` (uvicorn, 1 worker), `caddy` (serves `web/dist`, proxies `/api` and `/ws` to `api`, automatic HTTPS). All use `restart: unless-stopped`, with memory limits adding up to under 3.5 GB.
  - `test.yml`: on every push, run `pytest` (unit), `pytest -m integration` against service containers, and `npx vitest run`.
  - `deploy.yml`: on push to `main` after tests pass, SSH to the server, `git pull`, `docker compose -f infra/docker-compose.prod.yml up -d --build`.
  - `backup.sh`: nightly cron `pg_dump` of `earthquakes` and `fetches` only, keep 14 days locally.

- [ ] **Step 1:** Write the Dockerfiles, compose file and Caddyfile. Run `docker compose -f infra/docker-compose.prod.yml up --build` locally with `localhost` in the Caddyfile. Expected: the site loads at https://localhost, live planes appear, and `/api/healthz` is 200.
- [ ] **Step 2:** Write both workflows. Push. Expected: `test.yml` is green on GitHub.
- [ ] **Step 3:** After the author's setup, deploy. Expected: the public URL loads over HTTPS with live data, and `/status` shows both feeds as OK.
- [ ] **Step 4:** Install the backup cron and run it once. Expected: a dump file exists and restores into a scratch database.
- [ ] **Step 5:** Point the uptime checker at `/api/healthz` and `/` with email alerts to the author.
- [ ] **Step 6:** Commit: `git commit -m "production deploy, CI, backups"`

---

### Task 13: End-to-end smoke test and 7-day sign-off

**Files:**
- Create: `tests/test_e2e_smoke.py` (marked `integration`), `scripts/gap_report.py`
- Modify: `README.md` (full version: what it is, screenshot, architecture diagram, real numbers from `/api/status`, data attribution, how to run locally)
- Modify: `../ROADMAP.md` (status and progress log)

**Interfaces:**
- Consumes: everything above.
- Produces:
  - `scripts/gap_report.py --since <ISO> --until <ISO>`: from the `fetches` table, for each feed, list every gap over 10 min between successful fetches and label it `upstream` (all failures in the gap were upstream), `internal` (any internal failure, or no fetch records at all, meaning our process was down) or `mixed`. Exit code 1 if any `internal` or `mixed` gap exists.

- [ ] **Step 1: Write the failing smoke test:** with the dev compose stack, run the USGS and adsb.fi collectors against respx-served fixtures, plus the writer and the api. Assert rows land in `positions` and `earthquakes`, and that a WebSocket client receives a snapshot containing the fixture aircraft and quakes within 10 s.
- [ ] **Step 2:** Write the failing `gap_report` tests (in the same file): seeded fetches with an 11-min upstream-only gap → labeled `upstream`, exit 0; a 12-min gap with no records → `internal`, exit 1.
- [ ] **Step 3:** Run `pytest -m integration tests/test_e2e_smoke.py -v`. Expected: FAIL. Implement `gap_report.py`. Run again. Expected: PASS.
- [ ] **Step 4:** Commit: `git commit -m "e2e smoke test and gap report"`
- [ ] **Step 5: 7-day soak.** Leave production running untouched for 7 days. Then run `scripts/gap_report.py` for the window on the server. Expected: exit 0. If not, fix the cause and restart the 7 days.
- [ ] **Step 6:** Write the full README with the real numbers. Update `../ROADMAP.md`: Living Earth status "v1 shipped", plus a dated progress-log entry (what got built, what was learned, what carries into v2). Commit.

---

## Self-review notes

- **Spec coverage (v1):** flights (T5), earthquakes (T4), common format (T1), queue and writer (T3, T6), live state and WS (T7), smooth motion on the GPU (T9), compact encoding < 1 MB (T7), click details (T8, T11), right-now panel with regions (T8, T11), status page with upstream vs internal (T3, T8, T11), attribution (T2, T11), terms check in week one with fallback gate (T2), hosting, restarts, deploys, monitoring, backups, secrets (T12), tests: parsers on fixtures (T4, T5), motion unit tests (T9), e2e smoke (T13), 7-day sign-off with blame (T13), performance target (T9). Ships, fires, storms, replay, anomalies, smart budgeting and the receiver are out of scope for v1 by design.
- **Review Focus coverage:** null fields (T5 tests), long outages and garbage (T3, T4 tests), antimeridian and poles (T9 tests), sleeping tabs (T10 tests), quake revisions (T6, T7 tests).
