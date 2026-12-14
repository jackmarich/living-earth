import { describe, expect, it } from 'vitest'
import {
  ANOMALY_NAME,
  activeFor,
  anomalyCaveat,
  anomalySummary,
  fmtFor,
  learningText,
  sparkPath,
  unusualCountText,
  unusualStatusText,
  type Anomaly,
  type AnomaliesResponse,
} from './model'

const NOW = 1_800_000_000

function an(over: Partial<Anomaly>): Anomaly {
  return {
    id: 'x',
    type: 'circling',
    entity_kind: 'aircraft',
    entity_id: 'abc123',
    label: 'BAW1 circling',
    started_at: NOW - 18 * 60,
    updated_at: NOW - 30,
    ended_at: null,
    lon: 1,
    lat: 2,
    details: {},
    ended: false,
    ...over,
  }
}

function resp(over: Partial<AnomaliesResponse> = {}): AnomaliesResponse {
  return {
    anomalies: [an({})],
    active: { total: 1, by_type: { circling: 1 } },
    stale: false,
    checked_at: NOW - 20,
    ports: { learning: 0, total: 40, ready_at: null },
    ...over,
  }
}

describe('fmtFor', () => {
  it('formats durations', () => {
    expect(fmtFor(30)).toBe('for <1 min')
    expect(fmtFor(720)).toBe('for 12 min')
    expect(fmtFor(8040)).toBe('for 2 h 14 min')
    expect(fmtFor(10800)).toBe('for 3 h')
  })
})

describe('anomalySummary', () => {
  it('circling', () => {
    const a = an({ details: { path_km: 62, radius_km: 9 } })
    expect(anomalySummary(a, NOW)).toBe('Circling for 18 min — 62 km flown within 9 km')
  })
  it('emergency', () => {
    const a = an({
      type: 'emergency',
      started_at: NOW - 240,
      details: { squawk: '7700', meaning: 'General emergency' },
    })
    expect(anomalySummary(a, NOW)).toBe('Squawking 7700 (General emergency) for 4 min')
  })
  it('dark ship', () => {
    const a = an({
      type: 'dark_ship',
      entity_kind: 'vessel',
      started_at: NOW - 8040,
      details: { median_speed_kn: 11 },
    })
    expect(anomalySummary(a, NOW)).toBe('No AIS signal for 2 h 14 min — was making 11 kn')
  })
  it('port congestion', () => {
    const a = an({ type: 'port_congestion', entity_kind: 'port', entity_id: null, details: { n: 31, baseline: 20.4 } })
    expect(anomalySummary(a, NOW)).toBe('31 ships stopped — usually about 20')
  })
  it('an ended episode counts up to its end, not to now', () => {
    const a = an({ details: { path_km: 62, radius_km: 9 }, ended: true, ended_at: NOW - 600 })
    expect(anomalySummary(a, NOW)).toBe('Circling for 8 min — 62 km flown within 9 km')
  })
})

describe('anomalyCaveat / names', () => {
  it('every type has a name and a caveat', () => {
    for (const t of ['emergency', 'circling', 'dark_ship', 'port_congestion'] as const) {
      expect(anomalyCaveat(t)).toBeTruthy()
      expect(ANOMALY_NAME[t]).toBeTruthy()
    }
  })
})

describe('activeFor', () => {
  it('finds the active one and ignores ended', () => {
    const live = an({ id: 'a1' })
    const old = an({ id: 'a0', ended: true, ended_at: NOW - 100 })
    expect(activeFor([old, live], 'aircraft', 'abc123')?.id).toBe('a1')
    expect(activeFor([old], 'aircraft', 'abc123')).toBeNull()
    expect(activeFor([live], 'vessel', 'abc123')).toBeNull()
    expect(activeFor([live], 'aircraft', 'zzz')).toBeNull()
  })
})

describe('unusualCountText', () => {
  it('is off, dash, none or the count', () => {
    expect(unusualCountText(false, resp(), null)).toBe('off')
    expect(unusualCountText(true, null, null)).toBe('—')
    expect(unusualCountText(true, resp(), 'HTTP 503')).toBe('—')
    expect(unusualCountText(true, resp({ stale: true }), null)).toBe('—')
    expect(unusualCountText(true, resp({ stale: null }), null)).toBe('—')
    expect(unusualCountText(true, resp({ active: { total: 0, by_type: {} } }), null)).toBe('none')
    expect(unusualCountText(true, resp({ active: { total: 3, by_type: {} } }), null)).toBe('3')
  })
})

describe('unusualStatusText', () => {
  it('says paused, unknown, or nothing', () => {
    expect(unusualStatusText(resp({ stale: true, checked_at: NOW - 14 * 60 }), null, NOW)).toBe(
      'Detection paused · last check 14 min ago',
    )
    expect(unusualStatusText(resp({ stale: true, checked_at: null }), null, NOW)).toBe('Detection paused')
    expect(unusualStatusText(resp({ checked_at: NOW - 14 * 60 }), 'HTTP 500', NOW)).toBe(
      'Detection paused · last check 14 min ago',
    )
    expect(unusualStatusText(resp({ stale: null, checked_at: null }), null, NOW)).toBe('Detection status unknown')
    expect(unusualStatusText(resp(), null, NOW)).toBeNull()
    expect(unusualStatusText(null, null, NOW)).toBeNull()
  })
})

describe('learningText', () => {
  it('names the UTC ready date', () => {
    const ready = Date.UTC(2025, 11, 16, 23, 0) / 1000
    const r = resp({ ports: { learning: 12, total: 40, ready_at: ready } })
    expect(learningText(r)).toBe('Port congestion: learning normal levels; ready about Tue 16 Dec')
  })
  it('is null once learned or without a port summary', () => {
    expect(learningText(resp())).toBeNull()
    expect(learningText(resp({ ports: null }))).toBeNull()
    expect(learningText(null)).toBeNull()
  })
})

describe('sparkPath', () => {
  it('is empty under two points', () => {
    expect(sparkPath([], 120, 28)).toBe('')
    expect(sparkPath([[0, 5]], 120, 28)).toBe('')
  })
  it('draws two points corner to corner', () => {
    expect(sparkPath([[0, 0], [10, 10]], 120, 28)).toBe('M0,28L120,0')
  })
  it('draws a flat series at mid-height', () => {
    expect(sparkPath([[0, 4], [5, 4], [10, 4]], 120, 28)).toBe('M0,14L60,14L120,14')
  })
})
