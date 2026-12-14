/** /api/status types and small pure helpers for the status page. */
import type { Poll } from '../ui/usePoll'

export interface FeedStatus {
  source: string
  last_ok_at: string | null
  events_per_min: number | null
  median_lag_s: number | null
  errors_24h: { upstream: number; internal: number } | null
}

export interface FlightCoverage {
  tiles: number | null
  fetched_last_10min: number | null
  median_age_s: number | null
  /** Requests/s needed to refresh every tile on its due interval. */
  demand_rps: number | null
  /** Target steady-state request rate. */
  budget_rps: number | null
  /** Median overdue factor of recent picks: <= 1 on time, 2 = intervals twice as long as planned. */
  stretch: number | null
}

export interface DetectorStatus {
  name: string
  interval_s: number | null
  last_ok_at: string | null
  last_error_at: string | null
  last_error: string | null
  last_n: number | null
  duration_ms: number | null
}

export interface Component {
  name: string
  detectors: DetectorStatus[]
}

/** Counters are null when Redis is unreachable. */
export interface Status {
  uptime_s: number
  events_total: number | null
  events_today: number | null
  events_total_by_source: Record<string, number | null>
  db_size_bytes: number | null
  flight_coverage: FlightCoverage
  feeds: FeedStatus[]
  components?: Component[]
}

export type Health = { ok: boolean; failed?: string[]; checks?: Record<string, boolean> }

export const STATUS_POLL_MS = 10_000

export interface FeedMeta {
  name: string
  what: string
  href: string
  /** How often the collector polls, when slower than the default thresholds assume. */
  pollS?: number
  /** Shown under the feed: why a quiet row can still be healthy. */
  note?: string
}

export const FEED_NAMES: Record<string, FeedMeta> = {
  adsbfi: { name: 'adsb.fi', what: 'Flights · tiled 250 NM radius queries', href: 'https://adsb.fi' },
  usgs: { name: 'USGS', what: 'Earthquakes · past-hour GeoJSON, 60 s', href: 'https://earthquake.usgs.gov' },
  openwaters: {
    name: 'Open Waters AIS',
    what: 'Ships · vector tiles, split where busy',
    href: 'https://openwaters.io/ais/',
  },
  firms: {
    name: 'NASA FIRMS',
    what: 'Fires · VIIRS 24 h CSVs, polled every 15 min',
    href: 'https://firms.modaps.eosdis.nasa.gov',
    pollS: 900,
    note: 'Bursty: the files change in satellite passes, so many polls find nothing new and events per minute swing.',
  },
  gdacs: {
    name: 'GDACS',
    what: 'Tropical cyclones · event list, polled every 15 min',
    href: 'https://www.gdacs.org',
    pollS: 900,
    note: 'Rare: no active storms is the normal state and healthy (0 events is a successful poll).',
  },
}

/**
 * Freshness of a feed from its last successful fetch. The default is for
 * feeds polled every minute or so; a slow poller gets proportionally longer.
 */
export function feedHealth(f: FeedStatus, nowMs: number): 'ok' | 'stale' | 'down' | 'unknown' {
  if (!f.last_ok_at) return 'unknown'
  const age = (nowMs - Date.parse(f.last_ok_at)) / 1000
  if (!Number.isFinite(age)) return 'unknown'
  const poll = FEED_NAMES[f.source]?.pollS ?? 0
  if (age < Math.max(180, 2.5 * poll)) return 'ok'
  if (age < Math.max(900, 4 * poll)) return 'stale'
  return 'down'
}

export const DETECTOR_NAMES: Record<string, { name: string; what: string }> = {
  emergency: { name: 'Emergency squawk', what: 'Aircraft broadcasting 7500, 7600 or 7700' },
  circling: { name: 'Circling aircraft', what: 'Flying a loop: long path over a small area' },
  dark_ship: { name: 'Ship gone dark', what: 'A vessel stopped reporting while neighbours still do' },
  port_congestion: { name: 'Port congestion', what: 'Far more ships near a major port than usual' },
}

/**
 * Freshness of a detector from its last successful run, in multiples of its own
 * interval. `last_error` is never cleared, so only `last_ok_at` counts here.
 */
export function detectorHealth(d: DetectorStatus, nowMs: number): 'ok' | 'stale' | 'down' | 'unknown' {
  if (!d.last_ok_at || !d.interval_s) return 'unknown'
  const age = (nowMs - Date.parse(d.last_ok_at)) / 1000
  if (!Number.isFinite(age)) return 'unknown'
  if (age <= 3 * d.interval_s) return 'ok'
  if (age <= 10 * d.interval_s) return 'stale'
  return 'down'
}

/** The last error, only while it is newer than the last success (it is never cleared). */
export function currentError(d: DetectorStatus): string | null {
  if (!d.last_error || !d.last_error_at) return null
  if (d.last_ok_at && Date.parse(d.last_error_at) <= Date.parse(d.last_ok_at)) return null
  return d.last_error
}

/** Median lag: seconds with one decimal under 2 min, then minutes (USGS lag is often ~30 min). */
export function fmtLag(sec: number | null): string {
  if (sec == null || !Number.isFinite(sec)) return '\u2014'
  if (sec < 120) return `${sec.toFixed(1)} s`
  return `${Math.round(sec / 60)} min`
}

/** /api/healthz answers 503 with a JSON body when degraded: that is data, not an error. */
export const HEALTH_ACCEPT_STATUS = [503] as const

export interface Tile {
  value: string
  sub: string
  tone?: 'ok' | 'bad'
}

const CHECKS = 'redis · postgres · stream tail'

/**
 * The API tile. Only the latest poll counts: if it failed, earlier health
 * is stale and the tile says so instead of staying green.
 */
export function apiHealthTile(p: Poll<Health>): Tile {
  if (p.error) return { value: 'Unreachable', tone: 'bad', sub: `health check failed: ${p.error}` }
  if (!p.data) return { value: '—', sub: CHECKS }
  if (p.data.ok) return { value: 'Healthy', tone: 'ok', sub: CHECKS }
  const failed = p.data.failed?.length
    ? p.data.failed
    : Object.entries(p.data.checks ?? {}).filter(([, ok]) => !ok).map(([k]) => k)
  return { value: 'Degraded', tone: 'bad', sub: failed.length ? `failing: ${failed.join(', ')}` : 'failing: unknown' }
}

/** Intervals stretched past this are worth flagging (a little overshoot is normal). */
export const STRETCH_WARN = 1.25

/** The adsb.fi scheduler's load: demand vs budget, and whether tiles run late. */
export function schedulerLoad(cov: FlightCoverage | undefined): { tone: 'ok' | 'amber' | null; value: string; sub: string } {
  const demand = cov?.demand_rps
  const budget = cov?.budget_rps
  if (demand == null || budget == null) return { tone: null, value: '\u2014', sub: 'no scheduler data yet' }
  const value = `${demand.toFixed(2)} / ${budget.toFixed(2)} req/s`
  const stretch = cov?.stretch
  const late = stretch != null && stretch > STRETCH_WARN
  const sub = late ? `intervals stretched ${stretch.toFixed(1)}×` : demand > budget ? 'demand over budget' : 'intervals on schedule'
  return { tone: late || demand > budget ? 'amber' : 'ok', value, sub }
}
