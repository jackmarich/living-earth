import { describe, expect, it } from 'vitest'
import { GLIDE_MS, MAX_PREDICT_SEC, glide, motionPosition, predict } from './predict'
import { MOTION_VS_DECL, motionTransforms } from './MotionExtension'

describe('predict', () => {
  it('predict_east_along_equator', () => {
    // 250 m/s for 600 s (the horizon cap) = 150 km = 1.3475 deg of longitude
    const [lon, lat] = predict({ lon: 0, lat: 0, speedMs: 250, headingDeg: 90 }, 600)
    expect(Math.abs(lon - 1.3475)).toBeLessThanOrEqual(0.001)
    expect(Math.abs(lat)).toBeLessThanOrEqual(0.01)
  })

  it('predict_stationary', () => {
    const p = { lon: 12.5, lat: 41.9, speedMs: 0, headingDeg: 45 }
    expect(predict(p, 600)).toEqual([12.5, 41.9])
  })

  it('predict_slow_is_stationary', () => {
    const p = { lon: 12.5, lat: 41.9, speedMs: 0.9, headingDeg: 45 }
    expect(predict(p, 600)).toEqual([12.5, 41.9])
  })

  it('predict_null_heading', () => {
    const p = { lon: -3.7, lat: 40.4, speedMs: 230, headingDeg: null }
    expect(predict(p, 600)).toEqual([-3.7, 40.4])
  })

  it('predict_null_speed', () => {
    const p = { lon: -3.7, lat: 40.4, speedMs: null, headingDeg: 90 }
    expect(predict(p, 600)).toEqual([-3.7, 40.4])
  })

  it('predict_crosses_antimeridian', () => {
    const [lon, lat] = predict({ lon: 179.9, lat: 0, speedMs: 250, headingDeg: 90 }, 120)
    expect(lon).toBeGreaterThanOrEqual(-180)
    expect(lon).toBeLessThanOrEqual(-179.5)
    expect(Math.abs(lat)).toBeLessThan(0.001)
  })

  it('predict_near_pole', () => {
    const [lon, lat] = predict({ lon: 10, lat: 89.9, speedMs: 250, headingDeg: 0 }, 120)
    expect(Number.isNaN(lon)).toBe(false)
    expect(Number.isNaN(lat)).toBe(false)
    expect(lat).toBeLessThanOrEqual(90)
    // 30 km north from 89.9 passes over the pole and comes down the other side.
    expect(lat).toBeGreaterThan(89.5)
    expect(lon).toBeGreaterThanOrEqual(-180)
    expect(lon).toBeLessThan(180)
  })

  it('predict_exactly_at_pole_has_no_nan', () => {
    const [lon, lat] = predict({ lon: 0, lat: 90, speedMs: 250, headingDeg: 180 }, 60)
    expect(Number.isFinite(lon)).toBe(true)
    expect(Number.isFinite(lat)).toBe(true)
    expect(lat).toBeLessThan(90)
  })

  it('predict_zero_dt_is_unchanged', () => {
    expect(predict({ lon: 5, lat: 5, speedMs: 250, headingDeg: 33 }, 0)).toEqual([5, 5])
  })

  it('predict_north_moves_lat_only', () => {
    // 250 m/s * 444.8 s ~ 111.2 km ~ 1 degree of latitude
    const [lon, lat] = predict({ lon: 20, lat: 10, speedMs: 250, headingDeg: 0 }, 444.8)
    expect(lon).toBeCloseTo(20, 6)
    expect(lat).toBeCloseTo(11, 2)
  })

  it('predict_normalizes_longitude_to_half_open_range', () => {
    const [lon] = predict({ lon: 179.999, lat: 0, speedMs: 250, headingDeg: 90 }, 1)
    expect(lon).toBeGreaterThanOrEqual(-180)
    expect(lon).toBeLessThan(180)
  })
})

