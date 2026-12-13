/** Types mirroring the backend WebSocket protocol (`api/ws.py`, `api/live_state.py`). */

/** Column order of every row on the wire; must match `FIELDS` in `api/live_state.py`. */
export const FIELDS = {
  aircraft: ['id', 'lon', 'lat', 'alt_m', 'speed_ms', 'heading_deg', 't', 'callsign', 'on_ground'],
  earthquake: ['id', 'lon', 'lat', 'mag', 'depth_km', 't', 'place'],
  vessel: ['id', 'lon', 'lat', 'speed_ms', 'heading_deg', 't', 'name', 'cat', 'flag'],
  /** One row per 0.1° cell: centroid, max FRP (MW), detections, newest and oldest epochs. */
  fire: ['id', 'lon', 'lat', 'frp', 'n', 't', 't0'],
  /** Latest fix of a current tropical cyclone; tracks and cone come from `/api/storms/active`. */
  storm: ['id', 'lon', 'lat', 'wind_kmh', 't', 'name', 'alert'],
} as const satisfies Record<string, readonly string[]>

export type Kind = keyof typeof FIELDS
export const KINDS = Object.keys(FIELDS) as Kind[]

/** Fields stored as strings; every other non-id field is numeric (NaN = null). */
export const STRING_FIELDS: ReadonlySet<string> = new Set(['callsign', 'place', 'name', 'cat', 'flag', 'alert'])
/** Numeric columns that are really booleans (stored 0/1). */
export const BOOL_FIELDS: ReadonlySet<string> = new Set(['on_ground'])

export type Cell = string | number | boolean | null
export type WireRow = Cell[]

export interface LayerSnapshot {
  fields: string[]
  rows: WireRow[]
}
export interface LayerDelta {
  upsert: WireRow[]
  remove: string[]
}

export type ServerMessage =
  | { t: 'snapshot'; server_time: number; layers: Partial<Record<Kind, LayerSnapshot>> }
  | { t: 'delta'; server_time: number; layers: Partial<Record<Kind, LayerDelta>> }
  | { t: 'ping'; server_time: number }

export type ClientMessage = { t: 'layers'; kinds: Kind[] } | { t: 'resync' }

/** One entity decoded to {field: value}; nulls restored, booleans restored. Includes `id`. */
export type LiveRow = Record<string, string | number | boolean | null>

/** Close code the server uses for clients that fall behind. Handled like any disconnect. */
export const CLOSE_TOO_SLOW = 1013
