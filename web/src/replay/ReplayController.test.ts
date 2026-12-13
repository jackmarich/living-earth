import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { KindStore } from '../live/KindStore'
import type { LiveChange } from '../live/LiveClient'
import { FIELDS, KINDS, type Kind, type WireRow } from '../live/protocol'
import { RETRY_MS, ReplayController, SLICE_S, type ReplayDeps } from './ReplayController'

/** What a seek asks for with every layer on. */
const ALL = `kinds=${KINDS.join(',')}`

/** Wall clock at the start of every test: an exact multiple of 900 s. */
const NOW = 1_800_000_000
const H = 3600

type Fix = Record<string, string | number | boolean | null>
const row = (kind: Kind, f: Fix): WireRow => FIELDS[kind].map((k) => (f[k] ?? null) as WireRow[number])
const plane = (id: string, t: number, lon: number): Fix => ({
  id, t, lon, lat: 10, alt_m: 10000, speed_ms: 0, heading_deg: 90, callsign: id, on_ground: false,
})
const ship = (id: string, t: number, lon: number): Fix => ({ id, t, lon, lat: 5, speed_ms: 0, heading_deg: 0, name: id })
const quake = (id: string, t: number): Fix => ({ id, t, lon: 1, lat: 2, mag: 5, depth_km: 10, place: 'x' })
const fire = (id: string, t: number): Fix => ({ id, t, t0: t, lon: 3, lat: 4, frp: 9, n: 1 })

/**
 * A fake replay API over a list of stored fixes, with the server's rules:
 * slices are half-open, at most 900 s, never older than 24 h.
 */
class FakeApi {
  fixes: Record<Kind, Fix[]> = { aircraft: [], earthquake: [], vessel: [], fire: [], storm: [] }
  urls: string[] = []
  inFlight = 0
  maxInFlight = 0
  /** When set, requests wait for `release()`. */
  hold = false
  failNext = 0
  private waiting: (() => void)[] = []

  fetch = async (url: string): Promise<unknown> => {
    this.urls.push(url)
    this.inFlight++
    this.maxInFlight = Math.max(this.maxInFlight, this.inFlight)
    try {
      if (this.hold) await new Promise<void>((r) => this.waiting.push(r))
      else await Promise.resolve()
      if (this.failNext > 0) {
        this.failNext--
        throw new Error('HTTP 503')
      }
      return this.answer(url)
    } finally {
      this.inFlight--
    }
  }

  release(): void {
    const w = this.waiting
    this.waiting = []
    w.forEach((r) => r())
  }

  private answer(url: string): unknown {
    const u = new URL(url, 'http://x')
    const now = Date.now() / 1000
    const ttl: Record<Kind, number> = { aircraft: 900, vessel: 1800, storm: 9 * H, earthquake: 24 * H, fire: 24 * H }
    if (u.pathname === '/api/replay/positions') {
      const kind = u.searchParams.get('kind') as Kind
      const from = Number(u.searchParams.get('from'))
      const to = Number(u.searchParams.get('to'))
      if (to - from > 900 || to < from || from < now - 24 * H) throw new Error('HTTP 400')
      const rows = this.fixes[kind]
        .filter((f) => (f.t as number) >= from && (f.t as number) < to)
        .sort((a, b) => (a.t as number) - (b.t as number))
      return { kind, from, to, fields: FIELDS[kind], rows: rows.map((f) => row(kind, f)) }
    }
    if (u.pathname === '/api/replay/state') {
      const at = Number(u.searchParams.get('at'))
      if (at < now - 24 * H) throw new Error('HTTP 400')
      const layers: Record<string, unknown> = {}
      const only = u.searchParams.get('kinds')?.split(',') as Kind[] | undefined
      for (const kind of only ?? KINDS) {
        const latest = new Map<string, Fix>()
        for (const f of this.fixes[kind]) {
          const t = f.t as number
          if (t > at || t < at - ttl[kind]) continue
          const old = latest.get(f.id as string)
          if (!old || (old.t as number) < t) latest.set(f.id as string, f)
        }
        layers[kind] = { fields: FIELDS[kind], rows: [...latest.values()].map((f) => row(kind, f)) }
      }
      return { at, layers }
    }
    throw new Error('HTTP 404')
  }
}

