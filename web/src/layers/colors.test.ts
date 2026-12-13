import { describe, expect, it } from 'vitest'
import {
  GROUND_COLOR,
  altitudeColor,
  depthColor,
  FIRE_LEGEND,
  fireColor,
  fireOpacity,
  fireRadiusM,
  FIRE_MAX_RADIUS_M,
  magRadiusPx,
  quakeOpacity,
  VESSEL_CATS,
  VESSEL_LEGEND,
  vesselColor,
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

describe('vesselColor', () => {
  it('has the agreed hue per category', () => {
    const hue = (c: number[]) => {
      const [r, g, b] = c.map((x) => x / 255)
      const max = Math.max(r, g, b)
      const min = Math.min(r, g, b)
      const d = max - min
      if (d === 0) return -1
      const h = max === r ? ((g - b) / d) % 6 : max === g ? (b - r) / d + 2 : (r - g) / d + 4
      return (h * 60 + 360) % 360
    }
    expect(hue(vesselColor('cargo'))).toBeGreaterThan(90) // green
    expect(hue(vesselColor('cargo'))).toBeLessThan(160)
    expect(hue(vesselColor('tanker'))).toBeLessThan(30) // red-orange
    expect(hue(vesselColor('passenger'))).toBeGreaterThan(200) // blue
    expect(hue(vesselColor('passenger'))).toBeLessThan(240)
    expect(hue(vesselColor('fishing'))).toBeGreaterThan(40) // yellow
    expect(hue(vesselColor('fishing'))).toBeLessThan(65)
    expect(hue(vesselColor('pleasure'))).toBeGreaterThan(255) // violet
    expect(hue(vesselColor('pleasure'))).toBeLessThan(300)
    expect(hue(vesselColor('highspeed'))).toBeGreaterThan(170) // cyan
    expect(hue(vesselColor('highspeed'))).toBeLessThan(200)
  })

  it('tug and other share the grey; unknown categories are other', () => {
    expect(vesselColor('tug')).toEqual(vesselColor('other'))
    expect(vesselColor(null)).toEqual(vesselColor('other'))
    expect(vesselColor('submarine')).toEqual(vesselColor('other'))
    const [r, g, b] = vesselColor('other')
    expect(Math.max(r, g, b) - Math.min(r, g, b)).toBeLessThan(40)
  })

  it('every colored category is distinct', () => {
    const colored = VESSEL_CATS.filter((c) => c !== 'tug' && c !== 'other')
    for (const a of colored) for (const b of colored) if (a !== b) expect(dist(vesselColor(a), vesselColor(b))).toBeGreaterThan(60)
  })

  it('legend lists every category once, with labels and CSS colors', () => {
    const cats = VESSEL_LEGEND.flatMap((e) => e.cats)
    expect([...cats].sort()).toEqual([...VESSEL_CATS].sort())
    for (const e of VESSEL_LEGEND) {
      expect(e.label).toBeTruthy()
      expect(e.css).toBe(`rgb(${vesselColor(e.cats[0]).join(' ')})`)
    }
    expect(VESSEL_LEGEND.find((e) => e.cats.includes('tug'))?.cats).toEqual(['tug', 'other'])
  })
})

describe('fires', () => {
  it('FRP ramp runs yellow -> orange -> red -> white-hot', () => {
    const [r1, g1, b1] = fireColor(1)
    expect(r1).toBeGreaterThan(200)
    expect(g1).toBeGreaterThan(180) // yellow
    expect(b1).toBeLessThan(140)
    const [r2, g2] = fireColor(10)
    expect(r2).toBeGreaterThan(200)
    expect(g2).toBeLessThan(g1) // orange
    const [r3, g3, b3] = fireColor(100)
    expect(r3).toBeGreaterThan(180)
    expect(g3).toBeLessThan(110) // red
    expect(b3).toBeLessThan(110)
    const [r4, g4, b4] = fireColor(1000)
    expect(Math.min(r4, g4, b4)).toBeGreaterThan(200) // white-hot
    expect(fireColor(1e6)).toEqual(fireColor(1000))
    expect(fireColor(0.01)).toEqual(fireColor(1))
  })

  it('unknown FRP is drawn as the coolest color', () => {
    expect(fireColor(null)).toEqual(fireColor(1))
    expect(fireColor(Number.NaN)).toEqual(fireColor(1))
  })

  it('radius (m) grows with detections and stays inside half a 0.1° cell', () => {
    expect(fireRadiusM(1)).toBe(1500)
    expect(fireRadiusM(null)).toBe(1500)
    expect(fireRadiusM(0)).toBe(1500)
    expect(fireRadiusM(4)).toBeGreaterThan(fireRadiusM(2))
    expect(fireRadiusM(10_000)).toBe(FIRE_MAX_RADIUS_M)
    expect(FIRE_MAX_RADIUS_M).toBeLessThanOrEqual(5500) // 0.1° ≈ 11 km: neighbours never merge
  })

  it('opacity fades from 1 to 0.25 over 24 h', () => {
    expect(fireOpacity(0)).toBe(1)
    expect(fireOpacity(-5)).toBe(1)
    expect(fireOpacity(12 * 3600)).toBeCloseTo(0.625)
    expect(fireOpacity(24 * 3600)).toBeCloseTo(0.25)
    expect(fireOpacity(48 * 3600)).toBeCloseTo(0.25)
    expect(fireOpacity(Number.NaN)).toBe(0.25)
  })

  it('legend stops are CSS colors at 1, 10, 100, 1000 MW', () => {
    expect(FIRE_LEGEND.map(([v]) => v)).toEqual([1, 10, 100, 1000])
    expect(FIRE_LEGEND[2][1]).toMatch(/^rgb\(/)
  })
})
