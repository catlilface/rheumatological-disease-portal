import { act, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { prefersStillBackdrop, useBackdropMotion } from './useBackdropMotion'

function setHidden(hidden: boolean) {
  Object.defineProperty(document, 'hidden', {
    configurable: true,
    get: () => hidden,
  })
  document.dispatchEvent(new Event('visibilitychange'))
}

describe('useBackdropMotion', () => {
  beforeEach(() => {
    vi.useFakeTimers()
    vi.spyOn(navigator, 'hardwareConcurrency', 'get').mockReturnValue(8)
  })

  afterEach(() => {
    vi.useRealTimers()
    vi.restoreAllMocks()
    setHidden(false)
  })

  it('pauses after the idle time and resumes on input', () => {
    const { result } = renderHook(() => useBackdropMotion(1000))
    expect(result.current).toBe('running')

    act(() => vi.advanceTimersByTime(600))
    act(() => {
      window.dispatchEvent(new Event('pointermove'))
    })
    act(() => vi.advanceTimersByTime(600))
    expect(result.current).toBe('running')

    act(() => vi.advanceTimersByTime(500))
    expect(result.current).toBe('paused')

    act(() => {
      window.dispatchEvent(new Event('keydown'))
    })
    expect(result.current).toBe('running')
  })

  it('ignores pointer moves that do not move the cursor', () => {
    const move = (x: number, y: number) =>
      act(() => {
        window.dispatchEvent(
          new MouseEvent('pointermove', { clientX: x, clientY: y }),
        )
      })
    const { result } = renderHook(() => useBackdropMotion(1000))

    move(10, 20)
    act(() => vi.advanceTimersByTime(600))
    // The page changed under a still cursor: same position, not activity.
    move(10, 20)
    act(() => vi.advanceTimersByTime(500))
    expect(result.current).toBe('paused')

    move(10, 20)
    expect(result.current).toBe('paused')
    move(11, 20)
    expect(result.current).toBe('running')
  })

  it('pauses while the tab is hidden', () => {
    const { result } = renderHook(() => useBackdropMotion(1000))
    act(() => setHidden(true))
    expect(result.current).toBe('paused')

    act(() => {
      window.dispatchEvent(new Event('pointermove'))
    })
    expect(result.current).toBe('paused')

    act(() => setHidden(false))
    expect(result.current).toBe('running')
  })

  it('stays still on weak devices', () => {
    vi.spyOn(navigator, 'hardwareConcurrency', 'get').mockReturnValue(2)
    const { result } = renderHook(() => useBackdropMotion(1000))
    expect(result.current).toBe('off')
    act(() => vi.advanceTimersByTime(5000))
    expect(result.current).toBe('off')
  })
})

describe('prefersStillBackdrop', () => {
  const nav = (hints: object) => hints as Navigator

  it('honours Save-Data and low memory or core counts', () => {
    expect(prefersStillBackdrop(nav({ hardwareConcurrency: 8 }))).toBe(false)
    expect(prefersStillBackdrop(nav({ hardwareConcurrency: 4 }))).toBe(true)
    expect(
      prefersStillBackdrop(nav({ hardwareConcurrency: 8, deviceMemory: 2 })),
    ).toBe(true)
    expect(
      prefersStillBackdrop(
        nav({ hardwareConcurrency: 8, connection: { saveData: true } }),
      ),
    ).toBe(true)
  })
})
