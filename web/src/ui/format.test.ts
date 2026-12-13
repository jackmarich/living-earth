import { describe, expect, it } from 'vitest'
import { fmtAgo, fmtBytes, fmtCount, fmtDuration, fmtFeet, fmtHeading, fmtKnots, fmtReplayTime, fmtUtcClock } from './format'

describe('format', () => {
  it('counts use thin grouping and dash for null', () => {
    expect(fmtCount(9842)).toBe('9,842')
    expect(fmtCount(null)).toBe('—')
  })
  it('altitude in feet, ground and null', () => {
    expect(fmtFeet(10668)).toBe('35,000 ft')
    expect(fmtFeet(null)).toBe('—')
    expect(fmtFeet(0, true)).toBe('Ground')
  })
  it('speed in knots and heading with compass point', () => {
    expect(fmtKnots(231.5)).toBe('450 kt')
    expect(fmtKnots(null)).toBe('—')
    expect(fmtHeading(92)).toBe('092° E')
    expect(fmtHeading(359.6)).toBe('000° N')
    expect(fmtHeading(null)).toBe('—')
  })
  it('relative ages', () => {
    expect(fmtAgo(5)).toBe('5 s ago')
    expect(fmtAgo(125)).toBe('2 min ago')
    expect(fmtAgo(7300)).toBe('2 h ago')
    expect(fmtAgo(-3)).toBe('just now')
    expect(fmtAgo(null)).toBe('—')
  })
  it('durations and bytes', () => {
    expect(fmtDuration(59)).toBe('59s')
    expect(fmtDuration(3725)).toBe('1h 02m')
    expect(fmtDuration(93600)).toBe('1d 2h')
    expect(fmtBytes(1536)).toBe('1.5 KB')
    expect(fmtBytes(5.2e9)).toBe('4.8 GB')
    expect(fmtBytes(null)).toBe('—')
  })
  it('UTC clock', () => {
    expect(fmtUtcClock(Date.UTC(2026, 11, 13, 12, 4, 31))).toBe('12:04:31')
  })
})

describe('fmtReplayTime', () => {
  it('shows day, month and UTC time of an epoch', () => {
    expect(fmtReplayTime(Date.UTC(2026, 11, 12, 14, 5, 9) / 1000)).toBe('12 Dec 14:05:09')
  })
})
