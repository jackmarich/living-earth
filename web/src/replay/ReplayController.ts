import type { KindStore } from '../live/KindStore'
import { clearStores, type LiveChange } from '../live/LiveClient'
import { KINDS, type Kind, type WireRow } from '../live/protocol'

/**
 * Browser side of the 24-hour replay (`api/replay.py`).
 *
 * Feeds the same `KindStore`s as the live socket, on a replay clock:
 *   - `seek(at)` clears every store, loads `/api/replay/state?at=&kinds=` (the
 *     kinds that are on) and applies it as a snapshot (no glide).
 *   - While running, it fetches `/api/replay/positions` 15-minute slices of the
 *     moving kinds plus `/api/replay/state` at each slice end (for earthquakes
 *     and fire cells), one request at a time, keeping about one slice ahead of
 *     the clock. Slice starts are aligned to 900 s so the server's aircraft
 *     buckets line up.
 *   - Each tick applies the buffered rows whose `t` the clock has passed, in
 *     time order, as delta upserts (so planes and ships glide), and removes
 *     entities whose newest fix is older than their live TTL.
 *   - Fire cells are replaced at slice boundaries; earthquakes appear when the
 *     clock passes their time.
 *   - The clock never runs past the loaded data (it waits: `buffering`), and
 *     when it reaches "now" the controller clears the stores and calls `onEnd`
 *     so the caller can hand back to live.
 *   - A failed request (any non-OK status, e.g. 503 when the server's replay
 *     queue is full) is retried after RETRY_MS.
 */

export const REPLAY_WINDOW_S = 24 * 3600
/** Server slice length (and alignment) for `/positions`. */
export const SLICE_S = 900
/** The oldest seek sits this far inside the 24 h window, so clock skew can't cause a 400. */
export const WINDOW_EDGE_S = 60
/** Within this much of "now", replay is over: hand back to live. */
export const HANDOFF_S = 60
/** Slices stop this far behind "now": the newest seconds may still be in the writer's queue. */
export const INGEST_LAG_S = 10
/** A slice that does not end on a 900 s mark (the live edge) is at least this long. */
export const MIN_SLICE_S = 30
/** Fetch the next slice once less than this much replay time is loaded ahead of the clock. */
export const PREFETCH_AHEAD_S = SLICE_S
export const TICK_MS = 250
export const RETRY_MS = 3000
export const SPEEDS = [1, 10, 60] as const
export type Speed = (typeof SPEEDS)[number]

/** Live TTLs (`api/live_state.py`) on the replay clock. Fires are replaced at slice ends instead. */
const TTL_S: Partial<Record<Kind, number>> = {
  aircraft: 900,
  vessel: 1800,
  storm: 9 * 3600,
  earthquake: 24 * 3600,
}
const MOVERS = ['aircraft', 'vessel', 'storm'] as const satisfies readonly Kind[]

interface RowsLayer {
  fields: string[]
  rows: WireRow[]
}
interface StateBody {
  at: number
  layers: Partial<Record<Kind, RowsLayer>>
}

/** Rows waiting for the clock, per kind, in time order. */
class RowQueue {
  private chunks: { fields: string[]; tCol: number; rows: WireRow[]; i: number }[] = []

  push(layer: RowsLayer | undefined, from = -Infinity): void {
    if (!layer || !Array.isArray(layer.rows) || !Array.isArray(layer.fields)) return
    const tCol = layer.fields.indexOf('t')
    if (tCol < 0) return
    const rows = layer.rows
      .filter((r) => typeof r[tCol] === 'number' && (r[tCol] as number) >= from)
      .sort((a, b) => (a[tCol] as number) - (b[tCol] as number))
    if (rows.length) this.chunks.push({ fields: layer.fields, tCol, rows, i: 0 })
  }

