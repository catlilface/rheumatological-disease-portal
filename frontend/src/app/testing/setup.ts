import '@testing-library/jest-dom/vitest'
import { cleanup } from '@testing-library/react'
import { afterEach, vi } from 'vitest'

// The visual effect requires canvas, which jsdom does not implement.
vi.mock('simple-liquid-glass', () => ({ LiquidGlass: () => null }))

afterEach(() => {
  cleanup()
})