const stores = () =>
  Object.fromEntries(KINDS.map((k) => [k, new KindStore(k)])) as Record<Kind, KindStore>
const lonOf = (s: KindStore, id: string) => s.num.lon[s.slotOf(id)!]
const positionUrls = (api: FakeApi) => api.urls.filter((u) => u.includes('/positions'))

let api: FakeApi
let st: Record<Kind, KindStore>
let emitted: LiveChange[][]
let ended: number
let rc: ReplayController

function make(over: Partial<ReplayDeps> = {}) {
  rc = new ReplayController({
    stores: st,
    fetchJson: api.fetch,
    serverNow: () => Date.now() / 1000,
    emit: (c) => emitted.push(c),
    onEnd: () => ended++,
    ...over,
  })
  return rc
}

/** Advance the fake wall clock, letting fetches settle and timers fire. */
const advance = (ms: number) => vi.advanceTimersByTimeAsync(ms)

beforeEach(() => {
  vi.useFakeTimers()
  vi.setSystemTime(NOW * 1000)
  api = new FakeApi()
  st = stores()
  emitted = []
  ended = 0
})
afterEach(() => {
  rc?.stop()
  vi.useRealTimers()
})

describe('seek', () => {
  it('clears the stores, loads /state and applies it as a snapshot', async () => {
    const T = NOW - 6 * H
    st.aircraft.upsert(FIELDS.aircraft, row('aircraft', plane('live-only', NOW, 50)))
    api.fixes.aircraft = [plane('a1', T - 60, 1), plane('a1', T + 60, 2), plane('old', T - 2000, 9)]
    api.fixes.vessel = [ship('v1', T - 600, 7)]
    api.fixes.earthquake = [quake('q1', T - H), quake('later', T + 60)]
    api.fixes.fire = [fire('f1', T - 2 * H)]
    make().start(T)
    await advance(0)

    expect(api.urls[0]).toBe(`/api/replay/state?at=${T}&${ALL}`)
    expect(st.aircraft.has('live-only')).toBe(false)
    expect(st.aircraft.liveIds()).toEqual(['a1'])
    expect(lonOf(st.aircraft, 'a1')).toBe(1) // the fix at T - 60, not the later one
    expect(st.vessel.liveIds()).toEqual(['v1'])
    expect(st.earthquake.liveIds()).toEqual(['q1'])
    expect(st.fire.liveIds()).toEqual(['f1'])
    expect(rc.nowSec()).toBe(T)
    const snap = emitted.flat().filter((c) => c.snapshot && c.upserted.length)
    expect(snap.map((c) => c.kind).sort()).toEqual(['aircraft', 'earthquake', 'fire', 'vessel'])
  })

  it('asks /state only for the kinds that are on', async () => {
    make({ kinds: ['storm', 'aircraft'] }).start(NOW - 6 * H)
    await advance(0)
    expect(api.urls[0]).toBe(`/api/replay/state?at=${NOW - 6 * H}&kinds=aircraft,storm`)
  })

  it('with every kind off, seeks without asking the server', async () => {
    make({ kinds: [] }).start(NOW - 6 * H)
    await advance(0)
    expect(api.urls).toEqual([])
    expect(rc.view.loading).toBe(false)
  })

  it('retries a seek answered 503 (replay busy) after RETRY_MS', async () => {
    let status = 503
    const urls: string[] = []
    vi.stubGlobal('fetch', async (url: string) => {
      urls.push(url)
      return new Response(JSON.stringify({ at: 0, layers: {} }), { status, headers: { 'retry-after': '2' } })
    })
    try {
      make({ fetchJson: undefined }).start(NOW - 6 * H)
      await advance(0)
      expect(rc.view.error).toBe('HTTP 503')
      expect(urls).toHaveLength(1)
      status = 200
      await advance(RETRY_MS - 500)
      expect(urls).toHaveLength(1) // not before RETRY_MS
      await advance(1000)
      expect(urls[1]).toBe(urls[0])
      expect(rc.view.error).toBeNull()
    } finally {
      vi.unstubAllGlobals()
    }
  })

  it('clamps a seek to the replay window, slightly inside 24 h', async () => {
    make().start(NOW - 30 * H)
    await advance(0)
    const at = Number(new URL(api.urls[0], 'http://x').searchParams.get('at'))
    expect(at).toBeGreaterThan(NOW - 24 * H)
    expect(at).toBeLessThanOrEqual(NOW - 24 * H + 120)
  })
})

