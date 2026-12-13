/**
 * Dev harness: ?synthetic=N renders N synthetic moving planes with the
 * MotionExtension; ?parity=1 adds CPU predict() rings on 20 random planes and
 * parks the camera at zoom 6 on one of them (press N for the next one).
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { Map as MapLibreMap } from 'maplibre-gl'
import { ScatterplotLayer } from '@deck.gl/layers'
import { Globe } from '../map/Globe'
import { MotionExtension, type MotionExtensionProps } from '../motion/MotionExtension'
import { motionPosition } from '../motion/predict'
import { FpsMeter } from './FpsMeter'
import { makeSyntheticPlanes, mulberry32, pickParityPlanes, reportSome, type SyntheticPlane } from './synthetic'

const TICK_MS = 2000
/** Each plane gets a new report about every 2 minutes, like busy airspace. */
const REPORT_FRACTION = TICK_MS / 120_000
const PARITY_COUNT = 20
const PARITY_ZOOM = 6

const motionExtension = [new MotionExtension()]
// Billboarded points at altitude 0 intersect the globe's depth surface in
// interleaved mode and get clipped into wedges. The scatterplot shader already
// hides points on the far side of the globe, so skip the depth test.
const noDepth = { depthCompare: 'always' } as const

function altitudeColor(altM: number): [number, number, number] {
  // Low = warm amber, high = cool cyan.
  const t = Math.min(1, Math.max(0, altM / 12000))
  return [255 - 150 * t, 190 + 30 * t, 90 + 165 * t]
}

export function SyntheticDemo({ count, parity }: { count: number; parity: boolean }) {
  const [planes, setPlanes] = useState(() => makeSyntheticPlanes(count, Date.now() / 1000))
  const planesRef = useRef(planes)
  useEffect(() => {
    planesRef.current = planes
  }, [planes])
  const [parityIds] = useState(() => pickParityPlanes(planes, PARITY_COUNT, mulberry32(7)))
  const [focus, setFocus] = useState(0)
  const mapRef = useRef<MapLibreMap | null>(null)
  // Parity mode pins the GPU and CPU to the same frame time.
  const [frameMs, setFrameMs] = useState(() => Date.now())

  useEffect(() => {
    const rand = mulberry32(99)
    const id = setInterval(() => {
      setPlanes((ps) => reportSome(ps, Date.now() / 1000, REPORT_FRACTION, rand))
    }, TICK_MS)
    return () => clearInterval(id)
  }, [])

  useEffect(() => {
    if (!parity) return
    let raf = 0
    const tick = () => {
      setFrameMs(Date.now())
      raf = requestAnimationFrame(tick)
    }
    raf = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(raf)
  }, [parity])

  const jumpTo = useCallback(
    (i: number) => {
      const p = planesRef.current[parityIds[i]]
      if (!p || !mapRef.current) return
      mapRef.current.jumpTo({ center: motionPosition(p, Date.now() / 1000), zoom: PARITY_ZOOM })
    },
    [parityIds],
  )

  useEffect(() => {
    if (!parity) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'n' && e.key !== 'N') return
      setFocus((f) => {
        const next = (f + 1) % parityIds.length
        jumpTo(next)
        return next
      })
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [parity, parityIds, jumpTo])

  const onLoad = useCallback(
    (map: MapLibreMap) => {
      mapRef.current = map
      if (parity) jumpTo(0)
    },
    [parity, jumpTo],
  )

  const layers = useMemo(() => {
    const gpu = new ScatterplotLayer<SyntheticPlane, MotionExtensionProps<SyntheticPlane>>({
      id: 'synthetic-planes',
      data: planes,
      getPosition: (p) => [p.lon, p.lat, 0],
      getGlideFrom: (p) => p.glideFrom,
      getSpeed: (p) => p.speedMs,
      getHeading: (p) => p.headingDeg,
      getObservedAt: (p) => p.observedAtSec,
      getGlideStart: (p) => p.glideStartSec,
      motionNowMs: parity ? frameMs : null,
      getFillColor: (p) => altitudeColor(p.altM),
      radiusUnits: 'pixels',
      getRadius: parity ? 4 : 1.8,
      opacity: 0.9,
      parameters: noDepth,
      extensions: motionExtension,
    })
    if (!parity) return [gpu]
    const nowSec = frameMs / 1000
    const cpu = new ScatterplotLayer<SyntheticPlane>({
      id: 'parity-cpu',
      data: parityIds.map((id) => planes[id]),
      getPosition: (p) => [...motionPosition(p, nowSec), 0],
      updateTriggers: { getPosition: frameMs },
      stroked: true,
      filled: false,
      radiusUnits: 'pixels',
      getRadius: 9,
      lineWidthUnits: 'pixels',
      getLineWidth: 1.5,
      getLineColor: [255, 64, 160],
      parameters: noDepth,
    })
    return [gpu, cpu]
  }, [planes, parity, parityIds, frameMs])

  return (
    <>
      <Globe layers={layers} autoRotate={!parity} onLoad={onLoad} />
      <div className="dev-panel">
        <FpsMeter />
        <div>{planes.length.toLocaleString()} synthetic planes</div>
        {parity && (
          <div>
            parity: plane {focus + 1}/{parityIds.length} (#{parityIds[focus]}) · pink ring = CPU predict(), dot =
            GPU · press N for next
          </div>
        )}
      </div>
    </>
  )
}
