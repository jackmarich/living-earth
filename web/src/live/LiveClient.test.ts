import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { LiveClient, type LiveChange, type SocketLike, type VisibilitySource } from './LiveClient'
import { FIELDS } from './protocol'

class FakeSocket implements SocketLike {
  static all: FakeSocket[] = []
  readyState = 0
  sent: unknown[] = []
  closedWith: number | undefined
  onopen: SocketLike['onopen'] = null
  onmessage: SocketLike['onmessage'] = null
  onclose: SocketLike['onclose'] = null
  onerror: SocketLike['onerror'] = null
  url: string
  constructor(url: string) {
    this.url = url
    FakeSocket.all.push(this)
  }
  send(data: string) {
    this.sent.push(JSON.parse(data))
  }
  close(code?: number) {
    this.closedWith = code
    this.readyState = 3
  }
  // test helpers
  open() {
    this.readyState = 1
    this.onopen?.()
  }
  recv(msg: unknown) {
    this.onmessage?.({ data: JSON.stringify(msg) })
  }
  serverClose() {
    this.readyState = 3
    this.onclose?.()
  }
}

class FakeVisibility implements VisibilitySource {
  isHidden = false
  cbs = new Set<() => void>()
  hidden() {
    return this.isHidden
  }
  onChange(cb: () => void) {
    this.cbs.add(cb)
    return () => this.cbs.delete(cb)
  }
  set(hidden: boolean) {
    this.isHidden = hidden
    this.cbs.forEach((cb) => cb())
  }
}

const AC = FIELDS.aircraft
const ac = (id: string, lon: number, lat: number, extra: Partial<Record<string, unknown>> = {}) =>
  AC.map((f) => {
    const v: Record<string, unknown> = {
      id, lon, lat, alt_m: 10000, speed_ms: 200, heading_deg: 90, t: 1000,
      callsign: 'ABC1', on_ground: false, ...extra,
    }
    return v[f] ?? null
  }) as (string | number | boolean | null)[]

const snapshot = (rows: unknown[], server_time = 1000) => ({
  t: 'snapshot', server_time, layers: { aircraft: { fields: [...AC], rows } },
})
const delta = (upsert: unknown[], remove: string[] = [], server_time = 1002) => ({
  t: 'delta', server_time, layers: { aircraft: { upsert, remove } },
})

let vis: FakeVisibility
function make(kinds: ('aircraft' | 'earthquake')[] = ['aircraft']) {
  const client = new LiveClient({
    kinds,
    url: 'ws://test/ws',
    createSocket: (u) => new FakeSocket(u),
    visibility: vis,
    random: () => 0.5, // no jitter: delays are exact
  })
  client.start()
  const ws = () => FakeSocket.all[FakeSocket.all.length - 1]
  return { client, ws }
}

beforeEach(() => {
  vi.useFakeTimers()
  vi.setSystemTime(new Date(1_000_000))
  FakeSocket.all = []
  vis = new FakeVisibility()
})
afterEach(() => vi.useRealTimers())