describe('play', () => {
  it('at 60x applies slice rows in time order as the clock passes them', async () => {
    const T = NOW - 6 * H // aligned to 900 s
    api.fixes.aircraft = [plane('a1', T + 60, 1), plane('a1', T + 180, 2), plane('a1', T + 300, 3)]
    api.fixes.vessel = [ship('v1', T + 120, 4)]
    make().start(T)
    rc.play(60)
    await advance(0) // state + first slice loaded, clock not moved yet
    expect(st.aircraft.has('a1')).toBe(false)

    await advance(1500) // 90 s of replay
    expect(rc.nowSec()).toBeCloseTo(T + 90, 0)
    expect(lonOf(st.aircraft, 'a1')).toBe(1)
    expect(st.vessel.has('v1')).toBe(false)

    await advance(1500) // 180 s
    expect(lonOf(st.aircraft, 'a1')).toBe(2)
    expect(st.vessel.has('v1')).toBe(true)

    await advance(2500) // 330 s
    expect(lonOf(st.aircraft, 'a1')).toBe(3)
    // An update of a known plane is a delta change with its previous row (for the glide).
    const ups = emitted.flat().filter((c) => c.kind === 'aircraft' && !c.snapshot && c.upserted.length)
    expect(ups.length).toBe(3)
    expect(ups[0].prev[0]).toBeNull()
    expect(ups[1].prev[0]?.lon).toBe(1)
  })

  it('runs the clock at 1x, 10x and 60x and stands still when paused', async () => {
    const T = NOW - 6 * H
    make().start(T)
    await advance(0)
    rc.play(10)
    await advance(2000)
    expect(rc.nowSec()).toBeCloseTo(T + 20, 0)
    rc.pause()
    await advance(5000)
    expect(rc.nowSec()).toBeCloseTo(T + 20, 0)
    rc.play(1)
    await advance(3000)
    expect(rc.nowSec()).toBeCloseTo(T + 23, 0)
    expect(() => rc.play(7 as never)).toThrow()
  })

  it('waits at the end of the loaded data instead of skipping rows', async () => {
    const T = NOW - 6 * H
    api.fixes.aircraft = [plane('a1', T + 600, 1)]
    make().start(T)
    await advance(1000) // paused: one slice is buffered, [T, T + 900)
    api.hold = true // the next slice is slow
    rc.play(60)
    await advance(45_000) // 45 min of replay wanted
    const held = rc.nowSec()
    expect(held).toBe(T + SLICE_S)
    expect(rc.view.buffering).toBe(true)
    expect(st.aircraft.has('a1')).toBe(true)
    api.hold = false
    api.release()
    await advance(1000)
    expect(rc.view.buffering).toBe(false)
    expect(rc.nowSec()).toBeGreaterThan(held)
    expect(rc.nowSec()).toBeLessThan(held + 120) // resumed from where it waited, no jump
  })
})

describe('expiry', () => {
  it('removes entities whose last fix is older than their TTL on the replay clock', async () => {
    const T = NOW - 6 * H
    api.fixes.aircraft = [plane('a1', T - 800, 1)] // aircraft TTL 900 s
    api.fixes.vessel = [ship('v1', T - 800, 2)] // vessel TTL 1800 s
    make().start(T)
    rc.play(60)
    await advance(0)
    expect(st.aircraft.has('a1')).toBe(true)
    await advance(2000) // T + 120
    expect(st.aircraft.has('a1')).toBe(false)
    expect(st.vessel.has('v1')).toBe(true)
    const removed = emitted.flat().filter((c) => c.kind === 'aircraft' && c.removed.length)
    expect(removed.length).toBe(1)
  })
})

