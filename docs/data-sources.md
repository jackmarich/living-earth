# Data sources: terms, attribution, limits

Checked 2026-12-12. Quotes are short excerpts; verdicts are about a free,
non-commercial public portfolio site (no ads, no resale) that displays live data
and stores positions for 7 days.

## OpenSky Network (flights, v1)

- API docs: https://openskynetwork.github.io/opensky-api/rest.html
- Terms of use: https://opensky-network.org/about/terms-of-use
  (could NOT be fetched: HTTP 403 to automated fetch; not read by us)
- **Verdict: NOT ALLOWED without a written license** (read in a browser by the
  author; automated fetch gets 403). General Terms of Use & Data License
  Agreement, section 3(vi): REST API is for non-profit research and educational
  use only; use "in any operational capacity" (explicitly including "integration
  into a live product, service, or automated system") needs a written license
  "regardless of the entity's non-profit status". Section 3(iii): no making the
  data available to others outside your institute. The API landing page agrees:
  "research and non-commerical purposes".
- Option for the author: request a written license from
  contact@opensky-network.org (not guaranteed). Without it, v1 uses a fallback
  feed (see Recommendation).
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

- Feed: https://earthquake.usgs.gov/earthquakes/feed/v1.0/geojson.php
- Credit policy: https://www.usgs.gov/information-policies-and-instructions/crediting-usgs
- **Verdict: ALLOWED.** "Most USGS information" is public domain, usable
  "without restriction". Credit is requested, not required.
- Attribution text: "Earthquake data courtesy of the U.S. Geological Survey."
  (form suggested by USGS: "(Product or data name) courtesy of the U.S.
  Geological Survey").
- Limits: feeds "Updated every minute"; no rate limit or polling rule stated
  on the feed page (it defers to the Feed Lifecycle Policy). 60 s polling is fine.
- Auth: none.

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

## Fallback flight feeds (ADSBexchange v2-compatible)

All three return the ADSBexchange v2 / readsb JSON shape. Fields (units from
the readsb README-json and ADSBx v2 docs): `hex` (ICAO, "~" prefix = non-ICAO),
`flight` (callsign, up to 8 chars, padded), `lat`/`lon` (deg), `alt_baro`
(FEET, or the string "ground"), `alt_geom` (feet), `gs` (KNOTS), `track`
(deg true, 0-359), `squawk`, `seen` and `seen_pos` (SECONDS before `now`),
top-level `now` (epoch; seconds or ms depending on server). Convert: m = ft*0.3048,
m/s = kt*0.514444. Nothing here is metric; the parser must convert and handle
"ground" and missing lat/lon.

### adsb.lol
- Docs: https://api.adsb.lol/docs (page content did not render for our fetcher),
  repo https://github.com/adsblol/api (BSD-3 covers code only; archived 2026-11-19).
- Terms/license for data: **unclear**, none readable. Repo: "Rate limits are
  dynamic based on the environment load"; no attribution rule stated.
- Base URL https://api.adsb.lol ; auth none now, but "an API key will be required
  in the future" (obtained by feeding).
- Whole-world endpoint / max radius: not confirmed (docs unreadable).
- Polling policy: only "If you get 4xx errors, you are doing something wrong."
- Archived repo is a sustainability risk.

### adsb.fi
- Terms: https://github.com/adsbfi/opendata (README)
- Verdict: **unclear, leans no.** "personal, non-commercial use only"; no
  selling/leasing the data. Public website redisplay and storage are not
  addressed. Commercial or higher rate: contact adsb.fi.
- Attribution: must cite adsb.fi and link its home page.
- Base: https://opendata.adsb.fi/api/ ; no auth.
- Rate limit: 1 request/second on public endpoints; 400/401/403/404/429
  responses count toward a temporary IP restriction.
- World: none public. `/v2/snapshot` (all aircraft, twice a minute) is
  feeder-only (IPs of receiver hosts). Radius: `/v3/lat/{lat}/lon/{lon}/dist/{nm}`,
  max 250 NM.

### airplanes.live
- Guide: https://airplanes.live/api-guide (direct fetch 403; facts below come
  from a search-result summary of that guide, secondary, **not verified verbatim**).
- Verdict: **unclear, leans allowed.** Reported as non-commercial use, no
  uptime guarantee, feeder access not currently required (may change). Public
  redisplay and 7-day storage not confirmed. Our site is non-commercial.
- Attribution: not found; credit "airplanes.live" anyway.
- Base: https://api.airplanes.live/v2/ ; no key. Rate limit 1 request/second.
- Radius: `/v2/point/{lat}/{lon}/{radius}` up to 250 nm. Whole-world endpoint:
  not found.
- Polling policy: not found beyond the 1 req/s limit.

## Decision (2026-12-13, controller; author delegated all calls)

**v1 flights use adsb.fi open data.** Verified in a browser on 2026-12-13:

- **adsb.fi** ([README](https://github.com/adsbfi/opendata/blob/main/README.md)): the public `v3/lat/{lat}/lon/{lon}/dist/{dist}` endpoint, up to 250 NM, 1 req/s. The terms say personal, non-commercial use, and you "must cite adsb.fi and include a link". The feeder-only `/v2/snapshot` returns every aircraft, refreshed twice a minute, and feeder IPs get access automatically (this is the v4 upgrade).
- **airplanes.live** ([terms](https://airplanes.live/terms-of-use/)): rejected. Its general terms forbid publicly displaying content, and compiling a database through systematic retrieval, without written permission. Paid API plans start at $25/month, but those terms still apply.
- **adsb.lol** ([API](https://www.adsb.lol/docs/open-data/api/), [sponsor](https://www.adsb.lol/sponsor)): the cleanest license (ODbL 1.0). But it allows 500 requests/day without a key and 7,200/day for feeders, paid plans cost €20–99/month for 6,000–18,000/day, and whole-world queries only come with the €499/month plan. That's too few requests for a live globe at a portfolio budget. It stays the backup source.

**Attribution shown on the site:** "Flight data: [adsb.fi](https://adsb.fi)" and "Earthquake data courtesy of the U.S. Geological Survey."

_The earlier recommendation below is superseded._

## Recommendation

**Use airplanes.live for v1 (author must first confirm its terms in a
browser, and ideally email the operator to confirm public display and
7-day storage), with adsb.fi as second choice** (same rate limit and radius,
explicit "personal, non-commercial" wording and a required credit link). Do not
build on adsb.lol until its docs/terms are readable and the archived repo's
future is clear. Keep OpenSky as an option only if a written license arrives.

No candidate has a public whole-world endpoint, so the collector must tile.
Max 250 NM (463 km) radius, 1 req/s: a circle covers about 673,000 km^2, so
full globe coverage needs roughly 1,000-1,500 circles with overlap (about
17-25 minutes per sweep at 1 req/s, too slow). Practical plan: tile only
where aircraft are (land plus main ocean tracks), about 300-500 circles,
swept at 1 req/s in 5-8 minutes; prioritise dense regions (US, Europe, East
Asia) every cycle and sparse ones less often. That makes v1 data minutes
old, not 90 s; the 5-minute "not seen" removal must become about 15 minutes,
and Task 5 pacing/status fields change accordingly. Overlapping circles
require de-duplicating by `hex` (keep the lowest `seen_pos`). Alternative
if tiling is rejected: ask airplanes.live/adsb.fi for a bulk or higher-rate
arrangement.
