import { useEffect, useState } from 'react'

export interface Poll<T> {
  data: T | null
  /** Last error message, cleared by the next success. */
  error: string | null
  /** Local ms of the last successful fetch (0 = never). */
  at: number
}

/** GET `url` as JSON now and every `everyMs`. Keeps the last good data on errors. */
export function usePoll<T>(url: string | null, everyMs: number): Poll<T> {
  const [state, setState] = useState<Poll<T> & { url: string | null }>({ data: null, error: null, at: 0, url: null })
  useEffect(() => {
    if (!url) return
    let alive = true
    const ctrl = new AbortController()
    const load = async () => {
      try {
        const r = await fetch(url, { signal: ctrl.signal, headers: { accept: 'application/json' } })
        if (!r.ok) throw new Error(`HTTP ${r.status}`)
        const data = (await r.json()) as T
        if (alive) setState({ data, error: null, at: Date.now(), url })
      } catch (e) {
        if (alive && !ctrl.signal.aborted) {
          const error = (e as Error).message || 'failed'
          // Keep the last good data for this url; never show another url's data.
          setState((s) => (s.url === url ? { ...s, error } : { data: null, error, at: 0, url }))
        }
      }
    }
    load()
    const id = setInterval(load, everyMs)
    return () => {
      alive = false
      ctrl.abort()
      clearInterval(id)
    }
  }, [url, everyMs])
  if (state.url !== url) return { data: null, error: null, at: 0 }
  return state
}
