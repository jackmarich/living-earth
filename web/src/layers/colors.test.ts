import { describe, expect, it } from 'vitest'
import {
  GROUND_COLOR,
  altitudeColor,
  depthColor,
  magRadiusPx,
  quakeOpacity,
} from './colors'

const dist = (a: number[], b: number[]) => Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2])

describe('altitudeColor', () => {
  it('ground and null are the dim neutral', () => {
    expect(altitudeColor(null)).toEqual(GROUND_COLOR)
    expect(altitudeColor(0)).toEqual(GROUND_COLOR)
    expect(altitudeColor(Number.NaN)).toEqual(GROUND_COLOR)
    expect(altitudeColor(-30)).toEqual(GROUND_COLOR)
  })

  it('differs between low and high', () => {
    expect(altitudeColor(12000)).not.toEqual(altitudeColor(1000))
  })

  it('is warm low and cool high', () => {
    const [r1, , b1] = altitudeColor(300)
    const [r2, , b2] = altitudeColor(12000)
    expect(r1).toBeGreaterThan(b1) // warm
    expect(b2).toBeGreaterThan(r2) // cool
  })

  it('is continuous (no big jumps between nearby altitudes) and clamps above the top', () => {
    for (let a = 100; a < 13000; a += 100) {
      expect(dist(altitudeColor(a), altitudeColor(a + 100))).toBeLessThan(20)
    }
    expect(altitudeColor(20000)).toEqual(altitudeColor(13000))
  })

  it('returns integer channels in range', () => {
    for (const a of [1, 500, 5000, 9000, 15000]) {
      for (const c of altitudeColor(a)) {
        expect(Number.isInteger(c)).toBe(true)
        expect(c).toBeGreaterThanOrEqual(0)
        expect(c).toBeLessThanOrEqual(255)
      }
    }
  })
})

describe('depthColor', () => {
  it('is distinct from every aircraft color', () => {
    for (const d of [0, 10, 35, 70, 150, 300, 600]) {
      for (let a = 100; a <= 13000; a += 200) {
        expect(dist(depthColor(d), altitudeColor(a))).toBeGreaterThan(60)
      }
    }
  })

  it('differs between shallow and deep, and handles null', () => {
    expect(depthColor(5)).not.toEqual(depthColor(400))
    expect(depthColor(null)).toHaveLength(3)
  })
})

describe('magRadiusPx', () => {
  it('null is the smallest size, same as 0', () => {
    expect(magRadiusPx(null)).toBe(magRadiusPx(0))
    expect(magRadiusPx(-1)).toBe(magRadiusPx(0))
  })

  it('grows with magnitude and is capped', () => {
    expect(magRadiusPx(7)).toBeGreaterThan(magRadiusPx(4))
    expect(magRadiusPx(4)).toBeGreaterThan(magRadiusPx(2))
    expect(magRadiusPx(9.5)).toBeLessThanOrEqual(60)
  })
})

describe('quakeOpacity', () => {
  it('is full for the first hour, fades to 30% at 24 h and stays there', () => {
    expect(quakeOpacity(0)).toBe(1)
    expect(quakeOpacity(3599)).toBe(1)
    expect(quakeOpacity(24 * 3600)).toBeCloseTo(0.3)
    expect(quakeOpacity(48 * 3600)).toBeCloseTo(0.3)
    const mid = quakeOpacity(12 * 3600)
    expect(mid).toBeLessThan(1)
    expect(mid).toBeGreaterThan(0.3)
    expect(quakeOpacity(Number.NaN)).toBeCloseTo(0.3)
  })
})
