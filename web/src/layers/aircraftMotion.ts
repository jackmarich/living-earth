import type { KindStore } from '../live/KindStore'
import type { LiveChange } from '../live/LiveClient'
import type { LiveRow } from '../live/protocol'
import { motionPosition, type MotionState } from '../motion/predict'

/**
 * Speed fed to the motion model: 0 on the ground (taxiing planes report a few
 * m/s and would otherwise creep across the apron), 0 when unknown.
 */
export function aircraftSpeed(store: KindStore, slot: number): number {
  if (store.num.on_ground[slot] === 1) return 0
  const v = store.num.speed_ms[slot]
  return Number.isFinite(v) ? v : 0
}

function rowSpeed(row: LiveRow): number {
  if (row.on_ground === true) return 0
  return typeof row.speed_ms === 'number' ? row.speed_ms : 0
}

const num = (v: unknown) => (typeof v === 'number' ? v : Number.NaN)

/**
 * Per-slot glide state for aircraft, parallel to the aircraft KindStore.
 * Implements the glide rule from MotionExtension.ts:
 *   - delta update of a known plane: glide from where it is drawn right now,
 *   - new plane / reused slot (prev null) and any snapshot change: no glide.
 * Call `apply` for every LiveChange, before the layer reads the arrays.
 */
export class AircraftMotion {
  glideFromLon = new Float64Array(0)
  glideFromLat = new Float64Array(0)
  /** Epoch seconds (server clock); NaN = no glide. */
  glideStart = new Float64Array(0)

  apply(store: KindStore, change: LiveChange, nowSec: number): void {
    if (change.kind !== 'aircraft') return
    this.ensure(store.length)
    for (let i = 0; i < change.upserted.length; i++) {
      const slot = change.upserted[i]
      const prev = change.prev[i]
      if (change.snapshot || prev == null) {
        this.reset(slot)
        continue
      }
      const prevState: MotionState = {
        lon: num(prev.lon),
        lat: num(prev.lat),
        speedMs: rowSpeed(prev),
        headingDeg: typeof prev.heading_deg === 'number' ? prev.heading_deg : null,
        observedAtSec: num(prev.t),
        glideFrom: [this.glideFromLon[slot], this.glideFromLat[slot]],
        glideStartSec: this.glideStart[slot],
      }
      const [lon, lat] = motionPosition(prevState, nowSec)
      if (!Number.isFinite(lon) || !Number.isFinite(lat)) {
        this.reset(slot)
        continue
      }
      this.glideFromLon[slot] = lon
      this.glideFromLat[slot] = lat
      this.glideStart[slot] = nowSec
    }
    for (const slot of change.removed) this.reset(slot)
  }

  /** The full CPU motion state of one slot (what the shader sees). */
  state(store: KindStore, slot: number): MotionState {
    const h = store.num.heading_deg[slot]
    return {
      lon: store.num.lon[slot],
      lat: store.num.lat[slot],
      speedMs: aircraftSpeed(store, slot),
      headingDeg: Number.isFinite(h) ? h : null,
      observedAtSec: store.num.t[slot],
      glideFrom: [this.glideFromLon[slot], this.glideFromLat[slot]],
      glideStartSec: this.glideStart[slot],
    }
  }

  private reset(slot: number): void {
    if (slot >= this.glideStart.length) return
    this.glideFromLon[slot] = Number.NaN
    this.glideFromLat[slot] = Number.NaN
    this.glideStart[slot] = Number.NaN
  }

  private ensure(n: number): void {
    if (n <= this.glideStart.length) return
    const cap = Math.max(1024, this.glideStart.length * 2, n)
    const grow = (a: Float64Array) => {
      const b = new Float64Array(cap).fill(Number.NaN)
      b.set(a)
      return b
    }
    this.glideFromLon = grow(this.glideFromLon)
    this.glideFromLat = grow(this.glideFromLat)
    this.glideStart = grow(this.glideStart)
  }
}
