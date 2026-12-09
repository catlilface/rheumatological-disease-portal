import { useSyncExternalStore } from 'react'

/** After this long without input, decorative motion holds still. */
export const idleAfterMs = 12_000

const activity = [
  'pointerdown',
  'click',
  'pointermove',
  'keydown',
  'wheel',
  'touchstart',
  'scroll',
] as const

type Store = {
  subscribe(listener: () => void): () => void
  active(): boolean
}

/**
 * One shared watcher per idle time: the page listens to input once, however
 * many pieces of decoration ask whether someone is using it.
 */
function createStore(idleMs: number): Store {
  const listeners = new Set<() => void>()
  let active = true
  let last = 0
  let pointer: string | undefined
  let timer: ReturnType<typeof setTimeout> | undefined

  const set = (next: boolean) => {
    if (next === active) return
    active = next
    for (const listener of listeners) listener()
  }
  const arm = (delay: number) => {
    clearTimeout(timer)
    timer = setTimeout(check, delay)
  }
  // Input only stamps the time; the timer decides when to go idle, so a
  // stream of pointer moves costs no more than a number write each.
  function check() {
    const idle = performance.now() - last
    if (idle >= idleMs) set(false)
    else arm(idleMs - idle)
  }
  const wake = (event?: Event) => {
    // Browsers also send a move when the page changes under a still cursor
    // (a carousel slide, say); only real movement counts as use.
    if (event?.type === 'pointermove' && event instanceof MouseEvent) {
      const at = `${event.clientX},${event.clientY}`
      if (at === pointer) return
      pointer = at
    }
    last = performance.now()
    if (!active && !document.hidden) {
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

  const start = () => {
    active = !document.hidden
    last = performance.now()
    pointer = undefined
    for (const type of activity) window.addEventListener(type, wake, options)
    document.addEventListener('visibilitychange', visibility)
    if (active) arm(idleMs)
  }
  const stop = () => {
    clearTimeout(timer)
    for (const type of activity) window.removeEventListener(type, wake, options)
    document.removeEventListener('visibilitychange', visibility)
  }

  return {
    subscribe(listener) {
      if (listeners.size === 0) start()
      listeners.add(listener)
      return () => {
        listeners.delete(listener)
        if (listeners.size === 0) stop()
      }
    },
    active: () => (listeners.size === 0 ? !document.hidden : active),
  }
}

const stores = new Map<number, Store>()

/**
 * Whether someone is using the page: false after `idleMs` without input and
 * while the tab is hidden, true again on the next input.
 */
export function useUserActive(idleMs = idleAfterMs): boolean {
  let store = stores.get(idleMs)
  if (!store) {
    store = createStore(idleMs)
    stores.set(idleMs, store)
  }
  return useSyncExternalStore(store.subscribe, store.active, () => true)
}