describe('glide', () => {
  it('glide_short_way', () => {
    const [lon, lat] = glide([179, 0], [-179, 0], 0.5)
    expect(Math.abs(Math.abs(lon) - 180)).toBeLessThan(1e-9)
    expect(lat).toBeCloseTo(0, 9)
  })

  it('glide_endpoints', () => {
    expect(glide([10, 20], [12, 24], 0)).toEqual([10, 20])
    const [lon, lat] = glide([10, 20], [12, 24], 1)
    expect(lon).toBeCloseTo(12, 9)
    expect(lat).toBeCloseTo(24, 9)
  })

  it('glide_clamps_u', () => {
    const [lon] = glide([10, 20], [12, 24], 2)
    expect(lon).toBeCloseTo(12, 9)
  })

  it('glide_duration_constant', () => {
    expect(GLIDE_MS).toBe(2000)
  })
})

describe('motionPosition (CPU twin of the shader)', () => {
  const state = {
    lon: 0,
    lat: 0,
    speedMs: 250,
    headingDeg: 90,
    observedAtSec: 1000,
    glideFrom: [-1, 0.5] as [number, number],
    glideStartSec: 1010,
  }

  it('starts at the glide origin', () => {
    const [lon, lat] = motionPosition(state, 1010)
    expect(lon).toBeCloseTo(-1, 9)
    expect(lat).toBeCloseTo(0.5, 9)
  })

  it('follows predict once the glide is over', () => {
    const now = 1010 + GLIDE_MS / 1000 + 5
    expect(motionPosition(state, now)).toEqual(predict(state, now - state.observedAtSec))
  })

  it('is between origin and prediction mid-glide', () => {
    const now = 1010 + GLIDE_MS / 2000
    const [lon] = motionPosition(state, now)
    const [target] = predict(state, now - state.observedAtSec)
    expect(lon).toBeGreaterThan(-1)
    expect(lon).toBeLessThan(target)
  })

  it('never predicts backwards in time', () => {
    const early = { ...state, glideStartSec: 0 }
    expect(motionPosition(early, 900)).toEqual([0, 0])
  })
})

describe('hardening (CPU and GPU in lockstep)', () => {
  const p = { lon: 0, lat: 0, speedMs: 250, headingDeg: 90 }

  it('caps the prediction horizon at MAX_PREDICT_SEC', () => {
    expect(MAX_PREDICT_SEC).toBe(600)
    expect(predict(p, 3600)).toEqual(predict(p, MAX_PREDICT_SEC))
    // 250 m/s for 600 s is 150 km, about 1.35 degrees on the equator
    expect(predict(p, 1e6)[0]).toBeCloseTo(1.3476, 3)
  })

  it('treats a non-finite heading or speed as stationary', () => {
    expect(predict({ ...p, headingDeg: Number.NaN }, 60)).toEqual([0, 0])
    expect(predict({ ...p, headingDeg: Number.POSITIVE_INFINITY }, 60)).toEqual([0, 0])
    expect(predict({ ...p, speedMs: Number.NaN }, 60)).toEqual([0, 0])
  })

  it('a non-finite observedAt means no prediction', () => {
    const s = { ...p, observedAtSec: Number.NaN, glideFrom: [0, 0] as [number, number], glideStartSec: 0 }
    expect(motionPosition(s, 5000)).toEqual([0, 0])
    expect(motionPosition({ ...s, observedAtSec: Number.POSITIVE_INFINITY }, 5000)).toEqual([0, 0])
  })

  it('a non-finite glideStart means no glide', () => {
    const s = { ...p, observedAtSec: 1000, glideFrom: [5, 5] as [number, number], glideStartSec: Number.NaN }
    expect(motionPosition(s, 1000)).toEqual([0, 0])
  })

  it('the shader mirrors the horizon cap and the observedAt guard', () => {
    expect(MOTION_VS_DECL).toContain(`MOTION_MAX_PREDICT_SEC = ${MAX_PREDICT_SEC.toFixed(1)}`)
    expect(MOTION_VS_DECL).toMatch(/min\(dtSec, MOTION_MAX_PREDICT_SEC\)/)
    const rel = motionTransforms({ epochSec: 1000 })
    // non-finite observedAt -> far future on the GPU, so now - observedAt <= 0: no prediction
    expect(rel.observedAt(Number.NaN)).toBeGreaterThan(1e8)
    expect(rel.observedAt(1010)).toBe(10)
    expect(rel.heading(Number.NaN)).toBe(-1)
    expect(rel.heading(-90)).toBe(270)
    expect(rel.speed(Number.NaN)).toBe(0)
    expect(rel.glideStart(Number.NaN)).toBeLessThan(-1e8)
  })
})
