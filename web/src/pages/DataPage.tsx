/**
 * /data: "About the data". Where each feed comes from, what the map shows,
 * what is missing, what is stored and how the unusual-activity rules work.
 * Every number comes from ./dataFacts (kept in sync with the Python by
 * tests/test_data_page_facts.py). No MapLibre or deck.gl in this chunk.
 */
import type { ReactNode } from 'react'
import { ALTITUDE_LEGEND, DEPTH_LEGEND, FIRE_LEGEND, GROUND_COLOR, STORM_LEGEND, VESSEL_LEGEND } from '../layers/colors'
import { ANOMALY_NAME, ANOMALY_TYPES, anomalyCss, learningText, type AnomaliesResponse } from '../anomalies/model'
import { Attribution } from '../ui/Attribution'
import { Header } from '../ui/Header'
import { usePoll } from '../ui/usePoll'
import * as F from './dataFacts'
import { DATA_SECTIONS, feet, hours, minutes, pipelineLine } from './dataFacts'
import type { Status } from './statusModel'

const POLL_MS = 60_000

type Stops = readonly (readonly [number, string])[]

const gradient = (stops: Stops) => {
  const lo = stops[0][0]
  const hi = stops[stops.length - 1][0]
  const at = (v: number) => (((v - lo) / (hi - lo)) * 100).toFixed(1)
  return `linear-gradient(90deg, ${stops.map(([v, c]) => `${c} ${at(v)}%`).join(', ')})`
}

function Ramp({ stops, ticks, label }: { stops: Stops; ticks: string[]; label: string }) {
  return (
    <figure className="data-ramp" aria-label={label}>
      <div className="bar" style={{ background: gradient(stops) }} />
      <figcaption className="ticks mono">
        {ticks.map((t) => (
          <span key={t}>{t}</span>
        ))}
      </figcaption>
    </figure>
  )
}

function Swatches({ items, label }: { items: { label: string; css: string }[]; label: string }) {
  return (
    <ul className="data-swatches" aria-label={label}>
      {items.map((e) => (
        <li key={e.label}>
          <i style={{ background: e.css }} aria-hidden="true" />
          {e.label}
        </li>
      ))}
    </ul>
  )
}

function Ext({ href, children }: { href: string; children: ReactNode }) {
  return (
    <a href={href} target="_blank" rel="noreferrer">
      {children}
    </a>
  )
}

function Section({ id, children }: { id: string; children: ReactNode }) {
  const title = DATA_SECTIONS.find((s) => s.id === id)?.title ?? id
  return (
    <section id={id} className="data-section" aria-labelledby={`${id}-h`}>
      <h2 className="label" id={`${id}-h`}>
        {title}
      </h2>
      {children}
    </section>
  )
}

/** The five sub-parts every source section has. */
function Source(p: { what: ReactNode; how: ReactNode; see: ReactNode; missing: ReactNode; credit: ReactNode }) {
  return (
    <>
      <h3>What it is</h3>
      {p.what}
      <h3>How we get it</h3>
      {p.how}
      <h3>What you see</h3>
      {p.see}
      <h3>What's missing or misleading</h3>
      {p.missing}
      <h3>Credit and terms</h3>
      {p.credit}
    </>
  )
}

const [busyS, midS, sparseS, emptyS] = F.ADSBFI_TIERS_S
const [busyN, midN, sparseN] = F.ADSBFI_TIER_MIN_PLANES
const [shipBusyS, shipSomeS, shipEmptyS] = F.OPENWATERS_TIERS_S
const [shipBusyN] = F.OPENWATERS_TIER_MIN_SHIPS
const altTop = ALTITUDE_LEGEND[ALTITUDE_LEGEND.length - 1][0]
const depthTop = DEPTH_LEGEND[DEPTH_LEGEND.length - 1][0]
const fireLog = FIRE_LEGEND.map(([v, c]) => [Math.log10(v), c] as const)
const fireTicks = FIRE_LEGEND.map(([v], i) => (i === FIRE_LEGEND.length - 1 ? `${v} MW` : `${v}`))
const detectorEvery = [F.EMERGENCY_INTERVAL_S, F.CIRCLING_INTERVAL_S, F.DARK_INTERVAL_S, F.PORT_INTERVAL_S]
const every = (sec: number) => (sec === 60 ? 'every minute' : `every ${minutes(sec)}`)
const days = (n: number) => `${n} ${n === 1 ? 'day' : 'days'}`
const feedFloor = F.VESSEL_FEED_MIN_RECENT.toLocaleString('en-US')

