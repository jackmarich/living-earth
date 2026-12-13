# Living Earth v3 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Detect unusual activity (emergency squawks, circling aircraft, ships going dark, port congestion), show it on the globe and in an "Unusual right now" list, and add an honest "About the data" page at `/data`.

**Architecture:** A new `analytics` container (`python -m analytics`) runs four detectors on their own intervals. Each detector is one SQL query (asyncpg, window functions in Postgres) over the recent `positions` rows, returning "hits" that an episode reconciler turns into rows of a new `anomalies` table (migration 005). Detector health goes to a Redis hash, the same way collectors report feed health. The API serves `anomalies` and `port_counts` over REST with a short cache, never touching analytics directly. The web polls every 30 s and draws pulsing rings, a list, detail sections and a port body. `/data` is a lazy, MapLibre-free page like `/status`.

**Tech Stack:** Python 3.12 (asyncio, asyncpg, redis-py, FastAPI), TimescaleDB/PostGIS (geography distances), React + TS + Vite, deck.gl 9, Vitest, pytest.

**Spec:** `docs/specs/2026-12-12-living-earth-design.md`, section "Analytics and anomalies (v3)"; v3 milestone: "Anomalies appear on the globe and in the list". The thresholds and service design below were fixed with the author on 2026-12-13 and override the spec where they differ (for example "circling" is path length vs. spread, not summed heading change). Also read `docs/v2-decisions.md` and `docs/data-sources.md`.

## Global Constraints

- Branch `living-earth-v3`. Never push. Commits end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- No personal data in files (the name "Jack Marich" is OK). Secrets only in the server `.env`; v3 adds none.
- Memory: compose `mem_limit`s total ≤ **3,648 MB**. Today 3,456 MB + analytics **192m** = 3,648 MB exactly, so no other limit changes.
- The API's single uvicorn worker must never block on analytics: the API only reads `anomalies` / `port_counts` (through `Db.fetch`, 3 s timeout) and the `health:analytics` Redis hash (2 s timeout), behind a cache. No new WebSocket message kind.
- Detectors put the heavy work in SQL. Every detector query takes the evaluation time as parameter `$1` (`now`) and never calls `now()` in SQL, so tests can pin time. Distances use PostGIS **geography** (`positions.geom` is already `geography(Point,4326)`): `ST_Distance(a, b, false)` / `ST_DWithin(a, b, metres)`. Never cast to `geometry` for distance.
- All thresholds are named constants in `analytics/config.py` (one place); the web data page mirrors them in `web/src/pages/dataFacts.ts`, and a Python test keeps the two in sync.
- Units: `positions.alt_m` metres (1,500 ft = **457.2 m**), `positions.speed_ms` m/s (1 kn = **0.514444 m/s**; 3 kn = 1.5433 m/s; 0.5 kn = 0.2572 m/s).
- Python style: `.venv/bin/ruff check` and `.venv/bin/ruff format --check` on changed files. Web is hand-formatted (single quotes, no semicolons, ~120 cols): do **not** run prettier with defaults on existing files.
- Test commands: unit `.venv/bin/pytest -q`; integration `DB_PORT=5433 DATABASE_URL=postgresql://living:living@localhost:5433/living .venv/bin/pytest -q -m integration` (dev DB from `infra/docker-compose.dev.yml`); web `cd web && npx vitest run && npx tsc -b && npm run lint && npm run build`.
- Python unit tests use fakes (`fakeredis`, fake connections/clocks). Integration tests seed synthetic rows into a throwaway database exactly like `tests/test_replay_integration.py` (`db_url` fixture: `CREATE DATABASE living_test_<hex>`, `migrate`, drop `WITH (FORCE)`; `store_events` for positions).
- Measured on prod 2026-12-13 (shapes the thresholds and the copy): aircraft median sample gap ~144 s (p25 62 s, p90 202 s; only 3,446 of 21,866 aircraft have a median gap ≤ 120 s), ~300k aircraft rows/hour; squawk in `positions.attrs->>'squawk'` (one 7600 and two 7700 in 6 h); vessels median gap ~360 s (stored at most once per 300 s); vessel history began 2026-12-13 22:30 UTC; positions retained 7 days, compressed after 1 day.

## Review Focus

1. **Antimeridian and poles.** A circle flown across 180° or near 86° N must give the true path and radius (geography math), and a dark ship at 179.95° must count neighbours at -179.95°. Tests: Task 2 `test_circling_antimeridian`, `test_circling_near_pole`; Task 4 `test_dark_ship_neighbours_across_antimeridian`.
2. **Aircraft with null `alt_m`.** All-null altitude must stay quiet (unknown is not "airborne"); a few nulls must not drag the median. Tests: Task 2 `test_circling_null_altitude_quiet`, `test_circling_some_null_altitudes_fires`.
3. **A detector query slowing ingest on 2 vCPU.** Detectors run one at a time on a one-connection pool with `statement_timeout`; the dark-ship query is checked with `EXPLAIN ANALYZE` at production volume. Tests: Task 1 `test_detectors_never_overlap`, `test_statement_timeout_set`; Task 4 Step 6 (plan check).
4. **Episode id stability across restarts.** The id is decided once, when the episode opens, and found again in the DB afterwards, so a restarted process keeps the same id. Tests: Task 1 `test_reconcile_same_id_after_restart`, `test_reconcile_reopens_recent`.
5. **Analytics down → stale, not "no anomalies".** If the detectors have stopped, the API must say `stale: true`, and the UI must show "Detection paused" and "—", not "none". Tests: Task 5 `test_anomalies_stale_when_detectors_old`, `test_anomalies_stale_unknown_when_redis_down`; Task 6 `unusualCountText` and `unusualStatusText` cases.

---

### Task 1: Analytics service skeleton, migration 005, episodes, emergency detector, compose

**Files:**
- Create: `analytics/__init__.py`, `analytics/__main__.py`, `analytics/main.py`, `analytics/config.py`, `analytics/detector.py`, `analytics/episodes.py`, `analytics/health.py`, `analytics/emergency.py`, `infra/db/migrations/005_anomalies.sql`
- Create tests: `tests/test_analytics_runtime.py` (unit), `tests/test_analytics_emergency.py` (unit), `tests/test_analytics_integration.py` (integration; later tasks add to it), `tests/test_compose_memory.py`
- Modify: `pyproject.toml` (`packages` += `"analytics"`), `infra/python.Dockerfile` (`COPY analytics ./analytics`), `infra/docker-compose.prod.yml` (new service), `infra/backup.sh` (`--table=anomalies`), `tests/test_writer_migrate.py` (only if it pins the latest migration)

**Interfaces:**
- Produces, `analytics/config.py` (every threshold of every detector; Tasks 2–4 add theirs here):
  `EMERGENCY_INTERVAL_S = 60.0`, `EMERGENCY_WINDOW_S = 600`, `EMERGENCY_CODES = {"7500": "Unlawful interference (hijack code)", "7600": "Radio failure", "7700": "General emergency"}`, `END_GRACE_FRACTION = 0.5`, `REOPEN_INTERVALS = 2`, `STATEMENT_TIMEOUT_S = {"emergency": 10, "circling": 30, "dark_ship": 60, "port_congestion": 30}`.