  /** Calls `fn` for every row with `t <= until`, oldest first, and drops it. */
  drain(until: number, fn: (fields: string[], row: WireRow) => void): void {
    // Chunks of one kind arrive slice by slice, so they are already in order,
    // except earthquake chunks, which may overlap: merge by peeking each head.
    for (;;) {
      let best = -1
      let bestT = Infinity
      for (let c = 0; c < this.chunks.length; c++) {
        const ch = this.chunks[c]
        const t = ch.rows[ch.i][ch.tCol] as number
        if (t <= until && t < bestT) {
          best = c
          bestT = t
        }
      }
      if (best < 0) return
      const ch = this.chunks[best]
      fn(ch.fields, ch.rows[ch.i++])
      if (ch.i >= ch.rows.length) this.chunks.splice(best, 1)
    }
  }

  clear(): void {
    this.chunks = []
  }
}

export interface ReplayView {
  /** True from `start` until `stop` or the hand-back to live. */
  active: boolean
  playing: boolean
  speed: Speed
  /** Waiting for `/state` after a seek. */
  loading: boolean
  /** The clock is held at the end of the loaded data. */
  buffering: boolean
  /** The latest request failure (cleared by the next success). */
  error: string | null
  seq: number
}

export interface ReplayDeps {
  stores: Record<Kind, KindStore>
  /** GET as JSON; must throw on a non-2xx answer. Aborted when its generation ends. */
  fetchJson?: (url: string, signal?: AbortSignal) => Promise<unknown>
  /** Wall clock in ms. Default `Date.now`. */
  wallMs?: () => number
  /** Live server time in epoch seconds ("now"). */
  serverNow: () => number
  /** Every store change, like `LiveClient`'s listeners get them. */
  emit: (changes: LiveChange[]) => void
  /** The clock reached now: the stores are already empty, go live. */
  onEnd: () => void
  kinds?: Kind[]
}

async function defaultFetch(url: string, signal?: AbortSignal): Promise<unknown> {
  const r = await fetch(url, { signal, headers: { accept: 'application/json' } })
  if (!r.ok) throw new Error(`HTTP ${r.status}`)
  return r.json()
}

export class ReplayController {
  view: ReplayView = {
    active: false, playing: false, speed: 60, loading: false, buffering: false, error: null, seq: 0,
  }

  private stores: Record<Kind, KindStore>
  private fetchJson: (url: string, signal?: AbortSignal) => Promise<unknown>
  private wallMs: () => number
  private serverNow: () => number
  private emitChanges: (changes: LiveChange[]) => void
  private onEnd: () => void
  private kinds: Set<Kind>

  /** Replay clock: `anchorSec` at wall `anchorWall`, advancing at `speed` while playing. */
  private anchorSec = 0
  private anchorWall = 0
  /** Everything before this replay time is buffered. */
  private loadedUntil = 0
  /** Bumped by every seek and stop; answers of an older generation are dropped. */
  private gen = 0
  /** Aborted (and replaced) with every new generation. */
  private abort = new AbortController()
  private pumping = false
  private retryAt = 0
  private failedSeek: number | null = null
  private timer: ReturnType<typeof setInterval> | null = null
  /** One request at a time: the server serves one replay query at a time anyway. */
  private chain: Promise<unknown> = Promise.resolve()
  private queues: Record<Kind, RowQueue> = Object.fromEntries(KINDS.map((k) => [k, new RowQueue()])) as Record<
    Kind,
    RowQueue
  >
  /** Fire cells as of each loaded slice end, applied when the clock gets there. */
  private fireSnaps: { at: number; layer: RowsLayer }[] = []
  private listeners = new Set<() => void>()

  constructor(deps: ReplayDeps) {
    this.stores = deps.stores
    this.fetchJson = deps.fetchJson ?? defaultFetch
    this.wallMs = deps.wallMs ?? Date.now
    this.serverNow = deps.serverNow
    this.emitChanges = deps.emit
    this.onEnd = deps.onEnd
    this.kinds = new Set(deps.kinds ?? KINDS)
  }

