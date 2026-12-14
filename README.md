# Living Earth

Live flights, ships, earthquakes, wildfires and tropical cyclones on a smooth 3D globe, with a 24-hour replay. Real-time data pipelines feed it, and the GPU predicts motion between updates.

**Live: [earth.jackmarich.com](https://earth.jackmarich.com)** · [status](https://earth.jackmarich.com/status)

![Live flights over Europe on the globe](docs/img/globe-europe.jpg)

## What it is

Living Earth shows every aircraft adsb.fi can see, the ships Open Waters AIS tracks, every earthquake USGS reports, active wildfires from NASA FIRMS and tropical cyclones from GDACS, on a dark MapLibre globe. Click anything for details: a plane or ship gets a recent track, a ship's destination and ETA are looked up by your browser, a fire cell shows its detections, and a storm shows its track and forecast cone. A "right now" panel summarises the world, the timeline replays the last 24 hours of stored history, and a public status page says honestly whether each of the five feeds is healthy, and if not, whose fault it is.

### Features

- **Flights:** every aircraft adsb.fi can see, moved on the GPU between updates.
- **Ships:** AIS positions from Open Waters vector tiles, split into child tiles where a tile is busy so thinned areas are not silently hidden. Destination and ETA are fetched by your browser on click and never stored by this site. Destinations typed as UN/LOCODE port codes ("GBHRW") are shown as port names ("Harwich, United Kingdom").
- **Earthquakes:** the USGS past-hour feed, sized by magnitude.
- **Wildfires:** NASA FIRMS VIIRS detections (low confidence dropped), aggregated to 0.1 degree cells.
- **Tropical cyclones:** GDACS, with track and forecast cone. With none active the UI says "No active tropical cyclones", which is the normal case.
- **24-hour replay:** scrub back through stored history; entering replay clears the live data and leaving it reconnects and resyncs, so live and replayed data never mix.
- **Unusual activity:** four detectors flag emergency squawks, circling aircraft, ships gone dark and congested ports. They appear as pulsing rings on the globe, in an "Unusual right now" list and in the details of the thing involved. See [Unusual activity](#unusual-activity).
- **About the data (`/data`):** an honest page on what each feed covers, how fresh it is and what the detectors can and cannot say.
- **Status page:** per-feed freshness, lag and errors, split into upstream failures and ours, plus the health of each detector.

The point is the plumbing: five very different feeds are normalised into one `Event` format, streamed through Redis, stored in TimescaleDB/PostGIS, and pushed to the browser as a snapshot plus small deltas. Between updates the browser moves each plane itself, on the GPU.

## Unusual activity

A separate `analytics` container runs four SQL detectors over the stored positions, each on its own interval, and turns their hits into episodes in an `anomalies` table. The thresholds are named constants in `analytics/config.py`, mirrored on the [data page](https://earth.jackmarich.com/data#unusual).

- **Emergency squawk:** an aircraft whose latest report carries 7500, 7600 or 7700, and so does every report back to one at least 30 s older (overlapping receiver circles can return one report twice, seconds apart).
- **Circling:** an aircraft above 1,500 ft that flew at least 40 km inside a small area (path at least 4 times its farthest distance from the first sample) over 30 minutes.
- **Ship gone dark:** a vessel that was under way (median above 3 kn), then silent for 2 to 12 hours while 3 or more neighbours within 30 km kept reporting, and not near a major port. Nothing fires unless the ship feed itself had at least 5,000 ships in every 30 minutes of the last 2 hours.
- **Port congestion:** far more stopped ships near one of 55 major ports than that port's own 7-day usual count (at least 1.5 times and 10 more); a port shows "learning" until it has 72 hours of history. While the ship feed is down, the port and dark-ship detectors fail with a clear error instead: no count is stored, open alerts are kept, and /status shows them failing.

Health is judged per detector. If one stops (for example ships gone dark while the ship feed is down), its markers go dim and static, its times stop at the last check, and the list names it as paused; the other rules carry on. Only when all four stop does the UI show "Detection paused" and "—" rather than "none".

## Architecture

```mermaid
flowchart LR
    A[adsb.fi tiles] --> C[Collectors]
    U[USGS GeoJSON] --> C
    O[Open Waters AIS tiles] --> C
    F[NASA FIRMS CSV] --> C
    G[GDACS cyclones] --> C
    C -->|Event| R[(Redis Streams)]
    R -->|consumer group| W[Writer]
    W --> P[(Postgres + Timescale + PostGIS)]
    R -->|tail| L[API live state]
    P -.->|details, tracks, stats| API[FastAPI REST]
    P -->|recent positions| AN[Analytics: 4 detectors]
    AN -->|anomalies, port_counts| P
    AN -.->|detector health| R
    P -.->|anomalies, ports| API
    L -->|snapshot + 2 s deltas| WS[WebSocket /ws]
    WS --> B[Browser: deck.gl + MapLibre]
    P -.->|time-sliced history| RP[REST /api/replay]
    RP -->|24 h replay| B
    B -.->|ship destination and ETA on click| O
    B -->|GPU motion prediction| B
```

## Engineering highlights

- **Rate-limited tile scheduler.** adsb.fi has no world endpoint and allows 1 request per second, so the collector covers the globe with about 1,180 overlapping 250 NM circles and starts one request every 1.1 s (fixed rate), always on the most overdue tile. Tiles with 50+ planes are due every 2.5 min, 10–49 every 5 min, 1–9 every 7.5 min (well inside the 15 min expiry) and empty ocean hourly; a realistic mix needs about 0.80 req/s of a 0.85 req/s budget, and the status page shows demand and how far intervals stretch when it runs over. Overlaps are de-duplicated by aircraft, state survives restarts, and it never polls faster than the limit or with invalid parameters.
- **Consumer-group writer with poison-entry isolation.** The writer reads Redis Streams through a consumer group and acks only after the database commit. A batch that fails with a data error is retried entry by entry, so one malformed event is logged and dropped instead of stalling the stream. Connection errors leave entries pending and are recovered on retry.
- **GPU motion prediction with CPU parity.** Each plane is dead-reckoned in the vertex shader from its last report, speed and heading, so 10,000 aircraft animate with no per-frame CPU work. The same math lives in a TypeScript reference implementation, and a parity mode and unit tests check the two agree. Picking and globe occlusion use the predicted position.
- **Float32 time rebasing.** Epoch seconds as float32 resolve only to 128 s, which would make planes jump. Times are rebased to a per-layer epoch in float64 on the CPU, so the shader only subtracts small numbers.
- **Snapshot + delta protocol.** A client gets a full snapshot on connect, then batched changes every 2 s with columnar rows and rounded numbers. A slow client is dropped rather than allowed to back up the server, and a sleeping tab resyncs from a fresh snapshot instead of flying on stale predictions. The serialized snapshot is built at most once per tick, resyncs are limited to one per 2 s per client, and connections are capped, so one abusive socket can't stall deltas for everyone.
- **Tile splitting for ships.** Open Waters thins any tile with more than 2,000 vessels, which would silently hide ships. The scheduler detects a thinned tile and polls its four children instead, merging them back when they empty out, and keeps the report with the newest observation when a ship appears in overlapping tiles. It stays under the 600 requests/min limit and stores a ship at most once per 5 minutes.
- **De-duplicated fire ingest.** FIRMS re-serves the same 24 h file on every poll. Detections are keyed and checked against Redis so the stream and the database do not grow 96 times a day, and the live layer aggregates them to 0.1 degree cells that expire 24 h after their newest detection.
- **Empty is healthy.** GDACS answers HTTP 204 when no cyclone is active. That is recorded as a successful poll with zero events, not an error.
- **Replay without mixing.** Replay is time-sliced REST queries against a partial index on positions, driven by a browser-side clock that feeds the same per-kind stores as the live socket.
  One accepted approximation: storm markers replay from stored positions, but storm tracks and forecast cones come from the live `/api/storms/active` (today's advisory), so a storm that has since ended shows no track.
- **An honest status page.** Every poll is recorded in a `fetches` table as ok, `upstream` (the source failed) or `internal` (we failed). The status page shows both, and `scripts/gap_report.py` lists every gap over 10 minutes and labels it the same way. Upstream outages are not counted against us.

## Numbers

Measured locally, not on production.

| | |
|---|---|
| Snapshot, 10,000 aircraft | 755 KB raw JSON, 287 KB gzipped |
| Rendering | 120 fps with 10,000 synthetic planes on an Apple-silicon integrated GPU, measured with the synthetic ScatterplotLayer harness (`web/src/dev/SyntheticDemo.tsx`), not the production IconLayer |
| Live coverage | about 3,500 flights tracked over Europe a few minutes into a cold sweep |
| Ships | about 34,000 tracked (pleasure 8.9k, cargo 7.4k, other 6.2k, tug 3.1k, tanker 2.9k, passenger 2.8k, fishing 2.5k, high-speed 0.45k), measured on 2026-12-13 |
| Fires | about 18,500 active 0.1 degree cells from about 180k satellite detections a day (NOAA-20 and NOAA-21 VIIRS); Africa is the largest region at about 12k cells, measured on 2026-12-13 |
| Storms | 0 active tropical cyclones when measured on 2026-12-13 (the empty state) |
| Replay | `/api/replay/state` about 1.4 s; a 15 minute aircraft slice about 1 s for 75k rows, measured on 2026-12-13 on dev hardware |
| Detectors | On synthetic data in the dev database: circling 618 ms (150k rows, `EXPLAIN ANALYZE`), ships gone dark about 2.3 s (12 h of synthetic data, 5.1M vessel rows, measured in the final review), port count 1.3 ms. Each runs on its own interval with a statement timeout. Production numbers will be added after the soak |
| Tests | 459 Python unit, 104 Python integration (real Redis and Postgres), 261 web |

The flight rows are v1's measurements and the ship, fire, storm and replay rows come from a local dev stack with the live feeds. They are measurements, not guarantees.

<!-- update after 7-day soak -->

## Data attribution

- Flight data: [adsb.fi](https://adsb.fi). Open data for personal, non-commercial use.
- Earthquake data courtesy of the U.S. Geological Survey.
- Ship data: [Open Waters AIS](https://openwaters.io/ais/). Free for non-commercial use. A ship's panel also shows the per-ship upstream credit that Open Waters returns. Destination and ETA are fetched by the viewer's browser on click and never stored by this site.
- Port names: [UN/LOCODE](https://unece.org/trade/cefact/unlocode-code-list-country-and-territory) (UNECE), via the CSV republished at [datasets/un-locode](https://github.com/datasets/un-locode). Built into `web/public/ports.json` by `scripts/make_ports.py`.
- Fire data: [NASA FIRMS](https://firms.modaps.eosdis.nasa.gov) (VIIRS active fire detections, NOAA-20 and NOAA-21).
- Storm data: [GDACS](https://www.gdacs.org), the Global Disaster Alert and Coordination System.
- Flight routes (origin and destination): [adsbdb](https://www.adsbdb.com), route data by David Taylor and Jim Mason. Looked up by the viewer's browser on click and never stored by this site, because the route data may not be copied into other databases. Routes are matched by callsign and can be wrong.

Terms, limits and the sources that were rejected are in [`docs/data-sources.md`](docs/data-sources.md).

## Run locally

Needs Docker, Python 3.12 and Node 20.19+ (or 22.12+; Vite 8's minimum).

```bash
# Redis and TimescaleDB/PostGIS (set DB_PORT if 5432 is taken)
DB_PORT=5433 docker compose -f infra/docker-compose.dev.yml up -d

python3 -m venv .venv
.venv/bin/pip install -c constraints.txt -e ".[dev]"   # pinned versions

export DATABASE_URL=postgresql://living:living@localhost:5433/living
.venv/bin/python -m writer                       # applies migrations, stores events
.venv/bin/python -m collectors usgs adsbfi openwaters firms gdacs  # polls the live feeds
.venv/bin/uvicorn api.main:app --ws websockets   # API and /ws on :8000

cd web && npm install && npm run dev             # http://localhost:5173, proxies /ws and /api
```

Tests:

```bash
.venv/bin/python -m pytest                       # unit
DB_PORT=5433 DATABASE_URL=postgresql://living:living@localhost:5433/living \
  .venv/bin/python -m pytest -m integration      # needs the compose stack
(cd web && npm test)
```

Check a week of data for holes: `DATABASE_URL=... .venv/bin/python scripts/gap_report.py --since <ISO> --until <ISO>` (exits 1 on any internal or mixed gap).

## Deploy

One VPS, Docker Compose behind Caddy, CI to deploy. See [`docs/deploy.md`](docs/deploy.md).

## Roadmap

- **v2 (built):** ships, fires, storms and replay of the stored history.
- **v3 (built):** anomaly detection: emergency squawks, circling aircraft, ships gone dark and port congestion, plus the `/data` page.
- **v4:** my own ADS-B receiver as a primary source.

## License

Code: [MIT](LICENSE). Data belongs to its providers under the terms above; adsb.fi data is for personal, non-commercial use and Open Waters AIS is free for non-commercial use.
