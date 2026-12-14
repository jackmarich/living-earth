import { describe, expect, it } from 'vitest'
import { DATA_SECTIONS, pipelineLine } from './dataFacts'
import type { FeedStatus, Status } from './statusModel'

const NOW = Date.parse('2026-12-13T12:00:00Z')
const FRESH = '2026-12-13T11:59:30+00:00'

const feed = (source: string, last_ok_at: string | null = FRESH): FeedStatus => ({
  source,
  last_ok_at,
  events_per_min: null,
  median_lag_s: null,
  errors_24h: null,
})

const status = (feeds: FeedStatus[], events_today: number | null = 1_234_567): Status => ({
  uptime_s: 100,
  events_total: null,
  events_today,
  events_total_by_source: {},
  db_size_bytes: null,
  flight_coverage: {
    tiles: null,
    fetched_last_10min: null,
    median_age_s: null,
    demand_rps: null,
    budget_rps: null,
    stretch: null,
  },
  feeds,
})

const FIVE = ['adsbfi', 'usgs', 'openwaters', 'firms', 'gdacs']

describe('pipelineLine', () => {
  it('counts events today and healthy feeds', () => {
    expect(pipelineLine(status(FIVE.map((s) => feed(s))), NOW)).toBe(
      '1,234,567 events collected today · 5 of 5 feeds healthy',
    )
  })
  it('a stale feed is not healthy', () => {
    const feeds = FIVE.map((s) => feed(s, s === 'usgs' ? '2026-12-13T11:50:00+00:00' : FRESH))
    expect(pipelineLine(status(feeds), NOW)).toBe('1,234,567 events collected today · 4 of 5 feeds healthy')
  })
  it('says so when the numbers are unavailable', () => {
    expect(pipelineLine(null, NOW)).toBe('Live numbers are unavailable right now.')
    expect(
      pipelineLine(
        status(
          FIVE.map((s) => feed(s)),
          null,
        ),
        NOW,
      ),
    ).toBe('Live numbers are unavailable right now.')
  })
})

describe('DATA_SECTIONS', () => {
  it('has unique ids covering every section the page promises', () => {
    const ids = DATA_SECTIONS.map((s) => s.id)
    expect(new Set(ids).size).toBe(ids.length)
    for (const id of [
      'flights',
      'ships',
      'earthquakes',
      'fires',
      'storms',
      'ports',
      'unusual',
      'pipeline',
      'storage',
      'credits',
    ]) {
      expect(ids).toContain(id)
    }
    for (const s of DATA_SECTIONS) expect(s.title).toBeTruthy()
  })
})
