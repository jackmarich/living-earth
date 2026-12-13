# Living Earth

Live flights and earthquakes on a smooth 3D globe, fed by real-time data pipelines and predicted on the GPU between updates.

**Live: [earth.jackmarich.com](https://earth.jackmarich.com)** · [status](https://earth.jackmarich.com/status)

![Live flights over Europe on the globe](docs/img/globe-europe.jpg)

## What it is

Living Earth shows every aircraft adsb.fi can see and every earthquake USGS reports, moving on a dark MapLibre globe. Click a plane or a quake for details and a recent track. A "right now" panel summarises the world, and a public status page says honestly whether each feed is healthy, and if not, whose fault it is.

The point is the plumbing: two very different feeds are normalised into one `Event` format, streamed through Redis, stored in TimescaleDB/PostGIS, and pushed to the browser as a snapshot plus small deltas. Between updates the browser moves each plane itself, on the GPU.

## Architecture

```mermaid
flowchart LR
    A[adsb.fi tiles] --> C[Collectors]
    U[USGS GeoJSON] --> C
    C -->|Event| R[(Redis Streams)]
    R -->|consumer group| W[Writer]
    W --> P[(Postgres + Timescale + PostGIS)]
    R -->|tail| L[API live state]
    P -.->|details, tracks, stats| API[FastAPI REST]
    L -->|snapshot + 2 s deltas| WS[WebSocket /ws]
    WS --> B[Browser: deck.gl + MapLibre]
    B -->|GPU motion prediction| B
```

## Engineering highlights

- **Rate-limited tile scheduler.** adsb.fi has no world endpoint and allows 1 request per second, so the collector covers the globe with about 1,180 overlapping 250 NM circles and starts one request every 1.1 s (fixed rate), always on the most overdue tile. Tiles with 50+ planes are due every 2.5 min, 10–49 every 5 min, 1–9 every 7.5 min (well inside the 15 min expiry) and empty ocean hourly; a realistic mix needs about 0.80 req/s of a 0.85 req/s budget, and the status page shows demand and how far intervals stretch when it runs over. Overlaps are de-duplicated by aircraft, state survives restarts, and it never polls faster than the limit or with invalid parameters.
- **Consumer-group writer with poison-entry isolation.** The writer reads Redis Streams through a consumer group and acks only after the database commit. A batch that fails with a data error is retried entry by entry, so one malformed event is logged and dropped instead of stalling the stream. Connection errors leave entries pending and are recovered on retry.
- **GPU motion prediction with CPU parity.** Each plane is dead-reckoned in the vertex shader from its last report, speed and heading, so 10,000 aircraft animate with no per-frame CPU work. The same math lives in a TypeScript reference implementation, and a parity mode and unit tests check the two agree. Picking and globe occlusion use the predicted position.
- **Float32 time rebasing.** Epoch seconds as float32 resolve only to 128 s, which would make planes jump. Times are rebased to a per-layer epoch in float64 on the CPU, so the shader only subtracts small numbers.
- **Snapshot + delta protocol.** A client gets a full snapshot on connect, then batched changes every 2 s with columnar rows and rounded numbers. A slow client is dropped rather than allowed to back up the server, and a sleeping tab resyncs from a fresh snapshot instead of flying on stale predictions. The serialized snapshot is built at most once per tick, resyncs are limited to one per 2 s per client, and connections are capped, so one abusive socket can't stall deltas for everyone.
- **An honest status page.** Every poll is recorded in a `fetches` table as ok, `upstream` (the source failed) or `internal` (we failed). The status page shows both, and `scripts/gap_report.py` lists every gap over 10 minutes and labels it the same way. Upstream outages are not counted against us.

## Numbers

Measured locally, not on production.

| | |
|---|---|
| Snapshot, 10,000 aircraft | 755 KB raw JSON, 287 KB gzipped |
| Rendering | 120 fps with 10,000 synthetic planes on an Apple-silicon integrated GPU, measured with the synthetic ScatterplotLayer harness (`web/src/dev/SyntheticDemo.tsx`), not the production IconLayer |
| Live coverage | about 3,500 flights tracked over Europe a few minutes into a cold sweep |
| Tests | 174 Python unit, 26 Python integration (real Redis and Postgres), 108 web |

<!-- update after 7-day soak -->

## Data attribution

- Flight data: [adsb.fi](https://adsb.fi). Open data for personal, non-commercial use.
- Earthquake data courtesy of the U.S. Geological Survey.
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
.venv/bin/python -m collectors usgs adsbfi       # polls the live feeds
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

- **v2:** ships, fires, storms and replay of the stored history.
- **v3:** anomaly detection and smarter request budgeting.
- **v4:** my own ADS-B receiver as a primary source.

## License

Code: [MIT](LICENSE). Data belongs to its providers under the terms above; adsb.fi data is for personal, non-commercial use.
