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
/** About 30 frames a second is plenty for motion this slow. */
const frameInterval = 1000 / 30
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

    const tick = (now: number) => {
      frame = 0
      if (!running()) return
      const elapsed = now - last
      if (elapsed >= frameInterval - 1) {
        // A long gap (pause, hidden tab) resumes the drift where it stopped.
        seconds += Math.min(elapsed, 100) / 1000
        last = now
        draw()
      }
      frame = requestAnimationFrame(tick)
    }
    const wake = () => {
      if (frame || !running()) return
      last = performance.now()
      frame = requestAnimationFrame(tick)
    }

    const size = () => {
      if (!renderer) return
      renderer.resize(
        Math.max(1, Math.round(canvas.clientWidth * renderScale)),
        Math.max(1, Math.round(canvas.clientHeight * renderScale)),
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
      cancelAnimationFrame(frame)
      frame = 0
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
      cancelAnimationFrame(frame)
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
