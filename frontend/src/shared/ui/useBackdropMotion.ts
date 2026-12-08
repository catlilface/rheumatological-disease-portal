import { useEffect, useState } from 'react'

export type BackdropMotion = 'running' | 'paused' | 'off'

/** After this long without input the backdrop holds still. */
export const backdropIdleMs = 12_000

const activity = [
  'pointerdown',
  'pointermove',
  'keydown',
  'wheel',
  'touchstart',
  'scroll',
] as const

type DeviceHints = Navigator & {
  deviceMemory?: number
  connection?: { saveData?: boolean }
}

/** Weak hardware or a data-saving connection gets a still backdrop. */
export function prefersStillBackdrop(nav: DeviceHints = navigator) {
  return (
    nav.connection?.saveData === true ||
    (nav.hardwareConcurrency > 0 && nav.hardwareConcurrency <= 4) ||
    (nav.deviceMemory !== undefined && nav.deviceMemory <= 4)
  )
}

/**
 * Whether the backdrop drifts: it runs while someone is using the page,
 * pauses after `idleMs` without input or while the tab is hidden, and is off
 * on devices that should not spend frames on decoration.
 */
export function useBackdropMotion(idleMs = backdropIdleMs): BackdropMotion {
  const [still] = useState(prefersStillBackdrop)
  const [motion, setMotion] = useState<BackdropMotion>(() =>
    still ? 'off' : document.hidden ? 'paused' : 'running',
  )

  useEffect(() => {
    if (still) return
    let last = performance.now()
    let timer: ReturnType<typeof setTimeout> | undefined
    let running = !document.hidden

    const set = (next: boolean) => {
      if (next === running) return
      running = next
      setMotion(next ? 'running' : 'paused')
    }
    const arm = (delay: number) => {
      clearTimeout(timer)
      timer = setTimeout(check, delay)
    }
    // Input only stamps the time; the timer decides when to pause, so a
    // stream of pointer moves costs no more than a number write each.
    function check() {
      const idle = performance.now() - last
      if (idle >= idleMs) set(false)
      else arm(idleMs - idle)
    }
    let pointer: string | undefined
    const wake = (event?: Event) => {
      // Browsers also send a move when the page changes under a still
      // cursor (a carousel slide, say); only real movement counts as use.
      if (event?.type === 'pointermove' && event instanceof MouseEvent) {
        const at = `${event.clientX},${event.clientY}`
        if (at === pointer) return
        pointer = at
      }
      last = performance.now()
      if (!running && !document.hidden) {
        set(true)
        arm(idleMs)
      }
    }
    const visibility = () => {
      if (document.hidden) {
        clearTimeout(timer)
        set(false)
      } else wake()
    }

    const options = { capture: true, passive: true }
    for (const type of activity) window.addEventListener(type, wake, options)
    document.addEventListener('visibilitychange', visibility)
    if (running) arm(idleMs)
    return () => {
      clearTimeout(timer)
      for (const type of activity)
        window.removeEventListener(type, wake, options)
      document.removeEventListener('visibilitychange', visibility)
    }
  }, [idleMs, still])

  return motion
}
