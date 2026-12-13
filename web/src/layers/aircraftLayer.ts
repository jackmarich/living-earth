/**
 * Aircraft: small glowing plane silhouettes (IconLayer + MotionExtension), colored by
 * altitude, rotated to the on-screen heading in the shader.
 *
 * Why IconLayer works with MotionExtension: its vertex shader reads the same
 * `instancePositions` / `instancePositions64Low` attributes and has the same
 * globe occlusion test as ScatterplotLayer, so the #main-start shadowing
 * trick applies unchanged. The `orient` option additionally shadows
 * `instanceAngles`, so planes point along the *predicted* track on screen at
 * any bearing, pitch or spot on the globe (a CPU `getAngle = -heading` is only
 * right for a north-up view near the centre of the globe).
 *
 * Data is the KindStore itself: `data = {length}` and accessors read the
 * columns by slot. Dead slots get size 0 (and a harmless position).
 */
import { IconLayer } from '@deck.gl/layers'
import type { Layer } from '@deck.gl/core'
import type { KindStore } from '../live/KindStore'
import type { MotionExtension, MotionExtensionProps } from '../motion/MotionExtension'
import type { AircraftMotion } from './aircraftMotion'
import { altitudeColor } from './colors'
import {
  MOTION_ACCESSORS, NO_DEPTH, alive, dotPath, glowIconAtlas, mirroredPath, motionAccessors, selectionOverlays,
  stableData, type OverlayOptions, type Row,
} from './motionLayer'

export const AIRCRAFT_LAYER_ID = 'aircraft'

/**
 * Icon sizes in metres, clamped in pixels: tiny marks on the whole-earth view
 * (where 10k planes would otherwise carpet the land), full-size planes once
 * zoomed in to a region.
 */
const PLANE_M = 50_000
const DOT_M = 22_000
const MIN_PX = 8
const MAX_PX = 20

let atlas: ReturnType<typeof drawAtlas> | null = null

/**
 * A 2-icon atlas: a plane pointing up (heading 0) and a round dot (no heading
 * / on the ground).
 */
const drawAtlas = () =>
  glowIconAtlas({
    // Top-down airliner silhouette, nose up, symmetric about x = 32.
    plane: (g, ox) =>
      mirroredPath(g, ox, [
        [32, 4], [34.5, 8], [35.5, 14], [35.5, 24], // nose, fuselage to wing root
        [59, 37], [59, 41.5], [35.5, 34.5], // swept wing
        [35, 47], [45, 54.5], [45, 58.5], [33.5, 56], [32, 60], // tailplane, tail
      ]),
    dot: (g, ox) => dotPath(g, ox, 11),
  })

function iconAtlas() {
  atlas ??= drawAtlas()
  return atlas
}

export interface AircraftMainOptions {
  store: KindStore
  motion: AircraftMotion
  /** Stable MotionExtension instance with orient: true. */
  extension: MotionExtension
  /** KindStore version; a new value re-runs the accessors (updateTriggers). */
  version: number
  visible: boolean
}

export type AircraftOverlayOptions = OverlayOptions & { motion: AircraftMotion }

const ACCESSORS = [...MOTION_ACCESSORS, 'getColor', 'getSize', 'getIcon'] as const

/**
 * The aircraft IconLayer. Memoize it on (version, visible) only: selection and
 * track changes live in `aircraftOverlays` and must not rebuild 10k instances.
 */
export function aircraftMainLayer(o: AircraftMainOptions): Layer {
  const { store, motion } = o
  const n = store.num
  const hasHeading = (i: number) => n.on_ground[i] !== 1 && Number.isFinite(n.heading_deg[i])
  const { canvas, mapping } = iconAtlas()
  const updateTriggers = Object.fromEntries(ACCESSORS.map((a) => [a, o.version]))
  return new IconLayer<Row, MotionExtensionProps<Row>>({
    id: AIRCRAFT_LAYER_ID,
    data: stableData(store),
    visible: o.visible,
    pickable: true,
    iconAtlas: canvas as unknown as string,
    iconMapping: mapping,
    getIcon: (_: Row, { index }: { index: number }) => (hasHeading(index) ? 'plane' : 'dot'),
    getSize: (_: Row, { index }: { index: number }) =>
      !alive(store, index) ? 0 : hasHeading(index) ? PLANE_M : DOT_M,
    sizeUnits: 'meters',
    sizeMinPixels: MIN_PX,
    sizeMaxPixels: MAX_PX,
    getColor: (_: Row, { index }: { index: number }) => {
      if (!alive(store, index)) return [0, 0, 0, 0]
      const ground = n.on_ground[index] === 1
      const c = altitudeColor(ground ? 0 : n.alt_m[index])
      return [c[0], c[1], c[2], ground ? 150 : 240]
    },
    getAngle: 0,
    ...motionAccessors(store, motion, null),
    updateTriggers,
    parameters: NO_DEPTH,
    extensions: [o.extension],
  })
}

/** The selected plane's track (drawn under the planes) and ring (over them). */
export function aircraftOverlays(o: AircraftOverlayOptions): { track: Layer | null; ring: Layer | null } {
  return selectionOverlays(o, { idPrefix: 'aircraft', trackColor: [200, 225, 255, 150] })
}
