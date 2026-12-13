# Living Earth: Design

_Written 2026-12-12. Project #2 of the geo-projects series (see `../../../ROADMAP.md`)._

> **Revision 2026-12-13: flight source.** OpenSky's terms require a written license for any live product, so v1 flights come from **adsb.fi open data** instead (the fallback this design already named). adsb.fi has no public whole-world endpoint, so the collector tiles the globe into 250 NM circles and spends its 1 request/second on the busiest airspace first. Busy airspace refreshes every ~2–5 minutes and quiet airspace every ~30. The receiver (v4) later unlocks adsb.fi's feeder-only whole-world snapshot every 30 s. Details: `docs/data-sources.md`. Sections below are updated where OpenSky was named.
>
> **Revision 2026-12-13 (final review): adsb.fi refresh cadence.** The intervals above (and the first version of the scheduler) asked for more than 1.1 req/s over ~1,180 tiles, while the collector actually managed ~0.63 req/s (it slept 1.1 s *after* each request). Every interval stretched 1.8–3×, so tiles with 1–9 planes went 1,100–2,000 s between refreshes, past the 900 s aircraft expiry. Now: request starts are fixed-rate at 1.1 s (never faster), and the tiers are 50+ planes every 2.5 min, 10–49 every 5 min, 1–9 every 7.5 min, empty every 60 min. A realistic mix needs ~0.80 req/s against a 0.85 req/s budget, and sparse tiles refresh well inside the 900 s expiry (unchanged). `health:adsbfi` and the status page report demand, budget and how far intervals are stretched. The feeds section below is updated.

## Intent

Living Earth is a public website showing a dark 3D globe with everything moving on the planet right now: planes, ships, earthquakes, wildfires and storms. It updates live, and you can click anything to learn about it.

**Why it exists:** It's a resume project. The author already shipped drawtheflag.com, a geography game web app, which shows full-stack skill. This project has to show something new: **data engineering**. That means real-world data streaming in continuously, a pipeline that cleans and stores it reliably, and analytics on top. The globe is the two-second hook that makes a recruiter stop. The pipeline underneath is what an interviewer asks about.

**What success looks like:**
- A public URL that's always up, which a recruiter can open and immediately say "whoa."
- A 30–60 second demo video for LinkedIn and the resume.
- A README and a public status page that let an engineer see the pipeline's real numbers: events per second, uptime, data volume.
- Resume line: *Designed a real-time pipeline ingesting N events/sec from 5 global data feeds, with anomaly detection and a live 3D visualization.*

## Goals, non-goals, anti-goals

**Goals**
- Ingest several free public feeds continuously, 24/7, unattended.
- Show them live on a smooth, good-looking 3D globe.
- Turn free-tier rate limits into engineering features (predicting motion between updates, merging sources, managing the data allowance) rather than paying around them.
- Expose the pipeline's own health publicly as part of the showcase.

