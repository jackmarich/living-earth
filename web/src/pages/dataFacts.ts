/**
 * Every number the "About the data" page (/data) states, each beside the file
 * and constant it comes from. tests/test_data_page_facts.py parses the
 * `export const NAME = <number>` lines here and checks each against its Python
 * source, so the page cannot drift from the code. Keep one value per line.
 */
import { feedHealth, type Status } from './statusModel'

// --- collectors -------------------------------------------------------------

/** collectors/usgs.py USGS_INTERVAL_S */
export const USGS_POLL_S = 60
/** collectors/tiles.py RADIUS_NM: adsb.fi answers circles of at most this radius. */
export const ADSBFI_RADIUS_NM = 250
/** collectors/tiles.py due_interval_s: tiles holding at least this many planes... */
export const ADSBFI_TIER_MIN_PLANES = [50, 10, 1, 0]
/** ...are refreshed this often (2.5, 5, 7.5 and 60 min). */
export const ADSBFI_TIERS_S = [150, 300, 450, 3600]
/** collectors/openwaters.py due_interval_s: tiles holding at least this many ships... */
export const OPENWATERS_TIER_MIN_SHIPS = [200, 1, 0]
/** ...are refreshed this often (2, 5 and 30 min). */
export const OPENWATERS_TIERS_S = [120, 300, 1800]
/** collectors/openwaters.py MAX_AGE_S: older ship reports are dropped. */
export const OPENWATERS_MAX_AGE_S = 1800
/** collectors/openwaters.py EMIT_EVERY: a ship is stored at most once per this. */
export const VESSEL_STORE_EVERY_S = 300
/** collectors/firms.py FIRMS_INTERVAL_S */
export const FIRMS_POLL_S = 900
/** collectors/gdacs.py GDACS_INTERVAL_S */
export const GDACS_POLL_S = 900

// --- live view ----------------------------------------------------------------

/** api/live_state.py AIRCRAFT_TTL_S: a plane leaves the map this long after its last report. */
export const AIRCRAFT_TTL_S = 900
/** api/live_state.py VESSEL_TTL_S */
export const VESSEL_TTL_S = 1800
/** api/live_state.py FIRE_TTL_S: a fire cell fades out over this long. */
export const FIRE_TTL_S = 86_400
/** api/live_state.py EARTHQUAKE_TTL_S */
export const EARTHQUAKE_TTL_S = 86_400
/** api/live_state.py STORM_TTL_S: a storm stays this long after GDACS's last update. */
export const STORM_TTL_S = 32_400

// --- storage --------------------------------------------------------------------

/** infra/db/migrations/001_init.sql add_retention_policy('positions', ...) */
export const POSITIONS_KEEP_DAYS = 7
/** infra/db/migrations/001_init.sql add_compression_policy('positions', ...) */
export const POSITIONS_COMPRESS_AFTER_DAYS = 1
/** api/replay.py REPLAY_WINDOW_S / 3600 */
export const REPLAY_HOURS = 24
/** infra/db/migrations/002_fires.sql add_retention_policy('fire_detections', ...) */
export const FIRES_KEEP_DAYS = 30
/** infra/db/migrations/002_fires.sql add_compression_policy('fire_detections', ...) */
export const FIRES_COMPRESS_AFTER_DAYS = 2
/** infra/db/migrations/001_init.sql add_retention_policy('fetches', ...): the log of every poll. */
export const FETCHES_KEEP_DAYS = 30
/** analytics/config.py PORT_COUNTS_KEEP_DAYS */
export const PORT_COUNTS_KEEP_DAYS = 30

// --- unusual activity (analytics/config.py, same names) ---------------------

export const EMERGENCY_INTERVAL_S = 60
export const EMERGENCY_WINDOW_S = 600
export const EMERGENCY_MIN_SPACING_S = 30
/** analytics/config.py EMERGENCY_CODES (keys) */
export const EMERGENCY_CODES = ['7500', '7600', '7700']

export const CIRCLING_INTERVAL_S = 120
export const CIRCLING_WINDOW_S = 1800
export const CIRCLING_MIN_SAMPLES = 8
export const CIRCLING_MAX_GAP_S = 360
/** 1,500 ft */
export const CIRCLING_MIN_MEDIAN_ALT_M = 457.2
export const CIRCLING_MIN_ALT_SAMPLES = 4
export const CIRCLING_MIN_PATH_KM = 40
export const CIRCLING_MIN_RATIO = 4

export const PORT_INTERVAL_S = 900
export const PORT_STOPPED_KN = 0.5
export const PORT_RECENT_S = 1800
export const PORT_LEARNING_H = 72
export const PORT_BASELINE_DAYS = 7
export const PORT_BASELINE_EXCLUDE_H = 6
export const PORT_BUSY_RATIO = 1.5
export const PORT_BUSY_MIN_EXTRA = 10
/** shared/major_ports.json: ports watched for congestion. */
export const MAJOR_PORTS_COUNT = 55

export const DARK_INTERVAL_S = 300
export const DARK_MIN_REPORTS = 6
export const DARK_HISTORY_S = 10_800
export const DARK_MIN_MEDIAN_KN = 3
export const DARK_MIN_SILENCE_S = 7200
export const DARK_MAX_SILENCE_S = 43_200
export const DARK_PORT_CLEARANCE_KM = 20
export const DARK_NEIGHBOUR_KM = 30
export const DARK_MIN_NEIGHBOURS = 3
/** Ships reporting in the last PORT_RECENT_S below which the vessel feed counts as down. */
export const VESSEL_FEED_MIN_RECENT = 5000
/** Dark ships also need the floor in every slice this long of the last DARK_MIN_SILENCE_S. */
export const VESSEL_FEED_SLICE_S = 1800

// --- helpers --------------------------------------------------------------------

const nf = new Intl.NumberFormat('en-US')

/** Seconds as words: 150 -> "2.5 min", 3600 -> "60 min", 7200 -> "2 h" with `hours`. */
export function minutes(sec: number): string {
  return `${nf.format(sec / 60)} min`
}
export function hours(sec: number): string {
  return `${nf.format(sec / 3600)} h`
}
/** Metres to feet, rounded to the nearest 100 ft: 457.2 -> "1,500 ft". */
export function feet(m: number): string {
  return `${nf.format(Math.round(m / 0.3048 / 100) * 100)} ft`
}

export const DATA_SECTIONS: { id: string; title: string }[] = [
  { id: 'flights', title: 'Flights' },
  { id: 'ships', title: 'Ships' },
  { id: 'earthquakes', title: 'Earthquakes' },
  { id: 'fires', title: 'Fires' },
  { id: 'storms', title: 'Storms' },
  { id: 'ports', title: 'Ports' },
  { id: 'unusual', title: 'Unusual activity' },
  { id: 'pipeline', title: 'How the pipeline works' },
  { id: 'storage', title: 'What we store, and for how long' },
  { id: 'credits', title: 'Credits and terms' },
]

/** The live line under "How the pipeline works", from /api/status. */
export function pipelineLine(status: Status | null, nowMs: number): string {
  if (!status || status.events_today == null) return 'Live numbers are unavailable right now.'
  const ok = status.feeds.filter((f) => feedHealth(f, nowMs) === 'ok').length
  return `${nf.format(status.events_today)} events collected today · ${ok} of ${status.feeds.length} feeds healthy`
}