describe('LiveClient', () => {
  it('sends layers on open, applies snapshot then delta upsert and remove', () => {
    const { client, ws } = make()
    ws().open()
    expect(ws().sent).toEqual([{ t: 'layers', kinds: ['aircraft'] }])

    const calls: LiveChange[][] = []
    client.subscribe((c) => calls.push(c))
    ws().recv(snapshot([ac('a', 10, 20), ac('b', 30, 40)]))
    const s = client.layers.aircraft
    expect(s.count).toBe(2)
    expect(client.view.state).toBe('live')
    const slotA = s.slotOf('a')!
    const slotB = s.slotOf('b')!
    expect(s.num.lon[slotA]).toBe(10)
    expect(s.str.callsign[slotA]).toBe('ABC1')

    // upsert a (moved), add c, remove b — one notification
    calls.length = 0
    ws().recv(delta([ac('a', 11, 21), ac('c', 50, 60)], ['b']))
    expect(calls).toHaveLength(1)
    expect(s.slotOf('a')).toBe(slotA) // stable slot
    expect(s.num.lon[slotA]).toBe(11)
    expect(s.has('b')).toBe(false)
    expect(s.has('c')).toBe(true)
    expect(s.count).toBe(2)

    const ch = calls[0][0]
    const i = ch.upserted.indexOf(slotA)
    expect(ch.prev[i]).toMatchObject({ id: 'a', lon: 10, lat: 20, speed_ms: 200, t: 1000 })
    expect(ch.prev[ch.upserted.indexOf(s.slotOf('c')!)]).toBeNull()
    // b's slot was recycled by c in the same message: reported as an upsert, not a removal
    expect(s.slotOf('c')).toBe(slotB)
    expect(ch.removed).toEqual([])

    calls.length = 0
    ws().recv(delta([], ['c']))
    expect(calls[0][0].removed).toEqual([slotB])
    expect(s.alive[slotB]).toBe(0)
    expect(Number.isNaN(s.num.lon[slotB])).toBe(true)
  })

  it('maps nulls and booleans and recycles freed slots', () => {
    const { client, ws } = make()
    ws().open()
    ws().recv(snapshot([ac('g', 1, 2, { speed_ms: null, heading_deg: null, on_ground: true, callsign: null })]))
    const s = client.layers.aircraft
    expect(s.read(s.slotOf('g')!)).toMatchObject({
      speed_ms: null, heading_deg: null, on_ground: true, callsign: null,
    })
    const slot = s.slotOf('g')!
    ws().recv(delta([], ['g']))
    ws().recv(delta([ac('h', 3, 4)]))
    expect(s.slotOf('h')).toBe(slot)
    expect(s.length).toBe(1)
  })

  it('grows past the initial capacity without losing data', () => {
    const { client, ws } = make()
    ws().open()
    const rows = Array.from({ length: 3000 }, (_, i) => ac(`p${i}`, i / 100, 0))
    ws().recv(snapshot(rows))
    const s = client.layers.aircraft
    expect(s.count).toBe(3000)
    expect(s.num.lon[s.slotOf('p2999')!]).toBeCloseTo(29.99)
    expect(s.num.lon[s.slotOf('p5')!]).toBeCloseTo(0.05)
  })

  it('replaces state on snapshot (does not merge) and keeps slots of known ids', () => {
    const { client, ws } = make()
    ws().open()
    ws().recv(snapshot([ac('a', 1, 1), ac('b', 2, 2)]))
    const s = client.layers.aircraft
    const slotA = s.slotOf('a')!
    ws().recv(snapshot([ac('a', 5, 5), ac('c', 3, 3)]))
    expect(s.has('b')).toBe(false)
    expect(s.count).toBe(2)
    expect(s.slotOf('a')).toBe(slotA)
    expect(s.num.lon[slotA]).toBe(5)
  })

  it('tracks server clock offset so serverNow ignores a skewed local clock', () => {
    const { client, ws } = make()
    ws().open()
    // local clock reads 1000 s; the server says it is 1500 s
    ws().recv(snapshot([], 1500))
    expect(client.serverOffsetMs).toBeCloseTo(500_000)
    expect(client.serverNow()).toBeCloseTo(1500)
    vi.advanceTimersByTime(2000)
    ws().recv({ t: 'ping', server_time: 1502 })
    expect(client.serverNow()).toBeCloseTo(1502, 0)
  })

  it('resyncs_after_hidden_over_30s: sends resync and replaces state', () => {
    const { client, ws } = make()
    ws().open()
    ws().recv(snapshot([ac('stale', 1, 1)]))
    vis.set(true)
    // keep the connection alive while hidden so the silence rule is not what fires
    for (let i = 0; i < 4; i++) {
      vi.advanceTimersByTime(8000)
      ws().recv({ t: 'ping', server_time: 1000 })
    }
    vis.set(false)
    expect(ws().sent.at(-1)).toEqual({ t: 'resync' })
    ws().recv(snapshot([ac('fresh', 2, 2)]))
    const s = client.layers.aircraft
    expect(s.has('stale')).toBe(false)
    expect(s.has('fresh')).toBe(true)
    expect(FakeSocket.all).toHaveLength(1) // resync, not reconnect
  })

  it('does not resync after a short hide', () => {
    const { ws } = make()
    ws().open()
    ws().recv(snapshot([]))
    vis.set(true)
    vi.advanceTimersByTime(10_000)
    ws().recv({ t: 'ping', server_time: 1000 })
    vis.set(false)
    expect(ws().sent.filter((m) => (m as { t: string }).t === 'resync')).toHaveLength(0)
  })

  it('reconnects_on_45s_silence with a fresh layers message', () => {
    const { client, ws } = make()
    ws().open()
    ws().recv(snapshot([ac('a', 1, 1)]))
    vi.advanceTimersByTime(44_000)
    expect(FakeSocket.all).toHaveLength(1)
    vi.advanceTimersByTime(6000) // watchdog ticks every 5 s
    expect(client.view.state).toBe('reconnecting')
    expect(FakeSocket.all[0].closedWith).toBe(1000)
    vi.advanceTimersByTime(1000)
    expect(FakeSocket.all).toHaveLength(2)
    ws().open()
    expect(ws().sent).toEqual([{ t: 'layers', kinds: ['aircraft'] }])
    ws().recv(snapshot([ac('z', 9, 9)]))
    expect(client.view.state).toBe('live')
    expect(client.layers.aircraft.has('a')).toBe(false)
  })

  it('pings count as liveness', () => {
    const { ws } = make()
    ws().open()
    ws().recv(snapshot([]))
    for (let i = 0; i < 6; i++) {
      vi.advanceTimersByTime(15_000)
      ws().recv({ t: 'ping', server_time: 1000 })
    }
    expect(FakeSocket.all).toHaveLength(1)
  })

  it('reconnects when a hidden tab wakes to a dead socket', () => {
    const { ws } = make()
    ws().open()
    ws().recv(snapshot([]))
    vis.set(true)
    vi.setSystemTime(new Date(1_000_000 + 10 * 60_000)) // background timers never ran
    vis.set(false)
    expect(FakeSocket.all[0].closedWith).toBe(1000)
    vi.advanceTimersByTime(1000)
    expect(FakeSocket.all).toHaveLength(2)
  })

  it('reconnect_backoff_caps_at_30s', () => {
    const { client } = make()
    const delays: number[] = []
    let last = FakeSocket.all.length
    for (let i = 0; i < 8; i++) {
      FakeSocket.all[FakeSocket.all.length - 1].serverClose() // never opens
      expect(client.view.state).toBe('reconnecting')
      const t0 = Date.now()
      while (FakeSocket.all.length === last) vi.advanceTimersByTime(500)
      delays.push(Date.now() - t0)
      last = FakeSocket.all.length
    }
    expect(delays).toEqual([1000, 2000, 4000, 8000, 16_000, 30_000, 30_000, 30_000])
  })

  it('backoff resets only after 10 s of stable connection; a 1013 close reconnects with a fresh snapshot', () => {
    const { client, ws } = make()
    ws().serverClose() // never opened: attempt 1
    vi.advanceTimersByTime(1000)
    expect(FakeSocket.all).toHaveLength(2)
    ws().open()
    ws().recv(snapshot([ac('a', 1, 1)]))
    vi.advanceTimersByTime(2000)
    ws().recv(delta([]))
    ws().serverClose() // e.g. 1013 after 2 s: not stable, keep backing off
    vi.advanceTimersByTime(1999)
    expect(FakeSocket.all).toHaveLength(2)
    vi.advanceTimersByTime(1)
    expect(FakeSocket.all).toHaveLength(3)
    ws().open()
    ws().recv(snapshot([ac('b', 2, 2)]))
    vi.advanceTimersByTime(10_000)
    ws().recv({ t: 'ping', server_time: 1012 }) // still talking after 10 s: stable
    ws().serverClose()
    vi.advanceTimersByTime(1000) // back to 1 s, not 4 s
    expect(FakeSocket.all).toHaveLength(4)
    expect(client.layers.aircraft.has('a')).toBe(false)
  })

  it('reconnect delays get +-30% jitter', () => {
    for (const [r, expected] of [[0, 700], [0.999_999, 1300]] as const) {
      FakeSocket.all = []
      const client = new LiveClient({
        kinds: ['aircraft'],
        url: 'ws://test/ws',
        createSocket: (u) => new FakeSocket(u),
        visibility: vis,
        random: () => r,
      })
      client.start()
      FakeSocket.all[0].serverClose()
      vi.advanceTimersByTime(expected - 1)
      expect(FakeSocket.all).toHaveLength(1)
      vi.advanceTimersByTime(1)
      expect(FakeSocket.all).toHaveLength(2)
      client.stop()
    }
  })

  it('setKinds sends layers when connected and a snapshot without a kind clears it', () => {
    const { client, ws } = make(['aircraft', 'earthquake'])
    ws().open()
    expect(ws().sent[0]).toEqual({ t: 'layers', kinds: ['aircraft', 'earthquake'] })
    ws().recv({
      t: 'snapshot', server_time: 1000,
      layers: {
        aircraft: { fields: [...AC], rows: [ac('a', 1, 1)] },
        earthquake: { fields: [...FIELDS.earthquake], rows: [['q1', 5, 6, 4.5, 10, 999, 'Somewhere']] },
      },
    })
    expect(client.layers.earthquake.read(0)).toMatchObject({ id: 'q1', mag: 4.5, place: 'Somewhere' })
    client.setKinds(['aircraft'])
    expect(ws().sent.at(-1)).toEqual({ t: 'layers', kinds: ['aircraft'] })
    ws().recv(snapshot([ac('a', 1, 1)]))
    expect(client.layers.earthquake.count).toBe(0)
  })

  it('ignores garbage messages and stop() halts reconnects', () => {
    const { client, ws } = make()
    ws().open()
    ws().onmessage?.({ data: 'not json' })
    ws().recv({ t: 'mystery' })
    ws().recv(snapshot([[123, 1, 2]]))
    expect(client.layers.aircraft.count).toBe(0)
    client.stop()
    vi.advanceTimersByTime(120_000)
    expect(FakeSocket.all).toHaveLength(1)
  })
})

