import type { KindStore } from '../live/KindStore'
import type { LiveRow } from '../live/protocol'
import { GlideMotion } from './glideMotion'

/**
 * Speed fed to the motion model: 0 on the ground (taxiing planes report a few
 * m/s and would otherwise creep across the apron), 0 when unknown.
 */
export function aircraftSpeed(store: KindStore, slot: number): number {
  if (store.num.on_ground[slot] === 1) return 0
  const v = store.num.speed_ms[slot]
  return Number.isFinite(v) ? v : 0
}

function rowSpeed(row: LiveRow): number {
  if (row.on_ground === true) return 0
  return typeof row.speed_ms === 'number' ? row.speed_ms : 0
}

/** Glide state for aircraft (the shared glide rule, see glideMotion.ts). */
export class AircraftMotion extends GlideMotion {
  constructor() {
    super('aircraft', { slot: aircraftSpeed, row: rowSpeed })
  }
}
