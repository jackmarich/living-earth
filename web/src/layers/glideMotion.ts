import type { KindStore } from '../live/KindStore'
import type { LiveChange } from '../live/LiveClient'
import type { Kind, LiveRow } from '../live/protocol'
import { motionPosition, type MotionState } from '../motion/predict'

/**
 * The speed a kind feeds to the motion model (m/s, 0 = stationary), read from
 * a store slot (what the shader sees) and from a decoded row (the previous
 * report, for the glide start). Both must agree, or the glide jumps.
 */
export interface SpeedRule {
  slot: (store: KindStore, slot: number) => number
  row: (row: LiveRow) => number
}

const num = (v: unknown) => (typeof v === 'number' ? v : Number.NaN)

/**
 * Per-slot glide state for one moving kind (aircraft, vessel), parallel to
 * that kind's KindStore. Implements the glide rule from MotionExtension.ts:
 *   - delta update of a known entity: glide from where it is drawn right now,
 *   - new entity / reused slot (prev null) and any snapshot change: no glide.
 * Call `apply` for every LiveChange, before the layer reads the arrays;
 * changes of other kinds are ignored.
 */
export class GlideMotion {
  glideFromLon = new Float64Array(0)
  glideFromLat = new Float64Array(0)
  /** Epoch seconds (server clock); NaN = no glide. */
  glideStart = new Float64Array(0)

  readonly kind: Kind
  readonly speed: SpeedRule

  constructor(kind: Kind, speed: SpeedRule) {
    this.kind = kind
    this.speed = speed
  }

  apply(store: KindStore, change: LiveChange, nowSec: number): void {
    if (change.kind !== this.kind) return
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
        speedMs: this.speed.row(prev),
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
      speedMs: this.speed.slot(store, slot),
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