describe('LiveClient hardening', () => {
  it('clock offset: rejects samples more than 2 s below the estimate once seeded', () => {
    const { client, ws } = make()
    ws().open()
    ws().recv(snapshot([], 1500)) // seed: +500 s
    expect(client.serverOffsetMs).toBeCloseTo(500_000)
    // a message delayed by 10 s in transit looks like the server is 10 s behind
    ws().recv({ t: 'ping', server_time: 1490 })
    expect(client.serverOffsetMs).toBeCloseTo(500_000)
    // a sample above the estimate (less delay than before) is accepted
    ws().recv({ t: 'ping', server_time: 1501 })
    expect(client.serverOffsetMs).toBeGreaterThan(500_000)
    // a small dip within 2 s is still averaged in
    const before = client.serverOffsetMs
    ws().recv({ t: 'ping', server_time: 1499.5 })
    expect(client.serverOffsetMs).toBeLessThan(before)
  })

  it('clock offset: does not update while the document is hidden', () => {
    const { client, ws } = make()
    ws().open()
    ws().recv(snapshot([], 1500))
    vis.set(true)
    ws().recv({ t: 'ping', server_time: 1600 })
    expect(client.serverOffsetMs).toBeCloseTo(500_000)
    vis.set(false)
    ws().recv({ t: 'ping', server_time: 1600 })
    expect(client.serverOffsetMs).toBeGreaterThan(500_000)
  })

  it('awaitingSnapshot: drops deltas after connect until the first snapshot', () => {
    const { client, ws } = make()
    ws().open()
    expect(client.awaitingSnapshot).toBe(true)
    ws().recv(delta([ac('early', 1, 1)]))
    expect(client.layers.aircraft.has('early')).toBe(false)
    ws().recv(snapshot([ac('a', 1, 1)]))
    expect(client.awaitingSnapshot).toBe(false)
    ws().recv(delta([ac('b', 2, 2)]))
    expect(client.layers.aircraft.has('b')).toBe(true)
  })

  it('awaitingSnapshot: drops deltas after resync and after setKinds', () => {
    const { client, ws } = make(['aircraft', 'earthquake'])
    ws().open()
    ws().recv(snapshot([ac('a', 1, 1)]))
    // resync after a long hide
    vis.set(true)
    for (let i = 0; i < 4; i++) {
      vi.advanceTimersByTime(8000)
      ws().recv({ t: 'ping', server_time: 1000 })
    }
    vis.set(false)
    expect(ws().sent.at(-1)).toEqual({ t: 'resync' })
    expect(client.awaitingSnapshot).toBe(true)
    ws().recv(delta([ac('stale', 3, 3)]))
    expect(client.layers.aircraft.has('stale')).toBe(false)
    ws().recv(snapshot([ac('a', 1, 1)]))
    // setKinds
    client.setKinds(['aircraft'])
    expect(client.awaitingSnapshot).toBe(true)
    ws().recv(delta([ac('stale2', 3, 3)]))
    expect(client.layers.aircraft.has('stale2')).toBe(false)
    ws().recv(snapshot([ac('a', 1, 1)]))
    ws().recv(delta([ac('ok', 3, 3)]))
    expect(client.layers.aircraft.has('ok')).toBe(true)
  })

  it('awaitingSnapshot: set again on reconnect', () => {
    const { client, ws } = make()
    ws().open()
    ws().recv(snapshot([]))
    ws().serverClose()
    vi.advanceTimersByTime(1000)
    ws().open()
    expect(client.awaitingSnapshot).toBe(true)
    ws().recv(delta([ac('x', 1, 1)]))
    expect(client.layers.aircraft.has('x')).toBe(false)
  })

  it('pause() closes the socket, stops reconnecting and empties the stores', () => {
    const { client, ws } = make()
    ws().open()
    ws().recv(snapshot([ac('a', 1, 1), ac('b', 2, 2)]))
    const calls: LiveChange[][] = []
    client.subscribe((c) => calls.push(c))
    const sock = ws()
    client.pause()
    expect(sock.closedWith).toBe(1000)
    expect(client.layers.aircraft.count).toBe(0)
    const cleared = calls.flat().find((c) => c.kind === 'aircraft')!
    expect(cleared.snapshot).toBe(true) // no glide out of nowhere
    expect(cleared.removed).toHaveLength(2)
    // No reconnect, and a late message on the old socket changes nothing.
    vi.advanceTimersByTime(120_000)
    expect(FakeSocket.all).toHaveLength(1)
    sock.recv(delta([ac('late', 3, 3)]))
    expect(client.layers.aircraft.has('late')).toBe(false)
  })

  it('resume() drops rows written by others and resyncs from a fresh snapshot', () => {
    const { client, ws } = make()
    ws().open()
    client.pause()
    client.layers.aircraft.upsert(AC, ac('replayed', 5, 5))
    client.resume()
    expect(client.layers.aircraft.has('replayed')).toBe(false)
    expect(FakeSocket.all).toHaveLength(2)
    ws().open()
    expect(client.awaitingSnapshot).toBe(true)
    ws().recv(delta([ac('d', 1, 1)]))
    expect(client.layers.aircraft.has('d')).toBe(false) // deltas wait for the snapshot
    ws().recv(snapshot([ac('fresh', 1, 1)]))
    expect(client.layers.aircraft.liveIds()).toEqual(['fresh'])
  })

  it('notify() forwards outside changes to listeners and bumps the view', () => {
    const { client } = make()
    const calls: LiveChange[][] = []
    client.subscribe((c) => calls.push(c))
    const seq = client.view.seq
    const change: LiveChange = { kind: 'aircraft', snapshot: false, upserted: [0], prev: [null], removed: [] }
    client.notify([change])
    expect(calls).toEqual([[change]])
    expect(client.view.seq).toBe(seq + 1)
    client.notify([])
    expect(calls).toHaveLength(1)
  })
})
