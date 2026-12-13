import { BOOL_FIELDS, FIELDS, STRING_FIELDS, type Kind, type LiveRow, type WireRow } from './protocol'

const INITIAL_CAPACITY = 1024

/**
 * Columnar, mutable store for one kind of entity.
 *
 * Every entity id owns a *slot* (an index into the columns) that never changes
 * while the entity is alive, so deck.gl attributes can be updated in place.
 * Removed slots are recycled by later upserts. Dead slots have `alive[slot] === 0`,
 * a null id and NaN numerics, so a layer can draw `0..length` and skip/cull the dead.
 *
 * Column arrays are replaced (new identity) only when capacity grows.
 */
export class KindStore {
  readonly kind: Kind
  /** Entity id per slot (null when dead). */
  ids: (string | null)[] = []
  alive = new Uint8Array(0)
  /** Numeric columns by wire field name (NaN = null; booleans are 0/1). */
  num: Record<string, Float64Array> = {}
  /** String columns by wire field name. */
  str: Record<string, (string | null)[]> = {}
  /** High-water mark: slots `0..length-1` may be alive. */
  length = 0
  /** Number of live entities. */
  count = 0
  /** Bumped on every mutation; use as a deck.gl `updateTriggers` value. */
  version = 0

  private index = new Map<string, number>()
  private free: number[] = []
  private capacity = 0

  constructor(kind: Kind) {
    this.kind = kind
    for (const f of FIELDS[kind]) {
      if (f === 'id') continue
      if (STRING_FIELDS.has(f)) this.str[f] = []
      else this.num[f] = new Float64Array(0)
    }
    this.grow(INITIAL_CAPACITY)
  }

  slotOf(id: string): number | undefined {
    return this.index.get(id)
  }

  has(id: string): boolean {
    return this.index.has(id)
  }

  /** Ids of all live entities. */
  liveIds(): string[] {
    return [...this.index.keys()]
  }

  /** Decode one slot to a plain object, or null if the slot is dead. */
  read(slot: number): LiveRow | null {
    if (slot < 0 || slot >= this.length || !this.alive[slot]) return null
    const row: LiveRow = { id: this.ids[slot] }
    for (const f in this.num) {
      const v = this.num[f][slot]
      row[f] = BOOL_FIELDS.has(f) ? v === 1 : Number.isNaN(v) ? null : v
    }
    for (const f in this.str) row[f] = this.str[f][slot]
    return row
  }

  /**
   * Insert or overwrite one wire row. `fields` gives the column order of `row`.
   * Returns the slot and the row it replaced (null if new), or null if the row is unusable.
   */
  upsert(fields: readonly string[], row: WireRow): { slot: number; prev: LiveRow | null } | null {
    const idCol = fields.indexOf('id')
    const id = Array.isArray(row) ? row[idCol] : undefined
    if (typeof id !== 'string') return null

    let slot = this.index.get(id)
    let prev: LiveRow | null = null
    if (slot === undefined) {
      slot = this.free.pop() ?? this.length++
      if (slot >= this.capacity) this.grow(this.capacity * 2)
      this.index.set(id, slot)
      this.ids[slot] = id
      this.alive[slot] = 1
      this.count++
    } else {
      prev = this.read(slot)
    }

    // Reset every column first so fields missing from `fields` read as null.
    for (const f in this.num) this.num[f][slot] = Number.NaN
    for (const f in this.str) this.str[f][slot] = null
    for (let c = 0; c < fields.length; c++) {
      const f = fields[c]
      const v = row[c]
      const n = this.num[f]
      if (n) n[slot] = typeof v === 'number' ? v : typeof v === 'boolean' ? (v ? 1 : 0) : Number.NaN
      else if (this.str[f]) this.str[f][slot] = typeof v === 'string' ? v : null
    }
    this.version++
    return { slot, prev }
  }

  /** Remove by id. Returns the freed slot, or undefined if unknown. */
  remove(id: string): number | undefined {
    const slot = this.index.get(id)
    if (slot === undefined) return undefined
    this.index.delete(id)
    this.ids[slot] = null
    this.alive[slot] = 0
    for (const f in this.num) this.num[f][slot] = Number.NaN
    for (const f in this.str) this.str[f][slot] = null
    this.free.push(slot)
    this.count--
    this.version++
    return slot
  }

  private grow(capacity: number): void {
    const alive = new Uint8Array(capacity)
    alive.set(this.alive)
    this.alive = alive
    for (const f in this.num) {
      const col = new Float64Array(capacity).fill(Number.NaN)
      col.set(this.num[f])
      this.num[f] = col
    }
    this.capacity = capacity
  }
}
