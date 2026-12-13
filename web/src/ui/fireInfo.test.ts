import { describe, expect, it } from 'vitest'
import { fireSatellites, type FireDetection } from './fireInfo'

const det = (sat: string | null): FireDetection => [0, 0, 0, 1, sat, 'nominal']

describe('fireSatellites', () => {
  it('names each satellite once, in a stable order', () => {
    expect(fireSatellites([det('N21'), det('N20'), det('N21')])).toBe('NOAA-20, NOAA-21')
    expect(fireSatellites([det('N21')])).toBe('NOAA-21')
  })

  it('unknown codes pass through; none listed is null', () => {
    expect(fireSatellites([det('X9'), det(null)])).toBe('X9')
    expect(fireSatellites([])).toBeNull()
    expect(fireSatellites(undefined)).toBeNull()
  })
})
