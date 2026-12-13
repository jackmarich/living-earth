import { describe, expect, it } from 'vitest'
import { motionPosition, type MotionState } from '../motion/predict'
import { selectedTrail } from './trail'

const state = (over: Partial<MotionState> = {}): MotionState => ({
  lon: -75,
  lat: 35,
  speedMs: 230,
  headingDeg: 0,
  observedAtSec: 1000,
  glideFrom: [Number.NaN, Number.NaN],
  glideStartSec: Number.NaN,
  ...over,
})

describe('selectedTrail', () => {
  it('ends at the drawn (predicted) position, not the last report', () => {
    const s = state()
    const trail = selectedTrail([[-75.5, 33, 700], [-75.2, 34, 850]], s, 1060)!
    expect(trail.at(-1)).toEqual(motionPosition(s, 1060))
    expect(trail.at(-1)![1]).toBeGreaterThan(35) // flew north past the report
    expect(trail.at(-2)).toEqual([-75, 35]) // the last real report is a vertex
  })

  it('does not repeat the last report when history already has it', () => {
    const trail = selectedTrail([[-75.2, 34, 850], [-75, 35, 1000]], state(), 1000)!
    expect(trail.filter(([lon, lat]) => lon === -75 && lat === 35)).toHaveLength(1)
  })

  it('drops history newer than the live report (no zig-zag ahead of the plane)', () => {
    const trail = selectedTrail([[-75.2, 34, 850], [-74, 37, 1200]], state(), 1000)!
    expect(trail.some(([lon]) => lon === -74)).toBe(false)
  })

  it('still draws a short trail from the report to the plane with no history', () => {
    expect(selectedTrail([], state(), 1060)).toHaveLength(2)
  })

  it('returns null when there is nothing to draw', () => {
    expect(selectedTrail([], state({ lon: Number.NaN }), 1060)).toBeNull()
  })
})
