import { describe, expect, it, vi } from 'vitest'
import { applyPollResult, fetchJson, type PollState } from '../ui/usePoll'
import { apiHealthTile, HEALTH_ACCEPT_STATUS, type Health } from './statusModel'

const URL = '/api/healthz'
const res = (status: number, body: unknown) =>
  new Response(typeof body === 'string' ? body : JSON.stringify(body), {
    status,
    headers: { 'content-type': 'application/json' },
  })

async function poll(prev: PollState<Health>, fetcher: () => Promise<Response>, now = 1000): Promise<PollState<Health>> {
  vi.stubGlobal('fetch', vi.fn(fetcher))
  try {
    return applyPollResult(prev, URL, await fetchJson<Health>(URL, { acceptStatus: HEALTH_ACCEPT_STATUS }), now)
  } finally {
    vi.unstubAllGlobals()
  }
}

const empty: PollState<Health> = { data: null, error: null, at: 0, url: null }
const degradedBody = { ok: false, failed: ['postgres', 'stream_tail'], checks: { redis: true, postgres: false, stream_tail: false } }

describe('fetchJson', () => {
  it('parses the JSON body of an accepted non-2xx status', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => res(503, degradedBody)))
    const r = await fetchJson<Health>(URL, { acceptStatus: [503] })
    vi.unstubAllGlobals()
    expect(r).toEqual({ ok: true, data: degradedBody })
  })

  it('treats other non-2xx statuses, unparseable bodies and network errors as errors', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => res(500, 'boom')))
    expect(await fetchJson(URL, { acceptStatus: [503] })).toEqual({ ok: false, error: 'HTTP 500' })
    vi.stubGlobal('fetch', vi.fn(async () => res(503, '<html>')))
    expect((await fetchJson(URL, { acceptStatus: [503] })).ok).toBe(false)
    vi.stubGlobal('fetch', vi.fn(async () => { throw new TypeError('Failed to fetch') }))
    expect(await fetchJson(URL)).toEqual({ ok: false, error: 'Failed to fetch' })
    vi.unstubAllGlobals()
  })
})

describe('API health tile', () => {
  it('first poll degraded (503): shows Degraded and the failing checks', async () => {
    const s = await poll(empty, async () => res(503, degradedBody))
    const tile = apiHealthTile(s)
    expect(tile.value).toBe('Degraded')
    expect(tile.tone).toBe('bad')
    expect(tile.sub).toBe('failing: postgres, stream_tail')
  })

  it('healthy then degraded: switches from Healthy to Degraded', async () => {
    const s1 = await poll(empty, async () => res(200, { ok: true }))
    expect(apiHealthTile(s1)).toMatchObject({ value: 'Healthy', tone: 'ok' })
    const s2 = await poll(s1, async () => res(503, { ok: false, failed: ['redis'] }), 2000)
    expect(apiHealthTile(s2)).toMatchObject({ value: 'Degraded', tone: 'bad', sub: 'failing: redis' })
  })

  it('healthy then network error: no longer Healthy (stale health is not shown as good)', async () => {
    const s1 = await poll(empty, async () => res(200, { ok: true }))
    const s2 = await poll(s1, async () => { throw new TypeError('Failed to fetch') }, 2000)
    const tile = apiHealthTile(s2)
    expect(tile.value).toBe('Unreachable')
    expect(tile.tone).toBe('bad')
    expect(tile.sub).toContain('Failed to fetch')
  })

  it('healthy then a non-accepted error status (502 from the proxy): Unreachable', async () => {
    const s1 = await poll(empty, async () => res(200, { ok: true }))
    const s2 = await poll(s1, async () => res(502, 'Bad Gateway'), 2000)
    expect(apiHealthTile(s2)).toMatchObject({ value: 'Unreachable', tone: 'bad' })
  })

  it('before the first poll: unknown', () => {
    const tile = apiHealthTile(empty)
    expect(tile.value).toBe('—')
    expect(tile.tone).toBeUndefined()
  })
})
