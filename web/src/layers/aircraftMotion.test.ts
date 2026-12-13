import { describe, expect, it } from 'vitest'
import { KindStore } from '../live/KindStore'
import type { LiveChange } from '../live/LiveClient'
import { FIELDS } from '../live/protocol'
import { motionPosition } from '../motion/predict'
import { AircraftMotion, aircraftSpeed } from './aircraftMotion'

const AC = FIELDS.aircraft
function row(id: string, lon: number, lat: number, t: number, extra: Record<string, unknown> = {}) {
  const v: Record<string, unknown> = {
    id, lon, lat, alt_m: 10000, speed_ms: 250, heading_deg: 90, t, callsign: 'X', on_ground: false, ...extra,
  }
  return AC.map((f) => v[f] ?? null) as (string | number | boolean | null)[]
}

function upsert(store: KindStore, rows: ReturnType<typeof row>[], snapshot = false): LiveChange {
  const ch: LiveChange = { kind: 'aircraft', snapshot, upserted: [], prev: [], removed: [] }
  for (const r of rows) {
    const res = store.upsert(AC, r)!
    ch.upserted.push(res.slot)
    ch.prev.push(res.prev)
  }
  return ch
}

describe('AircraftMotion (the glide rule)', () => {
  it('a new plane is placed directly (no glide)', () => {
    const store = new KindStore('aircraft')
    const m = new AircraftMotion()
    m.apply(store, upsert(store, [row('a', 0, 0, 1000)]), 1001)
    const s = m.state(store, 0)
    expect(Number.isNaN(s.glideStartSec)).toBe(true)
    expect(motionPosition(s, 1001)).toEqual(motionPosition({ ...s, glideStartSec: -Infinity }, 1001))
  })

  it('an update glides from exactly where the plane is drawn (no teleport)', () => {
    const store = new KindStore('aircraft')
    const m = new AircraftMotion()
    m.apply(store, upsert(store, [row('a', 0, 0, 1000)]), 1000)
    const drawnBefore = motionPosition(m.state(store, 0), 1060)
    // new report: the plane is actually a bit north of the prediction
    m.apply(store, upsert(store, [row('a', 0.95, 0.2, 1058)]), 1060)
    const s = m.state(store, 0)
    expect(s.glideStartSec).toBe(1060)
    const drawnAfter = motionPosition(s, 1060)
    expect(drawnAfter[0]).toBeCloseTo(drawnBefore[0], 9)
    expect(drawnAfter[1]).toBeCloseTo(drawnBefore[1], 9)
  })

  it('an update mid-glide continues from the mid-glide spot', () => {
    const store = new KindStore('aircraft')
    const m = new AircraftMotion()
    m.apply(store, upsert(store, [row('a', 0, 0, 1000)]), 1000)
    m.apply(store, upsert(store, [row('a', 0.5, 0.5, 1010)]), 1010)
    const mid = motionPosition(m.state(store, 0), 1011) // halfway through the 2 s glide
    m.apply(store, upsert(store, [row('a', 0.6, 0.4, 1011)]), 1011)
    const after = motionPosition(m.state(store, 0), 1011)
    expect(after[0]).toBeCloseTo(mid[0], 9)
    expect(after[1]).toBeCloseTo(mid[1], 9)
  })

  it('a snapshot places planes directly, even known ones', () => {
    const store = new KindStore('aircraft')
    const m = new AircraftMotion()
    m.apply(store, upsert(store, [row('a', 0, 0, 1000)]), 1000)
    m.apply(store, upsert(store, [row('a', 5, 5, 1300)], true), 1300)
    expect(Number.isNaN(m.state(store, 0).glideStartSec)).toBe(true)
    expect(motionPosition(m.state(store, 0), 1300)).toEqual([5, 5])
  })

  it('a reused slot (prev null) resets fully', () => {
    const store = new KindStore('aircraft')
    const m = new AircraftMotion()
    m.apply(store, upsert(store, [row('a', 0, 0, 1000)]), 1000)
    m.apply(store, upsert(store, [row('a', 1, 0, 1010)]), 1010) // gliding
    const slot = store.remove('a')!
    m.apply(store, { kind: 'aircraft', snapshot: false, upserted: [], prev: [], removed: [slot] }, 1011)
    m.apply(store, upsert(store, [row('b', 50, 50, 1011)]), 1011)
    expect(store.slotOf('b')).toBe(slot)
    expect(Number.isNaN(m.state(store, slot).glideStartSec)).toBe(true)
    expect(motionPosition(m.state(store, slot), 1011)).toEqual([50, 50])
  })

  it('grows with the store', () => {
    const store = new KindStore('aircraft')
    const m = new AircraftMotion()
    const rows = Array.from({ length: 3000 }, (_, i) => row(`p${i}`, i / 100, 0, 1000))
    m.apply(store, upsert(store, rows), 1000)
    m.apply(store, upsert(store, [row('p2999', 30, 0, 1005)]), 1005)
    expect(m.state(store, store.slotOf('p2999')!).glideStartSec).toBe(1005)
  })

  it('ignores other kinds', () => {
    const store = new KindStore('aircraft')
    const m = new AircraftMotion()
    m.apply(store, { kind: 'earthquake', snapshot: false, upserted: [0], prev: [null], removed: [] }, 1000)
    expect(Number.isNaN(m.glideStart[0] ?? Number.NaN)).toBe(true)
  })
})

describe('aircraftSpeed', () => {
  it('is 0 on the ground, so ground planes never drift', () => {
    const store = new KindStore('aircraft')
    store.upsert(AC, row('g', 2, 3, 1000, { on_ground: true, speed_ms: 12 }))
    store.upsert(AC, row('f', 2, 3, 1000, { speed_ms: 230 }))
    store.upsert(AC, row('n', 2, 3, 1000, { speed_ms: null }))
    expect(aircraftSpeed(store, store.slotOf('g')!)).toBe(0)
    expect(aircraftSpeed(store, store.slotOf('f')!)).toBe(230)
    expect(aircraftSpeed(store, store.slotOf('n')!)).toBe(0)
  })

  it('the CPU state uses the same speed (on_ground -> stationary)', () => {
    const store = new KindStore('aircraft')
    const m = new AircraftMotion()
    m.apply(store, upsert(store, [row('g', 2, 3, 1000, { on_ground: true, speed_ms: 12 })]), 1000)
    expect(motionPosition(m.state(store, 0), 1100)).toEqual([2, 3])
  })
})
