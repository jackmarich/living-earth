import { useEffect, useState } from 'react'

export interface Poll<T> {
  data: T | null
  /** Error of the LATEST poll (null when it succeeded). Data may be older than this. */
  error: string | null
  /** Local ms of the last successful fetch (0 = never). */
  at: number
}

export type PollState<T> = Poll<T> & { url: string | null }

export interface PollOptions {
  /**
   * Non-2xx statuses whose JSON body is a valid answer, e.g. [503] for a
   * health endpoint that reports "degraded" with a 503 and a JSON body.
   */
  acceptStatus?: readonly number[]
  signal?: AbortSignal
}

export type FetchResult<T> = { ok: true; data: T } | { ok: false; error: string }

/** One GET as JSON. Never throws (except when aborted, which callers ignore). */
export async function fetchJson<T>(url: string, opts: PollOptions = {}): Promise<FetchResult<T>> {
  try {
    const r = await fetch(url, { signal: opts.signal, headers: { accept: 'application/json' } })
    if (!r.ok && !opts.acceptStatus?.includes(r.status)) return { ok: false, error: `HTTP ${r.status}` }
    try {
      return { ok: true, data: (await r.json()) as T }
    } catch {
      return { ok: false, error: `HTTP ${r.status}: not JSON` }
    }
  } catch (e) {
    if (opts.signal?.aborted) throw e
    return { ok: false, error: (e as Error).message || 'failed' }
  }
}

/**
 * Fold one poll result into the state. Success replaces the data. An error
 * keeps the last good data for the same url (callers must check `error` to
 * know whether it is stale) and never shows another url's data.
 */
export function applyPollResult<T>(prev: PollState<T>, url: string, r: FetchResult<T>, nowMs: number): PollState<T> {
  if (r.ok) return { data: r.data, error: null, at: nowMs, url }
  return prev.url === url ? { ...prev, error: r.error } : { data: null, error: r.error, at: 0, url }
}

/** GET `url` as JSON now and every `everyMs`. */
export function usePoll<T>(url: string | null, everyMs: number, opts: { acceptStatus?: readonly number[] } = {}): Poll<T> {
  const [state, setState] = useState<PollState<T>>({ data: null, error: null, at: 0, url: null })
  const accept = opts.acceptStatus?.join(',') ?? ''
  useEffect(() => {
    if (!url) return
    let alive = true
    const ctrl = new AbortController()
    const acceptStatus = accept ? accept.split(',').map(Number) : undefined
    const load = async () => {
      try {
        const r = await fetchJson<T>(url, { acceptStatus, signal: ctrl.signal })
        if (alive) setState((s) => applyPollResult(s, url, r, Date.now()))
      } catch {
        // aborted on unmount / url change
      }
    }
    load()
    const id = setInterval(load, everyMs)
    return () => {
      alive = false
      ctrl.abort()
      clearInterval(id)
    }
  }, [url, everyMs, accept])
  if (state.url !== url) return { data: null, error: null, at: 0 }
  return state
}
