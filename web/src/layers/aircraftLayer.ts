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
import { IconLayer, PathLayer, ScatterplotLayer } from '@deck.gl/layers'
import type { Layer } from '@deck.gl/core'
import type { KindStore } from '../live/KindStore'
import type { MotionExtension, MotionExtensionProps } from '../motion/MotionExtension'
import { aircraftSpeed, type AircraftMotion } from './aircraftMotion'
import { altitudeColor } from './colors'

export const AIRCRAFT_LAYER_ID = 'aircraft'

/** Billboarded points at altitude 0 would be clipped by the globe's depth in interleaved mode. */
export const NO_DEPTH = { depthCompare: 'always' } as const

/**
 * Icon sizes in metres, clamped in pixels: tiny marks on the whole-earth view
 * (where 10k planes would otherwise carpet the land), full-size planes once
 * zoomed in to a region.
 */
const PLANE_M = 50_000
const DOT_M = 22_000
const MIN_PX = 8
const MAX_PX = 20

type Row = unknown
type IconInfo = { x: number; y: number; width: number; height: number; mask: boolean; anchorX?: number; anchorY?: number }

let atlas: { canvas: HTMLCanvasElement; mapping: Record<'plane' | 'dot', IconInfo> } | null = null

/**
 * A 2-icon atlas drawn once on a canvas: a plane pointing up (heading 0) and
 * a round dot (no heading / on the ground). Both have a soft halo baked into
 * the alpha, so with `mask: true` each plane glows in its own color.
 */
function iconAtlas() {
  if (atlas) return atlas
  const S = 64
  const canvas = document.createElement('canvas')
  canvas.width = S * 2
  canvas.height = S
  const g = canvas.getContext('2d')!
  g.fillStyle = '#fff'
  g.shadowColor = 'rgba(255,255,255,0.85)'
  g.shadowBlur = 9
  // Plane: top-down airliner silhouette, nose up (heading 0), symmetric
  // about x = 32. Right half listed nose -> tail, then mirrored.
  const half: [number, number][] = [
    [32, 4], [34.5, 8], [35.5, 14], [35.5, 24], // nose, fuselage to wing root
    [59, 37], [59, 41.5], [35.5, 34.5], // swept wing
    [35, 47], [45, 54.5], [45, 58.5], [33.5, 56], [32, 60], // tailplane, tail
  ]
  g.beginPath()
  half.forEach(([x, y], i) => (i ? g.lineTo(x, y) : g.moveTo(x, y)))
  for (let i = half.length - 2; i > 0; i--) g.lineTo(64 - half[i][0], half[i][1])
  g.closePath()
  g.fill()
  g.shadowBlur = 0
  g.fill()
  // Dot
  g.shadowBlur = 9
  g.beginPath()
  g.arc(S + 32, 32, 11, 0, Math.PI * 2)
  g.fill()
  g.shadowBlur = 0
  g.fill()
  atlas = {
    canvas,
    mapping: {
      plane: { x: 0, y: 0, width: S, height: S, mask: true },
      dot: { x: S, y: 0, width: S, height: S, mask: true },
    },
  }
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

export interface AircraftOverlayOptions {
  store: KindStore
  motion: AircraftMotion
  /** Stable MotionExtension instance without orient. */
  extension: MotionExtension
  /** KindStore version (the ring glides with its plane). */
  version: number
  visible: boolean
  /** Slot of the selected plane (gets a ring that follows it), or null. */
  selectedSlot: number | null
  /** 30-min track of the selected plane: [lon, lat][] */
  track: [number, number][] | null
}

const ACCESSORS = [
  'getPosition', 'getGlideFrom', 'getSpeed', 'getHeading', 'getObservedAt', 'getGlideStart',
  'getColor', 'getSize', 'getIcon',
] as const

/**
 * `data` for the main layer: one `{length}` object per store, replaced only when
 * the slot high-water mark moves. Changes of row contents go through
 * `updateTriggers` instead, so deck.gl never treats them as a brand-new dataset.
 */
const dataFor = new WeakMap<KindStore, { length: number }>()
function stableData(store: KindStore): { length: number } {
  let d = dataFor.get(store)
  if (!d || d.length !== store.length) {
    d = { length: store.length }
    dataFor.set(store, d)
  }
  return d
}

const alive = (store: KindStore, i: number) =>
  store.alive[i] === 1 && Number.isFinite(store.num.lon[i]) && Number.isFinite(store.num.lat[i])

function motionAccessors(store: KindStore, motion: AircraftMotion, slots: number[] | null) {
  const n = store.num
  const pos: [number, number, number] = [0, 0, 0]
  const from: [number, number] = [0, 0]
  const s = (index: number) => (slots ? slots[index] : index)
  return {
    getPosition: (_: Row, { index }: { index: number }) => {
      const i = s(index)
      if (!alive(store, i)) return [0, 0, 0] as [number, number, number]
      pos[0] = n.lon[i]
      pos[1] = n.lat[i]
      return pos
    },
    getGlideFrom: (_: Row, { index }: { index: number }) => {
      const i = s(index)
      const ok = Number.isFinite(motion.glideFromLon[i])
      from[0] = ok ? motion.glideFromLon[i] : alive(store, i) ? n.lon[i] : 0
      from[1] = ok ? motion.glideFromLat[i] : alive(store, i) ? n.lat[i] : 0
      return from
    },
    getSpeed: (_: Row, { index }: { index: number }) => aircraftSpeed(store, s(index)),
    getHeading: (_: Row, { index }: { index: number }) => n.heading_deg[s(index)],
    getObservedAt: (_: Row, { index }: { index: number }) => n.t[s(index)],
    getGlideStart: (_: Row, { index }: { index: number }) => motion.glideStart[s(index)] ?? Number.NaN,
  }
}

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
  const { store } = o
  let track: Layer | null = null
  let ring: Layer | null = null
  if (o.visible && o.track && o.track.length > 1) {
    track = new PathLayer<[number, number][]>({
      id: 'aircraft-track',
      data: [o.track],
      getPath: (p) => p,
      getColor: [200, 225, 255, 150],
      getWidth: 2,
      widthUnits: 'pixels',
      jointRounded: true,
      capRounded: true,
      parameters: NO_DEPTH,
    })
  }
  if (o.visible && o.selectedSlot != null && store.alive[o.selectedSlot]) {
    const slots = [o.selectedSlot]
    ring = new ScatterplotLayer<Row, MotionExtensionProps<Row>>({
      id: 'aircraft-selected',
      data: slots,
      stroked: true,
      filled: false,
      radiusUnits: 'pixels',
      getRadius: 14,
      lineWidthUnits: 'pixels',
      getLineWidth: 1.25,
      getLineColor: [235, 242, 255, 220],
      ...motionAccessors(store, o.motion, slots),
      updateTriggers: Object.fromEntries(ACCESSORS.slice(0, 6).map((a) => [a, o.version])),
      parameters: NO_DEPTH,
      extensions: [o.extension],
    })
  }
  return { track, ring }
}
