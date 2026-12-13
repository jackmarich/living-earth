import { describe, expect, it } from 'vitest'
import type { Accessor } from '@deck.gl/core'
import { KindStore } from '../live/KindStore'
import { FIELDS } from '../live/protocol'
import { FIRE_LAYER_ID, FIRE_WINDOW_SEC, fireLayers } from './fireLayer'
import { fireColor, fireOpacity, fireRadiusM } from './colors'

const F = FIELDS.fire
type Extra = Record<string, unknown>
function row(id: string, lon: number, lat: number, t: number, extra: Extra = {}) {
  const v: Extra = { id, lon, lat, frp: 10, n: 1, t, t0: t, ...extra }
  return F.map((f) => v[f] ?? null) as (string | number | boolean | null)[]
}
function storeWith(rows: ReturnType<typeof row>[]) {
  const s = new KindStore('fire')
  for (const r of rows) s.upsert(F, r)
  return s
}
const call = <T>(acc: Accessor<unknown, T> | undefined, object: unknown): T =>
  (acc as (o: unknown, i: { index: number }) => T)(object, { index: 0 })

const NOW = 100_000

describe('fire layers', () => {
  it('fields mirror the API', () => {
    expect(F).toEqual(['id', 'lon', 'lat', 'frp', 'n', 't', 't0'])
  })

  it('main layer: id, no depth test, pickable, hottest drawn last, old and dead cells left out', () => {
    const store = storeWith([
      row('hot', 1, 1, NOW - 60, { frp: 500 }),
      row('warm', 2, 2, NOW - 60, { frp: 5 }),
      row('old', 3, 3, NOW - FIRE_WINDOW_SEC - 1),
      row('gone', 4, 4, NOW),
    ])
    store.remove('gone')
    const layers = fireLayers({ store, version: 1, visible: true, nowSec: NOW, selectedSlot: null })
    const main = layers.find((l) => l.id === FIRE_LAYER_ID)!
    expect(FIRE_LAYER_ID).toBe('fires')
    expect(main.props.pickable).toBe(true)
    expect(main.props.parameters).toMatchObject({ depthCompare: 'always' })
    expect(main.props.data).toEqual([store.slotOf('warm'), store.slotOf('hot')])
    expect(layers.every((l) => l.props.visible)).toBe(true)
  })

  it('accessors: position, radius from n, color from FRP, opacity from age', () => {
    const store = storeWith([row('a', 10, 20, NOW, { frp: 50, n: 16 }), row('b', 11, 21, NOW - 12 * 3600, { frp: null, n: null })])
    const main = fireLayers({ store, version: 1, visible: true, nowSec: NOW, selectedSlot: null }).find((l) => l.id === FIRE_LAYER_ID)!
    const p = main.props as unknown as Record<string, Accessor<unknown, unknown>>
    expect(call(p.getPosition, 0)).toEqual([10, 20, 0])
    expect(call(p.getRadius, 0)).toBe(fireRadiusM(16))
    expect(call(p.getRadius, 1)).toBe(fireRadiusM(1))
    const c0 = call(p.getFillColor, 0) as number[]
    expect(c0.slice(0, 3)).toEqual(fireColor(50))
    expect(c0[3]).toBe(255)
    const c1 = call(p.getFillColor, 1) as number[]
    expect(c1[3]).toBe(Math.round(255 * fireOpacity(12 * 3600)))
  })

  it('a cheap additive glow sits under the cells; selection gets a ring; hidden when off', () => {
    const store = storeWith([row('a', 0, 0, NOW), row('b', 1, 1, NOW)])
    const layers = fireLayers({ store, version: 1, visible: true, nowSec: NOW, selectedSlot: 1 })
    expect(layers.map((l) => l.id)).toEqual(['fires-glow', FIRE_LAYER_ID])
    const glow = layers[0]
    expect(glow.props.pickable).toBeFalsy()
    expect(glow.props.parameters).toMatchObject({ depthCompare: 'always', blendColorDstFactor: 'one' })
    // Distinct hotspots at globe zoom: sized in meters, clamped in pixels, the glow at most 2x the core.
    type Radii = { radiusUnits: string; radiusMinPixels: number; radiusMaxPixels: number }
    const core = layers[1].props as unknown as Radii
    const halo = glow.props as unknown as Radii
    expect(core.radiusUnits).toBe('meters')
    expect(halo.radiusUnits).toBe('meters')
    expect(core.radiusMinPixels).toBeGreaterThanOrEqual(1)
    expect(core.radiusMaxPixels).toBeLessThanOrEqual(8)
    expect(halo.radiusMinPixels).toBeLessThanOrEqual(2 * core.radiusMinPixels)
    expect(halo.radiusMaxPixels).toBeLessThanOrEqual(2 * core.radiusMaxPixels)
    const g = glow.props as unknown as Record<string, Accessor<unknown, unknown>>
    expect(call(g.getRadius, 0)).toBeLessThanOrEqual(2 * fireRadiusM(1))
    expect((call(g.getFillColor, 0) as number[])[3]).toBeLessThanOrEqual(Math.round(255 * 0.08))
    const p = layers[1].props as unknown as Record<string, Accessor<unknown, unknown>>
    expect(call(p.getLineWidth, 1)).toBeGreaterThan(0)
    expect(call(p.getLineWidth, 0)).toBe(0)
    const off = fireLayers({ store, version: 1, visible: false, nowSec: NOW, selectedSlot: null })
    expect(off.every((l) => l.props.visible === false)).toBe(true)
  })
})
