import { lazy, Suspense } from 'react'
import './ui/ui.css'

// Split into their own chunks: /status and /data never load MapLibre or deck.gl.
const GlobePage = lazy(() => import('./pages/GlobePage').then((m) => ({ default: m.GlobePage })))
const StatusPage = lazy(() => import('./pages/StatusPage').then((m) => ({ default: m.StatusPage })))
const DataPage = lazy(() => import('./pages/DataPage').then((m) => ({ default: m.DataPage })))
// Dev harness: ?synthetic=10000[&parity=1]
const SyntheticDemo = lazy(() => import('./dev/SyntheticDemo').then((m) => ({ default: m.SyntheticDemo })))

const params = new URLSearchParams(window.location.search)
const syntheticCount = Math.max(0, Math.min(100_000, Number(params.get('synthetic')) || 0))
const parity = params.get('parity') === '1'
const path = window.location.pathname.replace(/\/+$/, '') || '/'

/** Routes: `/` (live globe), `/status` and `/data` (about the data). Plain links, no client router needed. */
export default function App() {
  if (syntheticCount > 0 || parity) {
    return (
      <Suspense fallback={null}>
        <SyntheticDemo count={syntheticCount || 2000} parity={parity} />
      </Suspense>
    )
  }
  if (path === '/status') {
    return (
      <Suspense fallback={null}>
        <StatusPage />
      </Suspense>
    )
  }
  if (path === '/data') {
    return (
      <Suspense fallback={null}>
        <DataPage />
      </Suspense>
    )
  }
  return (
    <Suspense fallback={null}>
      <GlobePage />
    </Suspense>
  )
}
