import { beforeAll, describe, expect, it } from 'vitest'
import type { Accessor } from '@deck.gl/core'
import { KindStore } from '../live/KindStore'
import type { LiveChange } from '../live/LiveClient'
import { FIELDS } from '../live/protocol'
import { MotionExtension } from '../motion/MotionExtension'
import { motionPosition } from '../motion/predict'
import { VESSEL_LAYER_ID, VesselMotion, vesselMainLayer, vesselOverlays, vesselSpeed } from './vesselLayer'
import { vesselColor } from './colors'

// The icon atlas draws on a canvas once; node has no DOM, so give it a no-op one.
beforeAll(() => {
  const ctx = new Proxy({}, { get: () => () => {}, set: () => true })
  ;(globalThis as { document?: unknown }).document ??= {
    createElement: () => ({ width: 0, height: 0, getContext: () => ctx }),
  }
})

const VS = FIELDS.vessel
type Extra = Record<string, unknown>
function row(id: string, lon: number, lat: number, t: number, extra: Extra = {}) {
  const v: Extra = { id, lon, lat, speed_ms: 6, heading_deg: 90, t, name: 'SHIP', cat: 'cargo', flag: 'NO', ...extra }
  return VS.map((f) => v[f] ?? null) as (string | number | boolean | null)[]
}
function storeWith(rows: ReturnType<typeof row>[]) {
  const s = new KindStore('vessel')
  for (const r of rows) s.upsert(VS, r)
  return s
}
function upsert(store: KindStore, rows: ReturnType<typeof row>[], snapshot = false): LiveChange {
  const ch: LiveChange = { kind: 'vessel', snapshot, upserted: [], prev: [], removed: [] }
  for (const r of rows) {
    const res = store.upsert(VS, r)!
    ch.upserted.push(res.slot)
    ch.prev.push(res.prev)
  }
  return ch
}
const ext = { ship: new MotionExtension({ nowMs: () => 0, orient: true }), ring: new MotionExtension({ nowMs: () => 0 }) }
const call = <T>(acc: Accessor<unknown, T> | undefined, index: number): T =>
  (acc as (o: unknown, i: { index: number }) => T)(null, { index })

describe('vessel layers', () => {
  it('main layer: id, stable data, updateTriggers carry the version', () => {
    const store = storeWith([row('a', 0, 0, 1000), row('b', 1, 1, 1000)])
    const motion = new VesselMotion()
    const l1 = vesselMainLayer({ store, motion, extension: ext.ship, version: 1, visible: true })
    const l2 = vesselMainLayer({ store, motion, extension: ext.ship, version: 2, visible: true })
    expect(l1.id).toBe(VESSEL_LAYER_ID)
    expect(VESSEL_LAYER_ID).toBe('vessels')
    expect(l2.props.data).toBe(l1.props.data)
    const triggers = l2.props.updateTriggers as Record<string, unknown>
    for (const acc of ['getPosition', 'getGlideFrom', 'getSpeed', 'getHeading', 'getObservedAt', 'getGlideStart', 'getColor', 'getSize', 'getIcon']) {
      expect(triggers[acc]).toBe(2)
    }
    expect(l1.props.parameters).toEqual({ depthCompare: 'always' })
  })

  it('accessors: hull when under way, dot when slow or heading unknown, colored by category', () => {
    const store = storeWith([
      row('go', 0, 0, 1000, { cat: 'tanker' }),
      row('slow', 1, 1, 1000, { speed_ms: 0.3 }),
      row('nohdg', 2, 2, 1000, { heading_deg: null }),
      row('nocat', 3, 3, 1000, { cat: null }),
    ])
    const l = vesselMainLayer({ store, motion: new VesselMotion(), extension: ext.ship, version: 1, visible: true })
    const p = l.props as unknown as Record<string, Accessor<unknown, unknown>>
    expect(call(p.getIcon, 0)).toBe('hull')
    expect(call(p.getIcon, 1)).toBe('dot')
    expect(call(p.getIcon, 2)).toBe('dot')
    const c0 = call(p.getColor, 0) as number[]
    expect(c0.slice(0, 3)).toEqual(vesselColor('tanker'))
    expect((call(p.getColor, 3) as number[]).slice(0, 3)).toEqual(vesselColor('other'))
    expect(call(p.getSize, 0) as number).toBeGreaterThan(call(p.getSize, 1) as number)
    expect(call(p.getSpeed, 1)).toBe(0) // a slow ship never drifts
    expect(call(p.getPosition, 2)).toEqual([2, 2, 0])
    // dead slot: invisible
    store.remove('nocat')
    expect(call(p.getSize, 3)).toBe(0)
  })

  it('overlays: track under the ships, ring on the selected one', () => {
    const store = storeWith([row('a', 0, 0, 1000), row('b', 1, 1, 1000)])
    const motion = new VesselMotion()
    const o = vesselOverlays({ store, motion, extension: ext.ring, version: 1, visible: true, selectedSlot: 1, track: [[0, 0], [1, 1]] })
    expect(o.track?.id).toBe('vessels-track')
    expect(o.ring?.id).toBe('vessels-selected')
    const none = vesselOverlays({ store, motion, extension: ext.ring, version: 1, visible: true, selectedSlot: null, track: null })
    expect(none).toEqual({ track: null, ring: null })
    const off = vesselOverlays({ store, motion, extension: ext.ring, version: 1, visible: false, selectedSlot: 1, track: [[0, 0], [1, 1]] })
    expect(off).toEqual({ track: null, ring: null })
  })
})

describe('VesselMotion (shared glide rule)', () => {
  it('glides vessel updates from where the ship is drawn, and ignores other kinds', () => {
    const store = new KindStore('vessel')
    const m = new VesselMotion()
    m.apply(store, upsert(store, [row('a', 0, 0, 1000)]), 1000)
    expect(Number.isNaN(m.state(store, 0).glideStartSec)).toBe(true)
    const before = motionPosition(m.state(store, 0), 1100)
    m.apply(store, upsert(store, [row('a', 0.01, 0.002, 1098)]), 1100)
    const s = m.state(store, 0)
    expect(s.glideStartSec).toBe(1100)
    const after = motionPosition(s, 1100)
    expect(after[0]).toBeCloseTo(before[0], 9)
    expect(after[1]).toBeCloseTo(before[1], 9)
    m.apply(store, { kind: 'aircraft', snapshot: false, upserted: [0], prev: [null], removed: [] }, 1101)
    expect(m.state(store, 0).glideStartSec).toBe(1100)
  })

  it('a slow (moored / anchored) ship is stationary in the CPU state too', () => {
    const store = new KindStore('vessel')
    const m = new VesselMotion()
    m.apply(store, upsert(store, [row('m', 5, 5, 1000, { speed_ms: 0.4 })]), 1000)
    expect(vesselSpeed(store, 0)).toBe(0)
    expect(motionPosition(m.state(store, 0), 1500)).toEqual([5, 5])
  })
})
