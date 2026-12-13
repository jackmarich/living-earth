import { motionPosition, type LonLat, type MotionState } from '../motion/predict'

/**
 * The selected plane's trail: its stored history (`[lon, lat, epochSec]`,
 * oldest first), then its latest real report, then where it is drawn right
 * now, so the line reaches the plane instead of stopping at the last report
 * while the icon flies on ahead. History newer than the live report (the
 * details poll can be fresher than the delta stream) is dropped so the line
 * never runs ahead of the plane. Null when there are fewer than 2 points.
 */
export function selectedTrail(history: readonly [number, number, number][], s: MotionState, nowSec: number): LonLat[] | null {
  const pts: LonLat[] = []
  let lastT = Number.NEGATIVE_INFINITY
  for (const [lon, lat, t] of history) {
    if (t > s.observedAtSec) break
    pts.push([lon, lat])
    lastT = t
  }
  if (Number.isFinite(s.lon) && Number.isFinite(s.lat)) {
    if (lastT < s.observedAtSec) pts.push([s.lon, s.lat])
    const now = motionPosition(s, nowSec)
    const last = pts.at(-1)
    const moved = !last || last[0] !== now[0] || last[1] !== now[1]
    if (moved && Number.isFinite(now[0]) && Number.isFinite(now[1])) pts.push(now)
  }
  return pts.length > 1 ? pts : null
}
