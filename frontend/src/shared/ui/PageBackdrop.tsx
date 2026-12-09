import { useEffect, useRef } from 'react'
import { useBackdropMotion } from './useBackdropMotion'
import {
  backdropPalettes,
  createBackdropRenderer,
  type BackdropRenderer,
} from './backdropShader'
import './backdrop.css'

/** The shader draws at a fraction of CSS pixels; the soft field hides it. */
const renderScale = 0.3
/** 24 frames a second is plenty for motion this slow. */
const frameInterval = 1000 / 24
/** Huge or very wide screens still get a small drawing buffer. */
const maxPixels = 360_000
const reducedMotion = '(prefers-reduced-motion: reduce)'

function currentPalette() {
  return backdropPalettes[
    document.documentElement.dataset.theme === 'dark' ? 'dark' : 'light'
  ]
}

export function PageBackdrop() {
  const motion = useBackdropMotion()
  const canvasRef = useRef<HTMLCanvasElement>(null)
  // The loop reads the latest motion state without restarting.
  const motionRef = useRef(motion)
  const wakeRef = useRef<() => void>(() => {})

  useEffect(() => {
    motionRef.current = motion
    wakeRef.current()
  }, [motion])

  useEffect(() => {
    const canvas = canvasRef.current
    // Hidden backdrops (reduced transparency, forced colours) draw nothing.
    if (!canvas || getComputedStyle(canvas).display === 'none') return

    const still = window.matchMedia?.(reducedMotion)
    let renderer: BackdropRenderer | null = null
    let frame = 0
    let seconds = 0
    let last = 0

    const draw = () => renderer?.draw(seconds)
    const running = () =>
      renderer !== null && motionRef.current === 'running' && !still?.matches

    // A timer paces the frames and a single animation frame draws each one,
    // so the page is not woken on every display refresh (60–120 a second).
    let timer: ReturnType<typeof setTimeout> | undefined
    const schedule = () => {
      timer = setTimeout(() => {
        timer = undefined
        frame = requestAnimationFrame(tick)
      }, frameInterval)
    }
    const tick = (now: number) => {
      frame = 0
      if (!running()) return
      // A long gap (pause, hidden tab) resumes the drift where it stopped.
      seconds += Math.min(now - last, 100) / 1000
      last = now
      draw()
      schedule()
    }
    const wake = () => {
      if (frame || timer !== undefined || !running()) return
      last = performance.now()
      schedule()
    }
    const halt = () => {
      cancelAnimationFrame(frame)
      clearTimeout(timer)
      frame = 0
      timer = undefined
    }

    const size = () => {
      if (!renderer) return
      // The buffer follows CSS pixels, never the device pixel ratio.
      const width = canvas.clientWidth * renderScale
      const height = canvas.clientHeight * renderScale
      const fit = Math.min(
        1,
        Math.sqrt(maxPixels / Math.max(1, width * height)),
      )
      renderer.resize(
        Math.max(1, Math.round(width * fit)),
        Math.max(1, Math.round(height * fit)),
      )
      draw()
    }
    const start = () => {
      renderer = createBackdropRenderer(canvas)
      // Without WebGL the CSS gradient underneath stays as a still backdrop.
      if (canvas.parentElement)
        canvas.parentElement.dataset.renderer = renderer ? 'webgl' : 'css'
      if (!renderer) return
      renderer.setPalette(currentPalette())
      size()
      wake()
    }

    const lost = (event: Event) => {
      event.preventDefault()
      halt()
      renderer = null
    }
    const restored = () => start()
    const theme = new MutationObserver(() => {
      renderer?.setPalette(currentPalette())
      draw()
    })
    start()
    // Without WebGL there is nothing to keep up to date.
    if (!renderer) return
    const resize = new ResizeObserver(size)

    canvas.addEventListener('webglcontextlost', lost)
    canvas.addEventListener('webglcontextrestored', restored)
    theme.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ['data-theme'],
    })
    resize.observe(canvas)
    still?.addEventListener('change', wake)
    wakeRef.current = wake

    return () => {
      halt()
      wakeRef.current = () => {}
      canvas.removeEventListener('webglcontextlost', lost)
      canvas.removeEventListener('webglcontextrestored', restored)
      theme.disconnect()
      resize.disconnect()
      still?.removeEventListener('change', wake)
      renderer?.destroy()
    }
  }, [])

  return (
    <div className="page-backdrop" data-motion={motion} aria-hidden="true">
      <canvas ref={canvasRef} className="page-backdrop__canvas" />
    </div>
  )
}
