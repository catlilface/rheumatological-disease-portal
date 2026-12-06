import { useLayoutEffect, useRef, useState } from 'react'

const scopes = '.work-page, .cabinet-page'

/**
 * Overlays are rendered inside the page section that opened them, so that
 * page-scoped form and button styles keep applying to their contents.
 */
export function usePortalScope() {
  const anchor = useRef<HTMLSpanElement>(null)
  const [container, setContainer] = useState<Element>()
  useLayoutEffect(() => {
    setContainer(anchor.current?.closest(scopes) ?? document.body)
  }, [])
  return {
    anchor: <span ref={anchor} hidden />,
    container,
  }
}
