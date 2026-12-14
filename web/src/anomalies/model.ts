/**
 * Unusual activity: the `/api/anomalies` shapes (api/anomalies.py) and the
 * words the UI uses for them. Pure functions, so the honest-wording rules
 * (paused / unknown are never "none") are unit tested.
 */
import type { RGB } from '../layers/colors'
import { DASH, fmtAgo } from '../ui/format'

export type AnomalyType = 'emergency' | 'circling' | 'dark_ship' | 'port_congestion'

export interface Anomaly {
  id: string
  type: AnomalyType
  entity_kind: 'aircraft' | 'vessel' | 'port'
  /** ICAO hex / MMSI; null for ports. */
  entity_id: string | null
  label: string
  /** Epoch seconds. */
  started_at: number
  updated_at: number
  ended_at: number | null
  lon: number
  lat: number
  /** Per type: see analytics/*.py. */
  details: Record<string, unknown>
  ended: boolean
}

export interface AnomaliesResponse {
  anomalies: Anomaly[]
  active: { total: number; by_type: Partial<Record<AnomalyType, number>> }
  /** Per detector: true when it stopped succeeding; null when unknown (Redis down). */
  stale_types: Record<AnomalyType, boolean | null>
  /** Per detector: its last successful run, epoch seconds; null if never or unknown. */
  checked_at_types: Record<AnomalyType, number | null>
  /** null when the port summary failed. */
  ports: { learning: number; total: number; ready_at: number | null } | null
}

export interface PortRow {
  code: string
  name: string
  country: string
  lon: number
  lat: number
  radius_km: number
  n: number | null
  at: number | null
  baseline: number | null
  status: 'learning' | 'normal' | 'busy'
  ready_at: number | null
}

export interface PortDetail extends PortRow {
  /** 24 h of counts, oldest first: [epochSec, ships stopped]. */
  history: [number, number][]
  stale: boolean | null
}

export const ANOMALIES_POLL_MS = 30_000

export const ANOMALY_COLOR: Record<AnomalyType, RGB> = {
  emergency: [255, 69, 58],
  circling: [255, 184, 0],
  dark_ship: [236, 72, 153],
  port_congestion: [56, 189, 248],
}

export const ANOMALY_NAME: Record<AnomalyType, string> = {
  emergency: 'Emergency squawk',
  circling: 'Circling',
  dark_ship: 'Gone dark',
  port_congestion: 'Port congestion',
}

/** Short names for the two-column Layers legend, where the full names don't fit. */
export const ANOMALY_SHORT_NAME: Record<AnomalyType, string> = {
  emergency: 'Emergency',
  circling: 'Circling',
  dark_ship: 'Gone dark',
  port_congestion: 'Busy port',
}

export const ANOMALY_TYPES = Object.keys(ANOMALY_NAME) as AnomalyType[]

export const anomalyCss = (t: AnomalyType) => `rgb(${ANOMALY_COLOR[t].join(' ')})`

/** "for <1 min", "for 12 min", "for 2 h 14 min", "for 3 h". */
export function fmtFor(sec: number): string {
  if (sec < 60) return 'for <1 min'
  const min = Math.floor(sec / 60)
  if (min < 60) return `for ${min} min`
  const h = Math.floor(min / 60)
  const m = min % 60
  return m === 0 ? `for ${h} h` : `for ${h} h ${m} min`
}

const num = (v: unknown): number | null => (typeof v === 'number' && Number.isFinite(v) ? v : null)
const str = (v: unknown): string | null => (typeof v === 'string' && v ? v : null)
const rounded = (v: unknown): string => {
  const n = num(v)
  return n == null ? DASH : String(Math.round(n))
}

/**
 * The rule types whose detector is live: the last poll worked and the API says that
 * detector is fresh. Each anomaly is judged by its own type, so dark ships pausing
 * (vessel feed down) leaves a 7700 live. Anomalies of other types are as of the
 * last check: durations stop there and markers do not pulse.
 */
export function liveTypes(r: AnomaliesResponse | null, error: string | null): AnomalyType[] {
  if (!r || error) return []
  return ANOMALY_TYPES.filter((t) => r.stale_types?.[t] === false)
}

const AS_OF = ', as of last check'

/** Seconds the episode has run: to its end, to now while live, else to the last check. */
function runSec(a: Anomaly, nowSec: number, live: boolean): number {
  const end = a.ended ? (a.ended_at ?? a.updated_at) : live ? nowSec : a.updated_at
  return Math.max(0, end - a.started_at)
}

/** "for 12 min". When not live it stops at the last check; the list says so once. */
export function anomalyDuration(a: Anomaly, nowSec: number, live: boolean): string {
  return fmtFor(runSec(a, nowSec, live))
}