function BackLink() {
  return (
    <p className="data-back">
      <a href="/">← Back to the globe</a>
    </p>
  )
}

export function DataPage() {
  const status = usePoll<Status>('/api/status', POLL_MS)
  const anomalies = usePoll<AnomaliesResponse>('/api/anomalies', POLL_MS)
  const learning = learningText(anomalies.data)
  const live = pipelineLine(status.data, status.at)

  return (
    <div className="status-page data-page">
      <Header state={null} page="data" />
      <main className="data-main">
        <BackLink />
        <h1>About the data</h1>
        <p className="data-lede">
          Everything on the globe comes from public feeds run by other people: volunteer receiver networks, government
          agencies and satellites. This page explains where each one comes from, what the colors and shapes mean, what
          the data can't show you, what this site keeps, and how the "Unusual right now" alerts are decided.
        </p>

        <nav className="data-toc" aria-label="On this page">
          <ol>
            {DATA_SECTIONS.map((s) => (
              <li key={s.id}>
                <a href={`#${s.id}`}>{s.title}</a>
              </li>
            ))}
          </ol>
        </nav>

        <Section id="flights">
          <Source
            what={
              <p>
                Most airliners and many smaller aircraft carry an ADS-B transponder, a radio that keeps broadcasting the
                plane's identity, position, altitude and speed. Volunteers around the world run small receivers that
                pick up those broadcasts and share them with <Ext href="https://adsb.fi">adsb.fi</Ext>, a community
                network.
              </p>
            }
            how={
              <>
                <p>
                  adsb.fi has no public "whole world" request. It only answers for a circle of up to{' '}
                  {F.ADSBFI_RADIUS_NM} nautical miles around a point (a nautical mile is 1.852 km), one request a
                  second. So the site covers the world with overlapping circles and always asks for the one most
                  overdue.
                </p>
                <p>
                  How often a circle is asked depends on how busy it was last time: every {minutes(busyS)} with{' '}
                  {busyN} or more planes, every {minutes(midS)} with {midN} to {busyN - 1}, every{' '}
                  {minutes(sparseS)} with {sparseN} to {midN - 1}, and every {minutes(emptyS)} when it was empty. A
                  plane seen in two circles is counted once.
                </p>
              </>
            }
            see={
              <>
                <p>
                  Each plane is colored by altitude. Grey means on the ground, or that the altitude is unknown. Between
                  reports your browser keeps each plane moving along its last known heading and speed, so what you see
                  between updates is a prediction. A plane leaves the map {minutes(F.AIRCRAFT_TTL_S)} after its last
                  report.
                </p>
                <Ramp
                  stops={ALTITUDE_LEGEND}
                  ticks={['0', feet(altTop / 2), feet(altTop)]}
                  label="Altitude colors, ground to cruise"
                />
                <Swatches
                  items={[{ label: 'On the ground or unknown', css: `rgb(${GROUND_COLOR.join(' ')})` }]}
                  label="Ground color"
                />
                <p>
                  Click a plane to see its recent track and, when one is known, its scheduled route (origin and
                  destination). The route comes from <Ext href="https://www.adsbdb.com">adsbdb</Ext>.
                </p>
              </>
            }
            missing={
              <>
                <p>
                  Receivers are on land and run by volunteers, so coverage is dense where many of them live and thin or
                  absent over the open ocean and remote areas. Military aircraft and some private ones don't broadcast
                  ADS-B, or switch it off, so they never appear.
                </p>
                <p>
                  Empty circles are only checked every {minutes(emptyS)}, so a plane flying into a quiet area can take
                  that long to show up. Positions in busy areas are up to a few minutes old.
                </p>
                <p>
                  Routes are matched by callsign, the flight number the crew uses on the radio. Callsigns get reused and
                  schedules change, so a route can be wrong or out of date; the panel labels it "scheduled" for that
                  reason. Your browser asks adsbdb for it directly when you click, and this site never stores it.
                </p>
              </>
            }
            credit={
              <p>
                Flight data: <Ext href="https://adsb.fi">adsb.fi</Ext>, open data for personal, non-commercial use,
                which must be cited with a link. Route data by David Taylor and Jim Mason via adsbdb; it may not be
                copied into other databases, which is why your browser fetches it rather than this site.
              </p>
            }
          />
        </Section>

        <Section id="ships">
          <Source
            what={
              <p>
                Ships broadcast AIS (Automatic Identification System): a radio message with the ship's identity,
                position, speed, course, type and the destination its crew typed in. Receivers on the coast pick these
                up, and <Ext href="https://openwaters.io/ais/">Open Waters AIS</Ext> collects them and publishes them as
                map tiles.
              </p>
            }
            how={
              <>
                <p>
                  The site asks for Open Waters' map tiles, each covering a square of the world. A tile with{' '}
                  {shipBusyN} or more ships is refreshed every {minutes(shipBusyS)}, one with fewer every{' '}
                  {minutes(shipSomeS)}, and an empty one every {minutes(shipEmptyS)}.
                </p>
                <p>
                  Where a tile is very crowded, Open Waters thins it and keeps only one ship in each small patch. When a
                  tile looks thinned, the site asks for its four smaller tiles instead, so busy straits and harbours
                  aren't silently emptied. Reports older than {minutes(F.OPENWATERS_MAX_AGE_S)} are dropped, and a ship
                  is stored at most once every {minutes(F.VESSEL_STORE_EVERY_S)}.
                </p>
              </>
            }
            see={
              <>
                <p>
                  Ships are colored by type. A moving ship is drawn as a hull pointing where it is heading. A ship that
                  is barely moving (slower than about 1 knot: moored, at anchor or drifting) is a round dot. A ship
                  leaves the map {minutes(F.VESSEL_TTL_S)} after its last report.
                </p>
                <Swatches items={VESSEL_LEGEND} label="Ship type colors" />
                <p>
                  Click a ship for its destination and ETA. Your browser asks Open Waters for those directly, and this
                  site never stores them. Destinations written as a port code are shown as the port's name (see{' '}
                  <a href="#ports">Ports</a>).
                </p>
              </>
            }
            missing={
              <>
                <p>
                  Coastal receivers only hear so far out to sea, so ships in the open ocean mostly vanish until they
                  come back into range. Ships can switch AIS off, and many small boats don't carry it at all.
                </p>
                <p>
                  Thinning can still hide some ships in the most crowded places. The destination and ETA are typed by
                  hand by the crew, and are often out of date, abbreviated or misspelled.
                </p>
              </>
            }
            credit={
              <p>
                Ship data: <Ext href="https://openwaters.io/ais/">Open Waters AIS</Ext>, free for non-commercial use. A
                ship's panel also shows the credit Open Waters gives for that ship's original source. The site switched
                to Open Waters because aisstream.io, the earlier option, shuts down on 31 December 2026.
              </p>
            }
          />
        </Section>

        <Section id="earthquakes">
          <Source
            what={
              <p>
                Networks of seismometers (instruments that record ground shaking) detect earthquakes, and the{' '}
                <Ext href="https://earthquake.usgs.gov">U.S. Geological Survey</Ext> (USGS) locates and publishes them
                for the whole world.
              </p>
            }
            how={
              <p>
                The site reads the USGS "past hour" feed every {F.USGS_POLL_S} seconds. USGS updates that feed every
                minute.
              </p>
            }
            see={
              <>
                <p>
                  Each quake is a ring at the point on the surface above it. Color shows depth, from shallow (felt most)
                  to deep. Size shows magnitude: each step up in magnitude doubles the ring's area. Quakes under an hour
                  old pulse, and older ones fade over {hours(F.EARTHQUAKE_TTL_S)}.
                </p>
                <Ramp
                  stops={DEPTH_LEGEND}
                  ticks={['0', `${depthTop / 2}`, `${depthTop} km deep`]}
                  label="Depth colors"
                />
              </>
            }
            missing={
              <p>
                The first report of a quake is often automatic. Its magnitude and location are usually revised
                afterwards, sometimes noticeably. The site picks up revisions USGS makes while the quake is still in the
                past-hour feed, but not later ones. Small quakes where seismometers are sparse may never be detected. A
                quake can reach the feed a while after it happened; the <a href="/status">status page</a> shows the
                typical delay.
              </p>
            }
            credit={
              <p>
                Most USGS information is public domain. Credit is requested, not required: "Earthquake data courtesy of
                the U.S. Geological Survey."
              </p>
            }
          />
        </Section>

        <Section id="fires">
          <Source
            what={
              <p>
                The VIIRS instrument on two weather satellites, NOAA-20 and NOAA-21, spots unusually hot places on the
                ground in 375 m squares. <Ext href="https://firms.modaps.eosdis.nasa.gov">NASA FIRMS</Ext> (Fire
                Information for Resource Management System) publishes these detections within hours of each pass.
              </p>
            }
            how={
              <p>
                FIRMS publishes one file per satellite with the last 24 hours of detections worldwide. The site checks
                them every {minutes(F.FIRMS_POLL_S)}, drops detections FIRMS rates as low confidence, and skips ones it
                has already seen. Detections are grouped into cells of 0.1° of latitude and longitude (about 11 km
                across at the equator).
              </p>
            }
            see={
              <>
                <p>
                  Each cell is colored by fire radiative power (FRP): how much heat the hottest detection in it gives
                  off, in megawatts (MW), on a scale where each step is ten times the last. Size shows how many
                  detections the cell holds. A cell fades over {hours(F.FIRE_TTL_S)} after its newest detection.
                </p>
                <Ramp stops={fireLog} ticks={fireTicks} label="Fire radiative power colors" />
              </>
            }
            missing={
              <p>
                Clouds and thick smoke hide fires from the satellite. A fire is only seen when a satellite passes over,
                so one that starts and goes out between passes is missed. Not every hot spot is a wildfire: gas flares,
                factories and other industrial heat show up too. A cell is a grid square, not the outline of a fire.
              </p>
            }
            credit={
              <p>
                Fire data: <Ext href="https://firms.modaps.eosdis.nasa.gov">NASA FIRMS</Ext>. NASA FIRMS data is open;
                we didn't find a separate licence page for these public files, so we show this credit.
              </p>
            }
          />
        </Section>

        <Section id="storms">
          <Source
            what={
              <p>
                <Ext href="https://www.gdacs.org">GDACS</Ext>, the Global Disaster Alert and Coordination System, lists
                active tropical cyclones (hurricanes, typhoons and cyclones are all the same kind of storm) with their
                track, forecast and an alert level for their likely impact.
              </p>
            }
            how={
              <p>
                GDACS updates about every 6 hours; the site checks every {minutes(F.GDACS_POLL_S)}. A storm leaves the
                map after two checks in a row without it, or {hours(F.STORM_TTL_S)} after GDACS last updated it.
              </p>
            }
            see={
              <>
                <p>
                  The storm's marker is colored by GDACS alert level. A solid line is the path it has taken, a dashed
                  line is the forecast path, and the shaded area is the uncertainty cone.
                </p>
                <Swatches items={STORM_LEGEND} label="GDACS alert level colors" />
              </>
            }
            missing={
              <p>
                Forecasts are uncertain, and the cone shows where the storm's centre may go, not how big the storm is.
                Most of the time there are no active tropical cyclones, so an empty Storms layer is normal. In the
                24-hour replay, storm positions are replayed but tracks and cones are today's.
              </p>
            }
            credit={
              <p>
                Storm data: <Ext href="https://www.gdacs.org">GDACS</Ext>. We didn't find a licence page; the data is
                shown with this credit on a free, non-commercial site.
              </p>
            }
          />
        </Section>

        <Section id="ports">
          <p>
            Ships often type their destination as a five-character UN/LOCODE, a United Nations code for trade and
            transport locations: two letters for the country and three for the place, so GBHRW is Harwich in the United
            Kingdom. The first time you click a ship, your browser downloads a list of these port codes once, and the
            ship panel shows the port's name instead of the code. Codes that aren't ports, or that the crew mistyped,
            are shown as typed.
          </p>
          <p>
            Separately, {F.MAJOR_PORTS_COUNT} of the world's major ports, each with a circle drawn around it, are
            watched for congestion (see <a href="#unusual">Unusual activity</a>).
          </p>
          <p className="dim">
            Credit:{' '}
            <Ext href="https://unece.org/trade/cefact/unlocode-code-list-country-and-territory">UN/LOCODE</Ext>{' '}
            (UNECE), which UNECE publishes free of charge, via the copy republished at{' '}
            <Ext href="https://github.com/datasets/un-locode">datasets/un-locode</Ext>. That republisher notes that the
            code list's own licence is not stated explicitly. The list is updated about twice a year.
          </p>
        </Section>

        <Section id="unusual">
          <p>
            A separate service reads the stored positions on a schedule and looks for four patterns. These are simple,
            published rules, not a judgement: most alerts have an innocent explanation, and each rule's common false
            alarms are listed with it. An alert ends when the pattern stops.
          </p>
          <Swatches
            items={ANOMALY_TYPES.map((t) => ({ label: ANOMALY_NAME[t], css: anomalyCss(t) }))}
            label="Unusual activity colors"
          />

          <h3>Emergency squawk</h3>
          <p>
            A pilot can set the transponder to one of three codes: {F.EMERGENCY_CODES[0]} (hijack),{' '}
            {F.EMERGENCY_CODES[1]} (radio failure) or {F.EMERGENCY_CODES[2]} (general emergency). A plane is flagged
            when its latest report in the past {minutes(F.EMERGENCY_WINDOW_S)} shows one of them, and so does every
            report back to one at least {F.EMERGENCY_MIN_SPACING_S} seconds older. A single report could be a misread,
            and where two of our receiver circles overlap the same report can arrive twice, seconds apart. Checked{' '}
            {every(F.EMERGENCY_INTERVAL_S)}.
          </p>
          <p className="dim">False alarms: codes set by mistake, or passed through while changing code.</p>

          <h3>Circling</h3>
          <p>
            A plane is flagged when, over the past {minutes(F.CIRCLING_WINDOW_S)}, it has at least{' '}
            {F.CIRCLING_MIN_SAMPLES} reports with no gap longer than {minutes(F.CIRCLING_MAX_GAP_S)}, its middle
            (median) altitude is at least {feet(F.CIRCLING_MIN_MEDIAN_ALT_M)} (reports without an altitude are ignored,
            and at least {F.CIRCLING_MIN_ALT_SAMPLES} must have one), it has flown at least {F.CIRCLING_MIN_PATH_KM} km,
            and that path is at least {F.CIRCLING_MIN_RATIO} times as long as the farthest it got from where it started.
            That last test catches orbits, racetracks and holding patterns but not a straight flight. Checked{' '}
            {every(F.CIRCLING_INTERVAL_S)}.
          </p>
          <p className="dim">
            False alarms: holding patterns near busy airports, training flights, aerial surveys and mapping, police,
            rescue and medical aircraft. Even the busiest areas are only refreshed every {minutes(busyS)}, so the steady
            reports this rule needs mostly happen in busy airspace. Quieter areas are refreshed every{' '}
            {minutes(midS)} or less often, too rarely to give {F.CIRCLING_MIN_SAMPLES} reports in{' '}
            {minutes(F.CIRCLING_WINDOW_S)}, so circling there is often missed.
          </p>

          <h3>Gone dark</h3>
          <p>
            A ship is flagged when it was under way (a median speed of at least {F.DARK_MIN_MEDIAN_KN} knots over at
            least {F.DARK_MIN_REPORTS} reports in the {hours(F.DARK_HISTORY_S)} before it went quiet), has then been
            silent for between {hours(F.DARK_MIN_SILENCE_S)} and {hours(F.DARK_MAX_SILENCE_S)}, was last seen more
            than {F.DARK_PORT_CLEARANCE_KM} km from any of the major ports, and at least {F.DARK_MIN_NEIGHBOURS}{' '}
            other ships within {F.DARK_NEIGHBOUR_KM} km have reported in the last {minutes(F.PORT_RECENT_S)}. That
            last test is there so a gap in the receivers isn't blamed on the ship. Checked {every(F.DARK_INTERVAL_S)}.
          </p>
          <p className="dim">
            False alarms: the ship may simply have sailed out of receiver range. Small vessels often carry lower-power
            AIS sets that are heard over shorter distances, so they drop out first. And where a single receiving station
            covers an area, the neighbours it still hears may be closer to it than the ship was. Switching AIS off is
            not proof of wrongdoing.
          </p>
          <p className="dim">
            Where a tile is crowded, Open Waters thins it to one ship per small patch, so one moving ship can drop out
            while its neighbours stay. Busy straits are not covered by the port rule, so this can happen there. If the
            ship feed itself drops (fewer than {feedFloor} ships reporting in {minutes(F.PORT_RECENT_S)}), no ship is
            flagged until the feed has had at least that many in every {minutes(F.VESSEL_FEED_SLICE_S)} of the last{' '}
            {hours(F.DARK_MIN_SILENCE_S)}, so an outage on our side is not blamed on the ships. Alerts already open
            are kept as they were, and the <a href="/status">status page</a> shows the rule as failing until then.
            The other rules carry on: on the globe only this rule's markers stop pulsing.
          </p>

          <h3>Port congestion</h3>
          <p>
            Every {minutes(F.PORT_INTERVAL_S)} the service counts the ships inside each major port's circle that are
            moving slower than {F.PORT_STOPPED_KN} knots and have reported in the last {minutes(F.PORT_RECENT_S)}. The
            port's usual level is the median of those counts over the past {days(F.PORT_BASELINE_DAYS)}, leaving out the
            latest {F.PORT_BASELINE_EXCLUDE_H} hours so a jam that is building up doesn't raise its own baseline. A port
            is busy when the count is at least {F.PORT_BUSY_RATIO} times its usual level and at least{' '}
            {F.PORT_BUSY_MIN_EXTRA} ships above it. Each port first needs {F.PORT_LEARNING_H} hours of counts before it
            gets a verdict.
          </p>
          {learning && <p className="data-live mono">{learning}</p>}
          <p className="dim">
            False alarms: anchorages inside the circle, holidays, weather and seasonal trades all shift what "usual"
            looks like, and a week is a short memory. While the ship feed is down (fewer than {feedFloor} ships
            reporting in {minutes(F.PORT_RECENT_S)}), no count is stored and no port is flagged, so an outage doesn't
            look like an empty port. Alerts already open are kept, and the status page shows the rule as failing.
          </p>
        </Section>

        <Section id="pipeline">
          <p>
            One collector program runs five collectors, one per source. They fetch the feeds on the schedules above and
            turn every report into the same event format. They put events on Redis Streams, a fast in-memory queue. A
            writer takes them off the queue and stores them in a PostgreSQL database with the TimescaleDB (time
            series) and PostGIS (geography) extensions. The API keeps the latest state in memory and sends your
            browser a snapshot when you connect, then small batches of changes every couple of seconds over a
            WebSocket. Details, tracks, replay and status are ordinary web requests.
          </p>
          <p>
            The unusual-activity service runs separately from the live view. It reads the database every{' '}
            {detectorEvery.map(minutes).join(', ')} depending on the rule, one query at a time, each with a time limit.
          </p>
          <p className="data-live mono">{live}</p>
          <p className="dim">
            Feed health, delays and errors are on the <a href="/status">status page</a>.
          </p>
        </Section>

        <Section id="storage">
          <ul className="data-list">
            <li>
              Flight, ship and storm positions: {days(F.POSITIONS_KEEP_DAYS)}, compressed after{' '}
              {days(F.POSITIONS_COMPRESS_AFTER_DAYS)}. The replay reaches back {F.REPLAY_HOURS} hours.
            </li>
            <li>
              Fire detections: {days(F.FIRES_KEEP_DAYS)}, compressed after {days(F.FIRES_COMPRESS_AFTER_DAYS)}.
            </li>
            <li>Earthquakes: kept, one record per quake.</li>
            <li>Storms: kept, the latest GDACS record for each storm.</li>
            <li>Unusual-activity alerts: kept, so past alerts stay visible.</li>
            <li>Port counts behind the congestion rule: {days(F.PORT_COUNTS_KEEP_DAYS)}.</li>
            <li>A log of every request to every feed, for the status page: {days(F.FETCHES_KEEP_DAYS)}.</li>
          </ul>
          <p>
            Ship destinations and ETAs, and flight routes, are fetched by your browser when you click and are never
            stored by this site.
          </p>
        </Section>

        <Section id="credits">
          <ul className="data-list">
            <li>
              Flight data: <Ext href="https://adsb.fi">adsb.fi</Ext>. Open data for personal, non-commercial use.
            </li>
            <li>Earthquake data courtesy of the U.S. Geological Survey.</li>
            <li>
              Ship data: <Ext href="https://openwaters.io/ais/">Open Waters AIS</Ext>. Free for non-commercial use.
            </li>
            <li>
              Port names:{' '}
              <Ext href="https://unece.org/trade/cefact/unlocode-code-list-country-and-territory">UN/LOCODE</Ext>{' '}
              (UNECE), via <Ext href="https://github.com/datasets/un-locode">datasets/un-locode</Ext>.
            </li>
            <li>
              Fire data: <Ext href="https://firms.modaps.eosdis.nasa.gov">NASA FIRMS</Ext> (VIIRS active fire
              detections, NOAA-20 and NOAA-21).
            </li>
            <li>
              Storm data: <Ext href="https://www.gdacs.org">GDACS</Ext>, the Global Disaster Alert and Coordination
              System.
            </li>
            <li>
              Flight routes (origin and destination): <Ext href="https://www.adsbdb.com">adsbdb</Ext>, route data by
              David Taylor and Jim Mason.
            </li>
          </ul>
          <p className="dim">
            This is a free, non-commercial portfolio site with no ads, and none of this data is resold.
          </p>
        </Section>

        <BackLink />
      </main>
      <Attribution />
    </div>
  )
}
