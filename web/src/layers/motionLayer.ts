/**
 * Shared plumbing for the moving-point layers (aircraft, vessels): KindStore
 * slots as deck.gl data, MotionExtension accessors that read a store and its
 * GlideMotion, and the selection overlays (track + ring).
 */
import { PathLayer, ScatterplotLayer } from '@deck.gl/layers'
import type { Layer } from '@deck.gl/core'
import type { KindStore } from '../live/KindStore'
import type { MotionExtension, MotionExtensionProps } from '../motion/MotionExtension'
import type { GlideMotion } from './glideMotion'

/** Billboarded points at altitude 0 would be clipped by the globe's depth in interleaved mode. */
export const NO_DEPTH = { depthCompare: 'always' } as const

export type Row = unknown
export type IconInfo = { x: number; y: number; width: number; height: number; mask: boolean; anchorX?: number; anchorY?: number }

const ICON_PX = 64

/**
 * A one-row icon atlas drawn once on a canvas: each shape is a white path
 * drawn into its own 64 x 64 cell (offset `ox`), filled with a soft halo baked
 * into the alpha, so with `mask: true` every icon glows in its own color.
 * Shapes point nose up (heading 0) for MotionExtension's `orient`.
 */
export function glowIconAtlas<K extends string>(
  shapes: Record<K, (g: CanvasRenderingContext2D, ox: number) => void>,
): { canvas: HTMLCanvasElement; mapping: Record<K, IconInfo> } {
  const names = Object.keys(shapes) as K[]
  const canvas = document.createElement('canvas')
  canvas.width = ICON_PX * names.length
  canvas.height = ICON_PX
  const g = canvas.getContext('2d')!
  g.fillStyle = '#fff'
  g.shadowColor = 'rgba(255,255,255,0.85)'
  const mapping = {} as Record<K, IconInfo>
  names.forEach((name, k) => {
    const ox = k * ICON_PX
    g.beginPath()
    shapes[name](g, ox)
    g.closePath()
    g.shadowBlur = 9
    g.fill()
    g.shadowBlur = 0
    g.fill()
    mapping[name] = { x: ox, y: 0, width: ICON_PX, height: ICON_PX, mask: true }
  })
  return { canvas, mapping }
}

/** Trace a shape symmetric about the cell's centre line: right half listed top -> bottom, then mirrored. */
export function mirroredPath(g: CanvasRenderingContext2D, ox: number, half: readonly [number, number][]): void {
  half.forEach(([x, y], i) => (i ? g.lineTo(ox + x, y) : g.moveTo(ox + x, y)))
  for (let i = half.length - 2; i > 0; i--) g.lineTo(ox + ICON_PX - half[i][0], half[i][1])
}

/** A round dot (no heading / stationary). */
export function dotPath(g: CanvasRenderingContext2D, ox: number, r: number): void {
  g.arc(ox + ICON_PX / 2, ICON_PX / 2, r, 0, Math.PI * 2)
}

/** The MotionExtension accessors, in the order `motionAccessors` returns them. */
export const MOTION_ACCESSORS = [
  'getPosition', 'getGlideFrom', 'getSpeed', 'getHeading', 'getObservedAt', 'getGlideStart',
] as const

/**
 * `data` for a main layer: one `{length}` object per store, replaced only when
 * the slot high-water mark moves. Changes of row contents go through
 * `updateTriggers` instead, so deck.gl never treats them as a brand-new dataset.
 */
const dataFor = new WeakMap<KindStore, { length: number }>()
export function stableData(store: KindStore): { length: number } {
  let d = dataFor.get(store)
  if (!d || d.length !== store.length) {
    d = { length: store.length }
    dataFor.set(store, d)
  }
  return d
}

export const alive = (store: KindStore, i: number) =>
  store.alive[i] === 1 && Number.isFinite(store.num.lon[i]) && Number.isFinite(store.num.lat[i])

/** MotionExtension accessors over a store's slots (or over `slots`, by data index). */
export function motionAccessors(store: KindStore, motion: GlideMotion, slots: number[] | null) {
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
    getSpeed: (_: Row, { index }: { index: number }) => motion.speed.slot(store, s(index)),
    getHeading: (_: Row, { index }: { index: number }) => n.heading_deg[s(index)],
    getObservedAt: (_: Row, { index }: { index: number }) => n.t[s(index)],
    getGlideStart: (_: Row, { index }: { index: number }) => motion.glideStart[s(index)] ?? Number.NaN,
  }
}

export interface OverlayOptions {
  store: KindStore
  motion: GlideMotion
  /** Stable MotionExtension instance without orient. */
  extension: MotionExtension
  /** KindStore version (the ring glides with its entity). */
  version: number
  visible: boolean
  /** Slot of the selected entity (gets a ring that follows it), or null. */
  selectedSlot: number | null
  /** Recent track of the selected entity: [lon, lat][] */
  track: [number, number][] | null
}

/** The selected entity's track (draw under the main layer) and ring (draw over it). */
export function selectionOverlays(
  o: OverlayOptions,
  style: { idPrefix: string; trackColor: [number, number, number, number] },
): { track: Layer | null; ring: Layer | null } {
  const { store } = o
  let track: Layer | null = null
  let ring: Layer | null = null
  if (o.visible && o.track && o.track.length > 1) {
    track = new PathLayer<[number, number][]>({
      id: `${style.idPrefix}-track`,
      data: [o.track],
      getPath: (p) => p,
      getColor: style.trackColor,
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
      id: `${style.idPrefix}-selected`,
      data: slots,
      stroked: true,
      filled: false,
      radiusUnits: 'pixels',
      getRadius: 14,
      lineWidthUnits: 'pixels',
      getLineWidth: 1.25,
      getLineColor: [235, 242, 255, 220],
      ...motionAccessors(store, o.motion, slots),
      updateTriggers: Object.fromEntries(MOTION_ACCESSORS.map((a) => [a, o.version])),
      parameters: NO_DEPTH,
      extensions: [o.extension],
    })
  }
  return { track, ring }
}
