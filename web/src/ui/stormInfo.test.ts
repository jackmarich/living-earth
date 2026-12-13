import { describe, expect, it } from 'vitest'
import { STORM_EMPTY_TEXT, fmtWind, stormCountText } from './stormInfo'

describe('storm info', () => {
  it('wind in km/h and knots', () => {
    expect(fmtWind(296.3)).toBe('296 km/h · 160 kt')
    expect(fmtWind(null)).toBe('—')
  })

  it('an empty storm layer says so instead of looking broken', () => {
    expect(STORM_EMPTY_TEXT).toBe('No active tropical cyclones')
    expect(stormCountText(true, 0)).toBe('none')
    expect(stormCountText(true, 2)).toBe('2')
    expect(stormCountText(false, 2)).toBe('off')
  })
})
