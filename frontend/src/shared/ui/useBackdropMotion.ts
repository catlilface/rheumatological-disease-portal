import { useState } from 'react'
import { idleAfterMs, useUserActive } from './userActivity'

export type BackdropMotion = 'running' | 'paused' | 'off'

/** After this long without input the backdrop holds still. */
export const backdropIdleMs = idleAfterMs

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
  const active = useUserActive(idleMs)
  if (still) return 'off'
  return active ? 'running' : 'paused'
}
