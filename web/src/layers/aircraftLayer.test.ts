import { beforeAll, describe, expect, it } from 'vitest'
import { KindStore } from '../live/KindStore'
import { FIELDS } from '../live/protocol'
import { MotionExtension } from '../motion/MotionExtension'
import { AIRCRAFT_LAYER_ID, aircraftMainLayer, aircraftOverlays } from './aircraftLayer'
import { AircraftMotion } from './aircraftMotion'

// The icon atlas draws on a canvas once; node has no DOM, so give it a no-op one.
beforeAll(() => {
  const ctx = new Proxy({}, { get: () => () => {}, set: () => true })
  ;(globalThis as { document?: unknown }).document ??= {
    createElement: () => ({ width: 0, height: 0, getContext: () => ctx }),
  }
})

const AC = FIELDS.aircraft
function storeWith(ids: string[]) {
  const s = new KindStore('aircraft')
  for (const [k, id] of ids.entries()) {
    s.upsert([...AC], AC.map((f) => ({ id, lon: k, lat: k, alt_m: 1000, speed_ms: 200, heading_deg: 90,
      t: 1000, callsign: null, on_ground: false } as Record<string, unknown>)[f] ?? null) as never)
  }
  return s
}
const ext = { plane: new MotionExtension({ nowMs: () => 0, orient: true }), ring: new MotionExtension({ nowMs: () => 0 }) }

describe('aircraft layers', () => {
  it('main layer: data object is stable while the slot count is, and updateTriggers carry the version', () => {
    const store = storeWith(['a', 'b'])
    const motion = new AircraftMotion()
    const l1 = aircraftMainLayer({ store, motion, extension: ext.plane, version: 1, visible: true })
    const l2 = aircraftMainLayer({ store, motion, extension: ext.plane, version: 2, visible: true })
    expect(l1.id).toBe(AIRCRAFT_LAYER_ID)
    expect(l2.props.data).toBe(l1.props.data) // same length: no full data rebuild
    const triggers = l2.props.updateTriggers as Record<string, unknown>
    for (const acc of ['getPosition', 'getGlideFrom', 'getSpeed', 'getHeading', 'getObservedAt', 'getGlideStart', 'getColor', 'getSize', 'getIcon']) {
      expect(triggers[acc]).toBe(2)
    }
  })

  it('overlays (track, selection ring) are separate from the main layer', () => {
    const store = storeWith(['a', 'b'])
    const motion = new AircraftMotion()
    const o = aircraftOverlays({
      store, motion, extension: ext.ring, version: 1, visible: true, selectedSlot: 1, track: [[0, 0], [1, 1]],
    })
    expect(o.track?.id).toBe('aircraft-track')
    expect(o.ring?.id).toBe('aircraft-selected')
    const none = aircraftOverlays({ store, motion, extension: ext.ring, version: 1, visible: true, selectedSlot: null, track: null })
    expect(none).toEqual({ track: null, ring: null })
  })
})
