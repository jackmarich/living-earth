import { beforeAll, describe, expect, it } from 'vitest'
import type { Accessor } from '@deck.gl/core'
import { KindStore } from '../live/KindStore'
import { FIELDS } from '../live/protocol'
import { STORM_LAYER_ID, dashes, stormLayers, unwrapLon, type StormData } from './stormLayer'
import { stormColor } from './colors'

// The icon atlas draws on a canvas once; node has no DOM, so give it a no-op one.
beforeAll(() => {
  const ctx = new Proxy({}, { get: () => () => {}, set: () => true })
  ;(globalThis as { document?: unknown }).document ??= {
    createElement: () => ({ width: 0, height: 0, getContext: () => ctx }),
  }
})

const S = FIELDS.storm
type Extra = Record<string, unknown>
function row(id: string, lon: number, lat: number, extra: Extra = {}) {
  const v: Extra = { id, lon, lat, wind_kmh: 150, t: 1000, name: 'CHAMPI-26', alert: 'Red', ...extra }
  return S.map((f) => v[f] ?? null) as (string | number | boolean | null)[]
}
function storeWith(rows: ReturnType<typeof row>[]) {
  const s = new KindStore('storm')
  for (const r of rows) s.upsert(S, r)
  return s
}
const call = <T>(acc: Accessor<unknown, T> | undefined, object: unknown): T =>
  (acc as (o: unknown, i: { index: number }) => T)(object, { index: 0 })

const champi: StormData = {
  id: 'a',
  lon: 127.4,
  lat: 31.2,
  t: 1000,
  name: 'CHAMPI-26',
  alert: 'Red',
  wind_kmh: 150,
  past: [
    [125.5, 30.1, 900, null],
    [127.4, 31.2, 1000, null],
  ],
  forecast: [
    [130.5, 31.9, 2000, null],
    [135.0, 32.6, 3000, null],
  ],
  cone: [
    [127.4, 30.9],
    [135.7, 32.0],
    [135.0, 33.0],
    [127.4, 31.5],
    [127.4, 30.9],
  ],
}

describe('storm layers', () => {
  it('fields mirror the API', () => {
    expect(S).toEqual(['id', 'lon', 'lat', 'wind_kmh', 't', 'name', 'alert'])
  })

  it('builds cone polygons, a solid past track, a dashed forecast and pickable icons, all without depth test', () => {
    const store = storeWith([row('a', 127.4, 31.2), row('b', -60, 15, { alert: 'Green' })])
    const layers = stormLayers({ store, storms: [champi], version: 1, visible: true, selectedSlot: null })
    expect(layers.map((l) => l.id)).toEqual(['storm-cones', 'storm-past', 'storm-forecast', STORM_LAYER_ID])
    expect(STORM_LAYER_ID).toBe('storms')
    for (const l of layers) expect(l.props.parameters).toMatchObject({ depthCompare: 'always' })
    const [cones, past, forecast, icons] = layers
    const cp = cones.props as unknown as Record<string, Accessor<unknown, unknown>>
    expect(cones.props.data).toHaveLength(1)
    expect(call(cp.getPolygon, (cones.props.data as unknown[])[0])).toEqual(champi.cone)
    expect((call(cp.getFillColor, champi) as number[]).slice(0, 3)).toEqual(stormColor('Red'))
    const pp = past.props as unknown as Record<string, Accessor<unknown, unknown>>
    expect(call(pp.getPath, (past.props.data as unknown[])[0])).toEqual([
      [125.5, 30.1],
      [127.4, 31.2],
    ])
    // The forecast starts at the storm's latest fix and is cut into dashes.
    const fd = forecast.props.data as { path: [number, number][] }[]
    expect(fd.length).toBeGreaterThan(3)
    expect(fd[0].path[0]).toEqual([127.4, 31.2])
    expect(fd.at(-1)!.path.at(-1)![0]).toBeLessThanOrEqual(135.0)
    expect(icons.props.pickable).toBe(true)
    expect(icons.props.data).toEqual([store.slotOf('a'), store.slotOf('b')])
    const ip = icons.props as unknown as Record<string, Accessor<unknown, unknown>>
    expect(call(ip.getPosition, store.slotOf('b'))).toEqual([-60, 15, 0])
    expect((call(ip.getColor, store.slotOf('b')) as number[]).slice(0, 3)).toEqual(stormColor('Green'))
  })

  it('tracks of storms no longer live are not drawn; selection is bigger; hidden when off', () => {
    const store = storeWith([row('b', -60, 15)])
    const layers = stormLayers({ store, storms: [champi], version: 1, visible: true, selectedSlot: store.slotOf('b')! })
    expect(layers[0].props.data).toHaveLength(0)
    expect(layers[1].props.data).toHaveLength(0)
    expect(layers[2].props.data).toHaveLength(0)
    const ip = layers[3].props as unknown as Record<string, Accessor<unknown, unknown>>
    const other = storeWith([row('b', -60, 15), row('c', 0, 0)])
    const plain = stormLayers({ store: other, storms: [], version: 1, visible: true, selectedSlot: other.slotOf('b')! })[3]
    const pp = plain.props as unknown as Record<string, Accessor<unknown, unknown>>
    expect(call(pp.getSize, other.slotOf('b'))).toBeGreaterThan(call(pp.getSize, other.slotOf('c')) as number)
    expect(call(ip.getSize, store.slotOf('b'))).toBeGreaterThan(0)
    const off = stormLayers({ store, storms: [champi], version: 1, visible: false, selectedSlot: null })
    expect(off.every((l) => l.props.visible === false)).toBe(true)
  })

  it('empty store: no data anywhere (the normal case)', () => {
    const layers = stormLayers({ store: new KindStore('storm'), storms: [], version: 0, visible: true, selectedSlot: null })
    expect(layers.every((l) => (l.props.data as unknown[]).length === 0)).toBe(true)
  })
})

describe('track helpers', () => {
  it('unwrapLon keeps a track across 180° continuous', () => {
    expect(
      unwrapLon([
        [179, 10],
        [-179, 11],
        [-177, 12],
      ]),
    ).toEqual([
      [179, 10],
      [181, 11],
      [183, 12],
    ])
  })

  it('dashes cut a path into pieces of dash+gap degrees', () => {
    const d = dashes(
      [
        [0, 0],
        [10, 0],
      ],
      1,
      1,
    )
    expect(d).toHaveLength(5)
    expect(d[0]).toEqual([
      [0, 0],
      [1, 0],
    ])
    expect(d[1][0]).toEqual([2, 0])
    expect(dashes([[0, 0]], 1, 1)).toEqual([])
  })
})
