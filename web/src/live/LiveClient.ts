import { KindStore } from './KindStore'
import {
  FIELDS,
  KINDS,
  type ClientMessage,
  type Kind,
  type LiveRow,
  type ServerMessage,
} from './protocol'

export type ConnectionState = 'live' | 'reconnecting'

/** What changed in one kind during one server message. Slots are `KindStore` slots. */
export interface LiveChange {
  kind: Kind
  /** True when this came from a snapshot (state was replaced, not patched). */
  snapshot: boolean
  /** Upserted slots, parallel to `prev`. */
  upserted: number[]
  /**
   * The row each upsert replaced, as it was just before (null for new planes).
   * Task 11: `motionPosition({...kinematics(prev), glideFrom, glideStartSec}, serverNow())`.
   */
  prev: (LiveRow | null)[]
  /** Slots freed (now dead). */
  removed: number[]
}

export interface LiveView {
  state: ConnectionState
  /** Local `Date.now()` of the last data change (0 = none yet). */
  lastUpdate: number
  /** Bumped on every notification; identity changes with it. */
  seq: number
}

export interface SocketLike {
  readyState: number
  onopen: ((ev?: unknown) => void) | null
  onmessage: ((ev: { data: unknown }) => void) | null
  onclose: ((ev?: unknown) => void) | null
  onerror: ((ev?: unknown) => void) | null
  send(data: string): void
  close(code?: number): void
}

export interface VisibilitySource {
  hidden(): boolean
  /** Calls back on every visibility change; returns an unsubscribe function. */
  onChange(cb: () => void): () => void
}

export interface LiveClientOptions {
  kinds: Kind[]
  url?: string
  createSocket?: (url: string) => SocketLike
  visibility?: VisibilitySource | null
  /** Local clock in ms. Default `Date.now`. */
  now?: () => number
  /** Uniform [0, 1) source for reconnect jitter. Default `Math.random`. */
  random?: () => number
}

export const BACKOFF_BASE_MS = 1000
export const BACKOFF_MAX_MS = 30_000
/** Reconnect delays are spread +-30% so a server restart doesn't get every tab back at once. */
export const BACKOFF_JITTER = 0.3
/** The backoff resets only once a connection has carried messages for this long. */
export const STABLE_CONNECTION_MS = 10_000
/** Hidden at least this long -> ask the server for a fresh snapshot on return. */
export const RESYNC_AFTER_HIDDEN_MS = 30_000
/** No message (data or ping) for this long -> the connection is dead; reconnect. */
export const SILENCE_RECONNECT_MS = 45_000
const WATCHDOG_MS = 5000
const OFFSET_ALPHA = 0.2
/**
 * Transit delay only ever makes `server_time - local` smaller, so once seeded
 * a sample this far below the estimate is a delayed message, not a clock change.
 */
export const OFFSET_REJECT_BELOW_MS = 2000
/**
 * ...unless it keeps happening: after this many rejections in a row the local
 * clock really jumped (e.g. an NTP step), so reseed from the best of them.
 */
const OFFSET_RESEED_AFTER = 10
const OPEN = 1

function defaultUrl(): string {
  const { protocol, host } = globalThis.location
  return `${protocol === 'https:' ? 'wss' : 'ws'}://${host}/ws`
}

function documentVisibility(): VisibilitySource | null {
  if (typeof document === 'undefined') return null
  return {
    hidden: () => document.visibilityState === 'hidden',
    onChange: (cb) => {
      document.addEventListener('visibilitychange', cb)
      return () => document.removeEventListener('visibilitychange', cb)
    },
  }
}

export class LiveClient {
  /** Mutable columnar stores, one per kind. Read these from deck.gl layers. */
  readonly layers: Record<Kind, KindStore> = {
    aircraft: new KindStore('aircraft'),
    earthquake: new KindStore('earthquake'),
    vessel: new KindStore('vessel'),
    fire: new KindStore('fire'),
    storm: new KindStore('storm'),
  }

  /** Replaced (new identity) on every notification; safe for useSyncExternalStore. */
  view: LiveView = { state: 'reconnecting', lastUpdate: 0, seq: 0 }