describe('earthquakes and fires', () => {
  it('appear when the replay clock passes their time', async () => {
    const T = NOW - 6 * H
    api.fixes.earthquake = [quake('q1', T + 400)]
    api.fixes.fire = [fire('f1', T + 300)]
    make().start(T)
    rc.play(60)
    await advance(0)
    expect(st.earthquake.has('q1')).toBe(false)
    await advance(6000) // T + 360
    expect(st.earthquake.has('q1')).toBe(false)
    await advance(1000) // T + 420
    expect(st.earthquake.has('q1')).toBe(true)
    // Fire cells refresh at slice boundaries.
    expect(st.fire.has('f1')).toBe(false)
    await advance(8500) // past T + 900
    expect(st.fire.has('f1')).toBe(true)
  })
})

describe('prefetch', () => {
  it('requests the next slice before the clock reaches it, one request at a time', async () => {
    const T = NOW - 6 * H + 300 // not aligned: the first slice runs to the next 900 s mark
    const B = T - 300 + SLICE_S
    make().start(T)
    await advance(0)
    const first = positionUrls(api)
    for (const kind of ['aircraft', 'vessel', 'storm']) {
      expect(first).toContain(`/api/replay/positions?kind=${kind}&from=${T}&to=${B}`)
      expect(first).toContain(`/api/replay/positions?kind=${kind}&from=${B}&to=${B + SLICE_S}`)
    }
    expect(rc.nowSec()).toBe(T) // paused: all of that came before the clock moved
    // Slice refreshes ask only for what they use; the seek asked for everything.
    const states = api.urls.filter((u) => u.includes('/state'))
    expect(states[0]).toBe(`/api/replay/state?at=${T}&${ALL}`)
    expect(states.slice(1)).toEqual([
      `/api/replay/state?at=${B}&kinds=earthquake,fire`,
      `/api/replay/state?at=${B + SLICE_S}&kinds=earthquake,fire`,
    ])
    expect(api.maxInFlight).toBe(1)
    // And it doesn't run ahead: no third slice while two are buffered.
    expect(first.some((u) => u.includes(`from=${B + SLICE_S}`))).toBe(false)

    rc.play(60)
    await advance(11_000) // clock enters the second slice -> fetch the third
    expect(rc.nowSec()).toBeGreaterThan(B)
    expect(positionUrls(api).some((u) => u.includes(`from=${B + SLICE_S}&to=${B + 2 * SLICE_S}`))).toBe(true)
    expect(api.maxInFlight).toBe(1)
  })

  it('skips kinds that are switched off', async () => {
    make({ kinds: ['vessel', 'earthquake'] }).start(NOW - 6 * H)
    await advance(0)
    expect(positionUrls(api).every((u) => u.includes('kind=vessel'))).toBe(true)
  })

  it('retries a failed slice after a pause', async () => {
    const T = NOW - 6 * H
    api.fixes.aircraft = [plane('a1', T + 60, 1)]
    make().start(T)
    await advance(1000) // paused: the first slice loads fine; fail the next one
    api.failNext = 1
    rc.play(60)
    await advance(500)
    expect(rc.view.error).not.toBeNull()
    await advance(5000)
    expect(rc.view.error).toBeNull()
  })
})