- Produces, `analytics/detector.py`:
  ```python
  AnomalyType = Literal["emergency", "circling", "dark_ship", "port_congestion"]
  @dataclass(frozen=True)
  class Hit:
      subject: str              # ICAO hex / MMSI / UN/LOCODE; never contains ':'
      entity_kind: Literal["aircraft", "vessel", "port"]
      entity_id: str | None     # None for ports
      label: str
      started_at: datetime      # used only when a new episode opens
      lon: float
      lat: float
      details: dict[str, Any]
  @dataclass(frozen=True)
  class Detector:
      type: AnomalyType
      interval_s: float
      detect: Callable[[Any, datetime], Awaitable[list[Hit]]]   # (asyncpg conn, now)
  ```
- Produces, `analytics/episodes.py`:
  `episode_id(type: str, subject: str, started_at: datetime) -> str` returning `f"{type}:{subject}:{int(started_at.timestamp())}"`;
  `async def reconcile(conn, type: str, hits: list[Hit], now: datetime, interval_s: float) -> Reconciled` with `Reconciled(opened: int, updated: int, reopened: int, ended: int)`. Rules, in one transaction:
  1. a hit whose subject has an active row (`ended_at IS NULL`) updates `label, updated_at = now, lon, lat, details` (id and `started_at` never change);
  2. a hit with no active row but an ended row of the same type and subject with `ended_at > now - REOPEN_INTERVALS * interval` is reopened (`ended_at = NULL`, fields updated as in 1);
  3. otherwise insert a new row with `id = episode_id(type, subject, hit.started_at)` and `started_at = hit.started_at` (`ON CONFLICT (id) DO UPDATE` as in 1);
  4. active rows of this type with no hit and `updated_at < now - END_GRACE_FRACTION * interval` get `ended_at = now` ("stopped holding for one full detector cycle").
  The subject of a stored row is `split_part(id, ':', 2)`, so ports need no `entity_id`.
- Produces, `analytics/health.py`: `async def record(redis, type: str, *, ok: bool, now: datetime, interval_s: float, n: int = 0, duration_ms: int = 0, error: str = "") -> None` writing hash `health:analytics` fields `"{type}.interval_s"`, `"{type}.duration_ms"`, and on success `"{type}.last_ok_at"` (ISO) and `"{type}.last_n"`; on failure `"{type}.last_error_at"`, `"{type}.last_error"`. Redis errors are logged and swallowed.
- Produces, `analytics/main.py`: `DETECTORS: list[Detector]` (Task 1: emergency only; Tasks 2–4 append), `async def run_detector(det, pool, redis, lock, stop, *, sleep=asyncio.sleep, clock=time.monotonic, utcnow=...) -> None` (fixed-rate start to start, like `collectors/runtime.run_polling`; on error log, `record(ok=False)`, wait one interval; never raises), `async def main() -> None` (asyncpg pool `min_size=0, max_size=1`, `connect(redis_url)`, one task per detector plus `heartbeat_loop`, SIGTERM/SIGINT set `stop`). Each run: under the shared `asyncio.Lock`, acquire the connection, open a transaction, `SET LOCAL statement_timeout = '<STATEMENT_TIMEOUT_S[type]>s'`, `SET LOCAL application_name = 'analytics'`, `now = utcnow()`, `hits = await det.detect(conn, now)`, `await reconcile(...)`, commit, then `record(ok=True, n=len(hits))`.
- Produces, `analytics/emergency.py`: `EMERGENCY = Detector("emergency", EMERGENCY_INTERVAL_S, detect_emergency)`; `emergency_hit(row) -> Hit` (pure); label `f"{callsign or icao}: squawk {code}, {meaning}"`; details `{"squawk", "meaning", "callsign", "alt_m"}`; `started_at` = time of the older of the two samples; lon/lat of the newest.
- Emergency SQL (`$1 = now`, `$2 = text[]` codes). Pre-filter to aircraft that showed a code at all, then look at their last two samples:
  ```sql
  WITH flagged AS (
    SELECT DISTINCT entity_id FROM positions
    WHERE kind = 'aircraft' AND observed_at > $1 - interval '10 minutes' AND observed_at <= $1
      AND attrs->>'squawk' = ANY($2)),
  last2 AS (
    SELECT p.entity_id, p.observed_at, p.attrs->>'squawk' AS sq, p.attrs->>'callsign' AS cs, p.alt_m,
           ST_X(p.geom::geometry) AS lon, ST_Y(p.geom::geometry) AS lat,
           row_number() OVER (PARTITION BY p.entity_id ORDER BY p.observed_at DESC) AS rn
    FROM positions p JOIN flagged f USING (entity_id)
    WHERE p.kind = 'aircraft' AND p.observed_at > $1 - interval '10 minutes' AND p.observed_at <= $1)
  SELECT ... FROM last2 WHERE rn <= 2 GROUP BY entity_id
  HAVING count(*) = 2 AND bool_and(sq = ANY($2))
  ```
  (newest code, callsign, alt and position from the `rn = 1` row; the `::geometry` cast is only for reading X/Y.) The time range is served by the hypertable's default `positions_observed_at_idx` with chunk exclusion.
- Migration `005_anomalies.sql`:
  ```sql
  CREATE TABLE anomalies (
      id text PRIMARY KEY,
      type text NOT NULL CHECK (type IN ('emergency','circling','dark_ship','port_congestion')),
      entity_kind text NOT NULL CHECK (entity_kind IN ('aircraft','vessel','port')),
      entity_id text, label text NOT NULL,
      started_at timestamptz NOT NULL, updated_at timestamptz NOT NULL, ended_at timestamptz,
      lon double precision NOT NULL, lat double precision NOT NULL,
      details jsonb NOT NULL DEFAULT '{}'::jsonb);
  CREATE UNIQUE INDEX anomalies_one_active ON anomalies (type, split_part(id, ':', 2)) WHERE ended_at IS NULL;
  CREATE INDEX anomalies_ended_idx ON anomalies (ended_at);
  CREATE TABLE port_counts (port text NOT NULL, at timestamptz NOT NULL, n int NOT NULL, PRIMARY KEY (port, at));
  ```
  Plain tables (small). Applied by `writer/migrate.py` like 002–004. Comment: `anomalies` is kept forever and backed up; `port_counts` is kept 30 days and pruned by analytics.
- Compose service `analytics`: `<<: *python`, `command: ["python", "-m", "analytics"]`, env `<<: *pyenv` + `HEARTBEAT_FILE: /tmp/heartbeat`, the same heartbeat healthcheck as `writer`, `depends_on` redis, db and **writer** (`service_healthy`, so 005 is applied first), `mem_limit: 192m`. Update the compose header comment if it lists services.

- [ ] **Step 1: Unit tests** (`tests/test_analytics_runtime.py`, fakes only):
  - `test_episode_id_format`: `episode_id("circling", "4ca1d2", datetime(2026,12,13,12,0,tzinfo=UTC)) == "circling:4ca1d2:1797163200"`.
  - `test_run_detector_fixed_rate`: fake clock/sleep, a detector taking 5 s with interval 60 → sleeps 55.
  - `test_detector_error_recorded_and_loop_continues`: detect raises `RuntimeError("boom")` once; `health:analytics` (fakeredis) has `emergency.last_error == "RuntimeError: boom"`, and the next run records `emergency.last_ok_at` and `emergency.last_n`.
  - `test_detectors_never_overlap`: two fake detectors that `await asyncio.sleep(0)` several times while setting/clearing a shared "inside" flag; assert never both inside.
  - `test_health_record_swallows_redis_errors`: a redis whose `hset` raises → no exception.
