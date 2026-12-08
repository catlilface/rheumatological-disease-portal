import '@testing-library/jest-dom/vitest'
import { cleanup } from '@testing-library/react'
import { afterEach, vi } from 'vitest'

// The visual effect requires canvas, which jsdom does not implement.
vi.mock('simple-liquid-glass', () => ({ LiquidGlass: () => null }))
// Likewise the page backdrop falls back to its CSS gradient without WebGL.
HTMLCanvasElement.prototype.getContext = () => null

// Run motion as for users who prefer reduced motion: overlays and pages
// mount and unmount without waiting for animations.
vi.mock('motion/react', async (importOriginal) => ({
  ...(await importOriginal<typeof import('motion/react')>()),
  useReducedMotion: () => true,
}))

afterEach(() => {
  cleanup()
})