  /** server_time - local clock, in ms (smoothed). Add to local time to get server time. */
  serverOffsetMs = 0

  /**
   * True from (re)connect, `resync` or `setKinds` until the next snapshot.
   * Deltas received meanwhile are dropped: they patch a state we are about
   * to replace, or belong to the old set of kinds.
   */
  awaitingSnapshot = true

  private kinds: Kind[]
  private url?: string
  private createSocket: (url: string) => SocketLike
  private visibility: VisibilitySource | null
  private now: () => number
  private random: () => number

  private ws: SocketLike | null = null
  private running = false
  private attempt = 0
  private reconnectTimer: ReturnType<typeof setTimeout> | null = null
  private watchdog: ReturnType<typeof setInterval> | null = null
  private unwatchVisibility: (() => void) | null = null
  private lastMessageAt = 0
  /** Local time the current socket opened (null until it does). */
  private openedAt: number | null = null
  private hiddenAt: number | null = null
  private haveOffset = false
  private rejectedOffsets: number[] = []
  private listeners = new Set<(changes: LiveChange[]) => void>()

  constructor(opts: LiveClientOptions) {
    this.kinds = normalizeKinds(opts.kinds)
    this.url = opts.url
    this.createSocket = opts.createSocket ?? ((u) => new WebSocket(u) as unknown as SocketLike)
    this.visibility = opts.visibility === undefined ? documentVisibility() : opts.visibility
    this.now = opts.now ?? Date.now
    this.random = opts.random ?? Math.random
  }

  /**
   * Called once per server message that changed anything (once per delta), with
   * the per-kind changes; and with `[]` when only the connection state changed.
   */
  subscribe(cb: (changes: LiveChange[]) => void): () => void {
    this.listeners.add(cb)
    return () => this.listeners.delete(cb)
  }

  /** Current server time in seconds (epoch), corrected for local clock skew. Use as `nowSec`. */
  serverNow(): number {
    return (this.now() + this.serverOffsetMs) / 1000
  }

  setKinds(kinds: Kind[]): void {
    const next = normalizeKinds(kinds)
    if (next.join() === this.kinds.join()) return
    this.kinds = next
    // The server answers with a fresh snapshot of just these kinds.
    this.awaitingSnapshot = true
    this.sendLayers()
  }

  start(): void {
    if (this.running) return
    this.running = true
    this.attempt = 0
    this.watchdog = setInterval(() => this.checkSilence(), WATCHDOG_MS)
    this.unwatchVisibility =
      this.visibility?.onChange(() => this.onVisibility()) ?? null
    this.hiddenAt = this.visibility?.hidden() ? this.now() : null
    this.connect()
  }

  /**
   * Replay: close the socket and stop reconnecting, and empty every store so
   * no live row is left to mix with replayed ones. `resume()` undoes it.
   */
  pause(): void {
    this.stop()
    this.clear()
  }

  /** Back to live: drop whatever is in the stores (replayed rows) and reconnect for a fresh snapshot. */
  resume(): void {
    this.clear()
    this.start()
  }

  /** Empty every store, notifying listeners like a snapshot that removed everything. */
  clear(): void {
    const changes = clearStores(this.layers, KINDS)
    if (changes.length) this.notify(changes)
  }

  /**
   * Tell listeners about store changes made by someone else (the replay
   * controller writes into these same stores).
   */
  notify(changes: LiveChange[]): void {
    if (changes.length === 0) return
    this.view = { ...this.view, seq: this.view.seq + 1 }
    this.emit(changes)
  }

  stop(): void {
    this.running = false
    if (this.watchdog) clearInterval(this.watchdog)
    this.watchdog = null
    if (this.reconnectTimer) clearTimeout(this.reconnectTimer)
    this.reconnectTimer = null
    this.unwatchVisibility?.()
    this.unwatchVisibility = null
    this.dropSocket()
    this.setState('reconnecting')
  }

  // -- connection ---------------------------------------------------------