describe('leaving replay', () => {
  it('hands back to live when the clock reaches now', async () => {
    api.fixes.aircraft = [plane('a1', NOW - 600, 1)]
    make().start(NOW - 10 * 60)
    rc.play(60)
    await advance(0)
    expect(st.aircraft.has('a1')).toBe(true)
    await advance(20_000)
    expect(ended).toBe(1)
    expect(rc.view.active).toBe(false)
    expect(st.aircraft.count).toBe(0) // no replay rows left for live to mix with
  })

  it('stop() clears every replay row and ignores answers still in flight', async () => {
    const T = NOW - 6 * H
    api.fixes.aircraft = [plane('a1', T - 60, 1)]
    make().start(T)
    await advance(0)
    expect(st.aircraft.count).toBe(1)
    api.hold = true
    rc.play(60)
    await advance(20_000)
    rc.stop()
    expect(KINDS.every((k) => st[k].count === 0)).toBe(true)
    // A late answer must not refill the stores.
    api.hold = false
    api.release()
    await advance(5000)
    expect(KINDS.every((k) => st[k].count === 0)).toBe(true)
    expect(ended).toBe(0) // stop() is the caller's own choice: no onEnd
  })

  it('a new seek drops the rows of the old position', async () => {
    const T = NOW - 6 * H
    api.fixes.aircraft = [plane('a1', T - 60, 1), plane('b1', T + 2 * H - 60, 2)]
    make().start(T)
    await advance(0)
    expect(st.aircraft.liveIds()).toEqual(['a1'])
    rc.seek(T + 2 * H)
    await advance(0)
    expect(st.aircraft.liveIds()).toEqual(['b1'])
  })

  it('only hands back while playing: a paused replay near now stays put', async () => {
    make().start(NOW - 5 * 60)
    await advance(0)
    await advance(10 * 60_000) // ten wall minutes: "now" is well past the paused clock
    expect(ended).toBe(0)
    expect(rc.view.active).toBe(true)
  })

  it('stop() outside replay leaves the stores (live rows) alone', () => {
    st.aircraft.upsert(FIELDS.aircraft, row('aircraft', plane('live', NOW, 1)))
    make().stop()
    expect(st.aircraft.has('live')).toBe(true)
    expect(emitted).toEqual([])
  })

  it('a paused seek at the clamp edge stays in replay', async () => {
    make().start(NOW) // clamped to now - HANDOFF_S
    await advance(0)
    await advance(2000)
    expect(ended).toBe(0)
    expect(rc.view.active).toBe(true)
  })
})

describe('stale generations', () => {
  it('rapid seeks send exactly one /state after the one in flight', async () => {
    const T = NOW - 6 * H
    api.hold = true
    make().start(T)
    await advance(0)
    for (let i = 1; i <= 8; i++) void rc.seek(T + i * 600)
    await advance(0)
    api.hold = false
    api.release()
    await advance(0)
    const states = api.urls.filter((u) => u.startsWith('/api/replay/state?at=') && u.endsWith(ALL))
    expect(states).toEqual([`/api/replay/state?at=${T}&${ALL}`, `/api/replay/state?at=${T + 8 * 600}&${ALL}`])
    expect(rc.nowSec()).toBe(T + 8 * 600)
  })

  it("a seek during a pump doesn't send the old slice's remaining requests", async () => {
    const T = NOW - 6 * H
    make().start(T)
    await advance(0)
    // Let the seek's state land, then hold the first slice request.
    api.urls = []
    api.hold = true
    rc.seek(T + 2 * H)
    await advance(0)
    api.release() // the new /state
    await advance(0)
    expect(api.urls.at(-1)).toContain(`kind=aircraft&from=${T + 2 * H}`)
    const sent = api.urls.length
    void rc.seek(T + 4 * H) // the pump of T + 2 h is mid-slice
    api.hold = false
    api.release()
    await advance(1000)
    const after = api.urls.slice(sent)
    expect(after.some((u) => u.includes(`from=${T + 2 * H}`) || u.includes(`at=${T + 2 * H + SLICE_S}`))).toBe(false)
    expect(after[0]).toBe(`/api/replay/state?at=${T + 4 * H}&${ALL}`)
  })

  it('aborts the request in flight when its generation ends', async () => {
    const signals: AbortSignal[] = []
    api.hold = true
    make({ fetchJson: (url, signal) => (signal && signals.push(signal), api.fetch(url)) }).start(NOW - 6 * H)
    await advance(0)
    rc.stop()
    expect(signals[0].aborted).toBe(true)
  })
})