- [ ] **Step 2: Emergency unit tests** (`tests/test_analytics_emergency.py`): `emergency_hit` labels for `7700` → `"BAW12: squawk 7700, General emergency"`, `7600` → `"Radio failure"`, `7500` → `"Unlawful interference (hijack code)"`, no callsign → uses ICAO; details carry `squawk`, `meaning`.
- [ ] **Step 3: Integration tests** (`tests/test_analytics_integration.py`, `pytestmark = pytest.mark.integration`; reuse the `db_url` fixture pattern; helper `plane(eid, t, lon, lat, alt_m, squawk=None, callsign=None)` building aircraft `Event`s):
  - `test_migration_005_tables`: `anomalies` and `port_counts` exist; inserting two active rows with the same type and subject violates `anomalies_one_active`.
  - `test_emergency_fires_on_two_latest`: samples at now-300 s and now-120 s both `7700` → one hit, label as above, `started_at` = now-300 s.
  - `test_emergency_quiet_cases`: latest `1200` after an earlier `7700`; a single `7700` sample; two `7700` but the older at now-11 min (only one inside the window); squawk missing → no hits.
  - `test_reconcile_open_update_end`: run 1 with hit → 1 active row; run 2 (now + 60 s) same subject → same id, `updated_at` moved, `started_at` unchanged; run 3 (now + 120 s) no hit → `ended_at = run 3 time`.
  - `test_reconcile_not_ended_before_grace`: no hit, but `updated_at` only 20 s before now with interval 60 → still active.
  - `test_reconcile_same_id_after_restart`: open via `reconcile`, then a *new* `reconcile` call (fresh objects, as after a restart) with a hit whose `started_at` differs → same id, still one row.
  - `test_reconcile_reopens_recent`: ended at T, hit again at T + 60 s with interval 60 → same id, `ended_at IS NULL`; hit again at T + 200 s instead → a new id.
  - `test_statement_timeout_set`: run one detector cycle with a detector whose `detect` returns `await conn.fetchval("SHOW statement_timeout")` inside a `Hit.details`, and assert `"10s"` for `emergency`.
- [ ] **Step 4: Compose test** (`tests/test_compose_memory.py`, unit): parse `infra/docker-compose.prod.yml` with a regex over `mem_limit: (\d+)m` per service block; assert the sum ≤ 3648 and `analytics` == 192, and that the `analytics` service command is `python -m analytics`.
- [ ] **Step 5:** Run the tests; see them fail.
- [ ] **Step 6:** Implement the files above, the migration, the Dockerfile/pyproject/compose/backup changes. In `infra/backup.sh` add `--table=anomalies` to the custom-format `pg_dump` and update its header comment.
- [ ] **Step 7:** Unit + integration + ruff pass. `docker compose -f infra/docker-compose.prod.yml config -q` succeeds.
- [ ] **Step 8:** Commit `feat(analytics): service, anomalies table, emergency squawk detector`.

### Task 2: Circling / loitering detector

**Files:**
- Create: `analytics/circling.py`, `tests/test_analytics_circling.py` (unit)
- Modify: `analytics/config.py`, `analytics/main.py` (append to `DETECTORS`), `tests/test_analytics_integration.py`

**Interfaces:**
- Consumes: `Hit`, `Detector`, `reconcile` (Task 1).
- Config: `CIRCLING_INTERVAL_S = 120.0`, `CIRCLING_WINDOW_S = 1800`, `CIRCLING_MIN_SAMPLES = 8`, `CIRCLING_MAX_GAP_S = 360`, `CIRCLING_MIN_MEDIAN_ALT_M = 457.2` (1,500 ft), `CIRCLING_MIN_ALT_SAMPLES = 4`, `CIRCLING_MIN_PATH_KM = 40.0`, `CIRCLING_MIN_RATIO = 4.0`.
- Produces: `CIRCLING = Detector("circling", CIRCLING_INTERVAL_S, detect_circling)`, `circling_hit(row) -> Hit` (pure): label `f"{callsign or icao} circling"`, `started_at` = first sample of the window, lon/lat = newest sample, details `{"path_km": round(.,1), "radius_km": round(.,1), "window_min": 30, "samples": n, "median_alt_m": round(.), "callsign": ...}`.
- SQL shape (`$1 = now`, thresholds as parameters, no `now()`): every scan of `positions` is `kind = 'aircraft' AND observed_at > $1 - interval '30 minutes' AND observed_at <= $1`, so chunk exclusion leaves today's chunk (two around midnight) and `positions_observed_at_idx` serves the range (~150k rows at 300k rows/h). Stage 1 `cand`: `GROUP BY entity_id HAVING count(*) >= 8 AND count(alt_m) >= 4 AND percentile_cont(0.5) WITHIN GROUP (ORDER BY alt_m) >= 457.2` (`percentile_cont` ignores NULL `alt_m`; all-null gives NULL and fails). Stage 2, only candidates' rows: `lag(geom)`, `lag(observed_at)`, `first_value(geom)` over `(PARTITION BY entity_id ORDER BY observed_at)`; step distance `ST_Distance(geom, prev_geom, false)`, spread `ST_Distance(geom, first_geom, false)`. Stage 3: `GROUP BY entity_id HAVING max(gap) <= 360 s AND sum(step) >= 40,000 m AND sum(step) / NULLIF(max(spread), 0) >= 4`. Run with `SET LOCAL work_mem = '32MB'` so the window sort stays in memory.
- Note for the data page (Task 7): at the measured ~144 s median gap, an aircraft needs better-than-typical coverage to give 8 samples with no 6-minute gap, so circling is found mainly where receivers are dense.

