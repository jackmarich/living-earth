import { useCallback, useEffect, useRef, useState, useSyncExternalStore, type KeyboardEvent as ReactKeyboardEvent, type PointerEvent } from 'react'
import { HANDOFF_S, REPLAY_WINDOW_S, SPEEDS, type ReplayController, type Speed } from '../replay/ReplayController'
import { fmtDuration, fmtReplayTime } from './format'

const REDRAW_MS = 250
/** Arrow keys on the scrubber move this far. */
const KEY_STEP_S = 15 * 60

/**
 * Bottom-center replay bar: play/pause, 1x/10x/60x, a scrubber over the last
 * 24 h with hour ticks, the replay time in UTC and a LIVE button.
 * Keyboard: space toggles play, Esc returns to live.
 */
export function Timeline({
  replay,
  serverNow,
  onEnter,
  onLive,
  escapeBusy = false,
}: {
  replay: ReplayController
  /** Live server time, epoch seconds. */
  serverNow: () => number
  /** Leave live for replay at `atSec` (pause the socket, then `replay.start`). */
  onEnter: (atSec: number) => void
  /** Leave replay (stop the replay, resume the socket). */
  onLive: () => void
  /** Something else (an open details panel) handles Esc first. */
  escapeBusy?: boolean
}) {
  const subscribe = useCallback((cb: () => void) => replay.subscribe(cb), [replay])
  const view = useSyncExternalStore(subscribe, () => replay.view)
  const [, redraw] = useState(0)
  useEffect(() => {
    if (!view.active) return
    const id = setInterval(() => redraw((n) => n + 1), REDRAW_MS)
    return () => clearInterval(id)
  }, [view.active])
  // While live, the window itself slides: a slow redraw is enough.
  useEffect(() => {
    if (view.active) return
    const id = setInterval(() => redraw((n) => n + 1), 30_000)
    return () => clearInterval(id)
  }, [view.active])

  const live = serverNow()
  const start = live - REPLAY_WINDOW_S
  const t = view.active ? replay.nowSec() : live
  const [drag, setDrag] = useState<number | null>(null)
  const shown = drag ?? t
  const frac = Math.min(1, Math.max(0, (shown - start) / REPLAY_WINDOW_S))

  /** Go to `at`: replay from there, or live when it is (nearly) now. */
  const goTo = useCallback(
    (at: number) => {
      if (at >= serverNow() - HANDOFF_S) {
        if (replay.active) onLive()
        return
      }
      if (replay.active) void replay.seek(at)
      else {
        onEnter(at)
        replay.play()
      }
    },
    [replay, serverNow, onEnter, onLive],
  )

  const togglePlay = useCallback(() => {
    if (!replay.active) {
      onEnter(replay.earliest())
      replay.play()
    } else if (replay.view.playing) replay.pause()
    else replay.play()
  }, [replay, onEnter])

  const escRef = useRef(escapeBusy)
  useEffect(() => {
    escRef.current = escapeBusy
  }, [escapeBusy])
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const el = e.target as HTMLElement | null
      const tag = el?.tagName
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || el?.isContentEditable) return
      if (e.key === ' ' && tag !== 'BUTTON' && el?.getAttribute('role') !== 'slider') {
        e.preventDefault()
        togglePlay()
      } else if (e.key === 'Escape' && replay.active && !escRef.current) {
        onLive()
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [replay, togglePlay, onLive])

  const timeAt = (e: PointerEvent<HTMLDivElement>) => {
    const r = e.currentTarget.getBoundingClientRect()
    const f = Math.min(1, Math.max(0, (e.clientX - r.left) / r.width))
    return Math.round(start + f * REPLAY_WINDOW_S)
  }
  const onPointerDown = (e: PointerEvent<HTMLDivElement>) => {
    e.currentTarget.setPointerCapture(e.pointerId)
    setDrag(timeAt(e))
  }
  const onPointerMove = (e: PointerEvent<HTMLDivElement>) => {
    if (drag !== null) setDrag(timeAt(e))
  }
  const onPointerUp = (e: PointerEvent<HTMLDivElement>) => {
    if (drag === null) return
    setDrag(null)
    goTo(timeAt(e))
  }
  const onSliderKey = (e: ReactKeyboardEvent<HTMLDivElement>) => {
    const step = e.key === 'ArrowLeft' ? -KEY_STEP_S : e.key === 'ArrowRight' ? KEY_STEP_S : 0
    if (e.key === 'Home') goTo(replay.earliest())
    else if (e.key === 'End') goTo(live)
    else if (step) goTo(t + step)
    else return
    e.preventDefault()
  }

  // Hour ticks over the window, labelled every 6 h (UTC).
  const ticks: { f: number; label: string | null }[] = []
  for (let h = Math.ceil(start / 3600) * 3600; h <= live; h += 3600) {
    const hour = new Date(h * 1000).getUTCHours()
    ticks.push({ f: (h - start) / REPLAY_WINDOW_S, label: hour % 6 === 0 ? `${String(hour).padStart(2, '0')}` : null })
  }

  const playing = view.active && view.playing
  const note = view.loading ? 'Loading…' : view.error ? 'Retrying…' : view.buffering ? 'Buffering…' : null

  return (
    <section className={`panel timeline${view.active ? ' replaying' : ''}`} aria-label="Replay timeline">
      <button
        type="button"
        className="tl-play"
        onClick={togglePlay}
        aria-label={playing ? 'Pause replay' : view.active ? 'Play replay' : 'Replay the last 24 hours'}
        title={playing ? 'Pause (space)' : 'Play (space)'}
      >
        {playing ? (
          <svg viewBox="0 0 12 12" width="12" height="12" aria-hidden="true">
            <rect x="2.5" y="2" width="2.4" height="8" rx="0.6" fill="currentColor" />
            <rect x="7.1" y="2" width="2.4" height="8" rx="0.6" fill="currentColor" />
          </svg>
        ) : (
          <svg viewBox="0 0 12 12" width="12" height="12" aria-hidden="true">
            <path d="M3.2 1.9v8.2a.5.5 0 0 0 .76.43l6.6-4.1a.5.5 0 0 0 0-.86l-6.6-4.1a.5.5 0 0 0-.76.43z" fill="currentColor" />
          </svg>
        )}
      </button>

      <div className="tl-speeds" role="group" aria-label="Replay speed">
        {SPEEDS.map((s: Speed) => (
          <button
            key={s}
            type="button"
            className="tl-speed mono"
            aria-pressed={view.speed === s}
            onClick={() => replay.setSpeed(s)}
          >
            {s}×
          </button>
        ))}
      </div>

      <div className="tl-main">
        <div className="tl-readout">
          <span className="mono">{view.active || drag !== null ? fmtReplayTime(shown) : 'Last 24 hours'}</span>
          {(view.active || drag !== null) && <span className="dim mono"> UTC</span>}
          <span className="tl-ago dim">
            {note ?? (view.active || drag !== null ? `${fmtDuration(live - shown)} ago` : 'drag to replay')}
          </span>
        </div>
        <div
          className="tl-track"
          role="slider"
          tabIndex={0}
          aria-label="Replay time"
          aria-valuemin={Math.round(start)}
          aria-valuemax={Math.round(live)}
          aria-valuenow={Math.round(shown)}
          aria-valuetext={view.active || drag !== null ? `${fmtReplayTime(shown)} UTC` : 'Live'}
          onPointerDown={onPointerDown}
          onPointerMove={onPointerMove}
          onPointerUp={onPointerUp}
          onPointerCancel={() => setDrag(null)}
          onKeyDown={onSliderKey}
        >
          <div className="tl-rail" />
          <div className="tl-fill" style={{ width: `${frac * 100}%` }} />
          {ticks.map((k) => (
            <i key={k.f} className={k.label ? 'tl-tick major' : 'tl-tick'} style={{ left: `${k.f * 100}%` }}>
              {k.label && <span className="mono">{k.label}</span>}
            </i>
          ))}
          <div className="tl-head" style={{ left: `${frac * 100}%` }} />
        </div>
      </div>

      <button
        type="button"
        className={`tl-live${view.active ? '' : ' on'}`}
        onClick={() => view.active && onLive()}
        aria-pressed={!view.active}
        title={view.active ? 'Back to live (Esc)' : 'Live'}
      >
        <i aria-hidden="true" />
        Live
      </button>
    </section>
  )
}