**Non-goals**
- User accounts, saved views, notifications or alerts sent to people.
- Flight routes and origin/destination airports (the free flight data doesn't include them).
- Long-term historical archive. Positions are kept 7 days, events like earthquakes kept indefinitely.
- Mobile-first design. It should work on a phone, but desktop is the main target.
- Satellite ship coverage of the open ocean (paid; see Constraints).

**Anti-goals: things that make it a failure even if it technically works**
- **The demo is down when a recruiter opens the link.** Reliability beats features.
- **Planes jump or teleport** between updates. Motion must look continuous.
- **It looks like a tutorial clone**: a default map with dots. The visual polish has to be real.
- **It pretends to have coverage it doesn't.** Empty ocean for ships is shown honestly, not hidden or faked.
- **Over-engineering that can't be justified in an interview** (e.g. Kafka on one machine).

## Constraints

- **Budget:** Willing to spend money on reliability and polish (server ~$10–20/month, domain, an ADS-B receiver ~$80–120). Not on paid data feeds.
- **adsb.fi (flights, replaces OpenSky):** Public open-data endpoint, radius queries up to 250 NM, 1 request/second, no auth. Personal, non-commercial use, and the site must cite adsb.fi with a link. Feeders (people running a receiver) also get `/v2/snapshot`: every aircraft worldwide, once per 30 s, requested from the feeder's own IP.
- **OpenSky (flights; ruled out, kept for the record):** Registered free accounts get 4,000 API credits/day. A whole-world snapshot (`/api/states/all`) costs 4 credits, so about 1,000 world snapshots/day, or one every ~87 seconds. Authentication is OAuth2 client credentials. Remaining credits come back in the `X-Rate-Limit-Remaining` header, and a 429 response means the budget is spent. Smaller bounding boxes cost fewer credits.
- **aisstream.io (ships):** Free, global, delivered over a WebSocket after registering for an API key. You subscribe with bounding boxes. Coverage comes from land-based receivers only, so coasts and straits are full and open ocean is empty. The free tier may lag 1–3 minutes (unverified).
- **USGS (earthquakes), NASA FIRMS (fires), NOAA/NHC (storms):** Simple public feeds with no meaningful limits for this use. FIRMS needs a free map key.
- **Data terms:** Each source has attribution and usage terms. The site must show attribution for every source in the UI and README. **The builder reads OpenSky's and aisstream's terms in week one, before writing the flight collector.** OpenSky in particular is aimed at non-commercial/research use, which a free portfolio project should fit. **Fallback (Claude's call):** if OpenSky's terms rule out a public live display, use a free community ADS-B feed (adsb.lol, adsb.fi or airplanes.live, whichever has workable terms and limits). The collector, status page and pitch then adapt to that source's limits instead of OpenSky's credit budget. The same check applies to aisstream for v2.
- **Runs on one server.** Everything has to fit comfortably on a single small VPS (4 GB RAM target).

## Approaches considered

1. **Lean pipeline on one server (chosen).** Python collectors → Redis Streams → Postgres with TimescaleDB + PostGIS. FastAPI serves the site and pushes live updates. Everything runs under Docker Compose on one VPS. It uses the same design pattern as big-company streaming systems (producers, a durable queue, consumers), sized honestly for the job, and every piece can be explained in an interview.
2. **Big-company streaming stack (Kafka + Flink or similar).** Impressive keywords, but built for clusters. On one machine it eats memory and setup time with no visible benefit, and "why did you need Kafka?" is a hard interview question to answer well. Rejected.
3. **Managed cloud services (Supabase, Cloudflare Workers, etc.).** Less ops work, but the services do the engineering, which weakens the resume story. Rejected.

The stack was handed to Claude to pick. Python was chosen for the pipeline because projects #1, #3 and #4 are Python-heavy too.

## The design

### Architecture

```
 OpenSky ──┐
 aisstream ┤                                         ┌── live updates (WebSocket) ──► browser globe
 USGS ─────┼─► collectors ─► Redis Streams ─► writer ─► Postgres (Timescale + PostGIS)
 FIRMS ────┤   (Python,       (durable        │        │
 NOAA ─────┤    one per feed)  queue)          │        └── stats & replay queries ──► browser
 own Pi ───┘                                   └─► live state (in memory) ──► FastAPI
```

- **Collectors:** one small async Python process per feed. Each fetches or streams its source, converts records into one common event format, and pushes them onto a Redis stream. Collectors know nothing about the database or the website.
- **Redis Streams:** the buffer in the middle. If the database or API restarts, events wait in the stream rather than being lost. Adding a feed means adding a collector, nothing else changes.
- **Writer:** reads streams in batches and writes to Postgres. It's a consumer group, so it can restart without losing its place.
- **Live state:** the API process keeps the latest position of every entity in memory (fed from the same streams) and pushes changes to browsers.
- **Postgres:** TimescaleDB for time-series (positions over time, compressed after 1 day, deleted after 7) and PostGIS for spatial questions ("planes over the Atlantic").
- **FastAPI:** serves the frontend, REST endpoints for details, stats and replay, a WebSocket for live updates, and the status page data.

### Common event format

Every source is converted to the same envelope so downstream code doesn't care where data came from:

| Field | Meaning |
|---|---|
| `source` | `opensky`, `aisstream`, `usgs`, `firms`, `nhc`, `receiver` |
| `kind` | `aircraft`, `vessel`, `earthquake`, `fire`, `storm` |
| `entity_id` | Stable ID: ICAO24 hex for planes, MMSI for ships, the source's event ID otherwise |
| `observed_at` | When the source says it was observed (UTC) |
| `received_at` | When we received it (UTC); the gap between the two is data lag, shown on the status page |
| `lon`, `lat` | Position, WGS84 |
| `alt_m`, `speed_ms`, `heading_deg` | Optional motion fields |
| `attrs` | Source-specific extras as JSON (callsign, ship name, magnitude, etc.) |

### Feeds, in build order

**Flights (adsb.fi) — v1**
- Tile the world (lat −60° to 75°) into overlapping 250 NM circles. A scheduler picks the most overdue tile each 1.1 s (fixed rate, by request start): busy tiles (50+ planes) every 2.5 min, 10–49 every 5 min, 1–9 every 7.5 min, empty every 60 min. Steady-state demand must stay under 0.85 req/s for a realistic tile mix.
- Overlapping tiles return the same plane, so keep only the newest report per aircraft.
- Planes not seen for 15 minutes are removed from the live view.
- The status page shows tile coverage (tiles fetched in the last 10 minutes, median tile age) and scheduler load (demand vs budget, interval stretch).

_Original OpenSky plan, superseded:_
- Poll the whole world on a fixed interval sized to the credit budget (default 90 s, about 3,840 credits/day, leaving headroom).
- Track remaining credits from the response header. If credits run low, slow down rather than hit 429. Show the credit level on the status page.
- Planes not seen for 5 minutes are removed from the live view.
- **Later (v3):** smarter budgeting that polls busy regions (Europe, North America) more often than empty ones using smaller, cheaper bounding boxes.

**Earthquakes (USGS) — v1**
- Poll the "all earthquakes, past hour" GeoJSON feed every 60 s.
- USGS revises magnitudes after the fact, so upsert by event ID rather than insert.
- Keep earthquakes indefinitely (tiny data). The globe shows the last 24 hours.

**Ships (aisstream.io) — v2**
- One persistent WebSocket subscribed to the whole world, reconnecting with backoff when it drops.
- Ships report far more often than needed. Downsample to at most one stored position per ship per 60 s, but keep the live view current.
- Ship names and types arrive in separate static messages. Merge them into the ship's attributes.

**Fires (NASA FIRMS) — v2**
- Poll the latest detections (VIIRS, last 24 h) every 15 minutes. Satellites pass over a few times a day, so fires arrive in bursts. That's expected, not a bug.

**Storms (NOAA/NHC) — v2**
- Poll active tropical cyclones every 15 minutes, with their forecast track and cone.
- NHC covers the Atlantic and East Pacific. Other basins (JTWC) are a later extra.

**Own receiver (Raspberry Pi + RTL-SDR) — v4, built last**
- Built at the very end, once everything else is built (author's decision).
- Runs standard ADS-B decoding software and feeds adsb.fi (and optionally other networks). Being a feeder unlocks adsb.fi's whole-world snapshot every 30 s. That request must come from the feeder's IP, so the Pi fetches the snapshot and relays it to the server, replacing tile polling. It also sends decoded positions straight to a collector over the internet as source `receiver`.
- Planes seen by both OpenSky and the receiver are merged by ICAO24, keeping the newest position.
- The site shows "N planes currently tracked by my own antenna" and highlights its coverage circle.
- **Privacy (author's decision):** the antenna's exact location is never published. The coverage circle is centered on the author's city (city center, not home). The real coordinates live only in the server's secret config, never in the repo, the frontend, API responses or the demo video. Individual planes the receiver sees still show at their real positions.

### Smooth motion (the key flight feature)

Flight positions arrive about every 90 seconds, but planes have to move smoothly.
- Between updates, the browser predicts each plane's position from its last known position, speed and heading (dead reckoning along a great circle).
- When a new real position arrives, the plane **glides** from its predicted spot to the real one over a couple of seconds instead of jumping.
- Planes on the ground or with no velocity stay put.
- Ships use the same logic with their own speed and course.

This runs in the browser so the server only sends real data. The prediction function is pure and unit-tested.

### Live updates to the browser

- On connect, the browser gets a full snapshot of current entities, then receives batched changes every 2 seconds.
- 10,000+ planes make snapshots large. Send compact arrays rather than verbose JSON objects, compressed. The builder measures and picks the encoding (compact JSON vs MessagePack), aiming for an initial snapshot under ~1 MB.
- The browser can say which layers it has switched on, so it isn't sent data it hides.

### What someone sees

```
┌──────────────────────────────────────────────────────────────────────┐
│ LIVING EARTH                          ● LIVE   12:04:31 UTC   status │
│ ┌───────────┐                                         ┌────────────┐ │
│ │ LAYERS    │                                         │ RIGHT NOW  │ │
│ │ ✈ Flights │          (dark 3D globe, slowly         │ ✈ 9,842    │ │
│ │ ⛴ Ships   │           rotating until touched;       │ ⛴ 31,205   │ │
│ │ ◉ Quakes  │           planes as tiny glowing        │ ◉ M5.8     │ │
│ │ 🔥 Fires   │           arrows colored by altitude,   │   Tonga    │ │
│ │ 🌀 Storms  │           quakes as pulsing rings)      │ 🔥 4,120   │ │
│ └───────────┘                                         └────────────┘ │
│  ◄◄ ────────────────────────────●─ LIVE   (replay timeline, v2)      │
└──────────────────────────────────────────────────────────────────────┘
```

- **Globe:** MapLibre globe projection with a custom dark style; deck.gl layers on top. Slowly rotates on load until the visitor interacts.
- **Planes:** small arrows pointing along heading, colored by altitude.
- **Ships:** small dots colored by type (cargo, tanker, passenger, fishing).
- **Earthquakes:** pulsing rings sized by magnitude, colored by depth; recent ones pulse, older ones fade.
- **Fires:** glowing points colored by intensity.
- **Storms:** the storm's icon plus forecast track and cone.
- **Click anything:** a side panel with its details (callsign, origin country, altitude and speed; ship name and type; quake magnitude, depth, place and a USGS link; etc.).
- **"Right now" panel:** live counts and highlights, like largest quake in 24 hours, plus a few region stats from PostGIS (e.g. "flights over the Atlantic").
- **Replay (v2):** scrub the last 24 hours. Plays back stored positions at up to 60× speed. **Scope (Claude's call):** whole world and every layer, but at **one position per entity per minute** rather than every update. The browser fetches replay data in time chunks (e.g. 10-minute slices) and filters to what's in view when zoomed in. Motion between replay points uses the same glide/prediction logic as live. Expect roughly 10M plane positions plus ship positions per day at this resolution. The builder designs indexes and compression around that.
- **Attribution** for every source is always visible.

### Status page

Public, linked from the header. It's part of the showcase, aimed at engineers:
- Per feed: last successful fetch, events per minute, data lag (observed vs received), errors in the last 24 h.
- Flight tile coverage: tiles fetched in the last 10 minutes and median tile age.
- Total events ingested (today and all time), database size, uptime.

### Analytics and anomalies (v3)

Computed by a background job over recent data and shown as markers plus a small "Unusual right now" list:
- **Circling aircraft:** heading changes adding up to 360°+ within a short window (holding patterns, search patterns, emergencies).
- **Emergency squawks:** 7500/7600/7700 where the data includes them.
- **Ships going dark:** a ship that was reporting regularly in covered waters and then goes silent for a set time.
- **Port congestion:** count of slow/stopped ships inside port polygons, compared with that port's usual level.

Thresholds are tuned by looking at real data. The builder starts with sensible defaults.

### Milestones

| Version | Includes | Done when |
|---|---|---|
| **v1** | Flights + earthquakes, live globe, smooth motion, click details, "right now" panel, status page, deployed on a public HTTPS URL | It has run 7 days unattended with no gap over 10 minutes **caused by our own pipeline** in either feed, and 10,000 planes move smoothly (steady ~60 fps, never below 30) on a few-years-old laptop with integrated graphics |
| **v2** | Ships, fires, storms, 24-hour replay | All five feeds live for 7 days; replay works for any point in the last 24 h |
| **v3** | Anomaly detection | Anomalies appear on the globe and in the list |
| **v4** | Own ADS-B receiver (built last, once everything else is done) | Receiver planes show on the site, with the coverage circle blurred to the author's city |
| **Launch** | README with architecture diagram and real numbers, 30–60 s demo video, LinkedIn post | Published |

v1 alone must already be impressive and demo-able. Later versions can slip without making v1 a failure.

**Gaps and blame (Claude's call):** Outages at the source (OpenSky, USGS, etc. erroring or timing out) don't count against the "no gap" test. Gaps caused by our collectors, queue, writer or server do. So each collector records every failed fetch with its cause (upstream HTTP error/timeout vs. our own crash or backlog), and the status page shows upstream outages separately from our own.

**Performance target (Claude's call):** Because the target includes modest integrated graphics, motion prediction should run on the GPU (in deck.gl's shaders or attribute transitions) rather than recomputing 10,000 positions in JavaScript every frame, and visual effects stay light enough to hold the frame rate.

### Operations

- **Hosting:** one VPS (Hetzner or similar, ~4 GB RAM), Docker Compose for all services, Caddy for automatic HTTPS.
- **Deploys:** GitHub Actions builds and deploys on every push to the main branch.
- **Restarts:** every service restarts automatically if it crashes. Collectors back off and retry when a source is down.
- **Monitoring:** an external uptime checker pings the site and the status endpoint, alerting the author by email if the site or a feed goes quiet.
- **Backups:** nightly database backup for non-position data (earthquakes, storms, anomalies). Positions are disposable.
- **Secrets:** OpenSky client credentials, aisstream key and FIRMS key live in an environment file on the server, never in the repo.

### Testing

- Each collector's parser is tested against saved real responses (fixtures), so format changes are caught.
- The motion-prediction function has unit tests (straight line, crossing the antimeridian, near the poles, stationary).
- An end-to-end smoke test runs the pipeline against fixtures in Docker Compose: events go in, rows land in the database, and the WebSocket delivers them.

## Repository layout

```
2-living-earth/
├── collectors/   Python: one module per feed + the shared event format
├── writer/       Python: Redis Streams → Postgres
├── api/          Python: FastAPI, WebSocket, live state, stats, status
├── web/          React + TypeScript + Vite: globe, panels, status page
├── infra/        Docker Compose, Caddy, DB migrations, deploy workflow
└── docs/         this design, architecture diagram, README assets
```

## Decided by the author

- Living Earth is the first of the five projects.
- Willing to spend money on reliability and polish; engineer around free-feed limits rather than buying data.
- Stack and architecture handed to Claude, who chose approach 1 above.
- The receiver's location is blurred to the author's city on the public site.
- The receiver is built last (v4), once everything else is done.

## Left to the builder

- Exact visual style (colors, fonts, map style), within "dark, polished, not a default map."
- Encoding for live updates, chosen by measuring.
- Library choices within the stack (HTTP client, migration tool, state management, etc.).
- Anomaly thresholds, starting from sensible defaults and tuned on real data.
- Which region polygons to use for the "right now" stats.
