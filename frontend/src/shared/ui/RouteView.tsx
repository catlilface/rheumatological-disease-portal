import type { ReactNode } from 'react'
import { AnimatePresence, motion, useReducedMotion } from 'motion/react'

/**
 * Cross-fades routed pages. Pass the same pathname that keys the routes and
 * render `<Routes location={location}>` inside, so the leaving page keeps
 * its own location while it fades out.
 */
export function RouteView({
  pathname,
  children,
}: {
  pathname: string
  children: ReactNode
}) {
  const reduce = useReducedMotion()
  if (reduce) return <div className="route-view">{children}</div>
  return (
    <AnimatePresence
      mode="wait"
      initial={false}
      // The next page starts at the top instead of the old scroll position.
      onExitComplete={() => window.scrollTo({ top: 0 })}
    >
      <motion.div
        key={pathname}
        className="route-view"
        initial={{ opacity: 0, y: 10 }}
        animate={{
          opacity: 1,
          y: 0,
          transition: { duration: 0.32, ease: [0.16, 1, 0.3, 1] },
          transitionEnd: { transform: 'none' },
        }}
        exit={{
          opacity: 0,
          y: -6,
          transition: { duration: 0.14, ease: [0.2, 0, 0, 1] },
        }}
      >
        {children}
      </motion.div>
    </AnimatePresence>
  )
}
