# Data sources: terms, attribution, limits

Checked 2026-12-12. Quotes are short excerpts; verdicts are about a free,
non-commercial public portfolio site (no ads, no resale) that displays live data
and stores positions for 7 days.

## OpenSky Network (flights, v1)

- API docs: https://openskynetwork.github.io/opensky-api/rest.html
- Terms of use: https://opensky-network.org/about/terms-of-use
  (could NOT be fetched: HTTP 403 to automated fetch; not read by us)
- **Verdict: UNCLEAR.** The API landing page says the API is for
  "research and non-commerical purposes" and "for commercial purposes, please
  contact us". A free non-commercial portfolio fits that wording, but the
  binding terms page was unreadable. A mirrored copy of the data agreement
  (secondary source, zenodo) limits use to non-profit research/education,
  internal testing, or government, which a public showcase site may not fit.
  Storing 7 days of positions and public redisplay are not addressed in
  anything we could read.
- Action: author reads the terms page in a browser; if unsure, email
  contact@opensky-network.org describing the project. Fallback per spec:
  adsb.lol / adsb.fi / airplanes.live.
- Attribution: no exact text found in readable sources. Provisional:
  "Flight data: The OpenSky Network, https://opensky-network.org" (the
  citation form used in their docs for publications). Confirm against terms.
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
- **Major v2 risk:** docs state aisstream.io "will be shut down on
  December 31, 2026 (UTC)", so v2 ships need another source.
- Auth: API key in the subscription message over WSS, server-side only
  ("Direct browser connections are not permitted"). New key creation is
  currently disabled.
- Limits: 3 connections per account, 3 per IP, 1 subscription update/s,
  200 MMSI filters, no SLA.