- [ ] **Step 1: Unit tests** `circling_hit` rounding and label; `test_circling_constants` pins the config values above.
- [ ] **Step 2: Integration tests** (helper `circle(eid, centre_lon, centre_lat, radius_km, loops, n, alt_m, span_s)` that generates `n` evenly timed points over `span_s` ending at now-30 s, positions computed on the sphere (destination point from centre by bearing), and `line(...)` for straight flights):
  - `test_circling_fires`: radius 4 km, 3 loops, 24 samples over 28 min, 3,000 m → one hit; `65 <= path_km <= 76` (23 chords of 2·4·sin(π/8) km ≈ 70.4 km); `radius_km` within 7.5–8.5 (the circle's diameter, the farthest point from the first sample).
  - `test_circling_straight_flight_quiet`: 24 samples on a straight 200 km line → none.
  - `test_circling_low_altitude_quiet`: the firing circle at 300 m → none.
  - `test_circling_null_altitude_quiet`: the firing circle with every `alt_m = None` → none.
  - `test_circling_some_null_altitudes_fires`: the firing circle with 6 of 24 `alt_m = None` → fires.
  - `test_circling_gap_quiet`: the firing circle with one 7-minute gap → none.
  - `test_circling_too_few_samples_quiet`: 7 samples → none.
  - `test_circling_short_path_quiet`: radius 1 km, 2 loops (path ≈ 12 km) → none.
  - `test_circling_old_window_ignored`: the firing circle placed 31–59 min ago → none.
  - `test_circling_antimeridian`: firing circle centred at lon 180.0, lat -10 → fires, `radius_km` within 7.5–8.5.
  - `test_circling_near_pole`: firing circle centred at lat 86.0 → fires, `radius_km` within 7.5–8.5.
- [ ] **Step 3:** Run; fail. **Step 4:** Implement and register in `DETECTORS`.
- [ ] **Step 5:** Measure on the dev DB: seed 150k synthetic aircraft rows in the last 30 min (5,000 aircraft × 30) and record `EXPLAIN (ANALYZE, BUFFERS)` time of the circling query in the commit message (target < 2 s).
- [ ] **Step 6:** All Python tests + ruff. Commit `feat(analytics): circling aircraft detector`.

### Task 3: Major ports list and port congestion detector

**Files:**
- Create: `scripts/make_major_ports.py`, `shared/major_ports.json` (generated, committed), `shared/ports.py`, `analytics/ports.py`, `analytics/recent_vessels.py`, `tests/test_major_ports.py` (unit), `tests/test_port_status.py` (unit)
- Modify: `analytics/config.py`, `analytics/main.py`, `pyproject.toml` (`[tool.setuptools.package-data] shared = ["major_ports.json"]`), `tests/test_analytics_integration.py`

**Interfaces:**
- `scripts/make_major_ports.py` (sibling of `make_ports.py`; usage `python scripts/make_major_ports.py path/to/code-list.csv`; the CSV is not in the repo, the author's copy is the UN/LOCODE `code-list.csv` from datasets/un-locode). It embeds `CURATED: list[tuple[str, str, int]]` = (UN/LOCODE, display name, radius_km), parses the `Coordinates` column (`DDMMN DDDMME`, e.g. `5154N 00117E` → lat 51.9, lon 1.2833) with `parse_locode_coords(s: str) -> tuple[float, float]` (lon, lat), and writes `shared/major_ports.json` as a list of `{code, name, locode_name, country, lon, lat, radius_km}` sorted by code. It **exits non-zero** if a curated code is missing, marked for deletion (`Change == "X"`), has no coordinates, or if two ports' circles overlap (great-circle distance < sum of radii); it never falls back silently.
- The curated list (verified 2026-12-13 against the CSV: every code below exists with coordinates, and no two circles overlap). Many famous codes have **no** coordinates in UN/LOCODE (CNSHA, CNNGB, CNSZX, CNTAO, CNTSN, AEJEA, MAPTM, ESALG, ESVLC, GBFXT, USSAV, USSEA, CAVAN, TWKHH, JPNGO, INNSA, INMUN, OMSLL, KEMBA, NGAPP), so the list uses the port-specific code that has them. `ARBUE` was dropped: its coordinate is about 27 km inland of the port. `USLAX` was dropped: its coordinate is downtown LA; `USLGB` covers San Pedro Bay.
  - Asia: CNSHG "Shanghai (Yangshan)" 20, CNNBG "Ningbo-Zhoushan" 20, CNYTN "Shenzhen (Yantian)" 15, CNQIN "Qingdao" 20, CNTXG "Tianjin" 20, HKHKG "Hong Kong" 15, SGSIN "Singapore" 25, MYPKG "Port Klang" 15, KRPUS "Busan" 20, JPYOK "Yokohama" 15, IDTPP "Jakarta (Tanjung Priok)" 15, THLCH "Laem Chabang" 15, VNCLI "Ho Chi Minh City (Cat Lai)" 15, LKCMB "Colombo" 15, INBOM "Mumbai" 20, BDCGP "Chattogram" 15, PKBQM "Karachi (Port Qasim)" 15
  - Middle East: AEQWE "Jebel Ali" 15, AEFJR "Fujairah" 20, SAJED "Jeddah" 15, SADMM "Dammam" 15, QARLF "Ras Laffan" 15
  - Africa: EGPSE "Port Said East" 15, MACAS "Casablanca" 15, ZADUR "Durban" 15, ZACPT "Cape Town" 15, TZDAR "Dar es Salaam" 15, DJPOD "Djibouti" 15, CIABJ "Abidjan" 15
  - Europe: NLRTM "Rotterdam" 35 (the code point is the city; 35 km reaches Maasvlakte), BEANR "Antwerp" 20, DEHAM "Hamburg" 15, FRLEH "Le Havre" 15, GBLGP "London Gateway" 15, ITGIT "Gioia Tauro" 15, GRPIR "Piraeus" 15, TRAMR "Istanbul (Ambarli)" 15, PLNOW "Gdansk" 15, RUNVS "Novorossiysk" 15
  - Americas: USLGB "Los Angeles / Long Beach" 20, USNYC "New York / New Jersey" 20, USHOU "Houston" 40 (the code point is downtown; 40 km reaches Barbours Cut and Bayport), USBAL "Baltimore" 15, CAWVR "Vancouver" 15, MXZLO "Manzanillo" 15, PACTB "Colón (Cristóbal)" 15, COSPC "Cartagena" 15, BRSSZ "Santos" 15, BRRIG "Rio Grande" 15, CLSAI "San Antonio" 15, PECLL "Callao" 15
  - Oceania: AUMEL "Melbourne" 15, AUSYD "Sydney" 20, AUBNE "Brisbane" 25, NZAKL "Auckland" 15
  (54 ports.)
- `shared/ports.py`: `load_major_ports(path=...) -> list[MajorPort]` (frozen dataclass with the JSON fields; cached); `port_status(n: int | None, baseline: float | None, first_at: datetime | None, now: datetime) -> tuple[Literal["normal","busy","learning"], datetime | None]` returning `("learning", first_at + 72 h)` when `first_at is None` (ready_at `None`) or `now - first_at < 72 h`; `("learning", None)` when `baseline is None`; else `"busy"` when `n >= max(1.5 * baseline, baseline + 10)`, else `"normal"`, with `ready_at = None`. `PORT_BASELINE_SQL` (`$1 = now`): per port `min(at) AS first_at`, `percentile_cont(0.5) WITHIN GROUP (ORDER BY n) FILTER (WHERE at >= $1 - interval '7 days' AND at < $1 - interval '6 hours') AS baseline`, and the latest `(n, at)`. Both analytics and the API (Task 5) use these, so they agree.
- Config: `PORT_INTERVAL_S = 900.0`, `PORT_STOPPED_KN = 0.5`, `PORT_RECENT_S = 1800`, `PORT_LEARNING_H = 72`, `PORT_BASELINE_DAYS = 7`, `PORT_BASELINE_EXCLUDE_H = 6`, `PORT_BUSY_RATIO = 1.5`, `PORT_BUSY_MIN_EXTRA = 10`, `PORT_COUNTS_KEEP_DAYS = 30`.
- `analytics/recent_vessels.py`: `async def create_recent_vessels(conn, now: datetime) -> None` making `CREATE TEMP TABLE recent_vessels ON COMMIT DROP AS SELECT DISTINCT ON (entity_id) entity_id, geom, speed_ms, observed_at FROM positions WHERE kind = 'vessel' AND observed_at > $1 - interval '30 minutes' AND observed_at <= $1 ORDER BY entity_id, observed_at DESC`, then `CREATE INDEX ON recent_vessels USING gist (geom)` and `ANALYZE recent_vessels`. The range read uses the partial `positions_kind_time_idx (kind, observed_at DESC) WHERE kind <> 'aircraft'` from 004. Reused by Task 4.
- `analytics/ports.py`: `PORTS = Detector("port_congestion", PORT_INTERVAL_S, detect_ports)`. One run: `create_recent_vessels`; count per port with `unnest($2::text[], $3::float8[], $4::float8[], $5::float8[])` (code, lon, lat, radius_m) and `count(*) FILTER (WHERE speed_ms < 0.5 * 0.514444 AND ST_DWithin(v.geom, port_geog, radius_m))` (NULL speed is not stopped); insert one `port_counts` row per port (zeros included) at `now`; delete rows older than 30 days; run `PORT_BASELINE_SQL`; return a `Hit` for every port whose `port_status` is `busy`: subject = code, `entity_kind="port"`, `entity_id=None`, label `f"{name}: {n} ships stopped (usual {round(baseline)})"`, `started_at = now`, lon/lat = the port's, details `{"port", "name", "n", "baseline", "radius_km"}`.

- [ ] **Step 1: Unit tests** `tests/test_major_ports.py`: `parse_locode_coords("5154N 00117E") == (approx 1.2833, approx 51.9)`, `"2951S 03101E"` gives a negative lat, `"3346N 11811W"` a negative lon; `build()` on a tiny in-memory CSV raises on a missing code, on an empty `Coordinates`, on a `Change == "X"` row and on two overlapping circles; the committed `shared/major_ports.json` has 54 entries, unique codes, radius 15 unless listed otherwise above, `-180 <= lon <= 180`, and every continent group present (≥ 3 ports with lon < -30, ≥ 3 with lat < -10).
- [ ] **Step 2: Unit tests** `tests/test_port_status.py`: no history → `("learning", None)`; first count 71 h ago → learning with `ready_at = first_at + 72 h`; 73 h with baseline None → `("learning", None)`; baseline 20: n 29 normal, n 30 busy; baseline 4: n 13 normal, n 14 busy (the +10 floor); baseline 40: n 59 normal, n 60 busy.
- [ ] **Step 3: Integration tests**:
  - `test_port_counts_stopped_only`: at Rotterdam, 5 vessels at 0.1 kn inside the radius, 2 at 2 kn inside, 1 stopped at radius + 2 km, 1 stopped whose latest report is 40 min old, 1 whose latest report is stopped after an earlier moving one (counted), 1 whose latest report is moving after an earlier stopped one (not counted) → `port_counts` NLRTM n = 6; every one of the 54 ports has a row.
  - `test_port_learning_no_anomaly`: seed `port_counts` for 48 h at n = 5 and 40 stopped vessels → no hit (status learning).
  - `test_port_busy_fires`: 80 h of `port_counts` at n = 20 (one row per 15 min) and 31 stopped vessels seeded inside the NLRTM circle → one `port_congestion` hit with `entity_id IS NULL` and id prefix `port_congestion:NLRTM:`; 25 stopped vessels instead → none.
  - `test_port_baseline_excludes_last_6h`: 80 h at n = 20 plus the last 6 h at n = 60 → baseline stays 20.
  - `test_port_counts_pruned`: a row 31 days old is gone after a run.
- [ ] **Step 4:** Run; fail. **Step 5:** Implement; run the script on the CSV and commit the JSON it writes. Register `PORTS`.
- [ ] **Step 6:** All Python tests + ruff. Commit `feat(analytics): major ports list and port congestion detector`.

### Task 4: Dark ship detector

**Files:**
- Create: `analytics/dark_ship.py`, `tests/test_analytics_dark_ship.py` (unit)
- Modify: `analytics/config.py`, `analytics/main.py`, `tests/test_analytics_integration.py`

**Interfaces:**
- Consumes: `create_recent_vessels` (Task 3), `load_major_ports` (Task 3), `Hit`/`Detector`.
- Config: `DARK_INTERVAL_S = 300.0`, `DARK_MIN_REPORTS = 6`, `DARK_HISTORY_S = 3 * 3600`, `DARK_MIN_MEDIAN_KN = 3.0`, `DARK_MIN_SILENCE_S = 2 * 3600`, `DARK_MAX_SILENCE_S = 12 * 3600`, `DARK_PORT_CLEARANCE_KM = 20.0`, `DARK_NEIGHBOUR_KM = 30.0`, `DARK_MIN_NEIGHBOURS = 3`.
- Produces: `DARK_SHIP = Detector("dark_ship", DARK_INTERVAL_S, detect_dark_ships)`, `dark_ship_hit(row) -> Hit` (pure): subject/entity_id = MMSI, label `f"{name or 'MMSI ' + mmsi} stopped transmitting"`, `started_at` = the last report, lon/lat = last position, details `{"last_report_at" (ISO), "reports_3h", "median_speed_kn" (1 dp), "neighbours", "nearest_port_km" (1 dp), "name"}`.
- SQL stages (`$1 = now`), one transaction:
  1. `last`: `SELECT entity_id, max(observed_at) AS last_t FROM positions WHERE kind = 'vessel' AND observed_at > $1 - interval '12 hours' AND observed_at <= $1 GROUP BY entity_id HAVING max(observed_at) <= $1 - interval '2 hours'` (range served by `positions_kind_time_idx`).
  2. `hist`: for those, a lateral join on `positions` by `(kind, entity_id, observed_at)` (`positions_entity_idx`) over `[last_t - 3 h, last_t]`: `count(*) >= 6` and `percentile_cont(0.5) WITHIN GROUP (ORDER BY speed_ms) >= 3 * 0.514444`, plus the last row's `geom` and `attrs->>'name'`.
  3. Port clearance: `NOT EXISTS` over `unnest` of the major ports' lon/lat with `ST_DWithin(last_geom, port, 20000)`; also report the nearest port distance.
  4. Coverage alive: `create_recent_vessels(conn, now)` then `(SELECT count(*) FROM recent_vessels r WHERE r.entity_id <> c.entity_id AND ST_DWithin(r.geom, c.last_geom, 30000)) >= 3` (GiST on the temp table). This uses each other vessel's **latest** report in the last 30 min, which can only undercount neighbours, so it errs towards silence.
  An episode ends by itself when the ship reports again (its last report is under 2 h old) or the silence passes 12 h (it drops out of stage 1): Task 1's reconcile ends it.

- [ ] **Step 1: Unit tests** `dark_ship_hit` label/details rounding; a missing name uses `"MMSI 235000001"`.
- [ ] **Step 2: Integration tests** (helper `track(mmsi, lon, lat, last_t, n, every_s, speed_kn, name)` placing `n` reports up to `last_t` along a short line; helper `neighbours(k, lon, lat, within_km)` adding `k` vessels with fresh reports). Base case "open sea": last position (-30.0, 45.0), 8 reports at 10 kn over 3 h ending 3 h ago, 3 neighbours within 20 km:
  - `test_dark_ship_fires`: one hit, `started_at` = last report, details `reports_3h == 8`, `neighbours == 3`.
  - `test_dark_ship_near_port_quiet`: same, last position 10 km from NLRTM → none.
  - `test_dark_ship_coverage_gap_quiet`: 0 neighbours → none; `test_dark_ship_two_neighbours_quiet`: 2 → none.
  - `test_dark_ship_slow_quiet`: median 2 kn → none. `test_dark_ship_few_reports_quiet`: 5 reports → none.
  - `test_dark_ship_silence_window`: last report 1 h ago → none; 13 h ago → none; 11 h ago → fires.
  - `test_dark_ship_ends_when_reporting_again`: reconcile a hit, then add a fresh report for the ship and run again → `ended_at` set.
  - `test_dark_ship_neighbours_across_antimeridian`: ship last at (179.95, 10.0), 3 neighbours at (-179.95, 10.0) (≈ 11 km away) → fires.
- [ ] **Step 3:** Run; fail. **Step 4:** Implement and register.
- [ ] **Step 5:** All Python tests + ruff.
- [ ] **Step 6: Plan check at production volume** (Review Focus 3): on the dev DB, seed ~3.6M vessel rows over 12 h (30,000 vessels × one row per 360 s, `generate_series` straight into `positions`), run `EXPLAIN (ANALYZE, BUFFERS)` of the full dark-ship query and of the port count query. Targets: dark ship < 10 s, ports < 2 s. If stage 1 is over budget, add `CREATE INDEX positions_vessel_time_cover ON positions (observed_at DESC) INCLUDE (entity_id) WHERE kind = 'vessel'` to `005_anomalies.sql` (unshipped, so editing it is fine; fix the dev DB by hand) and re-measure. Put the measured times in the commit message.
- [ ] **Step 7:** Commit `feat(analytics): dark ship detector`.

### Task 5: API — anomalies, ports, stats

**Files:**
- Create: `api/anomalies.py`, `tests/test_api_anomalies.py` (unit, fakes), `tests/test_api_anomalies_integration.py` (integration)
- Modify: `api/main.py` (router, `app.state.anomaly_cache`), `api/routes.py` (`stats_now` adds `anomalies`)

**Interfaces:**
- Consumes: `anomalies`, `port_counts` (Task 1), `load_major_ports`, `port_status`, `PORT_BASELINE_SQL` (Task 3), the `health:analytics` hash (Task 1).
- `GET /api/anomalies` →
  ```json
  {"anomalies": [{"id","type","entity_kind","entity_id","label","started_at","updated_at","ended_at","lon","lat","details","ended"}],
   "active": {"total": 3, "by_type": {"circling": 2, "emergency": 1}},
   "stale": false, "checked_at": 1797163200.0,
   "ports": {"learning": 54, "total": 54, "ready_at": 1797422400.0}}
  ```
  Rows: `ended_at IS NULL OR ended_at > now - 6 h`, active first, then `started_at DESC`, `LIMIT 200` (`ANOMALY_LIMIT`). Times are epoch seconds; `ended` = `ended_at is not None`. `active` is a separate `count(*) GROUP BY type WHERE ended_at IS NULL`, so it is exact even when the list is capped. `stale`: `true` when any of the four detectors' `last_ok_at` is missing or older than `3 × interval_s` (both read from the hash); `null` when Redis is unreachable within 2 s. `checked_at`: the oldest of the detectors' `last_ok_at`. `ports.ready_at`: the latest `ready_at` among learning ports, else `null`.
- `GET /api/ports` → `{"ports": [{"code","name","country","lon","lat","radius_km","n","at","baseline","status","ready_at"}], "stale": ...}` for all 54 ports (ports with no counts yet: `n`, `at`, `baseline` null, status `learning`, `ready_at` null).
- `GET /api/ports/{code}` → that port's row plus `history: [[epoch, n], ...]` for the last 24 h, oldest first; 404 for an unknown code. (Feeds the 24 h sparkline in Task 6.)
- `GET /api/stats/now` gains `"anomalies": {"active": int, "by_type": {...}} | null` (null when the DB part failed); existing keys unchanged.
- `AnomalyCache`: built on `StatusCache`'s pattern (one build per TTL, concurrent misses share it). TTL **10 s** for `/api/anomalies` and stats; **60 s** for `/api/ports`; `/api/ports/{code}` uncached (one small indexed query on `port_counts` PK). DB errors → `503 {"error": "database unavailable"}` (the web keeps its last data and shows it as stale). Every DB call goes through `Db.fetch` (3 s timeout); every Redis call is wrapped in `asyncio.timeout(REDIS_TIMEOUT_S)`.

- [ ] **Step 1: Unit tests** (`tests/test_api_anomalies.py`, fake Db returning canned rows, fakeredis):
  - `test_anomalies_shape_and_order`: active rows before ended, each group newest first; `ended` flags; epoch times.
  - `test_anomalies_stale_when_detectors_old`: `circling.last_ok_at` 7 min old with `circling.interval_s = 120` → `stale: true`; all fresh → `false`; one detector missing → `true`.
  - `test_anomalies_stale_unknown_when_redis_down`: Redis raising → `stale: null`, rows still returned.
  - `test_anomalies_db_down_503`.
  - `test_anomalies_cached`: two calls within 10 s → one DB build.
  - `test_stats_now_has_anomaly_counts` and `..._null_when_db_down`.
- [ ] **Step 2: Integration tests** (seeded `anomalies` / `port_counts`): ended 5 h ago included, 7 h ago excluded; cap at 200 with 250 active rows and `active.total == 250`; `/api/ports` returns 54 rows, a port with 80 h of counts gets a numeric baseline and `normal`/`busy`, one with 10 h gets `learning` and `ready_at = first + 72 h`; `/api/ports/NLRTM` history only covers 24 h and is oldest first; `/api/ports/XXXXX` → 404.
- [ ] **Step 3:** Run; fail. **Step 4:** Implement. **Step 5:** All Python tests + ruff.
- [ ] **Step 6:** Commit `feat(api): anomalies and ports endpoints`.

### Task 6: Web — Unusual layer, markers, list, details

**Files:**
- Create: `web/src/anomalies/model.ts`, `web/src/anomalies/model.test.ts`, `web/src/layers/anomalyLayer.ts`, `web/src/layers/anomalyLayer.test.ts`, `web/src/layers/pulse.ts` (the `PulseExtension` moved out of `quakeLayer.ts`, unchanged; `quakeLayer.ts` imports it)
- Modify: `web/src/pages/GlobePage.tsx`, `web/src/ui/LayersPanel.tsx`, `web/src/ui/RightNowPanel.tsx`, `web/src/ui/DetailsPanel.tsx`, `web/src/ui/ui.css`

**Interfaces:**
- Consumes: Task 5 JSON shapes; `usePoll`; `fmtAgo`.
- `model.ts`:
  - Types `AnomalyType`, `Anomaly`, `AnomaliesResponse`, `PortRow`, `PortDetail` mirroring Task 5.
  - `ANOMALIES_POLL_MS = 30_000`.
  - `ANOMALY_COLOR: Record<AnomalyType, RGB>`: emergency `[255, 69, 58]`, circling `[255, 184, 0]`, dark_ship `[236, 72, 153]`, port_congestion `[56, 189, 248]`. `ANOMALY_NAME`: "Emergency squawk", "Circling", "Gone dark", "Port congestion".
  - `fmtFor(sec: number): string`: `< 60` → `'for <1 min'`, `< 3600` → `'for 12 min'`, else `'for 2 h 14 min'` (minutes dropped when 0: `'for 3 h'`).
  - `anomalySummary(a: Anomaly, nowSec: number): string`, exact copy:
    circling → `Circling for 18 min — 62 km flown within 9 km`;
    emergency → `Squawking 7700 (General emergency) for 4 min`;
    dark_ship → `No AIS signal for 2 h 14 min — was making 11 kn`;
    port_congestion → `31 ships stopped — usually about 20`.
  - `anomalyCaveat(type): string | null`: emergency → `Pilots sometimes set these codes by mistake, and they are often cleared within minutes.`; dark_ship → `The ship may have switched off AIS, or it may simply have left receiver range.`; circling → `Often a holding pattern, a survey or training flight, or a police or rescue aircraft.`; port_congestion → `Counts ships reporting under 0.5 kn within the port circle, compared with this port's usual level over the past week.`
  - `activeFor(list: Anomaly[], kind: 'aircraft' | 'vessel', id: string): Anomaly | null` (active only).
  - `unusualCountText(on: boolean, r: AnomaliesResponse | null, error: string | null): string`: `'off'` when off; `'—'` when no data, `error` set or `stale !== false`; `'none'` when 0 active; else the count.
  - `unusualStatusText(r, error, nowSec): string | null`: `'Detection paused · last check 14 min ago'` when stale or erroring with data; `'Detection status unknown'` when `stale === null`; `null` when fine.
  - `learningText(r): string | null`: `'Port congestion: learning normal levels; ready about Tue 16 Dec'` (UTC date of `ports.ready_at`) when `ports.learning > 0`.
  - `sparkPath(history: [number, number][], w: number, h: number): string` (SVG `M…L…`; `''` for < 2 points; flat series draws mid-height).
- `anomalyLayer.ts`: `ANOMALY_LAYER_ID = 'anomalies'`; `anomalyLayers({ anomalies, visible, replaying }): Layer[]`: one stroked, unfilled `ScatterplotLayer` of **active** anomalies only, `radiusUnits: 'pixels'`, radius 14 px, line width 2 px, color `ANOMALY_COLOR[type]`, `pickable`, `parameters: NO_DEPTH`, the `PulseExtension`, plus a static inner ring (radius 7 px) so a marker stays visible between pulses. Returns `[]` when `!visible || replaying`.
- GlobePage: polls `/api/anomalies` once (`usePoll(…, ANOMALIES_POLL_MS)`) and passes the data down; `showUnusual` local state (default on, not a WebSocket `Kind`); draws the anomaly layer above the others. `Selection` gains `{ kind: 'anomaly'; id: string }`. Picking or list click → `selectAnomaly(a)`: `map.flyTo({ center: [a.lon, a.lat], zoom: Math.max(map.getZoom(), 5), duration: 1800 })`, then select `{kind: a.entity_kind, id: a.entity_id}` if `a.entity_kind` is aircraft/vessel and the store has that id (`store.slotOf(id) != null`), else `{kind: 'anomaly', id: a.id}`. During replay the layer is hidden and list items are disabled buttons.
- LayersPanel: new row "Unusual" (toggle + `unusualCountText`), with a four-color legend (`ANOMALY_NAME`). Props `unusual: { on: boolean; text: string; onToggle: () => void }`.
- RightNowPanel: Fold "Unusual right now" (closed by default like the others), `peek` = active count (`'—'` when stale/unknown). Body: `unusualStatusText` (warn style) if any; items (icon dot in `ANOMALY_COLOR`, `label`, `fmtFor(now - started_at)`), newest first, active only; empty state `Nothing unusual right now.`; `learningText` as a dim footnote. Props `anomalies: AnomaliesResponse | null`, `anomaliesError: string | null`, `onSelectAnomaly(a)`. The panel's existing `live-only` replay dimming covers it.
- DetailsPanel: for aircraft and vessel bodies, an "Unusual" section at the top when `activeFor(...)` returns one: colored dot, `anomalySummary`, `anomalyCaveat`. New `AnomalyBody` for `{kind:'anomaly'}`: title from `ANOMALY_NAME`, label, `anomalySummary`, started (UTC), last position, caveat; for `port_congestion` it fetches `/api/ports/{code}` (poll 60 s) and shows "Stopped ships now: 31", "Usually: about 20", status, and a 120×28 SVG sparkline from `sparkPath` of the 24 h history (skip the sparkline when history < 2 points). If the anomaly is no longer in the list, show "This alert has ended."

- [ ] **Step 1: Vitest first**: `model.test.ts` — `fmtFor` (30 → `'for <1 min'`, 720 → `'for 12 min'`, 8040 → `'for 2 h 14 min'`, 10800 → `'for 3 h'`), each `anomalySummary` string exactly as above from fixture anomalies, caveats non-null for all four, `activeFor` ignores ended, `unusualCountText` (`off`; `—` for null data, error, `stale: true`, `stale: null`; `none` at 0; `3`), `unusualStatusText`, `learningText` date, `sparkPath` (empty, 2 points, flat). `anomalyLayer.test.ts` — id, only active rows in `data`, `[]` when hidden or replaying, `getLineColor` per type, pickable.
- [ ] **Step 2:** Run; fail. **Step 3:** Implement and wire.
- [ ] **Step 4:** `npx vitest run && npx tsc -b && npm run lint && npm run build`.
- [ ] **Step 5:** Visual check against a dev stack with one seeded anomaly of each type (insert rows into `anomalies` by hand): rings pulse, list opens, click flies and selects, ended rows not drawn, replay hides rings and dims the list. Then remove the seeded rows.
- [ ] **Step 6:** Commit `feat(web): unusual activity on the globe, list and details`.

### Task 7: "About the data" page at `/data`

**Files:**
- Create: `web/src/pages/DataPage.tsx`, `web/src/pages/dataFacts.ts`, `web/src/pages/dataFacts.test.ts`, `tests/test_data_page_facts.py`
- Modify: `web/src/App.tsx` (route), `web/src/ui/Header.tsx`, `web/src/ui/ui.css`

**Interfaces:**
- Route: `path === '/data'` → lazy `DataPage` chunk exactly like `StatusPage` (no MapLibre or deck.gl import anywhere in its graph; importing legends from `layers/colors.ts` is fine, it has no imports). `web/src/App.tsx` comment lists `/data`.
- Header: `page: 'globe' | 'status' | 'data'`. A pill link `About the data` → `/data` with the same `hdr-link` class (uppercase comes from the CSS) next to Status on the globe and status pages; on `/data` the links are Status and Globe.
- `dataFacts.ts`: every number the page states, each with a comment naming the file and constant it comes from. At least:
  `USGS_POLL_S = 60` (`collectors/usgs.py USGS_INTERVAL_S`); `ADSBFI_TIERS_S = [150, 300, 450, 3600]` for tiles with ≥ 50 / 10–49 / 1–9 / 0 planes (`collectors/tiles.py due_interval_s`); `ADSBFI_RADIUS_NM = 250`; `AIRCRAFT_TTL_S = 900`, `VESSEL_TTL_S = 1800` (`api/live_state.py`); `OPENWATERS_TIERS_S = [120, 300, 1800]` for ≥ 200 / 1–199 / 0 ships (`collectors/openwaters.py due_interval_s`); `VESSEL_STORE_EVERY_S = 300`; `FIRMS_POLL_S = 900`, `GDACS_POLL_S = 900`; `POSITIONS_KEEP_DAYS = 7`, `REPLAY_HOURS = 24`, `FIRES_KEEP_DAYS = 30`; and the analytics thresholds from `analytics/config.py` (same names, `ANALYTICS_` prefix where needed). Values not in the repo are not stated as numbers.
- `tests/test_data_page_facts.py` (unit): parses `export const NAME = <number>` / number arrays out of `dataFacts.ts` with a regex and asserts each equals its Python source (import the constants; for `due_interval_s` call it with 50/10/1/0 and 200/1/0).
- `pipelineLine(status: Status | null, nowMs: number): string` in `dataFacts.ts`: `'1,234,567 events collected today · 5 of 5 feeds healthy'` using `feedHealth` from `statusModel.ts`; `'Live numbers are unavailable right now.'` when null or `events_today` null.
- Page: `Header page="data"`, a main column (max-width 720px, line-height ~1.6, `--text` body, `--dim` secondary, section headings like `.label`), a "← Back to the globe" link at top and bottom, and a small table of contents. Sections with anchor ids: `#flights`, `#ships`, `#earthquakes`, `#fires`, `#storms`, `#ports`, `#unusual`, `#pipeline`, `#storage`, `#credits`. Each source section has five short sub-parts: **What it is**, **How we get it**, **What you see**, **What's missing or misleading**, **Credit and terms**. Plain English for a curious non-expert, no jargon without a gloss.
- Content checklist (facts from `docs/data-sources.md`, README and code only; cite the constant in a code comment beside each number):
  - Flights (adsb.fi): volunteer ADS-B receivers on the ground hear aircraft transponders; no whole-world endpoint, so the world is tiled into 250 NM circles refreshed every 2.5/5/7.5/60 min by traffic; a plane leaves the map 15 min after its last report; altitude color legend (`ALTITUDE_LEGEND`), grey = on the ground; missing: oceans and remote areas without receivers, military and some private aircraft without ADS-B or with it off; routes come from adsbdb, fetched by your browser on click, never stored, matched by callsign and can be wrong; terms: personal, non-commercial, cite and link adsb.fi.
  - Ships (Open Waters AIS): ships broadcast AIS; terrestrial stations hear them near coasts; map tiles refreshed every 2/5/30 min by traffic; we store a ship at most once per 5 min; ship colors by type (`VESSEL_LEGEND`), dot = slow or moored; missing: open ocean beyond coastal range, ships that turn AIS off, busy tiles thinned upstream (we split them), aisstream.io shutting down 2026-12-31 is why we switched; destination/ETA fetched by your browser and never stored.
  - Earthquakes (USGS): seismometer networks; past-hour feed fetched every 60 s; color = depth (`DEPTH_LEGEND`), size = magnitude, quakes under an hour old pulse; missing: magnitudes and locations are revised after the first report, small quakes in sparse networks are missed; public domain, credit requested.
  - Fires (NASA FIRMS VIIRS, NOAA-20 and NOAA-21): satellites detect heat at 375 m; the 24 h files are checked every 15 min; low-confidence detections dropped; grouped into 0.1° cells (~11 km); color = fire radiative power (FRP, MW, `FIRE_LEGEND`), size = number of detections, fades over 24 h; missing: clouds and smoke hide fires, a fire is only seen when a satellite passes over, gas flares and industrial heat show up as "fires".
  - Storms (GDACS): tropical cyclone list and forecast geometry, updated by GDACS about every 6 h, checked every 15 min; color = GDACS alert level (`STORM_LEGEND`), solid = past track, dashed = forecast, shaded = uncertainty cone; missing: forecasts are uncertain and the cone is not the storm's size; "no active storms" is normal.
  - Ports (UN/LOCODE): port names for ship destinations, and the 54 major ports used for congestion.
  - Unusual activity — how it's detected: one paragraph per rule with its thresholds in words from `dataFacts.ts` and its known false positives: emergency (two latest reports, codes set by mistake); circling (8+ reports in 30 min, no gap over 6 min, median ≥ 1,500 ft, ≥ 40 km flown, path ≥ 4× spread; holding patterns, training, surveys, police/rescue; found mainly where receivers are dense because typical gaps are ~2.5 min); gone dark (moving ≥ 3 kn with 6+ reports in the 3 h before going quiet, silent 2–12 h, > 20 km from a major port, ≥ 3 other ships heard within 30 km in the last 30 min; may have left receiver range, small vessels, single-station coverage); port congestion (ships under 0.5 kn within the port circle every 15 min, busy at ≥ 1.5× usual and ≥ usual + 10, usual = median of the past 7 days excluding the last 6 h, 72 h of learning first; anchorages and holidays move the baseline). Plus the live `learningText` when ports are learning.
  - How the pipeline works: collectors → Redis Streams → writer → TimescaleDB/PostGIS → API (WebSocket + REST) → this page; analytics reads the database every 1–15 min; live line from `usePoll<Status>('/api/status', 60_000)` via `pipelineLine`.
  - What we store and for how long: positions 7 days (compressed after 1 day), replay covers 24 h, fire detections 30 days, earthquakes kept, storm records kept, unusual-activity history kept, port counts 30 days; ship details and flight routes are fetched by your browser and never stored by this site.
  - Credits and terms: the attribution lines from the README's "Data attribution", with links.

- [ ] **Step 1: Tests first**: `dataFacts.test.ts` — `pipelineLine` with a status fixture (5 fresh feeds, 1,234,567 events → exact string), with one stale feed (`4 of 5`), with null; every section id in an exported `DATA_SECTIONS` list is unique. `tests/test_data_page_facts.py` as above.
- [ ] **Step 2:** Run; fail. **Step 3:** Implement page, route, header, CSS.
- [ ] **Step 4:** Web checks; `npm run build` output shows `/data`'s chunk without maplibre or deck.gl (inspect the chunk names/sizes). Python unit + ruff.
- [ ] **Step 5:** Commit `feat(web): About the data page`.

### Task 8: Status, docs and the prod-like compose check

**Files:**
- Modify: `api/status.py` (+ `tests/test_api_rest.py` or the existing status tests), `web/src/pages/statusModel.ts`, `web/src/pages/statusModel.test.ts`, `web/src/pages/StatusPage.tsx`, `README.md`, `docs/data-sources.md`, `docs/deploy.md`, `tests/test_e2e_smoke.py` (only if it pins the service list)

**Interfaces:**
- `/api/status` gains `"components": [{"name": "analytics", "detectors": [{"name", "interval_s", "last_ok_at", "last_error_at", "last_error", "last_n", "duration_ms"}]}]`, read from `health:analytics` in the same Redis pipeline as feed health (empty detectors when Redis is down, like `health`). Detector names are fixed: `["emergency", "circling", "dark_ship", "port_congestion"]` (`ANALYTICS_DETECTORS` in `api/status.py`, no import from `analytics`). `/api/healthz` is unchanged (analytics being down must not fail the API's health).
- `statusModel.ts`: `detectorHealth(d, nowMs): 'ok' | 'stale' | 'down' | 'unknown'` — ok when `last_ok_at` ≤ 3 × interval old, stale ≤ 10 ×, else down; never run → unknown. `DETECTOR_NAMES` with a short "what" line each. StatusPage: an "Internal components" section with an Analytics table (detector, interval, last run, found, duration, last error).
- README: "Unusual activity" section (the four rules in one line each, link to `/data#unusual`), the `/data` page in Features, `analytics` in the architecture diagram, a Numbers row for detector run times measured in Tasks 2 and 4, and test counts updated.
- `docs/data-sources.md`: a "Major ports (UN/LOCODE, v3)" section: the script, 54 ports, why some well-known codes are replaced (no coordinates) and `ARBUE`/`USLAX` dropped, radius overrides.
- `docs/deploy.md`: v3 adds one service (`analytics`, 192m), migration `005_anomalies` (applied by the writer on deploy), no new secret; a memory table of all seven services summing to 3,648 MB; backup now includes `anomalies` (and fix the deferred v2 note: the backup list includes `storms`).

- [ ] **Step 1: Tests first**: status unit tests — `components[0].detectors` reflect a fakeredis hash and are empty when Redis is down; `statusModel.test.ts` — `detectorHealth` at 2×, 5×, 11× interval and never.
- [ ] **Step 2:** Run; fail. **Step 3:** Implement status and docs.
- [ ] **Step 4:** Full checks: Python unit, integration, ruff on changed files; web vitest, tsc, lint, build.
- [ ] **Step 5: Prod-like check** (`docs/deploy.md` "Running the prod stack locally"): `docker compose -p living-prod --env-file .env -f infra/docker-compose.prod.yml up -d --build`; all seven services healthy within 3 min; `docker stats --no-stream` shows analytics well under 192 MiB; `curl -k https://localhost:8443/api/status` lists the four detectors with `last_ok_at` set within 15 min; `/api/anomalies` returns 200 with `stale: false`; `/api/ports` returns 54 ports, all `learning`; `https://localhost:8443/data` renders. Then `docker compose -p living-prod ... down` (keep volumes unless they were created only for this check).
- [ ] **Step 6:** Commit `docs+status: v3 analytics`. (The controller writes `docs/v3-decisions.md` and updates the parent `ROADMAP.md` separately.)
