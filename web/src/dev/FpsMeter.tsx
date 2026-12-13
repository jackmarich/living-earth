import { useEffect, useState } from 'react'

/** Frames per second over each 1 s window, plus the worst window of the last 10 s. */
export function FpsMeter() {
  const [text, setText] = useState('fps …')

  useEffect(() => {
    let raf = 0
    let frames = 0
    let windowStart = performance.now()
    const recent: number[] = []
    const tick = (t: number) => {
      frames++
      const elapsed = t - windowStart
      if (elapsed >= 1000) {
        const fps = (frames * 1000) / elapsed
        recent.push(fps)
        if (recent.length > 10) recent.shift()
        setText(`fps ${fps.toFixed(0)} · min ${Math.min(...recent).toFixed(0)} (10 s)`)
        frames = 0
        windowStart = t
      }
      raf = requestAnimationFrame(tick)
    }
    raf = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(raf)
  }, [])

  return <div className="dev-fps">{text}</div>
}
