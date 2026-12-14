import { describe, expect, it } from 'vitest'
import {
  DETECTOR_NAMES,
  FEED_NAMES,
  currentError,
  detectorHealth,
  feedHealth,
  fmtLag,
  schedulerLoad,
  type DetectorStatus,
  type FeedStatus,
} from './statusModel'

const feed = (last_ok_at: string | null, source = 'usgs'): FeedStatus => ({
  source, last_ok_at, events_per_min: null, median_lag_s: null, errors_24h: null,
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

describe('feeds', () => {
  it('names all five feeds the API reports, with an attribution link each', () => {
    for (const k of ['usgs', 'adsbfi', 'openwaters', 'firms', 'gdacs']) {
      expect(FEED_NAMES[k]?.name).toBeTruthy()
      expect(FEED_NAMES[k]?.href).toMatch(/^https:\/\//)
    }
  })
  it('explains the bursty and rare feeds', () => {
    expect(FEED_NAMES.firms.note).toMatch(/satellite pass/i)
    expect(FEED_NAMES.gdacs.note).toMatch(/no active (storms|tropical cyclones).*healthy/i)
  })
})

describe('feedHealth for slow feeds', () => {
  const now = Date.parse('2026-12-13T12:00:00Z')
  it('a 15 min poller is ok 14 min after its last success, not stale', () => {
    const t = '2026-12-13T11:46:00+00:00'
    expect(feedHealth(feed(t), now)).toBe('stale')
    expect(feedHealth(feed(t, 'firms'), now)).toBe('ok')
    expect(feedHealth(feed(t, 'gdacs'), now)).toBe('ok')
  })
  it('still goes stale then down when a slow feed really stops', () => {
    expect(feedHealth(feed('2026-12-13T11:10:00+00:00', 'firms'), now)).toBe('stale')
    expect(feedHealth(feed('2026-12-13T09:00:00+00:00', 'firms'), now)).toBe('down')
  })
  it('an unknown source uses the default thresholds', () => {
    expect(feedHealth(feed('2026-12-13T11:50:00+00:00', 'other'), now)).toBe('stale')
  })
})

describe('fmtLag', () => {
  it('seconds under 2 min, minutes above, dash for null', () => {
    expect(fmtLag(1.27)).toBe('1.3 s')
    expect(fmtLag(2075.7)).toBe('35 min')
    expect(fmtLag(null)).toBe('\u2014')
  })
})

describe('schedulerLoad', () => {
  const cov = (demand_rps: number | null, stretch: number | null) => ({
    tiles: 1180, fetched_last_10min: 500, median_age_s: 300, demand_rps, budget_rps: 0.85, stretch,
  })
  it('is ok when demand fits the budget and tiles are on time', () => {
    expect(schedulerLoad(cov(0.8, 0.95))).toEqual({ tone: 'ok', value: '0.80 / 0.85 req/s', sub: 'intervals on schedule' })
  })
  it('flags stretched intervals', () => {
    const l = schedulerLoad(cov(0.8, 1.6))
    expect(l.tone).toBe('amber')
    expect(l.sub).toBe('intervals stretched 1.6×')
  })
  it('flags demand over budget even before stretch shows it', () => {
    expect(schedulerLoad(cov(1.1, 1.0)).tone).toBe('amber')
  })
  it('is unknown without data', () => {
    expect(schedulerLoad(cov(null, null))).toEqual({ tone: null, value: '—', sub: 'no scheduler data yet' })
    expect(schedulerLoad(undefined).tone).toBeNull()
  })
})

describe('detectorHealth', () => {
  const now = Date.parse('2026-12-13T12:00:00Z')
  const det = (ageS: number | null, interval_s: number | null = 60): DetectorStatus => ({
    name: 'circling', interval_s, last_ok_at: ageS == null ? null : new Date(now - ageS * 1000).toISOString(),
    last_error_at: null, last_error: null, last_n: 0, duration_ms: 10,
  })
  it('is ok at 2x the interval, stale at 5x, down at 11x', () => {
    expect(detectorHealth(det(120), now)).toBe('ok')
    expect(detectorHealth(det(300), now)).toBe('stale')
    expect(detectorHealth(det(660), now)).toBe('down')
  })
  it('is unknown when it never ran or the interval is unknown', () => {
    expect(detectorHealth(det(null), now)).toBe('unknown')
    expect(detectorHealth(det(30, null), now)).toBe('unknown')
  })
  it('names the four detectors', () => {
    expect(Object.keys(DETECTOR_NAMES)).toEqual(['emergency', 'circling', 'dark_ship', 'port_congestion'])
  })
})

describe('currentError', () => {
  const d = (ok: string | null, err: string | null): DetectorStatus => ({
    name: 'circling', interval_s: 60, last_ok_at: ok, last_error_at: err, last_error: err ? 'timeout' : null,
    last_n: 0, duration_ms: 1,
  })
  it('shows an error only while it is newer than the last success', () => {
    expect(currentError(d('2026-12-13T12:00:00Z', '2026-12-13T11:00:00Z'))).toBeNull()
    expect(currentError(d('2026-12-13T11:00:00Z', '2026-12-13T12:00:00Z'))).toBe('timeout')
    expect(currentError(d(null, '2026-12-13T12:00:00Z'))).toBe('timeout')
    expect(currentError(d('2026-12-13T12:00:00Z', null))).toBeNull()
  })
})
