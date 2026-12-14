# Data sources: terms, attribution, limits

Checked 2026-12-12. Quotes are short excerpts; verdicts are about a free,
non-commercial public portfolio site (no ads, no resale) that displays live data
and stores positions for 7 days.

## OpenSky Network (flights): REJECTED, not used in v1

- API docs: https://openskynetwork.github.io/opensky-api/rest.html
- Terms of use: https://opensky-network.org/about/terms-of-use
  (automated fetch returns HTTP 403; the text below was read in a browser by
  the controller and passed to us)
- **Verdict: NOT ALLOWED without a written license.** General Terms of Use & Data License
  Agreement, section 3(vi): REST API is for non-profit research and educational
  use only; use "in any operational capacity" (explicitly including "integration
  into a live product, service, or automated system") needs a written license
  "regardless of the entity's non-profit status". Section 3(iii): no making the
  data available to others outside your institute. The API landing page agrees:
  "research and non-commerical purposes".
- Option for the author: request a written license from
  contact@opensky-network.org (not guaranteed). Without it, v1 uses adsb.fi
  (see Decision).
- Citation (section 4(i)): publications must cite Schafer et al., "Bringing up
  OpenSky: A large-scale ADS-B sensor network for research", IPSN 2014; may add
  "The OpenSky Network, http://www.opensky-network.org".
- Auth: OAuth2 client credentials (registered free account).
- Token endpoint (confirmed):
  `https://auth.opensky-network.org/auth/realms/opensky-network/protocol/openid-connect/token`
- Limits: standard user 4,000 credits, refilled "Daily"; global /states/all
  costs 4 credits; 429 when credits run out; each endpoint group has its own
  quota. Active feeders 8,000/day; licensed users 14,400/hour.
- Credit reset time of day: **not found** (docs say only "Daily").
- `X-Rate-Limit-Remaining` on /states/all: **confirmed** documented
  ("shows your remaining balance").
- Warning from docs: hyperscaler IPs (AWS etc.) may be blocked; multiple
  accounts get banned. Check the VPS provider is not a hyperscaler.

## USGS Earthquake feeds (v1)

- Feed: `https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/all_hour.geojson`
  (feed index: https://earthquake.usgs.gov/earthquakes/feed/v1.0/geojson.php)
- Credit policy: https://www.usgs.gov/information-policies-and-instructions/crediting-usgs
- **Verdict: ALLOWED.** "Most USGS information" is public domain, usable
  "without restriction". Credit is requested, not required.
- Attribution text: "Earthquake data courtesy of the U.S. Geological Survey."
  (form suggested by USGS: "(Product or data name) courtesy of the U.S.
  Geological Survey").
- Limits: feeds "Updated every minute"; no rate limit or polling rule stated
  on the feed page (it defers to the Feed Lifecycle Policy). 60 s polling is fine.
- Auth: none.

## adsbdb (flight routes, added 2026-12-13)

- What: origin/destination airports and airline for a callsign. `GET https://api.adsbdb.com/v0/callsign/{CALLSIGN}` returns `response.flightroute.{airline,origin,destination}`; unknown callsigns return 404. CORS is open (`access-control-allow-origin: *`).
- Terms: no API terms or stated rate limit. The README says the route data (by David Taylor, Edinburgh, and Jim Mason, Glasgow) "may not be copied, published, or incorporated into other databases" without permission.
- How we use it: the browser calls adsbdb directly, only when a viewer clicks a plane, and keeps answers in memory for that page only. Nothing is stored or proxied by our server. The panel credits adsbdb and labels the route "scheduled", since routes are matched by callsign and can be wrong or out of date.
- CSP: `connect-src` allows `https://api.adsbdb.com`.

## Open Waters AIS (ships, CHOSEN for v2, added 2026-12-13)

- Page: https://openwaters.io/ais/
- Tiles: `GET https://ais.openwaters.io/v1/vessels/tiles/{z}/{x}/{y}`, anonymous Mapbox Vector Tiles (layer `vessels`, extent 4096, Point features). The collector decodes them with a hand-written MVT reader (no new dependency).
- Details: `GET https://ais.openwaters.io/v1/vessels/{mmsi}` returns destination, ETA, callsign, IMO, draught and an `attribution` object. CORS is `*`.
- Auth: none. No API key.
- Limits: 600 tile requests/min per address; tiles over 2,000 vessels are thinned (the collector splits busy tiles into children so ships are not hidden); 120 detail requests/min per viewer address.
- Terms: the free tier is non-commercial, which fits this site (no ads, no resale). Attribution: "Ship data: Open Waters AIS" linking https://openwaters.io/ais/, plus the per-ship upstream credit (`attribution` from the detail call, else the tile `source`) in the ship panel.
- How we use it: the collector sends `User-Agent: living-earth/2 (+https://earth.jackmarich.com)`, stays at about 2 request starts a second, drops features older than 30 minutes and anything that is not a vessel (base stations, aids to navigation), and stores a ship at most once per 5 minutes. The browser fetches the detail call directly on click, so destination and ETA are never proxied or stored by the server. CSP `connect-src` allows `https://ais.openwaters.io`.
- Why chosen: aisstream.io (below) shuts down on 2026-12-31, and Open Waters needs no key and offers anonymous tiles that suit a map.

## aisstream.io (ships): REJECTED, shuts down 2026-12-31

- Docs: https://aisstream.io/documentation
- Verdict: **UNCLEAR terms, and going away.** No terms on redistribution, commercial use or
  attribution on the docs page; separate terms page not checked.
- **Confirmed from its own docs, re-fetched:** "aisstream.io
  will be deprecated and shut down on December 31, 2026 (UTC)." That is why v2 ships use Open Waters.
- Auth: API key in the subscription message over WSS, server-side only
  ("Direct browser connections are not permitted"). New key creation is
  currently disabled.
- Limits: 3 connections per account, 3 per IP, 1 subscription update/s,
  200 MMSI filters, no SLA.

## NASA FIRMS (wildfires, CHOSEN for v2, added 2026-12-13)

- Site: https://firms.modaps.eosdis.nasa.gov
- Files (public, no key): `https://firms.modaps.eosdis.nasa.gov/data/active_fire/noaa-20-viirs-c2/csv/J1_VIIRS_C2_Global_24h.csv` and `.../noaa-21-viirs-c2/csv/J2_VIIRS_C2_Global_24h.csv`. Each is the last 24 hours of VIIRS 375 m active fire detections, worldwide.
- Auth: none for these public files (the keyed API is not used).
- Limits: no rate limit found for the public files. The collector polls every 15 minutes, sends conditional requests when the server supports them, and caps events per poll.
- Terms: NASA FIRMS data is open. Attribution: "Fire data: NASA FIRMS" linking https://firms.modaps.eosdis.nasa.gov. We did not read a separate license page for the public CSVs; the attribution is what we show.
- How we use it: drop `confidence == "low"`; de-duplicate detections (the same file is re-served every poll, so the stream and database must not grow 96 times a day); the live layer aggregates to 0.1 degree cells (about 18,500 active cells from about 180k detections a day, measured on 2026-12-13). Detections are stored for 30 days (compressed after 2 days), cells expire from the live view 24 hours after their newest detection.
- Why chosen: global, free, no key, and updated within hours of the satellite pass. The files change in bursts as satellites pass, so a quiet poll is normal.

## GDACS (tropical cyclones, CHOSEN for v2, added 2026-12-13)

- Site: https://www.gdacs.org
- Event list: `https://www.gdacs.org/gdacsapi/api/events/geteventlist/SEARCH?eventlist=TC&fromdate=<YYYY-MM-DD>&todate=<YYYY-MM-DD>`. **HTTP 204 means no events**, which is the normal case when no cyclone is active.
- Geometry: `https://www.gdacs.org/gdacsapi/api/polygons/getgeometry?eventtype=TC&eventid=<id>&episodeid=<ep>` (track and forecast cone). A storm is current when `properties.iscurrent == "true"`.
- Auth: none.
- Limits: none stated. GDACS updates about every 6 hours; the collector polls every 15 minutes. A bare HTTP client user agent times out, so the collector sends a browser-like one: `Mozilla/5.0 (compatible; living-earth/2; +https://earth.jackmarich.com)`.
- Terms: we did not find or read a license page; the data is shown with attribution "Storm data: GDACS" linking https://www.gdacs.org, for a free non-commercial site.
- How we use it: a storm ends (is removed from the live view at once) after 2 successful polls in a row without it, whether it is no longer current or the list is empty (one missing list is treated as a glitch). Otherwise it stays until 9 hours after its last GDACS update (`STORM_TTL_S`; GDACS revises about every 6 hours, sometimes late). A 204 is a successful empty poll.
- Why chosen: global. NHC covers only the Atlantic and eastern Pacific.

## Flight feeds considered after OpenSky was rejected

Response shape (readsb README-json and ADSBx v2 docs): `hex` (ICAO, "~" prefix
= non-ICAO), `flight` (callsign, up to 8 chars, padded), `lat`/`lon` (deg),
`alt_baro` (FEET, or the string "ground"), `alt_geom` (feet), `gs` (KNOTS),
`track` (deg true, 0-359), `squawk`, `seen` and `seen_pos` (SECONDS before
`now`). Convert: m = ft*0.3048, m/s = kt*0.514444. Handle "ground" and
missing lat/lon. See "adsb.fi response contract" for what was actually observed.

### adsb.fi (CHOSEN for v1)
- Terms: https://github.com/adsbfi/opendata (README). "personal, non-commercial
  use only"; no selling, renting or leasing the data. The README carries the
  same attribution text plus a link to the adsb.fi home page: cite adsb.fi and
  link https://adsb.fi.
- **Verdict: ALLOWED** for a personal, non-commercial portfolio with citation
  and a link. **Accepted risk:** the README does not address public redisplay
  or 7-day storage, so we rely on "personal, non-commercial" plus attribution.
  The author could email adsb.fi to confirm; adsb.fi may also suspend access
  at any time ("as-is", no warranty).
- Base: https://opendata.adsb.fi/api/ ; no auth.
- Rate limit: 1 request/second on public endpoints; 400/401/403/404/429
  responses count toward a temporary IP restriction.
- No public world endpoint. `/v2/snapshot` (all aircraft, twice a minute) is
  feeder-only (feeder IPs only; the v4 upgrade path). Public radius query:
  `/v3/lat/{lat}/lon/{lon}/dist/{nm}`, max 250 NM. (`/v2/lat/lon/dist` is
  deprecated.) Note: adsb.fi is a v3 endpoint; only the aircraft objects are
  ADSBexchange-v2/readsb-style.

### airplanes.live (REJECTED)
- Terms: https://airplanes.live/terms-of-use/ (our automated fetch got 403;
  per the controller's browser read, the general terms forbid publicly
  displaying content and compiling a database by systematic retrieval without
  written permission). Paid plans do not lift those terms.
- API facts (secondary): /v2/point up to 250 nm, 1 req/s, no key.

### adsb.lol (BACKUP)
- API: https://www.adsb.lol/docs/open-data/api/ ; sponsor/plans:
  https://www.adsb.lol/sponsor . Data license **ODbL 1.0** (per controller's
  browser read), so attribution and share-alike apply: credit adsb.lol and
  the ODbL license; derived databases fall under ODbL.
- Limits: 500 requests/day without a key, 7,200/day for feeders; paid plans
  EUR 20-99/month for 6,000-18,000/day; whole-world queries only on the
  EUR 499/month plan. Too few requests for a live globe at portfolio budget.
- Repo https://github.com/adsblol/api is archived (2026-11-19); BSD-3 covers
  code only; API keys are planned.

## Decision (2026-12-13, controller; author delegated all calls)

**v1 flights use adsb.fi open data.** Verified in a browser on 2026-12-13:

- **adsb.fi** ([README](https://github.com/adsbfi/opendata/blob/main/README.md)): the public `v3/lat/{lat}/lon/{lon}/dist/{dist}` endpoint, up to 250 NM, 1 req/s. The terms say personal, non-commercial use, and you "must cite adsb.fi and include a link". The feeder-only `/v2/snapshot` returns every aircraft, refreshed twice a minute, and feeder IPs get access automatically (this is the v4 upgrade).
- **airplanes.live** ([terms](https://airplanes.live/terms-of-use/)): rejected. Its general terms forbid publicly displaying content, and compiling a database through systematic retrieval, without written permission. Paid API plans start at $25/month, but those terms still apply.
- **adsb.lol** ([API](https://www.adsb.lol/docs/open-data/api/), [sponsor](https://www.adsb.lol/sponsor)): the cleanest license (ODbL 1.0). But it allows 500 requests/day without a key and 7,200/day for feeders, paid plans cost EUR 20-99/month for 6,000-18,000/day, and whole-world queries only come with the EUR 499/month plan. That's too few requests for a live globe at a portfolio budget. It stays the backup source.

**Attribution shown on the site:** "Flight data: [adsb.fi](https://adsb.fi)" and "Earthquake data courtesy of the U.S. Geological Survey."

### Collector coverage plan for Task 5 (matches the plan)

No public whole-world endpoint exists, so the collector tiles the world.
- Tile lat -60 to 75 with 250 NM (463 km) circles overlapping enough to cover
  everything: about 850-1,200 tiles (a hex grid of 463 km circles covers at
  most ~557,000 km^2 each, and the band is ~467 million km^2). A full first
  sweep at 1.1 s/tile takes ~16-22 minutes.
- Start one request per 1.1 s, fixed rate (stays under the 1 req/s limit),
  most overdue tile first. Refresh cadence by last observed count: >=50 planes
  every 2.5 min, 10-49 every 5 min, 1-9 every 7.5 min, 0 every 60 min, so a
  realistic mix needs ~0.80 req/s against a 0.85 req/s budget (revised
  2026-12-13; the first tiers needed more than 1.1 req/s).
- Overlapping circles return the same aircraft: de-duplicate by `hex`, keeping
  the record with the lowest `seen_pos`.
- Remove planes from the live view after 15 minutes without an update.
- Status page shows tile coverage (tiles fresh / total, oldest tile age)
  instead of credits.
- Never send requests that return 4xx; those count toward an IP restriction.

### adsb.fi response contract (one real request, 2026-12-13)

Request: `GET https://opendata.adsb.fi/api/v3/lat/51.47/lon/-0.45/dist/25`
(exactly one request made).
- Envelope key: **`ac`** (array; 12 aircraft). Other top-level keys: `msg`
  ("No error"), `now`, `total` (12), `ctime`, `ptime` (0).
- `now` = 1797138128002: **epoch milliseconds** (13 digits). `ctime` same.
- Aircraft with `alt_baro` = "ground" and `gs` 0.0 appear (including a ground
  vehicle, flight SQB09, type field "GND", and parked aircraft). Filter or
  flag these.
- Every one of the 12 aircraft had both `lat` and `lon` in this sample. That
  is one small sample, so the parser must still skip rows with no position.
- Not observed directly (the fetch tool summarised the JSON): the units of
  `alt_baro`, `alt_geom` and `gs`. Per readsb docs they are feet and knots;
  the sample showed `gs` as 0.0 and `alt_baro` as the string "ground". Task 5
  should assert units with a fixture from a real airborne response.
- `seen`/`seen_pos` are seconds before `now` (sample: 3.8, 55.7). Extra fields
  seen: category, RSSI, messages, distance, direction, registration, type.

## UN/LOCODE (port names, added 2026-12-13)

- What: UNECE's code list for trade and transport locations. Ships often type their destination as a 5-character UN/LOCODE (country + 3 characters, e.g. GBHRW = Harwich); the ship panel turns a known code into the port name.
- Where: the CSV republished at https://github.com/datasets/un-locode (`data/code-list.csv`, 7.3 MB). `scripts/make_ports.py` keeps only locations whose function marks them as a port and drops entries marked for deletion: 17,567 ports, about 365 KB, in `web/public/ports.json`. The browser fetches it once, the first time a ship is clicked. No server involvement.
- Terms: UNECE publishes UN/LOCODE free of charge; the republisher's own scripts are PDDL, and it notes the data's own licence is not stated explicitly. Credited in the README.
- Refresh: UN/LOCODE is updated about twice a year; re-run the script on a newer CSV.

## Major ports (UN/LOCODE, v3)

- What: the 55 ports whose congestion the analytics service watches, in `shared/major_ports.json` (`code`, `name`, `locode_name`, `country`, `lon`, `lat`, `radius_km`). Built by `scripts/make_major_ports.py path/to/code-list.csv`, from the same UN/LOCODE CSV as above; the CSV itself is not in the repo.
- Curated by hand: the script embeds a list of (code, display name, radius). It exits non-zero if a code is missing, marked for deletion or has no coordinates, or if two circles overlap. It never falls back silently.
- Why some famous codes are replaced: many well-known codes have no coordinates in UN/LOCODE (CNSHA, CNNGB, CNSZX, CNTAO, CNTSN, AEJEA, MAPTM, ESALG, ESVLC, GBFXT, USSAV, USSEA, CAVAN, TWKHH, JPNGO, INNSA, INMUN, OMSLL, KEMBA, NGAPP). The list uses the port-specific code that does, for example CNSHG (Yangshan) for Shanghai.
- Dropped: `ARBUE` (its coordinate is about 27 km inland of the port) and `USLAX` (downtown Los Angeles; `USLGB` covers San Pedro Bay).
- Radius: 15 km by default (40 ports). Overrides for large or spread-out harbours: 20 km (11 ports), 25 km (Singapore, Brisbane), 35 km (Rotterdam) and 40 km (Houston). The coordinate is one point in the harbour, so the circle is an approximation of the port area.
- Terms: as for UN/LOCODE above.
