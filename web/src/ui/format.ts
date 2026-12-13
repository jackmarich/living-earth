/** Display formatting for data values. Every unknown shows as an em dash. */

export const DASH = '—'
const nf = new Intl.NumberFormat('en-US')

export function fmtCount(n: number | null | undefined): string {
  return n == null || !Number.isFinite(n) ? DASH : nf.format(Math.round(n))
}

export function fmtFeet(altM: number | null | undefined, onGround = false): string {
  if (onGround) return 'Ground'
  if (altM == null || !Number.isFinite(altM)) return DASH
  return `${nf.format(Math.round((altM / 0.3048) / 100) * 100)} ft`
}

export function fmtKnots(ms: number | null | undefined): string {
  return ms == null || !Number.isFinite(ms) ? DASH : `${Math.round(ms * 1.943844)} kt`
}

const POINTS = ['N', 'NE', 'E', 'SE', 'S', 'SW', 'W', 'NW']
export function fmtHeading(deg: number | null | undefined): string {
  if (deg == null || !Number.isFinite(deg)) return DASH
  const d = ((Math.round(deg) % 360) + 360) % 360
  return `${String(d).padStart(3, '0')}° ${POINTS[Math.round(d / 45) % 8]}`
}

export function fmtAgo(sec: number | null | undefined): string {
  if (sec == null || !Number.isFinite(sec)) return DASH
  if (sec < 1) return 'just now'
  if (sec < 60) return `${Math.round(sec)} s ago`
  if (sec < 3600) return `${Math.round(sec / 60)} min ago`
  if (sec < 86400 * 2) return `${Math.round(sec / 3600)} h ago`
  return `${Math.round(sec / 86400)} d ago`
}

export function fmtDuration(sec: number | null | undefined): string {
  if (sec == null || !Number.isFinite(sec)) return DASH
  const s = Math.max(0, Math.floor(sec))
  if (s < 60) return `${s}s`
  if (s < 3600) return `${Math.floor(s / 60)}m ${String(s % 60).padStart(2, '0')}s`
  if (s < 86400) return `${Math.floor(s / 3600)}h ${String(Math.floor((s % 3600) / 60)).padStart(2, '0')}m`
  return `${Math.floor(s / 86400)}d ${Math.floor((s % 86400) / 3600)}h`
}

export function fmtBytes(b: number | null | undefined): string {
  if (b == null || !Number.isFinite(b)) return DASH
  const units = ['B', 'KB', 'MB', 'GB', 'TB']
  let v = b
  let u = 0
  while (v >= 1024 && u < units.length - 1) {
    v /= 1024
    u++
  }
  return `${u === 0 ? v : v.toFixed(1)} ${units[u]}`
}

export function fmtUtcClock(ms: number): string {
  return new Date(ms).toISOString().slice(11, 19)
}

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
/** Replay time (epoch seconds) as "12 Dec 14:05:09", in UTC. */
export function fmtReplayTime(sec: number): string {
  const d = new Date(sec * 1000)
  return `${d.getUTCDate()} ${MONTHS[d.getUTCMonth()]} ${d.toISOString().slice(11, 19)}`
}