  /** For useSyncExternalStore: called whenever `view` changes. */
  subscribe(cb: () => void): () => void {
    this.listeners.add(cb)
    return () => this.listeners.delete(cb)
  }

  get active(): boolean {
    return this.view.active
  }

  /** The oldest time replay can show right now. */
  earliest(): number {
    return Math.ceil(this.serverNow() - REPLAY_WINDOW_S + WINDOW_EDGE_S)
  }

  /** Replay time in epoch seconds. Pass as `nowSec` / `nowMs` to layers and the glide. */
  nowSec(): number {
    const raw = this.view.playing
      ? this.anchorSec + ((this.wallMs() - this.anchorWall) / 1000) * this.view.speed
      : this.anchorSec
    return Math.min(raw, this.loadedUntil)
  }

  /** Enter replay at `atSec` (keeps the play state and speed). */
  start(atSec: number): void {
    if (!this.view.active) {
      this.timer = setInterval(() => this.tick(), TICK_MS)
      this.setView({ active: true })
    }
    void this.seek(atSec)
  }

  /** Leave replay: clear every replayed row. Does not call `onEnd`. No-op outside replay. */
  stop(): void {
    if (this.timer) clearInterval(this.timer)
    this.timer = null
    if (!this.view.active) return // the stores hold live rows: not ours to clear
    this.newGen()
    this.pumping = false
    this.failedSeek = null
    this.resetBuffers()
    this.clear()
    this.setView({ active: false, loading: false, buffering: false, error: null })
  }

  play(speed: Speed = this.view.speed): void {
    if (!SPEEDS.includes(speed)) throw new Error(`speed must be one of ${SPEEDS.join(', ')}`)
    this.reanchor()
    this.setView({ playing: true, speed })
  }

  pause(): void {
    this.reanchor()
    this.setView({ playing: false })
  }

  setSpeed(speed: Speed): void {
    if (this.view.playing) this.play(speed)
    else if (SPEEDS.includes(speed)) this.setView({ speed })
  }

  /** Kinds shown on the globe: others are neither fetched nor kept. */
  setKinds(kinds: Kind[]): void {
    const next = new Set(kinds)
    const added = [...next].some((k) => !this.kinds.has(k))
    const removed = [...this.kinds].filter((k) => !next.has(k))
    this.kinds = next
    if (!this.view.active) return
    if (added) {
      void this.seek(this.nowSec()) // simplest correct way to fill a new kind
      return
    }
    if (removed.length) {
      const changes = clearStores(this.stores, removed)
      for (const k of removed) this.queues[k].clear()
      if (changes.length) this.emitChanges(changes)
    }
  }

  /** Jump to `atSec`: clear the stores and load the world as it was then. */
  async seek(atSec: number): Promise<void> {
    if (!this.view.active) return // `start` enters replay
    const at = Math.round(Math.max(this.earliest(), Math.min(atSec, this.serverNow() - HANDOFF_S)))
    const gen = this.newGen()
    this.pumping = false
    this.failedSeek = null
    this.anchorSec = at
    this.anchorWall = this.wallMs()
    this.loadedUntil = at
    this.resetBuffers()
    this.clear()
    this.setView({ loading: true, buffering: false })
    // Only the layers that are on (none on: nothing to ask the server for).
    const kinds = KINDS.filter((k) => this.kinds.has(k))
    let body: StateBody
    try {
      body = kinds.length
        ? ((await this.request(`/api/replay/state?at=${at}&kinds=${kinds.join(',')}`, gen)) as StateBody)
        : { at, layers: {} }
    } catch (e) {
      if (gen !== this.gen) return
      this.failedSeek = at
      this.retryAt = this.wallMs() + RETRY_MS
      this.setView({ error: errorText(e) })
      return
    }
    if (gen !== this.gen) return
    const changes: LiveChange[] = []
    for (const kind of KINDS) {
      const layer = body?.layers?.[kind]
      if (!layer || !this.kinds.has(kind)) continue
      const ch = this.applyRows(kind, layer.fields, layer.rows, true)
      if (ch) changes.push(ch)
    }
    if (changes.length) this.emitChanges(changes)
    this.anchorWall = this.wallMs() // the clock starts once the world is there
    this.setView({ loading: false, error: null })
    void this.pump()
  }