/** The detail-panel sentence; when not live it ends ", as of last check" (there is room). */
export function anomalySummary(a: Anomaly, nowSec: number, live = true): string {
  const d = a.details
  const dur = anomalyDuration(a, nowSec, live) + (live || a.ended ? '' : AS_OF)
  switch (a.type) {
    case 'circling':
      return `Circling ${dur} — ${rounded(d.path_km)} km flown within ${rounded(d.radius_km)} km`
    case 'emergency':
      return `Squawking ${str(d.squawk) ?? DASH} (${str(d.meaning) ?? 'unknown code'}) ${dur}`
    case 'dark_ship':
      return `No AIS signal ${dur} — was making ${rounded(d.median_speed_kn)} kn`
    case 'port_congestion':
      return `${rounded(d.n)} ships stopped${live || a.ended ? '' : AS_OF} — usually about ${rounded(d.baseline)}`
  }
}

const CAVEAT: Record<AnomalyType, string> = {
  emergency: 'Pilots sometimes set these codes by mistake, or pass through one while changing code.',
  circling: 'Often a holding pattern, a survey or training flight, or a police or rescue aircraft.',
  dark_ship: 'The ship may have switched off AIS, or it may simply have left receiver range.',
  port_congestion:
    "Counts ships reporting under 0.5 kn within the port circle, compared with this port's usual level over the past week.",
}

export const anomalyCaveat = (type: AnomalyType): string | null => CAVEAT[type] ?? null

/** Every active anomaly on this aircraft or ship (a plane can squawk 7700 and circle). */
export function activeFor(list: Anomaly[], kind: 'aircraft' | 'vessel', id: string): Anomaly[] {
  return list.filter((a) => !a.ended && a.entity_kind === kind && a.entity_id === id)
}

const PORT_STATUS: Record<PortRow['status'], string> = {
  busy: 'Busier than normal',
  normal: 'Normal',
  learning: 'Learning',
}

export const portStatusText = (s: PortRow['status']): string => PORT_STATUS[s] ?? DASH

const isUnknown = (r: AnomaliesResponse) => ANOMALY_TYPES.some((t) => r.stale_types?.[t] == null)

/** Count shown next to the layer toggle. All paused or unknown is "—", never "none". */
export function unusualCountText(on: boolean, r: AnomaliesResponse | null, error: string | null): string {
  if (!on) return 'off'
  if (!r || error || isUnknown(r) || liveTypes(r, error).length === 0) return DASH
  return r.active.total === 0 ? 'none' : String(r.active.total)
}

const TIMES = 'times as of last check'

/**
 * One line above the list. All paused (or the poll failed): "Detection paused".
 * Redis down: "Detection status unknown". Some paused: "Paused: gone dark, ...".
 * Each carries the note that the list's times stop at the last check.
 */
export function unusualStatusText(r: AnomaliesResponse | null, error: string | null, nowSec: number): string | null {
  if (!r) return null
  const live = liveTypes(r, error)
  if (error || (!isUnknown(r) && live.length === 0)) {
    const checks = ANOMALY_TYPES.map((t) => r.checked_at_types?.[t]).filter((v): v is number => v != null)
    if (checks.length === 0) return 'Detection paused'
    return `Detection paused · ${TIMES}, ${fmtAgo(nowSec - Math.max(...checks))}`
  }
  if (isUnknown(r)) return `Detection status unknown · ${TIMES}`
  const paused = ANOMALY_TYPES.filter((t) => !live.includes(t))
  if (paused.length === 0) return null
  return `Paused: ${paused.map((t) => ANOMALY_NAME[t].toLowerCase()).join(', ')} · ${TIMES}`
}

const DAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat']
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']

export function learningText(r: AnomaliesResponse | null): string | null {
  const p = r?.ports
  if (!p || p.learning <= 0) return null
  const base = 'Port congestion: learning normal levels'
  if (p.ready_at == null) return base
  const d = new Date(p.ready_at * 1000)
  return `${base}; ready about ${DAYS[d.getUTCDay()]} ${d.getUTCDate()} ${MONTHS[d.getUTCMonth()]}`
}

/** SVG path for a sparkline, x by time. Empty under 2 points; a flat series sits at mid-height. */
export function sparkPath(history: [number, number][], w: number, h: number): string {
  if (history.length < 2) return ''
  const t0 = history[0][0]
  const t1 = history[history.length - 1][0]
  const ys = history.map(([, n]) => n)
  const lo = Math.min(...ys)
  const hi = Math.max(...ys)
  const r = (v: number) => Math.round(v * 10) / 10
  return history
    .map(([t, n], i) => {
      const x = t1 > t0 ? ((t - t0) / (t1 - t0)) * w : (i / (history.length - 1)) * w
      const y = hi > lo ? h - ((n - lo) / (hi - lo)) * h : h / 2
      return `${i === 0 ? 'M' : 'L'}${r(x)},${r(y)}`
    })
    .join('')
}
