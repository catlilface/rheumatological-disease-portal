import { createContext, forwardRef, useContext, type ReactNode } from 'react'
import { AnimatePresence, motion, useReducedMotion } from 'motion/react'

const Animated = createContext(false)

const spring = { type: 'spring', stiffness: 380, damping: 34 } as const

/** Animates list items in and out; renders plain items for reduced motion. */
export function FeedItems({ children }: { children: ReactNode }) {
  const reduce = useReducedMotion()
  if (reduce) return children
  return (
    <Animated.Provider value>
      <AnimatePresence initial={false} mode="popLayout">
        {children}
      </AnimatePresence>
    </Animated.Provider>
  )
}

export const FeedItem = forwardRef<HTMLLIElement, { children: ReactNode }>(
  function FeedItem({ children }, ref) {
    const animated = useContext(Animated)
    if (!animated) return <li ref={ref}>{children}</li>
    return (
      <motion.li
        ref={ref}
        layout
        initial={{ opacity: 0, y: 10, scale: 0.98 }}
        animate={{ opacity: 1, y: 0, scale: 1 }}
        exit={{
          opacity: 0,
          scale: 0.96,
          filter: 'blur(4px)',
          transition: { duration: 0.2, ease: [0.2, 0, 0, 1] },
        }}
        transition={spring}
      >
        {children}
      </motion.li>
    )
  },
)