  /** Runs every TICK_MS while active. Public for tests. */
  tick(): void {
    if (!this.view.active) return
    const wall = this.wallMs()
    if (this.failedSeek !== null) {
      if (wall >= this.retryAt) void this.seek(this.failedSeek)
      return
    }
    if (this.view.loading) return

    const now = this.nowSec()
    const live = this.serverNow()
    if (this.view.playing && now >= live - HANDOFF_S) {
      this.stop()
      this.onEnd()
      return
    }
    if (now < live - REPLAY_WINDOW_S + WINDOW_EDGE_S / 2) {
      void this.seek(this.earliest()) // the window moved on while we were paused
      return
    }
    // Held at the end of the loaded data: restart the clock from there later.
    const buffering = this.view.playing && this.anchorSec + ((wall - this.anchorWall) / 1000) * this.view.speed > now
    if (buffering) {
      this.anchorSec = now
      this.anchorWall = wall
    }
    if (buffering !== this.view.buffering) this.setView({ buffering })

    const changes = [...this.applyDue(now), ...this.expire(now)]
    if (changes.length) this.emitChanges(changes)
    void this.pump()
  }

  // -- loading ------------------------------------------------------------

  /** End the current generation: its queued requests are skipped, the one in flight aborted. */
  private newGen(): number {
    this.abort.abort()
    this.abort = new AbortController()
    return ++this.gen
  }

  /**
   * Queue one GET behind the others. If `gen` is over by the time its turn
   * comes, it is never sent (rejects instead): a burst of seeks costs the
   * one-at-a-time server one query, not one per seek.
   */
  private request(url: string, gen: number): Promise<unknown> {
    const signal = this.abort.signal
    const p = this.chain.then(() =>
      gen !== this.gen ? Promise.reject(new Error('stale replay request')) : this.fetchJson(url, signal),
    )
    this.chain = p.catch(() => {})
    return p
  }

  /** Fetch the next slice if the buffer ahead of the clock is short. One at a time. */
  private async pump(): Promise<void> {
    if (this.pumping || !this.view.active || this.view.loading) return
    if (this.wallMs() < this.retryAt) return
    if (this.loadedUntil - this.nowSec() >= PREFETCH_AHEAD_S) return
    const from = this.loadedUntil
    const aligned = Math.floor(from / SLICE_S) * SLICE_S + SLICE_S
    const edge = Math.floor(this.serverNow() - INGEST_LAG_S)
    const to = Math.min(aligned, edge)
    if (to - from < MIN_SLICE_S && to !== aligned) return

    const gen = this.gen
    this.pumping = true
    const movers: [Kind, RowsLayer][] = []
    let state: StateBody | null = null
    try {
      for (const kind of MOVERS) {
        if (!this.kinds.has(kind)) continue
        const url = `/api/replay/positions?kind=${kind}&from=${from}&to=${to}`
        const body = (await this.request(url, gen)) as RowsLayer
        if (gen !== this.gen) return
        movers.push([kind, body])
      }
      // Only what a slice refresh uses: quakes and fire cells, not every mover again.
      const refresh = (['earthquake', 'fire'] as const).filter((k) => this.kinds.has(k))
      if (refresh.length) {
        state = (await this.request(`/api/replay/state?at=${to}&kinds=${refresh.join(',')}`, gen)) as StateBody
        if (gen !== this.gen) return
      }
    } catch (e) {
      if (gen !== this.gen) return
      this.pumping = false
      this.retryAt = this.wallMs() + RETRY_MS
      this.setView({ error: errorText(e) })
      return
    }
    for (const [kind, body] of movers) this.queues[kind].push(body)
    if (state && this.kinds.has('earthquake')) {
      // Quakes this slice covers; earlier ones are already in the store.
      this.queues.earthquake.push(state.layers?.earthquake, from)
    }
    const fires = state?.layers?.fire
    if (fires && this.kinds.has('fire')) this.fireSnaps.push({ at: to, layer: fires })
    this.loadedUntil = to
    this.pumping = false
    if (this.view.error) this.setView({ error: null })
    void this.pump()
  }

