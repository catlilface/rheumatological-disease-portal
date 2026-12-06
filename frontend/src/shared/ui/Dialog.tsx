import { useState, type ReactNode, type Ref } from 'react'
import {
  Dialog as AriaDialog,
  Heading,
  Modal,
  ModalOverlay,
} from 'react-aria-components'
import { AnimatePresence, motion, useReducedMotion } from 'motion/react'
import { usePortalScope } from './portalScope'
import './overlays.css'

const MotionOverlay = motion.create(ModalOverlay)
const MotionModal = motion.create(Modal)

const spring = {
  type: 'spring',
  stiffness: 420,
  damping: 32,
  mass: 0.9,
} as const
const fade = { duration: 0.18, ease: [0.2, 0, 0, 1] } as const

export function Dialog({
  title,
  children,
  onDismiss,
  wide,
  fixedHeight,
  footer,
  bodyRef,
  busy = false,
}: {
  title: string
  children: ReactNode
  onDismiss: () => void
  wide?: boolean
  fixedHeight?: boolean
  footer?: ReactNode
  bodyRef?: Ref<HTMLDivElement>
  busy?: boolean
}) {
  const reduce = useReducedMotion()
  const [open, setOpen] = useState(true)
  const { anchor, container } = usePortalScope()

  function close() {
    if (busy) return
    // Without motion there is no exit to wait for.
    if (reduce) onDismiss()
    else setOpen(false)
  }

  const content = (
    <AriaDialog className="work-dialog__inner">
      <header className="work-dialog__head">
        <Heading slot="title" level={2}>
          {title}
        </Heading>
        <button
          type="button"
          className="work-quiet-button work-dialog__close"
          aria-label="Закрыть"
          disabled={busy}
          onClick={close}
        >
          <span aria-hidden="true">×</span>
        </button>
      </header>
      {fixedHeight ? (
        <div className="work-dialog__body" ref={bodyRef}>
          {children}
        </div>
      ) : (
        children
      )}
      {footer && <footer className="work-dialog__footer">{footer}</footer>}
    </AriaDialog>
  )

  const className = [
    'work-dialog',
    wide && 'work-dialog--wide',
    fixedHeight && 'work-dialog--fixed',
  ]
    .filter(Boolean)
    .join(' ')

  return (
    <>
      {anchor}
      {container && (
        <AnimatePresence onExitComplete={onDismiss}>
          {open && (
            <MotionOverlay
              key="dialog"
              isOpen
              isDismissable={!busy}
              isKeyboardDismissDisabled={busy}
              onOpenChange={(next) => {
                if (!next) close()
              }}
              UNSTABLE_portalContainer={container}
              className="work-dialog-overlay"
              initial={reduce ? false : { opacity: 0 }}
              animate={{ opacity: 1 }}
              exit={{ opacity: 0, transition: fade }}
              transition={fade}
            >
              <MotionModal
                className={className}
                initial={reduce ? false : { opacity: 0, scale: 0.94, y: 14 }}
                animate={{ opacity: 1, scale: 1, y: 0 }}
                exit={{ opacity: 0, scale: 0.96, y: 8, transition: fade }}
                transition={spring}
              >
                {content}
              </MotionModal>
            </MotionOverlay>
          )}
        </AnimatePresence>
      )}
    </>
  )
}