  private connect(): void {
    this.reconnectTimer = null
    if (!this.running) return
    const ws = this.createSocket(this.url ?? defaultUrl())
    this.ws = ws
    this.awaitingSnapshot = true
    this.openedAt = null
    this.lastMessageAt = this.now() // a connecting socket gets the full silence window
    ws.onopen = () => {
      if (ws !== this.ws) return
      this.lastMessageAt = this.now()
      this.openedAt = this.lastMessageAt
      // The server defaults to all kinds if this takes more than 1 s.
      this.sendLayers()
    }
    ws.onmessage = (ev) => {
      if (ws === this.ws) this.onMessage(ev.data)
    }
    ws.onclose = () => {
      if (ws !== this.ws) return
      this.ws = null
      this.scheduleReconnect() // includes server-initiated closes such as 1013
    }
    ws.onerror = () => {} // a close always follows
  }

  /** Detach and close the current socket without triggering our own reconnect logic. */
  private dropSocket(): void {
    const ws = this.ws
    this.ws = null
    if (!ws) return
    ws.onopen = ws.onmessage = ws.onclose = ws.onerror = null
    try {
      ws.close(1000)
    } catch {
      // already closed
    }
  }

  private scheduleReconnect(): void {
    if (!this.running || this.reconnectTimer) return
    this.setState('reconnecting')
    const base = Math.min(BACKOFF_MAX_MS, BACKOFF_BASE_MS * 2 ** this.attempt)
    const delay = Math.round(base * (1 + BACKOFF_JITTER * (2 * this.random() - 1)))
    this.attempt++
    this.reconnectTimer = setTimeout(() => this.connect(), delay)
  }

  private forceReconnect(): void {
    this.dropSocket()
    this.scheduleReconnect()
  }

  private send(msg: ClientMessage): void {
    if (this.ws?.readyState === OPEN) this.ws.send(JSON.stringify(msg))
  }

  private sendLayers(): void {
    this.send({ t: 'layers', kinds: this.kinds })
  }

  private checkSilence(): void {
    if (this.ws && this.now() - this.lastMessageAt >= SILENCE_RECONNECT_MS) this.forceReconnect()
  }

  private onVisibility(): void {
    if (!this.visibility) return
    if (this.visibility.hidden()) {
      this.hiddenAt ??= this.now()
      return
    }
    const hiddenFor = this.hiddenAt === null ? 0 : this.now() - this.hiddenAt
    this.hiddenAt = null
    if (!this.running || !this.ws) return // a reconnect is already pending: fresh snapshot is coming
    // Background timers are throttled, so the watchdog may not have noticed a dead socket.
    if (this.now() - this.lastMessageAt >= SILENCE_RECONNECT_MS) this.forceReconnect()
    else if (hiddenFor > RESYNC_AFTER_HIDDEN_MS) {
      this.awaitingSnapshot = true
      this.send({ t: 'resync' })
    }
  }

  // -- messages -----------------------------------------------------------

  private onMessage(data: unknown): void {
    let msg: ServerMessage
    try {
      msg = JSON.parse(String(data))
    } catch {
      return
    }
    if (!msg || typeof msg !== 'object') return

    const local = this.now()
    this.lastMessageAt = local
    // Not on the first message: a server that accepts, snapshots and then drops
    // us (e.g. 1013 when full) must still see us back off.
    if (this.openedAt !== null && local - this.openedAt >= STABLE_CONNECTION_MS) this.attempt = 0
    // Hidden tabs have throttled timers and late message delivery: skewed samples.
    if (typeof msg.server_time === 'number' && Number.isFinite(msg.server_time) && !this.visibility?.hidden()) {
      this.updateOffset(msg.server_time * 1000 - local)
    }

    let changes: LiveChange[] = []
    if (msg.t === 'snapshot') {
      this.awaitingSnapshot = false
      changes = this.applySnapshot(msg.layers ?? {})
    } else if (msg.t === 'delta') {
      if (!this.awaitingSnapshot) changes = this.applyDelta(msg.layers ?? {})
    } else if (msg.t !== 'ping') return

    const wasLive = this.view.state === 'live'
    if (changes.length > 0) {
      this.view = { state: 'live', lastUpdate: local, seq: this.view.seq + 1 }
      this.emit(changes)
    } else if (!wasLive) {
      this.setState('live')
    }
  }

