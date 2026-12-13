/** /api/status types and small pure helpers for the status page. */
import type { Poll } from '../ui/usePoll'

export interface FeedStatus {
  source: string
  last_ok_at: string | null
  events_per_min: number | null
  median_lag_s: number | null
  errors_24h: { upstream: number; internal: number } | null
}

export interface Status {
  uptime_s: number
  events_total: number
  events_total_by_source: Record<string, number>
  db_size_bytes: number | null
  flight_coverage: { tiles: number | null; fetched_last_10min: number | null; median_age_s: number | null }
  feeds: FeedStatus[]
}

export type Health = { ok: boolean; failed?: string[]; checks?: Record<string, boolean> }

export const STATUS_POLL_MS = 10_000

export const FEED_NAMES: Record<string, { name: string; what: string; href: string }> = {
  adsbfi: { name: 'adsb.fi', what: 'Flights · tiled 250 NM radius queries', href: 'https://adsb.fi' },
  usgs: { name: 'USGS', what: 'Earthquakes · past-hour GeoJSON, 60 s', href: 'https://earthquake.usgs.gov' },
}

/** Freshness of a feed from its last successful fetch. */
export function feedHealth(f: FeedStatus, nowMs: number): 'ok' | 'stale' | 'down' | 'unknown' {
  if (!f.last_ok_at) return 'unknown'
  const age = (nowMs - Date.parse(f.last_ok_at)) / 1000
  if (!Number.isFinite(age)) return 'unknown'
  if (age < 180) return 'ok'
  if (age < 900) return 'stale'
  return 'down'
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
