/**
 * Synthetic aircraft for the shader parity and performance checks (dev only).
 * Planes cruise on random great circles; a small share get a fresh "real"
 * report every tick, slightly off their predicted track, so the glide path is
 * exercised the way live data will exercise it.
 */
import { motionPosition, normalizeLon, predict, type LonLat, type MotionState } from '../motion/predict'

export interface SyntheticPlane extends MotionState {
  id: number
  altM: number
}

/** Small seeded PRNG so runs (and parity picks) are reproducible. */
export function mulberry32(seed: number): () => number {
  let a = seed >>> 0
  return () => {
    a = (a + 0x6d2b79f5) >>> 0
    let t = a
    t = Math.imul(t ^ (t >>> 15), t | 1)
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61)
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296
  }
}

export function makeSyntheticPlanes(n: number, nowSec: number, rand = mulberry32(42)): SyntheticPlane[] {
  const planes: SyntheticPlane[] = []
  for (let i = 0; i < n; i++) {
    const lon = rand() * 360 - 180
    // Uniform on the sphere, then squeezed away from the poles a little.
    const lat = (Math.asin(2 * rand() - 1) * 180) / Math.PI * 0.85
    const onGround = rand() < 0.05
    const observedAtSec = nowSec - rand() * 120
    planes.push({
      id: i,
      lon,
      lat,
      altM: onGround ? 0 : 1500 + rand() * 11000,
      speedMs: onGround ? 0 : 180 + rand() * 80,
      headingDeg: rand() * 360,
      observedAtSec,
      glideFrom: [lon, lat],
      glideStartSec: 0,
    })
  }
  return planes
}

/**
 * Returns a new array in which roughly `fraction` of the planes got a new real
 * report at `nowSec`: position near their prediction, heading nudged. Each
 * reported plane glides from where it was being drawn.
 */
export function reportSome(
  planes: SyntheticPlane[],
  nowSec: number,
  fraction: number,
  rand: () => number,
): SyntheticPlane[] {
  return planes.map((p) => {
    if (p.speedMs === 0 || rand() >= fraction) return p
    const drawn: LonLat = motionPosition(p, nowSec)
    const latency = rand() * 5
    const [lon, lat] = predict(p, nowSec - latency - p.observedAtSec)
    return {
      ...p,
      lon: normalizeLon(lon + (rand() - 0.5) * 0.04),
      lat: Math.max(-89, Math.min(89, lat + (rand() - 0.5) * 0.04)),
      headingDeg: (((p.headingDeg ?? 0) + (rand() - 0.5) * 20) % 360 + 360) % 360,
      observedAtSec: nowSec - latency,
      glideFrom: drawn,
      glideStartSec: nowSec,
    }
  })
}

/** Pick `k` distinct moving planes for the parity overlay. */
export function pickParityPlanes(planes: SyntheticPlane[], k: number, rand: () => number): number[] {
  const moving = planes.filter((p) => (p.speedMs ?? 0) >= 1).map((p) => p.id)
  const picks: number[] = []
  while (picks.length < Math.min(k, moving.length)) {
    const id = moving[Math.floor(rand() * moving.length)]
    if (!picks.includes(id)) picks.push(id)
  }
  return picks
}
