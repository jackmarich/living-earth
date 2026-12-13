import { describe, expect, it } from 'vitest'
import { feedHealth, fmtLag, type FeedStatus } from './statusModel'

const feed = (last_ok_at: string | null): FeedStatus => ({
  source: 'usgs', last_ok_at, events_per_min: null, median_lag_s: null, errors_24h: null,
})

describe('feedHealth', () => {
  const now = Date.parse('2026-12-13T12:00:00Z')
  it('is ok within 3 min, stale within 15 min, then down', () => {
    expect(feedHealth(feed('2026-12-13T11:59:00+00:00'), now)).toBe('ok')
    expect(feedHealth(feed('2026-12-13T11:50:00+00:00'), now)).toBe('stale')
    expect(feedHealth(feed('2026-12-13T11:00:00+00:00'), now)).toBe('down')
  })
  it('is unknown with no success yet or an unparseable time', () => {
    expect(feedHealth(feed(null), now)).toBe('unknown')
    expect(feedHealth(feed('garbage'), now)).toBe('unknown')
  })
})

describe('fmtLag', () => {
  it('seconds under 2 min, minutes above, dash for null', () => {
    expect(fmtLag(1.27)).toBe('1.3 s')
    expect(fmtLag(2075.7)).toBe('35 min')
    expect(fmtLag(null)).toBe('\u2014')
  })
})
