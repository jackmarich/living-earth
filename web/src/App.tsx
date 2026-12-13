import { lazy, Suspense } from 'react'
import { Globe } from './map/Globe'

// Dev harness, split into its own chunk: ?synthetic=10000[&parity=1]
const SyntheticDemo = lazy(() => import('./dev/SyntheticDemo').then((m) => ({ default: m.SyntheticDemo })))

const params = new URLSearchParams(window.location.search)
const syntheticCount = Math.max(0, Math.min(100_000, Number(params.get('synthetic')) || 0))
const parity = params.get('parity') === '1'

export default function App() {
  if (syntheticCount > 0 || parity) {
    return (
      <Suspense fallback={null}>
        <SyntheticDemo count={syntheticCount || 2000} parity={parity} />
      </Suspense>
    )
  }
  return <Globe layers={[]} />
}
