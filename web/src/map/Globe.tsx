import { useEffect, useRef } from 'react'
import maplibregl, { type Map as MapLibreMap, type StyleSpecification } from 'maplibre-gl'
import { MapboxOverlay } from '@deck.gl/mapbox'
import type { LayersList, PickingInfo } from '@deck.gl/core'
import 'maplibre-gl/dist/maplibre-gl.css'
import style from './style.json'
import './globe.css'
import { INTERACTION_EVENTS } from './interaction'

/** Auto-rotate speed, degrees of longitude per second. */
export const ROTATE_DEG_PER_SEC = 3

export interface GlobeProps {
  /** deck.gl layers drawn interleaved with the map. */
  layers: LayersList
  /** Slow spin until the first user interaction (default true). */
  autoRotate?: boolean
  initialView?: { center: [number, number]; zoom: number }
  /** Called once the map has loaded (e.g. to move the camera). */
  onLoad?: (map: MapLibreMap) => void
  /** Click on the globe: the picked deck.gl object, or an empty info. */
  onClick?: (info: PickingInfo) => void
}


export function Globe({ layers, autoRotate = true, initialView, onLoad, onClick }: GlobeProps) {
  const containerRef = useRef<HTMLDivElement>(null)
  const overlayRef = useRef<MapboxOverlay | null>(null)
  // Captured once at mount; later prop changes don't re-create the map.
  const initRef = useRef({ autoRotate, initialView, onLoad, layers })
  const clickRef = useRef(onClick)
  useEffect(() => {
    clickRef.current = onClick
  }, [onClick])

  useEffect(() => {
    const container = containerRef.current
    if (!container) return
    const init = initRef.current
    const map = new maplibregl.Map({
      container,
      style: style as unknown as StyleSpecification,
      center: init.initialView?.center ?? [-35, 28],
      zoom: init.initialView?.zoom ?? 1.7,
      // MapLibre's "globe" projection morphs to mercator from zoom ~10-12,
      // while deck.gl keeps drawing with its GlobeView. Stay globe-only.
      maxZoom: 9.5,
      // Expanded so the basemap credit is always readable.
      attributionControl: { compact: false },
    })
    const overlay = new MapboxOverlay({
      interleaved: true,
      layers: init.layers,
      // Planes are ~13 px; a few px of slack makes them easy to hit.
      pickingRadius: 6,
      onClick: (info) => clickRef.current?.(info),
      getCursor: ({ isHovering, isDragging }) => (isDragging ? 'grabbing' : isHovering ? 'pointer' : 'grab'),
    })
    map.addControl(overlay)
    overlayRef.current = overlay

    const reducedMotion = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
    let rotating = init.autoRotate && !reducedMotion
    const stop = () => {
      rotating = false
    }
    for (const ev of INTERACTION_EVENTS) map.once(ev, stop)
    container.addEventListener('keydown', stop, { once: true })

    // One loop drives both the spin and the per-frame repaint that the GPU
    // motion needs (deck.gl redraws its layers on every map render).
    let raf = 0
    let last = performance.now()
    const frame = (t: number) => {
      const dt = Math.min(0.1, (t - last) / 1000)
      last = t
      if (rotating && !map.isMoving()) {
        const c = map.getCenter()
        map.jumpTo({ center: [c.lng - ROTATE_DEG_PER_SEC * dt, c.lat] })
      } else {
        map.triggerRepaint()
      }
      raf = requestAnimationFrame(frame)
    }
    map.once('load', () => {
      raf = requestAnimationFrame(frame)
      init.onLoad?.(map)
    })

    return () => {
      cancelAnimationFrame(raf)
      container.removeEventListener('keydown', stop)
      overlayRef.current = null
      map.remove()
    }
  }, [])

  useEffect(() => {
    overlayRef.current?.setProps({ layers })
  }, [layers])

  return <div ref={containerRef} className="globe" tabIndex={0} />
}
