/**
 * Dead-reckoning motion for aircraft between real position reports.
 *
 * This file is the reference implementation. `MotionExtension.ts` runs the
 * same math in the vertex shader; any change here must be mirrored there
 * (the GLSL is kept line-for-line comparable on purpose).
 */

export type LonLat = [number, number]

/** How long a plane takes to glide from its old predicted spot to the new one. */
export const GLIDE_MS = 2000

/**
 * Earth radius in metres. WGS84 semi-major (equatorial) axis: on the equator this
 * makes one degree of longitude exactly a*pi/180 metres, which is what ADS-B
 * ground speed over the ellipsoid works out to there.
 */
export const EARTH_RADIUS_M = 6378137

/** Below this ground speed (m/s) a plane is treated as stationary. */
export const MIN_SPEED_MS = 1

/**
 * Prediction horizon cap, seconds. A plane whose last report is older than
 * this stops at the predicted spot 10 minutes out instead of flying on along
 * a stale heading (it is removed from the live view after 15 minutes anyway).
 */
export const MAX_PREDICT_SEC = 600

const DEG = Math.PI / 180

export interface Kinematics {
  lon: number
  lat: number
  speedMs: number | null
  headingDeg: number | null
}

/** Wrap longitude into [-180, 180). */
export function normalizeLon(lon: number): number {
  const x = (lon + 180) % 360
  return (x < 0 ? x + 360 : x) - 180
}

/**
 * Great-circle destination from `p` after flying `speedMs * dtSec` metres on
 * the initial heading. Returns the input unchanged when there is no usable
 * velocity or no elapsed time.
 *
 * Works in a frame rotated so the start longitude is 0 (better float
 * conditioning, and identical to the shader), and takes latitude from atan2
 * rather than asin so it stays well-conditioned and NaN-free at the poles.
 */
export function predict(p: Kinematics, dtSec: number): LonLat {
  const { lon, lat, speedMs, headingDeg } = p
  // Non-finite heading/speed = stationary (the shader sees -1 / 0 for these).
  if (speedMs == null || headingDeg == null || !Number.isFinite(headingDeg)) return [lon, lat]
  if (!Number.isFinite(speedMs) || speedMs < MIN_SPEED_MS) return [lon, lat]
  const delta = (speedMs * Math.min(dtSec, MAX_PREDICT_SEC)) / EARTH_RADIUS_M // angular distance, radians
  if (!(delta > 0)) return [lon, lat]

  const phi = lat * DEG
  const theta = headingDeg * DEG
  const cosPhi = Math.cos(phi)
  const sinPhi = Math.sin(phi)
  const cosD = Math.cos(delta)
  const sinD = Math.sin(delta)
  const cosT = Math.cos(theta)
  const sinT = Math.sin(theta)

  // Unit vector of the destination, start point at (cosPhi, 0, sinPhi).
  const x = cosPhi * cosD - sinPhi * cosT * sinD
  const y = sinT * sinD
  const z = sinPhi * cosD + cosPhi * cosT * sinD

  const lat2 = Math.atan2(z, Math.hypot(x, y)) / DEG
  const lon2 = normalizeLon(lon + Math.atan2(y, x) / DEG)
  return [lon2, lat2]
}

/**
 * Linear blend from `from` to `to` for `u` in [0, 1] (clamped), taking the
 * short way around the antimeridian. Longitude is normalized to [-180, 180).
 */
export function glide(from: LonLat, to: LonLat, u: number): LonLat {
  const t = Math.min(1, Math.max(0, u))
  let dLon = to[0] - from[0]
  if (dLon > 180) dLon -= 360
  else if (dLon < -180) dLon += 360
  return [normalizeLon(from[0] + dLon * t), from[1] + (to[1] - from[1]) * t]
}

/** Hermite ease used for the glide (same as GLSL `smoothstep(0, 1, u)`). */
export function easeGlide(u: number): number {
  const t = Math.min(1, Math.max(0, u))
  return t * t * (3 - 2 * t)
}

/** Everything the shader knows about one plane. Times are seconds on any shared clock. */
export interface MotionState extends Kinematics {
  /** When the last real position (`lon`, `lat`) was observed. */
  observedAtSec: number
  /** Where the plane was drawn when that position arrived (glide start). */
  glideFrom: LonLat
  /** When the glide started (when the update was applied in the browser). */
  glideStartSec: number
}

/**
 * Where a plane is drawn at `nowSec`: the prediction from its last real
 * position, reached by gliding from its previous drawn position over
 * GLIDE_MS. This is the exact CPU twin of the MotionExtension vertex shader.
 */
export function motionPosition(s: MotionState, nowSec: number): LonLat {
  // Non-finite observedAt = no prediction (the shader puts it in the far future).
  const dt = Number.isFinite(s.observedAtSec) ? Math.max(0, nowSec - s.observedAtSec) : 0
  const target = predict(s, dt)
  // Non-finite glideStart = no glide (the shader puts it in the far past).
  if (!Number.isFinite(s.glideStartSec)) return target
  const u = ((nowSec - s.glideStartSec) * 1000) / GLIDE_MS
  if (u >= 1) return target
  return glide(s.glideFrom, target, easeGlide(u))
}