  // -- applying -----------------------------------------------------------

  private applyDue(now: number): LiveChange[] {
    const out: LiveChange[] = []
    for (const kind of KINDS) {
      if (kind === 'fire') continue
      const store = this.stores[kind]
      const change: LiveChange = { kind, snapshot: false, upserted: [], prev: [], removed: [] }
      const seen = new Set<number>()
      this.queues[kind].drain(now, (fields, row) => {
        const r = store.upsert(fields, row)
        if (!r) return
        // A second fix of the same plane within one tick: one upsert, from the first prev.
        if (seen.has(r.slot)) return
        seen.add(r.slot)
        change.upserted.push(r.slot)
        change.prev.push(r.prev)
      })
      if (change.upserted.length) out.push(change)
    }
    let snap: { at: number; layer: RowsLayer } | undefined
    while (this.fireSnaps.length && this.fireSnaps[0].at <= now) snap = this.fireSnaps.shift()
    if (snap) {
      const ch = this.applyRows('fire', snap.layer.fields, snap.layer.rows, true)
      if (ch) out.push(ch)
    }
    return out
  }

  /** Replace one kind's rows (snapshot) and return the change, or null if nothing changed. */
  private applyRows(kind: Kind, fields: string[], rows: WireRow[], snapshot: boolean): LiveChange | null {
    const store = this.stores[kind]
    const change: LiveChange = { kind, snapshot, upserted: [], prev: [], removed: [] }
    const idCol = fields.indexOf('id')
    const keep = new Set<string>()
    for (const row of Array.isArray(rows) ? rows : []) {
      const r = store.upsert(fields, row)
      if (!r) continue
      keep.add(row[idCol] as string)
      change.upserted.push(r.slot)
      change.prev.push(r.prev)
    }
    for (const id of store.liveIds()) {
      if (keep.has(id)) continue
      const slot = store.remove(id)
      if (slot !== undefined) change.removed.push(slot)
    }
    const up = new Set(change.upserted)
    change.removed = change.removed.filter((s) => !up.has(s))
    return change.upserted.length || change.removed.length ? change : null
  }

  private expire(now: number): LiveChange[] {
    const out: LiveChange[] = []
    for (const kind of KINDS) {
      const ttl = TTL_S[kind]
      if (ttl === undefined) continue
      const store = this.stores[kind]
      const t = store.num.t
      const change: LiveChange = { kind, snapshot: false, upserted: [], prev: [], removed: [] }
      for (let slot = 0; slot < store.length; slot++) {
        if (!store.alive[slot] || !(t[slot] < now - ttl)) continue
        const id = store.ids[slot]
        if (id !== null && store.remove(id) !== undefined) change.removed.push(slot)
      }
      if (change.removed.length) out.push(change)
    }
    return out
  }

  private clear(): void {
    const changes = clearStores(this.stores, KINDS)
    if (changes.length) this.emitChanges(changes)
  }

  private resetBuffers(): void {
    for (const k of KINDS) this.queues[k].clear()
    this.fireSnaps = []
    this.retryAt = 0
  }

  private reanchor(): void {
    this.anchorSec = this.nowSec()
    this.anchorWall = this.wallMs()
  }

  private setView(patch: Partial<ReplayView>): void {
    this.view = { ...this.view, ...patch, seq: this.view.seq + 1 }
    for (const cb of [...this.listeners]) cb()
  }
}

function errorText(e: unknown): string {
  return e instanceof Error ? e.message : String(e)
}