  private updateOffset(sample: number): void {
    if (!this.haveOffset) {
      this.serverOffsetMs = sample
      this.haveOffset = true
      return
    }
    if (sample < this.serverOffsetMs - OFFSET_REJECT_BELOW_MS) {
      this.rejectedOffsets.push(sample)
      if (this.rejectedOffsets.length >= OFFSET_RESEED_AFTER) {
        this.serverOffsetMs = Math.max(...this.rejectedOffsets)
        this.rejectedOffsets = []
      }
      return
    }
    this.rejectedOffsets = []
    this.serverOffsetMs += OFFSET_ALPHA * (sample - this.serverOffsetMs)
  }

  /** Replace state per kind: ids not in the snapshot are removed, known ids keep their slot. */
  private applySnapshot(layers: NonNullable<Extract<ServerMessage, { t: 'snapshot' }>['layers']>): LiveChange[] {
    const out: LiveChange[] = []
    for (const kind of KINDS) {
      const store = this.layers[kind]
      const layer = layers[kind]
      const change: LiveChange = { kind, snapshot: true, upserted: [], prev: [], removed: [] }
      const keep = new Set<string>()
      if (layer && Array.isArray(layer.rows)) {
        const fields = Array.isArray(layer.fields) ? layer.fields : FIELDS[kind]
        const idCol = fields.indexOf('id')
        for (const row of layer.rows) {
          const r = store.upsert(fields, row)
          if (!r) continue
          keep.add(row[idCol] as string)
          change.upserted.push(r.slot)
          change.prev.push(r.prev)
        }
      }
      for (const id of store.liveIds()) {
        if (keep.has(id)) continue
        const slot = store.remove(id)
        if (slot !== undefined) change.removed.push(slot)
      }
      dropReused(change)
      if (change.upserted.length || change.removed.length) out.push(change)
    }
    return out
  }

  private applyDelta(layers: NonNullable<Extract<ServerMessage, { t: 'delta' }>['layers']>): LiveChange[] {
    const out: LiveChange[] = []
    for (const kind of KINDS) {
      const layer = layers[kind]
      if (!layer || !this.kinds.includes(kind)) continue
      const store = this.layers[kind]
      const change: LiveChange = { kind, snapshot: false, upserted: [], prev: [], removed: [] }
      for (const id of layer.remove ?? []) {
        const slot = store.remove(id)
        if (slot !== undefined) change.removed.push(slot)
      }
      for (const row of layer.upsert ?? []) {
        const r = store.upsert(FIELDS[kind], row)
        if (!r) continue
        change.upserted.push(r.slot)
        change.prev.push(r.prev)
      }
      dropReused(change)
      if (change.upserted.length || change.removed.length) out.push(change)
    }
    return out
  }

  // -- notification -------------------------------------------------------

  private setState(state: ConnectionState): void {
    if (this.view.state === state) return
    this.view = { ...this.view, state, seq: this.view.seq + 1 }
    this.emit([])
  }

  private emit(changes: LiveChange[]): void {
    for (const cb of [...this.listeners]) cb(changes)
  }
}

/** Remove every entity of `kinds`; returns one snapshot change per kind that had any. */
export function clearStores(stores: Record<Kind, KindStore>, kinds: readonly Kind[]): LiveChange[] {
  const out: LiveChange[] = []
  for (const kind of kinds) {
    const store = stores[kind]
    if (store.count === 0) continue
    const change: LiveChange = { kind, snapshot: true, upserted: [], prev: [], removed: [] }
    for (const id of store.liveIds()) {
      const slot = store.remove(id)
      if (slot !== undefined) change.removed.push(slot)
    }
    out.push(change)
  }
  return out
}

/** A slot freed and re-used within one message is an upsert (with prev = null), not a removal. */
function dropReused(change: LiveChange): void {
  if (change.removed.length === 0 || change.upserted.length === 0) return
  const upserted = new Set(change.upserted)
  change.removed = change.removed.filter((s) => !upserted.has(s))
}

function normalizeKinds(kinds: Kind[]): Kind[] {
  return [...new Set(kinds)].filter((k) => k in FIELDS).sort()
}
