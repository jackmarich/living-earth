/**
 * Ships: small glowing hull silhouettes (IconLayer + MotionExtension), colored
 * by AIS category, rotated to the on-screen course in the shader. Same design
 * as aircraftLayer.ts (see there for why IconLayer works with the motion
 * shader); the shared plumbing is in motionLayer.ts and glideMotion.ts.
 *
 * A ship that is barely moving (moored, at anchor, drifting: speed under
 * MOORED_SPEED_MS) or has no course is a round dot and never drifts. The live
 * row has no nav status, so speed is the test here; the details panel shows
 * the reported status.
 */
import { IconLayer } from '@deck.gl/layers'
import type { Layer } from '@deck.gl/core'
import type { KindStore } from '../live/KindStore'
import type { LiveRow } from '../live/protocol'
import type { MotionExtension, MotionExtensionProps } from '../motion/MotionExtension'
import { vesselColor } from './colors'
import { GlideMotion } from './glideMotion'
import {
  MOTION_ACCESSORS, NO_DEPTH, alive, dotPath, glowIconAtlas, mirroredPath, motionAccessors, selectionOverlays,
  stableData, type OverlayOptions, type Row,
} from './motionLayer'

export const VESSEL_LAYER_ID = 'vessels'

/** Below this speed (m/s, ~1 kn) a ship is drawn as a stationary dot. */
export const MOORED_SPEED_MS = 0.5

/** Icon sizes in metres, clamped in pixels; a little smaller than planes. */
const SHIP_M = 36_000
const DOT_M = 14_000
const MIN_PX = 6
const MAX_PX = 16

const underWay = (v: number) => Number.isFinite(v) && v >= MOORED_SPEED_MS

/** Speed fed to the motion model: 0 when slow (moored / anchored) or unknown. */
export function vesselSpeed(store: KindStore, slot: number): number {
  const v = store.num.speed_ms[slot]
  return underWay(v) ? v : 0
}

function rowSpeed(row: LiveRow): number {
  const v = typeof row.speed_ms === 'number' ? row.speed_ms : Number.NaN
  return underWay(v) ? v : 0
}

/** Glide state for ships (the shared glide rule, see glideMotion.ts). */
export class VesselMotion extends GlideMotion {
  constructor() {
    super('vessel', { slot: vesselSpeed, row: rowSpeed })
  }
}

let atlas: ReturnType<typeof drawAtlas> | null = null

/** A 2-icon atlas: a top-down hull, pointed bow up (heading 0), and a round dot. */
const drawAtlas = () =>
  glowIconAtlas({
    hull: (g, ox) =>
      mirroredPath(g, ox, [
        [32, 4], [36, 10], [40, 19], [41, 28], // bow flaring out
        [41, 54], [39.5, 58.5], [35, 60], [32, 60], // straight side, square-ish stern
      ]),
    dot: (g, ox) => dotPath(g, ox, 10),
  })

function iconAtlas() {
  atlas ??= drawAtlas()
  return atlas
}

export interface VesselMainOptions {
  store: KindStore
  motion: VesselMotion
  /** Stable MotionExtension instance with orient: true. */
  extension: MotionExtension
  /** KindStore version; a new value re-runs the accessors (updateTriggers). */
  version: number
  visible: boolean
}

export type VesselOverlayOptions = OverlayOptions & { motion: VesselMotion }

const ACCESSORS = [...MOTION_ACCESSORS, 'getColor', 'getSize', 'getIcon'] as const

/**
 * The vessel IconLayer. Memoize it on (version, visible) only: selection and
 * track changes live in `vesselOverlays`.
 */
export function vesselMainLayer(o: VesselMainOptions): Layer {
  const { store, motion } = o
  const n = store.num
  const moving = (i: number) => underWay(n.speed_ms[i]) && Number.isFinite(n.heading_deg[i])
  const { canvas, mapping } = iconAtlas()
  const updateTriggers = Object.fromEntries(ACCESSORS.map((a) => [a, o.version]))
  return new IconLayer<Row, MotionExtensionProps<Row>>({
    id: VESSEL_LAYER_ID,
    data: stableData(store),
    visible: o.visible,
    pickable: true,
    iconAtlas: canvas as unknown as string,
    iconMapping: mapping,
    getIcon: (_: Row, { index }: { index: number }) => (moving(index) ? 'hull' : 'dot'),
    getSize: (_: Row, { index }: { index: number }) =>
      !alive(store, index) ? 0 : moving(index) ? SHIP_M : DOT_M,
    sizeUnits: 'meters',
    sizeMinPixels: MIN_PX,
    sizeMaxPixels: MAX_PX,
    getColor: (_: Row, { index }: { index: number }) => {
      if (!alive(store, index)) return [0, 0, 0, 0]
      const c = vesselColor(store.str.cat[index])
      return [c[0], c[1], c[2], moving(index) ? 235 : 170]
    },
    getAngle: 0,
    ...motionAccessors(store, motion, null),
    updateTriggers,
    parameters: NO_DEPTH,
    extensions: [o.extension],
  })
}

/** The selected ship's track (drawn under the ships) and ring (over them). */
export function vesselOverlays(o: VesselOverlayOptions): { track: Layer | null; ring: Layer | null } {
  return selectionOverlays(o, { idPrefix: VESSEL_LAYER_ID, trackColor: [190, 235, 245, 150] })
}
