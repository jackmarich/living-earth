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

## aisstream.io (ships, v2)

- Docs: https://aisstream.io/documentation
- Verdict: **UNCLEAR.** No terms on redistribution, commercial use or
  attribution on the docs page; separate terms page not checked.
- **Major v2 risk (confirmed from its own docs, re-fetched):** "aisstream.io
  will be deprecated and shut down on December 31, 2026 (UTC)." v2 ships need
  another source.
- Auth: API key in the subscription message over WSS, server-side only
  ("Direct browser connections are not permitted"). New key creation is
  currently disabled.
- Limits: 3 connections per account, 3 per IP, 1 subscription update/s,
  200 MMSI filters, no SLA.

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
